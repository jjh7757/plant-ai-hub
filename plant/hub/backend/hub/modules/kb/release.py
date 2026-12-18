"""지식 자료의 판: 싣기(`hub kb load`), 적용(`hub kb apply`·화면 API), 검색 색인 (AI 16 6·7절).

```
반입 단말: plantkb fetch → build → kb-pack(cards.jsonl·redirects.json·manifest.json·NOTICE.md)
   ▼ 파일로 옮김
허브: hub kb load --dir D --by 사번 → 대기 ──(실은 사람이 아닌 IT-OPS가 적용)──▶ 적용 ──▶ kb.search
```

- 싣기: `manifest.json`의 `pack_hash`를 카드·리다이렉트 파일에서 **다시 계산**해 다르면 거절한다(만들기 도구 `plantkb/build.py`와 같은 식).
  카드 글(제목·본문·찾기용 글)마다 허브의 주입 의심 검사(`tl/route.py` `is_suspect`)를 다시 돌려 하나라도 걸리면 **그 판 전체를 거절**하고 걸린 번호를 알린다.
  감사 `지식반입`. 거절도 남긴다.
- 적용: 실은 사람과 같으면 거절(`same_person`, 사내 모델 반입과 같은 규칙), 사번이 있는 IT-OPS 사용자만. 앞의 `적용` 판은 `지난`이 된다. 감사 `지식적용`.
- 색인: 판마다 `search.Index`를 한 번 만들어 둔다(판의 카드는 바뀌지 않는다).
- 관계(2단계, 5절): 묶음에 `edges.jsonl`·`components.json`·`mitigations.json`·`map.json`이 있으면 함께 싣는다(`kb_graph`·`kb_edge`).
  `manifest.graph.graph_hash`를 다시 계산해 다르면 거절하고 관계의 글도 주입 의심 검사를 한다. 판의 식별값은 `release_hash`(관계가 없으면 카드 해시 그대로,
  있으면 두 해시를 합친 값)라 같은 카드라도 관계가 다르면 새 판이다. 실은 사람 ≠ 적용한 사람 규칙은 같다.
- (기법, 기록 요소) 짝 `pairs.json`(있을 때만, `kb_pair`): `graph_hash`는 묶음에 든 관계 파일 모두의 해시라서(만들기 도구와 같은 식),
  짝이 있는 판은 `pairs.json`까지 넣어 다시 계산하고, 파일이 없는 옛 판은 지금처럼 넷으로 계산한다. 짝마다 기법이 카드에 있고,
  기록 요소가 관계에 있고, 그 기법 → 그 기록 요소의 탐지 관계가 직접 있고, 값이 짝 표의 값이어야 하며 note도 주입 의심 검사를 거친다.
- 수집 방법 조건 `method`(짝 표·짝의 선택 칸, `plant/tools/kb/eval/ROUND5.md`): 있으면 그 기록 종류에 수집기가 쓰는 방법 낱말이어야 한다(`METHODS`,
  만들기 도구 `plantkb/build.py`와 같은 표). `없음`·`미정` 줄에는 쓸 수 없다. 짝의 것은 `kb_pair.method`에 둔다.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from ..tl.route import is_suspect
from .models import ST_ACTIVE, ST_PAST, ST_PENDING, KbDoc, KbEdge, KbGraph, KbPair, KbRelease
from .search import Index

AREAS = ("보안", "운영")
FIELD_RULE = re.compile(r"^[\w가-힣.:/@\-]{1,100}$")  # 운영 칸(번호·원본·판). plantkb/filters.py와 같다
TEXT_MAX, TITLE_MAX, INDEX_MAX, URL_MAX = 1000, 500, 20_000, 500
MAX_CARDS = 20_000
SUSPECT_SHOW = 20  # 거절할 때 알리는 번호 수


class KbLoadError(Exception):
    def __init__(self, message: str, problems: list[str] | None = None):
        super().__init__(message)
        self.message = message
        self.problems = problems or []


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pack_hash(cards_bytes: bytes, redirects_bytes: bytes) -> str:
    """`plantkb/build.py`와 같은 식: sha256("cards:<cards.jsonl sha256>\\nredirects:<redirects.json sha256>\\n")."""
    return _sha(("cards:" + _sha(cards_bytes) + "\nredirects:" + _sha(redirects_bytes) + "\n").encode())


GRAPH_FILES = ("components.json", "edges.jsonl", "map.json", "mitigations.json")
PAIR_FILE = "pairs.json"  # 있을 때만(짝이 없는 묶음은 이 파일을 만들지 않는다)
RELS = ("상위", "탐지", "완화")
MAP_RECORDS = ("로그", "변경", "프로세스", "로그인", "통신", "반출", "없음", "미정")
# 기록 종류마다 쓸 수 있는 수집 방법 낱말(`plantkb/build.py`의 METHODS와 같다. 시험이 두 파일을 견준다)
METHODS: dict[str, tuple[str, ...]] = {
    "통신": ("방화벽로그",),
    "로그": ("컨테이너로그", "파일"),
    "로그인": ("컨테이너로그", "DB이력"),
    "변경": ("설정파일", "컨테이너이벤트"),
    "프로세스": ("프로세스목록",),
    "반출": ("판정기록",),
}
MAX_EDGES, MAX_NODES = 50_000, 5_000


def graph_hash(files: dict[str, bytes]) -> str:
    """`plantkb/build.py`의 `_write_graph`와 같은 식: sha256(이름 차례로 "<파일 이름>:<sha256>\\n"을 이은 글). 묶음에 든 관계 파일 모두(짝이 있으면 `pairs.json`도)."""
    return _sha("".join(f"{n}:{_sha(files[n])}\n" for n in sorted(files)).encode())


def release_hash(card_hash: str, g_hash: str | None) -> str:
    """판의 식별값. 관계가 없으면 카드 해시 그대로다(1단계에서 실은 판의 해시·화면·시험이 바뀌지 않게).
    관계가 있으면 두 해시를 합친다: 같은 카드라도 관계가 다르면 새 판이다."""
    if g_hash is None:
        return card_hash
    return _sha(("pack:" + card_hash + "\ngraph:" + g_hash + "\n").encode())


# ---------------------------------------------------------------- 싣기


def read_pack(pack_dir: Path) -> tuple[str, list[dict], dict[str, str], list[dict], dict | None]:
    """kb-pack 폴더를 읽고 검사한다. (pack_hash, 카드, 리다이렉트, 원본 목록, 관계 또는 None). 맞지 않으면 `KbLoadError`."""
    try:
        manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
        cards_bytes = (pack_dir / "cards.jsonl").read_bytes()
        red_bytes = (pack_dir / "redirects.json").read_bytes()
    except (OSError, ValueError) as e:
        raise KbLoadError(f"kb-pack을 읽지 못했습니다: {type(e).__name__}") from None
    if not isinstance(manifest, dict):
        raise KbLoadError("manifest.json의 모양이 틀렸습니다.")
    h = pack_hash(cards_bytes, red_bytes)
    if manifest.get("pack_hash") != h:
        raise KbLoadError(f"pack_hash가 다릅니다. manifest {str(manifest.get('pack_hash'))[:12]} · 다시 계산 {h[:12]}. 옮기는 도중 바뀐 묶음은 싣지 않습니다.")
    if manifest.get("cards_sha256") not in (None, _sha(cards_bytes)) or manifest.get("redirects_sha256") not in (None, _sha(red_bytes)):
        raise KbLoadError("manifest의 파일 해시가 파일과 다릅니다.")
    sources = []
    for x in manifest.get("sources") or []:
        if not isinstance(x, dict) or not all(isinstance(x.get(k), str) and x.get(k) for k in ("key", "name", "version")):
            raise KbLoadError("manifest의 원본 목록(sources) 모양이 틀렸습니다.")
        if not FIELD_RULE.fullmatch(x["key"]) or not FIELD_RULE.fullmatch(x["version"]) or len(x["name"]) > 80 or is_suspect(x["name"]):
            raise KbLoadError(f"원본 칸이 규칙에 맞지 않습니다: {x['key'][:40]}")
        sources.append({"key": x["key"], "name": x["name"], "version": x["version"], "license": str(x.get("license") or "")[:100]})
    if not sources:
        raise KbLoadError("manifest에 원본 목록이 없습니다.")
    keys = {x["key"]: x["version"] for x in sources}
    try:
        cards = [json.loads(ln) for ln in cards_bytes.decode("utf-8").splitlines() if ln.strip()]
        redirects = json.loads(red_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise KbLoadError("cards.jsonl이나 redirects.json이 UTF-8 JSON이 아닙니다.") from None
    if not isinstance(redirects, dict) or not all(isinstance(k, str) and isinstance(v, str) and FIELD_RULE.fullmatch(k) and FIELD_RULE.fullmatch(v)
                                                  for k, v in redirects.items()):
        raise KbLoadError("redirects.json의 모양이 틀렸습니다.")
    if not cards or len(cards) > MAX_CARDS:
        raise KbLoadError(f"카드 수가 맞지 않습니다({len(cards)}).")
    total = (manifest.get("cards") or {}).get("total") if isinstance(manifest.get("cards"), dict) else None
    if total is not None and total != len(cards):
        raise KbLoadError(f"manifest의 카드 수({total})와 파일의 카드 수({len(cards)})가 다릅니다.")
    problems, suspects, seen = [], [], set()
    for i, c in enumerate(cards, 1):
        if not isinstance(c, dict):
            problems.append(f"{i}번째 줄: 객체가 아님")
            continue
        cid = c.get("id")
        if not isinstance(cid, str) or not FIELD_RULE.fullmatch(cid) or cid in seen:
            problems.append(f"{i}번째 줄: 번호가 없거나 규칙에 맞지 않거나 겹침")
            continue
        seen.add(cid)
        texts = {k: c.get(k) for k in ("title", "text", "index_text")}
        if not all(isinstance(v, str) and v.strip() for v in texts.values()):
            problems.append(f"{cid}: 제목·본문·찾기용 글이 비었음")
        elif len(texts["title"]) > TITLE_MAX or len(texts["text"]) > TEXT_MAX or len(texts["index_text"]) > INDEX_MAX:
            problems.append(f"{cid}: 글이 너무 김")
        if c.get("area") not in AREAS or c.get("source") not in keys or c.get("version") != keys.get(c.get("source")):
            problems.append(f"{cid}: 영역·원본·판이 manifest와 맞지 않음")
        url = c.get("url")
        if url is not None and (not isinstance(url, str) or len(url) > URL_MAX or not url.startswith("https://")):
            problems.append(f"{cid}: 원문 주소 모양이 틀림")
        if any(is_suspect(v) for v in texts.values() if isinstance(v, str)):  # 7절: 카드 글도 주입 의심 검사를 거친다
            suspects.append(cid)
    if suspects:
        more = f" …외 {len(suspects) - SUSPECT_SHOW}장" if len(suspects) > SUSPECT_SHOW else ""
        raise KbLoadError(f"주입 의심 낱말·주소가 든 카드가 {len(suspects)}장 있어 이 판 전체를 싣지 않습니다: {', '.join(suspects[:SUSPECT_SHOW])}{more}",
                          [f"의심: {x}" for x in suspects])
    if problems:
        raise KbLoadError(f"카드 {len(problems)}장이 규칙에 맞지 않아 싣지 않습니다.", problems)
    return h, cards, redirects, sources, read_graph(pack_dir, manifest, seen)


def _texts(v: Any) -> list[str]:
    """JSON 값 속의 글 전부(주입 의심 검사용)."""
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [t for x in v.values() for t in _texts(x)]
    if isinstance(v, list):
        return [t for x in v for t in _texts(x)]
    return []


def _short(v: Any, n: int = 200) -> bool:
    return isinstance(v, str) and 0 < len(v) <= n


def _method_ok(row: dict) -> bool:
    """선택 칸 `method`: 없으면 맞음, 있으면 그 줄의 기록 종류에 쓰는 방법 낱말."""
    return "method" not in row or row["method"] in METHODS.get(row.get("record"), ())


def read_graph(pack_dir: Path, manifest: dict, card_ids: set[str]) -> dict | None:
    """관계 파일(5절)을 읽고 검사한다. 묶음에 관계가 없으면 None(1단계 묶음). 맞지 않으면 `KbLoadError`.
    `manifest.graph.graph_hash`를 파일에서 다시 계산해 다르면 거절하고, 관계의 글(기록 요소 이름·설명, 완화책 이름, 짝 표의 이름·note,
    탐지가 거쳐 온 기록 이름)도 카드처럼 주입 의심 검사를 해 하나라도 걸리면 판 전체를 거절한다."""
    meta = manifest.get("graph")
    present = [n for n in GRAPH_FILES if (pack_dir / n).exists()]
    if meta is None and not present:
        return None
    if not isinstance(meta, dict) or not isinstance(meta.get("graph_hash"), str):
        raise KbLoadError("관계 파일이 있는데 manifest에 graph_hash가 없습니다. 관계를 확인할 수 없는 묶음은 싣지 않습니다.")
    if len(present) != len(GRAPH_FILES):
        raise KbLoadError(f"관계 파일이 모자랍니다: {', '.join(n for n in GRAPH_FILES if n not in present)}")
    files = {n: (pack_dir / n).read_bytes() for n in GRAPH_FILES}
    if (pack_dir / PAIR_FILE).exists():
        files[PAIR_FILE] = (pack_dir / PAIR_FILE).read_bytes()
    g = graph_hash(files)
    if meta["graph_hash"] != g:
        raise KbLoadError(f"graph_hash가 다릅니다. manifest {meta['graph_hash'][:12]} · 다시 계산 {g[:12]}. 옮기는 도중 바뀐 관계는 싣지 않습니다.")
    fs = meta.get("file_sha256")
    if isinstance(fs, dict) and any(fs.get(n) not in (None, _sha(b)) for n, b in files.items()):
        raise KbLoadError("manifest의 관계 파일 해시가 파일과 다릅니다.")
    try:
        edges = [json.loads(ln) for ln in files["edges.jsonl"].decode("utf-8").splitlines() if ln.strip()]
        comps, mits, mapping = (json.loads(files[n].decode("utf-8")) for n in ("components.json", "mitigations.json", "map.json"))
        pairs = json.loads(files[PAIR_FILE].decode("utf-8")) if PAIR_FILE in files else []
    except (UnicodeDecodeError, ValueError):
        raise KbLoadError("관계 파일이 UTF-8 JSON이 아닙니다.") from None
    if (not all(isinstance(x, list) for x in (comps, mits, mapping, pairs)) or len(edges) > MAX_EDGES
            or max(len(comps), len(mits), len(mapping), len(pairs)) > MAX_NODES):
        raise KbLoadError("관계 파일의 모양이나 크기가 맞지 않습니다.")
    problems, suspects = [], []

    def check(kind: str, i: int, row: Any, ok: bool) -> None:
        if not ok:
            problems.append(f"{kind} {i}번째: 모양이 틀림")
        elif any(is_suspect(t) for t in _texts(row)):
            suspects.append(f"{kind} {row.get('id') or row.get('from') or i}")

    for i, c in enumerate(comps, 1):
        check("기록 요소", i, c, isinstance(c, dict) and isinstance(c.get("id"), str) and bool(FIELD_RULE.fullmatch(c["id"])) and _short(c.get("name"))
              and isinstance(c.get("description", ""), str) and len(c.get("description", "")) <= 1000)
    for i, m in enumerate(mits, 1):
        check("완화책", i, m, isinstance(m, dict) and isinstance(m.get("id"), str) and bool(FIELD_RULE.fullmatch(m["id"])) and _short(m.get("name")))
    for i, m in enumerate(mapping, 1):
        check("짝 표", i, m, isinstance(m, dict) and isinstance(m.get("id"), str) and bool(FIELD_RULE.fullmatch(m["id"])) and m.get("record") in MAP_RECORDS
              and isinstance(m.get("name", ""), str) and len(m.get("name", "")) <= 200 and isinstance(m.get("note", ""), str) and len(m.get("note", "")) <= 300
              and _method_ok(m))
    comp_ids, mit_ids = {c.get("id") for c in comps if isinstance(c, dict)}, {m.get("id") for m in mits if isinstance(m, dict)}
    for i, e in enumerate(edges, 1):
        ok = (isinstance(e, dict) and e.get("rel") in RELS and all(isinstance(e.get(k), str) and FIELD_RULE.fullmatch(e[k]) for k in ("from", "to")))
        if ok and e["rel"] == "탐지":
            v = e.get("via")
            ok = (isinstance(v, dict) and e["from"] in card_ids and e["to"] in comp_ids and _short(v.get("strategy"), 100)
                  and all(isinstance(v.get(k), list) for k in ("analytics", "platforms", "log_sources"))
                  and all(_short(x, 100) for x in [*v["analytics"], *v["platforms"]])
                  and all(isinstance(x, dict) and _short(x.get("name"), 200) and isinstance(x.get("channel", ""), str) and len(x.get("channel", "")) <= 500
                          for x in v["log_sources"]))
        elif ok and e["rel"] == "상위":
            ok = e["from"] in card_ids and e["to"] in card_ids
        elif ok:
            ok = e["from"] in mit_ids and e["to"] in card_ids
        check("관계", i, e, bool(ok))
    det = {(e["from"], e["to"]) for e in edges if isinstance(e, dict) and e.get("rel") == "탐지"}
    seen_pairs: set[tuple] = set()
    for i, p in enumerate(pairs, 1):
        ok = (isinstance(p, dict) and all(isinstance(p.get(k), str) and FIELD_RULE.fullmatch(p[k]) for k in ("technique", "component"))
              and p.get("record") in MAP_RECORDS and p.get("record") != "미정" and isinstance(p.get("note", ""), str) and len(p.get("note", "")) <= 300
              and _method_ok(p))
        if ok:
            key = (p["technique"], p["component"])
            ok = p["technique"] in card_ids and p["component"] in comp_ids and key in det and key not in seen_pairs  # 탐지 관계가 직접 있는 짝만
            seen_pairs.add(key)
        if not ok:
            problems.append(f"짝 {i}번째: 모양이 틀리거나 관계에 없는 짝")
        elif any(is_suspect(t) for t in _texts(p)):
            suspects.append(f"짝 {p['technique']}·{p['component']}")
    if suspects:
        more = f" …외 {len(suspects) - SUSPECT_SHOW}개" if len(suspects) > SUSPECT_SHOW else ""
        raise KbLoadError(f"주입 의심 낱말·주소가 든 관계 글이 {len(suspects)}개 있어 이 판 전체를 싣지 않습니다: {', '.join(suspects[:SUSPECT_SHOW])}{more}",
                          [f"의심: {x}" for x in suspects])
    if problems:
        raise KbLoadError(f"관계 {len(problems)}개가 규칙에 맞지 않아 싣지 않습니다.", problems)
    if not comp_ids <= {m["id"] for m in mapping}:
        raise KbLoadError("짝 표(map.json)에 없는 기록 요소가 있습니다.")
    return {"graph_hash": g, "edges": edges, "components": comps, "mitigations": mits, "mapping": mapping, "pairs": pairs}


def load(database, pack_dir: Path, by: str) -> KbRelease:
    """kb-pack을 `대기` 판으로 싣는다. 거절해도 감사 `지식반입`을 남긴다."""
    from ..au import services as au

    by = (by or "").strip()[:50]
    if not by:
        raise KbLoadError("실은 사람(--by 사번)이 있어야 합니다.")
    try:
        card_h, cards, redirects, sources, graph = read_pack(pack_dir)
        h = release_hash(card_h, graph["graph_hash"] if graph else None)  # 판의 식별값(관계가 없으면 카드 해시 그대로)
        with database.session() as s:
            old = s.scalars(select(KbRelease).where(KbRelease.pack_hash == h)).first()
            if old is not None:
                raise KbLoadError(f"이미 실은 판입니다({h[:12]}, 상태 {old.status}).")
            now = clock.now()
            row = KbRelease(pack_hash=h, sources=json.dumps(sources, ensure_ascii=False), redirects=json.dumps(redirects, ensure_ascii=False),
                            card_count=len(cards), status=ST_PENDING, loaded_by=by, loaded_at=now)
            s.add(row)
            s.add_all(KbDoc(pack_hash=h, doc_id=c["id"], area=c["area"], title=c["title"], text=c["text"], index_text=c["index_text"],
                            source=c["source"], url=c.get("url") or None, license=str(c.get("license") or "")[:100] or None) for c in cards)
            extra: dict[str, Any] = {}
            if graph is not None:
                s.add(KbGraph(pack_hash=h, card_hash=card_h, graph_hash=graph["graph_hash"], edge_count=len(graph["edges"]),
                              components=json.dumps(graph["components"], ensure_ascii=False),
                              mitigations=json.dumps(graph["mitigations"], ensure_ascii=False),
                              mapping=json.dumps(graph["mapping"], ensure_ascii=False)))
                s.add_all(KbEdge(pack_hash=h, src=e["from"], rel=e["rel"], dst=e["to"],
                                 via=json.dumps(e["via"], ensure_ascii=False, sort_keys=True) if e.get("via") is not None else None)
                          for e in graph["edges"])
                s.add_all(KbPair(pack_hash=h, technique=p["technique"], component=p["component"], record=p["record"], note=p.get("note", ""),
                                 method=p.get("method"))
                          for p in graph["pairs"])
                rels: dict[str, int] = {}
                for e in graph["edges"]:
                    rels[e["rel"]] = rels.get(e["rel"], 0) + 1
                extra = {"card_hash": card_h, "graph_hash": graph["graph_hash"], "edges": dict(sorted(rels.items())),
                         "components": len(graph["components"]), "mitigations": len(graph["mitigations"]),
                         **({"pairs": len(graph["pairs"])} if graph["pairs"] else {})}
            s.flush()
            au.record("지식반입", actor_kind=au.PERSON, actor_id=by, target=f"kb_release {h[:12]}", result="대기",
                      detail={"pack_hash": h, "cards": len(cards), "redirects": len(redirects),
                              "sources": [{"key": x["key"], "version": x["version"]} for x in sources], **extra}, session=s)
            s.expunge(row)
            return row
    except KbLoadError as e:
        au.record("지식반입", actor_kind=au.PERSON, actor_id=by, target="kb_release", result="거절",
                  detail={"reason": e.message[:300], "dir": pack_dir.name})
        raise


# ---------------------------------------------------------------- 적용


def by_prefix(s: Session, prefix: str) -> KbRelease:
    p = (prefix or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{8,64}", p):
        raise Invalid("해시 앞 8자 이상(소문자 16진)을 주십시오.", code="invalid_args")
    rows = list(s.scalars(select(KbRelease).where(KbRelease.pack_hash.like(p + "%"))))
    if not rows:
        raise NotFound("그 해시의 판이 없습니다.")
    if len(rows) > 1:
        raise Conflict("앞부분이 같은 판이 여럿입니다. 더 길게 주십시오.", code="ambiguous")
    return rows[0]


def active(s: Session) -> KbRelease | None:
    return s.scalars(select(KbRelease).where(KbRelease.status == ST_ACTIVE).order_by(KbRelease.release_seq.desc())).first()


def releases(s: Session) -> list[KbRelease]:
    return list(s.scalars(select(KbRelease).order_by(KbRelease.release_seq.desc())))


def _same(a: str | None, b: str | None) -> bool:
    return bool((a or "").strip()) and (a or "").strip().lower() == (b or "").strip().lower()


def itops_user(s: Session, emp_no: str) -> bool:
    """사번이 있는 사용 중인 IT-OPS 사용자인가(화면 API는 로그인 단계에서, 명령은 여기서 본다)."""
    from ..sy.models import SyUser
    from ..sy.services import IT_OPS, user_groups

    u = s.scalars(select(SyUser).where(SyUser.emp_no == (emp_no or "").strip())).first()
    return u is not None and IT_OPS in user_groups(s, u.user_seq)


def check_apply(s: Session, row: KbRelease, by: str) -> None:
    """화면 버튼과 인증번호 보내기 전에도 같은 검사를 한다(규칙은 서버가 지킨다)."""
    if row.status == ST_ACTIVE:
        raise Conflict("이미 적용된 판입니다.", code="already_active")
    if _same(row.loaded_by, by):
        raise Conflict("판을 실은 사람은 적용할 수 없습니다(실은 사람 ≠ 적용한 사람, AI 16 6절).", code="same_person")
    if not itops_user(s, by):
        raise Forbidden("사번이 있는 IT-OPS 사용자만 지식 자료를 적용할 수 있습니다.", code="approver_not_allowed")


def apply(s: Session, prefix: str, by: str, *, via: str, mfa_at: Any = None) -> tuple[KbRelease, KbRelease | None]:
    """`대기`(또는 되돌릴 `지난`) 판을 적용한다. 적용된 판은 늘 하나다. (적용한 판, 앞 판)."""
    from ..au import services as au

    row = by_prefix(s, prefix)
    by = (by or "").strip()[:50]
    try:
        check_apply(s, row, by)
    except (Conflict, Forbidden) as e:  # 거절도 남긴다(부른 쪽의 세션은 되돌려지므로 따로 쓴다)
        au.record("지식적용", actor_kind=au.PERSON, actor_id=by or "-", target=f"kb_release {row.pack_hash[:12]}", result="거절",
                  detail={"code": e.code, "via": via, "loaded_by": row.loaded_by})
        raise
    prev = active(s)
    now = clock.now()
    if prev is not None:
        prev.status, prev.past_at = ST_PAST, now
        s.flush()
    row.status, row.applied_by, row.applied_at, row.past_at = ST_ACTIVE, by, now, None
    s.flush()
    au.record("지식적용", actor_kind=au.PERSON, actor_id=by, target=f"kb_release {row.pack_hash[:12]}", result="적용",
              detail={"pack_hash": row.pack_hash, "prev_hash": prev.pack_hash if prev else None, "cards": row.card_count,
                      "loaded_by": row.loaded_by, "via": via, "mfa_at": mfa_at.isoformat() if hasattr(mfa_at, "isoformat") else None}, session=s)
    return row, prev


# ---------------------------------------------------------------- 보이기


def sources_of(row: KbRelease) -> list[dict]:
    try:
        v = json.loads(row.sources or "[]")
    except ValueError:
        return []
    return v if isinstance(v, list) else []


def source_names(row: KbRelease) -> list[str]:
    """`MITRE ATT&CK Enterprise 20.1` 꼴."""
    return [f"{x.get('name')} {x.get('version')}" for x in sources_of(row) if isinstance(x, dict)]


def release_json(row: KbRelease) -> dict:
    iso = lambda t: t.isoformat(timespec="seconds") if t else None  # noqa: E731
    return {"hash": row.pack_hash, "short": row.pack_hash[:12], "status": row.status, "cards": row.card_count,
            "sources": [{k: x.get(k) for k in ("key", "name", "version", "license")} for x in sources_of(row) if isinstance(x, dict)],
            "loaded_by": row.loaded_by, "loaded_at": iso(row.loaded_at), "applied_by": row.applied_by, "applied_at": iso(row.applied_at),
            "past_at": iso(row.past_at)}


# ---------------------------------------------------------------- 색인

_INDEX: dict[str, tuple[Index, dict[str, dict]]] = {}


def index_for(s: Session, row: KbRelease) -> tuple[Index, dict[str, dict]]:
    """판의 검색 색인과 번호 → 카드. 판의 카드는 바뀌지 않으므로 한 번 만들어 둔다."""
    got = _INDEX.get(row.pack_hash)
    if got is not None:
        return got
    versions = {x.get("key"): x.get("version") for x in sources_of(row) if isinstance(x, dict)}
    cards = [{"id": d.doc_id, "area": d.area, "title": d.title, "text": d.text, "index_text": d.index_text, "source": d.source,
              "version": versions.get(d.source), "url": d.url or ""}
             for d in s.scalars(select(KbDoc).where(KbDoc.pack_hash == row.pack_hash).order_by(KbDoc.doc_id))]
    try:
        redirects = json.loads(row.redirects or "{}")
    except ValueError:
        redirects = {}
    got = (Index(cards, redirects), {c["id"]: c for c in cards})
    if len(_INDEX) > 4:
        _INDEX.clear()
    _INDEX[row.pack_hash] = got
    return got


# ---------------------------------------------------------------- 관계(2단계)

_GRAPH: dict[str, Any] = {}


def graph_of(s: Session, row: KbRelease | None):
    """판의 관계 조회(`graph.Graph`, `plantkb/graph.py`와 같은 코드). 관계가 없는 판이면 None. 판의 관계는 바뀌지 않으므로 한 번 만들어 둔다."""
    from .graph import Graph

    if row is None:
        return None
    if row.pack_hash in _GRAPH:
        return _GRAPH[row.pack_hash]
    kg = s.scalars(select(KbGraph).where(KbGraph.pack_hash == row.pack_hash)).first()
    if kg is None:
        return None
    titles = dict(s.execute(select(KbDoc.doc_id, KbDoc.title).where(KbDoc.pack_hash == row.pack_hash)).all())
    edges = [{"from": e.src, "rel": e.rel, "to": e.dst, **({"via": json.loads(e.via)} if e.via else {})}
             for e in s.scalars(select(KbEdge).where(KbEdge.pack_hash == row.pack_hash).order_by(KbEdge.kb_edge_seq))]
    try:
        redirects = json.loads(row.redirects or "{}")
    except ValueError:
        redirects = {}
    pairs = [{"technique": p.technique, "component": p.component, "record": p.record, "note": p.note, **({"method": p.method} if p.method else {})}
             for p in s.scalars(select(KbPair).where(KbPair.pack_hash == row.pack_hash).order_by(KbPair.kb_pair_seq))]
    g = Graph(titles, redirects, edges, {c["id"]: c for c in json.loads(kg.components)}, {m["id"]: m for m in json.loads(kg.mitigations)},
              {m["id"]: m for m in json.loads(kg.mapping)}, pairs)
    if len(_GRAPH) > 4:
        _GRAPH.clear()
    _GRAPH[row.pack_hash] = g
    return g


def has_graph(s: Session, row: KbRelease | None) -> bool:
    if row is None:
        return False
    return row.pack_hash in _GRAPH or s.scalars(select(KbGraph.kb_graph_seq).where(KbGraph.pack_hash == row.pack_hash)).first() is not None


def graph_json(s: Session, row: KbRelease) -> dict | None:
    """판 목록·명령에 보일 관계 요약. 관계가 없으면 None. (기법, 기록 요소) 짝이 있는 판만 `pairs`(수)가 붙는다."""
    kg = s.scalars(select(KbGraph).where(KbGraph.pack_hash == row.pack_hash)).first()
    if kg is None:
        return None
    n = len(s.scalars(select(KbPair.kb_pair_seq).where(KbPair.pack_hash == row.pack_hash)).all())
    return {"card_hash": kg.card_hash, "graph_hash": kg.graph_hash, "edges": kg.edge_count, **({"pairs": n} if n else {})}
