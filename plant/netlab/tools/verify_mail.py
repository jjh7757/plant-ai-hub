"""메일 인증 검증: 정상 발신은 SPF·DKIM·DMARC 통과로 도착하고, 사칭·중계 남용은 거절돼야 한다.

    python tools/verify_mail.py       # 실습 환경이 떠 있어야 한다
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
import uuid

from gen import GEN, ROOT, load, write

MAILBOX = "http://127.0.0.1:8026/api/v1"
STAFF = "staff@garampower.example"


def send(source: str, *args: str) -> dict:
    r = subprocess.run(
        ["docker", "run", "--rm", "--network", f"container:netlab-{source}-net-1", "-v", f"{ROOT / 'tools'}:/t:ro",
         "python:3.13-slim-bookworm", "python", "/t/smtp_cases.py", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise SystemExit(f"시험 실행 실패: {r.stderr.strip()[:300]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def get(path: str) -> dict:
    with urllib.request.urlopen(MAILBOX + path, timeout=10) as res:
        return json.load(res)


def arrived(subject: str, wait: int = 40) -> dict | None:
    for _ in range(wait):
        for m in get("/messages?limit=50")["messages"]:
            if m["Subject"] == subject:
                return get(f"/message/{m['ID']}/headers")
        time.sleep(1)
    return None


def refused(r: dict, why: str) -> bool:
    """영구 거절(5xx)이고 그 사유가 기대한 것인지. 다른 이유로 막힌 것은 통과가 아니다."""
    return r["result"] == "refused" and r.get("code", 0) >= 500 and why in r.get("text", "").lower()


def rejected_by_dmarc(r: dict) -> bool:
    """5xx 거절이고, 검사기의 그 메일 판정 기록이 DMARC 정책에 따른 거절인지."""
    if r["result"] != "refused" or r.get("code", 0) < 500:
        return False
    for _ in range(10):
        log = subprocess.run(["docker", "logs", "--since", "2m", "netlab-rspamd-1"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace")
        line = next((x for x in (log.stdout + log.stderr).splitlines()
                     if f"id: <{r['id']}>" in x and "rspamd_task_write_log" in x), None)
        if line:
            return "DMARC_POLICY_REJECT" in line and "Action set by DMARC" in line
        time.sleep(1)
    return False


def main() -> int:
    lab = load()
    addr = {h["name"]: h["addr"] for h in lab["host"]}
    tag = uuid.uuid4().hex[:6]
    checks: list[tuple[str, bool, str]] = []

    subject = f"ok-{tag}"
    r = send("aihub", addr["relay"], "587", "alert@garampower.example", STAFF, "alert@garampower.example", subject)
    headers = arrived(subject) if r["result"] == "accepted" else None
    auth = " ".join(headers.get("Authentication-Results", [])) if headers else ""
    for name in ("spf", "dkim", "dmarc"):
        checks.append((f"정상 발신 {name.upper()} 통과", f"{name}=pass" in auth, auth[:200] or json.dumps(r, ensure_ascii=False)))

    r = send("attacker", addr["mx"], "25", "ceo@garampower.example", STAFF, "ceo@garampower.example", f"spoof-{tag}")
    checks.append(("사내 도메인 사칭을 DMARC 로 거절", rejected_by_dmarc(r), json.dumps(r, ensure_ascii=False)))

    r = send("attacker", addr["mx"], "25", "x@evil.example", STAFF, "ceo@garampower.example", f"header-{tag}")
    checks.append(("머리글 발신자만 사칭 거절(DMARC 정렬)", rejected_by_dmarc(r),
                   json.dumps(r, ensure_ascii=False)))

    r = send("attacker", addr["mx"], "25", "x@evil.example", "victim@other.example", "x@evil.example", f"relay-{tag}")
    checks.append(("외부→외부 중계 거절", refused(r, "relay access denied"), json.dumps(r, ensure_ascii=False)))

    r = send("attacker", addr["relay"], "587", "x@evil.example", STAFF, "x@evil.example", f"direct-{tag}")
    checks.append(("밖에서 사내 중계에 직접 접속 불가", r["result"] == "unreachable", json.dumps(r, ensure_ascii=False)))

    fails = sum(1 for _, ok, _ in checks if not ok)
    lines = [f"{'통과' if ok else '실패'} {name} | {detail}" for name, ok, detail in checks]
    summary = f"메일 검증 {len(checks) - fails}/{len(checks)} 통과"
    write(GEN / "verify-mail.txt", "\n".join([summary, *lines]) + "\n")
    print("\n".join([summary, *lines]))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
