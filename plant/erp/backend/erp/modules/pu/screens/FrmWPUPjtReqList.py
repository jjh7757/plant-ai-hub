"""프로젝트구매요청품목조회 (ERP 03 5.4절) — 요청 행 단위 조회와 [중단 체크 저장], 품의로 가는 Jump.

- 조회조건: 사업단위*, 요청일*(기간), 구매요청번호, 요청부서, 요청담당자, 구매요청구분, 내외자구분, 진행상태(기본 `미완료` = 작성),
  품목자산분류, 품명, 품번, 규격, 요청납기일, 창고, 프로젝트명, 프로젝트번호, 호기. 프로젝트 구매요청(`PJT`)만 나오고 권한 없는 프로젝트의 행은 뺀다(8.1절).
  `구매담당자`는 5.4절 조회조건에 있으나 요청 문서에 담당 구매원 칸이 없어 만들지 않았다.
- 첫 행은 합계(요청수량·품의진행수량·미품의수량).
- 저장: 중단 체크만 저장한다. 중단하면 진행상태가 `중단`이 되고 품의로 넘길 수 없다. 이미 품의된 수량은 그대로 진행한다. 저장 때 02의
  진행수량 갱신을 불러 중단된 미품의 잔량이 재료자원 잔량으로 돌아가게 한다(7.1절). 품의가 끝난 행은 중단할 수 없다. 중단 취소는 된다.
- Jump [프로젝트구매품의입력]: 확정된 요청의 작성 행(중단 아님, 미품의수량 > 0)만 새 품의로 넘긴다.
- 재료자원변경 열: 원천 재료자원 행(02)의 확인필요와 변경내역을 그대로 보여 준다(7.10절). 시스템은 요청을 고치거나 중단하지 않는다.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Errors, Forbidden, NotFound
from plant_common.screen import F, Jump, Option, Screen, ScreenContext, Sheet, check_updated_at, screen

from ....lookups import fill_help
from ...da.models import DaItem, DaItemAsset
from ...pj import services as pj
from ...pj.models import PjBom, PjProject
from .. import appro_services
from ..models import PuReq, PuReqRow
from ..req_services import DOC_PJT, bom_key, fill_item_rows, project_visible, refresh_bom_keys

PROGRESS = [Option(value="작성", label="미완료(작성)"), Option(value="완료", label="완료"), Option(value="중단", label="중단"),
            Option(value="전체", label="전체")]
COLS = [
    F("req_seq", "구매요청", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("is_stopped", "중단", "check", width=50),
    F("req_no", "구매요청번호", readonly=True, width=170),
    F("req_kind", "구매요청구분", "code", major="5001", readonly=True, width=110),
    F("req_date", "요청일", "date", readonly=True, width=100),
    F("req_dept_seq", "요청부서", "help", help="dept", readonly=True, width=110),
    F("req_emp_seq", "요청담당자", "help", help="emp", readonly=True, width=90),
    F("pjt_seq", "프로젝트명", "help", help="pjt", readonly=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기품명", "help", help="pj_unit", readonly=True, width=130),
    F("item_seq", "품명", "help", help="item", readonly=True, width=180),
    F("item_no", "품번", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=140),
    F("asset_name", "품목자산분류", readonly=True, width=110),
    F("unit_code", "단위", "help", help="unit", readonly=True, width=70,
      help_map={"unit_seq": "unit_code", "unit_cd": "unit_code_cd", "unit_nm": "unit_code_nm"}),
    F("req_qty", "구매요청수량", "qty", readonly=True, width=100),
    F("appro_qty", "품의진행수량", "qty", readonly=True, width=100),
    F("unappro_qty", "미품의수량", "qty", readonly=True, width=100),
    F("in_out_kind", "내외자구분", "code", major="5003", readonly=True, width=90),
    F("due_req_date", "요청납기일", "date", readonly=True, width=100),
    F("progress", "진행상태", "code", major="5005", readonly=True, width=80),
    F("wh_seq", "창고", "help", help="pu_wh", readonly=True, width=110),
    F("bom_change", "재료자원변경", readonly=True, width=260),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWPUPjtReqList")
class PjtReqListScreen(Screen):
    name = "프로젝트구매요청품목조회"
    kind = "조회"
    buttons = ["query", "save"]  # 5.4절 버튼: 조회, 저장(중단 체크 저장)
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
        F("req_date_from", "요청일(부터)", "date", required=True, default="this_month"),
        F("req_date_to", "요청일(까지)", "date", required=True, default="this_month"),
        F("req_no", "구매요청번호"),
        F("dept_seq", "요청부서", "help", help="dept"),
        F("emp_seq", "요청담당자", "help", help="emp"),
        F("req_kind", "구매요청구분", "code", major="5001"),
        F("in_out_kind", "내외자구분", "code", major="5003"),
        F("progress", "진행상태", "select", options=PROGRESS, default="작성"),
        F("asset_seq", "품목자산분류", "help", help="item_asset"),
        F("item_name", "품명"),
        F("item_no", "품번"),
        F("spec", "규격"),
        F("due_req_date", "요청납기일", "date"),
        F("wh_seq", "창고", "help", help="pu_wh"),
        F("pjt_name", "프로젝트명"),
        F("pjt_no", "프로젝트번호"),
        F("unit_seq", "호기", "help", help="pj_unit"),
    ]
    jumps = [Jump(id="to_appro", label="프로젝트구매품의입력", target="FrmWPUPjtAppro", **{"from": "list"})]
    sheets = [Sheet(id="list", label="구매요청 품목", key=["req_seq", "serl"], columns=COLS, row_add=False, row_delete=False,
                    total_row=True)]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = (select(PuReqRow, PuReq, DaItem).join(PuReq, PuReq.req_seq == PuReqRow.req_seq)
             .join(DaItem, DaItem.item_seq == PuReqRow.item_seq)
             .where(PuReq.doc_kind == DOC_PJT, PuReq.biz_unit_seq == cond["biz_unit_seq"],
                    PuReq.req_date >= cond["req_date_from"], PuReq.req_date <= cond["req_date_to"])
             .order_by(PuReq.req_date, PuReq.req_no, PuReqRow.serl))
        for f, col in (("dept_seq", PuReq.dept_seq), ("emp_seq", PuReq.emp_seq), ("req_kind", PuReq.req_kind),
                       ("in_out_kind", PuReqRow.in_out_kind), ("wh_seq", PuReqRow.wh_seq), ("unit_seq", PuReqRow.unit_seq),
                       ("due_req_date", PuReqRow.due_req_date)):
            if cond.get(f):
                q = q.where(col == cond[f])
        if cond.get("req_no"):
            q = q.where(PuReq.req_no.contains(cond["req_no"]))
        if cond.get("asset_seq"):
            q = q.where(DaItem.asset_seq == cond["asset_seq"])
        for f in ("item_name", "item_no", "spec"):
            if cond.get(f):
                q = q.where(getattr(DaItem, f).contains(cond[f]))
        if cond.get("pjt_name") or cond.get("pjt_no"):
            sub = select(PjProject.pjt_seq).where(PjProject.is_current == True)  # noqa: E712
            if cond.get("pjt_name"):
                sub = sub.where(PjProject.pjt_name.contains(cond["pjt_name"]))
            if cond.get("pjt_no"):
                sub = sub.where(PjProject.pjt_no.contains(cond["pjt_no"]))
            q = q.where(PuReqRow.pjt_seq.in_(sub))
        st = cond.get("progress") or "작성"
        if st == "중단":
            q = q.where(PuReqRow.is_stopped == True)  # noqa: E712
        elif st in ("작성", "완료"):
            q = q.where(PuReqRow.is_stopped == False, PuReqRow.progress == code("5005", st, session=s))  # noqa: E712
        if (vis := project_visible(s, ctx.user, PuReqRow.pjt_seq)) is not None:
            q = q.where(vis)
        stopped = code("5005", "중단", session=s)
        rows, boms = [], {}
        for r, h, it in s.execute(q):
            d = {c.name: getattr(r, c.name, None) for c in COLS}
            d.update({"req_no": h.req_no, "req_kind": h.req_kind, "req_date": h.req_date, "req_dept_seq": h.dept_seq,
                      "req_emp_seq": h.emp_seq, "item_no": it.item_no, "spec": it.spec,
                      "unappro_qty": max(Decimal(r.req_qty) - Decimal(r.appro_qty or 0), Decimal(0))})
            if r.is_stopped:
                d["progress"] = stopped
            k = bom_key(r)
            if k:
                bom = boms.get(k) or boms.setdefault(k, s.get(PjBom, k))
                d["bom_change"] = (("[확인필요] " if bom and bom.check_yn else "") + ((bom.change_note or "") if bom else "")).strip() or None
            rows.append(d)
        fill_help(s, rows, "req_dept_seq", "dept")
        fill_help(s, rows, "req_emp_seq", "emp")
        fill_item_rows(s, rows)
        assets = {a.asset_seq: a.asset_name for a in s.scalars(select(DaItemAsset))}
        items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_({d["item_seq"] for d in rows} or [-1])))}
        for d in rows:
            it = items.get(d["item_seq"])
            d["asset_name"] = assets.get(it.asset_seq) if it else None
        total = {"req_qty": sum((Decimal(d["req_qty"]) for d in rows), Decimal(0)),
                 "appro_qty": sum((Decimal(d["appro_qty"] or 0) for d in rows), Decimal(0)),
                 "unappro_qty": sum((d["unappro_qty"] for d in rows), Decimal(0))}
        return {"head": None, "sheets": {"list": {"rows": rows, "total": total}}}

    # ---------- 저장(중단 체크) ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        keys: set[tuple[int, int]] = set()
        n = 0
        now = clock.now().replace(microsecond=0)
        for i, row in enumerate(sheets.get("list", [])):
            st = row.get("_state")
            if st in ("A", "D"):
                raise Forbidden("이 화면에서는 행을 더하거나 지울 수 없습니다. 중단 체크만 저장합니다.")
            if st != "U":
                continue
            r = s.get(PuReqRow, (row.get("req_seq"), row.get("serl")))
            if r is None:
                errs.add("list", i, "is_stopped", "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
                continue
            check_updated_at(r, row.get("updated_at"))
            want = bool(row.get("is_stopped"))
            if want == bool(r.is_stopped):
                continue
            if r.pjt_seq and not pj.has_project_access(s, r.pjt_seq, ctx.user):
                raise Forbidden("권한이 없는 프로젝트의 행입니다.")
            if want and (r.appro_qty or 0) >= r.req_qty:
                errs.add("list", i, "is_stopped", "품의가 끝난 행은 중단할 수 없습니다.")
                continue
            r.is_stopped = want
            r.stopped_at, r.stopped_by = (now, ctx.user.user_seq) if want else (None, None)
            n += 1
            if k := bom_key(r):
                keys.add(k)
        errs.raise_if_any()
        refresh_bom_keys(s, keys)  # 중단된 미품의 잔량이 재료자원 잔량으로 돌아간다(7.1절)
        return {"key": None, "message": f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."}

    # ---------- Jump ----------
    def jump_to_appro(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        keys = [(int(x["req_seq"]), int(x["serl"])) for x in rows if x.get("req_seq") and x.get("serl")]
        if not keys:
            raise NotFound("품의로 넘길 행을 고르십시오.")
        return {"init": appro_services.init_from_requests(ctx.session, ctx.user, keys)}

