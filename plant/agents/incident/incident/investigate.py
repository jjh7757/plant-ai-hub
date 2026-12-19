"""단계별 조사(AI 06): 규칙이 원인을 못 정했거나 "왜"를 모를 때, 모델이 조회할 기록을 고르며 한 단계씩 조사한다.

- 언제: 첫 경보의 원인이 없거나, 첫째 원인이 `높음`이 아니거나, 첫째 원인에 `dig = true`가 붙었을 때만.
- 어떻게: 모델 호출(허브) → 모델이 고른 조회를 `call_id`와 함께 차례로 실행(허브) → 다시 모델 호출 … → 결론.
  대화 기록과 조회 결과는 허브가 보관한다. 에이전트는 결과를 모델에 글로 넘기지 않는다.
- 안전: 도구·횟수·시간·근거의 제한은 허브가 강제한다. 에이전트는 마감(`expires_at`) 3분 전에 스스로 멈추고,
  허브가 어떤 이유로든 거절하면 규칙 결과로 기록을 만든다. 모델은 심각도를 바꾸거나 경보를 닫지 못한다.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .compose import WHY_NO_MODEL, fit, subject
from .hubclient import HubClient, HubError
from .judge import HIGH, LOW, SOME, Finding, parse_time

MAX_TURNS = 12  # 허브의 모델 호출 한도와 같다. 이 안에 결론이 없으면 멈춘다
MAX_TOOL_CALLS = 30
MARGIN_SEC = 180  # 조사 건 마감 3분 전에는 새 조회·호출을 하지 않는다
OPEN_SEC = 1800  # 마감 시각을 모를 때: 허브가 조사 건을 여는 30분
log = logging.getLogger(__name__)
MAX_REFS = 60
MAX_CARDS = 40  # 첫 자료에 함께 넣는 시스템 그래프 자료(카드는 많아야 둘, 구성표는 허브의 항목 상한 40까지)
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
    graph: dict | None = None  # 이 조사가 본 시스템 그래프의 판(해시 앞 12자·만든 시각·적용 시각). 조사 기록에 한 줄 적는다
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


CAUSE_MAX = 200  # 허브가 주는 원인 글의 상한


PRIOR_WITHIN = timedelta(hours=2)  # 앞서 끝난 조사로 치는 시간
MAX_PRIOR = 5


def prior_refs(alerts: list[dict], now: datetime) -> list[str]:
    """첫 자료에 더할 앞 조사의 경보 ref(AI 12 5.3절). `ops.alerts` 항목의 `inv_*` 칸(허브가 준다)에서, 최근 두 시간 안에 조사가 끝난 **다른** 조사 건의
    경보를 조사 건마다 하나씩 가장 최근 것부터 다섯 개까지. 결론 글은 옮기지 않는다(가명 토큰이 조사마다 따로라 허브도 주지 않는다)."""
    found: dict[object, tuple[datetime, str]] = {}
    for a in alerts:
        done = parse_time(a.get("inv_done_at"))
        if a.get("inv_status") != "완료" or a.get("inv_this") is not False or done is None or not isinstance(a.get("ref"), str) or not now - PRIOR_WITHIN <= done <= now:
            continue
        key = a.get("inv_seq")
        if key not in found or done > found[key][0]:
            found[key] = (done, a["ref"])
    return [ref for _, ref in sorted(found.values(), reverse=True)[:MAX_PRIOR]]


def _conclusion(raw: dict) -> dict | None:
    """허브가 준 결론을 다시 한번 모양만 맞춘다. 원인이 비었으면 결론으로 치지 않는다. 허브의 오답 보완 칸(AI 12)은 허브가 줬을 때만 옮긴다."""
    cause = fit(str(raw.get("cause") or "").strip(), CAUSE_MAX)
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
            "likelihood_lowered": raw.get("likelihood_lowered") is True, **_hub_fields(raw, dicts)}


def _hub_fields(raw: dict, dicts: Callable[[str], list[dict]]) -> dict:
    """AI 12의 새 칸. `findings`(모델이 낸 별개의 발견), `changes_unaddressed`·`changes_unseen`(허브가 센 변경 묶음), `reasked`·`cause_cut`(허브가 한 일)."""
    out: dict = {}
    if isinstance(raw.get("findings"), list):
        out["findings"] = [{"ref": _text(x.get("ref"), 60), "what": _text(x.get("what"), 300)} for x in dicts("findings") if _text(x.get("ref"), 60) and _text(x.get("what"), 300)][:5]
        out["findings_dropped"] = raw.get("findings_dropped") if isinstance(raw.get("findings_dropped"), int) else 0
    # AI 17: 결론의 성격과, 승인된 작업이라는 주장을 허브가 목록으로 확인한 결과. 허브가 강제하므로 여기서는 모양만 맞춰 잃지 않고 넘긴다
    if isinstance(raw.get("nature"), str):
        out["nature"] = _text(raw.get("nature"), 20)
    if "work_claim" in raw:
        wc = raw.get("work_claim")
        out["work_claim"] = ({"state": _text(wc.get("state"), 10), "works": [_text(x, 20) for x in wc.get("works") or [] if isinstance(x, str)][:20],
                              "uncovered": [_text(x, 200) for x in wc.get("uncovered") or [] if isinstance(x, str)][:10]}
                             if isinstance(wc, dict) else None)
    # AI 18: 허브가 사고 서버의 프로세스를 시스템 구성과 견준 결과. 허브가 강제하므로 여기서는 모양만 맞춰 잃지 않고 넘긴다
    if "program_check" in raw:
        pc = raw.get("program_check")
        out["program_check"] = ({"hosts": [{"host": _text(h.get("host"), 60), "state": _text(h.get("state"), 20),
                                            "outside": [_text(x, 100) for x in h.get("outside") or [] if isinstance(x, str)][:5],
                                            "count": h.get("count") if isinstance(h.get("count"), int) and not isinstance(h.get("count"), bool) else 0}
                                           for h in pc.get("hosts") or [] if isinstance(h, dict) and _text(h.get("host"), 60)][:5],
                                 "lowered": pc.get("lowered") is True}
                                if isinstance(pc, dict) else None)
    # AI 16: 지식 검색에서 참고한 글. 제목·번호·판은 허브가 저장된 카드에서 붙인 값이다(기록과 화면은 허브가 저장한 결론에서 다시 가져오므로 여기 값은 메일 글에만 쓴다)
    if isinstance(raw.get("references"), list):
        out["references"] = [{k: _text(x.get(k), 200 if k == "why" else 100) for k in ("id", "title", "source", "version", "release", "why")}
                             for x in dicts("references") if _text(x.get("id"), 20) and _text(x.get("title"), 100)][:5]
        n = raw.get("kb_ids_removed")
        out["kb_ids_removed"] = n if isinstance(n, int) and not isinstance(n, bool) else 0
    out.update(_hypo_fields(raw, dicts))
    out.update(_relation_fields(raw, dicts))
    for key in ("changes_unaddressed", "changes_unseen"):
        if isinstance(raw.get(key), list):
            out[key] = [{"host": _text(x.get("host"), 60), "service": _text(x.get("service"), 60),
                         "count": x.get("count") if isinstance(x.get("count"), int) and not isinstance(x.get("count"), bool) else 0, "last_at": _text(x.get("last_at"), 30)}
                        for x in dicts(key) if _text(x.get("host"), 60)][:20]
    for key in ("reasked", "cause_cut"):
        if isinstance(raw.get(key), bool):
            out[key] = raw[key]
    return out


def _opt(v: object, limit: int) -> str | None:
    t = _text(v, limit)
    return t or None


def _hypo_fields(raw: dict, dicts: Callable[[str], list[dict]]) -> dict:
    """AI 19의 새 칸: `hypotheses`(가설과 판정), `checklist`(확인 목록), `check_gaps`, `rejected_unchecked`. 허브가 정하고 검사한 값이므로 여기서는 모양만 맞춘다.
    허브 스위치가 꺼져 있으면 칸이 없고, 그러면 아무것도 더하지 않는다(글이 지금과 같다)."""
    if not isinstance(raw.get("hypotheses"), list):
        return {}
    out: dict = {"hypotheses": [{"id": _text(x.get("id"), 20), "name": _text(x.get("name"), 100), "nature": _opt(x.get("nature"), 20), "host": _opt(x.get("host"), 60),
                                 "card": _opt(x.get("card"), 20), "verdict": _text(x.get("verdict"), 10), "why": _text(x.get("why"), 200), "link": _opt(x.get("link"), 60)}
                                for x in dicts("hypotheses") if _text(x.get("id"), 20) and _text(x.get("name"), 100)][:10]}
    out["checklist"] = [{"hypothesis": _text(x.get("hypothesis"), 20), "id": _text(x.get("id"), 20), "record": _opt(x.get("record"), 20), "tool": _opt(x.get("tool"), 40),
                         "host": _opt(x.get("host"), 60), "needs": [_text(n, 200) for n in x.get("needs") or [] if isinstance(n, str) and _text(n, 200)][:5],
                         "state": _text(x.get("state"), 20), "refs": [_text(r, 60) for r in x.get("refs") or [] if isinstance(r, str) and _text(r, 60)][:5],
                         **({"note": _text(x.get("note"), 200)} if _text(x.get("note"), 200) else {})}
                        for x in dicts("checklist") if _text(x.get("hypothesis"), 20) and _text(x.get("state"), 20)][:40]
    gaps = raw.get("check_gaps")
    out["check_gaps"] = gaps if isinstance(gaps, int) and not isinstance(gaps, bool) and gaps >= 0 else 0
    out["rejected_unchecked"] = [_text(x, 20) for x in raw.get("rejected_unchecked") or [] if isinstance(x, str) and _text(x, 20)][:10]
    if raw.get("no_hypotheses") is True:  # 가설을 세우지 않고 낸 결론(허브가 정한 값). 머리 줄은 허브가 저장한 결론으로 다시 쓴다
        out["no_hypotheses"] = True
    return out


def _relation_fields(raw: dict, dicts: Callable[[str], list[dict]]) -> dict:
    """AI 20의 새 칸: `relations`(앞 경보와의 관계), `link_paths`(길과 길 위의 항목 상태), `link_gaps`. 허브가 정하고 검사한 값이므로 여기서는 모양만 맞춘다.
    허브 스위치가 꺼져 있거나 후보가 없으면 칸이 없고, 그러면 아무것도 더하지 않는다(글이 지금과 같다)."""
    if not isinstance(raw.get("relations"), list):
        return {}
    num = lambda v: v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None  # noqa: E731
    out: dict = {"relations": [{"alert": num(x.get("alert")), "verdict": _text(x.get("verdict"), 10), "why": _text(x.get("why"), 200),
                                "refs": [_text(r, 60) for r in x.get("refs") or [] if isinstance(r, str) and _text(r, 60)][:5]}
                               for x in dicts("relations") if num(x.get("alert")) is not None and _text(x.get("verdict"), 10)][:10]}
    out["link_paths"] = [{"alert": num(p.get("alert")), "items": [{"host": _text(i.get("host"), 60), "record": _text(i.get("record"), 20), "state": _text(i.get("state"), 20)}
                                                                 for i in p.get("items") or [] if isinstance(i, dict) and _text(i.get("state"), 20)][:60]}
                         for p in dicts("link_paths") if num(p.get("alert")) is not None][:10]
    out["link_gaps"] = num(raw.get("link_gaps")) or 0
    return out


def _graph_meta(out: dict) -> dict | None:
    g = (out.get("counts") or {}).get("graph")
    return {k: g.get(k) for k in ("hash", "generated_at", "applied_at")} if isinstance(g, dict) and g.get("hash") else None


def _run_tool(client: HubClient, run_id: str, call: dict, res: Result | None = None) -> Step:
    tool, args, why = call.get("tool"), call.get("args"), _text(call.get("why"), 300)
    if not isinstance(tool, str) or not tool or not isinstance(call.get("call_id"), str) or not isinstance(args or {}, dict):
        return Step(why, str(tool or "-"), {}, error="malformed_call")
    step = Step(why, tool, args or {})
    try:
        out = client.tool(tool, step.args, run_id, call_id=call["call_id"])
    except HubError as e:  # 한 조회가 실패해도 계속한다. 허브가 실패를 모델에 알린다
        step.error = e.code
        return step
    if res is not None and res.graph is None and tool.startswith("sys."):
        res.graph = _graph_meta(out)
    n = (out.get("counts") or {}).get("matched")
    step.matched = n if isinstance(n, int) and not isinstance(n, bool) else len(out.get("items") or [])
    return step


def graph_cards(client: HubClient, run_id: str, triggers: list[dict]) -> tuple[list[str], dict | None]:
    """경보의 자산마다 `sys.host`를 한 번 불러 그 ref를 모은다(많아야 둘). 허브가 도구를 허용하지 않았거나 판을 쓸 수 없으면 조용히 건너뛴다.
    카드는 에이전트가 스스로 한 조회라 모델에는 허브가 첫 자료로 넘기는 ref로만 간다."""
    refs: list[str] = []
    graph = None
    for asset in list(dict.fromkeys(str(a.get("asset") or "").strip() for a in triggers))[:2]:
        if not asset or len(refs) >= 2:
            continue
        try:
            out = client.tool("sys.host", {"name": asset[:100]}, run_id)
        except HubError:
            return refs, graph  # 쓸 수 없으면 더 묻지 않는다
        if (out.get("counts") or {}).get("matched"):  # 그래프에 없는 이름(모름)은 카드가 아니다
            refs += [r for r in out.get("refs") or [] if isinstance(r, str)][:1]
            graph = graph or _graph_meta(out)
    return refs, graph


def graph_table(client: HubClient, run_id: str) -> tuple[list[str], dict | None]:
    """구성표: `sys.map`의 결과 항목 전부의 ref(구역과 서버·업무 시스템마다 한 장). 허브가 도구를 허용하지 않았거나 판을 쓸 수 없으면 건너뛴다.
    허브가 항목 상한(`[sg] max_items_per_run`)으로 잘랐으면(`counts.cut`) 서버가 빠진 표이므로 쓰지 않고 로그만 남긴다."""
    try:
        out = client.tool("sys.map", {}, run_id)
    except HubError:
        return [], None
    counts = out.get("counts") or {}
    refs = [r for r in out.get("refs") or [] if isinstance(r, str)]
    if counts.get("cut") or (isinstance(counts.get("matched"), int) and counts["matched"] > len(refs)):
        log.warning("구성표가 잘려 쓰지 않습니다(matched=%s, 받은 항목=%s)", counts.get("matched"), len(refs))
        return [], None
    return refs, _graph_meta(out)


def investigate(client: HubClient, run_id: str, findings: list[Finding], refs: list[str], left: Callable[[], float],
                cards: list[str] | None = None, graph: dict | None = None) -> Result:
    """`cards`: 첫 자료에 함께 넣는 시스템 그래프 카드의 ref(많아야 둘). `graph`: 그 카드를 낸 판."""
    res = Result(graph=graph)
    cards = (cards or [])[:MAX_CARDS]
    note, data_refs, calls_done = make_note(findings), [*refs[:MAX_REFS - len(cards)], *cards], 0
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
            res.steps.append(_run_tool(client, run_id, call, res))
    res.stopped = "조사 차례를 모두 썼습니다"
    return res

