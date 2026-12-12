"""`helpdesk serve | classify <글> | setup`.

- serve: 포트 9520. 허브가 직원 턴을 `/turn`으로, 승인 결과를 `/event`로 보낸다.
- classify: 글 하나의 의도만 본다(규칙 확인용. 허브를 부르지 않는다).
- setup: 허브 CLI(`hub agent setup`)를 불러 등록·설치하고 비밀을 이 폴더 `.env`에 쓴다. 허브 코드를 import 하지 않고 명령으로만 부른다.
"""

from __future__ import annotations

import argparse
import logging
import subprocess
import sys
from pathlib import Path

from .config import AGENT_DIR, load_rules, load_settings


def _setup(a) -> int:
    hub_dir = Path(a.hub_dir).resolve()
    cmd = ["uv", "run", "--directory", str(hub_dir)]
    if a.hub_env:
        cmd += ["--env-file", a.hub_env]
    cmd += ["hub", "agent", "setup", str(AGENT_DIR / "manifest.json"), "--env-file", str(AGENT_DIR / ".env"),
            "--hub-url", a.hub_url, "--prefix", "HELPDESK"]
    return subprocess.call(cmd)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="helpdesk")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="서버(9520)")
    cp = sub.add_parser("classify", help="글 하나의 의도만 본다")
    cp.add_argument("text")
    sp = sub.add_parser("setup", help="허브에 등록·설치하고 비밀을 .env에 쓴다")
    sp.add_argument("--hub-dir", dest="hub_dir", default=str(AGENT_DIR.parent.parent / "hub" / "backend"))
    sp.add_argument("--hub-env", dest="hub_env", default="demo.env", help="허브 환경 파일(허브 폴더 기준)")
    sp.add_argument("--hub-url", dest="hub_url", default="http://127.0.0.1:8500")
    a = p.parse_args(argv)
    if a.cmd == "serve":
        import uvicorn

        from .server import create_app

        st = load_settings()
        uvicorn.run(create_app(st), host="127.0.0.1", port=st.port)
        return 0
    if a.cmd == "classify":
        from .intents import Classifier

        it = Classifier(load_rules(load_settings().rules_path)).classify(a.text)
        print(f"의도 {it.kind} · 시스템 {','.join(it.systems) or '-'} · 증상 {it.symptom or '-'} · 규칙표 {','.join(it.flags) or '-'}")
        return 0
    return _setup(a)


if __name__ == "__main__":
    raise SystemExit(main())
