"""장비 셋: 방화벽(nftables), 원격 접속 계정 DB(Guacamole, PostgreSQL), 정해 둔 서비스(컨테이너).

- 방화벽은 **자기 표 `inet hubctl`만** 만들고 고친다. 원래 규칙(`netlab`이 정의에서 만든 것)은 건드리지 않는다.
  우선순위가 앞서서(-10) 이미 열린 연결도 바로 끊기고, 원소마다 시간이 있어 지나면 방화벽이 스스로 푼다.
- 값은 셸을 거치지 않는다. 주소는 `IPv4Address`로 읽은 것만, 계정은 정해진 글자만 받고 psql 변수로 넘긴다.
- 조치한 뒤 장비에서 다시 읽어 확인한다. 명령이 성공했다는 것만으로 됐다고 하지 않는다.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
import urllib.request
from collections.abc import Callable
from ipaddress import IPv4Address

Run = Callable[[list[str], str], tuple[int, str, str]]

ACCOUNT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$")
SCHEMA = """\
table inet hubctl {
    set blocked { type ipv4_addr; flags timeout; counter; }
    set isolated { type ipv4_addr; flags timeout; counter; }
    chain forward {
        type filter hook forward priority -10; policy accept;
        ip saddr @blocked log group 1 counter drop comment "hub-blocked"
        ip daddr @blocked log group 1 counter drop comment "hub-blocked"
        ip saddr @isolated log group 1 counter drop comment "hub-isolated"
        ip daddr @isolated log group 1 counter drop comment "hub-isolated"
    }
}
"""


class DeviceError(Exception):
    """장비가 거절했거나 닿지 않는다. 메시지는 화면에 보여도 되는 글."""


def run(args: list[str], stdin: str) -> tuple[int, str, str]:
    try:
        p = subprocess.run(args, input=stdin.encode(), capture_output=True, timeout=40)  # 바이트로: 윈도우의 글 모드는 줄바꿈을 CRLF로 바꿔 nft가 거절한다
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, "", type(e).__name__
    return p.returncode, p.stdout.decode("utf-8", "replace").replace("\r\n", "\n"), p.stderr.decode("utf-8", "replace")


class Firewall:
    def __init__(self, where: str, run: Run = run):
        self.cmd = ["nft"] if where == "local" else ["docker", "exec", "-i", where.removeprefix("docker:"), "nft"]
        self.run = run

    def _nft(self, *args: str, stdin: str = "", what: str) -> str:
        rc, out, err = self.run([*self.cmd, *args], stdin)
        if rc != 0:
            raise DeviceError(f"방화벽이 거절했습니다({what}): {(err.strip().splitlines() or ['응답 없음'])[0][:200]}")
        return out

    def ensure(self) -> None:
        if self.run([*self.cmd, "list", "table", "inet", "hubctl"], "")[0] != 0:
            self._nft("-f", "-", stdin=SCHEMA, what="조치용 표")

    def members(self, name: str) -> dict[str, tuple[int | None, int]]:
        """주소 → (풀리기까지 남은 초, 그동안 막은 패킷 수)."""
        doc = json.loads(self._nft("-j", "list", "set", "inet", "hubctl", name, what="조회"))
        rows = next((x["set"].get("elem") or [] for x in doc["nftables"] if "set" in x), [])
        out: dict[str, tuple[int | None, int]] = {}
        for e in rows:
            v = e["elem"] if isinstance(e, dict) else {"val": e}
            out[v["val"]] = v.get("expires"), (v.get("counter") or {}).get("packets") or 0
        return out

    def put(self, name: str, ip: IPv4Address, minutes: int) -> bool:
        """막는다. 이미 있으면 시간을 새로 준다(지우고 넣기를 한 묶음으로)."""
        self.ensure()
        old = f"delete element inet hubctl {name} {{ {ip} }}\n" if str(ip) in self.members(name) else ""
        self._nft("-f", "-", stdin=f"{old}add element inet hubctl {name} {{ {ip} timeout {int(minutes)}m }}\n", what="차단 규칙")
        return str(ip) in self.members(name)

    def drop(self, name: str, ip: IPv4Address) -> bool:
        self.ensure()
        if str(ip) in self.members(name):
            self._nft("-f", "-", stdin=f"delete element inet hubctl {name} {{ {ip} }}\n", what="해제")
        return str(ip) not in self.members(name)


class RemoteAccounts:
    def __init__(self, container: str, run: Run = run):
        self.cmd = ["docker", "exec", "-i", container, "psql", "-U", "guacamole", "-d", "guacamole", "-XAtq", "-v", "ON_ERROR_STOP=1"]
        self.run = run

    def _sql(self, sql: str, account: str | None = None) -> list[list[str]]:
        rc, out, err = self.run([*self.cmd, *(["-v", f"acct={account}"] if account else []), "-F", "\t", "-f", "-"], sql)
        if rc != 0:
            raise DeviceError(f"원격 접속 계정 DB가 답하지 않았습니다: {(err.strip().splitlines() or ['응답 없음'])[0][:200]}")
        return [ln.split("\t") for ln in out.splitlines() if ln]

    def locked(self) -> list[str]:
        return [r[0] for r in self._sql("SELECT e.name FROM guacamole_user u JOIN guacamole_entity e USING (entity_id) WHERE u.disabled ORDER BY 1;")]

    def sessions(self) -> list[dict]:
        return [{"user": r[0], "from": r[1], "since": r[2]} for r in self._sql(
            "SELECT username, coalesce(remote_host, ''), to_char(start_date AT TIME ZONE 'Asia/Seoul', 'YYYY-MM-DD\"T\"HH24:MI:SS') "
            "FROM guacamole_connection_history WHERE end_date IS NULL ORDER BY start_date;")]

    def set_locked(self, account: str, on: bool) -> bool:
        rows = self._sql("UPDATE guacamole_user u SET disabled = " + ("true" if on else "false") + " FROM guacamole_entity e "
                         "WHERE e.entity_id = u.entity_id AND e.type = 'USER' AND e.name = :'acct' RETURNING e.name;", account)
        if not rows:
            raise DeviceError("원격 접속 서버에 그 계정이 없습니다.")
        return (account in self.locked()) == on


def http_up(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=3) as r:  # noqa: S310  설정에 적은 주소만
            return r.status == 200
    except (OSError, ValueError):
        return False


class Services:
    """설정에 적은 서비스만 다시 시작한다. 컨테이너가 떴다는 것으로 끝내지 않고 상태 주소가 답할 때까지 본다. 로그는 컨테이너에 그대로 남는다."""

    def __init__(self, rows: tuple[tuple[str, str, str], ...], run: Run = run, up: Callable[[str], bool] = http_up, wait_sec: float = 45):
        self.rows = {name: (box, url) for name, box, url in rows}
        self.run, self.up, self.wait_sec = run, up, wait_sec

    def state(self) -> list[dict]:
        return [{"name": n, "up": self.up(url)} for n, (_, url) in self.rows.items()]

    def restart(self, name: str) -> bool:
        box, url = self.rows[name]
        rc, _, err = self.run(["docker", "restart", "-t", "10", box], "")
        if rc != 0:
            raise DeviceError(f"서비스를 다시 시작하지 못했습니다: {(err.strip().splitlines() or ['응답 없음'])[0][:200]}")
        end = time.monotonic() + self.wait_sec
        while not (ok := self.up(url)) and time.monotonic() < end:
            time.sleep(1)
        return ok
