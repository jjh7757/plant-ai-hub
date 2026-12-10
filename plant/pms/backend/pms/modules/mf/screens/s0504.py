"""05-04 공정 부적합(NCR) (설계서 05 5.4절, 8절) — 모든 값은 IF-PMS-08 품질 수신으로 받은 것이다. PMS에서 고치는 것은 작업 연결과 첨부뿐이다.

- 조회조건: 프로젝트, 호기, 모듈, 공정, 처리유형, 상태, 발행일(기간), `미결만`(기본 켬), `미연결만`, `검사 불합격(부적합 없음)도 보기`.
  프로젝트를 정하면 그 프로젝트의 `IS_VIEW`를 판정하고, 비우면 보이는 프로젝트(`visible_projects`) 전체를 보인다. 협력업체는 이 메뉴가 없다(8.1절).
- 건수 배지: 미결 / 발행 / 처리중 / 재검사대기 / 종결 / 미연결 / 전체. 상태값은 MES가 정한 것이라 코드 5004 이름을 따른다. 배지 건수는 상태·미결·미연결 조건을 뺀 나머지 조건에 맞는 NCR 수다.
- 열: 5.4절의 열 전부(경과일수 = 기준일(종결이면 종결일) − 발행일). `(부적합 대기)` 줄은 판정이 불합격인데 부적합번호가 아직 없는 검사다.
- 버튼: `작업 연결`(고른 NCR을 작업에 수동 연결, 8.3절 `MF_LINK` + 행 조건), `이슈 보기`(04-09). 줄을 두 번 누르면 05-05.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.errors import Invalid
from plant_common.screen import Action, F, Jump, ScreenContext, Sheet, screen

from ....screenbase import Badge, PmsScreen
from ...sy.access import visible_projects
from .. import codehelps  # noqa: F401
from .. import ncr as ncr_mod
from ..common import cd, projects_by_seq, task_label
from ..models import MfInsp, MfNcr

NCR_COLS = [
    F("ncr_seq", "NCR", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True), F("issue_seq", "이슈", "int", hidden=True), F("task_key", "작업 키", hidden=True),
    F("ncr_no", "부적합번호", readonly=True, width=130), F("issue_date", "발행일", "date", readonly=True, width=90), F("pjt_name", "프로젝트", readonly=True, width=140),
    F("pjt_no", "프로젝트번호", readonly=True, width=110), F("erp_unit_no", "호기(설비)", readonly=True, width=110), F("module_no", "모듈", readonly=True, width=70),
    F("task_label", "작업", readonly=True, width=180), F("proc_name", "공정", readonly=True, width=100), F("insp_judge", "판정", readonly=True, width=60),
    F("target_desc", "대상", readonly=True, width=100), F("content", "부적합 내용", readonly=True, width=220), F("defect_type", "불량유형", readonly=True, width=80),
    F("disp_kind", "처리유형", readonly=True, width=70), F("repair_rev", "보수차수", readonly=True, width=60), F("status", "상태", readonly=True, width=80),
    F("age_days", "경과일수", "int", readonly=True, width=70), F("rework_wo_no", "재작업지시번호", readonly=True, width=110), F("closed_date", "종결일", "date", readonly=True, width=90),
    F("issue_label", "이슈", readonly=True, width=60), F("gate_text", "GR", readonly=True, width=110), F("overrun_text", "연결된 Over-run", readonly=True, width=130),
    F("found_insp_no", "발견 검사번호", readonly=True, width=120), F("link_src", "연결 출처", readonly=True, width=60),
]
LINK_PARAMS = [F("link_task_seq", "작업", "help", help="mf_task", required=True)]


def _truthy(v) -> bool:
    return v not in (None, "", False, 0, "0", "false", "False")


def ncr_list(s, user_seq: int, cond: dict, *, show_project: bool = True) -> tuple[list[dict], dict]:
    """05-04·05-06이 같이 쓰는 목록과 배지 건수. 상태·미결·미연결 조건은 배지가 정한다."""
    ids = [int(cond["pjt_seq"])] if cond.get("pjt_seq") else list(s.scalars(visible_projects(s, user_seq)))
    base = ncr_mod.select_ncrs(s, pjt_seqs=ids, status="all", unit_seq=int(cond["unit_seq"]) if cond.get("unit_seq") else None,
                               module_seq=int(cond["module_seq"]) if cond.get("module_seq") else None)
    if cond.get("proc_name"):
        base = [n for n in base if cond["proc_name"] in (n.proc_name or "")]
    if cond.get("disp_kind_cd"):
        base = [n for n in base if n.disp_kind_cd == cond["disp_kind_cd"]]
    if cond.get("issue_from"):
        base = [n for n in base if n.issue_date and n.issue_date >= cond["issue_from"]]
    if cond.get("issue_to"):
        base = [n for n in base if n.issue_date and n.issue_date <= cond["issue_to"]]
    names = {k: cd(s, "5004", k) for k in ("발행", "처리중", "재검사대기", "종결")}
    badges = {"open": sum(1 for n in base if n.is_open), "all": len(base), "unlinked": sum(1 for n in base if n.link_src == "N"),
              **{k: sum(1 for n in base if n.status_cd == v) for k, v in zip(("issued", "doing", "retest", "closed"), names.values())}}
    shown = base
    if cond.get("status_cd"):
        shown = [n for n in shown if n.status_cd == cond["status_cd"]]
    if _truthy(cond.get("open_only")):
        shown = [n for n in shown if n.is_open]
    if _truthy(cond.get("unlinked_only")):
        shown = [n for n in shown if n.link_src == "N"]
    rows = ncr_mod.build_rows(s, shown)
    if _truthy(cond.get("show_pending")):
        rows += _pending_rows(s, ids, cond)
    return rows, badges


def _pending_rows(s, ids: list[int], cond: dict) -> list[dict]:
    """`(부적합 대기)`: 판정이 불합격인데 부적합번호가 아직 없는(또는 받은 부적합이 아직 없는) 검사(5.4절 규칙 ③, 7.3절 4)."""
    if cond.get("status_cd") or _truthy(cond.get("unlinked_only")):
        return []
    fail = cd(s, "5002", "불합격")
    have = {(n.pjt_seq, n.ncr_no) for n in s.scalars(select(MfNcr).where(MfNcr.pjt_seq.in_(ids)))}
    insps = [i for i in s.scalars(select(MfInsp).where(MfInsp.pjt_seq.in_(ids), MfInsp.judge_cd == fail, MfInsp.is_gone.is_(False)).order_by(MfInsp.insp_date.desc()))
             if not i.ncr_no or (i.pjt_seq, i.ncr_no) not in have]
    if cond.get("unit_seq"):
        insps = [i for i in insps if i.unit_seq == int(cond["unit_seq"])]
    pj = projects_by_seq(s, {i.pjt_seq for i in insps})
    return [{"ncr_seq": None, "pjt_seq": i.pjt_seq, "ncr_no": "(부적합 대기)", "issue_date": i.insp_date, "pjt_no": pj[i.pjt_seq].erp_pjt_no if i.pjt_seq in pj else None,
             "pjt_name": pj[i.pjt_seq].pjt_name if i.pjt_seq in pj else None, "proc_name": i.proc_name, "insp_judge": code_name(i.judge_cd, session=s),
             "found_insp_no": i.insp_no, "status": "(부적합 대기)", "task_key": i.task_key} for i in insps]


@screen("05-04")
class NcrScreen(PmsScreen):
    module = "mf"
    menu_cd = "MFG03"
    in_menu = True
    name = "공정 부적합(NCR)"
    kind = "처리"
    buttons = ["query"]
    badges = [Badge("open", "미결", {"open_only": True, "status_cd": "", "unlinked_only": False}),
              Badge("issued", "발행", {"open_only": False, "status_cd": "@code:5004:발행", "unlinked_only": False}),
              Badge("doing", "처리중", {"open_only": False, "status_cd": "@code:5004:처리중", "unlinked_only": False}),
              Badge("retest", "재검사대기", {"open_only": False, "status_cd": "@code:5004:재검사대기", "unlinked_only": False}),
              Badge("closed", "종결", {"open_only": False, "status_cd": "@code:5004:종결", "unlinked_only": False}),
              Badge("unlinked", "미연결", {"open_only": False, "status_cd": "", "unlinked_only": True}),
              Badge("all", "전체", {"open_only": False, "status_cd": "", "unlinked_only": False})]
    cond = [F("pjt_seq", "프로젝트", "help", help="pjt"), F("unit_seq", "호기", "help", help="unit", help_ctx=["pjt_seq"]), F("module_seq", "모듈", "int", hidden=True),
            F("proc_name", "공정"), F("disp_kind_cd", "처리유형", "code", major="5003"), F("status_cd", "상태", "code", major="5004"),
            F("issue_from", "발행일", "date"), F("issue_to", "발행일", "date"), F("open_only", "미결만", "check", default=True), F("unlinked_only", "미연결만", "check"),
            F("show_pending", "검사 불합격(부적합 없음)도 보기", "check")]
    jumps = [Jump(id="open", label="NCR 상세", target="05-05", from_="sheet1"), Jump(id="open_issue", label="이슈 보기", target="04-09", from_="sheet1")]
    actions = [Action(id="link", label="작업 연결", need="rw", scope="rows", params=LINK_PARAMS)]
    sheets = [Sheet(id="sheet1", label="공정 부적합", key=["ncr_seq"], columns=NCR_COLS, editable=False, row_add=False, row_delete=False, dblclick_jump="open")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if cond.get("pjt_seq"):
            self.require_project(ctx, int(cond["pjt_seq"]), "IS_VIEW")
        rows, badges = ncr_list(s, ctx.user.user_seq, cond)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}, "badges": badges}

    def action_link(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        picked = [r for r in rows if r.get("ncr_seq")]
        if not picked:
            raise Invalid("연결할 NCR(부적합 대기가 아닌 줄)을 고르십시오.")
        from ..common import TaskIndex
        from ..models import MfNcr as N

        n0 = s.get(N, int(picked[0]["ncr_seq"]))
        if n0 is None:
            raise Invalid("부적합을 찾을 수 없습니다.")
        # 권한 점검 5: NCR을 읽은 직후 그 프로젝트의 권한부터 본다(오류 종류로 남의 NCR의 소속을 알 수 없게)
        self.require_project(ctx, n0.pjt_seq, "IS_VIEW")
        ncr_mod.require_link(s, ctx.user.user_seq, n0.pjt_seq)
        idx = TaskIndex(s, [n0.pjt_seq])
        t = idx.by_seq.get(int(params["link_task_seq"])) if params.get("link_task_seq") else None
        if t is None:
            raise Invalid("그 프로젝트의 작업을 고르십시오.")
        done = []
        for r in picked:
            n = s.get(N, int(r["ncr_seq"]))
            if n is None:
                raise Invalid("부적합을 찾을 수 없습니다.")
            self.require_project(ctx, n.pjt_seq, "IS_VIEW")
            if n.pjt_seq != t.pjt_seq:
                raise Invalid("다른 프로젝트의 작업에는 연결할 수 없습니다.")
            done.append(ncr_mod.link_task(s, ncr_seq=n.ncr_seq, task_key=t.task_key, user_seq=ctx.user.user_seq)["ncr_seq"])
        return {"message": f"{len(done)}건을 {task_label(t)} 작업에 연결했습니다.", "result": {"ncr_seqs": done}}

    def jump_open(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("ncr_seq"):
            raise Invalid("부적합 줄을 고르십시오.")
        self.require_project(ctx, int(rows[0]["pjt_seq"]), "IS_VIEW")
        return {"program_id": "05-05", "key": {"ncr_seq": rows[0]["ncr_seq"]}}

    def jump_open_issue(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("issue_seq"):
            raise Invalid("이슈가 있는 줄을 고르십시오.")
        self.require_project(ctx, int(rows[0]["pjt_seq"]), "IS_VIEW")
        return {"program_id": "04-09", "key": {"issue_seq": rows[0]["issue_seq"]}}
