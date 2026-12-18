"""ATT&CK STIX 2.1 묶음에서 기법 카드를 만든다.

확인한 구조(v20.1 파일을 열어 본 것, README에도 적음):
- 기법 `attack-pattern`(`x_mitre_is_subtechnique`), 하위 기법은 `subtechnique-of` 관계로 상위에 이어진다.
- 탐지: `x-mitre-detection-strategy` --`detects`--> `attack-pattern` (관계 객체). 전략은 `x_mitre_analytic_refs`로 분석 목록을 가진다.
- 분석 `x-mitre-analytic`은 `x_mitre_log_source_references[].x_mitre_data_component_ref`로 기록 요소 `x-mitre-data-component`(DC…)에 이어진다
  (관계 객체가 아니라 분석 안의 칸이다).
- 완화: `course-of-action` --`mitigates`--> `attack-pattern`. 폐기: `revoked-by` 관계(옛 기법 → 새 기법).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .textutil import TEXT_LIMIT, clean_inline, cut, tidy

# 지금 수집하는 기록(서버·PC·네트워크 장비)과 맞는 플랫폼. 하나도 없으면(클라우드·SaaS 전용 등) 뺀다.
KEEP_PLATFORMS = ("Windows", "Linux", "macOS", "Network Devices")


@dataclass
class StixResult:
    cards: list[dict] = field(default_factory=list)       # id, title, text, index_text, url, raw 칸만 (source 칸은 build가 채움)
    redirects: dict[str, str] = field(default_factory=dict)
    stats: dict = field(default_factory=dict)
    links: list[dict] = field(default_factory=list)        # 분석 → 기록 요소 확인용(통계)


def _attack_id(o: dict) -> str:
    for r in o.get("external_references", []):
        if r.get("source_name") == "mitre-attack" and r.get("external_id"):
            return r["external_id"]
    return ""


def _dead(o: dict) -> bool:
    return bool(o.get("revoked") or o.get("x_mitre_deprecated"))


def _desc(o: dict) -> str:
    return tidy(clean_inline(o.get("description", "")))


def load_stix(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)["objects"]


def build_cards(objs: list[dict], site: str) -> StixResult:
    by_id = {o["id"]: o for o in objs}
    rels = [o for o in objs if o.get("type") == "relationship" and not _dead(o)]
    res = StixResult()

    techs = {o["id"]: o for o in objs if o.get("type") == "attack-pattern"}
    parent_of = {r["source_ref"]: r["target_ref"] for r in rels if r["relationship_type"] == "subtechnique-of"}
    # revoked-by는 관계 자체가 revoked일 수 있으므로 전체 관계에서 찾는다
    revoked_by = {o["source_ref"]: o["target_ref"] for o in objs
                  if o.get("type") == "relationship" and o.get("relationship_type") == "revoked-by"
                  and o["source_ref"] in techs}

    detects: dict[str, list[str]] = {}
    mitigates: dict[str, list[str]] = {}
    for r in rels:
        if r["relationship_type"] == "detects" and r["target_ref"] in techs:
            detects.setdefault(r["target_ref"], []).append(r["source_ref"])
        elif r["relationship_type"] == "mitigates" and r["target_ref"] in techs:
            mitigates.setdefault(r["target_ref"], []).append(r["source_ref"])

    # 분석 → 기록 요소 이음 통계
    n_an = n_an_with_dc = n_dc_ref = n_dc_missing = 0
    for o in objs:
        if o.get("type") == "x-mitre-analytic":
            n_an += 1
            refs = o.get("x_mitre_log_source_references", [])
            if refs:
                n_an_with_dc += 1
            for ref in refs:
                n_dc_ref += 1
                if ref.get("x_mitre_data_component_ref") not in by_id:
                    n_dc_missing += 1

    kept: dict[str, dict] = {}
    n_dead = n_platform = 0
    for tid, o in sorted(techs.items(), key=lambda kv: _attack_id(kv[1])):
        aid = _attack_id(o)
        if not aid:
            continue
        if _dead(o):
            n_dead += 1
            continue
        if not any(p in KEEP_PLATFORMS for p in o.get("x_mitre_platforms", [])):
            n_platform += 1
            continue
        kept[tid] = o

    def end_of(tid: str) -> str | None:
        seen = set()
        while tid in revoked_by and tid not in seen:
            seen.add(tid)
            tid = revoked_by[tid]
        return tid

    for tid, o in techs.items():
        if not _dead(o) or tid not in revoked_by:
            continue
        end = end_of(tid)
        if end in kept and _attack_id(o):
            res.redirects[_attack_id(o)] = _attack_id(kept[end])

    n_det_dead = 0
    for tid, o in kept.items():
        aid = _attack_id(o)
        name = o.get("name", "").strip()
        if tid in parent_of and parent_of[tid] in techs:
            title = f"{techs[parent_of[tid]].get('name', '').strip()}: {name}"
        else:
            title = name
        tactics = [p["phase_name"] for p in o.get("kill_chain_phases", []) if p.get("kill_chain_name") == "mitre-attack"]

        strategies = []
        for sid in sorted(set(detects.get(tid, [])), key=lambda s: (by_id.get(s, {}).get("name", ""), s)):
            st = by_id.get(sid)
            if not st or _dead(st):
                n_det_dead += 1
                continue
            strategies.append(st)
        det_names = [s.get("name", "").strip() for s in strategies]
        analytics: list[str] = []
        for st in strategies:
            for aref in st.get("x_mitre_analytic_refs", []):
                an = by_id.get(aref)
                if an and not an.get("x_mitre_deprecated") and not an.get("revoked"):
                    d = _desc(an)
                    if d and d not in analytics:
                        analytics.append(d)
        mits = []
        for mid in sorted(set(mitigates.get(tid, [])), key=lambda m: (by_id.get(m, {}).get("name", ""), m)):
            m = by_id.get(mid)
            if m and not _dead(m):
                mits.append(m.get("name", "").strip())

        desc = _desc(o)
        tail = []
        if tactics:
            tail.append("Tactics: " + ", ".join(tactics))
        if det_names:
            tail.append(cut("Detection: " + "; ".join(det_names[:3]), 260))
        if mits:
            tail.append(cut("Mitigations: " + "; ".join(mits), 260))
        head = f"{title} ({aid})"
        fixed = len(head) + sum(len(t) + 1 for t in tail) + 2
        body = cut(desc, max(TEXT_LIMIT - fixed, 100))
        text = "\n".join([head, *([body] if body else []), *tail])
        if len(text) > TEXT_LIMIT:
            text = cut(text, TEXT_LIMIT)

        idx = [f"{aid} {title}", desc]
        if tactics:
            idx.append("Tactics: " + ", ".join(tactics))
        if det_names:
            idx.append("Detection strategies: " + "; ".join(det_names))
        idx.extend(analytics)
        if mits:
            idx.append("Mitigations: " + "; ".join(mits))

        url = site.rstrip("/") + "/" + aid.replace(".", "/") + "/"
        res.cards.append({"id": aid, "title": title, "text": text, "index_text": "\n".join(idx), "url": url})

    res.stats = {
        "attack_patterns": len(techs), "kept": len(kept), "dropped_revoked_or_deprecated": n_dead,
        "dropped_platform": n_platform, "redirects": len(res.redirects),
        "analytics": n_an, "analytics_with_log_sources": n_an_with_dc,
        "log_source_refs": n_dc_ref, "log_source_refs_unresolved": n_dc_missing,
    }
    return res


# ---------------------------------------------------------------------------------------------
# 관계(그래프): 기법 → 기록 요소 탐지, 완화, 하위 기법. 카드와 따로 낸다(카드 내용과 pack_hash는 건드리지 않는다).
# ---------------------------------------------------------------------------------------------

MAX_LOG_SOURCES = 12
COMPONENT_DESC_LIMIT = 400


@dataclass
class GraphResult:
    edges: list[dict] = field(default_factory=list)          # 번호는 ATT&CK 바깥 번호. 기법은 플랫폼·폐기로 거른 547개 기준(카드로 남았는지는 build가 다시 거른다)
    components: dict[str, dict] = field(default_factory=dict)   # DC번호 → {id, name, description}
    mitigations: dict[str, dict] = field(default_factory=dict)  # M번호 → {id, name}
    techniques: set[str] = field(default_factory=set)           # 걸러진 뒤 남은 기법 번호


def _live_attack_id(o: dict | None) -> str:
    return _attack_id(o) if o and not _dead(o) else ""


def extract_graph(objs: list[dict]) -> GraphResult:
    by_id = {o["id"]: o for o in objs}
    rels = [o for o in objs if o.get("type") == "relationship" and not _dead(o)]
    techs = {o["id"]: o for o in objs if o.get("type") == "attack-pattern"}
    kept = {tid: _attack_id(o) for tid, o in techs.items()
            if _attack_id(o) and not _dead(o) and any(p in KEEP_PLATFORMS for p in o.get("x_mitre_platforms", []))}
    res = GraphResult(techniques=set(kept.values()))

    for r in rels:
        t = r["relationship_type"]
        if t == "subtechnique-of" and r["source_ref"] in kept and r["target_ref"] in kept:
            res.edges.append({"from": kept[r["source_ref"]], "rel": "상위", "to": kept[r["target_ref"]]})
        elif t == "mitigates" and r["target_ref"] in kept:
            m = by_id.get(r["source_ref"])
            mid = _live_attack_id(m)
            if mid and m.get("type") == "course-of-action":
                res.mitigations[mid] = {"id": mid, "name": m.get("name", "").strip()}
                res.edges.append({"from": mid, "rel": "완화", "to": kept[r["target_ref"]]})

    # 기법 + 기록 요소 한 쌍에 한 줄. 거쳐 온 전략·분석·기록 이름은 via에 모은다.
    pairs: dict[tuple[str, str], dict] = {}
    for r in rels:
        if r["relationship_type"] != "detects" or r["target_ref"] not in kept:
            continue
        st = by_id.get(r["source_ref"])
        if not st or _dead(st) or st.get("type") != "x-mitre-detection-strategy":
            continue
        sid = _attack_id(st) or st["id"]
        for aref in st.get("x_mitre_analytic_refs", []):
            an = by_id.get(aref)
            if not an or _dead(an):
                continue
            anid = _attack_id(an)
            for ref in an.get("x_mitre_log_source_references", []):
                dc = by_id.get(ref.get("x_mitre_data_component_ref", ""))
                dcid = _live_attack_id(dc)
                if not dcid:
                    continue
                res.components[dcid] = {"id": dcid, "name": dc.get("name", "").strip(), "description": _desc(dc)}
                p = pairs.setdefault((kept[r["target_ref"]], dcid),
                                     {"strategies": set(), "analytics": set(), "platforms": set(), "logs": set()})
                p["strategies"].add(sid)
                if anid:
                    p["analytics"].add(anid)
                p["platforms"].update(an.get("x_mitre_platforms", []))
                if ref.get("name"):
                    p["logs"].add((ref["name"].strip(), (ref.get("channel") or "").strip()))
    for (tid, dcid), p in pairs.items():
        strategies = sorted(p["strategies"])
        res.edges.append({"from": tid, "rel": "탐지", "to": dcid, "via": {
            "strategy": strategies[0], "analytics": sorted(p["analytics"]),
            "platforms": sorted(p["platforms"]),
            "log_sources": [{"name": n, "channel": c} for n, c in sorted(p["logs"])[:MAX_LOG_SOURCES]]}})
    return res
