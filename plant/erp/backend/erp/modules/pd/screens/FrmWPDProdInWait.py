"""생산입고대기조회 (ERP 04 5.4.9절, 7.5·7.7절) — 조회 화면. 최종 공정 실적 중 입고대기수량이 남은 것을 보이고 생산입고입력으로 넘긴다.

- 나오는 실적: 최종 공정 작업지시의 실적(재작업 제외)이고 양품이 있으며 입고상태가 `입고대기`인 것. MES가 `대상취소`로 대기 표시를 지운 실적은 나오지 않는다(7.5절).
- 입고대기수량 = 입고 한도 − 기입고수량. 한도는 최종검사여부가 꺼진 품목(`무검사`)이면 양품수량, 켜진 품목이면 최종검사 합격수량이다(`합격`, 합격수량이 없으면 `미검사`라 한도 0이므로 나오지 않는다).
  검사합격수량은 검사품만 보인다.
- 미결부적합: 프로젝트 품목의 작업지시들에 걸린 종결되지 않은 부적합 수(`qc.services.open_ncr_blockers`, 7.7절). 미결 부적합이 있거나 공정검사 최종 판정이 합격이 아니면
  그 행은 고를 수 없다(Jump가 막는다).
- Jump [생산입고입력]: 고른 실적의 입고대기수량을 `FrmWPDProdIn`의 `init`(머리 `biz_unit_seq`·`in_date`·`in_dept_seq`·`in_emp_seq`, 시트 `items`)으로 보낸다.
  사업단위가 다른 실적을 함께 고르면 막는다(머리의 사업단위가 하나이므로). 저장은 받는 화면이 한다.
"""

from __future__ import annotations

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, NotFound
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...pj import services as pj
from .. import prodin_services as ps
from .. import result_services as rs
from ..models import PdWorkorder, PdWorkResult

COLS = [
    F("work_date", "작업일", "date", readonly=True, width=100),
    F("wo_no", "작업지시번호", readonly=True, width=120),
    F("result_no", "실적번호", readonly=True, width=130),
    F("item_nm", "제품명", readonly=True, width=160),
    F("item_no", "제품번호", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=120),
    F("good_qty", "양품수량", "qty", readonly=True, width=90),
    F("pass_qty", "검사합격수량", "qty", readonly=True, width=100),
    F("in_qty", "기입고수량", "qty", readonly=True, width=90),
    F("wait_qty", "입고대기수량", "qty", readonly=True, width=100),
    F("insp_status", "검사구분", "code", major="6030", readonly=True, width=80),
    F("open_ncr_cnt", "미결부적합", "int", readonly=True, width=80),
    F("lot_no", "LotNo", readonly=True, width=120),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_nm", "호기품명", readonly=True, width=120),
    F("wbs_name", "WBS", readonly=True, width=120),
    F("in_wh_seq", "생산입고기본창고", "help", help="wh", readonly=True, width=130),
    F("result_seq", "실적", "int", hidden=True),
    F("wo_seq", "작업지시", "int", hidden=True),
    F("item_seq", "제품", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
    F("wbs_key", "WBS키", hidden=True),
    F("biz_unit_seq", "사업단위", "int", hidden=True),
    F("result_dept_seq", "실적부서", "int", hidden=True),
    F("valid_date", "유효일자", "date", hidden=True),
]


@screen("FrmWPDProdInWait")
class ProdInWaitScreen(Screen):
    name = "생산입고대기조회"
    kind = "조회"
    cond = [
        F("work_date_from", "작업일(부터)", "date", default="this_month"), F("work_date_to", "작업일(까지)", "date"),
        F("prod_dept_seq", "생산부서", "help", help="dept"), F("item_name", "제품명"),
        F("pjt_seq", "프로젝트", "help", help="pjt"), F("unit_seq", "호기", "help", help="pj_unit", help_ctx=["pjt_seq"]),
        F("insp_status", "검사구분", "select", options=[{"value": n, "label": n} for n in ("무검사", "미검사", "합격")]),
    ]
    sheets = [Sheet(id="list", label="입고대기 실적", key=["result_seq"], columns=COLS, editable=False, row_add=False, row_delete=False)]
    jumps = [Jump(id="to_prod_in", label="생산입고입력", target="FrmWPDProdIn", **{"from": "list"})]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        rows = ps.wait_rows(s, ctx.user, cond)
        fill_help(s, rows, "in_wh_seq", "wh")
        return {"head": None, "sheets": {"list": {"rows": rows}}}

    def jump_to_prod_in(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        s = ctx.session
        if not rows:
            raise Conflict("생산입고할 실적을 먼저 고르십시오.")
        items: list[dict] = []
        biz = None
        for r in rows:
            res = s.get(PdWorkResult, r.get("result_seq")) if r.get("result_seq") else None
            if res is None:
                raise NotFound("실적이 없습니다. 다시 조회하십시오.")
            wo = ps.check_target(s, res, s.get(PdWorkorder, res.wo_seq))
            if res.pjt_seq and not pj.has_project_access(s, res.pjt_seq, ctx.user):
                raise Forbidden("이 프로젝트에 대한 권한이 없습니다.")
            if res.in_status is None:
                raise Conflict(f"MES에서 입고 대상이 취소된 실적입니다({res.result_no}).")
            if biz is not None and res.biz_unit_seq != biz:
                raise Conflict("사업단위가 다른 실적은 한 번에 생산입고할 수 없습니다. 사업단위별로 나눠 고르십시오.")
            biz = res.biz_unit_seq
            ps.assert_not_blocked(s, wo, res)  # 7.7절: 미결 부적합이 있는 행은 고를 수 없다
            site = rs.site_item(s, res.biz_unit_seq, res.item_seq)
            info = ps.wait_info(s, res, wo, site)
            if info["insp_kind"] == "미검사":
                raise Conflict(f"최종검사에 합격한 수량이 없어 생산입고할 수 없습니다({res.result_no}).")
            if info["wait_qty"] <= 0:
                raise Conflict(f"입고대기수량이 없는 실적입니다({res.result_no}).")
            items.append({"_state": "A", "wo_seq": wo.wo_seq, "result_seq": res.result_seq, "item_seq": res.item_seq, "in_qty": info["wait_qty"],
                          "wh_seq": site.in_wh_seq if site else None, "result_dept_seq": res.result_dept_seq or wo.prod_dept_seq,
                          "lot_no": res.lot_no, "insp_status": code("6030", info["insp_kind"], session=s), "valid_date": res.valid_date,
                          "pjt_seq": res.pjt_seq, "unit_seq": res.unit_seq, "wbs_key": res.wbs_key})
        head = {"biz_unit_seq": biz or ctx.user.biz_unit_seq, "in_date": clock.today(), "in_dept_seq": ctx.user.dept_seq,
                "in_emp_seq": ctx.user.emp_seq}
        fill_help(s, [head], "biz_unit_seq", "biz_unit")
        fill_help(s, [head], "in_dept_seq", "dept")
        fill_help(s, [head], "in_emp_seq", "emp")
        return {"init": {"head": head, "sheets": {"items": ps.fill_in_rows(s, items)}}}
