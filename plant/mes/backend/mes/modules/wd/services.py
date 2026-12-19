"""04 용접관리가 다른 문서에 주는 처리 — MES 04 9.3절 "다른 문서에 주는 처리". 이 표가 원본이고 개요 7.1절의 04 행은 옮긴 것이다.

01·02·03·05·06은 `from mes.modules.wd.services import …`로 가져온다(`mes.core`가 아니다). 이 파일은 `mes.core`를 import하지 않는다(순환을 막는다).
`@pop_panel('WD_WELD', '작업조건', '04')`는 `wd/pop/weld.py`, `@pop_panel('HT_PWHT', …)`는 `ht/pop/pwht.py`가 등록한다.
PWHT(`ht`) 쪽에 따로 주는 처리는 9.3절에 없어 `ht/services.py`는 없다.

## 규약

- 세션: 모든 처리가 키워드 인자 `session=`을 받고, 없으면 `plant_common.db.current_session()`을 쓴다. 커밋하지 않는다(`mes/core.py` 머리말).
- 인자가 `int | str`인 것(`joint_get`의 `joint_seq`, `weld_book_items`의 `item_seq`)은 `int`는 키, `str`은 번호(`joint_no`, `unit_no`)다.
  **찾지 못하면 예외 없이 `None`**(조회)이다.
- 설계서가 `a | b`로 적어 한 인자로 나눌 수 없는 것은 **키워드 전용 인자**로 갈랐다(정함): `joint_nde_targets`의 `item_seq`,
  `joint_cancel_repair`의 `rework_wo_seq`. 위치 인자는 설계서 순서 그대로다(작업지시 쪽이 위치 인자).
  `welder_log`의 `from`은 파이썬 예약어라 `from_`이다(정함).
- 행 묶음을 돌려주는 처리는 **dict**(목록이면 dict의 list)다. 키 이름은 6절의 컬럼 이름이다. 설계서가 출력의 키 이름을 정하지 않아 이 파일이
  정한 것은 docstring에 "(정함)"이라고 적었다. 키를 더하는 것만 한다(지우거나 이름을 바꾸지 않는다).
- 코드 칸은 7자리 코드값을 그대로 담고, 사람이 읽을 이름은 `…_name` 키를 더한다(`status` + `status_name`).
- **거절은 예외가 아니라 결과다**(7.10·7.11절): 상태를 바꾸는 `joint_set_inspected`·`joint_start_repair`·`joint_cancel_repair`는
  거절 때 `{"ok": False, "code": 거절 코드, "message": 문장}`을 돌려주고(정함), 성공이면 `{"ok": True, …}`다.
  부른 쪽(05·02)이 자기 트랜잭션을 되돌릴지 정한다. 거절이면 이 처리는 아무것도 바꾸지 않는다.
- 상태를 바꾸는 주인은 04 하나다: 이음 상태·보수·용접사 자격 상태(개요 4.4·4.6절). 다른 문서는 이 파일의 처리만 부른다.

## 상태

| 처리 | 상태 |
|---|---|
| `joint_count`, `joint_list`, `joint_get` | 구현함(읽기만) |
| `joint_nde_targets`, `joint_set_inspected`, `joint_lineage`, `weld_book_items` | 구현함(2026-12-09, 본문은 `insp_services`) |
| `joint_start_repair`, `joint_cancel_repair` | 구현함(2026-12-09, 본문은 `repair_services`) |
| `wo_weld_done` | 구현함(2026-12-09, 본문은 `weld_services`) |
| `welder_check`, `welder_log` | 구현함(본문은 `qual_services`) |
| `cons_available` | 구현함(본문은 `cons_services.cons_available`) |
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.db import current_session

from ..ht.models import HtCharge
from ..md.models import MdInspItem, MdWorker
from ..sy import services as _sy
from ..wo.services import wo_get
from .models import (
    WdJoint, WdJointNde, WdJointType, WdRepair, WdWeld, WdWeldPass, WdWelder, WdWps, WdWpsCombo, WdWpsLayer, WdWpsRev,
)

__all__ = [
    "welder_check", "joint_list", "joint_count", "joint_get", "joint_nde_targets", "joint_set_inspected", "joint_start_repair",
    "joint_cancel_repair", "wo_weld_done", "welder_log", "joint_lineage", "weld_book_items", "cons_available",
]


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _row(obj: Any) -> dict:
    """ORM 행 → dict(컬럼 이름이 키)."""
    return {c.key: getattr(obj, c.key) for c in obj.__mapper__.column_attrs}


def _name(code_cd: str | None, s: Session) -> str | None:
    return _sy.code_name(code_cd, session=s) if code_cd else None


# 열린 보수의 상태(7.11절 1: `대기`·`보수중`·`용접완료`)
OPEN_REPAIR = ("대기", "보수중", "용접완료")


# ================================================================ 판정·상태 전이 (본문은 weld_services·repair_services·insp_services)


def welder_check(worker_seq: int, weld_process: str, wps_no: str | None = None, d: date | datetime | None = None, *,
                 session: Session | None = None) -> dict:
    """용접사 자격 검사(9.3절 `welder_check(worker_seq, weld_process, wps_no, d)`, 7.4절). 상태를 바꾸지 않는다.

    입력: `worker_seq` = 01 작업자 키(04 안의 `welder_seq`가 아니다), `weld_process` = 용접프로세스 이름(4501: `GTAW` …)이나 코드값,
    `wps_no` = WPS 번호(없으면 None. 있으면 그 WPS의 유효 개정의 층·F번호·자세까지 대조), `d` = 기준 날짜(없으면 오늘, `clock`).

    출력(dict, 설계서 키): `result`(4503 이름: `유효`·`만료임박`·`만료`·`취소`·`자격없음`), `qual_no`(지배하는 WPQ 번호, 없으면 None. 정함),
    `expire_date`, `last_used_date`, `message`(7.4절 표의 문구 예: "GTAW 연속성 만료(2026-12-08, 마지막 사용 2026-06-08)").

    오류 때의 동작(정함): 예외를 내지 않는다. 용접사 미등록·정지, 계약기간 밖(01 `worker_active` 거짓), 알 수 없는 프로세스, WPS 번호 없음은 모두
    `result = 자격없음`과 그 이유를 `message`에 적어 돌려준다. 판정 계산(`qual_judge`)은 `WD.QUAL.DAILY`·POP 패스 저장과 같은 한 계산이다.

    부르는 문서: 02 배정 검사·`WO.DAILY`(02 7.8·7.11절), 03 실적 작업자 탭의 자격 표시.
    """
    from .qual_services import welder_check_impl

    return welder_check_impl(worker_seq, weld_process, wps_no, d, session=session)


def joint_nde_targets(wo_seq: int | None, insp_item_seq: int | None = None, stage: str | None = None, *,
                      item_seq: int | None = None, session: Session | None = None) -> list[dict]:
    """검사 대상 이음(9.3절 `joint_nde_targets(wo_seq | item_seq, insp_item_seq=None, stage=None)`, 7.10·7.12절).

    입력: `wo_seq` = 작업지시(검사 작업지시면 같은 생산계획의 용접 작업지시·재작업지시들의 이음) **또는** 키워드 `item_seq` = 품목
    (`wo_seq`를 None으로 두고 `item_seq=`를 준다. 정함). `insp_item_seq` = 01 `md_insp_item`(RT·UT·MT·PT·VT)으로 거르기, `stage` = 검사시점
    이름(`용접뒤`·`PWHT뒤`)이나 코드값(4508)으로 거르기. 둘 다 None이면 거르지 않는다.

    출력: 목록의 dict. 그 차수의 요구 행(`wd_joint_nde`) 중 `req_status`가 `대기`·`보류`이고 **그 차수 용접이 완료된 것**만.
    키(설계서 `[joint_seq, joint_no, repair_rev, 방법, 범위(%), 시점, req_status, welded_at, pwht_done]`의 이름을 정함):
    `joint_seq`, `joint_no`, `repair_rev`, `insp_item_seq`·`insp_item_cd`(방법), `extent_pct`(범위 %), `stage`·`stage_name`(시점),
    `req_status`·`req_status_name`, `welded_at`, `pwht_done`(bool: `pwht_done_at`이 있음). 더한 키(2026-12-09): `nde_seq`, `wo_seq`(이음의 R0 작업지시).
    무효 이음은 뺀다. 오류 때의 동작: 없는 작업지시·품목이면 빈 목록, `wo_seq`·`item_seq`가 둘 다 None이면 `ValueError`.

    부르는 문서: 05 검사 대상 목록, P70 `QI_NDE`의 `can_proc_done`, 05 ITP.
    """
    from .insp_services import joint_nde_targets_impl

    return joint_nde_targets_impl(wo_seq, insp_item_seq, stage, item_seq=item_seq, session=session)


def joint_set_inspected(joint_seq: int, insp: dict, verdict: str, *, session: Session | None = None) -> dict:
    """검사 결과를 이음에 반영한다(9.3절 `joint_set_inspected(joint_seq, insp, verdict)`, 7.10절). 상태를 바꾼다.

    입력: `joint_seq`, `insp` = `{insp_seq, insp_no, insp_item_seq(ERP 검사항목: RT 등), insp_date, repair_rev(기본: 이음의 지금 차수),
    stage(기본: PWHT가 반영됐으면 PWHT뒤, 아니면 용접뒤)}`, `verdict` = `합격`·`불합격`·`보류`·`면제`(이름).

    출력(정함: `ok`를 더했다): 성공 `{"ok": True, "joint_no", "from_status", "to_status", "repair_rev"}`(상태는 코드값 4504),
    거절 `{"ok": False, "code": "not_welded" | "void_joint" | "no_such_joint" | "repair_started"(더함), "message"}`. 거절은 예외가 아니다(05가 확정을 되돌릴지 정한다).
    성공 출력에 더한 키(2026-12-09): `from_status_name`, `to_status_name`, `nde_seq`, 그리고 앞 차수를 정정했고 뒤 차수 보수가 `대기`뿐일 때 `open_repair {repair_seq, repair_rev}`.
    `repair_rev`를 생략하면 지금 차수다(같은 `insp_seq`를 정정하는데 지금 차수에 그 판정이 없고 앞 차수에 있으면 그 차수).
    **앞 차수의 정정(정함, 12절)**: 이음 상태는 지금 차수의 판정으로만 정해지므로 앞 차수 정정은 요구 행·이력만 고치고 이음 상태를 바꾸지 않는다.
    뒤 차수 보수에 기록(결함 제거 확인·패스)이 있으면 `repair_started`로 거절하고 아무것도 바꾸지 않는다. 뒤 차수가 `대기`뿐이면 행을 고치고
    `open_repair`를 돌려주니, 05가 부적합 취소로 `joint_cancel_repair`를 불러 그 보수를 닫는다(취소가 이음 상태를 그 앞 차수의 판정으로 다시 계산한다). `verdict`가 4개 밖이면 `ValueError`(부른 쪽의 잘못).
    같은 `insp_seq`로 이미 반영된 요구 행이 있으면 그 행을 고친다(정정). 요구에 없던 방법이면 `is_extra` 행을 만든다.
    부른 쪽(05)의 트랜잭션 안에서 돌고 커밋하지 않는다. 이음 이력(`검사반영`)과 `last_insp_no`를 남긴다.

    부르는 문서: 05 검사 확정·정정 확정.
    """
    from .insp_services import joint_set_inspected_impl

    return joint_set_inspected_impl(joint_seq, insp, verdict, session=session)


def joint_start_repair(joint_seq: int, ncr_seq: int, ncr_no: str, rework_wo_seq: int, *, session: Session | None = None) -> dict:
    """불합격 이음에 보수 차수를 연다(9.3절 `joint_start_repair(joint_seq, ncr_seq, ncr_no, rework_wo_seq)`, 7.11절). 상태를 바꾼다.

    입력: 이음, 부적합(05 `ncr_seq`·`ncr_no`), 재작업지시(02 `wo_seq`. 02 `wo_get`으로 작업구분 `재작업`·원작업지시·생산계획을 대조한다).

    출력(정함: `ok`를 더했다): 성공 `{"ok": True, "repair_seq", "repair_rev", "over_limit"}`(차수 > `wd.repair_max`면 `over_limit` True),
    거절 `{"ok": False, "code": "void_joint" | "repair_open" | "wo_mismatch" | "no_such_joint"(더함), "message"}`. 거절이면 05가 자기 처리를 거절로 돌려
    02가 422 `ncr_state`로 답한다(02 7.4절). 부른 쪽(05 `ncr_rework_linked`)의 트랜잭션 안에서 돌고 커밋하지 않는다.
    한도 초과면 `WD-REPAIR-LIMIT`, 아니어도 `WD-REPAIR-OPEN`을 `nt_put`으로 넣는다(merge_key `NCR:{ncr_no}`).

    부르는 문서: 05 `ncr_rework_linked`(02 IF-MES-08 수신 안).
    """
    from .repair_services import joint_start_repair_impl

    return joint_start_repair_impl(joint_seq, ncr_seq, ncr_no, rework_wo_seq, session=session)


def joint_cancel_repair(repair_seq: int | None, reason: str, *, rework_wo_seq: int | None = None,
                        session: Session | None = None) -> dict:
    """보수를 취소한다(9.3절 `joint_cancel_repair(repair_seq | rework_wo_seq, reason)`, 7.11절). 상태를 바꾼다.

    입력: `repair_seq` **또는** 키워드 `rework_wo_seq`(그 재작업지시의 보수. `repair_seq=None, rework_wo_seq=…`로 부른다. 정함), `reason` = 사유.
    보수 기록(제거 확인·패스)이 없을 때만 보수를 `취소`하고 이음의 `repair_rev`를 앞 차수로 되돌리며 요구 행은 지우지 않고 무효로 표시한다.

    출력(정함): 성공 `{"ok": True, "canceled": 취소한 보수 수}`(취소할 보수가 없으면 0), 거절 `{"ok": False, "code": "repair_started", "message"}`
    (여러 보수 중 하나라도 기록이 있으면 아무것도 바꾸지 않는다).
    부른 쪽의 트랜잭션 안에서 돌고 커밋하지 않는다.

    부르는 문서: 05 처리유형 변경(특채·폐기, 05 7.12절), 02 재작업지시 취소 수신(02 7.3절).
    """
    from .repair_services import joint_cancel_repair_impl

    return joint_cancel_repair_impl(repair_seq, reason, rework_wo_seq=rework_wo_seq, session=session)


def wo_weld_done(wo_seq: int, *, session: Session | None = None) -> dict:
    """작업지시의 용접이 모두 끝났는지 판정한다(9.3절 `wo_weld_done(wo_seq)`, 7.12절). 읽기만.

    출력(dict, 설계서 키): `done`(bool), `welded`(용접이 끝난 이음 수), `total`(대상 이음 수), `pending_joints`(용접이 끝나지 않은 이음번호,
    최대 20개이고 넘으면 마지막 칸이 "외 n개"), `message`(03 종료 확인 창이 그대로 보일 문구: "용접 안 된 이음 n개: HPEV-CW-031 …").
    대상 이음과 `done` 조건은 `joint_list`와 같고 7.12절 표를 따른다(일람표 `작성`이면 거짓 "이음 일람표 확정 전", 대상 0이면
    환경설정 `wd.done_without_joints`). 진행 중 패스가 있는 이음은 끝나지 않은 것이다.
    오류 때의 동작: 없는 작업지시는 `{"done": False, "welded": 0, "total": 0, "pending_joints": [], "message": "작업지시 없음"}`(정함).

    부르는 문서: 03 공정완료 판정(03 7.6절), 05 공정 이동표, 06 현황.
    """
    from .weld_services import wo_weld_done_impl

    return wo_weld_done_impl(wo_seq, session=session)


def welder_log(worker_seq: int, process: str | None = None, from_: date | None = None, to: date | None = None, *,
               session: Session | None = None) -> dict:
    """용접사의 스탬프·자격 상태·연속성 기록(9.3절 `welder_log(worker_seq, process=None, from=None, to=None)`). 읽기만.
    `from`은 파이썬 예약어라 `from_`이다.

    입력: 01 `worker_seq`, 프로세스(이름·코드값, 없으면 전부), 기간(사용일 기준, 없으면 전부).
    출력(설계서 키): `{stamp, states: [{process, state, last_used_date, expire_date, gov_wpq_no}],
    logs: [{used_date, process, src_kind, pass_count, joint_nos, wo_nos, approval}]}`(정정된 행은 뺀다. 이름은 6절 컬럼 이름에서 정함).
    오류 때의 동작: 용접사가 아닌 작업자는 `{"stamp": None, "states": [], "logs": []}`(정함).

    부르는 문서: 03 실적 작업자 탭의 스탬프·자격 표시, 05 부적합 원인, 06 데이터북(용접사별 WPQ).
    """
    from .qual_services import welder_log_impl

    return welder_log_impl(worker_seq, process, from_, to, session=session)


def joint_lineage(joint_seq: int, *, session: Session | None = None) -> dict | None:
    """이음의 계보(9.3절 `joint_lineage(joint_seq)`). 읽기만.

    출력(설계서 키): `{joint, base: [모재 A·B: {kind, no, item, lot_no, heat_no, cert_bundle}](03 `mt_piece_get`·`mt_tag_get`에서),
    revs: [차수별 {repair_rev, passes: [{stamp, worker_seq, process, wps_no, wps_rev, pqr_no, tag: {tag_no, lot_no, heat_no}, at, result_no}]}],
    nde: [검사 요구·결과], repairs: [{repair_rev, ncr_no, …}], pwht: {charge_no, judge_date} | None}`(최상위 키 이름은 정함).
    없는 이음이면 None.

    부르는 문서: 06 계보 색인·정·역추적.
    """
    from .insp_services import joint_lineage_impl

    return joint_lineage_impl(joint_seq, session=session)


def weld_book_items(item_seq: int | str, *, session: Session | None = None) -> dict:
    """데이터북에 들어갈 용접 자료(9.3절 `weld_book_items(item_seq | unit_no)`). 읽기만.

    입력: `int` = 품목 키, `str` = 호기번호(`unit_no`).
    출력(설계서 키): `{weld_maps: [{wo, map_file(04-18 PDF, 06이 부를 때 만든다), figure_bundle}], wps: [{wps_no, rev, bundle}],
    pqr: [{pqr_no, bundle}], wpq: [{welder, wpq_no, bundle}](그 품목을 용접한 사람만), repairs: [{joint_no, repair_rev, ncr_no, record}],
    pwht: [{charge_no, judge, chart_bundle}], missing: [{kind, ref, reason}]}`(항목 이름은 정함, `missing`은 2026-12-09에 더함). 묶음은 01 `attach_get`으로 열고
    06이 `attach_retain`으로 보존을 늘린다.
    오류 때의 동작: 이음이 없으면 모든 목록이 빈 dict(`missing`도 빈 목록). 일람표 PDF·PWHT 자료를 못 만들면(설계된 거절 `AppError`) 그 항목을 빈 값으로 두고
    `missing`에 `{kind: "weld_map" | "pwht", ref: 작업지시번호·호기(품목), reason}`을 담아 06 `book_check`가 미비로 잡게 한다(조용히 누락하지 않는다).
    그 밖의 예기치 않은 예외는 삼키지 않고 그대로 올린다.

    부르는 문서: 06 데이터북 조립(B-4-4의 5·6·8·11).
    """
    from .insp_services import weld_book_items_impl

    return weld_book_items_impl(item_seq, session=session)


def cons_available(tag_seq: int, *, session: Session | None = None) -> dict:
    """용접재료 식별표의 불출 가능 판정(9.3절 `cons_available(tag_seq)`, 7.7절). 읽기만.

    입력: 03 식별표 키(`mt_idtag`). 출력(설계서 키): `{qty, ok, reasons}` — `qty` = 식별표 수량 − Σ불출 + Σ반납(불출 가능 수량),
    `ok` = 7.7절 판정 1~5를 모두 통과, `reasons` = 막는 사유 문장 목록("용접재료 기준 없음 — 04-07", "Lot 대조 전(03)", "출고취소된 Lot",
    "건조 안 됨", "남은 양 없음" …). 식별표가 없으면 `{"qty": 0, "ok": False, "reasons": ["식별표 없음"]}`(정함).

    부르는 문서: 03-07 [04 불출 현황] 탭(03 5.19절), 04의 불출(04-08·P04-06).
    """
    from .cons_services import cons_available as _cons_available  # 본문은 cons_services(2026-12-09 구현). 순환을 피해 안에서 가져온다

    return _cons_available(tag_seq, session=session)


# ================================================================ 조회 (구현함)


def joint_count(item_seq: int, *, session: Session | None = None) -> int:
    """품목의 **무효 아닌 이음 수**(9.3절 `joint_count(item_seq)`). 읽기만. 부르는 문서: 01-15 품목 약호 변경 막기(01 9.6절).
    이음이 없으면 0."""
    s = _s(session)
    return int(s.scalar(select(func.count()).select_from(WdJoint).where(WdJoint.item_seq == item_seq, WdJoint.is_void == False)) or 0)  # noqa: E712


def _wps_cols(s: Session, wps_rev_seq: int | None, combo_seq: int | None) -> dict:
    rev = s.get(WdWpsRev, wps_rev_seq) if wps_rev_seq else None
    wps = s.get(WdWps, rev.wps_seq) if rev else None
    combo = s.get(WdWpsCombo, combo_seq) if combo_seq else None
    procs: list[str] = []
    if rev is not None:
        for layer in s.scalars(select(WdWpsLayer).where(WdWpsLayer.wps_rev_seq == rev.wps_rev_seq).order_by(WdWpsLayer.sort_no)):
            n = _name(layer.process, s)
            if n and n not in procs:
                procs.append(n)
    return {"wps_no": wps.wps_no if wps else None, "wps_rev": rev.rev_no if rev else None, "weld_processes": procs,
            "combo_no": combo.combo_no if combo else None, "f_no": combo.f_no if combo else None}


def joint_list(wo_seq: int, *, session: Session | None = None) -> list[dict]:
    """작업지시의 대상 이음(9.3절 `joint_list(wo_seq)`, 7.12절). 읽기만. 무효 이음은 뺀다. 이음번호 순.

    - 작업지시의 작업구분이 `재작업`이면: 그 작업지시를 `rework_wo_seq`로 가진 보수(`취소` 제외)의 이음. WPS는 **보수 WPS**·보수 조합,
      `repair_rev`는 **그 보수의 차수**다.
    - 아니면: `wo_seq`가 그 작업지시인 이음. WPS는 이음의 WPS 개정, `repair_rev`는 이음의 지금 차수(정함).

    출력: 목록의 dict. 설계서 키 `joint_seq`, `joint_no`, `jt_abbr`(이음유형 약호), `wps_no`, `wps_rev`, `weld_processes`(그 WPS 개정의 층 프로세스 이름,
    가용접 포함, 중복 없이, 층 순서), `status`(4504 코드값), `repair_rev`, `combo_no`, `f_no`. 더한 키(정함): `jt_name`, `status_name`.
    없는 작업지시면 빈 목록.

    부르는 문서: 02 배정 검사(프로세스·WPS를 모아 `welder_check`), 05 검사 대상, 03 ⑤ 진척.
    """
    s = _s(session)
    wo = wo_get(wo_seq, session=s)
    if wo is None:
        return []
    rows: list[tuple[WdJoint, int | None, int | None, int]] = []
    if wo.get("work_kind_name") == "재작업":
        canceled = _sy.code("4510", "취소", session=s)
        q = (select(WdJoint, WdRepair).join(WdRepair, WdRepair.joint_seq == WdJoint.joint_seq)
             .where(WdRepair.rework_wo_seq == wo["wo_seq"], WdRepair.status != canceled, WdJoint.is_void == False))  # noqa: E712
        for j, r in s.execute(q):
            rows.append((j, r.repair_wps_rev_seq, r.repair_combo_seq, r.repair_rev))
    else:
        q = select(WdJoint).where(WdJoint.wo_seq == wo["wo_seq"], WdJoint.is_void == False)  # noqa: E712
        for j in s.scalars(q):
            rows.append((j, j.wps_rev_seq, j.combo_seq, j.repair_rev))
    out = []
    for j, wps_rev_seq, combo_seq, rev in sorted(rows, key=lambda t: t[0].joint_no):
        jt = s.get(WdJointType, j.jt_seq)
        out.append({"joint_seq": j.joint_seq, "joint_no": j.joint_no, "jt_abbr": jt.jt_abbr if jt else None,
                    "jt_name": jt.jt_name if jt else None, **_wps_cols(s, wps_rev_seq, combo_seq), "status": j.status,
                    "status_name": _name(j.status, s), "repair_rev": rev})
    return out


def joint_get(joint_seq: int | str, *, session: Session | None = None) -> dict | None:
    """이음 하나와 딸린 정보(9.3절 `joint_get(joint_seq | joint_no)`). 읽기만. `int` = `joint_seq`, `str` = 이음번호. 없으면 None.

    출력(dict). 설계서가 적은 묶음 이름을 키로 한다(안쪽 키는 6절 컬럼 이름. 정함):

    - `wd_joint`의 모든 컬럼(`joint_seq`, `joint_no`, `status`, `repair_rev`, `is_void`, `wo_seq`, `item_seq`, `thk_mm` …)과
      `status_name`, `jt_abbr`·`jt_name`·`weld_form`(이음유형 약호·이름·용접 형태. 예 `CW`·`원주 용접부`).
    - `works`: 차수별 작업지시 `[{repair_rev, wo_seq, erp_wo_no, kind}]` — R0 = 이음의 용접 작업지시(`kind` "용접"), Rn = 그 차수 보수의
      재작업지시(`kind` "재작업", 취소된 보수 제외).
    - `nde`: 차수별 검사 요구 `[{nde_seq, repair_rev, insp_item_seq, insp_item_cd, extent_pct, stage, stage_name, req_status, req_status_name,
      insp_no, judged_at, is_extra}]`(차수, 요구 순).
    - `welders`: 차수별 용접사 `[{repair_rev, welder_seq, worker_seq, stamp_no, worker_name}]`(취소 아닌 패스에서, 차수당 중복 없이).
    - `wps`: `{wps_no, rev_no, title, status}` 또는 None, `combo`: `wd_wps_combo` 행 dict 또는 None.
    - `base_a`·`base_b`: 모재 `{kind, kind_name, seq, no, heat, p_no}`(03 `3515` 구분).
    - `open_repair`: 열린 보수(상태 `대기`·`보수중`·`용접완료`)의 `wd_repair` 행 dict 또는 None(`status_name` 포함).
    - `pwht`: `{charge_seq, charge_no, charge_status_name, judge_name, done_at}` 또는 None(이음의 `pwht_charge_seq`가 없으면).

    부르는 문서: 05 검사 입력·부적합의 결함 작업지시·IF-MES-07 대상 글(`jt_name` + 이음번호, 개요 C5), 06 P06-01·데이터북 점검.
    """
    s = _s(session)
    if joint_seq is None or isinstance(joint_seq, bool):
        return None
    j = (s.get(WdJoint, joint_seq) if isinstance(joint_seq, int)
         else s.scalars(select(WdJoint).where(WdJoint.joint_no == joint_seq)).first())
    if j is None:
        return None
    out = _row(j)
    jt = s.get(WdJointType, j.jt_seq)
    out.update(status_name=_name(j.status, s), jt_abbr=jt.jt_abbr if jt else None, jt_name=jt.jt_name if jt else None,
               weld_form=jt.weld_form if jt else None)

    canceled = _sy.code("4510", "취소", session=s)
    repairs = list(s.scalars(select(WdRepair).where(WdRepair.joint_seq == j.joint_seq).order_by(WdRepair.repair_rev)))
    works = []
    w0 = wo_get(j.wo_seq, session=s)
    works.append({"repair_rev": 0, "wo_seq": j.wo_seq, "erp_wo_no": w0["erp_wo_no"] if w0 else None, "kind": "용접"})
    for r in repairs:
        if r.status == canceled:
            continue
        rw = wo_get(r.rework_wo_seq, session=s)
        works.append({"repair_rev": r.repair_rev, "wo_seq": r.rework_wo_seq, "erp_wo_no": rw["erp_wo_no"] if rw else None,
                      "kind": "재작업"})
    out["works"] = works

    nde = []
    for n in s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq).order_by(WdJointNde.repair_rev, WdJointNde.nde_seq)):
        item = s.get(MdInspItem, n.insp_item_seq)
        nde.append({"nde_seq": n.nde_seq, "repair_rev": n.repair_rev, "insp_item_seq": n.insp_item_seq,
                    "insp_item_cd": item.insp_item_cd if item else None, "extent_pct": n.extent_pct, "stage": n.stage,
                    "stage_name": _name(n.stage, s), "req_status": n.req_status, "req_status_name": _name(n.req_status, s),
                    "insp_no": n.insp_no, "judged_at": n.judged_at, "is_extra": n.is_extra})
    out["nde"] = nde

    seen: set[tuple[int, int]] = set()
    welders = []
    q = (select(WdWeld.repair_rev, WdWeldPass.welder_seq)
         .join(WdWeldPass, WdWeldPass.weld_seq == WdWeld.weld_seq)
         .where(WdWeld.joint_seq == j.joint_seq, WdWeld.status != _sy.code("4522", "취소", session=s),
                WdWeldPass.status != _sy.code("4523", "취소", session=s)).order_by(WdWeld.repair_rev, WdWeldPass.pass_no))
    for rev, wseq in s.execute(q):
        if (rev, wseq) in seen:
            continue
        seen.add((rev, wseq))
        wd = s.get(WdWelder, wseq)
        wk = s.get(MdWorker, wd.worker_seq) if wd else None
        welders.append({"repair_rev": rev, "welder_seq": wseq, "worker_seq": wd.worker_seq if wd else None,
                        "stamp_no": wd.stamp_no if wd else None, "worker_name": wk.worker_name if wk else None})
    out["welders"] = welders

    rev = s.get(WdWpsRev, j.wps_rev_seq) if j.wps_rev_seq else None
    wps = s.get(WdWps, rev.wps_seq) if rev else None
    out["wps"] = ({"wps_no": wps.wps_no, "rev_no": rev.rev_no, "title": wps.title, "status": rev.status} if rev and wps else None)
    combo = s.get(WdWpsCombo, j.combo_seq) if j.combo_seq else None
    out["combo"] = _row(combo) if combo else None
    for side in ("a", "b"):
        kind = getattr(j, f"base_{side}_kind")
        out[f"base_{side}"] = {"kind": kind, "kind_name": _name(kind, s), "seq": getattr(j, f"base_{side}_seq"),
                               "no": getattr(j, f"base_{side}_no"), "heat": getattr(j, f"base_{side}_heat"),
                               "p_no": getattr(j, f"base_{side}_p_no")}
    open_codes = {_sy.code("4510", n, session=s) for n in OPEN_REPAIR}
    opened = next((r for r in repairs if r.status in open_codes), None)
    out["open_repair"] = {**_row(opened), "status_name": _name(opened.status, s)} if opened else None
    ch = s.get(HtCharge, j.pwht_charge_seq) if j.pwht_charge_seq else None
    out["pwht"] = ({"charge_seq": ch.charge_seq, "charge_no": ch.charge_no, "charge_status_name": _name(ch.status, s),
                    "judge_name": _name(ch.judge, s), "done_at": j.pwht_done_at} if ch else None)
    return out
