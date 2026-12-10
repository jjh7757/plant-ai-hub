"""02 조회·출력 화면(02-04~02-08)이 함께 쓰는 읽기 처리 — MES 02 5.4~5.8절, 7.10절, 8.3절.

`services.py`(다른 문서에 주는 처리)에 없는 집계만 둔다. 모두 읽기다(쓰지 않고 커밋하지 않는다). 세션은 `session=`으로 받는다.

- 데이터 권한(8.3절): `scope_of(s, user)` = 읽기 공장 + 열람 상한 등급(그 등급 이하의 등급 코드 목록). 목록·출력은 등급이 상한을 넘는 행을 뺀다.
  02-05의 건수 집계만 등급과 상관없이 센다(8.3절 "건수 집계에는 세되 명세에서 빼고 보이지 않는 행 n건을 적는다").
- 늦음(7.10절): `late_of(상태 이름, 예정 시작, 예정 종료, 기준일)`는 `services.wo_late_of`와 같은 표를 상태 이름으로 계산하는 순수 함수다.
  지난 기준일의 상태를 되짚는 02-05가 쓴다(`wo_late_of`는 지금 상태로만 판정한다).
- 상태 되짚기(7.10절 마지막 줄): `states_on(s, wos, 기준일)` = 그날 끝 시각까지의 마지막 `wo_status_hist`.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock

from ..md.models import MdCrew, MdDept, MdItem, MdProc, MdRouting, MdWorkcenter
from ..sy import services as _sy
from .models import WoAssign, WoPlan, WoStatusHist, WoWorkorder

__all__ = [
    "Scope", "scope_of", "late_of", "states_on", "Lookups", "lookups_of", "progress_groups", "GROUP_BASES", "STATUS_NAMES",
    "late_text", "mark_text", "assignee_text", "highest_grade", "split_csv", "chunks", "PrintCond", "parse_print_cond", "print_data",
    "day_range", "assign_counts", "DEFAULT_PRINT_STATUSES",
]

STATUS_NAMES = ["접수", "배분", "진행", "공정완료", "완료", "취소"]
GROUP_BASES = ["워크센터", "작업반", "공정", "생산계획", "프로젝트", "호기"]
_CHUNK = 500


def chunks(seq: list, n: int = _CHUNK):
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def split_csv(v: Any) -> list[str]:
    if v is None:
        return []
    return [x.strip() for x in str(v).split(",") if x.strip()]


# ================================================================ 데이터 권한 (8.3절)


@dataclass
class Scope:
    plants: list[int]  # 읽기 공장
    grades: list[str]  # 열람 상한 이하의 등급 코드(1511)
    ceiling: str  # 열람 상한 등급 코드
    level: int


def scope_of(s: Session, user) -> Scope:
    plants = list(_sy.data_scope(user, "공장", session=s)["read"])
    ceiling = _sy.grade_ceiling(user, session=s)
    level = _sy.grade_level(ceiling, session=s)
    grades = [c["code"] for c in _sy.code_list("1511", session=s) if c["attr1"] and int(c["attr1"]) <= level]
    return Scope(plants=plants, grades=grades, ceiling=ceiling, level=level)


def highest_grade(s: Session, grades: list[str | None]) -> str | None:
    """등급 코드 목록 중 가장 높은 것(없으면 None). 출력 머리의 `등급`(5.8절)."""
    best: str | None = None
    for g in grades:
        best = _sy.grade_max(best, g, session=s) if g else best
    return best


# ================================================================ 늦음 (7.10절)


def late_of(status_name: str | None, plan_start: date | None, plan_end: date | None, day: date) -> tuple[str, int]:
    """7.10절 표. `(늦음구분 이름, 일수)`. 일수는 달력 일수. 예정일이 없으면 그 조건은 걸리지 않는다."""
    if status_name in ("배분", "진행") and plan_end is not None and day > plan_end:
        return "종료늦음", (day - plan_end).days
    if status_name == "배분" and plan_start is not None and day > plan_start:
        return "시작늦음", (day - plan_start).days
    return "정상", 0


def late_text(kind: str | None, days: int | None) -> str:
    """02-03 표시 규칙의 글자: 늦음 `시작+n`·`종료+n`. 정상이면 빈 글."""
    if kind == "시작늦음":
        return f"시작+{days}"
    if kind == "종료늦음":
        return f"종료+{days}"
    return ""


def mark_text(*, stopped: bool, hold: bool, rework: bool, late_kind: str | None, late_days: int | None) -> str:
    """표시(중단 ■, H 대기 ◆, 재작업 R, 늦음 시작+n·종료+n)를 한 줄로(02-03·02-08)."""
    parts = []
    if stopped:
        parts.append("중단■")
    if hold:
        parts.append("H대기◆")
    if rework:
        parts.append("재작업R")
    lt = late_text(late_kind, late_days)
    if lt:
        parts.append(lt)
    return " ".join(parts)


# ================================================================ 상태 되짚기 (7.10절, 02-05)


def states_on(s: Session, wos: list[WoWorkorder], day: date) -> dict[int, tuple[str | None, bool]]:
    """기준일 `day` 끝 시각의 `(MES 상태 이름, 중단 여부)`. 그날 아직 받지 않은 작업지시는 결과에 없다.

    - 기준일이 오늘 이후이면 지금 상태다(이력으로 되짚지 않는다).
    - 그 밖에는 `wo_status_hist`에서 그날 끝 시각(`day` 23:59:59) 이하의 마지막 행의 `to_status`·`stop_after`다.
    - 이력이 하나도 없는 작업지시는 수신일시가 그날 안이면 지금 상태를 쓴다.
    """
    today = clock.today()
    out: dict[int, tuple[str | None, bool]] = {}
    if day >= today:
        for w in wos:
            out[w.wo_seq] = (_sy.code_name(w.status, session=s), bool(w.is_stopped))
        return out
    end = datetime.combine(day, time(23, 59, 59))
    seqs = [w.wo_seq for w in wos]
    last: dict[int, WoStatusHist] = {}
    has_any: set[int] = set()
    for part in chunks(seqs):
        q = select(WoStatusHist).where(WoStatusHist.wo_seq.in_(part)).order_by(
            WoStatusHist.occurred_at, WoStatusHist.hist_seq)
        for h in s.scalars(q):
            has_any.add(h.wo_seq)
            if h.occurred_at <= end:
                last[h.wo_seq] = h
    for w in wos:
        h = last.get(w.wo_seq)
        if h is not None:
            out[w.wo_seq] = (_sy.code_name(h.to_status, session=s) if h.to_status else None, bool(h.stop_after))
        elif w.wo_seq not in has_any and w.first_recv_at is not None and w.first_recv_at <= end:
            out[w.wo_seq] = (_sy.code_name(w.status, session=s), bool(w.is_stopped))
    return out


# ================================================================ 이름 모으기


@dataclass
class Lookups:
    plans: dict[int, WoPlan]
    items: dict[int, MdItem]
    procs: dict[int, MdProc]
    routings: dict[int, MdRouting]
    wcs: dict[int, MdWorkcenter]
    crews: dict[int, MdCrew]
    origs: dict[int, str]  # wo_seq → 작업지시번호(원작업지시)
    depts: dict[str, str]  # dept_cd → 이름


def _by(s: Session, model, col: str, ids: set) -> dict:
    ids = {i for i in ids if i is not None}
    out: dict = {}
    for part in chunks(sorted(ids)):
        for o in s.scalars(select(model).where(getattr(model, col).in_(part))):
            out[getattr(o, col)] = o
    return out


def lookups_of(s: Session, wos: list[WoWorkorder]) -> Lookups:
    wc_ids = {w.erp_wc_seq for w in wos} | {w.disp_wc_seq for w in wos}
    origs = {}
    orig_ids = {w.orig_wo_seq for w in wos if w.orig_wo_seq}
    for part in chunks(sorted(orig_ids)):
        for seq, no in s.execute(select(WoWorkorder.wo_seq, WoWorkorder.erp_wo_no).where(WoWorkorder.wo_seq.in_(part))):
            origs[seq] = no
    return Lookups(
        plans=_by(s, WoPlan, "plan_seq", {w.plan_seq for w in wos}),
        items=_by(s, MdItem, "item_seq", {w.item_seq for w in wos}),
        procs=_by(s, MdProc, "proc_seq", {w.proc_seq for w in wos}),
        routings=_by(s, MdRouting, "routing_seq", {w.routing_seq for w in wos}),
        wcs=_by(s, MdWorkcenter, "wc_seq", wc_ids),
        crews=_by(s, MdCrew, "crew_seq", {w.crew_seq for w in wos}),
        origs=origs,
        depts={cd: nm for cd, nm in s.execute(select(MdDept.dept_cd, MdDept.dept_name))},
    )


# ================================================================ 02-05 진행 집계 (5.5절, 7.10절)


def _group_of(basis: str, w: WoWorkorder, lk: Lookups) -> tuple[str, str, dict]:
    """집계기준 한 줄의 `(키, 이름, Jump용 값)`. 배분 전(접수)은 ERP 워크센터·`(미배분)`을 쓴다."""
    if basis == "워크센터":
        seq = w.disp_wc_seq or w.erp_wc_seq
        wc = lk.wcs.get(seq)
        return f"wc:{seq}", (f"{wc.wc_cd} {wc.wc_name}" if wc else f"#{seq}"), {"wc_seq": seq}
    if basis == "작업반":
        c = lk.crews.get(w.crew_seq) if w.crew_seq else None
        if c is None:
            return "crew:none", "(미배분)", {}
        return f"crew:{c.crew_seq}", f"{c.crew_cd} {c.crew_name}", {"crew_seq": c.crew_seq}
    if basis == "공정":
        p = lk.procs.get(w.proc_seq)
        return f"proc:{w.proc_seq}", (f"{p.proc_cd} {p.proc_name}" if p else f"#{w.proc_seq}"), {"proc_seq": w.proc_seq}
    if basis == "생산계획":
        p = lk.plans.get(w.plan_seq)
        no = p.erp_plan_no if p else str(w.plan_seq)
        return f"plan:{w.plan_seq}", no, {"erp_plan_no": no}
    if basis == "프로젝트":
        no = w.pjt_no or ""
        return f"pjt:{no}", (no or "(프로젝트 없음)"), ({"pjt_no": no} if no else {})
    if basis == "호기":
        p = lk.plans.get(w.plan_seq)
        unit_name = p.unit_name if p and p.unit_name else None
        label = " / ".join(x for x in (w.pjt_no, w.unit_no) if x) or "(호기 없음)"
        if unit_name:
            label = f"{label} {unit_name}"
        return f"unit:{w.pjt_no or ''}:{w.unit_no or ''}", label, {k: v for k, v in (("pjt_no", w.pjt_no), ("unit_no", w.unit_no)) if v}
    raise ValueError(f"집계기준을 알 수 없습니다: {basis}")


def progress_groups(s: Session, wos: list[WoWorkorder], states: dict[int, tuple[str | None, bool]], basis: str, day: date,
                    lk: Lookups) -> tuple[list[dict], dict, dict[str, list[WoWorkorder]]]:
    """집계 줄들과 합계, 줄 → 작업지시 목록. `states`에 없는 작업지시(그날 아직 받지 않음)는 세지 않는다.

    줄의 칸: `group_key`, `group_label`, `n_total`(지시), `n_recv`·`n_dispatch`·`n_run`·`n_proc_done`·`n_done`·`n_cancel`(상태별),
    `n_stopped`(중단), `n_start_late`·`n_end_late`(7.10절), `done_rate`(완료 ÷ (지시 − 취소) × 100, 소수 2자리. 분모 0이면 None),
    그리고 Jump용 값(`wc_seq`·`crew_seq` …).
    """
    rows: dict[str, dict] = {}
    members: dict[str, list[WoWorkorder]] = defaultdict(list)
    tot = _blank_row("합계")
    field = {"접수": "n_recv", "배분": "n_dispatch", "진행": "n_run", "공정완료": "n_proc_done", "완료": "n_done", "취소": "n_cancel"}
    for w in wos:
        st = states.get(w.wo_seq)
        if st is None:
            continue
        name, stopped = st
        key, label, extra = _group_of(basis, w, lk)
        row = rows.get(key)
        if row is None:
            row = rows[key] = {**_blank_row(label), "group_key": key, **extra}
        members[key].append(w)
        kind, _days = late_of(name, w.plan_start, w.plan_end, day)
        for r in (row, tot):
            r["n_total"] += 1
            if name in field:
                r[field[name]] += 1
            if stopped:
                r["n_stopped"] += 1
            if kind == "시작늦음":
                r["n_start_late"] += 1
            elif kind == "종료늦음":
                r["n_end_late"] += 1
    for r in (*rows.values(), tot):
        r["done_rate"] = _rate(r["n_done"], r["n_total"] - r["n_cancel"])
    return sorted(rows.values(), key=lambda r: r["group_label"]), tot, members


def _blank_row(label: str) -> dict:
    return {"group_label": label, "n_total": 0, "n_recv": 0, "n_dispatch": 0, "n_run": 0, "n_proc_done": 0, "n_done": 0,
            "n_cancel": 0, "n_stopped": 0, "n_start_late": 0, "n_end_late": 0, "done_rate": None}


def _rate(num: int, den: int) -> Decimal | None:
    """완료율(%). 완료 ÷ (지시 − 취소). 분모 0이면 None. ERP가 PMS로 보내는 제안값과 같은 계산(연동 계약 IF-PMS-06)."""
    if den <= 0:
        return None
    return (Decimal(num) * 100 / Decimal(den)).quantize(Decimal("0.01"))


# ================================================================ 출력·02-03 공용 글자


def assignee_text(s: Session, wo_seq: int) -> str:
    """배정 인원(역할별 이름). 예: `용접사 김OO·이OO / 작업자 박OO`. 해제는 뺀다."""
    from .services import wo_assignees

    by_role: dict[str, list[str]] = {}
    for a in wo_assignees(wo_seq, session=s):
        by_role.setdefault(a["role_name"] or "", []).append(a["worker_name"] or "")
    return " / ".join(f"{role} {'·'.join(names)}" for role, names in by_role.items())


def assign_counts(s: Session, wo_seqs: list[int]) -> dict[int, int]:
    """작업지시마다 해제가 아닌 배정 인원 수(02-04 이후 화면·출력이 필요할 때)."""
    released = _sy.code("2508", "해제", session=s)
    out: dict[int, int] = defaultdict(int)
    for part in chunks(wo_seqs):
        for seq in s.scalars(select(WoAssign.wo_seq).where(WoAssign.wo_seq.in_(part), WoAssign.assign_status != released)):
            out[seq] += 1
    return dict(out)


def day_range(d_from: date | None, d_to: date | None) -> tuple[datetime | None, datetime | None]:
    """날짜 범위 → 시각 범위(끝은 그날 다음 날 0시 미만으로 쓰도록 `< end`)."""
    return (datetime.combine(d_from, time.min) if d_from else None,
            datetime.combine(d_to + timedelta(days=1), time.min) if d_to else None)


# ================================================================ 02-08 작업지시목록 출력 (5.8절)

DEFAULT_PRINT_STATUSES = ["배분", "진행"]


@dataclass
class PrintCond:
    """02-08 출력 조건(5.8절 "출력 조건 창"). 화면의 조회조건·액션의 `key`·PDF 주소의 쿼리 문자열이 모두 같은 이름이다."""

    plant_seq: int
    crew_cds: list[str]  # 작업반코드(여럿). 비면 그 공장의 모든 작업반 + 미배분
    plan_from: date | None
    plan_to: date | None  # 예정 기간이 겹치는 것
    statuses: list[str]  # 2501 이름. 비어 있으면 기본(배분·진행)
    with_assign: bool  # 배정 인원 넣기
    with_done: bool  # 공정완료 넣기
    wo_nos: list[str]  # 02-04에서 고른 행(작업지시번호). 있으면 상태·기간으로 거르지 않는다
    paper: str = "A4 가로"

    def as_query(self) -> dict[str, str]:
        out = {"plant_seq": str(self.plant_seq), "paper": self.paper}
        if self.crew_cds:
            out["crew_cds"] = ",".join(self.crew_cds)
        if self.plan_from:
            out["plan_from"] = self.plan_from.isoformat()
        if self.plan_to:
            out["plan_to"] = self.plan_to.isoformat()
        if self.statuses:
            out["statuses"] = ",".join(self.statuses)
        if self.with_assign:
            out["with_assign"] = "1"
        if self.with_done:
            out["with_done"] = "1"
        if self.wo_nos:
            out["wo_nos"] = ",".join(self.wo_nos)
        return out


def _truth(v: Any) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "y", "yes")


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def parse_print_cond(s: Session, raw: dict) -> PrintCond:
    """느슨한 입력(JSON 값·쿼리 문자열 모두) → `PrintCond`. 틀리면 `Invalid`(block `cond`)."""
    from plant_common.errors import FieldError, Invalid

    def bad(field: str, msg: str):
        raise Invalid(msg, [FieldError("cond", None, field, msg)])

    def to_d(name: str) -> date | None:
        v = raw.get(name)
        if _blank(v):
            return None
        if isinstance(v, date):
            return v
        try:
            return date.fromisoformat(str(v)[:10])
        except ValueError:
            bad(name, "날짜 형식이 맞지 않습니다.")

    if _blank(raw.get("plant_seq")):
        bad("plant_seq", "공장은 필수 조회조건입니다.")
    try:
        plant = int(raw["plant_seq"])
    except (TypeError, ValueError):
        bad("plant_seq", "공장 값이 맞지 않습니다.")
    crew_cds = split_csv(raw.get("crew_cds"))
    if crew_cds:
        known = set(s.scalars(select(MdCrew.crew_cd).where(MdCrew.plant_seq == plant, MdCrew.crew_cd.in_(crew_cds))))
        missing = [c for c in crew_cds if c not in known]
        if missing:
            bad("crew_cds", f"이 공장에 없는 작업반입니다: {', '.join(missing)}")
    statuses: list[str] = []
    for tok in split_csv(raw.get("statuses")):
        name = _sy.code_name(tok, session=s) if len(tok) == 7 and tok.isdigit() else tok
        if name not in STATUS_NAMES:
            bad("statuses", f"상태를 알 수 없습니다: {tok}")
        statuses.append(name)
    paper = raw.get("paper") or "A4 가로"
    if paper != "A4 가로":
        bad("paper", "용지는 A4 가로입니다.")
    return PrintCond(plant_seq=plant, crew_cds=crew_cds, plan_from=to_d("plan_from"), plan_to=to_d("plan_to"),
                     statuses=list(dict.fromkeys(statuses)), with_assign=_truth(raw.get("with_assign")),
                     with_done=_truth(raw.get("with_done")), wo_nos=split_csv(raw.get("wo_nos")), paper=paper)


def _hold_waiting(s: Session, wo_seq: int) -> bool:
    """05 `hold_check`가 있으면 H 대기 여부, 아직 구현 전이거나 오류면 거짓."""
    try:
        from ..qi.services import hold_check

        return bool(hold_check(wo_seq, session=s).get("waiting"))
    except Exception:  # noqa: BLE001 — 05가 아직 서명만이면 NotImplementedError. 목록 출력은 막지 않는다
        return False


def print_data(s: Session, sc: Scope, pc: PrintCond, today: date | None = None) -> dict:
    """02-08 미리 보기·PDF가 함께 쓰는 자료(5.8절). 등급이 열람 상한을 넘는 작업지시는 뺀다(규칙 ③).

    출력: `{"plant": MdPlant, "groups": [{"crew": MdCrew | None, "leader": 반장 이름 | None, "label": "WC150-A 용접 1작업장 A반(반장 박서준)",
    "rows": [행 dict]}], "count": n, "grade": 가장 높은 등급 코드 | None, "statuses": [상태 이름]}`. 작업반은 작업반 순서 → 코드, 미배분은 끝.
    행의 칸: `wo_seq`, `sort_no`, `erp_wo_no`, `status`, `status_name`, `marks`, `proc_text`, `item_no`, `item_name`, `unit_name`, `drawing_no`,
    `plan_text`, `plan_shift`, `plan_shift_name`, `assign_text`(배정 인원 넣기일 때만), `ncr_no`, `sec_grade`.
    """
    from ..md.models import MdPlant, MdWorker

    day = today or clock.today()
    statuses = list(pc.statuses)
    explicit = bool(statuses)
    if not statuses:
        statuses = list(DEFAULT_PRINT_STATUSES)
    if pc.with_done and "공정완료" not in statuses:
        statuses.append("공정완료")
    q = select(WoWorkorder).where(WoWorkorder.plant_seq == pc.plant_seq, WoWorkorder.sec_grade.in_(sc.grades or ["-"]))
    if pc.wo_nos:
        q = q.where(WoWorkorder.erp_wo_no.in_(pc.wo_nos))
    if explicit or not pc.wo_nos:  # 고른 행(`wo_nos`)이 있으면 상태 조건을 따로 주지 않는 한 상태로 거르지 않는다
        q = q.where(WoWorkorder.status.in_([_sy.code("2501", n, session=s) for n in statuses]))
    if pc.crew_cds:
        seqs = list(s.scalars(select(MdCrew.crew_seq).where(MdCrew.plant_seq == pc.plant_seq, MdCrew.crew_cd.in_(pc.crew_cds))))
        q = q.where(WoWorkorder.crew_seq.in_(seqs or [-1]))
    if pc.plan_from or pc.plan_to:
        q = q.where(WoWorkorder.plan_start.is_not(None), WoWorkorder.plan_end.is_not(None))
        if pc.plan_to:
            q = q.where(WoWorkorder.plan_start <= pc.plan_to)
        if pc.plan_from:
            q = q.where(WoWorkorder.plan_end >= pc.plan_from)
    wos = list(s.scalars(q))
    lk = lookups_of(s, wos)

    def order_key(w: WoWorkorder):
        c = lk.crews.get(w.crew_seq) if w.crew_seq else None
        return (c is None, c.sort_order if c else 0, c.crew_cd if c else "", w.sort_no is None, w.sort_no or 0,
                w.plan_start or date.max, w.erp_wo_no)

    wos.sort(key=order_key)
    from .services import wo_late_of

    groups: dict[int | None, dict] = {}
    for w in wos:
        item, plan, proc = lk.items.get(w.item_seq), lk.plans.get(w.plan_seq), lk.procs.get(w.proc_seq)
        late = wo_late_of(w.wo_seq, day, session=s)
        step = f"R{w.rework_step}" if w.step_no is None and w.rework_step is not None else (w.step_no if w.step_no is not None else "")
        crew = lk.crews.get(w.crew_seq) if w.crew_seq else None
        g = groups.get(crew.crew_seq if crew else None)
        if g is None:
            leader = s.get(MdWorker, crew.leader_worker_seq) if crew and crew.leader_worker_seq else None
            label = (f"{crew.crew_cd} {crew.crew_name}" + (f"(반장 {leader.worker_name})" if leader else "")) if crew else "(작업반 미배분)"
            g = groups[crew.crew_seq if crew else None] = {"crew": crew, "leader": leader.worker_name if leader else None,
                                                           "label": label, "rows": []}
        g["rows"].append({
            "wo_seq": w.wo_seq, "sort_no": w.sort_no, "erp_wo_no": w.erp_wo_no, "status": w.status,
            "status_name": _sy.code_name(w.status, session=s),
            "marks": mark_text(stopped=bool(w.is_stopped), hold=_hold_waiting(s, w.wo_seq), rework=w.orig_wo_seq is not None,
                               late_kind=late["late_name"] if late else None, late_days=late["days"] if late else None),
            "proc_text": f"{proc.proc_cd if proc else ''} {step}".strip(), "item_no": item.item_no if item else None,
            "item_name": item.item_name if item else None, "unit_name": plan.unit_name if plan else None,
            "drawing_no": plan.drawing_no if plan else None,
            "plan_text": (f"{w.plan_start.isoformat() if w.plan_start else '-'} ~ {w.plan_end.isoformat() if w.plan_end else '-'}"
                          if (w.plan_start or w.plan_end) else ""),
            "plan_shift": w.plan_shift, "plan_shift_name": _sy.code_name(w.plan_shift, session=s) if w.plan_shift else None,
            "assign_text": assignee_text(s, w.wo_seq) if pc.with_assign else "", "ncr_no": w.ncr_no, "sec_grade": w.sec_grade,
        })
    plant = s.get(MdPlant, pc.plant_seq)
    ordered = list(groups.values())
    return {"plant": plant, "groups": ordered, "count": len(wos), "grade": highest_grade(s, [w.sec_grade for w in wos]),
            "statuses": statuses}
