"""코드관리(개발자) (ERP 01 5.37절) — 개발자용 설정 화면. 권한은 [운영] 운영환경설정(개발자) 메뉴가 정한다(8.1절).

1차 노드: 사용자정의코드 > 사용자정의코드분류등록(시스템 대분류 포함), 프로세스메뉴 > 프로세스메뉴등록.
추가정보정의(품목)·Jump등록·프로그램명수정·프로그램항목속성수정은 2차 화면(5.39~5.42절)이라 노드를 두지 않았다.
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

NODES = [
    {"node_path": "사용자정의코드", "node_name": "사용자정의코드", "program_id": None},
    {"node_path": "사용자정의코드/사용자정의코드분류등록", "node_name": "　사용자정의코드분류등록(시스템 대분류 포함)",
     "program_id": "FrmWSYMajorCode"},
    {"node_path": "프로세스메뉴", "node_name": "프로세스메뉴", "program_id": None},
    {"node_path": "프로세스메뉴/프로세스메뉴등록", "node_name": "　프로세스메뉴등록", "program_id": "FrmWSYProcMenu"},
]


@screen("FrmWSYCodeMgrDev")
class CodeMgrDevScreen(Screen):
    name = "코드관리(개발자)"
    kind = "설정"
    buttons = ["query"]
    jumps = [Jump(id="to_major", label="사용자정의코드분류등록", target="FrmWSYMajorCode", from_="node"),
             Jump(id="to_proc_menu", label="프로세스메뉴등록", target="FrmWSYProcMenu", from_="node")]
    sheets = [Sheet(id="node", label="코드관리 트리", key=["node_path"],
                    columns=[F("node_path", "노드경로", hidden=True), F("node_name", "노드", readonly=True, width=300),
                             F("program_id", "하위 화면", readonly=True, width=160)],
                    editable=False, row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        return {"head": None, "sheets": {"node": {"rows": [dict(n) for n in NODES]}}}

    def jump_to_major(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("program_id") != "FrmWSYMajorCode":
            raise Invalid("사용자정의코드분류등록 노드를 고르십시오.")
        return {"program_id": "FrmWSYMajorCode", "cond": {"include_system": True}}  # 응답 ③

    def jump_to_proc_menu(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("program_id") != "FrmWSYProcMenu":
            raise Invalid("프로세스메뉴등록 노드를 고르십시오.")
        return {"program_id": "FrmWSYProcMenu", "cond": {}}  # 응답 ③
