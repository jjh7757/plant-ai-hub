"""01-03 작업반등록 (MES 01 5.3절, 4.1·7.2절, 6.7절 `md_crew`·`md_crew_member`).

- 왼쪽 시트 `crew`(작업반, `select_query`)를 고르면 `key={crew_seq}`, `from="crew"`로 다시 조회해 오른쪽 탭 [작업반 명단]의 `member`와
  [단말]의 `term`(읽기, 01-06에서 고친다)을 준다. 머리는 두 개의 숨은 칸(`crew_seq`, `plant_seq`)뿐이다.
- 작업반코드는 공장 안에서 유일하고 영문·숫자·`-` 20자 이내. 워크센터는 그 공장의 사용 중 워크센터이고 **저장 뒤 바꿀 수 없다**(실적이 작업반을 가리킨다).
- 실적·단말이 있는 작업반은 지울 수 없고(열 이름이 `crew_seq`인 모든 테이블을 본다) 사용여부를 끈다. 끄면 그 작업반의 `사용` 단말이 `정지`되고
  세션이 끝난다(계정 변경 기록 `단말정지`).
- 반장은 그 작업반 명단에 있고 `FOREMAN` 그룹이어야 한다 — 아니면 저장은 되고 응답 문구에 경고를 붙인다.
- 작업자 한 사람은 같은 날 주 작업반이 하나다: 이번 저장 뒤의 명단 전체(다른 작업반 포함)에서 주 작업반 기간이 겹치면 422.
- 데이터 권한(7.2절): 조회조건의 공장은 읽기 공장, 저장하는 작업반의 공장은 쓰기 공장이어야 한다(아니면 403).
- 산출유형은 설계서에 ★이지만 정의에서는 필수로 두지 않고 비면 기본값 `단품`으로 채운다(코드값을 정의에 적을 수 없다). 새 작업반의 명단은
  작업반을 먼저 저장한 뒤 그 작업반을 골라 넣는다(키가 없는 작업반에는 넣지 못한다).
"""

from __future__ import annotations

import re
from datetime import date

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors
from plant_common.screen import F, Head, Jump, Layout, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ....lookups import fill_help
from ...sy.models import SyPopTerminal, SyUserGroup, SyUserGroupMember
from ..admin_services import crew_references, stop_terminals
from ..models import MdCrew, MdCrewMember, MdCust, MdPlant, MdWorker, MdWorkcenter
from ._common import audit_cols, fill_audit, need_read_plant, need_write_plant, plant_cond, truth

PID = "01-03"
CREW_CD = re.compile(r"^[A-Za-z0-9-]{1,20}$")
FAR = date(9999, 12, 31)

CREW_COLS = [
    F("crew_seq", "작업반", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True, default="@cond.plant_seq"),
    F("crew_cd", "작업반코드", required=True, width=110),
    F("crew_name", "작업반명", required=True, width=160),
    F("wc_seq", "워크센터", "help", help="crew_wc", help_ctx=["plant_seq"], required=True, key_edit=True, width=130),
    F("leader_worker_seq", "반장", "help", help="worker", help_ctx=["plant_seq"], width=110),
    F("input_kind", "투입유형", "code", major="1533", readonly=True, width=80),
    F("output_kind", "산출유형", "code", major="1534", width=80),
    F("sort_order", "순서", "int", width=50),
    F("use_yn", "사용여부", "check", default=True, width=60),
    F("term_count", "단말 수", "int", readonly=True, width=60),
    *audit_cols(),
]
MEMBER_COLS = [
    F("worker_seq", "작업자", "help", help="worker", help_ctx=["plant_seq"], required=True, key_edit=True, width=110),
    F("emp_no", "사번", readonly=True, width=90),
    F("employ_type", "고용형태", "code", major="2002", readonly=True, width=80),
    F("cust_nm", "소속업체", readonly=True, width=120),
    F("is_primary", "주 작업반", "check", width=70),
    F("from_date", "시작일", "date", required=True, key_edit=True, width=100),
    F("to_date", "종료일", "date", width=100),
    F("remark", "비고", width=160),
]
TERM_COLS = [
    F("term_seq", "단말", "int", hidden=True),
    F("term_no", "단말번호", readonly=True, width=110),
    F("term_name", "단말명", readonly=True, width=140),
    F("location", "위치", readonly=True, width=140),
    F("status", "상태", "code", major="1505", readonly=True, width=70),
]


def _overlap(a_from: date, a_to: date | None, b_from: date, b_to: date | None) -> bool:
    return a_from <= (b_to or FAR) and b_from <= (a_to or FAR)


@screen(PID)
class CrewScreen(Screen):
    module = "md"
    name = "작업반등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    layout = Layout(left=["crew"], left_width=640)
    cond = [plant_cond(), F("wc_seq", "워크센터", "help", help="crew_wc", help_ctx=["plant_seq"]),
            F("include_unused", "사용 안 함 포함", "check")]
    head = Head(key=["crew_seq"], fields=[F("crew_seq", "작업반", "int", hidden=True), F("plant_seq", "공장", "int", hidden=True)])
    tabs = [Tab(id="member", label="작업반 명단", blocks=["member"]), Tab(id="term", label="단말", blocks=["term"])]
    sheets = [
        Sheet(id="crew", label="작업반", key=["crew_seq"], columns=CREW_COLS, select_query=True),
        Sheet(id="member", label="작업반 명단", key=["worker_seq", "from_date"], columns=MEMBER_COLS),
        Sheet(id="term", label="단말", key=["term_seq"], columns=TERM_COLS, editable=False, row_add=False, row_delete=False),
    ]
    jumps = [
        Jump(id="to_term", label="POP단말등록", target="01-06", from_="crew"),
        Jump(id="to_shift", label="조업시간등록", target="01-04", from_="crew"),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("crew_seq"):
            c = s.get(MdCrew, int(key["crew_seq"]))
            if c is None:
                raise Conflict("없는 작업반입니다. 다시 조회하십시오.")
            need_read_plant(ctx, c.plant_seq)
            return {"head": {"crew_seq": c.crew_seq, "plant_seq": c.plant_seq},
                    "sheets": {"member": {"rows": self._members(s, c)}, "term": {"rows": self._terms(s, c)}}}
        plant_seq = cond.get("plant_seq")
        need_read_plant(ctx, plant_seq)
        q = select(MdCrew).where(MdCrew.plant_seq == plant_seq).order_by(MdCrew.sort_order, MdCrew.crew_cd)
        if cond.get("wc_seq"):
            q = q.where(MdCrew.wc_seq == cond["wc_seq"])
        if not cond.get("include_unused"):
            q = q.where(MdCrew.use_yn == True)  # noqa: E712
        crews = list(s.scalars(q))
        return {"head": None, "sheets": {"crew": {"rows": self._crew_rows(s, crews)}}}

    def _crew_rows(self, s, crews: list[MdCrew]) -> list[dict]:
        gone = code("1505", "폐기", session=s)
        seqs = [c.crew_seq for c in crews]
        terms = {k: n for k, n in s.execute(select(SyPopTerminal.crew_seq, func.count())
                                            .where(SyPopTerminal.crew_seq.in_(seqs or [-1]), SyPopTerminal.status != gone)
                                            .group_by(SyPopTerminal.crew_seq))}
        rows = [{"crew_seq": c.crew_seq, "plant_seq": c.plant_seq, "crew_cd": c.crew_cd, "crew_name": c.crew_name,
                 "wc_seq": c.wc_seq, "leader_worker_seq": c.leader_worker_seq, "input_kind": c.input_kind,
                 "output_kind": c.output_kind, "sort_order": c.sort_order, "use_yn": c.use_yn,
                 "term_count": terms.get(c.crew_seq, 0)} for c in crews]
        fill_help(s, rows, "wc_seq", "wc")
        fill_help(s, rows, "leader_worker_seq", "worker")
        return fill_audit(s, rows, crews)

    def _members(self, s, c: MdCrew) -> list[dict]:
        q = (select(MdCrewMember, MdWorker).join(MdWorker, MdWorker.worker_seq == MdCrewMember.worker_seq)
             .where(MdCrewMember.crew_seq == c.crew_seq)
             .order_by(MdCrewMember.to_date.is_(None).desc(), MdCrewMember.from_date.desc(), MdWorker.emp_no))
        pairs = list(s.execute(q))
        custs = {x.cust_seq: x.cust_name for x in s.scalars(select(MdCust).where(MdCust.cust_seq.in_(
            {w.cust_seq for _, w in pairs if w.cust_seq} or [-1])))}
        rows = [{"worker_seq": m.worker_seq, "emp_no": w.emp_no, "employ_type": w.employ_type,
                 "cust_nm": custs.get(w.cust_seq), "is_primary": m.is_primary, "from_date": m.from_date,
                 "to_date": m.to_date, "remark": m.remark, "plant_seq": c.plant_seq} for m, w in pairs]
        fill_help(s, rows, "worker_seq", "worker")
        return rows

    def _terms(self, s, c: MdCrew) -> list[dict]:
        return [{"term_seq": t.term_seq, "term_no": t.term_no, "term_name": t.term_name, "location": t.location,
                 "status": t.status}
                for t in s.scalars(select(SyPopTerminal).where(SyPopTerminal.crew_seq == c.crew_seq)
                                   .order_by(SyPopTerminal.term_no))]

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        crew_rows, member_rows = sheets.get("crew", []), sheets.get("member", [])
        head_crew = (head or {}).get("crew_seq")
        warnings: list[str] = []
        stopped = 0
        touched: set[int] = set()  # 반장 경고를 볼 작업반

        errs = Errors()
        plan: list[tuple[str, int, dict, MdCrew | None]] = []
        new_keys: dict[tuple[int, str], int] = {}  # (공장, 코드) → 요청 행
        for i, r in enumerate(crew_rows):
            st = r.get("_state")
            if st == "A":
                plant_seq = r.get("plant_seq")
                p = s.get(MdPlant, plant_seq) if plant_seq else None
                if p is None:
                    errs.add("crew", i, "plant_seq", "공장을 고르십시오(조회조건의 공장).")
                    continue
                need_write_plant(ctx, plant_seq)
                self._check_crew(s, r, i, errs, None, plant_seq, new_keys)
                plan.append(("A", i, r, None))
            elif st in ("U", "D"):
                c = s.get(MdCrew, r.get("crew_seq")) if r.get("crew_seq") else None
                if c is None:
                    errs.add("crew", i, "crew_cd", "이미 지워졌거나 없는 작업반입니다. 다시 조회하십시오.")
                    continue
                need_write_plant(ctx, c.plant_seq)
                if st == "U":
                    check_updated_at(c, r.get("updated_at"))
                    self._check_crew(s, r, i, errs, c, c.plant_seq, new_keys)
                plan.append((st, i, r, c))
        errs.raise_if_any()

        # 지우기: 실적·단말·명단이 있으면 막는다(사용여부를 끈다)
        for st, i, r, c in plan:
            if st == "D":
                refs = crew_references(s, c.crew_seq)
                if refs:
                    raise Conflict(f"{c.crew_cd}은(는) 실적·단말·명단이 있어 지울 수 없습니다({', '.join(refs)}). 사용여부를 끄십시오.")

        keep = None
        for st, i, r, c in plan:
            if st == "A":
                c = MdCrew(plant_seq=r["plant_seq"], wc_seq=r["wc_seq"], crew_cd=r["crew_cd"].strip(),
                           crew_name=r["crew_name"].strip(), leader_worker_seq=r.get("leader_worker_seq"),
                           input_kind=code("1533", "작업지시", session=s),
                           output_kind=r.get("output_kind") or code("1534", "단품", session=s),
                           sort_order=r.get("sort_order") or 0, use_yn=truth(r.get("use_yn", True)))
                s.add(c)
                s.flush()
                keep = c.crew_seq
                touched.add(c.crew_seq)
            elif st == "U":
                was = bool(c.use_yn)
                c.crew_cd, c.crew_name = r["crew_cd"].strip(), r["crew_name"].strip()
                c.leader_worker_seq = r.get("leader_worker_seq") or None
                if r.get("output_kind"):
                    c.output_kind = r["output_kind"]
                c.sort_order = r.get("sort_order") or 0
                c.use_yn = truth(r.get("use_yn"))
                s.flush()
                touched.add(c.crew_seq)
                if was and not c.use_yn:
                    terms = list(s.scalars(select(SyPopTerminal).where(SyPopTerminal.crew_seq == c.crew_seq)))
                    stopped += stop_terminals(s, terms, by=ctx.user.user_seq, reason="작업반 사용 중지")
            else:
                s.delete(c)
        s.flush()

        # 명단
        if member_rows:
            crew = s.get(MdCrew, int(head_crew)) if head_crew else None
            if crew is None:
                errs.add("member", 0, "worker_seq", "왼쪽에서 작업반을 고른 뒤 명단을 저장하십시오(새 작업반은 먼저 저장하십시오).")
                errs.raise_if_any()
            need_write_plant(ctx, crew.plant_seq)
            self._save_members(s, crew, member_rows)
            touched.add(crew.crew_seq)
            keep = crew.crew_seq
        for seq in touched:
            c = s.get(MdCrew, seq)
            if c is not None and c.leader_worker_seq:
                w = self._leader_warning(s, c)
                if w:
                    warnings.append(w)
        msg = f"저장했습니다(작업반 {len(crew_rows)}건, 명단 {len(member_rows)}건)."
        if stopped:
            msg += f" 사용을 끈 작업반의 단말 {stopped}대를 정지했습니다."
        if warnings:
            msg += " 경고: " + " ".join(warnings)
        return {"key": {"crew_seq": keep} if keep else None, "message": msg}

    # -- 작업반 검사 --
    def _check_crew(self, s, r: dict, i: int, errs: Errors, cur: MdCrew | None, plant_seq: int,
                    new_keys: dict) -> None:
        cd = (r.get("crew_cd") or "").strip()
        if cd and not CREW_CD.match(cd):
            errs.add("crew", i, "crew_cd", "작업반코드는 영문·숫자·-로 20자 이내입니다.")
        elif cd:
            dup = s.scalars(select(MdCrew.crew_seq).where(MdCrew.plant_seq == plant_seq, MdCrew.crew_cd == cd)).first()
            if (dup is not None and (cur is None or dup != cur.crew_seq)) or (plant_seq, cd) in new_keys:
                errs.add("crew", i, "crew_cd", f"작업반코드 {cd}이(가) 이 공장에 이미 있습니다.")
            new_keys[(plant_seq, cd)] = i
        wc_seq = r.get("wc_seq")
        if cur is not None:
            if wc_seq not in (None, cur.wc_seq):
                errs.add("crew", i, "wc_seq", "작업반의 워크센터는 저장 뒤 바꿀 수 없습니다(실적이 작업반을 가리킵니다). 새 작업반을 만드십시오.")
        else:
            wc = s.get(MdWorkcenter, wc_seq) if wc_seq else None
            if wc is None or wc.erp_deleted:
                errs.add("crew", i, "wc_seq", "없는 워크센터입니다.")
            elif wc.plant_seq != plant_seq:
                errs.add("crew", i, "wc_seq", "작업반의 워크센터는 같은 공장의 것이어야 합니다.")
            elif not wc.use_yn:
                errs.add("crew", i, "wc_seq", "사용하지 않는 워크센터입니다.")
        if r.get("leader_worker_seq"):
            if s.get(MdWorker, r["leader_worker_seq"]) is None:
                errs.add("crew", i, "leader_worker_seq", "없는 작업자입니다.")
        if r.get("output_kind") and code_name(r["output_kind"], session=s) not in ("선입선출", "단품"):
            errs.add("crew", i, "output_kind", "산출유형은 선입선출·단품입니다.")

    def _leader_warning(self, s, c: MdCrew) -> str | None:
        """반장은 그 작업반 명단(오늘)에 있고 `FOREMAN` 그룹이어야 한다(아니면 경고)."""
        today = clock.today()
        w = s.get(MdWorker, c.leader_worker_seq)
        name = w.worker_name if w else str(c.leader_worker_seq)
        in_roster = s.scalars(select(MdCrewMember.worker_seq).where(
            MdCrewMember.crew_seq == c.crew_seq, MdCrewMember.worker_seq == c.leader_worker_seq,
            MdCrewMember.from_date <= today, (MdCrewMember.to_date.is_(None)) | (MdCrewMember.to_date >= today))).first()
        foreman = s.scalars(select(SyUserGroupMember.worker_seq).join(
            SyUserGroup, SyUserGroup.group_seq == SyUserGroupMember.group_seq).where(
            SyUserGroupMember.worker_seq == c.leader_worker_seq, SyUserGroup.group_cd == "FOREMAN")).first()
        why = []
        if in_roster is None:
            why.append("작업반 명단에 없습니다")
        if foreman is None:
            why.append("FOREMAN 그룹이 아닙니다")
        return f"{c.crew_cd}의 반장 {name}: " + ", ".join(why) + "." if why else None

    # -- 명단 --
    def _save_members(self, s, crew: MdCrew, rows: list[dict]) -> None:
        errs = Errors()
        ops: list[tuple[str, int, dict, MdCrewMember | None]] = []
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st not in ("A", "U", "D"):
                continue
            wseq, frm = r.get("worker_seq"), r.get("from_date")
            if st == "A":
                w = s.get(MdWorker, wseq) if wseq else None
                if w is None or w.erp_deleted:
                    errs.add("member", i, "worker_seq", "없는 작업자입니다.")
                    continue
                if code_name(w.work_status, session=s) != "재직":
                    errs.add("member", i, "worker_seq", "재직 중인 작업자만 명단에 넣을 수 있습니다.")
                if w.plant_seq != crew.plant_seq:  # 작업반 명단은 그 작업반의 공장 작업자만(쓰기 범위는 작업반 기준으로만 확인하므로 여기서 대조)
                    errs.add("member", i, "worker_seq", "작업반과 같은 공장의 작업자만 명단에 넣을 수 있습니다.")
                if s.get(MdCrewMember, (crew.crew_seq, wseq, frm)) is not None:
                    errs.add("member", i, "from_date", "같은 작업자·시작일의 행이 이미 있습니다.")
                ops.append(("A", i, r, None))
            else:
                m = s.get(MdCrewMember, (crew.crew_seq, wseq, frm))
                if m is None:
                    errs.add("member", i, "worker_seq", "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
                    continue
                ops.append((st, i, r, m))
            if st != "D" and r.get("to_date") and frm and r["to_date"] < frm:
                errs.add("member", i, "to_date", "종료일은 시작일보다 빠를 수 없습니다.")
        errs.raise_if_any()

        # 이번 저장 뒤의 명단: 영향받는 작업자의 모든 행(다른 작업반 포함)을 모아 겹침을 본다
        workers = {r["worker_seq"] for _, _, r, _ in ops if r.get("worker_seq")}
        final: dict[tuple, dict] = {}
        for m in s.scalars(select(MdCrewMember).where(MdCrewMember.worker_seq.in_(workers or [-1]))):
            final[(m.crew_seq, m.worker_seq, m.from_date)] = {"to": m.to_date, "primary": bool(m.is_primary)}
        row_of: dict[int, int] = {}
        for st, i, r, m in ops:
            k = (crew.crew_seq, r["worker_seq"], r["from_date"])
            row_of[r["worker_seq"]] = i
            if st == "D":
                final.pop(k, None)
            else:
                final[k] = {"to": r.get("to_date"), "primary": truth(r.get("is_primary"))}
        by_worker: dict[int, list[tuple]] = {}
        for (cseq, wseq, frm), v in final.items():
            by_worker.setdefault(wseq, []).append((cseq, frm, v["to"], v["primary"]))
        crew_names = {c.crew_seq: c.crew_cd for c in s.scalars(select(MdCrew))}
        for wseq, items in by_worker.items():
            if wseq not in workers:
                continue
            i = row_of.get(wseq, 0)
            for a in range(len(items)):
                for b in range(a + 1, len(items)):
                    ca, fa, ta, pa = items[a]
                    cb, fb, tb, pb = items[b]
                    if not _overlap(fa, ta, fb, tb):
                        continue
                    if ca == cb:
                        errs.add("member", i, "from_date", "같은 작업자의 명단 기간이 이 작업반 안에서 겹칩니다.")
                    elif pa and pb:
                        errs.add("member", i, "is_primary",
                                 f"작업자 한 사람은 같은 날 주 작업반이 하나입니다(겹치는 작업반 {crew_names.get(cb if ca == crew.crew_seq else ca)}).")
        errs.raise_if_any()

        for st, i, r, m in ops:
            if st == "A":
                s.add(MdCrewMember(crew_seq=crew.crew_seq, worker_seq=r["worker_seq"], from_date=r["from_date"],
                                   to_date=r.get("to_date"), is_primary=truth(r.get("is_primary")), remark=r.get("remark")))
            elif st == "U":
                m.to_date = r.get("to_date") or None
                m.is_primary = truth(r.get("is_primary"))
                m.remark = r.get("remark")
            else:
                s.delete(m)
        s.flush()

    # ---------- Jump ----------
    def jump_to_term(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        cond = {k: v for k, v in (("plant_seq", r.get("plant_seq")), ("crew_seq", r.get("crew_seq"))) if v}
        return {"program_id": "01-06", "cond": cond}

    def jump_to_shift(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        return {"program_id": "01-04", "cond": {"plant_seq": r["plant_seq"]} if r.get("plant_seq") else {}}
