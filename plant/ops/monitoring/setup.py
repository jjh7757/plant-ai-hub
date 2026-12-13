"""Grafana를 띄우기 전에 한 번: 공개 대시보드를 받고 관리자 비밀번호를 만든다.

    python setup.py

- 대시보드는 저장소에 넣지 않고 grafana.com에서 정해 둔 판을 받아 SHA-256을 대조한다(`.generated/dashboards/`).
- Windows용은 windows_exporter가 지표 이름을 바꾸기 전에 만든 것이라, 바뀐 이름만 고친다. 배치와 모양은 그대로다.
- 비밀번호는 `.secrets/grafana_admin`에 만든다. 이미 있으면 그대로 둔다.
"""

from __future__ import annotations

import hashlib
import secrets
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
URL = "https://grafana.com/api/dashboards/{}/revisions/{}/download"

# 번호, 판, SHA-256, 고칠 이름(windows_exporter 0.32에서 확인)
BOARDS = {
    "linux": (1860, 46, "e58ddc5dc535d4c901f94da9648bc3e3d5ae7b6f78e98e185bce8b289961cea3", {}),
    "windows": (16523, 5, "e5e462532d4df8e6d720012e1b58cbd2958ea936ff06239f02a6bf3fea9aee18", {
        "windows_cpu_time_total": "windows_cpu_time_seconds_total",
        "windows_process_cpu_time_total": "windows_process_cpu_time_seconds_total",
        "windows_cpu_core_frequency_mhz": "windows_cpu_core_frequency_hertz",
        "windows_os_physical_memory_free_bytes": "windows_memory_physical_free_bytes",
        "windows_os_virtual_memory_bytes": "windows_memory_commit_limit_bytes",
        "windows_os_virtual_memory_free_bytes{job=~\\\"$job\\\",instance=~\\\"$instance\\\"}":
            "windows_memory_commit_limit_bytes{job=~\\\"$job\\\",instance=~\\\"$instance\\\"}"
            " - windows_memory_committed_bytes{job=~\\\"$job\\\",instance=~\\\"$instance\\\"}",
    }),
}


def boards() -> None:
    out = ROOT / ".generated" / "dashboards"
    out.mkdir(parents=True, exist_ok=True)
    for name, (num, rev, want, renames) in BOARDS.items():
        body = urllib.request.urlopen(URL.format(num, rev), timeout=60).read()
        got = hashlib.sha256(body).hexdigest()
        if got != want:
            raise SystemExit(f"{name}: 받은 파일이 정해 둔 것과 다릅니다({got})")
        text = body.decode("utf-8").replace("${DS_PROMETHEUS}", "prometheus")
        for old, new in renames.items():
            if old not in text:
                raise SystemExit(f"{name}: 고칠 곳이 없습니다: {old}")
            text = text.replace(old, new)
        (out / f"{name}.json").write_text(text, encoding="utf-8", newline="\n")
        print(f"{name}: grafana.com {num}번 {rev}판")


def password() -> None:
    f = ROOT / ".secrets" / "grafana_admin"
    if not f.exists():
        f.parent.mkdir(exist_ok=True)
        f.write_text(secrets.token_urlsafe(18), encoding="utf-8")
    print(f"관리자 비밀번호: {f.relative_to(ROOT).as_posix()} (사용자 이름은 admin)")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    boards()
    password()
