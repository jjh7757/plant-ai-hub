"""지식 검색 설정: `hub.toml`의 `[kb]`("파일만" 항목, AI 16 6절)을 읽고 검사한다.

규칙에 맞지 않으면 `KbConfigError`(SystemExit)로 **허브가 뜨지 않는다**. 화면에서 바꾸는 길은 없다.

- `enabled`(기본 `false`): 꺼져 있으면 `kb.search`는 모델에 보이지 않고 부르면 409 `kb_unavailable`이다. 지침·도구 목록·결론 양식은 이 모듈 전과 같다.
- `mode`(기본 `text`): 글자 검색(BM25)만 만들었다. 다른 값(`hybrid` 등)은 시작할 때 거절한다.
- `top_k`(기본 5), `max_searches`(기본 4), `max_related`(기본 3): 결과 카드 수, 조사 한 건의 검색 횟수와 `kb.related` 횟수(5.5절). 기본값이 상한이라 줄일 수만 있다.
- `min_score`(기본 9.0): 이 점수보다 낮은 카드는 버린다. 번호가 정확히 맞은 카드는 문턱과 상관없이 남는다(`search.py`).
- 이 표에 없는 키는 받지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

MODES = ("text",)
DEFAULTS: dict[str, Any] = {"enabled": False, "mode": "text", "top_k": 5, "max_searches": 4, "max_related": 3, "min_score": 9.0}
TOP_K_CAP, SEARCHES_CAP, RELATED_CAP = 5, 4, 3  # 기본값이 곧 상한이다(결과 하나 6,000자, 조사 한 건 24,000자 안, 4.2절)


class KbConfigError(SystemExit):
    def __init__(self, message: str):
        super().__init__(f"hub.toml [kb] 설정 오류: {message}")
        self.message = message


@dataclass(frozen=True)
class KbConfig:
    enabled: bool = False
    mode: str = "text"
    top_k: int = 5
    max_searches: int = 4
    max_related: int = 3
    min_score: float = 9.0


def _int(v: Any, name: str, lo: int, hi: int) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise KbConfigError(f"{name}은(는) {lo}~{hi} 사이의 정수입니다.")
    return v


def parse(raw: Any) -> KbConfig:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise KbConfigError("[kb]는 표여야 합니다.")
    extra = set(raw) - set(DEFAULTS)
    if extra:
        raise KbConfigError(f"모르는 키: {', '.join(sorted(extra))}")
    r = {**DEFAULTS, **raw}
    if not isinstance(r["enabled"], bool):
        raise KbConfigError("enabled는 true 또는 false입니다.")
    if r["mode"] not in MODES:
        raise KbConfigError(f"mode는 {', '.join(MODES)}만 받습니다(뜻 검색은 만들지 않았습니다). 받은 값: {r['mode']!r}")
    ms = r["min_score"]
    if isinstance(ms, bool) or not isinstance(ms, (int, float)) or not 0 <= ms <= 100:
        raise KbConfigError("min_score는 0~100 사이의 수입니다.")
    return KbConfig(enabled=r["enabled"], mode=r["mode"], top_k=_int(r["top_k"], "top_k", 1, TOP_K_CAP),
                    max_searches=_int(r["max_searches"], "max_searches", 1, SEARCHES_CAP),
                    max_related=_int(r["max_related"], "max_related", 1, RELATED_CAP), min_score=float(ms))


def from_settings(settings: Any) -> KbConfig:
    return parse((getattr(settings, "toml", None) or {}).get("kb"))


_override: KbConfig | None = None


def set_override(c: KbConfig | None) -> None:
    """시험용: 설정을 바꿔 끼운다(None이면 허브 설정으로 돌아간다)."""
    global _override
    _override = c


def current() -> KbConfig:
    from plant_common.system import cfg

    if _override is not None:
        return _override
    settings = cfg().extra.get("settings")
    cached = getattr(settings, "_kb_config", None)
    if isinstance(cached, KbConfig):
        return cached
    c = from_settings(settings)
    try:
        settings._kb_config = c
    except AttributeError:
        pass
    return c


def startup_check(settings: Any) -> KbConfig:
    """허브가 뜰 때 `[kb]`를 검사한다. 규칙에 맞지 않으면 `KbConfigError`(SystemExit)로 멈춘다."""
    c = from_settings(settings)
    try:
        settings._kb_config = c
    except AttributeError:
        pass
    return c
