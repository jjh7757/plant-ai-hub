"""재시드 뒤 허브 예약 작업 따라잡기(boot/catch_up_jobs.py)와 그 순서(server/reseed.sh). 허브 가상 환경에서 돈다:

    cd plant/hub/backend; uv run pytest ../../showcase/tests

허브 시험처럼 SQLite 메모리 DB에 허브 seed를 넣되, 시드 시각을 시나리오 날짜로 두고 "실제 지금"을 그 며칠 뒤로 고정해
재시드 뒤 첫 감시가 볼 상태를 만든다.
"""

from __future__ import annotations

import importlib.util
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest

pytest.importorskip("hub")

from sqlalchemy import select  # noqa: E402

from plant_common import clock, codes  # noqa: E402
from plant_common.db import Database  # noqa: E402
from plant_common.mail import LogMailer, set_mailer  # noqa: E402

from hub.config import Settings  # noqa: E402
from hub.db import Base  # noqa: E402
from hub.main import create_app  # noqa: E402
from hub.modules.op import watch  # noqa: E402
from hub.modules.sy.models import SyJob, SyJobRun  # noqa: E402
from hub.seed import run_all  # noqa: E402

SHOW = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("catch_up_jobs", SHOW / "boot" / "catch_up_jobs.py")
cu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cu)

SEEDED = datetime(2026, 12, 18, 16, 0)  # 시드가 허브를 reset한 시나리오 시각
INTERVAL = {"OP.ALERT.NOTIFY", "OP.ALERT.INVESTIGATE", "OP.RECORD.PURGE", "RT.PREREAD", "AP.EXPIRE", "AP.NOTIFY", "AU.ANCHOR"}


@pytest.fixture()
def db():
    database = Database("sqlite://")
    create_app(Settings(database_url="sqlite://", secret_key="t", enc_key="t-enc", admin_password="Hub!Admin2026",
                        secure_cookie=False, mail_log=""), database)
    set_mailer(LogMailer())
    Base.metadata.create_all(database.engine)
    clock.set_frozen(SEEDED)
    with database.session() as s:
        run_all(s)
    codes.invalidate()
    watch.set_override(None)
    yield database.session
    clock.set_frozen(None)
    database.dispose()


def picked(db, now: datetime) -> list[str]:
    with db() as s:
        return [j.task_name for j in cu.plan(s, now)]


def late_jobs(db, at: datetime) -> set[str]:
    with db() as s:
        return {f.check_id.split("hub:job:")[1] for f in watch.job_findings(s, at, watch.current()) if f.bad}


def test_시드_다음_날_재시드는_간격_작업만_고르고_매일_작업은_두다(db):
    now = SEEDED + timedelta(days=1, hours=1)  # 12-19 17:00(실제)
    got = picked(db, now)
    assert "OP.RECORD.PURGE" in got  # 2026-12-20 로컬 재시드의 경보(만든 때부터 185분)
    assert INTERVAL <= set(got) and "OP.WATCH" not in got
    assert not {"OPS.MORNING", "OP.ACCOUNTS", "OP.RECON", "SY.EMP.SYNC", "OP.CHECK.PURGE"} & set(got)  # 72시간 5분 안에 제 시각에 돈다
    assert got.index("OP.RECORD.PURGE") < len([t for t in got if t in INTERVAL])  # 간격 작업이 먼저


def test_며칠_뒤_재시드는_매일_작업도_예정_시각_순서로_고른다(db):
    now = SEEDED + timedelta(days=4)  # 12-22 16:00: 만든 때부터 96시간
    got = picked(db, now)
    daily = [t for t in got if t not in INTERVAL]
    assert {"SY.EMP.SYNC", "OP.ACCOUNTS", "OP.RECON", "OPS.MORNING", "AU.VERIFY", "OP.CHECK.PURGE"} <= set(daily)
    assert daily.index("SY.EMP.SYNC") < daily.index("OP.ACCOUNTS") < daily.index("OP.RECON") < daily.index("OPS.MORNING")


def test_다음_예정_실행_전에_늦음이_되는_작업만_고른다(db):
    # 만든 때 + 72시간 5분이 지나기 전이라도, 다음 예정 시각(다음 날 05:30 등)보다 먼저 넘으면 고른다
    now = SEEDED + timedelta(days=2, hours=18)  # 12-21 10:00: 만든 때부터 66시간이라 지금은 늦지 않다
    assert not {"OP.ACCOUNTS", "SY.EMP.SYNC"} & late_jobs(db, now)
    got = picked(db, now)  # 다음 예정(12-22 05:30·06:30)은 85~87시간 → 그 전에 늦음이 된다
    assert "OP.ACCOUNTS" in got and "SY.EMP.SYNC" in got
    now = SEEDED + timedelta(hours=20)  # 12-19 12:00: 다음 날 예정이 72시간 안이다
    assert "OP.ACCOUNTS" not in picked(db, now)


def test_고른_작업을_돌리면_첫_감시가_늦음을_내지_않는다(db):
    now = SEEDED + timedelta(days=4)
    clock.set_frozen(now)
    with db() as s:
        jobs = [(j.job_seq, j.task_name, j.job_name) for j in cu.plan(s, now)]
    assert late_jobs(db, now + timedelta(minutes=5))  # 그대로 두면 첫 감시(작업자가 뜨고 5분 뒤)가 늦음을 낸다
    # 처리 하나를 실제로 돌려 본다(수동 실행, 실행 기록이 실제 시각으로 남는다). 나머지는 같은 길이라 정상 실행 줄로 대신한다
    one = [x for x in jobs if x[1] == "OP.RECORD.PURGE"]
    res = cu.run_picked(db, one)
    assert res[0][0] == "OP.RECORD.PURGE" and res[0][1] == "성공"
    with db() as s:
        r = s.scalars(select(SyJobRun).join(SyJob, SyJob.job_seq == SyJobRun.job_seq).where(SyJob.task_name == "OP.RECORD.PURGE")).one()
        assert r.run_kind == "수동" and r.ended_at == now
        j = s.get(SyJob, r.job_seq)
        assert j.next_run_at is None  # 수동 실행은 예정 시각을 바꾸지 않는다(작업자가 처음 돌 때 잡는다)
        for seq, task, _ in jobs:
            if task != "OP.RECORD.PURGE":
                s.add(SyJobRun(job_seq=seq, run_kind="수동", started_at=now, ended_at=now, hub_result="성공"))
    assert late_jobs(db, now + timedelta(minutes=5)) == set()
    with db() as s:
        assert [c for c in cu.preview(s, now + timedelta(minutes=5)) if c.startswith("hub:job:")] == []


def test_수집기_보고가_실제_시각으로_들어올_때까지_기다린다(db):
    from hub.modules.op.models import OpCheckReport

    now = SEEDED + timedelta(days=1, hours=2)
    clock.set_frozen(now)
    with db() as s:
        s.add(OpCheckReport(account_id="ops-to-hub", received_at=SEEDED + timedelta(days=1), checks=10))  # 시드 끝의 보고(시나리오 시각)
    slept = []

    def fake_sleep(sec):  # 두 번째로 볼 때 상시 수집기의 보고가 들어온다
        slept.append(sec)
        with db() as s:
            s.get(OpCheckReport, "ops-to-hub").received_at = now

    assert cu.wait_collectors(db, 60, sleep=fake_sleep) == []
    assert len(slept) == 1
    with db() as s:
        s.get(OpCheckReport, "ops-to-hub").received_at = SEEDED
    assert cu.wait_collectors(db, 0, sleep=fake_sleep) == ["hub:collector:ops-to-hub"]  # 시간이 다 되면 끊긴 계정을 돌려준다


def test_감시_판정_함수를_그대로_쓴다():
    text = (SHOW / "boot" / "catch_up_jobs.py").read_text(encoding="utf-8")
    assert "watch.job_findings(s, at, c)" in text and "job_late_factor" not in text  # 늦음 기준을 베끼지 않는다
    assert "run_job(seq, manual_by=0)" in text  # hub job run과 같은 수동 실행


# ---- reseed.sh 순서 ----

RESEED = (SHOW / "server" / "reseed.sh").read_text(encoding="utf-8")


def test_재시드는_작업자를_빼고_띄워_체인과_따라잡기_뒤에_작업자를_띄운다():
    step5 = RESEED.split('echo "== 5.', 1)[1]
    a = step5.index("up -d --remove-orphans --scale hub-worker=0")
    b = step5.index(".reseed-chain")
    c = step5.index("boot/catch_up_jobs.py")
    d = step5.index('"${C[@]}" up -d --remove-orphans  #')
    e = step5.index("server/health.sh")
    assert a < b < c < d < e
    assert "--scale" not in step5[d:e]  # 마지막 up은 작업자까지 띄운다


def test_재시드_표시는_세_곳이_같은_이름이다():
    seed = (SHOW / "seed" / "seed.py").read_text(encoding="utf-8")
    bd = (SHOW / "backupd" / "backupd.py").read_text(encoding="utf-8")
    assert 'RESEED_MARK = ".reseed-chain"' in bd
    assert 'BACKUP_DATA / ".reseed-chain"' in seed and re.search(r'^BACKUP_DATA = Path\("/var/lib/plant/backup"\)', seed, re.M)
    assert "MARK=/var/lib/plant/backup/.reseed-chain" in RESEED
    # 시드는 끝날 때(성공·실패 모두) 표시를 남긴다
    fin = seed.split("    finally:\n        for name in list(D.PROCS):", 1)[1].split("\n    # ", 1)[0]
    assert "mark_reseed_chain()" in fin
