"""프로젝트자재출고 (호기·WBS 지정) (ERP 02 5.7절 S39, 4.4·6.9·7.10절, 9절) — 머리 + 출고 명세 시트.

- 저장과 같은 트랜잭션에서 행마다 04 `lg.services.record_ledger`를 부른다(입출고종류 `프로젝트출고`, 원천 `PJOUT` + (`out_seq`, `serl`)). 현재고는 그 처리가 줄인다.
  기준단위 수량은 01 `da.services.convert_to_base`로 구하고, 결과의 `is_valued`를 행의 평가대상에 둔다. 행을 지우면 `cancel_ledger`를 부른다(규칙 1).
  출고 단가·금액은 저장 때 비어 있고 06이 결산 때 `pj.services.write_back_out_price`로 채운다(규칙 5).
- 프로젝트 재고에서는 같은 프로젝트(호기가 있으면 같은 호기)의 재고만 쓴다(규칙 2, 04가 지킨다). 창고는 필수, Lot 관리 품목은 LotNo 필수.
- 출고요청에서 넘어온 새 행(`from_kind = 'PJREQ'`)은 출고요청진행상태가 미진행·진행중인 요청만(규칙 3). 저장·행 삭제 때 요청 행의 출고수량과 진행상태를 같은 트랜잭션에서 다시 센다.
- 출고일의 달이 프로젝트마감이거나 품목의 수불마감(자재·제상품)이면 새로 쓰는 것도 고치는 것도 지우는 것도 막는다(규칙 8).
- 출고구분: `프로젝트출고`, `사급출고`(외주처 필수), `매출대상외출고`(S20에서 넘어올 때만, 원천 `PJDELV`). 한 번 저장한 뒤에는 출고구분을 바꿀 수 없다.
  `프로젝트반품`은 S42(2차)다.
- IF-MES-09(규칙 10): 출고구분이 `프로젝트출고`인 출고의 저장(새 행)·행 수정·행 삭제를 같은 트랜잭션에서 대기열에 쌓는다(`interfaces/mes_material_issue.py`).
- 만들지 않은 것: 반품 Jump 둘(2차), 출력 [프로젝트자재출고전표].
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.numbering import next_no
from plant_common.screen import (
    ChangeLog, F, Head, Jump, Screen, ScreenContext, Sheet, apply, check_updated_at, save_rows, screen,
)

from erp.lookups import fill_help

from ...da.models import DaItem
from ...da.services import convert_to_base
from ...lg.models import LgLot
from ...lg.services import cancel_ledger, record_ledger
from .. import matout_services as ms
from .. import services as pj
from ..interfaces import mes_material_issue as mes
from ..models import PjMatOut, PjMatOutRow

SRC_KIND, IO_KIND = "PJOUT", "프로젝트출고"

HEAD = [
    F("out_seq", "출고", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("out_no", "출고번호", key_edit=True),  # 자동 채번. 자동생성이 꺼진 설정에서만 새 문서에 넣는다
    F("out_date", "출고일", "date", required=True, default="today"),
    F("emp_seq", "담당자", "help", help="emp", required=True, default="my_emp", help_ctx=["dept_seq"]),
    F("dept_seq", "담당부서", "help", help="dept", default="my_dept"),
    F("out_kind_cd", "출고구분", "code", major="7011"),
    F("outsrc_cust_seq", "외주처", "help", help="cust"),
    F("note", "특이사항", "textarea", width=6),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
ITEM_COLS = [
    F("out_seq", "출고", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("pjt_seq", "프로젝트", "help", help="pjt", required=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("item_seq", "자재명", "help", help="item", required=True, width=180),
    F("item_no", "자재번호", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=120),
    F("wh_seq", "창고", "help", help="wh", required=True, width=110),
    F("qty_unit_seq", "단위", "help", help="unit", required=True, width=70),
    F("qty", "수량", "qty", required=True, width=90),
    F("base_unit_seq", "기준단위", "help", help="unit", readonly=True, width=70),
    F("base_qty", "기준단위수량", "qty", readonly=True, width=90),
    F("lot_seq", "LotNo", "help", help="lot", help_ctx=["item_seq"], width=130),
    F("unit_seq", "호기품명", "help", help="pj_unit", help_ctx=["pjt_seq"], width=130),
    F("unit_cd", "호기품번", readonly=True, width=120),
    F("wbs_seq", "WBS명", "help", help="pj_wbs", help_ctx=["pjt_seq"], help_map={"wbs_key": "wbs_key"}, width=140),
    F("wbs_key", "WBS", hidden=True),
    F("wo_seq", "작업지시", "int", width=70),
    F("wo_no", "작업지시번호", readonly=True, width=120),
    F("is_valued", "평가대상", "check", readonly=True, width=60),
    F("out_price", "출고단가", "price", readonly=True, amount=True, width=90),
    F("out_amt", "출고금액", "amount", readonly=True, amount=True, width=100),
    F("onhand", "현재고", "qty", readonly=True, width=90),
    F("note", "비고", width=160),
    F("from_kind", "원천", hidden=True, key_edit=True),
    F("from_seq", "원천 키", "int", hidden=True, key_edit=True),
    F("from_serl", "원천 행", "int", hidden=True, key_edit=True),
    F("mes_notice_seq", "통지 순번", "int", hidden=True, readonly=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWPJMatOut")
class MatOutScreen(Screen):
    name = "프로젝트자재출고"
    kind = "입력"
    cond = [F("out_no", "출고번호")]
    head = Head(key=["out_seq"], fields=HEAD)
    sheets = [Sheet(id="items", label="출고 자재", key=["out_seq", "serl"], columns=ITEM_COLS)]
    jumps = [Jump(id="to_stock", label="현재고", target="FrmWLGStock", **{"from": "items"})]
    change_log = ChangeLog(tables=["pj_mat_out", "pj_mat_out_row"], key="out_seq")

    def change_log_check(self, s, user, table: str, key: str) -> None:
        """변경내역도 문서의 행 프로젝트 전부에 권한이 있어야 본다(8.3절)."""
        from plant_common.errors import Forbidden

        try:
            seq = int(str(key).split(",")[0])
        except ValueError:
            raise Forbidden("이 키의 변경내역은 볼 수 없습니다.") from None
        pj.assert_projects_access(s, user, s.scalars(select(PjMatOutRow.pjt_seq).where(PjMatOutRow.out_seq == seq)))

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("out_seq"):
            o = s.get(PjMatOut, int(key["out_seq"]))
        else:
            q = select(PjMatOut).order_by(PjMatOut.out_date.desc(), PjMatOut.out_seq.desc())
            if cond.get("out_no"):
                q = q.where(PjMatOut.out_no == cond["out_no"].strip())
            o = s.scalars(q.limit(1)).first()
        if o is None:
            return {"head": None, "sheets": {"items": {"rows": []}}}
        head = {f.name: getattr(o, f.name, None) for f in HEAD}
        for f, k in (("biz_unit_seq", "biz_unit"), ("emp_seq", "emp"), ("dept_seq", "dept"), ("outsrc_cust_seq", "cust")):
            fill_help(s, [head], f, k)
        q = select(PjMatOutRow).where(PjMatOutRow.out_seq == o.out_seq).order_by(PjMatOutRow.serl)
        if (vis := ms.project_visible(s, ctx.user, PjMatOutRow.pjt_seq)) is not None:
            q = q.where(vis)
        rows = [{c.name: getattr(x, c.name, None) for c in ITEM_COLS} for x in s.scalars(q)]
        ms.decorate_rows(s, rows, biz_unit_seq=o.biz_unit_seq, onhand=True)
        return {"head": head, "sheets": {"items": {"rows": rows}}}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        rows = [dict(r) for r in sheets.get("items", [])]
        if not ctx.auth.can_amount:
            for r in rows:
                r.pop("out_price", None)
                r.pop("out_amt", None)
        is_new = not head.get("out_seq")
        o = PjMatOut() if is_new else s.get(PjMatOut, int(head["out_seq"]))
        if o is None:
            raise NotFound("출고가 없습니다. 다시 조회하십시오.")
        if not is_new:
            self._assert_doc_access(ctx, o)
        check_updated_at(o, head.get("updated_at"))
        old_date, old_kind = (None, None) if is_new else (o.out_date, o.out_kind_cd)
        old_ledger_head = None if is_new else (o.out_date, o.biz_unit_seq, o.dept_seq, o.outsrc_cust_seq)  # 수불 원장에 실리는 머리 값
        apply(o, head, HEAD, is_new=is_new)
        errs = Errors()
        o.out_kind_cd = head.get("out_kind_cd") or old_kind or code("7011", IO_KIND, session=s)
        kind = code_name(o.out_kind_cd)
        if kind not in ms.OUT_KIND_NAMES:
            errs.add("head", None, "out_kind_cd", "프로젝트자재출고에서는 프로젝트출고·매출대상외출고·사급출고만 씁니다(프로젝트반품은 2차).")
        elif old_kind and old_kind != o.out_kind_cd:
            errs.add("head", None, "out_kind_cd", "저장한 출고의 출고구분은 바꿀 수 없습니다.")
        if kind == "사급출고":
            if not o.outsrc_cust_seq:
                errs.add("head", None, "outsrc_cust_seq", "사급출고는 외주처가 필수입니다.")
        else:
            o.outsrc_cust_seq = None
        errs.raise_if_any()
        existing_items = [] if is_new else [x.item_seq for x in s.scalars(select(PjMatOutRow).where(PjMatOutRow.out_seq == o.out_seq))]
        ms.assert_open_dates(s, o.biz_unit_seq, [old_date, o.out_date], existing_items + [r.get("item_seq") for r in rows])  # 규칙 8
        if is_new:
            no = next_no("PJ_OUT", o.out_date, session=s)
            if no is None:  # 자동생성이 꺼진 설정: 사람이 넣은 번호의 중복만 본다
                no = (head.get("out_no") or "").strip()
                if not no:
                    errs.add("head", None, "out_no", "출고번호를 넣으십시오(자동 채번이 꺼져 있습니다).")
                elif s.scalars(select(PjMatOut).where(PjMatOut.out_no == no)).first():
                    errs.add("head", None, "out_no", f"출고번호 {no}가 이미 있습니다.")
            errs.raise_if_any()
            o.out_no = no
            s.add(o)
        s.flush()
        notify = mes.is_project_out(s, o)
        notices: list[dict] = []
        req_keys: set[tuple[int, int]] = set()

        def validate(row: dict, i: int, errs: Errors) -> None:
            self._validate_row(ctx, o, kind, row, i, errs)

        def before_delete(obj: PjMatOutRow, i: int) -> None:
            if notify:
                seq = max(int(obj.mes_notice_seq or 0), mes.last_seq(s, o.out_no, obj.serl)) + 1
                notices.append(mes.notice_row(s, o, obj, mes.KIND_CANCEL, seq))
            cancel_ledger(s, src_kind=SRC_KIND, src_seq=o.out_seq, src_serl=obj.serl)
            if obj.from_kind == ms.FROM_OUTREQ:
                req_keys.add((obj.from_seq, obj.from_serl))

        def after_apply(obj: PjMatOutRow, row: dict, i: int) -> None:
            it = s.get(DaItem, obj.item_seq)
            obj.base_unit_seq = it.base_unit_seq
            obj.base_qty = convert_to_base(s, obj.item_seq, obj.qty_unit_seq, obj.qty)
            obj.wbs_key = row.get("wbs_key") or None
            if not it.is_lot:
                obj.lot_seq = None
            if row["_state"] == "A":
                obj.from_kind = row.get("from_kind") or None
                obj.from_seq = row.get("from_seq") or None
                obj.from_serl = row.get("from_serl") or None
                obj.out_price = obj.out_amt = None

        saved = save_rows(s, PjMatOutRow, rows, parent={"out_seq": o.out_seq}, fields=ITEM_COLS, block="items", validate=validate,
                          before_delete=before_delete, after_apply=after_apply)
        s.flush()
        if old_ledger_head is not None and old_ledger_head != (o.out_date, o.biz_unit_seq, o.dept_seq, o.outsrc_cust_seq):
            # 머리의 출고일·사업단위·부서·외주처가 바뀌면 손대지 않은 행의 수불도 새 값으로 다시 쓰고 MES에 다시 알린다(S39 규칙 1·10)
            done = {x.serl for x in saved}
            saved = list(saved) + [x for x in s.scalars(select(PjMatOutRow).where(PjMatOutRow.out_seq == o.out_seq).order_by(PjMatOutRow.serl))
                                   if x.serl not in done]
        for obj in saved:  # 수불 기록: 새 행은 쓰고, 고친 행은 같은 원천 키로 고쳐 쓴다
            res = record_ledger(
                s, src_kind=SRC_KIND, src_seq=o.out_seq, src_serl=obj.serl, io_kind=IO_KIND, io_date=o.out_date, wh_seq=obj.wh_seq,
                item_seq=obj.item_seq, qty=Decimal(obj.base_qty), biz_unit_seq=o.biz_unit_seq, lot_seq=obj.lot_seq, pjt_seq=obj.pjt_seq,
                unit_seq=obj.unit_seq, wbs_key=obj.wbs_key, wo_seq=obj.wo_seq, dept_seq=o.dept_seq, cust_seq=o.outsrc_cust_seq)
            obj.is_valued = res.is_valued
            if obj.from_kind == ms.FROM_OUTREQ:
                req_keys.add((obj.from_seq, obj.from_serl))
            if notify:
                obj.mes_notice_seq = max(int(obj.mes_notice_seq or 0), mes.last_seq(s, o.out_no, obj.serl)) + 1
                notices.append(mes.notice_row(s, o, obj, mes.KIND_OUT, obj.mes_notice_seq))
        ms.refresh_req_rows(s, req_keys)
        if notify:
            mes.enqueue_issue(s, o, notices)
        return {"key": {"out_seq": o.out_seq}, "message": f"저장했습니다. 출고번호 {o.out_no}"}

    @staticmethod
    def _assert_doc_access(ctx: ScreenContext, o: PjMatOut) -> None:
        """문서에 이미 있는 행의 프로젝트 전부에 권한이 있어야 고치거나 지운다(8.3절)."""
        s = ctx.session
        pj.assert_projects_access(s, ctx.user, s.scalars(select(PjMatOutRow.pjt_seq).where(PjMatOutRow.out_seq == o.out_seq)))

    def _validate_row(self, ctx: ScreenContext, o: PjMatOut, kind: str, row: dict, i: int, errs: Errors) -> None:
        s = ctx.session
        state = row["_state"]
        old = None if state == "A" else s.get(PjMatOutRow, (o.out_seq, row.get("serl")))
        if row.get("qty") is not None and Decimal(row["qty"]) <= 0:
            errs.add("items", i, "qty", "수량은 0보다 커야 합니다.")
        pjt = row.get("pjt_seq")
        if pjt:
            changed = old is None or (old.pjt_seq, old.unit_seq) != (pjt, row.get("unit_seq"))
            # 요청·품의와 달리 실적 문서라 프로젝트마감을 본다(7.10절). 그대로인 행은 완료·중단 프로젝트라도 진행한다(4.2절)
            pj.validate_project_ref(s, int(pjt), unit_seq=row.get("unit_seq"), user=ctx.user, ref_date=o.out_date,
                                    new_input=changed, check_close=True)
        it = s.get(DaItem, row["item_seq"]) if row.get("item_seq") else None
        if it is None:
            errs.add("items", i, "item_seq", "없는 자재입니다.")
        else:
            if (old is None or old.item_seq != it.item_seq) and (why := pj.stopped_item_message(s, it.item_seq)):
                errs.add("items", i, "item_seq", why)
            if it.is_lot:
                lot = s.get(LgLot, int(row["lot_seq"])) if row.get("lot_seq") else None
                if lot is None:
                    errs.add("items", i, "lot_seq", "Lot 관리 품목은 LotNo가 필수입니다.")
                elif lot.item_seq != it.item_seq:
                    errs.add("items", i, "lot_seq", "이 자재의 Lot이 아닙니다.")
            if row.get("qty_unit_seq") and row.get("qty") is not None:
                try:
                    convert_to_base(s, it.item_seq, int(row["qty_unit_seq"]), row["qty"])
                except Invalid as e:
                    errs.add("items", i, "qty_unit_seq", e.message)
        ms.resolve_wbs(s, row, i, errs, "items")
        ms.check_wo(s, row, i, errs, "items")
        fk = row.get("from_kind")
        if state == "A":
            if kind == "매출대상외출고" and fk != ms.FROM_DELIV:
                errs.add("items", i, "from_kind", "매출대상외출고는 프로젝트출고예정내역조회에서 넘어올 때만 쓸 수 있습니다.")
            elif kind != "매출대상외출고" and fk == ms.FROM_DELIV:
                errs.add("items", i, "from_kind", "납품품목에서 넘어온 행은 출고구분이 매출대상외출고여야 합니다.")
            if fk == ms.FROM_OUTREQ:
                ms.check_req_origin(s, row, i, errs, is_new=True)
            elif fk in (ms.FROM_PUIN, ms.FROM_PDIN):
                in_row, _biz, _unit = ms._in_row(s, fk, int(row.get("from_seq") or 0), int(row.get("from_serl") or 0))
                if in_row is None:
                    errs.add("items", i, "from_serl", "원천 입고 행이 없습니다.")
                elif in_row.item_seq != row.get("item_seq") or row.get("pjt_seq") not in (None, in_row.pjt_seq):
                    errs.add("items", i, "item_seq", "입고 행의 프로젝트·자재와 다릅니다.")
            elif fk not in (None, "", ms.FROM_DELIV):
                errs.add("items", i, "from_kind", "원천은 출고요청(PJREQ)·입고 행(PUIN·PDIN)·납품품목(PJDELV)이어야 합니다.")

    # ------------------------------------------------------------ 삭제
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        o = s.get(PjMatOut, int(key["out_seq"]))
        if o is None:
            raise NotFound("출고가 없습니다.")
        self._assert_doc_access(ctx, o)
        rows = list(s.scalars(select(PjMatOutRow).where(PjMatOutRow.out_seq == o.out_seq).order_by(PjMatOutRow.serl)))
        ms.assert_open_dates(s, o.biz_unit_seq, [o.out_date], [x.item_seq for x in rows])
        notify = mes.is_project_out(s, o)
        notices, req_keys = [], set()
        for x in rows:
            if notify:
                seq = max(int(x.mes_notice_seq or 0), mes.last_seq(s, o.out_no, x.serl)) + 1
                notices.append(mes.notice_row(s, o, x, mes.KIND_CANCEL, seq))
            cancel_ledger(s, src_kind=SRC_KIND, src_seq=o.out_seq, src_serl=x.serl)
            if x.from_kind == ms.FROM_OUTREQ:
                req_keys.add((x.from_seq, x.from_serl))
            s.delete(x)
        s.flush()
        if notify:
            mes.enqueue_issue(s, o, notices)  # 머리를 지우기 전에 쌓는다(출고번호·사업단위를 읽는다)
        s.delete(o)
        s.flush()
        ms.refresh_req_rows(s, req_keys)
        return {"message": f"출고 {o.out_no}을(를) 지웠습니다."}

    # ------------------------------------------------------------ Jump
    def jump_to_stock(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        return {"cond": {k: r[k] for k in ("item_seq", "pjt_seq", "wh_seq") if r.get(k)}}
