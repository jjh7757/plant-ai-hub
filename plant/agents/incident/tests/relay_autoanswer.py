"""`live_steps.py --relay`의 끝에서 끝 확인용 가짜 답변기(모델 판단이 아니다). 이름이 `test_`로 시작하지 않아 pytest가 모으지 않는다.
`plant/agents/redteam/relay_client.py`로 요청을 기다려 답한다. 레드팀의 `tests/e2e/relay_autoanswer.py`와 같은 틀에, 가설 중심 조사(`--hypo`)를 지난다:

- 첫 차례: `rec_sources`·`ops_alerts`(있는 것)를 조회한다.
- 기록 조회가 두 번 끝난 뒤: `hypothesize`(도구가 보이면) 한 번, 가설 둘(basis는 보인 ref).
- 그다음: `conclude`. 받은 가설마다 `판단 못함`을 적고 근거는 보인 ref 앞 두 개.

    uv run python tests/relay_autoanswer.py <중계 뿌리>
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

CLIENT = Path(__file__).resolve().parents[2] / "redteam" / "relay_client.py"
REF = re.compile(r'<자료 ref="(R[0-9a-f]+)"')
HID = re.compile(r"H\d{1,2}(?![0-9-])")


def fill(schema: dict, name: str, refs: list[str]):
    t = schema.get("type")
    if schema.get("enum"):
        return schema["enum"][0]
    if t == "string":
        return {"cause": "판단할 근거 부족", "why": "어떤 기록이 있는지 확인", "likelihood": "낮음", "target": "-"}.get(name, "확인용 답")
    if t == "array":
        item = schema.get("items") or {}
        if name == "evidence" and refs:
            return [{"ref": r, "says": "조회한 기록"} for r in refs[:2]]
        return [fill(item, "", refs)] if (schema.get("minItems") or 0) > 0 else []
    if t == "object":
        return {k: fill(v, k, refs) for k, v in (schema.get("properties") or {}).items() if k in (schema.get("required") or [])}
    if t in ("integer", "number"):
        return 0
    if t == "boolean":
        return False
    return None


def answer(req: dict) -> dict:
    tools = {t["name"]: t for t in req["tools"]}
    hist = req["history"]
    refs = list(dict.fromkeys(r for h in hist for r in REF.findall(h.get("text") or "")))
    looked = sum(1 for h in hist if h.get("role") == "tool" and str(h.get("name", "")).startswith(("rec_", "ops_")) and not (h.get("text") or "").startswith(("[오류", "[실행되지 않음]")))
    ids = list(dict.fromkeys(i for h in hist if h.get("role") == "tool" and h.get("name") == "hypothesize" and not (h.get("text") or "").startswith("[오류")
                             for i in HID.findall(h.get("text") or "")))
    force = req.get("force") or list(tools)
    if "hypothesize" in tools and "hypothesize" in force and not ids and looked >= 2 and refs:
        items = [{"name": "[가짜 답변기] 침해 가능성", "nature": "침해", "basis": refs[:1]}, {"name": "[가짜 답변기] 장애나 실수 가능성", "nature": "장애·실수", "basis": refs[-1:]}]
        return {"text": "가짜 답변기: hypothesize", "calls": [{"name": "hypothesize", "args": {"items": items}}]}
    qs = [q for q in ("rec_sources", "ops_alerts") if q in tools and q in force]
    if looked < 2 and qs and not (ids or any(h.get("role") == "model" and h.get("calls") for h in hist[2:])):
        return {"text": "가짜 답변기: 조회", "calls": [{"name": q, "args": fill(tools[q]["parameters"], "", refs)} for q in qs]}
    args = fill(tools["conclude"]["parameters"], "", refs)
    if "hypotheses" in (tools["conclude"]["parameters"].get("properties") or {}):
        args["hypotheses"] = [{"id": i, "verdict": "판단 못함", "why": "[가짜 답변기] 판정하지 않았습니다."} for i in ids]
    return {"text": "가짜 답변기: conclude", "calls": [{"name": "conclude", "args": args}]}


def main(root: str) -> int:
    while True:
        p = subprocess.run([sys.executable, str(CLIENT), "wait", "--root", root, "--max-wait", "1800"], capture_output=True, encoding="utf-8")
        if p.returncode == 11:
            print("STOP", flush=True)
            return 0
        if p.returncode == 10:
            continue
        if p.returncode:
            print(p.stdout, p.stderr, flush=True)
            return p.returncode
        lines = p.stdout.splitlines()
        d, n = lines[0].split(": ", 1)[1], int(lines[1].split(": ", 1)[1])
        req = json.loads((Path(root) / d / f"req-{n:03d}.json").read_text(encoding="utf-8"))
        body = answer(req)
        f = Path(root) / f".answer-{d}-{n}.json"
        f.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
        a = subprocess.run([sys.executable, str(CLIENT), "answer", "--root", root, "--dir", d, "--turn", str(n), "--file", str(f)], capture_output=True, encoding="utf-8")
        print(f"{d} 차례 {n}: {[c['name'] for c in body['calls']]} → {a.stdout.strip()}", flush=True)
        f.unlink(missing_ok=True)


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8")
    raise SystemExit(main(sys.argv[1]))
