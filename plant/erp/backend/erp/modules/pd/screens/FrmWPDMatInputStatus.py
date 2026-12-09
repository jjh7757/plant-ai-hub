"""실자재투입현황 (ERP 04 5.4.6절, 7.5절) — 조회 화면. 프로젝트·호기에 어느 용해번호의 자재가 들어갔는지를 보인다.

- 조회조건 프로젝트는 필수다. 데이터북의 자재 목록은 MES가 만들고 이 화면은 ERP 쪽 대조용이다.
- 7.5절 "투입 수신": 프로젝트 작업지시의 투입 가운데 같은 자재·Lot의 프로젝트자재출고 행에 잇지 못한 것은 **출고 없는 투입**이다.
  설계서 열 목록에는 없지만 "실자재투입현황에서 보이고"라고 정해 열 `출고없음`을 더했다(출고 행이 이어진 투입은 비어 있다).
- 용해번호·자재성적서번호는 Lot(`lg_lot`)의 값, 투입일은 실적의 작업일, 원천은 투입 행의 원천(MES·ERP)이다. 취소된 실적은 나오지 않는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Invalid
from plant_common.screen import F, Screen, ScreenContext, Sheet, screen

from ...da.models import DaItem
from ...lg.models import LgLot
from ...pj import services as pj
from ..models import PdMatInput, PdWorkorder, PdWorkResult
from .. import req_services
from ....lookups import fill_help

COLS = [
    F("result_seq", "실적", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_nm", "호기품명", readonly=True, width=120),
    F("wo_no", "작업지시번호", readonly=True, width=120),
    F("proc_seq", "공정", "help", help="proc", readonly=True, width=100),
    F("item_nm", "제품명", readonly=True, width=150),
    F("mat_nm", "자재명", readonly=True, width=150),
    F("mat_no", "자재번호", readonly=True, width=120),
    F("mat_spec", "규격", readonly=True, width=110),
    F("lot_no", "LotNo", readonly=True, width=130),
    F("heat_no", "용해번호", readonly=True, width=110),
    F("mill_cert_no", "자재성적서번호", readonly=True, width=130),
    F("input_qty", "투입수량", "qty", readonly=True, width=90),
    F("work_date", "투입일", "date", readonly=True, width=100),
    F("source", "원천", "code", major="6013", readonly=True, width=60),
    F("no_out", "출고없음", "check", readonly=True, width=70),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
    F("wbs_key", "WBS키", hidden=True),
]


@screen("FrmWPDMatInputStatus")
class MatInputStatusScreen(Screen):
    name = "실자재투입현황"
    kind = "조회"
    cond = [
        F("pjt_seq", "프로젝트", "help", help="pjt", required=True),
        F("unit_seq", "호기", "help", help="pj_unit", help_ctx=["pjt_seq"]),
        F("wo_no", "작업지시번호"), F("mat_name", "자재명"), F("heat_no", "용해번호"),
    ]
    sheets = [Sheet(id="list", label="실자재투입", key=["result_seq", "serl"], columns=COLS, editable=False, row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not cond.get("pjt_seq"):
            raise Invalid("프로젝트는 필수 조건입니다.")
        pj.validate_project_ref(s, int(cond["pjt_seq"]), user=ctx.user, new_input=False)  # 권한·존재(완료·중단 프로젝트도 본다)
        q = (select(PdMatInput, PdWorkResult, PdWorkorder, DaItem, LgLot)
             .join(PdWorkResult, PdWorkResult.result_seq == PdMatInput.result_seq)
             .join(PdWorkorder, PdWorkorder.wo_seq == PdWorkResult.wo_seq)
             .join(DaItem, DaItem.item_seq == PdMatInput.mat_item_seq)
             .join(LgLot, LgLot.lot_seq == PdMatInput.lot_seq, isouter=True)
             .where(PdWorkResult.is_canceled == False, PdWorkResult.pjt_seq == int(cond["pjt_seq"]))  # noqa: E712
             .order_by(PdWorkResult.work_date, PdWorkorder.wo_no, PdMatInput.result_seq, PdMatInput.serl))
        if cond.get("unit_seq"):
            q = q.where(PdWorkResult.unit_seq == cond["unit_seq"])
        if cond.get("wo_no"):
            q = q.where(PdWorkorder.wo_no.contains(cond["wo_no"]))
        if cond.get("mat_name"):
            q = q.where(DaItem.item_name.contains(cond["mat_name"]))
        if cond.get("heat_no"):
            q = q.where(LgLot.heat_no.contains(cond["heat_no"]))
        item_names = {i.item_seq: i.item_name for i in s.scalars(select(DaItem))}
        rows = []
        for m, res, wo, mat, lot in s.execute(q):
            rows.append({"result_seq": m.result_seq, "serl": m.serl, "wo_no": wo.wo_no, "proc_seq": res.proc_seq,
                         "item_nm": item_names.get(res.item_seq), "mat_nm": mat.item_name, "mat_no": mat.item_no, "mat_spec": mat.spec,
                         "lot_no": lot.lot_no if lot else None, "heat_no": lot.heat_no if lot else None,
                         "mill_cert_no": lot.mill_cert_no if lot else None, "input_qty": m.input_qty, "work_date": res.work_date,
                         "source": m.source, "no_out": m.out_kind != "PJOUT", "pjt_seq": res.pjt_seq, "unit_seq": res.unit_seq,
                         "wbs_key": res.wbs_key})
        fill_help(s, rows, "proc_seq", "proc")
        req_services.fill_project_cols(s, rows)
        return {"head": None, "sheets": {"list": {"rows": rows}}}
