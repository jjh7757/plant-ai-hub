"""프로젝트자재구매진행조회 (ERP 03 5.8절) — 프로젝트 × 재료자원 행 × 호기 한 줄로 필요수량부터 입고까지 한 화면에서 본다.

줄은 `pu.services.procurement_status_rows`가 만든다(IF-PMS-08 자재 부분의 원천과 같은 함수). 이 화면은 그 줄에 조회조건을 걸고 표시 칸을 채운다.
- 조회조건: 사업단위*, 프로젝트유형, 프로젝트*, 프로젝트번호, 호기, 조달구분, 진행 단계, 구매요청일, 구매요청번호, 구매거래처, 품목자산분류, 자재명, 자재번호,
  지연만, 구매요청중단 건 제외. 프로젝트 데이터 권한이 없는 프로젝트는 볼 수 없다(8.1절).
- 요청이 아직 없는 자재도 필요수량과 함께 `요청 전` 줄로 나온다. 호기 공통 줄은 호기가 비어 있다.
- Jump [프로젝트자재출고요청](02): 고른 줄의 입고수량 − 출고요청수량을 요청수량으로 한 새 출고요청 문서(`init`)를 연다.
- 만들지 않은 것: 외주여부 행(2차).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Forbidden, NotFound
from plant_common.screen import F, Jump, Option, Screen, ScreenContext, Sheet, screen

from ...da.models import DaItem
from ...pj import services as pj
from .. import po_services as pos
from ..req_services import fill_item_rows
from ..services import procurement_status_rows

STAGES = [Option(value=x, label=x) for x in ("요청 전", "요청", "품의", "발주", "납품", "입고")]
COLS = [
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("bom_serl", "재료자원 행", "int", hidden=True, readonly=True),
    F("req_stopped", "구매요청중단", "check", readonly=True, width=80),
    F("appro_stopped", "품의중단", "check", readonly=True, width=70),
    F("po_stopped", "발주중단", "check", readonly=True, width=70),
    F("bom_level", "BOM레벨", readonly=True, width=80),
    F("proc_cd", "조달구분", "code", major="7010", readonly=True, width=90),
    F("unit_seq", "호기품명", "help", help="pj_unit", readonly=True, width=130),
    F("unit_cd", "호기품번", readonly=True, width=120),
    F("item_no", "자재번호", readonly=True, width=120),
    F("item_seq", "자재명", "help", help="item", readonly=True, width=180),
    F("spec", "규격", readonly=True, width=140),
    F("pur_unit_seq", "단위", "help", help="unit", readonly=True, width=70),
    F("req_qty", "필요수량", "qty", readonly=True, width=100),
    F("req_row_qty", "구매요청수량", "qty", readonly=True, width=100),
    F("appro_qty", "품의수량", "qty", readonly=True, width=100),
    F("po_qty", "발주수량", "qty", readonly=True, width=100),
    F("delv_qty", "납품수량", "qty", readonly=True, width=100),
    F("in_qty", "입고수량", "qty", readonly=True, width=100),
    F("out_req_qty", "출고요청수량", "qty", readonly=True, width=100),
    F("out_qty", "출고수량", "qty", readonly=True, width=100),
    F("pjt_stock_qty", "프로젝트재고", "qty", readonly=True, width=100),
    F("stage", "진행 단계", readonly=True, width=80),
    F("last_po_no", "최근 발주번호", readonly=True, width=170),
    F("cust_seq", "구매거래처", "help", help="cust", readonly=True, width=150),
    F("orig_due_date", "최초납품예정일", "date", readonly=True, width=110),
    F("due_date", "현재납품예정일", "date", readonly=True, width=110),
    F("delay_days", "지연일수", "int", readonly=True, width=70),
    F("bom_change", "재료자원변경", readonly=True, width=260),
]


@screen("FrmWPUPjtProgress")
class PjtProgressScreen(Screen):
    name = "프로젝트자재구매진행조회"
    kind = "조회"
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
        F("type_seq", "프로젝트유형", "help", help="pj_type"),
        F("pjt_seq", "프로젝트", "help", help="pjt", required=True),
        F("pjt_no", "프로젝트번호"),
        F("unit_seq", "호기", "help", help="pj_unit", help_ctx=["pjt_seq"]),
        F("proc_cd", "조달구분", "code", major="7010"),
        F("stage", "진행 단계", "select", options=STAGES),
        F("req_date", "구매요청일", "date"),
        F("req_no", "구매요청번호"),
        F("cust_seq", "구매거래처", "help", help="cust"),
        F("asset_seq", "품목자산분류", "help", help="item_asset"),
        F("item_name", "자재명"),
        F("item_no", "자재번호"),
        F("late_only", "지연만", "check"),
        F("no_stopped", "구매요청중단 건 제외", "check"),
    ]
    jumps = [Jump(id="to_out_req", label="프로젝트자재출고요청", target="FrmWPJMatOutReq", **{"from": "list"})]
    sheets = [Sheet(id="list", label="자재 구매 진행", key=["pjt_seq", "bom_serl", "unit_seq"], columns=COLS, row_add=False,
                    row_delete=False)]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        pjt_seq = int(cond["pjt_seq"])
        if not pj.has_project_access(s, pjt_seq, ctx.user):
            raise Forbidden("이 프로젝트에 대한 권한이 없습니다.")
        raw = procurement_status_rows(s, biz_unit_seq=cond["biz_unit_seq"], pjt_seq=pjt_seq, base_date=clock.today())
        p = pj.current_project(s, pjt_seq)
        if cond.get("type_seq") and (p is None or p.type_seq != cond["type_seq"]):
            raw = []
        if cond.get("pjt_no") and (p is None or cond["pjt_no"] not in (p.pjt_no or "")):
            raw = []
        items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_({r["item_seq"] for r in raw if r["item_seq"]} or [-1])))}
        rows = []
        for r in raw:
            it = items.get(r["item_seq"])
            if not self._match(cond, r, it):
                continue
            d = {c.name: r.get(c.name) for c in COLS}
            d["item_no"] = it.item_no if it else None
            d["spec"] = it.spec if it else None
            d["bom_change"] = (("[확인필요] " if r["bom_check"] else "") + (r["bom_change_note"] or "")).strip() or None
            rows.append(d)
        fill_item_rows(s, rows)
        return {"head": None, "sheets": {"list": {"rows": rows}}}

    @staticmethod
    def _match(cond: dict, r: dict, it) -> bool:
        if cond.get("unit_seq") and r["unit_seq"] != cond["unit_seq"]:
            return False
        if cond.get("proc_cd") and r["proc_cd"] != cond["proc_cd"]:
            return False
        if cond.get("stage") and r["stage"] != cond["stage"]:
            return False
        if cond.get("req_date") and cond["req_date"] not in r["req_dates"]:
            return False
        if cond.get("req_no") and not any(cond["req_no"] in n for n in r["req_nos"]):
            return False
        if cond.get("cust_seq") and r["cust_seq"] != cond["cust_seq"]:
            return False
        if cond.get("asset_seq") and (it is None or it.asset_seq != cond["asset_seq"]):
            return False
        if cond.get("item_name") and (it is None or cond["item_name"] not in (it.item_name or "")):
            return False
        if cond.get("item_no") and (it is None or cond["item_no"] not in (it.item_no or "")):
            return False
        if cond.get("late_only") and r["delay_days"] <= 0:
            return False
        if cond.get("no_stopped") and r["req_stopped"]:
            return False
        return True

    # ---------- Jump ----------
    def jump_to_out_req(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows:
            raise NotFound("출고를 요청할 줄을 고르십시오.")
        return {"init": pos.init_out_req_from_status(ctx.session, ctx.user, rows)}

