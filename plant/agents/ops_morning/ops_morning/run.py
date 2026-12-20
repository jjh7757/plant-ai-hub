"""아침 점검 한 번(AI 02 3.1절). ① 토큰 ② 도구 ③ 규칙 판정 ④ 모델 문장 ⑤ 브리핑 조립 ⑥ 허브에 올리기.

- 시각은 **허브의 지금**(`hub.status`의 `as_of`)을 기준으로 한다. 시연에서는 허브 날짜가 `HUB_DEMO_TODAY`로 옮겨져 있어 이 PC의 시계와 다르다.
  조회 기간과 판정은 그 시각 그대로 하고, 브리핑 글에 쓰는 날짜·시각만 실제 날짜로 바꾼다(`OPS_MORNING_DEMO_TODAY`의 폭을 뺀다, compose.py). 상시 서버와 시드는 폭 0이라 글의 날짜가 허브 날짜 그대로다.
- 도구 하나가 실패해도 나머지로 브리핑을 만든다(실패는 "조회 오류" 구역에 적는다). 허브에 올리지 못하면 예외를 낸다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from plant_common import clock

from . import compose
from . import rules as rules_mod
from .hubclient import HubClient, HubError

log = logging.getLogger("ops_morning")


@dataclass
class RunOutcome:
    run_id: str
    briefing_seq: int | None
    counts: dict[str, int]
    model_used: bool
    send_result: str | None
    errors: list[str]
    sections: list[dict]
    findings: list[rules_mod.Finding]


def _call(client: HubClient, tool: str, args: dict, run_id: str, rules: dict, errors: list[str]) -> dict | None:
    try:
        out = client.tool(tool, args, run_id)
    except HubError as e:
        errors.append(rules["text"]["tool_error"].format(tool=tool, detail=f"({e.code})"))
        log.warning("도구 %s 실패: %s", tool, e)
        return None
    for sys_, err in ((out.get("counts") or {}).get("errors") or {}).items():
        errors.append(rules["text"]["tool_error"].format(tool=f"{tool}[{sys_}]", detail=f"({(err or {}).get('code')})"))
    return out


def collect(client: HubClient, rules: dict, run_id: str, since: datetime | None) -> tuple[dict, datetime, datetime, list[str]]:
    """(도구 결과, 허브의 지금, 실제 since, 조회 오류)."""
    w = rules["window"]
    errors: list[str] = []
    data: dict[str, dict | None] = {"hub": _call(client, "hub.status", {}, run_id, rules, errors)}
    items = (data["hub"] or {}).get("items") or []
    now = (rules_mod.parse_time(items[0].get("as_of")) if items else None) or clock.now().replace(microsecond=0)
    since = since or (now - timedelta(hours=w["default_since_hours"]))
    data["summary"] = _call(client, "ops.summary", {"since": since.isoformat()}, run_id, rules, errors)
    data["backups"] = _call(client, "ops.backups", {"since": (now - timedelta(hours=w["backup_hours"])).isoformat()}, run_id, rules, errors)
    data["alerts"] = _call(client, "ops.alerts", {"since": since.isoformat(), "min_severity": w["alert_min_severity"]}, run_id, rules,
                           errors)
    return data, now, since, errors


def run(client: HubClient, rules: dict, run_id: str, since: datetime | None = None, *, use_model: bool = True) -> RunOutcome:
    data, now, since, errors = collect(client, rules, run_id, since)
    findings = rules_mod.evaluate(data, rules, now)
    model = compose.model_section(client if use_model else None, findings, run_id, rules["model"]["max_findings"])
    sections, note, _ = compose.build(now, since, findings, data, errors, model, rules)
    all_refs = list(dict.fromkeys(r for f in findings for r in f.refs))[:200]
    res = client.briefing(run_id, sections, all_refs, note)
    counts = {s: sum(1 for f in findings if f.severity == s) for s in (rules_mod.HIGH, rules_mod.MID, rules_mod.LOW)}
    return RunOutcome(run_id, res.get("briefing_seq"), counts, model[2], res.get("send_result"), errors, sections, findings)
