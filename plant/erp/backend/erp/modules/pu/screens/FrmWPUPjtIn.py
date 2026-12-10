"""프로젝트구매입고입력 (ERP 03 5.13절) — 머리 + 시트 입력 화면.

- 조회: `key`가 있으면 그 입고, 없으면 조건(입고번호)에 맞는 가장 최근 프로젝트 구매입고. 자동입고(납품자동·검사자동)도 같은 구조라 여기서 조회된다.
- 새 문서는 납품품목조회·납품입력의 Jump가 `init`(`in_services.init_in_from_delv`)으로 채워 연다. 저장은 이 화면이 한다.
- 저장(5.13절·7절 규칙):
  * 행의 원천은 납품 행(`PUDELV`)이고 `delv_seq`·`delv_serl`을 남긴다. 프로젝트·호기·WBS·품목·단위·Lot은 납품 행에서 승계한다(7.2절).
    구매거래처는 납품과 같아야 한다. 입고수량 합은 입고 가능 수량(무검사는 납품수량, 미검사는 수입검사 합격수량)을 넘을 수 없다.
  * 입고금액·부가세·금액계·원화 금액은 서버가 다시 계산한다(7.3절). 입고수량·입고단가는 정산 전까지 고칠 수 있다.
  * 저장하면 04 수불 기록 처리(`PUIN`, 구매입고, 프로젝트·호기·Lot, 입고 원화단가·금액)를 부른다. 입고일·창고를 바꾸면 수불도 고쳐 쓴다.
  * 정산된 행(정산 전표 처리 중인 행 포함)은 수정·삭제할 수 없다. 04 수불마감이 된 달이나, 프로젝트 행이면 02 프로젝트마감이 켜진 달의 입고일로는
    저장·수정·삭제할 수 없다(7.4절).
  * 수입검사로 만들어진 입고(검사자동)는 수량을 바꾸거나 지울 수 없다(검사 확정 취소는 2차) — 단가·창고만 고친다. [자체]
  * 저장·삭제 때 같은 트랜잭션에서 납품 행·발주 행의 입고수량과 진행상태를 다시 합산한다(7.1절).
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Errors, Forbidden, NotFound
from plant_common.numbering import next_no
from plant_common.screen import Action, F, Head, Screen, ScreenContext, Sheet, apply, check_updated_at, save_rows, screen  # noqa: F401

from ....lookups import fill_help
from ...pj import services as pj
from .. import doc_common as dc
from .. import in_services as ins
from ..models import PuDelv, PuDelvRow, PuIn, PuInRow
from ..req_services import DOC_PJT, assert_doc_access, doc_visible, fill_item_rows, forbid_project, project_visible

HEAD = [
    F("in_seq", "구매입고", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("in_date", "입고일", "date", required=True, default="today"),
    F("in_no", "입고번호", key_edit=True),  # 자동 채번. 자동생성이 꺼진 설정에서만 새 문서에 넣는다
    F("dept_seq", "입고부서", "help", help="dept", required=True, default="my_dept"),
    F("emp_seq", "입고담당자", "help", help="emp", required=True, default="my_emp", help_ctx=["dept_seq"]),
    F("cust_seq", "구매거래처", "help", help="cust", required=True),
    F("in_out_kind", "내외자구분", "code", major="5003"),
    F("cur_code", "통화", default="KRW"),
    F("ex_rate", "환율", "price", default="1"),
    F("in_kind", "입고구분", "code", major="5012", readonly=True),
    F("remark", "특이사항", "textarea", width=6),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
ITEM_COLS = [
    F("in_seq", "구매입고", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기품명", "help", help="pj_unit", help_ctx=["pjt_seq"], readonly=True, width=130),
    F("unit_cd", "호기품번", readonly=True, width=120, hidden=True),
    F("wbs_key", "WBS", hidden=True, readonly=True),
    F("item_seq", "품명", "help", help="item", required=True, readonly=True, width=180),
    F("item_no", "품번", required=True, readonly=True, width=120),
    F("spec", "규격", readonly=True, width=140),
    F("unit_code", "단위", "help", help="unit", readonly=True, width=80),
    F("in_qty", "입고수량", "qty", required=True, width=100),
    F("in_price", "입고단가", "price", amount=True, width=110),
    F("in_amt", "입고금액", "price", readonly=True, amount=True, width=120),
    F("vat_amt", "부가세", "price", readonly=True, amount=True, width=110),
    F("tot_amt", "금액계", "price", readonly=True, amount=True, width=120),
    F("krw_amt", "원화금액", "amount", readonly=True, amount=True, hidden=True),
    F("krw_vat", "원화부가세", "amount", readonly=True, amount=True, hidden=True),
    F("wh_seq", "창고", "help", help="wh", required=True, width=110),
    F("lot_no", "LotNo", readonly=True, width=130),
    F("heat_no", "용해번호", readonly=True, width=120),
    F("settle_status", "정산여부", "code", major="5008", readonly=True, width=80),
    F("delv_no", "납품번호", readonly=True, width=170),
    F("lot_seq", "Lot", "int", hidden=True, readonly=True),
    F("settle_seq", "정산", "int", hidden=True, readonly=True),
    F("settle_serl", "정산행", "int", hidden=True, readonly=True),
    F("from_kind", "원천", hidden=True, key_edit=True),
    F("from_seq", "원천 키", "int", hidden=True, key_edit=True),
    F("from_serl", "원천 행", "int", hidden=True, key_edit=True),
    F("delv_seq", "납품", "int", hidden=True, key_edit=True),
    F("delv_serl", "납품행", "int", hidden=True, key_edit=True),
    F("locked", "잠김", "check", hidden=True, readonly=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWPUPjtIn")
class PjtInScreen(Screen):
    name = "프로젝트구매입고입력"
    kind = "입력"
    cond = [F("in_seq", "입고번호", "help", help="pu_in")]
    head = Head(key=["in_seq"], fields=HEAD)
    sheets = [Sheet(id="items", label="구매입고 품목", key=["in_seq", "serl"], columns=ITEM_COLS)]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("in_seq"):
            pin = s.get(PuIn, int(key["in_seq"]))
            if pin is not None and pin.doc_kind != DOC_PJT:
                raise Conflict("일반 구매입고는 구매입고입력(2차)에서 봅니다.")
            if pin is not None:
                assert_doc_access(s, ctx.user, PuInRow, "in_seq", pin.in_seq)  # 권한 없는 프로젝트의 행이 든 문서는 머리도 막는다(8.1절)
        else:
            q = select(PuIn).where(PuIn.doc_kind == DOC_PJT).order_by(PuIn.in_date.desc(), PuIn.in_seq.desc())
            if (vis_ := doc_visible(s, ctx.user, PuIn, "in_seq", PuInRow)) is not None:
                q = q.where(vis_)
            if cond.get("in_seq"):
                q = q.where(PuIn.in_seq == cond["in_seq"])
            pin = s.scalars(q.limit(1)).first()
        if pin is None:
            return {"head": None, "sheets": {"items": {"rows": []}}}
        head = {f.name: getattr(pin, f.name, None) for f in HEAD}
        for f, k in (("biz_unit_seq", "biz_unit"), ("dept_seq", "dept"), ("emp_seq", "emp"), ("cust_seq", "cust")):
            fill_help(s, [head], f, k)
        q = select(PuInRow).where(PuInRow.in_seq == pin.in_seq).order_by(PuInRow.serl)
        if (vis := project_visible(s, ctx.user, PuInRow.pjt_seq)) is not None:
            q = q.where(vis)
        objs = list(s.scalars(q))
        rows = [{c.name: getattr(x, c.name, None) for c in ITEM_COLS} for x in objs]
        nos = {d.delv_seq: d.delv_no for d in s.scalars(select(PuDelv).where(PuDelv.delv_seq.in_({x.delv_seq for x in objs if x.delv_seq} or [-1])))}
        for r, x in zip(rows, objs):
            r["delv_no"] = nos.get(x.delv_seq)
            r["locked"] = ins.lock_reason(s, x) is not None
        fill_item_rows(s, rows)
        fill_help(s, rows, "wh_seq", "wh")
        ins.fill_lot(s, rows)
        return {"head": head, "sheets": {"items": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        rows = sheets.get("items", [])
        is_new = not head.get("in_seq")
        pin = PuIn() if is_new else s.get(PuIn, int(head["in_seq"]))
        if pin is None:
            raise NotFound("구매입고가 없습니다. 다시 조회하십시오.")
        old_date = old_biz = None
        if not is_new:
            if pin.doc_kind != DOC_PJT:
                raise Conflict("일반 구매입고는 구매입고입력(2차)에서 고칩니다.")
            assert_doc_access(s, ctx.user, PuInRow, "in_seq", pin.in_seq)  # 기존 문서의 행 전부에 프로젝트 데이터 권한(8.1절)
            check_updated_at(pin, head.get("updated_at"))
            old_date, old_biz = pin.in_date, pin.biz_unit_seq
        self._check_head(s, pin, head, is_new)
        old_head = None if is_new else (pin.cust_seq, (pin.cur_code or "KRW").upper(), Decimal(pin.ex_rate or 1))
        apply(pin, head, HEAD, is_new=is_new)
        pin.cur_code = (pin.cur_code or "KRW").upper()
        if pin.cur_code == "KRW" or pin.ex_rate in (None, 0):
            pin.ex_rate = Decimal(1)
        head_changed = old_head is not None and old_head != (pin.cust_seq, pin.cur_code, Decimal(pin.ex_rate))
        if is_new:
            pin.doc_kind = DOC_PJT
            pin.in_kind = code("5012", "일반", session=s)
            errs = Errors()
            no = next_no("PU_IN", pin.in_date, session=s)
            if no is None:  # 자동생성이 꺼진 설정: 사람이 넣은 번호의 중복만 본다
                no = (head.get("in_no") or "").strip()
                if not no:
                    errs.add("head", None, "in_no", "입고번호를 넣으십시오(자동 채번이 꺼져 있습니다).")
                elif s.scalars(select(PuIn).where(PuIn.in_no == no)).first():
                    errs.add("head", None, "in_no", f"입고번호 {no}가 이미 있습니다.")
            errs.raise_if_any()
            pin.in_no = no
            s.add(pin)
        s.flush()
        if old_date is not None and (old_date != pin.in_date or old_biz != pin.biz_unit_seq):  # 옛 달의 수불을 건드리므로 옛 달도 본다
            ins.check_period(s, old_biz, old_date, s.scalars(select(PuInRow).where(PuInRow.in_seq == pin.in_seq)))

        mode = dc.krw_mode(s)
        delv_keys: set[tuple[int, int]] = set()
        first_row_of: dict[tuple[int, int], int] = {}

        def validate(row: dict, i: int, errs: Errors) -> None:
            self._validate_row(ctx, pin, row, i, errs)
            if row["_state"] == "A" and row.get("from_seq") and row.get("from_serl"):
                first_row_of.setdefault((int(row["from_seq"]), int(row["from_serl"])), i)
            elif row["_state"] == "U" and (o := s.get(PuInRow, (pin.in_seq, row.get("serl")))) is not None and o.delv_seq:
                first_row_of.setdefault((o.delv_seq, o.delv_serl), i)

        def before_delete(obj: PuInRow, i: int) -> None:
            if obj.pjt_seq and not pj.has_project_access(s, obj.pjt_seq, ctx.user):
                raise Forbidden("권한이 없는 프로젝트의 행입니다.")
            if why := ins.lock_reason(s, obj):
                raise Conflict(f"행 {obj.serl}: {why}")
            if obj.from_kind == ins.FROM_INSP:
                raise Conflict(f"행 {obj.serl}: 수입검사로 만들어진 입고는 지울 수 없습니다(검사 확정 취소는 2차).")
            ins.check_period(s, pin.biz_unit_seq, old_date or pin.in_date, [obj])
            ins.cancel_ledger_row(s, obj)
            if obj.delv_seq:
                delv_keys.add((obj.delv_seq, obj.delv_serl))

        def after_apply(obj: PuInRow, row: dict, i: int) -> None:
            if row["_state"] == "A":
                d = s.get(PuDelvRow, (int(row["from_seq"]), int(row["from_serl"])))
                ins.inherit_from_delv(obj, d, s=s)
                obj.from_kind, obj.from_seq, obj.from_serl = ins.FROM_DELV, d.delv_seq, d.serl
                if obj.in_price is None:
                    obj.in_price = d.price
                if not obj.wh_seq:
                    obj.wh_seq = d.wh_seq
            else:
                d = s.get(PuDelvRow, (obj.delv_seq, obj.delv_serl)) if obj.delv_seq else None
            obj.in_price = obj.in_price if obj.in_price is not None else Decimal(0)
            ins.calc_in(s, pin, obj, d, mode=mode)
            if obj.delv_seq:
                delv_keys.add((obj.delv_seq, obj.delv_serl))

        save_rows(s, PuInRow, rows, parent={"in_seq": pin.in_seq}, fields=ITEM_COLS, block="items",
                  validate=validate, before_delete=before_delete, after_apply=after_apply)
        s.flush()
        if head_changed:  # 화면이 보내지 않은 행도 원천 일치를 다시 보고 금액을 다시 계산한다(7.2·7.3절). 수불은 아래에서 모든 행을 다시 쓴다
            self._recheck_all_rows(s, pin, mode)
        all_rows = list(s.scalars(select(PuInRow).where(PuInRow.in_seq == pin.in_seq).order_by(PuInRow.serl)))
        if not all_rows:
            e = Errors()
            e.add("items", None, "item_seq", "입고 품목이 한 행 이상 있어야 합니다.")
            e.raise_if_any()
        self._check_capacity(s, first_row_of)
        ins.check_period(s, pin.biz_unit_seq, pin.in_date, all_rows)
        for r in all_rows:  # 입고일·창고·수량·금액이 바뀌었을 수 있어 문서의 모든 행을 같은 원천 키로 다시 쓴다
            ins.post_ledger(s, pin, r)
        ins.sync_delv_in(s, delv_keys)
        return {"key": {"in_seq": pin.in_seq}, "message": f"저장했습니다. 입고번호 {pin.in_no}"}

    # ---------- 머리 검사 ----------
    def _check_head(self, s, pin: PuIn, head: dict, is_new: bool) -> None:
        errs = Errors()
        cur = (head.get("cur_code") or pin.cur_code or "KRW").strip().upper()
        if len(cur) != 3 or not cur.isalpha():
            errs.add("head", None, "cur_code", "통화는 영문 3자리 코드입니다(예: KRW).")
        ex = head.get("ex_rate", pin.ex_rate)
        if cur != "KRW" and (ex is None or Decimal(ex) <= 0):
            errs.add("head", None, "ex_rate", "외화 입고는 환율을 넣어야 합니다.")
        errs.raise_if_any()
        if not is_new:
            changed = any(f in head and (getattr(pin, f) or None) != (head[f] or None)
                          for f in ("biz_unit_seq", "in_date", "cust_seq", "cur_code", "ex_rate"))
            if changed and any(ins.lock_reason(s, r) for r in s.scalars(select(PuInRow).where(PuInRow.in_seq == pin.in_seq))):
                raise Conflict("정산된 행이 있는 입고는 사업단위·입고일·구매거래처·통화·환율을 바꿀 수 없습니다.")

    @staticmethod
    def _recheck_all_rows(s, pin: PuIn, mode: str) -> None:
        """머리의 구매거래처·통화·환율이 바뀐 입고: 모든 행이 납품의 거래처·통화와 같은지 다시 보고(7.2절), 모든 행의 금액을 다시 계산한다(7.3절)."""
        errs = Errors()
        for x in s.scalars(select(PuInRow).where(PuInRow.in_seq == pin.in_seq).order_by(PuInRow.serl)):
            d = s.get(PuDelvRow, (x.delv_seq, x.delv_serl)) if x.delv_seq else None
            dv = s.get(PuDelv, x.delv_seq) if d is not None else None
            if dv is not None and (dv.cust_seq != pin.cust_seq or (dv.cur_code or "KRW").upper() != pin.cur_code):
                errs.add("head", None, "cust_seq", f"행 {x.serl}: 원천 납품 {dv.delv_no}의 구매거래처·통화와 달라 머리를 바꿀 수 없습니다.")
                continue
            ins.calc_in(s, pin, x, d, mode=mode)
        errs.raise_if_any()
        s.flush()

    # ---------- 행 검사 ----------
    def _validate_row(self, ctx: ScreenContext, pin: PuIn, row: dict, i: int, errs: Errors) -> None:
        s = ctx.session
        qty, price = row.get("in_qty"), row.get("in_price")
        if qty is not None and qty <= 0:
            errs.add("items", i, "in_qty", "입고수량은 0보다 커야 합니다.")
        if price is not None and price < 0:
            errs.add("items", i, "in_price", "입고단가는 0 이상입니다.")
        if row["_state"] == "U":
            old = s.get(PuInRow, (pin.in_seq, row.get("serl")))
            if old is None:
                return
            if old.pjt_seq and not pj.has_project_access(s, old.pjt_seq, ctx.user):
                raise Forbidden("권한이 없는 프로젝트의 행입니다.")
            if why := ins.lock_reason(s, old):
                raise Conflict(f"행 {old.serl}: {why}")
            if old.from_kind == ins.FROM_INSP and qty is not None and Decimal(qty) != Decimal(old.in_qty):
                errs.add("items", i, "in_qty", "수입검사로 만들어진 입고는 수량을 바꿀 수 없습니다(검사 확정 취소는 2차).")
            return
        if row.get("from_kind") != ins.FROM_DELV or not row.get("from_seq") or not row.get("from_serl"):
            errs.add("items", i, "from_kind", "입고 행의 원천은 구매납품(PUDELV)입니다. 납품품목조회에서 넘겨 입력하십시오.")
            return
        d = s.get(PuDelvRow, (row["from_seq"], row["from_serl"]))
        dv = s.get(PuDelv, row["from_seq"]) if d else None
        if d is None or dv is None:
            errs.add("items", i, "from_serl", "원천 구매납품 행이 없습니다.")
            return
        label = f"{dv.delv_no}-{d.serl}"
        if dv.doc_kind != DOC_PJT:
            errs.add("items", i, "from_serl", "일반 구매납품은 프로젝트구매입고로 넘길 수 없습니다.")
        if dv.cust_seq != pin.cust_seq:
            errs.add("items", i, "from_serl", f"{label}: 납품의 구매거래처와 입고의 구매거래처가 다릅니다(같은 거래처끼리만 입고합니다).")
        if (pin.cur_code or "KRW").upper() != (dv.cur_code or "KRW").upper():
            errs.add("items", i, "from_serl", f"{label}: 납품의 통화({dv.cur_code})와 입고의 통화가 다릅니다.")
        if d.pjt_seq:
            pj.validate_project_ref(s, d.pjt_seq, unit_seq=d.unit_seq, user=ctx.user, ref_date=pin.in_date, new_input=False, check_close=True)

    @staticmethod
    def _check_capacity(s, first_row_of: dict[tuple[int, int], int]) -> None:
        """납품 행마다 입고수량 합이 입고 가능 수량(무검사는 납품수량, 미검사는 합격수량)을 넘지 않는가(5.12절 규칙)."""
        errs = Errors()
        uninspected = code("6030", "미검사", session=s)
        for (delv_seq, serl), idx in sorted(first_row_of.items()):
            d = s.get(PuDelvRow, (delv_seq, serl))
            if d is None:
                continue
            base = Decimal(d.pass_qty or 0) if d.insp_kind == uninspected else Decimal(d.delv_qty)
            used = ins.used_qty(s, delv_seq, serl)
            if used > base:
                what = "수입검사 합격수량" if d.insp_kind == uninspected else "납품수량"
                errs.add("items", idx, "in_qty", f"입고수량 합계({dc.fmt_dec(used)})가 {what}({dc.fmt_dec(base)})을(를) 넘습니다.")
        errs.raise_if_any()

    # ---------- 삭제 ----------
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        pin = s.get(PuIn, int(key["in_seq"]))
        if pin is None:
            raise NotFound("구매입고가 없습니다.")
        if pin.doc_kind != DOC_PJT:
            raise Conflict("일반 구매입고는 구매입고입력(2차)에서 지웁니다.")
        rows = list(s.scalars(select(PuInRow).where(PuInRow.in_seq == pin.in_seq)))
        for x in rows:
            if x.pjt_seq and not pj.has_project_access(s, x.pjt_seq, ctx.user):
                raise Forbidden("권한이 없는 프로젝트의 행이 있어 지울 수 없습니다.")
            if why := ins.lock_reason(s, x):
                raise Conflict(f"행 {x.serl}: {why}")
            if x.from_kind == ins.FROM_INSP:
                raise Conflict(f"행 {x.serl}: 수입검사로 만들어진 입고는 지울 수 없습니다(검사 확정 취소는 2차).")
        ins.check_period(s, pin.biz_unit_seq, pin.in_date, rows)
        keys = {(x.delv_seq, x.delv_serl) for x in rows if x.delv_seq}
        for x in rows:
            ins.cancel_ledger_row(s, x)
            s.delete(x)
        s.flush()
        s.delete(pin)
        s.flush()
        ins.sync_delv_in(s, keys)
        return {"message": f"구매입고 {pin.in_no}을(를) 지웠습니다."}
