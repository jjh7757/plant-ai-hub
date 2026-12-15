"""정책·등록부·반출 승인을 읽는다. 값이 틀리면 ConfigError — 호출하는 쪽은 메일을 내보내지 않는다(tempfail)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

GRADES = ("통제기술", "대외비")  # 위가 더 높다


class ConfigError(Exception):
    pass


def _read(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        raise ConfigError(f"{path.name} 을(를) 읽지 못함: {type(e).__name__}") from e


@dataclass(frozen=True)
class Limits:
    message_bytes: int
    unpacked_bytes: int
    entry_bytes: int
    entries: int
    depth: int
    parts: int
    xml_bytes: int
    text_chars: int
    pdf_pages: int
    worker_seconds: int
    worker_memory_mb: int
    concurrent: int
    name_chars: int


@dataclass(frozen=True)
class Policy:
    timezone: str
    internal_domains: tuple[str, ...]
    contact: str
    accounts: frozenset[str]
    partners: dict[str, str]
    limits: Limits
    rrn_min: int
    fp_ngram: int
    fp_window: int
    fp_ratio: float
    fp_min_hits: int
    markers: dict[str, tuple[str, ...]]
    marker_labels: tuple[str, ...]
    reply_codes: dict[str, str]

    def is_internal(self, domain: str) -> bool:
        return any(domain == d or domain.endswith("." + d) for d in self.internal_domains)

    def partner_name(self, domain: str) -> str | None:
        for d, name in self.partners.items():
            if domain == d or domain.endswith("." + d):
                return name
        return None


def load_policy(path: Path) -> Policy:
    raw = _read(path)
    try:
        org, lim = raw["org"], raw["limits"]
        limits = Limits(**{k: int(lim[k]) for k in Limits.__dataclass_fields__})
        fp = raw["fingerprint"]
        markers = {g: tuple(str(w).lower() for w in raw["markers"][g]) for g in GRADES}
        pol = Policy(
            timezone=str(org["timezone"]),
            internal_domains=tuple(str(d).lower() for d in org["internal_domains"]),
            contact=str(org["contact"]),
            accounts=frozenset(str(a).lower() for a in org["accounts"]),
            partners={str(p["domain"]).lower(): str(p["name"]) for p in raw.get("partner", [])},
            limits=limits,
            rrn_min=int(raw["rrn"]["min_count"]),
            fp_ngram=int(fp["ngram"]), fp_window=int(fp["window"]),
            fp_ratio=float(fp["match_ratio"]), fp_min_hits=int(fp["min_hits"]),
            markers=markers,
            marker_labels=tuple(str(x).lower() for x in raw["markers"]["labels"]),
            reply_codes={str(k): str(v) for k, v in raw["reply"]["codes"].items()},
        )
    except (KeyError, TypeError, ValueError) as e:
        raise ConfigError(f"policy.toml 값이 틀림: {type(e).__name__} {e}") from e
    if not pol.internal_domains or pol.fp_ngram < 4 or pol.fp_window < 1 or not 0 < pol.fp_ratio <= 1 or limits.depth < 1:
        raise ConfigError("policy.toml 값이 틀림: 범위")
    if set(pol.reply_codes) != {"통제기술", "주민등록번호", "검사불가", "위장", "대외비"}:
        raise ConfigError("policy.toml 값이 틀림: reply.codes 의 규칙 이름")
    return pol


@dataclass(frozen=True)
class RegDoc:
    id: str
    grade: str
    title: str
    sha256: frozenset[str]
    fps: frozenset[int]


@dataclass(frozen=True)
class Registry:
    docs: tuple[RegDoc, ...] = ()
    by_sha: dict[str, tuple[RegDoc, ...]] = field(default_factory=dict)
    by_fp: dict[int, tuple[int, ...]] = field(default_factory=dict)  # 조각 → 문서 번호(docs 위치)

    @staticmethod
    def build(docs: list[RegDoc]) -> "Registry":
        by_sha: dict[str, list[RegDoc]] = {}
        by_fp: dict[int, list[int]] = {}
        for i, d in enumerate(docs):
            for h in d.sha256:
                by_sha.setdefault(h, []).append(d)
            for f in d.fps:
                by_fp.setdefault(f, []).append(i)
        return Registry(tuple(docs), {k: tuple(v) for k, v in by_sha.items()}, {k: tuple(v) for k, v in by_fp.items()})


def load_registry(path: Path) -> Registry:
    raw = _read(path)
    docs, seen = [], set()
    try:
        for d in raw.get("doc", []):
            if d["id"] in seen:
                raise ConfigError(f"registry.toml 문서 번호 중복: {d['id']}")
            seen.add(d["id"])
            if d["grade"] not in GRADES:
                raise ConfigError(f"registry.toml 등급이 틀림: {d['id']}")
            fps = frozenset(int(x, 16) for chunk in d.get("fp", []) for x in str(chunk).split())
            docs.append(RegDoc(str(d["id"]), str(d["grade"]), str(d.get("title", "")),
                               frozenset(str(h).lower() for h in d.get("sha256", [])), fps))
    except (KeyError, TypeError, ValueError) as e:
        raise ConfigError(f"registry.toml 값이 틀림: {type(e).__name__} {e}") from e
    return Registry.build(docs)


@dataclass(frozen=True)
class Approval:
    id: str
    docs: tuple[str, ...] | None  # None = 모든 문서(`*`)
    domain: str
    sender: str
    start: datetime
    end: datetime


def load_approvals(path: Path) -> tuple[Approval, ...]:
    raw = _read(path)
    out = []
    try:
        for a in raw.get("approval", []):
            docs = a["docs"]
            docs = None if docs in ("*", ["*"]) else tuple(str(x) for x in docs)
            start, end = a["start"], a["end"]
            if not isinstance(start, datetime) or not isinstance(end, datetime) or start.tzinfo is None or end.tzinfo is None:
                raise ConfigError(f"approvals.toml 시각은 +09:00 같은 시간대가 있어야 함: {a['id']}")
            out.append(Approval(str(a["id"]), docs, str(a["domain"]).lower(), str(a["sender"]).lower(), start, end))
    except (KeyError, TypeError) as e:
        raise ConfigError(f"approvals.toml 값이 틀림: {type(e).__name__} {e}") from e
    return tuple(out)


@dataclass(frozen=True)
class Config:
    policy: Policy
    registry: Registry
    approvals: tuple[Approval, ...]


class ConfigStore:
    """세 파일을 메일마다 수정 시각으로 확인해 바뀌었을 때만 다시 읽는다."""

    NAMES = ("policy.toml", "registry.toml", "approvals.toml")

    def __init__(self, directory: str | Path):
        self.dir = Path(directory)
        self._stamp: tuple | None = None
        self._cfg: Config | None = None

    def get(self) -> Config:
        try:
            stamp = tuple((s.st_mtime_ns, s.st_size) for s in (os.stat(self.dir / n) for n in self.NAMES))
        except OSError as e:
            raise ConfigError(f"설정 파일을 찾지 못함: {type(e).__name__}") from e
        if stamp != self._stamp or self._cfg is None:
            self._cfg = Config(load_policy(self.dir / "policy.toml"), load_registry(self.dir / "registry.toml"),
                               load_approvals(self.dir / "approvals.toml"))
            self._stamp = stamp
        return self._cfg
