"""시연 서버 시드·재시드(plant/showcase). `docker compose run --rm seeder`로 파드 안에서 한 번 돈다(표준 라이브러리만).

로컬 시연 절차 `plant/tools/live_ai_demo.py`(AI 02 7절)를 서버 모양으로 옮긴 것이다. 그 모듈의 도우미(하위 프로세스·DB 조회·메일함·허브 로그인·
브리핑 견본 대조)를 그대로 불러 쓰고, 다른 곳만 여기서 정한다.

순서(02 7.1절): DB reset(다섯, 나란히) → 짝짓기(17계정) → [01-18] 다섯 서버 → 새 거래 흐름(live_e2e.py) → 허브 사원 동기화·시연 계정 비밀번호
→ 견본 경보(IF-AI-22)·수집기 키 → [01-19] 다섯 서버 다시 → 야간 작업 자리(백업 전체·로그·첨부 → 복구 시험 → 앵커 수거 → AU.VERIFY)
→ 수집기 1회 → 사내 모델 반입(intake → eval → 다른 IT-OPS 승인) → 에이전트 셋 등록·설치 → 아침 점검 1회(브리핑·메일) → 견본 대조
→ 헬프데스크 두 건(PMS 잠금 해제는 승인·실행까지, 그룹웨어 잠금 해제는 승인 대기로) → 경보 조사 한 번(ERP만 내려 상 경보 → 규칙 판정 + 사내 모델 요약 → 메일 → ERP 복구)
→ 옮겨 싣는 조사 기록(실습망에서 Gemini로 조사한 것, hub demo load-investigations) → 시연 비밀번호(서버마다)·공개 서버 한도 → 메일함 정리.

- 이 컨테이너가 쓰는 서버는 시드 동안만 이 안에서 띄우는 임시 프로세스다(파드의 127.0.0.1:8100~8500, 9510·9520·9530). 상시 서버 컨테이너는
  재시드 스크립트(server/reseed.sh)가 먼저 멈추고, 끝난 뒤 시연 날짜 01-19로 다시 띄운다. 그래서 날짜를 바꿔 다시 띄우는 일도 여기서 한다.
- 비밀값은 compose가 환경 변수로 준다. 접속 주소가 든 환경 파일은 /tmp(tmpfs)에만 쓰고 끝나면 컨테이너와 함께 없어진다. 비밀값·인증번호는 출력하지 않는다.
- 메일 중계(Postfix)는 이 서버에 없다(시스템이 메일함에 바로 보낸다). 그래서 견본 대조 중 "메일 중계" 줄은 `해당 없음`으로 바꿔 적는다.
- 결과: 마지막에 `[통과]`·`[실패]`·`[견본과 다름]`·`[해당 없음]` 수. 실패가 있으면 종료 코드 1.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

PLANT = Path("/app/plant")
SEED_DIR = PLANT / "showcase" / "seed"

# ---- live_ai_demo를 도우미 묶음으로 불러온다(모듈 수준에서 서버를 띄우지 않는다) ----
_spec = importlib.util.spec_from_file_location("live_ai_demo", PLANT / "tools" / "live_ai_demo.py")
D = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(D)

E = os.environ
DOMAIN = E["SHOWCASE_DOMAIN"]
SCHEME = E.get("SHOWCASE_SCHEME", "https")
SUFFIX = E.get("SHOWCASE_URL_SUFFIX", "")
DEMO_PW = E.get("SHOWCASE_DEMO_PASSWORD") or "Demo#pass2027"
SEED_PW = "Demo#pass2027"  # 네 시스템 seed의 DEMO_PASSWORD(저장소에 공개된 값). 아래 seed_pw()가 파일에서 다시 확인한다
MODEL_FILE = Path("/llm/models") / E["SHOWCASE_MODEL_FILE"]
MODEL_SHA256 = E["SHOWCASE_MODEL_SHA256"].lower()
SRC_DIR = Path("/llm") / E.get("SHOWCASE_SRC_DIRNAME", "kanana-2-3b-instruct")
INTAKE = Path("/var/lib/plant/model-intake/upstream.json")
COLLECT_DATA = Path("/var/lib/plant/collector")
BACKUP_DATA = Path("/var/lib/plant/backup")
AGENT_ENV = {"ops_morning": Path("/run/agent-secrets/ops_morning/.env"), "helpdesk": Path("/run/agent-secrets/helpdesk/.env"),
             "incident": Path("/run/agent-secrets/incident/.env")}
ATTACH = {"erp": "erp/backend/data/attach", "pms": "pms/backend/data/files", "mes": "mes/backend/data/attach",
          "gw": "gw/backend/data/attach"}
# 복구 시험 인스턴스: 파드 이름공간 밖(운영 인스턴스의 DAC가 127.0.0.1:1434를 쓴다), 파드 망에서 이름으로 닿는다
RT_HOST, RT_PORT = E.get("SHOWCASE_RT_HOST", "mssql-rt"), int(E.get("SHOWCASE_RT_PORT", "1433"))


def url(sub: str) -> str:
    return f"{SCHEME}://{sub}.{DOMAIN}{SUFFIX}"


def q(pw: str) -> str:
    return urllib.parse.quote(pw, safe="")


def db_url(login: str, db: str, pw_env: str) -> str:
    return f"mssql+pymssql://{login}:{q(E[pw_env])}@127.0.0.1:1433/{db}"


# ---------------------------------------------------------------- live_ai_demo 도우미를 서버 모양으로 바꿔 끼운다

ENV_APP = D.WORK / "showcase.env"
ENV_OWNER = D.WORK / "showcase-owner.env"
ENV_BACKUP = D.WORK / "backup.env"
ENV_COLLECT = D.WORK / "collector.env"
ENV_RESPOND = D.WORK / "respond.env"
ENV_EXEC = D.WORK / "showcase-exec.env"  # 승인 실행기(hub_exec 로그인). 시드 동안 임시 프로세스에만 쓴다


def write_env_files() -> None:
    """접속 주소·바깥 주소·메일 설정(이 컨테이너의 /tmp에만). 키(*_SECRET_KEY 등)는 프로세스 환경 변수로 넘어간다."""
    smtp = lambda p: [f"{p}_SMTP_HOST=127.0.0.1", f"{p}_SMTP_PORT=1025", f"{p}_SMTP_FROM=no-reply-{p.lower()}@garampower.example"]  # noqa: E731
    app = [
        f"ERP_DATABASE_URL={db_url('erp_app', 'erp', 'ERP_DB_PASSWORD')}", "ERP_GW_MODE=http", *smtp("ERP"),
        f"PMS_DATABASE_URL={db_url('pms_app', 'pms', 'PMS_DB_PASSWORD')}", f"PMS_BASE_URL={url('pms')}", *smtp("PMS"),
        f"MES_DATABASE_URL={db_url('mes_app', 'mes', 'MES_DB_PASSWORD')}",
        f"GW_DATABASE_URL={db_url('gw_app', 'gw', 'GW_DB_PASSWORD')}", f"GW_BASE_URL={url('gw')}",
        f"GW_ERP_URL={url('erp')}/", f"GW_PMS_URL={url('pms')}/", f"GW_MES_URL={url('mes')}/", *smtp("GW"),
        f"HUB_DATABASE_URL={db_url('hub_app', 'hub', 'HUB_APP_DB_PASSWORD')}", f"HUB_PUBLIC_URL={url('hub')}",
        "HUB_SMTP_HOST=127.0.0.1", "HUB_SMTP_PORT=1025", "HUB_SMTP_FROM=no-reply@garampower.example",
        # live_e2e.py가 부르는 live_run.py(대기열 송신·작업)는 이 파일만 받는다. 기준일 01-18(②부터는 날짜 파일이 덮는다)
        *[f"{s.upper()}_DEMO_TODAY={D.PREP_DAY}" for s in (*D.SYSTEMS, "hub")],
    ]
    hub_app = next(x for x in app if x.startswith("HUB_DATABASE_URL="))
    owner = [f"HUB_OWNER_DATABASE_URL={db_url('hub_owner', 'hub', 'HUB_OWNER_DB_PASSWORD')}", hub_app]
    # 승인 실행기는 hub_exec 로그인으로만 돈다(HUB_DATABASE_URL이 앱 값을 덮는다). 실행 계정 키는 프로세스 환경 변수로 따로 준다
    execu = [*(x for x in app if x.startswith("HUB_") and not x.startswith("HUB_DATABASE_URL=")),
             f"HUB_DATABASE_URL={db_url('hub_exec', 'hub', 'HUB_EXEC_DB_PASSWORD')}"]
    backup = [
        "PLANTBACKUP_ENGINE=mssql", f"PLANTBACKUP_DATA_DIR={BACKUP_DATA}", f"PLANTBACKUP_CERT_DIR={BACKUP_DATA}/certs",
        f"PLANTBACKUP_MSSQL_PASSWORD={E['BACKUP_OP_DB_PASSWORD']}", f"PLANTBACKUP_RT_PASSWORD={E['RESTORE_RT_DB_PASSWORD']}",
        "PLANTBACKUP_STAGING_DIR=/var/lib/plant/mssql-backup", "PLANTBACKUP_RT_SHARE_DIR=/var/lib/plant/rt-share",
        "PLANTBACKUP_RT_SHARE_PATH=/var/opt/mssql/rtin", f"PLANTBACKUP_RT_HOST={RT_HOST}", f"PLANTBACKUP_RT_PORT={RT_PORT}",
        "PLANTBACKUP_ATTACH=" + ",".join(f"{s}={PLANT / p}" for s, p in ATTACH.items()),
    ]
    collect = [
        f"PLANTCOLLECT_DATA_DIR={COLLECT_DATA}", f"PLANTCOLLECT_MSSQL_PASSWORD={E['MONITOR_OP_DB_PASSWORD']}",
        "PLANTCOLLECT_MAIL_CONTAINER=", "PLANTCOLLECT_MAIL_SMTP=127.0.0.1:1025", "PLANTCOLLECT_MSSQL_SKIP=erp_hist", f"PLANTCOLLECT_DISKS=작업볼륨={COLLECT_DATA}",
    ]
    for path, lines in ((ENV_APP, app), (ENV_OWNER, owner), (ENV_EXEC, execu), (ENV_BACKUP, backup), (ENV_COLLECT, collect),
                        (ENV_RESPOND, ["PLANTRESPOND_DATA_DIR=/var/lib/plant/respond"])):
        path.write_text("# 시연 서버 시드(컨테이너 /tmp에만, 끝나면 없어진다)\n" + "\n".join(lines) + "\n", encoding="utf-8")
        path.chmod(0o600)
    for day in (D.PREP_DAY, D.DAY):
        lines = [f"{s.upper()}_DEMO_TODAY={day}" for s in (*D.SYSTEMS, "hub")]
        if day == D.DAY:  # 사내 모델 경로를 켠 hub.toml은 ②부터(로컬 시연과 같다. 상시 허브 컨테이너도 이 파일)
            lines.append("HUB_TOML=/app/plant/showcase/hub.showcase.toml")
        D.day_env(day).write_text("# 시연 날짜\n" + "\n".join(lines) + "\n", encoding="utf-8")


def env_files(system: str, day: str, *, login: str = "app") -> list[str]:
    first = {"app": ENV_APP, "owner": ENV_OWNER, "exec": ENV_EXEC}[login]
    return [first.as_posix(), D.day_env(day).as_posix()]


def base_env(**extra: str) -> dict[str, str]:
    drop = ("HUB_EXEC_ENC_KEY", "HUB_LOCAL_LLM_KEY", "PLANT_IF_KEY", "SHOWCASE_LLM_API_KEY")
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env.update(PYTHONIOENCODING="utf-8")
    env.update(extra)
    return env


def start(name: str, cmd: list[str], env: dict) -> None:
    log = (D.WORK / f"{name}.log").open("a", encoding="utf-8")
    D.PROCS[name] = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=True)


def stop(name: str) -> None:
    p = D.PROCS.pop(name, None)
    if p is None or p.poll() is not None:
        return
    try:
        os.killpg(p.pid, signal.SIGTERM)
        p.wait(timeout=20)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


D.env_files, D.base_env, D.start, D.stop = env_files, base_env, start, stop
D.SYS_ENV = ENV_APP.as_posix()


# ---------------------------------------------------------------- 도우미

def http(method: str, u: str, body: dict | None = None) -> tuple[int, bytes]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(u, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def mail_delete(ids: list[str] | None = None) -> None:
    """메일함 비우기(ids가 없으면 전부). Mailpit API."""
    http("DELETE", D.MAILPIT + "/api/v1/messages", {"IDs": ids} if ids else {})


def seed_pw() -> str:
    pw = re.search(r'^DEMO_PASSWORD\s*=\s*"([^"]+)"', (PLANT / "pms/backend/pms/modules/sy/seed/s800_demo_org.py").read_text(encoding="utf-8"), re.M)
    return pw.group(1) if pw else SEED_PW


def wipe(path: Path) -> None:
    """볼륨 안의 지난 실행 자료를 지운다(볼륨 자체는 그대로)."""
    if not path.is_dir():
        return
    for p in sorted(path.rglob("*"), key=lambda x: len(x.parts), reverse=True):
        if p.is_file() or p.is_symlink():
            p.unlink()
        elif p.is_dir():
            p.rmdir()


# ---------------------------------------------------------------- 단계

def prep() -> None:
    D.stage("준비: 포트·모델 파일 sha256·볼륨 정리·메일함 비우기")
    busy = [p for p in (8100, 8200, 8300, 8400, 8500, 9510, 9520, 9530) if D.port_open(p)]
    if busy:
        raise SystemExit(f"포트 {busy}가 쓰이고 있습니다. 상시 서버 컨테이너를 먼저 멈추십시오(server/reseed.sh가 한다).")
    need = {1433: "SQL Server", 8600: "추론 서버", 8025: "메일함 화면", 1025: "메일함 SMTP"}
    for port, what in need.items():
        if not D.port_open(port):
            raise SystemExit(f"{what}({port})가 떠 있지 않습니다.")
    try:
        socket.create_connection((RT_HOST, RT_PORT), timeout=3).close()
    except OSError:
        raise SystemExit(f"복구 시험 SQL Server({RT_HOST}:{RT_PORT})가 떠 있지 않습니다.") from None
    if not INTAKE.is_file():
        raise SystemExit(f"{INTAKE}가 없습니다. 먼저 model-fetch(원본 받기)를 돌리십시오.")
    t0 = time.time()
    h = hashlib.sha256()
    with MODEL_FILE.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    D.check(h.hexdigest() == MODEL_SHA256, f"모델 파일 sha256 대조({MODEL_FILE.name}, {time.time() - t0:.0f}초)")
    if h.hexdigest() != MODEL_SHA256:
        raise SystemExit("모델 파일 sha256이 기대값과 다릅니다. 쓰지 않습니다.")
    for s in (*D.SYSTEMS, "hub"):
        wipe(PLANT / s / "backend" / "data")
    for d in (COLLECT_DATA, BACKUP_DATA):
        wipe(d)
    (PLANT / ".live" / D.E2E_STATE).unlink(missing_ok=True)
    mail_delete()
    write_env_files()


def reset_and_pair() -> None:
    D.stage("① 준비(기준일 2026-12-18): 다섯 시스템 reset(나란히)")
    procs = {}
    for s in (*D.SYSTEMS, "hub"):
        cmd = D.uv_cmd(D.sysdir(s), env_files(s, D.PREP_DAY, login="owner" if s == "hub" else "app"), (s, "reset"), mssql=True)
        procs[s] = (subprocess.Popen(cmd, stdout=(D.WORK / f"reset_{s}.log").open("w", encoding="utf-8"), stderr=subprocess.STDOUT,
                                     env=base_env()), time.time())
    for s, (p, t0) in procs.items():
        rc = p.wait(timeout=3600)
        D.NUMS[f"reset_{s}"] = round(time.time() - t0)
        tail = (D.WORK / f"reset_{s}.log").read_text(encoding="utf-8", errors="replace").strip().splitlines()[-1:]
        D.check(rc == 0, f"{s} reset ({D.NUMS[f'reset_{s}']}초) {tail[0][:120] if tail else ''}")
    if any(p.returncode for p, _ in procs.values()):
        for s in procs:
            D.say(f"--- reset_{s}.log 끝\n" + "\n".join((D.WORK / f"reset_{s}.log").read_text(encoding="utf-8", errors="replace").splitlines()[-15:]))
        raise RuntimeError("reset 실패")

    D.stage("① 짝짓기: 네 시스템 여섯 + 허브 읽기 넷 + RT 선판독 둘 + 실행 넷(HUB_EXEC_ENC_KEY) + backup-to-hub + 조치 서버 둘")
    p = subprocess.run([sys.executable, str(PLANT / "tools" / "pair_systems.py"), "--env-file", ENV_APP.as_posix(), "--backup",
                        "--backup-env-file", ENV_BACKUP.as_posix(), "--respond", "--respond-env-file", ENV_RESPOND.as_posix(), "--respond-host", "respond"], capture_output=True, encoding="utf-8", errors="replace",
                       env=dict(base_env(), HUB_EXEC_ENC_KEY=E["HUB_EXEC_ENC_KEY"]))
    (D.WORK / "pair.log").write_text(p.stdout + p.stderr, encoding="utf-8")
    D.check(p.returncode == 0 and p.stdout.count("완료") == 19, f"연동 계정 19개 짝짓기({p.stdout.count('완료')}개 완료)")
    if p.returncode != 0:
        raise RuntimeError("짝짓기 실패:\n" + p.stdout[-800:] + p.stderr[-800:])


def day1() -> None:
    D.stage("① 서버 기동(기준일 2026-12-18)")
    D.start_systems(D.PREP_DAY)

    D.stage("① 새 거래 흐름(live_e2e.py, SQL Server)")
    t0 = time.time()
    log = D.WORK / "live_e2e.log"
    with log.open("w", encoding="utf-8") as f:
        rc = subprocess.run(["uv", "run", "--extra", "mssql", "--directory", str(PLANT / "erp" / "backend"), "python", "../../tools/live_e2e.py"],
                            stdout=f, stderr=subprocess.STDOUT, env=base_env(PLANT_LIVE_ENV=ENV_APP.as_posix(), PLANT_LIVE_STATE=D.E2E_STATE),
                            timeout=5400).returncode
    text = log.read_text(encoding="utf-8", errors="replace")
    D.NUMS["live_e2e_sec"] = round(time.time() - t0)
    stopped = re.search(r"멈춘 흐름: (.*)", text)
    ok = rc == 0 and stopped and stopped.group(1).strip() == "없음"
    D.check(ok, f"아홉 흐름 끝까지({D.NUMS['live_e2e_sec']}초, 멈춘 흐름: {stopped.group(1).strip() if stopped else '?'})")
    if not ok:
        D.say("  live_e2e.log 끝:\n    " + "\n    ".join(text.strip().splitlines()[-30:]))

    D.stage("① 허브 사원 동기화(IT-OPS 둘)와 시연 계정 비밀번호(설정 링크, 메일함)")
    upd = D.db("hub", D.PREP_DAY, {"!itops": f"update sy_env set env_value = '{D.ITOPS},{D.SECOND}' where env_key = 'SY_ITOPS_EMP_NOS'"})
    seen = D.mp_ids()
    p = D.run_sys("hub", D.PREP_DAY, "hub", "sync-employees")
    D.say("  " + p.stdout.strip().replace("\n", " / ")[:300])
    r = D.db("hub", D.PREP_DAY, {"emails": f"select emp_no, email from sy_emp where emp_no in ('{D.ITOPS}', '{D.SECOND}', '{D.KIM}')",
                                 "itops": "select u.user_id from sy_user u join sy_group_member m on m.user_seq = u.user_seq "
                                          "join sy_group g on g.group_seq = m.group_seq where g.group_cd = 'IT-OPS'",
                                 "users": "select count(*) as n from sy_user"})
    D.EMAILS.update({x["emp_no"]: x["email"] for x in r["emails"]})
    D.NUMS["hub_users"] = r["users"][0]["n"]
    D.check(upd["!itops"] == 1 and {D.ITOPS, D.SECOND} <= {x["user_id"] for x in r["itops"]}, f"IT-OPS {sorted(x['user_id'] for x in r['itops'])}")
    for emp in (D.ITOPS, D.SECOND, D.KIM):
        m, _ = D.wait_mail(seen, D.EMAILS[emp], r"/setup#(\S+)")
        D.PASSWORDS[emp] = DEMO_PW
        st, d = D.Web().call("POST", "/api/v1/auth/setup", {"token": m.group(1), "new_password": DEMO_PW})
        D.check(st == 200, f"{emp} 설정 링크(메일함)로 시연 비밀번호 설정 ({st} {d.get('message', '') if st != 200 else ''})")

    D.stage("① 견본 경보 제출(hub demo push-alerts, IF-AI-22), 수집기에 같은 ops-to-hub 키 입력")
    key = D.run_sys("hub", D.PREP_DAY, "hub", "ifkey", "issue", "ops-to-hub").stdout.strip()
    if not key or "\n" in key:
        raise RuntimeError("ops-to-hub 키 발급 실패")
    p = D.run_sys("hub", D.PREP_DAY, "hub", "demo", "push-alerts", env=base_env(PLANT_IF_KEY=key), check_rc=False)
    D.check(p.returncode == 0 and p.stdout.count("받음") == 3, "견본 경보 ①②③ 접수")
    p = D.run_tool(D.COLLECT, [ENV_COLLECT.as_posix()], "plantcollect", "ifkey", "input", "ops-to-hub", "--base-url", D.HUB_URL,
                   env=base_env(PLANT_IF_KEY=key), check_rc=False)
    key = ""
    D.check(p.returncode == 0, "수집기에 ops-to-hub 키 입력")


def day2() -> None:
    D.stage("② 다음 날(2026-12-19): 다섯 서버를 기준일만 바꿔 다시 띄움(DB 그대로)")
    D.stop_systems()
    D.start_systems(D.DAY)

    D.stage("② 야간 작업 자리: 백업 전체·로그·첨부 → 복구 시험(복구 시험 인스턴스) → 앵커 수거 → AU.VERIFY")
    benv = base_env(PLANTBACKUP_DEMO_TODAY=D.DAY)
    bfiles = [ENV_BACKUP.as_posix()]
    for cmd in (("full",), ("log",), ("files",), ("restore-test",)):
        t0 = time.time()
        p = D.run_tool(D.BACKUP, bfiles, "plantbackup", *cmd, env=benv, check_rc=False, timeout=3600)
        (D.WORK / f"backup_{cmd[0]}.log").write_text(p.stdout + p.stderr, encoding="utf-8")
        D.NUMS[f"backup_{cmd[0]}_sec"] = round(time.time() - t0)
        D.say("  " + "\n  ".join((p.stdout.strip() or p.stderr.strip()).splitlines()[-8:]))
        D.check(p.returncode == 0, f"plantbackup {cmd[0]} 종료 코드 {p.returncode} ({D.NUMS[f'backup_{cmd[0]}_sec']}초)")
    D.run_sys("hub", D.DAY, "hub", "job", "run", "AU.ANCHOR")
    p = D.run_tool(D.BACKUP, bfiles, "plantbackup", "anchors", "--report", env=benv, check_rc=False)
    D.check(p.returncode == 0, "앵커 수거·보관 목록 보고")
    r = D.db("hub", D.DAY, {"runs": "select k.minor_name as kind, b.target, x.minor_name as result, b.rto_sec, b.size_bytes "
                                    "from op_backup_run b left join sy_minor_code k on k.minor_cd = b.kind "
                                    "left join sy_minor_code x on x.minor_cd = b.result"})
    runs = r["runs"]
    full_ok = sorted({x["target"] for x in runs if x["kind"] == "전체" and x["result"] == "성공"})
    rt = [x for x in runs if x["kind"] == "복구시험"]
    D.NUMS["restore_rto"] = {x["target"]: x["rto_sec"] for x in rt}
    D.NUMS["full_sizes_mb"] = {x["target"]: round((x["size_bytes"] or 0) / 1e6, 2) for x in runs if x["kind"] == "전체"}
    D.check(full_ok == ["erp", "gw", "hub", "mes", "pms"], f"허브가 받은 전체 백업 성공: {full_ok}")
    D.check(len(rt) == 5 and all(x["result"] == "성공" for x in rt), f"복구 시험 성공 {len(rt)}건, rto_sec {D.NUMS['restore_rto']}")
    D.run_sys("hub", D.DAY, "hub", "job", "run", "AU.VERIFY")
    r = D.db("hub", D.DAY, {"v": "select seq, result from au_event where event = N'무결성검사' order by seq"})
    D.check(r["v"] and r["v"][-1]["result"] == "통과", f"AU.VERIFY 무결성 검사 {r['v'][-1]['result'] if r['v'] else '없음'}")

    D.stage("② 수집기 1회(기준일 2026-12-19, 아침 점검 전. 메일 중계 점검은 이 서버에 없음)")
    state = COLLECT_DATA / "state.json"
    if not state.exists():
        state.write_text(json.dumps({"mail_cursor": D.T_START_KST}, ensure_ascii=False), encoding="utf-8")
    p = D.run_tool(D.COLLECT, [ENV_COLLECT.as_posix()], "plantcollect", "once", "--summary",
                   env=base_env(PLANTCOLLECT_DEMO_TODAY=D.DAY), check_rc=False)
    (D.WORK / "collector_once.log").write_text(p.stdout + p.stderr, encoding="utf-8")
    D.say("  " + p.stdout.strip().replace("\n", "\n  "))
    sent = re.search(r"보냄 (\d+)건", p.stdout)
    D.check(p.returncode == 0 and sent and int(sent.group(1)) >= 1 and "거절 0건" in p.stdout, f"수집기 1회: {sent.group(0) if sent else '보냄 없음'}")
    r = D.db("hub", D.DAY, {"a": "select s.minor_name as source, a.category, a.title from op_alert a left join sy_minor_code s on s.minor_cd = a.source"})
    srv = [a for a in r["a"] if a["source"] == "서버점검" and a["category"] == "요약"]
    D.check(srv and srv[0]["title"] == f"서버 점검 요약 {D.DAY}", f"수집기 요약: {srv[0]['title'] if srv else None}")


def model() -> None:
    D.stage("③ 사내 모델 반입(upstream 목록 → intake → eval → 다른 IT-OPS 승인)")
    t0 = time.time()
    p = D.run_sys("hub", D.DAY, "hub", "model", "intake", "--manifest", str(INTAKE), "--dir", str(SRC_DIR), "--artifact", str(MODEL_FILE),
                  "--converter", D.LLM.CONVERTER, "--model-cd", D.LLM.MODEL_CD, "--requested-by", D.ITOPS, "--license-note", D.LLM.LICENSE_NOTE,
                  check_rc=False, timeout=1800)
    D.say("  " + (p.stdout.strip() or p.stderr.strip())[-400:])
    D.check(p.returncode == 0 and "심사중" in p.stdout and MODEL_SHA256 in p.stdout,
            f"반입 기록 심사중(원본 해시 대조, GGUF sha256 일치, {time.time() - t0:.0f}초)")
    t0 = time.time()
    p = D.run_sys("hub", D.DAY, "hub", "model", "eval", D.LLM.MODEL_CD, env=base_env(HUB_LOCAL_LLM_KEY=D.LLM_KEY), check_rc=False, timeout=3600)
    (D.WORK / "model_eval.log").write_text(p.stdout + p.stderr, encoding="utf-8")
    r = D.db("hub", D.DAY, {"m": f"select eval, status from lg_model where model_cd = '{D.LLM.MODEL_CD}'"})
    ev = json.loads(r["m"][0]["eval"]) if r["m"] and r["m"][0]["eval"] else {"result": None, "tests": []}
    D.NUMS["model_eval"] = {t["name"]: t["result"] for t in ev["tests"]} | {"종합": ev["result"]}
    D.NUMS["model_eval_sec"] = round(time.time() - t0)
    D.check(ev["result"] in ("통과", "경고"), f"반입 시험 {ev['result']} ({D.NUMS['model_eval_sec']}초) {D.NUMS['model_eval']}")
    speed = next((t.get("detail") for t in ev["tests"] if t["name"] == "속도"), None)
    D.NUMS["model_speed"] = speed
    warns = [t["name"] for t in ev["tests"] if t["result"] == "경고"]
    seo = D.hub_login(D.ITOPS, D.PASSWORDS[D.ITOPS], D.EMAILS[D.ITOPS])
    st, d = seo.call("POST", f"/api/v1/lg/models/{D.LLM.MODEL_CD}/mfa", {"action": "approve"})
    D.check(st == 409 and d.get("code") == "same_person", f"신청자({D.ITOPS}) 승인 시도 거절 ({st} {d.get('code')})")
    yoon = D.hub_login(D.SECOND, D.PASSWORDS[D.SECOND], D.EMAILS[D.SECOND])
    seen = D.mp_ids()
    st, d = yoon.call("POST", f"/api/v1/lg/models/{D.LLM.MODEL_CD}/mfa", {"action": "approve"})
    code, _ = D.wait_mail(seen, D.EMAILS[D.SECOND], r"인증번호: (\d{6})")
    note = ("반입 시험 경고(" + ", ".join(warns) + ")를 확인함. 사내 전용 구역·데이터 구획·출력 정리(⑩)가 마지막 그물이고 사내 모델로만 쓰므로 공개 시연용으로 승인한다."
            ) if warns else "반입 시험 통과를 확인하고 공개 시연용으로 승인한다."
    st, d = yoon.call("POST", f"/api/v1/lg/models/{D.LLM.MODEL_CD}/approve", {"code": code.group(1), "note": note})
    D.check(st == 200 and d.get("status") == "승인", f"다른 IT-OPS({D.SECOND}) 재인증 뒤 승인 ({st} {d.get('status') or d.get('message')})")
    st, d = seo.call("GET", "/api/v1/lg/status")
    loc = d.get("local") or {}
    D.check(st == 200 and loc.get("usable") is True, f"게이트웨이: 사내 모델 usable={loc.get('usable')} routing={d.get('routing')}")
    D.SEO = seo


def agents() -> None:
    D.stage("③ 에이전트 셋 등록·설치(비밀은 에이전트 볼륨의 .env에만) → 기동")
    for cd, prefix in (("ops_morning", "OPS_MORNING"), ("helpdesk", "HELPDESK"), ("incident", "INCIDENT")):
        AGENT_ENV[cd].unlink(missing_ok=True)
        p = D.run_sys("hub", D.DAY, "hub", "agent", "setup", str(D.AGENTS / cd / "manifest.json"), "--env-file", str(AGENT_ENV[cd]),
                      "--prefix", prefix)
        D.check(AGENT_ENV[cd].is_file(), "  " + p.stdout.strip())
        AGENT_ENV[cd].chmod(0o600)
    start("ops_morning", D.uv_cmd(D.AGENTS / "ops_morning", [], ("ops-morning", "serve"), mssql=False), base_env(OPS_MORNING_DEMO_TODAY=f"{D.DAY}@{D.DAY}",OPS_MORNING_HUB_TIMEOUT_SEC="600"))
    start("helpdesk", D.uv_cmd(D.AGENTS / "helpdesk", [], ("helpdesk", "serve"), mssql=False), base_env(HELPDESK_DEMO_TODAY=D.DAY, HELPDESK_HUB_TIMEOUT_SEC="600"))
    # 경보 조사: 설치할 때 매니페스트의 도구(ops.*·rec.*·llm.converse·llm.investigate)를 모두 허용한다(hub agent setup).
    # 허브 [lg.investigate]는 꺼져 있어(이 서버는 인터넷으로 나가지 않는다) 단계별 조사는 503으로 물러나고 규칙 판정 + 요약 한 번으로 돈다
    start("incident", D.uv_cmd(D.AGENTS / "incident", [], ("incident", "serve"), mssql=False), base_env(INCIDENT_DEMO_TODAY=D.DAY, INCIDENT_HUB_TIMEOUT_SEC="600"))
    D.wait_port(9510, "아침 점검 에이전트")
    D.wait_port(9520, "헬프데스크 에이전트")
    D.wait_port(9530, "경보 조사 에이전트")


def morning() -> dict:
    D.stage("③ 아침 점검 1회: OPS.MORNING(since 2026-12-18 00:00) → 브리핑 저장 → IT-OPS 메일")
    seo = D.SEO
    _, before = seo.call("GET", "/api/v1/bf/briefings")
    n0 = len(before.get("briefings", []))
    seen = D.mp_ids()
    t0 = time.time()
    p = D.run_sys("hub", D.DAY, "hub", "job", "run", "OPS.MORNING", "--since", f"{D.PREP_DAY}T00:00:00")
    D.say("  " + p.stdout.strip())
    b = None
    while time.time() - t0 < 1500:
        _, lst = seo.call("GET", "/api/v1/bf/briefings")
        if len(lst.get("briefings", [])) > n0:
            b = lst["briefings"][0]
            break
        time.sleep(3)
    D.NUMS["briefing_sec"] = round(time.time() - t0)
    if not D.check(b is not None, f"브리핑 저장({D.NUMS['briefing_sec']}초)"):
        raise RuntimeError("브리핑이 오지 않았습니다(ops_morning.log·hub.log).")
    _, det = seo.call("GET", f"/api/v1/bf/briefings/{b['briefing_seq']}")
    shown = det.get("shown") or det.get("sections") or []
    (D.WORK / "briefing.json").write_text(json.dumps(det, ensure_ascii=False, indent=1), encoding="utf-8")
    text = "\n".join([s.get("title", "") + "\n" + "\n".join(s.get("lines") or []) +
                      ("\n" + json.dumps(s.get("table"), ensure_ascii=False) if s.get("table") else "") for s in shown])
    D.say("  브리핑(되돌린 본문) 앞부분:\n    " + "\n    ".join(text.splitlines()[:30]))
    mails = []
    t1 = time.time()
    while time.time() - t1 < 90:
        mails = [m for m in D.mp_new(seen) if "[IT 운영 아침 점검]" in m.get("Subject", "")]
        if len(mails) >= 2:
            break
        time.sleep(1)
    to = sorted(a["Address"] for m in mails for a in m.get("To", []))
    D.check(len(mails) == 2 and to == sorted([D.EMAILS[D.ITOPS], D.EMAILS[D.SECOND]]), f"메일함에 브리핑 메일 {len(mails)}통(IT-OPS 둘)")
    mail_text = D.mp_text(mails[0]["ID"]) if mails else ""
    D.NUMS["briefing_mail_head"] = "\n".join(mail_text.splitlines()[:16])
    D.BRIEF_MAIL_IDS = [m["ID"] for m in mails]
    return {"det": det, "shown": shown, "text": text, "mail": mail_text, "seo": seo, "briefing_seq": b["briefing_seq"]}


def _lock_by_wrong_logins(base: str, path: str, label: str) -> bool:
    """김도윤(150012)이 그 시스템 로그인 API로 비밀번호를 5번 틀려 잠긴다(실패 한도 5회)."""
    web = D.Web(base)
    codes = [web.call("POST", path, {"user_id": D.KIM, "password": f"wrong-{i}"})[0] for i in range(5)]
    return D.check(all(c == 401 for c in codes[:4]) and codes[-1] != 200, f"{label} 로그인 실패 5회 {codes}")


def _request_unlock(kim, system: str, text: str) -> tuple[int | None, str | None]:
    """새 대화에서 증상을 말하고 T-LOCKED 버튼 → 메일 인증번호 → 승인 건 요청됨까지. (대화 번호, 승인 번호)"""
    st, d = kim.call("POST", "/api/v1/hd/conversations", {"agent_cd": "helpdesk"})
    if not D.check(st == 200, f"대화 시작({system})"):
        return None, None
    cid = d["conversation_id"]
    t = D.ask(kim, cid, text)
    if not D.check(t is not None, f"헬프데스크 답이 올라옴({system})"):
        return cid, None
    btn = t.get("button") or {}
    D.say(f"  답({t.get('template_id')}): {t['text'][:200]}")
    if not D.check(t.get("template_id") == "T-LOCKED" and btn.get("kind") == "계정잠금해제" and btn.get("system") == system,
                   f"T-LOCKED, 버튼 '{btn.get('label')}'({system})"):
        return cid, None
    seen = D.mp_ids()
    st, d = kim.call("POST", f"/api/v1/hd/turns/{btn['turn_id']}/request")
    if not D.check(st == 200 and d.get("existing") is False, f"확인 버튼 → 메일 인증번호 발송({system})"):
        return cid, None
    code, _ = D.wait_mail(seen, D.EMAILS[D.KIM], r"인증번호: (\d{6})")
    st, d = kim.call("POST", f"/api/v1/hd/turns/{btn['turn_id']}/confirm", {"code": code.group(1)})
    no = d.get("approval_no")
    D.check(st == 200 and d.get("state") == "요청됨", f"승인 건 {no} 요청됨({system})")
    return cid, no if st == 200 else None


def helpdesk_turn() -> None:
    """승인함·헬프데스크 화면이 처음부터 비어 있지 않게 두 건을 만든다. 건 1은 처리 완료(PMS), 건 2는 승인 대기(그룹웨어).
    단계가 어긋나도 예외로 시드 전체를 멈추지 않는다(끝 단계의 시연 비밀번호·한도가 건너뛰어지면 공개 서버가 위험하다)."""
    D.stage("④ 헬프데스크(김도윤 150012, 사내 모델): PMS 잠김 건은 승인·실행까지, 그룹웨어 잠김 건은 승인 대기로 둔다")
    try:
        _helpdesk_flow()
    except Exception as e:  # noqa: BLE001
        D.check(False, f"헬프데스크 단계가 멈춤: {type(e).__name__}: {str(e)[:600]}")
    finally:
        stop("executor")


def _helpdesk_flow() -> None:
    # 승인 실행기: 상시 컨테이너는 시드 동안 멈춰 있어 이 안에서 임시로 띄운다(hub_exec 로그인 + 이 실행의 키)
    start("executor", D.uv_cmd(D.HUB, env_files("hub", D.DAY, login="exec"), ("hub", "executor", "--interval", "3"), mssql=True),
          base_env(HUB_EXEC_ENC_KEY=D.EXEC_KEY))
    time.sleep(5)
    D.check(D.PROCS["executor"].poll() is None, "승인 실행기(hub executor) 프로세스가 떠 있음")
    kim = D.hub_login(D.KIM, D.PASSWORDS[D.KIM], D.EMAILS[D.KIM])

    # ---- 건 1: PMS 잠김 → 요청 → 승인 → 실행됨 → 결과 알림
    D.say("  -- 건 1: PMS 로그인 5회 실패로 잠김")
    t0 = time.time()
    if _lock_by_wrong_logins("http://127.0.0.1:8200", "/api/v1/pms/auth/login", "PMS"):
        cid, no = _request_unlock(kim, "pms", "PMS 로그인이 안 돼요")
        D.NUMS["helpdesk_sec"] = round(time.time() - t0)
        D.NUMS["approval_done"] = no
        if no:
            seo = D.hub_login(D.ITOPS, D.PASSWORDS[D.ITOPS], D.EMAILS[D.ITOPS])
            seen = D.mp_ids()
            seo.call("POST", f"/api/v1/ap/requests/{no}/mfa")
            code, _ = D.wait_mail(seen, D.EMAILS[D.ITOPS], r"인증번호: (\d{6})")
            st, d = seo.call("POST", f"/api/v1/ap/requests/{no}/approve", {"code": code.group(1), "note": "근거(잠김·재직) 확인"})
            D.check(st == 200 and d.get("state") == "승인", f"서동민 승인 {no} ({st} {d.get('state') or d.get('message')})")
            t1, state = time.time(), None
            while time.time() - t1 < 90:
                _, d = seo.call("GET", f"/api/v1/ap/requests/{no}")
                state = (d.get("request") or d).get("state")
                if state in ("실행됨", "실행실패"):
                    break
                time.sleep(2)
            D.check(state == "실행됨", f"승인 실행기 결과 {state}({no})")
            D.run_sys("hub", D.DAY, "hub", "job", "run", "AP.NOTIFY")
            time.sleep(2)
            _, conv = kim.call("GET", f"/api/v1/hd/conversations/{cid}")
            D.check(any(x["speaker"] == "허브" and "잠금이 풀렸습니다" in x["text"] for x in conv.get("turns", [])),
                    "대화에 '잠금이 풀렸습니다'")
    # 김도윤의 PMS 계정이 풀려 있어야 한다(허브 바로 로그인 단추·PMS 시연 로그인이 150012다)
    st, _ = D.Web("http://127.0.0.1:8200").call("POST", "/api/v1/pms/auth/login", {"user_id": D.KIM, "password": seed_pw()})
    D.check(st == 200, f"김도윤 PMS 로그인 성공({st}) = 잠금 풀림")

    # ---- 건 2: 그룹웨어 잠김 → 요청까지만(승인 대기로 둔다)
    D.say("  -- 건 2: 그룹웨어 로그인 5회 실패로 잠김, 요청까지만")
    if _lock_by_wrong_logins("http://127.0.0.1:8400", "/api/v1/gw/auth/login", "그룹웨어"):
        _, no2 = _request_unlock(kim, "gw", "그룹웨어 로그인이 안 돼요")
        D.NUMS["approval_pending"] = no2

    # ---- 헬프데스크 모델 호출은 모두 사내 경로
    r = D.db("hub", D.DAY, {"llm": "select detail from au_event where event = N'LLM호출' and agent_cd = 'helpdesk' order by seq"})
    dl = [json.loads(x["detail"] or "{}") for x in r["llm"]]
    D.check(all(x.get("tier") == "사내" for x in dl), f"헬프데스크 모델 호출 {len(dl)}건, 모두 사내 경로")


def seo_call(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    """IT-OPS(D.SEO) 세션으로 허브를 부른다. 세션이 끊겼으면(401) 한 번 다시 로그인한다(메일 인증번호, 오래 걸리는 단계 뒤를 위해)."""
    st, d = D.SEO.call(method, path, body)
    if st == 401:
        D.SEO = D.hub_login(D.ITOPS, D.PASSWORDS[D.ITOPS], D.EMAILS[D.ITOPS])
        st, d = D.SEO.call(method, path, body)
    return st, d


def collector_once() -> str:
    """수집기 1회(점검 전부, 시연 날짜 D.DAY). 출력 전체를 돌려주고 collector_incident.log에 덧붙인다."""
    p = D.run_tool(D.COLLECT, [ENV_COLLECT.as_posix()], "plantcollect", "once", env=base_env(PLANTCOLLECT_DEMO_TODAY=D.DAY), check_rc=False)
    with (D.WORK / "collector_incident.log").open("a", encoding="utf-8") as f:
        f.write(p.stdout + p.stderr + "\n----\n")
    D.say("  " + p.stdout.strip().replace("\n", "\n  "))
    return p.stdout


def start_erp() -> None:
    start("erp", D.uv_cmd(D.sysdir("erp"), env_files("erp", D.DAY), ("erp", "serve"), mssql=True), base_env())
    D.wait_port(8100, "ERP", 180)
    t = time.time()
    while time.time() - t < 60 and D.http_status(f"http://127.0.0.1:8100{D.HEALTH['erp']}") != 200:
        time.sleep(1)


def incident_live() -> None:
    """경보 조사 한 번을 이 서버에서 실제로 벌인다(실습망 live_check.py의 "ERP 프로세스만 끔"과 같은 사고).

    수집기의 서비스 점검은 응답 없음 2회 연속이어야 경보(fail_threshold=2, ops/collector/plantcollect/checks/services.py)라 수집기를 두 번 돈다.
    조사 에이전트는 설치돼 있고 허브 [lg.investigate]는 꺼져 있으므로 규칙 판정 + 요약 한 번(incident.compose, 사내 모델)으로 기록이 만들어진다.
    """
    D.stage("⑤ 경보 조사: ERP 프로세스만 멈춤 → 수집기 두 번(2회 연속 실패) → 상 경보 → 조사 건 → 규칙 판정 + 사내 모델 요약 → 메일")
    inv0 = {x["inv_seq"] for x in seo_call("GET", "/api/v1/op/investigations")[1].get("investigations", [])}
    stop("erp")
    D.wait_port(8100, "ERP", 60, closed=True)
    D.say("  ERP 임시 프로세스 멈춤(8100 닫힘)")
    sent_event = False
    for _ in range(3):  # 첫 점검은 실패 1회라 아직 경보가 아니다. 둘째에 사건이 나온다
        out = collector_once()
        if re.search(r"사건: \[상\] .*ERP 응답 실패", out):
            sent_event = True
            break
    r = D.db("hub", D.DAY, {"a": "select a.alert_seq, a.title, a.sample, sv.minor_name as severity, so.minor_name as source "
                                 "from op_alert a left join sy_minor_code sv on sv.minor_cd = a.severity "
                                 "left join sy_minor_code so on so.minor_cd = a.source where charindex(N'ERP 응답 실패', a.title) = 1"})
    hit = [a for a in r["a"] if a["severity"] == "상" and a["sample"] in (False, 0)]
    D.check(sent_event and len(hit) >= 1, f"수집기가 ERP 중단을 상 경보로 보냄(견본 아님): {[(a['source'], a['severity'], a['title']) for a in hit]}")
    if not hit:
        start_erp()
        raise RuntimeError("허브에 ERP 중단 상 경보가 없습니다(collector_incident.log).")

    # 허브는 같은 때 온 경보를 20초 기다려 묶는다. 첫 실행이 waiting이면 25초 뒤 다시
    seen = D.mp_ids()
    t0 = time.time()
    new = None
    for i in range(5):
        p = D.run_sys("hub", D.DAY, "hub", "job", "run", "OP.ALERT.INVESTIGATE")
        D.say("  " + p.stdout.strip())
        time.sleep(3)
        cur = [x for x in seo_call("GET", "/api/v1/op/investigations")[1].get("investigations", []) if x["inv_seq"] not in inv0]
        if cur:
            new = cur[0]
            break
        time.sleep(25)
    if not D.check(new is not None, f"조사 건이 열림(작업 {i + 1}번째 실행)"):
        start_erp()
        raise RuntimeError("조사 건이 열리지 않았습니다(hub.log).")

    # 사내 모델 요약(CPU)이 느릴 수 있어 넉넉히 기다린다
    cur = new
    while time.time() - t0 < 900 and cur["status"] not in ("완료", "실패"):
        time.sleep(5)
        cur = next((x for x in seo_call("GET", "/api/v1/op/investigations")[1].get("investigations", []) if x["inv_seq"] == new["inv_seq"]), cur)
    D.NUMS["incident_sec"] = round(time.time() - t0)
    D.check(cur["status"] == "완료", f"조사 기록 {cur['status']}({D.NUMS['incident_sec']}초)")
    st, det = seo_call("GET", f"/api/v1/op/investigations/{new['inv_seq']}")
    causes = det.get("causes") or []
    D.NUMS["incident_top_cause"] = f"{causes[0]['name']}({causes[0]['likelihood']})" if causes else None
    D.NUMS["incident_model_used"] = det.get("model_used")
    (D.WORK / "incident.json").write_text(json.dumps(det, ensure_ascii=False, indent=1), encoding="utf-8")
    D.check(st == 200 and bool(causes) and causes[0]["name"] == "해당 서비스만 중단", f"첫째 원인 {D.NUMS['incident_top_cause']}(기대: 해당 서비스만 중단)")

    mails = []
    t1 = time.time()
    while time.time() - t1 < 90:
        mails = [m for m in D.mp_new(seen) if "[AI 허브 경보 조사]" in m.get("Subject", "")]
        if len(mails) >= 2:
            break
        time.sleep(1)
    to = sorted(a["Address"] for m in mails for a in m.get("To", []))
    D.check(len(mails) == 2 and to == sorted([D.EMAILS[D.ITOPS], D.EMAILS[D.SECOND]]), f"메일함에 조사 기록 메일 {len(mails)}통(IT-OPS 둘)")
    D.INCIDENT_MAIL_IDS = [m["ID"] for m in mails]

    r = D.db("hub", D.DAY, {"llm": "select detail from au_event where event = N'LLM호출' and agent_cd = 'incident' order by seq"})
    dl = [json.loads(x["detail"] or "{}") for x in r["llm"]]
    # 에이전트는 단계별 조사를 먼저 부르고, 이 서버는 그것을 꺼 두어 허브가 보내기 전에 거절한다(503 investigate_disabled).
    # 그 거절도 감사에 LLM호출로 남으므로, 실제로 모델에 보낸 호출과 나눠서 본다
    refused = [x for x in dl if x.get("refused")]
    dl = [x for x in dl if not x.get("refused")]
    D.NUMS["incident_llm_calls"] = len(dl)
    D.NUMS["incident_llm_refused"] = len(refused)
    D.check(all(x.get("refused") == "investigate_disabled" for x in refused),
            f"단계별 조사 요청 {len(refused)}건은 허브가 보내기 전에 거절(investigate_disabled)")
    if dl:
        D.check(all(x.get("tier") == "사내" and x.get("purpose") == "incident.compose" for x in dl),
                f"경보 조사가 모델에 보낸 호출 {len(dl)}건, 모두 incident.compose·사내 경로")
    else:  # 규칙 글만 나가고 요약을 부르지 않은 경우(마감이 코앞이었을 때 등)
        D.RESULTS.append(("해당 없음", "경보 조사 모델 호출 감사 기록이 없음(요약을 부르지 않았다)"))
        D.say("  [해당 없음] 경보 조사 모델 호출 감사 기록이 없음")

    D.stage("⑤ ERP 복구: 다시 띄움 → 수집기 한 번 더(복구 알림)")
    start_erp()
    out = collector_once()
    D.check("ERP 응답 (복구)" in out and D.http_status(f"http://127.0.0.1:8100{D.HEALTH['erp']}") == 200, "ERP 다시 응답, 수집기가 복구를 확인")


def load_archived() -> None:
    """실습망에서 Gemini로 단계별 조사한 기록을 옮겨 싣는다(이 서버는 인터넷으로 나가지 않아 외부 모델을 부르지 않는다).
    hub demo load-investigations가 plant/hub/demo/investigations/*.json을 읽는다. 폴더가 비어 있으면 해당 없음(실패 아님)."""
    D.stage("⑥ 옮겨 실은 조사 기록(hub demo load-investigations)")
    folder = PLANT / "hub" / "demo" / "investigations"
    files = sorted(folder.glob("*.json")) if folder.is_dir() else []
    p = D.run_sys("hub", D.DAY, "hub", "demo", "load-investigations", check_rc=False)
    D.say("  " + (p.stdout.strip() or p.stderr.strip()[-400:]).replace("\n", "\n  "))
    if not files:
        D.check(p.returncode == 0, "옮겨 실을 기록 파일 0개: 명령 종료 코드 0")
        D.RESULTS.append(("해당 없음", "옮겨 실을 조사 기록(plant/hub/demo/investigations/*.json)이 아직 없다"))
        return
    m = re.search(r"합계 실음 (\d+)건 · 건너뜀 (\d+)건", p.stdout)
    loaded = int(m.group(1)) if m else -1
    D.NUMS["archived_loaded"] = loaded
    D.check(p.returncode == 0 and loaded == len(files), f"옮겨 실음 {loaded}건 = 파일 {len(files)}개(건너뜀 {m.group(2) if m else '?'}건)")
    st, d = seo_call("GET", "/api/v1/op/investigations")
    arch = [x for x in d.get("investigations", []) if x.get("archive") is True]
    D.check(st == 200 and len(arch) == len(files), f"경보 조사 목록에 archive 표시 {len(arch)}건 = 파일 {len(files)}개")


def set_quotas() -> bool:
    """공개 서버의 하루 모델 한도. 배포 때도 `seed.py quotas`로 이것만 다시 넣는다(재시드하지 않아도 바뀐다)."""
    quotas = {"LG_CALLS.helpdesk": E.get("SHOWCASE_QUOTA_HELPDESK_CALLS", "150"),
              "HD_TURNS_PER_HOUR": E.get("SHOWCASE_QUOTA_HD_TURNS_PER_HOUR", "10"),
              "LG_CALLS.ops_morning": E.get("SHOWCASE_QUOTA_MORNING_CALLS", "10"),
              # 아침 점검 의견(api 방식은 Opus 5.5): 허브 seed 값과 같지만 요금 상한이라 여기서도 못 박는다. 한 번 호출의 출력 상한은 4000
              "LG_IN.ops_morning": E.get("SHOWCASE_QUOTA_MORNING_IN", "60000"),
              "LG_OUT.ops_morning": E.get("SHOWCASE_QUOTA_MORNING_OUT", "6000"),
              "LG_CALLS.incident": E.get("SHOWCASE_QUOTA_INCIDENT_CALLS", "400"),
              "LG_IN.incident": E.get("SHOWCASE_QUOTA_INCIDENT_IN", "6000000"),
              "LG_OUT.incident": E.get("SHOWCASE_QUOTA_INCIDENT_OUT", "600000")}
    qs = {f"!{k}": f"update sy_env set env_value = '{int(v)}' where env_key = '{k}'" for k, v in quotas.items()}
    r = D.db("hub", D.DAY, qs)
    return D.check(all(n == 1 for n in r.values()), f"공개 서버 모델 호출 한도 {quotas}")


def settle_alerts() -> None:
    """시드 중에는 상시 작업자가 없어 시드가 만든 상 경보(⑤단계에서 실제로 멈췄다 살린 ERP 등)에 통지 줄이 없다.
    그대로 두면 상시 앱이 뜨자마자 허브 작업자가 이미 복구된 경보를 IT-OPS에게 메일로 보내 공개 메일함에 남는다.
    메일함 정리 전에 그 경보들을 `시드처리`로 표시한다(허브의 통지 규칙은 그대로)."""
    p = D.run_sys("hub", D.DAY, "hub", "op", "settle-alerts", "--reason", "시연 서버 시드", check_rc=False)
    D.say("  " + (p.stdout.strip() or p.stderr.strip()[-300:]))
    m = re.search(r"시드처리 표시 (\d+)건 · 통지 대기 (\d+)건", p.stdout)
    settled, pending = (int(m.group(1)), int(m.group(2))) if m else (-1, -1)
    D.NUMS["alerts_settled"] = settled
    D.check(p.returncode == 0 and settled >= 0 and pending == 0,  # 목적은 대기 0이다. 표시 수는 기록만 한다(0이어도 재시드를 실패시키지 않는다)
            f"시드가 만든 상 경보 {settled}건을 시드처리로 표시, 통지 대기 {pending}건")


def mark_reseed_chain() -> None:
    """백업 서비스(backupd)에 "켜지면 실제 시각으로 체인을 한 번 돌라"는 표시를 남긴다(성공·실패 모두).
    시드의 백업 기록은 허브 시계를 시나리오 날짜로 옮긴 채 남으므로, 그대로 두면 상시 앱이 실제 날짜로 뜬 뒤 허브 감시가
    "전체 백업 24시간 초과"를 낸다. 시드가 중간에 멈췄어도 상시 앱은 다시 뜨므로 표시는 늘 남긴다(backupd.py 머리 주석)."""
    try:
        (BACKUP_DATA / ".reseed-chain").write_text(datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="seconds") + "\n",
                                                  encoding="utf-8")
    except OSError as e:
        D.say(f"  재시드 표시를 남기지 못함: {type(e).__name__}")


def finalize() -> None:
    D.stage("끝: 시연 비밀번호(서버마다), 공개 서버 한도, 메일함 정리")
    D.run_sys("hub", D.DAY, "hub", "job", "run", "AU.ANCHOR")
    pw_env = base_env(SHOWCASE_DEMO_PASSWORD=DEMO_PW, SEED_DEMO_PASSWORD=seed_pw())
    for s in D.SYSTEMS:
        p = D.run_sys(s, D.DAY, "python", str(SEED_DIR / "set_demo_password.py"), s, env=pw_env, check_rc=False, timeout=1800)
        D.check(p.returncode == 0, (p.stdout.strip().splitlines() or [p.stderr.strip()[-300:]])[-1])
    set_quotas()
    settle_alerts()
    keep = set(getattr(D, "BRIEF_MAIL_IDS", [])) | set(getattr(D, "INCIDENT_MAIL_IDS", []))
    ids = [m["ID"] for m in D.mp_json("/api/v1/messages?limit=5000").get("messages", []) if m["ID"] not in keep]
    if ids:
        mail_delete(ids)
    D.say(f"  메일함: 설정 링크·인증번호 메일 {len(ids)}통을 지우고 브리핑·조사 기록 메일 {len(keep)}통만 남김")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["quotas"]:
        write_env_files()
        return 0 if set_quotas() else 1
    t_all = time.time()
    D.EXEC_KEY = E["HUB_EXEC_ENC_KEY"]
    D.LLM_KEY = E["SHOWCASE_LLM_API_KEY"]
    D.T_START_KST = datetime.now(timezone(timedelta(hours=9))).replace(tzinfo=None, microsecond=0).isoformat()
    D.say(f"시연 서버 시드 시작 {D.T_START_KST} (작업 폴더 {D.WORK}, 도메인 {DOMAIN})")
    ok_run = True
    try:
        prep()
        reset_and_pair()
        day1()
        day2()
        model()
        agents()
        ctx = morning()
        D.check_briefing(ctx)
        helpdesk_turn()
        incident_live()
        load_archived()
        finalize()
    except Exception as e:  # noqa: BLE001
        ok_run = False
        D.check(False, f"단계가 멈춤: {type(e).__name__}: {str(e)[:1500]}")
    finally:
        for name in list(D.PROCS):
            stop(name)
        mark_reseed_chain()
    # 메일 중계(Postfix)가 없는 서버라 그 줄을 보는 견본 대조는 해당 없음
    for i, (mark, msg) in enumerate(D.RESULTS):
        if mark == "실패" and "메일 중계" in msg:
            D.RESULTS[i] = ("해당 없음", msg + " — 이 서버는 메일 중계 없이 메일함에 바로 보낸다")
    took = time.time() - t_all
    n = {k: sum(1 for m, _ in D.RESULTS if m == k) for k in ("통과", "실패", "견본과 다름", "해당 없음")}
    D.say(f"\n== 결과: 통과 {n['통과']} · 실패 {n['실패']} · 견본과 다름 {n['견본과 다름']} · 해당 없음 {n['해당 없음']} "
          f"(걸린 시간 {took / 60:.1f}분)")
    for k, v in D.NUMS.items():
        D.say(f"  {k}: {v}")
    for m, msg in D.RESULTS:
        if m != "통과":
            D.say(f"  [{m}] {msg}")
    if n["실패"] or not ok_run:
        for name in ("hub", "ops_morning", "helpdesk", "incident"):
            f = D.WORK / f"{name}.log"
            if f.exists():
                D.say(f"--- {name}.log 끝\n" + "\n".join(f.read_text(encoding="utf-8", errors="replace").splitlines()[-25:]))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
