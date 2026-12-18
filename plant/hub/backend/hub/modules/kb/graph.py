"""kb-pack의 관계 파일을 읽어 "이 기법을 확인하려면 무엇을 보나"를 돌려준다.

다른 모듈을 불러 쓰지 않는다(허브가 이 파일만 베껴 갈 수 있게). 표준 라이브러리만 쓴다.
읽는 파일: cards.jsonl(제목) · redirects.json · edges.jsonl · components.json · mitigations.json · map.json, 있으면 pairs.json.
짝은 (기법, 기록 요소) 단위 짝(pairs.json)이 있으면 그것을, 없으면 기록 요소 단위 짝(map.json)을 쓴다. 짝을 쓴 줄에는 `"by": "pair"`가 붙는다.
짝에 수집 방법 조건 `method`(eval/ROUND5.md)가 있으면 줄에 `"method"`가 붙는다. `related(…, methods=)`로 그 서버의 기록 종류별 수집 방법을 주면,
조건의 방법이 그 서버의 그 기록 종류에 없는 줄은 `record`가 `없음`이 되고 `"why"`가 붙는다(방법을 모르는 종류는 판단하지 않는다).
"""

from __future__ import annotations

import json
from pathlib import Path

NO_METHOD = "그 서버는 이 방법으로 모으지 않음"


class Graph:
    def __init__(self, titles: dict[str, str], redirects: dict[str, str], edges: list[dict],
                 components: dict[str, dict], mitigations: dict[str, dict], mapping: dict[str, dict],
                 pairs: list[dict] | None = None):
        self.titles = titles
        self.redirects = redirects
        self.components = components
        self.mitigations = mitigations
        self.mapping = mapping
        self.pairs: dict[tuple[str, str], dict] = {(p["technique"], p["component"]): p for p in pairs or []}
        self.parent: dict[str, str] = {}
        self.detects: dict[str, list[dict]] = {}
        self.mitigated_by: dict[str, list[str]] = {}
        for e in edges:
            if e["rel"] == "상위":
                self.parent[e["from"]] = e["to"]
            elif e["rel"] == "탐지":
                self.detects.setdefault(e["from"], []).append(e)
            elif e["rel"] == "완화":
                self.mitigated_by.setdefault(e["to"], []).append(e["from"])

    @classmethod
    def load(cls, pack_dir) -> "Graph":
        d = Path(pack_dir)

        def lines(name):
            return [json.loads(ln) for ln in (d / name).read_text(encoding="utf-8").splitlines() if ln.strip()]

        def one(name):
            return json.loads((d / name).read_text(encoding="utf-8"))

        titles = {c["id"]: c["title"] for c in lines("cards.jsonl")}
        comps = {c["id"]: c for c in one("components.json")}
        mits = {m["id"]: m for m in one("mitigations.json")}
        mp = {m["id"]: m for m in one("map.json")}
        pairs = one("pairs.json") if (d / "pairs.json").exists() else []
        return cls(titles, one("redirects.json"), lines("edges.jsonl"), comps, mits, mp, pairs)

    def _look_at(self, tid: str) -> list[dict]:
        out = []
        for e in self.detects.get(tid, []):
            dc = e["to"]
            p = self.pairs.get((tid, dc))
            m = p if p is not None else self.mapping.get(dc, {})
            row = {"component": dc, "needs": self.components.get(dc, {}).get("name", dc),
                   "record": m.get("record") or "미정", "note": m.get("note") or None,
                   "strategy": e["via"]["strategy"], "platforms": list(e["via"]["platforms"]),
                   "log_sources": list(e["via"]["log_sources"])}
            if p is not None:
                row["by"] = "pair"  # 기록 요소 단위 짝 대신 (기법, 기록 요소) 짝을 썼다
            if m.get("method"):
                row["method"] = m["method"]  # 그 기록 종류 가운데 이 수집 방법으로 모을 때만
            out.append(row)
        return out

    @staticmethod
    def _by_method(look: list[dict], methods: dict) -> None:
        """`methods`: 기록 종류 → 그 서버의 수집 방법 집합(모으지 않는 종류는 빈 집합이거나 없고, 방법을 모르는 종류는 None)."""
        for x in look:
            m = x.get("method")
            if not m or x["record"] in ("없음", "미정"):
                continue
            have = methods.get(x["record"], ())
            if have is None:
                continue  # 그 종류를 어떤 방법으로 모으는지 모른다: 판단하지 않는다("수집"으로 채우지 않는 것과 같은 뜻)
            if m not in have:
                x["record"], x["why"] = "없음", NO_METHOD

    def related(self, tech_id: str, methods: dict | None = None) -> dict | None:
        """`methods`를 주면 그 서버의 수집 방법으로 `method` 조건을 판단한다(None이면 판단하지 않고 조건만 싣는다)."""
        tid = self.redirects.get(tech_id, tech_id)
        if tid not in self.titles:
            return None
        out: dict = {"id": tid, "title": self.titles[tid]}
        parent = self.parent.get(tid)
        if parent:
            out["parent"] = parent
        look = self._look_at(tid)
        if not look and parent:
            look = self._look_at(parent)  # 물려받을 때는 상위 번호의 짝을 쓴다
            for x in look:
                x["inherited"] = True
        if methods is not None:
            self._by_method(look, methods)
        out["look_at"] = look
        out["mitigations"] = [{"id": m, "name": self.mitigations.get(m, {}).get("name", m)}
                              for m in sorted(self.mitigated_by.get(tid, []))]
        return out
