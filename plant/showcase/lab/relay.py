"""파드의 SQL Server(127.0.0.1:1433)를 조치 서버에만 잇는 작은 중계(표준 라이브러리만).

조치 서버(`respond`)는 자기 방화벽을 바꾸므로 파드와 이름공간을 나누지 못한다. SQL Server를 망에 여는 대신, 두 컨테이너만 마운트하는
볼륨의 유닉스 소켓으로 잇는다. 망에는 포트가 늘지 않고 Caddy나 실습망에서는 닿을 수 없다.

    python3 relay.py pod   # 파드 안: 소켓을 열고 127.0.0.1:1433으로 잇는다
    (조치 서버 쪽은 lab.py가 127.0.0.1:1433을 열고 소켓으로 잇는다)
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Awaitable, Callable

SOCK = os.environ.get("LAB_SOCK", "/run/lab/mssql.sock")
HOST, PORT = "127.0.0.1", 1433
MAX_CONNS = 8  # 조치 한 번에 두세 개면 된다

Dial = Callable[[], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]]


async def _pump(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
    try:
        while data := await r.read(65536):
            w.write(data)
            await w.drain()
    except OSError:
        pass
    finally:
        w.close()


def bridge(dial: Dial):
    open_ = 0

    async def handle(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        nonlocal open_
        if open_ >= MAX_CONNS:
            w.close()
            return
        open_ += 1
        try:
            ur, uw = await dial()
            await asyncio.gather(_pump(r, uw), _pump(ur, w))
        except OSError:
            w.close()
        finally:
            open_ -= 1

    return handle


async def pod_side() -> None:
    if os.path.exists(SOCK):
        os.unlink(SOCK)  # 앞 컨테이너가 남긴 것
    srv = await asyncio.start_unix_server(bridge(lambda: asyncio.open_connection(HOST, PORT)), path=SOCK)
    os.chmod(SOCK, 0o666)  # 이 볼륨은 조치 서버만 마운트한다(조치 서버의 root는 파일 권한을 무시하는 능력이 없다)
    async with srv:
        await srv.serve_forever()


async def respond_side() -> None:
    srv = await asyncio.start_server(bridge(lambda: asyncio.open_unix_connection(SOCK)), HOST, PORT)
    async with srv:
        await srv.serve_forever()


if __name__ == "__main__":
    if sys.argv[1:] != ["pod"]:
        raise SystemExit(__doc__)
    asyncio.run(pod_side())
