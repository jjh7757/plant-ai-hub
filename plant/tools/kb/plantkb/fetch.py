"""`plantkb fetch`: pages.toml의 자료를 받아 `.cache/<key>/`에 두고 sources.lock과 맞춘다.

- 받는 주소는 pages.toml에서 나온 것뿐이다(`allowed_urls`). 그 밖의 주소는 거절한다.
- 잠금 파일에 이미 있는 주소는 받은 뒤 해시가 다르면 실패한다. 처음 받는 것만 `--update-lock`으로 적는다.
- 캐시에 있고 해시가 맞으면 다시 받지 않는다.
"""

from __future__ import annotations

import hashlib
import json
import urllib.request
from pathlib import Path

from .paths import CACHE_DIR, LICENSE_NAME, LOCK_FILE
from .sources import Source, allowed_urls, load_sources

USER_AGENT = "plantkb"


class FetchError(Exception):
    pass


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def load_lock(path: Path = LOCK_FILE) -> dict[str, dict]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8")).get("files", {})


def save_lock(files: dict[str, dict], path: Path = LOCK_FILE) -> None:
    doc = {"note": "plantkb fetch가 적은 잠금 파일. 주소마다 sha256과 크기. 받은 뒤 해시가 다르면 fetch가 실패한다.",
           "files": {k: files[k] for k in sorted(files)}}
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def cache_path(src: Source, rel: str, cache_dir: Path = CACHE_DIR) -> Path:
    return cache_dir / src.key / rel


def license_path(src: Source, cache_dir: Path = CACHE_DIR) -> Path:
    return cache_dir / src.key / LICENSE_NAME


def _download(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def fetch_all(update_lock: bool = False, sources: list[Source] | None = None, lock_path: Path = LOCK_FILE,
              cache_dir: Path = CACHE_DIR, downloader=_download, log=print) -> dict:
    """받기를 끝까지 돌린다. 돌려주는 값: {"downloaded": n, "cached": n, "bytes": 합계, "files": 총 파일 수}."""
    sources = sources if sources is not None else load_sources()
    allowed = allowed_urls(sources)
    lock = load_lock(lock_path)
    new_entries: dict[str, dict] = {}
    stat = {"downloaded": 0, "cached": 0, "bytes": 0, "files": 0}

    jobs: list[tuple[str, Path]] = []
    for s in sources:
        jobs.append((s.license_url, license_path(s, cache_dir)))
        for rel in s.files:
            jobs.append((s.file_url(rel), cache_path(s, rel, cache_dir)))

    for url, dest in jobs:
        if url not in allowed:
            raise FetchError(f"pages.toml에 없는 주소: {url}")
        want = (lock.get(url) or new_entries.get(url) or {}).get("sha256")
        if dest.exists():
            data = dest.read_bytes()
            if want and sha256_bytes(data) == want:
                stat["cached"] += 1
                stat["files"] += 1
                stat["bytes"] += len(data)
                continue
            if want:
                log(f"캐시의 해시가 잠금과 달라 다시 받는다: {dest.name}")
        log(f"받는 중: {url}")
        data = downloader(url)
        h = sha256_bytes(data)
        if want and h != want:
            raise FetchError(f"해시가 잠금 파일과 다르다: {url}\n  잠금 {want}\n  받음 {h}")
        if not want:
            if not update_lock:
                raise FetchError(f"잠금 파일에 없는 주소다(처음 받을 때는 --update-lock): {url}")
            new_entries[url] = {"sha256": h, "bytes": len(data)}
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        stat["downloaded"] += 1
        stat["files"] += 1
        stat["bytes"] += len(data)

    if new_entries:
        save_lock({**lock, **new_entries}, lock_path)
        log(f"잠금 파일에 {len(new_entries)}건을 적었다.")
    return stat
