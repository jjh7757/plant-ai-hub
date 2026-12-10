"""배부내역조회 (ERP 06 5.19절) — 프로세스 메뉴 `COS-002` [PJT원가/수익성] 제조원가, 조회 화면.

결산의 코스트센터 배부(7.4절)와 호기 배부(7.6절) 결과(`co_cc_cost`, `co_pjt_cost`, `co_unit_cost`)를 읽기만 한다(열의 뜻은 `sum_report_services`).

- 조회조건: 회계단위*, 원가연월*(5.19절은 조건을 적지 않아 다른 결과 조회와 같게 두었다) [자체]. 그 달 결산 실행이 없으면 빈 결과다.
- 왼쪽 트리: 화면 틀에 트리가 없어 노드 네 개를 시트(`tree`)로 둔다 — `프로젝트공통 → 프로젝트간접/직접 배부`, `프로젝트간접 → 프로젝트직접 배부`,
  `프로젝트 → 호기 배부`, `코스트센터배부리스트확인`(두 단계 전체). 노드를 고르면 위 시트가 채워진다.
- 위 시트: 보내는 코스트센터, 배부방법, 자체발생액, 배부받은금액, 배부대상금액, 배부한금액, 차액. 행을 고르면 아래 두 시트가 채워진다.
- 아래 왼쪽 `보내는 코스트센터의 세부금액내역`: 보내는 코스트센터, 원가계정과목, 자체발생액, 배부받은금액, 배부대상금액.
- 아래 오른쪽 `받는 대상의 배부받는 금액과 비율`: 받는 코스트센터, 프로젝트번호, 호기품명, 원가계정과목, 배부받은금액, 배부기준값, 비율. 프로젝트 데이터 권한(02 8.3절)이 없는 프로젝트의 행은 빠진다.
"""

from __future__ import annotations

from plant_common.screen import F, Layout, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from .. import sum_report_services as sr

TREE_COLS = [
    F("node_id", "노드", hidden=True),
    F("node_label", "배부내역", readonly=True, width=260),
]
TOP_COLS = [
    F("node_id", "노드", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("from_cc_seq", "보내는 코스트센터", "help", help="co_cc", readonly=True, width=190),
    F("method_nm", "배부방법", readonly=True, width=110),
    F("own_amt", "자체발생액", "amount", amount=True, readonly=True, width=110),
    F("recv_amt", "배부받은금액", "amount", amount=True, readonly=True, width=110),
    F("target_amt", "배부대상금액", "amount", amount=True, readonly=True, width=110),
    F("alloc_amt", "배부한금액", "amount", amount=True, readonly=True, width=110),
    F("diff_amt", "차액", "amount", amount=True, readonly=True, width=100),
]
DETAIL_COLS = [
    F("from_cc_seq", "보내는 코스트센터", "help", help="co_cc", readonly=True, width=170),
    F("cost_acct_seq", "원가계정과목", "help", help="co_cost_acct", readonly=True, width=200),
    F("own_amt", "자체발생액", "amount", amount=True, readonly=True, width=110),
    F("recv_amt", "배부받은금액", "amount", amount=True, readonly=True, width=110),
    F("target_amt", "배부대상금액", "amount", amount=True, readonly=True, width=110),
]
TARGET_COLS = [
    F("to_cc_seq", "받는 코스트센터", "help", help="co_cc", readonly=True, width=170),
    F("pjt_seq", "프로젝트번호", "help", help="pjt", readonly=True, width=140),
    F("unit_seq", "호기품명", "help", help="pj_unit", readonly=True, width=170),
    F("cost_acct_seq", "원가계정과목", "help", help="co_cost_acct", readonly=True, width=200),
    F("recv_amt", "배부받은금액", "amount", amount=True, readonly=True, width=110),
    F("basis_value", "배부기준값", "qty", readonly=True, width=110),
    F("rate", "비율", "qty", readonly=True, width=90),
]


@screen("FrmWCOAllocList")
class AllocListScreen(Screen):
    name = "배부내역조회"
    kind = "조회"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("yyyymm", "원가연월", "yyyymm", required=True),
    ]
    layout = Layout(left=["tree"], left_width=280)
    sheets = [
        Sheet(id="tree", label="배부내역", key=["node_id"], columns=TREE_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="top", label="보내는 코스트센터", key=["node_id", "from_cc_seq", "pjt_seq"], columns=TOP_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="detail", label="보내는 코스트센터의 세부금액내역", key=["from_cc_seq", "cost_acct_seq"], columns=DETAIL_COLS, editable=False,
              row_add=False, row_delete=False),
        Sheet(id="targets", label="받는 대상의 배부받는 금액과 비율", key=["to_cc_seq", "pjt_seq", "unit_seq", "cost_acct_seq"], columns=TARGET_COLS,
              editable=False, row_add=False, row_delete=False),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        acc, ym = int(cond["acc_unit_seq"]), cond["yyyymm"]
        if not key:
            return {"head": None, "sheets": {"tree": {"rows": sr.alloc_tree()}}}
        node = key.get("node_id")
        if ctx.query_from == "top" and key.get("node_id") and (key.get("from_cc_seq") or key.get("pjt_seq")):
            frm, pjt = key.get("from_cc_seq"), key.get("pjt_seq")
            detail = sr.alloc_detail_rows(s, acc, ym, node, frm, pjt, ctx.user)
            fill_help(s, detail, "from_cc_seq", "co_cc")
            fill_help(s, detail, "cost_acct_seq", "co_cost_acct")
            targets = sr.alloc_target_rows(s, ctx.user, acc, ym, node, frm, pjt)
            for f, kind in (("to_cc_seq", "co_cc"), ("pjt_seq", "pjt"), ("unit_seq", "pj_unit"), ("cost_acct_seq", "co_cost_acct")):
                fill_help(s, targets, f, kind)
            return {"head": None, "sheets": {"detail": {"rows": detail}, "targets": {"rows": targets}}}
        top = sr.alloc_top_rows(s, acc, ym, node, ctx.user)
        fill_help(s, top, "from_cc_seq", "co_cc")
        return {"head": None, "sheets": {"top": {"rows": top}, "detail": {"rows": []}, "targets": {"rows": []}}}
