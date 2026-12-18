"""정답 대조: 실습망에서 원인을 아는 사고 다섯 가지를 실제로 벌이고, 조사 기록의 첫째 원인이 정답과 같은지 본다.

    cd plant/agents/incident; uv run python live_check.py [번호 …] [--no-mail] [--keep]     # 실습 환경(plant/netlab)이 떠 있어야 한다

| 번호 | 실제로 하는 일 | 정답 |
|---|---|---|
| 1 | `app` 서버 하나가 다른 구역의 포트를 훑는다(`attack.py scan`) | 침해된 서버의 내부 탐색 |
| 2 | 방화벽 규칙 검증기가 모든 서버에서 접속을 시도한다(`verify.py`) | 점검 도구 실행 |
| 3 | DNS의 SPF·DKIM 기록을 틀리게 한 채 정상 메일을 보낸다(`attack.py bad-dmarc`) | DNS 기록 또는 중계 서명 설정 변경 |
| 4 | ERP 프로세스만 끈다 | 해당 서비스만 중단 |
| 5 | 밖에서 비밀번호를 열두 번 틀린 뒤 로그인하고 데스크톱에서 안을 훑는다(`attack.py breach`) | 원격 접속 계정 탈취 |

흐름은 실제와 같다: 실습망의 기록 → 수집기 → 허브(IF-AI-22) → 허브 작업 `OP.ALERT.INVESTIGATE` → 에이전트 → 조사 기록 → 메일.
허브(8550)·ERP(8150)는 임시 폴더의 SQLite로 띄우고 끝나면 멈춘다. 모델은 stub이고 단계별 조사는 꺼져 있다(`live_steps.py`가 켜고 확인한다). 다른 곳에서 띄운 8500·8100은 건드리지 않는다.
앞 사고의 흔적이 남아 있는 채로 다음 사고를 벌인다(여섯 시간 안의 다른 경보가 근거에 섞여도 맞혀야 한다).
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
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLANT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "ops_morning"))
import integration_check as ic  # noqa: E402

NETLAB, COLLECTOR = PLANT / "netlab", PLANT / "ops" / "collector"
LAB_ENV = NETLAB / ".generated" / "collector.env"
HUB_URL, ERP_URL, AGENT_URL = "http://127.0.0.1:8550", "http://127.0.0.1:8150", "http://127.0.0.1:9530"
UTF8 = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
MAILBOX = "http://127.0.0.1:8025/api/v1"
CASES = {
    1: ("서버 하나가 포트 탐색", "fw", "침해된 서버의 내부 탐색"),
    2: ("방화벽 규칙 검증기 실행", "fw", "점검 도구 실행"),
    3: ("SPF·DKIM 기록을 함께 틀림", "mailauth", "DNS 기록 또는 중계 서명 설정 변경"),
    4: ("ERP 프로세스만 끔", "services", "해당 서비스만 중단"),
    5: ("비밀번호 추측 뒤 로그인, 안을 탐색", "fw,remote", "원격 접속 계정 탈취"),
}


@dataclass
class Stack:
    """임시로 띄운 ERP·허브·에이전트."""

    work: Path
    env: Path  # ERP·허브
    cenv: Path  # 수집기
    db: Path
    secret: str
    use_mail: bool


def collect(env: Path, only: str, *, show: bool = True, lab_env: Path = LAB_ENV) -> None:
    r = subprocess.run(["uv", "run", "--directory", str(COLLECTOR), "--env-file", env.as_posix(), "--env-file",
                        lab_env.as_posix(), "plantcollect", "once", "--only", only],
                       capture_output=True, encoding="utf-8", env=UTF8)
    if show:
        for ln in r.stdout.splitlines():
            if ln.startswith(("사건", "거절", "알림")):
                ic.say("    " + ln)
    if r.returncode:
        raise SystemExit(f"수집 실패: {r.stdout[-400:]}{r.stderr[-400:]}")


def lab_tool(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(NETLAB / "tools" / args[0]), *args[1:]], capture_output=True, encoding="utf-8", env=UTF8)


def query(db: Path, sql: str, *args):
    con = sqlite3.connect(db)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def wait_result(db: Path, after: int, secs: int = 240) -> dict | None:
    """새 조사 건이 끝날 때까지 기다린다(허브 작업은 1분마다 돈다)."""
    t = time.time()
    while time.time() - t < secs:
        rows = query(db, "select inv_seq, status, title, top_cause, causes, body, send_result, model_used, run_id from op_investigation "
                         "where inv_seq > ? and status in ('완료', '실패') order by inv_seq limit 1", after)
        if rows and (rows[0][6] or rows[0][1] == "실패"):
            return dict(zip(("seq", "status", "title", "cause", "causes", "body", "send", "model", "run_id"), rows[0])) | {"took": round(time.time() - t)}
        time.sleep(1)
    return None


def closed_run_refused(secret: str, run_id: str) -> bool:
    """끝난 조사 건의 run_id로는 같은 에이전트도 자료를 다시 볼 수 없어야 한다."""
    from incident.hubclient import HubClient, HubError

    try:
        HubClient(HUB_URL, "incident", secret).tool("ops.alerts", {"since": datetime.now().isoformat(), "min_severity": "정보"}, run_id)
    except HubError as e:
        return e.status == 403 and e.code == "run_not_open"
    return False


def act(no: int) -> None:
    if no == 4:
        pid = next((p for p in ic.PROCS if "erp" in p.args and "serve" in p.args), None)
        subprocess.run(["taskkill", "/PID", str(pid.pid), "/T", "/F"], capture_output=True)
        ic.say("    ERP를 껐다")
        return
    r = lab_tool("verify.py") if no == 2 else lab_tool("attack.py", {1: "scan", 3: "bad-dmarc", 5: "breach"}[no])
    ic.say("    " + (r.stdout.strip().splitlines() or [r.stderr.strip()[-300:]])[0])
    if r.returncode and no != 2:
        raise SystemExit("사고를 벌이지 못함")


@contextmanager
def running(*, use_mail: bool, hub_vars: dict[str, str] | None = None, agent_vars: dict[str, str] | None = None,
            hub_serve: list[str] | None = None):
    """ERP·허브·에이전트를 임시 폴더에 띄우고 연동 키까지 맞춘다. 끝나면 모두 멈추고 에이전트 `.env`를 지운다.
    `hub_vars`는 허브에만 주는 환경 변수(`HUB_TOML`, 모델 키). 파일이나 화면에 적지 않는다.
    `agent_vars`는 에이전트에만 주는 환경 변수(`INCIDENT_GRAPH_CARD` 등).
    `hub_serve`는 허브 서버를 띄우는 명령(기본 `hub serve --port 8550`)을 바꾼다(`live_steps.py --relay`: 중계 공급자를 끼운 `tests/relay_hub_serve.py`).
    작업자(`hub worker`)는 그대로다."""
    for port, name in ((8150, "ERP"), (8550, "허브"), (9530, "에이전트")):
        if ic.port_open(port):
            raise SystemExit(f"포트 {port}({name})이 이미 쓰이고 있습니다.")
    agent_env = HERE / ".env"
    if agent_env.exists():
        raise SystemExit(f"{agent_env}이 이미 있습니다. 쓰고 있는 설정이면 덮어쓰지 않도록 멈춥니다.")
    work = Path(tempfile.mkdtemp(prefix="incident_live_"))
    env, cenv, db = work / "it.env", work / "collect.env", work / "hub.db"
    use_mail = use_mail and ic.port_open(2525) and ic.port_open(8025)
    smtp = ["HUB_SMTP_HOST=127.0.0.1", "HUB_SMTP_PORT=2525", "HUB_SMTP_FROM=no-reply@garampower.example"] if use_mail else []
    env.write_text("\n".join([f"ERP_DATABASE_URL=sqlite:///{(work / 'erp.db').as_posix()}", f"HUB_DATABASE_URL=sqlite:///{db.as_posix()}",
                              f"HUB_PUBLIC_URL={HUB_URL}", f"HUB_MAIL_LOG={(work / 'hub_mail.log').as_posix()}", *smtp]) + "\n", encoding="utf-8")
    cenv.write_text("\n".join([
        f"PLANTCOLLECT_ENC_KEY={base64.urlsafe_b64encode(os.urandom(32)).decode()}", f"PLANTCOLLECT_DATA_DIR={(work / 'collect').as_posix()}",
        f"PLANTCOLLECT_HUB_URL={HUB_URL}", "PLANTCOLLECT_MSSQL_HOST=", "PLANTCOLLECT_MAIL_CONTAINER=",
        f"PLANTCOLLECT_SERVICES=erp={ERP_URL}/api/v1/health,hub={HUB_URL}/api/v1/health,incident={AGENT_URL}/health",
        *(["PLANTCOLLECT_HOSTS=docker01=http://127.0.0.1:9110/metrics"] if ic.port_open(9110) else [])]) + "\n", encoding="utf-8")

    def start_hub(what: str, *args: str) -> None:
        os.environ.update(hub_vars or {})
        try:
            ic.start(ic.HUB, env, *(args if what == "hub" and hub_serve else ("hub", *args)), log=work / f"{what}.log")
        finally:
            for k in hub_vars or {}:
                os.environ.pop(k, None)

    try:
        ic.say(f"== 준비(작업 폴더 {work}, 메일 {'사내 중계' if use_mail else '기록만'})")
        ic.uv(PLANT / "erp" / "backend", env, "erp", "reset")
        ic.uv(ic.HUB, env, "hub", "reset")
        key = ic.uv(PLANT / "erp" / "backend", env, "erp", "ifkey", "issue", "hub-to-erp").stdout.strip().splitlines()[-1]
        os.environ["PLANT_IF_KEY"] = key
        ic.uv(ic.HUB, env, "hub", "ifkey", "input", "hub-to-erp", "--base-url", ERP_URL)
        ic.start(PLANT / "erp" / "backend", env, "erp", "serve", "--port", "8150", log=work / "erp.log")
        start_hub("hub", *(hub_serve or ["serve", "--port", "8550"]))
        ic.wait_port(8150, "ERP")
        ic.wait_port(8550, "허브")
        ic.uv(ic.HUB, env, "hub", "sync-employees")
        os.environ["PLANT_IF_KEY"] = ic.uv(ic.HUB, env, "hub", "ifkey", "issue", "ops-to-hub").stdout.strip()
        r = subprocess.run(["uv", "run", "--directory", str(COLLECTOR), "--env-file", cenv.as_posix(), "plantcollect", "ifkey", "input", "ops-to-hub",
                            "--base-url", HUB_URL], capture_output=True, encoding="utf-8", env={**UTF8, "PLANT_IF_KEY": os.environ.pop("PLANT_IF_KEY")})
        ic.check(r.returncode == 0, "수집기에 연동 키 입력")
        ic.uv(ic.HUB, env, "hub", "agent", "setup", str(HERE / "manifest.json"), "--env-file", str(agent_env), "--prefix", "INCIDENT", "--hub-url", HUB_URL)
        os.environ.update(agent_vars or {})
        try:
            ic.start(HERE, env, "incident", "serve", log=work / "agent.log")
        finally:
            for k in agent_vars or {}:
                os.environ.pop(k, None)
        ic.wait_port(9530, "에이전트")
        start_hub("worker", "worker")
        now = datetime.now().replace(microsecond=0).isoformat()
        (work / "collect" / "state.json").write_text(json.dumps({"net_cursor": {k: now for k in ("fw", "mailauth", "remote", "dlp")}}), encoding="utf-8")
        secret = next(x.split("=", 1)[1] for x in agent_env.read_text(encoding="utf-8").splitlines() if x.startswith("INCIDENT_AGENT_SECRET="))
        yield Stack(work, env, cenv, db, secret, use_mail)
    finally:
        ic.stop_all()
        if agent_env.exists():
            agent_env.unlink()


def keep_open(st: Stack) -> None:
    ic.say(f"화면을 볼 수 있게 켜 둡니다: {HUB_URL} (멈추려면 이 파일을 지웁니다: {st.work / 'keep'})")
    (st.work / "keep").write_text("", encoding="utf-8")
    while (st.work / "keep").exists():
        time.sleep(2)


def print_body(body: str) -> None:
    for s in json.loads(body):
        ic.say(f"    ■ {s['title']}")
        for ln in s.get("lines") or []:
            ic.say(f"      {ln}")
        for row in (s.get("table") or {}).get("rows") or []:
            ic.say("      | " + " | ".join(str(c) for c in row))


def main() -> int:
    picked = [int(x) for x in sys.argv[1:] if x.isdigit()] or list(CASES)
    score = 0
    with running(use_mail="--no-mail" not in sys.argv) as st:
        work, env, cenv, db, secret, use_mail = st.work, st.env, st.cenv, st.db, st.secret, st.use_mail
        groups = "services,host,fw,mailauth,remote"
        collect(cenv, groups, show=False)  # 평소 상태를 한 번 남긴다

        for no in picked:
            what, only, answer = CASES[no]
            ic.say(f"== {no}. {what}")
            last = (query(db, "select coalesce(max(inv_seq), 0) from op_investigation"))[0][0]
            seen = {m["ID"] for m in ic.http_json(MAILBOX + "/messages?limit=100")["messages"]} if use_mail else set()
            act(no)
            time.sleep(1)
            collect(cenv, groups)
            if no == 4:
                collect(cenv, groups)  # 두 번 이어서 실패해야 경보가 된다
            v = wait_result(db, last)
            if v is None or v["status"] != "완료":
                ic.check(False, f"조사 기록이 오지 않음({v and v['status']})")
                continue
            top = (json.loads(v["causes"]) or [{"name": "-", "likelihood": "-"}])[0]
            ok = v["cause"] == answer
            score += ok
            ic.check(ok, f"첫째 원인 '{v['cause']}' (가능성 {top['likelihood']}) · 정답 '{answer}' · 수집 뒤 {v['took']}초 · 메일 {v['send']} · 모델 {bool(v['model'])}")
            print_body(v["body"])
            ic.check(closed_run_refused(secret, v["run_id"]), "끝난 조사의 run_id로는 자료를 다시 볼 수 없음(403 run_not_open)")
            if use_mail:
                time.sleep(2)
                new = [m for m in ic.http_json(MAILBOX + "/messages?limit=100")["messages"] if m["ID"] not in seen and m["Subject"].startswith("[AI 허브 경보 조사]")]
                ic.check(len(new) == 1, f"메일함에 조사 메일 한 통: {new[0]['Subject'] if new else '-'}")
            if no == 4:
                ic.start(PLANT / "erp" / "backend", env, "erp", "serve", "--port", "8150", log=work / "erp2.log")
                ic.wait_port(8150, "ERP")
            collect(cenv, groups, show=False)  # 조용해지면 복구로 바뀐다
        bad = query(db, "select count(*) from sy_job_run r join sy_job j using(job_seq) where j.task_name = 'OP.ALERT.INVESTIGATE' and r.hub_result = '실패'")[0][0]
        ic.check(bad == 0, "허브 작업 OP.ALERT.INVESTIGATE에 실패 없음")
        ic.say(f"== 정답 {score}/{len(picked)}")
        if "--keep" in sys.argv:
            keep_open(st)
    ic.say("== 결과: " + ("모두 통과" if ic.ok_all else f"실패 있음(기록 {work})"))
    return 0 if ic.ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
