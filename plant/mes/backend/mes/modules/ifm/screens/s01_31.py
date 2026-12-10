"""01-31 작업처리결과모니터링 (MES 01 5.31절) — 조회 화면.

행의 출처(5.31절 "행의 출처"):
- 예약 실행 한 번(`sy_job_run`)이 한 행이다. 예약명·작업명·예약유형은 그 작업(`sy_job`)에서 온다.
- 예약 실행에 속하지 않는 연동 기록(`if_log.job_run_seq`가 NULL)도 한 행이다: 보낸 호출은 예약유형 `즉시`, ERP에서 받은
  호출은 `수신`. 예약명은 인터페이스 이름, 작업명은 인터페이스 번호다.
- Agent / MES: 보낸 호출은 Agent = 송신 결과·HTTP 상태·ERP 결과, MES = 대기열 처리. 받은 호출은 Agent = 서명·형식 검증,
  MES = 받는 처리의 반영 결과. 선행 미완료·선행 실패로 돈 예약 실행은 MES 결과 `경고`다.
- 건수 배지(성공/경고/실패/보류/전체)는 시트 `badge` 한 줄로 준다. 보류 = 받은 호출 중 보류 건이 있는 행.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import or_, select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Invalid, NotFound
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ...sy.models import SyJob, SyJobRun
from ..models import IfLog, IfOutbox
from ..services import interface_name

LIMIT = 2000
BADGES = ("성공", "경고", "실패", "보류", "전체")

COLS = [
    F("row_kind", "행 종류", hidden=True),
    F("run_seq", "실행", "int", hidden=True),
    F("log_seq", "기록", "int", hidden=True),
    F("job_name", "예약명", readonly=True, width=180),
    F("task_name", "작업명", readonly=True, width=150),
    F("job_kind", "예약유형", "code", major="1520", readonly=True, width=70),
    F("started_at", "시작시간", "datetime", readonly=True, width=140),
    F("ended_at", "종료시간", "datetime", readonly=True, width=140),
    F("elapsed_sec", "소요시간(초)", "int", readonly=True, width=80),
    F("agent_result", "Agent 처리결과", "code", major="1519", readonly=True, width=80),
    F("agent_detail", "Agent 상세내역", readonly=True, width=220),
    F("mes_result", "MES 처리결과", "code", major="1519", readonly=True, width=80),
    F("mes_detail", "MES 상세내역", readonly=True, width=220),
    F("wait_min", "선행 대기(분)", "int", readonly=True, width=70),
    F("processed_count", "처리건수", "int", readonly=True, width=60),
    F("warn_count", "경고건수", "int", readonly=True, width=60),
    F("error_count", "오류건수", "int", readonly=True, width=60),
]
BADGE_COLS = [F(n, n, "int", readonly=True, width=70) for n in BADGES]


def _secs(a: datetime | None, b: datetime | None) -> int | None:
    return int((b - a).total_seconds()) if a and b else None


@screen("01-31")
class JobMonitorScreen(Screen):
    module = "if"
    name = "작업처리결과모니터링"
    kind = "조회"
    cond = [
        F("run_from", "처리일자(부터)", "date", required=True, default="today"),
        F("run_to", "처리일자(까지)", "date", required=True, default="today"),
        F("job_kind", "예약유형", "code", major="1520"),
        F("job_name", "예약명"),
        F("task_name", "작업명"),
        F("only_error", "오류여부", "check"),
    ]
    sheets = [
        Sheet(id="badge", label="건수", key=[], columns=BADGE_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="sheet1", label="작업 처리 결과", key=["row_kind", "run_seq", "log_seq"], columns=COLS, editable=False,
              row_add=False, row_delete=False),
    ]
    jumps = [
        Jump(id="to_log", label="연동내역조회", target="01-33", **{"from": "sheet1"}),
        Jump(id="to_outbox", label="연동대기열조회", target="01-32", **{"from": "sheet1"}),
        Jump(id="to_md", label="기준정보수신현황", target="01-34", **{"from": "sheet1"}),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        lo = datetime.combine(cond["run_from"], time(0))
        hi = datetime.combine(cond["run_to"], time(0)) + timedelta(days=1)
        if hi <= lo:
            raise Invalid("처리일자의 끝이 시작보다 빠릅니다.")
        want = cond.get("job_kind")
        fail = code("1519", "실패")
        rows: list[dict] = []

        # 1) 예약 실행 한 번 = 한 행
        q = (select(SyJobRun, SyJob).join(SyJob, SyJob.job_seq == SyJobRun.job_seq)
             .where(SyJobRun.started_at >= lo, SyJobRun.started_at < hi))
        if want:
            q = q.where(SyJob.job_kind == want)
        if cond.get("job_name"):
            q = q.where(SyJob.job_name.contains(cond["job_name"].strip()))
        if cond.get("task_name"):
            q = q.where(SyJob.task_name.contains(cond["task_name"].strip()))
        if cond.get("only_error"):
            q = q.where(or_(SyJobRun.agent_result == fail, SyJobRun.mes_result == fail))
        for run, j in s.execute(q.order_by(SyJobRun.started_at.desc(), SyJobRun.run_seq.desc()).limit(LIMIT)):
            rows.append({"row_kind": "run", "run_seq": run.run_seq, "log_seq": None, "job_name": j.job_name,
                         "task_name": j.task_name, "job_kind": j.job_kind, "started_at": run.started_at,
                         "ended_at": run.ended_at, "elapsed_sec": _secs(run.started_at, run.ended_at),
                         "agent_result": run.agent_result, "agent_detail": run.agent_detail,
                         "mes_result": run.mes_result, "mes_detail": run.mes_detail, "wait_min": run.wait_min,
                         "processed_count": run.processed_count, "warn_count": run.warn_count,
                         "error_count": run.error_count, "_held": False})

        # 2) 예약 실행에 속하지 않는 연동 기록(즉시 보냄·받음)
        immediate, received = code("1520", "즉시"), code("1520", "수신")
        send = code("1517", "보냄")
        if not want or want in (immediate, received):
            lq = select(IfLog).where(IfLog.job_run_seq.is_(None), IfLog.started_at >= lo, IfLog.started_at < hi)
            if want:
                lq = lq.where((IfLog.direction == send) if want == immediate else (IfLog.direction != send))
            if cond.get("task_name"):
                lq = lq.where(IfLog.if_no.contains(cond["task_name"].strip()))
            if cond.get("only_error"):
                lq = lq.where(or_(IfLog.agent_result == fail, IfLog.mes_result == fail))
            for lg in s.scalars(lq.order_by(IfLog.started_at.desc()).limit(LIMIT)):
                name = interface_name(lg.if_no)
                if cond.get("job_name") and cond["job_name"].strip() not in name:
                    continue
                rows.append({"row_kind": "log", "run_seq": None, "log_seq": lg.log_seq, "job_name": name,
                             "task_name": lg.if_no, "job_kind": immediate if lg.direction == send else received,
                             "started_at": lg.started_at, "ended_at": lg.ended_at,
                             "elapsed_sec": round((lg.elapsed_ms or 0) / 1000),
                             "agent_result": lg.agent_result, "agent_detail": lg.agent_detail,
                             "mes_result": lg.mes_result, "mes_detail": lg.mes_detail, "wait_min": None,
                             "processed_count": lg.processed_count, "warn_count": 1 if lg.warn_detail else 0,
                             "error_count": lg.error_count, "_held": bool(lg.held_count)})
        rows.sort(key=lambda r: r["started_at"] or datetime.min, reverse=True)
        rows = rows[:LIMIT]
        badge = {b: 0 for b in BADGES}
        for r in rows:
            names = {code_name(r["agent_result"]), code_name(r["mes_result"])}
            badge["실패" if "실패" in names else ("경고" if "경고" in names else "성공")] += 1
            if r.pop("_held"):
                badge["보류"] += 1
        badge["전체"] = len(rows)
        return {"head": None, "sheets": {"badge": {"rows": [badge]}, "sheet1": {"rows": rows}}}

    # ------------------------------------------------------------ Jump (조회 화면으로: 응답 ③ cond)
    def _row(self, rows: list[dict]) -> dict:
        if len(rows) != 1:
            raise Invalid("행 하나를 고르십시오.")
        return rows[0]

    def jump_to_log(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """선택 행의 기록: 예약 실행이면 그 실행이 만든 연동 기록, 연동 기록 행이면 그 한 건."""
        r = self._row(rows)
        if r.get("row_kind") == "run":
            run = ctx.session.get(SyJobRun, int(r["run_seq"]))
            if run is None:
                raise NotFound("이미 없는 실행입니다. 다시 조회하십시오.")
            day = run.started_at.date().isoformat()
            return {"cond": {"log_from": day, "log_to": day, "job_run_seq": run.run_seq}}
        lg = ctx.session.get(IfLog, int(r["log_seq"]))
        if lg is None:
            raise NotFound("이미 없는 기록입니다. 다시 조회하십시오.")
        day = lg.started_at.date().isoformat()
        return {"cond": {"log_from": day, "log_to": day, "log_seq": lg.log_seq}}

    def jump_to_outbox(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._row(rows)
        today = clock.today().isoformat()
        if r.get("row_kind") == "log":
            lg = ctx.session.get(IfLog, int(r["log_seq"]))
            if lg is None:
                raise NotFound("이미 없는 기록입니다. 다시 조회하십시오.")
            ob = ctx.session.get(IfOutbox, lg.outbox_seq) if lg.outbox_seq else None
            if ob is not None:
                return {"cond": {"if_no": ob.if_no, "if_key": ob.if_key,
                                 "created_from": ob.created_at.date().isoformat(), "created_to": today}}
            return {"cond": {"if_no": lg.if_no, "created_from": lg.started_at.date().isoformat(), "created_to": today}}
        run = ctx.session.get(SyJobRun, int(r["run_seq"]))
        if run is None:
            raise NotFound("이미 없는 실행입니다. 다시 조회하십시오.")
        day = run.started_at.date().isoformat()
        return {"cond": {"created_from": day, "created_to": day}}

    def jump_to_md(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """01-34는 묶음별 현황이라 고른 행과 상관없이 조건 없이 연다(01-34의 조회조건 이름은 그 화면이 정한다)."""
        return {"cond": {}}
