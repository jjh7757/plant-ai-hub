"""종단 점검: 실습망의 공격·설정 실수 → 운영 수집기 → 허브(IF-AI-22) → 아침 점검 브리핑.

    cd plant/agents/ops_morning; uv run python ../../netlab/tools/live_check.py     # 실습 환경이 떠 있어야 한다

허브와 ERP는 시험용 SQLite(`*_ops.db`)로 잠깐 띄우고 끝나면 멈춘다(`ops_morning/integration_check.py`와 같은 방식, 모델은 stub).
수집기의 상태·키는 임시 폴더에만 둔다. 보안 경보는 견본이 아니라 실습망의 실제 기록에서 나온다(`sample: false`).
"""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

PLANT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLANT / "agents" / "ops_morning"))
import integration_check as ic  # noqa: E402

NETLAB, COLLECTOR, AGENT = PLANT / "netlab", PLANT / "ops" / "collector", PLANT / "agents" / "ops_morning"
UTF8 = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
# 브리핑의 상·중·하 구역에 있어야 하는 글(출처, 심각도, 제목 일부)
EXPECT = [("방화벽", "상", "사내에서 포트 탐색 의심: app("), ("방화벽", "중", "출발지를 위조한 패킷"), ("방화벽", "중", "같은 곳으로 반복 차단"),
          ("메일보안", "중", "우리 메일의 발신 인증 일부가 깨짐"), ("메일보안", "하", "사내 도메인을 사칭한 메일"), ("VPN", "중", "원격 접속 로그인 실패 반복")]


def collector(env: Path, *args: str, **extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(["uv", "run", "--directory", str(COLLECTOR), "--env-file", env.as_posix(),
                           "--env-file", (NETLAB / ".generated" / "collector.env").as_posix(), "plantcollect", *args],
                          capture_output=True, encoding="utf-8", env={**UTF8, **extra})


def main() -> int:
    for port, name in ((8100, "ERP"), (8500, "허브"), (9510, "에이전트")):
        if ic.port_open(port):
            raise SystemExit(f"포트 {port}({name})이 이미 쓰이고 있습니다.")
    work = Path(tempfile.mkdtemp(prefix="netlab_live_"))
    env, cenv, agent_env = work / "it.env", work / "collect.env", AGENT / ".env"
    if agent_env.exists():
        raise SystemExit(f"{agent_env}이 이미 있습니다. 쓰고 있는 설정이면 덮어쓰지 않도록 멈춥니다.")
    env.write_text("\n".join([
        "ERP_DATABASE_URL=sqlite:///data/erp_ops.db", f"ERP_DEMO_TODAY={ic.DAY}", "HUB_DATABASE_URL=sqlite:///data/hub_ops.db",
        f"HUB_DEMO_TODAY={ic.DAY}", f"HUB_MAIL_LOG={(work / 'hub_mail.log').as_posix()}"]) + "\n", encoding="utf-8")
    cenv.write_text("\n".join([
        f"PLANTCOLLECT_ENC_KEY={base64.urlsafe_b64encode(os.urandom(32)).decode()}", f"PLANTCOLLECT_DATA_DIR={(work / 'collect').as_posix()}",
        f"PLANTCOLLECT_DEMO_TODAY={ic.DAY}", "PLANTCOLLECT_MSSQL_HOST=", "PLANTCOLLECT_MAIL_CONTAINER=", "PLANTCOLLECT_MAIL_SMTP=",
        "PLANTCOLLECT_SERVICES=hub=http://127.0.0.1:8500/api/v1/health"]) + "\n", encoding="utf-8")
    try:
        ic.say("== 준비: 시험용 ERP·허브")
        for s in ("erp", "hub"):
            ic.uv(PLANT / s / "backend", env, s, "reset")
        subprocess.run([sys.executable, str(PLANT / "tools" / "pair_systems.py"), "--env-file", env.as_posix(), "--only", "hub-to-erp"],
                       check=True, env=UTF8)
        ic.start(PLANT / "erp" / "backend", env, "erp", "serve", log=work / "erp.log")
        ic.start(ic.HUB, env, "hub", "serve", log=work / "hub.log")
        ic.wait_port(8100, "ERP")
        ic.wait_port(8500, "허브")
        ic.uv(ic.HUB, env, "hub", "sync-employees")
        key = ic.uv(ic.HUB, env, "hub", "ifkey", "issue", "ops-to-hub").stdout.strip()
        r = collector(cenv, "ifkey", "input", "ops-to-hub", "--base-url", "http://127.0.0.1:8500", PLANT_IF_KEY=key)
        ic.check(r.returncode == 0, "수집기에 연동 키 입력")

        ic.say("== 공격·설정 실수 흉내")
        # 지금 이전의 기록은 세지 않는다: 이 실행에서 벌인 일만 본다
        state = work / "collect" / "state.json"
        now = datetime.now().replace(microsecond=0).isoformat()
        state.write_text(json.dumps({"net_cursor": {k: now for k in ("fw", "mailauth", "remote")}}), encoding="utf-8")
        a = subprocess.run([sys.executable, str(NETLAB / "tools" / "attack.py")], capture_output=True, encoding="utf-8", env=UTF8)
        ic.say("  " + a.stdout.strip().replace("\n", "\n  "))
        ic.check(a.returncode == 0, "여섯 가지를 모두 벌임")

        ic.say("== 수집 → 허브")
        time.sleep(1)
        r = collector(cenv, "once", "--only", "services,fw,mailauth,remote", "--summary")
        ic.say("  " + r.stdout.strip().replace("\n", "\n  "))
        ic.check(r.returncode == 0 and "거절 0건" in r.stdout, "허브가 모두 받음")
        r = collector(cenv, "once", "--only", "fw,mailauth,remote")
        ic.check("(복구)" in r.stdout and "[상]" not in r.stdout, "조용해지면 복구로 바뀜")

        ic.say("== 다음 아침 점검")
        ic.uv(ic.HUB, env, "hub", "agent", "setup", str(AGENT / "manifest.json"), "--env-file", str(agent_env))
        with agent_env.open("a", encoding="utf-8") as f:
            f.write(f"OPS_MORNING_DEMO_TODAY={ic.DAY}\n")
        ic.start(AGENT, env, "ops-morning", "serve", log=work / "agent.log")
        ic.wait_port(9510, "에이전트")
        ic.uv(ic.HUB, env, "hub", "job", "run", "OPS.MORNING", "--since", f"{ic.DAY}T00:00:00")
        con = sqlite3.connect(ic.HUB / "data" / "hub_ops.db")
        row = None
        for _ in range(90):
            row = con.execute("select body from bf_briefing order by briefing_seq desc").fetchone()
            if row:
                break
            time.sleep(1)
        con.close()
        ic.check(row is not None, "브리핑이 저장됨")
        sections = json.loads(row[0]) if row else []
        for s in sections:
            lines = [x for x in s.get("lines") or [] if any(f"[{src}]" in x for src in ("방화벽", "메일보안", "VPN"))]
            if lines:
                ic.say(f"  ■ {s['title']}\n    " + "\n    ".join(lines))
        for src, sev, text in EXPECT:
            hit = any(s["title"].startswith(sev) and any(f"[{src}] {text}" in x for x in s.get("lines") or []) for s in sections)
            ic.check(hit, f"브리핑 {sev} 구역: [{src}] {text}…")
        body = "\n".join(x for s in sections for x in s.get("lines") or [])
        ic.check(all(f"[{src}] {ic.DAY}" in body for src in ("방화벽", "메일보안", "VPN")), "숫자 요약 세 줄(방화벽·메일보안·VPN)")
        ic.check("(견본)" not in body, "견본 표시 없음(실제 기록)")
    finally:
        ic.stop_all()
        if agent_env.exists():
            agent_env.unlink()
    ic.say("== 결과: " + ("모두 통과" if ic.ok_all else f"실패 있음(기록 {work})"))
    return 0 if ic.ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
