"""01 기본관리(md)가 다른 문서에 주는 처리 — MES 01 9.5절 "작업자·작업반·조업"과 "기준정보 조회".

02~06은 이 파일을 직접 부르지 않고 `from mes.core import …`로 가져온다(구현 안내 5절). 이 파일은 `mes.core`를 import하지 않는다.
표준류·도면 처리(`doc_*`)는 `doc_services.py`가 따로 맡는다.

## 규약

- 세션: 모든 처리가 키워드 인자 `session=`을 받고, 없으면 `plant_common.db.current_session()`을 쓴다. 커밋하지 않는다(`mes/core.py` 머리말).
- 인자가 `seq | 코드`인 처리는 `int`면 키, `str`이면 코드로 찾는다. **찾지 못하면 예외 없이 `None`**(없을 때의 판단은 부르는 쪽 몫).
- 반환: 행 하나를 주는 처리는 **ORM 행**(`MdItem` …), 목록·묶음을 주는 처리는 **dict(목록)**다. dict에는 9.5절이 적은 키에 부르는 쪽이
  자주 쓰는 코드·이름을 더해 두었다(키를 더하는 것만 한다. 지우거나 이름을 바꾸지 않는다).

## 삭제 표시(`erp_deleted`)와 사용여부(`use_yn`) — 7.8절 "삭제" 행

- **마스터 행**(사업단위·부서·사원·거래처·품목·창고·공정·공정흐름유형·워크센터·검사항목·불량유형·불량원인)은 ERP가 지워도 지우지 않는다
  (`use_yn` 0 또는 `erp_deleted` 1로 둔다). 옛 기록이 가리키는 행이 이름을 잃지 않게 하려고 **그대로 돌려준다.** 새 입력에 쓰는 쪽이
  `use_yn`·`erp_deleted`를 보고 막는다(9.5절 "행(사용여부 포함)").
- **연결 행**(품목별공정흐름유형, 공정흐름유형의 순서, 제품별공정별워크센터, BOM, 공정별검사항목)은 `erp_deleted` 1이면 **조회와 처리에서 뺀다.**
- 작업반(`md_crew`)은 `use_yn` 0이면 `crews_of_wc`에서 뺀다. `crew_get`은 돌려준다.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db import current_session

from ..sy import services as _sy
from .models import (
    MdBom, MdCrew, MdCrewMember, MdCrewShift, MdCust, MdDefectCause, MdDefectType, MdInspItem, MdItem, MdItemProcWc,
    MdItemRouting, MdPlant, MdPlantCalendar, MdProc, MdProcInspItem, MdRouting, MdRoutingStep, MdShift, MdWh, MdWorkcenter,
    MdWorker,
)

# 조업 계산이 쓰는 코드 이름(1506 조업구분, 1507 조업패턴, 1508 달력구분)
SHIFT_DAY = "주간"
SHIFT_NIGHT = "야간"
SHIFT_OFF = "조업외"
PATTERN_ONE = "1교대(주간)"
PATTERN_TWO = "2교대(주간·야간)"
PATTERN_REST = "휴무"
CAL_REST = "휴무일"
CAL_EXTRA = "특근일"


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _d(v: date | datetime | None) -> date:
    if v is None:
        return clock.today()
    return v.date() if isinstance(v, datetime) else v


def _by_key(s: Session, model, _pk_attr, code_attr, key: int | str | None):
    """`int`면 키, `str`이면 코드로 행 하나. 없으면 None."""
    if key is None or isinstance(key, bool):
        return None
    if isinstance(key, int):
        return s.get(model, key)
    return s.scalars(select(model).where(getattr(model, code_attr) == key)).first()


def _by_code(s: Session, model, code_attr, cd: str | None):
    if cd is None:
        return None
    return s.scalars(select(model).where(getattr(model, code_attr) == cd)).first()


# ================================================================ 작업자·작업반·조업 (9.5절)


def worker_get(key: int | str, *, session: Session | None = None) -> MdWorker | None:
    """작업자 행(`MdWorker`). `int` = worker_seq, `str` = 사번(emp_no). 없으면 None."""
    return _by_key(_s(session), MdWorker, "worker_seq", "emp_no", key)


def worker_active(worker_seq: int, d: date | datetime | None = None, *, session: Session | None = None) -> bool:
    """재직(2003 `재직`)이고 계약기간 안(`contract_from` ≤ d ≤ `contract_to`, 빈 쪽은 제한 없음)이면 True. 작업자가 없으면 False."""
    s = _s(session)
    w = s.get(MdWorker, worker_seq) if worker_seq is not None else None
    if w is None or w.erp_deleted:
        return False
    if _sy.code_name(w.work_status, session=s) != "재직":
        return False
    day = _d(d)
    if w.contract_from is not None and day < w.contract_from:
        return False
    if w.contract_to is not None and day > w.contract_to:
        return False
    return True


def crew_get(key: int | str, *, session: Session | None = None) -> MdCrew | None:
    """작업반 행(`MdCrew`). `int` = crew_seq. `str`을 주면 작업반코드(`WC150-A`)로 찾는다(공장이 달라도 코드가 같으면 첫 행)."""
    return _by_key(_s(session), MdCrew, "crew_seq", "crew_cd", key)


def crews_of_wc(wc_seq: int, *, session: Session | None = None) -> list[int]:
    """워크센터의 사용 중 작업반 `[crew_seq]`(순서 → 키 순)."""
    s = _s(session)
    q = (select(MdCrew.crew_seq).where(MdCrew.wc_seq == wc_seq, MdCrew.use_yn == True)  # noqa: E712
         .order_by(MdCrew.sort_order, MdCrew.crew_seq))
    return list(s.scalars(q))


def crew_members(crew_seq: int, d: date | datetime | None = None, *, session: Session | None = None) -> list[dict]:
    """그날(`from_date` ≤ d, `to_date` 없음 또는 ≥ d)의 작업반 명단. `[{worker_seq, is_primary}]`(주 작업반 먼저, 작업자 키 순)."""
    s = _s(session)
    day = _d(d)
    q = (select(MdCrewMember).where(MdCrewMember.crew_seq == crew_seq, MdCrewMember.from_date <= day)
         .order_by(MdCrewMember.is_primary.desc(), MdCrewMember.worker_seq, MdCrewMember.from_date.desc()))
    out: list[dict] = []
    seen: set[int] = set()
    for m in s.scalars(q):
        if m.to_date is not None and m.to_date < day:
            continue
        if m.worker_seq in seen:
            continue
        seen.add(m.worker_seq)
        out.append({"worker_seq": m.worker_seq, "is_primary": bool(m.is_primary)})
    return out


def crew_leader(crew_seq: int, *, session: Session | None = None) -> dict | None:
    """작업반의 반장 `{worker_seq, user_seq}`. `user_seq`는 관리 화면 계정(없으면 None). 작업반이 없거나 반장이 비면 None."""
    s = _s(session)
    c = s.get(MdCrew, crew_seq) if crew_seq is not None else None
    if c is None or c.leader_worker_seq is None:
        return None
    return {"worker_seq": c.leader_worker_seq, "user_seq": _sy.user_of_worker(c.leader_worker_seq, session=s)}


# ---------------------------------------------------------------- 조업시간 계산 (7.9절)


def _shift_def(s: Session, plant_seq: int, kind: str, on: date) -> MdShift | None:
    """그 공장·조업구분의 `on`날 유효한 정의(적용시작일이 가장 늦은 사용 중인 행)."""
    q = (select(MdShift).where(MdShift.plant_seq == plant_seq, MdShift.shift_kind == _sy.code("1506", kind, session=s), MdShift.use_yn == True,  # noqa: E712
                               MdShift.valid_from <= on).order_by(MdShift.valid_from.desc()))
    return s.scalars(q).first()


def _pattern(s: Session, crew_seq: int, on: date) -> str:
    q = (select(MdCrewShift).where(MdCrewShift.crew_seq == crew_seq, MdCrewShift.from_date <= on)
         .order_by(MdCrewShift.from_date.desc()))
    for r in s.scalars(q):
        if r.to_date is None or r.to_date >= on:
            return _sy.code_name(r.pattern, session=s) or PATTERN_ONE
    return PATTERN_ONE  # 7.9절 2번: 작업반의 패턴 행이 없으면 1교대(주간)


def _kinds_of(s: Session, crew: MdCrew, on: date) -> list[str]:
    """근무일 `on`에 그 작업반이 일하는 조업구분(7.9절 2번). 패턴, 공장 달력(휴무일은 빼고 특근일은 더한다)."""
    pattern = _pattern(s, crew.crew_seq, on)
    kinds = {PATTERN_ONE: [SHIFT_DAY], PATTERN_TWO: [SHIFT_DAY, SHIFT_NIGHT], PATTERN_REST: []}.get(pattern, [SHIFT_DAY])
    cal = s.get(MdPlantCalendar, (crew.plant_seq, on))
    if cal is not None:
        target = _sy.code_name(cal.target_shift, session=s) if cal.target_shift else None
        kind = _sy.code_name(cal.cal_kind, session=s)
        if kind == CAL_REST:
            kinds = [k for k in kinds if target is not None and k != target]
        elif kind == CAL_EXTRA:
            # 특근일: 대상이 정해졌으면 그 조업을, `모두`(NULL)면 패턴의 조업(휴무 패턴은 주간)을 더한다
            add = [target] if target else (kinds if kinds else [SHIFT_DAY])
            kinds = [k for k in (SHIFT_DAY, SHIFT_NIGHT) if k in kinds or k in add]
    return kinds


def _window(sh: MdShift, on: date) -> tuple[datetime, datetime]:
    start = datetime.combine(on, sh.start_time)
    end = datetime.combine(on, sh.end_time)
    if end <= start:  # 자정을 넘는다(종료 ≤ 시작)
        end += timedelta(days=1)
    return start, end


def _breaks(sh: MdShift, start_at: datetime) -> list[dict]:
    out = []
    for f, t in ((sh.break1_from, sh.break1_to), (sh.break2_from, sh.break2_to)):
        if f is None or t is None:
            continue
        b0 = datetime.combine(start_at.date(), f)
        if b0 < start_at:  # 시작 시각보다 이르면 다음 날(야간의 00:00~01:00)
            b0 += timedelta(days=1)
        b1 = datetime.combine(b0.date(), t)
        if b1 <= b0:
            b1 += timedelta(days=1)
        out.append({"start_at": b0, "end_at": b1})
    return out


def shift_of(crew_seq: int, at: datetime, *, session: Session | None = None) -> dict:
    """작업반의 `at` 시각 조업(7.9절): `{work_date, shift_kind, start_at, end_at, elapsed_min, breaks[], pattern}`.

    - `shift_kind`: `주간`·`야간`·`조업외`. 조업외면 `start_at`·`end_at`은 None, `elapsed_min` 0, `breaks` [], `work_date`는 `at`의 날짜.
    - 근무일 후보는 `at`의 전날과 당일이다(자정을 넘는 야간의 새벽은 전날의 근무일). 후보 근무일마다 작업반의 패턴
      (`md_crew_shift`, 없으면 1교대)과 공장 달력(휴무일·특근일)으로 그날 일하는 조업을 정하고, 그 창 `[시작, 종료)`에 `at`이 들면 그 조업이다.
    - `elapsed_min` = `at` − 시작 − 그 사이에 지난 휴게(분). `breaks[]`는 `[{start_at, end_at}]`(날짜가 붙은 시각).
    - 공장에 조업구분이 없거나 작업반이 없으면 조업외.
    - `at`의 시각을 그대로 쓴다(공용 `clock`의 한국 표준시, 시간대 없음).
    """
    s = _s(session)
    crew = s.get(MdCrew, crew_seq) if crew_seq is not None else None
    off = {"work_date": at.date(), "shift_kind": SHIFT_OFF, "start_at": None, "end_at": None, "elapsed_min": 0, "breaks": [],
           "pattern": None}
    if crew is None:
        return off
    for work_date in (at.date() - timedelta(days=1), at.date()):
        for kind in _kinds_of(s, crew, work_date):
            sh = _shift_def(s, crew.plant_seq, kind, work_date)
            if sh is None:
                continue
            start_at, end_at = _window(sh, work_date)
            if not (start_at <= at < end_at):
                continue
            brks = _breaks(sh, start_at)
            elapsed = (at - start_at).total_seconds() / 60
            for b in brks:  # at까지 지난 휴게를 뺀다(휴게 중이면 휴게 시작까지만)
                if at > b["start_at"]:
                    elapsed -= (min(at, b["end_at"]) - b["start_at"]).total_seconds() / 60
            return {"work_date": work_date, "shift_kind": kind, "start_at": start_at, "end_at": end_at,
                    "elapsed_min": max(int(elapsed), 0), "breaks": brks, "pattern": _pattern(s, crew.crew_seq, work_date)}
    off["pattern"] = _pattern(s, crew.crew_seq, at.date())
    return off


# ================================================================ 기준정보 조회 (9.5절)


def md_item(key: int | str, *, session: Session | None = None) -> MdItem | None:
    """품목 행. `int` = item_seq, `str` = 품번. 없으면 None. `erp_deleted` 행도 돌려준다(머리 주석)."""
    return _by_key(_s(session), MdItem, "item_seq", "item_no", key)


def md_proc(key: int | str, *, session: Session | None = None) -> MdProc | None:
    """공정 행. `int` = proc_seq, `str` = 공정코드(`P50`)."""
    return _by_key(_s(session), MdProc, "proc_seq", "proc_cd", key)


def md_wc(key: int | str, *, session: Session | None = None) -> MdWorkcenter | None:
    """워크센터 행(공장 `plant_seq`, 구분 `wc_kind`). `int` = wc_seq, `str` = 워크센터코드(`WC150`)."""
    return _by_key(_s(session), MdWorkcenter, "wc_seq", "wc_cd", key)


def _routing_view(s: Session, r: MdRouting) -> dict:
    steps = s.execute(
        select(MdRoutingStep, MdProc.proc_cd).join(MdProc, MdProc.proc_seq == MdRoutingStep.proc_seq)
        .where(MdRoutingStep.routing_seq == r.routing_seq, MdRoutingStep.erp_deleted == False)  # noqa: E712
        .order_by(MdRoutingStep.step_no)).all()
    return {"routing_seq": r.routing_seq, "routing_cd": r.routing_cd, "routing_rev": r.routing_rev,
            "routing_name": r.routing_name, "rev_name": r.rev_name, "use_yn": bool(r.use_yn),
            "steps": [{"step_no": st.step_no, "proc_seq": st.proc_seq, "proc_cd": cd, "is_last": bool(st.is_last)}
                      for st, cd in steps]}


def md_routing(item_seq: int, routing_cd: str | None = None, rev: str | None = None, *,
               session: Session | None = None) -> dict | None:
    """품목의 공정흐름 `{routing_seq, routing_cd, routing_rev, routing_name, rev_name, use_yn, steps: [{step_no, proc_seq, proc_cd, is_last}]}`.

    `routing_cd`가 없으면 품목별공정흐름유형의 기본(`is_default`) 하나. `routing_cd`(+`rev`)가 있으면 그 품목에 걸린 그 유형:
    차수를 안 주면 기본 표시가 있는 차수, 없으면 가장 높은 차수. 품목에 걸리지 않은(또는 `erp_deleted`) 유형·품목이 없으면 None.
    순서(`steps`)는 `erp_deleted` 아닌 것만 순서 번호 순.
    """
    s = _s(session)
    q = (select(MdItemRouting, MdRouting).join(MdRouting, MdRouting.routing_seq == MdItemRouting.routing_seq)
         .where(MdItemRouting.item_seq == item_seq, MdItemRouting.erp_deleted == False))  # noqa: E712
    if routing_cd is None:
        q = q.where(MdItemRouting.is_default == True).order_by(MdRouting.routing_cd, MdRouting.routing_rev.desc())  # noqa: E712
    else:
        q = q.where(MdRouting.routing_cd == routing_cd)
        if rev is not None:
            q = q.where(MdRouting.routing_rev == rev)
        q = q.order_by(MdItemRouting.is_default.desc(), MdRouting.routing_rev.desc())
    row = s.execute(q).first()
    return _routing_view(s, row[1]) if row else None


def md_routing_by_cd(routing_cd: str, rev: str | None = None, *, session: Session | None = None) -> dict | None:
    """유형·차수로 찾은 공정흐름(`md_routing`과 같은 모양). 차수를 안 주면 사용 중인 가장 높은 차수. 없으면 None."""
    s = _s(session)
    q = select(MdRouting).where(MdRouting.routing_cd == routing_cd)
    if rev is not None:
        q = q.where(MdRouting.routing_rev == rev)
    else:
        q = q.where(MdRouting.use_yn == True)  # noqa: E712
    r = s.scalars(q.order_by(MdRouting.routing_rev.desc())).first()
    return _routing_view(s, r) if r else None


def md_item_proc_wc(item_seq: int, routing_seq: int, step_no: int, *, session: Session | None = None) -> list[dict]:
    """품목·공정흐름·순서의 배분 후보 워크센터 `[{wc_seq, wc_cd, is_default, proc_item_name, proc_item_no, std_time_min}]`.
    기본이 먼저, 그 안에서는 워크센터코드 순. `erp_deleted` 행은 뺀다. 없으면 빈 목록."""
    s = _s(session)
    q = (select(MdItemProcWc, MdWorkcenter.wc_cd).join(MdWorkcenter, MdWorkcenter.wc_seq == MdItemProcWc.wc_seq)
         .where(MdItemProcWc.item_seq == item_seq, MdItemProcWc.routing_seq == routing_seq,
                MdItemProcWc.step_no == step_no, MdItemProcWc.erp_deleted == False)  # noqa: E712
         .order_by(MdItemProcWc.is_default.desc(), MdWorkcenter.wc_cd))
    return [{"wc_seq": r.wc_seq, "wc_cd": cd, "is_default": bool(r.is_default), "proc_item_name": r.proc_item_name,
             "proc_item_no": r.proc_item_no, "std_time_min": r.std_time_min} for r, cd in s.execute(q)]


def md_bom(parent_item_seq: int, rev: str | None = None, *, session: Session | None = None) -> list[dict]:
    """표준 BOM `[{child_item_seq, serl, qty_numer, qty_denom, qty, unit_cd, bom_rev, valid_from, valid_to}]`(순번 순).
    `rev`를 안 주면 `erp_deleted` 아닌 행이 있는 가장 높은 BOM차수. `qty` = 분자 / 분모(Decimal, 분모 0이면 분자). 없으면 빈 목록."""
    s = _s(session)
    q = select(MdBom).where(MdBom.parent_item_seq == parent_item_seq, MdBom.erp_deleted == False)  # noqa: E712
    if rev is not None:
        q = q.where(MdBom.bom_rev == rev)
    rows = list(s.scalars(q.order_by(MdBom.bom_rev.desc(), MdBom.serl)))
    if rev is None and rows:
        rows = [r for r in rows if r.bom_rev == rows[0].bom_rev]
    return [{"child_item_seq": r.child_item_seq, "serl": r.serl, "qty_numer": r.qty_numer, "qty_denom": r.qty_denom,
             "qty": (r.qty_numer / r.qty_denom) if r.qty_denom else r.qty_numer, "unit_cd": r.unit_cd,
             "bom_rev": r.bom_rev, "valid_from": r.valid_from, "valid_to": r.valid_to} for r in sorted(rows, key=lambda x: x.serl)]


def md_proc_insp_items(proc_seq: int, *, session: Session | None = None) -> list[dict]:
    """공정별 검사항목 `[{insp_item_seq, insp_item_cd, insp_item_name, insp_item, insp_party, insp_party_name, witness_kind,
    witness_name, is_required, sort_no}]`. 키가 (공정, 검사항목, 검사주체)이므로 같은 검사항목이 주체마다 한 줄이다.
    `insp_item`은 `MdInspItem` 행, `insp_party`·`witness_kind`는 코드값(6032·6033), `*_name`은 그 이름. 순서(`sort_no`) → 검사항목 코드 →
    검사주체 순. `erp_deleted` 행은 뺀다."""
    s = _s(session)
    q = (select(MdProcInspItem, MdInspItem).join(MdInspItem, MdInspItem.insp_item_seq == MdProcInspItem.insp_item_seq)
         .where(MdProcInspItem.proc_seq == proc_seq, MdProcInspItem.erp_deleted == False)  # noqa: E712
         .order_by(MdProcInspItem.sort_no, MdInspItem.insp_item_cd, MdProcInspItem.insp_party))
    out = []
    for r, it in s.execute(q):
        out.append({"insp_item_seq": it.insp_item_seq, "insp_item_cd": it.insp_item_cd, "insp_item_name": it.insp_item_name,
                    "insp_item": it, "insp_party": r.insp_party, "insp_party_name": _sy.code_name(r.insp_party, session=s),
                    "witness_kind": r.witness_kind,
                    "witness_name": _sy.code_name(r.witness_kind, session=s) if r.witness_kind else None,
                    "is_required": bool(r.is_required), "sort_no": r.sort_no})
    return out


def md_insp_item(cd: str, *, session: Session | None = None) -> MdInspItem | None:
    """검사항목 행(`use_yn` 포함). 코드로만 찾는다."""
    return _by_code(_s(session), MdInspItem, "insp_item_cd", cd)


def md_defect_type(cd: str, *, session: Session | None = None) -> MdDefectType | None:
    """불량유형 행(`use_yn` 포함)."""
    return _by_code(_s(session), MdDefectType, "defect_type_cd", cd)


def md_defect_cause(cd: str, *, session: Session | None = None) -> MdDefectCause | None:
    """불량원인 행(`use_yn` 포함)."""
    return _by_code(_s(session), MdDefectCause, "defect_cause_cd", cd)


def md_wh(wh_cd: str, *, session: Session | None = None) -> MdWh | None:
    """창고 행(공장 `plant_seq`, 종류 `wh_type`)."""
    return _by_code(_s(session), MdWh, "wh_cd", wh_cd)


def md_cust(cust_cd: str, *, session: Session | None = None) -> MdCust | None:
    """거래처 행."""
    return _by_code(_s(session), MdCust, "cust_cd", cust_cd)


def md_plant_of(biz_unit_cd: str, *, session: Session | None = None) -> MdPlant | None:
    """사업단위코드(`P1`)로 찾은 공장 행. 생산 사업단위가 아니면(`S1`) None."""
    return _by_code(_s(session), MdPlant, "biz_unit_cd", biz_unit_cd)


__all__ = [
    "worker_get", "worker_active", "crew_get", "crews_of_wc", "crew_members", "crew_leader", "shift_of",
    "md_item", "md_routing", "md_routing_by_cd", "md_proc", "md_wc", "md_item_proc_wc", "md_bom", "md_proc_insp_items",
    "md_insp_item", "md_defect_type", "md_defect_cause", "md_wh", "md_cust", "md_plant_of",
]
