"""단계별 조사(AI 06): 규칙이 원인을 못 정했거나 "왜"를 모를 때, 모델이 조회할 기록을 고르며 한 단계씩 조사한다.

- 언제: 첫 경보의 원인이 없거나, 첫째 원인이 `높음`이 아니거나, 첫째 원인에 `dig = true`가 붙었을 때만.
- 어떻게: 모델 호출(허브) → 모델이 고른 조회를 `call_id`와 함께 차례로 실행(허브) → 다시 모델 호출 … → 결론.
  대화 기록과 조회 결과는 허브가 보관한다. 에이전트는 결과를 모델에 글로 넘기지 않는다.
- 안전: 도구·횟수·시간·근거의 제한은 허브가 강제한다. 에이전트는 마감(`expires_at`) 3분 전에 스스로 멈추고,
  허브가 어떤 이유로든 거절하면 규칙 결과로 기록을 만든다. 모델은 심각도를 바꾸거나 경보를 닫지 못한다.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from .compose import WHY_NO_MODEL, subject
from .hubclient import HubClient, HubError
from .judge import HIGH, LOW, SOME, Finding, parse_time

MAX_TURNS = 12  # 허브의 모델 호출 한도와 같다. 이 안에 결론이 없으면 멈춘다
MAX_TOOL_CALLS = 30
MARGIN_SEC = 180  # 조사 건 마감 3분 전에는 새 조회·호출을 하지 않는다
OPEN_SEC = 1800  # 마감 시각을 모를 때: 허브가 조사 건을 여는 30분
MAX_REFS = 60
MAX_NOTE = 1500
LIKELIHOODS = (HIGH, SOME, LOW)


@dataclass
class Step:
    """모델이 고른 조회 하나와 그 결과."""

    why: str
    tool: str
    args: dict
    matched: int | None = None  # 조건에 맞은 기록 수
    error: str | None = None  # 조회가 실패했으면 오류 코드


@dataclass
class Result:
    conclusion: dict | None = None
    steps: list[Step] = field(default_factory=list)
    turns: int = 0  # 모델을 부른 횟수
    provider: str | None = None
    model: str | None = None
    stopped: str | None = None  # 결론 없이 멈춘 까닭(기록에 적는다)
    skip_summary: bool = False  # 마감이 코앞이거나 허브에 닿지 않아 요약 호출도 하지 않는다


def needed(findings: list[Finding]) -> bool:
    causes = findings[0].causes
    return not causes or causes[0].likelihood != HIGH or causes[0].dig


def make_note(findings: list[Finding]) -> str:
    """모델에게 주는 규칙 판정(1,500자 이내). 주입 의심·대외비 경보의 제목은 `subject`가 가린다."""
    f = findings[0]
    lines = [f"경보: {subject(f)}"]
    for i, x in enumerate(f.causes, start=1):
        s = f"원인 후보 {i}: {x.name}, 가능성 {x.likelihood}. 근거: {' '.join(x.pros) or '-'} 반론: {' '.join(x.cons) or '-'}"
        lines.append(s + (" 어디인지는 알지만 왜인지는 모릅니다." if x.dig else ""))
    if not f.causes:
        lines.append("규칙에 맞는 원인 후보가 없습니다.")
    if len(findings) > 1:
        lines.append("함께 온 경보: " + " / ".join(subject(g) for g in findings[1:]))
    unknown = list(dict.fromkeys(f.unknowns + list((f.playbook or {}).get("unknowns") or [])))
    if unknown:
        lines.append("아직 모르는 것: " + " ".join(unknown))
    return "\n".join(lines)[:MAX_NOTE]


def time_left(job: dict, started: float) -> Callable[[], float]:
    """조사 건 마감까지 남은 초. 허브 시계와 이 PC의 시계를 섞지 않도록 `requested_at`부터 마감까지의 길이만 쓰고 경과는 단조 시계로 잰다."""
    t0, t1 = parse_time(job.get("requested_at")), parse_time(job.get("expires_at"))
    total = (t1 - t0).total_seconds() if t0 and t1 else OPEN_SEC
    return lambda: total - (time.monotonic() - started)


def _why(e: HubError) -> str:
    return WHY_NO_MODEL.get(e.code, f"{e.status or '연결 실패'} {e.code}")


def _text(v: object, limit: int) -> str:
    return str(v or "").strip()[:limit]


def _conclusion(raw: dict) -> dict | None:
    """허브가 준 결론을 다시 한번 모양만 맞춘다. 원인이 비었으면 결론으로 치지 않는다."""
    cause = _text(raw.get("cause"), 100)
    if not cause:
        return None
    dicts = lambda key: [x for x in raw.get(key) or [] if isinstance(x, dict)]  # noqa: E731
    return {"cause": cause, "target": _text(raw.get("target"), 100), "summary": _text(raw.get("summary"), 800),
            "likelihood": raw.get("likelihood") if raw.get("likelihood") in LIKELIHOODS else LOW,
            "evidence": [{"ref": _text(x.get("ref"), 60), "says": _text(x.get("says"), 300)} for x in dicts("evidence") if _text(x.get("ref"), 60)],
            "rejected": [{"name": _text(x.get("name"), 100), "why": _text(x.get("why"), 300)} for x in dicts("rejected") if _text(x.get("name"), 100)],
            "unknowns": [_text(x, 300) for x in raw.get("unknowns") or [] if _text(x, 300)][:8],
            "steps": [_text(x, 300) for x in raw.get("steps") or [] if _text(x, 300)][:8],
            "evidence_dropped": raw.get("evidence_dropped") if isinstance(raw.get("evidence_dropped"), int) else 0,
            "likelihood_lowered": raw.get("likelihood_lowered") is True}


def _run_tool(client: HubClient, run_id: str, call: dict) -> Step:
    tool, args, why = call.get("tool"), call.get("args"), _text(call.get("why"), 300)
    if not isinstance(tool, str) or not tool or not isinstance(call.get("call_id"), str) or not isinstance(args or {}, dict):
        return Step(why, str(tool or "-"), {}, error="malformed_call")
    step = Step(why, tool, args or {})
    try:
        out = client.tool(tool, step.args, run_id, call_id=call["call_id"])
    except HubError as e:  # 한 조회가 실패해도 계속한다. 허브가 실패를 모델에 알린다
        step.error = e.code
        return step
    n = (out.get("counts") or {}).get("matched")
    step.matched = n if isinstance(n, int) and not isinstance(n, bool) else len(out.get("items") or [])
    return step


def investigate(client: HubClient, run_id: str, findings: list[Finding], refs: list[str], left: Callable[[], float]) -> Result:
    res = Result()
    note, data_refs, calls_done = make_note(findings), refs[:MAX_REFS], 0
    for turn in range(MAX_TURNS):
        if left() < MARGIN_SEC:
            res.stopped, res.skip_summary = "조사 건 마감이 가까워 멈췄습니다", True
            return res
        try:
            out = client.investigate(run_id, data_refs if turn == 0 else None, note if turn == 0 else None,
                                     timeout=max(10.0, min(client.investigate_timeout, left() - 30)))
        except HubError as e:  # 종류를 가리지 않는다. 409(이미 끝난 조사)도 여기서 끝난다
            res.stopped, res.skip_summary = _why(e), e.status is None
            return res
        res.turns += 1
        res.provider, res.model = out.get("provider") or res.provider, out.get("model") or res.model
        if isinstance(out.get("conclusion"), dict):
            res.conclusion = _conclusion(out["conclusion"])
            if res.conclusion is None:
                res.stopped = "모델이 원인이 없는 결론을 냈습니다"
            return res
        calls = [c for c in out.get("calls") or [] if isinstance(c, dict)]
        if not calls:
            res.stopped = "모델이 결론도 조회도 내지 않았습니다"
            return res
        for call in calls:
            if left() < MARGIN_SEC:
                res.stopped, res.skip_summary = "조사 건 마감이 가까워 멈췄습니다", True
                return res
            if calls_done >= MAX_TOOL_CALLS:
                res.stopped = "조회 횟수를 모두 썼습니다"
                return res
            calls_done += 1
            res.steps.append(_run_tool(client, run_id, call))
    res.stopped = "조사 차례를 모두 썼습니다"
    return res

