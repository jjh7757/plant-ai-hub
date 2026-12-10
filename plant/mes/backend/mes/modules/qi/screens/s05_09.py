"""05-09 검사결과조회 (MES 05 5.17절, 9.2절 끝 "ERP 04 7.6절과의 대조"). 조회 화면.

- 위 시트 `procs`(공정 단위): 생산계획 × 공정. 필수 검사항목 수(01 공정별검사항목), 주체별 최근 판정(확정 기록, 주체마다 그 항목의 가장 최근),
  MES 계산 최종 판정 = ERP 04 7.6절과 같은 규칙(정함: 필수 (항목, 주체)마다 최근 결과가 모두 합격 → 합격, 하나라도 불합격 → 불합격, 결과 없는 것이 있으면 미완료;
  그 공정의 작업지시에 걸렸거나 발견 검사번호가 그 공정의 검사인 미결 부적합이 있으면 불합격), 미결 부적합 수(05 `open_ncr` — 미구현이면 0과 표시).
  위 시트 행을 고르면(`select_query`) 아래 시트를 그 공정으로 다시 채운다.
- 아래 시트 `insps`(검사): 검사번호·검사일·작업지시·형태·방식·시점·주체·입회구분·검사자/입회자·판정·연결 검사번호·보수 차수·이음 수(합격/불합격/면제)·상태·
  마지막 통지 순번과 송신 결과(01 `if_outbox`). ☐ERP 송신 실패만.
- [성적서] → 05-17. Jump: 05-06·05-07·05-08(검사형태에 따라), 05-11 부적합조회, 01-33 연동내역조회.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.screen import Action, F, Head, Jump, Screen, ScreenContext, Sheet, screen

from ...ifm.models import IfOutbox
from ...md.models import MdProc
from ...md.services import md_proc_insp_items
from ...sy.services import code_name
from ...wo.models import WoPlan, WoWorkorder
from ..common import cd, nm, worker_name
from ..models import QiInsp, QiInspItem, QiNdeJoint, QiWitness
from ._insp_common import base_cond, filter_insps, load_doc, report_url

PID = "05-09"

PROC_COLS = [
    F("plan_seq", "계획", "int", hidden=True), F("proc_seq", "공정키", "int", hidden=True),
    F("plan_no", "생산계획", readonly=True, width=110), F("proc_cd", "공정", readonly=True, width=50), F("step_no", "순서", "int", readonly=True, width=45),
    F("req_cnt", "필수 검사항목 수", "int", readonly=True, width=70), F("party_judges", "주체별 최근 판정", readonly=True, width=220),
    F("final_judge", "MES 계산 최종 판정", readonly=True, width=90), F("open_ncr_cnt", "미결 부적합 수", "int", readonly=True, width=70),
]
INSP_COLS = [
    F("insp_seq", "검사", "int", hidden=True), F("insp_no", "검사번호", readonly=True, width=110), F("insp_date", "검사일", "date", readonly=True, width=85),
    F("wo_no", "작업지시", readonly=True, width=100), F("insp_form", "검사형태", "code", major="5512", readonly=True, width=70),
    F("mode", "검사방식", "code", major="5511", readonly=True, width=60), F("stage", "검사시점", "code", major="5510", readonly=True, width=60),
    F("insp_party", "검사주체", "code", major="6032", readonly=True, width=70), F("witness_kind", "입회구분", "code", major="6033", readonly=True, width=55),
    F("inspector", "검사자·입회자", readonly=True, width=90), F("judge", "판정", "code", major="6034", readonly=True, width=55),
    F("link_insp_no", "연결 검사번호", readonly=True, width=110), F("repair_rev", "보수 차수", "int", readonly=True, width=50),
    F("joint_counts", "이음(합격/불합격/면제)", readonly=True, width=100), F("status", "상태", "code", major="5509", readonly=True, width=55),
    F("last_seq_no", "통지 순번", "int", readonly=True, width=55), F("send_state", "송신 결과", readonly=True, width=70),
]


def _send(i: QiInsp, s) -> tuple[str | None, str | None]:
    o = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-07", IfOutbox.if_key == i.insp_no).order_by(IfOutbox.outbox_seq.desc())).first()
    return (code_name(o.state, session=s) if o else None), (o.last_error if o else None)


def insp_list_row(i: QiInsp, s) -> dict:
    w = s.get(WoWorkorder, i.wo_seq)
    link = s.get(QiInsp, i.link_insp_seq) if i.link_insp_seq else None
    if nm(i.insp_party, s) == "자체":
        who = worker_name(i.inspector_seq, s)
    else:
        wit = s.get(QiWitness, i.witness_seq) if i.witness_seq else None
        who = wit.witness_name if wit else (i.remark or "")[:30]
    js = list(s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq)))
    cnt = None
    if js:
        names = [nm(j.judge, s) for j in js]
        cnt = f"{names.count('합격')}/{names.count('불합격')}/{names.count('면제')}"
    st, _err = _send(i, s)
    return {"insp_seq": i.insp_seq, "insp_no": i.insp_no, "insp_date": i.insp_date, "wo_no": w.erp_wo_no if w else None, "insp_form": i.insp_form,
            "mode": i.mode, "stage": i.stage, "insp_party": i.insp_party, "witness_kind": i.witness_kind, "inspector": who, "judge": i.judge,
            "link_insp_no": link.insp_no if link else None, "repair_rev": i.repair_rev, "joint_counts": cnt, "status": i.status,
            "last_seq_no": i.last_seq_no, "send_state": st, "plan_seq": i.plan_seq, "proc_seq": i.proc_seq}


def _open_ncr_cnt(plan_seq: int, proc_seq: int, insp_seqs: list[int], s) -> int | None:
    """그 공정(생산계획 × 공정)의 작업지시에 걸렸거나 발견 검사번호가 그 공정의 검사인 미결 부적합 수. `open_ncr` 미구현이면 None."""
    try:
        from ...nc.services import open_ncr

        rows = open_ncr({"plan_seq": plan_seq}, session=s)
    except NotImplementedError:
        return None
    from ...nc.models import NcNcr

    n = 0
    wos = {w.wo_seq for w in s.scalars(select(WoWorkorder).where(WoWorkorder.plan_seq == plan_seq, WoWorkorder.proc_seq == proc_seq))}
    for r in rows:
        x = s.get(NcNcr, r["ncr_seq"])
        if x is not None and (x.wo_seq in wos or (x.found_insp_seq in insp_seqs)):
            n += 1
    return n


def proc_rows(insps: list[QiInsp], s) -> list[dict]:
    out = []
    groups: dict[tuple[int, int], list[QiInsp]] = {}
    for i in insps:
        groups.setdefault((i.plan_seq, i.proc_seq), []).append(i)
    confirmed = cd("5509", "확정", s)
    for (plan_seq, proc_seq), rows in groups.items():
        plan = s.get(WoPlan, plan_seq)
        p = s.get(MdProc, proc_seq)
        w = s.scalars(select(WoWorkorder).where(WoWorkorder.plan_seq == plan_seq, WoWorkorder.proc_seq == proc_seq)).first()
        req = [x for x in md_proc_insp_items(proc_seq, session=s) if x["is_required"]]
        latest: dict[tuple[int, str], str | None] = {}
        for i in sorted([x for x in rows if x.status == confirmed], key=lambda x: (x.insp_date, x.insp_seq)):
            for it in s.scalars(select(QiInspItem).where(QiInspItem.insp_seq == i.insp_seq)):
                latest[(it.insp_item_seq, i.insp_party)] = nm(it.item_judge, s)
        parts, finals = [], []
        for x in req:
            j = latest.get((x["insp_item_seq"], x["insp_party"]))
            parts.append(f"{x['insp_item_cd']}·{x['insp_party_name']} {j or '없음'}")
            finals.append(j)
        party_names = {}
        for (item, party), j in latest.items():
            party_names.setdefault(nm(party, s), []).append(j)
        final = "불합격" if "불합격" in finals else ("미완료" if (not finals or None in finals or "보류" in finals) else "합격")
        nc = _open_ncr_cnt(plan_seq, proc_seq, [x.insp_seq for x in rows], s)
        if nc:
            final = "불합격"
        out.append({"plan_seq": plan_seq, "proc_seq": proc_seq, "plan_no": plan.erp_plan_no if plan else None, "proc_cd": p.proc_cd if p else None,
                    "step_no": w.step_no if w else None, "req_cnt": len(req), "party_judges": " · ".join(parts) or
                    " · ".join(f"{k} {'/'.join(x for x in v if x)}" for k, v in party_names.items()),
                    "final_judge": final, "open_ncr_cnt": nc if nc is not None else 0, "open_ncr_note": None if nc is not None else "open_ncr 미구현"})
    return sorted(out, key=lambda r: (r["plan_no"] or "", r["step_no"] or 0))


@screen(PID)
class InspResultScreen(Screen):
    module = "qi"
    name = "검사결과조회"
    kind = "조회"
    buttons = ["query", "excel"]
    cond = base_cond() + [F("pjt_no", "프로젝트"), F("unit_no", "호기"), F("plan_no", "생산계획"), F("proc_seq", "공정", "help", help="proc"),
                          F("insp_form", "검사형태", "code", major="5512"), F("insp_party", "검사주체", "code", major="6032"),
                          F("judge", "판정", "code", major="6034"), F("status", "상태", "code", major="5509"), F("send_fail", "ERP 송신 실패만", "check")]
    cond_more = [F("insp_no", "검사번호")]
    head = None
    tabs = []
    sheets = [
        Sheet(id="procs", label="공정 단위", key=["plan_seq", "proc_seq"], columns=PROC_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="insps", label="검사", key=["insp_seq"], columns=INSP_COLS, editable=False, row_add=False, row_delete=False, dblclick_jump="to_input"),
    ]
    actions = [Action(id="report", label="성적서", need="read", scope="rows")]
    jumps = [Jump(id="to_input", label="공정검사입력", target="05-06", **{"from": "insps"}),
             Jump(id="to_nde", label="비파괴검사결과", target="05-07", **{"from": "insps"}),
             Jump(id="to_hydro", label="수압시험기록", target="05-08", **{"from": "insps"}),
             Jump(id="to_ncr", label="부적합조회", target="05-11", **{"from": "insps"}),
             Jump(id="to_if", label="연동내역조회", target="01-33", **{"from": "insps"})]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        insps = filter_insps(ctx, cond, witness=True)
        if cond.get("send_fail") in (True, "1", "true"):
            insps = [i for i in insps if _send(i, s)[0] == "실패"]
        rows = [insp_list_row(i, s) for i in insps]
        if key and key.get("plan_seq"):
            rows = [r for r in rows if r["plan_seq"] == int(key["plan_seq"]) and r["proc_seq"] == int(key.get("proc_seq") or r["proc_seq"])]
            return {"head": None, "sheets": {"insps": {"rows": rows}}}
        return {"head": None, "sheets": {"procs": {"rows": proc_rows(insps, s)}, "insps": {"rows": rows}}}

    def action_report(self, ctx, key, rows, params) -> dict:
        r = (rows or [key or {}])[0]
        i = load_doc(ctx, {"insp_seq": r.get("insp_seq")})
        return {"message": "성적서를 엽니다.", "open_url": report_url(i.insp_seq)}

    def _target(self, ctx, rows) -> tuple[str, dict]:
        r = (rows or [{}])[0]
        i = load_doc(ctx, {"insp_seq": r.get("insp_seq")})
        form = nm(i.insp_form, ctx.session)
        pid = {"비파괴검사": "05-07", "수압시험": "05-08"}.get(form, "05-06")
        if nm(i.mode, ctx.session) == "입회확인":
            pid = "05-05"
        return pid, {"insp_seq": i.insp_seq}

    def jump_to_input(self, ctx, rows) -> dict:
        pid, key = self._target(ctx, rows)
        if pid == "05-05":
            return {"program_id": "05-05", "cond": {"plant_seq": ctx.session.get(QiInsp, key["insp_seq"]).plant_seq}}
        return {"program_id": pid, "key": key}

    def jump_to_nde(self, ctx, rows) -> dict:
        return self.jump_to_input(ctx, rows)

    def jump_to_hydro(self, ctx, rows) -> dict:
        return self.jump_to_input(ctx, rows)

    def jump_to_ncr(self, ctx, rows) -> dict:
        r = (rows or [{}])[0]
        return {"program_id": "05-11", "cond": {"found_insp_no": r.get("insp_no")}}

    def jump_to_if(self, ctx, rows) -> dict:
        r = (rows or [{}])[0]
        return {"program_id": "01-33", "cond": {"if_no": "IF-MES-07", "if_key": r.get("insp_no")}}
