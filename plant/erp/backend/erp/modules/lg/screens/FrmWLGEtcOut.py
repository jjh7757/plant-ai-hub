"""기타출고입력 (ERP 04 5.6.7절, 6.7절 `lg_etc_inout`·`lg_etc_inout_row`, 7.10·7.11절) — 머리 + 출고 명세 시트.

- 기타출고는 프로젝트에 투입하지 않는 출고, 부적합 폐기, A/S 부품 출고에 쓴다. 입출고구분은 이 화면에서 늘 출고(−1)이고 입출고유형은 6023 기타출고구분이다.
  (기타입고는 2차 화면 `FrmWLGEtcIn`이라 만들지 않는다. 이 화면은 출고 문서만 연다.)
- 저장과 같은 트랜잭션에서 행마다 04 `services.record_ledger`(입출고종류 `기타출고`, 원천 `LGETC` + (`etc_seq`, `serl`))를 부르고 행·문서를 지우면
  `cancel_ledger`를 부른다. 현재고는 그 처리가 줄인다. 수불마감된 달(품목의 마감구분별)은 새로 쓰는 것도 고치는 것도 지우는 것도 막는다(7.10절).
  출고 단가·금액은 저장 때 비어 있고 06이 결산 때 `write_back_prices`로 채운다(6.6절). 금액 열은 읽기 전용이고 금액 권한이 없으면 가려진다.
- 코스트센터: 비우면 사용부서의 코스트센터를 06 `co.services.find_cost_center`로 찾아 넣는다(못 찾으면 비움). 고른 코스트센터는 사용 중이어야 한다.
- 전표번호는 이 화면이 만들지 않는다. 06 결산의 기타입출고전표처리가 `lg.services.set_etc_slip`으로 번호를 되쓴다(칸은 읽기 전용).
- 부적합번호가 있는 행은 저장·삭제 때 부적합의 `scrap_etc_seq`(폐기 기타출고번호)를 같이 맞춘다(`etc_services.link_ncr`, 5.5.5절).
- Jump로 열리는 경우(부적합조회·05 서비스처리)는 상대 화면이 `init`으로 머리 `etc_kind`·시트 `items`(`ncr_seq`·`item_seq`·`lot_seq`·`pjt_seq`·`unit_seq`·`qty`,
  서비스는 `from_kind`=`SLSVC`·`from_seq`·`from_serl`)를 채워 연다. 저장한 출고번호를 05가 돌려받는 것은 05가 `lg_etc_inout_row`의 원천 키로 찾는다.
- 프로젝트가 있는 행은 `pj.validate_project_ref`로 프로젝트·호기·권한을 검사한다(A/S 때문에 완료된 프로젝트도 허용). 조회에서는 권한 없는 프로젝트의 행을 뺀다.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common.errors import Conflict, Errors, NotFound
from plant_common.numbering import next_no
from plant_common.screen import F, Head, Screen, ScreenContext, Sheet, apply, check_updated_at, save_rows, screen

from ....lookups import fill_help
from ...ac.models import AcSlip
from ...da.models import DaItem
from ...pd.req_services import assert_doc_access, doc_visible
from ...pj import services as pj
from .. import etc_services as es
from .. import stock_services as ss
from ..models import LgEtcInout, LgEtcInoutRow
from ..services import cancel_ledger, is_ledger_closed, item_close_kind, record_ledger

IO_KIND = es.IO_KIND_NAME[es.DIR_OUT]

HEAD = [
    F("etc_seq", "기타입출고", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("io_date", "입출고일", "date", required=True, default="today"),
    F("etc_no", "기타입출고번호", key_edit=True),  # 자동 채번. 자동생성이 꺼진 설정에서만 새 문서에 넣는다
    F("io_dir_nm", "입출고구분", readonly=True),
    F("etc_kind", "입출고유형", "code", major="6023", required=True),
    F("use_dept_seq", "사용부서", "help", help="dept", required=True, default="my_dept"),
    F("cc_seq", "코스트센터", "help", help="co_cc"),
    F("emp_seq", "담당자", "help", help="emp", required=True, default="my_emp", help_ctx=["use_dept_seq"]),
    F("slip_no", "전표번호", readonly=True),
    F("remark", "특이사항", "textarea", width=6),
    F("slip_seq", "전표", "int", hidden=True, readonly=True),
    F("io_dir", "입출고방향", "int", hidden=True, readonly=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
ITEM_COLS = [
    F("etc_seq", "기타입출고", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("item_seq", "품명", "help", help="item", required=True, width=180),
    F("item_no", "품번", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=120),
    F("base_unit_nm", "단위", readonly=True, width=60),
    F("qty", "수량", "qty", required=True, width=90),
    F("wh_seq", "창고", "help", help="wh", required=True, width=120),
    F("lot_seq", "LotNo", "help", help="lot", help_ctx=["item_seq"], width=120),
    F("pjt_seq", "프로젝트", "help", help="pjt", width=150),
    F("unit_seq", "호기품명", "help", help="pj_unit", help_ctx=["pjt_seq"], width=130),
    F("amount", "금액", "amount", readonly=True, amount=True, width=100),
    F("ncr_seq", "부적합번호", "help", help="lg_ncr", width=130),
    F("from_no", "원천번호", readonly=True, width=140),
    F("remark", "비고", width=160),
    F("from_kind", "원천", hidden=True, key_edit=True),
    F("from_seq", "원천 키", "int", hidden=True, key_edit=True),
    F("from_serl", "원천 행", "int", hidden=True, key_edit=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWLGEtcOut")
class EtcOutScreen(Screen):
    name = "기타출고입력"
    kind = "입력"
    cond = [F("etc_no", "기타입출고번호")]
    head = Head(key=["etc_seq"], fields=HEAD)
    sheets = [Sheet(id="items", label="기타출고 명세", key=["etc_seq", "serl"], columns=ITEM_COLS)]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("etc_seq"):
            e = s.get(LgEtcInout, int(key["etc_seq"]))
            if e is not None and e.io_dir != es.DIR_OUT:
                raise Conflict("기타입고 문서입니다. 기타입고입력에서 여십시오.")
            if e is not None:  # 02 8.3 권한 없는 프로젝트의 행이 있는 문서는 머리째 막는다
                assert_doc_access(s, ctx.user, LgEtcInoutRow, "etc_seq", e.etc_seq)
        else:
            q = select(LgEtcInout).where(LgEtcInout.io_dir == es.DIR_OUT).order_by(LgEtcInout.io_date.desc(), LgEtcInout.etc_seq.desc())
            if cond.get("etc_no"):
                q = q.where(LgEtcInout.etc_no == str(cond["etc_no"]).strip())
            if (dv := doc_visible(s, ctx.user, LgEtcInout, "etc_seq", LgEtcInoutRow)) is not None:
                q = q.where(dv)
            e = s.scalars(q.limit(1)).first()
        if e is None:
            return {"head": None, "sheets": {"items": {"rows": []}}}
        head = {f.name: getattr(e, f.name, None) for f in HEAD}
        head["io_dir_nm"] = IO_KIND
        slip = s.get(AcSlip, e.slip_seq) if e.slip_seq else None
        head["slip_no"] = slip.slip_no if slip else None
        for f, k in (("biz_unit_seq", "biz_unit"), ("use_dept_seq", "dept"), ("emp_seq", "emp"), ("cc_seq", "co_cc")):
            fill_help(s, [head], f, k)
        q = select(LgEtcInoutRow).where(LgEtcInoutRow.etc_seq == e.etc_seq).order_by(LgEtcInoutRow.serl)
        if (vis := ss.project_visible(s, ctx.user, LgEtcInoutRow.pjt_seq)) is not None:
            q = q.where(vis)
        rows = [{c.name: getattr(x, c.name, None) for c in ITEM_COLS} for x in s.scalars(q)]
        es.decorate_rows(s, rows)
        return {"head": head, "sheets": {"items": {"rows": rows}}}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        rows = [dict(r) for r in sheets.get("items", [])]
        is_new = not head.get("etc_seq")
        e = LgEtcInout() if is_new else es.get_doc(s, int(head["etc_seq"]), es.DIR_OUT)
        if e is None:
            raise NotFound("기타출고가 없습니다. 다시 조회하십시오.")
        if not is_new:
            self._assert_doc_access(ctx, e)
        check_updated_at(e, head.get("updated_at"))
        old = None if is_new else (e.io_date, e.biz_unit_seq, e.use_dept_seq, e.cc_seq)
        apply(e, head, HEAD, is_new=is_new)
        e.io_dir = es.DIR_OUT
        errs = Errors()
        e.cc_seq = es.resolve_cost_center(s, {"cc_seq": head.get("cc_seq", e.cc_seq), "use_dept_seq": e.use_dept_seq}, errs)
        errs.raise_if_any()
        existing = [] if is_new else es.doc_rows(s, e.etc_seq)
        self._assert_open(s, e.biz_unit_seq, [old[0] if old else None, e.io_date], [x.item_seq for x in existing] + [r.get("item_seq") for r in rows])
        if is_new:
            no = next_no("LG_ETC", e.io_date, session=s)
            if no is None:  # 자동생성이 꺼진 설정: 사람이 넣은 번호의 중복만 본다
                no = (head.get("etc_no") or "").strip()
                if not no:
                    errs.add("head", None, "etc_no", "기타입출고번호를 넣으십시오(자동 채번이 꺼져 있습니다).")
                elif s.scalars(select(LgEtcInout).where(LgEtcInout.etc_no == no)).first():
                    errs.add("head", None, "etc_no", f"기타입출고번호 {no}가 이미 있습니다.")
            errs.raise_if_any()
            e.etc_no = no
            s.add(e)
        s.flush()

        def validate(row: dict, i: int, errs: Errors) -> None:
            self._validate_row(ctx, e, row, i, errs)

        def before_delete(obj: LgEtcInoutRow, i: int) -> None:
            cancel_ledger(s, src_kind=es.SRC_KIND, src_seq=e.etc_seq, src_serl=obj.serl)

        def after_apply(obj: LgEtcInoutRow, row: dict, i: int) -> None:
            it = s.get(DaItem, obj.item_seq)
            if not it.is_lot:
                obj.lot_seq = None
            obj.unit_price = obj.amount = None  # 출고 단가·금액은 06이 결산 때 되쓴다
            if row["_state"] == "A":
                obj.from_kind = row.get("from_kind") or None
                obj.from_seq = row.get("from_seq") or None
                obj.from_serl = row.get("from_serl") or None

        saved = save_rows(s, LgEtcInoutRow, rows, parent={"etc_seq": e.etc_seq}, fields=ITEM_COLS, block="items", validate=validate,
                          before_delete=before_delete, after_apply=after_apply)
        s.flush()
        # 머리의 일자·사업단위·사용부서·코스트센터가 바뀌면 안 건드린 행의 원장도 같이 고쳐 쓴다
        head_changed = old is not None and old != (e.io_date, e.biz_unit_seq, e.use_dept_seq, e.cc_seq)
        todo = es.doc_rows(s, e.etc_seq) if head_changed else saved
        for obj in todo:
            if obj not in saved:
                obj.unit_price = obj.amount = None
            record_ledger(
                s, src_kind=es.SRC_KIND, src_seq=e.etc_seq, src_serl=obj.serl, io_kind=IO_KIND, io_date=e.io_date, wh_seq=obj.wh_seq,
                item_seq=obj.item_seq, qty=Decimal(str(obj.qty)), biz_unit_seq=e.biz_unit_seq, lot_seq=obj.lot_seq, pjt_seq=obj.pjt_seq,
                unit_seq=obj.unit_seq, dept_seq=e.use_dept_seq, cc_seq=e.cc_seq, remark=obj.remark)
        ncrs = [x.ncr_seq for x in es.doc_rows(s, e.etc_seq) if x.ncr_seq]
        if len(ncrs) != len(set(ncrs)):  # 한 부적합은 한 행에만 연결된다
            errs.add("items", 0, "ncr_seq", "같은 부적합번호가 이 문서에 두 번 있습니다.")
            errs.raise_if_any()
        es.link_ncr(s, e.etc_seq)
        return {"key": {"etc_seq": e.etc_seq}, "message": f"저장했습니다. 기타입출고번호 {e.etc_no}"}

    @staticmethod
    def _assert_open(s, biz_unit_seq, dates, item_seqs) -> None:
        """입출고일(과 고치기 전 입출고일)의 달이 수불마감이면 막는다(7.10절). 마감구분은 품목의 제상품자재구분으로 정한다."""
        kinds = {item_close_kind(s, i) for i in item_seqs if i}
        for d in {x for x in dates if x}:
            for k in kinds:
                if is_ledger_closed(s, biz_unit_seq=biz_unit_seq, ym=d.strftime("%Y%m"), close_kind=k):
                    raise Conflict(f"{d:%Y-%m}은 {k} 수불이 마감된 달입니다. 그 달 날짜로는 입력·수정·삭제할 수 없습니다.")

    def _validate_row(self, ctx: ScreenContext, e: LgEtcInout, row: dict, i: int, errs: Errors) -> None:
        s = ctx.session
        state = row["_state"]
        old = None if state == "A" else s.get(LgEtcInoutRow, (e.etc_seq, row.get("serl")))
        if row.get("qty") is not None and Decimal(str(row["qty"])) <= 0:
            errs.add("items", i, "qty", "수량은 0보다 커야 합니다.")
        es.check_item_lot(s, row, i, errs)
        if row.get("pjt_seq"):
            changed = old is None or (old.pjt_seq, old.unit_seq) != (row.get("pjt_seq"), row.get("unit_seq"))
            # A/S 부품 출고가 있어 완료된 프로젝트도 쓴다. 기타출고는 실적 화면이 아니라 수불마감이 기간을 막는다(7.10절)
            pj.validate_project_ref(s, int(row["pjt_seq"]), unit_seq=row.get("unit_seq"), user=ctx.user, ref_date=e.io_date,
                                    new_input=changed, allow_done=True)
        elif row.get("unit_seq"):
            errs.add("items", i, "unit_seq", "프로젝트 없이 호기만 지정할 수 없습니다.")
        eff = row if old is None else {**{c: getattr(old, c, None) for c in ("item_seq", "qty", "lot_seq", "pjt_seq", "unit_seq", "ncr_seq")}, **row}
        if eff.get("ncr_seq"):
            es.check_ncr_row(s, ctx.user, e, eff, i, errs)
        if state == "A":
            es.check_origin_row(s, ctx.user, row, i, errs)

    @staticmethod
    def _assert_doc_access(ctx: ScreenContext, e: LgEtcInout) -> None:
        """문서에 이미 있는 행의 프로젝트 전부에 권한이 있어야 고치거나 지운다(02 8.3절). 새 값이 아니라 저장돼 있는 행으로 본다."""
        s = ctx.session
        pj.assert_projects_access(s, ctx.user, [x.pjt_seq for x in es.doc_rows(s, e.etc_seq)])

    # ------------------------------------------------------------ 삭제
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        e = es.get_doc(s, int(key["etc_seq"]), es.DIR_OUT)
        if e is None:
            raise NotFound("기타출고가 없습니다.")
        self._assert_doc_access(ctx, e)
        rows = es.doc_rows(s, e.etc_seq)
        self._assert_open(s, e.biz_unit_seq, [e.io_date], [x.item_seq for x in rows])
        for x in rows:
            cancel_ledger(s, src_kind=es.SRC_KIND, src_seq=e.etc_seq, src_serl=x.serl)
            s.delete(x)
        s.flush()
        es.link_ncr(s, e.etc_seq)
        s.delete(e)
        s.flush()
        return {"message": f"기타출고 {e.etc_no}을(를) 지웠습니다."}

