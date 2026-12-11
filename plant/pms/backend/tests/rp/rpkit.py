"""06 앞 절반(비용·실적공수·배정현황) 테스트 도우미: 서명한 연동 요청, 수신 행 만들기, 프로젝트·팀 만들기.

수신 본문의 키는 06 12절 표(`pjt_no`·`ym`·`acct_cd` … / `work_date`·`emp_no` …)다. PMS가 먼저 정했고 ERP 송신(`plant-erp` `e04c467`)이 그대로 따랐다.
"""

from __future__ import annotations

import json
from datetime import date, datetime

from sqlalchemy import select

from plant_common.integration import accounts
from plant_common.integration.signing import derive_sign_key, sign_headers

from pms.modules.sy.models import IfAccount, NtItem, NtRule
from tests.pj.screenkit import join, mkproj  # noqa: F401  (다시 내보낸다)

COST_URL = "/if/v1/pms/costs"
LABOR_URL = "/if/v1/pms/labor-hours"
NOW = datetime(2027, 1, 18, 9, 0)
D = date(2027, 1, 18)


def issue_key(db) -> str:
    with db() as s:
        return accounts.issue_key(s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-pms")).one())


def post(client, raw: str, url: str, payload, *, rid: str | None = None):
    body = json.dumps(payload, ensure_ascii=False).encode()
    return client.post(url, content=body, headers=sign_headers("erp-to-pms", derive_sign_key(raw), body, method="POST", url=url, request_id=rid))


def cost_row(pjt_no: str, ym: str, acct: str = "A-MAT", *, name: str | None = None, group: str = "재료비", sort: int = 1, send: int = 1,
             budget: int = 1_000_000, degree: str = "01", appro: int = 0, cost: int = 0, confirmed: bool = False) -> dict:
    return {"pjt_no": pjt_no, "ym": ym, "acct_cd": acct, "acct_name": name or acct, "acct_sort_no": sort, "group_cd": f"G-{group}", "group_name": group,
            "send_no": send, "budget_amt": budget, "budget_degree": degree, "appro_amt": appro, "cost_amt": cost, "is_confirmed": confirmed}


def labor_row(pjt_no: str, day: str, emp: str, mh: float, *, task_key: str | None = None, unit: str | None = None, dept: str = "", src: str = "MES 노무실적",
              confirmed: bool = False, send: int | None = None) -> dict:
    r = {"pjt_no": pjt_no, "work_date": day, "emp_no": emp, "task_key": task_key, "unit_no": unit, "dept_cd": dept, "src": src, "mh": mh,
         "is_confirmed": confirmed}
    if send is not None:
        r["send_seq"] = send
    return r


def alerts(db, rule_cd: str, user_seq: int) -> list[NtItem]:
    with db() as s:
        return list(s.scalars(select(NtItem).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(NtRule.rule_cd == rule_cd, NtItem.recipient_seq == user_seq)
                              .order_by(NtItem.item_seq)))
