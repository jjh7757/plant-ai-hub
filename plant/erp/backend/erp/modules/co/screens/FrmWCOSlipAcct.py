"""원가전표대체계정등록 (ERP 06 5.6절, 3.5절) — 왼쪽 목록 + 오른쪽 상세.

- 왼쪽 시트 `fs`: 재무제표종류명, 원가명세서 구조명, 사용여부. 오른쪽 시트 `items`(왼쪽 행을 고르면): 원가전표 사용계정항목, 계정과목, 비용구분.
  3.5절 행(`co_slip_acct`)이 seed다. 재무제표종류는 시스템이 주므로 사용자가 더하거나 지우지 못하고, 항목 이름도 고정이다.
- 사용여부는 설계서가 재무제표종류 단위로 두었으나 6.5절 테이블은 행마다 칸이 있어, 종류의 모든 행에 같은 값을 쓴다 [자체].
- 프로젝트 재료비계정(원재료·부재료) 행은 재고 계정(`inv_acct_seq`)이 짝으로 필요하다(3.5절·6.5절). 다른 행은 재고 계정을 두지 않는다.
- 계정과목 코드도움은 집합계정(재료비집합계정 등)도 낸다(`co_account`).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Errors, Forbidden
from plant_common.screen import ChangeLog, F, Layout, Screen, ScreenContext, Sheet, check_updated_at, screen

from ....lookups import fill_help
from ...ac.models import AcAccount
from ..master_services import default_struct
from ..models import CoSlipAcct

FS_COLS = [
    F("company_seq", "법인", "int", hidden=True, readonly=True),
    F("fs_kind", "재무제표종류명", readonly=True, width=150),
    F("struct_nm", "원가명세서 구조명", readonly=True, width=190),
    F("use_yn", "사용여부", "check", width=70),
]
ITEM_COLS = [
    F("company_seq", "법인", "int", hidden=True, readonly=True),
    F("fs_kind", "재무제표종류명", hidden=True),
    F("item_code", "원가전표 사용계정항목", readonly=True, width=230),
    F("acct_seq", "계정과목", "help", help="co_account", required=True, width=190),
    F("cost_type", "비용구분", "code", major="3001", width=80),
    F("inv_acct_seq", "짝이 되는 재고 계정", "help", help="co_account", width=190),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
INV_ITEM = "프로젝트 재료비계정"  # 항목 이름이 이것으로 시작하는 행만 재고 계정을 둔다


def _fs_rows(s) -> list[dict]:
    kinds: dict[str, list[CoSlipAcct]] = {}
    for r in s.scalars(select(CoSlipAcct).order_by(CoSlipAcct.fs_kind, CoSlipAcct.item_code)):
        kinds.setdefault(r.fs_kind, []).append(r)
    out = []
    for fs_kind, rows in kinds.items():
        st = default_struct(s, fs_kind)
        out.append({"company_seq": rows[0].company_seq, "fs_kind": fs_kind, "struct_nm": st.form_name if st else None, "use_yn": all(r.use_yn for r in rows)})
    return out


@screen("FrmWCOSlipAcct")
class SlipAcctScreen(Screen):
    name = "원가전표대체계정등록"
    kind = "입력"
    buttons = ["query", "save"]
    layout = Layout(left=["fs"], left_width=420)
    sheets = [
        Sheet(id="fs", label="재무제표 종류", key=["fs_kind"], columns=FS_COLS, row_add=False, row_delete=False, select_query=True),
        Sheet(id="items", label="원가전표 사용계정항목", key=["fs_kind", "item_code"], columns=ITEM_COLS, row_add=False, row_delete=False),
    ]
    change_log = ChangeLog(tables=["co_slip_acct"], key="company_seq")  # 변경 기록의 행 키가 `법인,종류,항목`이라 법인으로 찾는다

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            return {"head": None, "sheets": {"fs": {"rows": _fs_rows(s)}}}
        rows = [{c.name: getattr(r, c.name, None) for c in ITEM_COLS}
                for r in s.scalars(select(CoSlipAcct).where(CoSlipAcct.fs_kind == key.get("fs_kind")).order_by(CoSlipAcct.item_code))]
        fill_help(s, rows, "acct_seq", "co_account")
        fill_help(s, rows, "inv_acct_seq", "co_account")
        return {"head": None, "sheets": {"items": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        n = 0
        for i, r in enumerate(sheets.get("fs", [])):
            if r.get("_state") in ("A", "D"):
                raise Forbidden("재무제표 종류는 시스템이 주는 행이라 더하거나 지울 수 없습니다.")
            if r.get("_state") != "U":
                continue
            rows = list(s.scalars(select(CoSlipAcct).where(CoSlipAcct.fs_kind == r.get("fs_kind"))))
            if not rows:
                errs.add("fs", i, "fs_kind", "재무제표 종류가 없습니다. 다시 조회하십시오.")
                continue
            for x in rows:
                if bool(x.use_yn) != bool(r.get("use_yn")):
                    x.use_yn = bool(r.get("use_yn"))
                    n += 1
        for i, r in enumerate(sheets.get("items", [])):
            if r.get("_state") in ("A", "D"):
                raise Forbidden("원가전표 사용계정항목은 정해진 행이라 더하거나 지울 수 없습니다. 계정과목만 고칩니다.")
            if r.get("_state") != "U":
                continue
            x = s.get(CoSlipAcct, (ctx.user.company_seq, r.get("fs_kind"), r.get("item_code")))
            if x is None:
                errs.add("items", i, "item_code", "원가전표 사용계정항목이 없습니다. 다시 조회하십시오.")
                continue
            check_updated_at(x, r.get("updated_at"))
            acct = s.get(AcAccount, r.get("acct_seq"))
            if acct is None:
                errs.add("items", i, "acct_seq", "없는 계정과목입니다.")
                continue
            inv = None
            if x.item_code.startswith(INV_ITEM):
                inv = s.get(AcAccount, r.get("inv_acct_seq")) if r.get("inv_acct_seq") else None
                if inv is None:
                    errs.add("items", i, "inv_acct_seq", f"{x.item_code}은(는) 짝이 되는 재고 계정이 필요합니다.")
                    continue
            elif r.get("inv_acct_seq"):
                errs.add("items", i, "inv_acct_seq", f"{x.item_code}은(는) 재고 계정을 두지 않습니다.")
                continue
            new = (acct.acct_seq, r.get("cost_type") or acct.cost_type, inv.acct_seq if inv else None)
            if new != (x.acct_seq, x.cost_type, x.inv_acct_seq):
                x.acct_seq, x.cost_type, x.inv_acct_seq = new
                n += 1
        errs.raise_if_any()
        s.flush()
        return {"key": None, "message": f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."}
