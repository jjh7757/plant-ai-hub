"""검색 방식 셋(text·vector·hybrid)을 한 모양으로 묶는다. hybrid는 RRF(순위 합치기).

hybrid: 글자 검색 상위 `candidates`장(문턱 없이)과 뜻 검색 상위 `candidates`장을 `1/(rrf_k+순위)`로 합친다. 뜻 쪽에 가중치 `w_vec`.
"답 없음": 글자 최고 점수가 `text_floor` 미만이고 뜻 최고 유사도가 `min_sim` 미만이면 빈 결과. 번호가 정확히 맞은 카드는 늘 남고 맨 앞이다.
"""

from __future__ import annotations

from .search import Index
from .vector import VectorIndex

MODES = ("text", "vector", "hybrid")
# 정한 값(dev, 2026-12-18): w_vec 0.5(0.5·1·2 중 영어 hit@5 21/25 최고), min_sim 0.80(vector에서 정답 있는 질문의 맞음을 잃지 않는 가장 높은 값)
TEXT_FLOOR = 9.0
RRF_K = 60
CANDIDATES = 50
EXACT_BONUS = 1000.0


class Retriever:
    """`search(query, area, top_k, min_score)` 모양은 `search.Index`와 같다(시험 실행기가 그대로 쓴다)."""

    def __init__(self, text: Index, vec: VectorIndex | None, mode: str = "text", w_vec: float = 0.5, min_sim: float = 0.80,
                 candidates: int = CANDIDATES, rrf_k: int = RRF_K, text_floor: float = TEXT_FLOOR):
        if mode not in MODES:
            raise ValueError(f"알 수 없는 방식: {mode}")
        if mode != "text" and vec is None:
            raise ValueError("뜻 검색 벡터가 없다(plantkb embed)")
        self.text, self.vec, self.mode = text, vec, mode
        self.w_vec, self.min_sim, self.candidates, self.rrf_k, self.text_floor = w_vec, min_sim, candidates, rrf_k, text_floor

    def search(self, query: str, area: str | None = None, top_k: int = 5, min_score: float | None = None) -> list[dict]:
        if self.mode == "text":
            return self.text.search(query, area=area, top_k=top_k, min_score=min_score)
        if self.mode == "vector":
            return self.vec.search(query, area=area, top_k=top_k, min_sim=self.min_sim)
        t = self.text.search(query, area=area, top_k=self.candidates, min_score=None)
        v = self.vec.search(query, area=area, top_k=self.candidates, min_sim=None)
        exact = {r["id"] for r in t if r.get("exact")}
        if not exact:
            best_t = t[0]["score"] if t else 0.0
            best_v = v[0]["score"] if v else -1.0
            if best_t < self.text_floor and best_v < self.min_sim:
                return []
        merged: dict[str, dict] = {}
        for rank, r in enumerate(t, 1):
            m = merged.setdefault(r["id"], dict(r))
            m["rrf"] = m.get("rrf", 0.0) + 1.0 / (self.rrf_k + rank)
            m["bm25"] = r["score"]
        for rank, r in enumerate(v, 1):
            m = merged.setdefault(r["id"], dict(r))
            m["rrf"] = m.get("rrf", 0.0) + self.w_vec / (self.rrf_k + rank)
            m["sim"] = r["score"]
        rows = []
        for i, m in merged.items():
            m["score"] = round(m.pop("rrf") + (EXACT_BONUS if i in exact else 0.0), 6)
            rows.append(m)
        rows.sort(key=lambda m: (-m["score"], m["id"]))
        return rows[:top_k]
