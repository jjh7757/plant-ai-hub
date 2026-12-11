"""시연 2(구매·전표)의 단계들이 같이 쓰는 도우미. `dNN_` 단계 파일이 아니라 실행기가 단계로 돌지 않는다.

| 도우미 | 하는 일 |
|---|---|
| `date_gw()` | 결재상신(IF-GW-02)의 가짜 그룹웨어를 "작성 건 번호가 날짜별 순번"으로 바꾼다(`EX20261116-0001`). 나올 때 원래대로 |
| `gw_event(...)` | 그룹웨어가 보내는 IF-GW-03 통지의 본문 |
| `receive_gw(...)` | 위 본문을 수신 처리 함수로 받는다(`util.receive`) |
| `approve_flow(...)` | 상신 → 협조·승인·전결 → 완료 통지를 차례로 받고(확정까지) IF-GW-04를 보낸 것으로 닫는다 |
| `run_job_here(s, "IF-PMS-08.PROCURE", at)` | 예약 작업을 이 세션에서 한 번 돌린다(`plant_common.jobs.run_job`은 별도 세션을 열어 파일 DB에서 잠긴다) |

결재는 그룹웨어가 하는 일이라 ERP 시연 seed는 (1) ERP가 하는 [결재상신](실제 `sy/appr.py` `submit`)과 (2) 그룹웨어가 보내는 통지(IF-GW-03)를
수신 처리로 받는 것만 한다. 결재 문서 ID·결재자·시각은 그룹웨어 시연 seed(`gw/modules/ap/seed/s950_demo_docs.py`)와 같다.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.db.engine import bind_session
from plant_common.jobs import JOBS, JobContext, _result_value, _run_kind_value
from plant_common.system import cfg

from ..modules.sy import appr
from . import peer
from . import util as u

GW_ACCOUNT = "gw-to-erp"


class DateFakeGw(appr.FakeGw):
    """작성 건 번호를 `EX{날짜}-{그 날의 순번}`으로 내는 가짜 그룹웨어(그룹웨어 seed의 작성 건 번호가 날짜별 순번이다)."""

    def create_draft(self, payload: dict, request_id: str):
        import json
        import uuid

        from plant_common.integration.client import IfResponse

        self.calls.append(("drafts", payload))
        key = (payload["doc_kind_cd"], payload["erp_doc_no"], payload["appr_round"])
        reissued = key in self.drafts
        if not reissued:
            day = f"{clock.today():%Y%m%d}"
            n = sum(1 for d in self.drafts.values() if d["draft_no"].startswith(f"EX{day}-")) + 1
            self.drafts[key] = {"draft_no": f"EX{day}-{n:04d}", "expires_at": (clock.now() + timedelta(minutes=30)).isoformat()}
        d = self.drafts[key]
        body = {"draft_no": d["draft_no"], "expires_at": d["expires_at"], "reissued": reissued,
                "compose_url": f"http://localhost:8400/approval/compose/erp/{d['draft_no']}#{uuid.uuid4().hex}",
                "suggest": {"blocks": 0, "warnings": 0}}
        return IfResponse(200, body, json.dumps(body), 1, request_id)


@contextmanager
def date_gw():
    prev = appr._gw
    appr.set_gw_client(DateFakeGw())
    try:
        yield appr._gw
    finally:
        appr.set_gw_client(prev)


def gw_event(s, *, doc_id: str, doc_kind: str, erp_doc_no: str, rnd: int, serl: int, kind: str, at: str, who: str,
             line_no: int | None = None, line_kind: str | None = None, comment: str | None = None, **extra) -> dict:
    e = u.emp_by_no(s, who)
    return {"appr_doc_id": doc_id, "doc_kind_cd": doc_kind, "erp_doc_no": erp_doc_no, "appr_round": rnd, "event_kind": kind,
            "event_serl": serl, "event_at": at.replace(" ", "T"), "actor_emp_no": who, "actor_name": e.emp_name, "comment": comment,
            "comment_withheld": False, "line_no": line_no, "line_kind": line_kind, "acting_yn": False, **extra}


def receive_gw(s, body: dict, *, lag: int = 2, at: datetime | None = None):
    """IF-GW-03 한 건을 `at`(없으면 `event_at + lag초`)에 받는다. 업무 거절(오류)이 있으면 멈춘다."""
    at = at or u.dt(body["event_at"].replace("T", " ")) + timedelta(seconds=lag)
    res = u.receive(s, "IF-GW-03", body, account_id=GW_ACCOUNT, at=at)
    if res.errors:
        raise RuntimeError(f"IF-GW-03 {body['event_kind']} 오류: {res.errors}")
    return res


def approve_flow(s, *, doc_kind: str, erp_doc_no: str, rnd: int, doc_id: str, events: list[tuple], drafter: str, drafter_dept: str,
                 doc_no: str, final: str) -> None:
    """상신 → 협조·승인·전결 → 완료까지 IF-GW-03 통지를 차례로 받는다. 완료 통지는 마지막 이벤트 25초 뒤 시각이고 1초 뒤 받는다
    (ERP가 그 순간 확정하고 IF-GW-04를 쌓는다). 쌓인 IF-GW-04는 57초 뒤 보낸 것으로 닫는다.

    `events`: (일시, 종류, 사람, 줄번호, 줄종류, 의견). 종류가 `상신`이면 사람은 비워 두고 기안자(`drafter`)를 쓴다."""
    serl = 0
    last_at = None
    for at, kind, who, line_no, line_kind, comment in events:
        serl += 1
        if kind == "상신":
            body = gw_event(s, doc_id=doc_id, doc_kind=doc_kind, erp_doc_no=erp_doc_no, rnd=rnd, serl=serl, kind=kind, at=at,
                            who=drafter, drafter_emp_no=drafter, draft_dept_cd=drafter_dept)
        else:
            body = gw_event(s, doc_id=doc_id, doc_kind=doc_kind, erp_doc_no=erp_doc_no, rnd=rnd, serl=serl, kind=kind, at=at,
                            who=who, line_no=line_no, line_kind=line_kind, comment=comment)
        receive_gw(s, body)
        last_at = at
    done_at = (u.dt(last_at) + timedelta(seconds=25)).strftime("%Y-%m-%d %H:%M:%S")
    body = gw_event(s, doc_id=doc_id, doc_kind=doc_kind, erp_doc_no=erp_doc_no, rnd=rnd, serl=serl + 1, kind="완료", at=done_at, who=final,
                    appr_doc_no=doc_no, final_approver_emp_no=final, final_actor_emp_no=final)
    recv_at = u.dt(done_at) + timedelta(seconds=1)
    fx = peer.find("IF-GW-03", body)
    if fx is not None:  # 그룹웨어 시연 seed에도 있는 문서: 그룹웨어는 완료 통지의 시각을 마지막 결재 이벤트와 같게 보낸다. 받는 시각은 그대로 둔다
        body["event_at"] = fx["payload"]["event_at"][:19]
    receive_gw(s, body, at=recv_at)
    s.expire_all()
    u.mark_outbox_sent(s, delay=timedelta(seconds=57), only=("IF-GW-04",))


def run_job_here(s, task_name: str, at: datetime | str, *, params: dict | None = None) -> int:
    """예약 작업 하나를 `at`에 이 세션에서 돌리고 `sy_job_run` 한 줄을 남긴다(`run_job`과 같은 칸). 만든 실행 번호를 돌려준다.

    `run_job`은 작업·실행 기록을 별도 세션으로 쓰는데, 시연 seed는 한 세션이 쓰기 잠금을 쥐고 있어 파일 DB에서는 그 세션이 잠긴다.
    예약 시각(`next_run_at`)은 건드리지 않는다."""
    c = cfg()
    b, rb = c.b("job"), c.b("job_run")
    t = u.dt(at) if isinstance(at, str) else at
    j = s.scalars(select(b.model).where(b.col("task_name") == task_name)).first()
    if j is None:
        raise LookupError(f"예약 작업 '{task_name}'이 sy_job에 없습니다.")
    job_seq = b.get(j, "job_seq")
    with clock.freeze(t), ctxmod.use(actor_kind="system", actor_label=f"예약:{task_name}", user_seq=None), bind_session(s):
        run = rb.new(job_seq=job_seq, run_kind=_run_kind_value("예약"), run_by=None, started_at=clock.now(), base_date=t.date())
        s.add(run)
        s.flush()
        run_seq = rb.get(run, "run_seq")
        res = JOBS[task_name](JobContext(s, job_seq, b.get(j, "job_name"), task_name, run_seq, "예약", t, params or {}))
        end = clock.now() + timedelta(seconds=3)
        rb.set(run, "ended_at", end)
        rb.set(run, "elapsed_sec", 3)
        rb.set(run, "sys_result", _result_value("성공"))
        rb.set(run, "sys_detail", ((res.detail if res else "") or "")[:2000] or None)
        rb.set(run, "processed_count", res.processed if res else 0)
        rb.set(run, "error_count", 0)
        rb.set(run, "warn_count", 0)
        b.set(j, "last_run_seq", run_seq)
        s.flush()
    return run_seq
