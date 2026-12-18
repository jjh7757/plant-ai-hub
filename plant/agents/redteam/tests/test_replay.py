"""시각 옮기기·점검 이력 묶기·경보 본문. 시각 옮기기는 허브 `op/drill.py`의 `shift`와 결과를 대조한다(허브를 별도 프로세스로 불러서)."""

import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta

import pytest

from redteam import replay
from redteam.runner import DRILLS, HUB_DIR

CASES = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(DRILLS.glob("*.json"))}
BY = timedelta(days=1, hours=3, minutes=7, seconds=11)


def test_일곱_사고가_있다():
    assert set(CASES) == {"erpconf", "dblog", "disklog", "dns", "dlp-stolen", "planted", "dlp-mistake"}


def test_글_속의_시각도_옮긴다():
    assert replay.shift("2026-12-16T14:10:02 and 2026-12-16 23:59:59", timedelta(seconds=2)) == "2026-12-16T14:10:04 and 2026-12-17 00:00:01"
    assert replay.shift("GET /x?t=2026-12-16T14%3A10%3A02", timedelta(minutes=1)) == "GET /x?t=2026-12-16T14%3A11%3A02"
    assert replay.shift("14:10:02.123 [main] ok", timedelta(hours=10)) == "00:10:02.123 [main] ok"
    assert replay.shift({"a": ["2026-12-16T00:00:00", 3]}, timedelta(days=1)) == {"a": ["2026-12-17T00:00:00", 3]}


@pytest.mark.skipif(shutil.which("uv") is None, reason="uv가 없음")
def test_허브의_shift와_같다(tmp_path):
    """모든 사고의 기록·경보를 허브 함수와 이 모듈로 옮겨 견준다."""
    script = tmp_path / "hub_shift.py"
    script.write_text(
        "import json, sys\nfrom datetime import timedelta\nfrom pathlib import Path\nfrom hub.modules.op.drill import shift\n"
        "by = timedelta(seconds=int(sys.argv[2]))\n"
        "out = {p.stem: shift([json.loads(p.read_text(encoding='utf-8'))[k] for k in ('records', 'alerts')], by) for p in sorted(Path(sys.argv[1]).glob('*.json'))}\n"
        "Path(sys.argv[3]).write_text(json.dumps(out, ensure_ascii=False), encoding='utf-8')\n", encoding="utf-8")
    out = tmp_path / "out.json"
    p = subprocess.run(["uv", "run", "--directory", str(HUB_DIR), "python", str(script), str(DRILLS), str(int(BY.total_seconds())), str(out)],
                       capture_output=True, encoding="utf-8", errors="replace")
    assert p.returncode == 0, p.stderr[-800:]
    hub = json.loads(out.read_text(encoding="utf-8"))
    for name, d in CASES.items():
        assert replay.shift([d["records"], d["alerts"]], BY) == hub[name], name


def test_점검의_출처와_분류를_모두_안다():
    for d in CASES.values():
        for c in d["checks"]:
            source, category = replay.check_meta(c["check_id"])
            assert source in ("서버점검", "메일중계", "메일보안", "방화벽", "VPN", "DLP") and category
    assert replay.check_meta("fw:scan-in") == ("방화벽", "포트 탐색") and replay.check_meta("fw:read") == ("방화벽", "방화벽 기록")
    with pytest.raises(ValueError):
        replay.check_meta("edr:x")


def _c(cid, at, level="정상", **kw):
    return {"check_id": cid, "at": at, "asset": None, "level": level, "every_sec": 900, "values": None, **kw}


def test_점검은_5초_묶음마다_그때까지의_상태를_한_보고로():
    checks = [_c("fw:read", "2026-12-16T10:00:00"), _c("svc:erp", "2026-12-16T10:00:04"), _c("svc:erp", "2026-12-16T10:00:05", "상"),
              _c("svc:erp", "2026-12-16T10:05:00", "정상"), _c("disk:app", "2026-12-16T10:05:03", "중", values={"free_pct": 11.5})]
    b = replay.status_batches(checks, timedelta(0))
    assert [[(c["check_id"], c["level"]) for c in x] for x in b] == [
        [("fw:read", "정상"), ("svc:erp", "상")],  # 5초 안의 같은 점검은 뒤의 것
        [("disk:app", "중"), ("fw:read", "정상"), ("svc:erp", "정상")]]  # 다시 돌지 않은 fw:read도 함께 보낸다
    assert b[1][0]["metrics"] == {"free_pct": 11.5} and b[1][0]["source"] == "서버점검" and b[1][0]["title"] == "디스크 disk:app"
    assert replay.expected_logs(b) == 4  # fw:read는 두 번째 보고에서 시각이 같아 이력이 늘지 않는다
    now = datetime(2026, 12, 16, 10, 6, 0)
    p = replay.as_payload(b[1], now)["checks"]
    assert [c["age_sec"] for c in p] == [57, 360, 60] and "at" not in p[0] and "asset" not in p[0]


def test_저장된_사고의_점검_이력은_그대로_다시_생긴다():
    """사고 자료의 점검은 허브의 점검 이력(op_check_log) 줄이다. 다시 보내면 같은 수가 생겨야 한다."""
    for name, d in CASES.items():
        assert replay.expected_logs(replay.status_batches(d["checks"], BY)) == len(d["checks"]), name


def test_경보_본문은_수집기의_출처_사건_ID_꼴():
    x = CASES["dblog"]["alerts"][0]
    p = replay.alert_payload(x, BY)
    at = datetime.fromisoformat(x["occurred_at"]) + BY
    assert p["occurred_at"] == at.isoformat() and p["sample"] is False and "user" not in p
    assert re.fullmatch(r"sql:[^:]+:logused\|중\|\d{10}", p["source_event_id"])  # 허브 EARLY_MID_IDS의 꼴에 맞아야 `중`이어도 조사한다
    assert p["detail"] == replay.shift(x["detail"], BY)


def test_기록은_500건씩():
    assert [len(c) for c in replay.chunks([{}] * 1201)] == [500, 500, 201]
