"""브리핑 조립(AI 02 3.3절): 숫자 표 + 규칙 문장 + [모델 의견] 구역.

구역 모양은 허브 `bf/services.py`가 읽는다: `{title, lines[], table?{columns[], rows[][]}}`. 첫 구역의 `title`은 메일 제목이 된다.
모델은 숫자를 만들지 않는다. 모델 구역은 상·중 항목의 근거 참조(`data_refs`)만 보고 "먼저 볼 것 세 가지"를 쓴다.
게이트웨이가 실패(`fallback`)하거나 거절하면 모델 구역 대신 "모델 의견을 생략했습니다(사유)"을 쓴다.

사람이 읽는 날짜·시각은 모두 **실제 날짜**로 쓴다(`clock.to_real`·`real_text`). 시연에서는 허브·자료가 날짜를 옮긴 시각(예: 2026-12-20)이라
판정(rules.py의 시간 비교)은 그 시각 그대로 하고, 글에 쓸 때만 옮긴 폭을 뺀다. 옮기지 않았으면 그대로다.
상시 시연 서버는 폭 0(`날@같은 날`)이고, 시드도 아침 점검을 폭 0으로 띄운다(`OPS_MORNING_DEMO_TODAY=2026-12-19@2026-12-19`).
그래서 시드가 만든 글도 시나리오 날짜(2026-12-19, 기간 12-18~12-19) 그대로이고, 재시드를 며칠 뒤에 돌려도 제목이 바뀌지 않는다.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from plant_common import clock

from .hubclient import HubClient, HubError
from .rules import HIGH, LOW, MID, SYSTEM_LABEL, Finding, parse_time, section_counts

WEEKDAY = "월화수목금토일"


def shown_time(v: Any) -> str:
    """자료의 시각(ISO 글) → 사람이 읽는 실제 시각 `YYYY-MM-DD HH:MM`. 없으면 `-`."""
    return clock.real_text(str(v or "-")[:16].replace("T", " "))


def header(now: datetime, since: datetime | None, counts: dict[str, int], model_line: str) -> dict:
    now, since = clock.to_real(now), clock.to_real(since)
    day = f"{now:%Y-%m-%d} ({WEEKDAY[now.weekday()]})"
    span = f"기간 {since:%m-%d %H:%M} ~ {now:%m-%d %H:%M}" if since else f"기준 {now:%m-%d %H:%M}"
    return {"title": f"[IT 운영 아침 점검] {day}",
            "lines": [f"{span}", f"상 {counts[HIGH]} · 중 {counts[MID]} · 하 {counts[LOW]}", model_line]}


def finding_lines(findings: list[Finding]) -> list[str]:
    return [f"{i}. [{f.area}] {f.text}" for i, f in enumerate(findings, start=1)]


def numbers_table(summary: dict | None, systems: list[str]) -> dict:
    cols = ["시스템", "연동 실패·보류", "작업 실패", "로그인 실패", "잠김", "거부", "메일 실패"]
    rows = []
    for s in systems:
        q = section_counts(summary, s, "if_queue").get("by_state") or {}
        acc, mail = section_counts(summary, s, "access"), section_counts(summary, s, "mail")
        lg = section_counts(summary, s, "logins")
        rows.append([SYSTEM_LABEL.get(s, s), (q.get("실패") or 0) + (q.get("보류") or 0),
                     section_counts(summary, s, "jobs").get("failed", 0), lg.get("failed_logins", 0), lg.get("locked_accounts", 0),
                     "-" if acc.get("not_recorded") else acc.get("denied", 0),
                     "-" if mail.get("not_recorded") else mail.get("failed", 0)])
    return {"title": "시스템별 현황", "lines": [], "table": {"columns": cols, "rows": rows}}


def hub_audit_line(hub: dict | None, rules: dict | None) -> str | None:
    """"허브 감사: 무결성 검사 통과(시각) · 앵커 수거 n개" 한 줄(02 7.2절). 통과여도 늘 보인다. 실패는 상 항목이 따로 있다."""
    items = (hub or {}).get("items") or []
    if not items or not rules:
        return None
    h, tx = items[0], rules["text"]
    v = h.get("last_verify")
    if not isinstance(v, dict) or not v.get("result"):
        verify = tx["hub_verify_none"]
    else:
        at = parse_time(v.get("at"))
        at_s = clock.to_real(at).strftime("%m-%d %H:%M") if at else clock.real_text(str(v.get("at") or "-"))
        verify = tx["hub_verify_ok" if v.get("result") in ("통과", "성공") else "hub_verify_bad"].format(at=at_s, result=v.get("result"))
    n = h.get("anchor_collected_count")
    if not isinstance(n, int):
        n = h.get("anchor_collected_upto") or 0  # 개수 칸이 없는 허브: 순번(1부터)을 개수로 본다
    return tx["hub_audit"].format(verify=verify, n=n)


SUMMARY_SOURCES = ("서버점검", "메일중계", "방화벽", "메일보안", "VPN")  # 수집기가 매일 보내는 숫자 요약


def server_backup_section(backups: dict | None, alerts: dict | None, hub: dict | None = None, rules: dict | None = None) -> dict:
    lines: list[str] = []
    rows: list[list[Any]] = []
    # 로그 백업이 30분마다 쌓이므로 줄마다 싣지 않고 (대상, 종류)별로 마지막 한 줄 + 기간 횟수·실패 수만 싣는다.
    # 실패·경고 자체는 judge_backups가 항목(상·중)으로 따로 낸다.
    last: dict[tuple, dict] = {}
    stat: dict[tuple, list[int]] = {}
    for r in (backups or {}).get("items") or []:
        if r.get("kind") == "복구시험":
            continue
        key = (r.get("target"), r.get("kind"))
        if key not in last or str(r.get("ended_at") or "") >= str(last[key].get("ended_at") or ""):
            last[key] = r
        st = stat.setdefault(key, [0, 0])
        st[0] += 1
        st[1] += 1 if r.get("result") == "실패" else 0
    count_tx = ((rules or {}).get("text") or {}).get("backup_count", "{n}회, 실패 {failed}")
    for key, r in sorted(last.items(), key=lambda kv: (str(kv[0][0]), str(kv[0][1]))):
        n, failed = stat[key]
        rows.append([r.get("target"), r.get("kind"), r.get("result"), shown_time(r.get("ended_at")),
                     r.get("location") or "-", count_tx.format(n=n, failed=failed)])
    tests = sorted([r for r in (backups or {}).get("items") or [] if r.get("kind") == "복구시험"], key=lambda r: str(r.get("ended_at")))
    if tests:
        t = tests[-1]
        rto = f", 걸린 시간 {t['rto_sec']}초" if t.get("rto_sec") is not None else ""
        lines.append(f"마지막 복구 시험: {shown_time(t.get('ended_at'))} {t.get('target')} {t.get('result')}{rto}")
    elif backups is not None:
        lines.append("마지막 복구 시험: 이력이 없습니다.")
    else:
        lines.append("백업 자료를 받지 못했습니다.")
    for r in (alerts or {}).get("items") or []:
        if r.get("severity") == "정보" and r.get("category") == "요약" and r.get("source") in SUMMARY_SOURCES:
            lines.append(clock.real_text(f"[{r['source']}] {r.get('detail') or r.get('title')}"))  # 수집기 요약의 "…T00:00 이후"
    audit = hub_audit_line(hub, rules)
    if audit:
        lines.append(audit)
    sec: dict[str, Any] = {"title": "서버·백업", "lines": lines}
    if rows:
        sec["table"] = {"columns": ["대상", "종류", "결과", "끝난 시각", "위치", "기간 횟수"], "rows": rows}
    return sec


def model_section(client: HubClient | None, findings: list[Finding], run_id: str, max_findings: int) -> tuple[dict, str | None, bool, list[str]]:
    """(구역, model_note, 모델 사용 여부, 근거 참조 ID). 상·중 항목의 참조 ID로만 모델을 부른다."""
    top = [f for f in findings if f.severity in (HIGH, MID)]
    refs = list(dict.fromkeys(r for f in top for r in f.refs))[: max(1, max_findings)]
    if client is None:
        return _no_model("모델 호출을 하지 않는 실행"), None, False, refs
    if not refs:
        return _no_model("상·중 항목 0건"), None, False, refs
    try:
        out = client.converse({"purpose": "briefing.compose", "template_id": "ops.morning", "data_refs": refs}, run_id)
    except HubError as e:
        why = {"llm_disabled": "모델 사용 중지", "quota_exceeded": "한도 소진",
               "llm_unavailable": "모델 공급자 장애", "leak_suspect": "허브의 유출 검사에서 차단",
               "scope_local_only": "사내 모델 사용 불가"}.get(e.code, f"{e.status or '연결 실패'} {e.code}")
        return _no_model(why), None, False, refs
    text = str(out.get("text") or "").strip()
    if not text:
        return _no_model("빈 응답"), None, False, refs
    route = out.get("route") or {}
    note = (f"{out.get('provider')}/{out.get('model')} · 전송 {route.get('sent', 0)} · 메타데이터만 {route.get('meta_only', 0)}"
            f" · 제외 {route.get('excluded', 0)}")
    # 허브가 사내 모델로 보냈으면(AI 04 3.3절, 대외비 본문이 섞일 수 있다) 머리줄에 표시한다. 이 브리핑은 원래 IT-OPS에게만 간다
    title = "[모델 의견] 먼저 볼 것" + (" (사내 모델)" if out.get("tier") == "사내" else "")
    return ({"title": title, "lines": text.splitlines() + ["(모델이 작성한 의견입니다. 수치는 위 표를 따릅니다.)"],
             "model": True}, note, True, refs)


def _no_model(why: str) -> dict:
    return {"title": "[모델 의견]", "lines": [f"모델 의견을 생략했습니다({why})."]}


def build(now: datetime, since: datetime | None, findings: list[Finding], data: dict[str, dict | None], errors: list[str],
          model: tuple[dict, str | None, bool, list[str]], rules: dict | None = None) -> tuple[list[dict], str | None, list[str]]:
    sec_model, note, used, refs = model
    counts = {s: sum(1 for f in findings if f.severity == s) for s in (HIGH, MID, LOW)}
    summary = data.get("summary")
    systems = list(((summary or {}).get("counts") or {}).get("systems") or {})
    if note:
        mline = f"모델: {note}"
    else:
        mline = "모델: 미사용"
    sections = [header(now, since, counts, mline)]
    if errors:
        sections.append({"title": "조회 오류", "lines": errors})
    for sev, label in ((HIGH, "상"), (MID, "중"), (LOW, "하")):
        sel = [f for f in findings if f.severity == sev]
        sections.append({"title": label, "lines": finding_lines(sel) or ["해당 항목이 없습니다."]})
    if systems:
        sections.append(numbers_table(summary, systems))
    sections.append(server_backup_section(data.get("backups"), data.get("alerts"), data.get("hub"), rules))
    sections.append(sec_model)
    sections.append({"title": "근거", "lines": ["허브의 아침 점검 화면에서 24시간 동안 원본 자료를 볼 수 있습니다."]})
    return sections, note, refs
