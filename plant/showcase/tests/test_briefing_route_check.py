"""시연 점검(`plant/tools/live_ai_demo.py`)의 아침 점검 모델 호출 판정: 허브 설정(routing)에 맞는 값만 통과한다. 서버·외부 호출 없음.

    cd plant/hub/backend; uv run pytest -q ../../showcase/tests/test_briefing_route_check.py
"""

from __future__ import annotations

import importlib.util
import tomllib
from pathlib import Path

import pytest

SHOW = Path(__file__).resolve().parents[1]
PLANT = SHOW.parent
HUB_TOML = PLANT / "hub" / "backend" / "hub.toml"


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


demo = load("live_ai_demo", PLANT / "tools" / "live_ai_demo.py")
make = load("make_hub_toml", SHOW / "tools" / "make_hub_toml.py")

LOCAL = {"tier": "사내", "routing": "local", "route_why": "routing_local", "provider": "local", "full_text": 2}
AUTO = {"tier": "사내", "routing": "auto", "route_why": "auto_full_text", "provider": "local", "full_text": 2}
API = {"tier": "사외", "routing": "external", "route_why": "routing_external", "provider": "anthropic", "full_text": 0}
BEDROCK = {**API, "provider": "bedrock"}


def routing_of(toml_text: str) -> tuple[str, str]:
    c = tomllib.loads(toml_text)
    return c["lg"]["routing"]["briefing.compose"], c["lg"]["provider"]


@pytest.fixture(scope="module")
def tomls():
    base = make.build(HUB_TOML.read_text(encoding="utf-8"), "kanana-2-3b-instruct-q8", 600)
    return {"repo": HUB_TOML.read_text(encoding="utf-8"), "local": base, "bedrock": make.build_bedrock(base), "api": make.build_api(base)}


def test_config_files_map_to_expected_route(tomls):
    # 실제 설정 파일이 보고할 routing·공급자로 기대값을 고르면 아래 세 경우가 나온다
    assert routing_of(tomls["repo"])[0] == "auto"
    assert routing_of(tomls["local"])[0] == "local"
    assert routing_of(tomls["api"]) == ("external", "anthropic")
    assert routing_of(tomls["bedrock"]) == ("external", "bedrock")


@pytest.mark.parametrize("routing,ext,d", [("auto", "stub", AUTO), ("local", "stub", LOCAL), ("external", "anthropic", API),
                                           ("external", "bedrock", BEDROCK)])
def test_matching_values_pass(routing, ext, d):
    assert demo.judge_briefing_llm(d, routing, ext)[0] is True


@pytest.mark.parametrize("routing,ext,d", [
    ("local", "stub", AUTO),  # 이번 실패의 반대: 시연 사내 파일에서 auto 값이 나오면 안 된다
    ("auto", "stub", LOCAL),  # 저장소 기본에서 routing_local이 나오면 안 된다
    ("local", "stub", API), ("auto", "stub", API),
    ("external", "anthropic", LOCAL), ("external", "anthropic", AUTO),
    ("external", "anthropic", BEDROCK),  # 공급자가 설정과 다르면 실패
    ("external", "bedrock", API),
    ("external", "anthropic", {**API, "full_text": 1}),  # 사외 호출에 대외비 본문이 갔으면 실패
    ("local", "stub", {**LOCAL, "full_text": 0}),
    ("local", "stub", {**LOCAL, "routing": "auto"}),  # 호출 기록의 routing이 설정과 다르면 실패
    ("local", "stub", {**LOCAL, "tier": "사외"}),
    ("auto", "stub", {**AUTO, "route_why": "auto_external"}),
    ("auto", "stub", {}),
])
def test_other_values_fail(routing, ext, d):
    assert demo.judge_briefing_llm(d, routing, ext)[0] is False


def test_unknown_routing_raises():
    with pytest.raises(ValueError):
        demo.expected_briefing_route("cloud", "stub")
