"""실행예산 화면 시험(S27~S29)이 같이 쓰는 도우미.

```python
from .budgetkit import accts, save_budget, open_budget, confirm_direct, gw_flow
```
"""

from __future__ import annotations

import json
from decimal import Decimal

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.integration import accounts
from plant_common.integration.signing import derive_sign_key, sign_headers

from erp.modules.ifm.models import IfAccount
from erp.modules.pj.models import PjBom, PjBudget, PjBudgetAcct, PjBudgetRow, PjOrg, PjProject, PjResource

P = "/api/v1/pj/FrmWPJBudget"
LIST = "/api/v1/pj/FrmWPJBudgetList"
CONF = "/api/v1/pj/FrmWPJBudgetConfirm"
DOC = "PjtBudget"


def accts(db) -> dict[str, int]:
    """2레벨 예산과목 이름 → 키(seed의 10개)."""
    with db() as s:
        return {a.acct_name: a.budget_acct_seq for a in s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_level == 2))}


def level1(db) -> int:
    with db() as s:
        return s.scalars(select(PjBudgetAcct.budget_acct_seq).where(PjBudgetAcct.acct_level == 1)).first()


def head_of(pjt, **over) -> dict:
    """새 실행예산 머리. `pjt`는 `PjtInfo`이고 `bu`(사업단위)를 `with_bu`로 붙여 둔다."""
    return {"pjt_seq": pjt.pjt_seq, "biz_unit_seq": getattr(pjt, "bu", None), "write_date": "2026-12-09", **over}


def with_bu(db, pjt):
    with db() as s:
        pjt.bu = s.scalars(select(PjProject.biz_unit_seq).where(PjProject.pjt_seq == pjt.pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
    return pjt


def row(acct: int, amt, **kw) -> dict:
    return {"_state": "A", "budget_acct_seq": acct, "req_amt": amt, **kw}


def save_budget(c, pjt, rows: list[dict], *, status: int = 200, **head):
    r = c.post(f"{P}/save", json={"head": head_of(pjt, **head), "sheets": {"rows": rows}})
    assert r.status_code == status, r.text
    return r.json()


def open_budget(c, **key) -> dict:
    r = c.post(f"{P}/query", json={"cond": {}, "key": key})
    assert r.status_code == 200, r.text
    return r.json()


def budget_row(db, budget_seq: int) -> PjBudget:
    with db() as s:
        b = s.get(PjBudget, budget_seq)
        s.expunge(b)
        return b


def budget_rows(db, budget_seq: int) -> dict[int, PjBudgetRow]:
    with db() as s:
        rows = list(s.scalars(select(PjBudgetRow).where(PjBudgetRow.budget_seq == budget_seq)))
        s.expunge_all()
        return {r.budget_acct_seq: r for r in rows}


def confirm_direct(db, budget_seq: int):
    """결재 없이 확정 상태로 만든다(시험용 — 결재·S29 흐름은 따로 시험한다)."""
    from erp.modules.pj import budget_services as bs

    with db() as s:
        bs.confirm_budget(s, budget_seq, None)


def make_org(db, pjt_seq: int, amt: int, acct_seq: int | None):
    with db() as s:
        r = PjResource(res_name=f"시험자원{pjt_seq}{amt}", is_internal=False)
        s.add(r)
        s.flush()
        n = int(s.scalar(select(PjOrg.serl).where(PjOrg.pjt_seq == pjt_seq).order_by(PjOrg.serl.desc()).limit(1)) or 0) + 1
        s.add(PjOrg(pjt_seq=pjt_seq, serl=n, res_seq=r.res_seq, amt=amt, budget_acct_seq=acct_seq))


def make_bom(db, pjt_seq: int, amt: int, acct_seq: int | None, *, deleted: bool = False, phantom: bool = False):
    with db() as s:
        n = int(s.scalar(select(PjBom.serl).where(PjBom.pjt_seq == pjt_seq).order_by(PjBom.serl.desc()).limit(1)) or 0) + 1
        s.add(PjBom(pjt_seq=pjt_seq, serl=n, bom_level=str(n), amt=amt, budget_acct_seq=acct_seq, del_yn=deleted,
                    proc_cd=code("7010", "BOM 조회" if phantom else "전용자재", session=s), total_qty=Decimal(1), progress_qty=Decimal(0),
                    progress_cd=code("1019", "미진행", session=s)))


def gw_key(db) -> bytes:
    with db() as s:
        raw = accounts.issue_key(s.scalars(select(IfAccount).where(IfAccount.account_id == "gw-to-erp")).one())
    return derive_sign_key(raw)


def gw_event(client, sk, payload: dict, serl: int, kind: str, **extra):
    body = json.dumps({**payload, "event_serl": serl, "event_kind": kind, "event_at": clock.now().isoformat(), **extra}).encode()
    return client.post("/if/v1/gw/approval-events", content=body, headers=sign_headers("gw-to-erp", sk, body, method="POST", url="/if/v1/gw/approval-events"))


def submit_and_complete(client, drafter, sk, budget_seq: int, budget_no: str, *, actor: str, round_: int = 1, serl0: int = 0):
    """결재상신 → 상신 이벤트 → 완료 이벤트. 완료 이벤트의 응답을 돌려준다."""
    r = drafter.post(f"/api/v1/sy/appr/{DOC}/{budget_seq}/submit")
    assert r.status_code == 200, r.text
    base = {"appr_doc_id": f"GW-{budget_no}-{round_}", "doc_kind_cd": DOC, "erp_doc_no": budget_no, "appr_round": round_}
    assert gw_event(client, sk, base, serl0 + 1, "상신", actor_emp_no=actor, drafter_emp_no=actor).status_code == 200
    return base, gw_event(client, sk, base, serl0 + 2, "완료", appr_doc_no="BGT-0001", final_approver_emp_no=actor, final_actor_emp_no=actor)
