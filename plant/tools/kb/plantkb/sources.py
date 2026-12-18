"""`sources/pages.toml`(받을 자료의 고정 목록)을 읽는다."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from .paths import PAGES_TOML


@dataclass(frozen=True)
class Source:
    key: str
    name: str
    version: str
    license: str
    license_url: str
    notice: str
    area: str
    kind: str  # "stix" | "markdown"
    base: str
    site: str
    files: tuple[str, ...]

    def file_url(self, rel: str) -> str:
        return self.base + rel


def load_sources(path: Path = PAGES_TOML) -> list[Source]:
    with open(path, "rb") as f:
        data = tomllib.load(f)
    out = []
    for s in data.get("source", []):
        out.append(Source(key=s["key"], name=s["name"], version=s["version"], license=s["license"],
                          license_url=s["license_url"], notice=s["notice"], area=s["area"], kind=s["kind"],
                          base=s["base"], site=s["site"], files=tuple(s["files"])))
    return out


def allowed_urls(sources: list[Source]) -> set[str]:
    """받아도 되는 주소 전부. 여기에 없는 주소로는 나가지 않는다."""
    urls: set[str] = set()
    for s in sources:
        urls.add(s.license_url)
        urls.update(s.file_url(f) for f in s.files)
    return urls
