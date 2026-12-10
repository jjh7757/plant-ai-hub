"""02 작업지시 배분·배정 처리 — MES 02 7.6절(배분), 7.7절(배분 워크센터 후보), 7.8절(배정과 용접사 자격 검사), 02-03 순서 바꾸기.

화면(02-02·02-03)과 매일 배치(`WO.DAILY`)가 부른다. 다른 문서에 주는 처리가 아니다(9.5절 표 밖). 세션 규약은 `services.py`와 같다
(키워드 `session=`, 커밋하지 않는다). 권한(`WO.DISPATCH`·`WO.ASSIGN`·`WO.SEQ`)은 화면 버튼(`Action(action_cd=…)`)과 화면 코드가 먼저 보고,
반장 범위(8.2절 "자기가 반장인 작업반")는 여기서 `crew_scope`로 다시 막는다.

| 처리 | 설계서 | 하는 일 |
|---|---|---|
| `wo_candidates(wo_seq)` | 7.7절 | 배분 워크센터 후보(ERP 워크센터 → ERP 등록 → `wo_proc_wc` 순서), 워크센터마다 사용 중 작업반 |
| `wo_dispatch(wo_seqs, values, reason, user)` | 7.6절 | 배분·배분변경(한 트랜잭션). 막는 것은 `Invalid`·`Conflict`, 경고는 돌려준다 |
| `wo_dispatch_cancel(wo_seq, reason, user)` | 7.6절 | 배분취소(상태 `배분`만) |
| `wo_resequence(crew_seq, wo_seqs, user)` | 7.6절, 5.3절 | 작업반의 `배분`·`진행` 행 전체 순서를 `wo.sort_gap` 간격으로 다시 매김 |
| `wo_assign_check(…)` | 7.8절 | 용접사 자격 검사(04 `welder_check`를 d1·d2로), `wo_assign_check` 기록 |
| `wo_assign_add`, `wo_assign_release`, `wo_assign_recheck` | 7.8절 | 배정(차단이면 행을 만들지 않음)·해제·재검사(차단 → `자격만료`) |
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, Forbidden, Invalid

from ..md.models import MdCrew, MdCrewShift, MdPlantCalendar, MdWorker, MdWorkcenter
from ..md.services import crew_members, crews_of_wc, md_item_proc_wc, worker_active
from ..sy import services as _sy
from .models import WoAssign, WoAssignCheck, WoDispatchLog, WoPlan, WoProcWc, WoWorkorder
from .services import (
    _s, add_hist, is_weld_wo, status_cd, status_nm, wo_notify, wo_params, wo_recipients,
)

SRC = "관리화면"
PATTERN_ONE, PATTERN_TWO, PATTERN_REST = "1교대(주간)", "2교대(주간·야간)", "휴무"
BAD = ("만료", "취소", "자격없음")  # 7.8절: d1 판정이 이것이면 차단
RANK = {"허용": 0, "경고": 1, "차단": 2}


# ================================================================ 권한 범위 (8.2절)


def crew_scope(user: Any, *, session: Session | None = None) -> set[int] | None:
    """배정·순서를 바꿀 수 있는 작업반. `None` = 모든 작업반(설치 관리자·`PRODCTL`). 그 밖(반장 `FOREMAN`)은 자기가 반장인 작업반
    (`md_crew.leader_worker_seq` = 로그인한 사람의 작업자 키)만."""
    s = _s(session)
    if _sy.is_super(user):
        return None
    wseq = _sy.worker_seq_of(user)
    if any(g.group_cd == "PRODCTL" for g in _sy.effective_groups(wseq, session=s)):
        return None
    if wseq is None:
        return set()
    return set(s.scalars(select(MdCrew.crew_seq).where(MdCrew.leader_worker_seq == wseq)))


def need_crew(user: Any, crew_seq: int | None, what: str, *, session: Session | None = None) -> None:
    scope = crew_scope(user, session=session)
    if scope is not None and crew_seq not in scope:
        raise Forbidden(f"자기가 반장인 작업반의 작업지시만 {what}할 수 있습니다.")


def _user_seq(user: Any) -> int | None:
    return getattr(user, "user_seq", None) if user is not None and not isinstance(user, int) else user


# ================================================================ 조업 판정 (01 `md_crew_shift`·`md_plant_calendar` 읽기)


def crew_pattern(crew_seq: int, day: date, *, session: Session | None = None) -> str:
    """그날 작업반의 조업 패턴 이름(01 7.9절 2번: 패턴 행이 없으면 1교대(주간))."""
    s = _s(session)
    q = (select(MdCrewShift).where(MdCrewShift.crew_seq == crew_seq, MdCrewShift.from_date <= day)
         .order_by(MdCrewShift.from_date.desc()))
    for r in s.scalars(q):
        if r.to_date is None or r.to_date >= day:
            return _sy.code_name(r.pattern, session=s) or PATTERN_ONE
    return PATTERN_ONE


def crew_day_kinds(crew: MdCrew, day: date, *, session: Session | None = None) -> list[str]:
    """그날 작업반이 일하는 조업(`주간`·`야간`). 패턴에 공장 달력(휴무일은 빼고 특근일은 더함)을 얹는다(01 7.9절과 같은 규칙)."""
    s = _s(session)
    pattern = crew_pattern(crew.crew_seq, day, session=s)
    kinds = {PATTERN_ONE: ["주간"], PATTERN_TWO: ["주간", "야간"], PATTERN_REST: []}.get(pattern, ["주간"])
    cal = s.get(MdPlantCalendar, (crew.plant_seq, day))
    if cal is not None:
        target = _sy.code_name(cal.target_shift, session=s) if cal.target_shift else None
        kind = _sy.code_name(cal.cal_kind, session=s)
        if kind == "휴무일":
            kinds = [k for k in kinds if target is not None and k != target]
        elif kind == "특근일":
            add = [target] if target else (kinds or ["주간"])
            kinds = [k for k in ("주간", "야간") if k in kinds or k in add]
    return kinds


def _days(a: date, b: date) -> list[date]:
    n = min((b - a).days, 366)
    return [a + timedelta(days=i) for i in range(n + 1)]


# ================================================================ 7.7절 배분 워크센터 후보


def _proc_wc_rows(s: Session, w: WoWorkorder) -> list[dict]:
    """② 01 `md_item_proc_wc(품목, 공정흐름, 순서)`. 재작업지시(순서 없음)는 같은 품목의 같은 공정 행 — 원작업지시의 순서로 찾는다."""
    step, routing = w.step_no, w.routing_seq
    if step is None and w.orig_wo_seq:
        o = s.get(WoWorkorder, w.orig_wo_seq)
        if o is not None and o.proc_seq == w.proc_seq:
            step, routing = o.step_no, o.routing_seq
    if step is None:
        return []
    return md_item_proc_wc(w.item_seq, routing, step, session=s)


def wo_candidates(wo_seq: int, *, session: Session | None = None) -> list[dict]:
    """배분 워크센터 후보(7.7절). 출력: 목록의 dict `{wc_seq, wc_cd, wc_name, wc_kind, is_erp_wc, is_erp_reg, sort_no, crews: [crew_seq…]}`
    (정함). 모으기 ① ERP 워크센터 ② `md_item_proc_wc` ③ `wo_proc_wc`(그 공장·그 공정·사용) → 거르기(같은 공장, 사용 중 워크센터,
    사용 중 작업반 하나 이상, 워크센터구분이 ERP 워크센터와 같음) → 순서(ERP 워크센터 → ERP 등록 → `wo_proc_wc.sort_no`)."""
    s = _s(session)
    w = s.get(WoWorkorder, wo_seq)
    if w is None:
        return []
    erp_wc = s.get(MdWorkcenter, w.erp_wc_seq)
    cand: dict[int, dict] = {}

    def put(wc_seq: int, *, erp_reg: bool, sort_no: int) -> None:
        c = cand.setdefault(wc_seq, {"wc_seq": wc_seq, "is_erp_wc": wc_seq == w.erp_wc_seq, "is_erp_reg": False,
                                     "sort_no": 10**6})
        c["is_erp_reg"] = c["is_erp_reg"] or erp_reg
        c["sort_no"] = min(c["sort_no"], sort_no)

    put(w.erp_wc_seq, erp_reg=True, sort_no=0)  # ①
    for r in _proc_wc_rows(s, w):  # ②
        put(r["wc_seq"], erp_reg=True, sort_no=10**5)
    for r in s.scalars(select(WoProcWc).where(WoProcWc.plant_seq == w.plant_seq, WoProcWc.proc_seq == w.proc_seq,
                                              WoProcWc.use_yn == True)):  # noqa: E712  ③
        put(r.wc_seq, erp_reg=bool(r.is_erp), sort_no=r.sort_no or 0)
    out = []
    for c in cand.values():
        wc = s.get(MdWorkcenter, c["wc_seq"])
        if wc is None or wc.plant_seq != w.plant_seq or not wc.use_yn or wc.erp_deleted:
            continue
        if erp_wc is not None and wc.wc_kind != erp_wc.wc_kind:
            continue
        crews = crews_of_wc(wc.wc_seq, session=s)
        if not crews:
            continue
        c.update(wc_cd=wc.wc_cd, wc_name=wc.wc_name, wc_kind=wc.wc_kind, crews=crews)
        out.append(c)
    out.sort(key=lambda c: (not c["is_erp_wc"], not c["is_erp_reg"], c["sort_no"], c["wc_cd"]))
    return out


# ================================================================ 7.6절 배분


def _next_sort(s: Session, crew_seq: int, extra: dict[int, int]) -> int:
    """새로 들어간 작업반의 끝: 그 작업반 `배분`·`진행`의 최대 순서 + `wo.sort_gap`(이번 저장에서 먼저 붙인 것 포함)."""
    gap = _sy.env_int("wo.sort_gap", 10, session=s)
    opens = [status_cd(n, session=s) for n in ("배분", "진행")]
    mx = s.scalar(select(func.max(WoWorkorder.sort_no)).where(WoWorkorder.crew_seq == crew_seq,
                                                             WoWorkorder.status.in_(opens))) or 0
    mx = max(mx, extra.get(crew_seq, 0))
    extra[crew_seq] = mx + gap
    return mx + gap


def _shift_cd(s: Session, v: Any) -> str | None:
    if v in (None, ""):
        return None
    t = str(v).strip()
    if len(t) == 7 and t.isdigit():
        return t
    return _sy.code("2505", t, session=s)


def _log(s: Session, w: WoWorkorder, act: str, before: dict, after: dict, reason: str | None, user_seq: int | None,
         at: datetime) -> WoDispatchLog:
    row = WoDispatchLog(
        wo_seq=w.wo_seq, act=_sy.code("2509", act, session=s), wc_before=before.get("disp_wc_seq"),
        wc_after=after.get("disp_wc_seq"), crew_before=before.get("crew_seq"), crew_after=after.get("crew_seq"),
        start_before=before.get("plan_start"), start_after=after.get("plan_start"), end_before=before.get("plan_end"),
        end_after=after.get("plan_end"), shift_before=before.get("plan_shift"), shift_after=after.get("plan_shift"),
        sort_before=before.get("sort_no"), sort_after=after.get("sort_no"), reason=(reason or None) and reason[:500],
        acted_by=user_seq or 0, acted_at=at)
    s.add(row)
    s.flush()
    return row


DISP_COLS = ("disp_wc_seq", "crew_seq", "plan_start", "plan_end", "plan_shift", "sort_no", "dispatch_note")


def _snap(w: WoWorkorder) -> dict:
    return {c: getattr(w, c) for c in DISP_COLS}


def _order_key(s: Session, w: WoWorkorder) -> tuple:
    p = s.get(WoPlan, w.plan_seq)
    return (p.erp_plan_no if p else "", w.step_no if w.step_no is not None else 10**6, w.rework_step or 0, w.erp_wo_no)


def dispatch_warnings(w: WoWorkorder, wc: MdWorkcenter, crew: MdCrew, start: date, end: date, shift: str,
                      *, changed_start: bool, s: Session, today: date) -> list[str]:
    """7.6절의 막지 않는 경고(휴무·조업 패턴·작업반 겹침·납기일 넘김·앞 공정보다 이른 시작·용접사 미배정·지난 시작·중단)."""
    out = []
    no = w.erp_wo_no
    if w.is_stopped:
        out.append(f"{no}: 중단된 작업지시입니다")
    if changed_start and start < today:
        out.append(f"{no}: 예정 시작({start})이 오늘보다 이릅니다")
    if w.due_date is not None and end > w.due_date:
        out.append(f"{no}: 예정 종료가 납기일({w.due_date})보다 늦음")
    shift_name = _sy.code_name(shift, session=s)
    days = _days(start, end)
    rest = [d for d in days if not crew_day_kinds(crew, d, session=s)]
    if rest:
        out.append(f"{no}: 예정 기간 중 조업 없는 날 {len(rest)}일({rest[0]:%m-%d} 등)")
    if shift_name in ("야간", "주야") and any(crew_pattern(crew.crew_seq, d, session=s) == PATTERN_ONE for d in days):
        out.append(f"{no}: 야간 조업 없음 — 01-04에서 2교대 편성")
    opens = [status_cd(n, session=s) for n in ("배분", "진행")]
    over = [o.erp_wo_no for o in s.scalars(select(WoWorkorder).where(
        WoWorkorder.crew_seq == crew.crew_seq, WoWorkorder.status.in_(opens), WoWorkorder.wo_seq != w.wo_seq,
        WoWorkorder.plan_start <= end, WoWorkorder.plan_end >= start).order_by(WoWorkorder.sort_no))]
    if over:
        out.append(f"{no}: 작업반 {crew.crew_cd}에 예정이 겹치는 작업지시 {', '.join(over[:5])}" + (" 외" if len(over) > 5 else ""))
    if w.step_no is not None:
        canceled = status_cd("취소", session=s)
        for o in s.scalars(select(WoWorkorder).where(WoWorkorder.plan_seq == w.plan_seq, WoWorkorder.step_no < w.step_no,
                                                     WoWorkorder.status != canceled)):
            if o.plan_start is not None and start < o.plan_start:
                out.append(f"{no}: 앞 공정 {o.erp_wo_no}의 예정 시작({o.plan_start})보다 이른 시작")
                break
    if is_weld_wo(w, session=s):
        welder = _sy.code("2506", "용접사", session=s)
        released = _sy.code("2508", "해제", session=s)
        has = s.scalar(select(WoAssign.assign_seq).where(WoAssign.wo_seq == w.wo_seq, WoAssign.role == welder,
                                                         WoAssign.assign_status != released).limit(1))
        if has is None:
            out.append(f"{no}: 용접사 미배정 — POP 작업반 명단 전체가 후보, 자격은 용접 기록 때 04가 검사")
    return out


def wo_dispatch(wo_seqs: list[int], values: dict, reason: str | None, user: Any, *,
                session: Session | None = None) -> dict:
    """배분·배분변경(7.6절, 02-02 [저장]). `values` = {disp_wc_seq, crew_seq, plan_start, plan_end, plan_shift(2505 이름·코드),
    dispatch_note}. 여러 작업지시를 같은 값으로 배분하면 작업 순서는 생산계획번호 → 순서 차례로 작업반의 끝에 붙는다.

    출력(정함): `{dispatched: 배분 건수, changed: 배분변경 건수, unchanged: 바뀐 것이 없어 건너뛴 건수, warnings: [문구]}`.
    막는 것(한 건이라도 걸리면 전체를 되돌림): 필수 칸 → `Invalid`, 상태 `공정완료`·`완료`·`취소` → `Conflict`, 후보 밖 워크센터·사용 안 하는
    작업반·예정 시작 > 종료·예정 기간에 조업이 하루도 없음 → `Invalid`, `진행`에서 워크센터 바꿈 → `Conflict`, 배분변경인데 사유 없음 → `Invalid`.
    """
    s = _s(session)
    now = clock.now().replace(microsecond=0)
    today = clock.today()
    uid = _user_seq(user)
    for k, label in (("disp_wc_seq", "배분 워크센터"), ("crew_seq", "작업반"), ("plan_start", "예정 시작"),
                     ("plan_end", "예정 종료"), ("plan_shift", "조업")):
        if values.get(k) in (None, ""):
            raise Invalid(f"{label}을(를) 넣으십시오.")
    wc = s.get(MdWorkcenter, int(values["disp_wc_seq"]))
    crew = s.get(MdCrew, int(values["crew_seq"]))
    start, end = values["plan_start"], values["plan_end"]
    if isinstance(start, str):
        start = date.fromisoformat(start)
    if isinstance(end, str):
        end = date.fromisoformat(end)
    shift = _shift_cd(s, values["plan_shift"])
    note = (values.get("dispatch_note") or None) and str(values["dispatch_note"])[:200]
    if wc is None:
        raise Invalid("없는 워크센터입니다.")
    if crew is None or not crew.use_yn or crew.crew_seq not in crews_of_wc(wc.wc_seq, session=s):
        raise Invalid(f"작업반은 배분 워크센터 {wc.wc_cd}의 사용 중 작업반이어야 합니다.")
    if start > end:
        raise Invalid("예정 시작이 예정 종료보다 늦습니다.")
    if not any(crew_day_kinds(crew, d, session=s) for d in _days(start, end)):
        raise Invalid(f"예정 기간({start} ~ {end})에 작업반 {crew.crew_cd}의 조업이 하루도 없습니다(휴무·조업 패턴).")
    targets = []
    for seq in wo_seqs:
        w = s.get(WoWorkorder, int(seq))
        if w is None:
            raise Invalid("없는 작업지시입니다. 다시 조회하십시오.")
        targets.append(w)
    targets.sort(key=lambda w: _order_key(s, w))
    out = {"dispatched": 0, "changed": 0, "unchanged": 0, "warnings": []}
    sort_extra: dict[int, int] = {}
    for w in targets:
        st = status_nm(w.status, session=s)
        if st not in ("접수", "배분", "진행"):
            raise Conflict(f"{w.erp_wo_no}은(는) {st} 상태라 배분 값을 바꿀 수 없습니다.")
        if wc.wc_seq not in {c["wc_seq"] for c in wo_candidates(w.wo_seq, session=s)}:
            raise Invalid(f"{w.erp_wo_no}: 워크센터 {wc.wc_cd}은(는) 배분 후보가 아닙니다(02-07 공정별배분워크센터등록).")
        before = _snap(w)
        first = st == "접수"
        if st == "진행" and w.disp_wc_seq not in (None, wc.wc_seq):
            raise Conflict(f"{w.erp_wo_no}은(는) 진행 중이라 배분 워크센터를 바꿀 수 없습니다(실적이 이미 ERP에 갔습니다).")
        crew_changed = not first and w.crew_seq != crew.crew_seq
        dates_changed = not first and (w.plan_start != start or w.plan_end != end)
        wc_changed = not first and w.disp_wc_seq != wc.wc_seq
        other_changed = not first and (w.plan_shift != shift or (w.dispatch_note or None) != note)
        if not first and not (crew_changed or dates_changed or wc_changed or other_changed):
            out["unchanged"] += 1
            continue
        if (crew_changed or dates_changed or wc_changed) and not (reason or "").strip():
            raise Invalid(f"{w.erp_wo_no}: 예정일·작업반·워크센터를 바꿀 때는 바꾼 사유를 넣으십시오.")
        out["warnings"] += dispatch_warnings(w, wc, crew, start, end, shift, changed_start=first or w.plan_start != start,
                                             s=s, today=today)
        if st == "진행" and crew_changed:
            out["warnings"].append(f"{w.erp_wo_no}: 열린 작업은 POP에서 먼저 종료")
        w.disp_wc_seq, w.crew_seq, w.plan_start, w.plan_end, w.plan_shift = wc.wc_seq, crew.crew_seq, start, end, shift
        w.dispatch_note = note
        if first or crew_changed:
            w.sort_no = _next_sort(s, crew.crew_seq, sort_extra)
        old_status = w.status
        if first:
            w.status = status_cd("배분", session=s)
            w.status_at = now
            w.dispatched_at = w.dispatched_at or now
            w.dispatched_by = w.dispatched_by or uid
        s.flush()
        after = _snap(w)
        lg = _log(s, w, "배분" if first else "변경", before, after, reason, uid, now)
        add_hist(w, "배분" if first else "배분변경", old_status, w.status, src_kind=SRC, user_seq=uid, reason=reason, at=now,
                 session=s)
        out["dispatched" if first else "changed"] += 1
        if crew_changed or dates_changed:
            r = wo_assign_recheck(w.wo_seq, trigger="작업반변경" if crew_changed else "일정변경", user=user, session=s)
            if r["blocked"]:
                out["warnings"].append(f"{w.erp_wo_no}: 용접사 {r['blocked']}명 자격 차단 → 자격만료")
        act = "배분" if first else "배분변경"
        wo_notify("WO-DISPATCHED", w, wo_recipients(w.plant_seq, crews=(crew.crew_seq,), leaders=(crew.crew_seq,), session=s),
                  wo_params(w, session=s, action=act), f"WO-DISPATCHED:{w.wo_seq}:{lg.log_seq}", session=s)
        if crew_changed and before["crew_seq"]:
            wo_notify("WO-DISPATCHED", w, wo_recipients(w.plant_seq, crews=(before["crew_seq"],),
                                                        leaders=(before["crew_seq"],), session=s),
                      _moved_params(w, s), f"WO-DISPATCHED:{w.wo_seq}:{lg.log_seq}:old", session=s)
    return out


def _moved_params(w: WoWorkorder, s: Session) -> dict:
    """옛 작업반에 가는 줄(7.6절 "다른 반으로 옮김"). 줄 틀(7.12절)의 `{action}` 자리에 들어간다."""
    return wo_params(w, session=s, action="다른 반으로 옮김")


def wo_dispatch_cancel(wo_seq: int, reason: str | None, user: Any, *, session: Session | None = None) -> dict:
    """배분취소(7.6절): 상태 `배분`만, 사유 필수. 배분 칸·작업 순서를 비우고 배정을 모두 `해제`, 상태 `접수`, 이력·작업반 알림.
    출력(정함): `{released: 해제한 배정 수}`."""
    s = _s(session)
    now = clock.now().replace(microsecond=0)
    uid = _user_seq(user)
    w = s.get(WoWorkorder, wo_seq)
    if w is None:
        raise Invalid("없는 작업지시입니다.")
    if status_nm(w.status, session=s) != "배분":
        raise Conflict(f"{w.erp_wo_no}: 배분취소는 상태가 배분인 작업지시만 됩니다.")
    if not (reason or "").strip():
        raise Invalid("배분취소 사유를 넣으십시오.")
    before = _snap(w)
    old_crew = w.crew_seq
    for c in DISP_COLS:
        setattr(w, c, None)
    old = w.status
    w.status = status_cd("접수", session=s)
    w.status_at = now
    n = _release_all(s, w, "배분취소", uid, now)
    s.flush()
    lg = _log(s, w, "배분취소", before, {}, reason, uid, now)
    add_hist(w, "배분취소", old, w.status, src_kind=SRC, user_seq=uid, reason=reason, at=now, session=s)
    wo_notify("WO-DISPATCHED", w, wo_recipients(w.plant_seq, crews=(old_crew,), leaders=(old_crew,), session=s),
              wo_params(w, session=s, action="배분취소"), f"WO-DISPATCHED:{w.wo_seq}:{lg.log_seq}", session=s)
    return {"released": n}


def _release_all(s: Session, w: WoWorkorder, why: str, uid: int | None, now: datetime) -> int:
    released = _sy.code("2508", "해제", session=s)
    n = 0
    for a in s.scalars(select(WoAssign).where(WoAssign.wo_seq == w.wo_seq, WoAssign.assign_status != released)):
        a.assign_status, a.released_by, a.released_at, a.release_reason = released, uid, now, why
        n += 1
    return n


def wo_resequence(crew_seq: int, wo_seqs: list[int], user: Any, *, session: Session | None = None) -> dict:
    """순서 바꾸기(7.6절 `wo_resequence`, 02-03 [저장]). `wo_seqs` = 그 작업반의 `배분`·`진행` 행 **전체**를 새 순서대로.
    빠진 행이 있거나 다른 작업반 행이 섞이면 `Invalid`. `wo.sort_gap` 간격(10, 20 …)으로 다시 매기고 바뀐 행마다
    `wo_dispatch_log`(순서변경)과 상태 이력(배분변경)을 남긴다. 반장은 자기가 반장인 작업반만(`Forbidden`). 출력(정함): `{changed: n}`."""
    s = _s(session)
    need_crew(user, crew_seq, "순서를 바꾸", session=s)
    now = clock.now().replace(microsecond=0)
    uid = _user_seq(user)
    gap = _sy.env_int("wo.sort_gap", 10, session=s)
    opens = [status_cd(n, session=s) for n in ("배분", "진행")]
    rows = {w.wo_seq: w for w in s.scalars(select(WoWorkorder).where(WoWorkorder.crew_seq == crew_seq,
                                                                    WoWorkorder.status.in_(opens)))}
    given = [int(x) for x in wo_seqs]
    if len(set(given)) != len(given) or set(given) != set(rows):
        missing = [rows[k].erp_wo_no for k in rows if k not in given]
        raise Invalid("작업반의 배분·진행 작업지시 전체를 순서대로 주십시오"
                      + (f"(빠진 것: {', '.join(missing[:5])})" if missing else "(다른 작업반이나 다른 상태의 행이 섞였습니다)") + ".")
    changed = 0
    for i, seq in enumerate(given, start=1):
        w = rows[seq]
        new = i * gap
        if w.sort_no == new:
            continue
        before = _snap(w)
        w.sort_no = new
        s.flush()
        _log(s, w, "순서변경", before, _snap(w), None, uid, now)
        add_hist(w, "배분변경", w.status, w.status, src_kind=SRC, user_seq=uid,
                 reason=f"작업 순서 {before['sort_no'] if before['sort_no'] is not None else '-'} → {new}", at=now, session=s)
        changed += 1
    return {"changed": changed}


# ================================================================ 7.8절 배정과 용접사 자격 검사


def _welder_check(worker_seq: int, process: str, wps_no: str | None, d: date, s: Session) -> dict | None:
    """04 `welder_check(worker_seq, weld_process, wps_no, d)`를 부르는 자리. 04가 아직 없으면(`NotImplementedError`) None —
    부른 쪽이 그 줄을 `경고`("자격 검사 미구현(04)")로 다룬다. 조용히 `허용`으로 넘기지 않는다."""
    from ..wd import services as wd_s

    try:
        return wd_s.welder_check(worker_seq, process, wps_no, d, session=s)
    except NotImplementedError:
        return None


def _joints(wo_seq: int, s: Session) -> list[dict]:
    from ..wd import services as wd_s

    try:
        return wd_s.joint_list(wo_seq, session=s)
    except NotImplementedError:
        return []


def _judge(r1: dict | None, r2: dict | None, warn_in_period: bool) -> tuple[str, str]:
    """(결과, 내용). d1 판정이 만료·취소·자격없음 → 차단, d1 유효·만료임박인데 d2가 `만료` → 경고(설정이 켜져 있으면), 그 밖 → 허용."""
    if r1 is None or r2 is None:
        return "경고", "자격 검사 미구현(04)"
    res1, res2 = r1.get("result"), r2.get("result")
    exp = r1.get("expire_date") or r2.get("expire_date")
    if res1 in BAD:
        return "차단", f"{r1.get('message') or res1} — 배정할 수 없습니다"
    if res2 == "만료":  # 7.8절: 경고는 예정 기간 안에 `만료`될 때만(d2가 취소·자격없음이어도 d1이 괜찮으면 표의 "그 밖" → 허용)
        if warn_in_period:
            return "경고", f"예정 기간 안 만료 {r2.get('expire_date') or exp or ''}".strip()
        return "허용", r2.get("message") or ""
    if res1 == "만료임박" or res2 == "만료임박":
        return "허용", f"만료임박 {exp or ''}".strip()
    return "허용", r1.get("message") or ""


def wo_assign_check(wo_seq: int, worker_seq: int, role: str, *, trigger: str = "배정", checked_by: int | None = None,
                    job_run_seq: int | None = None, assign_seq: int | None = None, session: Session | None = None) -> dict:
    """사람 하나의 자격 검사(7.8절). 공정이 `wo.weld_proc_cds`에 있는 작업지시의 역할 `용접사`만 검사한다.

    04 `joint_list(wo_seq)`에서 (용접 프로세스, WPS, Rev)를 중복 없이 모으고 이음 수를 센다. 각 줄마다 04 `welder_check`를 두 번 부른다:
    d1 = max(오늘, 예정 시작), d2 = 예정 종료(예정이 비면 d1 = d2 = 오늘). 줄마다 `wo_assign_check` 한 줄(차단된 시도도). 이음이 없으면
    `경고`("이음 미등록 — 자격 검사 못 함") 한 줄. 한 사람의 결과는 줄들 중 가장 나쁜 것.

    출력(정함): `{subject: bool, result: 허용·경고·차단 | None, message, check_seqs: [..], lines: [{process, wps_no, wps_rev, joint_count,
    welder_result, welder_result_end, expire_date, result, message}]}`. 검사 대상이 아니면 `subject` 거짓, `result` None(기록 없음).
    """
    s = _s(session)
    w = s.get(WoWorkorder, wo_seq)
    role_cd = role if (len(str(role)) == 7 and str(role).isdigit()) else _sy.code("2506", role, session=s)
    out = {"subject": False, "result": None, "message": "", "check_seqs": [], "lines": []}
    if w is None or _sy.code_name(role_cd, session=s) != "용접사" or not is_weld_wo(w, session=s):
        return out
    out["subject"] = True
    today = clock.today()
    d1 = max(today, w.plan_start) if w.plan_start else today
    d2 = w.plan_end if w.plan_end else d1
    if d2 < d1:
        d2 = d1
    groups: dict[tuple, int] = {}
    for j in _joints(wo_seq, s):
        for p in (j.get("weld_processes") or []):
            k = (p, j.get("wps_no") or "", j.get("wps_rev") or "")
            groups[k] = groups.get(k, 0) + 1
    warn_in_period = _sy.env_bool("wo.qual_warn_in_period", True, session=s)
    try_key = str(uuid.uuid4())
    now = clock.now().replace(microsecond=0)
    lines = []
    if not groups:
        lines.append(({"process": "", "wps_no": "", "wps_rev": "", "joint_count": 0}, None, None, "경고",
                      "이음 미등록 — 자격 검사 못 함"))
    for (proc, wps_no, wps_rev), n in sorted(groups.items()):
        r1 = _welder_check(worker_seq, proc, wps_no or None, d1, s)
        r2 = _welder_check(worker_seq, proc, wps_no or None, d2, s) if r1 is not None else None
        res, msg = _judge(r1, r2, warn_in_period)
        if res != "허용" or not msg:
            msg = f"{proc} {msg}".strip()
        lines.append(({"process": proc, "wps_no": wps_no, "wps_rev": wps_rev, "joint_count": n}, r1, r2, res, msg))
    worst = "허용"
    for key, r1, r2, res, msg in lines:
        row = WoAssignCheck(
            try_key=try_key, wo_seq=wo_seq, worker_seq=worker_seq, role=role_cd, assign_seq=assign_seq,
            trigger=_sy.code("2511", trigger, session=s), joint_count=key["joint_count"], weld_process=key["process"][:10],
            wps_no=key["wps_no"][:30], wps_rev=key["wps_rev"][:5], check_from=d1, check_to=d2,
            welder_result=((r1 or {}).get("result") or ("미구현" if key["process"] else ""))[:10],
            welder_result_end=((r2 or {}).get("result") or ("미구현" if key["process"] else ""))[:10],
            qual_no=(r1 or {}).get("qual_no"), expire_date=(r1 or {}).get("expire_date") or (r2 or {}).get("expire_date"),
            last_used_date=(r1 or {}).get("last_used_date"), result=_sy.code("2507", res, session=s), message=msg[:500],
            checked_by=checked_by, job_run_seq=job_run_seq, checked_at=now)
        s.add(row)
        s.flush()
        out["check_seqs"].append(row.check_seq)
        out["lines"].append({**key, "welder_result": row.welder_result, "welder_result_end": row.welder_result_end,
                             "expire_date": row.expire_date, "result": res, "message": msg})
        if RANK[res] > RANK[worst]:
            worst = res
    out["result"] = worst
    out["message"] = "; ".join(ln["message"] for ln in out["lines"] if ln["result"] == worst and ln["message"]) or worst
    return out


def _blocked_notify(s: Session, w: WoWorkorder, worker_seq: int, chk: dict, user_seq: int | None, *, by_batch: bool) -> None:
    """`WO-ASSIGN-BLOCKED`(7.8절): 배정한 사람(배치는 생산관리), 작업반 반장, 용접관리(`WELDENG`). 작업자 본인에게는 보내지 않는다."""
    wk = s.get(MdWorker, worker_seq)
    bad = next((ln for ln in chk["lines"] if ln["result"] == "차단"), {})
    groups = ("WELDENG", "PRODCTL") if by_batch else ("WELDENG",)
    rec = wo_recipients(w.plant_seq, groups=groups, leaders=(w.crew_seq,), users=(user_seq,), session=s)
    wo_notify("WO-ASSIGN-BLOCKED", w, rec,
              wo_params(w, session=s, worker_name=wk.worker_name if wk else "", emp_no=wk.emp_no if wk else "",
                        process=bad.get("process", ""), welder_result=bad.get("welder_result", ""),
                        expire_date=bad.get("expire_date") or "", message=chk["message"]),
              f"WO-ASSIGN-BLOCKED:{w.wo_seq}:{worker_seq}:{chk['check_seqs'][0] if chk['check_seqs'] else 0}", session=s)


def wo_assign_add(wo_seq: int, worker_seq: int, role: str, user: Any, *, is_lead: bool = False,
                  session: Session | None = None) -> dict:
    """배정 인원 넣기(7.8절 "새 배정"). 용접 공정의 `용접사`면 먼저 자격 검사를 한다. 차단이면 `wo_assign` 행을 만들지 않고 검사 기록과
    `WO-ASSIGN-BLOCKED`만 남긴다(예외를 내지 않는다 — 기록·알림이 되돌려지지 않게). 차단을 넘기는 길은 없다.

    출력(정함): `{ok: bool, assign_seq, result(허용·경고·차단·None), message, from_other_crew}`.
    막는 것: 상태 `공정완료`·`완료`·`취소` → `Conflict`, 없는·재직이 아닌 작업자, 같은 (사람, 역할)이 이미 배정 → `Invalid`,
    반장이 자기 작업반이 아닌 작업지시 → `Forbidden`."""
    s = _s(session)
    w = s.get(WoWorkorder, wo_seq)
    if w is None:
        raise Invalid("없는 작업지시입니다.")
    need_crew(user, w.crew_seq, "배정", session=s)
    st = status_nm(w.status, session=s)
    if st not in ("접수", "배분", "진행"):
        raise Conflict(f"{w.erp_wo_no}은(는) {st} 상태라 배정을 바꿀 수 없습니다.")
    wk = s.get(MdWorker, worker_seq) if worker_seq else None
    if wk is None:
        raise Invalid("없는 작업자입니다.")
    if not worker_active(worker_seq, w.plan_start or clock.today(), session=s):
        raise Invalid(f"{wk.worker_name}은(는) 재직 중이 아니거나 계약기간 밖입니다.")
    role_cd = role if (len(str(role)) == 7 and str(role).isdigit()) else _sy.code("2506", role, session=s)
    released = _sy.code("2508", "해제", session=s)
    dup = s.scalar(select(WoAssign.assign_seq).where(WoAssign.wo_seq == wo_seq, WoAssign.worker_seq == worker_seq,
                                                     WoAssign.role == role_cd, WoAssign.assign_status != released))
    if dup is not None:
        raise Invalid(f"{wk.worker_name}은(는) 이미 {_sy.code_name(role_cd, session=s)}(으)로 배정되어 있습니다.")
    uid = _user_seq(user)
    other = False
    if w.crew_seq:
        other = worker_seq not in {m["worker_seq"] for m in crew_members(w.crew_seq, w.plan_start or clock.today(), session=s)}
    chk = wo_assign_check(wo_seq, worker_seq, role_cd, trigger="배정", checked_by=uid, session=s)
    if chk["result"] == "차단":
        _blocked_notify(s, w, worker_seq, chk, uid, by_batch=False)
        return {"ok": False, "assign_seq": None, "result": "차단", "message": f"{wk.worker_name}: {chk['message']}",
                "from_other_crew": other}
    now = clock.now().replace(microsecond=0)
    has_lead = s.scalar(select(WoAssign.assign_seq).where(WoAssign.wo_seq == wo_seq, WoAssign.is_lead == True,  # noqa: E712
                                                          WoAssign.assign_status != released).limit(1))
    lead = bool(is_lead) or has_lead is None
    if lead and has_lead is not None:
        for a in s.scalars(select(WoAssign).where(WoAssign.wo_seq == wo_seq, WoAssign.is_lead == True)):  # noqa: E712
            a.is_lead = False
    a = WoAssign(wo_seq=wo_seq, worker_seq=worker_seq, role=role_cd, is_lead=lead, from_other_crew=other,
                 assign_status=_sy.code("2508", "배정", session=s),
                 check_result=_sy.code("2507", chk["result"], session=s) if chk["result"] else None,
                 last_check_seq=chk["check_seqs"][-1] if chk["check_seqs"] else None, assigned_by=uid or 0, assigned_at=now)
    s.add(a)
    s.flush()
    for cs in chk["check_seqs"]:
        row = s.get(WoAssignCheck, cs)
        row.assign_seq = a.assign_seq
    msg = f"{wk.worker_name} 배정" + (f" (경고: {chk['message']})" if chk["result"] == "경고" else "")
    return {"ok": True, "assign_seq": a.assign_seq, "result": chk["result"], "message": msg, "from_other_crew": other}


def wo_assign_release(assign_seq: int, reason: str | None, user: Any, *, session: Session | None = None) -> None:
    """배정 해제([해제]). 배정상태 `해제`, 해제한 사람·일시·사유."""
    s = _s(session)
    a = s.get(WoAssign, assign_seq)
    if a is None:
        raise Invalid("없는 배정입니다. 다시 조회하십시오.")
    w = s.get(WoWorkorder, a.wo_seq)
    need_crew(user, w.crew_seq if w else None, "배정 해제", session=s)
    released = _sy.code("2508", "해제", session=s)
    if a.assign_status == released:
        return
    a.assign_status, a.released_by, a.released_at = released, _user_seq(user), clock.now().replace(microsecond=0)
    a.release_reason = ((reason or "").strip() or "해제")[:200]
    if a.is_lead:
        a.is_lead = False
        nxt = s.scalars(select(WoAssign).where(WoAssign.wo_seq == a.wo_seq, WoAssign.assign_status != released,
                                               WoAssign.assign_seq != a.assign_seq).order_by(WoAssign.assign_seq)).first()
        if nxt is not None:
            nxt.is_lead = True
    s.flush()


def recheck_one(a: WoAssign, w: WoWorkorder, *, trigger: str, user_seq: int | None, job_run_seq: int | None,
                notify: bool, by_batch: bool, s: Session) -> dict:
    """이미 있는 배정 하나의 재검사(7.8절 "이미 있는 배정"): 차단 → `자격만료`, 허용·경고 → `배정`. 출력 `{result, recovered, changed}`."""
    chk = wo_assign_check(w.wo_seq, a.worker_seq, a.role, trigger=trigger, checked_by=user_seq, job_run_seq=job_run_seq,
                          assign_seq=a.assign_seq, session=s)
    if not chk["subject"]:
        return {"result": None, "recovered": False, "changed": False}
    expired = _sy.code("2508", "자격만료", session=s)
    before = a.assign_status
    a.check_result = _sy.code("2507", chk["result"], session=s)
    a.last_check_seq = chk["check_seqs"][-1] if chk["check_seqs"] else a.last_check_seq
    a.assign_status = expired if chk["result"] == "차단" else _sy.code("2508", "배정", session=s)
    s.flush()
    if chk["result"] == "차단" and notify:
        _blocked_notify(s, w, a.worker_seq, chk, user_seq, by_batch=by_batch)
    return {"result": chk["result"], "recovered": before == expired and a.assign_status != expired,
            "changed": before != a.assign_status}


def wo_assign_recheck(wo_seq: int, *, trigger: str = "배정", user: Any = None, job_run_seq: int | None = None,
                      notify: bool = True, session: Session | None = None) -> dict:
    """작업지시의 `용접사` 배정(배정·자격만료) 모두 재검사([자격 다시 확인], 배분변경의 일정변경·작업반변경).
    출력(정함): `{checked, blocked, warned, recovered}`."""
    s = _s(session)
    w = s.get(WoWorkorder, wo_seq)
    out = {"checked": 0, "blocked": 0, "warned": 0, "recovered": 0}
    if w is None:
        return out
    welder = _sy.code("2506", "용접사", session=s)
    live = [_sy.code("2508", n, session=s) for n in ("배정", "자격만료")]
    for a in list(s.scalars(select(WoAssign).where(WoAssign.wo_seq == wo_seq, WoAssign.role == welder,
                                                   WoAssign.assign_status.in_(live)).order_by(WoAssign.assign_seq))):
        r = recheck_one(a, w, trigger=trigger, user_seq=_user_seq(user), job_run_seq=job_run_seq, notify=notify,
                        by_batch=user is None, s=s)
        if r["result"] is None:
            continue
        out["checked"] += 1
        out["blocked"] += r["result"] == "차단"
        out["warned"] += r["result"] == "경고"
        out["recovered"] += bool(r["recovered"])
    return out


__all__ = [
    "crew_scope", "need_crew", "crew_pattern", "crew_day_kinds", "wo_candidates", "dispatch_warnings", "wo_dispatch",
    "wo_dispatch_cancel", "wo_resequence", "wo_assign_check", "wo_assign_add", "wo_assign_release", "wo_assign_recheck",
    "recheck_one",
]
