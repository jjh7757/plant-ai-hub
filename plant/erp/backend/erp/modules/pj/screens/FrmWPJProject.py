"""프로젝트입력 (ERP 02 5.2절 S15, 4.2·4.3·7.1·7.2절) — 머리 + 탭(계약품목·청구조건·납품품목·호기·진행구분·비고·첨부).

- 키는 (`pjt_seq`, `rev`). 키에 `rev`가 없으면 현재 차수를 연다. 앞 차수는 열어 볼 수만 있다(S16에서 Jump).
- 처음 저장: 프로젝트번호 채번(유형의 자동부여, 01 `next_no("PJT_NO", …, d=유형)`), 프로젝트 품목 생성(01 `create_item`), 활동센터 생성(06),
  프로젝트별생성이면 계약품목 탭에 프로젝트 품목 한 줄. 저장은 현재 차수 덮어쓰기다.
- [차수등록](4.3절)은 화면의 머리 전체와 탭의 바뀐 행을 같이 보내는 처리 버튼(`send=["head", "sheets"]`)이다. 차수생성사유를 받아
  화면의 내용을 새 차수로 저장하고 앞 차수를 이력으로 남긴다. 작성 상태면 현재 내용을, 확정 상태면 바꾼 내용을 새 차수로 저장하고
  확정 상태면 상태는 그대로 두고 IF-PMS-03을 쌓는다. 확정된 프로젝트는 [저장]이 막힌다.
- [호기생성](호기수만큼 호기 품목 + 계약·납품품목 행 바꾸기), [복사하여저장]은 처리 버튼이다.
- 삭제: 작성 상태이고 원천으로 쓰인 곳이 없을 때만. 자동 생성 품목은 `중지`, 활동센터는 06이 삭제 또는 사용중지.
- 금액은 서버가 다시 계산한다(7.2절). 금액 권한이 없으면 단가·청구금액 입력은 받지 않는다.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, inspect, select

from plant_common import attach, clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, FieldError, Invalid, NotFound
from plant_common.integration.outbox import enqueue  # noqa: F401  (연동 송신은 project_services가 한다)
from plant_common.numbering import next_no
from plant_common.screen import (
    Action, ChangeLog, F, Head, Jump, Screen, ScreenContext, Sheet, Tab, apply, check_updated_at, required_errors, save_rows,
    screen,
)

from erp.lookups import fill_help

from ...co.models import CoCostCenter
from ...da.models import DaItem
from ...da.services import DATA_ORIGINS, DEFAULT_DATA_ORIGIN, DEFAULT_SEC_GRADE, SEC_GRADES, set_item_status
from .. import project_services as ps
from .. import services as pj
from ..models import PjBillCond, PjContractItem, PjDelivItem, PjProject, PjType, PjUnit, SlPjtInvoice

SEC_OPTIONS = [{"value": k, "label": v} for k, v in SEC_GRADES.items()]
ORIGIN_OPTIONS = [{"value": k, "label": v} for k, v in DATA_ORIGINS.items()]
CCY_OPTIONS = [{"value": c, "label": c} for c in ("KRW", "USD", "EUR", "JPY", "CNY")]
LINE_OPTIONS = [{"value": "품목", "label": "품목"}, {"value": "설명", "label": "설명"}]

HEAD = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("pjt_name", "프로젝트명", required=True, width=4),
    F("pjt_no", "프로젝트번호", key_edit=True, width=2),
    F("rev", "차수", readonly=True, width=1),
    F("plan_from", "계획시작일", "date", required=True),
    F("plan_to", "계획종료일", "date", required=True),
    F("contract_from", "계약시작일", "date"),
    F("contract_to", "계약종료일", "date"),
    F("type_seq", "프로젝트유형", "help", help="pj_type", required=True, key_edit=True),
    F("bill_basis_cd", "청구기준", "code", major="7002", readonly=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True),
    F("cust_seq", "매출처", "help", help="cust", required=True),
    F("sales_basis_cd", "매출인식기준", "code", major="7001", readonly=True),
    F("dom_exp_cd", "내외구분", "code", major="1103", required=True),
    F("resp_emp_seq", "책임자", "help", help="emp", required=True),
    F("resp_dept_seq", "책임부서", "help", help="dept", required=True),
    F("status_cd", "상태", "code", major="7003", readonly=True),
    F("pm_emp_seq", "PM", "help", help="emp"),
    F("curr_cd", "통화", "select", options=CCY_OPTIONS, required=True, default="KRW"),
    F("exch_rate", "환율", "price", default="1"),
    F("pjt_amt", "프로젝트금액", "price", readonly=True, amount=True),
    F("stock_amt", "재고관리금액", "price", readonly=True, amount=True),
    F("nonstock_amt", "비재고관리금액", "price", readonly=True, amount=True),
    F("related_pjt_seq", "관련프로젝트", "help", help="pjt"),
    F("estimate_seq", "관련활동", "int", hidden=True, readonly=True),
    F("is_confirmed", "확정", "check", readonly=True),
    F("confirmed_at", "확정일", "datetime", readonly=True),
    F("write_date", "작성일", "date", required=True, default="today"),
    F("contract_date", "계약일", "date"),
    F("unit_count", "호기수", "int"),
    F("sec_grade", "등급", "select", options=SEC_OPTIONS, default=DEFAULT_SEC_GRADE),
    F("data_origin", "출처", "select", options=ORIGIN_OPTIONS, default=DEFAULT_DATA_ORIGIN),
    F("cc_seq", "활동센터", "int", hidden=True, readonly=True),
    F("cc_code", "활동센터", readonly=True),
    F("note", "비고", "textarea", width=6),
    F("attach_group_seq", "첨부", "int", hidden=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]

CONTRACT_COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True, readonly=True),
    F("rev", "차수", hidden=True, readonly=True),
    F("serl", "순번", "int", hidden=True, readonly=True),
    F("line_kind", "구분", "select", options=LINE_OPTIONS, required=True, default="품목", width=70),
    F("item_seq", "품명", "help", help="item", width=200),
    F("item_text", "품명(설명)", width=180),
    F("spec", "규격", width=120),
    F("qty_unit_seq", "단위", "help", help="unit", width=70),
    F("unit_seq", "호기번호", "int", hidden=True, readonly=True),
    F("qty", "계약수량", "qty"),
    F("price", "계약단가", "price", amount=True),
    F("amt", "계약금액", "price", readonly=True, amount=True),
    F("vat_amt", "계약부가세금액", "price", readonly=True, amount=True),
    F("total_amt", "계약합계금액", "price", readonly=True, amount=True),
    F("krw_price", "계약원화단가", "price", readonly=True, amount=True),
    F("krw_amt", "계약원화금액", "amount", readonly=True, amount=True),
    F("krw_vat_amt", "계약원화부가세금액", "amount", readonly=True, amount=True),
    F("krw_total_amt", "계약원화합계금액", "amount", readonly=True, amount=True),
    F("stock_mgmt_yn", "재고관리", "check", readonly=True),
]
BILL_COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True, readonly=True),
    F("rev", "차수", hidden=True, readonly=True),
    F("serl", "순번", "int", hidden=True, readonly=True),
    F("contract_serl", "계약품목(순번)", "int", required=True, width=90),
    F("item_nm", "품명", readonly=True, width=180),
    F("item_no", "품번", readonly=True),
    F("spec", "규격", readonly=True),
    F("bill_kind_cd", "청구구분", "code", major="7004", required=True),
    F("bill_plan_date", "청구예정일", "date", required=True),
    F("collect_plan_date", "회수예정일자", "date"),
    F("bill_rate", "청구비율", "rate"),
    F("bill_amt", "청구금액", "price", amount=True),
    F("bill_vat", "청구부가세액", "price", readonly=True, amount=True),
    F("bill_total", "청구합계금액", "price", readonly=True, amount=True),
    F("bill_desc", "청구내역", width=200),
    F("krw_bill_amt", "청구원화금액", "amount", readonly=True, amount=True),
    F("krw_bill_vat", "청구원화부가세액", "amount", readonly=True, amount=True),
    F("krw_bill_total", "청구원화합계금액", "amount", readonly=True, amount=True),
    F("progress_cd", "진행상태", "code", major="1018", readonly=True),
]
DELIV_COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True, readonly=True),
    F("rev", "차수", hidden=True, readonly=True),
    F("serl", "순번", "int", hidden=True, readonly=True),
    F("deliv_kind_cd", "납품구분", "code", major="7005"),
    F("deliv_plan_date", "납품예정일", "date", required=True),
    F("item_seq", "품명", "help", help="item", required=True, width=200),
    F("spec", "규격", width=120),
    F("qty_unit_seq", "단위", "help", help="unit", width=70),
    F("unit_seq", "호기번호", "int", hidden=True, readonly=True),
    F("qty", "납품수량", "qty"),
    F("non_sales_yn", "매출대상외", "check"),
    F("price", "납품단가", "price", amount=True),
    F("amt", "납품금액", "price", readonly=True, amount=True),
    F("vat_amt", "납품부가세금액", "price", readonly=True, amount=True),
    F("total_amt", "납품합계금액", "price", readonly=True, amount=True),
    F("krw_price", "납품원화단가", "price", readonly=True, amount=True),
    F("krw_amt", "납품원화금액", "amount", readonly=True, amount=True),
    F("inspect_plan_date", "검수예정일", "date"),
    F("deliv_qty", "기납품수량", "qty", readonly=True),
    F("progress_cd", "진행상태", "code", major="1019", readonly=True),
]
UNIT_COLS = [
    F("unit_seq", "호기", "int", hidden=True, readonly=True),
    F("unit_order", "순번", "int", readonly=True, width=60),
    F("unit_no", "호기품번", readonly=True, width=160),
    F("unit_name", "호기품명", readonly=True, width=200),
    F("spec", "규격", width=120),
    F("deliv_plan_date", "납품예정일", "date"),
    F("is_delivered", "납품여부", "check", readonly=True),
    F("deliv_date", "납품일", "date", readonly=True),
    F("inv_no", "거래명세서번호", readonly=True),
    F("note", "비고", width=200),
]
HIST_COLS = [
    F("changed_at", "일시", "datetime", readonly=True),
    F("worker", "처리자", readonly=True),
    F("status_cd", "상태", "code", major="7003", readonly=True),
    F("note", "설명", readonly=True, width=240),
]

TAB_OF_SHEET = {"contract": "CONTRACT", "bill": "BILLING", "deliv": "DELIVERY", "unit": "UNIT"}
FROZEN = (("type_seq", "프로젝트유형"), ("pjt_no", "프로젝트번호"), ("biz_unit_seq", "사업단위"), ("cust_seq", "매출처"),
          ("curr_cd", "통화"), ("dom_exp_cd", "내외구분"))


def _hist_changed(obj, *names: str) -> bool:
    st = inspect(obj)
    return any(st.attrs[n].history.has_changes() and (st.attrs[n].history.deleted or [None])[0] != getattr(obj, n) for n in names)


def _err(block: str, row: int | None, field: str, msg: str):
    raise Invalid(msg, [FieldError(block, row, field, msg)])


def _strip_money(sheets: dict) -> None:
    """금액 권한이 없으면 화면이 단가·청구금액을 `null`로 받아 돌려 보낸다. 그 값으로 기존 금액을 덮지 않게 입력에서 뺀다."""
    for sid, name in (("contract", "price"), ("deliv", "price"), ("bill", "bill_amt")):
        for r in sheets.get(sid, []):
            r.pop(name, None)


# ---------------------------------------------------------------- 조회용 행 만들기

def head_of(s, p: PjProject) -> dict:
    h = {f.name: getattr(p, f.name, None) for f in HEAD}
    cc = s.get(CoCostCenter, p.cc_seq) if p.cc_seq else None
    h["cc_code"] = cc.cc_code if cc else None
    rows = [h]
    for field, kind in (("type_seq", "pj_type"), ("biz_unit_seq", "biz_unit"), ("cust_seq", "cust"), ("resp_emp_seq", "emp"),
                        ("resp_dept_seq", "dept"), ("pm_emp_seq", "emp"), ("related_pjt_seq", "pjt")):
        fill_help(s, rows, field, kind)
    return h


def _rows(s, model, p: PjProject, cols) -> list[dict]:
    return [{f.name: getattr(r, f.name, None) for f in cols} for r in ps.rev_rows(s, model, p)]


def contract_rows(s, p: PjProject) -> list[dict]:
    rows = _rows(s, PjContractItem, p, CONTRACT_COLS)
    fill_help(s, rows, "item_seq", "item")
    fill_help(s, rows, "qty_unit_seq", "unit")
    fill_help(s, rows, "unit_seq", "pj_unit")
    return rows


def bill_rows(s, p: PjProject) -> list[dict]:
    rows = _rows(s, PjBillCond, p, BILL_COLS)
    for r in rows:
        c = s.get(PjContractItem, (p.pjt_seq, p.rev, r["contract_serl"])) if r["contract_serl"] else None
        it = s.get(DaItem, c.item_seq) if c is not None and c.item_seq else None
        r["item_nm"] = it.item_name if it else (c.item_text if c is not None else None)
        r["item_no"], r["spec"] = (it.item_no if it else None), (c.spec if c is not None else None)
    return rows


def deliv_rows(s, p: PjProject) -> list[dict]:
    rows = _rows(s, PjDelivItem, p, DELIV_COLS)
    fill_help(s, rows, "item_seq", "item")
    fill_help(s, rows, "qty_unit_seq", "unit")
    fill_help(s, rows, "unit_seq", "pj_unit")
    return rows


def unit_rows(s, p: PjProject) -> list[dict]:
    out = []
    for u in s.scalars(select(PjUnit).where(PjUnit.pjt_seq == p.pjt_seq).order_by(PjUnit.unit_order)):
        r = {f.name: getattr(u, f.name, None) for f in UNIT_COLS}
        inv = s.get(SlPjtInvoice, u.inv_seq) if u.inv_seq else None
        r["inv_no"] = inv.inv_no if inv is not None else None
        out.append(r)
    return out


def hist_rows(s, p: PjProject) -> list[dict]:
    return [{"changed_at": h["changed_at"], "worker": h["worker"], "status_cd": h["status_cd"], "note": h["note"]}
            for h in ps.status_history(s, p.pjt_seq)]


def doc(s, p: PjProject) -> dict:
    """머리와 모든 탭의 값."""
    return {"head": head_of(s, p), "sheets": {
        "contract": {"rows": contract_rows(s, p)}, "bill": {"rows": bill_rows(s, p)}, "deliv": {"rows": deliv_rows(s, p)},
        "unit": {"rows": unit_rows(s, p)}, "history": {"rows": hist_rows(s, p)}}}


@screen("FrmWPJProject")
class ProjectScreen(Screen):
    name = "프로젝트입력"
    kind = "입력"
    cond = [F("pjt_no", "프로젝트번호"), F("pjt_name", "프로젝트명")]
    head = Head(key=["pjt_seq", "rev"], fields=HEAD)
    tabs = [
        Tab(id="contract", label="계약품목", blocks=["contract"]),
        Tab(id="bill", label="청구조건", blocks=["bill"]),
        Tab(id="deliv", label="납품품목", blocks=["deliv"]),
        Tab(id="unit", label="호기", blocks=["unit"]),
        Tab(id="history", label="진행구분", blocks=["history"]),
        Tab(id="note", label="비고", blocks=[], head_fields=["note"]),
    ]
    sheets = [
        Sheet(id="contract", label="계약품목", key=["pjt_seq", "rev", "serl"], columns=CONTRACT_COLS),
        Sheet(id="bill", label="청구조건", key=["pjt_seq", "rev", "serl"], columns=BILL_COLS),
        Sheet(id="deliv", label="납품품목", key=["pjt_seq", "rev", "serl"], columns=DELIV_COLS),
        Sheet(id="unit", label="호기", key=["unit_seq"], columns=UNIT_COLS, row_add=False),
        Sheet(id="history", label="진행구분", key=["changed_at"], columns=HIST_COLS, editable=False, row_add=False,
              row_delete=False),
    ]
    actions = [
        Action(id="new_rev", label="차수등록", need="rw", scope="doc", send=["head", "sheets"],
               params=[F("rev_reason", "차수생성사유", required=True)], ask="화면의 내용을 새 차수로 저장하시겠습니까?"),
        Action(id="make_units", label="호기생성", need="rw", scope="doc",
               params=[F("unit_count", "호기수", "int", required=True, default="@head.unit_count"),
                       F("rev_reason", "차수생성사유(확정된 프로젝트만)")]),
        Action(id="copy_save", label="복사하여저장", need="rw", scope="doc",
               params=[F("pjt_name", "새 프로젝트명", required=True), F("pjt_no", "새 프로젝트번호(자동부여가 아닐 때)")]),
    ]
    jumps = [
        Jump(id="to_rev", label="차수조회", target="FrmWPJProjectRev", **{"from": "head"}),
        Jump(id="to_org", label="프로젝트수행조직등록", target="FrmWPJOrg", **{"from": "head"}),
        Jump(id="to_budget", label="프로젝트실행예산수립", target="FrmWPJBudget", **{"from": "head"}),
        Jump(id="to_wbs", label="프로젝트WBS등록", target="FrmWPJWbs", **{"from": "head"}),
        Jump(id="to_bom", label="프로젝트재료자원등록", target="FrmWPJBom", **{"from": "head"}),
    ]
    change_log = ChangeLog(tables=["pj_project"], key="pjt_seq")
    attach = True
    attach_source = ("pj_project", "pjt_seq")

    def change_log_check(self, s, user, table: str, key: str) -> None:
        """변경내역도 문서 화면과 같은 프로젝트 데이터 권한을 따른다(8.3절). 없는 프로젝트면 모든 프로젝트를 볼 수 있는 사람만."""
        from plant_common.errors import Forbidden

        try:
            seq = int(str(key).split(",")[0])
        except ValueError:
            raise Forbidden("이 키의 변경내역은 볼 수 없습니다.") from None
        p = pj.current_project(s, seq)
        if (ps.can_see(s, p, user) if p is not None else pj.has_project_access(s, seq, user)) is False:
            raise Forbidden(f"프로젝트 {p.pjt_no if p else seq}에 대한 권한이 없습니다.")

    def attach_check(self, s, user, doc: dict, need_rw: bool) -> None:
        """첨부는 문서 화면과 같은 프로젝트 데이터 권한을 따른다(8.3절). 대외비 이상도 같은 검사다(7.10절)."""
        p = pj.current_project(s, int(doc["pjt_seq"]))
        if p is not None and not ps.can_see(s, p, user):
            from plant_common.errors import Forbidden

            raise Forbidden(f"프로젝트 {p.pjt_no}에 대한 권한이 없습니다.")

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        p = None
        if key and key.get("pjt_seq"):
            seq = int(key["pjt_seq"])
            p = s.get(PjProject, (seq, key["rev"])) if key.get("rev") else pj.current_project(s, seq)
            if p is None:
                raise NotFound("프로젝트가 없습니다. 다시 조회하십시오.")
            if not ps.can_see(s, p, ctx.user):
                from plant_common.errors import Forbidden

                raise Forbidden(f"프로젝트 {p.pjt_no}에 대한 권한이 없습니다.")
        else:
            q = select(PjProject).where(PjProject.is_current == True).order_by(PjProject.pjt_seq.desc())  # noqa: E712
            vis = ps.visible_filter(s, ctx.user)
            if vis is not None:
                q = q.where(vis)
            if cond.get("pjt_no"):
                q = q.where(PjProject.pjt_no.like(cond["pjt_no"].strip().replace("%", "") + "%"))
            if cond.get("pjt_name"):
                q = q.where(PjProject.pjt_name.contains(cond["pjt_name"].strip()))
            p = s.scalars(q.limit(1)).first()
        if p is None:
            return {"head": None, "sheets": {k: {"rows": []} for k in ("contract", "bill", "deliv", "unit", "history")}}
        return doc(s, p)

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        return self._save_doc(ctx, head, sheets, None)

    def _save_doc(self, ctx: ScreenContext, head: dict | None, sheets: dict, rev_reason: str | None) -> dict:
        """저장과 [차수등록]이 같이 쓴다. `rev_reason`이 있으면 화면의 내용을 새 차수로 저장한다(4.3절)."""
        s, user = ctx.session, ctx.user
        head = dict(head or {})
        sheets = {k: [dict(r) for r in v] for k, v in (sheets or {}).items()}
        if not ctx.auth.can_amount:
            _strip_money(sheets)
        is_new = not head.get("pjt_seq")
        for f in ("sec_grade", "data_origin"):  # 선택 칸은 문자열로 올 수 있다
            if head.get(f) not in (None, ""):
                head[f] = int(head[f])
        errs = Errors()
        revised = False
        old_state: dict = {}
        if is_new:
            p, t = self._new_project(s, head, errs)
        else:
            p = self._open_for_save(ctx, head)
            t = ps.type_of(s, p)
            if ps.status_of(p) == "확정":
                if rev_reason is None:
                    raise Conflict("확정된 프로젝트는 그대로 저장할 수 없습니다. 고친 내용은 [차수등록]으로 새 차수로 저장하십시오.")
                for f, label in FROZEN:
                    if head.get(f) not in (None, "") and head[f] != getattr(p, f):
                        errs.add("head", None, f, f"확정된 프로젝트의 {label}은(는) 차수등록으로도 바꿀 수 없습니다.")
                errs.raise_if_any()
                old_state = {"p": ps.clone(p), "deliv": ps.deliv_payload(s, p),
                             "units": int(s.scalar(select(func.count()).select_from(PjUnit).where(PjUnit.pjt_seq == p.pjt_seq)) or 0)}
                p = ps.copy_rev(s, p, rev_reason)
                revised = True
            else:
                if head.get("type_seq") not in (None, "") and head["type_seq"] != p.type_seq:
                    errs.add("head", None, "type_seq", "프로젝트유형은 저장한 뒤 바꿀 수 없습니다.")
                if rev_reason is not None:  # 작성 상태의 차수등록: 화면의 내용을 새 차수로(앞 차수는 이력)
                    errs.raise_if_any()
                    p = ps.copy_rev(s, p, rev_reason)
        apply(p, head, HEAD, is_new=is_new)
        self._check_head(s, p, t, head, errs, is_new)
        if is_new:
            self._assign_no(s, p, t, head, errs)
        errs.raise_if_any()
        if p.sec_grade is None:
            p.sec_grade = DEFAULT_SEC_GRADE
        if p.data_origin is None:
            p.data_origin = DEFAULT_DATA_ORIGIN
        if is_new:
            s.add(p)
            s.flush()
            p.item_seq = ps.create_project_item(s, p, t)
            s.flush()
            self._first_contract_row(s, p, t, sheets)
        else:
            s.flush()
        self._save_sheets(ctx, p, t, sheets, revised)
        ps.recompute_totals(s, p)
        self._cost_center(s, p, t, is_new)
        if head.get("attach_group_seq"):
            attach.claim(head["attach_group_seq"], "pj_project", p.pjt_seq, user_seq=ctx.user.user_seq, session=s)
        s.flush()
        msg = f"프로젝트 {p.pjt_no}를 저장했습니다."
        if revised:
            changed = ps.changed_between(s, old_state["p"], p, old_state["units"], old_state["deliv"])
            ps.pms_event(s, p, "확정", ps.next_state_seq(s, p.pjt_seq), changed=changed)
            msg = f"프로젝트 {p.pjt_no}를 차수 {p.rev}로 저장했습니다. PMS에 변경을 알립니다."
        elif rev_reason is not None:
            msg = f"프로젝트 {p.pjt_no}를 차수 {p.rev}로 저장했습니다."
        elif ps.status_of(p) == "작성":
            from ...sy.services import is_confirm_used

            if not is_confirm_used("프로젝트", session=s):  # 확정기능을 쓰지 않는 회사는 저장 즉시 확정(4.2절)
                why = ps.confirm_project(s, p, user)
                msg += " 확정했습니다." if not why else " 확정 점검에 걸려 작성 상태로 둡니다: " + " ".join(why)
        return {"key": {"pjt_seq": p.pjt_seq, "rev": p.rev}, "message": msg}

    def _open_for_save(self, ctx: ScreenContext, head: dict) -> PjProject:
        s = ctx.session
        seq = int(head["pjt_seq"])
        p = s.get(PjProject, (seq, head["rev"])) if head.get("rev") else pj.current_project(s, seq)
        if p is None:
            raise NotFound("프로젝트가 없습니다. 다시 조회하십시오.")
        if not p.is_current:
            raise Conflict("앞 차수는 고칠 수 없습니다. 현재 차수를 여십시오.")
        if not ps.can_see(s, p, ctx.user):
            from plant_common.errors import Forbidden

            raise Forbidden(f"프로젝트 {p.pjt_no}에 대한 권한이 없습니다.")
        check_updated_at(p, head.get("updated_at"))
        if ps.status_of(p) in ("완료", "중단"):
            raise Conflict(f"{ps.status_of(p)}된 프로젝트는 고칠 수 없습니다. 먼저 {ps.status_of(p)}취소하십시오.")
        return p

    def _new_project(self, s, head: dict, errs: Errors) -> tuple[PjProject, PjType]:
        t = s.get(PjType, int(head["type_seq"])) if head.get("type_seq") else None
        if t is None:
            errs.add("head", None, "type_seq", "프로젝트유형을 고르십시오.")
            errs.raise_if_any()
        if t.is_unused:
            errs.add("head", None, "type_seq", "미사용 유형은 새 프로젝트에서 고를 수 없습니다.")
        p = PjProject(pjt_seq=pj.new_pjt_seq(s), rev="00", is_current=True, status_cd=code("7003", "작성", session=s),
                      is_confirmed=False, sales_basis_cd=t.sales_basis_cd, bill_basis_cd=t.bill_basis_cd)
        return p, t

    def _check_head(self, s, p: PjProject, t: PjType, head: dict, errs: Errors, is_new: bool) -> None:
        if p.dom_exp_cd and code_name(p.dom_exp_cd) != "국내":
            errs.add("head", None, "dom_exp_cd", "1차는 내수(국내)만 입력할 수 있습니다.")
        if ps.is_base_currency(s, p.curr_cd):
            p.exch_rate = Decimal(1)
        elif not p.exch_rate or Decimal(p.exch_rate) <= 0:
            errs.add("head", None, "exch_rate", "원화가 아닌 통화는 환율이 필요합니다.")
        dup = s.scalars(select(PjProject.pjt_seq).where(PjProject.pjt_name == p.pjt_name, PjProject.is_current == True,  # noqa: E712
                                                        PjProject.pjt_seq != p.pjt_seq).limit(1)).first()
        if dup is not None:
            errs.add("head", None, "pjt_name", "같은 이름의 프로젝트가 있습니다. 프로젝트명은 중복될 수 없습니다.")
        if p.unit_count and not t.unit_mgmt_yn:
            errs.add("head", None, "unit_count", "호기관리 유형이 아니면 호기수를 넣을 수 없습니다.")
        if p.unit_count is not None and p.unit_count < 0:
            errs.add("head", None, "unit_count", "호기수는 0 이상입니다.")
        if p.sec_grade is not None and p.sec_grade not in SEC_GRADES:
            errs.add("head", None, "sec_grade", "등급은 1(공개)~4(통제기술)입니다.")
        if p.data_origin is not None and p.data_origin not in DATA_ORIGINS:
            errs.add("head", None, "data_origin", "출처는 1(자사)~3(라이선서 제공)입니다.")

    def _assign_no(self, s, p: PjProject, t: PjType, head: dict, errs: Errors) -> None:
        """프로젝트번호(4.5절): 유형의 자동부여를 켜면 `(D)-(A)-(B)`로 채번하고 입력값은 쓰지 않는다. 끄면 사람이 넣은 번호를 쓴다."""
        entered = (head.get("pjt_no") or "").strip()
        no = None
        if t.auto_no_yn and not errs:
            no = next_no("PJT_NO", p.write_date or clock.today(), d=t.type_seq, session=s)
        no = no or entered
        if not no:
            errs.add("head", None, "pjt_no", "프로젝트번호는 필수입니다(이 유형은 자동부여를 쓰지 않습니다).")
            return
        p.pjt_no = no
        dup = s.scalars(select(PjProject.pjt_seq).where(PjProject.pjt_no == no, PjProject.is_current == True,  # noqa: E712
                                                       PjProject.pjt_seq != p.pjt_seq).limit(1)).first()
        if dup is not None:
            errs.add("head", None, "pjt_no", f"프로젝트번호 {no}가 이미 있습니다.")

    def _first_contract_row(self, s, p: PjProject, t: PjType, sheets: dict) -> None:
        """프로젝트별생성이면 처음 저장할 때 계약품목 탭에 프로젝트 품목 한 줄을 넣는다(S15 규칙 1). 수량·단가는 사용자가 넣는다."""
        if code_name(t.item_gen_cd) != "프로젝트별생성" or not p.item_seq or not ps.type_tab_used(s, t.type_seq, "CONTRACT"):
            return
        if any(r.get("_state") == "A" for r in sheets.get("contract", [])):
            return
        it = s.get(DaItem, p.item_seq)
        r = PjContractItem(pjt_seq=p.pjt_seq, rev=p.rev, serl=1, line_kind="품목", item_seq=p.item_seq, spec=it.spec,
                           qty_unit_seq=it.base_unit_seq, qty=Decimal(1), price=Decimal(0))
        s.add(r)
        s.flush()
        ps.recalc_contract(s, p, r)

    def _cost_center(self, s, p: PjProject, t: PjType, is_new: bool) -> None:
        from ...co import services as co

        kw = dict(biz_unit_seq=p.biz_unit_seq, resp_emp_seq=p.resp_emp_seq, resp_dept_seq=p.resp_dept_seq, cc_unused=bool(t.cc_unused_yn))
        if is_new:
            cc = co.create_cost_center(s, "프로젝트", p.pjt_seq, cc_class=t.cc_class_cd, cost_type=t.cc_cost_kind_cd, **kw)
        else:
            cc = co.update_cost_center(s, "프로젝트", p.pjt_seq, cc_class=t.cc_class_cd, cost_type=t.cc_cost_kind_cd, **kw)
        if cc is not None:
            for r in s.scalars(select(PjProject).where(PjProject.pjt_seq == p.pjt_seq)):
                r.cc_seq = cc

    # ------------------------------------------------------------ 탭 저장
    def _save_sheets(self, ctx: ScreenContext, p: PjProject, t: PjType, sheets: dict, revised: bool) -> None:
        s = ctx.session
        parent = {"pjt_seq": p.pjt_seq, "rev": p.rev}
        for sid, tab in TAB_OF_SHEET.items():
            if any(r.get("_state") == "A" for r in sheets.get(sid, [])) and not ps.type_tab_used(s, t.type_seq, tab):
                _err(sid, next(i for i, r in enumerate(sheets[sid]) if r.get("_state") == "A"), "serl",
                     "이 프로젝트유형은 이 탭을 쓰지 않습니다.")
        serl = {"contract": [ps.next_serl_all(s, PjContractItem, p.pjt_seq)], "bill": [ps.next_serl_all(s, PjBillCond, p.pjt_seq)],
                "deliv": [ps.next_serl_all(s, PjDelivItem, p.pjt_seq)]}

        def numbered(sid):
            def _set(obj, row, i):
                if row.get("_state") == "A":
                    obj.serl = serl[sid][0]
                    serl[sid][0] += 1
            return _set

        if sheets.get("contract"):
            self._contract(s, p, sheets["contract"], parent, revised, numbered("contract"))
        if sheets.get("bill"):
            self._bill(s, p, sheets["bill"], parent, revised, numbered("bill"))
        if sheets.get("deliv"):
            self._deliv(s, p, sheets["deliv"], parent, revised, numbered("deliv"))
        for b in ps.rev_rows(s, PjBillCond, p):  # 청구조건 금액은 계약품목 금액을 따라간다
            ps.recalc_bill(s, p, b)
        dangling = [b for b in ps.rev_rows(s, PjBillCond, p) if s.get(PjContractItem, (p.pjt_seq, p.rev, b.contract_serl)) is None]
        if dangling:
            _err("bill", None, "contract_serl", f"계약품목 순번 {dangling[0].contract_serl}이(가) 없습니다. 청구조건이 가리키는 계약품목을 확인하십시오.")
        if sheets.get("unit"):
            self._units(s, p, sheets["unit"], revised)
        s.flush()
        if revised:  # 확정 뒤 차수등록도 7.3절 확정 점검(청구비율 합 100 등)을 다시 돈다
            why = ps.confirm_check(s, p)
            if why:
                raise Invalid("확정 점검에 걸려 차수등록을 할 수 없습니다: " + " ".join(why), [FieldError("head", None, "pjt_name", " ".join(why))])

    def _contract(self, s, p, rows, parent, revised, set_serl) -> None:
        def validate(row, i, errs):
            if revised and row.get("_state") == "A":
                errs.add("contract", i, "serl", "확정된 프로젝트는 차수등록으로 계약품목 행을 더할 수 없습니다. 수량·단가만 바꿀 수 있습니다.")

        def after(obj, row, i):
            set_serl(obj, row, i)
            if obj.line_kind not in ("품목", "설명"):
                _err("contract", i, "line_kind", "구분은 품목 또는 설명입니다.")
            if obj.line_kind == "품목":
                it = s.get(DaItem, obj.item_seq) if obj.item_seq else None
                if it is None:
                    _err("contract", i, "item_seq", "품목 행은 품명을 고르십시오.")
                if (row.get("_state") == "A" or _hist_changed(obj, "item_seq")) and (why := pj.stopped_item_message(s, obj.item_seq)):
                    _err("contract", i, "item_seq", why)
                obj.item_text = None
                obj.spec = obj.spec or it.spec
                obj.qty_unit_seq = obj.qty_unit_seq or it.base_unit_seq
            else:
                if not (obj.item_text or "").strip():
                    _err("contract", i, "item_text", "설명 행은 품명(설명)을 적으십시오.")
                obj.item_seq = None
            if obj.qty is not None and Decimal(obj.qty) < 0 or obj.price is not None and Decimal(obj.price) < 0:
                _err("contract", i, "qty", "수량과 단가는 0 이상입니다.")
            if revised and row.get("_state") == "U" and _hist_changed(obj, "line_kind", "item_seq", "item_text", "qty_unit_seq"):
                _err("contract", i, "item_seq", "확정된 프로젝트의 계약품목은 수량·단가만 바꿀 수 있습니다.")
            ps.recalc_contract(s, p, obj)

        def before_delete(obj, i):
            if revised:
                raise Conflict("확정된 프로젝트는 차수등록으로 계약품목 행을 지울 수 없습니다.")

        save_rows(s, PjContractItem, rows, parent=parent, fields=CONTRACT_COLS, block="contract", validate=validate,
                  before_delete=before_delete, after_apply=after)

    def _bill(self, s, p, rows, parent, revised, set_serl) -> None:
        done = code("1018", "완료", session=s)

        def after(obj, row, i):
            set_serl(obj, row, i)
            if obj.bill_rate is not None and not (Decimal(0) <= Decimal(obj.bill_rate) <= Decimal(100)):
                _err("bill", i, "bill_rate", "청구비율은 0~100입니다.")
            if row.get("_state") == "A":
                obj.progress_cd = code("1018", "작성", session=s)
            orig_amt = _orig(obj, "bill_amt", obj.bill_amt or 0) if row.get("_state") == "U" else None
            if row.get("_state") == "U" and obj.progress_cd == done and _hist_changed(obj, "contract_serl"):
                _err("bill", i, "contract_serl", "청구가 끝난 청구조건은 계약품목을 바꿀 수 없습니다.")
            ps.recalc_bill(s, p, obj)
            if obj.progress_cd == done and orig_amt is not None and Decimal(obj.bill_amt or 0) < orig_amt:
                _err("bill", i, "bill_amt", "청구가 끝난 청구조건은 금액을 줄일 수 없습니다.")

        def before_delete(obj, i):
            if obj.progress_cd == done:
                raise Conflict("청구가 끝난 청구조건은 차수등록으로도 지울 수 없습니다.")

        save_rows(s, PjBillCond, rows, parent=parent, fields=BILL_COLS, block="bill", before_delete=before_delete,
                  after_apply=after)

    def _deliv(self, s, p, rows, parent, revised, set_serl) -> None:
        def after(obj, row, i):
            set_serl(obj, row, i)
            it = s.get(DaItem, obj.item_seq) if obj.item_seq else None
            if it is None:
                _err("deliv", i, "item_seq", "납품품목은 품명을 고르십시오.")
            if (row.get("_state") == "A" or _hist_changed(obj, "item_seq")) and (why := pj.stopped_item_message(s, obj.item_seq)):
                _err("deliv", i, "item_seq", why)
            obj.spec = obj.spec or it.spec
            obj.qty_unit_seq = obj.qty_unit_seq or it.base_unit_seq
            if row.get("_state") == "A":
                obj.deliv_qty = Decimal(0)
                obj.deliv_kind_cd = obj.deliv_kind_cd or code("7005", "예정일", session=s)
            if (obj.qty is not None and Decimal(obj.qty) < 0) or (obj.price is not None and Decimal(obj.price) < 0):
                _err("deliv", i, "qty", "수량과 단가는 0 이상입니다.")
            old_amt = Decimal(obj.amt or 0)
            ps.recalc_deliv(s, p, obj)
            got = Decimal(obj.deliv_qty or 0)
            if got > 0:
                if Decimal(obj.qty or 0) < got:
                    _err("deliv", i, "qty", f"이미 납품한 수량({got})보다 줄일 수 없습니다.")
                if Decimal(obj.amt or 0) < old_amt:
                    _err("deliv", i, "price", "이미 납품한 납품품목은 금액을 줄일 수 없습니다.")
            obj.progress_cd = code("1019", "완료" if got > 0 and got >= Decimal(obj.qty or 0) else "진행중" if got > 0 else "미진행", session=s)

        def before_delete(obj, i):
            if Decimal(obj.deliv_qty or 0) > 0:
                raise Conflict("이미 납품한 납품품목은 차수등록으로도 지울 수 없습니다.")

        save_rows(s, PjDelivItem, rows, parent=parent, fields=DELIV_COLS, block="deliv", before_delete=before_delete,
                  after_apply=after)

    def _units(self, s, p, rows, revised: bool = False) -> None:
        def validate(row, i, errs):
            if row.get("_state") == "A":
                errs.add("unit", i, "unit_no", "호기는 [호기생성]으로만 더할 수 있습니다.")

        def before_delete(obj, i):
            if revised:
                raise Conflict(f"확정된 프로젝트는 차수등록으로 호기를 지울 수 없습니다(호기 {obj.unit_no}). 호기는 더하기만 할 수 있습니다.")
            reason = ps.unit_use_reason(s, obj.unit_seq)
            if obj.is_delivered or reason:
                raise Conflict(f"호기 {obj.unit_no}는 지울 수 없습니다: {reason or '납품한 호기입니다'}.")
            set_item_status(s, obj.item_seq, "중지")

        save_rows(s, PjUnit, rows, parent={"pjt_seq": p.pjt_seq}, fields=UNIT_COLS, block="unit", serl=None, key=["unit_seq"],
                  validate=validate, before_delete=before_delete)
        p.unit_count = int(s.scalar(select(func.count()).select_from(PjUnit).where(PjUnit.pjt_seq == p.pjt_seq)) or 0)

    # ------------------------------------------------------------ 삭제
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        p = ps.get_current(s, int(key["pjt_seq"]), ctx.user)
        return {"message": ps.delete_project(s, p)}

    # ------------------------------------------------------------ 처리 버튼
    def action_new_rev(self, ctx: ScreenContext, key, rows, params) -> dict:
        """[차수등록](4.3절): 화면이 보낸 머리 전체와 탭의 바뀐 행(`ctx.head`·`ctx.sheets`)을 새 차수로 저장한다.
        라우터는 보낸 값의 필수 검사를 하지 않으므로 저장과 같은 필수 검사를 여기서 한다."""
        s = ctx.session
        p = ps.get_current(s, int((key or {}).get("pjt_seq") or 0), ctx.user)
        st = ps.status_of(p)
        if st not in ("작성", "확정"):
            raise Conflict(f"{st}된 프로젝트는 차수를 올릴 수 없습니다.")
        head = dict(ctx.head or {})
        if not head:  # 머리를 보내지 않았으면(화면 밖 호출) 저장된 내용 그대로 새 차수
            head = {k: v for k, v in head_of(s, p).items() if k in {f.name for f in HEAD}}
        if str(head.get("pjt_seq") or "") != str(p.pjt_seq):
            raise Conflict("보낸 머리의 프로젝트가 처리할 문서와 다릅니다. 다시 조회하십시오.")
        head["pjt_seq"], head["rev"] = p.pjt_seq, p.rev
        sheets = ctx.sheets or {}
        errs = Errors()
        required_errors(HEAD, head, "head", None, errs)
        for sid, rows_ in sheets.items():
            cols = self.sheet(sid).columns
            for i, r in enumerate(rows_):
                if r.get("_state") in ("A", "U"):
                    required_errors(cols, r, sid, i, errs)
        errs.raise_if_any("입력값을 확인하십시오.")
        res = self._save_doc(ctx, head, sheets, params["rev_reason"])
        return {"message": res["message"], "open": {"program_id": "FrmWPJProject", "key": res["key"]}}

    def action_make_units(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        p = ps.get_current(s, int((key or {}).get("pjt_seq") or 0), ctx.user)
        st = ps.status_of(p)
        if st in ("완료", "중단"):
            raise Conflict(f"{st}된 프로젝트는 호기를 만들 수 없습니다.")
        revised = False
        if st == "확정":
            reason = (params.get("rev_reason") or "").strip()
            if not reason:
                raise Invalid("확정된 프로젝트는 차수생성사유를 적어야 호기를 더할 수 있습니다(차수등록).",
                              [FieldError("params", None, "rev_reason", "차수생성사유는 필수입니다.")])
            old = ps.clone(p)
            old_deliv = ps.deliv_payload(s, p)
            old_units = int(s.scalar(select(func.count()).select_from(PjUnit).where(PjUnit.pjt_seq == p.pjt_seq)) or 0)
            p = ps.copy_rev(s, p, reason)
            revised = True
        created = ps.make_units(s, p, int(params["unit_count"]))
        if revised:
            ps.pms_event(s, p, "확정", ps.next_state_seq(s, p.pjt_seq), changed=ps.changed_between(s, old, p, old_units, old_deliv))
        return {"message": f"호기 {len(created)}개를 만들었습니다(호기수 {p.unit_count}).",
                "open": {"program_id": "FrmWPJProject", "key": {"pjt_seq": p.pjt_seq, "rev": p.rev}}}

    def action_copy_save(self, ctx: ScreenContext, key, rows, params) -> dict:
        """머리와 탭을 복사한다. 프로젝트번호·호기·확정·활동센터는 복사하지 않는다(S15 규칙 6). 호기 행은 복사하지 않는다."""
        s = ctx.session
        src = ps.get_current(s, int((key or {}).get("pjt_seq") or 0), ctx.user)
        head = {f.name: getattr(src, f.name, None) for f in HEAD if not f.readonly and f.name not in ("pjt_seq", "attach_group_seq", "unit_count")}
        head.update(pjt_name=params["pjt_name"], pjt_no=params.get("pjt_no"), write_date=clock.today(), type_seq=src.type_seq)
        errs = Errors()
        p, t = self._new_project(s, head, errs)
        apply(p, head, HEAD, is_new=True)
        self._check_head(s, p, t, head, errs, True)
        self._assign_no(s, p, t, head, errs)
        errs.raise_if_any()
        p.sec_grade, p.data_origin = src.sec_grade, src.data_origin
        s.add(p)
        s.flush()
        p.item_seq = ps.create_project_item(s, p, t)
        s.flush()
        remap: dict[int, int] = {}
        n = 0
        for c in ps.rev_rows(s, PjContractItem, src):
            if c.unit_seq is not None:
                continue
            n += 1
            remap[c.serl] = n
            s.add(ps.clone(c, pjt_seq=p.pjt_seq, rev=p.rev, serl=n, item_seq=p.item_seq if c.item_seq == src.item_seq and c.item_seq else c.item_seq))
        m = 0
        for b in ps.rev_rows(s, PjBillCond, src):
            if b.contract_serl in remap:
                m += 1
                s.add(ps.clone(b, pjt_seq=p.pjt_seq, rev=p.rev, serl=m, contract_serl=remap[b.contract_serl],
                               progress_cd=code("1018", "작성", session=s)))
        d = 0
        for x in ps.rev_rows(s, PjDelivItem, src):
            if x.unit_seq is None:
                d += 1
                s.add(ps.clone(x, pjt_seq=p.pjt_seq, rev=p.rev, serl=d, deliv_qty=Decimal(0), progress_cd=code("1019", "미진행", session=s),
                               item_seq=p.item_seq if x.item_seq == src.item_seq and x.item_seq else x.item_seq))
        s.flush()
        ps.recompute_totals(s, p)
        self._cost_center(s, p, t, True)
        return {"message": f"프로젝트 {p.pjt_no}로 복사했습니다.",
                "open": {"program_id": "FrmWPJProject", "key": {"pjt_seq": p.pjt_seq, "rev": p.rev}}}

    # ------------------------------------------------------------ Jump
    def jump_to_rev(self, ctx, rows):
        return {"cond": {"pjt_no": (rows[0].get("pjt_no") if rows else None)}}

    def _pjt_cond(self, rows):
        return {"cond": {"pjt_seq": rows[0].get("pjt_seq")}} if rows and rows[0].get("pjt_seq") else {"cond": {}}

    def jump_to_org(self, ctx, rows):
        return self._pjt_cond(rows)

    def jump_to_budget(self, ctx, rows):
        return self._pjt_cond(rows)

    def jump_to_wbs(self, ctx, rows):
        return self._pjt_cond(rows)

    def jump_to_bom(self, ctx, rows):
        return self._pjt_cond(rows)


def _orig(obj, name: str, fallback):
    """이 트랜잭션에서 바뀌기 전의 값(없으면 fallback)."""
    h = inspect(obj).attrs[name].history
    v = (h.deleted or [None])[0]
    return Decimal(v) if v is not None else Decimal(fallback)


_ = (date,)
