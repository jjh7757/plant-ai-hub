"""예약 작업.

- `OP.ALERT.NOTIFY` 1분마다(AI 02 4.5절): 심각도 상 경보를 IT-OPS에게 바로 알린다. 이어서 아무도 읽지 않은 알림을 다시 알린다(AI 23 2절).
- `OP.ALERT.INVESTIGATE` 1분마다(9절): 상 경보의 조사 건을 열어 조사 에이전트를 부르고, 기한이 지난 건을 닫는다.
- `OP.CHECK.PURGE` 매일(4.6절): 보관 기간이 지난 점검 이력을 지운다.
- `OP.RECORD.PURGE` 매시간(AI 06 2절): 48시간 지난 수집 기록을 지운다.
- `OP.WATCH` 5분마다(AI 22): 수집기 침묵·허브 예약 작업 미실행·백업 실패·승인된 작업 없는 외부 업체 원격 접속을 허브가 스스로 판정해 경보를 만든다(상태가 바뀔 때만).
- `OP.ACCOUNTS` 매일 06:30(AI 26): 퇴직한 사람의 계정이 업무 시스템 넷에 아직 살아 있는지 IF-AI-04로 묻고, 살아 있으면 경보로 알린다(상태가 바뀔 때만).
- `OP.RECON` 매일 06:40(AI 28): 제조 연동 두 흐름(작업지시 ERP → MES, 생산실적 MES → ERP)의 보낸 쪽·받은 쪽 문서 목록을 IF-AI-09로 받아 견주고, 빠짐·순번 뒤짐·남음을 경보로 알린다(상태가 바뀔 때만).
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import delete

from plant_common import clock
from plant_common.jobs import JobContext, JobResult, job
from plant_common.system import cfg

from ...bf.services import SEND_FAIL, SEND_NONE
from .. import investigate as inv
from .. import renotify
from .. import services as op
from .. import accounts, recon, watch
from ..models import RECORD_KEEP_HOURS, OpCheckLog, OpRecord
from ..monitor import keep_days


@job("OP.ALERT.NOTIFY")
def notify(ctx: JobContext) -> JobResult:
    r = op.notify_high(ctx.session)
    again = renotify.run(ctx.session)  # AI 23 2절: 아무도 읽지 않은 긴급 경보 알림을 다시 알린다
    extra = (f", 다시 알림 {again['renotified']}건" if again["renotified"] else "") + (f", 다시 알림 메일 {again['mailed']}건" if again["mailed"] else "") + (
        f", 다시 알림 메일 기다림 {again['waiting']}건" if again["waiting"] else "")
    if r["result"] is None:
        return JobResult(processed=again["mailed"], detail="알릴 상 경보 없음" + extra)
    detail = f"새 경보 {r['new']}건, 메일에 실은 경보 {r['mailed']}건({r['result']})" + (f", 기다림 {r['waiting']}건" if r["waiting"] else "") + extra
    return JobResult(processed=r["mailed"] + again["mailed"], errors=int(r["result"] in (SEND_FAIL, SEND_NONE)), detail=detail)


@job("OP.ALERT.INVESTIGATE")
def investigate(ctx: JobContext) -> JobResult:
    r = inv.open_and_call(cfg().database)  # 조사 건을 먼저 커밋해야 하므로 작업의 세션을 쓰지 않는다
    if r["agent"] is None and not r["failed"]:
        return JobResult(processed=0, detail="설치된 조사 에이전트 없음")
    detail = f"조사 건 {r['opened']}건 열고 {r['called']}건 부름" + (f", 기다리는 경보 {r['waiting']}건" if r["waiting"] else "") + (
        f", 결과 없이 닫음 {r['failed']}건" if r["failed"] else "")
    return JobResult(processed=r["called"], errors=r["failed"], result="실패" if r["failed"] else None, detail=detail)


@job("OP.CHECK.PURGE")
def purge(ctx: JobContext) -> JobResult:
    days = keep_days(ctx.session)
    n = ctx.session.execute(delete(OpCheckLog).where(OpCheckLog.at < clock.now() - timedelta(days=days))).rowcount or 0
    return JobResult(processed=n, detail=f"{days}일 지난 점검 이력 {n}건 삭제")


@job("OP.RECORD.PURGE")
def purge_records(ctx: JobContext) -> JobResult:
    n = ctx.session.execute(delete(OpRecord).where(OpRecord.at < clock.now() - timedelta(hours=RECORD_KEEP_HOURS))).rowcount or 0
    return JobResult(processed=n, detail=f"{RECORD_KEEP_HOURS}시간 지난 수집 기록 {n}건 삭제")


@job("OP.WATCH")
def watch_hub(ctx: JobContext) -> JobResult:
    r = watch.run(ctx.session)
    if r["skipped"]:
        return JobResult(processed=0, detail="허브 감시 꺼짐([op.watch] enabled = false)")
    return JobResult(processed=r["opened"] + r["recovered"] + r["remote"],
                     detail=f"점검 {r['checked']}건, 새 경보 {r['opened']}건, 복구 {r['recovered']}건" + (f", 원격 접속 경보 {r['remote']}건" if r["remote"] else ""))


@job("OP.ACCOUNTS")
def accounts_check(ctx: JobContext) -> JobResult:
    r = accounts.run(ctx.session)
    if r["skipped"]:
        return JobResult(processed=0, detail="퇴직자 계정 대조 꺼짐([op.accounts] enabled = false)")
    return JobResult(processed=r["opened"] + r["recovered"], errors=r["failed"], result="경고" if r["failed"] else None,
                     detail=f"대조 {r['checked']}건, 새 경보 {r['opened']}건, 복구 {r['recovered']}건" + (f", 읽지 못한 시스템 {r['failed']}곳" if r["failed"] else ""))


@job("OP.RECON")
def recon_check(ctx: JobContext) -> JobResult:
    r = recon.run(ctx.session)
    if r["skipped"]:
        return JobResult(processed=0, detail="문서 대사 꺼짐([op.recon] enabled = false)")
    return JobResult(processed=r["opened"] + r["recovered"], errors=r["failed"], result="경고" if r["failed"] else None,
                     detail=f"판정 {r['checked']}건, 새 경보 {r['opened']}건, 복구 {r['recovered']}건" + (f", 읽지 못한 흐름 {r['failed']}곳" if r["failed"] else ""))
