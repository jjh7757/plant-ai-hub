"""검사의뢰조회 (ERP 04 5.5.1절, 6.5절 `qc_insp_req`) — 조회 화면.

- 검사의뢰는 03 구매납품 저장(미검사 행)과 04 작업실적 저장(최종검사 대상)이 검사의뢰 생성 처리(`qc.services.create_insp_req`)로 만든다. 이 화면은 읽기만 한다.
- 조회조건: 의뢰일(기간), 검사종류(수입·최종), 거래처, 품명, 프로젝트, 검사구분. 프로젝트 데이터 권한이 없는 프로젝트의 의뢰는 나오지 않는다(7.1절).
- Jump [수입검사입력]: 고른 수입검사 의뢰 중 남은 수량이 있는 것으로 수입검사입력의 새 문서를 연다(`init`). 같은 사업단위 의뢰끼리만.
  [최종검사관리]: 고른 최종검사 의뢰로 최종검사관리의 새 문서를 연다. 검사수량·합격수량 기본값은 남은 수량이고 판정은 비워 둔다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...da.models import DaItem
from ...pd.req_services import forbid_project, project_visible
from ..codehelps.insp_req import final_extras
from ..insp_services import proc_rows, req_rows
from ..models import QcInspReq

COLS = [
    F("insp_req_seq", "검사의뢰", "int", hidden=True),
    F("req_date", "의뢰일", "date", readonly=True, width=100),
    F("insp_req_no", "검사의뢰번호", readonly=True, width=130),
    F("insp_kind", "검사종류", "code", major="6031", readonly=True, width=80),
    F("src_no", "원천번호", readonly=True, width=150),
    F("cust_seq", "거래처", "help", help="cust", readonly=True, width=130),
    F("item_nm", "품명", readonly=True, width=170),
    F("item_no", "품번", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=120),
    F("req_qty", "의뢰수량", "qty", readonly=True, width=90),
    F("insp_qty", "검사수량", "qty", readonly=True, width=90),
    F("lot_no", "LotNo", readonly=True, width=110),
    F("heat_no", "용해번호", readonly=True, width=110),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_nm", "호기품명", readonly=True, width=120),
    F("insp_status", "검사구분", "code", major="6030", readonly=True, width=80),
    F("src_kind", "원천 종류", hidden=True),
    F("src_seq", "원천 키", "int", hidden=True),
    F("src_serl", "원천 행", "int", hidden=True),
    F("item_seq", "품목", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "int", hidden=True),
]
KINDS = [{"value": "수입검사", "label": "수입검사"}, {"value": "최종검사", "label": "최종검사"}]


@screen("FrmWQCInspReqList")
class InspReqListScreen(Screen):
    name = "검사의뢰조회"
    kind = "조회"
    cond = [
        F("req_date_from", "의뢰일(부터)", "date", default="this_month"), F("req_date_to", "의뢰일(까지)", "date"),
        F("insp_kind", "검사종류", "select", options=KINDS), F("cust_seq", "거래처", "help", help="cust"),
        F("item_name", "품명"), F("pjt_seq", "프로젝트", "help", help="pjt"), F("insp_status", "검사구분", "code", major="6030"),
    ]
    sheets = [Sheet(id="list", label="검사의뢰", key=["insp_req_seq"], columns=COLS, editable=False, row_add=False, row_delete=False)]
    jumps = [Jump(id="to_incoming", label="수입검사입력", target="FrmWQCIncomingInsp", **{"from": "list"}),
             Jump(id="to_final", label="최종검사관리", target="FrmWQCFinalInsp", **{"from": "list"})]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(QcInspReq).order_by(QcInspReq.req_date.desc(), QcInspReq.insp_req_no.desc())
        if cond.get("req_date_from"):
            q = q.where(QcInspReq.req_date >= cond["req_date_from"])
        if cond.get("req_date_to"):
            q = q.where(QcInspReq.req_date <= cond["req_date_to"])
        if cond.get("insp_kind"):
            q = q.where(QcInspReq.insp_kind == code("6031", cond["insp_kind"], session=s))
        if cond.get("cust_seq"):
            q = q.where(QcInspReq.cust_seq == cond["cust_seq"])
        if cond.get("item_name"):
            q = q.where(QcInspReq.item_seq.in_(select(DaItem.item_seq).where(DaItem.item_name.contains(cond["item_name"]))))
        if cond.get("pjt_seq"):
            q = q.where(QcInspReq.pjt_seq == cond["pjt_seq"])
        if cond.get("insp_status"):
            q = q.where(QcInspReq.insp_status == cond["insp_status"])
        if (vis := project_visible(s, ctx.user, QcInspReq.pjt_seq)) is not None:
            q = q.where(vis)
        return {"head": None, "sheets": {"list": {"rows": req_rows(s, list(s.scalars(q)))}}}

    # ---------- Jump ----------
    def _picked(self, ctx: ScreenContext, rows: list[dict], kind: str) -> list[dict]:
        s = ctx.session
        if not rows:
            raise Conflict("검사할 검사의뢰를 먼저 고르십시오.")
        want = code("6031", kind, session=s)
        reqs = [s.get(QcInspReq, r.get("insp_req_seq")) for r in rows]
        if any(r is None for r in reqs):
            raise Conflict("검사의뢰가 없습니다. 다시 조회하십시오.")
        for r in reqs:  # 7.1 요청 본문의 의뢰번호를 믿지 않고 의뢰마다 프로젝트 권한을 건다
            forbid_project(s, ctx.user, r.pjt_seq, "권한이 없는 프로젝트의 검사의뢰입니다.")
        bad = [r.insp_req_no for r in reqs if r.insp_kind != want]
        if bad:
            raise Conflict(f"{kind} 의뢰가 아닙니다: {', '.join(bad)}")
        done = [r.insp_req_no for r in reqs if r.req_qty <= r.insp_qty]
        if done:
            raise Conflict(f"검사가 끝난 검사의뢰입니다(남은 수량 없음): {', '.join(done)}")
        if len({r.biz_unit_seq for r in reqs}) > 1:
            raise Conflict("사업단위가 다른 검사의뢰는 한 문서로 검사할 수 없습니다. 같은 사업단위 의뢰만 고르십시오.")
        out = req_rows(s, reqs)
        return out

    def _head(self, ctx: ScreenContext, biz_unit_seq: int | None) -> dict:
        from plant_common import clock

        s = ctx.session
        head = {"biz_unit_seq": biz_unit_seq, "insp_date": clock.today(), "insp_dept_seq": ctx.user.dept_seq, "inspector_seq": ctx.user.emp_seq}
        for f, k in (("biz_unit_seq", "biz_unit"), ("insp_dept_seq", "dept"), ("inspector_seq", "emp")):
            fill_help(s, [head], f, k)
        return head

    @staticmethod
    def _item_row(r: dict) -> dict:
        keep = ("insp_req_seq", "item_seq", "item_no", "item_nm", "spec", "req_qty", "src_no", "cust_seq", "cust_cd", "cust_nm", "lot_seq", "lot_no",
                "heat_no", "mill_cert_no", "pjt_seq", "unit_seq", "pjt_cd", "pjt_nm", "unit_nm", "wo_seq", "wo_no", "result_no")
        row = {k: r.get(k) for k in keep}
        row.update({"_state": "A", "insp_req_no": r["insp_req_no"], "insp_qty": r["rest_qty"], "pass_qty": r["rest_qty"], "fail_qty": 0,
                    "judge": None, "mtr_checked": False})
        return row

    def jump_to_incoming(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        picked = self._picked(ctx, rows, "수입검사")
        return {"init": {"head": self._head(ctx, picked[0]["biz_unit_seq"]), "sheets": {"items": [self._item_row(r) for r in picked]}}}

    def jump_to_final(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        picked = self._picked(ctx, rows, "최종검사")
        final_extras(ctx.session, picked)
        items = []
        for r in picked:
            row = self._item_row(r)
            row.update({"proc_insp_judge": r["proc_insp_judge"], "proc_insp_judge_nm": r["proc_insp_judge_nm"], "open_ncr_cnt": r["open_ncr_cnt"]})
            items.append(row)
        return {"init": {"head": self._head(ctx, picked[0]["biz_unit_seq"]), "sheets": {"items": items, "procs": proc_rows(ctx.session, [r["wo_seq"] for r in picked if r.get("wo_seq")])}}}
