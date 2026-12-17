"""원격 접속 게이트웨이의 비밀값과 Guacamole 초기화 SQL 을 그 서버에서 만든다. 표준 라이브러리 + openssl 만 쓴다.

    python3 gen_secrets.py <출력폴더>
    # 예: /out  (compose·deploy 가 그 아래 하위 폴더에 저마다 다른 볼륨을 붙인다)

쓰는 곳마다 폴더를 나눈다. 훔친 계정의 세션이 도는 desktop 에는 그 데스크톱 비밀번호 하나만, 그것도 root 만 읽게 둔다.
이미 있는 값은 그대로 두고 빠진 것만 더한다(다시 켜도 같다). 값은 출력하지 않는다. 저장소·이미지·로그·명령줄에 값을 남기지 않는다.

<출력폴더> 아래(폴더마다 다른 볼륨이 붙는다)
- master/  (어느 장비에도 붙이지 않는다. deploy·init 만 본다)
    remote.env          세 비밀번호 모음(사람이 다시 만들 때 쓰는 원본)
    totp.secret         ext01 의 2단계 인증 씨앗 원본. **어느 장비에도 붙이지 않는다**
- db/pgpw               PostgreSQL 비밀번호. guac-db 와 remote 만 붙인다
- desktop/desktoppw     데스크톱 로그인 비밀번호. desktop 만, root(0600)만 읽는다
- tls/remote.crt,.key   게이트웨이 TLS. remote-tls 만 붙인다
- creds/creds.env       공격 재현이 쓰는 "훔친" 자격(계정·비밀번호·씨앗). attacker 만 붙인다
- guac-init/02-seed.sql 기본 계정 삭제 + ext01(비밀번호 해시 + 2단계 인증 등록) + 데스크톱 연결. guac-db 만
- guac-init/03-roles.sql 수집기 전용 읽기 역할(접속 이력만). guac-db 만

01-schema.sql(Guacamole 표 전체)은 guacamole 이미지의 initdb.sh 가 따로 만든다(배포 스크립트 또는 compose 의 init).
"""

from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import string
import subprocess
import sys
from base64 import b32encode
from pathlib import Path

ALNUM = string.ascii_letters + string.digits
GUAC_USER = "ext01"          # 밖에서 닿는 원격 접속 계정(실습 계정 DB·netlab 과 같은 이름)
DESKTOP_USER = "extworker"   # 데스크톱 로그인 계정(관리 권한 없음)
COLLECTOR_ROLE = "collector_ro"  # 수집기 전용 읽기 역할(접속 이력만)
CN = "remote.garampower.example"


def write(path: Path, text: str, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, mode)


def read_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                out[k.strip()] = v.strip()
    return out


def pw(n: int = 28) -> str:
    # 영숫자만: 접속 주소·셸·SQL 인자에 안전하다. PostgreSQL·xrdp 비밀번호로 쓴다
    while True:
        s = "".join(secrets.choice(ALNUM) for _ in range(n))
        if any(c.isupper() for c in s) and any(c.islower() for c in s) and any(c.isdigit() for c in s):
            return s


def openssl(*args: str) -> None:
    exe = shutil.which("openssl") or "openssl"
    subprocess.run([exe, *args], check=True, capture_output=True, text=True)


def seed_sql(env: dict[str, str], totp: str, desktop_host: str) -> str:
    """Guacamole 계정 seed. 비밀번호 해시는 SHA256(비밀번호 + 소금의 대문자 16진). TOTP 는 씨앗을 넣고 '등록됨'으로 둔다."""
    salt = secrets.token_bytes(32)
    digest = hashlib.sha256((env["GUAC_USER_PASSWORD"] + salt.hex().upper()).encode()).hexdigest()
    params = {
        "hostname": desktop_host, "port": "3389", "username": DESKTOP_USER, "password": env["DESKTOP_PASSWORD"],
        "security": "any", "ignore-cert": "true",
        "disable-copy": "true", "disable-paste": "true", "enable-drive": "false", "enable-printing": "false",
        "recording-path": "/recordings", "create-recording-path": "true",
        "recording-name": "${GUAC_USERNAME}-${GUAC_DATE}-${GUAC_TIME}",
    }
    vals = ",\n".join(f"  ((SELECT connection_id FROM guacamole_connection WHERE connection_name='vdi'), '{k}', '{v}')"
                      for k, v in params.items())
    # TOTP: 기본값(SHA1·6자리·30초)이라 씨앗만 넣고 'confirmed' 로 둔다. 재현·검증이 쓰는 생성기와 같은 설정이다
    return f"""-- gen_secrets.py 가 만든 계정 seed. 기본 계정 guacadmin 은 지운다.
DELETE FROM guacamole_entity WHERE name = 'guacadmin';
INSERT INTO guacamole_entity (name, type) VALUES ('{GUAC_USER}', 'USER');
INSERT INTO guacamole_user (entity_id, password_hash, password_salt, password_date)
  SELECT entity_id, decode('{digest}', 'hex'), decode('{salt.hex()}', 'hex'), now()
  FROM guacamole_entity WHERE name = '{GUAC_USER}';
INSERT INTO guacamole_user_attribute (user_id, attribute_name, attribute_value)
  SELECT u.user_id, 'guac-totp-key-secret', '{totp}' FROM guacamole_user u JOIN guacamole_entity e USING (entity_id) WHERE e.name = '{GUAC_USER}';
INSERT INTO guacamole_user_attribute (user_id, attribute_name, attribute_value)
  SELECT u.user_id, 'guac-totp-key-confirmed', 'true' FROM guacamole_user u JOIN guacamole_entity e USING (entity_id) WHERE e.name = '{GUAC_USER}';
INSERT INTO guacamole_connection (connection_name, protocol, max_connections_per_user) VALUES ('vdi', 'rdp', 1);
INSERT INTO guacamole_connection_parameter (connection_id, parameter_name, parameter_value) VALUES
{vals};
INSERT INTO guacamole_connection_permission (entity_id, connection_id, permission)
  SELECT e.entity_id, c.connection_id, 'READ' FROM guacamole_entity e, guacamole_connection c
  WHERE e.name = '{GUAC_USER}' AND c.connection_name = 'vdi';
"""


def roles_sql() -> str:
    """수집기 전용 역할: 접속 이력(guacamole_user_history)만 읽는다. 잠금(쓰기)도, 비밀번호 해시가 든 표도 건드리지 못한다.
    비밀번호가 없다(소켓 trust). pg_hba 가 소켓에서 이 역할과 guacamole(조치)만 허용한다."""
    return f"""-- gen_secrets.py: 수집기 전용 읽기 역할. 접속 이력만.
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{COLLECTOR_ROLE}') THEN
    CREATE ROLE {COLLECTOR_ROLE} LOGIN;
  END IF;
END $$;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {COLLECTOR_ROLE};
GRANT CONNECT ON DATABASE guacamole TO {COLLECTOR_ROLE};
GRANT USAGE ON SCHEMA public TO {COLLECTOR_ROLE};
GRANT SELECT ON guacamole_user_history TO {COLLECTOR_ROLE};
"""


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    out = Path(sys.argv[1])
    desktop_host = os.environ.get("DESKTOP_HOST", "10.90.20.11")

    master = out / "master"
    env_path = master / "remote.env"
    env = read_env(env_path)
    for k in ("GUAC_DB_PASSWORD", "GUAC_USER_PASSWORD", "DESKTOP_PASSWORD"):
        env.setdefault(k, pw())
    write(env_path, "# 원본 모음(어느 장비에도 붙이지 않는다). 쓰는 곳마다 아래 폴더로 나눠 준다.\n"
          + "".join(f"{k}={env[k]}\n" for k in ("GUAC_DB_PASSWORD", "GUAC_USER_PASSWORD", "DESKTOP_PASSWORD")), 0o600)

    totp_path = master / "totp.secret"
    totp = totp_path.read_text(encoding="ascii").strip() if totp_path.exists() else b32encode(secrets.token_bytes(20)).decode("ascii")
    write(totp_path, totp, 0o600)

    # 쓰는 곳마다 그 값 하나만. DB 비밀번호(guac-db·remote 둘 다 쓰므로 두 계정이 읽게 0644, infra 전용 볼륨)
    write(out / "db" / "pgpw", env["GUAC_DB_PASSWORD"] + "\n", 0o644)
    # 데스크톱 비밀번호: desktop 만, root(0600)만. 그 안의 extworker 는 못 읽는다
    write(out / "desktop" / "desktoppw", env["DESKTOP_PASSWORD"] + "\n", 0o600)

    crt, key = out / "tls" / "remote.crt", out / "tls" / "remote.key"
    if not crt.exists():
        crt.parent.mkdir(parents=True, exist_ok=True)
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "365", "-subj", f"/CN={CN}",
                "-addext", f"subjectAltName=DNS:{CN},DNS:localhost,IP:127.0.0.1",
                "-addext", "keyUsage=critical,digitalSignature,keyCertSign", "-addext", "extendedKeyUsage=serverAuth",
                "-keyout", str(key), "-out", str(crt))
    os.chmod(key, 0o600)
    os.chmod(crt, 0o644)

    write(out / "guac-init" / "02-seed.sql", seed_sql(env, totp, desktop_host), 0o644)
    write(out / "guac-init" / "03-roles.sql", roles_sql(), 0o644)
    # 공격 재현이 쓰는 "훔친" 자격. attacker 만, 실행 때 볼륨으로만 준다
    write(out / "creds" / "creds.env", f"GUAC_USER={GUAC_USER}\nGUAC_PASSWORD={env['GUAC_USER_PASSWORD']}\nTOTP_SECRET={totp}\n", 0o400)
    print("원격 접속 비밀값과 계정 seed 를 준비했습니다(값은 파일에만, 쓰는 곳마다 따로).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
