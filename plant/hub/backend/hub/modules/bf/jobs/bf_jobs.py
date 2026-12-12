"""아침 점검 예약 작업(AI 01 9절): `OPS.MORNING` 매일 07:30 — `ops_morning`에 `/run`을 서명해 통지한다(02 3.1절).

허브가 하는 일은 통지뿐이다. 에이전트가 도구로 자료를 모으고 판정해 `POST /agent/v1/briefings`로 올리면 허브가 저장·메일을 처리한다
(`bf/services.py`). 통지가 가지 않으면(에이전트가 꺼져 있거나 정지·미설치) 작업이 실패로 남고, 다음 날 `hub.status`의 작업 실패로 보인다.

`since`는 지난 브리핑의 시각이다(없으면 24시간 전). IF-AI-01의 기간 상한(48시간)에 맞춰 48시간을 넘지 않게 한다.
작업 매개변수: `agent_cd`(기본 `ops_morning`), `since`(ISO, 수동 실행 때 정할 때).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.jobs import JobContext, JobResult, job

from ...ag import services as ag
from ...ag.models import AgAgent
from ..models import BfBriefing

MAX_SINCE = timedelta(hours=48)
DEFAULT_AGENT = "ops_morning"


def pick_since(last: datetime | None, now: datetime, given: str | None = None) -> datetime:
    if given:
        t = datetime.fromisoformat(given)
    else:
        t = last or (now - timedelta(hours=24))
    return max(t, now - MAX_SINCE).replace(microsecond=0)


@job("OPS.MORNING", lock_min=15)
def morning(ctx: JobContext) -> JobResult:
    s = ctx.session
    params = ctx.params or {}
    agent_cd = str(params.get("agent_cd") or DEFAULT_AGENT)
    a = s.scalars(select(AgAgent).where(AgAgent.agent_cd == agent_cd)).first()
    if a is None or code_name(a.status) != ag.ST_INSTALLED:
        return JobResult(errors=1, result="실패", detail=f"에이전트 {agent_cd}이(가) 설치되어 있지 않습니다.")
    last = s.scalar(select(BfBriefing.created_at).where(BfBriefing.agent_cd == agent_cd)
                    .order_by(BfBriefing.briefing_seq.desc()).limit(1))
    now = clock.now()
    since = pick_since(last, now, params.get("since"))
    run_id = f"m{now:%Y%m%d-%H%M%S}"
    status = ag.deliver(a, "/run", {"run_id": run_id, "since": since.isoformat(), "kind": ctx.run_kind,
                                     "requested_at": now.isoformat()})
    if status == 200:
        return JobResult(processed=1, detail=f"{agent_cd}에 통지: run_id={run_id}, since={since.isoformat()}")
    why = "연결하지 못했습니다" if status is None else f"HTTP {status}"
    return JobResult(errors=1, result="실패", detail=f"{agent_cd} 통지 실패({why}): run_id={run_id}")
