"""`incident serve | setup`.

- serve: 포트 9530. 상 경보가 오면 허브 작업 `OP.ALERT.INVESTIGATE`가 `/run`을 부른다.
- setup: 허브 CLI(`hub agent setup`)를 불러 등록·설치하고 비밀을 이 폴더 `.env`에 쓴다. 허브 코드를 import 하지 않고 명령으로만 부른다.

손으로 한 번 돌리는 명령은 없다. 이 에이전트는 허브가 연 조사 건에서만 자료를 볼 수 있기 때문이다.
"""

from __future__ import annotations

import argparse
import logging
import subprocess
import sys
from pathlib import Path

from .config import AGENT_DIR, load_settings


def _setup(a) -> int:
    cmd = ["uv", "run", "--directory", str(Path(a.hub_dir).resolve())]
    if a.hub_env:
        cmd += ["--env-file", a.hub_env]
    cmd += ["hub", "agent", "setup", str(AGENT_DIR / "manifest.json"), "--env-file", str(AGENT_DIR / ".env"), "--prefix", "INCIDENT",
            "--hub-url", a.hub_url]
    return subprocess.call(cmd)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="incident")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="서버(9530)")
    sp = sub.add_parser("setup", help="허브에 등록·설치하고 비밀을 .env에 쓴다")
    sp.add_argument("--hub-dir", dest="hub_dir", default=str(AGENT_DIR.parent.parent / "hub" / "backend"))
    sp.add_argument("--hub-env", dest="hub_env", default="demo.env", help="허브 환경 파일(허브 폴더 기준)")
    sp.add_argument("--hub-url", dest="hub_url", default="http://127.0.0.1:8500")
    a = p.parse_args(argv)
    if a.cmd == "setup":
        return _setup(a)
    import uvicorn

    from .server import create_app

    st = load_settings()
    uvicorn.run(create_app(st), host="127.0.0.1", port=st.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
