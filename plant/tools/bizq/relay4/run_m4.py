"""4차 측정(m4, 설계 AI 36)의 API 실행기. 35번 relay3/run_m3.py를 넓힌 것이다(relay3는 고치지 않고 불러 쓴다).

- 실행 단위 = (질문, 조건 A2|D, 반복 1~5). 1부 m3 24 + 2부 m4 24 + 3부 m2 44 = 92문항 x 2 x 5 = 920번.
- A2 = 온톨로지 없음 + 답 형식 규칙 두 줄 + 검토 단계 한 번. D = A2 + 온톨로지 목차 + 조회 도구 둘 + 검토 메시지에 온톨로지 검사 결과.
- 도구 여섯 개의 동작·출력·조회 상한·거절 문구는 ask.py 그대로(relay3와 같은 방법으로 위임한다).
- 검토 단계: `answer_sql`이 처음 성공한 뒤 모델 차례가 끝나면(end_turn) 실행기가 검토 메시지를 user로 한 번 보낸다.
  모델이 end_turn하지 않고 도구를 계속 부르면, 그다음 도구 결과 메시지에 검토 글을 함께 싣는다. 검토는 실행당 한 번이다.
  첫 답은 answer_first.json, 최종 답은 answer.json, D의 검사 알림은 onto_check.json.

실제 호출 안전장치: 기본은 가짜 클라이언트(--fake). 실제는 `--live`와 환경 변수 BIZQ36_ALLOW_LIVE=1이 둘 다 있어야만 만든다.

    uv run python relay4/run_m4.py --make-order                 # order_m4.json (m4 질문이 있어야 한다. 이미 있으면 그대로 둠)
    uv run python relay4/run_m4.py --fake [--parts 1,2,3] [--only ID ...] [--limit N] [--workers N]
    uv run python relay4/run_m4.py --fake --pilot               # N11 A2·D 한 번씩, results/m4/pilot/
    uv run python relay4/run_m4.py --fake --dev                 # 1부 m3를 A2·D 한 번씩, results/m4/dev/ (판정에 안 씀)
    BIZQ36_ALLOW_LIVE=1 uv run python relay4/run_m4.py --live ...
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
sys.path.insert(0, str(BIZQ))
sys.path.append(str(HERE))
sys.path.append(str(BIZQ / "relay3"))

import onto  # noqa: E402
import onto_check  # noqa: E402
import run_m3  # noqa: E402

prepare_m2 = run_m3.prepare_m2
FakeClient, _Obj, AskTool, jsonable, _get, _write, cost_usd = (
    run_m3.FakeClient, run_m3._Obj, run_m3.AskTool, run_m3.jsonable, run_m3._get, run_m3._write, run_m3.cost_usd)
LiveNotAllowed = run_m3.LiveNotAllowed

PROMPTS = {"A2": HERE / "prompt_a2.md", "D": HERE / "prompt_d.md"}
ORDER = HERE / "order_m4.json"
RESULTS = BIZQ / "results" / "m4"
Q_M2 = BIZQ / "questions" / "m2" / "questions.toml"
Q_M3 = BIZQ / "questions" / "m3" / "questions.toml"
Q_M4 = BIZQ / "questions" / "m4" / "questions.toml"
PILOT_ID = "N11"
SEED = 2026122136
REPS = 5
CONDS = ("A2", "D")

MODEL = run_m3.MODEL
MAX_TOKENS = run_m3.MAX_TOKENS
MAX_REQUESTS = run_m3.MAX_REQUESTS
LIMIT_LOOK = 40
LIVE_ENV = "BIZQ36_ALLOW_LIVE"
LOOK_CMDS = ("tables", "describe", "sample", "concept_search", "concept_get")

REVIEW_MSG = ("제출한 SQL과 그 결과를 질문과 대조해 한 번 검토하십시오. 고칠 곳이 있으면 `answer_sql`로 다시 내고, 없으면 끝내십시오.")

CONCEPT_TOOLS = [
    {"name": "concept_search", "description": "낱말로 온톨로지의 개념(클래스)과 업무 정의를 찾아 이름·id·한 줄 설명을 최대 5개 보여 줍니다. 한글 이름, 영문 id, 테이블 이름의 일부로 찾습니다.",
     "input_schema": {"type": "object", "properties": {"text": {"type": "string", "description": "찾을 낱말"}}, "required": ["text"], "additionalProperties": False}},
    {"name": "concept_get", "description": "개념(클래스) 또는 업무 정의 하나의 조각을 보여 줍니다: 대응 테이블·컬럼, 업무 번호, 이어지는 길, 그 개념에 걸린 업무 정의와 코드 이름.",
     "input_schema": {"type": "object", "properties": {"id": {"type": "string", "description": "목차의 id(예: WeldJoint)"}}, "required": ["id"], "additionalProperties": False}},
]
TOOLS_A2 = run_m3.TOOLS
TOOLS_D = run_m3.TOOLS + CONCEPT_TOOLS


def tools_for(cond: str) -> list[dict]:
    return TOOLS_D if cond == "D" else TOOLS_A2


# ───────────── 프롬프트 ─────────────

@lru_cache(maxsize=None)
def build_system(cond: str) -> str:
    """프롬프트 + 35번 A와 같은 context(같은 함수). D는 뒤에 온톨로지 목차가 더 붙는다."""
    text = PROMPTS[cond].read_text(encoding="utf-8").rstrip("\n") + "\n\n" + run_m3.build_context_api("A")
    if cond == "D":
        text = text.rstrip("\n") + "\n\n" + onto.build_index()
    return text


# ───────────── 질문·순서 ─────────────

def _load_q(path: Path) -> list[dict]:
    return prepare_m2.load_questions(path) if path.is_file() else []


def part_ids() -> dict[int, list[str]]:
    return {1: [q["id"] for q in _load_q(Q_M3)], 2: [q["id"] for q in _load_q(Q_M4)], 3: [q["id"] for q in _load_q(Q_M2)]}


def load_all_questions() -> dict[str, dict]:
    out = {}
    for part, path in ((3, Q_M2), (1, Q_M3), (2, Q_M4)):
        for q in _load_q(path):
            out[q["id"]] = {"question": q["question"], "part": part}
    return out


def make_order(parts: tuple[int, ...] = (1, 2, 3)) -> dict:
    pi = part_ids()
    ids = [q for p in sorted(parts) for q in pi[p]]
    runs = [(q, c, r) for q in ids for c in CONDS for r in range(1, REPS + 1)]
    random.Random(SEED).shuffle(runs)
    return {"seed": SEED, "parts": sorted(parts),
            "runs": [{"seq": i + 1, "run_id": f"{q}-{c}-{r}", "id": q, "cond": c, "rep": r} for i, (q, c, r) in enumerate(runs)]}


def load_order(path: Path = ORDER) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["runs"]


def pilot_runs() -> list[dict]:
    return [{"seq": i + 1, "run_id": f"{PILOT_ID}-{c}-1", "id": PILOT_ID, "cond": c, "rep": 1} for i, c in enumerate(CONDS)]


def dev_runs() -> list[dict]:
    ids = part_ids()[1]
    return [{"seq": i + 1, "run_id": f"{q}-{c}-1", "id": q, "cond": c, "rep": 1}
            for i, (q, c) in enumerate((q, c) for q in ids for c in CONDS)]


# ───────────── 클라이언트 ─────────────

class FakeClient4(FakeClient):
    """D 조건이면 기본 대본에 조회 도구 호출을 한 번 넣는다(전체 가짜 실행에서 도구 경로를 지나가게 하려고)."""

    def _default(self, n, kw):
        if "concept_get" in [t["name"] for t in kw["tools"]] and n == 1:
            usage = _Obj(input_tokens=120, output_tokens=100, cache_creation_input_tokens=0, cache_read_input_tokens=6000)
            blocks = [_Obj(id="tu_c1", type="tool_use", name="concept_search", input={"text": "용접부"}),
                      _Obj(id="tu_c2", type="tool_use", name="concept_get", input={"id": "WeldJoint"})]
            return _Obj(content=blocks, stop_reason="tool_use", usage=usage)
        return super()._default(n, kw)


def make_client(live: bool, env=None):
    env = os.environ if env is None else env
    if not live:
        return FakeClient4()
    if env.get(LIVE_ENV) != "1":
        raise LiveNotAllowed(f"실제 API는 --live와 환경 변수 {LIVE_ENV}=1이 둘 다 있어야 부릅니다. 멈춥니다.")
    import anthropic
    return anthropic.Anthropic()


def request_params(system: str, messages: list, cond: str) -> dict:
    return dict(model=MODEL, max_tokens=MAX_TOKENS, system=system, tools=tools_for(cond), messages=messages,
                thinking={"type": "adaptive"}, output_config={"effort": "medium"}, cache_control={"type": "ephemeral"})


# ───────────── 조회 도구(D) ─────────────

class ConceptTool:
    """concept_search·concept_get. 기록은 ask.py와 같은 꼴로 log.jsonl에 덧붙인다."""

    def __init__(self, run_dir: Path):
        self.log = run_dir / "log.jsonl"

    def _past(self) -> list[dict]:
        if not self.log.is_file():
            return []
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines() if x.strip()]

    def looks_used(self) -> int:
        return sum(1 for p in self._past() if not p["refused"] and p["cmd"] in LOOK_CMDS)

    def _write(self, cmd, args, ok, error=None, rows=None, refused=False):
        rec = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "cmd": cmd, "args": args, "ok": ok, "error": error, "rows": rows, "refused": refused}
        with self.log.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")

    def refuse(self, cmd: str, args: list) -> tuple[str, bool]:
        msg = f"tables·describe·sample·concept_search·concept_get은 합쳐 {LIMIT_LOOK}번까지입니다. 더 부를 수 없습니다."
        self._write(cmd, args, False, error=msg, refused=True)
        return json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=1), True

    def call(self, name: str, inp: dict) -> tuple[str, bool]:
        if name == "concept_search":
            args = [inp["text"]]
            res = onto.search(inp["text"])
            text = onto.render_search(inp["text"])
            self._write(name, args, True, rows=len(res))
            return text, False
        args = [inp["id"]]
        frag = onto.get(inp["id"])
        if frag is None:
            msg = f"id '{inp['id']}'에 맞는 개념이 없습니다. 목차의 id를 쓰거나 concept_search로 찾으십시오."
            self._write(name, args, False, error=msg)
            return msg, True
        self._write(name, args, True, rows=1)
        return frag, False


def concept_input_ok(name: str, inp) -> bool:
    key = "text" if name == "concept_search" else "id"
    return isinstance(inp, dict) and set(inp) == {key} and isinstance(inp[key], str)


# ───────────── 한 실행 ─────────────

def _answer(run_dir: Path) -> dict | None:
    p = run_dir / "answer.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def run_one(client, run: dict, question: str, system: str, run_dir: Path, db_dir: Path | None = None,
            client_kind: str = "fake") -> dict:
    run_dir.mkdir(parents=True, exist_ok=True)
    cond = run["cond"]
    ask = AskTool(run_dir, run["id"], db_dir)
    concept = ConceptTool(run_dir) if cond == "D" else None
    messages: list = [{"role": "user", "content": question}]
    api_log: list[dict] = []
    status, total_cost, t_start = None, 0.0, time.monotonic()
    tool_calls = 0
    first_saved, answer_turn, review_sent, check_alerts = False, None, False, None

    def review_text() -> str:
        nonlocal check_alerts
        text = REVIEW_MSG
        if cond == "D":
            ans = _answer(run_dir) or {}
            sql = ans.get("final_sql") or ""
            try:
                check_alerts = onto_check.check(sql)
                err = None
            except Exception as e:  # 검사가 깨져도 실행은 계속한다
                check_alerts, err = [], f"{type(e).__name__}: {e}"
            shown = onto_check.format_alerts(check_alerts)
            _write(run_dir / "onto_check.json", json.dumps({"sql": sql, "alerts": check_alerts, "shown": shown, "error": err},
                                                           ensure_ascii=False, indent=1) + "\n")
            text = text + "\n\n" + shown
        return text

    def has_sql_answer() -> bool:
        a = _answer(run_dir)
        return bool(a and a.get("final_sql"))

    try:
        while True:
            if len(api_log) >= MAX_REQUESTS:
                status = "중단"
                break
            t0 = time.monotonic()
            try:
                resp = client.messages.create(**request_params(system, messages, cond))
            except Exception as e:  # 실행을 끝난 것으로 적지 않는다(status.json 없음 → 이어 돌릴 때 다시 한다)
                api_log.append({"n": len(api_log) + 1, "error": f"{type(e).__name__}: {e}"})
                raise
            usage = jsonable(resp.usage)
            c = cost_usd(usage)
            total_cost += c
            turn = len(api_log) + 1
            api_log.append({"n": turn, "seconds": round(time.monotonic() - t0, 3), "stop_reason": resp.stop_reason,
                            "usage": usage, "cost_usd": round(c, 6)})
            messages.append({"role": "assistant", "content": resp.content})
            uses = [b for b in resp.content if _get(b, "type") == "tool_use"]
            if resp.stop_reason in ("refusal", "max_tokens"):
                status = resp.stop_reason
                break
            if resp.stop_reason != "tool_use" or not uses:
                if resp.stop_reason == "end_turn" and first_saved and not review_sent and has_sql_answer():
                    review_sent = True
                    messages.append({"role": "user", "content": review_text()})
                    continue
                status = "end_turn" if resp.stop_reason == "end_turn" else str(resp.stop_reason)
                break
            results = []
            for b in uses:
                name, inp = _get(b, "name"), _get(b, "input")
                is_err = False
                if cond == "D" and name in ("concept_search", "concept_get"):
                    if not concept_input_ok(name, inp):
                        text, is_err = f"도구 입력이 맞지 않습니다: {name} {json.dumps(jsonable(inp), ensure_ascii=False)}", True
                    elif concept.looks_used() >= LIMIT_LOOK:
                        text, is_err = concept.refuse(name, [inp.get("text", inp.get("id"))])
                    else:
                        tool_calls += 1
                        text, is_err = concept.call(name, inp)
                else:
                    argv = run_m3.to_argv(name, inp)
                    if argv is None:
                        text, is_err = f"도구 입력이 맞지 않습니다: {name} {json.dumps(jsonable(inp), ensure_ascii=False)}", True
                    elif cond == "D" and name in ("tables", "describe", "sample") and concept.looks_used() >= LIMIT_LOOK:
                        text, is_err = concept.refuse(argv[0], argv[1:])
                    else:
                        tool_calls += 1
                        text, rc = ask.call(argv)
                        is_err = rc != 0
                        if name == "answer_sql" and rc == 0 and not first_saved:
                            first_saved, answer_turn = True, turn
                            shutil.copyfile(run_dir / "answer.json", run_dir / "answer_first.json")
                r = {"type": "tool_result", "tool_use_id": _get(b, "id"), "content": text}
                if is_err:
                    r["is_error"] = True
                results.append(r)
            content = results
            if first_saved and not review_sent and answer_turn < turn and has_sql_answer():
                review_sent = True  # 모델이 end_turn하지 않고 도구를 이어 부른 경우: 도구 결과 뒤에 검토 글을 함께 싣는다
                content = results + [{"type": "text", "text": review_text()}]
            messages.append({"role": "user", "content": content})
    finally:
        _write(run_dir / "api.jsonl", "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in api_log))
        _write(run_dir / "transcript.json", json.dumps(
            {"run_id": run["run_id"], "model": MODEL, "cond": cond, "system_sha256": hashlib.sha256(system.encode("utf-8")).hexdigest(),
             "messages": jsonable(messages)}, ensure_ascii=False, indent=1) + "\n")
    st = {"run_id": run["run_id"], "id": run["id"], "cond": cond, "rep": run["rep"], "status": status, "client": client_kind,
          "requests": len(api_log), "tool_calls": tool_calls, "seconds": round(time.monotonic() - t_start, 3),
          "cost_usd": round(total_cost, 6), "answered": (run_dir / "answer.json").is_file(),
          "first_answered": (run_dir / "answer_first.json").is_file(), "review_sent": review_sent,
          "alerts": None if check_alerts is None else len(check_alerts)}
    _write(run_dir / "status.json", json.dumps(st, ensure_ascii=False) + "\n")
    return st


def is_done(run_dir: Path) -> bool:
    return (run_dir / "status.json").is_file()


def prepare_dir(run_dir: Path) -> None:
    if run_dir.is_dir() and not is_done(run_dir):
        for f in run_dir.iterdir():
            f.unlink()


def run_all(client, runs: list[dict], runs_dir: Path, db_dir: Path | None = None, client_kind: str = "fake",
            workers: int = 1, log=print) -> list[dict]:
    qs = load_all_questions()
    systems = {c: build_system(c) for c in CONDS}
    todo = [r for r in runs if not is_done(runs_dir / r["run_id"])]
    log(f"실행 {len(runs)}개 중 이미 끝난 {len(runs) - len(todo)}개를 건너뛰고 {len(todo)}개를 돌립니다.")
    out: list[dict] = []
    lock = threading.Lock()

    def one(r):
        d = runs_dir / r["run_id"]
        prepare_dir(d)
        st = run_one(client, r, qs[r["id"]]["question"], systems[r["cond"]], d, db_dir, client_kind)
        with lock:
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


def estimate_full(pilot_status: list[dict], n_questions: int | None = None) -> dict:
    per = {s["cond"]: s["cost_usd"] for s in pilot_status}
    n = n_questions if n_questions is not None else sum(len(v) for v in part_ids().values())
    n_each = n * REPS
    return {"per_run": per, "runs_per_cond": n_each, "estimate_usd": round(sum(per.get(c, 0.0) * n_each for c in CONDS), 4)}


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--fake", action="store_true", help="가짜 클라이언트(기본)")
    ap.add_argument("--live", action="store_true", help=f"실제 API. 환경 변수 {LIVE_ENV}=1도 있어야 함")
    ap.add_argument("--make-order", action="store_true")
    ap.add_argument("--only", nargs="+", help="실행 id 목록(예: N14-A2-1)")
    ap.add_argument("--parts", default="1,2,3", help="돌릴 부(쉼표로 구분)")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--pilot", action="store_true", help="N11 A2·D 한 번씩(results/m4/pilot/)")
    ap.add_argument("--dev", action="store_true", help="1부 m3를 A2·D 한 번씩(results/m4/dev/, 판정에 쓰지 않음)")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--results", type=Path, default=RESULTS)
    ap.add_argument("--order", type=Path, default=ORDER)
    args = ap.parse_args(argv)
    if args.fake and args.live:
        ap.error("--fake와 --live는 함께 쓸 수 없습니다")
    parts = tuple(int(x) for x in args.parts.split(",") if x.strip())
    if args.make_order:
        if args.order.is_file():
            print(f"이미 있습니다(그대로 둠): {args.order}")
            return 0
        if not part_ids()[2]:
            print("m4 질문(questions/m4/questions.toml)이 아직 없어 순서를 만들지 않습니다. m4를 고정한 뒤에 만드십시오.")
            return 1
        _write(args.order, json.dumps(make_order(), ensure_ascii=False, indent=1) + "\n")
        print(f"썼습니다: {args.order}")
        return 0
    client = make_client(args.live)  # --live인데 환경 변수가 없으면 여기서 멈춘다
    kind = "live" if args.live else "fake"
    if args.pilot:
        runs, runs_dir = pilot_runs(), args.results / "pilot" / "runs"
    elif args.dev:
        runs, runs_dir = dev_runs(), args.results / "dev" / "runs"
    else:
        if not args.order.is_file():
            print(f"순서 파일이 없습니다: {args.order}. --make-order로 만드십시오(m4 질문이 있어야 합니다).")
            return 1
        pi = part_ids()
        keep = {q for p in parts for q in pi[p]}
        runs, runs_dir = [r for r in load_order(args.order) if r["id"] in keep], args.results / "runs"
    if args.only:
        runs = [r for r in runs if r["run_id"] in set(args.only)]
    if args.limit:
        runs = runs[: args.limit]
    done = run_all(client, runs, runs_dir, client_kind=kind, workers=args.workers)
    print(f"끝: {len(done)}개 실행, 합계 ${sum(s['cost_usd'] for s in done):.4f}")
    if args.pilot and done:
        est = estimate_full(done)
        print(f"파일럿 한 번 비용: {est['per_run']}")
        print(f"전체 어림 비용(조건별 {est['runs_per_cond']}번씩): ${est['estimate_usd']:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
