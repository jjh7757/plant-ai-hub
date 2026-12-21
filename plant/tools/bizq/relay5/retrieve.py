"""조각 검색: 글자(BM25), 뜻(임베딩 코사인), 하이브리드(RRF)(설계 AI 37, 4절). 표준 라이브러리만 쓴다.

출처: plant/tools/kb/plantkb/ 의 search.py(BM25 계산, k1=1.2 b=0.75), vector.py(임베딩 서버 호출·정규화·`query: `/`passage: `),
hybrid.py(RRF 합치기: `1/(rrf_k+순위)`, 뜻 쪽에 `w_vec`). kb는 다른 uv 프로젝트라 불러 쓰지 않고 필요한 계산만 옮겼다.
kb와 다른 점: 한글 토큰(공백 낱말 + 글자 2-gram), '답 없음' 문턱과 번호 정확 일치 보너스가 없다(질문마다 늘 상위 k개를 돌려준다).

    uv run python relay5/retrieve.py embed [--url http://127.0.0.1:8620/v1]   # 조각 벡터를 만든다(서버가 있어야 함. 없으면 아무것도 쓰지 않고 멈춘다)
    uv run python relay5/retrieve.py search "질문" [--mode text|vector|hybrid] [--k 6] [--w-vec 1]

벡터는 vectors.bin(float32 연속)과 vectors.json(조각 id 순서, 차원, chunks.json 해시)이다. 해시가 다르면 불러오지 않는다.
검색어는 회사 밖으로 나가지 않는다: 임베딩 서버 주소는 루프백 숫자 주소(127.x, ::1)만 받는다.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import ipaddress
import json
import math
import re
import sys
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHUNKS = HERE / "chunks.json"
VEC_JSON = HERE / "vectors.json"
VEC_BIN = HERE / "vectors.bin"
SETTINGS = HERE / "settings.json"

DEFAULT_URL = "http://127.0.0.1:8620/v1"
MODEL_ALIAS = "multilingual-e5-small"
MAX_QUERY_CHARS = 1000
EMBED_CHARS = 800  # 조각 글 앞 800자만 임베딩에 보낸다. e5-small은 512토큰이 한도라 1500·1000자는 서버가 거절했다(37번 10절). 검색에 쓰는 조각 글은 그대로
BATCH = 16
MODES = ("text", "vector", "hybrid")
RRF_K = 60
CANDIDATES = 50
K1, B = 1.2, 0.75


class VectorError(Exception):
    pass


# ───────────── 조각·해시 ─────────────

def load_chunks(path: Path = CHUNKS) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["chunks"]


def chunks_hash(path: Path = CHUNKS) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def load_settings(path: Path = SETTINGS) -> dict:
    if not path.is_file():
        raise FileNotFoundError(f"설정 파일이 없습니다: {path} (eval_retrieval.py --split m3 --grid로 정합니다)")
    return json.loads(path.read_text(encoding="utf-8"))


# ───────────── 글자 검색(BM25) ─────────────

_TOKEN = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*|[가-힣]+")
STOPWORDS = frozenset("a an the and or of to in on at for from by with as is are was were be been it its this that not no if then than so".split())


def tokenize(text: str) -> list[str]:
    """소문자 영문·숫자 낱말(밑줄로 이은 것은 통째로, 그리고 밑줄 조각도), 한글 낱말은 통째로와 글자 2-gram."""
    out: list[str] = []
    for tok in _TOKEN.findall(text.lower()):
        if "가" <= tok[0] <= "힣":
            out.append(tok)
            if len(tok) >= 3:  # 두 글자 낱말은 낱말이 곧 2-gram이다
                out.extend(tok[i:i + 2] for i in range(len(tok) - 1))
            continue
        if tok in STOPWORDS:
            continue
        out.append(tok)
        if "_" in tok:
            out.extend(p for p in tok.split("_") if p and p not in STOPWORDS)
    return out


class BM25:
    """kb `search.Index.search`와 같은 식. 문서 길이는 토큰 수."""

    def __init__(self, chunks: list[dict]):
        self.chunks = chunks
        self.lens: list[int] = []
        self.post: dict[str, list[tuple[int, int]]] = {}
        for i, c in enumerate(chunks):
            toks = tokenize(c["text"])
            self.lens.append(len(toks))
            for t, n in Counter(toks).items():
                self.post.setdefault(t, []).append((i, n))
        self.avg = (sum(self.lens) / len(self.lens)) if self.lens else 0.0

    def search(self, query: str, top_k: int) -> list[dict]:
        n = len(self.chunks)
        scores: dict[int, float] = {}
        for t in dict.fromkeys(tokenize(query)):
            plist = self.post.get(t)
            if not plist:
                continue
            idf = math.log(1 + (n - len(plist) + 0.5) / (len(plist) + 0.5))
            for i, tf in plist:
                denom = tf + K1 * (1 - B + B * self.lens[i] / self.avg)
                scores[i] = scores.get(i, 0.0) + idf * tf * (K1 + 1) / denom
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], self.chunks[kv[0]]["id"]))
        return [{"id": self.chunks[i]["id"], "score": round(s, 6)} for i, s in ranked[:top_k]]


# ───────────── 뜻 검색(임베딩) ─────────────

def check_url(url: str) -> str:
    """루프백 숫자 주소만 허용한다(도메인·사설 주소·바깥 주소는 거절)."""
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise VectorError(f"주소 형식이 맞지 않다: {url}")
    try:
        ip = ipaddress.ip_address(u.hostname)
    except ValueError:
        raise VectorError(f"숫자 IP 주소만 쓸 수 있다(도메인 거절): {u.hostname}") from None
    if not ip.is_loopback:
        raise VectorError(f"루프백 주소만 쓸 수 있다: {u.hostname}")
    return url.rstrip("/")


def normalize(v: list[float]) -> list[float]:
    n = math.sqrt(sum(a * a for a in v)) or 1.0
    return [a / n for a in v]


def embed_texts(url: str, texts: list[str], model: str = MODEL_ALIAS, timeout: float = 120) -> list[list[float]]:
    """`/v1/embeddings`로 묶음을 보내 정규화한 벡터를 입력 순서대로 돌려준다(kb vector.embed_texts와 같다)."""
    base = check_url(url)
    req = urllib.request.Request(base + "/embeddings", data=json.dumps({"input": texts, "model": model}).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "User-Agent": "bizq-relay5"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)["data"]
    except OSError as ex:
        raise VectorError(f"임베딩 서버 오류({base}): {ex}") from ex
    rows = sorted(data, key=lambda x: x["index"])
    if len(rows) != len(texts):
        raise VectorError("서버가 돌려준 벡터 수가 입력과 다르다")
    return [normalize(x["embedding"]) for x in rows]


def make_query_embedder(url: str = DEFAULT_URL, embed_fn=None):
    """질의 하나를 `query: ` 접두어로 임베딩하는 함수(같은 질의는 한 번만). embed_fn(texts)->벡터 목록으로 시험에서 바꿀 수 있다."""
    cache: dict[str, list[float]] = {}
    fn = embed_fn or (lambda texts: embed_texts(url, texts))

    def embed(q: str) -> list[float]:
        q = q[:MAX_QUERY_CHARS]
        if q not in cache:
            cache[q] = fn(["query: " + q])[0]
        return cache[q]
    return embed


def passage_text(chunk: dict) -> str:
    return "passage: " + chunk["text"][:EMBED_CHARS]


def build_vectors(chunks: list[dict], embed_fn, chunks_path: Path = CHUNKS, out_json: Path = VEC_JSON, out_bin: Path = VEC_BIN,
                  model: str = MODEL_ALIAS) -> dict:
    """모든 조각을 임베딩해 파일로 쓴다. 서버 오류가 나면 아무 파일도 쓰지 않고 VectorError를 올린다."""
    vecs: list[list[float]] = []
    for i in range(0, len(chunks), BATCH):
        vecs.extend(embed_fn([passage_text(c) for c in chunks[i:i + BATCH]]))
    dims = {len(v) for v in vecs}
    if len(dims) != 1:
        raise VectorError(f"벡터 차원이 하나로 정해지지 않는다: {dims}")
    dim = dims.pop()
    buf = array.array("f")
    for v in vecs:
        buf.extend(v)
    out_bin.write_bytes(buf.tobytes())
    meta = {"model": model, "dim": dim, "embed_chars": EMBED_CHARS, "chunks_sha256": chunks_hash(chunks_path), "ids": [c["id"] for c in chunks]}
    out_json.write_text(json.dumps(meta, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return meta


def load_vectors(chunks: list[dict], chunks_path: Path = CHUNKS, vec_json: Path = VEC_JSON, vec_bin: Path = VEC_BIN) -> dict[str, list[float]]:
    if not vec_json.is_file() or not vec_bin.is_file():
        raise VectorError(f"조각 벡터 파일이 없다({vec_json.name}, {vec_bin.name}). `retrieve.py embed`로 만든다")
    meta = json.loads(vec_json.read_text(encoding="utf-8"))
    if meta["chunks_sha256"] != chunks_hash(chunks_path):
        raise VectorError("vectors.json의 chunks 해시가 지금 chunks.json과 다르다(retrieve.py embed를 다시 돌린다)")
    if meta["ids"] != [c["id"] for c in chunks]:
        raise VectorError("vectors.json의 조각 id 순서가 chunks.json과 다르다")
    dim = meta["dim"]
    buf = array.array("f")
    buf.frombytes(vec_bin.read_bytes())
    if len(buf) != dim * len(chunks):
        raise VectorError("vectors.bin 크기가 vectors.json과 맞지 않다")
    return {c["id"]: list(buf[i * dim:(i + 1) * dim]) for i, c in enumerate(chunks)}


# ───────────── 검색기 ─────────────

class Retriever:
    """`search(query, top_k) -> [{id, score, ...}]`. mode가 text면 서버·벡터 없이 돌고, vector·hybrid는 벡터와 질의 임베딩 함수가 있어야 한다."""

    def __init__(self, chunks: list[dict], vectors: dict[str, list[float]] | None = None, embed_query=None, mode: str = "hybrid",
                 w_vec: float = 1.0, rrf_k: int = RRF_K, candidates: int = CANDIDATES):
        if mode not in MODES:
            raise ValueError(f"알 수 없는 방식: {mode}")
        if mode != "text" and (vectors is None or embed_query is None):
            raise ValueError("뜻 검색에는 조각 벡터와 질의 임베딩 함수가 있어야 한다")
        self.chunks, self.vectors, self.embed_query = chunks, vectors, embed_query
        self.mode, self.w_vec, self.rrf_k, self.candidates = mode, w_vec, rrf_k, candidates
        self.bm25 = BM25(chunks)

    def vector_search(self, query: str, top_k: int) -> list[dict]:
        q = self.embed_query(query)
        scored = [(sum(a * b for a, b in zip(q, self.vectors[c["id"]])), c["id"]) for c in self.chunks]
        scored.sort(key=lambda t: (-t[0], t[1]))
        return [{"id": i, "score": round(s, 6)} for s, i in scored[:top_k]]

    def search(self, query: str, top_k: int = 6) -> list[dict]:
        if self.mode == "text":
            return self.bm25.search(query, top_k)
        if self.mode == "vector":
            return self.vector_search(query, top_k)
        t = self.bm25.search(query, self.candidates)
        v = self.vector_search(query, self.candidates)
        merged: dict[str, dict] = {}
        for rank, r in enumerate(t, 1):
            m = merged.setdefault(r["id"], {"id": r["id"], "rrf": 0.0})
            m["rrf"] += 1.0 / (self.rrf_k + rank)
            m["bm25"] = r["score"]
        for rank, r in enumerate(v, 1):
            m = merged.setdefault(r["id"], {"id": r["id"], "rrf": 0.0})
            m["rrf"] += self.w_vec / (self.rrf_k + rank)
            m["sim"] = r["score"]
        rows = [{**m, "score": round(m.pop("rrf"), 6)} for m in merged.values()]
        rows.sort(key=lambda m: (-m["score"], m["id"]))
        return rows[:top_k]


def make_retriever(mode: str = "hybrid", w_vec: float = 1.0, url: str = DEFAULT_URL, embed_fn=None) -> Retriever:
    """파일의 조각·벡터로 검색기를 만든다. text 방식은 벡터 파일도 서버도 필요 없다."""
    chunks = load_chunks()
    if mode == "text":
        return Retriever(chunks, mode="text")
    return Retriever(chunks, load_vectors(chunks), make_query_embedder(url, embed_fn), mode, w_vec)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("embed", help="조각 벡터를 만든다(임베딩 서버 필요)")
    e.add_argument("--url", default=DEFAULT_URL)
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("--mode", choices=MODES, default="text")
    s.add_argument("--k", type=int, default=6)
    s.add_argument("--w-vec", type=float, default=1.0)
    s.add_argument("--url", default=DEFAULT_URL)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "embed":
            chunks = load_chunks()
            meta = build_vectors(chunks, lambda texts: embed_texts(args.url, texts))
            print(f"썼습니다: {VEC_JSON.name}, {VEC_BIN.name} (조각 {len(chunks)}개, 차원 {meta['dim']})")
            return 0
        r = make_retriever(args.mode, args.w_vec, args.url)
        by_id = {c["id"]: c for c in r.chunks}
        for i, x in enumerate(r.search(args.query, args.k), 1):
            print(f"{i}. {x['id']} 점수 {x['score']} — {by_id[x['id']]['text'].splitlines()[0]}")
        return 0
    except VectorError as ex:
        print(f"멈춥니다: {ex}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
