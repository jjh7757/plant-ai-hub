"""백업 서비스(backupd/backupd.py): 요청 파일 꼴, ack, 일정, compose 설정. 가짜 plantbackup(작은 스크립트)으로 시험한다.

    cd plant/hub/backend; uv run pytest ../../showcase/tests
"""

from __future__ import annotations

import importlib.util
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

SHOW = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("backupd", SHOW / "backupd" / "backupd.py")
bd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bd)

FAKE = """
import os, sys
open(os.environ["FAKE_LOG"], "a", encoding="utf-8").write(" ".join(sys.argv[1:]) + "|" + os.environ.get("PLANTBACKUP_LOCK_WAIT_SEC", "") + "\\n")
sys.stdout.buffer.write((os.environ.get("FAKE_OUT", "ok") + "\\n").encode("utf-8"))
sys.exit(int(os.environ.get("FAKE_RC", "0")))
"""
GOOD = "0123456789abcdef"


@pytest.fixture()
def svc(tmp_path, monkeypatch):
    fake = tmp_path / "fake_pb.py"
    fake.write_text(FAKE, encoding="utf-8")
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "calls.log"))
    for d in ("ask", "out", "data"):
        (tmp_path / d).mkdir()
    s = bd.Service([sys.executable, str(fake)], tmp_path / "ask", tmp_path / "out", tmp_path / "data",
                   clock=lambda: datetime(2027, 1, 19, 1, 0, tzinfo=bd.KST))
    s.t = tmp_path
    return s


def calls(s) -> list[str]:
    p = s.t / "calls.log"
    return p.read_text(encoding="utf-8").splitlines() if p.exists() else []


def want(s, text: str | bytes):
    (s.t / "ask" / "want").write_bytes(text if isinstance(text, bytes) else text.encode())


def ack(s) -> str | None:
    p = s.t / "out" / "ack"
    return p.read_text(encoding="utf-8") if p.exists() else None


@pytest.mark.parametrize("text", [
    f"{GOOD} log erp\n", f"{GOOD} log erp",
])
def test_정확한_꼴만_받는다(text):
    assert bd.parse_want(text.encode()) == (GOOD, "erp")


@pytest.mark.parametrize("text", [
    f"{GOOD.upper()} log erp\n",  # 대문자
    f" {GOOD} log erp\n", f"{GOOD}  log erp\n", f"{GOOD} log erp \n", f"{GOOD} log erp\r\n",  # 공백
    f"{GOOD} log pms\n", f"{GOOD} log hub\n", f"{GOOD} log erp,pms\n",  # 다른 DB
    f"{GOOD} full erp\n", f"{GOOD} diff erp\n",  # 다른 동작
    "abc log erp\n", "a" * 33 + " log erp\n",  # 짧은·긴 id
    f"{GOOD} log erp\n{GOOD} log erp\n", f"{GOOD} log erp\n\n", f"x\n{GOOD} log erp\n",  # 여러 줄
    "", "\n", "가" * 10,
])
def test_다른_꼴은_무시한다(text):
    assert bd.parse_want(text.encode()) is None


def test_긴_파일과_비ascii는_무시한다():
    assert bd.parse_want((f"{GOOD} log erp\n" + "a" * 500).encode()) is None
    assert bd.parse_want(b"\xff\xfe") is None


def test_꼴이_틀리면_백업도_ack도_없다(svc):
    for t in (f"{GOOD.upper()} log erp\n", f"{GOOD} log pms\n", "쓰레기"):
        want(svc, t)
        assert svc.poll_want() is False
    assert calls(svc) == [] and ack(svc) is None


def test_성공하면_ok를_한_줄로_쓰고_잠금은_50초(svc):
    want(svc, f"{GOOD} log erp\n")
    assert svc.poll_want() is True
    assert ack(svc) == f"{GOOD} ok\n"
    assert calls(svc) == ["log --only erp|50"]
    assert not [p for p in (svc.t / "out").iterdir() if p.name != "ack"]  # 임시 파일이 남지 않는다


def test_같은_id는_한_번만(svc):
    want(svc, f"{GOOD} log erp\n")
    assert svc.poll_want() is True
    assert svc.poll_want() is False
    want(svc, "fedcba9876543210 log erp\n")
    assert svc.poll_want() is True
    assert len(calls(svc)) == 2 and ack(svc) == "fedcba9876543210 ok\n"


def test_켜질_때_있던_want는_하지_않는다(svc):
    want(svc, f"{GOOD} log erp\n")
    svc.init_seen()
    assert svc.poll_want() is False and calls(svc) == [] and ack(svc) is None


def test_백업_실패는_fail_백업_실패(svc, monkeypatch):
    monkeypatch.setenv("FAKE_RC", "1")
    monkeypatch.setenv("FAKE_OUT", "오류: C:/비밀/경로 password=hunter2")
    want(svc, f"{GOOD} log erp\n")
    svc.poll_want()
    assert ack(svc) == f"{GOOD} fail 백업 실패\n"  # 경로·비밀값·예외 원문이 들어가지 않는다


def test_잠금_시간_초과는_fail_잠금_시간_초과(svc, monkeypatch):
    monkeypatch.setenv("FAKE_RC", "75")
    want(svc, f"{GOOD} log erp\n")
    svc.poll_want()
    assert ack(svc) == f"{GOOD} fail 잠금 시간 초과\n"


def test_보고만_실패하면_ok(svc, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_RC", "0")
    monkeypatch.setenv("FAKE_OUT", "[로그] erp: 성공\n  허브 보냄 0건, 대기열에 남김(HTTP 503)")
    want(svc, f"{GOOD} log erp\n")
    svc.poll_want()
    assert ack(svc) == f"{GOOD} ok\n"
    assert "허브 보고만 실패" in capsys.readouterr().out


def test_ack_는_원자적_교체(svc, monkeypatch):
    (svc.t / "out" / "ack").write_text("옛 답\n", encoding="utf-8")
    seen = []
    real = os.replace
    monkeypatch.setattr(bd.os, "replace", lambda a, b: (seen.append(Path(a).read_text(encoding="utf-8")), real(a, b)))
    svc.write_ack(GOOD, False, "백업 실패")
    assert seen == [f"{GOOD} fail 백업 실패\n"] and ack(svc) == seen[0]
    assert re.fullmatch(r"[0-9a-f]{8,32} (ok|fail (잠금 시간 초과|백업 실패))\n", ack(svc))


# ---- 일정 ----


def at(h, m):
    return datetime(2027, 1, 19, h, m, tzinfo=bd.KST)


def test_일정_계산():
    assert bd.due_jobs(at(1, 0), set()) == ["daily-20270119"]
    assert bd.due_jobs(at(1, 4), set()) == ["daily-20270119"]
    assert bd.due_jobs(at(1, 5), set()) == ["daily-20270119", "anchors-2027011901"]
    assert bd.due_jobs(at(2, 0), set()) == []
    assert bd.due_jobs(at(2, 5), set()) == ["anchors-2027011902"]
    assert bd.due_jobs(at(2, 30), {"anchors-2027011902"}) == ["log-202701190210"]  # 한 번 한 시(時)는 다시 하지 않는다
    assert bd.due_jobs(at(2, 30), {"anchors-2027011902", "log-202701190210"}) == []
    assert bd.due_jobs(at(1, 30), {"daily-20270119"}) == ["anchors-2027011901", "log-202701190110"]


def test_정기_로그_백업은_10분과_40분_칸():
    done = {"anchors-2027011903"}
    assert bd.due_jobs(at(3, 9), done) == []  # 10분 전에는 없다
    assert bd.due_jobs(at(3, 10), done) == ["log-202701190310"]
    assert bd.due_jobs(at(3, 39), done) == ["log-202701190310"]
    assert bd.due_jobs(at(3, 40), done | {"log-202701190310"}) == ["log-202701190340"]
    assert bd.due_jobs(at(3, 59), done | {"log-202701190340"}) == []
    # 늦게 켜져 45분이면 놓친 10분 칸을 되살리지 않고 40분 칸 하나만
    assert bd.due_jobs(at(3, 45), done) == ["log-202701190340"]
    assert bd.log_slot_key(at(3, 5)) is None and bd.log_slot_key(at(23, 59)) == "log-202701192340"


def test_정기_로그는_한_칸에_한_번만_잠금_5초(svc):
    svc.clock = lambda: at(3, 12)
    svc.fired.add("anchors-2027011903")
    svc.tick()
    svc.tick()
    assert calls(svc) == ["log|5"]
    svc.clock = lambda: at(3, 41)
    svc.tick()
    assert calls(svc) == ["log|5", "log|5"]


def test_정기_로그가_잠금_시간_초과면_건너뛰고_다음_칸에_한다(svc, monkeypatch, capsys):
    svc.fired.add("anchors-2027011903")
    svc.clock = lambda: at(3, 12)
    monkeypatch.setenv("FAKE_RC", "75")
    svc.tick()
    svc.tick()  # 같은 칸을 다시 시도하지 않는다
    assert calls(svc) == ["log|5"] and "잠금 시간 초과로 건너뜀" in capsys.readouterr().out
    monkeypatch.setenv("FAKE_RC", "0")
    svc.clock = lambda: at(3, 40)
    svc.tick()
    assert calls(svc) == ["log|5", "log|5"]


def test_정기_로그의_다른_실패는_로그에_남는다(svc, monkeypatch, capsys):
    svc.fired.add("anchors-2027011903")
    svc.clock = lambda: at(3, 12)
    monkeypatch.setenv("FAKE_RC", "1")
    svc.tick()
    assert "정기 로그 백업 실패: 종료 코드 1" in capsys.readouterr().out


def test_체인의_로그가_그_칸의_정기_로그를_대신한다(svc):
    svc.clock = lambda: at(1, 12)  # 체인이 01:00에 시작해 01:12까지 걸렸다고 치고 체인 로그 시점을 01:12로
    svc.fired |= {"anchors-2027011901", "daily-20270119"}
    svc.run_daily()
    assert "log-202701190110" in svc.fired
    n = len(calls(svc))
    svc.tick()
    assert len(calls(svc)) == n  # 01:10 칸의 정기 로그는 다시 하지 않는다
    svc.clock = lambda: at(1, 40)
    svc.tick()
    assert calls(svc)[-1] == "log|5"
    assert bd.due_jobs(datetime(2027, 1, 20, 1, 0, tzinfo=bd.KST), {"daily-20270119"}) == ["daily-20270120"]


def test_매일_체인_순서와_전체_실패시_로그_건너뜀(svc, monkeypatch):
    svc.run_daily()
    assert [c.split("|")[0] for c in calls(svc)] == ["full", "log", "files", "prune --days 14"]
    (svc.t / "calls.log").unlink()
    monkeypatch.setenv("FAKE_RC", "1")
    svc.run_daily()
    assert [c.split("|")[0] for c in calls(svc)] == ["full", "files", "prune --days 14"]


def test_tick은_그_시각의_작업을_한_번씩만(svc):
    svc.clock = lambda: at(1, 6)
    svc.tick()
    svc.tick()
    assert [c.split("|")[0] for c in calls(svc)] == ["full", "log", "files", "prune --days 14", "anchors"]  # 01:06: 로그 칸 전


def test_켜질_때_전체가_오래됐으면_체인을_돈다(svc):
    svc.startup_catchup()  # 목록 없음
    assert [c.split("|")[0] for c in calls(svc)][:1] == ["full"]


def test_켜질_때_전체가_신선하면_하지_않는다(svc):
    m = svc.t / "data" / "store" / "mssql" / "manifests"
    m.mkdir(parents=True)
    f = m / "erp-전체-20270119T010000-ab12.json"
    f.write_text("{}")
    svc.startup_catchup()
    assert calls(svc) == []
    old = time.time() - 30 * 3600
    os.utime(f, (old, old))
    svc.startup_catchup()
    assert calls(svc)[0].startswith("full")


def test_재시드_표시가_있으면_목록이_신선해도_체인을_돌고_표시를_지운다(svc):
    m = svc.t / "data" / "store" / "mssql" / "manifests"
    m.mkdir(parents=True)
    (m / "erp-전체-20270119T005000-ab12.json").write_text("{}")  # 시드가 방금 만든 전체(기록은 시나리오 시각)
    mark = svc.t / "data" / bd.RESEED_MARK
    mark.write_text("2026-12-20T17:16:00+09:00\n")
    svc.startup_catchup()
    assert [c.split("|")[0] for c in calls(svc)] == ["full", "log", "files", "prune --days 14"]
    assert not mark.exists()
    assert "daily-20270119" in svc.fired  # 같은 날 01:00 칸은 이 체인이 채운 것으로 친다
    svc.tick()  # 01:00: 매일 체인을 다시 하지 않는다
    assert len(calls(svc)) == 4
    svc.startup_catchup()  # 표시가 지워졌으므로 다시 켜져도 목록 나이로만 본다(신선해서 하지 않는다)
    assert len(calls(svc)) == 4


def test_체인_도중_멈추면_재시드_표시를_남긴다(svc, monkeypatch):
    mark = svc.t / "data" / bd.RESEED_MARK
    mark.write_text("x\n")
    real = svc.run_pb

    def stop_after(args, *a, **k):
        r = real(args, *a, **k)
        svc.stop.set()  # 전체 백업 중 SIGTERM
        return r

    monkeypatch.setattr(svc, "run_pb", stop_after)
    svc.startup_catchup()
    assert [c.split("|")[0] for c in calls(svc)] == ["full"]
    assert mark.exists()


# ---- compose·reseed 글 ----

COMPOSE = (SHOW / "docker-compose.yml").read_text(encoding="utf-8")


def _backup_block() -> str:
    return re.split(r"^  backup:\s*$", COMPOSE, flags=re.M)[1].split("\n  # ----", 1)[0]


def test_compose_backup은_비root_권한_없음_부탁은_읽기_전용():
    b = _backup_block()
    assert 'user: "10500:10500"' in b and 'group_add: ["10001"]' in b
    assert "<<: *app" in b  # cap_drop ALL·no-new-privileges·읽기 전용 루트·restart를 x-app에서 받는다
    head = COMPOSE.split("\nservices:\n", 1)[0]
    app = head.split("x-app: &app", 1)[1].split("\nx-env-common", 1)[0]
    assert "cap_drop: [ALL]" in app and "no-new-privileges:true" in app and "read_only: true" in app and "restart: unless-stopped" in app
    assert "backup-ask:/run/backup-ask:ro" in b and "backup-out:/run/backup-out\n" in b + "\n"
    assert "cap_add" not in b and "privileged" not in b and "mem_limit:" in b
    assert re.search(r"^  backup-ask:\s*$", COMPOSE, re.M) and re.search(r"^  backup-out:\s*$", COMPOSE, re.M)
    for secret in ("PLANTBACKUP_ENC_KEY", "PLANTBACKUP_MSSQL_PASSWORD", "PLANTBACKUP_DEMO_TODAY: ${SHOWCASE_TODAY:-2026-12-19}"):
        assert secret in b
    assert "PLANTBACKUP_RT_" not in b and "docker.sock" not in b


def test_조치_서버에는_백업_비밀이_없다():
    r = re.split(r"^  respond:\s*$", COMPOSE, flags=re.M)[1].split("\n  # ----", 1)[0].split("\n  lab-relay:", 1)[0]
    assert "PLANTBACKUP" not in r and "backup-data" not in r and "mssql-backup" not in r


def test_reseed는_시드_동안_backup을_멈춘다():
    t = (SHOW / "server" / "reseed.sh").read_text(encoding="utf-8")
    apps = re.search(r"^APPS=\((.*)\)", t, re.M).group(1).split()
    assert "backup" in apps
