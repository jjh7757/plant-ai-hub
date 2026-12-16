"""네 시스템(ERP·PMS·MES·그룹웨어)의 연동 계정 여섯 개와 AI 허브의 송신 계정을 차례로 짝짓는다(인증키 발급 → 입력).

저장소 루트에서 실행한다::

    python plant/tools/pair_systems.py --env-file live.env [--host 127.0.0.1] [--only erp-to-mes,mes-to-erp]

각 계정마다 받는 쪽에서 `<sys> ifkey issue <계정ID>`로 키를 발급하고(표준 출력의 키 원문 한 줄),
보내는 쪽에서 환경 변수 `PLANT_IF_KEY`로 `<sys> ifkey input <계정ID> --base-url …`을 돌린다.
키 원문은 이 스크립트의 변수에만 잠깐 있고 화면·파일·명령 인자에 나가지 않는다.
서버를 띄우기 전에, 네 시스템 모두 `reset`을 한 뒤에 돌린다. 표준 라이브러리만 쓴다.

AI 허브(`plant/hub/backend`, `hub reset` 뒤): 읽기 계정 `hub-to-{erp,pms,mes,gw}`는 네 시스템이 발급하고 허브가 넣는다.
RT 선판독 계정 둘(`mes-to-hub`: 허브 받음·MES 보냄, `hubr-to-mes`: MES 받음·허브 보냄)도 `--no-hub`가 아니면 함께 짝짓는다.
실행 계정 `hubx-to-*`는 허브 쪽 입력에 `HUB_EXEC_ENC_KEY`가 있어야 해서(AI 01 5.3절) 이 스크립트를 돌리는 환경에
그 값이 있을 때만 짝짓고, 없으면 건너뛴다고 알린다. `backup-to-hub`는 아래 `--backup`. `--no-hub`면 허브 계정은 모두 건너뛴다.

운영 수집기(`plant/ops/collector`)의 `ops-to-hub`(IF-AI-22): `--ops`를 주면 허브가 발급하고 수집기가 `plantcollect ifkey input`으로 넣는다
(수집기의 `PLANTCOLLECT_ENC_KEY`가 든 환경 파일을 `--ops-env-file`로 준다. 기본 `ops.local.env`, 수집기 폴더 기준).
`--only ops-to-hub`만으로도 짝짓는다. 허브 상대주소는 `--hub-port`(기본 8500).

백업 서버 도구(`plant/ops/backup`)의 `backup-to-hub`(IF-AI-21·23): `--backup`을 주면 허브가 발급하고 `plantbackup ifkey input`으로 넣는다
(`PLANTBACKUP_ENC_KEY`가 든 환경 파일을 `--backup-env-file`로 준다. 기본 `backup.local.env`, 백업 폴더 기준). `--only backup-to-hub`만으로도 짝짓는다.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

PLANT = Path(__file__).resolve().parent.parent

# (계정ID, 발급하는 쪽(받음), 입력하는 쪽(보냄), 상대주소를 가진 시스템의 포트)
ACCOUNTS = [
    ("erp-to-pms", "pms", "erp", 8200),
    ("pms-to-erp", "erp", "pms", 8100),
    ("erp-to-mes", "mes", "erp", 8300),
    ("mes-to-erp", "erp", "mes", 8100),
    ("erp-to-gw", "gw", "erp", 8400),
    ("gw-to-erp", "erp", "gw", 8100),
]

# AI 허브의 송신 계정(AI 02 1절). 발급은 상대 시스템, 입력은 허브.
HUB_READ = [(f"hub-to-{s}", s, "hub", p) for s, p in (("erp", 8100), ("pms", 8200), ("mes", 8300), ("gw", 8400))]
HUB_EXEC = [(f"hubx-to-{s}", s, "hub", p) for s, p in (("erp", 8100), ("pms", 8200), ("mes", 8300), ("gw", 8400))]
HUB_ALL = HUB_READ + HUB_EXEC
# RT 선판독(AI 09 4.1절): `mes-to-hub`는 MES가 허브에 요청을 보내는 계정(IF-AI-26, 발급은 허브·입력은 MES, 허브 상대주소 8500),
# `hubr-to-mes`는 허브가 MES에 결과를 쓰는 계정(IF-AI-27, 발급은 MES·입력은 허브, MES 상대주소 8300). 영상 가져오기(IF-AI-28)는 위 `hub-to-mes`가 한다.
HUB_RT = [("mes-to-hub", "hub", "mes", 8500), ("hubr-to-mes", "mes", "hub", 8300)]
# 운영 수집기(AI 02 4.4절): 발급은 허브, 입력은 수집기("ops"는 plant/ops/collector의 plantcollect)
OPS = [("ops-to-hub", "hub", "ops", 8500)]
# 백업 서버 도구(AI 03 5.4절): 발급은 허브, 입력은 plantbackup("backup"은 plant/ops/backup)
BACKUP = [("backup-to-hub", "hub", "backup", 8500)]
# 조치 서버(AI 02 9.8절): 발급은 조치 서버("respond"는 plant/ops/responder의 plantrespond), 입력은 허브. 뒤의 것은 실행 계정이라 HUB_EXEC_ENC_KEY가 있어야 한다
RESPOND = [("hub-to-ops", "respond", "hub", 8700), ("hubx-to-ops", "respond", "hub", 8700)]


def run_ifkey(system: str, env_file: str, args: list[str], key: str | None = None) -> subprocess.CompletedProcess:
    if system == "ops":  # 운영 수집기는 폴더와 명령 이름이 다르다
        cmd = ["uv", "run", "--directory", str(PLANT / "ops" / "collector"), "--env-file", env_file, "plantcollect", "ifkey", *args]
    elif system == "backup":  # 백업 서버 도구
        cmd = ["uv", "run", "--directory", str(PLANT / "ops" / "backup"), "--env-file", env_file, "plantbackup", "ifkey", *args]
    elif system == "respond":  # 조치 서버
        cmd = ["uv", "run", "--directory", str(PLANT / "ops" / "responder"), "--env-file", env_file, "plantrespond", "ifkey", *args]
    else:
        cmd = ["uv", "run", "--directory", str(PLANT / system / "backend"), "--env-file", env_file, system, "ifkey", *args]
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    env.pop("PLANT_IF_KEY", None)
    if not (system == "hub" and len(args) > 1 and args[1].startswith("hubx-")):
        env.pop("HUB_EXEC_ENC_KEY", None)  # 실행 계정 키를 묶는 키는 허브의 hubx 입력에만 건넨다
    if key is not None:
        env["PLANT_IF_KEY"] = key
    return subprocess.run(cmd, capture_output=True, encoding="utf-8", env=env)


def fail(account: str, step: str, p: subprocess.CompletedProcess) -> int:
    print(f"{account}: {step} 실패 (종료 코드 {p.returncode})", file=sys.stderr)
    # 발급 실패 때의 표준 출력에는 키가 없다. 입력 실패 때의 표준 출력은 비어 있다. 표준 오류만 보인다.
    if p.stderr.strip():
        print(p.stderr.strip(), file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="네 시스템의 연동 계정 여섯 개의 인증키를 짝짓는다.")
    ap.add_argument("--env-file", default="demo.env", help="각 백엔드 폴더 기준의 환경 파일(기본 demo.env)")
    ap.add_argument("--host", default="127.0.0.1", help="상대주소의 호스트(기본 127.0.0.1)")
    ap.add_argument("--only", default="", help="쉼표로 구분한 계정ID만 짝짓는다(예: erp-to-mes,mes-to-erp)")
    ap.add_argument("--no-hub", action="store_true", help="AI 허브 계정(hub-to-*·hubx-to-*)은 건너뛴다")
    ap.add_argument("--ops", action="store_true", help="운영 수집기 계정 ops-to-hub도 짝짓는다(허브가 reset돼 있어야 한다)")
    ap.add_argument("--ops-env-file", default="ops.local.env", help="수집기 폴더 기준의 환경 파일(PLANTCOLLECT_ENC_KEY가 든 것)")
    ap.add_argument("--backup", action="store_true", help="백업 서버 도구 계정 backup-to-hub도 짝짓는다(허브가 reset돼 있어야 한다)")
    ap.add_argument("--backup-env-file", default="backup.local.env", help="백업 폴더 기준의 환경 파일(PLANTBACKUP_ENC_KEY가 든 것)")
    ap.add_argument("--hub-port", type=int, default=8500, help="ops-to-hub·backup-to-hub의 허브 상대주소 포트(기본 8500)")
    ap.add_argument("--respond", action="store_true", help="조치 서버 계정 hub-to-ops·hubx-to-ops도 짝짓는다(HUB_EXEC_ENC_KEY 필요)")
    ap.add_argument("--respond-env-file", default="respond.local.env", help="조치 서버 폴더 기준의 환경 파일(PLANTRESPOND_ENC_KEY가 든 것)")
    ap.add_argument("--respond-host", default="", help="허브가 조치 서버를 부를 호스트(기본 --host와 같음)")
    a = ap.parse_args(argv)

    plan = list(ACCOUNTS)
    if not a.no_hub:
        plan += HUB_READ + HUB_RT
        if os.environ.get("HUB_EXEC_ENC_KEY"):
            plan += HUB_EXEC
        else:
            print("hubx-to-*: HUB_EXEC_ENC_KEY가 이 환경에 없어 실행 계정 넷은 건너뜁니다(AI 01 5.3절).", file=sys.stderr)
    ops = [(a_, i_, s_, a.hub_port) for a_, i_, s_, _ in OPS]
    backup = [(a_, i_, s_, a.hub_port) for a_, i_, s_, _ in BACKUP]
    known = {x[0] for x in ACCOUNTS + HUB_ALL + HUB_RT + ops + backup + RESPOND}
    only = [x.strip() for x in a.only.split(",") if x.strip()]
    bad = [x for x in only if x not in known]
    if bad:
        print(f"알 수 없는 계정ID: {', '.join(bad)} (가능: {', '.join(sorted(known))})", file=sys.stderr)
        return 1

    if a.ops or "ops-to-hub" in only:
        plan += ops
    if a.backup or "backup-to-hub" in only:
        plan += backup
    if a.respond or {x[0] for x in RESPOND} & set(only):
        plan += RESPOND
    for account, issuer, sender, port in plan:
        if only and account not in only:
            continue
        p = run_ifkey(issuer, a.respond_env_file if issuer == "respond" else a.env_file, ["issue", account])
        key = p.stdout.strip()
        if p.returncode != 0 or not key or "\n" in key:
            return fail(account, f"발급({issuer})", p)
        q = run_ifkey(sender, {"ops": a.ops_env_file, "backup": a.backup_env_file}.get(sender, a.env_file), ["input", account, "--base-url", f"http://{(issuer == 'respond' and a.respond_host) or a.host}:{port}"], key=key)
        if q.returncode != 0:
            return fail(account, f"입력({sender})", q)
        print(f"{account}: 발급({issuer}) → 입력({sender}) 완료 (끝 4자리 ••••)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
