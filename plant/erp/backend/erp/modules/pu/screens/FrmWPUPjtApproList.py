"""프로젝트구매품의품목조회 (ERP 03 5.6절) — 품의 행 단위 조회, [중단 체크 저장], 발주로 가는 Jump와 발주 일괄 생성·삭제.

- 조회조건: 사업단위*, 품의일*(기간), 품의번호, 품의부서, 품의담당자, 구매거래처, 요청납기일, 내외자구분, 진행상태(기본 `미완료`), 품목자산분류,
  품명, 품번, 구매요청번호, 프로젝트명, 프로젝트번호, 호기. 프로젝트 구매품의(`PJT`)만 나오고 권한 없는 프로젝트의 행은 뺀다(8.1절).
- 첫 행은 합계(품의수량·발주수량·미발주수량·금액).
- 확정된 품의의 `미완료` 행만 발주로 넘길 수 있다. Jump [프로젝트구매발주입력]은 구매거래처·내외자구분·통화가 같은 행끼리만 넘기고, 다르면
  넘기지 않고 알린다(7.2절).
- [프로젝트구매발주일괄생성]: 고른 행을 구매거래처·내외자구분·통화별로 묶어 발주를 만든다(`po_bulk.create_bulk_po`). [프로젝트구매발주삭제]:
  일괄 생성된 발주를 지운다(납품이 진행된 발주는 지우지 않는다).
- 저장: 중단 체크만 저장한다. 중단한 행은 발주로 넘길 수 없고 예산 통제의 사용액에서 미발주 잔량 금액이 빠진다(7.8절). 발주가 끝난 행은 중단할 수 없다.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Errors, Forbidden, NotFound
from plant_common.screen import Action, F, Jump, Option, Screen, ScreenContext, Sheet, check_updated_at, screen

from ....lookups import fill_help
from ...da.models import DaItem
from ...pj import services as pj
from ...pj.models import PjProject
from .. import po_bulk
from ..models import PuAppro, PuApproRow, PuReq
from ..req_services import DOC_PJT, fill_item_rows, project_visible

PROGRESS = [Option(value="미완료", label="미완료"), Option(value="완료", label="완료"), Option(value="중단", label="중단"),
            Option(value="전체", label="전체")]
COLS = [
    F("appro_seq", "구매품의", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("is_confirmed", "확정", "check", readonly=True, hidden=True),
    F("is_stopped", "중단", "check", width=50),
    F("appro_no", "품의번호", readonly=True, width=170),
    F("appro_date", "품의일", "date", readonly=True, width=100),
    F("cust_seq", "구매거래처", "help", help="cust", readonly=True, width=150),
    F("pjt_seq", "프로젝트명", "help", help="pjt", readonly=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기품명", "help", help="pj_unit", readonly=True, width=130),
    F("item_seq", "품명", "help", help="item", readonly=True, width=180),
    F("item_no", "품번", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=140),
    F("appro_qty", "품의수량", "qty", readonly=True, width=100),
    F("po_qty", "발주수량", "qty", readonly=True, width=100),
    F("unpo_qty", "미발주수량", "qty", readonly=True, width=100),
    F("cur_code", "통화", readonly=True, width=60),
    F("price", "단가", "price", readonly=True, amount=True, width=110),
    F("amt", "품의금액", "price", readonly=True, amount=True, width=120),
    F("vat_amt", "부가세", "price", readonly=True, amount=True, width=110),
    F("tot_amt", "금액계", "price", readonly=True, amount=True, width=120),
    F("due_req_date", "납기", "date", readonly=True, width=100),
    F("progress", "진행상태", "code", major="5006", readonly=True, width=80),
    F("in_out_kind", "내외자구분", "code", major="5003", readonly=True, hidden=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def _keys(rows: list[dict]) -> list[tuple[int, int]]:
    return [(int(x["appro_seq"]), int(x["serl"])) for x in rows if x.get("appro_seq") and x.get("serl")]


@screen("FrmWPUPjtApproList")
class PjtApproListScreen(Screen):
    name = "프로젝트구매품의품목조회"
    kind = "조회"
    buttons = ["query", "save"]  # 5.6절 버튼: 조회, 저장(중단 체크 저장)
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
        F("appro_date_from", "품의일(부터)", "date", required=True, default="this_month"),
        F("appro_date_to", "품의일(까지)", "date", required=True, default="this_month"),
        F("appro_no", "품의번호"),
        F("dept_seq", "품의부서", "help", help="dept"),
        F("emp_seq", "품의담당자", "help", help="emp"),
        F("cust_seq", "구매거래처", "help", help="cust"),
        F("due_req_date", "요청납기일", "date"),
        F("in_out_kind", "내외자구분", "code", major="5003"),
        F("progress", "진행상태", "select", options=PROGRESS, default="미완료"),
        F("asset_seq", "품목자산분류", "help", help="item_asset"),
        F("item_name", "품명"),
        F("item_no", "품번"),
        F("req_no", "구매요청번호"),
        F("pjt_name", "프로젝트명"),
        F("pjt_no", "프로젝트번호"),
        F("unit_seq", "호기", "help", help="pj_unit"),
    ]
    jumps = [Jump(id="to_po", label="프로젝트구매발주입력", target="FrmWPUPjtPo", **{"from": "list"})]
    actions = [
        Action(id="bulk_po", label="프로젝트구매발주일괄생성", need="rw", scope="rows", ask="고른 행으로 발주를 일괄 생성하시겠습니까?"),
        Action(id="delete_po", label="프로젝트구매발주삭제", need="rw", scope="rows", ask="고른 행에서 일괄 생성된 발주를 지우시겠습니까?"),
    ]
    sheets = [Sheet(id="list", label="구매품의 품목", key=["appro_seq", "serl"], columns=COLS, row_add=False, row_delete=False,
                    total_row=True)]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = (select(PuApproRow, PuAppro, DaItem).join(PuAppro, PuAppro.appro_seq == PuApproRow.appro_seq)
             .join(DaItem, DaItem.item_seq == PuApproRow.item_seq)
             .where(PuAppro.doc_kind == DOC_PJT, PuAppro.biz_unit_seq == cond["biz_unit_seq"],
                    PuAppro.appro_date >= cond["appro_date_from"], PuAppro.appro_date <= cond["appro_date_to"])
             .order_by(PuAppro.appro_date, PuAppro.appro_no, PuApproRow.serl))
        for f, col in (("dept_seq", PuAppro.dept_seq), ("emp_seq", PuAppro.emp_seq), ("cust_seq", PuApproRow.cust_seq),
                       ("in_out_kind", PuApproRow.in_out_kind), ("unit_seq", PuApproRow.unit_seq),
                       ("due_req_date", PuApproRow.due_req_date)):
            if cond.get(f):
                q = q.where(col == cond[f])
        if cond.get("appro_no"):
            q = q.where(PuAppro.appro_no.contains(cond["appro_no"]))
        if cond.get("asset_seq"):
            q = q.where(DaItem.asset_seq == cond["asset_seq"])
        for f in ("item_name", "item_no"):
            if cond.get(f):
                q = q.where(getattr(DaItem, f).contains(cond[f]))
        if cond.get("req_no"):
            sub = (select(PuReq.req_seq).where(PuReq.req_no.contains(cond["req_no"])))
            q = q.where(PuApproRow.from_kind == "PUREQ", PuApproRow.from_seq.in_(sub))
        if cond.get("pjt_name") or cond.get("pjt_no"):
            sub = select(PjProject.pjt_seq).where(PjProject.is_current == True)  # noqa: E712
            if cond.get("pjt_name"):
                sub = sub.where(PjProject.pjt_name.contains(cond["pjt_name"]))
            if cond.get("pjt_no"):
                sub = sub.where(PjProject.pjt_no.contains(cond["pjt_no"]))
            q = q.where(PuApproRow.pjt_seq.in_(sub))
        st = cond.get("progress") or "미완료"
        if st == "중단":
            q = q.where(PuApproRow.is_stopped == True)  # noqa: E712
        elif st in ("미완료", "완료"):
            q = q.where(PuApproRow.is_stopped == False, PuApproRow.progress == code("5006", st, session=s))  # noqa: E712
        if (vis := project_visible(s, ctx.user, PuApproRow.pjt_seq)) is not None:
            q = q.where(vis)
        rows = []
        for r, a, it in s.execute(q):
            d = {c.name: getattr(r, c.name, None) for c in COLS}
            d.update({"appro_no": a.appro_no, "appro_date": a.appro_date, "is_confirmed": a.is_confirmed, "item_no": it.item_no,
                      "spec": it.spec, "unpo_qty": po_bulk.open_po_qty(r)})
            rows.append(d)
        fill_item_rows(s, rows, unit_field="pu_unit")
        total = {k: sum((Decimal(d[k] or 0) for d in rows), Decimal(0)) for k in ("appro_qty", "po_qty", "unpo_qty", "amt", "vat_amt", "tot_amt")}
        return {"head": None, "sheets": {"list": {"rows": rows, "total": total}}}

    # ---------- 저장(중단 체크) ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        n = 0
        now = clock.now().replace(microsecond=0)
        for i, row in enumerate(sheets.get("list", [])):
            st = row.get("_state")
            if st in ("A", "D"):
                raise Forbidden("이 화면에서는 행을 더하거나 지울 수 없습니다. 중단 체크만 저장합니다.")
            if st != "U":
                continue
            r = s.get(PuApproRow, (row.get("appro_seq"), row.get("serl")))
            if r is None:
                errs.add("list", i, "is_stopped", "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
                continue
            check_updated_at(r, row.get("updated_at"))
            want = bool(row.get("is_stopped"))
            if want == bool(r.is_stopped):
                continue
            if r.pjt_seq and not pj.has_project_access(s, r.pjt_seq, ctx.user):
                raise Forbidden("권한이 없는 프로젝트의 행입니다.")
            if want and (r.po_qty or 0) >= r.appro_qty:
                errs.add("list", i, "is_stopped", "발주가 끝난 행은 중단할 수 없습니다.")
                continue
            r.is_stopped = want
            r.stopped_at, r.stopped_by = (now, ctx.user.user_seq) if want else (None, None)
            n += 1
        errs.raise_if_any()
        s.flush()
        return {"key": None, "message": f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."}

    # ---------- Jump·처리 ----------
    def jump_to_po(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        keys = _keys(rows)
        if not keys:
            raise NotFound("발주로 넘길 행을 고르십시오.")
        return {"init": po_bulk.init_po_from_appro(ctx.session, ctx.user, keys)}

    def action_bulk_po(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        made = po_bulk.create_bulk_po(ctx.session, ctx.user, _keys(rows))
        return {"message": f"발주 {len(made)}건을 만들었습니다: " + ", ".join(p.po_no for p in made),
                "result": {"po_nos": [p.po_no for p in made]}}

    def action_delete_po(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        gone = po_bulk.delete_bulk_po(ctx.session, _keys(rows), ctx.user)
        return {"message": f"발주 {len(gone)}건을 지웠습니다: " + ", ".join(gone), "result": {"po_nos": gone}}
