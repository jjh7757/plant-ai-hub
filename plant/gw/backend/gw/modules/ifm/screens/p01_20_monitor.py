"""01-20 작업처리결과모니터링 (그룹웨어 01 5.20절) — 조회 화면.

행의 출처(5.20절):
- 예약 실행 한 번(`sy_job_run`)이 한 행이다. 예약명·작업명·예약유형은 그 실행의 작업(`sy_job`)에서 온다.
- 예약 실행에 속하지 않는 연동 기록(`if_log.job_run_seq`가 NULL)도 행이다: 보낸 호출(바로 보내기 `if_dispatch_soon`)은 예약유형 `즉시`,
  받은 호출(IF-GW-01·02·04·05)은 `수신`. 예약명은 인터페이스 이름, 작업명은 인터페이스 번호다.
- Agent / GW(5.20절): 예약 행은 송신 작업의 상대 결과 / 이 시스템의 처리 결과. 보낸 호출은 Agent = 송신 성공 여부·HTTP 상태·ERP 결과,
  GW = 대기열 처리. 받은 호출은 Agent = 서명·형식 검증, GW = 받는 처리의 반영 결과. 동기 호출은 GW 결과에 응답 코드를 적는다.
- 건수 배지(성공·경고·실패·보류·전체)는 조회 결과를 센 값을 머리(읽기 전용 칸)에 담아 보인다. 한 행의 결과는 실패 > 보류 > 경고 > 성공 순으로 정한다.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import or_, select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Invalid, NotFound
from plant_common.screen import F, Head, Jump, Screen, ScreenContext, Sheet, screen

from ...sy.models import SyJob, SyJobRun
from ..models import IfLog
from ..services import day_range, interface_name

LIMIT = 2000

COLS = [
    F("row_kind", "행 종류", hidden=True),
    F("run_seq", "실행", "int", hidden=True),
    F("log_seq", "기록", "int", hidden=True),
    F("job_name", "예약명", readonly=True, width=200),
    F("task_name", "작업명", readonly=True, width=150),
    F("job_kind", "예약유형", "code", major="1519", readonly=True, width=70),
    F("started_at", "시작시간", "datetime", readonly=True, width=140),
    F("ended_at", "종료시간", "datetime", readonly=True, width=140),
    F("elapsed_sec", "소요시간(초)", "int", readonly=True, width=80),
    F("agent_result", "Agent 처리결과", "code", major="1517", readonly=True, width=90),
    F("agent_detail", "Agent 상세내역", readonly=True, width=220),
    F("gw_result", "GW 처리결과", "code", major="1517", readonly=True, width=90),
    F("gw_detail", "GW 상세내역", readonly=True, width=220),
    F("wait_min", "선행 대기(분)", "int", readonly=True, width=80),
    F("processed_count", "처리건수", "int", readonly=True, width=70),
    F("warn_count", "경고건수", "int", readonly=True, width=70),
    F("error_count", "오류건수", "int", readonly=True, width=70),
]

BADGES = [
    F("n_success", "성공", "int", readonly=True),
    F("n_warn", "경고", "int", readonly=True),
    F("n_fail", "실패", "int", readonly=True),
    F("n_hold", "보류", "int", readonly=True),
    F("n_total", "전체", "int", readonly=True),
]


def _overall(row: dict) -> str | None:
    names = {code_name(row.get("agent_result")), code_name(row.get("gw_result"))}
    if "실패" in names:
        return "실패"
    if row.get("_held"):
        return "보류"
    if "경고" in names:
        return "경고"
    return "성공" if names - {None} else None


@screen("01-20")
class JobMonitorScreen(Screen):
    module = "if"
    name = "작업처리결과모니터링"
    kind = "조회"
    cond = [
        F("run_date_from", "처리일자(부터)", "date", required=True, default="today"),
        F("run_date_to", "처리일자(까지)", "date", required=True, default="today"),
        F("job_kind", "예약유형", "code", major="1519"),
        F("job_name", "예약명"),
        F("task_name", "작업명"),
        F("only_error", "오류여부", "check"),
    ]
    head = Head(key=[], fields=BADGES)
    sheets = [Sheet(id="sheet1", label="작업 처리 결과", key=["row_kind", "run_seq", "log_seq"], columns=COLS,
                    editable=False, row_add=False, row_delete=False)]
    jumps = [
        Jump(id="to_log", label="연동내역조회", target="01-22", **{"from": "sheet1"}),
        Jump(id="to_outbox", label="연동대기열조회", target="01-21", **{"from": "sheet1"}),
        Jump(id="to_org", label="조직수신현황", target="01-12", **{"from": "sheet1"}),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        lo, hi = day_range(cond.get("run_date_from"), cond.get("run_date_to"))
        want_kind = cond.get("job_kind")
        fail = code("1517", "실패")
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
            q = q.where(or_(SyJobRun.agent_result == fail, SyJobRun.gw_result == fail))
        for run, job in s.execute(q.order_by(SyJobRun.started_at.desc(), SyJobRun.run_seq.desc()).limit(LIMIT)):
            rows.append({"row_kind": "run", "run_seq": run.run_seq, "log_seq": None, "job_name": job.job_name,
                         "task_name": job.task_name, "job_kind": job.job_kind, "started_at": run.started_at,
                         "ended_at": run.ended_at,
                         "elapsed_sec": int((run.ended_at - run.started_at).total_seconds()) if run.ended_at else None,
                         "agent_result": run.agent_result, "agent_detail": run.agent_detail, "gw_result": run.gw_result,
                         "gw_detail": run.gw_detail, "wait_min": run.wait_min, "processed_count": run.processed_count,
                         "warn_count": run.warn_count, "error_count": run.error_count})

        # 2) 실행 번호가 없는 연동 기록(바로 보낸 호출·받은 호출)
        immediate, received, send = code("1519", "즉시"), code("1519", "수신"), code("1515", "보냄")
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
                lq = lq.where(or_(IfLog.agent_result == fail, IfLog.gw_result == fail))
            for lg in s.scalars(lq.order_by(IfLog.started_at.desc(), IfLog.log_seq.desc()).limit(LIMIT)):
                name = interface_name(lg.if_no)
                if cond.get("job_name") and cond["job_name"] not in name:
                    continue
                rows.append({"row_kind": "log", "run_seq": None, "log_seq": lg.log_seq, "job_name": name,
                             "task_name": lg.if_no, "job_kind": immediate if lg.direction == send else received,
                             "started_at": lg.started_at, "ended_at": lg.ended_at,
                             "elapsed_sec": round((lg.elapsed_ms or 0) / 1000), "agent_result": lg.agent_result,
                             "agent_detail": lg.agent_detail, "gw_result": lg.gw_result, "gw_detail": lg.gw_detail,
                             "wait_min": None, "processed_count": lg.processed_count, "warn_count": 1 if lg.warn_detail else 0,
                             "error_count": lg.error_count, "_held": (lg.held_count or 0) > 0})
        rows.sort(key=lambda r: r["started_at"] or datetime.min, reverse=True)
        rows = rows[:LIMIT]
        counts = {"성공": 0, "경고": 0, "실패": 0, "보류": 0}
        for r in rows:
            o = _overall(r)
            if o:
                counts[o] += 1
            r.pop("_held", None)
        head = {"n_success": counts["성공"], "n_warn": counts["경고"], "n_fail": counts["실패"], "n_hold": counts["보류"],
                "n_total": len(rows)}
        return {"head": head, "sheets": {"sheet1": {"rows": rows}}}

    # ------------------------------------------------------------ Jump
    @staticmethod
    def _row(rows: list[dict]) -> dict:
        if len(rows) != 1:
            raise Invalid("행 하나를 고르십시오.")
        return rows[0]

    def jump_to_log(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """선택 행의 연동 기록: 예약 실행이면 그 실행이 만든 기록, 연동 기록 행이면 그 기록 한 건(5.20절 Jump)."""
        r = self._row(rows)
        if r.get("row_kind") == "run":
            run = ctx.session.get(SyJobRun, int(r["run_seq"]))
            if run is None:
                raise NotFound("이미 없는 실행입니다. 다시 조회하십시오.")
            day = (run.started_at or clock.now()).date().isoformat()
            return {"cond": {"log_date_from": day, "log_date_to": day, "job_run_seq": int(r["run_seq"])}}
        lg = ctx.session.get(IfLog, int(r["log_seq"]))
        if lg is None:
            raise NotFound("이미 없는 기록입니다. 다시 조회하십시오.")
        day = (lg.started_at or clock.now()).date().isoformat()
        return {"cond": {"log_date_from": day, "log_date_to": day, "log_seq": lg.log_seq}}

    def jump_to_outbox(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """선택 행과 관련된 대기열: 연동 기록 행이 대기열 건에서 왔으면 그 인터페이스·연동키, 아니면 그날 생긴 건."""
        r = self._row(rows)
        today = clock.today().isoformat()
        if r.get("row_kind") == "log":
            lg = ctx.session.get(IfLog, int(r["log_seq"]))
            if lg is None:
                raise NotFound("이미 없는 기록입니다. 다시 조회하십시오.")
            day = (lg.started_at or clock.now()).date().isoformat()
            if lg.outbox_seq:
                return {"cond": {"if_no": lg.if_no, "if_key": lg.if_key, "created_from": day, "created_to": today}}
            return {"cond": {"if_no": lg.if_no, "created_from": day, "created_to": day}}
        run = ctx.session.get(SyJobRun, int(r["run_seq"]))
        if run is None:
            raise NotFound("이미 없는 실행입니다. 다시 조회하십시오.")
        day = (run.started_at or clock.now()).date().isoformat()
        return {"cond": {"created_from": day, "created_to": day}}

    def jump_to_org(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """조직수신현황(01-12)을 조건 없이 연다."""
        return {"cond": {}}
