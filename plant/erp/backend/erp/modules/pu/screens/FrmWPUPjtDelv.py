"""프로젝트구매납품입력 (ERP 03 5.11절) — 머리 + 시트 입력 화면.

- 조회: `key`가 있으면 그 납품, 없으면 조건(납품번호)에 맞는 가장 최근 프로젝트 구매납품. LotNo·용해번호·자재성적서번호는 04 `lg_lot`에서 읽는다.
  권한 없는 프로젝트의 행은 뺀다(8.1절).
- 새 문서는 발주 화면의 Jump가 `init`(`po_services.init_delv_from_po`)으로 채워 연다. 저장은 이 화면이 한다.
- 저장(5.11절·7절 규칙):
  * 행의 원천은 발주 행(`PUPO`)이다. 프로젝트·호기·WBS·품목·단위는 발주 행에서 승계한다(7.2절). 구매거래처·내외자구분·통화는 발주와 같아야 한다.
    중단된 발주 행은 넘길 수 없다. 프로젝트 행은 1.6절의 검사(진행 중 건의 다음 단계라 `new_input=False`).
  * 납품수량은 발주 행 미납수량 × (1 + `PU_OVER_DELV_RATE`)를 넘을 수 없다.
  * 검사구분의 기본값은 품목의 수입검사여부다(무검사·미검사만).
  * Lot 관리 품목은 LotNo가 필수이고 04의 Lot 등록 처리를 불러 `lot_seq`를 남긴다. 미검사 행은 04의 검사의뢰 생성 처리를 부른다.
  * 무검사 행이고 `PU_AUTO_IN_NOINSP`가 켜져 있으면 같은 문서 안에서 구매입고(납품자동)를 만든다(입고일 = 납품일, 수불 포함).
  * 입고나 검사의뢰가 만들어진 행은 수정할 수 없다(5.11절 문구). 입고가 만들어진 행은 지울 수도 없다. 검사의뢰만 있는 행(문서)은 지울 수 있다:
    04의 검사의뢰 취소 처리로 의뢰를 지우고, 검사가 시작된 의뢰면 그 사유로 막는다.
  * 저장·삭제 때 같은 트랜잭션에서 발주 행의 납품수량·진행상태를 다시 합산한다(7.1절).
- 처리: [Lot분할](한 행을 분할 수만큼 같은 발주 원천의 행으로 나눈다). Jump [프로젝트구매입고입력].
- 만들지 않은 것: [구매납품전표](출력).
"""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Errors, Forbidden, NotFound
from plant_common.numbering import next_no
from plant_common.screen import (
    Action, F, Head, Jump, Screen, ScreenContext, Sheet, apply, check_updated_at, save_rows, screen,
)

from ....lookups import fill_help
from ...da.models import DaItem
from ...lg.models import LgLot
from ...pj import services as pj
from ...pj.models import PjWbs
from .. import delv_services as dsv
from .. import doc_common as dc
from .. import in_services as ins
from .. import po_services as pos
from ..models import PuDelv, PuDelvRow, PuPo, PuPoRow
from ..req_services import DOC_PJT, assert_doc_access, doc_visible, fill_item_rows, forbid_project, project_visible

HEAD = [
    F("delv_seq", "구매납품", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("delv_date", "납품일", "date", required=True, default="today"),
    F("delv_no", "납품번호", key_edit=True),  # 자동 채번. 자동생성이 꺼진 설정에서만 새 문서에 넣는다
    F("dept_seq", "납품부서", "help", help="dept", required=True, default="my_dept"),
    F("emp_seq", "납품담당자", "help", help="emp", required=True, default="my_emp", help_ctx=["dept_seq"]),
    F("cust_seq", "구매거래처", "help", help="cust", required=True),
    F("in_out_kind", "내외자구분", "code", major="5003", required=True),
    F("cur_code", "통화", required=True, default="KRW"),
    F("ex_rate", "환율", "price", required=True, default="1"),
    F("remark", "특이사항", "textarea", width=6),
    F("amt_sum", "금액계", "price", readonly=True, amount=True),
    F("vat_sum", "부가세계", "price", readonly=True, amount=True),
    F("tot_sum", "금액총계", "price", readonly=True, amount=True),
    F("krw_amt_sum", "원화금액계", "amount", readonly=True, amount=True),
    F("krw_vat_sum", "원화부가세계", "amount", readonly=True, amount=True),
    F("krw_tot_sum", "원화금액총계", "amount", readonly=True, amount=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
ITEM_COLS = [
    F("delv_seq", "구매납품", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기품명", "help", help="pj_unit", help_ctx=["pjt_seq"], readonly=True, width=130),
    F("unit_cd", "호기품번", readonly=True, width=120, hidden=True),
    F("wbs_key", "WBS", hidden=True, readonly=True),
    F("item_seq", "품명", "help", help="item", required=True, readonly=True, width=180),
    F("item_no", "품번", required=True, readonly=True, width=120),
    F("spec", "규격", readonly=True, width=140),
    F("unit_code", "단위", "help", help="unit", required=True, readonly=True, width=80),
    F("maker", "제조사", width=110),
    F("delv_qty", "납품수량", "qty", required=True, width=100),
    F("price", "단가", "price", amount=True, width=110),
    F("amt", "금액", "price", readonly=True, amount=True, width=120),
    F("is_vat_incl", "부가세포함여부", "check"),
    F("vat_rate", "부가세율", "rate", width=70, default="10"),
    F("vat_amt", "부가세", "price", readonly=True, amount=True, width=110),
    F("tot_amt", "금액계", "price", readonly=True, amount=True, width=120),
    F("krw_amt", "원화금액", "amount", readonly=True, amount=True, hidden=True),
    F("krw_vat", "원화부가세", "amount", readonly=True, amount=True, hidden=True),
    F("wh_seq", "창고", "help", help="wh", required=True, width=110),
    F("evid_code", "증빙", "code", major="3007", width=120),
    F("lot_no", "LotNo", width=130),
    F("heat_no", "용해번호", width=120),
    F("mill_cert_no", "자재성적서번호", width=140),
    F("insp_kind", "검사구분", "code", major="6030", width=80),
    F("in_progress", "입고진행상태", "code", major="5007", readonly=True, width=90),
    F("po_no", "발주번호", readonly=True, width=170),
    F("remark", "비고", width=140),
    F("lot_seq", "Lot", "int", hidden=True, readonly=True),
    F("split_from_serl", "분할전행", "int", hidden=True, readonly=True),
    F("insp_req_seq", "검사의뢰", "int", hidden=True, readonly=True),
    F("in_qty", "입고수량", "qty", hidden=True, readonly=True),
    F("pass_qty", "합격수량", "qty", hidden=True, readonly=True),
    F("fail_qty", "불합격수량", "qty", hidden=True, readonly=True),
    F("from_kind", "원천", hidden=True, key_edit=True),
    F("from_seq", "원천 키", "int", hidden=True, key_edit=True),
    F("from_serl", "원천 행", "int", hidden=True, key_edit=True),
    F("locked", "잠김", "check", hidden=True, readonly=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
FROM_PO = "PUPO"
SPLIT_COPY = ("pjt_seq", "pjt_cd", "pjt_nm", "unit_seq", "unit_cd", "unit_nm", "wbs_key", "item_seq", "item_no", "item_nm", "spec",
              "unit_code", "unit_code_cd", "unit_code_nm", "maker", "price", "is_vat_incl", "vat_rate", "wh_seq", "wh_cd", "wh_nm",
              "evid_code", "insp_kind", "po_no", "remark", "from_kind", "from_seq", "from_serl")


@screen("FrmWPUPjtDelv")
class PjtDelvScreen(Screen):
    name = "프로젝트구매납품입력"
    kind = "입력"
    cond = [F("delv_seq", "납품번호", "help", help="pu_delv")]
    head = Head(key=["delv_seq"], fields=HEAD)
    sheets = [Sheet(id="items", label="구매납품 품목", key=["delv_seq", "serl"], columns=ITEM_COLS)]
    jumps = [Jump(id="to_in", label="프로젝트구매입고입력", target="FrmWPUPjtIn", **{"from": "items"})]
    actions = [Action(id="lot_split", label="Lot분할", need="rw", scope="rows", send=["head"],
                      params=[F("parts", "분할 수", "int", required=True, default="2")])]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("delv_seq"):
            dv = s.get(PuDelv, int(key["delv_seq"]))
            if dv is not None and dv.doc_kind != DOC_PJT:
                raise Conflict("일반 구매납품은 구매납품입력(2차)에서 봅니다.")
            if dv is not None:
                assert_doc_access(s, ctx.user, PuDelvRow, "delv_seq", dv.delv_seq)  # 권한 없는 프로젝트의 행이 든 문서는 머리도 막는다(8.1절)
        else:
            q = select(PuDelv).where(PuDelv.doc_kind == DOC_PJT).order_by(PuDelv.delv_date.desc(), PuDelv.delv_seq.desc())
            if (vis_ := doc_visible(s, ctx.user, PuDelv, "delv_seq", PuDelvRow)) is not None:
                q = q.where(vis_)
            if cond.get("delv_seq"):
                q = q.where(PuDelv.delv_seq == cond["delv_seq"])
            dv = s.scalars(q.limit(1)).first()
        if dv is None:
            return {"head": None, "sheets": {"items": {"rows": []}}}
        head = {f.name: getattr(dv, f.name, None) for f in HEAD}
        for f, k in (("biz_unit_seq", "biz_unit"), ("dept_seq", "dept"), ("emp_seq", "emp"), ("cust_seq", "cust")):
            fill_help(s, [head], f, k)
        q = select(PuDelvRow).where(PuDelvRow.delv_seq == dv.delv_seq).order_by(PuDelvRow.serl)
        if (vis := project_visible(s, ctx.user, PuDelvRow.pjt_seq)) is not None:
            q = q.where(vis)
        objs = list(s.scalars(q))
        rows = [{c.name: getattr(x, c.name, None) for c in ITEM_COLS} for x in objs]
        lots = {lt.lot_seq: lt for lt in s.scalars(select(LgLot).where(LgLot.lot_seq.in_({x.lot_seq for x in objs if x.lot_seq} or [-1])))}
        po_nos = {p.po_seq: p.po_no for p in s.scalars(select(PuPo).where(PuPo.po_seq.in_(
            {x.from_seq for x in objs if x.from_kind == FROM_PO} or [-1])))}
        for r, x in zip(rows, objs):
            lt = lots.get(x.lot_seq)
            r["lot_no"], r["heat_no"], r["mill_cert_no"] = (lt.lot_no, lt.heat_no, lt.mill_cert_no) if lt else (None, None, None)
            r["po_no"] = po_nos.get(x.from_seq) if x.from_kind == FROM_PO else None
            r["locked"] = dsv.row_lock_reason(s, x) is not None
        fill_item_rows(s, rows)
        fill_help(s, rows, "wh_seq", "wh")
        return {"head": head, "sheets": {"items": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        rows = sheets.get("items", [])
        is_new = not head.get("delv_seq")
        dv = PuDelv() if is_new else s.get(PuDelv, int(head["delv_seq"]))
        if dv is None:
            raise NotFound("구매납품이 없습니다. 다시 조회하십시오.")
        if not is_new:
            if dv.doc_kind != DOC_PJT:
                raise Conflict("일반 구매납품은 구매납품입력(2차)에서 고칩니다.")
            assert_doc_access(s, ctx.user, PuDelvRow, "delv_seq", dv.delv_seq)  # 기존 문서의 행 전부에 프로젝트 데이터 권한(8.1절)
            check_updated_at(dv, head.get("updated_at"))
        self._check_head(s, dv, head, is_new)
        old_head = None if is_new else (dv.cust_seq, dv.in_out_kind, (dv.cur_code or "").upper(), Decimal(dv.ex_rate or 1))
        apply(dv, head, HEAD, is_new=is_new)
        dv.cur_code = (dv.cur_code or "").upper()
        if dv.cur_code == "KRW" or dv.ex_rate in (None, 0):
            dv.ex_rate = Decimal(1)
        head_changed = old_head is not None and old_head != (dv.cust_seq, dv.in_out_kind, dv.cur_code, Decimal(dv.ex_rate))
        if is_new:
            dv.doc_kind = DOC_PJT
            errs = Errors()
            no = next_no("PU_DELV", dv.delv_date, session=s)
            if no is None:  # 자동생성이 꺼진 설정: 사람이 넣은 번호의 중복만 본다
                no = (head.get("delv_no") or "").strip()
                if not no:
                    errs.add("head", None, "delv_no", "납품번호를 넣으십시오(자동 채번이 꺼져 있습니다).")
                elif s.scalars(select(PuDelv).where(PuDelv.delv_no == no)).first():
                    errs.add("head", None, "delv_no", f"납품번호 {no}가 이미 있습니다.")
            errs.raise_if_any()
            dv.delv_no = no
            s.add(dv)
        s.flush()

        mode = dc.krw_mode(s)
        po_keys: set[tuple[int, int]] = set()  # 발주 행 합산을 다시 할 키(저장·삭제한 행의 원천)
        first_row_of: dict[tuple[int, int], int] = {}
        touched: list[tuple[PuDelvRow, int]] = []

        def validate(row: dict, i: int, errs: Errors) -> None:
            self._validate_row(ctx, dv, row, i, errs)
            if row["_state"] == "A" and row.get("from_kind") == FROM_PO and row.get("from_seq") and row.get("from_serl"):
                first_row_of.setdefault((int(row["from_seq"]), int(row["from_serl"])), i)
            elif row["_state"] == "U" and (o := s.get(PuDelvRow, (dv.delv_seq, row.get("serl")))) is not None and o.from_seq:
                first_row_of.setdefault((o.from_seq, o.from_serl), i)

        def before_delete(obj: PuDelvRow, i: int) -> None:
            if obj.pjt_seq and not pj.has_project_access(s, obj.pjt_seq, ctx.user):
                raise Forbidden("권한이 없는 프로젝트의 행입니다.")
            if why := dsv.row_lock_reason(s, obj, for_delete=True):
                raise Conflict(f"행 {obj.serl}: {why}")
            dsv.cancel_row_insp(s, obj)  # 검사가 시작되지 않은 수입검사 의뢰는 지우고, 시작됐으면 Conflict
            if obj.from_kind == FROM_PO:
                po_keys.add((obj.from_seq, obj.from_serl))

        def after_apply(obj: PuDelvRow, row: dict, i: int) -> None:
            if row["_state"] == "A":
                obj.from_kind = FROM_PO
                obj.from_seq, obj.from_serl = int(row["from_seq"]), int(row["from_serl"])
                pr = s.get(PuPoRow, (obj.from_seq, obj.from_serl))
                obj.pjt_seq, obj.unit_seq, obj.wbs_key, obj.item_seq = pr.pjt_seq, pr.unit_seq, pr.wbs_key, pr.item_seq  # 7.2절 승계
                obj.unit_code = pr.unit_code
                obj.in_qty = obj.pass_qty = obj.fail_qty = Decimal(0)
                obj.in_progress = code("5007", "미입고", session=s)
                obj.split_from_serl = row.get("split_from_serl") or None
            if obj.from_kind == FROM_PO:
                po_keys.add((obj.from_seq, obj.from_serl))
            obj.price = obj.price if obj.price is not None else Decimal(0)
            obj.vat_rate = obj.vat_rate if obj.vat_rate is not None else Decimal(0)
            obj.is_vat_incl = bool(obj.is_vat_incl)
            obj.insp_kind = row.get("insp_kind") or dsv.default_insp_kind(s, obj.item_seq)
            for k, v in dc.calc_row(qty=obj.delv_qty, price=obj.price, ex_rate=dv.ex_rate, vat_rate=obj.vat_rate,
                                    is_vat_incl=obj.is_vat_incl, mode=mode).items():
                setattr(obj, k, v)
            dsv.register_row_lot(s, dv, obj, lot_no=row.get("lot_no"), heat_no=row.get("heat_no"),
                                 mill_cert_no=row.get("mill_cert_no"), row_index=i)
            touched.append((obj, i))

        save_rows(s, PuDelvRow, rows, parent={"delv_seq": dv.delv_seq}, fields=ITEM_COLS, block="items",
                  validate=validate, before_delete=before_delete, after_apply=after_apply)
        s.flush()
        if head_changed:  # 화면이 보내지 않은 행도 원천 일치를 다시 보고 금액을 다시 계산한다(7.2·7.3절)
            self._recheck_all_rows(s, dv, mode)
        all_rows = list(s.scalars(select(PuDelvRow).where(PuDelvRow.delv_seq == dv.delv_seq).order_by(PuDelvRow.serl)))
        if not all_rows:
            e = Errors()
            e.add("items", None, "item_seq", "납품 품목이 한 행 이상 있어야 합니다.")
            e.raise_if_any()
        dsv.check_over_delivery(s, dv.delv_seq, {k: v for k, v in first_row_of.items() if k in po_keys})
        for k, v in dc.head_sums(all_rows).items():
            setattr(dv, k, v)
        for obj, _ in touched:  # 미검사 행은 검사의뢰(04)
            dsv.request_inspection(s, dv, obj)
        s.flush()
        auto = dsv.auto_in(s, dv, [o for o, _ in touched], ctx.user)  # 무검사 + 자동입고
        pos.sync_po_progress(s, po_keys)
        return {"key": {"delv_seq": dv.delv_seq},
                "message": f"저장했습니다. 납품번호 {dv.delv_no}" + (f" (입고 {auto}건을 자동으로 만들었습니다)" if auto else "")}

    # ---------- 머리 검사 ----------
    def _check_head(self, s, dv: PuDelv, head: dict, is_new: bool) -> None:
        errs = Errors()
        cur = (head.get("cur_code") or dv.cur_code or "").strip().upper()
        if cur and (len(cur) != 3 or not cur.isalpha()):
            errs.add("head", None, "cur_code", "통화는 영문 3자리 코드입니다(예: KRW).")
        ex = head.get("ex_rate", dv.ex_rate)
        if cur and cur != "KRW" and (ex is None or Decimal(ex) <= 0):
            errs.add("head", None, "ex_rate", "외화 납품은 환율을 넣어야 합니다.")
        errs.raise_if_any()
        if not is_new:
            changed = any(f in head and (getattr(dv, f) or None) != (head[f] or None)
                          for f in ("biz_unit_seq", "cust_seq", "in_out_kind", "cur_code", "ex_rate"))
            if changed and any(dsv.row_lock_reason(s, r) for r in s.scalars(select(PuDelvRow).where(PuDelvRow.delv_seq == dv.delv_seq))):
                raise Conflict("입고나 검사의뢰가 만들어진 납품은 사업단위·구매거래처·내외자구분·통화·환율을 바꿀 수 없습니다.")

    @staticmethod
    def _recheck_all_rows(s, dv: PuDelv, mode: str) -> None:
        """머리의 구매거래처·내외자구분·통화·환율이 바뀐 납품: 모든 행이 발주의 거래처·내외자구분·통화와 같은지 다시 보고(7.2절),
        모든 행의 금액을 새 환율로 다시 계산한다(7.3절)."""
        errs = Errors()
        for x in s.scalars(select(PuDelvRow).where(PuDelvRow.delv_seq == dv.delv_seq).order_by(PuDelvRow.serl)):
            po = s.get(PuPo, x.from_seq) if x.from_kind == FROM_PO and x.from_seq else None
            if po is not None and (po.cust_seq, po.in_out_kind, po.cur_code) != (dv.cust_seq, dv.in_out_kind, dv.cur_code):
                errs.add("head", None, "cust_seq", f"행 {x.serl}: 원천 발주 {po.po_no}의 구매거래처·내외자구분·통화와 달라 머리를 바꿀 수 없습니다.")
                continue
            for k, v in dc.calc_row(qty=x.delv_qty, price=x.price or 0, ex_rate=dv.ex_rate, vat_rate=x.vat_rate or 0,
                                    is_vat_incl=bool(x.is_vat_incl), mode=mode).items():
                setattr(x, k, v)
        errs.raise_if_any()
        s.flush()

    # ---------- 행 검사 ----------
    def _validate_row(self, ctx: ScreenContext, dv: PuDelv, row: dict, i: int, errs: Errors) -> None:
        s = ctx.session
        state = row["_state"]
        qty = row.get("delv_qty")
        if qty is not None and qty <= 0:
            errs.add("items", i, "delv_qty", "납품수량은 0보다 커야 합니다.")
        price = row.get("price")
        if price is not None and price < 0:
            errs.add("items", i, "price", "단가는 0 이상입니다.")
        vr = row.get("vat_rate")
        if vr is not None and not (0 <= vr <= 100):
            errs.add("items", i, "vat_rate", "부가세율은 0~100입니다.")
        dsv.check_insp_kind(s, row.get("insp_kind"), i, errs)
        item_seq = None
        if state == "U":
            old = s.get(PuDelvRow, (dv.delv_seq, row.get("serl")))
            if old is not None:
                if old.pjt_seq and not pj.has_project_access(s, old.pjt_seq, ctx.user):
                    raise Forbidden("권한이 없는 프로젝트의 행입니다.")
                if why := dsv.row_lock_reason(s, old):
                    raise Conflict(f"행 {old.serl}: {why}")
                item_seq = old.item_seq
        else:
            origin = self._validate_origin(ctx, dv, row, i, errs)
            item_seq = origin.item_seq if origin is not None else None
        if item_seq is not None:  # Lot 관리 품목은 LotNo 필수(5.11절)
            it = s.get(DaItem, item_seq)
            if it is not None and it.is_lot and not (row.get("lot_no") or "").strip():
                errs.add("items", i, "lot_no", "Lot 관리 품목은 LotNo를 넣어야 합니다.")

    @staticmethod
    def _validate_origin(ctx: ScreenContext, dv: PuDelv, row: dict, i: int, errs: Errors) -> PuPoRow | None:
        s = ctx.session
        if row.get("from_kind") != FROM_PO:
            errs.add("items", i, "from_kind", "납품 행의 원천은 구매발주(PUPO)입니다. 발주품목조회에서 넘겨 입력하십시오.")
            return None
        pr = s.get(PuPoRow, (row.get("from_seq"), row.get("from_serl")))
        po = s.get(PuPo, row.get("from_seq")) if pr else None
        if pr is None or po is None:
            errs.add("items", i, "from_serl", "원천 구매발주 행이 없습니다.")
            return None
        label = f"{po.po_no}-{pr.serl}"
        if po.doc_kind != DOC_PJT:
            errs.add("items", i, "from_serl", "일반 구매발주는 프로젝트구매납품으로 넘길 수 없습니다.")
            return None
        if pr.is_stopped:
            errs.add("items", i, "from_serl", f"{label}: 중단된 발주 행은 납품할 수 없습니다.")
        if po.cust_seq != dv.cust_seq:
            errs.add("items", i, "from_serl", f"{label}: 발주의 구매거래처와 납품의 구매거래처가 다릅니다(같은 거래처끼리만 납품합니다).")
        elif (po.in_out_kind, po.cur_code) != (dv.in_out_kind, dv.cur_code):
            errs.add("items", i, "from_serl", f"{label}: 발주의 내외자구분·통화가 납품 머리와 다릅니다.")
        if pr.pjt_seq:
            pj.validate_project_ref(s, pr.pjt_seq, unit_seq=pr.unit_seq, user=ctx.user, new_input=False)
            if pr.wbs_key and s.scalars(select(PjWbs.wbs_seq).where(PjWbs.pjt_seq == pr.pjt_seq, PjWbs.wbs_key == pr.wbs_key)).first() is None:
                errs.add("items", i, "wbs_key", "이 프로젝트의 WBS가 아닙니다.")
        return pr

    # ---------- 삭제 ----------
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        dv = s.get(PuDelv, int(key["delv_seq"]))
        if dv is None:
            raise NotFound("구매납품이 없습니다.")
        if dv.doc_kind != DOC_PJT:
            raise Conflict("일반 구매납품은 구매납품입력(2차)에서 지웁니다.")
        rows = list(s.scalars(select(PuDelvRow).where(PuDelvRow.delv_seq == dv.delv_seq)))
        for x in rows:
            if x.pjt_seq and not pj.has_project_access(s, x.pjt_seq, ctx.user):
                raise Forbidden("권한이 없는 프로젝트의 행이 있어 지울 수 없습니다.")
            if why := dsv.row_lock_reason(s, x, for_delete=True):
                raise Conflict(f"행 {x.serl}: {why}")
        keys = {(x.from_seq, x.from_serl) for x in rows if x.from_kind == FROM_PO}
        for x in rows:
            dsv.cancel_row_insp(s, x)  # 검사가 시작된 의뢰가 있으면 Conflict로 문서 삭제 전체가 롤백된다
            s.delete(x)
        s.flush()
        s.delete(dv)
        s.flush()
        pos.sync_po_progress(s, keys)
        return {"message": f"구매납품 {dv.delv_no}을(를) 지웠습니다."}

    # ---------- Jump ----------
    def jump_to_in(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        keys = [(int(x["delv_seq"]), int(x["serl"])) for x in rows if x.get("delv_seq") and x.get("serl")]
        if not keys:
            raise Conflict("입고로 넘길 행을 먼저 저장하고 고르십시오.")
        return {"init": ins.init_in_from_delv(ctx.session, ctx.user, keys)}

    # ---------- 처리 ----------
    def action_lot_split(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        """[Lot분할](5.11절): 한 행을 분할 수만큼 같은 발주 원천의 행으로 나눈다. 원래 행의 납품수량은 줄고(응답 `patch`) 나머지는 새 행(응답 `rows`)이다.
        수량은 균등하게 나누고 끝수는 마지막 행에 붙인다(소수 5자리). 용해번호·LotNo는 사람이 행마다 넣는다. 저장은 사용자가 한다.
        저장한 행이면 새 행의 `split_from_serl`에 나뉘기 전 행 번호가 남는다."""
        s = ctx.session
        if len(rows) != 1:
            raise Conflict("나눌 행을 하나만 고르십시오.")
        r = rows[0]
        parts = int(params.get("parts") or 0)
        if parts < 2:
            raise Conflict("분할 수는 2 이상이어야 합니다.")
        serl = r.get("serl")
        old = s.get(PuDelvRow, (int(r["delv_seq"]), int(serl))) if r.get("delv_seq") and serl else None
        if old is not None:
            forbid_project(s, ctx.user, old.pjt_seq)
            if why := dsv.row_lock_reason(s, old):
                raise Conflict(why)
        total = Decimal(r.get("delv_qty") or 0)
        step = (total / parts).quantize(Decimal("0.00001"), rounding=ROUND_DOWN)
        if step <= 0:
            raise Conflict("분할한 수량이 0이 됩니다. 분할 수를 줄이십시오.")
        h = dict(getattr(ctx, "head", None) or {})
        ex = Decimal(1) if (h.get("cur_code") or "KRW").upper() == "KRW" else (h.get("ex_rate") or Decimal(1))
        mode = dc.krw_mode(s)
        qtys = [step] * (parts - 1) + [total - step * (parts - 1)]
        calcs = [dc.calc_row(qty=q, price=r.get("price") or 0, ex_rate=ex, vat_rate=r.get("vat_rate") or 0,
                             is_vat_incl=bool(r.get("is_vat_incl")), mode=mode) for q in qtys]
        new_rows = [{"_state": "A", **{k: r.get(k) for k in SPLIT_COPY}, "delv_qty": q, **c, "split_from_serl": serl}
                    for q, c in zip(qtys[1:], calcs[1:])]
        patch = {"delv_qty": qtys[0], **calcs[0]}
        if old is not None:
            patch.update({"delv_seq": old.delv_seq, "serl": old.serl})
        elif r.get("_rid"):
            patch["_rid"] = r["_rid"]
        return {"message": f"{parts}개 행으로 나눴습니다. LotNo·용해번호를 행마다 넣고 저장하십시오.", "rows": {"items": new_rows},
                "patch": {"sheets": {"items": [patch]}}}
