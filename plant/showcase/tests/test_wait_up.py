"""시작 대기(boot/wait_up.py): 모두 200이면 바로 exec, 하나가 계속 실패하면 timeout 뒤 exec, `--` 없으면 2. compose 배선.

    cd plant/hub/backend; uv run pytest ../../showcase/tests/test_wait_up.py
"""

from __future__ import annotations

import importlib.util
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SHOW = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("wait_up", SHOW / "boot" / "wait_up.py")
wu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wu)


class _H(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200 if self.path == "/ok" else 503)
        self.end_headers()

    def log_message(self, *a):
        pass


@pytest.fixture()
def base():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


class Exec:
    def __init__(self):
        self.calls = []

    def __call__(self, f, argv):
        self.calls.append((f, list(argv)))


def test_모두_200이면_바로_exec(base, capsys):
    ex = Exec()
    rc = wu.main(["--timeout", "5", "--url", base + "/ok", "--url", base + "/ok", "--", "echo", "hi"], execvp=ex)
    assert rc == 0 and ex.calls == [("echo", ["echo", "hi"])]
    assert "모두 응답" in capsys.readouterr().err


def test_하나가_계속_실패하면_timeout_뒤_exec하고_이름을_남김(base, capsys):
    ex = Exec()
    rc = wu.main(["--timeout", "1", "--url", base + "/ok", "--url", base + "/down", "--", "run", "x"],
                 execvp=ex, interval=0.2)
    err = capsys.readouterr().err
    assert rc == 0 and ex.calls == [("run", ["run", "x"])]
    assert "/down" in err and "그대로 시작" in err and "/ok" not in err


def test_늦게_뜨는_주소는_기다린다():
    n = {"i": 0}

    def check(u):
        n["i"] += 1
        return n["i"] >= 3

    t = {"now": 0.0}
    left = wu.wait_all(["http://x/a"], 100, check=check, clock=lambda: t["now"],
                       sleep=lambda s: t.__setitem__("now", t["now"] + s))
    assert left == [] and n["i"] == 3


def test_구분자나_명령이_없으면_2(capsys):
    ex = Exec()
    assert wu.main(["--timeout", "1", "--url", "http://127.0.0.1:1/x"], execvp=ex) == 2
    assert wu.main(["--url", "http://127.0.0.1:1/x", "--"], execvp=ex) == 2
    assert ex.calls == []


# ---- compose 배선 ----

COMPOSE = (SHOW / "docker-compose.yml").read_text(encoding="utf-8")
URLS = ["http://127.0.0.1:8100/api/v1/health", "http://127.0.0.1:8200/api/v1/pms/health",
        "http://127.0.0.1:8300/api/v1/health", "http://127.0.0.1:8400/api/v1/health",
        "http://127.0.0.1:8500/api/v1/health"]


def _block(name: str) -> str:
    return re.split(rf"^  {name}:\s*$", COMPOSE, flags=re.M)[1].split("\n  # ----", 1)[0].split("\n\n  ", 1)[0]


@pytest.mark.parametrize("name,orig", [
    ("hub-worker", '"/app/plant/hub/backend/.venv/bin/hub", "worker"'),
    ("collector", '"/app/plant/ops/collector/.venv/bin/plantcollect", "run"'),
])
def test_compose의_두_서비스는_wait_up을_앞에_붙인다(name, orig):
    cmd = next(l for l in _block(name).splitlines() if l.strip().startswith("command:"))
    assert '"python3", "/app/plant/showcase/boot/wait_up.py"' in cmd and '"--timeout", "120"' in cmd
    for u in URLS:
        assert f'"--url", "{u}"' in cmd
    assert cmd.rstrip().endswith('"--", ' + orig + "]") or ('"--", ' + orig) in cmd
    assert (SHOW / "boot" / "wait_up.py").is_file()


def test_compose의_backup은_허브만_기다린_뒤_원래_명령을_실행한다():
    cmd = next(l for l in _block("backup").splitlines() if l.strip().startswith("command:"))
    assert '"python3", "/app/plant/showcase/boot/wait_up.py"' in cmd and '"--timeout", "120"' in cmd
    assert cmd.count('"--url"') == 1 and '"--url", "http://127.0.0.1:8500/api/v1/health"' in cmd
    assert '"--", "python3", "/app/plant/showcase/backupd/backupd.py"]' in cmd
