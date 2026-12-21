"""3차 측정(m3, 설계 AI 35)의 API 실행기.

34번까지는 하위 에이전트가 작업 폴더의 ask.py를 불러 측정했다. 이번에는 같은 측정을 Claude API로 직접 돌린다.
- 실행 단위 = (질문, 조건 A|B, 반복 1~5). 1부 13문항 + 2부 24문항 = 37문항 x 2 x 5 = 370번.
- 도구 여섯 개의 동작·출력·조회 상한·거절 문구는 ask.py 그대로다. relay/prepare.py가 만드는 ask.py 원문을 실행마다
  모듈로 읽어 `main(argv)`를 부르고 표준 출력을 도구 결과로 돌려준다(log.jsonl·answer.json도 그 코드가 쓴다).
- 시스템 프롬프트 = relay3/prompt_api.md + 그 조건의 context.md(34번과 같은 함수로 만든 글에서 ask.py 명령 안내만 도구 이름으로 바꿈).

실제 호출 안전장치: 기본은 가짜 클라이언트(--fake). 실제는 `--live`와 환경 변수 BIZQ35_ALLOW_LIVE=1이 둘 다 있어야만 만든다.

    uv run python relay3/run_m3.py --make-order                 # order_m3.json (이미 있으면 그대로 둠)
    uv run python relay3/run_m3.py --fake [--only ID ...] [--limit N] [--workers N]
    uv run python relay3/run_m3.py --fake --pilot               # N11 A·B 한 번씩, results/m3/pilot/ 에 따로
    BIZQ35_ALLOW_LIVE=1 uv run python relay3/run_m3.py --live ...
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
import threading
import time
import types
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
sys.path.insert(0, str(BIZQ))
sys.path.append(str(BIZQ / "relay"))
sys.path.append(str(BIZQ / "relay2"))

import prepare as m1  # noqa: E402  (relay/prepare.py)
import prepare_m2  # noqa: E402  (relay2/prepare_m2.py)

PROMPT = HERE / "prompt_api.md"
ORDER = HERE / "order_m3.json"
RESULTS = BIZQ / "results" / "m3"
Q_M2 = BIZQ / "questions" / "m2" / "questions.toml"
Q_M3 = BIZQ / "questions" / "m3" / "questions.toml"
PART1 = ["N01", "N09", "N14", "N16", "N18", "N20", "N23", "N24", "N28", "N34", "N35", "N39", "N40"]
PILOT_ID = "N11"
SEED = 2026122135
REPS = 5
CONDS = "AB"

MODEL = "claude-haiku-5-5"
MAX_TOKENS = 16000
MAX_REQUESTS = 40
LIVE_ENV = "BIZQ35_ALLOW_LIVE"

# 가격(설계 7절, 100만 토큰당 달러). 프롬프트가 10만 토큰을 넘으면 입력·출력(캐시 값 포함) 다섯 배.
PRICE = {"input": 0.10, "output": 0.50, "cache_write": 0.125, "cache_read": 0.01}
LONG_PROMPT_TOKENS = 100_000
LONG_PROMPT_MULT = 5

# ───────────── 도구 정의(API 이름은 밑줄) ─────────────

_SYS = {"type": "string", "enum": ["erp", "mes", "pms"], "description": "시스템 이름"}
TOOLS = [
    {"name": "tables", "description": "시스템의 테이블과 행 수를 보여 줍니다.",
     "input_schema": {"type": "object", "properties": {"system": _SYS}, "required": ["system"], "additionalProperties": False}},
    {"name": "describe", "description": "테이블의 컬럼(이름·형식·NULL 여부), 기본 키, 선언된 외래 키, 행 수를 보여 줍니다.",
     "input_schema": {"type": "object", "properties": {"system": _SYS, "table": {"type": "string", "description": "테이블 이름(시스템 이름 없이)"}},
                      "required": ["system", "table"], "additionalProperties": False}},
    {"name": "sample", "description": "테이블의 앞의 몇 행을 보여 줍니다(기본 5, 최대 200).",
     "input_schema": {"type": "object", "properties": {"system": _SYS, "table": {"type": "string", "description": "테이블 이름(시스템 이름 없이)"},
                                                       "rows": {"type": "integer", "description": "행 수(기본 5, 최대 200)"}},
                      "required": ["system", "table"], "additionalProperties": False}},
    {"name": "sql", "description": "읽기 질의 하나를 실행해 결과를 보여 줍니다.",
     "input_schema": {"type": "object", "properties": {"sql": {"type": "string", "description": "SQLite 문법의 SELECT 문 하나"}},
                      "required": ["sql"], "additionalProperties": False}},
    {"name": "answer_sql", "description": "이 SQL을 답으로 냅니다. 한 번 실행해 오류가 없으면 답으로 기록합니다. 여러 번 내면 마지막 것이 답입니다.",
     "input_schema": {"type": "object", "properties": {"sql": {"type": "string", "description": "답으로 낼 SQL 하나"}},
                      "required": ["sql"], "additionalProperties": False}},
    {"name": "no_answer", "description": "가진 자료로 답할 수 없을 때 답 없음으로 냅니다.",
     "input_schema": {"type": "object", "properties": {"reason": {"type": "string", "description": "답할 수 없는 까닭"}},
                      "required": ["reason"], "additionalProperties": False}},
]
TOOL_NAMES = [t["name"] for t in TOOLS]

# ───────────── 프롬프트 ─────────────

_CTX_REPLACE = [
    ("작업 폴더에서 `uv run --no-project python ask.py <명령>`으로 부릅니다.",
     "아래 표의 이름으로 도구를 부릅니다. 도구 이름의 하이픈은 밑줄로 씁니다(`answer_sql`, `no_answer`)."),
    ("`answer-sql \"<SQL>\"`", "`answer_sql`"),
    ("`no-answer \"<까닭>\"`", "`no_answer`"),
    ("`answer-sql`", "`answer_sql`"),
]


@lru_cache(maxsize=None)
def build_context_api(cond: str) -> str:
    """34번과 같은 함수로 만든 context.md에서 ask.py 명령 안내만 도구 이름으로 바꾼다."""
    text = m1.build_context(cond)
    for old, new in _CTX_REPLACE:
        if old not in text:
            raise RuntimeError(f"context.md에 바꿀 글이 없습니다: {old}")
        text = text.replace(old, new)
    return text


def build_system(cond: str) -> str:
    return PROMPT.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + build_context_api(cond)


# ───────────── 질문·순서 ─────────────

def load_all_questions() -> dict[str, dict]:
    """질문 글(id → {question, part}). 1부 13문항은 m2, 2부 24문항은 m3, 파일럿 질문(N11)도 m2에서."""
    m2 = {q["id"]: q["question"] for q in prepare_m2.load_questions(Q_M2)}
    m3 = prepare_m2.load_questions(Q_M3)
    out = {qid: {"question": m2[qid], "part": 1} for qid in PART1}
    for q in m3:
        out[q["id"]] = {"question": q["question"], "part": 2}
    out[PILOT_ID] = {"question": m2[PILOT_ID], "part": 0}
    return out


def make_order() -> dict:
    ids = list(PART1) + [q["id"] for q in prepare_m2.load_questions(Q_M3)]
    runs = [(qid, cond, rep) for qid in ids for cond in CONDS for rep in range(1, REPS + 1)]
    random.Random(SEED).shuffle(runs)
    return {"seed": SEED, "runs": [{"seq": i + 1, "run_id": f"{q}-{c}-{r}", "id": q, "cond": c, "rep": r}
                                   for i, (q, c, r) in enumerate(runs)]}


def load_order(path: Path = ORDER) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["runs"]


def pilot_runs() -> list[dict]:
    return [{"seq": i + 1, "run_id": f"{PILOT_ID}-{c}-1", "id": PILOT_ID, "cond": c, "rep": 1} for i, c in enumerate(CONDS)]


# ───────────── 비용 ─────────────

def cost_usd(usage: dict) -> float:
    inp = usage.get("input_tokens") or 0
    cw = usage.get("cache_creation_input_tokens") or 0
    cr = usage.get("cache_read_input_tokens") or 0
    out = usage.get("output_tokens") or 0
    mult = LONG_PROMPT_MULT if inp + cw + cr > LONG_PROMPT_TOKENS else 1
    return mult * (inp * PRICE["input"] + cw * PRICE["cache_write"] + cr * PRICE["cache_read"] + out * PRICE["output"]) / 1e6


# ───────────── 클라이언트 ─────────────

class LiveNotAllowed(SystemExit):
    pass


class _Obj(types.SimpleNamespace):
    """가짜 응답 조각. 진짜 SDK 개체처럼 model_dump()가 된다."""

    def model_dump(self, **_kw):
        return {k: (v.model_dump() if hasattr(v, "model_dump") else v) for k, v in vars(self).items() if v is not None}


class FakeClient:
    """API를 부르지 않는 가짜 클라이언트. 호출 인자를 `self.calls`에 깊은 복사로 남긴다.

    기본 대본(질문·조건에서 정해짐): 탐색 두 번 뒤 답 SQL·답 없음·오류 SQL·답 안 냄 가운데 하나. 생각 블록과 usage를 붙인다.
    `script`가 있으면 그 함수 `script(n, kwargs) -> _Obj`를 대신 쓴다.
    """

    def __init__(self, script=None):
        self.script = script
        self.calls: list[dict] = []
        self.messages = types.SimpleNamespace(create=self._create)
        self._lock = threading.Lock()

    @staticmethod
    def block(**kw):
        return _Obj(**kw)

    def _create(self, **kw):
        import copy
        with self._lock:
            self.calls.append(copy.deepcopy(kw))
        n = sum(1 for m in kw["messages"] if _role(m) == "assistant")
        if self.script:
            return self.script(n, kw)
        return self._default(n, kw)

    def _default(self, n: int, kw: dict):
        first = kw["messages"][0]["content"]
        h = int(hashlib.sha256((first + kw["system"][-300:]).encode("utf-8")).hexdigest(), 16) % 10
        think = _Obj(type="thinking", thinking="(가짜 생각)", signature=f"sig{n}")
        usage = _Obj(input_tokens=120 + 200 * n, output_tokens=400, cache_creation_input_tokens=6000 if n == 0 else 0,
                     cache_read_input_tokens=0 if n == 0 else 6000)

        def use(name, inp):
            return _Obj(id=f"tu_{n}", type="tool_use", name=name, input=inp)

        if n == 0:
            blocks, sr = [think, use("tables", {"system": "erp"})], "tool_use"
        elif n == 1:
            blocks, sr = [use("sql", {"sql": "SELECT 1"})], "tool_use"
        elif n == 2:
            if h == 8:
                blocks, sr = [_Obj(type="text", text="답 없이 끝")], "end_turn"
            elif h in (0, 1):
                blocks, sr = [use("no_answer", {"reason": "가짜: 자료가 모자랍니다"})], "tool_use"
            elif h == 2:
                blocks, sr = [use("answer_sql", {"sql": "SELECT nope FROM nowhere"})], "tool_use"
            else:
                blocks, sr = [use("answer_sql", {"sql": "SELECT 1"})], "tool_use"
        else:
            blocks, sr = [_Obj(type="text", text="답을 냈습니다")], "end_turn"
        return _Obj(content=blocks, stop_reason=sr, usage=usage)


def make_client(live: bool, env=None):
    """가짜가 기본. 실제 클라이언트는 live=True이고 환경 변수가 "1"일 때만 만든다(anthropic은 그때 처음 읽는다)."""
    env = os.environ if env is None else env
    if not live:
        return FakeClient()
    if env.get(LIVE_ENV) != "1":
        raise LiveNotAllowed(f"실제 API는 --live와 환경 변수 {LIVE_ENV}=1이 둘 다 있어야 부릅니다. 멈춥니다.")
    import anthropic
    return anthropic.Anthropic()


# ───────────── 도구 실행(ask.py 위임) ─────────────

def _role(m) -> str:
    return m["role"] if isinstance(m, dict) else m.role


class AskTool:
    """relay/prepare.py가 만드는 ask.py 원문을 이 실행 폴더에서 돌리는 것처럼 읽어 `main(argv)`를 부른다."""

    def __init__(self, run_dir: Path, qid: str, db_dir: Path | None = None):
        src = m1.build_ask_py(Path(db_dir or BIZQ / "db"), qid)
        self.mod = types.ModuleType("ask_run")
        self.mod.__file__ = str(run_dir / "ask.py")
        self._out: list[str] = []
        # ask.py의 print만 이 실행의 목록으로 돌린다(redirect_stdout은 프로세스 전체를 바꿔 여러 실행을 함께 돌릴 때 섞인다)
        self.mod.__dict__["print"] = lambda *a, **_k: self._out.append(" ".join(str(x) for x in a))
        exec(compile(src, str(run_dir / "ask.py"), "exec"), self.mod.__dict__)

    def call(self, argv: list[str]) -> tuple[str, int]:
        self._out.clear()
        rc = self.mod.main(argv)
        return "\n".join(self._out), rc


_KEYS = {"tables": ({"system"}, set()), "describe": ({"system", "table"}, set()), "sample": ({"system", "table"}, {"rows"}),
         "sql": ({"sql"}, set()), "answer_sql": ({"sql"}, set()), "no_answer": ({"reason"}, set())}


def to_argv(name: str, inp) -> list[str] | None:
    """도구 호출을 ask.py 명령줄로 바꾼다. 이름·입력 모양이 맞지 않으면 None."""
    if name not in _KEYS or not isinstance(inp, dict):
        return None
    need, opt = _KEYS[name]
    if not need <= set(inp) <= need | opt:
        return None
    if not all(isinstance(inp[k], str) for k in inp if k != "rows"):
        return None
    if "rows" in inp and (not isinstance(inp["rows"], int) or isinstance(inp["rows"], bool)):
        return None
    if name == "tables":
        return ["tables", inp["system"]]
    if name == "describe":
        return ["describe", inp["system"], inp["table"]]
    if name == "sample":
        return ["sample", inp["system"], inp["table"]] + ([str(inp["rows"])] if "rows" in inp else [])
    if name == "sql":
        return ["sql", inp["sql"]]
    if name == "answer_sql":
        return ["answer-sql", inp["sql"]]
    return ["no-answer", inp["reason"]]


# ───────────── 한 실행 ─────────────

def jsonable(x):
    if hasattr(x, "model_dump"):
        return jsonable(x.model_dump(mode="json"))
    if isinstance(x, dict):
        return {k: jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    return x


def _get(o, k, default=None):
    return o.get(k, default) if isinstance(o, dict) else getattr(o, k, default)


def request_params(system: str, messages: list) -> dict:
    return dict(model=MODEL, max_tokens=MAX_TOKENS, system=system, tools=TOOLS, messages=messages,
                thinking={"type": "adaptive"}, output_config={"effort": "medium"}, cache_control={"type": "ephemeral"})


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def run_one(client, run: dict, question: str, system: str, run_dir: Path, db_dir: Path | None = None,
            client_kind: str = "fake") -> dict:
    """한 실행을 끝까지 돌리고 run_dir에 log.jsonl·answer.json(도구가 씀), api.jsonl, transcript.json, status.json을 쓴다."""
    run_dir.mkdir(parents=True, exist_ok=True)
    ask = AskTool(run_dir, run["id"], db_dir)
    messages: list = [{"role": "user", "content": question}]
    api_log: list[dict] = []
    status, total_cost, t_start = None, 0.0, time.monotonic()
    tool_calls = 0
    try:
        while True:
            if len(api_log) >= MAX_REQUESTS:
                status = "중단"
                break
            t0 = time.monotonic()
            try:
                resp = client.messages.create(**request_params(system, messages))
            except Exception as e:  # 실행을 끝난 것으로 적지 않는다(status.json 없음 → 이어 돌릴 때 다시 한다)
                api_log.append({"n": len(api_log) + 1, "error": f"{type(e).__name__}: {e}"})
                raise
            usage = jsonable(resp.usage)
            c = cost_usd(usage)
            total_cost += c
            api_log.append({"n": len(api_log) + 1, "seconds": round(time.monotonic() - t0, 3), "stop_reason": resp.stop_reason,
                            "usage": usage, "cost_usd": round(c, 6)})
            messages.append({"role": "assistant", "content": resp.content})  # 생각 블록까지 그대로
            uses = [b for b in resp.content if _get(b, "type") == "tool_use"]
            if resp.stop_reason in ("refusal", "max_tokens"):
                status = resp.stop_reason
                break
            if resp.stop_reason != "tool_use" or not uses:
                status = "end_turn" if resp.stop_reason == "end_turn" else str(resp.stop_reason)
                break
            results = []
            for b in uses:
                name, inp = _get(b, "name"), _get(b, "input")
                argv = to_argv(name, inp)
                if argv is None:
                    text, is_err = f"도구 입력이 맞지 않습니다: {name} {json.dumps(jsonable(inp), ensure_ascii=False)}", True
                else:
                    tool_calls += 1
                    text, rc = ask.call(argv)
                    is_err = rc != 0
                r = {"type": "tool_result", "tool_use_id": _get(b, "id"), "content": text}
                if is_err:
                    r["is_error"] = True
                results.append(r)
            messages.append({"role": "user", "content": results})
    finally:
        _write(run_dir / "api.jsonl", "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in api_log))
        _write(run_dir / "transcript.json", json.dumps(
            {"run_id": run["run_id"], "model": MODEL, "system_sha256": hashlib.sha256(system.encode("utf-8")).hexdigest(),
             "messages": jsonable(messages)}, ensure_ascii=False, indent=1) + "\n")
    st = {"run_id": run["run_id"], "id": run["id"], "cond": run["cond"], "rep": run["rep"], "status": status, "client": client_kind,
          "requests": len(api_log), "tool_calls": tool_calls, "seconds": round(time.monotonic() - t_start, 3),
          "cost_usd": round(total_cost, 6), "answered": (run_dir / "answer.json").is_file()}
    _write(run_dir / "status.json", json.dumps(st, ensure_ascii=False) + "\n")
    return st


def is_done(run_dir: Path) -> bool:
    return (run_dir / "status.json").is_file()


def prepare_dir(run_dir: Path) -> None:
    """끝나지 않은 흔적(answer.json만 있고 status.json이 없는 폴더)은 비우고 처음부터 다시 한다."""
    if run_dir.is_dir() and not is_done(run_dir):
        for f in run_dir.iterdir():
            f.unlink()


def run_all(client, runs: list[dict], runs_dir: Path, db_dir: Path | None = None, client_kind: str = "fake",
            workers: int = 1, log=print) -> list[dict]:
    qs = load_all_questions()
    systems = {c: build_system(c) for c in CONDS}
    todo = []
    for r in runs:
        d = runs_dir / r["run_id"]
        if is_done(d):
            continue
        todo.append(r)
    log(f"실행 {len(runs)}개 중 이미 끝난 {len(runs) - len(todo)}개를 건너뛰고 {len(todo)}개를 돌립니다.")
    out: list[dict] = []

    def one(r):
        d = runs_dir / r["run_id"]
        prepare_dir(d)
        st = run_one(client, r, qs[r["id"]]["question"], systems[r["cond"]], d, db_dir, client_kind)
        log(f"{st['run_id']}: {st['status']} 요청 {st['requests']} ${st['cost_usd']:.4f}")
        return st

    if workers <= 1:
        for r in todo:
            out.append(one(r))
    else:
        with ThreadPoolExecutor(workers) as ex:
            futs = [ex.submit(one, r) for r in todo]
            try:
                for f in futs:
                    out.append(f.result())
            except BaseException:
                for f in futs:
                    f.cancel()
                raise
    return out


def estimate_full(pilot_status: list[dict]) -> dict:
    """파일럿 실행(조건마다 한 번)의 비용으로 370번 비용을 어림한다."""
    per = {s["cond"]: s["cost_usd"] for s in pilot_status}
    n_each = len(PART1 + [q["id"] for q in prepare_m2.load_questions(Q_M3)]) * REPS
    total = sum(per.get(c, 0.0) * n_each for c in CONDS)
    return {"per_run": per, "runs_per_cond": n_each, "estimate_usd": round(total, 4)}


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--fake", action="store_true", help="가짜 클라이언트(기본)")
    ap.add_argument("--live", action="store_true", help=f"실제 API. 환경 변수 {LIVE_ENV}=1도 있어야 함")
    ap.add_argument("--make-order", action="store_true")
    ap.add_argument("--only", nargs="+", help="실행 id 목록(예: N14-A-1)")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--pilot", action="store_true", help="N11 A·B 한 번씩(results/m3/pilot/, 본 측정에 넣지 않음)")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--results", type=Path, default=RESULTS)
    args = ap.parse_args(argv)
    if args.fake and args.live:
        ap.error("--fake와 --live는 함께 쓸 수 없습니다")
    if args.make_order:
        if ORDER.is_file():
            print(f"이미 있습니다(그대로 둠): {ORDER}")
        else:
            _write(ORDER, json.dumps(make_order(), ensure_ascii=False, indent=1) + "\n")
            print(f"썼습니다: {ORDER}")
        return 0
    client = make_client(args.live)  # --live인데 환경 변수가 없으면 여기서 멈춘다
    kind = "live" if args.live else "fake"
    if args.pilot:
        runs, runs_dir = pilot_runs(), args.results / "pilot" / "runs"
    else:
        if not ORDER.is_file():
            _write(ORDER, json.dumps(make_order(), ensure_ascii=False, indent=1) + "\n")
        runs, runs_dir = load_order(), args.results / "runs"
    if args.only:
        runs = [r for r in runs if r["run_id"] in set(args.only)]
    if args.limit:
        runs = runs[: args.limit]
    done = run_all(client, runs, runs_dir, client_kind=kind, workers=args.workers)
    print(f"끝: {len(done)}개 실행, 합계 ${sum(s['cost_usd'] for s in done):.4f}")
    if args.pilot and done:
        est = estimate_full(done)
        print(f"파일럿 한 번 비용: {est['per_run']}")
        print(f"370번 어림 비용(조건별 {est['runs_per_cond']}번씩): ${est['estimate_usd']:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
