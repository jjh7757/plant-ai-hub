"""IF-MES-01 받는 처리 시험 도우미. 본문은 ERP가 실제로 보내는 모양(`IF-MES-01-본문.md`)이다. 시험 코드는 `TW…`·`TP…`."""

from __future__ import annotations

import uuid

from sqlalchemy import select

from mes.modules.ifm.models import IfLog, IfOutbox

BASE = "/if/v1/mes/master/"
TS = "2026-12-09T10:20:30"
TS2 = "2026-12-09T11:00:00"


def cv(major: str, name: str, db=None):
    """`{code, name}` — 코드값은 MES seed와 같다."""
    from plant_common.codes import code

    return {"code": code(major, name), "name": name}


def send(erp_call, bundle: str, rows, *, kind: str | None = "즉시", rid: str | None = None, **extra):
    body = {"bundle": bundle, "rows": rows if isinstance(rows, list) else [rows], **extra}
    if kind:
        body["batch_kind"] = kind
    return erp_call(BASE + bundle, body, request_id=rid or str(uuid.uuid4()), allow=["IF-MES-01"])


def get(db, model, *where):
    with db() as s:
        return s.scalars(select(model).where(*where)).first()


def held(db, reason_like: str = "기준정보 대기%") -> list:
    from mes.modules.ifm.services import dir_cd, state_cd

    with db() as s:
        return list(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-01", IfOutbox.state == state_cd("보류"),
                                                     IfOutbox.hold_reason.like(reason_like)).order_by(IfOutbox.outbox_seq)))


def run_dispatch():
    """보류가 풀린 받은 건을 받는 처리에 다시 넘긴다(송신 작업)."""
    from mes.modules.ifm.services import dispatch_due

    return dispatch_due()


def plant_row(cd="TP7", name="시험공장 TP7", ts=TS, **kw):
    return {"biz_unit_cd": cd, "biz_unit_name": name, "use_yn": True, "changed_at": ts, **kw}


def worker_row(emp_no="TW001", plant="TP7", status="재직", ts=TS, **kw):
    row = {"emp_no": emp_no, "emp_name": f"시험{emp_no}", "dept_cd": "D630", "work_dept_cd": "D630",
           "job": cv("2006", "용접"), "employ_type": cv("2002", "정규직"), "emp_kind": cv("2001", "내부사원"),
           "cust_cd": None, "work_status": cv("2003", status), "biz_unit_cd": plant, "email": None,
           "contract_from": None, "contract_to": None, "changed_at": ts}
    row.update(kw)
    return row
