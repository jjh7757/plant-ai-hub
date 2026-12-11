"""프로젝트구매품의입력 (ERP 03 5.5절) — 머리 + 시트 입력 화면, 결재 연동 문서 `ApprovalReqPMS`((PMS)구매품의).

- 조회: `key`가 있으면 그 품의, 없으면 조건(품의번호)에 맞는 가장 최근 프로젝트 구매품의. 현재고는 04의 현재고(`lg_stock`)에서 읽는다.
- 저장(5.5절·7절 규칙):
  * 요청 행에서 온 행은 프로젝트·호기·WBS·품목·예산과목을 요청에서 승계하고, 품의수량은 요청의 미품의수량을 넘을 수 없다. 요청은
    확정된 요청의 작성 행이어야 한다(5.4절). 그 행에 대한 품의 합계가 요청수량을 넘으면 저장하지 않는다(7.2절).
  * 금액·부가세·원화금액과 머리의 금액정보는 서버가 다시 계산한다(7.3절, `PU_KRW_ROUND`). 단가는 비어 있어도 저장한다(사람이 넣는다).
  * 예산과목이 비어 있으면 `PU_BUDGET_ACCT_PU`를 넣는다. `PU_BUDGET_CTRL`이 켜져 있으면 저장 때 7.8절 검사를 한다.
  * 저장·삭제 때 같은 트랜잭션에서 요청 행의 품의진행수량·진행상태를 다시 합산한다(7.1절).
  * 결재중·보류·결재완료 문서는 고치거나 지울 수 없다(`assert_editable`, 연동 계약 5.1절). 결재 연동을 쓰지 않는 설정(전자결재문서설정 미사용)이면
    저장과 동시에 확정한다(7.9절). 발주로 넘어간 행(발주수량 > 0)은 삭제할 수 없고 수량을 발주수량 밑으로 줄이거나 품목·프로젝트를 바꿀 수 없다(7.4절).
- 처리: [확정취소](7.9절 끝, 확정권한 `구매품의`의 확정취소) · [기본단가가져오기](7.5절) · [현재고조회] · 통화/환율 [일괄적용].
  뒤의 셋은 화면의 값을 응답 `patch`로 바꾼다(규격 2.6절). 저장은 사용자가 한다. 고른 행·보낸 행은 키(`appro_seq`, `serl`)나,
  아직 저장하지 않은 새 행이면 화면 틀이 붙인 `_rid`로 되짚는다.
  * [기본단가가져오기]·[현재고조회]는 고른 행과 머리(`send=["head"]`: 품의일·사업단위)를 받는다.
  * [일괄적용](머리 접는 영역 "통화/환율일괄처리"의 통화·환율, 5.5절)은 머리와 시트의 바뀐 행(`send=["head", "sheets"]`)을 받아
    저장된 행과 바뀐 행 모두의 통화·환율과 금액을 다시 계산하고 머리의 금액정보도 바꾼다.
- 결재상신·결재상태는 정의의 `appr`가 공통 부품으로 단다. 결재 본문·확정·확정취소는 `approvals/appro.py`.
- 첨부파일관리 탭(견적비교표 등, `pu_appro.attach_group_seq`): 본문 만들기가 묶음을 실어 IF-GW-02 `attachments`로 그룹웨어에 간다(5.5절, 2026-12-11 반영).
- 만들지 않은 것: [구매품의서출력]. 머리의 "통화/환율일괄처리"는 접는 영역 대신 머리 칸 둘(`bulk_cur_code`·`bulk_ex_rate`, 저장하지 않는다)로 둔다.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common import attach, clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.numbering import next_no
from plant_common.screen import (
    Action, Appr, ChangeLog, F, Head, Screen, ScreenContext, Sheet, apply, check_updated_at, save_rows, screen,
)

from ....lookups import fill_help
from ...pj import services as pj
from ...sy import appr
from ...sy.models import SyApprDocCfg
from ...sy.services import check_confirm
from .. import appro_services as svc
from .. import doc_common as dc
from ..models import PuAppro, PuApproRow, PuReq, PuReqRow
from ..req_services import (
    DOC_PJT, assert_doc_access, doc_visible, fill_item_rows, forbid_project, project_visible, sync_req_appro_qty,
)
from ..services import confirm_appro

HEAD = [
    F("appro_seq", "구매품의", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("appro_date", "품의일", "date", required=True, default="today"),
    F("appro_no", "품의번호", key_edit=True),  # 자동 채번. 자동생성이 꺼진 설정에서만 새 문서에 넣는다
    F("dept_seq", "품의부서", "help", help="dept", required=True, default="my_dept"),
    F("emp_seq", "품의담당자", "help", help="emp", required=True, default="my_emp", help_ctx=["dept_seq"]),
    F("remark", "특이사항", "textarea", width=6),
    F("attach_group_seq", "첨부", "int", hidden=True),  # 견적비교표 등. 결재상신 때 IF-GW-02 `attachments`로 간다(5.5절, 2026-12-11 반영)
    F("appr_status", "결재상태", "code", major="1008", readonly=True),
    F("is_confirmed", "확정", "check", readonly=True),
    F("confirmed_at", "확정일", "datetime", readonly=True),
    F("amt_sum", "금액계", "price", readonly=True, amount=True),
    F("vat_sum", "부가세계", "price", readonly=True, amount=True),
    F("tot_sum", "금액총계", "price", readonly=True, amount=True),
    F("krw_amt_sum", "원화금액계", "amount", readonly=True, amount=True),
    F("krw_vat_sum", "원화부가세계", "amount", readonly=True, amount=True),
    F("krw_tot_sum", "원화금액총계", "amount", readonly=True, amount=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
    # 통화/환율일괄처리(5.5절): [일괄적용]이 읽는 칸. 테이블에 없어 저장하지 않는다
    F("bulk_cur_code", "일괄통화", width=1),
    F("bulk_ex_rate", "일괄환율", "price", width=2),
]
ITEM_COLS = [
    F("appro_seq", "구매품의", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("pjt_seq", "프로젝트", "help", help="pjt", width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기품명", "help", help="pj_unit", help_ctx=["pjt_seq"], width=130),
    F("unit_cd", "호기품번", readonly=True, width=120),
    F("wbs_key", "WBS", hidden=True),
    F("item_seq", "품명", "help", help="item", required=True, width=180,
      help_map={"item_seq": "item_seq", "item_no": "item_no", "item_nm": "item_nm", "spec": "spec"}),
    F("item_no", "품번", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=140),
    F("pu_unit", "구매단위", "help", help="unit", required=True, width=80,
      help_map={"unit_seq": "pu_unit", "unit_cd": "pu_unit_cd", "unit_nm": "pu_unit_nm"}),
    F("in_out_kind", "내외자구분", "code", major="5003", required=True, width=90),
    F("cust_seq", "구매거래처", "help", help="cust", required=True, width=150),
    F("maker", "제조사", width=110),
    F("due_req_date", "요청납기일", "date", required=True, width=110),
    F("appro_qty", "품의수량", "qty", required=True, width=100),
    F("stock_qty", "현재고", "qty", readonly=True, width=100),
    F("cur_code", "통화", required=True, width=60, default="KRW"),
    F("ex_rate", "환율", "price", width=90, default="1"),
    F("price", "단가", "price", amount=True, width=110),
    F("amt", "금액", "price", readonly=True, amount=True, width=120),
    F("is_vat_incl", "부가세포함여부", "check"),
    F("vat_rate", "부가세율", "rate", width=70, default="10"),
    F("vat_amt", "부가세", "price", readonly=True, amount=True, width=110),
    F("tot_amt", "금액계", "price", readonly=True, amount=True, width=120),
    F("krw_amt", "원화금액", "amount", readonly=True, amount=True, width=120),
    F("krw_vat", "원화부가세", "amount", readonly=True, amount=True, hidden=True),
    F("wh_seq", "창고", "help", help="pu_wh", width=110),
    F("budget_acct_seq", "예산과목", "help", help="pj_budget_acct", width=110),
    F("req_no", "구매요청번호", readonly=True, width=170),
    F("po_qty", "발주수량", "qty", readonly=True, hidden=True),
    F("progress", "진행상태", "code", major="5006", readonly=True, hidden=True),
    F("from_kind", "원천", hidden=True, key_edit=True),
    F("from_seq", "원천 키", "int", hidden=True, key_edit=True),
    F("from_serl", "원천 행", "int", hidden=True, key_edit=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWPUPjtAppro")
class PjtApproScreen(Screen):
    name = "프로젝트구매품의입력"
    kind = "입력"
    cond = [F("appro_seq", "품의번호", "help", help="pu_appro")]
    head = Head(key=["appro_seq"], fields=HEAD)
    sheets = [Sheet(id="items", label="구매품의 품목", key=["appro_seq", "serl"], columns=ITEM_COLS)]
    actions = [
        Action(id="cancel_confirm", label="확정취소", need="rw", scope="doc", ask="구매품의의 확정을 취소하시겠습니까?",
               params=[F("reason", "확정취소 사유")]),
        Action(id="default_price", label="기본단가가져오기", need="rw", scope="rows", send=["head"]),
        Action(id="current_stock", label="현재고조회", need="read", scope="rows", send=["head"]),
        Action(id="bulk_apply", label="일괄적용", need="rw", scope="none", send=["head", "sheets"]),
    ]
    change_log = ChangeLog(tables=["pu_appro", "pu_appro_row"], key="appro_seq")
    appr = Appr(doc_kind_cd=svc.APPR_DOC, key="appro_seq")
    attach = True
    attach_source = ("pu_appro", "appro_seq")

    def attach_check(self, s, user, doc: dict, need_rw: bool) -> None:
        """첨부도 문서의 행 프로젝트 전부에 권한이 있어야 본다(8.1절, 화면 조회와 같은 검사)."""
        assert_doc_access(s, user, PuApproRow, "appro_seq", int(doc["appro_seq"]))

    def change_log_check(self, s, user, table: str, key: str) -> None:
        """변경내역도 문서의 행 프로젝트 전부에 권한이 있어야 본다(8.1절)."""
        from plant_common.errors import Forbidden

        try:
            seq = int(str(key).split(",")[0])
        except ValueError:
            raise Forbidden("이 키의 변경내역은 볼 수 없습니다.") from None
        assert_doc_access(s, user, PuApproRow, "appro_seq", seq)

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        a = None
        if key and key.get("appro_seq"):
            a = s.get(PuAppro, int(key["appro_seq"]))
            if a is not None:
                assert_doc_access(s, ctx.user, PuApproRow, "appro_seq", a.appro_seq)  # 권한 없는 프로젝트의 행이 든 문서는 머리도 막는다(8.1절)
        else:
            q = select(PuAppro).where(PuAppro.doc_kind == DOC_PJT).order_by(PuAppro.appro_date.desc(), PuAppro.appro_seq.desc())
            if (vis_ := doc_visible(s, ctx.user, PuAppro, "appro_seq", PuApproRow)) is not None:
                q = q.where(vis_)
            if cond.get("appro_seq"):
                q = q.where(PuAppro.appro_seq == cond["appro_seq"])
            a = s.scalars(q.limit(1)).first()
        if a is None:
            return {"head": None, "sheets": {"items": {"rows": []}}}
        head = {f.name: getattr(a, f.name, None) for f in HEAD}
        for f, k in (("biz_unit_seq", "biz_unit"), ("dept_seq", "dept"), ("emp_seq", "emp")):
            fill_help(s, [head], f, k)
        q = select(PuApproRow).where(PuApproRow.appro_seq == a.appro_seq).order_by(PuApproRow.serl)
        if (vis := project_visible(s, ctx.user, PuApproRow.pjt_seq)) is not None:
            q = q.where(vis)
        rows = [{c.name: getattr(x, c.name, None) for c in ITEM_COLS} for x in s.scalars(q)]
        reqs = {r.req_seq: r.req_no for r in s.scalars(select(PuReq).where(PuReq.req_seq.in_(
            {x["from_seq"] for x in rows if x["from_kind"] == "PUREQ"} or [-1])))}
        for r in rows:
            r["req_no"] = reqs.get(r["from_seq"]) if r["from_kind"] == "PUREQ" else None
            r["stock_qty"] = svc.stock_qty(s, a.biz_unit_seq, r["item_seq"], r["wh_seq"], r["pjt_seq"])
        fill_item_rows(s, rows, unit_field="pu_unit")
        return {"head": head, "sheets": {"items": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        user = ctx.user
        head = dict(head or {})
        rows = sheets.get("items", [])
        is_new = not head.get("appro_seq")
        a = PuAppro() if is_new else s.get(PuAppro, int(head["appro_seq"]))
        if a is None:
            raise NotFound("구매품의가 없습니다. 다시 조회하십시오.")
        if not is_new:
            if a.doc_kind != DOC_PJT:
                raise Conflict("일반 구매품의는 구매품의입력(2차)에서 고칩니다.")
            assert_doc_access(s, user, PuApproRow, "appro_seq", a.appro_seq)  # 기존 문서의 행 전부에 프로젝트 데이터 권한(8.1절)
            check_updated_at(a, head.get("updated_at"))
            appr.assert_editable(svc.APPR_DOC, a.appro_seq, a.appr_status, session=s)  # 결재중·보류·결재완료·작성중은 409
        apply(a, head, HEAD, is_new=is_new)
        if is_new:
            a.doc_kind = DOC_PJT
            a.appr_status = code("1008", "상신전", session=s)
            no = next_no("PU_APPRO", a.appro_date, session=s)
            errs = Errors()
            if no is None:  # 자동생성이 꺼진 설정: 사람이 넣은 번호의 중복만 본다
                no = (head.get("appro_no") or "").strip()
                if not no:
                    errs.add("head", None, "appro_no", "품의번호를 넣으십시오(자동 채번이 꺼져 있습니다).")
                elif s.scalars(select(PuAppro).where(PuAppro.appro_no == no)).first():
                    errs.add("head", None, "appro_no", f"품의번호 {no}가 이미 있습니다.")
            errs.raise_if_any()
            a.appro_no = no
            s.add(a)
        s.flush()

        mode = dc.krw_mode(s)
        default_acct = dc.default_budget_acct(s)
        req_keys: set[tuple[int, int]] = set()
        first_row_of: dict[tuple[int, int], int] = {}

        def validate(row: dict, i: int, errs: Errors) -> None:
            self._validate_row(ctx, a, row, i, errs)
            if row.get("from_kind") == "PUREQ" and row["_state"] == "A":
                first_row_of.setdefault((int(row["from_seq"]), int(row["from_serl"])), i)

        def before_delete(obj: PuApproRow, i: int) -> None:
            forbid_project(s, user, obj.pjt_seq)
            if (obj.po_qty or 0) > 0:
                raise Conflict(f"발주로 넘어간 행은 삭제할 수 없습니다(행 {obj.serl}, 발주수량 {obj.po_qty}).")
            if obj.from_kind == "PUREQ":
                req_keys.add((obj.from_seq, obj.from_serl))

        def after_apply(obj: PuApproRow, row: dict, i: int) -> None:
            if row["_state"] == "A":
                obj.po_qty = Decimal(0)
                obj.is_stopped = False
                obj.from_kind = row.get("from_kind") or None
                obj.from_seq = row.get("from_seq") or None
                obj.from_serl = row.get("from_serl") or None
                if obj.from_kind == "PUREQ":  # 프로젝트·호기·WBS·품목·예산과목은 요청 행에서 승계한다(5.5절)
                    rr = s.get(PuReqRow, (obj.from_seq, obj.from_serl))
                    obj.pjt_seq, obj.unit_seq, obj.wbs_key, obj.item_seq = rr.pjt_seq, rr.unit_seq, rr.wbs_key, rr.item_seq
                    if rr.budget_acct_seq:
                        obj.budget_acct_seq = rr.budget_acct_seq
            if obj.from_kind == "PUREQ":
                req_keys.add((obj.from_seq, obj.from_serl))
            if not obj.budget_acct_seq and obj.pjt_seq:
                obj.budget_acct_seq = default_acct  # 5.5절: 예산과목이 비어 있으면 PU_BUDGET_ACCT_PU
            if (obj.cur_code or "").upper() == "KRW" or obj.ex_rate in (None, 0):
                obj.ex_rate = Decimal(1)
            obj.cur_code = obj.cur_code.upper()
            obj.price = obj.price if obj.price is not None else Decimal(0)
            obj.vat_rate = obj.vat_rate if obj.vat_rate is not None else Decimal(0)
            obj.is_vat_incl = bool(obj.is_vat_incl)
            for k, v in dc.calc_row(qty=obj.appro_qty, price=obj.price, ex_rate=obj.ex_rate, vat_rate=obj.vat_rate,
                                    is_vat_incl=obj.is_vat_incl, mode=mode).items():
                setattr(obj, k, v)
            obj.progress = code("5006", "완료" if (obj.po_qty or 0) > 0 and obj.po_qty >= obj.appro_qty else "미완료", session=s)

        save_rows(s, PuApproRow, rows, parent={"appro_seq": a.appro_seq}, fields=ITEM_COLS, block="items",
                  validate=validate, before_delete=before_delete, after_apply=after_apply)
        s.flush()
        self._check_request_totals(s, req_keys, first_row_of)
        saved = list(s.scalars(select(PuApproRow).where(PuApproRow.appro_seq == a.appro_seq)))
        if not saved and is_new:  # 빈 품의는 상신·확정할 것이 없다[자체]
            e = Errors()
            e.add("items", None, "item_seq", "품의 품목이 한 행 이상 있어야 합니다.")
            e.raise_if_any()
        for k, v in dc.head_sums(saved).items():
            setattr(a, k, v)
        sync_req_appro_qty(s, req_keys)
        if head.get("attach_group_seq"):  # 첨부 탭에서 올린 묶음(남의 미저장 묶음·다른 문서의 묶음은 거절)
            attach.claim(head["attach_group_seq"], "pu_appro", a.appro_seq, user_seq=user.user_seq, session=s)
        svc.check_budget(s, a.appro_seq)  # 7.8절(옵션). 넘으면 Conflict로 저장하지 않는다
        msg = f"저장했습니다. 품의번호 {a.appro_no}"
        if not self._appr_used(s) and not a.is_confirmed:  # 결재 연동을 쓰지 않는 설정: 저장과 동시에 확정(7.9절)
            confirm_appro(s, a.appro_seq, user.user_seq)
            msg += " (결재 연동을 쓰지 않아 확정했습니다)"
        return {"key": {"appro_seq": a.appro_seq}, "message": msg}

    @staticmethod
    def _appr_used(s) -> bool:
        c = s.scalars(select(SyApprDocCfg).where(SyApprDocCfg.doc_kind_cd == svc.APPR_DOC)).first()
        return bool(c and c.use_yn)

    # ---------- 행 검사 ----------
    def _validate_row(self, ctx: ScreenContext, a: PuAppro, row: dict, i: int, errs: Errors) -> None:
        s = ctx.session
        state = row["_state"]
        old = None if state == "A" else s.get(PuApproRow, (a.appro_seq, row.get("serl")))
        if old is not None:
            forbid_project(s, ctx.user, old.pjt_seq)  # 바뀌기 전 프로젝트(8.1절)
        forbid_project(s, ctx.user, row.get("pjt_seq"))  # 바뀐 뒤 프로젝트
        qty = row.get("appro_qty")
        if qty is not None and qty <= 0:
            errs.add("items", i, "appro_qty", "품의수량은 0보다 커야 합니다.")
        if old is not None and (old.po_qty or 0) > 0:  # 7.4절 뒤 단계가 진행된 행
            if (row.get("item_seq"), row.get("pjt_seq"), row.get("unit_seq")) != (old.item_seq, old.pjt_seq, old.unit_seq):
                errs.add("items", i, "item_seq", "발주가 진행된 행은 품목·프로젝트·호기를 바꿀 수 없습니다.")
            if qty is not None and qty < old.po_qty:
                errs.add("items", i, "appro_qty", f"품의수량은 발주수량({old.po_qty}) 밑으로 줄일 수 없습니다.")
        cur = (row.get("cur_code") or "").strip().upper()
        if cur and (len(cur) != 3 or not cur.isalpha()):
            errs.add("items", i, "cur_code", "통화는 영문 3자리 코드입니다(예: KRW).")
        row["cur_code"] = cur or row.get("cur_code")
        if cur and cur != "KRW" and (row.get("ex_rate") is None or row["ex_rate"] <= 0):
            errs.add("items", i, "ex_rate", "외화 품의는 환율을 넣어야 합니다.")
        if row.get("price") is not None and row["price"] < 0:
            errs.add("items", i, "price", "단가는 0 이상입니다.")
        vr = row.get("vat_rate")
        if vr is not None and not (0 <= vr <= 100):
            errs.add("items", i, "vat_rate", "부가세율은 0~100입니다.")
        origin = row.get("from_kind") if state == "A" else (old.from_kind if old else None)
        if state == "A" and origin:
            if origin != "PUREQ":
                errs.add("items", i, "from_kind", "품의 행의 원천은 구매요청(PUREQ)입니다.")
                return
            rr = s.get(PuReqRow, (row.get("from_seq"), row.get("from_serl")))
            req = s.get(PuReq, row.get("from_seq")) if rr else None
            if rr is None or req is None:
                errs.add("items", i, "from_serl", "원천 구매요청 행이 없습니다.")
                return
            svc.check_request_row(s, req, rr, strict=False)  # 확정된 요청의 중단되지 않은 행
            if rr.pjt_seq:
                pj.validate_project_ref(s, rr.pjt_seq, unit_seq=rr.unit_seq, user=ctx.user, new_input=False)
        elif state == "A" or (old is not None and (old.pjt_seq, old.unit_seq) != (row.get("pjt_seq"), row.get("unit_seq"))):
            if row.get("pjt_seq"):  # 요청 없이 직접 넣은 새 행: 확정 프로젝트만(1.6절)
                pj.validate_project_ref(s, int(row["pjt_seq"]), unit_seq=row.get("unit_seq"), user=ctx.user, new_input=True)
            elif row.get("unit_seq"):
                errs.add("items", i, "unit_seq", "프로젝트 없이 호기를 넣을 수 없습니다.")

    @staticmethod
    def _check_request_totals(s, keys: set[tuple[int, int]], first_row_of: dict[tuple[int, int], int]) -> None:
        """한 요청 행에 대한 품의수량 합이 요청수량을 넘지 않는가(5.5절 "품의수량은 미품의수량을 넘을 수 없다", 7.2절)."""
        from sqlalchemy import func

        errs = Errors()
        for req_seq, serl in sorted(keys):
            rr = s.get(PuReqRow, (req_seq, serl))
            if rr is None:
                continue
            total = Decimal(s.scalar(select(func.coalesce(func.sum(PuApproRow.appro_qty), 0)).where(
                PuApproRow.from_kind == "PUREQ", PuApproRow.from_seq == req_seq, PuApproRow.from_serl == serl)) or 0)
            if total > Decimal(rr.req_qty):
                errs.add("items", first_row_of.get((req_seq, serl)), "appro_qty",
                         f"구매요청 행의 미품의수량을 넘는 품의입니다(요청수량 {dc.fmt_dec(rr.req_qty)}, 품의 합계 {dc.fmt_dec(total)}).")
        errs.raise_if_any()

    # ---------- 삭제 ----------
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        a = s.get(PuAppro, int(key["appro_seq"]))
        if a is None:
            raise NotFound("구매품의가 없습니다.")
        if a.doc_kind != DOC_PJT:
            raise Conflict("일반 구매품의는 구매품의입력(2차)에서 지웁니다.")
        assert_doc_access(s, ctx.user, PuApproRow, "appro_seq", a.appro_seq)
        appr.assert_editable(svc.APPR_DOC, a.appro_seq, a.appr_status, session=s)
        rows = list(s.scalars(select(PuApproRow).where(PuApproRow.appro_seq == a.appro_seq)))
        if any((x.po_qty or 0) > 0 for x in rows) or svc.po_rows_of_appro(s, a.appro_seq):
            raise Conflict("발주로 넘어간 행이 있는 구매품의는 지울 수 없습니다.")
        keys = {(x.from_seq, x.from_serl) for x in rows if x.from_kind == "PUREQ"}
        for x in rows:
            s.delete(x)
        s.flush()
        s.delete(a)
        s.flush()
        sync_req_appro_qty(s, keys)
        return {"message": f"구매품의 {a.appro_no}을(를) 지웠습니다."}

    # ---------- 처리 ----------
    def action_cancel_confirm(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        """[확정취소] (7.9절 끝). 확정권한(확정취소)이 있는 사람만, 발주로 넘어간 행이 있으면 불가."""
        s = ctx.session
        if not key or not key.get("appro_seq"):
            raise Conflict("확정취소할 구매품의를 먼저 조회하십시오.")
        a = s.get(PuAppro, int(key["appro_seq"]))
        if a is None:
            raise NotFound("구매품의가 없습니다.")
        assert_doc_access(s, ctx.user, PuApproRow, "appro_seq", a.appro_seq)
        if not a.is_confirmed:
            raise Conflict("확정되지 않은 구매품의입니다.")
        check_confirm(svc.CONFIRM_TARGET, ctx.user, cancel=True, session=s)
        if svc.po_rows_of_appro(s, a.appro_seq):
            svc.cancel_appro_confirm(s, a.appro_seq, ctx.user.user_seq)  # 막는 문구를 한 곳에서 낸다(Conflict)
        reason = (params.get("reason") or "").strip() or "확정취소"
        if code_name(a.appr_status) == "결재완료":  # 결재 연동 건: 01이 상신 회차·IF-GW-04 회신까지 한다
            appr.cancel_confirmed(svc.APPR_DOC, a.appro_seq, ctx.user, reason, session=s)
        else:
            svc.cancel_appro_confirm(s, a.appro_seq, ctx.user.user_seq)
        return {"message": f"구매품의 {a.appro_no}의 확정을 취소했습니다. 고친 뒤 다시 결재상신하십시오."}

    def action_default_price(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        """[기본단가가져오기]: 고른 행에 7.5절 (1)을 다시 적용한다. 기준일은 화면의 품의일(없으면 저장된 품의일, 그것도 없으면 오늘).
        응답 `patch`로 거래처·통화·단가·부가세포함여부·금액을 바꾼다. 맞는 단가가 없는 행은 그대로 둔다."""
        s = ctx.session
        h = ctx.head or {}
        a = s.get(PuAppro, int(h["appro_seq"])) if h.get("appro_seq") else None
        base = h.get("appro_date") or (a.appro_date if a else None) or clock.today()
        mode = dc.krw_mode(s)
        out = []
        for r in rows:
            if not r.get("item_seq"):
                continue
            d = svc.price_defaults(s, int(r["item_seq"]), base, None, _int(r.get("pu_unit")))
            if "price" not in d:
                continue
            vat_rate = _dec(r.get("vat_rate"), Decimal(10))
            ex = Decimal(1) if d["cur_code"] == "KRW" else _dec(r.get("ex_rate"), Decimal(1))
            calc = dc.calc_row(qty=_dec(r.get("appro_qty"), Decimal(0)), price=d["price"], ex_rate=ex, vat_rate=vat_rate,
                               is_vat_incl=bool(d["is_vat_incl"]), mode=mode)
            out.append({**_row_ref(r), **d, "ex_rate": ex, **calc})
        fill_help(s, out, "cust_seq", "cust")
        fill_help(s, [x for x in out if "pu_unit" in x], "pu_unit", "unit")
        n = len(out)
        return {"message": f"{n}건의 기본단가를 가져왔습니다. 저장하면 반영됩니다." if n else "맞는 확정 단가가 없습니다.",
                "patch": {"sheets": {"items": out}}}

    def action_current_stock(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        """[현재고조회]: 고른 행의 현재고(04 `lg_stock`)를 응답 `patch`로 채운다. 사업단위는 화면 머리의 것(없으면 로그인한 사람의 사업단위)."""
        s = ctx.session
        h = ctx.head or {}
        biz = h.get("biz_unit_seq") or ctx.user.biz_unit_seq
        for r in rows:
            forbid_project(s, ctx.user, _int(r.get("pjt_seq")))  # 권한 없는 프로젝트의 재고는 보여 주지 않는다
        out = [{**_row_ref(r), "stock_qty": svc.stock_qty(s, biz, int(r["item_seq"]), _int(r.get("wh_seq")), _int(r.get("pjt_seq")))}
               for r in rows if r.get("item_seq")]
        return {"message": f"{len(out)}건의 현재고를 조회했습니다.", "patch": {"sheets": {"items": out}}}

    def action_bulk_apply(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        """통화/환율 [일괄적용](5.5절): 머리의 일괄통화·일괄환율을 모든 행(저장된 행 + 화면에서 바뀐 행, 삭제 표시 행은 빼고)에 넣고
        금액(7.3절)과 머리의 금액정보를 다시 계산해 `patch`로 돌려준다. 저장은 사용자가 한다(저장 때 서버가 다시 계산한다)."""
        s = ctx.session
        h = ctx.head or {}
        cur = (h.get("bulk_cur_code") or "").strip().upper()
        errs = Errors()
        if not cur:
            errs.add("head", None, "bulk_cur_code", "일괄적용할 통화를 넣으십시오.")
        elif len(cur) != 3 or not cur.isalpha():
            errs.add("head", None, "bulk_cur_code", "통화는 영문 3자리 코드입니다(예: KRW).")
        ex = Decimal(1) if cur == "KRW" else h.get("bulk_ex_rate")
        if cur and cur != "KRW" and (ex is None or ex <= 0):
            errs.add("head", None, "bulk_ex_rate", "외화는 환율을 넣어야 합니다.")
        errs.raise_if_any("일괄적용할 통화·환율을 확인하십시오.")
        appro_seq = int(h["appro_seq"]) if h.get("appro_seq") else None
        if appro_seq:
            a = s.get(PuAppro, appro_seq)
            if a is not None:
                assert_doc_access(s, ctx.user, PuApproRow, "appro_seq", a.appro_seq)
                appr.assert_editable(svc.APPR_DOC, a.appro_seq, a.appr_status, session=s)
        sent = (ctx.sheets or {}).get("items", [])
        by_serl = {int(r["serl"]): r for r in sent if r.get("serl") is not None and r.get("_state") != "A"}
        merged: list[dict] = []
        if appro_seq:
            for x in s.scalars(select(PuApproRow).where(PuApproRow.appro_seq == appro_seq).order_by(PuApproRow.serl)):
                r = by_serl.get(x.serl)
                if r is not None and r.get("_state") == "D":
                    continue
                merged.append(r if r is not None else {c.name: getattr(x, c.name, None) for c in ITEM_COLS})
        merged += [r for r in sent if r.get("_state") == "A"]
        mode = dc.krw_mode(s)
        out = []
        for r in merged:
            calc = dc.calc_row(qty=_dec(r.get("appro_qty"), Decimal(0)), price=_dec(r.get("price"), Decimal(0)), ex_rate=ex,
                               vat_rate=_dec(r.get("vat_rate"), Decimal(0)), is_vat_incl=bool(r.get("is_vat_incl")), mode=mode)
            out.append({**_row_ref(r, appro_seq), "cur_code": cur, "ex_rate": ex, **calc})
        return {"message": f"{len(out)}개 행에 통화 {cur}, 환율 {dc.fmt_dec(ex)}을 넣었습니다. 저장하면 반영됩니다.",
                "patch": {"head": {"bulk_cur_code": cur, "bulk_ex_rate": ex, **dc.head_sums(out)}, "sheets": {"items": out}}}


def _row_ref(r: dict, appro_seq: int | None = None) -> dict:
    """patch 행이 화면의 행을 찾는 표지: 저장된 행은 키(`appro_seq`, `serl`), 새 행은 화면 틀이 붙인 `_rid`(규격 2.6절)."""
    out = {}
    if r.get("_rid") is not None:
        out["_rid"] = r["_rid"]
    if r.get("serl") is not None:
        out.update({"appro_seq": r.get("appro_seq") or appro_seq, "serl": r["serl"]})
    return out


def _int(v) -> int | None:
    return int(v) if v not in (None, "") else None


def _dec(v, default: Decimal) -> Decimal:
    """고른 행(`rows`)은 화면의 값 그대로(문자열)라 숫자로 바꾼다."""
    return Decimal(str(v).replace(",", "")) if v not in (None, "") else default
