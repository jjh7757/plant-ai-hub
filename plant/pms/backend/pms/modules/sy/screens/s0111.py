"""01-11 배치·연동 현황 (설계서 01 5.11절, 4.9절). 설정 > 연동 관리, 메뉴 `SET11`. ERP `작업처리결과모니터링`과 같은 모양이고 이쪽 결과 칸 이름이 `PMS`다.

행의 출처
- 예약 실행 한 번(`sy_job_run`)이 한 행이다. 예약명·작업명·예약유형은 그 실행의 작업(`sy_job`)에서 온다.
- 예약 실행에 속하지 않는 연동 기록(`if_log.job_run_seq`가 NULL)도 한 행씩이다: 즉시 송신은 예약유형 `즉시`, ERP에서 받은 호출은 `수신`.
  예약명과 작업명은 인터페이스 번호다.
- 상대 결과: 보낸 호출은 ERP가 돌려준 결과, 받은 호출은 서명·형식 검증. PMS 결과: 보낸 호출은 대기열 처리, 받은 호출은 받는 처리의 반영 결과.
- 기본 정렬은 시작 시각(오래된 것부터)이라 4.9절의 아침 배치 일곱 줄이 연달아 보인다. 선행 미완료·선행 실패로 돈 줄은 PMS 결과 `경고`와 상세에 사유가 있다.
- 건수 배지(성공 / 경고 / 실패 / 보류 / 전체)는 행의 종합 상태(둘 중 하나라도 실패면 실패, 받은 호출을 보류로 남겼으면 보류, 둘 중 하나라도 경고면 경고)로,
  `상태` 조건(접는 조건)을 뺀 나머지 조건에 맞는 건수다.
- `오류만`은 상대·PMS 결과 중 하나라도 `실패`인 행만. 바로가기: 연동 기록(01-13), 연동 대기열(01-12).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import or_, select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Invalid, NotFound
from plant_common.screen import F, Jump, ScreenContext, Sheet, screen

from ....screenbase import Badge, PmsScreen
from ..models import IfLog, SyJob, SyJobRun
from .s0113 import day_range

LIMIT = 2000
STATES = ["성공", "경고", "실패", "보류"]

COLS = [
    F("row_kind", "행 종류", hidden=True),
    F("run_seq", "실행", "int", hidden=True),
    F("log_seq", "기록", "int", hidden=True),
    F("job_name", "예약명", readonly=True, width=190),
    F("task_name", "작업명", readonly=True, width=150),
    F("job_kind_cd", "예약유형", "code", major="1204", readonly=True, width=70),
    F("started_at", "시작", "datetime", readonly=True, width=150),
    F("ended_at", "종료", "datetime", readonly=True, width=150),
    F("elapsed_sec", "소요(초)", "int", readonly=True, width=70),
    F("wait_min", "선행 대기(분)", "int", readonly=True, width=90),
    F("peer_result_cd", "상대 결과", "code", major="1205", readonly=True, width=70),
    F("peer_detail", "상대 상세", readonly=True, width=220),
    F("pms_result_cd", "PMS 결과", "code", major="1205", readonly=True, width=70),
    F("pms_detail", "PMS 상세", readonly=True, width=300),
    F("processed_count", "처리건수", "int", readonly=True, width=70),
    F("warn_count", "경고건수", "int", readonly=True, width=70),
    F("error_count", "오류건수", "int", readonly=True, width=70),
]


def state_of(peer: str | None, pms: str | None, pms_detail: str | None) -> str:
    names = {code_name(c) if c else None for c in (peer, pms)}
    if "실패" in names:
        return "실패"
    if (pms_detail or "").startswith("보류"):
        return "보류"
    return "경고" if "경고" in names else "성공"


@screen("01-11")
class BatchStatusScreen(PmsScreen):
    module = "sy"
    menu_cd = "SET11"
    in_menu = True
    menu_label = "배치·연동 현황"
    name = "배치·연동 현황"
    kind = "조회"
    badges = [Badge(s, s, {"state": s}) for s in STATES] + [Badge("all", "전체", {"state": ""})]
    cond = [
        F("run_from", "처리일자(부터)", "date", required=True, default="today"),
        F("run_to", "처리일자(까지)", "date", required=True, default="today"),
        F("job_kind_cd", "예약유형", "code", major="1204"),
        F("task_name", "인터페이스·작업명"),
        F("only_error", "오류만", "check"),
    ]
    cond_more = [F("state", "상태", "select", options=[{"value": "", "label": "전체"}] + [{"value": s, "label": s} for s in STATES])]
    sheets = [Sheet(id="sheet1", label="배치·연동 현황", key=["row_kind", "run_seq", "log_seq"], columns=COLS, editable=False,
                    row_add=False, row_delete=False)]
    jumps = [Jump(id="to_log", label="연동 기록", target="01-13", **{"from": "sheet1"}),
             Jump(id="to_outbox", label="연동 대기열", target="01-12", **{"from": "sheet1"})]

    # ---------- 조회 ----------
    def _rows(self, s, cond: dict) -> list[dict]:
        lo, hi = day_range(cond.get("run_from"), cond.get("run_to"))
        want = cond.get("job_kind_cd")
        rows: list[dict] = []
        q = select(SyJobRun, SyJob).join(SyJob, SyJob.job_seq == SyJobRun.job_seq)
        if lo:
            q = q.where(SyJobRun.started_at >= lo)
        if hi:
            q = q.where(SyJobRun.started_at < hi)
        if want:
            q = q.where(SyJob.job_kind_cd == want)
        if cond.get("task_name"):
            t = cond["task_name"].strip()
            q = q.where(or_(SyJob.task_name.contains(t), SyJob.job_name.contains(t)))
        for run, job in s.execute(q.order_by(SyJobRun.started_at.desc(), SyJobRun.run_seq.desc()).limit(LIMIT)):
            rows.append({"row_kind": "run", "run_seq": run.run_seq, "log_seq": None, "job_name": job.job_name, "task_name": job.task_name,
                         "job_kind_cd": job.job_kind_cd, "started_at": run.started_at, "ended_at": run.ended_at,
                         "elapsed_sec": int((run.ended_at - run.started_at).total_seconds()) if run.ended_at else None,
                         "wait_min": run.wait_min, "peer_result_cd": run.peer_result_cd, "peer_detail": run.peer_detail,
                         "pms_result_cd": run.pms_result_cd, "pms_detail": run.pms_detail, "processed_count": run.processed_count,
                         "warn_count": run.warn_count, "error_count": run.error_count})
        immediate, received, send = code("1204", "즉시"), code("1204", "수신"), code("1202", "보냄")
        if not want or want in (immediate, received):
            lq = select(IfLog).where(IfLog.job_run_seq.is_(None))
            if lo:
                lq = lq.where(IfLog.started_at >= lo)
            if hi:
                lq = lq.where(IfLog.started_at < hi)
            if want:
                lq = lq.where((IfLog.direction_cd == send) if want == immediate else (IfLog.direction_cd != send))
            if cond.get("task_name"):
                lq = lq.where(IfLog.if_no.contains(cond["task_name"].strip()))
            for lg in s.scalars(lq.order_by(IfLog.started_at.desc(), IfLog.log_seq.desc()).limit(LIMIT)):
                rows.append({"row_kind": "log", "run_seq": None, "log_seq": lg.log_seq, "job_name": lg.if_no, "task_name": lg.if_no,
                             "job_kind_cd": immediate if lg.direction_cd == send else received, "started_at": lg.started_at,
                             "ended_at": lg.ended_at, "elapsed_sec": round(lg.elapsed_ms / 1000) if lg.elapsed_ms is not None else None,
                             "wait_min": None, "peer_result_cd": lg.peer_result_cd, "peer_detail": lg.peer_detail,
                             "pms_result_cd": lg.pms_result_cd, "pms_detail": lg.pms_detail, "processed_count": lg.processed_count,
                             "warn_count": 1 if lg.warn_detail else 0, "error_count": lg.error_count})
        fail = code("1205", "실패")
        if cond.get("only_error"):
            rows = [r for r in rows if fail in (r["peer_result_cd"], r["pms_result_cd"])]
        rows.sort(key=lambda r: (r["started_at"] or datetime.min, r["run_seq"] or 0, r["log_seq"] or 0))
        return rows[-LIMIT:]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        rows = self._rows(ctx.session, cond)
        for r in rows:
            r["_state"] = state_of(r["peer_result_cd"], r["pms_result_cd"], r["pms_detail"])
        counts = {s: sum(1 for r in rows if r["_state"] == s) for s in STATES}
        want = cond.get("state")
        if want:
            if want not in STATES:
                raise Invalid("상태는 성공·경고·실패·보류 중에서 고르십시오.")
            rows = [r for r in rows if r["_state"] == want]
        total = sum(counts.values())
        for r in rows:
            r.pop("_state", None)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}, "badges": {**counts, "all": total}}

    # ---------- 바로가기 ----------
    @staticmethod
    def _one(rows: list[dict]) -> dict:
        if len(rows) != 1:
            raise Invalid("행 하나를 고르십시오.")
        return rows[0]

    def _day_of(self, ctx: ScreenContext, r: dict):
        if r.get("row_kind") == "run":
            run = ctx.session.get(SyJobRun, int(r["run_seq"]))
            if run is None:
                raise NotFound("이미 없는 실행입니다. 다시 조회하십시오.")
            return run.started_at.date().isoformat(), None
        lg = ctx.session.get(IfLog, int(r["log_seq"]))
        if lg is None:
            raise NotFound("이미 없는 기록입니다. 다시 조회하십시오.")
        return (lg.started_at or clock.now()).date().isoformat(), lg

    def jump_to_log(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """선택 행의 연동 기록. 연동 기록 행이면 그 건의 인터페이스·연동키로, 예약 실행이면 그날의 기록을 연다."""
        day, lg = self._day_of(ctx, self._one(rows))
        cond = {"log_from": day, "log_to": day}
        if lg is not None:
            cond["if_no"] = lg.if_no
            if lg.if_key:
                cond["if_key"] = lg.if_key
        return {"cond": cond}

    def jump_to_outbox(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        day, lg = self._day_of(ctx, self._one(rows))
        cond = {"created_from": day, "created_to": clock.today().isoformat()}
        if lg is not None:
            cond["if_no"] = lg.if_no
            if lg.if_key:
                cond["if_key"] = lg.if_key
        return {"cond": cond}
