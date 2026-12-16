"""외부 모델로 가는 길 하나만 여는 중계(HTTP CONNECT, 표준 라이브러리만). compose 프로필 `bedrock`일 때만 뜬다.

앱들이 있는 파드 망은 인터넷 경로가 없다. 허브만 `HTTPS_PROXY`로 이 중계를 쓰고, 중계는 정해진 주소 하나(`ALLOW_HOST`:443. 기본은 서울 리전
bedrock-runtime, API 방식이면 api.anthropic.com) 말고는 모두 403으로 거절한다. TLS는 허브와 그 주소 사이에서 끝나므로 중계는 내용을 보지 못한다. 자격 증명도 받지 않는다.
"""

from __future__ import annotations

import asyncio
import ipaddress
import os
import socket
import sys

ALLOW_HOST = os.environ.get("ALLOW_HOST", "bedrock-runtime.ap-northeast-2.amazonaws.com").lower()
ALLOW_PORT = 443
PORT = int(os.environ.get("PROXY_PORT", "3128"))
MAX_HEAD, HEAD_SEC, CONNECT_SEC, IDLE_SEC, MAX_CONNS = 8192, 10, 10, 330, 16  # 대기: 허브의 읽기 제한(최대 300초)보다 조금 길게


def target(line: str) -> tuple[str, int] | None:
    """`CONNECT host:port HTTP/1.1`에서 대상. 모양이 다르면 None."""
    parts = line.split()
    if len(parts) != 3 or parts[0] != "CONNECT" or not parts[2].startswith("HTTP/1."):
        return None
    host, sep, port = parts[1].rpartition(":")
    return (host.lower(), int(port)) if sep and port.isascii() and port.isdigit() else None


def allowed(t: tuple[str, int] | None) -> bool:
    return t == (ALLOW_HOST, ALLOW_PORT)


def is_public(ip: str) -> bool:
    """이름이 사설·링크로컬(인스턴스 메타데이터) 주소로 풀리면 붙지 않는다."""
    return ipaddress.ip_address(ip).is_global


async def resolve(host: str, port: int) -> str | None:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, family=socket.AF_INET, type=socket.SOCK_STREAM)
    return next((i[4][0] for i in infos if is_public(i[4][0])), None)


async def pump(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
    while data := await asyncio.wait_for(r.read(65536), IDLE_SEC):
        w.write(data)
        await w.drain()


class Proxy:
    def __init__(self) -> None:
        self.open = 0

    async def handle(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        self.open += 1
        up: asyncio.StreamWriter | None = None
        try:
            if self.open > MAX_CONNS:
                return await self.say(w, "503 Busy")
            head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), HEAD_SEC)
            t = target(head.split(b"\r\n", 1)[0].decode("latin-1"))
            if not allowed(t):
                print(f"거절 {t[0][:80] + ':' + str(t[1]) if t else '(CONNECT 아님)'}", flush=True)
                return await self.say(w, "403 Forbidden")
            ip = await resolve(*t)
            if ip is None:
                return await self.say(w, "502 Bad Gateway")
            ur, up = await asyncio.wait_for(asyncio.open_connection(ip, t[1]), CONNECT_SEC)
            await self.say(w, "200 Connection established")
            print(f"연결 {t[0]}", flush=True)
            tasks = [asyncio.create_task(pump(r, up)), asyncio.create_task(pump(ur, w))]
            _, rest = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for x in rest:
                x.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        except (OSError, TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError) as e:
            if isinstance(e, asyncio.IncompleteReadError) and not e.partial:
                return  # 아무것도 보내지 않고 끊은 것(컨테이너 상태 점검)
            print(f"끊김 {type(e).__name__}", flush=True)
            if up is None:
                try:
                    await self.say(w, "502 Bad Gateway")
                except OSError:
                    pass
        finally:
            self.open -= 1
            for x in (w, up):
                if x is not None:
                    x.close()

    @staticmethod
    async def say(w: asyncio.StreamWriter, status: str) -> None:
        w.write(f"HTTP/1.1 {status}\r\n\r\n".encode("ascii"))
        await w.drain()


async def main() -> None:
    server = await asyncio.start_server(Proxy().handle, "0.0.0.0", PORT, limit=MAX_HEAD)
    print(f"중계 :{PORT} → {ALLOW_HOST}:{ALLOW_PORT}만", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
