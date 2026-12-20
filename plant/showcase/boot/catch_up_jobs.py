"""재시드 뒤 허브 예약 작업 따라잡기. `server/reseed.sh` 5단계가 허브 컨테이너 안에서 실제 시각으로 한 번 부른다.

    /app/plant/hub/backend/.venv/bin/python /app/plant/showcase/boot/catch_up_jobs.py

까닭: 시드는 허브 시계를 시나리오 날짜(2026-12-18·12-19, `HUB_DEMO_TODAY`)로 옮겨 돌린다. 그래서 예약 작업 행의 만든 시각(`sy_job.created_at`)과
시드가 손으로 돌린 실행 기록(`sy_job_run`)이 시나리오 시각으로 남는다. 상시 앱은 실제 날짜로 돌므로(폭 0) 허브 감시(`OP.WATCH`, AI 22)가
실제 지금으로 보면 "제때 돌지 않았다"가 된다. 감시는 마지막 정상 실행(없으면 만든 때)부터 주기의 3배 + 5분이 지나면 늦음으로 본다.
- 수집 기록 정리(`OP.RECORD.PURGE`, 60분 간격)는 시드에서 한 번도 돌지 않아 만든 때(12-18)부터 센다. 기준이 185분이라 어느 날 재시드해도
  첫 감시에서 늦음이 되고, 작업자는 처음 뜰 때 이 작업을 60분 뒤로 잡으므로 그동안 경보가 남는다(2026-12-20 로컬 재시드에서 확인).
- 매일 작업은 기준이 72시간 5분이라 2026-12-21쯤부터 재시드하면 시드에서 돌지 않은 것(사원 동기화·정리 작업·퇴직자 계정 대조·문서 대사)이,
  12-22쯤부터는 시드가 돌린 것(감사 무결성 검사·아침 점검)도 늦음이 된다. 작업자는 이 작업들을 다음 예정 시각(최대 하루 뒤)에야 돌린다.

감시 규칙은 실제 운영 판정이라 바꾸지 않는다. 대신 작업자(hub-worker)를 띄우기 전에, 감시가 다음 예정 실행보다 먼저 늦음으로 볼 작업을
실제로 한 번 돌려 실제 시각의 정상 실행 기록을 만든다(수동 실행, `hub job run`과 같은 길이라 실행 기록에 `수동`으로 남고 다음 예정 시각은 그대로다).

- 먼저 수집기 보고가 실제 시각으로 들어올 때까지 기다린다(최대 7분, `wait_collectors`). 허브가 받은 마지막 보고 시각도 시나리오 시각이라
  그 전에 감시가 돌면 "운영 수집기 보고가 N분째 없습니다"가 나기 때문이다.
- 고르는 법: 작업마다 작업자가 처음 돌릴 때(`next_run_at`이 없으면 지금 뒤 첫 예정 시각, 지났으면 지금)에 여유 15분을 더한 시각으로 감시 판정
  (`watch.job_findings`)을 그대로 불러 늦음이면 고른다. 판정 코드를 베끼지 않으므로 감시 규칙이 바뀌어도 같이 따라간다. 감시 작업 자신은 보지 않는다.
- 도는 순서: 간격 작업 먼저, 매일 작업은 하루 안의 예정 시각 순서(사원 동기화 → 퇴직자 계정 대조 → 문서 대사 → 아침 점검).
- 돌리는 것은 실제 일이다. 정리 작업은 보관 기간이 지난 것을 지우고(어차피 그 예정 시각에 지운다), 퇴직자 계정 대조·문서 대사는 지금 자료로 판정한다
  (경보가 나면 다음 날 아침에도 날 실제 판정이다). 아침 점검이 고르면(12-22쯤부터 재시드할 때) 에이전트에 통지하므로 실제 날짜의 브리핑과 메일이 하나 더 생기고
  모델을 한 번 부른다(하루 호출 한도 안).
- 끝에 지금 시각의 감시 판정(수집기·작업·백업)에서 이상인 것을 미리 보여 준다. 실행이 실패해도 종료 코드는 0이다(재시드의 성패는 health.sh가 본다).
"""

from __future__ import annotations

import sys
from datetime import datetime, time, timedelta

MARGIN = timedelta(minutes=15)  # 작업자가 뜨는 데 걸리는 시간과 작업 하나가 도는 시간의 여유
COLLECTOR_WAIT_SEC = 420  # 수집기의 지금 상태 보고 주기(5분) + 여유


def expected_start(job, now: datetime) -> datetime | None:
    """작업자가 이 작업을 처음 돌릴 시각. `run_due`와 같은 규칙: 예정이 없으면 지금 뒤 첫 예정으로 잡기만 하고, 지났으면 바로 돌린다."""
    from plant_common.jobs import next_run_of

    if job.next_run_at is None:
        return next_run_of(job, now)
    return max(job.next_run_at, now)


def plan(s, now: datetime, c=None, margin: timedelta = MARGIN) -> list:
    """감시가 다음 예정 실행보다 먼저 늦음으로 볼 사용 중 작업(돌릴 순서대로)."""
    from sqlalchemy import select

    from plant_common.codes import code_name

    from hub.modules.op import watch
    from hub.modules.sy.models import SyJob

    c = c or watch.current()
    seen: dict[datetime, dict[str, bool]] = {}
    out = []
    for j in s.scalars(select(SyJob).where(SyJob.use_yn.is_(True), SyJob.task_name != watch.JOB_TASK)):
        start = expected_start(j, now)
        if start is None:  # 예약이 아닌 작업(즉시·수신)
            continue
        at = start + margin
        if at not in seen:
            seen[at] = {f.check_id: f.bad for f in watch.job_findings(s, at, c)}
        if seen[at].get(f"{watch.PREFIX}job:{j.task_name}"):
            out.append(j)
    out.sort(key=lambda j: (code_name(j.job_kind) != "간격", j.run_time or time(0), j.job_seq))
    return out


def run_picked(db, picked: list[tuple[int, str, str]]) -> list[tuple[str, str, str]]:
    """고른 작업을 하나씩 수동 실행한다. (처리 이름, 결과, 내용) 목록."""
    from plant_common.jobs import run_job

    from hub.modules.sy.models import SyJobRun

    out = []
    for seq, task, _name in picked:
        try:
            run_seq = run_job(seq, manual_by=0)
        except Exception as e:  # noqa: BLE001  잠금이 살아 있거나 처리가 없는 등. 나머지는 계속 돌린다
            out.append((task, "실행 못함", type(e).__name__))
            continue
        with db() as s:
            r = s.get(SyJobRun, run_seq)
            out.append((task, r.hub_result or "?", (r.hub_detail or "")[:160]))
    return out


def preview(s, now: datetime, c=None) -> list[str]:
    """지금 감시가 보면 이상인 점검 ID(수집기·작업·백업). 감시 작업이 쓰는 판정 함수를 그대로 부른다(경보는 만들지 않는다)."""
    from hub.modules.op import watch

    c = c or watch.current()
    found = []
    if c.collector:
        found += watch.collector_findings(s, now)
    if c.jobs:
        found += watch.job_findings(s, now, c)
    if c.backups:
        found += watch.backup_findings(s, now)
    return [f.check_id for f in found if f.bad]


def wait_collectors(db, timeout_sec: float, every_sec: float = 10, sleep=None) -> list[str]:
    """수집기 보고가 실제 시각으로 들어올 때까지 기다린다. 끝까지 끊긴 것으로 보이는 수집기 계정(점검 ID) 목록.

    허브가 받은 마지막 보고 시각(`op_check_report.received_at`)도 시드 중에는 허브 시계를 따라 시나리오 시각이다. 수집기는 자기 상태 파일에
    실제 시각으로 마지막 보고를 적어 두므로 상시 수집기는 그로부터 5분(`STATUS_SEC`) 뒤에야 다시 보고한다. 그 전에 첫 감시가 돌면
    "운영 수집기 보고가 N분째 없습니다"(상)가 난다(2026-12-20 로컬 재시드에서 따라잡기 직후 미리 보기로 확인)."""
    import time as _t

    from plant_common import clock

    from hub.modules.op import watch

    sleep = sleep or _t.sleep
    if not watch.current().collector:
        return []
    t0 = _t.monotonic()
    while True:
        with db() as s:
            lost = [f.check_id for f in watch.collector_findings(s, clock.now()) if f.bad]
        if not lost or _t.monotonic() - t0 >= timeout_sec:
            return lost
        sleep(every_sec)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    from plant_common import clock

    from hub.config import load_settings
    from hub.main import discover
    from hub.system import build_system

    cfg = build_system(load_settings())  # 허브 작업자와 같은 시동: HUB_DEMO_TODAY(상시 앱은 폭 0)를 시계에 건다
    discover()
    t0 = clock.now()
    lost = wait_collectors(cfg.database.session, COLLECTOR_WAIT_SEC)
    print(f"수집기 보고 기다림 {int((clock.now() - t0).total_seconds())}초: " + ("모두 들어옴" if not lost else "아직 끊김 " + ", ".join(lost)))
    now = clock.now()
    with cfg.database.session() as s:
        picked = [(j.job_seq, j.task_name, j.job_name) for j in plan(s, now)]
    print(f"허브 예약 작업 따라잡기({now:%Y-%m-%d %H:%M}): 감시가 다음 예정 실행보다 먼저 늦음으로 볼 작업 {len(picked)}개")
    for task, result, detail in run_picked(cfg.database.session, picked):
        print(f"  {task}: {result}" + (f" ({detail})" if detail else ""))
    with cfg.database.session() as s:
        bad = preview(s, clock.now())
    print("지금 감시가 보면 이상: " + (", ".join(bad) if bad else "없음"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
