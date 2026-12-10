"""프로젝트자재출고요청 (ERP 02 5.7절 S37, 4.4·6.9절) — 머리 + 요청 명세 시트.

- 요청일로 요청번호를 만든다(`PJ_OUT_REQ`, `YYYYMMDD` + 4자리). 요청 없이 S39로 바로 출고해도 된다.
- 행은 프로젝트·자재·요청수량이 필수. 프로젝트·호기는 `validate_project_ref`(확정 프로젝트만 새 행, 권한, 호기 소속)로 본다. 호기(호기번호)·WBS는 고른다.
- 출고수량(`done_qty`)·진행상태는 S39가 출고를 저장·삭제할 때 같은 트랜잭션에서 다시 센다(회). 미진행 → 진행중 → 완료(4.4절). 출고가 있는 행은
  프로젝트·자재·호기·창고를 바꿀 수 없고 요청수량을 출고수량 밑으로 줄이거나 지울 수 없다. 중단은 체크로 한다.
- 04 작업지시조회 [자재출고요청]이 보내는 `init`(프로젝트·호기·WBS·작업지시번호)으로 열린다. 받은 행에 자재가 없으면 [작업지시자재가져오기]
  (처리 버튼, 작업지시번호를 묻는다)로 그 작업지시 품목의 재료자원 하위 행(사내제작 모듈의 자재)을 잔량과 함께 행으로 채운다(`matout_services.wo_item_rows`).
- 입고 행(구매입고·생산입고)에서 넘어온 행은 원천 `PUIN`·`PDIN`, 재료자원에서 만든 행은 `PJBOM`을 남긴다.
- 만들지 않은 것: 반품요청(S41, 2차).
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.numbering import next_no
from plant_common.screen import (
    Action, ChangeLog, F, Head, Jump, Screen, ScreenContext, Sheet, apply, check_updated_at, save_rows, screen,
)

from erp.lookups import fill_help

from ...da.models import DaItem
from .. import matout_services as ms
from .. import services as pj
from ..models import PjBom, PjMatOutReq, PjMatOutReqRow

HEAD = [
    F("req_seq", "출고요청", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("req_no", "요청번호", key_edit=True),  # 자동 채번. 자동생성이 꺼진 설정에서만 새 문서에 넣는다
    F("req_date", "요청일", "date", required=True, default="today"),
    F("req_emp_seq", "요청자", "help", help="emp", required=True, default="my_emp", help_ctx=["req_dept_seq"]),
    F("req_dept_seq", "요청부서", "help", help="dept", default="my_dept"),
    F("note", "비고", "textarea", width=6),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
ITEM_COLS = [
    F("req_seq", "출고요청", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("pjt_seq", "프로젝트", "help", help="pjt", required=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기번호", "help", help="pj_unit", help_ctx=["pjt_seq"], width=130),
    F("wbs_seq", "WBS명", "help", help="pj_wbs", help_ctx=["pjt_seq"], help_map={"wbs_key": "wbs_key"}, width=140),
    F("wbs_key", "WBS", hidden=True),
    F("wo_seq", "작업지시번호", "int", hidden=True),
    F("wo_no", "작업지시번호", readonly=True, width=120),
    F("item_seq", "자재명", "help", help="item", required=True, width=180),
    F("item_no", "자재번호", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=120),
    F("qty_unit_seq", "단위", "help", help="unit", width=70),
    F("wh_seq", "창고", "help", help="wh", width=110),
    F("req_qty", "요청수량", "qty", required=True, width=90),
    F("onhand", "현재고", "qty", readonly=True, width=90),
    F("done_qty", "출고수량", "qty", readonly=True, width=90),
    F("progress_cd", "진행상태", "code", major="1019", readonly=True, width=70),
    F("is_stopped", "중단", "check", width=50),
    F("from_kind", "원천", hidden=True, key_edit=True),
    F("from_seq", "원천 키", "int", hidden=True, key_edit=True),
    F("from_serl", "원천 행", "int", hidden=True, key_edit=True),
    F("note", "비고", width=160),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWPJMatOutReq")
class MatOutReqScreen(Screen):
    name = "프로젝트자재출고요청"
    kind = "입력"
    cond = [F("req_no", "요청번호")]
    head = Head(key=["req_seq"], fields=HEAD)
    sheets = [Sheet(id="items", label="출고요청 자재", key=["req_seq", "serl"], columns=ITEM_COLS)]
    jumps = [
        Jump(id="to_out", label="프로젝트자재출고", target="FrmWPJMatOut", **{"from": "items"}),
        Jump(id="to_stock", label="현재고", target="FrmWLGStock", **{"from": "items"}),
    ]
    actions = [Action(id="wo_items", label="작업지시자재가져오기", need="rw", scope="none",
                      params=[F("wo_seq", "작업지시번호", "int", required=True)])]
    change_log = ChangeLog(tables=["pj_mat_out_req", "pj_mat_out_req_row"], key="req_seq")

    def change_log_check(self, s, user, table: str, key: str) -> None:
        """변경내역도 문서의 행 프로젝트 전부에 권한이 있어야 본다(8.3절)."""
        from plant_common.errors import Forbidden

        try:
            seq = int(str(key).split(",")[0])
        except ValueError:
            raise Forbidden("이 키의 변경내역은 볼 수 없습니다.") from None
        pj.assert_projects_access(s, user, s.scalars(select(PjMatOutReqRow.pjt_seq).where(PjMatOutReqRow.req_seq == seq)))

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        r = None
        if key and key.get("req_seq"):
            r = s.get(PjMatOutReq, int(key["req_seq"]))
        else:
            q = select(PjMatOutReq).where(PjMatOutReq.req_kind == ms.REQ_KIND_OUT).order_by(PjMatOutReq.req_date.desc(), PjMatOutReq.req_seq.desc())
            if cond.get("req_no"):
                q = q.where(PjMatOutReq.req_no == cond["req_no"].strip())
            r = s.scalars(q.limit(1)).first()
        if r is None:
            return {"head": None, "sheets": {"items": {"rows": []}}}
        head = {f.name: getattr(r, f.name, None) for f in HEAD}
        for f, k in (("biz_unit_seq", "biz_unit"), ("req_emp_seq", "emp"), ("req_dept_seq", "dept")):
            fill_help(s, [head], f, k)
        q = select(PjMatOutReqRow).where(PjMatOutReqRow.req_seq == r.req_seq).order_by(PjMatOutReqRow.serl)
        if (vis := ms.project_visible(s, ctx.user, PjMatOutReqRow.pjt_seq)) is not None:
            q = q.where(vis)
        rows = [{c.name: getattr(x, c.name, None) for c in ITEM_COLS} for x in s.scalars(q)]
        ms.decorate_rows(s, rows, biz_unit_seq=r.biz_unit_seq, onhand=True)
        return {"head": head, "sheets": {"items": {"rows": rows}}}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        rows = [dict(r) for r in sheets.get("items", [])]
        is_new = not head.get("req_seq")
        r = PjMatOutReq() if is_new else s.get(PjMatOutReq, int(head["req_seq"]))
        if r is None:
            raise NotFound("출고요청이 없습니다. 다시 조회하십시오.")
        if not is_new and r.req_kind != ms.REQ_KIND_OUT:
            raise Conflict("반품요청은 프로젝트자재반품요청(2차)에서 고칩니다.")
        if not is_new:
            self._assert_doc_access(ctx, r)
        check_updated_at(r, head.get("updated_at"))
        apply(r, head, HEAD, is_new=is_new)
        r.req_kind = ms.REQ_KIND_OUT
        errs = Errors()
        if is_new:
            no = next_no("PJ_OUT_REQ", r.req_date, session=s)
            if no is None:  # 자동생성이 꺼진 설정: 사람이 넣은 번호의 중복만 본다
                no = (head.get("req_no") or "").strip()
                if not no:
                    errs.add("head", None, "req_no", "요청번호를 넣으십시오(자동 채번이 꺼져 있습니다).")
                elif s.scalars(select(PjMatOutReq).where(PjMatOutReq.req_no == no)).first():
                    errs.add("head", None, "req_no", f"요청번호 {no}가 이미 있습니다.")
            errs.raise_if_any()
            r.req_no = no
            s.add(r)
        s.flush()

        def validate(row: dict, i: int, errs: Errors) -> None:
            self._validate_row(ctx, r, row, i, errs)

        def before_delete(obj: PjMatOutReqRow, i: int) -> None:
            if Decimal(obj.done_qty or 0) > 0:
                raise Conflict(f"출고가 있는 행은 지울 수 없습니다({obj.serl}행, 출고수량 {obj.done_qty}).")

        def after_apply(obj: PjMatOutReqRow, row: dict, i: int) -> None:
            if row["_state"] == "A":
                obj.done_qty = Decimal(0)
                obj.from_kind = row.get("from_kind") or None
                obj.from_seq = row.get("from_seq") or None
                obj.from_serl = row.get("from_serl") or None
                obj.is_stopped = bool(row.get("is_stopped"))
            if not obj.qty_unit_seq and obj.item_seq:
                it = s.get(DaItem, obj.item_seq)
                obj.qty_unit_seq = it.base_unit_seq if it else None
            obj.wbs_key = row.get("wbs_key") or None
            obj.progress_cd = ms.progress_code(s, obj.done_qty, obj.req_qty)

        save_rows(s, PjMatOutReqRow, rows, parent={"req_seq": r.req_seq}, fields=ITEM_COLS, block="items", validate=validate,
                  before_delete=before_delete, after_apply=after_apply)
        return {"key": {"req_seq": r.req_seq}, "message": f"저장했습니다. 요청번호 {r.req_no}"}

    @staticmethod
    def _assert_doc_access(ctx: ScreenContext, r: PjMatOutReq) -> None:
        """문서에 이미 있는 행의 프로젝트 전부에 권한이 있어야 고치거나 지운다(8.3절)."""
        s = ctx.session
        pj.assert_projects_access(s, ctx.user, s.scalars(select(PjMatOutReqRow.pjt_seq).where(PjMatOutReqRow.req_seq == r.req_seq)))

    def _validate_row(self, ctx: ScreenContext, r: PjMatOutReq, row: dict, i: int, errs: Errors) -> None:
        s = ctx.session
        state = row["_state"]
        old = None if state == "A" else s.get(PjMatOutReqRow, (r.req_seq, row.get("serl")))
        qty = row.get("req_qty")
        if qty is not None and Decimal(qty) <= 0:
            errs.add("items", i, "req_qty", "요청수량은 0보다 커야 합니다.")
        if old is not None and Decimal(old.done_qty or 0) > 0:
            if (row.get("item_seq"), row.get("pjt_seq"), row.get("unit_seq"), row.get("wh_seq")) != (old.item_seq, old.pjt_seq, old.unit_seq, old.wh_seq):
                errs.add("items", i, "item_seq", "출고가 있는 행은 프로젝트·호기·자재·창고를 바꿀 수 없습니다.")
            if qty is not None and Decimal(qty) < Decimal(old.done_qty):
                errs.add("items", i, "req_qty", f"요청수량은 출고수량({old.done_qty}) 밑으로 줄일 수 없습니다.")
        if row.get("item_seq") and (old is None or old.item_seq != row["item_seq"]) and (why := pj.stopped_item_message(s, int(row["item_seq"]))):
            errs.add("items", i, "item_seq", why)
        pjt = row.get("pjt_seq")
        if pjt:
            pj.assert_projects_access(s, ctx.user, [int(pjt)])  # 권한은 늘 본다
            changed = old is None or (old.pjt_seq, old.unit_seq) != (pjt, row.get("unit_seq"))
            if changed:  # 새 행·바꾼 행은 확정 프로젝트만. 그대로인 행은 진행 중인 문서라 완료·중단 프로젝트도 진행한다(4.2절)
                pj.validate_project_ref(s, int(pjt), unit_seq=row.get("unit_seq"), user=ctx.user, new_input=True)
        ms.resolve_wbs(s, row, i, errs, "items")
        ms.check_wo(s, row, i, errs, "items")
        if state == "A" and row.get("from_kind"):
            self._validate_origin(s, row, i, errs)

    @staticmethod
    def _validate_origin(s, row: dict, i: int, errs: Errors) -> None:
        kind, seq, serl = row.get("from_kind"), row.get("from_seq"), row.get("from_serl")
        if kind not in (ms.FROM_PUIN, ms.FROM_PDIN, ms.FROM_BOM):
            errs.add("items", i, "from_kind", "원천은 입고 행(PUIN·PDIN)이나 재료자원(PJBOM)이어야 합니다.")
            return
        if kind == ms.FROM_BOM:
            b = s.get(PjBom, (seq, serl)) if seq and serl else None
            if b is None:
                errs.add("items", i, "from_serl", "원천 재료자원 행이 없습니다.")
            elif b.item_seq != row.get("item_seq") or row.get("pjt_seq") not in (None, seq):
                errs.add("items", i, "item_seq", "재료자원 행의 프로젝트·자재와 다릅니다.")
            return
        in_row, _biz, _unit = ms._in_row(s, kind, int(seq or 0), int(serl or 0))
        if in_row is None:
            errs.add("items", i, "from_serl", "원천 입고 행이 없습니다.")
        elif in_row.item_seq != row.get("item_seq") or row.get("pjt_seq") not in (None, in_row.pjt_seq):
            errs.add("items", i, "item_seq", "입고 행의 프로젝트·자재와 다릅니다.")

    # ------------------------------------------------------------ 삭제
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        r = s.get(PjMatOutReq, int(key["req_seq"]))
        if r is None:
            raise NotFound("출고요청이 없습니다.")
        self._assert_doc_access(ctx, r)
        rows = list(s.scalars(select(PjMatOutReqRow).where(PjMatOutReqRow.req_seq == r.req_seq)))
        if any(Decimal(x.done_qty or 0) > 0 for x in rows):
            raise Conflict("출고가 있는 출고요청은 지울 수 없습니다. 중단하십시오.")
        for x in rows:
            s.delete(x)
        s.flush()
        s.delete(r)
        s.flush()
        return {"message": f"출고요청 {r.req_no}을(를) 지웠습니다."}

    # ------------------------------------------------------------ 처리 버튼과 Jump
    def action_wo_items(self, ctx: ScreenContext, key, rows, params) -> dict:
        new_rows = ms.wo_item_rows(ctx.session, ctx.user, int(params["wo_seq"]))
        return {"message": f"{len(new_rows)}개 행을 가져왔습니다. 저장하면 반영됩니다.", "rows": {"items": new_rows}}

    def jump_to_out(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        keys = [(int(x["req_seq"]), int(x["serl"])) for x in rows if x.get("req_seq") and x.get("serl")]
        if not keys:
            raise Conflict("출고로 넘길 행을 먼저 저장하고 고르십시오.")
        return {"init": ms.init_out_from_req(ctx.session, ctx.user, keys)}

    def jump_to_stock(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        cond = {k: r[k] for k in ("item_seq", "pjt_seq", "wh_seq") if r.get(k)}
        return {"cond": cond}


_ = (clock, code, Invalid)
