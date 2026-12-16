"""실습망에서 벌인 사고의 원본 기록을 조사 체험 자료(`plant/hub/demo/drills/{이름}.json`)로 뽑는다(AI 02 9.9절).

    python make_drill.py 이름 운영|보안 허브DB(SQLite) 제목 "무슨 일이 있었는지" --run run_id [--from HH:MM:SS]
    python make_drill.py 이름 운영|보안 화면자료.json 제목 "무슨 일이 있었는지"

- 허브 DB는 `live_steps.py` 등이 남긴 것이고 **읽기만** 한다. 그 조사 건의 경보, 조사를 연 때까지의 수집 기록(IF-AI-25 모양 그대로)과 점검 이력을 담는다.
- DB가 남아 있지 않으면 `capture_view.py`가 뽑은 화면 자료에서, 조사가 실제로 읽은 기록·경보·점검 이력만 되살린다(읽지 않은 기록은 없다).
- 조사 결과와 모델의 답은 담지 않는다(체험은 다시 조사하는 것이다). `--from`은 앞서 벌인 다른 사고의 기록을 빼는 때다(프로세스 목록은 남긴다).
- 이 PC의 경로나 열쇠로 보이는 글이 있으면 멈춘다. 시각은 그대로 적고, 옮기는 일은 허브가 시작할 때 한다(`hub/modules/op/drill.py`).
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "hub" / "demo" / "drills"
RECORD = {"source_id": "source_id", "kind": "kind", "at": "at", "host": "host", "src": "src", "src_name": "src_name", "dst": "dst", "dst_name": "dst_name",
          "port": "port", "action": "action", "user": "user_ref", "service": "service", "level": "level", "text": "body", "values": "vals"}
KIND = {"rec.flows": "통신", "rec.logins": "로그인", "rec.logs": "로그", "rec.changes": "변경", "rec.processes": "프로세스", "rec.transfers": "반출", "rec.space": "용량"}
ALERT = ("source", "severity", "category", "title", "detail", "asset", "user", "occurred_at", "metrics", "grade")
DEV_NOISE = re.compile(r"^warning: `VIRTUAL_ENV=")  # 개발 PC에서 ERP를 띄운 도구(uv)의 경고. 회사 서버의 기록이 아니다
PRIVATE = re.compile(r"\b[A-Za-z]:[\\/]|/Users/|/home/(?!guacamole|extworker)|sk-ant|AIza|BEGIN [A-Z ]*PRIVATE", re.I)


def iso(v: str) -> str:
    return str(v)[:19].replace(" ", "T")


def from_db(path: str, run_id: str, start: str | None) -> tuple[str, list, list, list]:
    c = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    v = c.execute("select inv_seq, opened_at from op_investigation where run_id = ?", (run_id,)).fetchone()
    opened = v["opened_at"]
    floor = f"{opened[:10]} {start}" if start else ""
    name = dict(c.execute("select minor_cd, minor_name from sy_minor_code").fetchall())  # 코드 → 이름(경보 출처, 심각도)
    alerts = [{"source": name[r["source"]], "check": r["source_event_id"].rsplit("|", 1)[0], "severity": name[r["severity"]],
               "category": r["category"], "title": r["title"], "detail": r["detail"], "asset": r["asset"], "user": r["user_ref"], "occurred_at": iso(r["occurred_at"]),
               "metrics": json.loads(r["metrics"]) if r["metrics"] else None, "grade": r["grade"]}
              for r in c.execute("select a.* from op_alert a join op_investigation_alert i on i.alert_seq = a.alert_seq where i.inv_seq = ? order by a.alert_seq", (v["inv_seq"],))]
    records = []
    for r in c.execute("select * from op_record where at <= ? and (at >= ? or kind = '프로세스') order by at, record_seq", (opened, floor)):
        x = {k: r[col] for k, col in RECORD.items() if r[col] not in (None, "")}
        if DEV_NOISE.match(x.get("text", "")):
            continue
        x["at"] = iso(r["at"])
        if "values" in x:
            x["values"] = json.loads(x["values"])
        records.append(x)
    if start:  # 도구는 서버마다 마지막에 본 목록만 준다. 앞선 사고 때의 목록은 뺀다
        last = {r["host"]: r["at"] for r in records if r["kind"] == "프로세스"}
        records = [r for r in records if r["kind"] != "프로세스" or r["at"] == last[r["host"]]]
    checks = [{"at": iso(r["at"]), "check_id": r["check_id"], "asset": r["asset"], "level": r["level"], "every_sec": r["every_sec"],
               "values": json.loads(r["vals"]) if r["vals"] else None}
              for r in c.execute("select * from op_check_log where at <= ? and at >= ? order by at, log_seq", (opened, floor))]
    return iso(opened), alerts, records, checks


def from_view(path: str) -> tuple[str, list, list, list]:
    v = json.loads(Path(path).read_text(encoding="utf-8"))["view"]
    items = {json.dumps([e["tool_cd"], e["value"]], ensure_ascii=False, sort_keys=True): (e["tool_cd"], e["value"]) for e in v["turn_items"]}.values()
    records = []
    for tool, x in items:
        if tool in KIND:
            r = {k: x[k] for k in RECORD if x.get(k) not in (None, "")} | {"kind": KIND[tool]}
            if isinstance(r.get("values"), str):
                r["values"] = json.loads(r["values"])
            records.append({"source_id": f"view-{len(records) + 1}", **r})
    records.sort(key=lambda r: r["at"])
    seen, alerts = set(), []
    for x in [*v["alerts"], *(x for tool, x in items if tool == "ops.alerts")]:
        if x["source_event_id"] not in seen and x["category"] != "요약":
            seen.add(x["source_event_id"])
            alerts.append({"check": x["source_event_id"].rsplit("|", 1)[0], **{k: x.get(k) for k in ALERT}})
    checks = []
    for tool, x in items:
        if tool == "ops.history":  # 점검이 두 번 돈 이력만 되살린다(처음과 마지막 값)
            if x["samples"] != 2:
                raise SystemExit(f"{x['check_id']}: 점검 {x['samples']}번은 되살릴 수 없습니다.")
            for at, end in ((records[0]["at"], "first"), (x["last_at"], "last")):
                checks.append({"at": at, "check_id": x["check_id"], "asset": x["asset"], "level": x[f"level_{end}"], "every_sec": x["every_sec"],
                               "values": {k: n[end] for k, n in x["values"].items()} or None})
    return v["opened_at"], alerts, records, sorted(checks, key=lambda c: c["at"])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("name")
    ap.add_argument("group", choices=("운영", "보안"))
    for k in ("source", "title", "story"):
        ap.add_argument(k)
    ap.add_argument("--run")
    ap.add_argument("--from", dest="start")
    a = ap.parse_args()
    opened, alerts, records, checks = from_view(a.source) if a.source.endswith(".json") else from_db(a.source, a.run, a.start)
    for x in alerts + records + checks:
        if m := PRIVATE.search(json.dumps(x, ensure_ascii=False)):
            raise SystemExit(f"밖에 내보내면 안 되는 글로 보입니다: {m.group(0)!r} in {json.dumps(x, ensure_ascii=False)[:200]}")
    OUT.mkdir(parents=True, exist_ok=True)
    head = {"case": a.name, "group": a.group, "title": a.title, "story": a.story, "opened_at": opened}
    lists = ",\n".join(f'"{k}": [\n' + ",\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n]"
                       for k, rows in (("alerts", alerts), ("records", records), ("checks", checks)))
    path = OUT / f"{a.name}.json"
    path.write_text(json.dumps(head, ensure_ascii=False, indent=0)[:-2] + ",\n" + lists + "\n}\n", encoding="utf-8", newline="\n")
    print(f"{path.name}: 경보 {len(alerts)} · 기록 {len(records)} · 점검 {len(checks)} · {path.stat().st_size // 1024}KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
