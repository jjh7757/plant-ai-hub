"""PMS 연동 시험 도우미(WBS·진척, ERP 02 9절 IF-PMS-04·05).

```python
from .pmskit import fake_pms, pms_in, wbs_task, wbs_body, progress_body, make_period

def test_x(admin, db, client, pms_in):
    pms_in("/if/v1/erp/pms-wbs", body)           # PMS → ERP 통지(계정 pms-to-erp, 서명 포함)
    fake_pms(db, lambda req: httpx.Response(200, json=body))   # ERP → PMS 가져오기(GET)에 답한다
```
"""

from __future__ import annotations

import json
import uuid
from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.integration import accounts, client as ifclient
from plant_common.integration.signing import derive_sign_key, sign_headers

from erp.modules.ifm.models import IfAccount
from erp.modules.pj.models import PjReportPeriod

WBS_PATH = "/if/v1/erp/pms-wbs"
PROGRESS_PATH = "/if/v1/erp/pms-progress"


def fake_pms(db, handler=None, *, key: str = "pms-issued-key-0123456789abc"):
    """ERP → PMS 호출을 가짜로 받는다. 받은 호출은 `(메서드, 경로, 본문 또는 None)` 목록으로 돌려준다."""
    calls: list = []
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-pms")).one()
        a.base_url = "http://pms.test"
        accounts.input_key(a, key)

    def _h(req):
        calls.append((req.method, req.url.path, json.loads(req.content.decode()) if req.content else None))
        return handler(req) if handler else httpx.Response(200, json={"result": "ok", "processed": 1, "errors": [], "warnings": []})

    ifclient.set_transport(httpx.MockTransport(_h))
    return calls


@pytest.fixture()
def pms_in(client, db):
    """`pms_in(경로, 본문, request_id=None, account="pms-to-erp") -> 응답`. PMS가 ERP의 `/if/v1/erp/…`를 서명해 부른다."""
    with db() as s:
        raw = accounts.issue_key(s.scalars(select(IfAccount).where(IfAccount.account_id == "pms-to-erp")).one())
    sk = derive_sign_key(raw)

    def call(path: str, payload, request_id: str | None = None, *, account: str = "pms-to-erp", key=sk):
        body = json.dumps(payload, ensure_ascii=False).encode()
        h = sign_headers(account, key, body, method="POST", url=path, request_id=request_id or str(uuid.uuid4()))
        return client.post(path, content=body, headers=h)

    call.sk = sk
    return call


def wbs_task(key: str, no: str, name: str, *, parent: str | None = None, ttype: str = "TASK", frm: str = "2026-12-15", to: str = "2026-12-31",
             days: int | None = None, weight: float | None = None, unit_no: str | None = None, dept_cd: str | None = None, flag: str = "") -> dict:
    d = days if days is not None else (date.fromisoformat(to) - date.fromisoformat(frm)).days + 1
    return {"task_key": key, "parent_key": parent, "wbs_no": no, "task_name": name, "task_type": ttype, "task_flag": flag,
            "plan_from": frm, "plan_to": to, "plan_days": d, "weight": d if weight is None else weight, "plan_mh": None,
            "erp_unit_no": unit_no, "dept_cd": dept_cd}


def k(n: int) -> str:
    return f"00000000-0000-0000-0000-{n:012d}"


def sample_tasks() -> list[dict]:
    """STAGE 1 > 모듈 1.1 > 작업 1.1.1(10일)·1.1.2(30일), 작업 1.2(20일). 요약의 가중치는 하위 말단 기간의 합."""
    return [
        wbs_task(k(1), "1", "설계", ttype="STAGE", frm="2026-12-01", to="2027-01-29", days=60, weight=60),
        wbs_task(k(2), "1.1", "모듈A", parent=k(1), ttype="모듈", frm="2026-12-01", to="2027-01-09", days=40, weight=40),
        wbs_task(k(3), "1.1.1", "기본설계", parent=k(2), frm="2026-12-01", to="2026-12-10", days=10, weight=10),
        wbs_task(k(4), "1.1.2", "상세설계", parent=k(2), frm="2026-12-11", to="2027-01-09", days=30, weight=30),
        wbs_task(k(5), "1.2", "검토", parent=k(1), frm="2027-01-10", to="2027-01-29", days=20, weight=20),
        wbs_task(k(6), "1.10", "인수", parent=k(1), frm="2027-01-29", to="2027-01-29", days=1, weight=0),
    ]


def wbs_body(pjt_no: str, tasks: list[dict] | None = None, baseline: str = "BL00") -> dict:
    return {"erp_pjt_no": pjt_no, "baseline_no": baseline, "tasks": sample_tasks() if tasks is None else tasks}


def progress_body(pjt_no: str, period: str, rows: list[dict], *, report_date: str = "2026-12-20", pjt_rate=None, stage: str = "설계",
                  reporter: str | None = None, close: bool = False) -> dict:
    return {"erp_pjt_no": pjt_no, "period_no": period, "report_date": report_date, "reporter_emp_no": reporter, "close_yn": close,
            "pjt_rate": pjt_rate, "current_stage": stage, "rows": rows}


def prow(key: str, rate, plan=None, *, done=None, frm: str | None = None, to: str | None = None) -> dict:
    return {"task_key": key, "plan_rate": plan, "rate": rate, "done_yn": (isinstance(rate, (int, float)) and rate >= 100) if done is None else done,
            "act_from": frm, "act_to": to}


def make_period(db, pjt_seq_or_bu, name: str, from_date: date, *, days: int = 7) -> int:
    """주차 보고차수(`pj_report_period`)를 만든다. 사업단위는 프로젝트의 것(`biz_unit_seq`를 직접 주거나 `pjt_seq`)."""
    from erp.modules.pj.models import PjProject

    with db() as s:
        bu = pjt_seq_or_bu
        if isinstance(bu, tuple):
            bu = s.scalars(select(PjProject.biz_unit_seq).where(PjProject.pjt_seq == bu[0], PjProject.is_current == True)).one()  # noqa: E712
        pr = s.scalars(select(PjReportPeriod).where(PjReportPeriod.biz_unit_seq == bu, PjReportPeriod.period_name == name)).first()
        if pr is None:
            pr = PjReportPeriod(biz_unit_seq=bu, period_kind_cd=code("7013", "주차", session=s), period_name=name, from_date=from_date,
                                to_date=from_date + timedelta(days=days - 1))
            s.add(pr)
            s.flush()
        return pr.period_seq
