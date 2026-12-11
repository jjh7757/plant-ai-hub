"""네 시스템(ERP·PMS·MES·그룹웨어)의 연동 계정 여섯 개를 차례로 짝짓는다(인증키 발급 → 입력).

저장소 루트에서 실행한다::

    python plant/tools/pair_systems.py --env-file live.env [--host 127.0.0.1] [--only erp-to-mes,mes-to-erp]

각 계정마다 받는 쪽에서 `<sys> ifkey issue <계정ID>`로 키를 발급하고(표준 출력의 키 원문 한 줄),
보내는 쪽에서 환경 변수 `PLANT_IF_KEY`로 `<sys> ifkey input <계정ID> --base-url …`을 돌린다.
키 원문은 이 스크립트의 변수에만 잠깐 있고 화면·파일·명령 인자에 나가지 않는다.
서버를 띄우기 전에, 네 시스템 모두 `reset`을 한 뒤에 돌린다. 표준 라이브러리만 쓴다.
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


def run_ifkey(system: str, env_file: str, args: list[str], key: str | None = None) -> subprocess.CompletedProcess:
    cmd = ["uv", "run", "--directory", str(PLANT / system / "backend"), "--env-file", env_file, system, "ifkey", *args]
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    env.pop("PLANT_IF_KEY", None)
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
    a = ap.parse_args(argv)

    known = {x[0] for x in ACCOUNTS}
    only = [x.strip() for x in a.only.split(",") if x.strip()]
    bad = [x for x in only if x not in known]
    if bad:
        print(f"알 수 없는 계정ID: {', '.join(bad)} (가능: {', '.join(sorted(known))})", file=sys.stderr)
        return 1

    for account, issuer, sender, port in ACCOUNTS:
        if only and account not in only:
            continue
        p = run_ifkey(issuer, a.env_file, ["issue", account])
        key = p.stdout.strip()
        if p.returncode != 0 or not key or "\n" in key:
            return fail(account, f"발급({issuer})", p)
        q = run_ifkey(sender, a.env_file, ["input", account, "--base-url", f"http://{a.host}:{port}"], key=key)
        if q.returncode != 0:
            return fail(account, f"입력({sender})", q)
        print(f"{account}: 발급({issuer}) → 입력({sender}) 완료 (끝 4자리 ••••)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
