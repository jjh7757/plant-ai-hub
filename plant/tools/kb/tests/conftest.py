import hashlib
from pathlib import Path

import pytest

from plantkb.fetch import cache_path, license_path
from plantkb.sources import Source

FIX = Path(__file__).resolve().parent / "fixtures"
CACHE = FIX / "cache"


def _src(key, kind, area, files):
    return Source(key=key, name=f"{key} 이름", version="v1", license="테스트 이용 조건", license_url=f"https://x.test/{key}/LICENSE",
                  notice="테스트 표시 문구", area=area, kind=kind, base=f"https://x.test/{key}/", site=f"https://site.test/{key}/",
                  files=tuple(files))


@pytest.fixture
def sources():
    return [_src("stix", "stix", "보안", ["enterprise-attack/mini.json"]),
            _src("doc", "markdown", "운영", ["a.md", "b.md", "c.md"])]


def make_lock(sources, cache_dir=CACHE):
    lock = {}
    for s in sources:
        for rel in s.files:
            data = cache_path(s, rel, cache_dir).read_bytes()
            lock[s.file_url(rel)] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
        data = license_path(s, cache_dir).read_bytes()
        lock[s.license_url] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    return lock


@pytest.fixture
def lock(sources):
    return make_lock(sources)


@pytest.fixture
def pack(tmp_path, sources, lock):
    from plantkb.build import build_pack
    out = tmp_path / "pack"
    manifest = build_pack(sources, CACHE, lock, out_dir=out, log=lambda *_: None)
    return out, manifest
