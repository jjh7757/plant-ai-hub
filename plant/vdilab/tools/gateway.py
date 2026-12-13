"""원격 접속 게이트웨이(netlab의 Guacamole)에 AD 로그인과 데스크톱 풀을 넣는다. vdi.py gateway 가 부른다. 여러 번 돌려도 된다."""

from __future__ import annotations

import os
import subprocess
import tomllib

import ad
from vdi import ADLAB, DESKTOPS, NETLAB, ROOT, broker_password, compose

POOL = "가상 데스크톱"


def netlab(*args: str, **kw) -> subprocess.CompletedProcess:
    env = {**os.environ, **ad.env(), "VDILAB_DIR": ROOT.as_posix()}
    return subprocess.run(["docker", "compose", "-p", "netlab", "--project-directory", str(NETLAB), "-f", str(NETLAB / "compose.yaml"),
                           "-f", str(ROOT / "netlab.override.yaml"), "--env-file", str(NETLAB / ".secrets" / "lab.env"), *args], env=env, **kw)


def sql(text: str) -> str:
    r = subprocess.run(["docker", "exec", "-i", "netlab-guac-db-1", "psql", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-U", "guacamole", "guacamole"],
                       input=text, capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        raise SystemExit("게이트웨이 DB: " + r.stderr[-600:])
    return r.stdout.strip()


def pool_sql() -> str:
    """풀 하나(빈 자리에 나눠 주는 연결 묶음)와 자리마다 연결 하나. 로그인한 사람의 이름과 비밀번호를 그대로 데스크톱에 넘긴다."""
    params = {
        "port": "3389", "username": f"${{GUAC_USERNAME}}@{ad.DOMAIN}", "password": "${GUAC_PASSWORD}", "security": "any", "ignore-cert": "true",
        "disable-copy": "true", "disable-paste": "true", "enable-drive": "false", "enable-printing": "false", "enable-wallpaper": "false",
        "recording-path": "/recordings", "create-recording-path": "true", "recording-name": "${GUAC_USERNAME}-${GUAC_DATE}-${GUAC_TIME}",
        "server-layout": "en-us-qwerty", "timezone": "Asia/Seoul",
    }
    groups = tomllib.loads((ADLAB / "org.toml").read_text(encoding="utf-8"))["role"]["GRP-VDI"]
    out = ["BEGIN;",
           f"INSERT INTO guacamole_connection_group (connection_group_name, type, enable_session_affinity) SELECT '{POOL}', 'BALANCING', true "
           f"WHERE NOT EXISTS (SELECT 1 FROM guacamole_connection_group WHERE connection_group_name = '{POOL}');"]
    gid = f"(SELECT connection_group_id FROM guacamole_connection_group WHERE connection_group_name = '{POOL}')"
    for name, ip in DESKTOPS.items():
        out.append(f"INSERT INTO guacamole_connection (connection_name, protocol, parent_id, max_connections, max_connections_per_user) "
                   f"SELECT '{name}', 'rdp', {gid}, 1, 1 WHERE NOT EXISTS (SELECT 1 FROM guacamole_connection WHERE connection_name = '{name}');")
        cid = f"(SELECT connection_id FROM guacamole_connection WHERE connection_name = '{name}')"
        out.append(f"DELETE FROM guacamole_connection_parameter WHERE connection_id = {cid};")
        values = ", ".join(f"({cid}, '{k}', '{v}')" for k, v in {"hostname": ip, **params}.items())
        out.append(f"INSERT INTO guacamole_connection_parameter (connection_id, parameter_name, parameter_value) VALUES {values};")
    for g in groups:  # AD 그룹과 이름이 같은 그룹을 DB에 두면 그 그룹 사람에게 권한이 간다
        out.append(f"INSERT INTO guacamole_entity (name, type) VALUES ('{g}', 'USER_GROUP') ON CONFLICT DO NOTHING;")
        eid = f"(SELECT entity_id FROM guacamole_entity WHERE name = '{g}' AND type = 'USER_GROUP')"
        out.append(f"INSERT INTO guacamole_user_group (entity_id) VALUES ({eid}) ON CONFLICT DO NOTHING;")
        out.append(f"INSERT INTO guacamole_connection_group_permission (entity_id, connection_group_id, permission) VALUES ({eid}, {gid}, 'READ') ON CONFLICT DO NOTHING;")
    # 연결 브로커의 계정: 데스크톱을 묶음에 넣고 빼기, 쓰는 사람에게 보여 주기만. 비밀번호·기록·관리 권한 표는 읽지도 못한다
    out += ["DO $$ BEGIN CREATE ROLE vdi_broker LOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;",
            f"ALTER ROLE vdi_broker PASSWORD '{broker_password()}';",
            "GRANT SELECT (connection_group_id, connection_group_name) ON guacamole_connection_group TO vdi_broker;",
            "GRANT SELECT (connection_id, connection_name, parent_id), UPDATE (parent_id) ON guacamole_connection TO vdi_broker;",
            "GRANT SELECT (entity_id, name, type) ON guacamole_entity TO vdi_broker;",
            "GRANT SELECT, INSERT, DELETE ON guacamole_connection_permission TO vdi_broker;"]
    return "\n".join([*out, "COMMIT;"])


def trust() -> None:
    """게이트웨이가 믿을 인증서는 도메인 컨트롤러의 것 하나뿐이다."""
    d = ROOT / ".generated" / "trust"
    d.mkdir(parents=True, exist_ok=True)
    (d / "trust.jks").unlink(missing_ok=True)
    subprocess.run(["docker", "run", "--rm", "--user", "0:0", "--entrypoint", "keytool", "-v", f"{(ROOT / '.generated').as_posix()}:/g", "guacamole/guacamole:1.6.0",
                    "-importcert", "-noprompt", "-alias", "dc01", "-file", "/g/dc01-ldaps.pem", "-keystore", "/g/trust/trust.jks", "-storepass", "changeit"],
                   check=True, capture_output=True)


def apply() -> None:
    if not (ROOT / ".generated" / "dc01-ldaps.pem").exists():
        raise SystemExit("먼저 vdi.py ad 를 돌린다")
    trust()
    sql(pool_sql())
    netlab("up", "-d", "--no-deps", "remote", check=True)
    compose("up", "-d", "--build", "--force-recreate", "broker")
    print("게이트웨이에 AD 로그인과 풀을 넣었습니다: https://127.0.0.1:8443/ (사번으로 로그인)")


def direct(user: str, viewer: str) -> str:
    """검증용: 게이트웨이의 사용자 확인을 건너뛰고 user의 비밀번호로 vdi02에 바로 붙는 임시 연결. viewer에게만 보인다."""
    undirect()
    pw = ad.env()["USER_PASSWORD"].replace("'", "''")
    values = {"hostname": DESKTOPS["vdi02"], "port": "3389", "username": f"{user}@{ad.DOMAIN}", "password": pw, "ignore-cert": "true", "security": "any"}
    cid = "(SELECT connection_id FROM guacamole_connection WHERE connection_name = 'verify-direct')"
    return sql("INSERT INTO guacamole_connection (connection_name, protocol) VALUES ('verify-direct', 'rdp');"
               f"INSERT INTO guacamole_connection_parameter (connection_id, parameter_name, parameter_value) VALUES {', '.join(f'({cid}, {k!r}, {chr(39)}{v}{chr(39)})' for k, v in values.items())};"
               f"INSERT INTO guacamole_connection_permission SELECT entity_id, {cid}, 'READ' FROM guacamole_entity WHERE name = '{viewer}' AND type = 'USER'; SELECT {cid};")


def undirect() -> None:
    sql("DELETE FROM guacamole_connection WHERE connection_name = 'verify-direct';")
