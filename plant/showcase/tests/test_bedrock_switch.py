"""경보 조사 모델 바꾸기(사내 모델 ↔ Bedrock·Anthropic API)의 준비물. 외부를 부르지 않는다.

    cd plant/hub/backend; uv run pytest ../../showcase/tests
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

SHOW = Path(__file__).resolve().parents[1]
HUB_TOML = SHOW.parent / "hub" / "backend" / "hub.toml"


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


make = load("make_hub_toml", SHOW / "tools" / "make_hub_toml.py")
proxy = load("bedrock_proxy", SHOW / "bedrock" / "proxy.py")


@pytest.fixture()
def tomls():
    local = make.build(HUB_TOML.read_text(encoding="utf-8"), "kanana-2-3b-instruct-q8", 600)
    return tomllib.loads(local), tomllib.loads(make.build_bedrock(local))


def test_local_calls_nothing_outside(tomls):
    local, _ = tomls
    assert local["lg"]["investigate"]["enabled"] is False
    assert local["lg"]["provider"] == "stub"


def test_bedrock_changes_only_investigate(tomls):
    local, bed = tomls
    inv = bed["lg"].pop("investigate")
    old = local["lg"].pop("investigate")
    assert bed == local  # 헬프데스크·아침 점검·조사 요약은 그대로 사내 모델
    assert {k for k in inv if inv[k] != old[k]} == {"enabled", "provider", "model_id", "demo_data_only"}
    assert bed["lg"]["routing"]["helpdesk.reply"] == bed["lg"]["routing"]["incident.compose"] == "local"


def test_hub_accepts_both(tomls):
    from hub.modules.lg import config as lgconfig

    local, bed = (lgconfig.parse(t["lg"]) for t in tomls)
    assert not local.investigate.enabled
    assert bed.investigate.enabled and bed.investigate.provider == "bedrock"
    assert bed.investigate.model_id == make.BEDROCK_MODEL


def test_api_changes_only_investigate():
    from hub.modules.lg import config as lgconfig

    text = make.build(HUB_TOML.read_text(encoding="utf-8"), "kanana-2-3b-instruct-q8", 600)
    local, api = tomllib.loads(text), tomllib.loads(make.build_api(text))
    ic = lgconfig.parse(api["lg"]).investigate
    assert (ic.enabled, ic.provider, ic.model_id, ic.thinking, ic.demo_data_only) == (True, "anthropic", "claude-opus-5-5", "medium", True)
    api["lg"].pop("investigate"), local["lg"].pop("investigate")
    assert api == local
    assert "sk-ant" not in make.build_api(text)


def test_proxy_host_follows_mode(monkeypatch):
    monkeypatch.setattr(proxy, "ALLOW_HOST", "api.anthropic.com")  # compose가 LLM_PROXY_HOST로 준다
    assert proxy.allowed(proxy.target("CONNECT api.anthropic.com:443 HTTP/1.1"))
    assert not proxy.allowed(proxy.target("CONNECT bedrock-runtime.ap-northeast-2.amazonaws.com:443 HTTP/1.1"))


def test_terraform_allows_the_same_model():
    tf = (SHOW.parent / "infra" / "terraform" / "envs" / "showcase" / "variables.tf").read_text(encoding="utf-8")
    assert f'default     = "{make.BEDROCK_MODEL.removeprefix("global.")}"' in tf


@pytest.mark.parametrize("line", [
    "CONNECT bedrock-runtime.ap-northeast-2.amazonaws.com:80 HTTP/1.1",
    "CONNECT bedrock-runtime.us-east-1.amazonaws.com:443 HTTP/1.1",
    "CONNECT bedrock-runtime.ap-northeast-2.amazonaws.com.evil.example:443 HTTP/1.1",
    "CONNECT 169.254.169.254:443 HTTP/1.1",
    "CONNECT sts.ap-northeast-2.amazonaws.com:443 HTTP/1.1",
    "GET http://bedrock-runtime.ap-northeast-2.amazonaws.com/ HTTP/1.1",
    "CONNECT", "", "CONNECT x:y HTTP/1.1",
])
def test_proxy_refuses_everything_else(line):
    assert not proxy.allowed(proxy.target(line))


def test_proxy_allows_only_bedrock_in_seoul():
    assert proxy.allowed(proxy.target("CONNECT bedrock-runtime.ap-northeast-2.amazonaws.com:443 HTTP/1.1"))


@pytest.mark.parametrize(("ip", "ok"), [("169.254.169.254", False), ("10.42.0.5", False), ("127.0.0.1", False), ("52.95.1.1", True)])
def test_proxy_does_not_connect_to_private_addresses(ip, ok):
    assert proxy.is_public(ip) is ok


def _through(monkeypatch, request: bytes, reply: bytes = b"pong") -> bytes:
    """진짜 소켓으로: 시험용 상대 서버를 '허용한 주소'로 두고 중계를 거친다."""

    async def run() -> bytes:
        async def up(r, w):
            await r.read(4)
            w.write(reply)
            await w.drain()
            w.close()

        upstream = await asyncio.start_server(up, "127.0.0.1", 0)
        port = upstream.sockets[0].getsockname()[1]
        monkeypatch.setattr(proxy, "ALLOW_PORT", port)
        monkeypatch.setattr(proxy, "ALLOW_HOST", "localhost")
        monkeypatch.setattr(proxy, "is_public", lambda ip: True)
        srv = await asyncio.start_server(proxy.Proxy().handle, "127.0.0.1", 0, limit=proxy.MAX_HEAD)
        r, w = await asyncio.open_connection("127.0.0.1", srv.sockets[0].getsockname()[1])
        w.write(request.replace(b"PORT", str(port).encode()))
        await w.drain()
        first = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 5)
        if b" 200 " in first:
            w.write(b"ping")
            await w.drain()
        rest = await asyncio.wait_for(r.read(), 5)
        w.close()
        srv.close()
        upstream.close()
        return first + rest

    return asyncio.run(run())


def test_proxy_tunnels(monkeypatch):
    out = _through(monkeypatch, b"CONNECT localhost:PORT HTTP/1.1\r\n\r\n")
    assert out.startswith(b"HTTP/1.1 200") and out.endswith(b"pong")


def test_proxy_says_403(monkeypatch):
    assert _through(monkeypatch, b"CONNECT example.com:443 HTTP/1.1\r\n\r\n").startswith(b"HTTP/1.1 403")


def test_boto3_rereads_credentials_file(tmp_path, monkeypatch):
    """파일이 바뀌면 새 자격 증명을 읽는다(타이머가 15분마다 바꿔 쓴다). 값은 꾸민 것이다."""
    import sys

    import boto3

    f = tmp_path / "creds.json"
    cat = tmp_path / "cat.py"
    cat.write_text(f"print(open({str(f)!r}).read())", encoding="utf-8")
    cfg = tmp_path / "aws.config"
    py, script = Path(sys.executable).as_posix(), cat.as_posix()
    cfg.write_text(f'[default]\ncredential_process = "{py}" "{script}"\n', encoding="locale")
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", str(cfg))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "none"))
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")

    def write(tok: str, minutes: int):
        exp = (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()
        f.write_text(json.dumps({"Version": 1, "AccessKeyId": "x", "SecretAccessKey": "y", "SessionToken": tok, "Expiration": exp}), encoding="utf-8")

    write("first", 12)  # 만료 15분 안이면 boto3가 새로 읽는다
    c = boto3.session.Session().get_credentials()
    write("second", 60)
    assert c.get_frozen_credentials().token == "second"


def test_aws_config_is_ascii_and_has_no_keys():
    text = (SHOW / "bedrock" / "aws.config").read_bytes().decode("ascii")  # 컨테이너 로캘로 읽히므로 한글을 넣지 않는다
    assert "aws_secret" not in text.lower() and "AKIA" not in text
