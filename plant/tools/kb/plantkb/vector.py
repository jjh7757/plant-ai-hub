"""뜻 검색(임베딩): 벡터 읽기, 코사인, 서버 호출. 표준 라이브러리만 쓴다.

임베딩 서버는 llama.cpp `llama-server --embedding --pooling mean`(OpenAI 호환 `/v1/embeddings`)이다.
모델은 intfloat/multilingual-e5-small이고, 질의 앞에 `query: `, 글 앞에 `passage: `를 붙이고 벡터를 정규화한다.
서버 주소는 루프백·사설 IP 숫자 주소만 받는다(도메인은 거절. 허브 규칙과 같게).
"""

from __future__ import annotations

import array
import ipaddress
import json
import math
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_URL = "http://127.0.0.1:8620/v1"
MODEL_ALIAS = "multilingual-e5-small"
MAX_QUERY_CHARS = 1000


class VectorError(Exception):
    pass


def check_url(url: str) -> str:
    """루프백·사설 IP 숫자 주소만 허용한다. 도메인(`localhost` 포함)이면 거절."""
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise VectorError(f"주소 형식이 맞지 않다: {url}")
    try:
        ip = ipaddress.ip_address(u.hostname)
    except ValueError:
        raise VectorError(f"숫자 IP 주소만 쓸 수 있다(도메인 거절): {u.hostname}") from None
    if not (ip.is_loopback or ip.is_private):
        raise VectorError(f"루프백·사설 주소만 쓸 수 있다: {u.hostname}")
    return url.rstrip("/")


def normalize(v: list[float]) -> list[float]:
    n = math.sqrt(sum(a * a for a in v)) or 1.0
    return [a / n for a in v]


def embed_texts(url: str, texts: list[str], model: str = MODEL_ALIAS, timeout: float = 120) -> list[list[float]]:
    """`/v1/embeddings`로 묶음을 보내 정규화한 벡터 목록을 돌려준다(입력 순서대로)."""
    base = check_url(url)
    req = urllib.request.Request(base + "/embeddings", data=json.dumps({"input": texts, "model": model}).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "User-Agent": "plantkb"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)["data"]
    except OSError as ex:  # URLError·HTTPError·연결 거절
        raise VectorError(f"임베딩 서버 오류({base}): {ex}") from ex
    rows = sorted(data, key=lambda x: x["index"])
    if len(rows) != len(texts):
        raise VectorError("서버가 돌려준 벡터 수가 입력과 다르다")
    return [normalize(x["embedding"]) for x in rows]


def make_query_embedder(url: str = DEFAULT_URL):
    cache: dict[str, list[float]] = {}

    def embed(q: str) -> list[float]:
        q = q[:MAX_QUERY_CHARS]
        if q not in cache:
            cache[q] = embed_texts(url, ["query: " + q])[0]
        return cache[q]
    return embed


class VectorIndex:
    def __init__(self, cards: list[dict], vectors: list[list[float]], embed_query):
        self.cards = cards
        self.vectors = vectors
        self.embed_query = embed_query

    @classmethod
    def load(cls, pack_dir: Path, embed_query=None, url: str = DEFAULT_URL) -> "VectorIndex":
        meta = json.loads((pack_dir / "vectors.json").read_text(encoding="utf-8"))
        manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
        if meta["pack_hash"] != manifest["pack_hash"]:
            raise VectorError("vectors.json의 pack_hash가 현재 kb-pack과 다르다(plantkb embed를 다시 돌린다)")
        cards = {c["id"]: c for c in (json.loads(ln) for ln in (pack_dir / "cards.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip())}
        order = [cards[i] for i in meta["ids"]]
        dim = meta["dim"]
        buf = array.array("f")
        buf.frombytes((pack_dir / "vectors.bin").read_bytes())
        if len(buf) != dim * len(order):
            raise VectorError("vectors.bin 크기가 vectors.json과 맞지 않다")
        vecs = [list(buf[i * dim:(i + 1) * dim]) for i in range(len(order))]
        return cls(order, vecs, embed_query or make_query_embedder(url))

    def search(self, query: str, area: str | None = None, top_k: int = 5, min_sim: float | None = None) -> list[dict]:
        """코사인 유사도 상위 top_k. `min_sim` 미만은 버린다. 서버가 없으면 VectorError."""
        q = self.embed_query(query)
        scored = []
        for c, v in zip(self.cards, self.vectors):
            if area and c.get("area") != area:
                continue
            scored.append((sum(a * b for a, b in zip(q, v)), c))
        scored.sort(key=lambda t: (-t[0], t[1]["id"]))
        out = []
        for s, c in scored[:top_k]:
            if min_sim is not None and s < min_sim:
                break
            out.append({"id": c["id"], "score": round(s, 4), "title": c["title"], "area": c.get("area"), "source": c.get("source"),
                        "version": c.get("version"), "text": c.get("text", ""), "url": c.get("url", "")})
        return out
