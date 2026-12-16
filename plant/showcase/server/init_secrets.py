"""시연 서버의 비밀값을 처음 켤 때 서버에서 만든다(표준 라이브러리만). 이미 있는 값은 그대로 두고 빠진 것만 더한다.

    python3 init_secrets.py <비밀 폴더>          # 예: /opt/plant-showcase/secrets (root만 읽는 0700)

만드는 파일(값은 출력하지 않는다)
- showcase.env (0600): docker compose `--env-file`로만 읽는다. SQL 로그인 비밀번호, 시스템별 세션·암호화 키, 관리자 비밀번호,
  허브 실행 계정 키(HUB_EXEC_ENC_KEY), 사내 모델 API 키, 수집기·백업 도구 키
- mailpit-send-api.htpasswd (0644): 메일함 보내기 API를 막는 아무도 모르는 비밀번호의 해시({SHA}). 비밀번호 원문은 어디에도 남기지 않는다

저장소·이미지·GitHub Actions 기록에는 이 값들이 없다. 서버를 지우면(terraform destroy) 디스크와 함께 없어진다.
키를 바꾸면 DB에 암호화해 둔 연동 키·감사 본문을 풀 수 없으므로 바꾼 뒤에는 재시드한다(README "비밀값").
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
import string
import sys
from pathlib import Path

ALNUM = string.ascii_letters + string.digits

# SQL Server 정책(8자 이상, 대·소문자·숫자 중 셋)과 접속 주소·sqlcmd 인자에 안전한 영숫자만
SQL_PASSWORDS = [
    "MSSQL_SA_PASSWORD", "ERP_DB_PASSWORD", "PMS_DB_PASSWORD", "MES_DB_PASSWORD", "GW_DB_PASSWORD",
    "HUB_OWNER_DB_PASSWORD", "HUB_APP_DB_PASSWORD", "HUB_EXEC_DB_PASSWORD", "MONITOR_OP_DB_PASSWORD", "BACKUP_OP_DB_PASSWORD",
    "MSSQL_DMK_PASSWORD", "BACKUP_CERT_KEY_PASSWORD", "MSSQL_RT_SA_PASSWORD", "RT_DMK_PASSWORD", "RESTORE_RT_DB_PASSWORD",
    "LAB_OP_DB_PASSWORD",  # 실습용 DB erp_hist만(sql/lab_db.sql)
]
# 시스템 세션·CSRF 서명 키(길고 무작위)
SECRET_KEYS = ["ERP_SECRET_KEY", "PMS_SECRET_KEY", "MES_SECRET_KEY", "GW_SECRET_KEY", "HUB_SECRET_KEY"]
# Fernet 키(32바이트 urlsafe base64): 연동 키·감사 본문 암호화. HUB_EXEC_ENC_KEY는 HUB_ENC_KEY와 달라야 한다(허브가 같으면 기동 거부)
FERNET_KEYS = ["ERP_ENC_KEY", "PMS_ENC_KEY", "MES_ENC_KEY", "GW_ENC_KEY", "HUB_ENC_KEY", "HUB_EXEC_ENC_KEY",
               "PLANTCOLLECT_ENC_KEY", "PLANTBACKUP_ENC_KEY", "PLANTRESPOND_ENC_KEY"]
# 관리자 계정(admin·hubadmin) 비밀번호: 공개하지 않는다. 로그인 정책(9자 이상, 숫자·대소문자·특수문자, 같은 문자 3번 연속 금지)
ADMIN_PASSWORDS = ["ERP_ADMIN_PASSWORD", "PMS_ADMIN_PASSWORD", "MES_ADMIN_PASSWORD", "GW_ADMIN_PASSWORD", "HUB_ADMIN_PASSWORD"]
OTHER = ["LLM_API_KEY"]


def no_runs(s: str) -> bool:
    return all(not (a == b == c) for a, b, c in zip(s, s[1:], s[2:]))


def sql_password() -> str:
    while True:
        s = "".join(secrets.choice(ALNUM) for _ in range(28))
        if any(c.isupper() for c in s) and any(c.islower() for c in s) and any(c.isdigit() for c in s) and no_runs(s):
            return s


def admin_password() -> str:
    while True:
        s = "".join(secrets.choice(ALNUM) for _ in range(20)) + "-" + "".join(secrets.choice(ALNUM) for _ in range(4))
        if any(c.isupper() for c in s) and any(c.islower() for c in s) and any(c.isdigit() for c in s) and no_runs(s):
            return s


def fernet_key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")


def read_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                out[k.strip()] = v.strip()
    return out


def main() -> int:
    if len(sys.argv) != 2:
        print("사용: python3 init_secrets.py <비밀 폴더>", file=sys.stderr)
        return 2
    d = Path(sys.argv[1])
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    env_path = d / "showcase.env"
    cur = read_env(env_path)
    made = []
    for k in SQL_PASSWORDS:
        if not cur.get(k):
            cur[k], _ = sql_password(), made.append(k)
    for k in SECRET_KEYS:
        if not cur.get(k):
            cur[k], _ = secrets.token_urlsafe(48), made.append(k)
    for k in FERNET_KEYS:
        if not cur.get(k):
            cur[k], _ = fernet_key(), made.append(k)
    for k in ADMIN_PASSWORDS:
        if not cur.get(k):
            cur[k], _ = admin_password(), made.append(k)
    if not cur.get("LLM_API_KEY"):
        cur["LLM_API_KEY"], _ = secrets.token_urlsafe(40), made.append("LLM_API_KEY")
    if cur["HUB_EXEC_ENC_KEY"] == cur["HUB_ENC_KEY"]:
        raise SystemExit("HUB_EXEC_ENC_KEY와 HUB_ENC_KEY가 같습니다. 둘 중 하나를 지우고 다시 돌리십시오.")
    lines = ["# 시연 서버 비밀값(server/init_secrets.py가 만듦). root만 읽는다. 저장소·이미지·Actions 기록에 두지 않는다."]
    lines += [f"{k}={cur[k]}" for k in (*SQL_PASSWORDS, *SECRET_KEYS, *FERNET_KEYS, *ADMIN_PASSWORDS, *OTHER)]
    lines += [f"{k}={v}" for k, v in cur.items() if k not in (*SQL_PASSWORDS, *SECRET_KEYS, *FERNET_KEYS, *ADMIN_PASSWORDS, *OTHER)]
    tmp = env_path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, env_path)
    os.chmod(env_path, 0o600)
    htp = d / "mailpit-send-api.htpasswd"
    if not htp.is_file():
        pw = secrets.token_urlsafe(32)  # 아무도 모르게 버린다
        digest = base64.b64encode(hashlib.sha1(pw.encode()).digest()).decode("ascii")
        htp.write_text(f"nobody:{{SHA}}{digest}\n", encoding="utf-8")
        made.append("mailpit-send-api.htpasswd")
    os.chmod(htp, 0o644)
    print(f"비밀값 {len(made)}개를 새로 만들었습니다({', '.join(made) if made else '없음'}). 값은 {env_path}에만 있습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
