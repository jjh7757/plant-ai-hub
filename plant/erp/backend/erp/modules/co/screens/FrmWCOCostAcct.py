"""원가계정등록 (ERP 06 5.5절, 3.4절) — 처리 버튼 셋과 시트 둘.

- 버튼: [등록된 원가계정 취소], [변경된 원가계정과목 명칭반영], [회계 계정 원가계정으로 등록]. 버튼은 시트의 `선택`을 체크한 행에 일한다
  (화면 틀이 바뀐 행을 `sheets`로 같이 보낸다. 규격: `Action.send`).
- 조회조건: 원가계정과목, ☐명칭이 변경된 원가계정과목만 조회.
- 시트 `registered` `등록된 원가계정`: 선택, 원가계정과목, 원가계정과목(변경), 생성일, 계정과목, 비용구분, 원가요소(회색).
  재무 계정(`ac_account`)의 이름이 바뀌면 `원가계정과목(변경)`에 새 이름(`재무 계정 이름(비용구분)`)이 보이고 `name_changed`가 켜진다.
- 시트 `unregistered` `미등록 계정정보`: 선택, 원가계정과목, 계정과목, 비용구분, 관리항목값. 원가계정범위에 든 계정 중 아직 원가계정이 없는 것이다.
  원가요소는 범위의 종류(재료비·노무비·경비)에서 정해진다(5.5절 규칙).
- 취소는 결산 결과·배부방법·02 프로젝트예산구조가 쓰는 원가계정에는 막는다(`master_services.cost_acct_in_use`) [자체].
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Invalid
from plant_common.screen import Action, ChangeLog, F, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...ac.models import AcAccount
from ..master_services import cost_acct_in_use, cost_acct_name, cost_scope_accounts, default_is_outsource
from ..models import CoCostAcct

REG_COLS = [
    F("sel", "선택", "check", width=50),
    F("cost_acct_seq", "원가계정", "int", hidden=True),
    F("cost_acct_name", "원가계정과목", readonly=True, width=200),
    F("new_name", "원가계정과목(변경)", readonly=True, width=200),
    F("reg_date", "생성일", "date", readonly=True, width=100),
    F("acct_seq", "계정과목", "help", help="co_account", readonly=True, width=180),
    F("cost_type", "비용구분", "code", major="3001", readonly=True, width=70),
    F("cost_elem", "원가요소", "code", major="8003", readonly=True, width=80),
    F("is_outsource", "외주가공비", "check", readonly=True, width=80),
]
UNREG_COLS = [
    F("sel", "선택", "check", width=50),
    F("cost_acct_name", "원가계정과목", readonly=True, width=200),
    F("acct_seq", "계정과목", "help", help="co_account", readonly=True, width=180),
    F("cost_type", "비용구분", "code", major="3001", readonly=True, width=70),
    F("mgmt_value", "관리항목값", readonly=True, width=120),
    F("cost_elem", "원가요소", "code", major="8003", readonly=True, width=80),
]


def _picked(ctx: ScreenContext, rows: list[dict], sheet_id: str) -> list[dict]:
    """버튼이 일할 행: 화면이 같이 보낸 시트의 `선택`을 체크한 행. 화면 틀이 보내지 않으면 요청의 `rows`."""
    sheets = getattr(ctx, "sheets", None)
    if sheets and sheet_id in sheets:
        return [r for r in sheets[sheet_id] if r.get("sel")]
    return [r for r in rows if r.get("sel", True)]


@screen("FrmWCOCostAcct")
class CostAcctScreen(Screen):
    name = "원가계정등록"
    kind = "입력"
    buttons = ["query"]
    actions = [
        Action(id="cancel", label="등록된 원가계정 취소", need="rw", scope="none", send=["sheets"],
               ask="선택한 원가계정의 등록을 취소할까요?"),
        Action(id="apply_name", label="변경된 원가계정과목 명칭반영", need="rw", scope="none", send=["sheets"]),
        Action(id="register", label="회계 계정 원가계정으로 등록", need="rw", scope="none", send=["sheets"]),
    ]
    cond = [F("cost_acct_name", "원가계정과목"), F("only_changed", "명칭이 변경된 원가계정과목만 조회", "check")]
    sheets = [
        Sheet(id="registered", label="등록된 원가계정", key=["cost_acct_seq"], columns=REG_COLS, row_add=False, row_delete=False),
        Sheet(id="unregistered", label="미등록 계정정보", key=["acct_seq"], columns=UNREG_COLS, row_add=False, row_delete=False),
    ]
    change_log = ChangeLog(tables=["co_cost_acct"], key="cost_acct_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        accts = {a.acct_seq: a for a in s.scalars(select(AcAccount))}
        text = (cond.get("cost_acct_name") or "").strip()
        reg, registered_accts = [], set()
        for ca in s.scalars(select(CoCostAcct).order_by(CoCostAcct.cost_acct_seq)):
            registered_accts.add(ca.acct_seq)
            a = accts.get(ca.acct_seq)
            new = cost_acct_name(a.acct_name, ca.cost_type) if a else None
            changed = bool(a and new != ca.cost_acct_name)
            if ca.name_changed != changed:
                ca.name_changed = changed
            if text and text not in ca.cost_acct_name:
                continue
            if cond.get("only_changed") and not changed:
                continue
            reg.append({"sel": False, "cost_acct_seq": ca.cost_acct_seq, "cost_acct_name": ca.cost_acct_name,
                        "new_name": new if changed else None, "reg_date": ca.reg_date, "acct_seq": ca.acct_seq,
                        "cost_type": ca.cost_type, "cost_elem": ca.cost_elem, "is_outsource": bool(ca.is_outsource)})
        unreg = []
        if not cond.get("only_changed"):
            for acct_seq, kind in sorted(cost_scope_accounts(s).items(), key=lambda kv: accts[kv[0]].acct_code if kv[0] in accts else ""):
                a = accts.get(acct_seq)
                if a is None or acct_seq in registered_accts:
                    continue
                name = cost_acct_name(a.acct_name, a.cost_type)
                if text and text not in name:
                    continue
                unreg.append({"sel": False, "cost_acct_name": name, "acct_seq": acct_seq, "cost_type": a.cost_type,
                              "mgmt_value": None, "cost_elem": code("8003", kind, session=s)})
        s.flush()
        fill_help(s, reg, "acct_seq", "co_account")
        fill_help(s, unreg, "acct_seq", "co_account")
        return {"head": None, "sheets": {"registered": {"rows": reg}, "unregistered": {"rows": unreg}}}

    # ---------- 버튼 ----------
    def action_register(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        picked = _picked(ctx, rows, "unregistered")
        if not picked:
            raise Invalid("등록할 계정을 미등록 계정정보에서 선택하십시오.")
        scope = cost_scope_accounts(s)
        done = 0
        for r in picked:
            a = s.get(AcAccount, r.get("acct_seq"))
            if a is None or a.acct_seq not in scope:
                raise Conflict(f"{a.acct_name if a else r.get('acct_seq')}은(는) 원가계정범위에 들지 않은 계정입니다.")
            if s.scalars(select(CoCostAcct).where(CoCostAcct.acct_seq == a.acct_seq)).first() is not None:
                continue
            s.add(CoCostAcct(cost_acct_name=cost_acct_name(a.acct_name, a.cost_type), acct_seq=a.acct_seq, cost_type=a.cost_type,
                             cost_elem=code("8003", scope[a.acct_seq], session=s), name_changed=False, reg_date=clock.today(),
                             is_outsource=default_is_outsource(a.acct_name)))
            done += 1
        s.flush()
        return {"message": f"원가계정으로 등록했습니다({done}건)."}

    def action_cancel(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        picked = _picked(ctx, rows, "registered")
        if not picked:
            raise Invalid("취소할 원가계정을 등록된 원가계정에서 선택하십시오.")
        done = 0
        for r in picked:
            ca = s.get(CoCostAcct, r.get("cost_acct_seq"))
            if ca is None:
                continue
            used = cost_acct_in_use(s, ca.cost_acct_seq, ca.acct_seq)
            if used:
                raise Conflict(f"{ca.cost_acct_name}은(는) {used}에 쓰여 등록을 취소할 수 없습니다.")
            s.delete(ca)
            done += 1
        s.flush()
        return {"message": f"원가계정 등록을 취소했습니다({done}건)."}

    def action_apply_name(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        picked = _picked(ctx, rows, "registered")
        if not picked:
            raise Invalid("명칭을 반영할 원가계정을 등록된 원가계정에서 선택하십시오.")
        done = 0
        for r in picked:
            ca = s.get(CoCostAcct, r.get("cost_acct_seq"))
            a = s.get(AcAccount, ca.acct_seq) if ca else None
            if ca is None or a is None:
                continue
            new = cost_acct_name(a.acct_name, ca.cost_type)
            if new != ca.cost_acct_name:
                ca.cost_acct_name = new
                ca.name_changed = False
                done += 1
        s.flush()
        return {"message": f"원가계정과목 명칭을 반영했습니다({done}건)." if done else "명칭이 바뀐 원가계정이 없습니다."}
