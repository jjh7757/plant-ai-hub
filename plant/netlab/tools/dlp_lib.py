"""DLP 재현·검증이 함께 쓰는 도구: 실습망 안의 컴퓨터(pc·desktop)가 보낸 것처럼 메일을 보내고, 판정 기록과 협력사 수신함과 보류 큐를 읽는다.
표준 라이브러리만 쓴다. 꾸민 문서는 dlp/fixtures.py 가 코드로 만든다."""

from __future__ import annotations

import json
import subprocess
import sys
import tomllib
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

from gen import GEN, ROOT

DLP_DIR = ROOT / "dlp"
sys.path.insert(0, str(DLP_DIR))
import fixtures  # noqa: E402  (dlp/fixtures.py)

PARTNER = "http://127.0.0.1:8027/api/v1"
RUN_DIR = GEN / "dlp-run"
DLP_CONTAINER = "netlab-dlp-1"
RELAY_CONTAINER = "netlab-relay-1"


def addr(lab: dict, name: str) -> str:
    return next(h["addr"] for h in lab["host"] if h["name"] == name)


def tag() -> str:
    return uuid.uuid4().hex[:6]


def send_from(source: str, relay: str, sender: str, rcpts: list[str], subject: str, text: str,
              attachments: list[tuple[str, bytes]] | None = None, **kw) -> dict:
    """`source`(pc 또는 desktop)의 네트워크 이름공간을 빌려 relay:587 로 보낸다. 그래서 relay 가 보는 보낸 컴퓨터가 그 주소다."""
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    path = RUN_DIR / f"{uuid.uuid4().hex[:10]}.eml"
    path.write_bytes(fixtures.build_message(sender, rcpts, subject, text, attachments, **kw))
    try:
        r = subprocess.run(
            ["docker", "run", "--rm", "--network", f"container:netlab-{source}-net-1", "-v", f"{ROOT / 'tools'}:/t:ro",
             "-v", f"{RUN_DIR}:/m:ro", "python:3.13-slim-bookworm", "python", "/t/smtp_raw.py", relay, "587", sender,
             ",".join(rcpts), f"/m/{path.name}"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    finally:
        path.unlink(missing_ok=True)
    if r.returncode:
        raise SystemExit(f"메일 보내기 실패: {r.stderr.strip()[:300]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def send_exec(container: str, user: str, relay: str, sender: str, rcpts: list[str], subject: str, text: str,
              attachments: list[tuple[str, bytes]] | None = None, **kw) -> dict:
    """`container` 안에서 `user` 계정으로 relay:587 에 보낸다(AI 12 E1: 가상 데스크톱 안에서 그 계정이 보낸 것). 네트워크만 빌리지 않는다.
    메일 파일과 보내는 프로그램(`smtp_raw.py`)은 그 계정의 `~/.cache`에 두었다가 지운다."""
    msg = fixtures.build_message(sender, rcpts, subject, text, attachments, **kw)
    d, name = "/home/" + user + "/.cache", uuid.uuid4().hex[:10] + ".eml"
    run = lambda *a, data=None: subprocess.run(["docker", "exec", *(["-i"] if data is not None else []), "-u", user, container, *a],  # noqa: E731
                                               input=data, capture_output=True)
    run("mkdir", "-p", d)
    run("sh", "-c", f"cat > {d}/smtp_raw.py", data=(ROOT / "tools" / "smtp_raw.py").read_bytes())
    run("sh", "-c", f"cat > {d}/{name}", data=msg)
    try:
        r = run("python3", f"{d}/smtp_raw.py", relay, "587", sender, ",".join(rcpts), f"{d}/{name}")
    finally:
        run("rm", "-f", f"{d}/{name}")
    if r.returncode:
        raise SystemExit(f"메일 보내기 실패: {r.stderr.decode(errors='replace').strip()[:300]}")
    return json.loads(r.stdout.decode().strip().splitlines()[-1])


# ---------------------------------------------------------------- 읽기

def docker(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")


def dlp_records(container: str = DLP_CONTAINER) -> list[dict]:
    """검사 서버가 지금까지 낸 판정 기록(JSON 줄)."""
    r = docker("logs", container)
    out = []
    for line in (r.stdout + r.stderr).splitlines():
        if line.startswith("{"):
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get("dlp") == 1:
                out.append(rec)
    return out


def dlp_lines(container: str = DLP_CONTAINER) -> list[str]:
    r = docker("logs", container)
    return [x for x in (r.stdout + r.stderr).splitlines() if x]


def partner_get(path: str) -> dict:
    with urllib.request.urlopen(PARTNER + path, timeout=10) as res:
        return json.load(res)


def partner_subjects() -> list[str]:
    return [m["Subject"] for m in partner_get("/messages?limit=500")["messages"]]


def partner_message(subject: str) -> dict | None:
    for m in partner_get("/messages?limit=500")["messages"]:
        if m["Subject"] == subject:
            return m
    return None


def partner_raw(msg_id: str) -> str:
    with urllib.request.urlopen(f"{PARTNER}/message/{msg_id}/raw", timeout=10) as res:
        return res.read().decode("utf-8", "replace")


def wait_partner(subject: str, seconds: int = 25) -> dict | None:
    import time
    for _ in range(seconds):
        m = partner_message(subject)
        if m:
            return m
        time.sleep(1)
    return None


def queue() -> list[dict]:
    """relay 의 큐 항목(postqueue -j). queue_name 이 hold 이면 보류다."""
    r = docker("exec", RELAY_CONTAINER, "postqueue", "-j")
    out = []
    for line in r.stdout.splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def held_ids() -> set[str]:
    return {q["queue_id"] for q in queue() if q.get("queue_name") == "hold"}


def delete_held(ids: set[str]) -> None:
    for i in ids:
        docker("exec", RELAY_CONTAINER, "postsuper", "-d", i)


def approval_problem(ids: list[str]) -> str | None:
    """재현이 기대하는 반출 승인이 지금 유효한가. 아니면 까닭 문장."""
    data = tomllib.loads((DLP_DIR / "approvals.toml").read_text(encoding="utf-8"))
    by_id = {a["id"]: a for a in data.get("approval", [])}
    now = datetime.now(timezone.utc)
    for i in ids:
        a = by_id.get(i)
        if a is None:
            return f"승인 {i} 이(가) approvals.toml 에 없음"
        if not a["start"] <= now <= a["end"]:
            return f"승인 {i} 의 기간({a['start']:%Y-%m-%d} ~ {a['end']:%Y-%m-%d})이 지금 시각과 맞지 않음. dlp/approvals.toml 의 기간을 고친다"
    return None
