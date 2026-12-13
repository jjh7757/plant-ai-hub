"""연결 브로커: 풀의 지금 상태를 읽어 게이트웨이가 나눠 줄 데스크톱을 맞춘다. 게이트웨이와 같은 네트워크 안에서 돈다.

    준비된 데스크톱       → 나눠 주는 묶음에 넣는다
    누가 쓰는 데스크톱     → 묶음에서 빼고 그 사람에게만 보여 준다(연결이 끊겨도 하던 데로 돌아온다)
    켜는 중·고장·모름      → 아무에게도 주지 않는다

DB 계정은 이 일에 필요한 열만 고칠 수 있다(tools/gateway.py). 풀에서는 상태를 읽기만 한다.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request

import psycopg

URL, DB, POOL = os.environ["POOL_URL"], os.environ["DB"], "가상 데스크톱"
MINE = os.environ["DESKTOPS"].split(",")  # 이 이름의 연결만 만진다. 게이트웨이의 다른 연결은 남의 것이다
STALE = 15  # 이만큼 상태를 못 읽으면 모르는 것으로 본다


def wanted(state: dict | None) -> dict[str, tuple[bool, str | None]]:
    """자리 → (묶음에 넣을지, 보여 줄 사람)."""
    if state is None:
        return {}
    return {n: (s["state"] == "준비됨", s.get("user") if s["state"] == "사용 중" else None) for n, s in state.items()}


def apply(cur: psycopg.Cursor, want: dict[str, tuple[bool, str | None]]) -> list[str]:
    done = []
    gid = cur.execute("SELECT connection_group_id FROM guacamole_connection_group WHERE connection_group_name = %s", [POOL]).fetchone()[0]
    for cid, name, parent in cur.execute("SELECT connection_id, connection_name, parent_id FROM guacamole_connection WHERE connection_name = ANY(%s)", [MINE]).fetchall():
        free, user = want.get(name, (False, None))
        if (parent == gid) != free:
            cur.execute("UPDATE guacamole_connection SET parent_id = %s WHERE connection_id = %s", [gid if free else None, cid])
            done.append(f"{name} {'나눠 줌' if free else '뺌'}")
        gone = cur.execute("DELETE FROM guacamole_connection_permission p USING guacamole_entity e WHERE e.entity_id = p.entity_id AND p.connection_id = %s "
                           "AND lower(e.name) <> lower(%s) RETURNING e.name", [cid, user or ""]).fetchall()
        done += [f"{name} {n} 거둠" for (n,) in gone]
        if user:
            new = cur.execute("INSERT INTO guacamole_connection_permission (entity_id, connection_id, permission) SELECT entity_id, %s, 'READ' "
                              "FROM guacamole_entity WHERE type = 'USER' AND lower(name) = lower(%s) ON CONFLICT DO NOTHING RETURNING 1", [cid, user]).fetchall()
            done += [f"{name} → {user}"] if new else []
    return done


def main() -> None:
    state, seen = None, 0.0
    while True:
        try:
            with urllib.request.urlopen(URL, timeout=3) as res:
                state, seen = json.load(res), time.monotonic()
        except (OSError, ValueError) as e:
            if state is not None and time.monotonic() - seen > STALE:
                state = None
                print("풀 상태를 모름, 나눠 주지 않음:", e)
        try:
            with psycopg.connect(DB, connect_timeout=5) as con, con.cursor() as cur:
                for line in apply(cur, wanted(state)):
                    print(line)
        except psycopg.Error as e:
            print("게이트웨이 DB:", str(e).strip())
        time.sleep(1)


if __name__ == "__main__":
    main()
