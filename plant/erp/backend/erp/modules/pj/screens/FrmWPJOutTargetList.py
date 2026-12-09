"""프로젝트출고대상조회(내자) (ERP 02 5.7절 S36) — 조회 화면. 프로젝트가 지정된 입고 행을 보고 출고요청·출고로 넘긴다.

- 대상: 03의 구매입고 행(`pu_in_row`)과 04의 생산입고 행(`pd_prod_in_row`) 가운데 프로젝트가 있는 행. 읽기만 한다. 재고수량은 04 현재고(`lg_stock`)에서
  그 프로젝트·호기 축으로, 출고요청수량·출고수량은 `pj_mat_out_req_row`·`pj_mat_out_row`의 원천(입고 행)으로 센다.
  출고요청진행상태·출고진행상태는 입고수량 대비 미진행·진행중·완료다. 수량은 입고 행의 단위로 더한다(출고요청·출고를 이 화면의 Jump로 만들면 같은 단위다).
- 권한 있는 프로젝트의 행만 나온다(8.3절).
- Jump: [프로젝트자재출고요청](새 문서, 요청수량 = 입고수량 − 이미 요청한 수량), [프로젝트자재출고](새 문서, 수량 = 입고수량 − 이미 출고한 수량, 출고구분 프로젝트출고).
"""

from __future__ import annotations

from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from .. import matout_services as ms

COND = [
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", default="my_biz_unit"),
    F("in_date_from", "입고일(시작)", "date"),
    F("in_date_to", "입고일(끝)", "date"),
    F("in_emp_seq", "입고담당자", "help", help="emp"),
    F("in_dept_seq", "입고담당부서", "help", help="dept"),
    F("class_s_seq", "자재소분류", "help", help="item_class_s"),
    F("item_name", "자재명"),
    F("asset_seq", "품목자산분류", "help", help="item_asset"),
    F("type_seq", "프로젝트유형", "help", help="pj_type"),
    F("pjt_seq", "프로젝트", "help", help="pjt"),
    F("pjt_no", "프로젝트번호"),
    F("in_kind", "입고구분", "select", options=[{"value": "구매입고", "label": "구매입고"}, {"value": "생산입고", "label": "생산입고"}]),
]
COLS = [
    F("in_date", "입고일", "date", readonly=True, width=90),
    F("in_kind", "입고구분", readonly=True, width=70),
    F("pjt_name", "프로젝트", readonly=True, width=160),
    F("pjt_no", "프로젝트번호", readonly=True, width=130),
    F("unit_no", "호기품번", readonly=True, width=130),
    F("class_nm", "자재소분류", readonly=True, width=110),
    F("item_nm", "자재명", readonly=True, width=180),
    F("item_no", "자재번호", readonly=True, width=120),
    F("spec", "자재규격", readonly=True, width=120),
    F("lot_no", "LotNo", readonly=True, width=120),
    F("wh_seq", "창고", "help", help="wh", readonly=True, width=110),
    F("in_qty", "입고수량", "qty", readonly=True, width=90),
    F("req_qty", "출고요청수량", "qty", readonly=True, width=90),
    F("out_qty", "출고수량", "qty", readonly=True, width=90),
    F("stock_qty", "재고수량", "qty", readonly=True, width=90),
    F("req_progress_cd", "출고요청진행상태", "code", major="1019", readonly=True, width=90),
    F("out_progress_cd", "출고진행상태", "code", major="1019", readonly=True, width=90),
    F("src_kind", "원천", hidden=True),
    F("src_seq", "원천 키", "int", hidden=True),
    F("src_serl", "원천 행", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
    F("item_seq", "자재", "int", hidden=True),
    F("lot_seq", "Lot", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "int", hidden=True),
    F("qty_unit_seq", "단위", "int", hidden=True),
]


@screen("FrmWPJOutTargetList")
class OutTargetListScreen(Screen):
    name = "프로젝트출고대상조회(내자)"
    kind = "조회"
    cond = COND
    sheets = [Sheet(id="list", label="입고 행", key=["src_kind", "src_seq", "src_serl"], columns=COLS, editable=False, row_add=False,
                    row_delete=False)]
    jumps = [
        Jump(id="to_out_req", label="프로젝트자재출고요청", target="FrmWPJMatOutReq", **{"from": "list"}),
        Jump(id="to_out", label="프로젝트자재출고", target="FrmWPJMatOut", **{"from": "list"}),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        rows = ms.target_rows(ctx.session, ctx.user, cond)
        return {"head": None, "sheets": {"list": {"rows": rows}}}

    def jump_to_out_req(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"init": ms.init_req_from_in(ctx.session, ctx.user, rows)}

    def jump_to_out(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"init": ms.init_out_from_in(ctx.session, ctx.user, rows)}
