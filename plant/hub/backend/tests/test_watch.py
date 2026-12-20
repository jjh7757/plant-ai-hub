"""허브 감시 `OP.WATCH`(AI 22): 수집기 침묵·허브 예약 작업 미실행·백업 실패를 허브가 스스로 판정해 경보로 만든다.
상태가 바뀔 때만 만들고, 상 경보라 IT-OPS에게 바로 가며, 조사 건은 열지 않는다."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.jobs import run_job
from plant_common.mail import mailer

from hub.modules.op import services as op
from hub.modules.op import watch
from hub.modules.op.models import OpAlert, OpBackupRun, OpCheckReport
from hub.modules.op.monitor import SILENT_MIN, is_silent
from hub.modules.sy.models import SyJob, SyJobRun

from .test_alert_notify import add
from .test_investigate import agent, go, itops  # noqa: F401  (픽스처)

MIN = timedelta(minutes=1)
TARGETS = ("erp", "pms", "mes", "gw", "hub")


@pytest.fixture(autouse=True)
def _no_override():
    watch.set_override(None)
    yield
    watch.set_override(None)


def report(db, account="ops-to-hub", ago=timedelta(0)):
    with db() as s:
        row = s.get(OpCheckReport, account)
        at = clock.now() - ago
        if row is None:
            s.add(OpCheckReport(account_id=account, received_at=at, checks=3))
        else:
            row.received_at = at


def backup(db, kind, target, result="성공", ago=timedelta(hours=1)):
    with db() as s:
        n, at = s.query(OpBackupRun).count(), clock.now() - ago
        s.add(OpBackupRun(run_id=f"w{n}", kind=code("1042", kind, session=s), target=target, started_at=at, ended_at=at,
                          result=code("1028", result, session=s), received_at=at))


def all_backups(db):
    for t in TARGETS:
        backup(db, "전체", t)
    backup(db, "복구시험", "erp")


def run(db, only=None):
    """한 번 본다. 만든 경보를 (점검 ID, 단계, 심각도) 목록으로 돌려준다(only: 점검 ID 앞부분)."""
    clock.set_frozen(clock.now() + timedelta(seconds=1))  # 실제로는 5분 간격이라 출처 사건 ID(시각 초)가 겹치지 않는다. 시험에서는 한 걸음씩 옮긴다
    with db() as s:
        before = {a.alert_seq for a in s.scalars(select(OpAlert))}
        watch.run(s)
    with db() as s:
        rows = [a for a in s.scalars(select(OpAlert).order_by(OpAlert.alert_seq)) if a.alert_seq not in before]
        return [(a.source_event_id.rsplit("|", 2)[0], a.source_event_id.rsplit("|", 2)[1], code_name(a.severity))
                for a in rows if not only or a.source_event_id.startswith(only)]


def mine(db, prefix):
    with db() as s:
        return list(s.scalars(select(OpAlert).where(OpAlert.source_event_id.startswith(prefix)).order_by(OpAlert.alert_seq)))


# ---------------------------------------------------------------- 수집기 침묵
def test_수집기_침묵_판정은_화면과_같은_함수다():
    t = clock.now()
    assert not is_silent(t - (SILENT_MIN * 60 - 1) * timedelta(seconds=1), t) and is_silent(t - SILENT_MIN * MIN, t)


def test_수집기가_끊기면_상_한_건_돌아오면_정보_한_건(db, itops):  # noqa: F811
    report(db, ago=5 * MIN)
    assert run(db, "hub:collector") == []  # 5분: 정상
    report(db, ago=20 * MIN)
    assert run(db, "hub:collector") == [("hub:collector:ops-to-hub", "상", "상")]
    assert run(db, "hub:collector") == [] and run(db, "hub:collector") == []  # 5분마다 다시 만들지 않는다
    report(db, ago=timedelta(0))
    assert run(db, "hub:collector") == [("hub:collector:ops-to-hub", "정상", "정보")]
    assert run(db, "hub:collector") == []
    report(db, ago=30 * MIN)  # 다시 끊기면 새 경보
    assert run(db, "hub:collector") == [("hub:collector:ops-to-hub", "상", "상")]
    a = mine(db, "hub:collector")
    assert [x.sample for x in a] == [False] * 3 and a[0].category == "허브 감시" and "20분째" in a[0].title
    assert json.loads(a[1].metrics)["level"] == "정상" and "(복구)" in a[1].title
    assert len(a[0].source_event_id) <= 100 and a[0].source_event_id.count("|") == 2


def test_보고가_한_번도_없으면_아무것도_만들지_않는다(db, itops):  # noqa: F811
    assert run(db, "hub:collector") == []


def test_상_경보라서_IT_OPS에게_바로_가고_조사_건은_열지_않는다(app, db, agent, itops):  # noqa: F811
    report(db, ago=40 * MIN)
    assert run(db, "hub:collector")
    with db() as s:
        r = op.notify_high(s)
    assert r["new"] == 1 and r["mailed"] == 1 and "수집기" in mailer().sent[-1].subject  # R1과 같은 길
    with db() as s:
        for a in s.scalars(select(OpAlert)):
            a.received_at = clock.now() - 2 * MIN  # 수집기가 이어 보내는 동안 기다리는 시간을 지난 것으로
    add(db, ago=2 * MIN)  # 사람이 조사해야 하는 보통의 상 경보
    r = go(app)
    assert r["opened"] == 1 and len(agent.calls) == 1 and agent.calls[0][1]["alert_seqs"] == [2]  # 허브 감시 경보(1번)는 빠진다
    assert go(app)["opened"] == 0


def test_허브_감시_경보만_있으면_조사_건을_열지_않는다(app, db, agent, itops):  # noqa: F811
    report(db, ago=40 * MIN)
    run(db, "hub:collector")
    with db() as s:
        s.scalars(select(OpAlert)).first().received_at = clock.now() - 5 * MIN
    assert go(app)["opened"] == 0 and not agent.calls


# ---------------------------------------------------------------- 허브 예약 작업
def test_작업이_제때_돌지_않으면_한_번_알리고_돌면_복구한다(db, itops):  # noqa: F811
    soon = clock.now() + timedelta(hours=2)
    with clock.freeze(soon):
        got = run(db, "hub:job:")
    names = {c.split("hub:job:")[1] for c, _, _ in got}
    assert {"OP.ALERT.NOTIFY", "OP.ALERT.INVESTIGATE"} <= names and "OP.WATCH" not in names  # 1분 간격 작업은 두 시간이면 늦다. 감시 작업 자신은 보지 않는다
    assert "OP.CHECK.PURGE" not in names  # 매일 작업은 두 시간으로는 늦지 않다
    assert all(level == "상" and sev == "상" for _, level, sev in got)
    with clock.freeze(soon + 5 * MIN):
        assert run(db, "hub:job:") == []  # 같은 이상은 다시 알리지 않는다
    with db() as s:  # 정상 실행
        j = s.scalars(select(SyJob).where(SyJob.task_name == "OP.ALERT.NOTIFY")).one()
        s.add(SyJobRun(job_seq=j.job_seq, started_at=soon, ended_at=soon, hub_result="성공"))
    with clock.freeze(soon + 6 * MIN):
        got = run(db, "hub:job:")
    assert got == [("hub:job:OP.ALERT.NOTIFY", "정상", "정보")]


def test_실패만_한_작업도_늦은_것이고_꺼_둔_작업은_보지_않는다(db, itops):  # noqa: F811
    soon = clock.now() + timedelta(hours=2)
    with db() as s:
        a = s.scalars(select(SyJob).where(SyJob.task_name == "OP.ALERT.INVESTIGATE")).one()
        b = s.scalars(select(SyJob).where(SyJob.task_name == "OP.ALERT.NOTIFY")).one()
        s.add(SyJobRun(job_seq=a.job_seq, started_at=soon, ended_at=soon, hub_result="실패"))  # 돌았지만 정상 실행이 아니다
        b.use_yn = False
    with clock.freeze(soon + MIN):
        names = {c for c, _, _ in run(db, "hub:job:")}
    assert "hub:job:OP.ALERT.INVESTIGATE" in names and "hub:job:OP.ALERT.NOTIFY" not in names


def test_경고로_끝난_실행과_도는_중인_작업은_늦은_것이_아니다(db, itops):  # noqa: F811
    soon = clock.now() + timedelta(hours=2)
    with db() as s:
        a = s.scalars(select(SyJob).where(SyJob.task_name == "OP.ALERT.INVESTIGATE")).one()
        b = s.scalars(select(SyJob).where(SyJob.task_name == "OP.ALERT.NOTIFY")).one()
        s.add(SyJobRun(job_seq=a.job_seq, started_at=soon, ended_at=soon, hub_result="경고"))
        b.locked_until = soon + timedelta(minutes=20)
    with clock.freeze(soon + MIN):
        names = {c for c, _, _ in run(db, "hub:job:")}
    assert not names & {"hub:job:OP.ALERT.INVESTIGATE", "hub:job:OP.ALERT.NOTIFY"}


def test_꺼_둔_작업이_이상으로_남아_있으면_이상이_풀린_것으로_본다(db, itops):  # noqa: F811
    soon = clock.now() + timedelta(hours=2)
    with clock.freeze(soon):
        assert ("hub:job:OP.ALERT.NOTIFY", "상", "상") in run(db, "hub:job:")
    with db() as s:
        s.scalars(select(SyJob).where(SyJob.task_name == "OP.ALERT.NOTIFY")).one().use_yn = False
    with clock.freeze(soon + 5 * MIN):
        assert ("hub:job:OP.ALERT.NOTIFY", "정상", "정보") in run(db, "hub:job:")


# ---------------------------------------------------------------- 백업
def test_백업이_없거나_실패하면_알리고_다음에_성공하면_복구한다(db, itops):  # noqa: F811
    assert run(db, "hub:backup") == []  # 백업 보고가 한 번도 없으면 기준이 없다(화면은 점검 없음)
    all_backups(db)
    assert run(db, "hub:backup") == []  # 모두 정상
    backup(db, "로그", "pms", "실패", 30 * MIN)
    assert run(db, "hub:backup") == [("hub:backup:pms:로그", "상", "상")]
    assert run(db, "hub:backup") == []
    backup(db, "로그", "pms", "성공", 10 * MIN)
    assert run(db, "hub:backup") == [("hub:backup:pms:로그", "정상", "정보")]
    assert run(db, "hub:backup") == []


def test_전체_백업_24시간_초과는_대상마다_알린다(db, itops):  # noqa: F811
    all_backups(db)
    with clock.freeze(clock.now() + timedelta(hours=25)):
        got = run(db, "hub:backup")
    assert sorted(c for c, _, _ in got) == sorted(f"hub:backup:{t}:full" for t in TARGETS) and {s for _, _, s in got} == {"상"}
    a = mine(db, "hub:backup:erp:full")[0]
    assert "24시간 초과" in a.title and a.asset == "erp"
    with clock.freeze(clock.now() + timedelta(hours=26)):
        assert run(db, "hub:backup") == []


def test_복구_시험_실패는_알리지만_오래된_것은_알리지_않는다(db, itops):  # noqa: F811
    for t in TARGETS:
        backup(db, "전체", t)
    assert run(db, "hub:backup") == []  # 복구 시험 미실시(중)는 경보가 아니다
    backup(db, "복구시험", "erp", "실패", 5 * MIN)
    assert run(db, "hub:backup") == [("hub:backup:restore", "상", "상")]


# ---------------------------------------------------------------- 설정과 작업 등록
def test_꺼_두면_아무것도_만들지_않는다(db, itops):  # noqa: F811
    report(db, ago=40 * MIN)
    watch.set_override(watch.parse({"enabled": False}))
    assert run(db) == []
    watch.set_override(watch.parse({"collector": False, "jobs": False}))
    all_backups(db)
    backup(db, "로그", "pms", "실패", 5 * MIN)
    assert run(db) == [("hub:backup:pms:로그", "상", "상")]  # 켜 둔 백업만 본다


def test_설정을_검사한다():
    assert watch.parse(None) == watch.WatchConfig()
    assert watch.parse({"job_late_factor": 4, "job_grace_min": 0}).job_late_factor == 4
    for bad in ({"모르는키": 1}, {"enabled": "yes"}, {"job_late_factor": 1}, {"job_late_factor": True}, {"job_grace_min": -1}, {"job_grace_min": 1.5}, [1]):
        with pytest.raises(SystemExit):
            watch.parse(bad)
    from hub.config import load_toml

    assert watch.from_settings(type("S", (), {"toml": load_toml()[0]})()).enabled is True  # 저장소의 hub.toml이 검사를 통과한다


def test_예약_작업으로_등록되어_돈다(db, itops):  # noqa: F811
    report(db, ago=40 * MIN)
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "OP.WATCH")).one()
        seq, every, use = j.job_seq, j.interval_min, j.use_yn
    assert every == 5 and use
    run_job(seq, manual_by=0)
    with db() as s:
        r = s.scalars(select(SyJobRun).where(SyJobRun.job_seq == seq)).one()
        assert r.hub_result == "성공" and "새 경보" in r.hub_detail
    assert len(mine(db, "hub:collector")) == 1


# ---------------------------------------------------------------- 조사 도구 ops.backups (G-4)
def test_백업_결과를_단계별_조사_도구로_쓴다():
    from pathlib import Path

    from hub.modules.tl.registry import INVESTIGATE_TOOLS, TOOLS

    assert "ops.backups" in INVESTIGATE_TOOLS and "ops.backups" in TOOLS and INVESTIGATE_TOOLS[-2:] == ("kb.search", "kb.related")
    assert "성공했다는 뜻이 아니다" in TOOLS["ops.backups"].description  # 줄이 없는 것을 성공으로 읽지 않게 한다
    manifest = json.loads((Path(__file__).resolve().parents[3] / "agents" / "incident" / "manifest.json").read_text(encoding="utf-8"))
    assert "ops.backups" in manifest["tools"]  # 설치 때 허용하는 도구
