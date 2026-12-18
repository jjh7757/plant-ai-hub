"""`plantkb build`: 캐시의 원본만 읽어 kb-pack을 만든다(네트워크 없음, 같은 원본이면 바이트까지 같다).

만드는 파일: cards.jsonl · redirects.json · manifest.json · NOTICE.md,
그리고 관계: edges.jsonl · components.json · mitigations.json · map.json(짝 표 `sources/kb-map.toml`을 검사해 실은 것),
짝 표에 (기법, 기록 요소) 짝 `[[pair]]`가 있으면 pairs.json도.
`[[component]]`·`[[pair]]`의 선택 칸 `method`(수집 방법 조건, `eval/ROUND5.md`)는 적힌 줄에만 실린다. 아무 줄에도 없으면
map.json·pairs.json은 그 칸이 생기기 전과 바이트까지 같다.
관계는 `pack_hash`에 들어가지 않는다(따로 `manifest.graph.graph_hash`). `graph_hash`는 실은 관계 파일 모두의 해시라서,
`[[pair]]`가 없으면 pairs.json을 쓰지 않고 manifest에도 적지 않아 짝 기능 전의 판과 바이트까지 같다.
읽는 곳은 `plant/tools/kb/` 안(sources, .cache, kb-pack)뿐이다. 시각은 어디에도 넣지 않는다.
"""

from __future__ import annotations

import hashlib
import json
import tomllib
from pathlib import Path

from . import mdcards, stix
from .fetch import cache_path, license_path, load_lock, sha256_bytes
from .filters import FIELD_RULE, leftover, scrub
from .paths import CACHE_DIR, LOCK_FILE, MAP_FILE, PACK_DIR
from .sources import Source, load_sources
from .textutil import TEXT_LIMIT, cut


class BuildError(Exception):
    pass


def _jdump(obj, indent=None) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=indent, separators=(",", ":") if indent is None else None)


def _write(path: Path, text: str) -> bytes:
    data = text.encode("utf-8")
    path.write_bytes(data)
    return data


def build_pack(sources: list[Source] | None = None, cache_dir: Path = CACHE_DIR, lock: dict | None = None,
               lock_path: Path = LOCK_FILE, out_dir: Path = PACK_DIR, log=print, map_path: Path | None = None) -> dict:
    """map_path가 None이면 짝 표를 검사하지 않고 기록 요소를 모두 "미정"으로 싣는다(시험·뼈대 만들기용). 명령줄은 MAP_FILE을 준다."""
    sources = sources if sources is not None else load_sources()
    lock = lock if lock is not None else load_lock(lock_path)

    cards: list[dict] = []
    redirects: dict[str, str] = {}
    src_info: list[dict] = []
    dropped: list[dict] = []
    extra_stats: dict[str, dict] = {}
    graph = stix.GraphResult()

    for s in sources:
        files_info = []
        for rel in s.files:
            url = s.file_url(rel)
            p = cache_path(s, rel, cache_dir)
            if url not in lock:
                raise BuildError(f"잠금 파일에 없다: {url}")
            if not p.exists():
                raise BuildError(f"캐시에 없다(먼저 fetch): {p.name}")
            h = sha256_bytes(p.read_bytes())
            if h != lock[url]["sha256"]:
                raise BuildError(f"캐시의 해시가 잠금과 다르다: {rel}")
            files_info.append({"file": rel, "sha256": h})
        lic = license_path(s, cache_dir)
        if s.license_url not in lock or not lic.exists() or sha256_bytes(lic.read_bytes()) != lock[s.license_url]["sha256"]:
            raise BuildError(f"이용 조건 파일이 없거나 잠금과 다르다: {s.key}")

        made: list[dict] = []
        if s.kind == "stix":
            for rel in s.files:
                r = stix.build_cards(stix.load_stix(cache_path(s, rel, cache_dir)), s.site)
                made.extend(r.cards)
                redirects.update(r.redirects)
                g = stix.extract_graph(stix.load_stix(cache_path(s, rel, cache_dir)))
                graph.edges.extend(g.edges)
                graph.components.update(g.components)
                graph.mitigations.update(g.mitigations)
                graph.techniques |= g.techniques
                extra_stats[s.key] = r.stats
        elif s.kind == "markdown":
            taken: set[str] = set()
            skipped = 0
            for rel in s.files:
                raw = cache_path(s, rel, cache_dir).read_text(encoding="utf-8")
                cs, sk = mdcards.build_cards(raw, rel, s.key, s.site, taken)
                made.extend(cs)
                skipped += sk
            extra_stats[s.key] = {"skipped_short": skipped}
        else:
            raise BuildError(f"알 수 없는 종류: {s.kind}")

        kept = 0
        for c in made:
            c.update({"area": s.area, "source": s.key, "version": s.version, "license": s.license})
            for k in ("text", "index_text", "title"):
                c[k] = scrub(c[k]).strip()
            if len(c["text"]) > TEXT_LIMIT:
                raise BuildError(f"text가 {TEXT_LIMIT}자를 넘음: {c['id']}")
            for k in ("id", "source", "version"):
                if not FIELD_RULE.fullmatch(c[k]):
                    raise BuildError(f"운영 칸 규칙에 맞지 않음: {k}={c[k]!r}")
            why = next((w for w in (leftover(c["title"]), leftover(c["text"]), leftover(c["index_text"])) if w), "")
            if why:
                dropped.append({"id": c["id"], "source": s.key, "reason": why})
                continue
            cards.append(c)
            kept += 1
        src_info.append({"key": s.key, "name": s.name, "version": s.version, "license": s.license,
                         "license_sha256": lock[s.license_url]["sha256"], "files": files_info, "cards": kept})

    ids = [c["id"] for c in cards]
    if len(ids) != len(set(ids)):
        dup = sorted({i for i in ids if ids.count(i) > 1})
        raise BuildError(f"카드 id가 겹침: {dup[:5]}")
    cards.sort(key=lambda c: c["id"])
    live = set(ids)
    redirects = {k: v for k, v in sorted(redirects.items()) if v in live and k not in live}
    dropped.sort(key=lambda d: d["id"])

    out_dir.mkdir(parents=True, exist_ok=True)
    cards_bytes = _write(out_dir / "cards.jsonl", "".join(_jdump(c) + "\n" for c in cards))
    red_bytes = _write(out_dir / "redirects.json", _jdump(redirects, indent=1) + "\n")
    pack_hash = hashlib.sha256(
        ("cards:" + sha256_bytes(cards_bytes) + "\nredirects:" + sha256_bytes(red_bytes) + "\n").encode()).hexdigest()

    by_area: dict[str, int] = {}
    for c in cards:
        by_area[c["area"]] = by_area.get(c["area"], 0) + 1
    graph_info = _write_graph(out_dir, graph, live & graph.techniques, map_path)
    manifest = {
        "pack_hash": pack_hash,
        "cards_sha256": sha256_bytes(cards_bytes), "redirects_sha256": sha256_bytes(red_bytes),
        "sources": src_info,
        "cards": {"total": len(cards), "by_area": dict(sorted(by_area.items())),
                  "by_source": {x["key"]: x["cards"] for x in src_info}},
        "stats": extra_stats,
        "dropped": dropped,
        "redirects": len(redirects),
        "graph": graph_info,
    }
    _write(out_dir / "manifest.json", _jdump(manifest, indent=1) + "\n")
    _write(out_dir / "NOTICE.md", _notice(sources, cache_dir))
    log(f"카드 {len(cards)}장, 리다이렉트 {len(redirects)}건, 뺀 카드 {len(dropped)}장")
    return manifest


RECORD_VALUES = ("로그", "변경", "프로세스", "로그인", "통신", "반출", "없음")
UNMAPPED = "미정"

# 수집 방법 조건 `method`에 쓸 수 있는 낱말: 기록 종류마다 수집기가 그 종류에 적는 방법(`plant/ops/collector/plantcollect/graph.py`의
# `mark(…, 종류, 방법)`). 자료 도구는 수집기를 import하지 않는다. 같은지는 시험(`test_method.py`)이 수집기 파일의 글을 읽어 본다.
METHODS: dict[str, tuple[str, ...]] = {
    "통신": ("방화벽로그",),
    "로그": ("컨테이너로그", "파일"),
    "로그인": ("컨테이너로그", "DB이력"),
    "변경": ("설정파일", "컨테이너이벤트"),
    "프로세스": ("프로세스목록",),
    "반출": ("판정기록",),
}


def _method(r: dict, rec: str, where: str) -> str | None:
    """선택 칸 `method`를 검사한다. 없으면 None. 기록 종류가 `없음`·미정이면 쓸 수 없고, 그 종류에 수집기가 쓰는 낱말이어야 한다."""
    if "method" not in r:
        return None
    m = r["method"]
    if not isinstance(m, str) or not m:
        raise BuildError(f"짝 표 {where}의 method가 글이 아니거나 비었다")
    if rec not in METHODS:
        raise BuildError(f"짝 표 {where}: record가 {rec or '미정(빈 글)'}이면 method를 쓸 수 없다")
    if m not in METHODS[rec]:
        raise BuildError(f"짝 표 {where}의 method가 잘못됨: {m!r} ({rec}에 쓸 수 있는 값: {', '.join(METHODS[rec])})")
    return m


def load_map(path: Path) -> list[dict]:
    """짝 표를 읽고 값을 검사한다. 빈 `record`는 그대로 둔다(싣을 때 "미정")."""
    if not path.exists():
        raise BuildError(f"짝 표가 없다: {path.name} (uv run plantkb map-skeleton 으로 뼈대를 만든다)")
    with open(path, "rb") as f:
        rows = tomllib.load(f).get("component", [])
    out, seen = [], set()
    for r in rows:
        cid = r.get("id", "")
        if not cid or cid in seen:
            raise BuildError(f"짝 표의 id가 없거나 겹침: {cid!r}")
        seen.add(cid)
        rec = r.get("record", "")
        if rec != "" and rec not in RECORD_VALUES:
            raise BuildError(f"짝 표 {cid}의 record가 잘못됨: {rec!r} (허용: {', '.join(RECORD_VALUES)} 또는 빈 글)")
        row = {"id": cid, "name": r.get("name", ""), "record": rec, "note": r.get("note", "")}
        if (m := _method(r, rec, cid)) is not None:
            row["method"] = m
        out.append(row)
    return out


PAIR_NOTE_MAX = 300  # 허브의 짝 표 note 한도(`hub/modules/kb/release.py`)와 같다


def load_pairs(path: Path) -> list[dict]:
    """짝 표의 `[[pair]]`(기법, 기록 요소 단위 짝)를 읽고 칸의 값만 검사한다. 관계와 맞는지는 `check_pairs`가 본다."""
    with open(path, "rb") as f:
        rows = tomllib.load(f).get("pair", [])
    out, seen = [], set()
    for i, r in enumerate(rows, 1):
        tid, cid, rec, note = r.get("technique", ""), r.get("component", ""), r.get("record", ""), r.get("note", "")
        if not isinstance(tid, str) or not isinstance(cid, str) or not tid or not cid:
            raise BuildError(f"짝 표 [[pair]] {i}번째: technique·component가 없다")
        key = (tid, cid)
        if key in seen:
            raise BuildError(f"짝 표 [[pair]]의 (technique, component)가 겹침: {tid}, {cid}")
        seen.add(key)
        if rec not in RECORD_VALUES:
            raise BuildError(f"짝 표 [[pair]] {tid}·{cid}의 record가 잘못됨: {rec!r} (허용: {', '.join(RECORD_VALUES)})")
        if not isinstance(note, str) or len(note) > PAIR_NOTE_MAX:
            raise BuildError(f"짝 표 [[pair]] {tid}·{cid}의 note가 글이 아니거나 {PAIR_NOTE_MAX}자를 넘음")
        row = {"technique": tid, "component": cid, "record": rec, "note": note}
        if (m := _method(r, rec, f"[[pair]] {tid}·{cid}")) is not None:
            row["method"] = m
        out.append(row)
    return out


def check_pairs(pairs: list[dict], live: set[str], comp_ids: set[str], det: set[tuple[str, str]]) -> None:
    """짝마다: 기법이 카드에 있고, 기록 요소가 관계에 있고, 그 기법 → 그 기록 요소의 탐지 관계가 **직접** 있어야 한다(상위에서 물려받은 것은 상위 번호로 적는다)."""
    for p in pairs:
        t, c = p["technique"], p["component"]
        if t not in live:
            raise BuildError(f"짝 표 [[pair]]의 기법이 카드에 없다: {t} (옛 번호면 새 번호로 적는다)")
        if c not in comp_ids:
            raise BuildError(f"짝 표 [[pair]]의 기록 요소가 관계에 없다: {c}")
        if (t, c) not in det:
            raise BuildError(f"짝 표 [[pair]] {t}·{c}: ATT&CK에 {t} → {c} 탐지 관계가 직접 없다(하위 기법이 물려받는 것이면 상위 번호로 적는다)")


def _write_graph(out_dir: Path, graph: "stix.GraphResult", live: set[str], map_path: Path | None) -> dict:
    """카드로 남은 기법의 관계만 남겨 edges·components·mitigations·map을 쓴다."""
    edges = []
    for e in graph.edges:
        if e["rel"] == "완화":
            ok = e["to"] in live
        else:
            ok = e["from"] in live and (e["rel"] != "상위" or e["to"] in live)
        if ok:
            edges.append(e)
    edges.sort(key=lambda e: (e["from"], e["rel"], e["to"]))
    det = [e for e in edges if e["rel"] == "탐지"]
    techs_of: dict[str, set[str]] = {}
    for e in det:
        techs_of.setdefault(e["to"], set()).add(e["from"])
    suspect = 0
    comps = []
    for cid in sorted(techs_of):
        c = graph.components[cid]
        desc = cut(scrub(c["description"]).strip(), 400)
        if leftover(desc) or leftover(c["name"]):
            suspect += 1
            desc = ""
        comps.append({"id": cid, "name": scrub(c["name"]).strip(), "description": desc, "techniques": len(techs_of[cid])})
    used = {e["from"] for e in edges if e["rel"] == "완화"}
    mits = [graph.mitigations[m] for m in sorted(used)]

    if map_path is None:
        table, pairs = [], []
    else:
        table = load_map(map_path)
        missing = sorted(set(techs_of) - {t["id"] for t in table})
        if missing:
            raise BuildError(f"짝 표에 없는 기록 요소가 {len(missing)}개 있다: {', '.join(missing[:8])} ... "
                             "(uv run plantkb map-skeleton --force 로 뼈대를 다시 만들어 맞춘다)")
        pairs = load_pairs(map_path)
        check_pairs(pairs, live, set(techs_of), {(e["from"], e["to"]) for e in det})
        pairs.sort(key=lambda p: (p["technique"], p["component"]))
    have = {t["id"]: t for t in table}
    mp = []
    for c in comps:
        h = have.get(c["id"], {})
        row = {"id": c["id"], "name": c["name"], "record": h.get("record") or UNMAPPED, "note": h.get("note", "")}
        if "method" in h:  # 칸이 있는 줄에만(없는 판은 칸이 생기기 전과 바이트까지 같다)
            row["method"] = h["method"]
        mp.append(row)
    unmapped = sum(1 for m in mp if m["record"] == UNMAPPED)

    parts = {
        "edges.jsonl": "".join(_jdump(e) + "\n" for e in edges),
        "components.json": _jdump(comps, indent=1) + "\n",
        "mitigations.json": _jdump(mits, indent=1) + "\n",
        "map.json": _jdump(mp, indent=1) + "\n",
    }
    if pairs:  # 짝이 없으면 파일도 해시도 manifest 칸도 없다(짝 기능 전의 판과 바이트까지 같게)
        parts["pairs.json"] = _jdump(pairs, indent=1) + "\n"
    else:
        (out_dir / "pairs.json").unlink(missing_ok=True)  # 앞서 만든 판의 것이 남지 않게
    hashes = {}
    for name, text in parts.items():
        hashes[name] = sha256_bytes(_write(out_dir / name, text))
    graph_hash = hashlib.sha256(("".join(f"{n}:{hashes[n]}\n" for n in sorted(hashes))).encode()).hexdigest()
    by_rel: dict[str, int] = {}
    for e in edges:
        by_rel[e["rel"]] = by_rel.get(e["rel"], 0) + 1
    has_det = {e["from"] for e in det}
    parent = {e["from"]: e["to"] for e in edges if e["rel"] == "상위"}
    no_det = sorted(t for t in live if t not in has_det)
    no_det_after = [t for t in no_det if parent.get(t) not in has_det]
    info = {"edges": dict(sorted(by_rel.items())), "components": len(comps), "mitigations": len(mits),
            "unmapped": unmapped, "map_sha256": sha256_bytes(map_path.read_bytes()) if map_path else None,
            "no_detection": len(no_det), "no_detection_after_inherit": len(no_det_after),
            "component_text_blanked": suspect, "file_sha256": dict(sorted(hashes.items())), "graph_hash": graph_hash}
    if pairs:
        info["pairs"] = len(pairs)
    return info


def _notice(sources: list[Source], cache_dir: Path) -> str:
    out = ["# 이용 조건과 출처", "",
           "이 폴더의 카드는 아래 공개 자료에서 만들었다. 원문을 소제목·기법 단위로 발췌하고 인용 표시·링크·그림·주소를 빼고 길이를 줄였다(고친 사실).", ""]
    for s in sources:
        out += [f"## {s.name}", "",
                f"- 판: {s.version}", f"- 이용 조건: {s.license}", f"- 조건 원문: {s.license_url}",
                f"- 표시: {s.notice}", f"- 원문 위치: {s.site}", ""]
    out += ["---", "", "# 이용 조건 전문", ""]
    for s in sources:
        text = license_path(s, cache_dir).read_text(encoding="utf-8").replace("\r\n", "\n").strip("\n")
        out += [f"## {s.name} — {s.license}", "", "```text", text, "```", ""]
    return "\n".join(out)
