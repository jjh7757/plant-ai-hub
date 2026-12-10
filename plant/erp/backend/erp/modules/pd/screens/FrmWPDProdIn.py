"""생산입고입력 (ERP 04 5.4.10절, 6.4절 `pd_prod_in`·`pd_prod_in_row`, 7.5·7.7·7.8절) — 머리 + 입고 명세 시트.

- 생산입고대기조회의 [생산입고입력] Jump가 `init`(머리 `biz_unit_seq`·`in_date`·`in_dept_seq`·`in_emp_seq`, 시트 `items`: `wo_seq`·`result_seq`·`item_seq`·`in_qty`·`wh_seq`·
  `result_dept_seq`·`lot_no`·`insp_status`·`valid_date`·프로젝트 칸)으로 새 문서를 채워 연다. 새 줄은 실적번호(코드도움 `pd_result_in`)를 골라 더한다.
  작업지시·품명·검사구분·LotNo·프로젝트·호기·WBS는 실적에서 읽는 값이라 서버가 정한다(읽기 전용).
- 저장은 `prodin_services`의 `add_row`·`update_row`·`remove_row`로 한다(작업실적의 자동입고 `pd.services.create_prod_in`과 같은 코드): 검사(입고 대상 실적, 프로젝트, 7.7절 차단 조건, 입고수량
  한도) → 명세 → Lot 등록(`lg.services.register_lot`, 원천 `PDIN`)과 원장 `생산입고`(`record_ledger`, 프로젝트 행은 프로젝트·호기 축의 수량만) → 실적의 기입고수량·입고상태와
  작업지시 완료 판정(7.8절)·IF-PMS-06. 행·문서를 지우면 `cancel_ledger`다.
- 마감: 입고일의 달이 05 업무마감 `생산실적마감`이면 입력·수정·삭제를 막고, 수불마감(`lg_close`)과 프로젝트마감은 `record_ledger`·`cancel_ledger`와 `validate_project_ref`가 막는다.
- 자동입고(`is_auto`)로 만들어진 입고도 이 화면에서 보이고, 마감 전이고 그 재고가 아직 출고되지 않았으면(원장 취소가 마이너스 재고로 막히지 않으면) 지울 수 있다.
- 고칠 수 있는 칸은 입고수량·창고·실적부서·유효일자·비고다. 입고한 실적·품목은 바꾸지 못한다(지우고 다시 입력). 입고 줄을 모두 지우려면 [삭제]를 쓴다.
- 생산입고전표(출력) 버튼은 만들지 않는다(출력은 화면 틀이 못 그린다).
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common.errors import Conflict, Errors, Forbidden, Invalid, NotFound
from plant_common.screen import F, Head, Screen, ScreenContext, Sheet, apply, check_updated_at, screen

from ....lookups import fill_help
from ...pj import services as pj
from .. import prodin_services as ps
from .. import req_services
from .. import result_services as rs
from ..models import PdProdIn, PdProdInRow, PdWorkorder, PdWorkResult

HEAD = [
    F("prod_in_seq", "생산입고", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, key_edit=True, default="my_biz_unit"),
    F("in_date", "입고일", "date", required=True, default="today"),
    F("prod_in_no", "생산입고번호", key_edit=True),  # 자동 채번. 자동생성이 꺼진 설정에서만 새 문서에 넣는다
    F("in_dept_seq", "입고부서", "help", help="dept", required=True, default="my_dept"),
    F("in_emp_seq", "입고담당자", "help", help="emp", required=True, default="my_emp", help_ctx=["in_dept_seq"]),
    F("remark", "특이사항", "textarea", width=6),
    F("is_auto", "자동입고여부", "check", hidden=True, readonly=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]

RESULT_MAP = {
    "pd_result_in_seq": "result_seq", "pd_result_in_cd": "result_cd", "pd_result_in_nm": "result_nm", "wo_seq": "wo_seq", "wo_cd": "wo_cd",
    "item_seq": "item_seq", "item_no": "item_no", "item_nm": "item_nm", "spec": "spec", "in_qty": "in_qty", "wh_seq": "wh_seq",
    "result_dept_seq": "result_dept_seq", "lot_no": "lot_no", "valid_date": "valid_date", "insp_status": "insp_status", "pjt_seq": "pjt_seq",
    "pjt_cd": "pjt_cd", "unit_seq": "unit_seq", "unit_nm": "unit_nm", "wbs_key": "wbs_key", "wbs_name": "wbs_name",
}

ITEM_COLS = [
    F("prod_in_seq", "생산입고", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("wo_seq", "작업지시번호", "help", help="pd_wo", readonly=True, width=130),
    F("result_seq", "실적번호", "help", help="pd_result_in", required=True, key_edit=True, width=140, help_map=RESULT_MAP, help_ctx=["biz_unit_seq"]),
    F("item_seq", "품명", "help", help="item", readonly=True, width=170),
    F("item_no", "품번", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=120),
    F("base_unit_nm", "단위", readonly=True, width=60),
    F("in_qty", "입고수량", "qty", required=True, width=90),
    F("wh_seq", "창고", "help", help="wh", required=True, width=120),
    F("result_dept_seq", "실적부서", "help", help="dept", required=True, width=110),
    F("lot_no", "LotNo", readonly=True, width=120),
    F("insp_status", "검사구분", "code", major="6030", readonly=True, width=80),
    F("valid_date", "유효일자", "date", width=100),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True, width=150),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_nm", "호기품명", readonly=True, width=120),
    F("pj_unit_no", "호기품번", readonly=True, width=110),
    F("wbs_name", "WBS", readonly=True, width=120),
    F("remark", "비고", width=160),
    F("unit_seq", "호기", "int", hidden=True),
    F("wbs_key", "WBS키", hidden=True),
    F("lot_seq", "Lot", "int", hidden=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
EDIT = ("in_qty", "wh_seq", "result_dept_seq", "valid_date", "remark")


@screen("FrmWPDProdIn")
class ProdInScreen(Screen):
    name = "생산입고입력"
    kind = "입력"
    cond = [F("prod_in_no", "생산입고번호")]
    head = Head(key=["prod_in_seq"], fields=HEAD)
    sheets = [Sheet(id="items", label="생산입고 명세", key=["prod_in_seq", "serl"], columns=ITEM_COLS)]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("prod_in_seq"):
            doc = s.get(PdProdIn, int(key["prod_in_seq"]))
            if doc is not None:  # 권한 없는 프로젝트의 행이 든 문서는 머리째 숨긴다(7.1·8.3절)
                req_services.assert_doc_access(s, ctx.user, PdProdInRow, "prod_in_seq", doc.prod_in_seq)
        else:
            q = select(PdProdIn).order_by(PdProdIn.in_date.desc(), PdProdIn.prod_in_seq.desc())
            if (dv := req_services.doc_visible(s, ctx.user, PdProdIn, "prod_in_seq", PdProdInRow)) is not None:
                q = q.where(dv)
            if cond.get("prod_in_no"):
                q = q.where(PdProdIn.prod_in_no == str(cond["prod_in_no"]).strip())
            doc = s.scalars(q.limit(1)).first()
        if doc is None:
            return {"head": None, "sheets": {"items": {"rows": []}}}
        head = {f.name: getattr(doc, f.name, None) for f in HEAD}
        for f, k in (("biz_unit_seq", "biz_unit"), ("in_dept_seq", "dept"), ("in_emp_seq", "emp")):
            fill_help(s, [head], f, k)
        q = select(PdProdInRow).where(PdProdInRow.prod_in_seq == doc.prod_in_seq).order_by(PdProdInRow.serl)
        if (vis := req_services.project_visible(s, ctx.user, PdProdInRow.pjt_seq)) is not None:
            q = q.where(vis)
        rows = [{c.name: getattr(x, c.name, None) for c in ITEM_COLS if hasattr(x, c.name)} for x in s.scalars(q)]
        ps.fill_in_rows(s, rows)
        return {"head": head, "sheets": {"items": {"rows": rows}}}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        rows = [dict(r) for r in sheets.get("items", []) if r.get("_state") in ("A", "U", "D")]
        is_new = not head.get("prod_in_seq")
        if is_new and not any(r["_state"] == "A" for r in rows):
            raise Invalid("입고할 실적을 한 줄 이상 넣으십시오.")
        doc = PdProdIn() if is_new else s.get(PdProdIn, int(head["prod_in_seq"]))
        if doc is None:
            raise NotFound("생산입고가 없습니다. 다시 조회하십시오.")
        check_updated_at(doc, head.get("updated_at"))
        old_date = None if is_new else doc.in_date
        apply(doc, head, HEAD, is_new=is_new)
        ps.assert_production_open(s, doc.biz_unit_seq, doc.in_date)
        if old_date and old_date != doc.in_date:
            ps.assert_production_open(s, doc.biz_unit_seq, old_date)
        if is_new:
            made = ps.new_head(s, biz_unit_seq=doc.biz_unit_seq, in_date=doc.in_date, in_dept_seq=doc.in_dept_seq, in_emp_seq=doc.in_emp_seq,
                               is_auto=False, remark=doc.remark, prod_in_no=head.get("prod_in_no"))
            doc = made
        s.flush()
        errs = Errors()
        touched: set[int] = set()
        for i, r in enumerate(rows):  # 지우기 → 고치기 → 더하기: 지운 수량을 같은 저장의 새 줄이 쓸 수 있게
            if r["_state"] == "D":
                self._delete_row(ctx, doc, r, i, errs, touched)
        for i, r in enumerate(rows):
            if r["_state"] == "U":
                self._update_row(ctx, doc, r, i, errs, touched)
        for i, r in enumerate(rows):
            if r["_state"] == "A":
                self._add_row(ctx, doc, r, i, errs, touched)
        errs.raise_if_any()
        s.flush()
        left = list(s.scalars(select(PdProdInRow).where(PdProdInRow.prod_in_seq == doc.prod_in_seq)))
        if not left:
            raise Invalid("입고 줄을 모두 지우려면 [삭제]를 쓰십시오.")
        if old_date and old_date != doc.in_date:  # 입고일이 바뀌면 건드리지 않은 줄의 원장도 새 날짜로 고쳐 쓴다(마감 검사 포함)
            for row in left:
                if row.serl not in touched:
                    res = s.get(PdWorkResult, row.result_seq)
                    ps.assert_project(s, res, doc.in_date, ctx.user)
                    ps.write_ledger(s, doc, row, res, s.get(PdWorkorder, row.wo_seq))
        return {"key": {"prod_in_seq": doc.prod_in_seq}, "message": f"저장했습니다. 생산입고번호 {doc.prod_in_no}"}

    def _result(self, ctx: ScreenContext, row: dict, i: int, errs: Errors, block_field: str = "result_seq") -> tuple[PdWorkResult, PdWorkorder] | None:
        s = ctx.session
        res = s.get(PdWorkResult, row.get("result_seq")) if row.get("result_seq") else None
        if res is None:
            errs.add("items", i, block_field, "실적을 찾을 수 없습니다.")
            return None
        if res.pjt_seq and not pj.has_project_access(s, res.pjt_seq, ctx.user):
            raise Forbidden("이 프로젝트에 대한 권한이 없습니다.")
        return res, s.get(PdWorkorder, res.wo_seq)

    @staticmethod
    def _qty_ok(row: dict, i: int, errs: Errors) -> bool:
        if row.get("in_qty") is None or Decimal(str(row["in_qty"])) <= 0:
            errs.add("items", i, "in_qty", "입고수량은 0보다 커야 합니다.")
            return False
        return True

    def _add_row(self, ctx: ScreenContext, doc: PdProdIn, row: dict, i: int, errs: Errors, touched: set[int]) -> None:
        s = ctx.session
        got = self._result(ctx, row, i, errs)
        if got is None or not self._qty_ok(row, i, errs):
            return
        res, wo = got
        if res.in_status is None:
            raise Conflict(f"MES에서 입고 대상이 취소된 실적입니다({res.result_no}).")
        if not row.get("wh_seq"):
            site = rs.site_item(s, res.biz_unit_seq, res.item_seq)
            if not (site and site.in_wh_seq):
                errs.add("items", i, "wh_seq", "창고를 고르십시오(생산입고기본창고가 없습니다).")
                return
        new = ps.add_row(s, doc, res, wo, qty=row["in_qty"], wh_seq=row.get("wh_seq"), dept_seq=row.get("result_dept_seq"),
                         valid_date=row.get("valid_date"), remark=row.get("remark"), user=ctx.user)
        touched.add(new.serl)

    def _update_row(self, ctx: ScreenContext, doc: PdProdIn, row: dict, i: int, errs: Errors, touched: set[int]) -> None:
        s = ctx.session
        obj = s.get(PdProdInRow, (doc.prod_in_seq, row.get("serl")))
        if obj is None:
            errs.add("items", i, "serl", "이미 지워졌거나 없는 줄입니다. 다시 조회하십시오.")
            return
        check_updated_at(obj, row.get("updated_at"))
        if not self._qty_ok(row, i, errs):
            return
        res = s.get(PdWorkResult, obj.result_seq)
        if res is not None and res.pjt_seq and not pj.has_project_access(s, res.pjt_seq, ctx.user):
            raise Forbidden("이 프로젝트에 대한 권한이 없습니다.")
        ps.update_row(s, doc, obj, res, s.get(PdWorkorder, obj.wo_seq), qty=row["in_qty"], wh_seq=row.get("wh_seq"),
                      dept_seq=row.get("result_dept_seq"), valid_date=row.get("valid_date"), remark=row.get("remark"), user=ctx.user)
        touched.add(obj.serl)

    def _delete_row(self, ctx: ScreenContext, doc: PdProdIn, row: dict, i: int, errs: Errors, touched: set[int]) -> None:
        s = ctx.session
        obj = s.get(PdProdInRow, (doc.prod_in_seq, row.get("serl")))
        if obj is None:
            errs.add("items", i, "serl", "이미 지워졌거나 없는 줄입니다. 다시 조회하십시오.")
            return
        res = s.get(PdWorkResult, obj.result_seq)
        if res is not None:
            ps.assert_project(s, res, doc.in_date, ctx.user)
        ps.remove_row(s, doc, obj, res, s.get(PdWorkorder, obj.wo_seq) if obj.wo_seq else None)
        touched.add(row.get("serl"))

    # ------------------------------------------------------------ 삭제
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        doc = s.get(PdProdIn, int(key["prod_in_seq"])) if key.get("prod_in_seq") else None
        if doc is None:
            raise NotFound("생산입고가 없습니다.")
        ps.assert_production_open(s, doc.biz_unit_seq, doc.in_date)
        for obj in list(s.scalars(select(PdProdInRow).where(PdProdInRow.prod_in_seq == doc.prod_in_seq).order_by(PdProdInRow.serl))):
            res = s.get(PdWorkResult, obj.result_seq)
            if res is not None:
                ps.assert_project(s, res, doc.in_date, ctx.user)
            ps.remove_row(s, doc, obj, res, s.get(PdWorkorder, obj.wo_seq) if obj.wo_seq else None)
        s.delete(doc)
        s.flush()
        return {"message": f"생산입고 {doc.prod_in_no}을(를) 지웠습니다."}

