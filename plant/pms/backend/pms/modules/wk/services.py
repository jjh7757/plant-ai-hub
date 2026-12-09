"""03 실적과 지연이 다른 모듈에 제공하는 처리 (PMS 03 9.2절 표 전부).

모두 PMS 안의 함수 호출이고 **부른 쪽 트랜잭션 안에서** 돈다(커밋하지 않는다). 첫 인자는 SQLAlchemy 세션 `s`, 나머지는 이름 있는 인자다.
출력은 JSON으로 바꿀 수 있는 값(`dict`·`list`·`int`·`float`·`str`·`bool`·`None`)이다. 진척률은 `float`, 날짜는 `date`, 일시는 `datetime`.
코드값은 `…_cd`(코드)와 `…`(이름) 한 쌍으로 준다.

본문을 쓴 처리(자기 테이블만 읽는 조회): `wk_count_refs`, `wk_open_counts`, `wk_open_overruns`, `wk_project_delay_get`.
본문을 쓴 처리 두 번째 묶음(2026-12-09): `wk_apply_actual`·`wk_rejudge`·`wk_on_project_status`·`wk_receive_actuals`·`wk_plan_rates`·`wk_rate_series`·`wk_task_counts`·`wk_delay_tasks`(구현은 `actual`·`judge`·`progress`·`erp_actual`). `@pending`이 남은 것: `wk_catchup_applied`(Over-run·Catch-Up 묶음).

알림 대상 추출(`@nt_extractor`: `wk_delay_targets`, `wk_plan_targets`, `wk_weekly_targets`, `wk_milestone_targets`, `wk_pjt_delay_targets`,
`wk_overrun_unconf_targets`, `wk_catchup_action_targets`)은 Over-run·Catch-Up·알림 묶음에서 등록한다. 예약 작업 `WK.DELAY.JUDGE`·`WK.PERIOD.CLOSE`는 `jobs/`,
화면 03-01·03-04·03-06·03-07은 `screens/`에 있다.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name

from ...pending import pending
from .models import WkActualReq, WkCatchup, WkCatchupTask, WkOverrun, WkProjectDelay

# Over-run 상태(3070): 유효 = 등록·확인·만회계획(예상 일정과 작업상태에 쓰임), 열림 = 유효 + 계획반영(작업마다 한 줄까지)
OVERRUN_EFFECTIVE = ("등록", "확인", "만회계획")
OVERRUN_OPEN = OVERRUN_EFFECTIVE + ("계획반영",)


def _f(v) -> float | None:
    """`Numeric` 값을 `float`으로(JSON·계산에 쓰기 쉽게). 비면 None."""
    return None if v is None else float(v)


def _overrun_codes(s: Session, names: tuple[str, ...]) -> list[str]:
    return [code("3070", n, session=s) for n in names]


# ---------------------------------------------------------------- 본문을 쓴 조회


def wk_count_refs(s: Session, task_seqs: list[int]) -> dict[int, dict[str, int]]:
    """걸린 건수 조회 (03 9.2절, 개요 6.1절). 02가 작업을 지우기 전에 부른다(02 7.12절·편집 저장·02-07 `연결` 칸).

    입력: `task_seqs` 작업(`wb_task.task_seq`) 목록.
    출력: `{task_seq: {"req_cnt": 요청 수(모든 상태), "overrun_cnt": Over-run 수(모든 상태), "catchup_cnt": Catch-Up 대상 수(모든 상태), "total": 셋의 합}}`.
    입력한 모든 `task_seq`가 키로 있다(없으면 0). `total`이 0보다 크면 02는 그 작업을 지우지 않는다.
    `wk_task_state`(판정 줄)는 세지 않는다: 02가 저장 끝의 `wk_rejudge`로 지운다(6.2절).
    """
    ids = sorted({int(t) for t in task_seqs})
    out = {t: {"req_cnt": 0, "overrun_cnt": 0, "catchup_cnt": 0, "total": 0} for t in ids}
    if not ids:
        return out
    for model, key in ((WkActualReq, "req_cnt"), (WkOverrun, "overrun_cnt"), (WkCatchupTask, "catchup_cnt")):
        rows = s.execute(select(model.task_seq, func.count()).where(model.task_seq.in_(ids)).group_by(model.task_seq)).all()
        for task_seq, n in rows:
            out[task_seq][key] = n
    for v in out.values():
        v["total"] = v["req_cnt"] + v["overrun_cnt"] + v["catchup_cnt"]
    return out


def wk_open_counts(s: Session, pjt_seq: int) -> dict[str, int]:
    """열린 건수 조회 (03 9.2절). 02가 IF-PMS-03 완료 점검(`APPROVAL_PENDING`)과 02-06 표 위 표시에 쓴다.

    입력: `pjt_seq`.
    출력: `{"pending_req_cnt": 진행중 승인 요청 수, "open_overrun_cnt": 열린 Over-run 수(등록·확인·만회계획·계획반영),
    "effective_overrun_cnt": 유효 Over-run 수(등록·확인·만회계획), "active_catchup_cnt": 진행 Catch-Up Plan 수(상태 `진행`)}`.
    02 7.10절은 "유효 Over-run 수"를, 03 9.2절은 "열린 Over-run 수"를 적어 둘 다 준다. 완료 점검의 거부 사유는 `pending_req_cnt`뿐이다(02 7.10절).
    """
    pending_req = s.scalar(select(func.count()).select_from(WkActualReq).where(
        WkActualReq.pjt_seq == pjt_seq, WkActualReq.req_status_cd == code("3030", "진행중", session=s)))
    def _overruns(names):
        return s.scalar(select(func.count()).select_from(WkOverrun).where(
            WkOverrun.pjt_seq == pjt_seq, WkOverrun.status_cd.in_(_overrun_codes(s, names))))
    active = s.scalar(select(func.count()).select_from(WkCatchup).where(
        WkCatchup.pjt_seq == pjt_seq, WkCatchup.status_cd == code("3090", "진행", session=s)))
    return {"pending_req_cnt": pending_req or 0, "open_overrun_cnt": _overruns(OVERRUN_OPEN) or 0,
            "effective_overrun_cnt": _overruns(OVERRUN_EFFECTIVE) or 0, "active_catchup_cnt": active or 0}


def wk_open_overruns(s: Session, pjt_seq: int, effective_only: bool = True) -> list[dict[str, Any]]:
    """열린 Over-run 조회 (03 9.2절, 4.4절). 02 `recalc_forecast`(유효만), 05 NCR 상세 `일정 영향`·`unit_due_status` 지연 원인, 06이 부른다.

    입력: `pjt_seq`, `effective_only`(기본 True: 유효 = 등록·확인·만회계획. False면 계획반영까지 열린 것 전부).
    출력: 작업마다 하나인 목록(등록일 순). 한 줄 =
    `{"overrun_seq", "task_seq", "task_key", "overrun_days": 추가 필요 기간(일), "plan_finish": 등록 시점 계획완료일, "expect_finish": 예상 완료일,
    "status_cd", "status": 상태 이름, "effective_yn": 유효 여부, "reg_at": 등록일시, "alerted_at": PM 알림일시(없으면 None),
    "confirmed_at": 확인일시(없으면 None), "catchup_seq": Catch-Up(없으면 None)}`.
    열린 Over-run이 없으면 빈 목록. 작업마다 열린 한 줄까지이므로 `task_key`는 겹치지 않는다.
    """
    names = OVERRUN_EFFECTIVE if effective_only else OVERRUN_OPEN
    effective = set(_overrun_codes(s, OVERRUN_EFFECTIVE))
    rows = s.scalars(select(WkOverrun).where(WkOverrun.pjt_seq == pjt_seq, WkOverrun.status_cd.in_(_overrun_codes(s, names)))
                     .order_by(WkOverrun.reg_at, WkOverrun.overrun_seq)).all()
    return [{"overrun_seq": r.overrun_seq, "task_seq": r.task_seq, "task_key": r.task_key, "overrun_days": r.overrun_days,
             "plan_finish": r.plan_finish, "expect_finish": r.expect_finish, "status_cd": r.status_cd, "status": code_name(r.status_cd),
             "effective_yn": r.status_cd in effective, "reg_at": r.reg_at, "alerted_at": r.alerted_at, "confirmed_at": r.confirmed_at,
             "catchup_seq": r.catchup_seq} for r in rows]


def wk_project_delay_get(s: Session, pjt_seq: int, base_date: date | None = None) -> dict[str, Any]:
    """프로젝트 지연 판정 조회 (03 9.2절, 7.8절). 02(프로젝트 상태 판정·02-01·02-03 계획 %), 06(대시보드 지연 편차·신호등, 스냅샷)이 부른다.

    입력: `pjt_seq`, `base_date`(기본 오늘). 저장된 판정(`wk_project_delay`)만 읽는다. 그 날 줄이 없으면 그 날 이전의 가장 늦은 줄을 쓴다
    (배치가 아직 안 돌았을 때). 판정 줄이 하나도 없으면 `found`가 False이고 판정은 `판정 불가`다.
    출력: `{"found": bool, "pjt_seq", "base_date": 쓴 줄의 기준일(없으면 None), "judge_cd": 3120 코드(없으면 판정 불가 코드), "judge": 이름
    (선행·정상·지연·판정 불가), "baseline_no": 판정에 쓴 기준선 번호(`BL00`, 없으면 None), "cur_bl_no", "base_plan_rate": 기준선 계획 진척률,
    "cur_plan_rate": 현재 계획 진척률, "rate": 실적 진척률, "gap": 차이(%p, 양수가 늦음), "gap_threshold": 문턱(%p), "judge_since": 판정 시작일,
    "to_delay_yn": 그 날 정상·선행 → 지연으로 바뀌었는가, "delay_task_cnt", "start_delay_cnt", "slow_task_cnt", "open_overrun_cnt", "overrun_2w_cnt"}`.
    진척률은 `float`(없으면 None). 03은 프로젝트 상태를 바꾸지 않는다(개요 4.2절). 판정은 02가 이 값을 읽어 한다.
    """
    day = base_date or clock.today()
    row = s.scalars(select(WkProjectDelay).where(WkProjectDelay.pjt_seq == pjt_seq, WkProjectDelay.base_date <= day)
                    .order_by(WkProjectDelay.base_date.desc())).first()
    if row is None:
        unknown = code("3120", "판정 불가", session=s)
        return {"found": False, "pjt_seq": pjt_seq, "base_date": None, "judge_cd": unknown, "judge": "판정 불가", "baseline_no": None,
                "cur_bl_no": None, "base_plan_rate": None, "cur_plan_rate": None, "rate": None, "gap": None, "gap_threshold": None,
                "judge_since": None, "to_delay_yn": False, "delay_task_cnt": 0, "start_delay_cnt": 0, "slow_task_cnt": 0,
                "open_overrun_cnt": 0, "overrun_2w_cnt": 0}
    return {"found": True, "pjt_seq": pjt_seq, "base_date": row.base_date, "judge_cd": row.judge_cd, "judge": code_name(row.judge_cd),
            "baseline_no": row.baseline_no, "cur_bl_no": row.cur_bl_no, "base_plan_rate": _f(row.base_plan_rate),
            "cur_plan_rate": _f(row.cur_plan_rate), "rate": _f(row.rate), "gap": _f(row.gap), "gap_threshold": _f(row.gap_threshold),
            "judge_since": row.judge_since, "to_delay_yn": bool(row.to_delay_yn), "delay_task_cnt": row.delay_task_cnt,
            "start_delay_cnt": row.start_delay_cnt, "slow_task_cnt": row.slow_task_cnt, "open_overrun_cnt": row.open_overrun_cnt,
            "overrun_2w_cnt": row.overrun_2w_cnt}


# ---------------------------------------------------------------- 본문 (구현은 같은 폴더의 actual·judge·progress·erp_actual·report)


def wk_apply_actual(s: Session, *, task_key: str, act_from: date | None, act_to: date | None, rate: int, source: str,
                    actor_seq: int, gate_seq: int | None = None) -> dict[str, Any]:
    """실적 반영 처리 (03 9.2절, 7.17절). 04 게이트 판정(통과·조건부통과·스킵)이 **같은 트랜잭션에서** 부른다(출처 `게이트`).

    입력: `task_key`(게이트 작업), `act_from`(실적 시작일. 1차 심사 요청일, 스킵이면 판정일), `act_to`(실적 완료일. 판정일), `rate`(100),
    `source`(실적 출처 이름 `게이트`), `actor_seq`(처리자 = 판정자), `gate_seq`(04 `gr_gate`).
    하는 일: 말단·게이트 작업·프로젝트가 종료/홀드가 아님·진행중 요청 없음을 검사하고, 출처 `게이트`·상태 `승인완료`인 요청 행을 만들고(이력 `게이트 반영`),
    7.3절 3~7을 한다(02 `update_task_actual` 호출, 재판정, 보고차수 통지). 필수 산출물·미결 NCR 검사는 하지 않는다. 지연 이슈 종료·결과 알림은 하지 않는다.
    출력: `{"ok": True, "req_seq": 만든 요청 키, "reason": None}` 또는 거부 `{"ok": False, "req_seq": None, "reason": 거부 사유 문장}`.
    거부되면 04는 판정을 저장하지 않는다.
    """
    from . import actual

    return actual.apply_gate_actual(s, task_key=task_key, act_from=act_from, act_to=act_to, rate=rate, source=source, actor_seq=actor_seq,
                                    gate_seq=gate_seq)


def wk_rejudge(s: Session, *, pjt_seq: int) -> dict[str, Any]:
    """작업 상태 재판정 (03 9.2절, 7.6~7.8절). 02(WBS 저장·템플릿 생성·기준선 저장 뒤)와 7.16절(다시 진행)이 부른다.

    입력: `pjt_seq`.
    하는 일: 그 프로젝트의 `wk_task_state`(말단·요약)와 오늘 `wk_project_delay`를 다시 쓰고, 02에 없는 작업의 판정 줄을 지우고, 02 `apply_task_states`로
    상태·작업상태를 반영한다. 지연 이슈는 건드리지 않는다(매일 배치 `WK.DELAY.JUDGE`만). 홀드·종료 프로젝트는 판정하지 않는다(모두 0).
    출력: `{"task_rows": 판정한 작업 줄 수, "state_changed": 상태·작업상태가 바뀐 줄 수, "applied_rows": 02에 반영한 행 수(`apply_task_states` 결과),
    "judge": 오늘 프로젝트 지연 판정 이름(선행·정상·지연·판정 불가)}`.
    """
    from . import judge

    r = judge.rejudge_project(s, pjt_seq)
    return {k: r[k] for k in ("task_rows", "state_changed", "applied_rows", "judge")}


@pending(default=lambda: {"ok": True, "reason": None, "target_cnt": 0, "overrun_applied_cnt": 0})
def wk_catchup_applied(s: Session, *, catchup_seq: int, bl_no: str) -> dict[str, Any]:
    """Catch-Up 반영 표시 (03 9.2절, 7.11절). 02-09 변경계획 저장이 `pending_catchup_seq`가 있을 때 같은 트랜잭션에서 부른다.

    입력: `catchup_seq`, `bl_no`(02가 저장한 변경계획 번호 `BL01`).
    하는 일: 반영 일시·`applied_bl_no`, 대상 작업별 반영된 계획(`applied_from`·`applied_to`), 대상 Over-run을 `계획반영`으로 바꾸고 02 `recalc_forecast`를 부른다. 반영은 한 번만.
    출력: 성공 `{"ok": True, "reason": None, "target_cnt": 반영한 대상 작업 수, "overrun_applied_cnt": 계획반영으로 바꾼 Over-run 수}`.
    이미 반영됐거나 상태가 `진행`이 아니면 거부 `{"ok": False, "reason": 사유 문장, "target_cnt": 0, "overrun_applied_cnt": 0}`(02는 저장을 막지 않고 경고로 남긴다).
    (본문 전: 아무 일도 하지 않고 `ok` True, 건수 0 — Over-run·Catch-Up 묶음에서 채운다)
    """


def wk_on_project_status(s: Session, *, pjt_seq: int, mgmt_status: str) -> dict[str, Any]:
    """프로젝트 관리 상태 변경 반영 (03 9.2절, 7.16절). 02가 관리 상태를 바꿀 때(IF-PMS-03 완료·중단·취소, 자체 투자의 홀드·종료) 같은 트랜잭션에서 부른다.

    입력: `pjt_seq`, `mgmt_status`(새 관리 상태 이름: `진행`·`홀드`·`종료`).
    하는 일: 홀드는 판정·지연 이슈 갱신·알림 대상에서 뺀다(진행중 요청은 두되 승인은 막음). 종료는 진행중 요청 시스템 회수, 작성 행 삭제, 열린 보고차수 마감·IF-PMS-05 통지.
    다시 진행(홀드 해제·완료취소)은 `wk_rejudge`를 한 번 돈다. **열린 Over-run 종료와 Catch-Up 취소(7.16절)는 Over-run·Catch-Up 묶음이 이 함수에 더한다**
    (`actual.on_project_status`의 주석 자리. 지금은 `overruns_closed`·`catchups_canceled`가 늘 0).
    출력: `{"requests_withdrawn": 시스템 회수한 진행중 요청 수, "drafts_deleted": 지운 작성 행 수, "overruns_closed": 종료한 Over-run 수,
    "catchups_canceled": 취소한 Catch-Up 수, "report_closed": 보고차수를 마감했는가, "rejudged": `wk_rejudge`를 돌았는가}`.
    """
    from . import actual

    return actual.on_project_status(s, pjt_seq=pjt_seq, mgmt_status=mgmt_status)


def wk_receive_actuals(s: Session, *, body: dict[str, Any], if_request_id: str) -> dict[str, Any]:
    """IF-PMS-06 수신 처리 (03 9.2절, 7.12절). 01 `@if_endpoint('IF-PMS-06')`가 서명·중복 요청ID 검사 뒤 부른다(`POST /if/v1/pms/actuals`).

    입력: `body`(ERP 본문 `{erp_pjt_no, sec_grade, data_origin, rows: [{task_key, notice_no, act_from, act_to, rate_raw, wo_done, wo_total, wo_rework,
    last_result_at}]}`), `if_request_id`(요청ID. `wk_erp_actual.if_request_id`에 남긴다).
    하는 일: 작업마다 7.12절 순서(찾기 → 통지 순번 → 완료·게이트 작업 무시 → 완료율 제안 정수화 → 요청 생성·갱신·붙임 → `WK-APPROVE-REQ`)를 한다.
    출력: `{"result": "ok", "processed": 처리한 작업 수, "skipped": 순번 무시 수, "errors": [{"task_key", "code", "message"}], "warnings": [{"task_key", "code", "message"}]}`.
    프로젝트가 아직 없으면 `{"result": "hold", "hold_reason": "프로젝트 없음 번호", …}`(`interfaces/actuals.py`가 01 `hold_inbound`로 바꾼다).
    """
    from . import erp_actual

    return erp_actual.receive_actuals(s, body=body, if_request_id=if_request_id)


def wk_plan_rates(s: Session, *, pjt_seq: int, base_date: date | None = None, baseline: str = "현재",
                  task_keys: list[str] | None = None) -> list[dict[str, Any]]:
    """계획 진척률 조회 (03 9.2절, 7.5절). 02(02-01·02-03의 프로젝트·STAGE 계획 %), 06이 부른다.

    입력: `pjt_seq`, `base_date`(기본 오늘), `baseline`(`현재` / `BL00`(또는 `초기`) / `bl_no`), `task_keys`(선택. 없으면 PROJECT와 STAGE 행만).
    출력: `[{"task_seq", "task_key", "plan_rate": 계획 진척률(float, 기준선에 없는 작업은 None)}]`(말단·요약 행 모두 가능). 계획 기간 가중 평균(7.4·7.5절).
    기준선 계산에서 `task_seq`는 지금 02에 있는 작업이면 채우고 없으면 None이다.
    """
    from . import progress

    return progress.plan_rates(s, pjt_seq=pjt_seq, base_date=base_date, baseline=baseline, task_keys=task_keys)


def wk_rate_series(s: Session, *, pjt_seq: int, dates: list[date], baseline: str = "BL00") -> list[dict[str, Any]]:
    """진척률 추이 조회 (03 9.2절, 7.5절). 06 S-Curve·일별 스냅샷·일정 차이가 부른다.

    입력: `pjt_seq`, `dates`(날짜 목록), `baseline`(기준선 번호 또는 `예상`. `예상`이면 같은 식을 02 `wb_task.fc_from`·`fc_to`에 적용하고 끝난 작업은 실적을 쓴다).
    출력: 입력 날짜 순서대로 `[{"date", "plan_rate": 그 기준선의 계획 진척률(미래 날짜도 계산, float), "actual_rate": 실적 진척률(지난 날짜는
    `wk_project_delay`의 그 날 이전 가장 늦은 줄, 오늘은 PROJECT 행 지금 값, 미래는 None)}]`.
    """
    from . import progress

    return progress.rate_series(s, pjt_seq=pjt_seq, dates=dates, baseline=baseline)


def wk_task_counts(s: Session, *, pjt_seq: int | None = None, user_seq: int | None = None, base_date: date | None = None) -> dict[str, int]:
    """작업 상태 건수 조회 (03 9.2절, 7.6·7.7절). 06 스냅샷·06-02 C·06-03이 부른다.

    입력: `pjt_seq` 또는 `user_seq`(담당자. 02 `wb_task_assign`. 둘 중 하나), `base_date`(저장된 판정만 있어 쓰지 않는다).
    출력: 말단 작업 기준(게이트 작업 포함) `{"leaf_total": 말단 수, "todo_cnt": 상태 시작전, "doing_cnt": 진행중, "delay_cnt": 지연, "done_cnt": 완료,
    "slow_cnt": 작업상태 지연진행}`. 아직 판정하지 않은 프로젝트는 모두 0.
    """
    from . import judge

    return judge.task_counts(s, pjt_seq=pjt_seq, user_seq=user_seq, base_date=base_date)


def wk_delay_tasks(s: Session, *, pjt_seq: int | None = None, user_seq: int | None = None, dept_seq: int | None = None,
                   base_date: date | None = None) -> list[dict[str, Any]]:
    """지연 작업 조회 (03 9.2절). 06(06-13, 스냅샷, 경보 6001004, 06-03 내 지연 작업)이 부른다.

    입력: 조건 `pjt_seq`·`user_seq`(담당자)·`dept_seq`(담당자의 소속 부서, 02 `wb_task_assign` × `sy_user.dept_seq`) 중 주어진 것(모두 AND). `base_date`는 쓰지 않는다(저장된 판정).
    **지연이 아니어도 열린 Over-run(등록·확인·만회계획·계획반영)이 있는 작업을 함께 돌려준다**(06-13 `Over-run 2주 이상`용, 구현 안내 7절). 구분은 `is_delayed`.
    출력: `[{"task_seq", "task_key", "pjt_seq", "status_cd", "status", "work_status_cd", "work_status", "delay_type", "delay_days",
    "overrun": {"overrun_seq", "days", "expect_finish", "status", "reg_at", "alerted_at", "confirmed_at"} 또는 None,
    "catchup": {"catchup_seq", "catchup_no", "reg_at", "status", "applied_at"} 또는 None, "issue_seq": 지연 이슈 또는 None,
    "is_delayed": 상태 지연 또는 지연진행, "is_gate": 게이트 작업, "overrun_effective_yn": 유효 Over-run}]`.
    """
    from . import judge

    return judge.delay_tasks(s, pjt_seq=pjt_seq, user_seq=user_seq, dept_seq=dept_seq, base_date=base_date)
