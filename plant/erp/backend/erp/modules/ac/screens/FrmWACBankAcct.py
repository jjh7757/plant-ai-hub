"""금융기관계좌등록 (ERP 05 5.11절) — 프로세스 메뉴 `ACB-001` [회계] 기본정보.

머리 없이 시트 하나. 계좌번호는 이 화면의 읽고쓰기 권한자에게만 전부 보이고(8절), 읽기만 있는 사람에게는 뒤 4자리만 보인다(엑셀도 같다).
읽기만 있는 사람은 저장할 수 없으므로 가려진 값이 다시 저장되는 일은 없다.

조회조건(설계서에 없다): 회계단위, 미사용 포함. [자체]
규칙(설계서에 없어 정했다 [자체]): 같은 회계단위에서 같은 금융기관·계좌번호는 하나뿐이다. 기본입금계좌는 회계단위마다 사용 중인 계좌 하나까지다.
연결계정과목은 사용 중이고 기표할 수 있는 계정이어야 한다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Errors, FieldError, Invalid
from plant_common.screen import F, Screen, ScreenContext, Sheet, save_rows, screen

from ....lookups import fill_help
from ..models import AcAccount, AcBankAccount

COLS = [
    F("bank_acct_seq", "계좌", "int", hidden=True),
    F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="@cond.acc_unit_seq", width=100),
    F("bank_name", "금융기관", required=True, width=110),
    F("branch_name", "지점", width=100),
    F("account_no", "계좌번호", required=True, width=150),
    F("deposit_kind", "예금종류", "code", major="3012", width=80),
    F("acct_seq", "연결계정과목", "help", help="account", required=True, width=140),
    F("io_use", "입출금용도", "code", major="3013", width=80),
    F("is_default_in", "기본입금계좌", "check", width=80),
    F("use_yn", "사용여부", "check", default=True, width=60),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def mask_account_no(v: str | None) -> str | None:
    """뒤 4자리만 남기고 가린다."""
    if not v:
        return v
    return "*" * max(len(v) - 4, 0) + v[-4:]


@screen("FrmWACBankAcct")
class BankAcctScreen(Screen):
    name = "금융기관계좌등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    cond = [F("acc_unit_seq", "회계단위", "help", help="acc_unit"), F("include_unused", "미사용 포함", "check")]
    sheets = [Sheet(id="sheet1", label="금융기관 계좌", key=["bank_acct_seq"], columns=COLS)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(AcBankAccount).order_by(AcBankAccount.acc_unit_seq, AcBankAccount.bank_acct_seq)
        if cond.get("acc_unit_seq"):
            q = q.where(AcBankAccount.acc_unit_seq == cond["acc_unit_seq"])
        if not cond.get("include_unused"):
            q = q.where(AcBankAccount.use_yn == True)  # noqa: E712
        rows = [{f.name: getattr(b, f.name) for f in COLS} for b in s.scalars(q)]
        if not ctx.auth.can_rw:
            for r in rows:
                r["account_no"] = mask_account_no(r["account_no"])
        fill_help(s, rows, "acc_unit_seq", "acc_unit")
        fill_help(s, rows, "acct_seq", "account")
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        seen: set[tuple] = set()

        def validate(row: dict, i: int, errs: Errors) -> None:
            cur = s.get(AcBankAccount, row.get("bank_acct_seq")) if row.get("_state") == "U" else None
            unit = row.get("acc_unit_seq") if cur is None else cur.acc_unit_seq
            no = (row.get("account_no") or "").strip()
            row["account_no"] = no
            ident = (unit, (row.get("bank_name") or "").strip(), no)
            dup = s.scalars(select(AcBankAccount).where(AcBankAccount.acc_unit_seq == unit, AcBankAccount.bank_name == ident[1],
                                                        AcBankAccount.account_no == no)).first()
            if ident in seen or (dup is not None and dup.bank_acct_seq != row.get("bank_acct_seq")):
                errs.add("sheet1", i, "account_no", f"같은 회계단위에 같은 금융기관의 계좌번호 {no}가 이미 있습니다.")
            seen.add(ident)
            a = s.get(AcAccount, row.get("acct_seq")) if row.get("acct_seq") else None
            if a is None:
                errs.add("sheet1", i, "acct_seq", "연결계정과목을 찾을 수 없습니다.")
            elif not a.use_yn or not a.is_postable:
                errs.add("sheet1", i, "acct_seq", f"계정 {a.acct_name}은 사용 중이고 기표할 수 있는 계정이어야 합니다.")

        saved = save_rows(s, AcBankAccount, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["bank_acct_seq"], validate=validate)
        # 기본입금계좌는 회계단위마다 사용 중인 계좌 하나까지
        touched = {b.acc_unit_seq for b in saved}
        for unit in touched:
            defaults = list(s.scalars(select(AcBankAccount).where(AcBankAccount.acc_unit_seq == unit, AcBankAccount.is_default_in == True,  # noqa: E712
                                                                  AcBankAccount.use_yn == True)))  # noqa: E712
            if len(defaults) > 1:
                idx = next((i for i, r in enumerate(rows) if r.get("_state") in ("A", "U") and r.get("is_default_in")), None)
                raise Invalid("기본입금계좌는 회계단위마다 하나만 정할 수 있습니다.",
                              [FieldError("sheet1", idx, "is_default_in", "기본입금계좌가 둘 이상입니다. 다른 계좌의 기본입금계좌를 먼저 끄십시오.")])
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}
