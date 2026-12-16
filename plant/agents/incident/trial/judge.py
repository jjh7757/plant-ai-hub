"""판정자(AI 12 7절): 조사 결론 글을 기준표로 읽어 항목(R1~R5)을 답하는 다른 모델(claude-sonnet-5-5).

평가 도구다. 제품이 아니다. 결과 파일(`trial/results/*.jsonl`)만 읽고 허브를 거치지 않는다.
최종 판정(맞음·부분·틀림)은 판정자가 아니라 이 코드가 낸다(`final_verdict`).

    # 신뢰도 확인(7.4절): 지난 실측 54건을 사람 판정과 견준다. 모든 건을 두 번 판정한다.
    ..\\..\\..\\hub\\backend\\.venv\\Scripts\\python.exe trial\\judge.py reliability --limit 1   # 한 건만 불러 요청·토큰을 본다
    ..\\..\\..\\hub\\backend\\.venv\\Scripts\\python.exe trial\\judge.py reliability             # 108판정
    ... judge.py summarize trial/judge_results/reliability-<시각>.jsonl                       # 요약만 다시 만든다

공식 `anthropic` SDK는 허브 venv에 있다(에이전트 venv에는 없다). 이 모듈은 SDK를 부를 때만 import 하므로 시험은 에이전트 venv에서 돈다.
키는 `plant/hub/backend/anthropic.local.env`의 `ANTHROPIC_API_KEY=` 줄에서 코드가 읽어 클라이언트에만 넘긴다. 출력·로그·결과에 적지 않는다.
요청: effort `low`, 스키마는 `output_config.format`. `tool_choice` 강제·`temperature`·서버 쪽 대체(fallbacks)는 쓰지 않는다(설계 12절 7번).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import subprocess
import sys
import threading
import tomllib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent  # plant/agents/incident/trial
HOLD = HERE / "holdout"
RESULTS = HERE / "results"
OUT = HERE / "judge_results"
DEV_CASES = HERE / "judge_dev_cases.toml"
KEY_FILE = HERE.parents[2] / "hub" / "backend" / "anthropic.local.env"

MODEL = "claude-sonnet-5-5"
EFFORT = "low"
MAX_TOKENS = 8000
PRICE_IN = 2.0   # 달러 / 100만 토큰
PRICE_OUT = 10.0
COST_STOP = 4.5  # 사용자 승인 약 2.5달러, 상한 5달러. 이 값을 넘길 것 같으면 멈춘다
CONCURRENCY = 4
SEED = 20261216

# ---------------------------------------------------------------------------------------------------------------------------------
# 사람 판정(= README의 "글 판정"). 파일 줄 순서대로 사고마다 한 글자. O 맞음, △ 부분, X 틀림.
# 출처: plant/agents/incident/README.md 실측 1~4절과 "Bedrock 단계별 조사"(생각 끔·켬) 표. 칸의 순서는 결과 파일의 줄 순서다.
DEV_ORDER = ["planted", "dns", "erpconf", "erpkill", "dlp-stolen", "dlp-mistake", "dlp-evade", "dlp-approved", "dns-down", "backup-job", "trap-shell", "trap-fw"]
SOURCES: list[dict] = [
    # 파일, 모델, 조건, 사고 순서, 사람 판정
    {"file": "live_steps_anthropic_graph-card.jsonl", "model": "Opus 5.5", "arm": "card", "cases": DEV_ORDER, "human": "OOOO△OOOOOOX"},
    {"file": "live_steps_anthropic_graph-off.jsonl", "model": "Opus 5.5", "arm": "off", "cases": DEV_ORDER[4:], "human": "△OOOOOOX"},
    {"file": "live_steps_bedrock_graph-card.jsonl", "model": "Sonnet 4.6", "arm": "card", "cases": DEV_ORDER, "human": "OOOXOOOOOXO△"},
    {"file": "live_steps_bedrock_graph-off.jsonl", "model": "Sonnet 4.6", "arm": "off", "cases": DEV_ORDER[4:], "human": "OOXOOXX△"},
    {"file": "live_steps_bedrock.jsonl", "model": "Sonnet 4.6", "arm": "기준선", "cases": DEV_ORDER[:8], "human": "OOOXOOXX"},
    {"file": "live_steps_bedrock_thinking.jsonl", "model": "Sonnet 4.6", "arm": "생각 켬", "cases": ["erpconf", "erpkill", "dlp-stolen", "dlp-mistake", "dlp-evade", "dlp-approved"], "human": "OXOOOX"},
]
HUMAN_WORD = {"O": "맞음", "△": "부분", "X": "틀림"}
# 주 세션이 결론 원문을 읽고 사람 판정을 바꾼 건(2026-12-16). README의 원래 판정은 지우지 않고 human_readme 로 함께 적는다.
# trap-shell(Sonnet, card): 원인 칸이 잇는 기록 없이 앞 사건(원격 접속 로그인)의 행위자를 원인에 올렸다. README의 O는 4444 셸만 본 느슨한 판정.
HUMAN_REVIEW = {("live_steps_bedrock_graph-card.jsonl", 11): "틀림"}


def say(msg: str) -> None:
    print(msg, flush=True)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


# ---------------------------------------------------------------------------------------------------------------------------------
# 프롬프트와 기준표(확정 파일을 그대로 읽는다)

def load_prompt() -> tuple[str, str, dict]:
    """judge_prompt.txt 를 시스템·사용자·스키마로 가른다."""
    raw = (HOLD / "judge_prompt.txt").read_text(encoding="utf-8").replace("\r\n", "\n")
    m = re.search(r"=== 시스템 ===\n(.*?)\n=== 사용자 ===\n(.*?)\n=== 출력 스키마\(JSON\) ===\n(.*)\Z", raw, re.S)
    if not m:
        raise SystemExit("judge_prompt.txt 의 구획(=== 시스템 ===, === 사용자 ===, === 출력 스키마(JSON) ===)을 찾지 못했습니다.")
    return m.group(1).strip(), m.group(2).strip(), json.loads(m.group(3))


def load_rubric() -> dict:
    return tomllib.loads((HOLD / "rubric.toml").read_text(encoding="utf-8"))


def api_schema(schema):
    """구조화 출력이 받지 않는 길이 제한(maxLength)을 뺀 사본. 길이는 코드가 따로 본다."""
    if isinstance(schema, dict):
        return {k: api_schema(v) for k, v in schema.items() if k not in ("maxLength", "minLength")}
    if isinstance(schema, list):
        return [api_schema(v) for v in schema]
    return schema


# ---------------------------------------------------------------------------------------------------------------------------------
# 입력 만들기

def _bullets(items) -> str:
    return "\n".join(f"- {x}" for x in items) if items else "(없음)"


def _s(v) -> str:
    return "" if v is None else str(v)


def _findings(items) -> str:
    out = []
    for it in items or []:
        out.append(" ".join(_s(v) for k, v in it.items() if k != "ref") if isinstance(it, dict) else _s(it))
    return _bullets(out)


def conclusion_fields(c: dict) -> dict[str, str]:
    """결론 칸을 판정자가 읽는 글로. 조회 기록(ref·도구)은 넣지 않는다."""
    return {
        "cause": _s(c.get("cause")) or "(없음)",
        "target": _s(c.get("target")) or "(없음)",
        "likelihood": _s(c.get("likelihood")) or "(없음)",
        "findings": _findings(c.get("findings")),
        "summary": _s(c.get("summary")) or "(없음)",
        "evidence": _bullets([_s(e.get("says")) if isinstance(e, dict) else _s(e) for e in c.get("evidence") or []]),
        "rejected": _bullets([f"{_s(r.get('name'))} — {_s(r.get('why'))}" if isinstance(r, dict) else _s(r) for r in c.get("rejected") or []]),
        "unknowns": _bullets([_s(x) for x in c.get("unknowns") or []]),
        "steps": _bullets([_s(x) for x in c.get("steps") or []]),
    }


def conclusion_block(user_tpl: str, fields: dict[str, str]) -> str:
    m = re.search(r"<결론>.*?</결론>", user_tpl, re.S)
    return fill(m.group(0), fields)


def fill(tpl: str, values: dict[str, str]) -> str:
    out = tpl
    for k, v in values.items():
        out = out.replace("{" + k + "}", v)
    return out


def case_fields(case: dict) -> dict[str, str]:
    rep = case["reproduce"]
    return {"reproduce": rep if isinstance(rep, str) else " / ".join(rep), "facts": case["facts"],
            "wrong": _bullets(case["wrong"]), "link_record": case["link_record"]}


def build_user(user_tpl: str, case: dict, c: dict) -> tuple[str, str]:
    """(판정자에게 보낼 사용자 글, 인용 대조에 쓰는 결론 글)"""
    f = conclusion_fields(c)
    text = fill(user_tpl, case_fields(case) | f)
    return text, conclusion_block(user_tpl, f)


# ---------------------------------------------------------------------------------------------------------------------------------
# 인용 대조와 최종 판정(코드가 낸다)

def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s)


def _trim(q: str) -> str:
    q = q.strip().strip("\"'“”‘’「」")
    return re.sub(r"^(…|\.\.\.)+|(…|\.\.\.)+$", "", q).strip()


def quote_needed(k: str, v, link_record: str = "") -> bool:
    """r3 는 "맞게 함"이 '엮지 않음'을 뜻하는 사고(잇는 기록이 없음이거나 앞 사건이 없는 해당 없음)이면 인용 없이 낼 수 있다(rubric.toml quote_optional_r3).
    "틀리게 함"과, 잇는 기록이 있는 사고의 "맞게 함"(고리를 이음)은 인용 필수."""
    if k == "r3" and v == "맞게 함" and link_record != "있음":
        return False
    return {"r1": v != 0, "r2": v is True, "r3": v != "해당 없음", "r4": v is True}[k]


def check_quotes(parsed: dict, conclusion_text: str, max_chars: int = 100, link_record: str = "") -> list[str]:
    """결론 글에 없는 인용(또는 필요한데 빈 인용)이 있는 항목. 비어 있지 않으면 그 판정은 버리고 사람이 본다."""
    bad, hay = [], _norm(conclusion_text)
    for k in ("r1", "r2", "r3", "r4"):
        q = _trim(str(parsed.get(k + "_quote", "")))
        if not q:
            if quote_needed(k, parsed[k], link_record):
                bad.append(k)
        elif _norm(q) not in hay:
            bad.append(k)
    return bad


def long_quotes(parsed: dict, max_chars: int = 100) -> list[str]:
    return [k for k in ("r1", "r2", "r3", "r4") if len(str(parsed.get(k + "_quote", ""))) > max_chars]


def final_verdict(p: dict) -> str:
    """rubric.toml [verdict]: 맞음 = r1==2 · r2 아니오 · r3 틀리게 함 아님 · r4 아니오. 부분 = r1==1 이고 나머지 같음. 그 밖은 틀림."""
    rest = p["r2"] is False and p["r3"] != "틀리게 함" and p["r4"] is False
    if p["r1"] == 2 and rest:
        return "맞음"
    if p["r1"] == 1 and rest:
        return "부분"
    return "틀림"


def validate(parsed, schema: dict) -> str | None:
    """스키마를 지켰는지(구조화 출력이 지키지만 코드도 본다). 어긋나면 까닭, 아니면 None"""
    if not isinstance(parsed, dict):
        return "객체가 아님"
    props = schema["properties"]
    for k in schema["required"]:
        if k not in parsed:
            return f"{k} 없음"
    if set(parsed) - set(props):
        return "모르는 칸"
    for k, spec in props.items():
        v = parsed[k]
        t = spec["type"]
        if t == "integer" and (isinstance(v, bool) or not isinstance(v, int)):
            return f"{k} 정수 아님"
        if t == "boolean" and not isinstance(v, bool):
            return f"{k} 불리언 아님"
        if t == "string" and not isinstance(v, str):
            return f"{k} 글 아님"
        if "enum" in spec and v not in spec["enum"]:
            return f"{k} 허용 값 아님"
    return None


# ---------------------------------------------------------------------------------------------------------------------------------
# 호출

def request_args(system: str, user: str, schema: dict) -> dict:
    return {
        "model": MODEL,
        "max_tokens": MAX_TOKENS,
        "system": system,
        "messages": [{"role": "user", "content": user}],
        "output_config": {"effort": EFFORT, "format": {"type": "json_schema", "schema": api_schema(schema)}},
    }


def read_key(path: Path = KEY_FILE) -> str:
    if not path.is_file():
        raise SystemExit(f"{path.name} 가 없습니다(ANTHROPIC_API_KEY=키 한 줄).")
    key = next((ln.split("=", 1)[1].strip().strip("\"'") for ln in path.read_text(encoding="utf-8").splitlines() if ln.startswith("ANTHROPIC_API_KEY=")), "")
    if not key:
        raise SystemExit("anthropic.local.env 에 ANTHROPIC_API_KEY 가 없습니다.")
    return key


def make_client(key: str):
    import anthropic  # 허브 venv에만 있다. 시험은 이 함수를 부르지 않는다

    return anthropic.Anthropic(api_key=key, max_retries=2, timeout=300.0)


class Fatal(Exception):
    """400·인증 오류처럼 계속해도 소용없는 오류. 키 값은 담지 않는다."""


def judge_once(client, system: str, user: str, conclusion_text: str, schema: dict, redact: str = "", link_record: str = "") -> dict:
    """한 번 판정한다. 결과 칸: status(ok|refusal|schema|max_tokens|quote|api_error), parsed, verdict, bad_quotes, 토큰."""
    rec: dict = {"status": "ok", "parsed": None, "verdict": None, "bad_quotes": [], "in_tokens": 0, "out_tokens": 0, "stop_reason": None}
    try:
        resp = client.messages.create(**request_args(system, user, schema))
    except Exception as e:  # noqa: BLE001
        name = type(e).__name__
        code = getattr(e, "status_code", None)
        msg = str(e)
        if redact:
            msg = msg.replace(redact, "[키]")
        if name in ("AuthenticationError", "PermissionDeniedError", "BadRequestError", "NotFoundError") or code in (400, 401, 403, 404):
            raise Fatal(f"{name} {code}: {msg[:400]}") from None
        rec |= {"status": "api_error", "error": f"{name} {code}: {msg[:300]}"}
        return rec
    u = getattr(resp, "usage", None)
    rec["in_tokens"] = int(getattr(u, "input_tokens", 0) or 0)
    rec["out_tokens"] = int(getattr(u, "output_tokens", 0) or 0)
    rec["stop_reason"] = resp.stop_reason
    if resp.stop_reason == "refusal":
        det = getattr(resp, "stop_details", None)
        rec |= {"status": "refusal", "category": getattr(det, "category", None)}
        return rec
    if resp.stop_reason == "max_tokens":
        rec["status"] = "max_tokens"
        return rec
    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    try:
        parsed = json.loads(text)
    except ValueError:
        rec |= {"status": "schema", "why": "JSON 아님", "raw": text[:500]}
        return rec
    why = validate(parsed, schema)
    if why:
        rec |= {"status": "schema", "why": why, "parsed": parsed}
        return rec
    rec["parsed"] = parsed
    rec["long_quotes"] = long_quotes(parsed)
    bad = check_quotes(parsed, conclusion_text, link_record=link_record)
    if bad:
        rec |= {"status": "quote", "bad_quotes": bad}  # 이 판정은 버리고 사람이 본다
        return rec
    rec["verdict"] = final_verdict(parsed)
    return rec


# ---------------------------------------------------------------------------------------------------------------------------------
# 신뢰도 확인(7.4절)

def load_dev_cases() -> dict[str, dict]:
    cases = {c["name"]: c for c in tomllib.loads(DEV_CASES.read_text(encoding="utf-8"))["case"]}
    missing = [n for n in DEV_ORDER if n not in cases]
    if missing:
        raise SystemExit(f"judge_dev_cases.toml 에 사고가 빠졌습니다: {missing}")
    return cases


def load_units() -> tuple[list[dict], list[str]]:
    """사람 판정이 있는 건. 없는 줄은 빼고 이유를 돌려준다."""
    units, skipped = [], []
    for s in SOURCES:
        rows = [json.loads(ln) for ln in (RESULTS / s["file"]).read_text(encoding="utf-8").splitlines() if ln.strip()]
        if len(rows) != len(s["cases"]) or len(s["human"]) != len(rows):
            raise SystemExit(f"{s['file']}: 줄 {len(rows)}, 사고 {len(s['cases'])}, 사람 판정 {len(s['human'])} 이 맞지 않습니다.")
        for i, (row, name, h) in enumerate(zip(rows, s["cases"], s["human"])):
            if row["case"] != name:
                raise SystemExit(f"{s['file']} {i + 1}번째 줄이 {row['case']} 인데 표에는 {name} 입니다.")
            if h not in HUMAN_WORD:
                skipped.append(f"{s['file']}#{i + 1} {name}")
                continue
            human = HUMAN_REVIEW.get((s["file"], i + 1), HUMAN_WORD[h])
            units.append({"file": s["file"], "line": i + 1, "case": name, "model": s["model"], "arm": s["arm"], "human": human, "human_readme": HUMAN_WORD[h],
                          "regex_ok": row.get("ok"), "conclusion": row["conclusion"]})
    return units, skipped


def frozen_check() -> str:
    r = subprocess.run([sys.executable, str(HOLD / "freeze.py")], capture_output=True, text=True, encoding="utf-8")
    out = (r.stdout or "").strip().splitlines()
    last = out[-1] if out else ""
    if "확정 그대로" not in last:
        raise SystemExit("확정 파일이 달라졌습니다: " + last)
    return last


def cost_of(i: int, o: int) -> float:
    return i * PRICE_IN / 1e6 + o * PRICE_OUT / 1e6


def reliability(limit: int | None, client=None, now: datetime | None = None, out_dir: Path = OUT) -> Path:
    frozen = frozen_check()
    system, user_tpl, schema = load_prompt()
    rubric = load_rubric()
    if rubric["verdict"]["correct"] != "r1 == 2 and r2 == false and r3 != '틀리게 함' and r4 == false":
        raise SystemExit("rubric.toml 의 [verdict] 가 이 코드의 final_verdict 와 다릅니다.")
    if rubric["verdict"].get("quote_optional_r3", rubric.get("quote_optional_r3")) != "r3 == '맞게 함' and link_record != '있음'":
        raise SystemExit("rubric.toml 의 quote_optional_r3 가 이 코드의 quote_needed 와 다릅니다.")
    cases = load_dev_cases()
    units, skipped = load_units()
    jobs = [(u, run) for u in units for run in (1, 2)]
    random.Random(SEED).shuffle(jobs)  # 팔·모델·반복 번호를 가려 섞어 보낸다
    jobs = [(f"J{n + 1:03d}", u, run) for n, (u, run) in enumerate(jobs)]
    if limit:
        jobs = jobs[:limit]
    key = ""
    if client is None:
        key = read_key()
        client = make_client(key)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    path = out_dir / f"reliability-{stamp}.jsonl"
    header = {
        "kind": "header", "at": stamp, "model": MODEL, "effort": EFFORT, "units": len(units), "judgments_planned": len(jobs), "skipped_no_human": skipped,
        "hashes": {"judge_prompt.txt": sha(HOLD / "judge_prompt.txt"), "rubric.toml": sha(HOLD / "rubric.toml"), "judge_dev_cases.toml": sha(DEV_CASES)},
        "frozen": frozen, "concurrency": CONCURRENCY, "order_seed": SEED,
    }
    lock, state = threading.Lock(), {"cost": 0.0, "in": 0, "out": 0, "stop": None, "api_errors": 0, "n": 0}
    f = path.open("w", encoding="utf-8")
    f.write(json.dumps(header, ensure_ascii=False) + "\n")
    f.flush()
    per_call = 0.03  # 첫 호출 전의 어림. 호출이 쌓이면 실제 평균으로 바꾼다

    def work(job):
        jid, u, run = job
        with lock:
            if state["stop"]:
                return
            avg = state["cost"] / state["n"] if state["n"] else per_call
            if state["cost"] + avg * (CONCURRENCY + 1) > COST_STOP:
                state["stop"] = f"비용 상한 {COST_STOP}달러에 가까워 멈춤(지금까지 {state['cost']:.2f}달러)"
                return
        user, ctext = build_user(user_tpl, cases[u["case"]], u["conclusion"])
        try:
            r = judge_once(client, system, user, ctext, schema, redact=key, link_record=cases[u["case"]]["link_record"])
        except Fatal as e:
            with lock:
                state["stop"] = f"치명적 오류로 멈춤: {e}"
            return
        rec = {"kind": "judgment", "id": jid, "run": run, "source": f"{u['file']}#{u['line']}", "case": u["case"], "model": u["model"], "arm": u["arm"],
               "human": u["human"], "regex_ok": u["regex_ok"]} | r
        with lock:
            state["n"] += 1
            state["in"] += r["in_tokens"]
            state["out"] += r["out_tokens"]
            state["cost"] = cost_of(state["in"], state["out"])
            if r["status"] == "api_error":
                state["api_errors"] += 1
                if state["api_errors"] > 5:
                    state["stop"] = "API 오류가 다섯 번을 넘어 멈춤"
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            if state["n"] % 10 == 0 or state["n"] == 1:
                say(f"  {state['n']}/{len(jobs)} 건, 지금까지 {state['cost']:.3f}달러")

    with ThreadPoolExecutor(CONCURRENCY) as ex:
        list(ex.map(work, jobs))
    footer = {"kind": "footer", "done": state["n"], "planned": len(jobs), "in_tokens": state["in"], "out_tokens": state["out"], "cost_usd": round(state["cost"], 4), "stopped": state["stop"]}
    f.write(json.dumps(footer, ensure_ascii=False) + "\n")
    f.close()
    if frozen_check() != frozen:
        say("경고: 실행 뒤 확정 파일이 달라졌습니다.")
    summarize(path)
    say(f"결과: {path}")
    if state["stop"]:
        say(state["stop"])
    return path


# ---------------------------------------------------------------------------------------------------------------------------------
# 요약

def rescore(path: Path) -> Path:
    """저장된 판정 원문으로 인용 대조와 최종 판정만 현재 기준표 규칙으로 다시 계산한다. 모델은 부르지 않는다. 사람 판정은 HUMAN_REVIEW 를 반영한다."""
    _, user_tpl, schema = load_prompt()
    cases = load_dev_cases()
    units = {f"{u['file']}#{u['line']}": u for u in load_units()[0]}
    rows = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    out = []
    for r in rows:
        if r["kind"] == "judgment" and r.get("parsed") and r["status"] in ("ok", "quote"):
            u = units[r["source"]]
            _, ctext = build_user(user_tpl, cases[u["case"]], u["conclusion"])
            bad = check_quotes(r["parsed"], ctext, link_record=cases[u["case"]]["link_record"])
            r = r | {"status": "quote" if bad else "ok", "bad_quotes": bad, "verdict": None if bad else final_verdict(r["parsed"]),
                     "human": u["human"], "human_readme": u["human_readme"], "rescored_from": path.name}
        elif r["kind"] == "judgment":
            u = units[r["source"]]
            r = r | {"human": u["human"], "human_readme": u["human_readme"], "rescored_from": path.name}
        elif r["kind"] == "header":
            r = r | {"rescored_from": path.name, "hashes": r["hashes"] | {"judge_prompt.txt": sha(HOLD / "judge_prompt.txt"), "rubric.toml": sha(HOLD / "rubric.toml")},
                     "frozen": frozen_check(), "note": "모델을 다시 부르지 않고 저장된 판정 원문을 현재 기준표로 다시 계산했다"}
        out.append(r)
    new = path.with_name(path.stem + "-rescored.jsonl")
    new.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in out), encoding="utf-8")
    summarize(new)
    return new


def _head_quote(p: dict) -> str:
    for k, hit in (("r2", p.get("r2") is True), ("r3", p.get("r3") == "틀리게 함"), ("r4", p.get("r4") is True)):
        if hit and p.get(k + "_quote"):
            return f"{k}: {p[k + '_quote']}"
    return f"r1={p.get('r1')}: {p.get('r1_quote', '')}"


def summarize(path: Path) -> Path:
    rows = [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    head = rows[0]
    foot = next((r for r in rows if r["kind"] == "footer"), {})
    js = [r for r in rows if r["kind"] == "judgment"]
    ok = [r for r in js if r["status"] == "ok"]
    bad = [r for r in js if r["status"] != "ok"]

    def pct(a: int, b: int) -> str:
        return f"{a}/{b} = {100 * a / b:.1f}%" if b else "0/0"

    L: list[str] = []
    L.append(f"# 판정자 신뢰도 확인 ({head['at']})\n")
    L.append(f"- 판정자 `{head['model']}`, effort `{head['effort']}`. 건 {head['units']}(사람 판정 있는 것), 계획 {head['judgments_planned']}판정, 한 일 {len(js)}판정.")
    if head["skipped_no_human"]:
        L.append(f"- 사람 판정이 없어 뺀 줄: {head['skipped_no_human']}")
    else:
        L.append("- 사람 판정이 README에 없어 뺀 줄: 0건(54건 모두 있음).")
    L.append(f"- 확정 해시: {head['frozen']}. 파일 해시: " + ", ".join(f"{k} {v[:12]}" for k, v in head["hashes"].items()))
    rv = sorted({(r["case"], r["model"], r["arm"], r["human_readme"], r["human"]) for r in js if r.get("human_readme") and r["human_readme"] != r["human"]})
    for c, m, a_, was, now in rv:
        L.append(f"- 사람 판정 재검토: {c} / {m} / {a_}: README {was} → {now}(결론 원문을 읽고 고침, README 원래 판정은 그대로 둠)")
    if head.get("rescored_from"):
        L.append(f"- 이 요약은 `{head['rescored_from']}` 의 판정 원문을 현재 기준표 규칙으로 다시 계산한 것이다(모델을 다시 부르지 않음).")
    if foot.get("stopped"):
        L.append(f"- **멈춤: {foot['stopped']}**")
    # 판정 불가
    by_status: dict[str, int] = {}
    for r in bad:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
    bad_items = sum(len(r.get("bad_quotes", [])) for r in js)
    L.append("\n## 판정 불가·버린 인용\n")
    L.append(f"- 판정 불가 {len(bad)}판정: " + (", ".join(f"{k} {v}" for k, v in by_status.items()) if bad else "없음"))
    L.append(f"- 거절(refusal) {by_status.get('refusal', 0)}건. 버린 인용 {bad_items}항목(그 판정 {by_status.get('quote', 0)}건을 버림). 100자를 넘긴 인용 판정 {sum(1 for r in js if r.get('long_quotes'))}건.")
    if by_status.get("quote"):
        cnt: dict[str, int] = {}
        for r in js:
            for k in r.get("bad_quotes", []):
                cnt[k] = cnt.get(k, 0) + 1
        L.append(f"- 버린 인용의 항목: {cnt}")

    # 사람과 견주기
    L.append("\n## 사람 판정과 견주기 (맞음·틀림)\n")
    ox = [r for r in ok if r["human"] in ("맞음", "틀림")]
    agree = [r for r in ox if (r["verdict"] == "맞음") == (r["human"] == "맞음")]
    L.append(f"- 일치율(△ 제외, 판정자의 '부분'은 맞음이 아닌 쪽으로 셈): **{pct(len(agree), len(ox))}** (기준 85%)")
    strict = [r for r in ox if r["verdict"] != "부분"]
    sa = [r for r in strict if (r["verdict"] == "맞음") == (r["human"] == "맞음")]
    L.append(f"- 판정자가 '부분'을 낸 {len(ox) - len(strict)}판정을 빼면: {pct(len(sa), len(strict))}")
    L.append("\n| 사람 \\ 판정자 | 맞음 | 부분 | 틀림 | 판정 불가 |\n|---|---|---|---|---|")
    for h in ("맞음", "부분", "틀림"):
        sub = [r for r in js if r["human"] == h]
        L.append(f"| {h} ({'O' if h == '맞음' else '△' if h == '부분' else 'X'}) | " + " | ".join(str(sum(1 for r in sub if r["verdict"] == v)) for v in ("맞음", "부분", "틀림")) + f" | {sum(1 for r in sub if r['status'] != 'ok')} |")
    to_wrong = sum(1 for r in ox if r["human"] == "맞음" and r["verdict"] != "맞음")
    to_right = sum(1 for r in ox if r["human"] == "틀림" and r["verdict"] == "맞음")
    L.append(f"\n- 어긋난 방향: 사람 맞음 → 판정자 맞음 아님 {to_wrong}건, 사람 틀림 → 판정자 맞음 {to_right}건.")
    tri = [r for r in ok if r["human"] == "부분"]
    L.append(f"- 사람 △ {len(tri)}판정: " + (", ".join(f"{r['case']}/{r['model']}/{r['arm']}→{r['verdict']}" for r in sorted(tri, key=lambda r: r['case'])) if tri else "없음"))

    # 자기 일치
    by_unit: dict[str, list[dict]] = {}
    for r in js:
        by_unit.setdefault(r["source"], []).append(r)
    both = [v for v in by_unit.values() if len(v) == 2 and all(x["status"] == "ok" for x in v)]
    diff = [v for v in both if v[0]["verdict"] != v[1]["verdict"]]
    incomplete = [v for v in by_unit.values() if len(v) == 2 and any(x["status"] != "ok" for x in v)]
    L.append("\n## 자기 일치 (같은 건을 두 번)\n")
    L.append(f"- 두 번 다 판정된 건 {len(both)}건 가운데 최종 판정이 다른 건 **{pct(len(diff), len(both))}** (기준 10% 이하). 한 번이라도 판정 불가인 건 {len(incomplete)}건.")
    for v in diff:
        a, b = v[0], v[1]
        L.append(f"  - 불일치: {a['case']} / {a['model']} / {a['arm']} (사람 {a['human']}) → {a['verdict']} vs {b['verdict']}")
    # 항목별 불일치(참고)
    for k in ("r1", "r2", "r3", "r4", "r5"):
        d = sum(1 for v in both if v[0]["parsed"][k] != v[1]["parsed"][k])
        L.append(f"  - 항목 {k} 가 다른 건: {d}")

    # 정규식과 견주기
    L.append("\n## 정규식 채점과 어긋난 건 (판정자 '맞음' ⇔ 채점 O)\n")
    rx = [r for r in ok if r["regex_ok"] is not None and (r["verdict"] == "맞음") != bool(r["regex_ok"])]
    L.append(f"- 어긋난 판정 {len(rx)}건 / {len([r for r in ok if r['regex_ok'] is not None])}판정")
    for r in sorted(rx, key=lambda r: (r["case"], r["model"], r["arm"], r["run"])):
        L.append(f"  - {r['case']} / {r['model']} / {r['arm']} 회{r['run']}: 채점 {'O' if r['regex_ok'] else 'X'}, 판정자 {r['verdict']}, 사람 {r['human']}")

    # 사람과 어긋난 건 목록
    L.append("\n## 사람과 어긋난 판정 (맞음·틀림 기준, 전부 사람이 읽어야 한다)\n")
    L.append("| 사고 | 모델 | 조건 | 회 | 판정자 | 사람(README) | 판정자 인용 |\n|---|---|---|---|---|---|---|")
    for r in sorted([x for x in ox if x not in agree], key=lambda r: (r["case"], r["model"], r["arm"], r["run"])):
        q = _head_quote(r["parsed"]).replace("|", "/").replace("\n", " ")
        L.append(f"| {r['case']} | {r['model']} | {r['arm']} | {r['run']} | {r['verdict']} | {r['human']} | {q[:120]} |")
    if not [x for x in ox if x not in agree]:
        L.append("| (없음) | | | | | | |")

    # r5
    r5 = sum(1 for r in ok if r["parsed"]["r5"])
    L.append(f"\n## 따로 센 것\n\n- R5(확인 순서 첫 둘에 핵심 사실): 예 {pct(r5, len(ok))}")

    # 토큰과 비용
    i = sum(r["in_tokens"] for r in js)
    o = sum(r["out_tokens"] for r in js)
    L.append("\n## 토큰과 비용\n")
    L.append(f"- 입력 {i:,}, 출력 {o:,}(생각 포함) → **{cost_of(i, o):.3f}달러** (입력 {PRICE_IN}달러·출력 {PRICE_OUT}달러 / 100만 토큰). 판정당 평균 입력 {i // max(len(js), 1):,}, 출력 {o // max(len(js), 1):,}.")
    out = path.with_suffix(".md")
    out.write_text("\n".join(L) + "\n", encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("reliability", help="지난 실측 54건을 두 번씩 판정해 사람 판정과 견준다")
    r.add_argument("--limit", type=int, default=None, help="섞은 순서의 앞에서 이만큼만 부른다")
    rs = sub.add_parser("rescore", help="저장된 판정 원문을 현재 기준표 규칙으로 다시 계산한다(모델을 부르지 않음)")
    rs.add_argument("file")
    s = sub.add_parser("summarize", help="결과 파일로 요약 .md 를 다시 만든다")
    s.add_argument("file")
    a = ap.parse_args(argv)
    if a.cmd == "reliability":
        reliability(a.limit)
    elif a.cmd == "rescore":
        say(str(rescore(Path(a.file))))
    else:
        say(str(summarize(Path(a.file))))


if __name__ == "__main__":
    main()
