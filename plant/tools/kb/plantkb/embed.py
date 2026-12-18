"""`plantkb embed`: 카드마다 `passage: <title>\\n<text>`를 임베딩 서버로 보내 kb-pack에 벡터를 만든다.

만드는 파일: `vectors.bin`(float32, 정규화, 카드 순서대로 이어 붙임), `vectors.json`(모델 alias, 차원, 카드 id 순서, pack_hash, gguf sha256, 원본 revision).
512토큰을 넘어 서버가 거절하면 글 뒤를 줄여 다시 보낸다(줄인 카드 수를 돌려준다).
"""

from __future__ import annotations

import array
import hashlib
import json
from pathlib import Path

from .paths import PACK_DIR
from .vector import DEFAULT_URL, MODEL_ALIAS, VectorError, check_url, embed_texts

SOURCE_REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"  # intfloat/multilingual-e5-small
SOURCE_MODEL = "intfloat/multilingual-e5-small"
DEFAULT_GGUF = Path.home() / "plant-llm" / "models" / "multilingual-e5-small-f16.gguf"
BATCH = 16


def card_passage(c: dict) -> str:
    return f"passage: {c['title']}\n{c['text']}"


def _embed_with_shrink(url: str, text: str, log) -> tuple[list[float], bool]:
    shrunk = False
    while True:
        try:
            return embed_texts(url, [text])[0], shrunk
        except VectorError:
            if len(text) < 200:
                raise
            text = text[: int(len(text) * 0.8)]
            shrunk = True


def build_vectors(url: str = DEFAULT_URL, pack_dir: Path = PACK_DIR, gguf: Path | None = DEFAULT_GGUF, embed=embed_texts,
                  log=print) -> dict:
    check_url(url)
    manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
    cards = [json.loads(ln) for ln in (pack_dir / "cards.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    texts = [card_passage(c) for c in cards]
    vecs: list[list[float]] = []
    shrunk = 0
    for i in range(0, len(texts), BATCH):
        chunk = texts[i:i + BATCH]
        try:
            vecs.extend(embed(url, chunk))
        except VectorError:
            for t in chunk:  # 한 장씩 보내며 너무 긴 것은 줄인다
                try:
                    vecs.append(embed(url, [t])[0])
                except VectorError:
                    v, s = _embed_with_shrink(url, t, log)
                    vecs.append(v)
                    shrunk += int(s)
        if (i // BATCH) % 10 == 0:
            log(f"  {min(i + BATCH, len(texts))}/{len(texts)}")
    dim = len(vecs[0])
    buf = array.array("f")
    for v in vecs:
        buf.extend(v)
    (pack_dir / "vectors.bin").write_bytes(buf.tobytes())
    meta = {"model": MODEL_ALIAS, "source_model": SOURCE_MODEL, "source_revision": SOURCE_REVISION, "dim": dim,
            "ids": [c["id"] for c in cards], "pack_hash": manifest["pack_hash"],
            "gguf_sha256": hashlib.sha256(gguf.read_bytes()).hexdigest() if gguf and gguf.exists() else "",
            "prefix": {"query": "query: ", "passage": "passage: "}, "shrunk_cards": shrunk}
    (pack_dir / "vectors.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return meta
