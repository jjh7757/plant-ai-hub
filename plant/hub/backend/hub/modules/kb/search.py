"""글자 검색(BM25). 표준 라이브러리만 쓰고 이 파일 하나는 다른 모듈을 불러 쓰지 않는다(나중에 허브로 옮긴다).

- 색인 글은 `title`(두 번 센다)과 `index_text`다. 카드 id는 색인하지 않는다(ATT&CK 번호는 index_text 첫 줄에 있다).
- 토큰: 소문자 영문·숫자 낱말. `.`·`_`로 이어진 것은 한 토큰이다(`t1110.001`, `log_reuse_wait_desc`, `9002`).
  글 쪽에서만 `t1110.001`의 상위 번호 `t1110`과 밑줄 식별자의 조각을 토큰으로 더한다(`T1110`으로 찾으면 하위 기법도 걸린다).
  한글 낱말도 토큰으로 두되 조사 처리는 하지 않는다. 영어 가벼운 접미사 정리(`stem_token`)는 코드만 남겼다. 켜면 질문·글에 똑같이 적용한다(`stem=True`로 켠다. 기본은 끔: dev에서 영역을 주면 24/25가 21/25로 줄었다). 영어 불용어는 짧은 목록으로 뺀다.
- 옛 ATT&CK 번호로 찾으면 `redirects`(옛 번호 → 새 번호)로 새 번호 카드를 찾는다.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path

# `plantkb search` 명령의 기본 문턱. dev에서 정답을 잃지 않는 가장 높은 구간(8.5~9.5)의 가운데, 2026-12-18.
# `Index.search()`의 기본 인자는 그대로 None이다(명령만 이 값을 쓴다).
DEFAULT_MIN_SCORE = 9.0
K1 = 1.2
B = 0.75
TITLE_WEIGHT = 2

_TOKEN = re.compile(r"[a-z0-9]+(?:[._][a-z0-9]+)*|[가-힣]+")
_ATTACK_SUB = re.compile(r"^(t\d{4})\.\d{3}$")
STOPWORDS = frozenset("""a an the and or of to in on at for from by with as is are was were be been it its this that these those
not no if then than so do does did can could may might should would will shall has have had which who what when where how""".split())


_PLAIN = re.compile(r"[a-z]+")
_VOWEL = re.compile(r"[aeiouy]")


def stem_token(tok: str) -> str:
    """가벼운 영어 접미사 정리. 질문과 글이 같은 꼴로만 줄면 된다(진짜 어간일 필요는 없다).

    숫자·`.`·`_`가 든 토큰, 한글, 길이 3 이하는 건드리지 않는다. `ss`·`us`·`is`로 끝나는 낱말(access, status, analysis)은 복수형으로 보지 않는다.
    """
    if len(tok) <= 3 or not _PLAIN.fullmatch(tok):
        return tok
    w = tok
    if w.endswith("ies") and len(w) > 4:
        w = w[:-3] + "y"
    elif w.endswith("sses"):
        w = w[:-2]
    elif w.endswith("es") and w[:-2].endswith(("ss", "x", "z", "ch", "sh")):
        w = w[:-2]
    elif w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]
    for suf in ("ing", "ed"):
        if w.endswith(suf) and len(w) - len(suf) >= 3 and _VOWEL.search(w[: -len(suf)]):
            w = w[: -len(suf)]
            if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "lsz":  # stopped -> stop
                w = w[:-1]
            break
    if w.endswith("e") and len(w) > 3:  # delete / deleted / deleting -> delet
        w = w[:-1]
    return w


def tokenize(text: str, expand: bool = False, stem: bool = False) -> list[str]:
    """expand=True면 글 쪽 확장(상위 번호·밑줄 식별자 조각)을 더한다. stem=True면 영어 접미사를 정리한다."""
    out: list[str] = []
    f = stem_token if stem else (lambda t: t)
    for tok in _TOKEN.findall(text.lower()):
        if tok in STOPWORDS:
            continue
        out.append(f(tok))
        if expand:
            m = _ATTACK_SUB.match(tok)
            if m:
                out.append(m.group(1))
            elif "_" in tok and "." not in tok:
                out.extend(f(p) for p in tok.split("_") if p and p not in STOPWORDS)
    return out


class Index:
    def __init__(self, cards: list[dict], redirects: dict[str, str] | None = None, stem: bool = False):
        self.stem = stem
        self.cards = cards
        self.redirects = {k.lower(): v for k, v in (redirects or {}).items()}
        self.lens: list[int] = []
        self.post: dict[str, list[tuple[int, int]]] = {}
        for i, c in enumerate(cards):
            toks = tokenize(c.get("title", ""), True, stem) * TITLE_WEIGHT + tokenize(c.get("index_text", ""), True, stem)
            self.lens.append(len(toks))
            for t, n in Counter(toks).items():
                self.post.setdefault(t, []).append((i, n))
        self.avg = (sum(self.lens) / len(self.lens)) if self.lens else 0.0

    @classmethod
    def load(cls, pack_dir: Path, stem: bool = False) -> "Index":
        cards = [json.loads(ln) for ln in (pack_dir / "cards.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
        rp = pack_dir / "redirects.json"
        redirects = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else {}
        return cls(cards, redirects, stem)

    def _query_tokens(self, query: str) -> tuple[list[str], dict[str, str]]:
        toks: list[str] = []
        moved: dict[str, str] = {}
        for t in tokenize(query, stem=self.stem):
            new = self.redirects.get(t)
            if new:
                moved[new] = t.upper()
                t = new.lower()
            toks.append(t)
        return list(dict.fromkeys(toks)), moved

    def search(self, query: str, area: str | None = None, top_k: int = 5, min_score: float | None = None) -> list[dict]:
        """`[{id, score, title, area, source, version, text, url}]`. 점수가 min_score보다 낮은 것은 버리고, 없으면 빈 목록."""
        toks, moved = self._query_tokens(query)
        n = len(self.cards)
        scores: dict[int, float] = {}
        for t in toks:
            plist = self.post.get(t)
            if not plist:
                continue
            idf = math.log(1 + (n - len(plist) + 0.5) / (len(plist) + 0.5))
            for i, tf in plist:
                if area and self.cards[i].get("area") != area:
                    continue
                denom = tf + K1 * (1 - B + B * self.lens[i] / self.avg)
                scores[i] = scores.get(i, 0.0) + idf * tf * (K1 + 1) / denom
        # 질문에 카드 번호(`T1110`)가 그대로 있으면 그 카드를 맨 앞에 둔다(하위 기법이 상위 번호 토큰을 함께 가져 밀릴 수 있다)
        # 번호가 정확히 맞은 카드는 min_score와 상관없이 남긴다(딸려 온 하위 기법은 문턱을 따른다)
        top = max(scores.values(), default=0.0)
        exact: set[int] = set()
        for i, c in enumerate(self.cards):
            if c["id"].lower() in toks and (not area or c.get("area") == area):
                exact.add(i)
                scores[i] = max(scores.get(i, 0.0), top) + 0.001
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], self.cards[kv[0]]["id"]))
        out = []
        for i, sc in ranked:
            if min_score is not None and sc < min_score and i not in exact:
                continue
            c = self.cards[i]
            r = {"id": c["id"], "score": round(sc, 4), "title": c["title"], "area": c.get("area"), "source": c.get("source"),
                 "version": c.get("version"), "text": c.get("text", ""), "url": c.get("url", "")}
            if i in exact:
                r["exact"] = True
            if c["id"] in moved:
                r["redirected_from"] = moved[c["id"]]
            out.append(r)
            if len(out) >= top_k:
                break
        return out
