"""시작 대기: 업무 시스템 상태 주소가 모두 200이 될 때까지 기다린 뒤 원래 명령으로 바꿔 실행한다(os.execvp).

    python3 wait_up.py --timeout 120 --url http://127.0.0.1:8100/api/v1/health [--url ...] -- <원래 명령 ...>

compose를 한꺼번에 `up -d`하면 hub-worker·collector가 시스템보다 먼저 떠서 첫 점검이 "응답 실패"로 기록된다.
timeout이 지나도 실패로 끝내지 않는다. 한 시스템이 멈춰 있어도(조사 체험이 ERP를 멈춘다) 배포·수집은 계속돼야 해서,
안 뜬 주소를 한 줄 남기고 그대로 시작한다. exec라서 종료 신호가 원래 명령에 그대로 간다. 표준 라이브러리만 쓴다.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import urllib.request
from urllib.parse import urlsplit


def name_of(url: str) -> str:
    """로그에 쓸 이름: 포트 번호까지 붙인 호스트와 경로."""
    p = urlsplit(url)
    return f"{p.netloc}{p.path}"


def is_up(url: str, request_timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=request_timeout) as r:  # noqa: S310 (compose가 넣는 내부 주소)
            return r.status == 200
    except Exception:
        return False


def wait_all(urls: list[str], timeout: float, interval: float = 1.5, *, check=is_up,
             clock=time.monotonic, sleep=time.sleep) -> list[str]:
    """아직 200이 아닌 주소 목록을 돌려준다(모두 떴으면 빈 목록)."""
    deadline = clock() + timeout
    pending = list(urls)
    while True:
        pending = [u for u in pending if not check(u)]
        if not pending or clock() >= deadline:
            return pending
        sleep(min(interval, max(0.0, deadline - clock())))


def main(argv: list[str] | None = None, *, execvp=os.execvp, **kw) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--" not in argv:
        print("사용법: wait_up.py --timeout 초 --url 주소 [--url 주소 ...] -- 원래 명령 ...", file=sys.stderr)
        return 2
    i = argv.index("--")
    cmd = argv[i + 1:]
    if not cmd:
        print("사용법 오류: -- 뒤에 원래 명령이 없습니다.", file=sys.stderr)
        return 2
    ap = argparse.ArgumentParser(prog="wait_up.py", add_help=False)
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--url", action="append", default=[])
    try:
        args = ap.parse_args(argv[:i])
    except SystemExit:
        return 2
    start = time.monotonic()
    pending = wait_all(args.url, args.timeout, **kw)
    took = time.monotonic() - start
    if pending:
        names = ", ".join(name_of(u) for u in pending)
        print(f"{names}가 {args.timeout:g}초 안에 뜨지 않아 그대로 시작합니다.", file=sys.stderr, flush=True)
    else:
        print(f"상태 주소 {len(args.url)}곳이 모두 응답해 시작합니다({took:.0f}초 기다림).", file=sys.stderr, flush=True)
    execvp(cmd[0], cmd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
