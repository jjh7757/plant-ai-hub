"""시스템 그래프 설정: `hub.toml`의 `[sg]`("파일만" 항목, AI 10 5.3·7.1절)을 읽고 검사한다.

규칙에 맞지 않으면 `SgConfigError`(SystemExit)로 **허브가 뜨지 않는다**.

- `enabled`(기본 `false`): 꺼져 있으면 IF-AI-29는 받고 `hub graph`도 쓰지만 조회 도구 `sys.*`는 모델에 보이지 않고 부르면 409 `graph_unavailable`이다.
- `external`(기본 `pieces`): `pieces`면 외부 공급자(gemini·bedrock·anthropic)의 조사에도 조각만 간다. `none`이면 외부 공급자의 조사에서 `sys.*`가 빠진다.
  강화(`none`으로)는 화면에서도 할 수 있어야 하고 완화(`pieces`로)는 이 파일로만 한다(AI 01 4.3절과 같은 규칙, 화면은 뒤 단계).
- `max_items_per_run`(기본 40): 조사 한 건에서 그래프 항목을 가져갈 수 있는 수. 줄일 수만 있다(조각을 모아 지도 전체를 꺼내는 것을 막는다).
- `model_tools`(기본 `true`): `false`면 모델에게 `sys_*` 도구와 지침 9~11을 보이지 않는다. 에이전트가 부르는 `sys.*`(자산 카드·구성표)는 그대로 쓸 수 있다.
  평가에서 "구성표를 첫 자료로만 주는" 조건(AI 10 8.1절 `table`)을 만들 때 쓴다. 화면에서 바꾸지 않고 파일로만 바꾼다.
- `keep_days_past`(기본 90): `지난` 판을 두는 날수. 줄이거나 늘릴 수 있다(1~3650).
- 이 표에 없는 키는 받지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

EXTERNAL_MODES = ("pieces", "none")
DEFAULTS: dict[str, Any] = {"enabled": False, "external": "pieces", "max_items_per_run": 40, "keep_days_past": 90, "model_tools": True}
MAX_ITEMS_CAP = 40  # 기본값이 곧 상한이다


class SgConfigError(SystemExit):
    def __init__(self, message: str):
        super().__init__(f"hub.toml [sg] 설정 오류: {message}")
        self.message = message


@dataclass(frozen=True)
class SgConfig:
    enabled: bool = False
    external: str = "pieces"
    max_items_per_run: int = 40
    keep_days_past: int = 90
    model_tools: bool = True


def _int(v: Any, name: str, lo: int, hi: int) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise SgConfigError(f"{name}은(는) {lo}~{hi} 사이의 정수입니다.")
    return v


def parse(raw: Any) -> SgConfig:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise SgConfigError("[sg]는 표여야 합니다.")
    extra = set(raw) - set(DEFAULTS)
    if extra:
        raise SgConfigError(f"모르는 키: {', '.join(sorted(extra))}")
    r = {**DEFAULTS, **raw}
    if not isinstance(r["enabled"], bool):
        raise SgConfigError("enabled는 true 또는 false입니다.")
    if r["external"] not in EXTERNAL_MODES:
        raise SgConfigError(f"external은 {', '.join(EXTERNAL_MODES)} 중 하나입니다.")
    if not isinstance(r["model_tools"], bool):
        raise SgConfigError("model_tools는 true 또는 false입니다.")
    return SgConfig(enabled=r["enabled"], external=r["external"], model_tools=r["model_tools"],
                    max_items_per_run=_int(r["max_items_per_run"], "max_items_per_run", 1, MAX_ITEMS_CAP),
                    keep_days_past=_int(r["keep_days_past"], "keep_days_past", 1, 3650))


def from_settings(settings: Any) -> SgConfig:
    return parse((getattr(settings, "toml", None) or {}).get("sg"))


_override: SgConfig | None = None


def set_override(c: SgConfig | None) -> None:
    """시험용: 설정을 바꿔 끼운다(None이면 허브 설정으로 돌아간다)."""
    global _override
    _override = c


def current() -> SgConfig:
    from plant_common.system import cfg

    if _override is not None:
        return _override
    settings = cfg().extra.get("settings")
    cached = getattr(settings, "_sg_config", None)
    if isinstance(cached, SgConfig):
        return cached
    c = from_settings(settings)
    try:
        settings._sg_config = c
    except AttributeError:
        pass
    return c


def startup_check(settings: Any) -> SgConfig:
    """허브가 뜰 때 `[sg]`를 검사한다. 규칙에 맞지 않으면 `SgConfigError`(SystemExit)로 멈춘다."""
    c = from_settings(settings)
    try:
        settings._sg_config = c
    except AttributeError:
        pass
    return c
