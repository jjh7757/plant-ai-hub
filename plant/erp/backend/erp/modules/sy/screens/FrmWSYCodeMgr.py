"""코드관리 (ERP 01 5.27절) — 왼쪽 트리의 노드를 누르면 하위 화면이 열리는 설정 화면.

1차 노드는 사용자정의코드 > 사용자정의코드분류등록 하나다. 이 화면에서 여는 분류등록은 시스템 대분류가 보이지 않는다(5.28절).
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

NODES = [
    {"node_path": "사용자정의코드", "node_name": "사용자정의코드", "program_id": None},
    {"node_path": "사용자정의코드/사용자정의코드분류등록", "node_name": "　사용자정의코드분류등록", "program_id": "FrmWSYMajorCode"},
]


@screen("FrmWSYCodeMgr")
class CodeMgrScreen(Screen):
    name = "코드관리"
    kind = "설정"
    buttons = ["query"]  # 노드를 보여 줄 뿐 저장할 값이 없다
    jumps = [Jump(id="to_major", label="사용자정의코드분류등록", target="FrmWSYMajorCode", from_="node")]
    sheets = [Sheet(id="node", label="코드관리 트리", key=["node_path"], dblclick_jump="to_major",
                    columns=[F("node_path", "노드경로", hidden=True), F("node_name", "노드", readonly=True, width=260),
                             F("program_id", "하위 화면", readonly=True, width=160)],
                    editable=False, row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        return {"head": None, "sheets": {"node": {"rows": [dict(n) for n in NODES]}}}

    def jump_to_major(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("program_id") != "FrmWSYMajorCode":
            raise Invalid("사용자정의코드분류등록 노드를 고르십시오.")
        return {"program_id": "FrmWSYMajorCode", "cond": {"include_system": False}}  # 응답 ③
