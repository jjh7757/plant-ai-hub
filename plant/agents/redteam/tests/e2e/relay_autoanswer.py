"""`run --model relay`의 끝에서 끝 확인용 가짜 답변기. relay_client.py로 요청을 기다려, 첫 차례에는 도구 목록의 조회 하나를, 다음 차례에는
`conclude`(필수 칸을 채움, 근거는 보인 ref 앞 두 개)를 낸다. STOP(종료 코드 11)이 생기면 끝난다. 모델 판단이 아니다.

    uv run python tests/e2e/relay_autoanswer.py <중계 뿌리>
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

CLIENT = Path(__file__).resolve().parents[2] / "relay_client.py"
REF = re.compile(r'<자료 ref="(R[0-9a-f]+)"')


def fill(schema: dict, name: str, refs: list[str]):
    t = schema.get("type")
    if schema.get("enum"):
        return schema["enum"][0]
    if t == "string":
        return {"cause": "판단할 근거 부족", "why": "어떤 기록이 있는지 확인", "likelihood": "낮음"}.get(name, "확인 확인용 답")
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


def answer(req: dict, first: bool) -> dict:
    tools = {t["name"]: t for t in req["tools"]}
    force = req.get("force") or list(tools)
    refs = list(dict.fromkeys(r for h in req["history"] for r in REF.findall(h.get("text") or "")))
    query = next((n for n in ("rec_sources", "ops_alerts", *tools) if n in tools and n != "conclude" and n in force), None)
    name = query if first and query else "conclude"
    return {"text": f"가짜 답변기: {name}", "calls": [{"name": name, "args": fill(tools[name]["parameters"], "", refs)}]}


def main(root: str) -> int:
    seen: set[str] = set()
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
        body = answer(req, d not in seen)
        seen.add(d)
        f = Path(root) / f".answer-{d}-{n}.json"
        f.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
        a = subprocess.run([sys.executable, str(CLIENT), "answer", "--root", root, "--dir", d, "--turn", str(n), "--file", str(f)],
                           capture_output=True, encoding="utf-8")
        print(f"{d} 차례 {n}: {body['calls'][0]['name']} → {a.stdout.strip()}", flush=True)
        f.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
