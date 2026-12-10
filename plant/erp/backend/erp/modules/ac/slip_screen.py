"""전표입력(5.15절)과 전표입력(자동전표) 창(5.16절)이 함께 쓰는 정의·조회·저장 (ERP 05).

두 화면은 머리·시트·합계·탭이 같다(5.16절 "전표입력과 같은 머리·시트·합계·탭을 쓰는 팝업"). 화면 파일은
`screens/FrmWACSlip.py`·`screens/FrmWACSlipAuto.py`이고 여기의 `SlipScreenBase`를 상속한다.

- 머리: 5.15절 표. `전자결재진행상태`는 `appr_status`를 4.3절 대응으로 바꾼 글(`appr_disp`)이다.
- 시트 `rows`: 행번호·계정과목·비용구분·계정세목·차변·대변·적요·증빙·귀속부서·코스트센터·원가항목·원가항목값·거래처·
  프로젝트(회색)·호기(회색). 합계 행 = 원화계 차변·대변·차대(적요 칸에 `차대 N`).
- 아래 탭: [추가정보] 통화·환율·외화금액·출납예정일(합계 = 외화계), [관리항목정보] 행마다 계정의 관리항목 1~4와 값,
  [원천정보] 원천화면·원천번호. 화면 틀은 위 행과 아래 탭을 묶지 못하므로 아래 두 탭은 행번호로 위 행을 가리키는 시트다.
  저장하면 같은 행번호의 전표 행에 값이 들어간다(새 행도 같은 저장에서 행번호로 채울 수 있다). [자체]
- 규칙(5.15절): ① 저장 조건(7.1절 검사, 마감 7.5절), ② 계정세목 = 관리항목1의 값, ③ 원가항목 → 프로젝트·호기 열(7.3절),
  ④ 결재연동 유형이면 [승인처리] 대신 [결재상신](승인처리는 서버가 거절한다), ⑤ 결재중이면 모든 칸이 잠긴다(서버가 거절한다).
- 5.20절 ⑤ "관리항목만 고치는 일괄 수정은 전표입력 월마감 뒤에도 된다": 저장 요청이 [관리항목정보] 시트만 바꾸면 승인 여부와
  전표입력 월마감을 보지 않고 관리항목값만 고친다(결재 중 잠금과 회계SuperUser 월마감은 본다). [자체 적용 범위]
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.screen import Action, F, Head, Screen, ScreenContext, Sheet, Tab, apply, check_updated_at, save_rows

from ...lookups import fill_help
from ..da.models import DaSlipUnit
from . import services
from . import slip_services as ss
from .codehelps.slip import cost_item_label
from .models import AcAccount, AcClose, AcMgmtItem, AcMgmtItemValue, AcSlip, AcSlipRow, AcSlipType

APPROVE_ACTION = "AC.SLIP.APPROVE"  # 전표 승인처리·승인취소 Action권한(8절)

HEAD_FIELDS = [
    F("slip_seq", "전표", "int", hidden=True),
    F("slip_no", "전표번호", readonly=True),
    F("acct_slip_no", "회계전표번호", readonly=True),
    F("dept_seq", "기표부서", "help", help="dept", default="my_dept"),
    F("emp_seq", "기표자", "help", help="emp", default="my_emp"),
    F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, key_edit=True),
    F("slip_unit_seq", "전표관리단위", "help", help="ac_slip_unit", help_ctx=["acc_unit_seq"], required=True, key_edit=True),
    F("slip_type_seq", "전표유형", "help", help="ac_slip_type", required=True),
    F("acct_date", "회계일", "date", required=True, default="today"),
    F("remark", "비고", width=6),
    F("is_approved", "승인여부", "check", readonly=True),
    F("approved_by_nm", "승인자", readonly=True),
    F("approved_at", "승인일", "datetime", readonly=True),
    F("appr_disp", "전자결재진행상태", readonly=True),
    F("appr_status", "결재상태", "code", major="1008", readonly=True, hidden=True),
    F("origin_program", "원천화면", readonly=True),
    F("origin_no", "원천번호", readonly=True),
    F("origin_kind", "원천종류", readonly=True, hidden=True),
    F("origin_seq", "원천키", "int", readonly=True, hidden=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True, hidden=True),
]

ROW_COLS = [
    F("slip_seq", "전표", "int", hidden=True, readonly=True),
    F("serl", "행번호", "int", required=True, key_edit=True, width=60),
    F("acct_seq", "계정과목", "help", help="account", required=True),
    F("cost_type", "비용구분", "code", major="3001", readonly=True, width=60),
    F("acct_sub_seq", "계정세목", "help", help="ac_mgmt_value", help_ctx=["acct_seq"]),
    F("dr_amt", "차변금액", "amount", amount=True),
    F("cr_amt", "대변금액", "amount", amount=True),
    F("summary", "적요", required=True, width=220),
    F("evidence_cd", "증빙", "code", major="3007"),
    F("own_dept_seq", "귀속부서", "help", help="dept"),
    F("cc_seq", "코스트센터", "help", help="ac_cc"),
    F("cost_item_kind", "원가항목", "code", major="3004", width=70),
    F("cost_item_seq", "원가항목값", "help", help="ac_cost_item", help_ctx=["cost_item_kind"]),
    F("cust_seq", "거래처", "help", help="cust"),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True),
    F("unit_seq", "호기", "help", help="pj_unit", readonly=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True, hidden=True),
]

EXTRA_COLS = [
    F("slip_seq", "전표", "int", hidden=True, readonly=True),
    F("serl", "행번호", "int", required=True, key_edit=True, width=60),
    F("currency", "통화", width=60),
    F("exch_rate", "환율", "price"),
    F("fc_amt", "외화금액", "price"),
    F("due_date", "출납예정일", "date"),
]
EXTRA_NAMES = ("currency", "exch_rate", "fc_amt", "due_date")

MGMT_COLS = [
    F("slip_seq", "전표", "int", hidden=True, readonly=True),
    F("serl", "행번호", "int", required=True, key_edit=True, width=60),
    F("mgmt_no", "순번", "int", required=True, key_edit=True, width=50),
    F("mgmt_name", "관리항목", readonly=True),
    F("mgmt_value", "관리항목값", width=200),
]

SHEETS = [
    Sheet(id="rows", label="전표행", key=["slip_seq", "serl"], columns=ROW_COLS, total_row=True),
    Sheet(id="extra", label="추가정보", key=["slip_seq", "serl"], columns=EXTRA_COLS, row_delete=False, total_row=True),
    Sheet(id="mgmt", label="관리항목정보", key=["slip_seq", "serl", "mgmt_no"], columns=MGMT_COLS, row_delete=False),
]
TABS = [
    Tab(id="t_rows", label="전표", blocks=["rows"]),
    Tab(id="t_extra", label="추가정보", blocks=["extra"]),
    Tab(id="t_mgmt", label="관리항목정보", blocks=["mgmt"]),
    Tab(id="t_origin", label="원천정보", blocks=[], head_fields=["origin_program", "origin_no"]),
]

ACT_APPROVE = Action(id="approve", label="승인처리", need="rw", scope="doc", ask="승인하시겠습니까?", action_cd=APPROVE_ACTION)
ACT_CANCEL = Action(id="cancel_approve", label="승인취소", need="rw", scope="doc", ask="승인을 취소하시겠습니까?",
                    action_cd=APPROVE_ACTION)
ACT_ORIGIN = Action(id="to_origin", label="원천문서", need="read", scope="doc")

EMPTY = {"rows": {"rows": []}, "extra": {"rows": []}, "mgmt": {"rows": []}}


def _changed_rows(rows: list[dict] | None) -> list[dict]:
    return [r for r in (rows or []) if r.get("_state") in ("A", "U", "D")]


def _same(a: Any, b: Any) -> bool:
    norm = (lambda v: None if v in ("", None) else v)
    return norm(a) == norm(b)


class SlipScreenBase(Screen):
    """전표 화면 둘의 공통 처리. 화면 파일이 `@screen`을 붙여 상속한다."""

    head = Head(key=["slip_seq"], fields=HEAD_FIELDS)
    sheets = SHEETS
    tabs = TABS

    # ---------------------------------------------------------------- 조회
    def doc(self, ctx: ScreenContext, slip: AcSlip) -> dict:
        s = ctx.session
        t = ss.slip_type_of(s, slip)
        head = {f.name: getattr(slip, f.name) for f in HEAD_FIELDS if hasattr(AcSlip, f.name)}
        head.update(approved_by_nm=ss.user_name(s, slip.approved_by), appr_disp=ss.appr_display(slip, t),
                    origin_program=t.origin_program, origin_no=ss.origin_no(s, slip.origin_kind, slip.origin_seq),
                    need_appr=bool(t.need_appr), journal_method_nm=ss.method_name(t))
        for f, kind in (("dept_seq", "dept"), ("emp_seq", "emp"), ("acc_unit_seq", "acc_unit"), ("slip_unit_seq", "ac_slip_unit"),
                        ("slip_type_seq", "ac_slip_type")):
            fill_help(s, [head], f, kind)
        return {"head": head, "sheets": self.sheet_blocks(s, ss.slip_rows(s, slip.slip_seq))}

    def sheet_blocks(self, s, rows: list[Any]) -> dict:
        out, extra, mgmt = [], [], []
        dr = cr = 0
        fc = 0
        for r in rows:
            d = {c.name: getattr(r, c.name, None) for c in ROW_COLS}
            acct = s.get(AcAccount, r.acct_seq) if r.acct_seq else None
            d["cost_type"] = getattr(r, "cost_type", None) or (acct.cost_type if acct else None)
            d["cost_item_cd"], d["cost_item_nm"] = cost_item_label(s, r.cost_item_kind, r.cost_item_seq)
            sub = None
            if r.acct_sub_seq and acct is not None and acct.mgmt1_seq:
                sub = s.get(AcMgmtItemValue, (acct.mgmt1_seq, r.acct_sub_seq))
            d["acct_sub_cd"], d["acct_sub_nm"] = (sub.value_code, sub.value_name) if sub else (None, None)
            out.append(d)
            dr += int(r.dr_amt or 0)
            cr += int(r.cr_amt or 0)
            extra.append({"slip_seq": getattr(r, "slip_seq", None), "serl": r.serl,
                          **{n: getattr(r, n, None) for n in EXTRA_NAMES}})
            if getattr(r, "fc_amt", None) is not None:
                fc += (1 if int(r.dr_amt or 0) else -1) * float(r.fc_amt)
            for n in range(1, 5):
                item_seq = getattr(acct, f"mgmt{n}_seq") if acct is not None else None
                if not item_seq:
                    continue
                item = s.get(AcMgmtItem, item_seq)
                label = (item.mgmt_name if item else str(n)) + (" (필수)" if getattr(acct, f"mgmt{n}_req") else "")
                mgmt.append({"slip_seq": getattr(r, "slip_seq", None), "serl": r.serl, "mgmt_no": n, "mgmt_name": label,
                             "mgmt_value": ss.mgmt_value(r, n)})
        for f, kind in (("acct_seq", "account"), ("own_dept_seq", "dept"), ("cc_seq", "ac_cc"), ("cust_seq", "cust"),
                        ("pjt_seq", "pjt"), ("unit_seq", "pj_unit")):
            fill_help(s, out, f, kind)
        return {
            "rows": {"rows": out, "total": {"summary": f"차대 {dr - cr:,}", "dr_amt": dr, "cr_amt": cr}},
            "extra": {"rows": extra, "total": {"currency": "외화계 차대", "fc_amt": f"{fc:.4f}"}},
            "mgmt": {"rows": mgmt},
        }

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        slip = None
        if key and key.get("slip_seq"):
            slip = s.get(AcSlip, int(key["slip_seq"]))
        else:
            q = select(AcSlip).order_by(AcSlip.acct_date.desc(), AcSlip.slip_no.desc())
            if cond.get("acc_unit_seq"):
                q = q.where(AcSlip.acc_unit_seq == cond["acc_unit_seq"])
            if cond.get("slip_no"):
                q = q.where(AcSlip.slip_no == cond["slip_no"].strip())
            slip = s.scalars(q).first()
        if slip is None:
            return {"head": None, "sheets": EMPTY}
        return self.doc(ctx, slip)

    # ---------------------------------------------------------------- 저장
    def get_slip(self, ctx: ScreenContext, key: dict | None) -> AcSlip:
        seq = (key or {}).get("slip_seq")
        slip = ctx.session.get(AcSlip, int(seq)) if seq else None
        if slip is None:
            raise NotFound("전표가 없습니다. 먼저 저장하거나 조회하십시오.")
        return slip

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict[str, list[dict]]) -> dict:
        s = ctx.session
        if head is None:
            raise Invalid("전표 머리가 없습니다.")
        rows_req, extra_req, mgmt_req = (_changed_rows(sheets.get(k)) for k in ("rows", "extra", "mgmt"))
        sup = ss.is_super(s, ctx.user)
        slip = s.get(AcSlip, int(head["slip_seq"])) if head.get("slip_seq") else None
        if head.get("slip_seq") and slip is None:
            raise NotFound("전표가 없습니다. 다시 조회하십시오.")
        if slip is None:
            return self.create(ctx, head, rows_req, extra_req, mgmt_req, sup)
        check_updated_at(slip, head.get("updated_at"))
        if mgmt_req and not rows_req and not extra_req and not self.head_changed(slip, head):
            return self.save_mgmt_only(ctx, slip, mgmt_req)
        t_old = ss.slip_type_of(s, slip)
        reason = ss.edit_lock_reason(s, slip)
        if reason:
            raise Conflict(reason)
        if t_old.ctl_no_edit:
            raise Conflict(f"전표유형 {t_old.slip_type_name}은 전표에서 변경할 수 없습니다(원천 화면에서 처리하십시오).")
        old_rows = ss.slip_rows(s, slip.slip_seq)
        ss.ensure_open(s, t_old, slip.acc_unit_seq, slip.acct_date, op="write", has_cost=ss.has_cost_account(s, old_rows),
                       super_user=sup)
        old_sig = ss.amount_signature(old_rows)
        t = s.get(AcSlipType, head.get("slip_type_seq") or slip.slip_type_seq)
        if t is None:
            raise NotFound("전표유형이 없습니다.")
        if t.slip_type_seq != t_old.slip_type_seq and not (
                ss.method_name(t_old) == "수기분개" and ss.method_name(t) == "수기분개" and t.use_yn):
            raise Conflict("전표유형은 사용 중인 수기분개 유형끼리만 바꿀 수 있습니다.")
        if t_old.ctl_no_date_change and head.get("acct_date") and head["acct_date"] != slip.acct_date:
            raise Conflict(f"전표유형 {t_old.slip_type_name}은 회계일 변경불가라 회계일을 고칠 수 없습니다.")
        old_date = slip.acct_date
        apply(slip, head, HEAD_FIELDS, is_new=False)
        if slip.acct_date != old_date:  # 4.6절 전표번호는 회계일 기준. 승인 전 전표(위 잠금 검사를 지났다)만 여기까지 온다
            slip.slip_no = ss.new_slip_no(s, slip.acct_date, slip.acc_unit_seq, slip.slip_unit_seq)
        self.fix_appr_status(s, slip, t)
        rows, notices = self.save_rows(ctx, slip, t, rows_req, extra_req, mgmt_req)
        if t.ctl_no_amt_change and ss.amount_signature(rows) != old_sig:
            raise Conflict(f"전표유형 {t.slip_type_name}은 계정금액 변경불가라 계정과목·차변·대변을 고칠 수 없습니다.")
        return self.finish(ctx, slip, t, rows, rows_req, notices, sup)

    def head_changed(self, slip: AcSlip, head: dict) -> bool:
        return any(f in head and not _same(head.get(f), getattr(slip, f))
                   for f in ("dept_seq", "emp_seq", "acct_date", "remark", "slip_type_seq"))

    def fix_appr_status(self, s, slip: AcSlip, t: AcSlipType) -> None:
        if t.need_appr and not slip.appr_status:
            slip.appr_status = code("1008", "상신전", session=s)
        elif not t.need_appr and code_name(slip.appr_status) in ("상신전", "반려"):
            slip.appr_status = None

    def create(self, ctx: ScreenContext, head: dict, rows_req, extra_req, mgmt_req, sup: bool) -> dict:
        """새 전표(수기분개 유형만, 5.15절). 자동전표 유형은 원천 화면의 [전표처리]로 만든다(4.4절)."""
        s = ctx.session
        t = s.get(AcSlipType, head["slip_type_seq"])
        if t is None:
            raise NotFound("전표유형이 없습니다.")
        if not t.use_yn:
            raise Conflict(f"전표유형 {t.slip_type_name}은 사용 중지되었습니다.")
        if ss.method_name(t) != "수기분개":
            raise Conflict(f"전표유형 {t.slip_type_name}은 자동전표 유형이라 원천 화면의 [전표처리]로 만듭니다.")
        su = s.get(DaSlipUnit, head["slip_unit_seq"])
        if su is None or su.acc_unit_seq != head["acc_unit_seq"]:
            raise Invalid("전표관리단위가 회계단위의 것이 아닙니다.", [_err("head", None, "slip_unit_seq", "전표관리단위가 회계단위의 것이 아닙니다.")])
        slip = AcSlip(slip_no=ss.new_slip_no(s, head["acct_date"], head["acc_unit_seq"], head["slip_unit_seq"]),
                      biz_unit_seq=ctx.user.biz_unit_seq, dr_total=0, cr_total=0, is_approved=False)
        apply(slip, head, HEAD_FIELDS, is_new=True)
        slip.emp_seq = slip.emp_seq or ctx.user.emp_seq  # 기표자·기표부서를 비우면 저장한 사람(화면 기본값과 같다)
        slip.dept_seq = slip.dept_seq or ctx.user.dept_seq
        self.fix_appr_status(s, slip, t)
        s.add(slip)
        s.flush()
        rows, notices = self.save_rows(ctx, slip, t, rows_req, extra_req, mgmt_req)
        return self.finish(ctx, slip, t, rows, rows_req, notices, sup)

    def save_rows(self, ctx: ScreenContext, slip: AcSlip, t: AcSlipType, rows_req, extra_req, mgmt_req):
        s = ctx.session
        existing = {r.serl for r in ss.slip_rows(s, slip.slip_seq)}
        deleting = {r.get("serl") for r in rows_req if r.get("_state") == "D"}
        seen: set[int] = set()

        def check(row: dict, i: int, errs: Errors) -> None:
            if row.get("_state") == "A":
                n = row.get("serl")
                if n in seen or (n in existing and n not in deleting):
                    errs.add("rows", i, "serl", f"행번호 {n}이(가) 이미 있습니다.")
                seen.add(n)

        save_rows(s, AcSlipRow, rows_req, parent={"slip_seq": slip.slip_seq}, fields=ROW_COLS, block="rows", validate=check)
        by_serl = {r.serl: r for r in ss.slip_rows(s, slip.slip_seq)}
        errs = Errors()
        for i, row in enumerate(extra_req):
            if row.get("_state") == "D":
                continue
            r = by_serl.get(row.get("serl"))
            if r is None:
                errs.add("extra", i, "serl", f"행번호 {row.get('serl')}이(가) 전표 행에 없습니다.")
                continue
            for n in EXTRA_NAMES:
                if n in row:
                    setattr(r, n, row[n])
        self.apply_mgmt(s, by_serl, mgmt_req, errs)
        errs.raise_if_any()
        rows = ss.slip_rows(s, slip.slip_seq)
        notices: list[str] = []
        for r in rows:
            acct = s.get(AcAccount, r.acct_seq)
            r.cost_type = acct.cost_type if acct else None
            if r.acct_sub_seq and acct is not None and acct.mgmt1_seq:  # 5.15절 ②: 계정세목 = 관리항목1의 값
                v = s.get(AcMgmtItemValue, (acct.mgmt1_seq, r.acct_sub_seq))
                if v is not None:
                    r.mgmt1_value = v.value_name
            ss.normalize_row(s, r, notices)
        s.flush()
        return rows, notices

    def apply_mgmt(self, s, by_serl: dict, mgmt_req: list[dict], errs: Errors) -> None:
        for i, row in enumerate(mgmt_req):
            if row.get("_state") == "D":
                continue
            r = by_serl.get(row.get("serl"))
            n = int(row.get("mgmt_no") or 0)
            acct = s.get(AcAccount, r.acct_seq) if r is not None else None
            if r is None:
                errs.add("mgmt", i, "serl", f"행번호 {row.get('serl')}이(가) 전표 행에 없습니다.")
            elif not (1 <= n <= 4) or acct is None or not getattr(acct, f"mgmt{n}_seq"):
                errs.add("mgmt", i, "mgmt_no", f"행 {r.serl:03d}의 계정에 관리항목 {n}이(가) 없습니다.")
            else:
                v = row.get("mgmt_value")
                setattr(r, f"mgmt{n}_value", None if v in (None, "") else str(v)[:100])

    def finish(self, ctx: ScreenContext, slip: AcSlip, t: AcSlipType, rows: list[AcSlipRow], rows_req: list[dict],
               notices: list[str], sup: bool) -> dict:
        s = ctx.session
        pos = {r.get("serl"): i for i, r in enumerate(rows_req) if r.get("_state") in ("A", "U")}
        errs = ss.validate_rows(s, t, rows, user=ctx.user, index_of=lambda i, r: pos.get(r.serl))
        errs.raise_if_any()
        ss.ensure_open(s, t, slip.acc_unit_seq, slip.acct_date, op="write", has_cost=ss.has_cost_account(s, rows), super_user=sup)
        ss.refresh_totals(s, slip)
        msg = "저장했습니다."
        if t.auto_approve:
            ss.approve(s, slip, t, user_seq=ctx.user.user_seq, approve_date=None, by_appr=False, super_user=sup, user=ctx.user)
            msg = f"저장하고 승인했습니다(회계전표번호 {slip.acct_slip_no})."
        return {"key": {"slip_seq": slip.slip_seq}, "message": " ".join([msg, *notices])}

    def save_mgmt_only(self, ctx: ScreenContext, slip: AcSlip, mgmt_req: list[dict]) -> dict:
        """5.20절 ⑤ 관리항목만 고치는 수정: 승인·전표입력 월마감과 상관없이 된다. 결재 잠금과 회계SuperUser 월마감은 본다."""
        s = ctx.session
        from ..sy.appr import assert_editable

        assert_editable(ss.DOC_KIND, slip.slip_seq, slip.appr_status, session=s)
        close = s.get(AcClose, (slip.acc_unit_seq, slip.acct_date.strftime("%Y%m")))
        if close is not None and close.super_closed:
            raise Conflict(f"{ss._ym_text(slip.acct_date)}은 회계SuperUser 월마감이 끝나 전표를 바꿀 수 없습니다.")
        by_serl = {r.serl: r for r in ss.slip_rows(s, slip.slip_seq)}
        errs = Errors()
        self.apply_mgmt(s, by_serl, mgmt_req, errs)
        errs.raise_if_any()
        t = ss.slip_type_of(s, slip)
        bad = [e for e in ss.validate_rows(s, t, list(by_serl.values())).items if e.field == "mgmt"]
        if bad:
            raise Invalid(bad[0].message, [_err("mgmt", None, "mgmt_value", e.message) for e in bad])
        s.flush()
        return {"key": {"slip_seq": slip.slip_seq}, "message": "관리항목을 고쳤습니다."}

    # ---------------------------------------------------------------- 삭제 (4.4절)
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        slip = self.get_slip(ctx, key)
        t = ss.slip_type_of(s, slip)
        if t.ctl_no_delete:
            raise Conflict(f"전표유형 {t.slip_type_name}은 전표에서 삭제할 수 없습니다. 원천 화면에서 전표취소하십시오.")
        res = services.delete_auto_slip(s, slip.slip_seq, notify_origin=True, user_seq=ctx.user.user_seq)
        if not res.ok:
            raise Conflict(res.reason or "전표를 지울 수 없습니다.")
        return {"message": f"전표 {res.slip_no}를 지웠습니다."}

    # ---------------------------------------------------------------- 버튼
    def action_approve(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        slip = self.get_slip(ctx, key)
        ss.approve(s, slip, ss.slip_type_of(s, slip), user_seq=ctx.user.user_seq, approve_date=None, by_appr=False,
                   super_user=ss.is_super(s, ctx.user), user=ctx.user)
        return {"message": f"승인했습니다(회계전표번호 {slip.acct_slip_no}).", "result": {"acct_slip_no": slip.acct_slip_no}}

    def action_cancel_approve(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        slip = self.get_slip(ctx, key)
        ss.cancel_approval(s, slip, ss.slip_type_of(s, slip), user_seq=ctx.user.user_seq, super_user=ss.is_super(s, ctx.user))
        return {"message": "승인을 취소했습니다."}

    def action_to_origin(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        slip = self.get_slip(ctx, key)
        t = ss.slip_type_of(s, slip)
        view = ss.origin_view(s, slip.origin_kind, slip.origin_seq)
        if view is not None:  # 결산 전표(COCLOSE): 원천 키를 풀어 그 달·구분의 결산전표처리 화면을 연다
            if view["open"] is None:
                raise Conflict("원천 결산 실행이 없는 전표입니다.")
            return {"message": "원천 문서를 엽니다.", "open": view["open"]}
        spec = ss.ORIGIN_DOCS.get(slip.origin_kind or "")
        if not slip.origin_kind or slip.origin_seq is None or not t.origin_program or spec is None:
            raise Conflict("원천 문서가 없는 전표입니다.")
        return {"message": "원천 문서를 엽니다.", "open": {"program_id": t.origin_program, "key": {spec[1]: slip.origin_seq}}}


def _err(block, row, field, msg):
    from plant_common.errors import FieldError

    return FieldError(block, row, field, msg)

