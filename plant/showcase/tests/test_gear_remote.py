"""원격 접속 게이트웨이·데스크톱 gear(gear/remote, gear/desktop)의 짜임새와 안전장치. 컨테이너 없이 파일만 본다.
살아 있는 스택으로 실제로 침입·조치가 되는지는 gear/remote/합치기.md의 "로컬 확인" 절차로 손으로 잰다.

    cd plant/hub/backend; uv run pytest ../../showcase/tests/test_gear_remote.py
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

SHOW = Path(__file__).resolve().parents[1]
GEAR = SHOW / "gear"
REMOTE, DESKTOP = GEAR / "remote", GEAR / "desktop"
COMPOSE = (REMOTE / "compose.yaml").read_text(encoding="utf-8")


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


gen = load("gen_secrets", REMOTE / "gen_secrets.py")
breach = load("breach", REMOTE / "breach.py")


def service(name: str) -> str:
    """compose 의 한 서비스 블록 글(들여쓰기 2칸 이름 기준)."""
    body = COMPOSE.split("\nservices:\n", 1)[1]
    parts = re.split(r"^  ([a-z][\w-]*):\s*$", body, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2]))[name]


# ---------------------------------------------------------------- compose: 안전장치

def test_망은_internal이고_호스트_포트를_열지_않는다():
    assert "internal: true" in COMPOSE
    assert not re.search(r"^\s*ports:", COMPOSE, re.M), "호스트 포트를 열면 안 된다"


def test_도커_소켓을_어디에도_마운트하지_않는다():
    assert "docker.sock" not in COMPOSE and "/var/run/docker" not in COMPOSE


def test_권한을_줄이고_힘을_뺀다():
    assert COMPOSE.count("cap_drop: [ALL]") >= 6
    assert "no-new-privileges:true" in COMPOSE
    assert COMPOSE.count("mem_limit:") >= 7
    assert COMPOSE.count('max-size: "5m"') >= 1


def test_막는_장치를_끄지_않고_시간만_15초로():
    assert 'BAN_ADDRESS_DURATION: "15"' in COMPOSE   # 설계: 300초 → 15초(막음 자체는 켠다)
    assert 'BAN_MAX_INVALID_ATTEMPTS: "5"' in COMPOSE
    assert "BAN_ENABLED" not in COMPOSE


def test_Java_힙_상한으로_메모리를_줄인다():
    assert "-Xmx192m" in COMPOSE and "MaxMetaspaceSize" in COMPOSE


def test_PostgreSQL은_망에_포트를_열지_않고_소켓으로만():
    assert "listen_addresses=127.0.0.1" in COMPOSE
    assert "/run/remote-pg" in COMPOSE and "/run/remote-pg-ro" in COMPOSE  # 조치 서버용·수집기용 소켓을 나눈다


# ---------------------------------------------------------------- 비밀값 나누기: 쓰는 곳마다 그 값만

def test_비밀값은_쓰는_곳마다_다른_볼륨으로_나뉜다():
    assert {"remote-master", "remote-db-secret", "remote-desktop-secret", "remote-tls-secret", "breach-creds"} <= set(
        re.findall(r"^  ([\w-]+):", COMPOSE.split("\nvolumes:\n", 1)[1], re.M))


def test_데스크톱에는_데스크톱_비밀번호_하나만_온다():
    d = service("desktop")
    assert "remote-desktop-secret:/run/desktop-secret:ro" in d
    # 훔친 세션이 도는 desktop 에 DB 비밀번호·TLS 열쇠·씨앗 원본·훔친 자격이 없어야 한다
    for leak in ("remote-db-secret", "remote-tls-secret", "remote-master", "breach-creds"):
        assert leak not in d, f"desktop 에 {leak} 가 붙으면 안 된다"


def test_DB비밀번호는_guac_db와_remote만_TLS는_remote_tls만():
    assert "remote-db-secret:/run/db-secret:ro" in service("guac-db")
    assert "remote-db-secret:/run/db-secret:ro" in service("remote")
    assert "remote-tls-secret:/certs:ro" in service("remote-tls")
    # TOTP 씨앗 원본(master)은 어느 장비에도 안 붙는다
    for svc in ("guac-db", "remote", "remote-tls", "desktop", "attacker"):
        assert "remote-master" not in service(svc), f"{svc} 에 씨앗 원본(master)이 붙으면 안 된다"


def test_데스크톱_비밀번호_파일은_root만_읽는다():
    src = (REMOTE / "gen_secrets.py").read_text(encoding="utf-8")
    assert re.search(r'"desktop" / "desktoppw".*0o600', src), "desktoppw 는 0600(root)로 써야 한다"


# ---------------------------------------------------------------- 계정 seed: 2단계 인증이 등록된 상태로 시작

def test_seed는_기본계정을_지우고_ext01과_연결을_넣는다():
    env = {"GUAC_USER_PASSWORD": "Secret1Password", "DESKTOP_PASSWORD": "Desktop1Password", "GUAC_DB_PASSWORD": "x"}
    sql = gen.seed_sql(env, "JBSWY3DPEHPK3PXP", "10.93.0.11")
    assert "DELETE FROM guacamole_entity WHERE name = 'guacadmin'" in sql
    assert "'ext01'" in sql and "connection_name" in sql
    assert "'extworker'" in sql and "10.93.0.11" in sql
    assert "'disable-copy', 'true'" in sql and "'disable-paste', 'true'" in sql


def test_2단계_인증이_사람_손_없이_등록된_상태다():
    sql = gen.seed_sql({"GUAC_USER_PASSWORD": "p", "DESKTOP_PASSWORD": "d", "GUAC_DB_PASSWORD": "x"}, "JBSWY3DPEHPK3PXP", "10.93.0.11")
    assert "'guac-totp-key-secret', 'JBSWY3DPEHPK3PXP'" in sql
    assert "'guac-totp-key-confirmed', 'true'" in sql


def test_비밀번호_원문이_seed에_남지_않는다():
    pw = "VerySecret123Password"
    sql = gen.seed_sql({"GUAC_USER_PASSWORD": pw, "DESKTOP_PASSWORD": "d", "GUAC_DB_PASSWORD": "x"}, "JBSWY3DPEHPK3PXP", "10.93.0.11")
    assert pw not in sql
    assert re.search(r"decode\('[0-9a-f]{64}', 'hex'\)", sql)


# ---------------------------------------------------------------- 수집기 DB 권한: 접속 이력만 읽는 역할

def test_수집기_역할은_접속_이력만_읽는다():
    sql = gen.roles_sql()
    assert "collector_ro" in sql
    assert "GRANT SELECT ON guacamole_user_history" in sql   # 접속 이력만
    assert "guacamole_user" not in sql.replace("guacamole_user_history", "")  # 비밀번호 해시가 든 표에 권한 없음
    assert "INSERT" not in sql and "UPDATE" not in sql and "DELETE" not in sql  # 쓰기(잠금)는 못 한다


def _rules(name: str) -> list[list[str]]:
    return [l.split() for l in (REMOTE / name).read_text(encoding="utf-8").splitlines() if l.strip() and not l.lstrip().startswith("#")]


def test_소켓은_trust가_아니라_peer와_uid_대응표로만():
    hba = _rules("pg_hba.conf")
    local = [r for r in hba if r[0] == "local"]
    assert local and all("trust" not in r for r in local)             # 소켓 줄에 trust 없음
    assert all(r[3] == "peer" and "map=guac" in r for r in local)     # 붙은 uid 로 가른다
    assert ["host", "guacamole", "guacamole", "127.0.0.1/32", "scram-sha-256"] in hba  # 웹앱은 비밀번호
    assert not any("trust" in r for r in hba)


def test_uid_대응표는_관리자와_수집기를_가른다():
    ident = {(r[1], r[2]) for r in _rules("pg_ident.conf") if r[0] == "guac"}
    assert ident == {("root", "guacamole"), ("postgres", "guacamole"), ("plant", "collector_ro")}
    df = (REMOTE / "Dockerfile.db").read_text(encoding="utf-8")
    assert "plant:x:10500:10500" in df   # peer 가 uid 10500 의 이름을 찾는다


# ---------------------------------------------------------------- 데스크톱: 가볍고, 관리 권한 없고, 빈 세션

def test_데스크톱은_가벼운_xrdp_이미지다():
    df = (DESKTOP / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM debian:12-slim" in df
    installed = "\n".join(l for l in df.splitlines() if not l.lstrip().startswith("#"))
    assert "xfce4" not in installed and "epiphany" not in installed
    assert "xrdp" in installed and "xorgxrdp" in installed


def test_접속_계정은_관리_권한이_없고_세션은_비어_있다():
    sh = (DESKTOP / "start-xrdp.sh").read_text(encoding="utf-8")
    assert "sudo" not in sh
    assert "useradd" in sh and "desktoppw" in sh            # 비밀번호는 데스크톱 전용 파일에서
    assert "sleep infinity" in sh                           # 세션은 아무 일도 하지 않는다
    assert "recon" not in sh                                # 로그인만으로 탐색이 돌지 않는다
    assert "KillDisconnected=true" in sh
    assert not (DESKTOP / "recon.py").exists()              # 미리 든 recon.py 를 없앴다


# ---------------------------------------------------------------- 탐색은 로그인한 사람이 시작한 상자 일

def test_scan은_열린_세션_안에서_그_계정으로_돈다():
    scan = (DESKTOP / "jobs" / "scan").read_text(encoding="utf-8")
    assert "pgrep -u" in scan and "Xorg" in scan            # 열린 세션이 있어야
    assert "exit 1" in scan                                 # 없으면 실패
    assert ".cache/netscan.py" in scan                      # netlab 과 같은 자리에 써서
    assert "runuser -u" in scan                             # 그 계정으로 돈다
    assert "/proc/" in scan                                 # 세션(Xorg)이 닫히면 스스로 멈춘다


def test_연결이_닫히면_설정이_아니라_감시로_세션을_끝낸다():
    g = (DESKTOP / "session-guard.sh").read_text(encoding="utf-8")
    assert ":0D3D" in g and '"01"' in g and "tcp6" in g   # 3389 에 맺힌(ESTABLISHED) 연결을 본다(IPv6 소켓 포함)
    assert "GRACE" in g and "SESSION_GRACE_SEC" in g      # 짧은 끊김에는 끝내지 않는다
    assert 'pkill -TERM -u "$U"' in g                     # 접속 계정의 프로세스만
    assert "session-guard.sh" in (DESKTOP / "start-xrdp.sh").read_text(encoding="utf-8")
    assert "session-guard.sh" in (DESKTOP / "Dockerfile").read_text(encoding="utf-8")


def test_scan_end는_프로그램을_끄고_파일을_지운다():
    end = (DESKTOP / "jobs" / "scan-end").read_text(encoding="utf-8")
    assert "pkill" in end and "netscan.py" in end
    assert "rm -f" in end
    assert "true" in end.splitlines()[-1]                   # 몇 번 해도 안전(끝을 0으로)


# ---------------------------------------------------------------- 공격 재현: 값은 볼륨·환경 변수로만, 끝내기는 몇 번 해도 안전

def test_breach는_자격을_파일에서_읽고_명령줄로_받지_않는다():
    src = (REMOTE / "breach.py").read_text(encoding="utf-8")
    assert "CREDS" in src and "creds.env" in src
    assert "range(12)" in src
    assert "guac-totp" in src


def test_끝내기는_몇_번_해도_안전하다(tmp_path, monkeypatch):
    monkeypatch.setattr(breach, "PIDFILE", str(tmp_path / "none.pid"))
    monkeypatch.setattr(breach, "TOKFILE", str(tmp_path / "none.token"))
    assert breach.end() == 0
    assert breach.end() == 0


def test_totp는_기본값_SHA1_6자리다():
    code = breach.totp("JBSWY3DPEHPK3PXP", at=0)
    assert len(code) == 6 and code.isdigit()
