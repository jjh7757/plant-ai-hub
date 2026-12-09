"""프로젝트구매발주품목조회 (ERP 03 5.9절) — 발주 행 단위 조회, [중단 체크 저장], 납품으로 가는 Jump.

- 조회조건: 사업단위*, 발주일*(기간), 발주번호, 발주부서, 발주담당자, 구매거래처, 품목자산분류, 품명, 납품진행상태(기본 `미완료`), 입고진행상태,
  프로젝트명, 프로젝트번호, 호기, 지연만. 프로젝트 구매발주(`PJT`)만 나오고 권한 없는 프로젝트의 행은 뺀다(8.1절).
- 첫 행은 합계(발주수량·납품수량·미납수량·발주금액). 미납수량 = 발주수량 − 납품수량. 지연일수는 7.7절(`po_services.delay_days`).
  납품예정일이 지난 미완료 행은 `is_late`가 참이라 화면이 발주번호를 다른 색으로 보인다(5.9절).
- Jump [프로젝트구매납품입력]: 미납수량이 있는 `미완료` 행만, 같은 구매거래처 행끼리만 넘긴다(`po_services.init_delv_from_po`).
- 저장: 중단 체크만 저장한다. 중단한 행은 납품으로 넘길 수 없다. 이미 납품이 끝난(`완료`) 행은 중단할 수 없다. 품의 행의 발주수량에는 영향이 없다.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Errors, Forbidden, NotFound
from plant_common.screen import F, Jump, Option, Screen, ScreenContext, Sheet, check_updated_at, screen

from ...da.models import DaItem
from ...pj import services as pj
from ...pj.models import PjProject
from .. import po_services as pos
from ..models import PuPo, PuPoRow
from ..req_services import DOC_PJT, fill_item_rows, project_visible

PROGRESS = [Option(value="미완료", label="미완료"), Option(value="완료", label="완료"), Option(value="중단", label="중단"),
            Option(value="전체", label="전체")]
COLS = [
    F("po_seq", "구매발주", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("is_stopped", "중단", "check", width=50),
    F("po_date", "발주일", "date", readonly=True, width=100),
    F("po_no", "발주번호", readonly=True, width=170),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기품명", "help", help="pj_unit", readonly=True, width=130),
    F("cust_seq", "구매거래처", "help", help="cust", readonly=True, width=150),
    F("item_no", "발주품번", readonly=True, width=120),
    F("item_seq", "발주품명", "help", help="item", readonly=True, width=180),
    F("spec", "규격", readonly=True, width=140),
    F("po_qty", "발주수량", "qty", readonly=True, width=100),
    F("delv_qty", "납품수량", "qty", readonly=True, width=100),
    F("undelv_qty", "미납수량", "qty", readonly=True, width=100),
    F("price", "발주단가", "price", readonly=True, amount=True, width=110),
    F("amt", "발주금액", "price", readonly=True, amount=True, width=120),
    F("due_date", "납품예정일", "date", readonly=True, width=100),
    F("delay_days", "지연일수", "int", readonly=True, width=70),
    F("delv_progress", "납품진행상태", "code", major="5006", readonly=True, width=90),
    F("is_late", "지연", "check", readonly=True, hidden=True),
    F("in_progress", "입고진행상태", "code", major="5006", readonly=True, hidden=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def _keys(rows: list[dict]) -> list[tuple[int, int]]:
    return [(int(x["po_seq"]), int(x["serl"])) for x in rows if x.get("po_seq") and x.get("serl")]


@screen("FrmWPUPjtPoList")
class PjtPoListScreen(Screen):
    name = "프로젝트구매발주품목조회"
    kind = "조회"
    buttons = ["query", "save"]  # 5.9절 버튼: 조회, 저장(중단 체크 저장)
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
        F("po_date_from", "발주일(부터)", "date", required=True, default="this_month"),
        F("po_date_to", "발주일(까지)", "date", required=True, default="this_month"),
        F("po_no", "발주번호"),
        F("dept_seq", "발주부서", "help", help="dept"),
        F("emp_seq", "발주담당자", "help", help="emp"),
        F("cust_seq", "구매거래처", "help", help="cust"),
        F("asset_seq", "품목자산분류", "help", help="item_asset"),
        F("item_name", "품명"),
        F("delv_progress", "납품진행상태", "select", options=PROGRESS, default="미완료"),
        F("in_progress", "입고진행상태", "select", options=PROGRESS),
        F("pjt_name", "프로젝트명"),
        F("pjt_no", "프로젝트번호"),
        F("unit_seq", "호기", "help", help="pj_unit"),
        F("late_only", "지연만", "check"),
    ]
    jumps = [Jump(id="to_delv", label="프로젝트구매납품입력", target="FrmWPUPjtDelv", **{"from": "list"})]
    sheets = [Sheet(id="list", label="구매발주 품목", key=["po_seq", "serl"], columns=COLS, row_add=False, row_delete=False,
                    total_row=True)]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = (select(PuPoRow, PuPo, DaItem).join(PuPo, PuPo.po_seq == PuPoRow.po_seq).join(DaItem, DaItem.item_seq == PuPoRow.item_seq)
             .where(PuPo.doc_kind == DOC_PJT, PuPo.biz_unit_seq == cond["biz_unit_seq"], PuPo.po_date >= cond["po_date_from"],
                    PuPo.po_date <= cond["po_date_to"])
             .order_by(PuPo.po_date, PuPo.po_no, PuPoRow.serl))
        for f, col in (("dept_seq", PuPo.dept_seq), ("emp_seq", PuPo.emp_seq), ("cust_seq", PuPo.cust_seq), ("unit_seq", PuPoRow.unit_seq)):
            if cond.get(f):
                q = q.where(col == cond[f])
        if cond.get("po_no"):
            q = q.where(PuPo.po_no.contains(cond["po_no"]))
        if cond.get("asset_seq"):
            q = q.where(DaItem.asset_seq == cond["asset_seq"])
        if cond.get("item_name"):
            q = q.where(DaItem.item_name.contains(cond["item_name"]))
        if cond.get("pjt_name") or cond.get("pjt_no"):
            sub = select(PjProject.pjt_seq).where(PjProject.is_current == True)  # noqa: E712
            if cond.get("pjt_name"):
                sub = sub.where(PjProject.pjt_name.contains(cond["pjt_name"]))
            if cond.get("pjt_no"):
                sub = sub.where(PjProject.pjt_no.contains(cond["pjt_no"]))
            q = q.where(PuPoRow.pjt_seq.in_(sub))
        dst = cond.get("delv_progress") or "미완료"
        if dst == "중단":
            q = q.where(PuPoRow.is_stopped == True)  # noqa: E712
        elif dst in ("미완료", "완료"):
            q = q.where(PuPoRow.is_stopped == False, PuPoRow.delv_progress == code("5006", dst, session=s))  # noqa: E712
        ist = cond.get("in_progress")
        if ist == "중단":
            q = q.where(PuPoRow.is_stopped == True)  # noqa: E712
        elif ist in ("미완료", "완료"):
            q = q.where(PuPoRow.is_stopped == False, PuPoRow.in_progress == code("5006", ist, session=s))  # noqa: E712
        if (vis := project_visible(s, ctx.user, PuPoRow.pjt_seq)) is not None:
            q = q.where(vis)
        today = clock.today()
        rows = []
        for r, po, it in s.execute(q):
            d = {c.name: getattr(r, c.name, None) for c in COLS}
            delay = pos.delay_days(r, today, pos.last_delv_date(s, r.po_seq, r.serl))
            if cond.get("late_only") and delay <= 0:
                continue
            open_ = pos.open_delv_qty(r)
            d.update({"po_no": po.po_no, "po_date": po.po_date, "cust_seq": po.cust_seq, "item_no": it.item_no, "spec": it.spec,
                      "undelv_qty": open_, "delay_days": delay,
                      "is_late": bool(not r.is_stopped and open_ > 0 and r.due_date is not None and r.due_date < today)})
            rows.append(d)
        fill_item_rows(s, rows)
        total = {k: sum((Decimal(d[k] or 0) for d in rows), Decimal(0)) for k in ("po_qty", "delv_qty", "undelv_qty", "amt")}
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
            r = s.get(PuPoRow, (row.get("po_seq"), row.get("serl")))
            if r is None:
                errs.add("list", i, "is_stopped", "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
                continue
            check_updated_at(r, row.get("updated_at"))
            want = bool(row.get("is_stopped"))
            if want == bool(r.is_stopped):
                continue
            if r.pjt_seq and not pj.has_project_access(s, r.pjt_seq, ctx.user):
                raise Forbidden("권한이 없는 프로젝트의 행입니다.")
            if want and (r.delv_progress == code("5006", "완료", session=s) or Decimal(r.delv_qty or 0) >= Decimal(r.po_qty or 0)):
                errs.add("list", i, "is_stopped", "납품이 끝난 행은 중단할 수 없습니다.")
                continue
            r.is_stopped = want
            r.stopped_at, r.stopped_by = (now, ctx.user.user_seq) if want else (None, None)
            n += 1
        errs.raise_if_any()
        s.flush()
        return {"key": None, "message": f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."}

    # ---------- Jump ----------
    def jump_to_delv(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        keys = _keys(rows)
        if not keys:
            raise NotFound("납품으로 넘길 행을 고르십시오.")
        return {"init": pos.init_delv_from_po(ctx.session, ctx.user, keys)}
