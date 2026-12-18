"""kb-pack의 관계 파일을 읽어 "이 기법을 확인하려면 무엇을 보나"를 돌려준다.

다른 모듈을 불러 쓰지 않는다(허브가 이 파일만 베껴 갈 수 있게). 표준 라이브러리만 쓴다.
읽는 파일: cards.jsonl(제목) · redirects.json · edges.jsonl · components.json · mitigations.json · map.json.
"""

from __future__ import annotations

import json
from pathlib import Path


class Graph:
    def __init__(self, titles: dict[str, str], redirects: dict[str, str], edges: list[dict],
                 components: dict[str, dict], mitigations: dict[str, dict], mapping: dict[str, dict]):
        self.titles = titles
        self.redirects = redirects
        self.components = components
        self.mitigations = mitigations
        self.mapping = mapping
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
        return cls(titles, one("redirects.json"), lines("edges.jsonl"), comps, mits, mp)

    def _look_at(self, tid: str) -> list[dict]:
        out = []
        for e in self.detects.get(tid, []):
            dc = e["to"]
            m = self.mapping.get(dc, {})
            out.append({"component": dc, "needs": self.components.get(dc, {}).get("name", dc),
                        "record": m.get("record") or "미정", "note": m.get("note") or None,
                        "strategy": e["via"]["strategy"], "platforms": list(e["via"]["platforms"]),
                        "log_sources": list(e["via"]["log_sources"])})
        return out

    def related(self, tech_id: str) -> dict | None:
        tid = self.redirects.get(tech_id, tech_id)
        if tid not in self.titles:
            return None
        out: dict = {"id": tid, "title": self.titles[tid]}
        parent = self.parent.get(tid)
        if parent:
            out["parent"] = parent
        look = self._look_at(tid)
        if not look and parent:
            look = self._look_at(parent)
            for x in look:
                x["inherited"] = True
        out["look_at"] = look
        out["mitigations"] = [{"id": m, "name": self.mitigations.get(m, {}).get("name", m)}
                              for m in sorted(self.mitigated_by.get(tid, []))]
        return out
