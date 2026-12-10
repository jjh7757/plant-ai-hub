"""프로젝트구매발주입력 (ERP 03 5.7절) — 머리 + 시트 입력 화면.

- 조회: `key`가 있으면 그 발주, 없으면 조건(발주번호)에 맞는 가장 최근 프로젝트 구매발주. 현재고는 04의 현재고(`lg_stock`)에서 읽는다. 권한 없는 프로젝트의 행은 뺀다(8.1절).
- 새 문서는 프로젝트구매품의품목조회의 Jump가 `init`(`po_bulk.init_po_from_appro`)으로 채워 연다. 저장은 이 화면이 한다.
- 저장(5.7절·7절 규칙):
  * 품의(`PUAPPRO`)에서 온 행은 프로젝트·호기·WBS·품목·예산과목을 품의 행에서 다시 가져오고(7.2절 승계) 확정된 품의의 중단되지 않은 행이어야 한다.
    구매거래처·내외자구분·통화는 발주 머리와 같아야 한다(7.2절). 한 품의 행에 대한 발주수량 합은 품의수량(= 미발주수량의 한도)을 넘을 수 없다(5.7절).
  * 원천(품의) 없는 행은 환경설정 `PU_DIRECT_PO`가 켜져 있을 때만 넣을 수 있다(5.7절).
  * 프로젝트 행은 1.6절의 검사(`validate_project_ref`, 진행 중 건의 다음 단계라 `new_input=False`. 원천 없이 새로 넣는 행은 확정 프로젝트만).
  * 금액·부가세·원화금액과 머리의 금액정보·공급수량은 서버가 다시 계산한다(7.3절, `PU_KRW_ROUND`).
  * 저장한 뒤 납품예정일을 바꾸면 `pu_po_due_hist`에 한 줄이 남는다(사유 `당사 요청`, 5.7절). 최초납품예정일은 새 행의 납품예정일이고 바뀌지 않는다.
  * 납품이 진행된 행은 삭제할 수 없고 발주수량을 납품수량 밑으로 줄일 수 없으며 품목·프로젝트·호기를 바꿀 수 없다(7.4절). 납기 변경 이력이 있는 행도 지우지 않는다.
  * 저장·삭제 때 같은 트랜잭션에서 품의 행의 발주수량·진행상태를 다시 합산한다(7.1절, `po_bulk.sync_appro_po_qty`).
- 삭제: 일괄 생성된 발주(`is_bulk`)는 이 화면에서 지울 수 없다(7.4절, [프로젝트구매발주삭제]로만).
- 처리: [기본단가가져오기](7.5절) · [현재고조회] · [행 분할](분할 수).
- 만들지 않은 것: [구매발주서출력], 지급조건입력·Amd등록·차수조회·결재상신·결재상태(2차).
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_DOWN, Decimal

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Errors, Forbidden, NotFound
from plant_common.numbering import next_no
from plant_common.screen import (
    Action, ChangeLog, F, Head, Jump, Screen, ScreenContext, Sheet, apply, check_updated_at, save_rows, screen,
)
from plant_common.settings import env_bool

from ....lookups import fill_help
from ...pj import services as pj
from ...pj.models import PjWbs
from .. import appro_services as svc
from .. import doc_common as dc
from .. import po_bulk, po_services as pos
from ..models import PuAppro, PuApproRow, PuPo, PuPoRow
from ..req_services import DOC_PJT, assert_doc_access, doc_visible, fill_item_rows, forbid_project, project_visible

HEAD = [
    F("po_seq", "구매발주", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("po_date", "발주일", "date", required=True, default="today"),
    F("po_no", "발주번호", key_edit=True),  # 자동 채번. 자동생성이 꺼진 설정에서만 새 문서에 넣는다
    F("dept_seq", "발주부서", "help", help="dept", required=True, default="my_dept"),
    F("emp_seq", "발주담당자", "help", help="emp", required=True, default="my_emp", help_ctx=["dept_seq"]),
    F("in_out_kind", "내/외자 구분", "code", major="5003", required=True),
    F("cust_seq", "구매거래처", "help", help="cust", required=True),
    F("cur_code", "통화", required=True, default="KRW"),
    F("ex_rate", "환율", "price", required=True, default="1"),
    F("amd_rev", "Amd차수", "int", readonly=True),
    F("is_bulk", "일괄생성", "check", readonly=True, hidden=True),
    F("remark", "특이사항", "textarea", width=6),
    F("amt_sum", "금액계", "price", readonly=True, amount=True),
    F("vat_sum", "부가세계", "price", readonly=True, amount=True),
    F("tot_sum", "금액총계", "price", readonly=True, amount=True),
    F("krw_amt_sum", "원화금액계", "amount", readonly=True, amount=True),
    F("krw_vat_sum", "원화부가세계", "amount", readonly=True, amount=True),
    F("krw_tot_sum", "원화금액총계", "amount", readonly=True, amount=True),
    F("supply_qty", "공급수량", "qty", readonly=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
ITEM_COLS = [
    F("po_seq", "구매발주", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("pjt_seq", "프로젝트명", "help", help="pjt", width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기품명", "help", help="pj_unit", help_ctx=["pjt_seq"], width=130),
    F("unit_cd", "호기품번", readonly=True, width=120),
    F("wbs_key", "WBS", hidden=True),
    F("item_seq", "품명", "help", help="item", required=True, width=180,
      help_map={"item_seq": "item_seq", "item_no": "item_no", "item_nm": "item_nm", "spec": "spec"}),
    F("item_no", "품번", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=140),
    F("unit_code", "단위", "help", help="unit", required=True, width=80,
      help_map={"unit_seq": "unit_code", "unit_cd": "unit_code_cd", "unit_nm": "unit_code_nm"}),
    F("maker", "제조사", width=110),
    F("due_date", "납품예정일", "date", required=True, width=110),
    F("orig_due_date", "최초납품예정일", "date", readonly=True, width=110),
    F("po_qty", "발주수량", "qty", required=True, width=100),
    F("stock_qty", "현재고", "qty", readonly=True, width=100),
    F("price", "단가", "price", amount=True, width=110),
    F("amt", "금액", "price", readonly=True, amount=True, width=120),
    F("is_vat_incl", "부가세포함여부", "check"),
    F("vat_rate", "부가세율", "rate", width=70, default="10"),
    F("vat_amt", "부가세", "price", readonly=True, amount=True, width=110),
    F("tot_amt", "금액계", "price", readonly=True, amount=True, width=120),
    F("krw_amt", "원화금액", "amount", readonly=True, amount=True, hidden=True),
    F("krw_vat", "원화부가세", "amount", readonly=True, amount=True, hidden=True),
    F("wh_seq", "창고", "help", help="wh", width=110),
    F("delv_qty", "납품수량", "qty", readonly=True, width=100),
    F("in_qty", "입고수량", "qty", readonly=True, width=100),
    F("delv_progress", "진행상태", "code", major="5006", readonly=True, width=80),
    F("in_progress", "입고진행상태", "code", major="5006", readonly=True, hidden=True),
    F("appro_no", "품의번호", readonly=True, width=170),
    F("budget_acct_seq", "예산과목", "help", help="pj_budget_acct", hidden=True),
    F("is_stopped", "중단", "check", readonly=True, hidden=True),
    F("from_kind", "원천", hidden=True, key_edit=True),
    F("from_seq", "원천 키", "int", hidden=True, key_edit=True),
    F("from_serl", "원천 행", "int", hidden=True, key_edit=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
FROM_APPRO = "PUAPPRO"


@screen("FrmWPUPjtPo")
class PjtPoScreen(Screen):
    name = "프로젝트구매발주입력"
    kind = "입력"
    cond = [F("po_seq", "발주번호", "help", help="pu_po")]
    head = Head(key=["po_seq"], fields=HEAD)
    sheets = [Sheet(id="items", label="구매발주 품목", key=["po_seq", "serl"], columns=ITEM_COLS)]
    jumps = [Jump(id="to_delv", label="프로젝트구매납품입력", target="FrmWPUPjtDelv", **{"from": "items"})]
    actions = [
        Action(id="default_price", label="기본단가가져오기", need="rw", scope="rows", send=["head"]),
        Action(id="current_stock", label="현재고조회", need="read", scope="rows", send=["head"]),
        Action(id="split", label="행 분할", need="rw", scope="rows", send=["head"], params=[F("parts", "분할 수", "int", required=True, default="2")]),
    ]
    change_log = ChangeLog(tables=["pu_po", "pu_po_row"], key="po_seq")

    def change_log_check(self, s, user, table: str, key: str) -> None:
        """변경내역도 문서의 행 프로젝트 전부에 권한이 있어야 본다(8.1절)."""
        try:
            seq = int(str(key).split(",")[0])
        except ValueError:
            raise Forbidden("이 키의 변경내역은 볼 수 없습니다.") from None
        assert_doc_access(s, user, PuPoRow, "po_seq", seq)

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("po_seq"):
            po = s.get(PuPo, int(key["po_seq"]))
            if po is not None and po.doc_kind != DOC_PJT:
                raise Conflict("일반 구매발주는 구매발주입력(2차)에서 봅니다.")
            if po is not None:
                assert_doc_access(s, ctx.user, PuPoRow, "po_seq", po.po_seq)  # 권한 없는 프로젝트의 행이 든 문서는 머리도 막는다(8.1절)
        else:
            q = select(PuPo).where(PuPo.doc_kind == DOC_PJT).order_by(PuPo.po_date.desc(), PuPo.po_seq.desc())
            if (vis_ := doc_visible(s, ctx.user, PuPo, "po_seq", PuPoRow)) is not None:
                q = q.where(vis_)
            if cond.get("po_seq"):
                q = q.where(PuPo.po_seq == cond["po_seq"])
            po = s.scalars(q.limit(1)).first()
        if po is None:
            return {"head": None, "sheets": {"items": {"rows": []}}}
        head = {f.name: getattr(po, f.name, None) for f in HEAD}
        for f, k in (("biz_unit_seq", "biz_unit"), ("dept_seq", "dept"), ("emp_seq", "emp"), ("cust_seq", "cust")):
            fill_help(s, [head], f, k)
        q = select(PuPoRow).where(PuPoRow.po_seq == po.po_seq).order_by(PuPoRow.serl)
        if (vis := project_visible(s, ctx.user, PuPoRow.pjt_seq)) is not None:
            q = q.where(vis)
        rows = [{c.name: getattr(x, c.name, None) for c in ITEM_COLS} for x in s.scalars(q)]
        nos = {a.appro_seq: a.appro_no for a in s.scalars(select(PuAppro).where(PuAppro.appro_seq.in_(
            {x["from_seq"] for x in rows if x["from_kind"] == FROM_APPRO} or [-1])))}
        for r in rows:
            r["appro_no"] = nos.get(r["from_seq"]) if r["from_kind"] == FROM_APPRO else None
            r["stock_qty"] = svc.stock_qty(s, po.biz_unit_seq, r["item_seq"], r["wh_seq"], r["pjt_seq"])
        fill_item_rows(s, rows)
        fill_help(s, rows, "wh_seq", "wh")
        return {"head": head, "sheets": {"items": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        rows = sheets.get("items", [])
        is_new = not head.get("po_seq")
        po = PuPo() if is_new else s.get(PuPo, int(head["po_seq"]))
        if po is None:
            raise NotFound("구매발주가 없습니다. 다시 조회하십시오.")
        if not is_new:
            if po.doc_kind != DOC_PJT:
                raise Conflict("일반 구매발주는 구매발주입력(2차)에서 고칩니다.")
            assert_doc_access(s, ctx.user, PuPoRow, "po_seq", po.po_seq)  # 기존 문서의 행 전부에 프로젝트 데이터 권한(8.1절)
            check_updated_at(po, head.get("updated_at"))
        self._check_head(s, po, head, is_new)
        old_head = None if is_new else (po.cust_seq, po.in_out_kind, (po.cur_code or "").upper(), Decimal(po.ex_rate or 1))
        apply(po, head, HEAD, is_new=is_new)
        po.cur_code = (po.cur_code or "").upper()
        if po.cur_code == "KRW" or po.ex_rate in (None, 0):
            po.ex_rate = Decimal(1)
        head_changed = old_head is not None and old_head != (po.cust_seq, po.in_out_kind, po.cur_code, Decimal(po.ex_rate))
        if is_new:
            po.doc_kind = DOC_PJT
            po.amd_rev = 0
            po.is_bulk = False
            errs = Errors()
            no = next_no("PU_PO", po.po_date, session=s)
            if no is None:  # 자동생성이 꺼진 설정: 사람이 넣은 번호의 중복만 본다
                no = (head.get("po_no") or "").strip()
                if not no:
                    errs.add("head", None, "po_no", "발주번호를 넣으십시오(자동 채번이 꺼져 있습니다).")
                elif s.scalars(select(PuPo).where(PuPo.po_no == no)).first():
                    errs.add("head", None, "po_no", f"발주번호 {no}가 이미 있습니다.")
            errs.raise_if_any()
            po.po_no = no
            s.add(po)
        s.flush()

        mode = dc.krw_mode(s)
        default_acct = dc.default_budget_acct(s)
        keys: set[tuple[int, int]] = set()  # 합산을 다시 할 품의 행
        first_row_of: dict[tuple[int, int], int] = {}
        old_due: dict[int, object] = {}  # 고치는 행의 옛 납품예정일

        def validate(row: dict, i: int, errs: Errors) -> None:
            if row["_state"] == "U" and (o := s.get(PuPoRow, (po.po_seq, row.get("serl")))) is not None:
                old_due[o.serl] = o.due_date
            self._validate_row(ctx, po, row, i, errs)
            if row["_state"] == "A" and row.get("from_kind") == FROM_APPRO:
                first_row_of.setdefault((int(row["from_seq"]), int(row["from_serl"])), i)

        def before_delete(obj: PuPoRow, i: int) -> None:
            if obj.pjt_seq and not pj.has_project_access(s, obj.pjt_seq, ctx.user):
                raise Forbidden("권한이 없는 프로젝트의 행입니다.")
            if pos.delivered_qty(s, obj) > 0:
                raise Conflict(f"납품이 진행된 행은 삭제할 수 없습니다(행 {obj.serl}, 납품수량 {dc.fmt_dec(pos.delivered_qty(s, obj))}).")
            if pos.has_due_hist(s, obj.po_seq, obj.serl):
                raise Conflict(f"납기 변경 이력이 있는 행은 삭제할 수 없습니다(행 {obj.serl}). 이력은 지우지 않습니다.")
            if obj.from_kind == FROM_APPRO:
                keys.add((obj.from_seq, obj.from_serl))

        def after_apply(obj: PuPoRow, row: dict, i: int) -> None:
            if row["_state"] == "A":
                obj.is_stopped = False
                obj.delv_qty = obj.in_qty = Decimal(0)
                obj.from_kind = row.get("from_kind") or None
                obj.from_seq = row.get("from_seq") or None
                obj.from_serl = row.get("from_serl") or None
                obj.orig_due_date = obj.due_date  # 첫 저장 값. 바뀌지 않는다
                if obj.from_kind == FROM_APPRO:  # 프로젝트·호기·WBS·품목·예산과목은 품의 행이 정한다(7.2절)
                    ar = s.get(PuApproRow, (obj.from_seq, obj.from_serl))
                    obj.pjt_seq, obj.unit_seq, obj.wbs_key, obj.item_seq = ar.pjt_seq, ar.unit_seq, ar.wbs_key, ar.item_seq
                    obj.budget_acct_seq = ar.budget_acct_seq
                    obj.unit_code = obj.unit_code or ar.pu_unit
            if obj.from_kind == FROM_APPRO:
                keys.add((obj.from_seq, obj.from_serl))
            if not obj.budget_acct_seq and obj.pjt_seq:
                obj.budget_acct_seq = default_acct
            obj.price = obj.price if obj.price is not None else Decimal(0)
            obj.vat_rate = obj.vat_rate if obj.vat_rate is not None else Decimal(0)
            obj.is_vat_incl = bool(obj.is_vat_incl)
            for k, v in dc.calc_row(qty=obj.po_qty, price=obj.price, ex_rate=po.ex_rate, vat_rate=obj.vat_rate,
                                    is_vat_incl=obj.is_vat_incl, mode=mode).items():
                setattr(obj, k, v)
            done = code("5006", "완료", session=s)
            ndone = code("5006", "미완료", session=s)
            obj.delv_progress = done if Decimal(obj.delv_qty or 0) >= obj.po_qty else ndone
            obj.in_progress = done if Decimal(obj.in_qty or 0) >= obj.po_qty else ndone

        saved = save_rows(s, PuPoRow, rows, parent={"po_seq": po.po_seq}, fields=ITEM_COLS, block="items",
                          validate=validate, before_delete=before_delete, after_apply=after_apply)
        s.flush()
        self._check_appro_totals(s, keys, first_row_of)
        if head_changed:  # 화면이 보내지 않은 행도 원천 일치를 다시 보고 금액을 다시 계산한다(7.2·7.3절)
            self._recheck_all_rows(s, po, mode)
        all_rows = list(s.scalars(select(PuPoRow).where(PuPoRow.po_seq == po.po_seq)))
        if not all_rows:
            e = Errors()
            e.add("items", None, "item_seq", "발주 품목이 한 행 이상 있어야 합니다.")
            e.raise_if_any()
        for x in saved:  # 납품예정일을 바꾼 행은 이력 한 줄(5.7절)
            if x.serl in old_due and old_due[x.serl] != x.due_date:
                pos.record_due_change(s, po, x, before=old_due[x.serl], after=x.due_date,
                                      reason=code("5009", "당사 요청", session=s), entry=pos.ENTRY_PO)
        for k, v in dc.head_sums(all_rows).items():
            setattr(po, k, v)
        po.supply_qty = sum((Decimal(x.po_qty) for x in all_rows), Decimal(0))
        po_bulk.sync_appro_po_qty(s, keys)
        return {"key": {"po_seq": po.po_seq}, "message": f"저장했습니다. 발주번호 {po.po_no}"}

    # ---------- 머리 검사 ----------
    def _check_head(self, s, po: PuPo, head: dict, is_new: bool) -> None:
        errs = Errors()
        cur = (head.get("cur_code") or po.cur_code or "").strip().upper()
        if cur and (len(cur) != 3 or not cur.isalpha()):
            errs.add("head", None, "cur_code", "통화는 영문 3자리 코드입니다(예: KRW).")
        ex = head.get("ex_rate", po.ex_rate)
        if cur and cur != "KRW" and (ex is None or Decimal(ex) <= 0):
            errs.add("head", None, "ex_rate", "외화 발주는 환율을 넣어야 합니다.")
        errs.raise_if_any()
        if not is_new:
            changed = any(f in head and (getattr(po, f) or None) != (head[f] or None)
                          for f in ("cust_seq", "in_out_kind", "cur_code"))
            if changed and any(pos.delivered_qty(s, r) > 0 for r in s.scalars(select(PuPoRow).where(PuPoRow.po_seq == po.po_seq))):
                raise Conflict("납품이 진행된 발주는 구매거래처·내외자구분·통화를 바꿀 수 없습니다.")

    @staticmethod
    def _recheck_all_rows(s, po: PuPo, mode: str) -> None:
        """머리의 구매거래처·내외자구분·통화·환율이 바뀐 발주: 모든 행이 품의 행과 같은 거래처·내외자구분·통화인지 다시 보고(7.2절),
        모든 행의 금액을 새 환율로 다시 계산한다(7.3절). 머리 합계는 저장 끝에서 행 합계로 다시 낸다."""
        errs = Errors()
        for x in s.scalars(select(PuPoRow).where(PuPoRow.po_seq == po.po_seq).order_by(PuPoRow.serl)):
            if x.from_kind == FROM_APPRO:
                ar = s.get(PuApproRow, (x.from_seq, x.from_serl))
                if ar is not None and (ar.cust_seq, ar.in_out_kind, ar.cur_code) != (po.cust_seq, po.in_out_kind, po.cur_code):
                    errs.add("head", None, "cust_seq", f"행 {x.serl}: 원천 품의 행의 구매거래처·내외자구분·통화와 달라 머리를 바꿀 수 없습니다.")
                    continue
            for k, v in dc.calc_row(qty=x.po_qty, price=x.price or 0, ex_rate=po.ex_rate, vat_rate=x.vat_rate or 0,
                                    is_vat_incl=bool(x.is_vat_incl), mode=mode).items():
                setattr(x, k, v)
        errs.raise_if_any()
        s.flush()

    # ---------- 행 검사 ----------
    def _validate_row(self, ctx: ScreenContext, po: PuPo, row: dict, i: int, errs: Errors) -> None:
        s = ctx.session
        state = row["_state"]
        old = None if state == "A" else s.get(PuPoRow, (po.po_seq, row.get("serl")))
        qty = row.get("po_qty")
        if qty is not None and qty <= 0:
            errs.add("items", i, "po_qty", "발주수량은 0보다 커야 합니다.")
        if old is not None:
            if old.pjt_seq and not pj.has_project_access(s, old.pjt_seq, ctx.user):
                raise Forbidden("권한이 없는 프로젝트의 행입니다.")
            changed_ref = (row.get("item_seq"), row.get("pjt_seq"), row.get("unit_seq")) != (old.item_seq, old.pjt_seq, old.unit_seq)
            delivered = pos.delivered_qty(s, old)
            if delivered > 0:  # 7.4절 뒤 단계가 진행된 행
                if changed_ref:
                    errs.add("items", i, "item_seq", "납품이 진행된 행은 품목·프로젝트·호기를 바꿀 수 없습니다.")
                if qty is not None and qty < delivered:
                    errs.add("items", i, "po_qty", f"발주수량은 납품수량({dc.fmt_dec(delivered)}) 밑으로 줄일 수 없습니다.")
            elif changed_ref and old.from_kind:  # 7.2절 승계
                errs.add("items", i, "item_seq", "품의에서 온 행의 품목·프로젝트·호기는 바꿀 수 없습니다.")
        price = row.get("price")
        if price is not None and price < 0:
            errs.add("items", i, "price", "단가는 0 이상입니다.")
        vr = row.get("vat_rate")
        if vr is not None and not (0 <= vr <= 100):
            errs.add("items", i, "vat_rate", "부가세율은 0~100입니다.")
        if state != "A":
            if old is not None and old.from_kind is None and (old.pjt_seq, old.unit_seq) != (row.get("pjt_seq"), row.get("unit_seq")) \
                    and row.get("pjt_seq"):
                pj.validate_project_ref(s, int(row["pjt_seq"]), unit_seq=row.get("unit_seq"), user=ctx.user, new_input=True)
            return
        origin = row.get("from_kind")
        if origin:
            self._validate_origin(ctx, po, row, i, errs)
        else:
            if not env_bool("PU_DIRECT_PO", False, session=s):
                errs.add("items", i, "item_seq", "품의 없이 발주할 수 없습니다(환경설정 PU_DIRECT_PO가 꺼져 있습니다). 품의에서 넘겨 입력하십시오.")
            if row.get("pjt_seq"):
                pj.validate_project_ref(s, int(row["pjt_seq"]), unit_seq=row.get("unit_seq"), user=ctx.user, new_input=True)
                if row.get("wbs_key") and s.scalars(select(PjWbs.wbs_seq).where(
                        PjWbs.pjt_seq == row["pjt_seq"], PjWbs.wbs_key == row["wbs_key"])).first() is None:
                    errs.add("items", i, "wbs_key", "이 프로젝트의 WBS가 아닙니다.")
            elif row.get("unit_seq"):
                errs.add("items", i, "unit_seq", "프로젝트 없이 호기를 넣을 수 없습니다.")

    @staticmethod
    def _validate_origin(ctx: ScreenContext, po: PuPo, row: dict, i: int, errs: Errors) -> None:
        s = ctx.session
        if row.get("from_kind") != FROM_APPRO:
            errs.add("items", i, "from_kind", "발주 행의 원천은 구매품의(PUAPPRO)입니다.")
            return
        ar = s.get(PuApproRow, (row.get("from_seq"), row.get("from_serl")))
        a = s.get(PuAppro, row.get("from_seq")) if ar else None
        if ar is None or a is None:
            errs.add("items", i, "from_serl", "원천 구매품의 행이 없습니다.")
            return
        if a.doc_kind != DOC_PJT:
            errs.add("items", i, "from_serl", "일반 구매품의는 프로젝트구매발주로 넘길 수 없습니다.")
            return
        if not a.is_confirmed:
            errs.add("items", i, "from_serl", f"{a.appro_no}: 확정된 품의의 행만 발주할 수 있습니다(결재가 끝나야 확정됩니다).")
        if ar.is_stopped:
            errs.add("items", i, "from_serl", f"{a.appro_no}-{ar.serl}: 중단된 품의 행은 발주할 수 없습니다.")
        if (ar.cust_seq, ar.in_out_kind, ar.cur_code) != (po.cust_seq, po.in_out_kind, po.cur_code):
            errs.add("items", i, "from_serl", f"{a.appro_no}-{ar.serl}: 구매거래처·내외자구분·통화가 발주 머리와 다릅니다(같은 행끼리만 한 발주로 넘길 수 있습니다).")
        if ar.pjt_seq:
            pj.validate_project_ref(s, ar.pjt_seq, unit_seq=ar.unit_seq, user=ctx.user, new_input=False)

    @staticmethod
    def _check_appro_totals(s, keys: set[tuple[int, int]], first_row_of: dict[tuple[int, int], int]) -> None:
        """한 품의 행에 대한 발주수량 합이 품의수량을 넘지 않는가(5.7절 "발주수량 합은 원천 품의 행의 미발주수량을 넘을 수 없다", 7.2절)."""
        errs = Errors()
        for appro_seq, serl in sorted(keys):
            ar = s.get(PuApproRow, (appro_seq, serl))
            if ar is None:
                continue
            total = Decimal(s.scalar(select(func.coalesce(func.sum(PuPoRow.po_qty), 0)).where(
                PuPoRow.from_kind == FROM_APPRO, PuPoRow.from_seq == appro_seq, PuPoRow.from_serl == serl)) or 0)
            if total > Decimal(ar.appro_qty):
                errs.add("items", first_row_of.get((appro_seq, serl)), "po_qty",
                         f"품의 행의 미발주수량을 넘는 발주입니다(품의수량 {dc.fmt_dec(ar.appro_qty)}, 발주 합계 {dc.fmt_dec(total)}).")
        errs.raise_if_any()

    # ---------- 삭제 ----------
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        po = s.get(PuPo, int(key["po_seq"]))
        if po is None:
            raise NotFound("구매발주가 없습니다.")
        if po.doc_kind != DOC_PJT:
            raise Conflict("일반 구매발주는 구매발주입력(2차)에서 지웁니다.")
        if po.is_bulk:  # 7.4절·5.6절
            raise Conflict("일괄 생성된 발주는 이 화면에서 지울 수 없습니다. 프로젝트구매품의품목조회의 [프로젝트구매발주삭제]로 지우십시오.")
        rows = list(s.scalars(select(PuPoRow).where(PuPoRow.po_seq == po.po_seq)))
        for x in rows:
            if x.pjt_seq and not pj.has_project_access(s, x.pjt_seq, ctx.user):
                raise Forbidden("권한이 없는 프로젝트의 행이 있어 지울 수 없습니다.")
        if any(pos.delivered_qty(s, x) > 0 for x in rows):
            raise Conflict("납품이 진행된 구매발주는 지울 수 없습니다.")
        if pos.has_due_hist(s, po.po_seq):
            raise Conflict("납기 변경 이력이 있는 구매발주는 지울 수 없습니다. 이력은 지우지 않습니다.")
        keys = {(x.from_seq, x.from_serl) for x in rows if x.from_kind == FROM_APPRO}
        for x in rows:
            s.delete(x)
        s.flush()
        s.delete(po)
        s.flush()
        po_bulk.sync_appro_po_qty(s, keys)
        return {"message": f"구매발주 {po.po_no}을(를) 지웠습니다."}

    # ---------- Jump ----------
    def jump_to_delv(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        keys = [(int(x["po_seq"]), int(x["serl"])) for x in rows if x.get("po_seq") and x.get("serl")]
        if not keys:
            raise Conflict("납품으로 넘길 행을 먼저 저장하고 고르십시오.")
        return {"init": pos.init_delv_from_po(ctx.session, ctx.user, keys)}

    # ---------- 처리 ----------
    def _doc_head(self, ctx: ScreenContext, key: dict | None) -> dict:
        """처리 버튼이 쓰는 머리 값: 화면이 같이 보낸 머리(`send=["head"]`), 없으면 저장된 문서."""
        s = ctx.session
        h = dict(getattr(ctx, "head", None) or {})
        if not h and key and key.get("po_seq"):
            po = s.get(PuPo, int(key["po_seq"]))
            if po is not None:
                h = {"biz_unit_seq": po.biz_unit_seq, "po_date": po.po_date, "cust_seq": po.cust_seq, "cur_code": po.cur_code,
                     "ex_rate": po.ex_rate}
        return h

    def action_default_price(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        """[기본단가가져오기]: 고른 행에 7.5절을 다시 적용한다(발주의 구매거래처 단가). 저장은 사용자가 한다."""
        s = ctx.session
        h = self._doc_head(ctx, key)
        base = h.get("po_date") if isinstance(h.get("po_date"), date) else clock.today()
        mode = dc.krw_mode(s)
        cur_head = (h.get("cur_code") or "KRW").upper()
        out = []
        for r in rows:
            if not r.get("item_seq"):
                continue
            d = svc.price_defaults(s, int(r["item_seq"]), base, h.get("cust_seq"), r.get("unit_code"))
            if "price" not in d or (d.get("cur_code") or cur_head).upper() != cur_head:
                out.append({"po_seq": r.get("po_seq"), "serl": r.get("serl"), "item_seq": r["item_seq"], "found": False})
                continue
            vat_rate = r.get("vat_rate") if r.get("vat_rate") is not None else Decimal(10)
            ex = Decimal(1) if cur_head == "KRW" else (h.get("ex_rate") or Decimal(1))
            calc = dc.calc_row(qty=r.get("po_qty") or 0, price=d["price"], ex_rate=ex, vat_rate=vat_rate,
                               is_vat_incl=bool(d["is_vat_incl"]), mode=mode)
            out.append({"po_seq": r.get("po_seq"), "serl": r.get("serl"), "item_seq": r["item_seq"], "found": True,
                        "price": d["price"], "is_vat_incl": d["is_vat_incl"], **calc})
        found = [x for x in out if x["found"]]
        res: dict = {"message": f"{len(found)}건의 기본단가를 가져왔습니다." if found else "맞는 확정 단가가 없습니다.",
                     "result": {"rows": out}}
        patch = [{k: v for k, v in x.items() if k not in ("found", "item_seq")} for x in found if x.get("po_seq") and x.get("serl")]
        if patch:
            res["patch"] = {"sheets": {"items": patch}}
        return res

    def action_current_stock(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        """[현재고조회]: 고른 행의 현재고(04 `lg_stock`). 사업단위는 문서의 것(없으면 로그인한 사람의 사업단위)."""
        s = ctx.session
        h = self._doc_head(ctx, key)
        biz = h.get("biz_unit_seq") or ctx.user.biz_unit_seq
        for r in rows:
            if r.get("pjt_seq"):
                forbid_project(s, ctx.user, int(r["pjt_seq"]))  # 권한 없는 프로젝트의 재고는 보여 주지 않는다
        out = [{"po_seq": r.get("po_seq"), "serl": r.get("serl"), "item_seq": r["item_seq"],
                "stock_qty": svc.stock_qty(s, biz, int(r["item_seq"]), r.get("wh_seq"), r.get("pjt_seq"))}
               for r in rows if r.get("item_seq")]
        return {"message": f"{len(out)}건의 현재고를 조회했습니다.", "result": {"rows": out}}

    def action_split(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        """[행 분할](5.7절): 저장된 한 행을 분할 수만큼 같은 원천으로 나눈다. 원래 행의 발주수량은 줄고(응답 `patch`) 나머지는 새 행(응답 `rows`)이다.
        수량은 균등하게 나누고 끝수는 마지막 행에 붙인다(소수 5자리). 저장은 사용자가 한다(납품이 진행된 행은 분할할 수 없다)."""
        s = ctx.session
        if len(rows) != 1:
            raise Conflict("분할할 행을 하나만 고르십시오.")
        r = rows[0]
        if not (r.get("po_seq") and r.get("serl")):
            raise Conflict("저장한 행만 분할할 수 있습니다. 먼저 저장하십시오.")
        old = s.get(PuPoRow, (int(r["po_seq"]), int(r["serl"])))
        if old is None:
            raise NotFound("발주 행이 없습니다. 다시 조회하십시오.")
        forbid_project(s, ctx.user, old.pjt_seq)
        parts = int(params.get("parts") or 0)
        if parts < 2:
            raise Conflict("분할 수는 2 이상이어야 합니다.")
        if pos.delivered_qty(s, old) > 0:
            raise Conflict("납품이 진행된 행은 분할할 수 없습니다.")
        total = Decimal(old.po_qty)
        step = (total / parts).quantize(Decimal("0.00001"), rounding=ROUND_DOWN)
        if step <= 0:
            raise Conflict("분할한 수량이 0이 됩니다. 분할 수를 줄이십시오.")
        po = s.get(PuPo, old.po_seq)
        ex = po.ex_rate if po else Decimal(1)
        mode = dc.krw_mode(s)
        qtys = [step] * (parts - 1) + [total - step * (parts - 1)]
        calcs = [dc.calc_row(qty=q, price=old.price, ex_rate=ex, vat_rate=old.vat_rate, is_vat_incl=bool(old.is_vat_incl), mode=mode)
                 for q in qtys]
        new_rows = []
        for q, c in zip(qtys[1:], calcs[1:]):
            new_rows.append({"_state": "A", **{k: r.get(k) for k in (
                "pjt_seq", "pjt_cd", "pjt_nm", "unit_seq", "unit_cd", "unit_nm", "wbs_key", "item_seq", "item_no", "item_nm", "spec",
                "unit_code", "unit_code_cd", "unit_code_nm", "maker", "due_date", "price", "is_vat_incl", "vat_rate", "wh_seq", "wh_cd",
                "wh_nm", "budget_acct_seq", "appro_no", "from_kind", "from_seq", "from_serl")}, "po_qty": q, **c,
                "orig_due_date": r.get("due_date"), "delv_qty": Decimal(0), "in_qty": Decimal(0)})
        patch = {"po_seq": old.po_seq, "serl": old.serl, "po_qty": qtys[0], **calcs[0]}
        return {"message": f"{parts}개 행으로 나눴습니다. 저장하면 반영됩니다.", "rows": {"items": new_rows},
                "patch": {"sheets": {"items": [patch]}}}
