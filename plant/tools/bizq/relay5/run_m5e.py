"""조건 E의 API 실행기(설계 AI 37, 2·6절). 36번 `relay4/run_m4.py`의 A2 경로를 그대로 쓴다(relay4는 불러 쓰기만 한다).

E = A2(같은 프롬프트·도구 여섯·답 형식 규칙·검토 단계) + 첫 user 메시지의 질문 뒤에 "참고: 업무 온톨로지에서 찾은 내용" 구역.
구역은 질문 글로 조각을 하이브리드 검색한 상위 k개(settings.json). 검색은 실행당 한 번이고 모델이 다시 검색하지 않는다.
목차·concept 도구·온톨로지 검사는 없다. 그 밖은 A2와 바이트까지 같다(시스템 글·도구·요청 인자·이후 메시지 모두 `run_m4.run_one` 그대로).

- 실행 단위 = (질문, E, 반복 1~5). 92문항 x 5 = 460번. 순서는 relay4/order_m4.json에서 A2 실행만 골라 E로 바꾼 것(order_m5e.json).
- 임베딩 서버가 꺼져 있으면(질문 벡터를 못 만들면) 아무 실행도 시작하지 않는다. 조용히 글자 검색으로 떨어지지 않는다.
- 실제 호출 안전장치: 기본은 가짜 클라이언트. 실제는 `--live`와 환경 변수 BIZQ37_ALLOW_LIVE=1이 둘 다 있어야만 만든다.

    uv run python relay5/run_m5e.py --make-order
    uv run python relay5/run_m5e.py --fake [--pilot] [--parts 1,2,3] [--only ID ...] [--limit N] [--workers N]
    BIZQ37_ALLOW_LIVE=1 uv run python relay5/run_m5e.py --live --pilot
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import threading
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
sys.path.insert(0, str(BIZQ))
sys.path.insert(0, str(HERE))
sys.path.append(str(BIZQ / "relay4"))
sys.path.append(str(BIZQ / "relay3"))

import retrieve  # noqa: E402
import rule_map  # noqa: E402
import run_m4  # noqa: E402

run_m3 = run_m4.run_m3
LiveNotAllowed = run_m4.LiveNotAllowed
ORDER = HERE / "order_m5e.json"
ORDER_M4 = BIZQ / "relay4" / "order_m4.json"
RESULTS = BIZQ / "results" / "m5e"
PILOT_ID = run_m4.PILOT_ID
LIVE_ENV = "BIZQ37_ALLOW_LIVE"
COND = "E"
REPS = run_m4.REPS
CHARS_PER_TOKEN = 2  # 붙인 글의 토큰 어림: 글자 수 / 2 (한글·코드 섞인 글의 거친 값. 실제 토큰은 api.jsonl의 usage)

SECTION_TITLE = "참고: 업무 온톨로지에서 찾은 내용"
SECTION_INTRO = "아래는 질문으로 업무 온톨로지를 검색해 찾은 조각입니다. 질문과 상관없는 조각이 섞여 있을 수 있으니 필요한 것만 쓰십시오."


class ServerDown(SystemExit):
    pass


# ───────────── 구역 ─────────────

def build_section(chunk_texts: list[str]) -> str:
    parts = [f"## {SECTION_TITLE}", "", SECTION_INTRO]
    for i, t in enumerate(chunk_texts, 1):
        parts += ["", f"[조각 {i}]", t.rstrip()]
    return "\n".join(parts) + "\n"


def first_message(question: str, chunk_texts: list[str]) -> str:
    """A2의 첫 메시지(질문 그대로) + 빈 줄 + 구역."""
    return question + "\n\n" + build_section(chunk_texts)


def est_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


# ───────────── 질문·검색 ─────────────

def load_questions() -> dict[str, dict]:
    """id -> {question, part, rule(없으면 None), kind(없으면 None)}."""
    out = {}
    for part, path in ((3, run_m4.Q_M2), (1, run_m4.Q_M3), (2, run_m4.Q_M4)):
        if not path.is_file():
            continue
        with open(path, "rb") as f:
            for q in tomllib.load(f)["question"]:
                out[q["id"]] = {"question": q["question"], "part": part, "rule": q.get("rule"), "kind": q.get("kind")}
    return out


def make_order(order_m4: Path = ORDER_M4) -> dict:
    """order_m4.json의 A2 실행만 골라 E로 바꾼다(같은 상대 순서, seq는 1부터 다시)."""
    src = json.loads(order_m4.read_text(encoding="utf-8"))
    a2 = [r for r in src["runs"] if r["cond"] == "A2"]
    runs = [{"seq": i + 1, "run_id": f"{r['id']}-{COND}-{r['rep']}", "id": r["id"], "cond": COND, "rep": r["rep"], "from_run_id": r["run_id"]}
            for i, r in enumerate(a2)]
    return {"seed": src["seed"], "parts": src["parts"], "from": "relay4/order_m4.json(A2 실행만)", "runs": runs}


def load_order(path: Path = ORDER) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["runs"]


def pilot_runs() -> list[dict]:
    return [{"seq": 1, "run_id": f"{PILOT_ID}-{COND}-1", "id": PILOT_ID, "cond": COND, "rep": 1}]


class Retrieval:
    """질문별 검색 결과(실행마다 같다)를 한 번만 계산해 둔다."""

    def __init__(self, retriever: retrieve.Retriever, settings: dict, rules: dict | None = None, chunks: list[dict] | None = None):
        self.retriever, self.k, self.w_vec = retriever, settings["k"], settings["w_vec"]
        self.rules = rule_map.load() if rules is None else rules
        self.by_id = {c["id"]: c for c in (chunks if chunks is not None else retriever.chunks)}
        self.cache: dict[str, dict] = {}

    def for_question(self, qid: str, q: dict) -> dict:
        if qid not in self.cache:
            hits = self.retriever.search(q["question"], self.k)
            ids = [h["id"] for h in hits]
            texts = [self.by_id[i]["text"] for i in ids]
            gold = sorted(self.rules[q["rule"]]["chunk_ids"]) if q.get("rule") in self.rules else None
            self.cache[qid] = {"question_id": qid, "mode": self.retriever.mode, "k": self.k, "w_vec": self.w_vec, "chunk_ids": ids,
                               "scores": [h["score"] for h in hits], "est_tokens": est_tokens(build_section(texts)),
                               "chars": len(build_section(texts)), "texts": texts,
                               "rule": q.get("rule"), "gold_chunk_ids": gold,
                               "gold_in_top_k": (bool(set(gold) & set(ids)) if gold is not None else None)}
        return self.cache[qid]


def make_retrieval(embed_fn=None, url: str = retrieve.DEFAULT_URL, settings_path: Path = retrieve.SETTINGS) -> Retrieval:
    """settings.json과 조각 벡터로 하이브리드 검색기를 만든다. 서버가 꺼져 있으면 ServerDown(실행을 시작하지 않는다)."""
    settings = retrieve.load_settings(settings_path)
    chunks = retrieve.load_chunks()
    try:
        vectors = retrieve.load_vectors(chunks)
        embed_query = retrieve.make_query_embedder(url, embed_fn)
        embed_query("연결 확인")  # 서버가 꺼져 있으면 여기서 멈춘다(실행 전에)
    except retrieve.VectorError as ex:
        raise ServerDown(f"임베딩 서버를 쓸 수 없어 실행을 시작하지 않습니다(글자 검색으로 대신하지 않습니다): {ex}") from ex
    return Retrieval(retrieve.Retriever(chunks, vectors, embed_query, "hybrid", settings["w_vec"]), settings, chunks=chunks)


# ───────────── 클라이언트 ─────────────

def make_client(live: bool, env=None):
    env = os.environ if env is None else env
    if not live:
        return run_m3.FakeClient()
    if env.get(LIVE_ENV) != "1":
        raise LiveNotAllowed(f"실제 API는 --live와 환경 변수 {LIVE_ENV}=1이 둘 다 있어야 부릅니다. 멈춥니다.")
    import anthropic
    return anthropic.Anthropic()


# ───────────── 한 실행 ─────────────

def run_e(client, run: dict, question: str, info: dict, system: str, run_dir: Path, db_dir: Path | None = None, client_kind: str = "fake") -> dict:
    """A2의 run_one에 첫 메시지만 바꿔 넣는다. 끝난 표시(status.json)는 실행 뒤에 조건 E로 고쳐 쓴다."""
    run_dir.mkdir(parents=True, exist_ok=True)
    rec = {k: v for k, v in info.items() if k != "texts"}
    run_m3._write(run_dir / "retrieved.json", json.dumps(rec, ensure_ascii=False, indent=1) + "\n")
    a2_run = {**run, "cond": "A2"}
    run_m4.run_one(client, a2_run, first_message(question, info["texts"]), system, run_dir, db_dir, client_kind)
    st = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
    st.update({"cond": COND, "chunk_ids": info["chunk_ids"], "section_est_tokens": info["est_tokens"], "gold_in_top_k": info["gold_in_top_k"]})
    run_m3._write(run_dir / "status.json", json.dumps(st, ensure_ascii=False) + "\n")
    return st


def run_all(client, runs: list[dict], runs_dir: Path, retrieval: Retrieval, db_dir: Path | None = None, client_kind: str = "fake",
            workers: int = 1, log=print) -> list[dict]:
    qs = load_questions()
    system = run_m4.build_system("A2")
    todo = [r for r in runs if not run_m4.is_done(runs_dir / r["run_id"])]
    log(f"실행 {len(runs)}개 중 이미 끝난 {len(runs) - len(todo)}개를 건너뛰고 {len(todo)}개를 돌립니다.")
    for r in todo:  # 검색을 모두 미리 해 둔다: 서버 문제가 실행 도중이 아니라 시작 전에 드러난다
        retrieval.for_question(r["id"], qs[r["id"]])
    out: list[dict] = []
    lock = threading.Lock()

    def one(r):
        d = runs_dir / r["run_id"]
        run_m4.prepare_dir(d)
        st = run_e(client, r, qs[r["id"]]["question"], retrieval.for_question(r["id"], qs[r["id"]]), system, d, db_dir, client_kind)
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


def main(argv: list[str] | None = None, retrieval: Retrieval | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--fake", action="store_true", help="가짜 클라이언트(기본)")
    ap.add_argument("--live", action="store_true", help=f"실제 API. 환경 변수 {LIVE_ENV}=1도 있어야 함")
    ap.add_argument("--make-order", action="store_true")
    ap.add_argument("--only", nargs="+", help="실행 id 목록(예: N14-E-1)")
    ap.add_argument("--parts", default="1,2,3")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--pilot", action="store_true", help="N11 E 한 번(results/m5e/pilot/)")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--results", type=Path, default=RESULTS)
    ap.add_argument("--order", type=Path, default=ORDER)
    ap.add_argument("--url", default=retrieve.DEFAULT_URL)
    args = ap.parse_args(argv)
    if args.fake and args.live:
        ap.error("--fake와 --live는 함께 쓸 수 없습니다")
    if args.make_order:
        if args.order.is_file():
            print(f"이미 있습니다(그대로 둠): {args.order}")
            return 0
        if not ORDER_M4.is_file():
            print(f"A2 순서 파일이 없습니다: {ORDER_M4}")
            return 1
        run_m3._write(args.order, json.dumps(make_order(), ensure_ascii=False, indent=1) + "\n")
        print(f"썼습니다: {args.order}")
        return 0
    client = make_client(args.live)  # --live인데 환경 변수가 없으면 여기서 멈춘다
    kind = "live" if args.live else "fake"
    if args.pilot:
        runs, runs_dir = pilot_runs(), args.results / "pilot" / "runs"
    else:
        if not args.order.is_file():
            print(f"순서 파일이 없습니다: {args.order}. --make-order로 만드십시오.")
            return 1
        pi = run_m4.part_ids()
        keep = {q for p in (int(x) for x in args.parts.split(",") if x.strip()) for q in pi[p]}
        runs, runs_dir = [r for r in load_order(args.order) if r["id"] in keep], args.results / "runs"
    if args.only:
        runs = [r for r in runs if r["run_id"] in set(args.only)]
    if args.limit:
        runs = runs[: args.limit]
    if retrieval is None:
        retrieval = make_retrieval(url=args.url)  # 서버가 없으면 여기서 ServerDown
    done = run_all(client, runs, runs_dir, retrieval, client_kind=kind, workers=args.workers)
    print(f"끝: {len(done)}개 실행, 합계 ${sum(s['cost_usd'] for s in done):.4f}")
    if args.pilot and done:
        n = sum(len(v) for v in run_m4.part_ids().values())
        per = done[0]["cost_usd"]
        print(f"파일럿 한 번 비용: {per:.4f}. 전체 어림(E {n * REPS}번): ${per * n * REPS:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
