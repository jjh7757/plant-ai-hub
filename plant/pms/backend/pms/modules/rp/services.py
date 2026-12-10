"""06 자원·비용과 현황이 다른 모듈에 제공하는 처리 (PMS 06 9.3절 표 전부).

모두 PMS 안의 함수 호출이고 **부른 쪽 트랜잭션 안에서** 돈다(커밋하지 않는다). 첫 인자는 SQLAlchemy 세션 `s`, 나머지는 이름 있는 인자다.
출력은 JSON으로 바꿀 수 있는 값(`dict`·`list`·`int`·`float`·`str`·`bool`·`None`)이고 날짜는 `date`, 일시는 `datetime`이다.
공수·비율은 `float`, 금액은 `int`. 코드값은 `…_cd`(코드)와 `…`(이름) 한 쌍으로 준다.

본문을 쓴 처리: `rs_pjt_mh`, `rs_mh_by`, `rp_load_get`(자기 테이블만 읽는 조회)와 `ct_receive_cost`(`cost.py`), `rs_receive_labor`(`labor.py`),
`ct_pjt_summary`(`costcalc.py`) — 앞 절반 묶음(비용·실적공수·배정현황)에서 채웠다. 이 파일의 함수는 그 본문을 부르는 한두 줄이다.
`rp_daily_snapshot`은 뒤 절반 묶음에서 본문을 썼다(`snapshot.py`). `@pending`인 처리(2차): `rp_load_calc`, `rp_weekly_remind`. 부르는 쪽은 독스트링의 출력 모양만 믿는다.

`@if_endpoint`는 `interfaces/costs.py`(IF-PMS-07 `POST /if/v1/pms/costs`)와 `interfaces/labor_hours.py`(IF-PMS-10 `POST /if/v1/pms/labor-hours`)에 있다.
`@job`(`rp_daily_snapshot`, `rp_load_calc`, `rp_weekly_remind`) 등록은 뒤 절반 묶음에서 한다.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Invalid

from ...pending import pending
from .models import RpUserLoad, RsLabor

# 1차에는 MES 노무실적만 온다(7.13절). 인적자원실적(2차)이 들어오면 이 문구를 바꾼다.
SRC_NOTE_MES_ONLY = "MES 노무실적만(설계·PM 공수 없음)"
SRC_NOTE_BOTH = "MES 노무실적과 인적자원실적"

# `rs_mh_by`의 묶는 단위
GROUP_BY = ("작업", "사람", "부서", "호기", "일", "주", "월")
ORG_BASIS = ("당시", "현재")
UNREGISTERED_EMP = "미등록 사번"
OUTSIDE_ASSIGN = "배정 밖 공수"


def _f(v) -> float:
    """`Numeric`을 `float`으로. 비면 0."""
    return 0.0 if v is None else float(v)


# ---------------------------------------------------------------- 본문을 쓴 조회


def rs_pjt_mh(s: Session, *, pjt_seq: int, base_date: date | None = None, unit_seq: int | None = None) -> dict[str, Any]:
    """프로젝트 실적공수 (06 9.3절, 7.13절). 02 요약정보 `실적공수`(02-03), 06-01 구역 K, 06-02 머리, 06 일별 집계(`rp_pjt_daily.act_mh`)가 부른다.

    입력: `pjt_seq`, `base_date`(기본 오늘. **기준일 전날까지**의 공수, 곧 `work_date < base_date`), `unit_seq`(선택. 그 호기의 공수만).
    취소된 실적(공수 0)은 합계에서 빠진다(4.6절). `rs_labor`만 읽는다(`CT_VIEW`는 보지 않는다. 그 프로젝트를 볼 수 있으면 보인다).
    출력: `{"pjt_seq", "base_date": 쓴 기준일, "mh_total": 취소 뺀 합(float), "mh_confirmed": 확정분 합, "mh_provisional": 잠정분 합,
    "has_provisional": 잠정분이 있는가(`잠정 포함` 표시), "by_src": [{"src_cd", "src": 원천 이름, "mh"}](공수가 있는 원천만, 코드 순),
    "last_confirmed_ym": 확정 행이 있는 가장 늦은 일자의 연월 `YYYYMM`(없으면 None), "last_work_date": 공수가 있는 가장 늦은 일자(없으면 None),
    "last_recv_at": 마지막으로 받은 시각(없으면 None), "src_note": 원천 안내 문구(툴팁)}`.
    `src_note`는 인적자원실적 행이 없으면 "MES 노무실적만(설계·PM 공수 없음)"(1차), 있으면 "MES 노무실적과 인적자원실적".
    받은 공수가 하나도 없으면 합은 0.0, 목록은 빈 목록, 날짜·연월·시각은 None.
    """
    day = base_date or clock.today()
    q = select(RsLabor).where(RsLabor.pjt_seq == pjt_seq, RsLabor.work_date < day)
    if unit_seq is not None:
        q = q.where(RsLabor.unit_seq == unit_seq)
    rows = s.scalars(q).all()
    total = confirmed = provisional = 0.0
    by_src: dict[str, float] = defaultdict(float)
    last_confirmed: date | None = None
    last_work: date | None = None
    last_recv: datetime | None = None
    for r in rows:
        mh = _f(r.mh)
        if last_recv is None or r.received_at > last_recv:
            last_recv = r.received_at
        if r.is_confirmed and (last_confirmed is None or r.work_date > last_confirmed):
            last_confirmed = r.work_date
        if mh <= 0:  # 취소된 실적: 행은 남지만 합계에서 뺀다
            continue
        total += mh
        if r.is_confirmed:
            confirmed += mh
        else:
            provisional += mh
        by_src[r.src_cd] += mh
        if last_work is None or r.work_date > last_work:
            last_work = r.work_date
    has_hr = any(r.src_cd == code("6011", "인적자원실적", session=s) for r in rows)
    return {"pjt_seq": pjt_seq, "base_date": day, "mh_total": round(total, 2), "mh_confirmed": round(confirmed, 2),
            "mh_provisional": round(provisional, 2), "has_provisional": provisional > 0,
            "by_src": [{"src_cd": cd, "src": code_name(cd), "mh": round(v, 2)} for cd, v in sorted(by_src.items())],
            "last_confirmed_ym": last_confirmed.strftime("%Y%m") if last_confirmed else None, "last_work_date": last_work,
            "last_recv_at": last_recv, "src_note": SRC_NOTE_BOTH if has_hr else SRC_NOTE_MES_ONLY}


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def rs_mh_by(s: Session, *, pjt_seqs: list[int] | None = None, user_seqs: list[int] | None = None, dept_seqs: list[int] | None = None,
             task_keys: list[str] | None = None, date_from: date, date_to: date, group_by: str = "작업",
             org_basis: str = "당시") -> list[dict[str, Any]]:
    """묶음별 실적공수 (06 9.3절, 7.13절). 06-08·06-09·06-10, (2차) 06-11·06-14·`rp_dept_month`가 부른다.

    입력: 조건 `pjt_seqs`(프로젝트 목록)·`user_seqs`(사람)·`dept_seqs`(부서, `rs_labor.dept_seq` 곧 당시 부서)·`task_keys`(작업 키 목록) 중
    **하나 이상**(모두 AND. 하나도 없으면 `Invalid`), 기간 `date_from`~`date_to`(둘 다 포함), 묶는 단위 `group_by`(`작업`·`사람`·`부서`·`호기`·`일`·`주`·`월`),
    조직 기준 `org_basis`(`당시`: 받은 그날 부서 `rs_labor.dept_seq`, `현재`: 01 `dept_rollup(그 부서, 현재)`로 후속 부서를 끝까지 따라간 현재 부서.
    `부서` 묶음에서만 뜻이 있다).
    취소된 실적(공수 0)은 센 대상이 아니다.
    출력: 묶음마다 `{"group_by", "key", "label", "mh": float, "has_provisional": 잠정 행 포함 여부, "row_cnt": 합친 행 수}`. 정렬은 key 오름차순, 없는 key는 끝.
      - key: `작업` → `task_seq`, `사람` → `user_seq`, `부서` → `dept_seq`, `호기` → `unit_seq`, `일` → 그 날짜(`date`),
        `주` → 그 주 월요일(`date`), `월` → `YYYYMM`.
      - 못 찾은 행(칸이 빔)은 key가 None인 한 묶음으로 모은다. `label`은 `사람` 묶음이면 `미등록 사번`, `작업` 묶음이면 `배정 밖 공수`,
        `부서`·`호기` 묶음이면 `부서 없음`·`호기 없음`. 그 밖의 묶음은 `label`이 None이다.
    `rs_labor`만 읽는다. 조건에 맞는 행이 없으면 빈 목록.
    """
    if group_by not in GROUP_BY:
        raise Invalid(f"묶는 단위는 {', '.join(GROUP_BY)} 중 하나여야 합니다: {group_by}")
    if org_basis not in ORG_BASIS:
        raise Invalid(f"조직 기준은 {', '.join(ORG_BASIS)} 중 하나여야 합니다: {org_basis}")
    if not (pjt_seqs or user_seqs or dept_seqs or task_keys):
        raise Invalid("조건(프로젝트·사람·부서·작업 키) 중 하나 이상을 주십시오")
    q = select(RsLabor).where(RsLabor.work_date >= date_from, RsLabor.work_date <= date_to, RsLabor.mh > 0)
    if pjt_seqs:
        q = q.where(RsLabor.pjt_seq.in_(pjt_seqs))
    if user_seqs:
        q = q.where(RsLabor.user_seq.in_(user_seqs))
    if dept_seqs:
        q = q.where(RsLabor.dept_seq.in_(dept_seqs))
    if task_keys:
        q = q.where(RsLabor.task_key.in_(task_keys))
    labels = {"사람": UNREGISTERED_EMP, "작업": OUTSIDE_ASSIGN, "부서": "부서 없음", "호기": "호기 없음"}
    cur_dept: dict[int, int | None] = {}

    def key_of(r: RsLabor):
        if group_by == "작업":
            return r.task_seq
        if group_by == "사람":
            return r.user_seq
        if group_by == "부서":
            if org_basis == "현재" and r.dept_seq is not None:
                # 01 7.7절 `dept_rollup(부서, 현재)`: 받은 그날 부서에서 후속 부서를 끝까지 따라간 현재 부서
                if r.dept_seq not in cur_dept:
                    from ..sy.org import dept_rollup  # 01 처리. 지연 import로 모듈 사이 순환을 피한다

                    path = dept_rollup(s, r.dept_seq, "현재")
                    cur_dept[r.dept_seq] = path[-1].dept_seq if path else r.dept_seq
                return cur_dept[r.dept_seq]
            return r.dept_seq
        if group_by == "호기":
            return r.unit_seq
        if group_by == "일":
            return r.work_date
        if group_by == "주":
            return _week_start(r.work_date)
        return r.work_date.strftime("%Y%m")

    acc: dict[Any, dict[str, Any]] = {}
    for r in s.scalars(q).all():
        k = key_of(r)
        g = acc.setdefault(k, {"mh": 0.0, "prov": False, "n": 0})
        g["mh"] += _f(r.mh)
        g["prov"] = g["prov"] or not r.is_confirmed
        g["n"] += 1
    ordered = sorted(acc, key=lambda k: (k is None, k if k is not None else 0))
    return [{"group_by": group_by, "key": k, "label": labels.get(group_by) if k is None else None, "mh": round(acc[k]["mh"], 2),
             "has_provisional": acc[k]["prov"], "row_cnt": acc[k]["n"]} for k in ordered]


def rp_load_get(s: Session, *, user_seq: int, date_from: date, date_to: date) -> dict[str, Any]:
    """사람 부하율 조회 (06 9.3절, 2차). 02 작업 자원배정 창의 과부하 표시(쓰기로 하면)와 06-11이 부른다.

    입력: `user_seq`, 기간 `date_from`~`date_to`(둘 다 포함). `rp_user_load`(`rp_load_calc`가 쓴 값)만 읽는다.
    출력: `{"user_seq", "rows": [{"work_date", "unit_sum": 그날 걸린 작업의 단위(%) 합(float), "task_cnt", "band_cd": 부하 구간 코드(6008), "band": 구간 이름}]}`
    (날짜 오름차순). 그 기간의 행이 없으면 `rows`는 빈 목록(2차 집계가 돌기 전에도 그렇다).
    """
    rows = s.scalars(select(RpUserLoad).where(RpUserLoad.user_seq == user_seq, RpUserLoad.work_date >= date_from,
                                              RpUserLoad.work_date <= date_to).order_by(RpUserLoad.work_date)).all()
    return {"user_seq": user_seq,
            "rows": [{"work_date": r.work_date, "unit_sum": _f(r.unit_sum), "task_cnt": r.task_cnt, "band_cd": r.band_cd,
                      "band": code_name(r.band_cd)} for r in rows]}


# ---------------------------------------------------------------- 수신·비용 요약 (본문은 cost.py·labor.py·costcalc.py)


def ct_receive_cost(s: Session, *, body: dict[str, Any], if_request_id: str) -> dict[str, Any]:
    """IF-PMS-07 비용 현황 수신 처리 (06 9.3절, 7.5절). 01 `@if_endpoint('IF-PMS-07')`(`POST /if/v1/pms/costs`)가 서명·중복 요청 검사 뒤 부른다.

    입력: `body`(받은 JSON 본문 `dict`), `if_request_id`(요청ID. `ct_cost_month.if_request_id`에 남긴다).
    본문 모양(이 문서가 정했고 ERP 송신이 그대로 따랐다, 12절. ERP 본문은 머리에 `erp_pjt_no`·`send_seq`·`ym` 등이 더 있다): `{"rows": [{"pjt_no": 프로젝트번호, "ym": "YYYYMM", "acct_cd": 예산과목 키, "acct_name",
    "acct_sort_no": 과목 순서, "group_cd": 예산분류 키, "group_name", "send_no": 송신 순번, "budget_amt", "budget_degree": 차수 2자리,
    "appro_amt": 품의 단계 집행액, "cost_amt": 원가 단계 집행액, "is_confirmed": 확정 여부}]}`.
    하는 일: 행마다 7.5절 순서(프로젝트 찾기 → 예산과목 찾기·덮어쓰기 → 송신 순번 검사 → 덮어쓰기 → 현재 예산 갱신)를 하고, 요청을 다 처리한 뒤
    바뀐 (프로젝트, 과목)의 `low_bal_state`를 다시 계산해 나빠졌으면 `CT_LOW_BAL`을 01 `nt_put`으로 넣는다.
    프로젝트가 아직 없으면 01 `hold_inbound("프로젝트 없음 " + 프로젝트번호)`를 돌려준다.
    출력: `{"result": "ok", "processed": 저장한 행 수, "errors": [{"key": "프로젝트번호/연월/예산과목", "level": "warn" 또는 "error", "code", "message"}]}`.
    늦게 도착한 옛 값은 `processed`에 넣고 `level` `warn`(`stale_send_no`)을 남긴다. 구현에서 `result`가 `hold`(+`hold_reason`)일 수 있고(프로젝트 없음.
    `interfaces/costs.py`가 `hold_inbound`로 바꾼다), `notes`(마감취소로 잠정 복귀 같은 알림 글 목록)가 더 있다. 본문은 `cost.receive_cost`.
    """
    from .cost import receive_cost

    return receive_cost(s, body=body, if_request_id=if_request_id)


def rs_receive_labor(s: Session, *, body: dict[str, Any], if_request_id: str) -> dict[str, Any]:
    """IF-PMS-10 실적공수 수신 처리 (06 9.3절, 7.13절). 01 `@if_endpoint('IF-PMS-10')`(`POST /if/v1/pms/labor-hours`)가 서명·중복 요청 검사 뒤 부른다.

    입력: `body`(받은 JSON 본문 `dict`), `if_request_id`(요청ID. `rs_labor.if_request_id`에 남긴다).
    본문 모양(이 문서가 정했고 ERP 송신이 그대로 따랐다, 12절. ERP 본문은 머리에 `erp_pjt_no`·`send_seq`·`ym` 등이 더 있다): `{"rows": [{"pjt_no": 프로젝트번호, "work_date": "YYYY-MM-DD", "emp_no": 사번,
    "task_key": 작업 키(없을 수 있음), "unit_no": 호기번호(선택), "dept_cd": 부서코드, "src": "인적자원실적" 또는 "MES 노무실적", "mh": 공수(시간. 0이면 취소),
    "is_confirmed": 확정 여부, "send_seq": 송신 순번(선택)}]}`. 요청의 `X-IF-Timestamp`는 `rs_labor.sent_at`에 둔다.
    하는 일: 행마다 7.13절 순서(프로젝트 → 사람 → 작업 → 호기·부서 → 원천 → 순서 검사 → 덮어쓰기)를 한다. 작업 키가 없으면 `EMPTY_TASK_KEY`를 저장한다.
    알림은 넣지 않는다. 프로젝트가 아직 없으면 01 `hold_inbound("프로젝트 없음 " + 프로젝트번호)`를 돌려준다.
    출력: `{"result": "ok", "processed": 저장한 행 수, "errors": [{"key": "프로젝트번호/일자/사번/작업 키/원천", "level": "warn" 또는 "error",
    "code": "unknown_emp"·"unknown_task"·"unknown_unit"·"unknown_dept"·"unknown_src"·"stale_send"…, "message"}]}`.
    모르는 원천(`unknown_src`)의 행은 저장하지 않고 `level` `error`로 돌린다. 구현에서 `result`가 `hold`(+`hold_reason`)일 수 있다(프로젝트 없음.
    `interfaces/labor_hours.py`가 `hold_inbound`로 바꾼다). 본문은 `labor.receive_labor`.
    """
    from .labor import receive_labor

    return receive_labor(s, body=body, if_request_id=if_request_id)


def ct_pjt_summary(s: Session, *, pjt_seq: int, ym: str | None = None, viewer_user_seq: int) -> dict[str, Any]:
    """프로젝트 비용 요약 (06 9.3절, 7.4절). 04 게이트 체크리스트 `원가` 영역의 참고값(1차)과 06-02 구역 I가 부른다.

    입력: `pjt_seq`, `ym`(기준 연월 `YYYYMM`, 기본 이번 달. 이 달까지의 누계), `viewer_user_seq`(조회자). 조회자가 01 `can(…, CT_VIEW)`에 거짓이면
    숫자를 채우지 않는다(안전장치는 허브가 아니라 이 처리가 건다: 비용 표를 읽는 쪽이 검사하지 않아도 되게 이 처리를 권한다).
    출력(모든 키가 늘 있다): `{"forbidden": bool, "reason": None 또는 "forbidden"·"not_implemented", "pjt_seq", "ym": 쓴 기준 연월,
    "budget_total": 총 예산(과목 예산의 합), "appro_cum": 품의 누계, "cost_cum": 원가 누계, "appro_rate": 품의 집행률(%, 품의 누계 ÷ 총 예산, 예산 0이면 None),
    "cost_rate": 원가 집행률(%), "balance": 총 잔액(과목별 `예산 − max(품의 누계, 원가 누계)`의 합), "last_confirmed_ym": 확정된 가장 늦은 달(없으면 None),
    "has_provisional": 조회 기간 안에 잠정 달이 있는가, "low_bal_cnt": 잔액 비율이 `CT_LOW_BAL_RATE` 미만인 과목 수(초과 포함),
    "over_budget_cnt": 잔액이 0 미만인 과목 수}`. `forbidden`이 True면 숫자 칸은 모두 None(`low_bal_cnt`·`over_budget_cnt`는 0)이고 04는 참고값을 `—`로 둔다.
    본문은 `costcalc.project_summary`.
    """
    from .costcalc import project_summary

    return project_summary(s, pjt_seq=pjt_seq, ym=ym, viewer_user_seq=viewer_user_seq)


# ---------------------------------------------------------------- 서명과 독스트링만 (@pending)


def rp_daily_snapshot(s: Session, *, base_date: date | None = None, run_kind: str = "정기", run_by: int | None = None) -> dict[str, Any]:
    """예약 작업 `rp_daily_snapshot` (06 9.3절, 3.5절, 7.1절). 01 예약 작업 실행기(`@job`)가 매일 `RP_BATCH_TIME`(06:30) 이후, 선행 배치
    (02 `PJ.STATUS`, 04 `gr.daily`, 05 `MF.DAILY`)가 끝난 뒤 부른다. 01 `지금 실행`이 부르면 `run_kind` `수동`.

    입력: `base_date`(기본 오늘. 지난 날짜는 다시 돌릴 수 없다), `run_kind`(`정기`·`수동`, 6005), `run_by`(수동일 때 `user_seq`).
    하는 일: `rp_batch_run`을 만들고(`실행중`) ① 대상 프로젝트(02 `list_projects`) → ② `rp_pjt_daily` 한 행씩 + ③ 조기 경보 판정을 한 트랜잭션으로 쓰고,
    ④ 커밋 뒤 새로 생기거나 상으로 오른 경보에 `RP_EW_HIGH`(6001001 제외)를 넣고 ⑤ 보관 기간 지난 행을 정리한다. 같은 기준일의 완료된 실행이 있으면
    그 행들을 지우고 다시 쓴다. 실패하면 그 기준일 행을 모두 지우고 `실패`로 남긴다(4.3절).
    출력: `{"run_seq": 실행 기록 번호, "base_date", "status": "완료" 또는 "실패" 또는 "실행중", "pjt_cnt": 쓴 스냅샷 행 수, "ew_new_cnt", "ew_resolved_cnt",
    "err_msg": 오류 또는 앞 배치 실패 안내(없으면 None)}`. 구현이 `warnings`(글 목록)·`ew_notified_cnt`·`unit_cnt`를 더 준다. 본문은 `snapshot.run`.
    프로젝트 하나의 실패는 그 프로젝트만 건너뛰고 `err_msg`·`warnings`에 남긴다. 전체가 실패하면 그 기준일 행을 모두 지운다(4.3절).
    """
    from .snapshot import run

    return run(s, base_date=base_date, run_kind=run_kind, run_by=run_by)


@pending(default=lambda: {"run_seq": None, "base_date": None, "status": None, "user_load_cnt": 0, "dept_month_cnt": 0, "signal_cnt": 0,
                          "unit_snap_cnt": 0, "err_msg": None})
def rp_load_calc(s: Session, *, base_date: date | None = None, run_kind: str = "정기", run_by: int | None = None) -> dict[str, Any]:
    """예약 작업 `rp_load_calc` (06 9.3절, 3.5절, 2차). 01 `@job`이 `rp_daily_snapshot`이 끝난 뒤 부른다.

    입력: `base_date`(기본 오늘), `run_kind`, `run_by`(`rp_daily_snapshot`과 같다).
    하는 일: `rp_user_load`(기준일부터 12주, 기준일 이후 행을 지우고 다시 쓴다)·`rp_dept_month`·`rp_signal_daily`·`rp_unit_daily`를 쓴다(7.9·7.10절).
    출력: `{"run_seq", "base_date", "status", "user_load_cnt": 쓴 부하율 행 수, "dept_month_cnt", "signal_cnt", "unit_snap_cnt", "err_msg"}`. (본문 전: None과 0)
    """


@pending(default=lambda: {"target_cnt": 0, "notified_cnt": 0})
def rp_weekly_remind(s: Session, *, base_date: date | None = None) -> dict[str, Any]:
    """예약 작업 `rp_weekly_remind` (06 9.3절, 3.5절, 2차). 01 `@job`이 매주 금요일 08:00에 부른다.

    입력: `base_date`(기본 오늘. 그 주 `내 주간보고`가 제출 전인 사람을 찾는 기준).
    하는 일: 그 주 `rp_weekly_report`(개인)가 제출되지 않았거나 없는 사람에게 01 `nt_put('RP_WEEKLY')`를 넣는다.
    출력: `{"target_cnt": 대상자 수, "notified_cnt": 만든 알림 수}`. (본문 전: 0과 0)
    """
