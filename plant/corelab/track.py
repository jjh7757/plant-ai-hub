"""회선 감시(Cisco의 IP SLA + track에 해당). 경계 라우터마다 하나 돈다.

선은 붙어 있는데 통신사 안쪽이 죽는 일이 있다. 회선 너머 주소로 계속 물어 세 번 연속 답이 없으면 기본 경로를 빼고,
열 번 연속 답하면 되돌린다(오락가락하는 회선에 휘둘리지 않게 되돌리는 쪽을 더 느리게).
"""

import subprocess
import sys
import time

NAME, GATEWAY, TARGET = sys.argv[1:4]
EVERY, DOWN, UP = 0.2, 3, 10


def vtysh(*args: str) -> None:
    """다른 쪽이 설정을 잠그고 있으면 될 때까지 다시 한다. 못 넣고 지나가면 경로가 옛 상태로 굳는다."""
    for _ in range(50):
        if "locked" not in subprocess.run(["vtysh", "-N", NAME, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).stdout:
            return
        time.sleep(0.1)
    raise SystemExit(f"{NAME}: 설정을 넣지 못함")


def route(no: str) -> None:
    vtysh("-c", "configure terminal", "-c", f"{no}ip route 0.0.0.0/0 {GATEWAY}")
    print(time.strftime("%H:%M:%S"), NAME, "회선 끊김, 기본 경로 뺌" if no else "회선 살아남, 기본 경로 되돌림", flush=True)


up, bad, good = True, 0, 0
while True:
    t = time.monotonic()
    # 기본 경로를 뺀 뒤에도 이 주소만은 이 회선으로 물어야 하므로 고정 경로를 따로 둔다(lab.py)
    ok = subprocess.run(["ping", "-c1", "-W0.2", "-I", "wan", TARGET], capture_output=True).returncode == 0
    bad, good = (0, good + 1) if ok else (bad + 1, 0)
    if up and bad >= DOWN:
        up = False
        route("no ")
    elif not up and good >= UP:
        up = True
        route("")
    time.sleep(max(0, EVERY - (time.monotonic() - t)))
