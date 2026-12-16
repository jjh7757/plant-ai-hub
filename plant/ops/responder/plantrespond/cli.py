"""`uv run plantrespond serve | state | ifkey issue <계정ID>`.

    serve                 허브의 조치 요청을 받는다(기본 127.0.0.1:8700)
    state                 장비의 지금 상태를 보여 준다
    ifkey issue <계정ID>  hub-to-ops(읽기)·hubx-to-ops(조치)의 인증키를 발급한다. 표준 출력에 키 원문 한 줄만 낸다
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from . import keys
from .app import Responder, build_app
from .config import Config


def main(argv: list[str] | None = None) -> int:
    for st in (sys.stdout, sys.stderr):
        if hasattr(st, "reconfigure"):
            st.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="plantrespond", description="조치 서버(AI 02 9.8절)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="허브의 조치 요청을 받는다")
    sub.add_parser("state", help="장비의 지금 상태")
    k = sub.add_parser("ifkey", help="연동 인증키").add_subparsers(dest="ifkey_cmd", required=True).add_parser("issue")
    k.add_argument("account_id")
    a = ap.parse_args(argv)
    cfg = Config.from_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if a.cmd == "ifkey":
        try:
            print(keys.issue(cfg, a.account_id))
        except ValueError as e:
            print(e, file=sys.stderr)
            return 1
        return 0
    if a.cmd == "state":
        print(json.dumps(Responder(cfg).state(), ensure_ascii=False, indent=1))
        return 0
    if not cfg.enc_key:
        print("PLANTRESPOND_ENC_KEY가 없습니다.", file=sys.stderr)
        return 1
    import uvicorn

    uvicorn.run(build_app(Responder(cfg)), host=cfg.host, port=cfg.port, log_level="info", access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
