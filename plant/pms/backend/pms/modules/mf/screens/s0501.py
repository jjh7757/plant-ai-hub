"""05-01 모듈·설비 관리 (설계서 05 5.1절, 8.1·8.2절) — 3단 트리 표 `프로젝트 > 호기(설비) > 모듈`(모듈 줄 아래에 하위 작업이 읽기 전용으로).

- 좌측 메뉴 `제조 > 모듈·설비 관리`(`MFG02`)와 프로젝트 안 메뉴 `모듈·설비`(`PIN12`)에서 열린다. 프로젝트 안에서 열면 조건 `pjt_seq`로 그 프로젝트만 보인다
  (프로젝트가 정해지면 `MF_VIEW`를 판정한다). 목록은 `visible_projects`로 한 번에 거른다.
- 응답 시트 `tree`의 칸: `node_kind`(프로젝트·호기·모듈·작업), `level`(0~3), `tree_name`(들여쓴 이름), `module_text`(완료/전체), `ncr_cnt`·`mat_cnt` 등(`tree_view.py`).
- 건수 배지: 전체 모듈 / 시작전 / 진행중 / 지연 / 완료 / NCR 있음 / 자재 경고(모듈 줄 수). 규칙 ⑤ 이 화면은 저장하지 않는다.
- Jump: `WBS에서 보기`(고른 줄의 작업으로 02-07), `호기 상세`(05-02), `모듈 상세`(05-03). `모듈 일괄 생성`(05-12)은 2차라 만들지 않는다.
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import F, Jump, ScreenContext, Sheet, screen

from ....screenbase import Badge, PmsScreen
from .. import codehelps, module, tree_view  # noqa: F401  통합 검색(`@search_provider("모듈")`)·코드도움 등록

COLS = [
    F("node_id", "노드", hidden=True), F("level", "단계", "int", hidden=True), F("node_kind", "구분", readonly=True, width=60),
    F("pjt_seq", "프로젝트", "int", hidden=True), F("unit_seq", "호기", "int", hidden=True), F("module_seq", "모듈", "int", hidden=True),
    F("task_seq", "작업", "int", hidden=True), F("task_key", "작업 키", hidden=True),
    F("tree_name", "프로젝트 / 호기(설비) / 모듈", readonly=True, width=300),
    F("pm_name", "PM", readonly=True, width=80), F("ship_status", "출하 상태", readonly=True, width=70),
    F("due_date", "납기일", "date", readonly=True, width=90), F("fc_ship_date", "예상 출하일", "date", readonly=True, width=90),
    F("float_days", "출하 여유", "int", readonly=True, width=70), F("due_judge", "납기 판정", readonly=True, width=70),
    F("module_text", "모듈", readonly=True, width=70), F("module_no", "모듈 번호", readonly=True, width=80),
    F("module_name", "모듈명", readonly=True, width=140), F("module_kind_cd", "모듈 구분", "code", major="5001", readonly=True, width=100),
    F("proc_name", "작업 종류", readonly=True, width=70), F("status", "작업 상태", readonly=True, width=70), F("status_cd", "작업 상태 코드", hidden=True),
    F("done_rate", "완료율", "rate", readonly=True, width=60), F("plan_from", "계획시작", "date", readonly=True, width=90),
    F("plan_to", "계획완료", "date", readonly=True, width=90), F("act_to", "실적완료", "date", readonly=True, width=90),
    F("dept_name", "담당 부서", readonly=True, width=100), F("assignee_name", "대표 담당자", readonly=True, width=80),
    F("erp_item_no", "ERP 품번", readonly=True, width=100), F("ncr_cnt", "미결 NCR", "int", readonly=True, width=70),
    F("mat_cnt", "경고 자재", "int", readonly=True, width=70),
]


@screen("05-01")
class ModuleManageScreen(PmsScreen):
    module = "mf"
    menu_cd = ("MFG02", "PIN12")
    in_menu = True
    name = "모듈·설비 관리"
    kind = "조회"
    buttons = ["query"]
    badges = [Badge("all", "전체 모듈", {"status_cd": "", "ncr_only": False, "mat_only": False}),
              Badge("todo", "시작전", {"status_cd": "@code:3010:시작전", "ncr_only": False, "mat_only": False}),
              Badge("doing", "진행중", {"status_cd": "@code:3010:진행중", "ncr_only": False, "mat_only": False}),
              Badge("delay", "지연", {"status_cd": "@code:3010:지연", "ncr_only": False, "mat_only": False}),
              Badge("done", "완료", {"status_cd": "@code:3010:완료", "ncr_only": False, "mat_only": False}),
              Badge("ncr", "NCR 있음", {"status_cd": "", "ncr_only": True, "mat_only": False}),
              Badge("mat", "자재 경고", {"status_cd": "", "ncr_only": False, "mat_only": True})]
    cond = [F("pjt_seq", "프로젝트", "help", help="pjt"), F("unit_seq", "호기", "help", help="unit"), F("module_kind_cd", "모듈 구분", "code", major="5001"),
            F("status_cd", "작업 상태", "code", major="3010"), F("dept_seq", "담당 부서", "help", help="dept"),
            F("ncr_only", "미결 NCR 있는 것만", "check"), F("mat_only", "경고 자재 있는 것만", "check"), F("hide_done", "완료 모듈 숨기기", "check")]
    jumps = [Jump(id="open_task", label="WBS에서 보기", target="02-07", from_="tree"), Jump(id="open_unit", label="호기 상세", target="05-02", from_="tree"),
             Jump(id="open_module", label="모듈 상세", target="05-03", from_="tree")]
    sheets = [Sheet(id="tree", label="모듈·설비", key=["node_id"], columns=COLS, editable=False, row_add=False, row_delete=False, dblclick_jump="open_module")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if cond.get("pjt_seq"):
            self.require_project(ctx, int(cond["pjt_seq"]), "MF_VIEW")
        rows, badges = tree_view.tree(s, ctx.user.user_seq, cond)
        return {"head": None, "sheets": {"tree": {"rows": rows}}, "badges": badges}

    @staticmethod
    def _row(rows: list[dict]) -> dict:
        if not rows:
            raise Invalid("줄을 고르십시오.")
        return rows[0]

    def jump_open_task(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._row(rows)
        if not r.get("task_seq"):
            raise Invalid("작업이 있는 줄(모듈·하위 작업)을 고르십시오.")
        self.require_project(ctx, int(r["pjt_seq"]), "MF_VIEW")
        return {"program_id": "02-07", "key": {"task_seq": r["task_seq"]}}

    def jump_open_unit(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._row(rows)
        if not r.get("unit_seq"):
            raise Invalid("호기 줄(또는 그 아래 줄)을 고르십시오.")
        self.require_project(ctx, int(r["pjt_seq"]), "MF_VIEW")
        return {"program_id": "05-02", "key": {"unit_seq": r["unit_seq"]}}

    def jump_open_module(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._row(rows)
        if not r.get("module_seq"):
            raise Invalid("모듈 줄(또는 그 아래 줄)을 고르십시오.")
        self.require_project(ctx, int(r["pjt_seq"]), "MF_VIEW")
        return {"program_id": "05-03", "key": {"module_seq": r["module_seq"]}}
