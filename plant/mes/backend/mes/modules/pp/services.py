"""03 POP 실적(pp)이 다른 문서에 주는 처리 — MES 03 9.9절 "다른 문서에 주는 처리" 중 `result_exists`·`pp_*`·`@pop_panel`.
자재 쪽(`mt_*`, `prod_lot_of`, `mt_scan_resolve`)은 `mes/modules/mt/services.py`가 준다. 9.9절 표가 원본이고 개요 7.1절의 03 행은 옮긴 것이다.

02·04·05·06은 `from mes.modules.pp.services import …`로 가져온다(`mes.core`가 아니다). 이 파일은 `mes.core`를 import하지 않는다.

## 규약

- 세션: 모든 처리가 키워드 인자 `session=`을 받고, 없으면 `plant_common.db.current_session()`을 쓴다. 커밋하지 않는다(`mes/core.py` 머리말).
- `int | str`인 인자는 `int`면 키, `str`이면 번호로 찾는다. 찾지 못하면 예외 없이 `None`.
- 묶음을 돌려주는 처리는 dict(목록이면 dict의 list), 키 이름은 6절 컬럼 이름이다. 설계서가 키 이름을 정하지 않아 이 파일이 정한 것은
  docstring에 "(정함)"이라고 적었다. 코드 칸은 7자리 코드값을 담고 이름은 `…_name` 키를 더한다.
- 거절은 `PpReject(code, message)` 예외로 낸다(`pp_save_result`의 `not_open`·`cannot_start`·`stopped`·`proc_done_blocked`·`linked_records`·
  `worker_busy`·`time_invalid`). 거절하면 부른 쪽 트랜잭션에서 아무것도 남기지 않는다(7.7절).

## 패널 등록(`@pop_panel`, 5.2절)

⑥ 작업조건·⑦ 품질검사 자리에 끼우는 패널(04 `WD_WELD`·`HT_PWHT`, 05 `QI_POINT`·`QI_NDE`·`QI_HYDRO`, 03 `PP_CUT`)을 등록하는 장식자다.
등록부는 `PANELS`(패널코드 → `PanelSpec`). 장식 대상은 `state`·`on_close`·`linked_count` 세 호출 가능한 것을 가진 객체다
(모듈, 클래스(정적 메서드), 인스턴스 어느 것이든). 셋 중 하나라도 없으면 `TypeError`, 같은 패널코드를 다른 곳에서 다시 등록하면 `ValueError`.

```python
@pop_panel("WD_WELD", "작업조건", "04")
class WeldPanel:
    @staticmethod
    def state(ctx: dict) -> dict: ...
    @staticmethod
    def on_close(ctx: dict) -> dict | None: ...
    @staticmethod
    def linked_count(result_seq: int) -> int: ...
```

틀(POP 메인)이 패널을 부르는 규약(5.2절):

- `state(ctx)`: 틀이 화면 열기·작업지시 바뀜·실적 시작·종료·정지·정지 해제·`panel:changed`·종료 확인 창 때 부른다(화면 요청 한 번에 ⑥·⑦ 각 한 번,
  저장 때 다시 — 저장 때 값이 최종).
  - 입력 `ctx` = {`plant_seq`, `crew_seq`, `term_seq`, `worker_seq`(로그인), `wo`: 02 `wo_get`의 결과, `result`: 열린 실적 {`result_seq`,
    `result_no`, `status`, `start_at`, `workers[{worker_seq, role, from_at, to_at}]`, `paused`(정지 중)} 또는 None, `work_date`,
    `shift_kind`, `now`}.
  - 출력 = {`can_save`: 패널 안 기록을 저장할 수 있는지, `can_proc_done`: 이 작업지시의 공정완료를 허락하는지, `block_codes[]`·`messages[]`: 막는 사유
    (코드는 패널 접두어 `PP_`·`WD_`·`HT_`·`QI_`를 붙인 문자열, 틀은 `messages[]`를 그대로 보인다), `progress`: {done, total, label}(예 60, 60, "이음"),
    `pending_input`: 패널 안에 저장하지 않은 입력이 있는지, `selection`: 패널에서 지금 고른 대상 {`targets[]`(구분, 번호, 차수, 용접사 등),
    `insp_seq`(그 대상의 검사, 없으면 None)} 또는 None}.
  - 틀이 먼저 막는 것: 열린 실적이 없음, 정지 중, 작업지시가 시작 불가(`wo_can_start`가 거짓)면 틀이 `can_save = False`를 덮어쓴다(패널이 다시 검사할 필요 없음).
    05 `QI_POINT`의 순회검사는 패널 안에서 따로 허락한다.
  - 틀은 ⑥·⑦ 모든 패널의 `can_proc_done`을 모아 하나라도 거짓이면 공정완료를 켜지 못하게 한다. 용접 공정(02 `wo.weld_proc_cds`)은 ⑥ 패널이 꺼져 있어도
    틀이 04 `wo_weld_done(wo_seq)`를 직접 부른다. [부적합관리]를 누르면 ⑥ 패널의 `selection`을 05 `ncr_create`의 `targets[]`·`found_insp_seq`로 넘긴다.
- `on_close(ctx)`: 실적 종료·자동 종료·강제 종료의 저장 트랜잭션 안에서 틀이 부른다(`ctx`는 `state`와 같은 모양). 패널은 그 실적에 묶인 미완 기록을 마무리한다
  (예 04: 진행 중 패스 기록의 종료 시각). 정상 종료에서 `{"block": True, "messages": […]}`를 돌려주면 종료를 막는다(`messages`는 정함). 자동·강제 종료에서는 막을 수
  없고 경고만 남긴다. 막지 않으면 None 또는 `{"block": False}`.
- `linked_count(result_seq)`: 그 실적에 묶인 패널 기록 수(용접 기록, 검사 기록, 절단 등). 실적 취소·시작취소 전에 틀이 부른다. 0보다 크면 취소를 막는다(`linked_records`).
- 패널 기록은 저장할 때 `pp_open_result(wo_seq, worker_seq, term_seq)`로 열린 실적을 받아 기록에 `result_seq`를 함께 저장한다(개요 7.2절).
- 서버가 뜰 때 `pp_panel_map`의 패널코드가 `@pop_panel`로 등록됐는지 본다(7.19절, `check_panel_registry`, `create_app` 끝에서 부른다). 없으면 그 행을 쓰지 않고 시스템 기록(로그 경고)에 남긴다.

## 상태

| 처리 | 상태 |
|---|---|
| `result_exists`, `pp_result_get`, `pp_results_of_wo`, `@pop_panel`(+ `PANELS`, `PanelSpec`, `get_panel`) | 구현함 |
| `pp_force_close`, `pp_save_result`, `pp_open_result`, `pp_day_summary` | 구현함(2026-12-09, 본문은 `pp/result_services.py`) |
| `pp_require_open`(04·05 편의, 정함) | 구현함 |
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.db import current_session

from ..md.models import MdWorker
from ..sy import services as _sy
from ..wo.models import WoWorkorder
from .models import PpResult, PpResultWorker, PpStop
from .result_services import PpReject  # 거절 예외는 본문(result_services)과 같은 클래스다

__all__ = [
    "PpReject", "PanelSpec", "PANELS", "PANEL_SLOTS", "pop_panel", "get_panel", "check_panel_registry", "result_exists", "pp_force_close",
    "pp_save_result", "pp_open_result", "pp_require_open", "pp_result_get", "pp_results_of_wo", "pp_day_summary",
]


log = logging.getLogger("mes.pp")


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _row(obj: Any) -> dict:
    return {c.key: getattr(obj, c.key) for c in obj.__mapper__.column_attrs}


def _name(code_cd: str | None, s: Session) -> str | None:
    return _sy.code_name(code_cd, session=s) if code_cd else None


# ================================================================ @pop_panel (5.2절)

PANEL_SLOTS = ("작업조건", "품질검사")  # 3508 패널자리
_PANEL_FNS = ("state", "on_close", "linked_count")


@dataclass(frozen=True)
class PanelSpec:
    """등록된 패널 하나. `state`·`on_close`·`linked_count`는 5.2절의 세 처리다."""

    panel_cd: str
    slot: str  # `작업조건` | `품질검사` (3508 이름)
    owner_doc: str  # 패널을 만드는 문서(`03`·`04`·`05`)
    state: Callable[[dict], dict]
    on_close: Callable[[dict], dict | None]
    linked_count: Callable[[int], int]
    impl: Any  # 장식한 대상(같은 곳의 다시 등록을 가려내는 데 쓴다)


PANELS: dict[str, PanelSpec] = {}


def _ident(obj: Any) -> tuple:
    return (getattr(obj, "__module__", None), getattr(obj, "__qualname__", getattr(obj, "__name__", repr(obj))))


def pop_panel(panel_cd: str, slot: str, owner_doc: str):
    """패널 등록 장식자(9.9절 `@pop_panel(panel_cd, slot, owner_doc)`). 위 머리말의 규약을 따른다.

    `slot`은 `작업조건`·`품질검사`(3508 이름) 또는 그 코드값. 장식한 대상을 그대로 돌려준다.
    """
    slot_name = slot if slot in PANEL_SLOTS else {"3508001": "작업조건", "3508002": "품질검사"}.get(slot)
    if slot_name is None:
        raise ValueError(f"패널 자리는 {' · '.join(PANEL_SLOTS)} 중 하나입니다: {slot!r}")

    def deco(target):
        fns = {n: getattr(target, n, None) for n in _PANEL_FNS}
        missing = [n for n, f in fns.items() if not callable(f)]
        if missing:
            raise TypeError(f"패널 {panel_cd}: {', '.join(missing)} 처리가 없습니다.")
        old = PANELS.get(panel_cd)
        if old is not None and _ident(old.impl) != _ident(target):
            raise ValueError(f"패널 '{panel_cd}'이 이미 등록되어 있습니다({_ident(old.impl)[0]}).")
        PANELS[panel_cd] = PanelSpec(panel_cd, slot_name, owner_doc, fns["state"], fns["on_close"], fns["linked_count"], target)
        return target

    return deco


def get_panel(panel_cd: str) -> PanelSpec | None:
    """등록된 패널. 없으면 None(POP에서는 빈 카드, 7.19절)."""
    return PANELS.get(panel_cd)


def check_panel_registry(database: Any = None, *, session: Session | None = None) -> list[dict]:
    """서버가 뜰 때의 점검(7.19절 "등록 확인"): 사용 중인 `pp_panel_map` 행의 패널코드가 `@pop_panel`로 등록됐는지 본다.
    등록되지 않은 행마다 시스템 기록(로그 경고, 로거 `mes.pp`)을 남기고 돌려준다. 그 행은 쓰지 않는다(POP에서는 빈 카드 "패널 준비 중").
    서버는 막지 않는다: 아직 만들지 않은 패널코드가 있어도 뜨고, DB가 아직 없거나 읽을 수 없어도(첫 기동 전) 조용히 넘어간다.

    `database`(`session()` 문맥을 가진 DB)나 `session` 중 하나를 준다. 출력 `[{map_seq, plant_seq, proc_seq, panel_cd, owner_doc}]`.
    """
    from .models import PpPanelMap

    def _scan(s: Session) -> list[dict]:
        rows = s.scalars(select(PpPanelMap).where(PpPanelMap.use_yn == True).order_by(PpPanelMap.map_seq))  # noqa: E712
        return [{"map_seq": m.map_seq, "plant_seq": m.plant_seq, "proc_seq": m.proc_seq, "panel_cd": m.panel_cd, "owner_doc": m.owner_doc}
                for m in rows if m.panel_cd not in PANELS]

    try:
        if session is not None:
            missing = _scan(session)
        elif database is not None:
            with database.session() as s:
                missing = _scan(s)
        else:
            missing = _scan(current_session())
    except Exception:  # noqa: BLE001  테이블이 아직 없는 첫 기동 등. 점검이 서버를 멈추지 않는다
        log.debug("패널 등록 점검을 하지 못했습니다(DB가 아직 준비되지 않음)", exc_info=True)
        return []
    for m in missing:
        log.warning("패널 미등록: pp_panel_map #%s 공정 %s의 패널코드 %s(담당 %s)가 @pop_panel로 등록되지 않았습니다. 이 행은 쓰지 않습니다(POP는 빈 카드).",
                    m["map_seq"], m["proc_seq"], m["panel_cd"], m["owner_doc"])
    return missing


# ================================================================ 조회 (구현함)


def result_exists(wo_seq: int, *, session: Session | None = None) -> dict:
    """작업지시에 실적이 있는가(9.9절 `result_exists(wo_seq)`). **취소되지 않은 실적**(작업중·종료, 수량 0 포함)을 센다.

    출력: `{exists: bool, count: int, has_proc_done: bool, last_result_no: str | None, last_work_date: date | None}`.
    `has_proc_done`은 공정완료가 켜진(`is_proc_done`) **종료** 실적이 있는지. 마지막 실적은 시작 시각이 가장 늦은 것.

    부르는 문서: 02 취소 거부(02 7.3절), 완료되돌림의 상태(02 7.2절), 시작취소 판정(02 7.5절).
    """
    s = _s(session)
    canceled = _sy.code("3501", "취소", session=s)
    done = _sy.code("3501", "종료", session=s)
    rows = list(s.scalars(select(PpResult).where(PpResult.wo_seq == wo_seq, PpResult.status != canceled)
                          .order_by(PpResult.start_at, PpResult.result_seq)))
    last = rows[-1] if rows else None
    return {"exists": bool(rows), "count": len(rows),
            "has_proc_done": any(r.status == done and r.is_proc_done for r in rows),
            "last_result_no": last.result_no if last else None, "last_work_date": last.work_date if last else None}


def pp_result_get(result_seq: int | str, *, session: Session | None = None) -> dict | None:
    """실적 하나(9.9절 `pp_result_get(result_seq | result_no)`). `int` = `result_seq`, `str` = 실적번호. 없으면 None.

    출력(dict): `pp_result`의 모든 컬럼(`result_seq`, `result_no`, `wo_seq`, `plan_seq`, `status`, `close_kind`, `start_at`, `end_at`, `work_date`,
    `shift_kind`, `prod_qty`, `good_qty`, `bad_qty`, `is_proc_done`, `lot_no` …) + `status_name`, `close_kind_name`, `erp_wo_no`(작업지시번호, 정함) +
    - `workers`: 작업자 행 목록(`pp_result_worker` 컬럼 + `emp_no`, `worker_name`, `role_name`, 정함. 줄 번호 `serl` 순)
    - `stops`: 정지 행 목록(`pp_stop` 컬럼 + `stop_reason_name`, 정함. 시작 시각 순)

    부르는 문서: 04 용접 기록 화면, 05 검사 기록 화면, 06 데이터북.
    """
    s = _s(session)
    if isinstance(result_seq, str):
        r = s.scalars(select(PpResult).where(PpResult.result_no == result_seq)).first()
    else:
        r = s.get(PpResult, result_seq) if result_seq is not None and not isinstance(result_seq, bool) else None
    if r is None:
        return None
    out = _row(r)
    wo = s.get(WoWorkorder, r.wo_seq)
    out.update(status_name=_name(r.status, s), close_kind_name=_name(r.close_kind, s), erp_wo_no=wo.erp_wo_no if wo else None)
    workers = []
    for w in s.scalars(select(PpResultWorker).where(PpResultWorker.result_seq == r.result_seq).order_by(PpResultWorker.serl)):
        d = _row(w)
        m = s.get(MdWorker, w.worker_seq)
        d.update(emp_no=m.emp_no if m else None, worker_name=m.worker_name if m else None, role_name=_name(w.role, s))
        workers.append(d)
    stops = []
    for p in s.scalars(select(PpStop).where(PpStop.result_seq == r.result_seq).order_by(PpStop.from_at, PpStop.stop_seq)):
        d = _row(p)
        d.update(stop_reason_name=_name(p.stop_reason, s))
        stops.append(d)
    out.update(workers=workers, stops=stops)
    return out


def pp_results_of_wo(wo_seq: int, *, session: Session | None = None) -> list[dict]:
    """작업지시의 실적 목록(9.9절 `pp_results_of_wo(wo_seq)`). **취소된 실적도 넣는다**(상태로 가린다). 시작 시각 순. 없으면 빈 목록.

    출력: 목록의 dict, 키(정함): `result_seq`, `result_no`, `status`, `status_name`, `work_date`, `start_at`, `end_at`, `worker_cnt`(인원),
    `labor_hr`(공수), `prod_qty`, `good_qty`, `bad_qty`(수량), `is_proc_done`(공정완료).

    부르는 문서: 05 공정 이동표, 06 계보·현황.
    """
    s = _s(session)
    return [{"result_seq": r.result_seq, "result_no": r.result_no, "status": r.status, "status_name": _name(r.status, s),
             "work_date": r.work_date, "start_at": r.start_at, "end_at": r.end_at, "worker_cnt": r.worker_cnt,
             "labor_hr": r.labor_hr, "prod_qty": r.prod_qty, "good_qty": r.good_qty, "bad_qty": r.bad_qty,
             "is_proc_done": r.is_proc_done}
            for r in s.scalars(select(PpResult).where(PpResult.wo_seq == wo_seq).order_by(PpResult.start_at, PpResult.result_seq))]


# ================================================================ 실적 처리 (본문은 result_services)


def pp_force_close(wo_seq: int, at: datetime, reason: str, *, session: Session | None = None) -> int:
    """작업지시의 열린 실적을 강제로 닫는다(9.9절 `pp_force_close(wo_seq, at, reason)`, 7.9절).

    - `at` = 종료 시각(시작보다 이르면 시작), `reason` = 사유(실적 비고·`강제종료` 이력에 남는다).
    - 상태 `작업중`인 실적을 종료구분 `강제종료`, 수량 0, 공정완료 없음, 작업시간·공수만으로 닫는다. 패널 `on_close`는 경고만.
      IF-MES-03(종료구분 `강제종료`)·04·06을 쌓고 `PP-FORCE-CLOSED`(반장, 작업반 POP 띠, merge_key `WO:{작업지시번호}`)를 넣는다.
      작업지시 상태는 바꾸지 않는다(4.4절). 부른 쪽 트랜잭션 안에서 돈다(커밋하지 않는다).
    - 출력: 닫은 실적 수(int). 열린 실적이 없으면 0.

    부르는 문서: 02 IF-MES-02 중단 수신(02 7.3절). 근거: 03 7.9절, 9.9절.
    """
    from . import result_services as rs

    return rs.force_close_wo(_s(session), wo_seq, at, reason)


def pp_save_result(op: str, ctx: dict, data: dict, *, session: Session | None = None) -> dict:
    """실적을 만들고 바꾸는 유일한 길(9.9절 `pp_save_result(op, ctx, data)`, 7.2·7.7·7.8·7.9절).

    - `op`: `시작`·`종료`·`정정`·`취소`·`시작취소`·`추가`·`자동종료`·`강제종료`.
    - `ctx` = 설계서의 {경로, 작업자, 사용자, 단말}. 키(정함): `src_kind`(`POP`·`관리화면`·`배치`·`수신`), `worker_seq`, `user_seq`, `term_seq`,
      `crew_seq`(단말의 작업반), `principal`(관리 화면의 `Principal`), `confirm_worker_seq`(반장 확인 토큰으로 확인한 반장).
    - `data` = 값. 키는 `pp_result` 컬럼 이름(정함). 동작별: 시작 `{wo_seq, workers[{worker_seq|emp_no, role?}], rep_worker_seq?, prod_lot_seq?,
      confirm_overtime?, confirm_move?}`, 종료 `{result_seq, end_at?, good_qty?, bad_qty?, defect_type_seq|defect_type_cd?, is_proc_done?,
      worked_break?, remark?}`, 정정 `{result_seq, reason★, start_at?, end_at?, worked_break?, workers[{worker_seq|emp_no, role, from_at, to_at,
      is_rep}]?, stops[{stop_reason, from_at, to_at, memo}]?, good_qty?, bad_qty?, defect_type_*?, is_proc_done?, remark?, confirm_done?}`,
      취소 `{result_seq, reason★, confirm_done?}`, 시작취소 `{result_seq, reason?}`, 추가 `{wo_seq, start_at, end_at, workers[], stops[]?,
      good_qty?, bad_qty?, defect_type_*?, is_proc_done?, worked_break?, reason★}`, 자동종료·강제종료 `{result_seq, end_at, reason?}`.
    - 출력: `{result_seq, result_no, seq_no, warnings[]}`(시작은 `existing`, `lot_no`도).
    - 거절: `PpReject(code)` 예외 — 9.9절의 `not_open`, `cannot_start`, `stopped`, `proc_done_blocked`, `linked_records`, `worker_busy`,
      `time_invalid`와 `result_services` 머리말의 코드. 모두 한 트랜잭션이라 거절하면(부른 쪽이 되돌리면) 아무것도 남지 않는다.

    부르는 문서: 03의 POP·관리 화면·배치, 02 중단 수신(`pp_force_close`를 거쳐). 04는 쓰지 않는다(PWHT 차지는 실적을 만들지 않는다).
    """
    from . import result_services as rs

    return rs.save_result(op, ctx, data, session=session)


def pp_open_result(wo_seq: int, worker_seq: int, term_seq: int | None, *, session: Session | None = None) -> dict | None:
    """패널 기록이 묶을 열린 실적(9.9절 `pp_open_result(wo_seq, worker_seq, term_seq)`, 7.19절).

    ① 그 작업지시의 `작업중` 실적 중 그 작업자가 든(빠진 시각 `to_at` 없음) 것 ② 없으면 그 단말에서 시작한 `작업중` 실적 ③ 없으면 None.
    ①·②가 여럿이면 먼저 시작한 것. 출력: `{result_seq, result_no, start_at, paused, stop_seq}` 또는 None. 정지 중이면 `paused = True`
    (패널은 정지 중에는 저장하지 않는다). 거절 코드로 받고 싶으면 `pp_require_open`.

    부르는 문서: 04 용접 기록·PWHT 장입·출로, 05 검사 기록. 근거: 03 5.2절, 7.19절.
    """
    from . import result_services as rs

    return rs.open_result(wo_seq, worker_seq, term_seq, session=session)


def pp_require_open(wo_seq: int, worker_seq: int, term_seq: int | None, *, session: Session | None = None) -> dict:
    """`pp_open_result`와 같되 없으면 `PpReject("no_open_result", "작업 시작 먼저")`, 정지 중이면 `PpReject("paused", "정지 중")`. (정함, 04·05 편의)"""
    r = pp_open_result(wo_seq, worker_seq, term_seq, session=session)
    if r is None:
        raise PpReject("no_open_result", "작업 시작 먼저 하십시오(열린 실적이 없습니다).")
    if r["paused"]:
        raise PpReject("paused", "작업정지 중입니다. 정지를 해제한 뒤 저장하십시오.", r)
    return r


def pp_day_summary(crew_seq: int, d: date | datetime, *, session: Session | None = None) -> dict:
    """작업반의 하루 요약(9.9절 `pp_day_summary(crew_seq, d)`).

    출력(정함. 설계서는 항목만 적었다): `{result_cnt: 실적 수, labor_hr: 작업공수(열린 작업은 지금까지), stop_min: 정지(분), open_cnt: 열린 작업 수,
    call_open_cnt: 관리자호출 열림(호출·접수), call_done_cnt: 관리자호출 완료, proc_done_cnt: 공정완료 수}`. 날짜 `d`는 근무일(`work_date`) 기준
    (관리자호출은 호출 시각의 날짜). 취소된 실적은 세지 않는다.

    부르는 문서: 06 작업반 공정진행 현황.
    """
    from . import result_services as rs

    return rs.day_summary(crew_seq, d, session=session)
