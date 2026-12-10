"""02 작업지시가 다른 문서에 주는 처리 — MES 02 9.5절 "다른 문서에 주는 처리". 이 표가 원본이고 개요 7.1절의 02 행은 옮긴 것이다.

03·04·05·06과 01(`wo_open_count_by_routing`)은 `from mes.modules.wo.services import …`로 가져온다(`mes.core`가 아니다).
이 파일은 `mes.core`를 import하지 않는다(순환을 막는다).

## 규약

- 세션: 모든 처리가 키워드 인자 `session=`을 받고, 없으면 `plant_common.db.current_session()`을 쓴다. 커밋하지 않는다(`mes/core.py` 머리말).
- 인자가 `wo_seq | erp_wo_no`처럼 `int | str`이면 `int`는 키, `str`은 ERP 번호로 찾는다. **찾지 못하면 예외 없이 `None`**(md 서비스와 같다).
- 행 묶음을 돌려주는 처리는 **dict**(목록이면 dict의 list)다. 키 이름은 6절의 컬럼 이름이다. 설계서가 출력의 키 이름을 정하지 않아
  이 파일이 정한 것은 docstring에 "(정함)"이라고 적었다. 키를 더하는 것만 한다(지우거나 이름을 바꾸지 않는다).
- 코드 칸은 7자리 코드값을 그대로 담고, 사람이 읽을 이름은 `…_name` 키를 더한다(`status` + `status_name`).
- 거절은 `WoReject(code, message)` 예외로 낸다(`wo_set_status`). `wo_can_start`는 거절하지 않고 `{ok: False, code, …}`를 돌려준다.
- 상태를 바꾸는 주인은 02 하나다(개요 4.2절). 다른 문서는 `wo_set_status`만 부른다.

## 상태

| 처리 | 상태 |
|---|---|
| `wo_get`, `wo_plan_get`, `wo_siblings`, `wo_assignees`, `wo_open_count_by_routing`, `wo_late_of`, `wo_rework_of` | 구현함(읽기만) |
| `wo_list_for_pop`, `wo_can_start`, `wo_set_status` | 구현함(2026-12-09, 02 처리 본문) |

## 02 안에서만 쓰는 도우미 (이 파일 끝, `__all__` 밖)

`status_cd`·`status_nm`(2501 이름 ↔ 코드), `add_hist`(상태 이력 한 줄), `wo_recipients`·`wo_notify`(알림 수신자와 `nt_put`),
`weld_proc_cds`(설정 `wo.weld_proc_cds`). 수신(`receive.py`)·배분(`dispatch_services.py`)·배치(`jobs/daily.py`)가 쓴다.

## 다른 문서의 처리를 부르는 자리 (02가 부르는 쪽, 9.6절)

다른 문서의 `services.py`를 **부를 때마다 모듈 속성으로** 찾는다(`pp_s.pp_force_close(…)`). 시험이 monkeypatch로 가짜를 끼울 수 있고,
import 순환도 없다(03·04·05의 services가 이 파일을 import한다). 아직 서명만 있는 처리(`NotImplementedError`)를 만나면:

| 부르는 자리 | 처리 | 미구현일 때 |
|---|---|---|
| `_hold_check` | 05 `hold_check` | 막지 않고 경고("H 포인트 판정 미구현(05)") — 05가 없으면 ITP도 H 포인트도 없다 |
| `receive._force_close` | 03 `pp_force_close` | 경고("열린 작업 강제 종료 미구현(03)") |
| `receive._cancel_repair` | 04 `joint_cancel_repair` | 경고("보수 취소 미구현(04)") — 04가 없으면 보수도 없다 |
| `receive._link_ncr` | 05 `ncr_rework_linked` | 경고("부적합 연결 미구현(05)"), `ncr_seq` 비움 |
| `dispatch_services._welder_check` | 04 `welder_check` | 그 줄을 `경고`("자격 검사 미구현(04)")로 — 조용히 `허용`으로 넘기지 않는다 |
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db import current_session

from ..md.models import MdCrew, MdItem, MdProc, MdRouting, MdWorker, MdWorkcenter
from ..sy import services as _sy
from .models import WoAssign, WoPlan, WoStatusHist, WoWorkorder

log = logging.getLogger("mes.wo")

__all__ = [
    "WoReject", "wo_get", "wo_plan_get", "wo_siblings", "wo_list_for_pop", "wo_can_start", "wo_set_status", "wo_assignees",
    "wo_open_count_by_routing", "wo_late_of", "wo_rework_of",
]


class WoReject(Exception):
    """상태 변경의 거절(`wo_set_status`, 7.5절). `code` = 거절 코드(`cannot_start`·`stopped`·`result_exists`·`done_by_erp`·
    `bad_transition`), `message` = 사람이 읽을 문장, `detail` = 덧붙는 값(예: `cannot_start`의 `wo_can_start` 결과). (정함)"""

    def __init__(self, code: str, message: str = "", detail: dict | None = None):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message
        self.detail = detail or {}


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _row(obj: Any) -> dict:
    """ORM 행 → dict(컬럼 이름이 키)."""
    return {c.key: getattr(obj, c.key) for c in obj.__mapper__.column_attrs}


def _name(code_cd: str | None, s: Session) -> str | None:
    return _sy.code_name(code_cd, session=s) if code_cd else None


def _by_key(s: Session, model, code_attr: str, key: int | str | None):
    if key is None or isinstance(key, bool):
        return None
    if isinstance(key, int):
        return s.get(model, key)
    return s.scalars(select(model).where(getattr(model, code_attr) == key).order_by(model.__mapper__.primary_key[0])).first()


# ================================================================ 조회 (구현함)


def wo_get(wo_seq: int | str, *, session: Session | None = None) -> dict | None:
    """작업지시 하나(9.5절 `wo_get(wo_seq | erp_wo_no)`). `int` = `wo_seq`, `str` = 작업지시번호(`erp_wo_no`). 없으면 None.

    출력(dict). 모든 키는 6절의 컬럼 이름이다.

    - `wo_workorder`의 모든 컬럼: `wo_seq`, `plant_seq`, `erp_wo_no`, `status`, `is_stopped`, `work_kind`, `plan_seq`, `step_no`,
      `rework_step`, `is_last_proc`, `proc_seq`, `wo_qty`, `unit_cd`, `orig_wo_seq`, `ncr_no`, `ncr_seq`, `pjt_no`, `unit_no`, `wbs_key`,
      `sec_grade`, `data_origin`, `disp_wc_seq`, `crew_seq`, `plan_start`, `plan_end`, `plan_shift`, `sort_no`, `dispatch_note` …
    - 생산계획 칸: `erp_plan_no`(생산계획번호), `pjt_name`, `cust_name`(매출처명), `unit_name`(호기품명), `drawing_no`. (정함)
    - 배분: `disp_wc_cd`(배분 워크센터 코드), `disp_wc_name`, `crew_cd`, `crew_name`. 예정·조업은 `plan_start`·`plan_end`·`plan_shift`. (정함)
    - 이름: `status_name`, `work_kind_name`, `plan_shift_name`, `proc_cd`, `proc_name`, `item_no`(품번), `item_name`, `spec`,
      `routing_cd`, `routing_rev`, `orig_erp_wo_no`(원작업지시번호). (정함)

    부르는 문서: 03 실적(배분 워크센터 코드를 IF-MES-03에, 최종공정·작업구분으로 생산입고 대상 판정), 04 이음·보수, 05 검사·부적합, 06 계보.
    """
    s = _s(session)
    w = _by_key(s, WoWorkorder, "erp_wo_no", wo_seq)
    if w is None:
        return None
    out = _row(w)
    plan = s.get(WoPlan, w.plan_seq)
    out.update(erp_plan_no=plan.erp_plan_no if plan else None, pjt_name=plan.pjt_name if plan else None,
               cust_name=plan.cust_name if plan else None, unit_name=plan.unit_name if plan else None,
               drawing_no=plan.drawing_no if plan else None)
    wc = s.get(MdWorkcenter, w.disp_wc_seq) if w.disp_wc_seq else None
    crew = s.get(MdCrew, w.crew_seq) if w.crew_seq else None
    proc, item, routing = s.get(MdProc, w.proc_seq), s.get(MdItem, w.item_seq), s.get(MdRouting, w.routing_seq)
    orig = s.get(WoWorkorder, w.orig_wo_seq) if w.orig_wo_seq else None
    out.update(
        disp_wc_cd=wc.wc_cd if wc else None, disp_wc_name=wc.wc_name if wc else None,
        crew_cd=crew.crew_cd if crew else None, crew_name=crew.crew_name if crew else None,
        status_name=_name(w.status, s), work_kind_name=_name(w.work_kind, s), plan_shift_name=_name(w.plan_shift, s),
        proc_cd=proc.proc_cd if proc else None, proc_name=proc.proc_name if proc else None,
        item_no=item.item_no if item else None, item_name=item.item_name if item else None, spec=item.spec if item else None,
        routing_cd=routing.routing_cd if routing else None, routing_rev=routing.routing_rev if routing else None,
        orig_erp_wo_no=orig.erp_wo_no if orig else None,
    )
    return out


def wo_plan_get(plan_seq: int | str, *, session: Session | None = None) -> dict | None:
    """생산계획 수신본 하나(9.5절 `wo_plan_get(plan_seq | erp_plan_no)`). `int` = `plan_seq`, `str` = 생산계획번호(`erp_plan_no`).
    같은 번호가 공장마다 있으면 공장 키가 작은 쪽. 없으면 None.

    출력(dict): `wo_plan`의 모든 컬럼(`plan_seq`, `erp_plan_no`, `item_seq`, `routing_seq`, `plan_qty`, `pjt_no`, `pjt_name`, `cust_name`
    (매출처명), `unit_no`, `unit_name`(호기품명), `unit_due_date`, `wbs_key`, `wbs_no`, `wbs_name`, `drawing_no`, `sec_grade`, `data_origin` …)
    + `item_no`, `item_name`, `routing_cd`, `routing_rev`(공정흐름). (정함)

    부르는 문서: 03 생산 Lot, 05 공정 이동표 머리, 06 데이터북 표지·납품예정일·작업 묶음(06-14).
    """
    s = _s(session)
    if isinstance(plan_seq, str):
        p = s.scalars(select(WoPlan).where(WoPlan.erp_plan_no == plan_seq).order_by(WoPlan.plant_seq, WoPlan.plan_seq)).first()
    else:
        p = s.get(WoPlan, plan_seq) if plan_seq is not None and not isinstance(plan_seq, bool) else None
    if p is None:
        return None
    out = _row(p)
    item, routing = s.get(MdItem, p.item_seq), s.get(MdRouting, p.routing_seq)
    out.update(item_no=item.item_no if item else None, item_name=item.item_name if item else None,
               routing_cd=routing.routing_cd if routing else None, routing_rev=routing.routing_rev if routing else None)
    return out


def wo_siblings(plan_seq: int, *, session: Session | None = None) -> list[dict]:
    """같은 생산계획의 작업지시들(9.5절 `wo_siblings(plan_seq)`). **공정 순서대로, 재작업지시는 원작업지시 바로 뒤**(원작업지시의
    순서에 붙고 같은 원작업지시의 재작업은 `rework_step` → `wo_seq` 순). 취소된 작업지시도 넣는다(상태로 가린다). 없으면 빈 목록.

    출력: 목록의 dict, 키(정함): `wo_seq`, `erp_wo_no`, `step_no`, `rework_step`, `work_kind`, `work_kind_name`, `proc_seq`, `proc_cd`,
    `proc_name`, `is_last_proc`, `status`, `status_name`, `is_stopped`, `disp_wc_seq`, `disp_wc_cd`, `crew_seq`, `plan_start`, `plan_end`,
    `orig_wo_seq`.

    부르는 문서: 05 공정 이동표·H 포인트 판정, 06 데이터북, 02-02·02-03.
    """
    s = _s(session)
    rows = list(s.scalars(select(WoWorkorder).where(WoWorkorder.plan_seq == plan_seq)))
    by_seq = {w.wo_seq: w for w in rows}

    def anchor(w: WoWorkorder) -> int:
        seen, cur = set(), w
        while cur.step_no is None and cur.orig_wo_seq in by_seq and cur.wo_seq not in seen:
            seen.add(cur.wo_seq)
            cur = by_seq[cur.orig_wo_seq]
        return cur.step_no if cur.step_no is not None else 0

    rows.sort(key=lambda w: (anchor(w), 0 if w.orig_wo_seq is None else 1, w.rework_step or 0, w.wo_seq))
    procs = {p.proc_seq: p for p in s.scalars(select(MdProc))}
    wcs = {w.wc_seq: w.wc_cd for w in s.scalars(select(MdWorkcenter))}
    out = []
    for w in rows:
        p = procs.get(w.proc_seq)
        out.append({
            "wo_seq": w.wo_seq, "erp_wo_no": w.erp_wo_no, "step_no": w.step_no, "rework_step": w.rework_step,
            "work_kind": w.work_kind, "work_kind_name": _name(w.work_kind, s), "proc_seq": w.proc_seq,
            "proc_cd": p.proc_cd if p else None, "proc_name": p.proc_name if p else None, "is_last_proc": w.is_last_proc,
            "status": w.status, "status_name": _name(w.status, s), "is_stopped": w.is_stopped,
            "disp_wc_seq": w.disp_wc_seq, "disp_wc_cd": wcs.get(w.disp_wc_seq), "crew_seq": w.crew_seq,
            "plan_start": w.plan_start, "plan_end": w.plan_end, "orig_wo_seq": w.orig_wo_seq,
        })
    return out


def wo_assignees(wo_seq: int, role: str | None = None, *, session: Session | None = None) -> list[dict]:
    """작업지시의 배정 인원(9.5절 `wo_assignees(wo_seq, role=None)`). **배정상태 `해제`는 뺀다.** `role`은 배정역할 이름(`용접사`)
    이나 코드값(2506). 대표(`is_lead`) 먼저, 그다음 배정 순서.

    출력: 목록의 dict, 키(정함): `assign_seq`, `worker_seq`, `emp_no`(사번), `worker_name`(성명), `role`, `role_name`, `is_lead`(대표),
    `assign_status`, `assign_status_name`, `check_result`, `check_result_name`(자격확인결과).

    부르는 문서: 03 POP 작업자 패널의 후보·"외 n명", 04 POP 용접 패널의 용접사 후보.
    """
    s = _s(session)
    released = _sy.code("2508", "해제", session=s)
    q = select(WoAssign).where(WoAssign.wo_seq == wo_seq, WoAssign.assign_status != released)
    if role is not None:
        q = q.where(WoAssign.role == (role if (len(role) == 7 and role.isdigit()) else _sy.code("2506", role, session=s)))
    out = []
    for a in s.scalars(q.order_by(WoAssign.is_lead.desc(), WoAssign.assign_seq)):
        w = s.get(MdWorker, a.worker_seq)
        out.append({
            "assign_seq": a.assign_seq, "worker_seq": a.worker_seq, "emp_no": w.emp_no if w else None,
            "worker_name": w.worker_name if w else None, "role": a.role, "role_name": _name(a.role, s), "is_lead": a.is_lead,
            "assign_status": a.assign_status, "assign_status_name": _name(a.assign_status, s),
            "check_result": a.check_result, "check_result_name": _name(a.check_result, s),
        })
    return out


def wo_open_count_by_routing(routing_seq: int, *, session: Session | None = None) -> int:
    """공정흐름(유형·차수, `md_routing.routing_seq`)을 쓰는 열린 작업지시 수: 상태 `배분`·`진행`·`공정완료`(9.5절).
    부르는 문서: 01 공정흐름 수신 경고(01 7.8절)."""
    s = _s(session)
    open_codes = [_sy.code("2501", n, session=s) for n in ("배분", "진행", "공정완료")]
    return int(s.scalar(select(func.count()).select_from(WoWorkorder).where(
        WoWorkorder.routing_seq == routing_seq, WoWorkorder.status.in_(open_codes))) or 0)


def wo_late_of(wo_seq: int, d: date | datetime | None = None, *, session: Session | None = None) -> dict | None:
    """늦음(7.10절). 저장하지 않고 볼 때마다 계산한다. 작업지시가 없으면 None. `d`가 없으면 오늘(`plant_common.clock`).

    | 상태 | 조건 | late_kind | days |
    |---|---|---|---|
    | 배분·진행 | d > 예정 종료 | 종료늦음 | d − 예정 종료 |
    | 배분 | d > 예정 시작(종료늦음이 아님) | 시작늦음 | d − 예정 시작 |
    | 그 밖(접수·공정완료·완료·취소) | | 정상 | 0 |

    일수는 달력 일수다(휴무를 빼지 않는다). 예정일이 없으면 그 조건은 걸리지 않는다.
    출력: {late_kind: 2510 코드값, late_name: 이름(정함), days: int}. 지난 날짜의 상태 되짚기(02-05)는 여기서 하지 않는다 —
    지금 상태로 판정한다.

    부르는 문서: 06 작업반 공정진행 현황, 02-03·02-05, 알림 `WO-LATE`.
    """
    from plant_common import clock

    s = _s(session)
    w = s.get(WoWorkorder, wo_seq)
    if w is None:
        return None
    day = d.date() if isinstance(d, datetime) else (d or clock.today())
    status = _name(w.status, s)
    kind, days = "정상", 0
    if status in ("배분", "진행") and w.plan_end is not None and day > w.plan_end:
        kind, days = "종료늦음", (day - w.plan_end).days
    elif status == "배분" and w.plan_start is not None and day > w.plan_start:
        kind, days = "시작늦음", (day - w.plan_start).days
    return {"late_kind": _sy.code("2510", kind, session=s), "late_name": kind, "days": days}


def wo_rework_of(wo_seq: int, *, session: Session | None = None) -> list[dict]:
    """원작업지시의 재작업지시들(9.5절 `wo_rework_of(wo_seq)`). `wo_seq`는 **원작업지시**의 키. 작업지시 키 순. 없으면 빈 목록.

    출력: 목록의 dict, 키(정함): `wo_seq`, `erp_wo_no`, `ncr_no`(원부적합번호), `ncr_seq`, `status`, `status_name`, `plan_start`, `plan_end`.

    부르는 문서: 05 부적합 화면, 06 계보·데이터북.
    """
    s = _s(session)
    return [{"wo_seq": w.wo_seq, "erp_wo_no": w.erp_wo_no, "ncr_no": w.ncr_no, "ncr_seq": w.ncr_seq, "status": w.status,
             "status_name": _name(w.status, s), "plan_start": w.plan_start, "plan_end": w.plan_end}
            for w in s.scalars(select(WoWorkorder).where(WoWorkorder.orig_wo_seq == wo_seq).order_by(WoWorkorder.wo_seq))]




# ================================================================ 02 안의 도우미 (`__all__` 밖)

STATUS_MAJOR = "2501"
OPEN_STATES = ("배분", "진행")  # 배분 칸을 바꿀 수 있고 POP·늦음 판정의 대상(7.6·7.10절)


def status_cd(name_or_cd: str, *, session: Session | None = None) -> str:
    """2501 이름(`진행`) 또는 코드값 → 코드값."""
    v = str(name_or_cd).strip()
    if len(v) == 7 and v.isdigit():
        return v
    return _sy.code(STATUS_MAJOR, v, session=session)


def status_nm(code_cd: str | None, *, session: Session | None = None) -> str | None:
    return _sy.code_name(code_cd, session=session) if code_cd else None


def weld_proc_cds(*, session: Session | None = None) -> set[str]:
    """설정 `wo.weld_proc_cds`(공정코드 쉼표, 기본 `P50`): 용접사 자격 검사를 하는 공정(3.2·7.8절)."""
    raw = _sy.env("wo.weld_proc_cds", "P50", session=session) or ""
    return {x.strip() for x in raw.split(",") if x.strip()}


def is_weld_wo(w: WoWorkorder, *, session: Session | None = None) -> bool:
    s = _s(session)
    p = s.get(MdProc, w.proc_seq)
    return p is not None and p.proc_cd in weld_proc_cds(session=s)


def add_hist(w: WoWorkorder, event: str, from_status: str | None, to_status: str | None, *, src_kind: str,
             stop_before: bool | None = None, stop_after: bool | None = None, user_seq: int | None = None,
             worker_seq: int | None = None, term_seq: int | None = None, result_no: str | None = None,
             if_request_id: str | None = None, reason: str | None = None, at: datetime | None = None,
             session: Session | None = None) -> WoStatusHist:
    """상태 이력 한 줄(6.4절). `event`는 2502 이름, 상태는 2501 코드값(없으면 None). 중단 전후를 주지 않으면 지금 값."""
    s = _s(session)
    h = WoStatusHist(
        wo_seq=w.wo_seq, event_kind=_sy.code("2502", event, session=s), from_status=from_status, to_status=to_status,
        stop_before=bool(w.is_stopped if stop_before is None else stop_before),
        stop_after=bool(w.is_stopped if stop_after is None else stop_after), src_kind=src_kind[:10], user_seq=user_seq,
        worker_seq=worker_seq, term_seq=term_seq, result_no=(result_no or None) and str(result_no)[:20],
        if_request_id=(if_request_id or None) and str(if_request_id)[:36], reason=(reason or None) and str(reason)[:500],
        occurred_at=(at or clock.now()).replace(microsecond=0))
    s.add(h)
    s.flush()
    return h


def wo_recipients(plant_seq: int | None, *, groups: tuple[str, ...] = (), crews: tuple[int | None, ...] = (),
                  leaders: tuple[int | None, ...] = (), users: tuple[int | None, ...] = (),
                  session: Session | None = None) -> list[tuple[str, int]]:
    """알림 수신자(7.12절): 그룹(`group_members(그룹, 공장)`), 작업반 POP 띠(`('C', crew_seq)`), 작업반 반장(`crew_leader`의 계정), 사람."""
    from ..md.services import crew_leader

    s = _s(session)
    out: list[tuple[str, int]] = []
    for g in groups:
        out += [("U", u) for u in _sy.group_members(g, plant_seq, session=s)]
    out += [("C", c) for c in crews if c]
    for c in leaders:
        if c:
            ld = crew_leader(c, session=s)
            if ld and ld.get("user_seq"):
                out.append(("U", ld["user_seq"]))
    out += [("U", u) for u in users if u]
    seen: set[tuple[str, int]] = set()
    return [r for r in out if not (r in seen or seen.add(r))]


def wo_notify(rule_cd: str, w: WoWorkorder, recipients: list[tuple[str, int]], params: dict, dedup_key: str, *,
              importance: Any = None, merge_key: str | None = None, session: Session | None = None) -> list[int]:
    """즉시 알림(`nt_put`, 같은 트랜잭션). 대상은 작업지시. 규칙이 없으면(02 알림 seed 전) 경고만 남기고 업무는 잇는다."""
    from ..nt.services import nt_put

    s = _s(session)
    if not recipients:
        return []
    try:
        return nt_put(rule_cd, recipients, {"plant_seq": w.plant_seq, "ref_table": "wo_workorder", "ref_seq": w.wo_seq,
                                            "sec_grade": w.sec_grade}, params, dedup_key[:100], importance,
                      merge_key[:100] if merge_key else None, session=s)
    except LookupError:
        log.warning("알림 규칙 %s이 없습니다(02 알림 seed 확인)", rule_cd)
        return []


def wo_params(w: WoWorkorder, *, session: Session | None = None, **extra: Any) -> dict:
    """알림 줄 틀의 자리표시자(7.12절 표: wo_no, item_name, proc_name, plan_no, plan_start, plan_end, shift …)."""
    s = _s(session)
    item, proc, plan = s.get(MdItem, w.item_seq), s.get(MdProc, w.proc_seq), s.get(WoPlan, w.plan_seq)
    crew = s.get(MdCrew, w.crew_seq) if w.crew_seq else None
    out = {"wo_no": w.erp_wo_no, "item_name": item.item_name if item else "", "proc_name": proc.proc_name if proc else "",
           "proc_cd": proc.proc_cd if proc else "", "plan_no": plan.erp_plan_no if plan else "",
           "plan_start": w.plan_start, "plan_end": w.plan_end, "shift": _name(w.plan_shift, s) or "",
           "crew_name": crew.crew_name if crew else "", "crew_cd": crew.crew_cd if crew else "",
           "work_date": w.erp_work_date}
    out.update(extra)
    return out


# ================================================================ POP 목록·시작 판정·상태 변경 (7.5·7.9절)


def _hold_check(wo_seq: int, s: Session) -> dict:
    """05 `hold_check(wo_seq)`를 부르는 자리(7.9절 순서 7). 05가 아직 없으면 막지 않고 경고를 돌려준다(머리말 표)."""
    from ..qi import services as qi_s

    try:
        r = qi_s.hold_check(wo_seq, session=s)
    except NotImplementedError:
        return {"waiting": False, "points": [], "message": "", "warn": "H 포인트 판정 미구현(05)"}
    return {"waiting": bool(r.get("waiting")), "points": list(r.get("points") or []), "message": r.get("message") or "",
            "warn": None}


def _can_start(w: WoWorkorder | None, crew_seq: int | None, s: Session, *, today: date | None = None) -> dict:
    out = {"ok": False, "code": None, "message": "", "warn": None, "hold": None}
    if w is None:
        out.update(code="not_found", message="없는 작업지시입니다.")
        return out
    st = status_nm(w.status, session=s)
    checks = [("취소", "canceled", "취소된 작업지시"), ("완료", "done", "완료된 작업지시"),
              ("접수", "not_dispatched", "배분되지 않은 작업지시"),
              ("공정완료", "proc_done", "공정완료 — 공정완료 실적을 취소한 뒤 시작")]
    for name, cd, msg in checks:  # 순서 1~4
        if st == name:
            out.update(code=cd, message=msg)
            return out
    if w.is_stopped:  # 5
        out.update(code="stopped", message="ERP에서 중단된 작업지시")
        return out
    if crew_seq is not None and w.crew_seq != crew_seq:  # 6
        out.update(code="other_crew", message="다른 작업반의 작업지시")
        return out
    hold = _hold_check(w.wo_seq, s)  # 7
    out["hold"] = hold
    if hold["waiting"]:
        out.update(code="hold_wait", message=hold["message"] or "H 포인트 대기")
        return out
    day = today or clock.today()
    warns = []
    if st == "배분" and w.plan_start is not None:
        if day < w.plan_start:
            warns.append(f"예정 시작 전({w.plan_start:%m-%d})")
        elif day > w.plan_start:
            warns.append(f"시작늦음 {(day - w.plan_start).days}일")
    if hold.get("warn"):
        warns.append(hold["warn"])
    out.update(ok=True, warn=", ".join(warns) or None)
    return out


def wo_list_for_pop(crew_seq: int, d: date | datetime, *, session: Session | None = None) -> list[dict]:
    """POP 작업 목록(9.5절 `wo_list_for_pop(crew_seq, d)`, 7.9절). 03 POP ⑤ 생산품목 패널(`작지관리`)과 `생산품목 선택`이 부른다.

    - 대상: 그 작업반(`crew_seq`)의 작업지시 중 상태 `진행`·`공정완료`, 그리고 `배분` 중 예정 시작 ≤ d + `wo.pop_lookahead_days`(7일).
      `공정완료`는 회색으로 남아 03의 공정완료 취소에 쓰인다. 다른 작업반 것은 목록에 없다. 예정 시작이 빈 `배분`은 없다(배분이 필수로 정한다).
    - 순서: 작업 순서(`sort_no`, 빈 것은 끝) → 예정 시작 → 작업지시번호.
    - 등급이 조회자의 열람 상한보다 높은 작업지시도 POP에서는 가리지 않는다(02 8.3절은 관리 화면에 한한다, 03 8.3절).

    출력: 목록의 dict. 키(정함, 6절 컬럼 이름 + 이름 칸):
    `wo_seq`, `erp_wo_no`, `status`, `status_name`, `is_stopped`, `start_ok`·`start_code`·`start_message`·`start_warn`(`wo_can_start`의 결과),
    `proc_seq`, `proc_cd`, `proc_name`, `step_no`, `rework_step`, `item_seq`, `item_no`, `item_name`, `spec`, `drawing_no`,
    `routing_cd`, `routing_rev`, `plan_seq`, `erp_plan_no`, `unit_name`, `pjt_no`, `wo_qty`, `unit_cd`, `plan_start`, `plan_end`,
    `plan_shift`, `plan_shift_name`, `sort_no`, `late_kind`·`late_name`·`late_days`(`wo_late_of`), `hold_wait`(bool)·`hold_message`,
    `is_rework`, `ncr_no`, `orig_wo_seq`, `assignees`(`wo_assignees`), `dispatch_note`, `sec_grade`.
    제품 ⑤ 패널 칸(7.9절 둘째 표): `item_group`(품목군 = `P50 용접 · 10`), `route_name`(경로명 = `CWELD 01`), `disp_name`(품명 = 품명 + 호기품명),
    `remark_text`(비고 = 표시(중단·H 대기·재작업 NCR·늦음) + 배분 메모). LOT NO는 03이 `prod_lot_of(plan_seq)`로 채운다.
    """
    s = _s(session)
    day = d.date() if isinstance(d, datetime) else d
    ahead = _sy.env_int("wo.pop_lookahead_days", 7, session=s)
    codes = {n: status_cd(n, session=s) for n in ("배분", "진행", "공정완료")}
    rows = [w for w in s.scalars(select(WoWorkorder).where(WoWorkorder.crew_seq == crew_seq,
                                                         WoWorkorder.status.in_(list(codes.values()))))
            if w.status != codes["배분"] or (w.plan_start is not None and w.plan_start <= day + timedelta(days=ahead))]
    rows.sort(key=lambda w: (w.sort_no is None, w.sort_no or 0, w.plan_start or date.max, w.erp_wo_no))
    rework = _sy.code("6011", "재작업", session=s)
    out = []
    for w in rows:
        item, proc = s.get(MdItem, w.item_seq), s.get(MdProc, w.proc_seq)
        routing, plan = s.get(MdRouting, w.routing_seq), s.get(WoPlan, w.plan_seq)
        can = _can_start(w, crew_seq, s, today=day)
        hold = can.get("hold") or {}
        late = wo_late_of(w.wo_seq, day, session=s) or {}
        is_rw = w.work_kind == rework
        step = w.step_no if w.step_no is not None else (f"재작업 {w.rework_step}" if w.rework_step else "재작업")
        marks = []
        if w.is_stopped:
            marks.append("중단")
        if hold.get("waiting"):
            marks.append("H 대기")
        if is_rw:
            marks.append(f"재작업 {w.ncr_no}" if w.ncr_no else "재작업")
        if late.get("late_name") not in (None, "정상"):
            marks.append(f"{late['late_name']} {late['days']}일")
        out.append({
            "wo_seq": w.wo_seq, "erp_wo_no": w.erp_wo_no, "status": w.status, "status_name": _name(w.status, s),
            "is_stopped": w.is_stopped, "start_ok": can["ok"], "start_code": can["code"], "start_message": can["message"],
            "start_warn": can["warn"], "proc_seq": w.proc_seq, "proc_cd": proc.proc_cd if proc else None,
            "proc_name": proc.proc_name if proc else None, "step_no": w.step_no, "rework_step": w.rework_step,
            "item_seq": w.item_seq, "item_no": item.item_no if item else None, "item_name": item.item_name if item else None,
            "spec": item.spec if item else None, "drawing_no": plan.drawing_no if plan else None,
            "routing_cd": routing.routing_cd if routing else None, "routing_rev": routing.routing_rev if routing else None,
            "plan_seq": w.plan_seq, "erp_plan_no": plan.erp_plan_no if plan else None,
            "unit_name": plan.unit_name if plan else None, "pjt_no": w.pjt_no, "wo_qty": w.wo_qty, "unit_cd": w.unit_cd,
            "plan_start": w.plan_start, "plan_end": w.plan_end, "plan_shift": w.plan_shift,
            "plan_shift_name": _name(w.plan_shift, s), "sort_no": w.sort_no, "late_kind": late.get("late_kind"),
            "late_name": late.get("late_name"), "late_days": late.get("days", 0), "hold_wait": bool(hold.get("waiting")),
            "hold_message": hold.get("message") or None, "is_rework": is_rw, "ncr_no": w.ncr_no,
            "orig_wo_seq": w.orig_wo_seq, "assignees": wo_assignees(w.wo_seq, session=s),
            "dispatch_note": w.dispatch_note, "sec_grade": w.sec_grade,
            "item_group": f"{proc.proc_cd if proc else ''} {proc.proc_name if proc else ''} · {step}".strip(),
            "route_name": f"{routing.routing_cd} {routing.routing_rev}" if routing else None,
            "disp_name": " ".join(x for x in ((item.item_name if item else None), (plan.unit_name if plan else None)) if x),
            "remark_text": " / ".join(x for x in (", ".join(marks), w.dispatch_note) if x) or None,
        })
    return out


def wo_can_start(wo_seq: int, crew_seq: int | None = None, *, session: Session | None = None) -> dict:
    """시작 판정(9.5절 `wo_can_start(wo_seq, crew_seq=None)`, 7.9절). 거절하지 않고 판정을 돌려준다.

    출력: `{ok: bool, code: str | None, message: str, warn: str | None}`. 차례대로 보고 처음 걸린 것을 돌려준다.

    | 순서 | 조건 | code |
    |---|---|---|
    | 1 | 상태 `취소` | `canceled` |
    | 2 | 상태 `완료` | `done` |
    | 3 | 상태 `접수` | `not_dispatched` |
    | 4 | 상태 `공정완료` | `proc_done` |
    | 5 | 중단 표시 | `stopped` |
    | 6 | `crew_seq`를 넘겼고 배분 작업반과 다름 | `other_crew` |
    | 7 | 05 `hold_check(wo_seq)`의 `waiting`이 참 | `hold_wait`(문구는 `hold_check`의 `message`) |
    | — | 막지 않는 경고 | `warn`: 예정 시작 전, 시작늦음 n일 (05가 아직 없으면 "H 포인트 판정 미구현(05)"도) |

    작업지시가 없으면 `{ok: False, code: "not_found"}`(정함). `진행` 상태는 두 번째 작업 시작이므로 위 조건에 걸리지 않으면 참이다.
    03이 POP 시작 때와 실적 저장 때 모두 부른다. 용접사 자격은 여기서 보지 않는다. 근거: 02 7.9절, 8.4절, 9.5절.
    """
    s = _s(session)
    w = s.get(WoWorkorder, wo_seq) if wo_seq is not None else None
    r = _can_start(w, crew_seq, s)
    return {"ok": r["ok"], "code": r["code"], "message": r["message"], "warn": r["warn"]}


def _lock(s: Session, wo_seq: int) -> WoWorkorder | None:
    """작업지시 행을 갱신 잠금으로 다시 읽는다(7.5절). SQLite는 `FOR UPDATE`를 무시한다(쓰기 트랜잭션이 DB 하나를 잠근다)."""
    return s.scalars(select(WoWorkorder).where(WoWorkorder.wo_seq == wo_seq).with_for_update()
                     .execution_options(populate_existing=True)).first()


def wo_set_status(wo_seq: int, to_status: str, reason: str | None, ctx: dict, *, session: Session | None = None) -> dict:
    """작업지시 상태 변경(9.5절 `wo_set_status(wo_seq, to_status, reason, ctx)`, 7.5절). 개요 4.2절의 "상태를 바꾸는 것은 02의 처리뿐"을 지키는 문이다.

    - `to_status`: 2501 이름(`진행`·`공정완료`·`배분` …) 또는 코드값.
    - `ctx` = 설계서의 {출처, 실적번호, 작업자, 단말}. 키는 이력(`wo_status_hist`) 컬럼 이름으로 정한다(정함):
      `src_kind`(기본 `POP`), `result_no`, `worker_seq`, `term_seq`, 그리고 선택 `user_seq`(관리 화면 사람), `crew_seq`(단말의 작업반:
      주면 배분 → 진행 판정의 `wo_can_start(wo_seq, crew_seq)`에 넘긴다), `at`(전이 시각, 기본 지금).
    - 출력: `{"from": 옛 상태, "to": 새 상태}`(2501 이름). `진행 → 진행`(두 번째 작업 시작)은 아무것도 바꾸지 않고 from = to.
    - 허락되는 전이(7.5절, 개요 4.2절의 네 전이): 배분 → 진행(`wo_can_start` 참), 진행 → 진행, 진행 → 공정완료(중단 아님),
      공정완료 → 진행, 진행 → 배분(03 `result_exists` 거짓).
    - 거절: `WoReject(code)` 예외. 코드: `cannot_start`(`detail`에 `wo_can_start` 결과), `stopped`(진행 → 공정완료인데 중단 표시),
      `result_exists`(진행 → 배분인데 03 `result_exists`가 참. `detail`에 그 결과), `done_by_erp`(완료에서 무엇이든),
      `bad_transition`(그 밖. 완료·취소로 가는 것, 접수에서 가는 것 포함), `not_found`(작업지시 없음, 정함).
      03은 거절을 받으면 그 실적 저장을 되돌린다(같은 트랜잭션).
    - 작업지시 행을 잠그고(갱신 잠금) 판정한다. 첫 `진행`이면 `started_at`, `공정완료`면 `proc_done_at`을 적고 `status_at`을 바꾸며
      `wo_status_hist`에 이력(사건 시작·공정완료·공정완료취소·시작취소, 출처·실적번호·작업자·단말)을 남긴다.

    부르는 문서: 03 (POP 실적 처리 안에서 같은 트랜잭션). 근거: 02 7.5절, 9.5절.
    """
    s = _s(session)
    ctx = dict(ctx or {})
    w = _lock(s, wo_seq) if wo_seq is not None else None
    if w is None:
        raise WoReject("not_found", "없는 작업지시입니다.")
    frm = status_nm(w.status, session=s)
    to = status_nm(status_cd(to_status, session=s), session=s)
    if frm == "완료":
        raise WoReject("done_by_erp", "완료된 작업지시입니다. 완료는 ERP 수신으로만 풀립니다.")
    if frm == "진행" and to == "진행":
        return {"from": frm, "to": to}
    event = None
    if frm == "배분" and to == "진행":
        can = _can_start(w, ctx.get("crew_seq"), s)
        if not can["ok"]:
            raise WoReject("cannot_start", can["message"], {k: can[k] for k in ("ok", "code", "message", "warn")})
        event = "시작"
    elif frm == "진행" and to == "공정완료":
        if w.is_stopped:
            raise WoReject("stopped", "ERP에서 중단된 작업지시는 공정완료할 수 없습니다.")
        event = "공정완료"
    elif frm == "공정완료" and to == "진행":
        event = "공정완료취소"
    elif frm == "진행" and to == "배분":
        from ..pp import services as pp_s

        r = pp_s.result_exists(w.wo_seq, session=s)
        if r.get("exists"):
            raise WoReject("result_exists", f"실적이 남아 있어 배분으로 되돌릴 수 없습니다({r.get('last_result_no')}).", r)
        event = "시작취소"
    if event is None:
        raise WoReject("bad_transition", f"{frm} → {to} 전이는 할 수 없습니다.")
    now = (ctx.get("at") or clock.now()).replace(microsecond=0)
    old = w.status
    w.status = status_cd(to, session=s)
    w.status_at = now
    if event == "시작" and w.started_at is None:
        w.started_at = now
    if event == "공정완료":
        w.proc_done_at = now
    s.flush()
    add_hist(w, event, old, w.status, src_kind=ctx.get("src_kind") or "POP", user_seq=ctx.get("user_seq"),
             worker_seq=ctx.get("worker_seq"), term_seq=ctx.get("term_seq"), result_no=ctx.get("result_no"),
             reason=reason, at=now, session=s)
    return {"from": frm, "to": to}
