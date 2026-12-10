"""04-08 이슈 (프로젝트 안) (설계서 04 5.7절) — 한 프로젝트의 이슈 + 상태별·구분별 도넛 + 아래 NCR 목록.

- 프로젝트가 필수 조회조건이고 첫 줄에서 `require_project(…, "IS_VIEW")`로 01 7.2절·8.3절을 판정한다. 조건과 열은 04-07과 같고 프로젝트 열이 없으며
  호기·모듈·STAGE 조건이 더해진다(작업을 거쳐 거른다).
- 머리(`head`)는 프로젝트 한 건이다(`pjt_seq`·`pjt_no`·`pjt_nm`). [이슈 등록] Jump가 머리의 프로젝트를 채워 04-09를 연다.
- 시트: `sheet1` 이슈 목록 / `by_status`·`by_type` 도넛 자료(`code_cd`·`name`·`count`, 04 `issue_summary`와 같은 값이라 조회조건과 상관없는 프로젝트 전체)
  / `ncr` 공정 부적합(NCR) 표 — 05가 제공하는 부품 05-06(NCR 목록)의 자리다. 05 `list_ncr`를 늦게 불러 시트 하나로 보인다(05가 본문을 쓰기 전에는 빈 목록).
  열·건수 배지·동작은 05가 정한다. NCR 행의 이슈 번호를 누르면 04-09(`open_issue_from_ncr`), 원천(부적합번호)을 누르면 05-05가 열린다(05-05는 05가 만들 때 Jump를 더한다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Invalid
from plant_common.screen import F, Head, Jump, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from .. import qutil as q
from ..models import IsIssue
from ..services import issue_summary
from ..uikit import issue_columns, issue_list, new_issue_init, project_head
from .s0407 import COMMON_COND, ISSUE_BADGES

NCR_COLS = [
    F("ncr_seq", "NCR", "int", hidden=True), F("ncr_no", "부적합번호", readonly=True, width=130), F("proc_name", "공정", readonly=True, width=90),
    F("disp_kind", "처리유형", readonly=True, width=80), F("status", "상태", readonly=True, width=80), F("issue_date", "발행일", "date", readonly=True, width=90),
    F("age_days", "경과일", "int", readonly=True, width=60), F("content", "내용", readonly=True, width=240), F("issue_seq", "이슈", "int", hidden=True),
    F("issue_label", "이슈", readonly=True, width=60), F("gr_blocker", "GR 블로커", "check", readonly=True, width=70),
]
DONUT_COLS = [F("code_cd", "코드", hidden=True), F("name", "이름", readonly=True), F("count", "건수", "int", readonly=True)]


@screen("04-08")
class IssueProjectScreen(PmsScreen):
    module = "gr"
    menu_cd = "PIN09"
    in_menu = True
    menu_label = "이슈"
    name = "이슈 (프로젝트 안)"
    kind = "처리"
    buttons = ["query"]
    badges = ISSUE_BADGES
    cond = [F("pjt_seq", "프로젝트", "help", help="pjt", required=True), *COMMON_COND,
            F("unit_seq", "호기", "int"), F("module_seq", "모듈", "int"), F("stage_seq", "STAGE", "int")]
    head = Head(key=["pjt_seq"], fields=[F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True)])
    jumps = [Jump(id="open", label="이슈 상세", target="04-09", from_="sheet1"), Jump(id="new", label="이슈 등록", target="04-09", from_="head"),
             Jump(id="open_issue_from_ncr", label="이슈", target="04-09", from_="ncr")]
    sheets = [
        Sheet(id="sheet1", label="이슈", key=["issue_seq"], columns=issue_columns(False), editable=False, row_add=False, row_delete=False, dblclick_jump="open"),
        Sheet(id="by_status", label="상태별", key=["code_cd"], columns=DONUT_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="by_type", label="구분별", key=["code_cd"], columns=DONUT_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="ncr", label="공정 부적합(NCR)", key=["ncr_seq"], columns=NCR_COLS, editable=False, row_add=False, row_delete=False,
              dblclick_jump="open_issue_from_ncr"),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        pjt = int(cond["pjt_seq"])
        self.require_project(ctx, pjt, "IS_VIEW")
        rows, badges = issue_list(s, ctx.user.user_seq, cond, show_project=False)
        summ = issue_summary(s, pjt_seq=pjt)
        return {"head": project_head(s, pjt), "badges": badges, "sheets": {
            "sheet1": {"rows": rows},
            "by_status": {"rows": [{"code_cd": r["code_cd"], "name": r["name"], "count": r["count"]} for r in summ["by_status"]]},
            "by_type": {"rows": [{"code_cd": r["code_cd"], "name": r["name"], "count": r["count"]} for r in summ["by_type"]]},
            "ncr": {"rows": self._ncr_rows(ctx, pjt)}}}

    def _ncr_rows(self, ctx: ScreenContext, pjt: int) -> list[dict]:
        """05 `list_ncr`(읽기). 05 모듈이 없거나 처리가 실패하면 빈 목록. 이슈 열은 NCR이 가리키는 `issue_seq`의 ID(`I-004`)."""
        try:
            from ...mf import services as mf

            ncrs = mf.list_ncr(ctx.session, pjt_seq=pjt, status="all") or []
        except Exception:
            return []
        seqs = {n.get("issue_seq") for n in ncrs if n.get("issue_seq")}
        labels = {i.issue_seq: q.issue_label(i.issue_no) for i in ctx.session.scalars(select(IsIssue).where(IsIssue.issue_seq.in_(seqs)))} if seqs else {}
        return [{"ncr_seq": n.get("ncr_seq"), "ncr_no": n.get("ncr_no"), "proc_name": n.get("proc_name"), "disp_kind": n.get("disp_kind"), "status": n.get("status"),
                 "issue_date": n.get("issue_date"), "age_days": n.get("age_days"), "content": n.get("content"), "issue_seq": n.get("issue_seq"),
                 "issue_label": labels.get(n.get("issue_seq")), "gr_blocker": bool(n.get("gr_blocker"))} for n in ncrs]

    def jump_open(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("issue_seq") is None:
            raise Invalid("이슈를 고르십시오.")
        return {"program_id": "04-09", "key": {"issue_seq": rows[0]["issue_seq"]}}

    def jump_open_issue_from_ncr(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("issue_seq") is None:
            raise Invalid("이 부적합에는 연결된 이슈가 없습니다.")
        return {"program_id": "04-09", "key": {"issue_seq": rows[0]["issue_seq"]}}

    def jump_new(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """[이슈 등록]: 프로젝트가 채워진 채로 04-09를 연다. 이슈를 등록할 수 없는 프로젝트면 거절한다(`IS_CREATE`)."""
        pjt = (rows[0].get("pjt_seq") if rows else None)
        if not pjt:
            raise Invalid("프로젝트를 먼저 조회하십시오.")
        self.require_project(ctx, int(pjt), "IS_CREATE")
        return {"program_id": "04-09", "init": new_issue_init(ctx.session, ctx.user.user_seq, int(pjt))}
