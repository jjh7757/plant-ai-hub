"""36·37번 본 측정: 겹친 실행 폴더가 m3·m4 어느 질문으로 돌았는지, 기록이 섞이지 않았는지 본다.
사용: uv run --no-sync python check_collide.py <bizq 폴더> <runs 폴더>
"""
import json
import sys
import tomllib
from pathlib import Path

root = Path(sys.argv[1])
runs = Path(sys.argv[2])


def qtexts(p):
    d = tomllib.loads((root / p).read_text(encoding="utf-8"))
    qs = d.get("questions") or d.get("question") or []
    return {q["id"]: q["question"] for q in qs}


m3 = qtexts("questions/m3/questions.toml")
m4 = qtexts("questions/m4/questions.toml")
both = set(m3) & set(m4)

out = {"m3": [], "m4": [], "unknown": [], "bad": []}
for d in sorted(runs.iterdir()):
    st = d / "status.json"
    if not st.exists():
        continue
    s = json.loads(st.read_text(encoding="utf-8"))
    if s["id"] not in both:
        continue
    t = json.loads((d / "transcript.json").read_text(encoding="utf-8"))
    first = t["messages"][0]["content"]
    if not isinstance(first, str):
        first = json.dumps(first, ensure_ascii=False)
    a = first.startswith(m3[s["id"]])
    b = first.startswith(m4[s["id"]])
    part = "m3" if a and not b else "m4" if b and not a else "unknown"
    out[part].append(d.name)
    n_api = sum(1 for _ in (d / "api.jsonl").open(encoding="utf-8"))
    if n_api != s["requests"]:
        out["bad"].append((d.name, n_api, s["requests"]))

print("겹치는 질문 번호", len(both))
for k, v in out.items():
    print(k, len(v))
print("기록 수가 맞지 않는 폴더", out["bad"][:10])
m4_lost = sorted(set(f"{q}-{c}-{r}" for q in both for c in {x.split('-')[1] for x in out['m3'] + out['m4']} for r in range(1, 6)) - set(out["m4"]))
print("m4에서 잃은 실행 수", len(m4_lost))
json.dump(out, open(runs.parent / "collide_check.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
