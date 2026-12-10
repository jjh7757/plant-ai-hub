"""05-14 NCR·조달 선택 창 (설계서 05 5.14절) — 03의 Over-run 등록 창(`관련 근거`)·Catch-Up Plan 창이 여는 부품. 이 창은 저장하지 않는다.

- 입력(조회조건): `ref_type`(`NCR`·`조달`), `pjt_seq`(필수), `task_key`(선택), `scope`(`task` 이 작업 · `module` 같은 모듈 · `unit` 같은 호기 · `project` 프로젝트 전체, 작업이 있으면 기본 `task`),
  `open_only`(미결만·경고만, 기본 켬), `q`(번호·품명).
- 출력: 시트 `rows`의 한 줄 = `{ref_type, ref_seq(ncr_seq·mat_seq), ref_label(표시 문구), …열}`. [선택] 버튼(`pick`)은 고른 줄마다 `{ref_type, ref_seq, ref_label}`를 `result.refs`로 돌려준다
  (03이 `wk_overrun_ref`에 저장). 같은 목록을 코드도움 `ncr`·`mat`으로도 쓸 수 있다(모양은 각 파일 머리).
- 보이는 행은 8.2절과 같다(`visible_projects`, NCR은 그 프로젝트의 `IS_VIEW`, 조달은 `MF_VIEW`). 조달(`ref_type` `조달`)의 표시 문구는 `{품명} 납품예정 {MM-DD}`이고
  열은 품명(품번)·호기·진행 단계·최초/현재 납품예정일·지연 일수(ERP)·제작 영향 일수·경고·최근 발주번호다. `미결만·경고만`은 조달에서 경고·주의 자재만을 뜻한다.
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import Action, F, Option, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from ..codehelps.mat import scoped_rows as mat_scoped_rows
from ..codehelps.ncr import scoped_rows

COLS = [
    F("ref_type", "종류", readonly=True, width=50), F("ref_seq", "키", "int", hidden=True), F("ref_label", "표시 문구", readonly=True, width=260),
    F("ncr_no", "부적합번호", readonly=True, width=130), F("task_label", "작업", readonly=True, width=180), F("erp_unit_no", "호기", readonly=True, width=100),
    F("proc_name", "공정", readonly=True, width=100), F("insp_judge", "판정", readonly=True, width=60), F("disp_kind", "처리유형", readonly=True, width=70),
    F("status", "상태", readonly=True, width=80), F("age_days", "경과일수", "int", readonly=True, width=70),
    # 열(조달): 품명(품번) · 호기 · 진행 단계 · 최초/현재 납품예정일 · 지연 일수(ERP) · 제작 영향 일수 · 경고 · 최근 발주번호
    F("item_name", "품명", readonly=True, width=160), F("item_no", "품번", readonly=True, width=100), F("unit_text", "호기(설비)", readonly=True, width=70),
    F("stage", "진행 단계", readonly=True, width=70), F("orig_due_date", "최초 납품예정일", "date", readonly=True, width=100),
    F("cur_due_date", "현재 납품예정일", "date", readonly=True, width=100), F("erp_delay_days", "지연 일수(ERP)", "int", readonly=True, width=80),
    F("impact_days", "제작 영향 일수", "int", readonly=True, width=80), F("alert_text", "경고", readonly=True, width=110),
    F("last_po_no", "최근 발주번호", readonly=True, width=110),
]


@screen("05-14")
class RefPickScreen(PmsScreen):
    module = "mf"
    menu_cd = ("MFG03", "PIN09", "MYW01")
    in_menu = False
    name = "NCR·조달 선택"
    kind = "처리"
    buttons = ["query"]
    cond = [F("ref_type", "종류", "select", options=[Option(value="NCR", label="NCR"), Option(value="조달", label="조달")], default="NCR", required=True),
            F("pjt_seq", "프로젝트", "help", help="pjt", required=True), F("task_key", "작업 키", hidden=True),
            F("scope", "범위", "select", options=[Option(value="task", label="이 작업"), Option(value="module", label="같은 모듈"), Option(value="unit", label="같은 호기"),
                                                Option(value="project", label="프로젝트 전체")]),
            F("open_only", "미결만·경고만", "check", default=True), F("q", "검색어")]
    actions = [Action(id="pick", label="선택", need="read", scope="rows")]
    sheets = [Sheet(id="rows", label="선택", key=["ref_type", "ref_seq"], columns=COLS, editable=False, row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not cond.get("pjt_seq"):
            raise Invalid("프로젝트를 정해야 합니다.")
        kind = cond.get("ref_type") or "NCR"
        if kind == "조달":
            self.require_project(ctx, int(cond["pjt_seq"]), "MF_VIEW")
            rows = mat_scoped_rows(s, ctx.user.user_seq, {"pjt_seq": cond["pjt_seq"], "task_key": cond.get("task_key"), "scope": cond.get("scope"),
                                                          "alert_only": cond.get("open_only", True)}, cond.get("q") or "")
            for r in rows:
                r["ref_type"], r["ref_seq"] = "조달", r["mat_seq"]
            return {"head": None, "sheets": {"rows": {"rows": rows}}}
        self.require_project(ctx, int(cond["pjt_seq"]), "IS_VIEW")
        rows = scoped_rows(s, ctx.user.user_seq, {"pjt_seq": cond["pjt_seq"], "task_key": cond.get("task_key"), "scope": cond.get("scope"),
                                                  "open_only": cond.get("open_only", True)}, cond.get("q") or "")
        for r in rows:
            r["ref_type"], r["ref_seq"], r["ref_label"] = "NCR", r["ncr_seq"], r["ncr_nm"]
        return {"head": None, "sheets": {"rows": {"rows": rows}}}

    def action_pick(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        picked = [r for r in rows if r.get("ref_seq")]
        if not picked:
            raise Invalid("근거를 고르십시오.")
        return {"message": f"{len(picked)}건을 골랐습니다.", "result": {"refs": [{"ref_type": r["ref_type"], "ref_seq": r["ref_seq"], "ref_label": r["ref_label"]} for r in picked]}}
