"""`plantkb build`: 캐시의 원본만 읽어 kb-pack을 만든다(네트워크 없음, 같은 원본이면 바이트까지 같다).

만드는 파일: cards.jsonl · redirects.json · manifest.json · NOTICE.md.
읽는 곳은 `plant/tools/kb/` 안(sources, .cache, kb-pack)뿐이다. 시각은 어디에도 넣지 않는다.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import mdcards, stix
from .fetch import cache_path, license_path, load_lock, sha256_bytes
from .filters import FIELD_RULE, leftover, scrub
from .paths import CACHE_DIR, LOCK_FILE, PACK_DIR
from .sources import Source, load_sources
from .textutil import TEXT_LIMIT


class BuildError(Exception):
    pass


def _jdump(obj, indent=None) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=indent, separators=(",", ":") if indent is None else None)


def _write(path: Path, text: str) -> bytes:
    data = text.encode("utf-8")
    path.write_bytes(data)
    return data


def build_pack(sources: list[Source] | None = None, cache_dir: Path = CACHE_DIR, lock: dict | None = None,
               lock_path: Path = LOCK_FILE, out_dir: Path = PACK_DIR, log=print) -> dict:
    sources = sources if sources is not None else load_sources()
    lock = lock if lock is not None else load_lock(lock_path)

    cards: list[dict] = []
    redirects: dict[str, str] = {}
    src_info: list[dict] = []
    dropped: list[dict] = []
    extra_stats: dict[str, dict] = {}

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
    manifest = {
        "pack_hash": pack_hash,
        "cards_sha256": sha256_bytes(cards_bytes), "redirects_sha256": sha256_bytes(red_bytes),
        "sources": src_info,
        "cards": {"total": len(cards), "by_area": dict(sorted(by_area.items())),
                  "by_source": {x["key"]: x["cards"] for x in src_info}},
        "stats": extra_stats,
        "dropped": dropped,
        "redirects": len(redirects),
    }
    _write(out_dir / "manifest.json", _jdump(manifest, indent=1) + "\n")
    _write(out_dir / "NOTICE.md", _notice(sources, cache_dir))
    log(f"카드 {len(cards)}장, 리다이렉트 {len(redirects)}건, 뺀 카드 {len(dropped)}장")
    return manifest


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
