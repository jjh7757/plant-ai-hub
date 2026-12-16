"""실습망(plant/netlab)에서 조치가 정말 듣는지 본다. 시험한 조치는 끝에서 모두 푼다.

    cd plant/ops/responder; uv run python tools/live_respond.py

밖의 공격자(10.90.90.66)와 협력사(10.90.90.25) 자리에서 원격 접속 게이트웨이(10.90.15.80:443)로 실제 접속해 본다.
공격자만 막히고 협력사는 그대로여야 한다. 원격 접속 계정은 DB의 잠금 칸을 다시 읽어 확인한다.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from ipaddress import ip_network
from pathlib import Path

from plantrespond.app import Refused, Responder
from plantrespond.config import Config

GATE, BAD, PEER, ACCOUNT = "10.90.15.80", "10.90.90.66", "10.90.90.25", "ext01"


def opens(box: str, ip: str, port: int) -> bool:
    return subprocess.run(["docker", "exec", f"netlab-{box}-1", "nc", "-z", "-w", "3", ip, str(port)], capture_output=True).returncode == 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    bad = 0

    def check(name: str, ok: bool) -> None:
        nonlocal bad
        bad += not ok
        print(("통과  " if ok else "실패  ") + name, flush=True)

    with tempfile.TemporaryDirectory() as d:
        r = Responder(Config(fw="docker:netlab-fw-1", remote_db="netlab-guac-db-1", protect=(ip_network("10.90.40.53/32"),), data_dir=Path(d)))
        do = lambda kind, target, op="적용": r.act({"kind": kind, "op": op, "target": target, "minutes": 5})  # noqa: E731
        before = {(x["kind"], x["target"]) for x in r.state()["active"]}
        locked = ("계정잠금", ACCOUNT) in before  # 누가 이미 잠가 두었으면 그 시험만 건너뛴다
        if before & {("주소차단", BAD), ("서버분리", GATE)}:
            print("시험할 대상에 이미 걸린 조치가 있어 건드리지 않습니다.")
            return 1
        try:
            check("차단 전: 공격자가 게이트웨이에 접속된다", opens("attacker", GATE, 443))
            do("주소차단", BAD)
            check("차단 뒤: 공격자가 막힌다", not opens("attacker", GATE, 443))
            check("막은 횟수를 센다", any(x["target"] == BAD and x["hits"] > 0 for x in r.state()["active"]))
            check("차단 뒤: 다른 주소는 그대로다", opens("partner", GATE, 443))
            do("주소차단", BAD, "해제")
            check("해제 뒤: 다시 접속된다", opens("attacker", GATE, 443))
            do("서버분리", GATE)
            check("분리 뒤: 아무도 게이트웨이에 닿지 못한다", not opens("attacker", GATE, 443) and not opens("partner", GATE, 443))
            do("서버분리", GATE, "해제")
            check("분리 해제 뒤: 다시 접속된다", opens("partner", GATE, 443))
            if locked:
                print(f"건너뜀 계정 잠금: {ACCOUNT}은(는) 이미 잠겨 있다", flush=True)
            else:
                do("계정잠금", ACCOUNT)
                check("잠근 계정이 장비의 상태에 보인다", {"kind": "계정잠금", "target": ACCOUNT, "left_sec": None, "hits": 0} in r.state()["active"])
            try:
                do("주소차단", "10.90.40.53")
                check("보호 주소는 거절한다", False)
            except Refused as e:
                check("보호 주소는 거절한다", e.code == "protected")
        finally:
            for kind, target in (("주소차단", BAD), ("서버분리", GATE), *([] if locked else [("계정잠금", ACCOUNT)])):
                do(kind, target, "해제")
        check("시험 전의 상태로 돌아왔다", {(x["kind"], x["target"]) for x in r.state()["active"]} == before)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
