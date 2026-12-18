"""`uv run plantkb fetch | build | search | eval`."""

from __future__ import annotations

import argparse
import sys


def _out(s: str = "") -> None:
    print(s, flush=True)


def _retriever(a):
    from .hybrid import Retriever
    from .paths import PACK_DIR
    from .search import Index
    from .vector import VectorIndex
    text = Index.load(PACK_DIR, stem=a.stem)
    vec = VectorIndex.load(PACK_DIR, url=a.embed_url) if a.mode != "text" else None
    return Retriever(text, vec, a.mode, w_vec=a.w_vec, min_sim=a.min_sim)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="plantkb", description="지식 검색 자료 만들기 도구")
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="pages.toml의 자료를 받아 .cache에 두고 sources.lock과 맞춘다")
    f.add_argument("--update-lock", action="store_true", help="잠금 파일에 없는 파일을 적는다(처음 받을 때만)")
    sub.add_parser("build", help="캐시의 원본으로 kb-pack을 만든다(네트워크 없음)")
    s = sub.add_parser("search", help="글자 검색(BM25)")
    s.add_argument("query")
    s.add_argument("--area", choices=["보안", "운영"])
    s.add_argument("--k", type=int, default=5)
    s.add_argument("--min-score", type=float, default=None, help="기본 9.0(DEFAULT_MIN_SCORE), 0이면 끈다")
    s.add_argument("--stem", action="store_true", help="영어 접미사 정리를 켠다(기본은 끔)")
    e = sub.add_parser("eval", help="검색 시험 실행")
    e.add_argument("--split", default="dev", help="질문·정답 파일 이름(questions-<이름>.toml). test로 시작하면 --final이 있어야 돈다")
    e.add_argument("--final", action="store_true", help="--split test*를 돌릴 때 반드시 함께 준다")
    e.add_argument("--lang", choices=["en", "ko", "both"], default="both")
    e.add_argument("--k", type=int, default=5)
    e.add_argument("--min-score", type=float, default=None)
    e.add_argument("--area-hint", action="store_true", help="질문의 묶음이 보안·운영이면 그 영역으로 좁혀 찾는다")
    e.add_argument("--stem", action="store_true", help="영어 접미사 정리를 켠다(기본은 끔)")
    e.add_argument("--sweep", action="store_true", help="min_score 후보마다 (정답 있는 질문 hit@k, 없음에 답을 낸 수)를 표로 찍는다")
    for sp in (s, e):
        sp.add_argument("--mode", choices=["text", "vector", "hybrid"], default="text", help="검색 방식(기본 text)")
        sp.add_argument("--w-vec", type=float, default=0.5, help="hybrid에서 뜻 검색 쪽 가중치")
        sp.add_argument("--min-sim", type=float, default=0.80, help="vector·hybrid의 뜻 검색 유사도 문턱")
        sp.add_argument("--embed-url", default="http://127.0.0.1:8620/v1", help="임베딩 서버(루프백·사설 IP 숫자 주소만)")
    m = sub.add_parser("embed", help="카드 벡터를 만든다(임베딩 서버 필요)")
    m.add_argument("--url", default="http://127.0.0.1:8620/v1")
    m.add_argument("--gguf", default=None, help="변환한 gguf 파일 경로(sha256을 vectors.json에 적는다)")
    a = p.parse_args(argv)

    if a.cmd == "fetch":
        from .fetch import FetchError, fetch_all
        try:
            st = fetch_all(update_lock=a.update_lock, log=_out)
        except FetchError as ex:
            _out(f"실패: {ex}")
            return 1
        _out(f"파일 {st['files']}개, {st['bytes']:,}바이트 (새로 받음 {st['downloaded']}, 캐시 {st['cached']})")
        return 0
    if a.cmd == "embed":
        from pathlib import Path
        from .embed import DEFAULT_GGUF, build_vectors
        from .vector import VectorError
        try:
            meta = build_vectors(a.url, gguf=Path(a.gguf) if a.gguf else DEFAULT_GGUF, log=_out)
        except VectorError as ex:
            _out(f"실패: {ex}")
            return 1
        _out(f"벡터 {len(meta['ids'])}장, 차원 {meta['dim']}, 줄인 카드 {meta['shrunk_cards']}장")
        return 0
    if a.cmd == "build":
        from .build import BuildError, build_pack
        try:
            m = build_pack(log=_out)
        except BuildError as ex:
            _out(f"실패: {ex}")
            return 1
        _out(f"카드 {m['cards']['total']}장, 뺀 카드 {len(m['dropped'])}장, pack_hash {m['pack_hash']}")
        return 0
    if a.cmd == "search":
        from .search import DEFAULT_MIN_SCORE, Index
        from .paths import PACK_DIR
        from .hybrid import Retriever
        from .vector import VectorError
        ms = DEFAULT_MIN_SCORE if a.min_score is None else (a.min_score or None)
        try:
            idx = _retriever(a)
            res = idx.search(a.query, area=a.area, top_k=a.k, min_score=ms)
        except VectorError as ex:
            _out(f"실패: {ex}")
            return 1
        if not res:
            _out("관련 글을 찾지 못함")
        for r in res:
            _out(f"{r['id']:<28} {r['score']:7.3f}  {r['title']}")
        return 0
    if a.cmd == "eval":
        from .evalrun import EvalError, run_eval
        try:
            from .vector import VectorError
            retr = _retriever(a)
            return run_eval(split=a.split, retriever=retr, settings={"mode": a.mode, "w_vec": a.w_vec, "min_sim": a.min_sim}, final=a.final, lang=a.lang, k=a.k, min_score=a.min_score,
                            area_hint=a.area_hint, sweep=a.sweep, stem=a.stem, out=_out)
        except (EvalError, VectorError) as ex:
            _out(f"실패: {ex}")
            return 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
