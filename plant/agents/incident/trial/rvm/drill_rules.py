"""저장된 체험 기록(`plant/hub/demo/drills/*.json`)에 규칙 판정만 돌려 `investigate.needed`와 R의 첫 판정을 낸다(AI 27 9절 0단계의 대용).
시연 장비(`plant/showcase/gear`)를 로컬에 띄우지 못할 때 `dblog`·`disklog`처럼 실습망에 재현기가 없는 사고를 이것으로 본다. 모델도 허브도 부르지 않는다.

    cd plant/agents/incident; uv run python trial/rvm/drill_rules.py [이름 …]

**저장된 기록 기준이다**: 체험 때 허브가 모아 둔 경보(`alerts`)·점검 이력(`checks`)으로 `incident.judge.evaluate`를 돌린 값이다. 점검 이력은 허브 `ops.history`와 같은 모양으로(점검마다 첫·마지막·최악
단계, 바뀐 때, 값의 첫·최소·최대·마지막) 다시 묶었다. 업무 시스템 로그인 기록은 저장되어 있지 않아 비워 둔다(로그인 신호를 보는 규칙은 그 만큼 약하게 나온다).
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
INCIDENT = HERE.parents[1]
sys.path.insert(0, str(INCIDENT))
DRILLS = HERE.parents[3] / "hub" / "demo" / "drills"

from incident import investigate  # noqa: E402
from incident.config import load_rules  # noqa: E402
from incident.judge import Case, evaluate  # noqa: E402
from incident.compose import header  # noqa: E402

RANK = {"정상": 0, "정보": 0, "하": 1, "중": 2, "상": 3}


def history(rows: list[dict]) -> dict[str, dict]:
    by: dict[str, list[dict]] = {}
    for r in sorted(rows, key=lambda r: r["at"]):
        by.setdefault(r["check_id"], []).append(r)
    out = {}
    for cid, rs in by.items():
        series: dict[str, list] = {}
        for r in rs:
            for k, v in (r.get("values") or {}).items():
                series.setdefault(k, []).append(v)
        out[cid] = {"check_id": cid, "asset": rs[-1].get("asset"), "level_first": rs[0]["level"], "level_last": rs[-1]["level"], "worst": max((r["level"] for r in rs), key=lambda x: RANK.get(x, 0)),
                    "changes": [{"at": b["at"], "from": a["level"], "to": b["level"]} for a, b in zip(rs, rs[1:]) if a["level"] != b["level"]], "last_at": rs[-1]["at"],
                    "every_sec": rs[-1].get("every_sec"), "samples": len(rs), "stale": False,
                    "values": {k: {"first": v[0], "min": min(v), "max": max(v), "last": v[-1]} for k, v in series.items() if all(isinstance(x, (int, float)) for x in v)}}
    return out


def case_of(d: dict, rules: dict) -> Case:
    alerts = []
    for i, a in enumerate(d["alerts"], start=1):
        cid, _, level = a["check"].partition("|")
        t = datetime.fromisoformat(a["occurred_at"])
        alerts.append({"alert_seq": i, "source": a["source"], "source_event_id": f"{cid}|{level or a['severity']}|{int(t.timestamp())}", "severity": a["severity"], "category": a.get("category"),
                       "title": a.get("title"), "detail": a.get("detail"), "asset": a.get("asset"), "user": a.get("user"), "occurred_at": a["occurred_at"], "metrics": a.get("metrics") or {},
                       "sample": False, "ref": f"RA{i}"})
    now = datetime.fromisoformat(d["opened_at"])
    first = min(datetime.fromisoformat(a["occurred_at"]) for a in alerts)
    return Case(triggers=alerts, alerts=alerts, checks=history(d["checks"]), logins=[], start=first - timedelta(hours=rules["window"]["before_hours"]), now=now,
                lag=timedelta(minutes=rules["window"]["lag_min"]), history_ok=True)


def main(argv: list[str]) -> int:
    rules = load_rules()
    names = argv or sorted(p.stem for p in DRILLS.glob("*.json"))
    sys.stdout.reconfigure(encoding="utf-8")
    print("저장된 기록 기준(체험 때의 경보·점검 이력에 규칙 판정만 돌림)")
    for n in names:
        d = json.loads((DRILLS / f"{n}.json").read_text(encoding="utf-8"))
        c = case_of(d, rules)
        fs = evaluate(c, rules)
        top = fs[0].causes[0] if fs[0].causes else None
        shown = header(c, fs)["lines"][1]
        print(f"{n}\tneeded={investigate.needed(fs)}\t첫 원인={top.name + ' (' + top.likelihood + ', dig=' + str(top.dig) + ')' if top else '없음'}\t머리 구역: {shown}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
