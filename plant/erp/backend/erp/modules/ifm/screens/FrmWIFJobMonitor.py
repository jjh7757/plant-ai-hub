"""작업처리결과모니터링 (ERP 01 5.58절) — 조회 화면.

행의 출처(5.58절 "행의 출처"):
- 예약 실행 한 번(`sy_job_run`)이 한 행이다. 예약명·작업명·예약유형은 그 실행의 작업(`sy_job`)에서 온다.
- 실행 번호가 없는 연동 기록(`if_log.job_run_seq`가 NULL)도 행이다: 화면 버튼에 붙은 즉시 호출은 예약유형 `즉시`,
  상대에게서 받은 호출은 `수신`. 예약명은 인터페이스 이름, 작업명은 인터페이스 번호다.
- Agent = 실행기·상대 시스템 쪽 결과, ERP = ERP 업무 처리 결과. ☐오류여부는 둘 중 하나라도 `실패`인 행만 낸다.

연동 기록 행은 처리건수·오류건수를 알 수 없어 비워 둔다(설계서는 예약 실행의 건수만 정한다).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import or_, select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Invalid, NotFound
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ...sy.models import SyJob, SyJobRun
from ..models import IfLog, IfOutbox
from ..services import day_range, interface_name

LIMIT = 2000

COLS = [
    F("row_kind", "행 종류", hidden=True),
    F("run_seq", "실행", "int", hidden=True),
    F("log_seq", "기록", "int", hidden=True),
    F("job_name", "예약명", readonly=True, width=200),
    F("task_name", "작업명", readonly=True, width=150),
    F("job_kind", "예약유형", "code", major="1011", readonly=True, width=70),
    F("started_at", "시작시간", "datetime", readonly=True, width=140),
    F("ended_at", "종료시간", "datetime", readonly=True, width=140),
    F("elapsed_sec", "소요시간(초)", "int", readonly=True, width=80),
    F("agent_result", "Agent 처리결과", readonly=True, width=90),
    F("agent_detail", "Agent 상세내역", readonly=True, width=220),
    F("erp_result", "ERP 처리결과", readonly=True, width=90),
    F("erp_detail", "ERP 상세내역", readonly=True, width=220),
    F("processed_count", "처리건수", "int", readonly=True, width=70),
    F("error_count", "오류건수", "int", readonly=True, width=70),
]


def _failed(agent: str | None, erp: str | None) -> bool:
    return agent == "실패" or erp == "실패"


@screen("FrmWIFJobMonitor")
class JobMonitorScreen(Screen):
    name = "작업처리결과모니터링"
    kind = "조회"
    cond = [
        F("run_from", "처리일자(부터)", "date", required=True, default="today"),
        F("run_to", "처리일자(까지)", "date", required=True, default="today"),
        F("job_kind", "예약유형", "code", major="1011"),
        F("job_name", "예약명"),
        F("task_name", "작업명"),
        F("only_error", "오류여부", "check"),
    ]
    sheets = [Sheet(id="sheet1", label="작업 처리 결과", key=["row_kind", "run_seq", "log_seq"], columns=COLS,
                    editable=False, row_add=False, row_delete=False)]
    jumps = [
        Jump(id="to_log", label="연동내역조회", target="FrmWIFLogList", **{"from": "sheet1"}),
        Jump(id="to_outbox", label="연동대기열조회", target="FrmWIFOutbox", **{"from": "sheet1"}),
    ]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        lo, hi = day_range(cond.get("run_from"), cond.get("run_to"))
        want_kind = cond.get("job_kind")
        rows: list[dict] = []

        # 1) 예약 실행 한 번 = 한 행
        q = select(SyJobRun, SyJob).join(SyJob, SyJob.job_seq == SyJobRun.job_seq)
        if lo:
            q = q.where(SyJobRun.started_at >= lo)
        if hi:
            q = q.where(SyJobRun.started_at < hi)
        if want_kind:
            q = q.where(SyJob.job_kind == want_kind)
        if cond.get("job_name"):
            q = q.where(SyJob.job_name.contains(cond["job_name"]))
        if cond.get("task_name"):
            q = q.where(SyJob.task_name.contains(cond["task_name"]))
        if cond.get("only_error"):
            q = q.where(or_(SyJobRun.agent_result == "실패", SyJobRun.erp_result == "실패"))
        for run, job in s.execute(q.order_by(SyJobRun.started_at.desc()).limit(LIMIT)):
            rows.append({"row_kind": "run", "run_seq": run.run_seq, "log_seq": None, "job_name": job.job_name,
                         "task_name": job.task_name, "job_kind": job.job_kind, "started_at": run.started_at,
                         "ended_at": run.ended_at, "elapsed_sec": run.elapsed_sec, "agent_result": run.agent_result,
                         "agent_detail": run.agent_detail, "erp_result": run.erp_result, "erp_detail": run.erp_detail,
                         "processed_count": run.processed_count, "error_count": run.error_count})

        # 2) 실행 번호가 없는 연동 기록(즉시 호출·받은 호출)
        immediate, received = code("1011", "즉시"), code("1011", "수신")
        send = code("1025", "보냄")
        if not want_kind or want_kind in (immediate, received):
            lq = select(IfLog).where(IfLog.job_run_seq.is_(None))
            if lo:
                lq = lq.where(IfLog.started_at >= lo)
            if hi:
                lq = lq.where(IfLog.started_at < hi)
            if want_kind:
                lq = lq.where((IfLog.direction == send) if want_kind == immediate else (IfLog.direction != send))
            if cond.get("task_name"):
                lq = lq.where(IfLog.if_no.contains(cond["task_name"]))
            if cond.get("only_error"):
                lq = lq.where(or_(IfLog.agent_result == "실패", IfLog.erp_result == "실패"))
            for lg in s.scalars(lq.order_by(IfLog.started_at.desc()).limit(LIMIT)):
                name = interface_name(lg.if_no)
                if cond.get("job_name") and cond["job_name"] not in name:
                    continue
                rows.append({"row_kind": "log", "run_seq": None, "log_seq": lg.log_seq, "job_name": name,
                             "task_name": lg.if_no, "job_kind": immediate if lg.direction == send else received,
                             "started_at": lg.started_at, "ended_at": lg.ended_at,
                             "elapsed_sec": round(lg.elapsed_ms / 1000) if lg.elapsed_ms is not None else None,
                             "agent_result": lg.agent_result, "agent_detail": lg.agent_detail,
                             "erp_result": lg.erp_result, "erp_detail": lg.erp_detail,
                             "processed_count": None, "error_count": None})
        rows.sort(key=lambda r: r["started_at"] or datetime.min, reverse=True)
        return {"head": None, "sheets": {"sheet1": {"rows": rows[:LIMIT]}}}

    # ------------------------------------------------------------ Jump
    def _row(self, rows: list[dict]) -> dict:
        if len(rows) != 1:
            raise Invalid("행 하나를 고르십시오.")
        return rows[0]

    def jump_to_log(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """선택 행의 연동 기록: 예약 실행이면 그 실행이 만든 기록, 연동 기록 행이면 그 기록 한 건.
        연동내역조회는 머리가 없는 조회 화면이라 키가 조회조건으로 들어간다(`job_run_seq`·`log_seq`)."""
        r = self._row(rows)
        # 응답 ③(cond, 규격 2.6절): 연동내역조회의 조회조건을 채워 연다. 일자도 그 실행·기록의 날로 맞춘다
        if r.get("row_kind") == "run":
            run = ctx.session.get(SyJobRun, int(r["run_seq"]))
            if run is None:
                raise NotFound("이미 없는 실행입니다. 다시 조회하십시오.")
            day = (run.started_at or clock.now()).date().isoformat()
            return {"cond": {"log_from": day, "log_to": day, "job_run_seq": int(r["run_seq"])}}
        lg = ctx.session.get(IfLog, int(r["log_seq"]))
        if lg is None:
            raise NotFound("이미 없는 기록입니다. 다시 조회하십시오.")
        day = (lg.started_at or clock.now()).date().isoformat()
        return {"cond": {"log_from": day, "log_to": day, "log_seq": lg.log_seq}}

    def jump_to_outbox(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """선택 행과 관련된 대기열. 연동 기록 행이 대기열 건에서 왔으면 그 건의 인터페이스·연동키로, 아니면 그날 생긴 건을 연다.
        연동대기열조회의 조회조건(생성일자·인터페이스·연동키)으로 표현한다."""
        r = self._row(rows)
        today = clock.today().isoformat()
        if r.get("row_kind") == "log":
            lg = ctx.session.get(IfLog, int(r["log_seq"]))
            if lg is None:
                raise NotFound("이미 없는 기록입니다. 다시 조회하십시오.")
            ob = ctx.session.get(IfOutbox, lg.outbox_seq) if lg.outbox_seq else None
            if ob is not None:
                created = (ob.created_at or lg.started_at or clock.now()).date().isoformat()
                return {"cond": {"if_no": ob.if_no, "if_key": ob.if_key, "created_from": created, "created_to": today}}
            day = (lg.started_at or clock.now()).date().isoformat()
            return {"cond": {"if_no": lg.if_no, "created_from": day, "created_to": day}}
        run = ctx.session.get(SyJobRun, int(r["run_seq"]))
        if run is None:
            raise NotFound("이미 없는 실행입니다. 다시 조회하십시오.")
        day = (run.started_at or clock.now()).date().isoformat()
        return {"cond": {"created_from": day, "created_to": day}}
