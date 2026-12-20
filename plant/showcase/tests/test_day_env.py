"""시연 날짜: 상시 서비스는 SHOWCASE_TODAY(day.env, `날@같은 날` = 옮기는 폭 0이라 실제 날짜), 시드만 SHOWCASE_DAY. compose를 부르는 모든 곳이 day.env를 넘긴다.

    cd plant/hub/backend; uv run pytest ../../showcase/tests
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

SHOW = Path(__file__).resolve().parents[1]
COMPOSE = (SHOW / "docker-compose.yml").read_text(encoding="utf-8")
SERVER = SHOW / "server"


def _services() -> dict[str, str]:
    """서비스 이름 → 그 서비스 블록 글(들여쓰기 2칸 이름 기준)."""
    body = COMPOSE.split("\nservices:\n", 1)[1]
    parts = re.split(r"^  ([a-z][\w-]*):\s*$", body, flags=re.M)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def test_상시_서비스는_모두_SHOWCASE_TODAY를_쓴다():
    svc = _services()
    having = {n for n, b in svc.items() if "_DEMO_TODAY:" in b}
    assert {"erp", "erp-worker", "pms", "pms-worker", "mes", "mes-worker", "gw", "gw-worker", "hub", "hub-worker", "hub-executor",
            "ops-morning", "helpdesk", "incident", "collector"} <= having or len(having) >= 10
    for n in having:
        for line in re.findall(r"_DEMO_TODAY: .*", svc[n]):
            assert line.endswith("${SHOWCASE_TODAY:-2026-12-19}"), (n, line)
    assert "_DEMO_TODAY: ${SHOWCASE_DAY" not in COMPOSE


def test_시드는_SHOWCASE_DAY_그대로():
    svc = _services()
    assert "SHOWCASE_DAY: ${SHOWCASE_DAY:-2026-12-19}" in svc["seeder"]
    assert "SHOWCASE_TODAY" not in svc["seeder"]


def test_compose를_부르는_스크립트는_모두_day_env를_넘긴다():
    for f in SERVER.glob("*.sh"):
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith(("#", "echo")) or "docker compose" not in line:
                continue
            assert f.name in ("dayenv.sh", "plant-showcase.sh"), f"{f.name}:{i} docker compose를 직접 부른다(set_compose를 쓴다)"
            if f.name == "plant-showcase.sh":
                assert "DAYARGS" in line or "--env-file" not in line, f"{f.name}:{i}"
    for f in ("deploy.sh", "reseed.sh", "health.sh", "llm.sh"):
        assert "set_compose" in (SERVER / f).read_text(encoding="utf-8"), f
    wf = (SHOW.parents[1] / ".github" / "workflows" / "showcase.yml").read_text(encoding="utf-8")
    assert "docker compose" not in wf  # 워크플로는 서버 명령(plant-showcase·llm.sh)만 부른다


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash 없음")
def test_day_env_쓰기와_compose_명령(tmp_path):
    runtime = tmp_path / "runtime.env"
    runtime.write_text("SHOWCASE_DOMAIN=x\n", encoding="utf-8")
    script = f"""
set -euo pipefail
BASE={tmp_path.as_posix()}
. {(SERVER / 'dayenv.sh').as_posix()}
set_compose r s; echo "A: ${{C[*]}}"
write_day_env {runtime.as_posix()} 2026-12-16
cat "$DAY_ENV"
set_compose r s; echo "B: ${{C[*]}}"
echo "SHOWCASE_DAY=2027-02-01" >> {runtime.as_posix()}
write_day_env {runtime.as_posix()} 2026-12-20
tail -1 "$DAY_ENV"
"""
    f = tmp_path / "t.sh"
    f.write_text(script, encoding="utf-8", newline="\n")
    out = subprocess.run(["bash", f.as_posix()], capture_output=True, text=True, encoding="utf-8", check=True).stdout
    assert "A: docker compose --env-file r --env-file s\n" in out
    assert "SHOWCASE_TODAY=2026-12-16@2026-12-16" in out  # 옮기는 폭 0: 상시 앱은 실제 날짜로 돈다
    assert f"B: docker compose --env-file r --env-file s --env-file {tmp_path.as_posix()}/day.env" in out
    assert out.rstrip().endswith("SHOWCASE_TODAY=2026-12-20@2026-12-20")  # 시드의 SHOWCASE_DAY는 상시 앱 날짜에 쓰지 않는다


def test_day_env의_폭은_0이다():
    """day.env 값을 공용 시계 규칙으로 읽으면 옮기는 폭이 0이다(재시드한 날이 언제든)."""
    import sys
    from datetime import date

    sys.path.insert(0, str(SHOW.parents[0] / "common"))
    from plant_common.clock import demo_offset

    for d in ("2026-12-19", "2027-03-02"):
        assert demo_offset(f"{d}@{d}", date(2030, 1, 1)).days == 0


def test_시드가_아침_점검을_폭_0으로_띄운다():
    """시드 중 아침 점검 글이 시나리오 날짜 그대로 써지게(실제 날짜로 바꿔 쓰지 않게) `날@같은 날`을 준다."""
    seed = (SHOW / "seed" / "seed.py").read_text(encoding="utf-8")
    assert 'OPS_MORNING_DEMO_TODAY=f"{D.DAY}@{D.DAY}"' in seed
    live = (SHOW.parent / "tools" / "live_ai_demo.py").read_text(encoding="utf-8")
    assert 'OPS_MORNING_DEMO_TODAY={DAY}@{DAY}' in live
