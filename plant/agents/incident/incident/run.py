"""조사 한 번(AI 02 9.1절): ① 도구 ② 규칙 판정 ③ (필요하면 단계별 조사, AI 06) ③ 모델 요약 ④ 허브에 올리기.

어느 경보를 볼지는 허브가 `/run`으로 정해 준다. 도구가 하나 실패해도 나머지로 기록을 만들고, 실패는 "추가 확인 필요"에 적는다.
경보 원문조차 읽지 못하면 예외를 낸다(허브가 기한이 지난 조사 건을 실패로 닫는다).
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from . import compose, investigate
from .hubclient import HubClient, HubError
from .judge import LOW, Case, Finding, evaluate, find_playbook

log = logging.getLogger(__name__)
SHADOW_ENV = "INCIDENT_SHADOW"  # 측정 전용(AI 27): 폴더를 주면 사고마다 규칙만 쓴 기록을 거기에 남긴다. 비어 있으면 아무것도 하지 않는다
NO_CAUSE = "판단할 근거 부족"

MAX_HISTORY = timedelta(hours=47)  # ops.history·ops.summary는 48시간까지
SPACE_BOOKS = ("dblog", "disk")  # 용량 부족을 보는 지침(`playbooks.toml`의 key)

MAX_LOG_REFS = 5  # 오류 로그 근거는 서버마다 이만큼만 붙인다
CONF_DID = ("추가", "삭제", "수정")  # 설정 파일의 줄이 바뀐 기록(시작·중지는 뺀다)


@dataclass
class Outcome:
    inv_seq: int | None
    findings: list[Finding]
    sections: list[dict]
    model_used: bool
    send_result: str | None
    inv: investigate.Result | None = None  # 단계별 조사를 했으면 그 과정(차례 수·조회·멈춘 까닭)


def _needs_logins(triggers: list[dict], books: list[dict]) -> bool:
    used = [pb for a in triggers if (pb := find_playbook(a, books)[1])]
    return any(sig["test"] == "login" for pb in used for x in pb.get("cause") or [] for sig in [*(x.get("for") or []), *(x.get("against") or [])])


def collect(client: HubClient, rules: dict, job: dict) -> tuple[Case, list[str]]:
    run_id, now = job["run_id"], datetime.fromisoformat(job["requested_at"])
    start = datetime.fromisoformat(job["first_at"]) - timedelta(hours=rules["window"]["before_hours"])
    errors: list[str] = []
    items = client.tool("ops.alerts", {"since": start.isoformat(), "min_severity": "정보"}, run_id).get("items") or []
    wanted = set(job["alert_seqs"])
    triggers = [a for a in items if a.get("alert_seq") in wanted]
    if not triggers:
        raise HubError(None, "alert_missing", "조사할 경보를 읽지 못했습니다.")
    if len(triggers) < len(wanted):
        errors.append(f"경보 {len(wanted) - len(triggers)}건의 원문")
    # 견본은 시연 자료이고 하루 요약은 사건이 아니다. 실제 일의 근거로 쓰지 않는다
    alerts = [a for a in items if a.get("alert_seq") in wanted or (not a.get("sample") and a.get("category") != "요약")]

    since = max(start, now - MAX_HISTORY).isoformat()
    checks, history_ok = {}, True
    try:
        checks = {x["check_id"]: x for x in client.tool("ops.history", {"since": since}, run_id).get("items") or []}
    except HubError as e:
        history_ok = False
        errors.append(f"점검 이력({e.code})")

    logins: list[dict] = []
    if _needs_logins(triggers, rules["playbook"]):  # 필요한 조사에서만 업무 시스템을 본다
        try:
            out = client.tool("ops.summary", {"since": since, "until": now.isoformat()}, run_id)
            logins = [x for x in out.get("items") or [] if x.get("section") == "logins"]
            if bad := sorted((out.get("counts") or {}).get("errors") or {}):
                errors.append(f"업무 시스템 로그인 기록({', '.join(bad)})")
        except HubError as e:
            errors.append(f"업무 시스템 로그인 기록({e.code})")
    return Case(triggers=triggers, alerts=alerts, checks=checks, logins=logins, start=start, now=now,
                lag=timedelta(minutes=rules["window"]["lag_min"]), history_ok=history_ok), errors


def space_refs(client: HubClient, case: Case, findings: list[Finding], run_id: str) -> list[str]:
    """용량 부족(`SPACE_BOOKS`)이면 그 DB나 디스크의 용량 기록. 단계별 조사가 없어도 화면이 조치할 대상(로그 백업할 DB, 정리할 폴더)을 안다."""
    out: list[str] = []
    for host in dict.fromkeys(f.trigger.get("asset") for f in findings if (f.playbook or {}).get("key") in SPACE_BOOKS and f.trigger.get("asset")):
        try:
            items = client.tool("rec.space", {"host": host, "since": max(case.start, case.now - MAX_HISTORY).isoformat()}, run_id).get("items") or []
        except HubError:  # 없어도 기록은 올린다. 화면에는 사람이 할 일로 나온다
            continue
        out += [x["ref"] for x in items if x.get("ref")]
    return out


def change_refs(client: HubClient, case: Case, findings: list[Finding], run_id: str) -> list[str]:
    """응답이 멈춘 서비스와, 보내는 메일의 인증이 깨졌을 때의 DNS에서 바뀐 설정 기록. AI가 찾아보지 않았어도 화면이 되돌릴 설정을 안다.
    원인이라고 적지는 않는다. 근거 자료로만 붙인다."""
    hosts = []
    for f in findings:
        source, asset = f.trigger.get("source"), str(f.trigger.get("asset") or "").split("(")[0].strip()
        if source == "서버점검" and asset and (f.playbook or {}).get("key") not in SPACE_BOOKS:
            hosts.append(asset)
        elif source == "메일보안":
            hosts.append("dns")
    out: list[str] = []
    for host in dict.fromkeys(hosts):
        try:
            items = client.tool("rec.changes", {"host": host, "since": max(case.start, case.now - MAX_HISTORY).isoformat()}, run_id).get("items") or []
        except HubError:  # 없어도 기록은 올린다
            continue
        out += [x["ref"] for x in items if x.get("ref") and x.get("action") in CONF_DID]
    return out


def log_refs(client: HubClient, case: Case, findings: list[Finding], run_id: str) -> list[str]:
    """응답이 멈춘 서비스의 서버에 남은 오류 로그(종료 코드 같은 글). 단계별 조사가 없어도 화면이 마지막 오류를 보여 준다. 원인이라고 적지는 않는다."""
    hosts = [str(f.trigger.get("asset") or "").split("(")[0].strip() for f in findings
             if f.trigger.get("source") == "서버점검" and (f.playbook or {}).get("key") not in SPACE_BOOKS]
    out: list[str] = []
    for host in dict.fromkeys(h for h in hosts if h):
        try:
            items = client.tool("rec.logs", {"host": host, "level": "오류", "since": max(case.start, case.now - MAX_HISTORY).isoformat()}, run_id).get("items") or []
        except HubError:  # 없어도 기록은 올린다
            continue
        out += [x["ref"] for x in items[:MAX_LOG_REFS] if x.get("ref")]
    return out


def rule_top(findings: list[Finding]) -> dict:
    """`compose.header`가 담당자에게 보이는 첫 원인과 같은 값. 보일 원인이 없으면 `판단할 근거 부족`."""
    best = findings[0].causes[0] if findings[0].causes and findings[0].causes[0].likelihood != LOW else None
    return {"name": best.name, "likelihood": best.likelihood} if best else {"name": NO_CAUSE, "likelihood": None}


def shadow(folder: str, client: HubClient, rules: dict, case: Case, findings: list[Finding], errors: list[str], refs: list[str], run_id: str,
           inv: investigate.Result | None, space: list[str] | None, changes: list[str], logs: list[str]) -> None:
    """측정 전용 그림자 기록(AI 27 3절): 같은 자료로 모델 없이 조립한 기록(R)을 `<folder>/<run_id>.json`에 쓴다. 허브에 올리지 않는다.
    `space`는 본 흐름이 이미 조회했으면 그 값(`None`이면 지금 조회한다: 모델 조사 **뒤**여야 모델이 보지 않은 기록이 조회한 것으로 잡히지 않는다).
    실패해도 본 조사와 업로드는 계속한다."""
    try:
        if space is None:
            space = space_refs(client, case, findings, run_id)
        unknowns = compose.unknown_section(case, findings, errors, None)
        model, _ = compose.model_section(client, run_id, findings, unknowns, refs[: rules["limits"]["model_refs"]], "측정: 규칙만")  # 요약은 부르지 않는다
        sections = [compose.header(case, findings), *[compose.cause_section(f, len(findings) > 1, "원인 후보") for f in findings[:5]],
                    compose.timeline(case, rules["limits"]["timeline"]), compose.step_section(findings, None), unknowns, model]
        evidence = list(dict.fromkeys(space + changes + logs + refs))[:200]
        out = {"run_id": run_id, "needed": investigate.needed(findings), "model_ran": inv is not None, "sections": sections, "evidence": evidence,
               "causes": compose.merge_causes(findings, None), "top": rule_top(findings)}
        path = Path(folder) / (re.sub(r"[^\w.-]", "_", run_id) + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001 — 측정용 쓰기가 본 조사를 막지 않는다
        log.warning("그림자 기록을 쓰지 못했습니다", exc_info=True)


def run(client: HubClient, rules: dict, job: dict, left: Callable[[], float] | None = None, card: bool = False,
        table: bool = False, prior: bool = False) -> Outcome:
    """`left`는 조사 건 마감까지 남은 초(시험에서 바꿀 수 있다). 없으면 `/run`의 `expires_at`으로 잰다."""
    started = time.monotonic()
    case, errors = collect(client, rules, job)
    findings = evaluate(case, rules)
    run_id = job["run_id"]
    refs = [r for a in case.triggers if (r := a.get("ref"))] + [r for f in findings for x in f.causes for r in x.refs]
    refs = list(dict.fromkeys(refs))
    inv = None
    if investigate.needed(findings):
        cards, graph = investigate.graph_cards(client, run_id, case.triggers) if card else ([], None)  # 기본은 끔(도구만, AI 10 6.4절)
        if table and not cards:  # 구성표 조건: 서버·업무 시스템 목록 전부를 첫 자료로(AI 10 8.1절). 카드와 함께 쓰지 않는다
            cards, graph = investigate.graph_table(client, run_id)
        before = investigate.prior_refs(case.alerts, case.now) if prior else []  # 앞서 끝난 다른 조사의 경보(허브 `prior_cases`가 켜져 있을 때만 칸이 온다)
        inv = investigate.investigate(client, run_id, findings, [*refs, *before], left or investigate.time_left(job, started), cards, graph)
    done = inv.conclusion if inv else None

    unknowns = compose.unknown_section(case, findings, errors, done["unknowns"] if done else None)
    steps = compose.step_section(findings, done["steps"] if done else None)
    rule_head = "규칙 판정" if done else "원인 후보"
    rule = [compose.cause_section(f, len(findings) > 1, rule_head) for f in findings[:5]]
    timeline = compose.timeline(case, rules["limits"]["timeline"])
    if done:
        note = f"{inv.provider}/{inv.model} 단계별 조사 {inv.turns}차례"
        usable = done if done["evidence"] else None  # 근거가 없는 결론은 머리·원인 순서에 쓰지 않는다
        refs_sec = compose.references_section(done)
        rel_sec = compose.relations_section(done)
        sections = [compose.header(case, findings, usable, done), compose.model_cause_section(done), *filter(None, [refs_sec]), compose.process_section(inv),
                    *filter(None, [compose.rejected_section(done), rel_sec]), *rule[: 5 - bool(refs_sec) - bool(rel_sec)], timeline, steps, unknowns]  # 허브 본문 상한 12구역을 넘지 않게(참고한 자료·앞 경보와의 관계 구역만큼 규칙 판정을 줄인다)
        evidence = [e["ref"] for e in done["evidence"]]
    else:
        # 단계별 조사를 못 했거나 하지 않았다: 지금까지의 방식(규칙 판정 + 요약 한 번). 허브 오류·마감 임박이면 요약도 부르지 않는다
        skip = inv.stopped if inv and inv.skip_summary else None
        model, note = compose.model_section(client, run_id, findings, unknowns, refs[: rules["limits"]["model_refs"]], skip)
        if inv:
            model["lines"].append(f"단계별 조사는 끝내지 못했습니다({inv.stopped}). 규칙 판정 결과입니다.")
        partial = [compose.process_section(inv, True)] if inv and inv.steps else []  # 멈추기 전까지 한 조회는 남긴다
        sections = [compose.header(case, findings), *partial, *rule, timeline, steps, unknowns, model]
        space = space_refs(client, case, findings, run_id)
        evidence = list(space)
    changes, logs = change_refs(client, case, findings, run_id), log_refs(client, case, findings, run_id)
    evidence += changes
    evidence += logs
    causes = compose.merge_causes(findings, done)
    if folder := os.environ.get(SHADOW_ENV):  # 측정 전용(AI 27 3절): 모델 조사 뒤, 업로드 앞에서 "규칙만 쓴 기록"을 파일로 남긴다
        shadow(folder, client, rules, case, findings, errors, refs, run_id, inv, space if not done else None, changes, logs)
    res = client.investigation(run_id, sections, causes, list(dict.fromkeys(evidence + refs))[:200], note)
    return Outcome(res.get("inv_seq"), findings, sections, note is not None, res.get("send_result"), inv)
