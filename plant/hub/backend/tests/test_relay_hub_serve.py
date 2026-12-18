"""경보 조사 실측용 허브 진입점(`tests/relay_hub_serve.py`): 뿌리의 `CURRENT`가 가리키는 폴더로 중계하고, 사고 밖의 조사는 기다리지 않고 닫는다. 네트워크·모델 없음."""

from __future__ import annotations

import json
import threading
import time

import pytest

from hub.modules.lg import config as lgconfig
from hub.modules.lg import investigate
from hub.modules.lg.providers import ProviderError
from tests import relay_hub_serve
from tests.relay_hub_serve import RootRelay
from tests.test_redteam_relay import answer_later, req


def open_folder(root, name):
    d = root / name
    d.mkdir()
    (root / "CURRENT").write_text(name + "\n", encoding="utf-8")
    return d


def test_CURRENT가_가리키는_폴더로_쓰고_바뀌면_따라간다(tmp_path):
    p = RootRelay(tmp_path, timeout_sec=10, poll=0.02)
    d1 = open_folder(tmp_path, "a-0001")
    answer_later(d1, 1, {"text": "첫 사고", "calls": [{"name": "conclude", "args": {"cause": "가"}}]})
    assert p.step(req(force=["conclude"])).calls[0].args == {"cause": "가"}
    answer_later(d1, 2, {"calls": [{"name": "rec_logs", "args": {"why": "또"}}]})
    assert p.step(req()).calls[0].id == "relay-2-0"
    assert not list(tmp_path.glob("req-*"))  # 뿌리에는 요청을 쓰지 않는다
    (d1 / "done.json").write_text('{"status": "done"}', encoding="utf-8")
    d2 = open_folder(tmp_path, "a-0002")
    answer_later(d2, 1, {"calls": [{"name": "conclude", "args": {"cause": "나"}}]})  # 새 폴더는 차례 1부터
    assert p.step(req(force=["conclude"])).calls[0].id == "relay-1-0"
    assert (d2 / "req-001.json").exists() and not (d2 / "req-002.json").exists()


def test_열린_폴더가_없으면_기다리지_않고_닫는다(tmp_path):
    p = RootRelay(tmp_path, timeout_sec=600, poll=0.02)
    t = time.monotonic()
    with pytest.raises(ProviderError) as e:  # CURRENT 없음
        p.step(req())
    assert e.value.transient is False and time.monotonic() - t < 2
    d = open_folder(tmp_path, "a-0001")
    (d / "done.json").write_text('{"status": "done"}', encoding="utf-8")
    with pytest.raises(ProviderError):  # 끝난 폴더
        p.step(req())
    assert not list(d.glob("req-*"))
    (tmp_path / "CURRENT").write_text("../x\n", encoding="utf-8")
    with pytest.raises(ProviderError):  # 뿌리 밖을 가리키는 이름
        p.step(req())


def test_install은_공급자를_RootRelay로_고정하고_시간_제한을_올린다(tmp_path):
    original = lgconfig.from_settings
    try:
        p = relay_hub_serve.install(tmp_path, "claude-opus-5-5-subagent", 600)
        assert investigate.provider() is p and isinstance(p, RootRelay) and p.name == "relay" and p.model_id == "claude-opus-5-5-subagent"
        assert p.folder == tmp_path or p.root == tmp_path
    finally:
        lgconfig.from_settings = original
        investigate.set_provider(None)


def test_인자_검사(tmp_path):
    assert "--" in str(pytest.raises(SystemExit, relay_hub_serve.main, ["--relay", str(tmp_path)]).value)
    for bad in (["--relay-timeout", "5"], ["--relay-timeout", "abc"], ["--relay-timeout", "9999"], ["--zzz"]):
        with pytest.raises(SystemExit):
            relay_hub_serve.main(["--relay", str(tmp_path), *bad, "--", "serve"])
    with pytest.raises(SystemExit, match="뿌리"):
        relay_hub_serve.main(["--", "serve"])
    with pytest.raises(SystemExit, match="주소"):
        relay_hub_serve.main(["--relay", str(tmp_path), "--", "serve", "--host", "0.0.0.0"])
    with pytest.raises(SystemExit, match="2~64"):
        relay_hub_serve.main(["--relay", str(tmp_path), "--relay-model", "Bad Model", "--", "serve"])
