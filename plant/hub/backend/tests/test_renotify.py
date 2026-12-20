"""긴급경보 다시 알림(AI 23 2절): 읽지 않은 `긴급경보` 알림을 정한 시간 뒤 다시 알린다. 새 표 없이 종류 `긴급경보(다시)` 알림 본문의 `of`로 센다."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.jobs import run_job
from plant_common.mail import mailer

from hub.modules.op import renotify
from hub.modules.op import services as op
from hub.modules.op.models import OpAlert, OpInvestigation, OpInvestigationAlert
from hub.modules.sy.models import SyEnv, SyJob, SyNotice

from .test_alert_notify import add, itops  # noqa: F401  (픽스처)

MIN = timedelta(minutes=1)


@pytest.fixture(autouse=True)
def _no_override():
    renotify.set_override(None)
    yield
    renotify.set_override(None)


def step(db, minutes=0):
    """시각을 옮기고 한 번 돈다(`OP.ALERT.NOTIFY` 작업이 하는 일과 같은 순서)."""
    clock.set_frozen(clock.now() + minutes * MIN)
    with db() as s:
        a = op.notify_high(s)
        b = renotify.run(s)
    return a, b


def notices(db, kind):
    with db() as s:
        return [(n.notice_seq, n.title, json.loads(n.body), n.read_at) for n in s.scalars(select(SyNotice).where(SyNotice.kind == kind).order_by(SyNotice.notice_seq))]


def first_notice(db):
    step(db)
    return notices(db, "긴급경보")[0][0]


def test_읽지_않으면_30분_뒤_한_번_다시_30분_뒤_한_번_더_그_뒤로는_없다(db, itops):  # noqa: F811
    add(db)
    a, b = step(db)
    assert a["new"] == 1 and b == {"renotified": 0, "mailed": 0, "waiting": 0}
    sent = len(mailer().sent)
    assert step(db, 29)[1]["renotified"] == 0  # 29분: 아직
    assert step(db, 1)[1] == {"renotified": 1, "mailed": 1, "waiting": 0}
    again = notices(db, "긴급경보(다시)")
    assert len(again) == 1 and again[0][1].startswith("[다시 알림] ") and again[0][2]["of"] == notices(db, "긴급경보")[0][0] and again[0][2]["n"] == 1
    assert len(mailer().sent) == sent + 2 and mailer().sent[-1].subject.startswith("[다시 알림] ")  # IT-OPS 두 사람
    assert step(db, 10)[1]["renotified"] == 0  # 다시 알림 사이도 30분을 띄운다
    assert step(db, 20)[1]["renotified"] == 1 and notices(db, "긴급경보(다시)")[1][2]["n"] == 2
    for m in (30, 30, 600):
        assert step(db, m)[1]["renotified"] == 0  # 최대 2번


def test_읽으면_멈춘다_원래_알림이든_다시_알림이든(db, itops):  # noqa: F811
    add(db)
    seq = first_notice(db)
    with db() as s:
        s.get(SyNotice, seq).read_at = clock.now()
    assert step(db, 31)[1]["renotified"] == 0 and not notices(db, "긴급경보(다시)")
    add(db, title="두 번째 경보")
    step(db)
    assert step(db, 31)[1]["renotified"] == 1  # 새 알림은 읽지 않았으니 다시 알린다
    with db() as s:
        s.scalars(select(SyNotice).where(SyNotice.kind == "긴급경보(다시)")).first().read_at = clock.now()
    assert step(db, 31)[1]["renotified"] == 0


def test_복구되면_멈춘다(db, itops):  # noqa: F811
    add(db, title="수집기 끊김")
    with db() as s:
        a = s.scalars(select(OpAlert)).one()
        a.source_event_id = "hub:collector:x|상|1"
    step(db)
    with db() as s:  # 같은 점검 ID의 더 나중 경보가 정상
        now = clock.now()
        s.add(OpAlert(source=a.source, source_event_id="hub:collector:x|정상|2", severity=a.severity, title="복구", occurred_at=now, received_at=now,
                      metrics=json.dumps({"level": "정상"}), sample=False, grade=2, category="허브 감시"))
    assert step(db, 31)[1]["renotified"] == 0


def test_묶음의_경보가_모두_사람이_판정했으면_멈춘다(db, itops):  # noqa: F811
    add(db, 2)
    step(db)
    with db() as s:
        now = clock.now()
        v = OpInvestigation(run_id="r1", agent_cd="incident", status="완료", opened_at=now, expires_at=now + 60 * MIN, verdict="맞음")
        s.add(v)
        s.flush()
        seqs = list(s.scalars(select(OpAlert.alert_seq)))
        s.add(OpInvestigationAlert(alert_seq=seqs[0], inv_seq=v.inv_seq))
    assert step(db, 31)[1]["renotified"] == 1  # 하나만 판정: 모두가 아니므로 계속한다
    with db() as s:
        s.add(OpInvestigationAlert(alert_seq=list(s.scalars(select(OpAlert.alert_seq)))[1], inv_seq=s.scalars(select(OpInvestigation.inv_seq)).one()))
    assert step(db, 31)[1]["renotified"] == 0


def test_24시간이_지난_알림은_다시_알리지_않는다(db, itops):  # noqa: F811
    add(db)
    step(db)
    renotify.set_override(renotify.NotifyConfig(True, 1440, 2))
    assert step(db, 24 * 60 + 1)[1]["renotified"] == 0


def test_메일_한도를_새_경보와_같이_쓰고_새_경보가_먼저다(db, itops):  # noqa: F811
    with db() as s:
        s.scalars(select(SyEnv).where(SyEnv.env_key == "OP_ALERT_MAIL_PER_HOUR")).one().env_value = "2"
    add(db)
    step(db)  # 새 경보 메일 한 통(한도 2 중 1)
    add(db, title="두 번째")
    a, _ = step(db, 31)  # 새 경보 메일이 먼저(한도 2 중 2). 다시 알림은 기다린다
    assert a["mailed"] == 1
    again = notices(db, "긴급경보(다시)")
    assert len(again) >= 1 and not any(n[2]["mailed"] for n in again)  # 화면 알림만 남았고 메일은 미룬다
    sent = len(mailer().sent)
    b = step(db, 1)[1]
    assert b["mailed"] == 0 and b["waiting"] >= 1 and len(mailer().sent) == sent  # 한 시간 안에는 한도에 막힘
    b = step(db, 61)[1]
    assert b["mailed"] >= 1 and len(mailer().sent) > sent  # 한도가 풀리면 미룬 메일이 나간다
    assert all(n[2]["mailed"] for n in notices(db, "긴급경보(다시)")[:1])


def test_끄면_다시_알리지_않는다(db, itops):  # noqa: F811
    add(db)
    step(db)
    renotify.set_override(renotify.parse({"renotify": False}))
    assert step(db, 60)[1]["renotified"] == 0
    renotify.set_override(renotify.parse({"renotify_max": 0}))
    assert step(db, 60)[1]["renotified"] == 0


def test_설정을_검사한다():
    assert renotify.parse(None) == renotify.NotifyConfig()
    assert renotify.parse({"renotify_min": 5, "renotify_max": 10}).renotify_max == 10
    for bad in ({"모르는키": 1}, {"renotify": 1}, {"renotify_min": 4}, {"renotify_min": 1441}, {"renotify_min": True}, {"renotify_max": -1},
                {"renotify_max": 11}, {"renotify_max": 1.5}, [1]):
        with pytest.raises(SystemExit):
            renotify.parse(bad)
    from hub.config import load_toml

    c = renotify.from_settings(type("S", (), {"toml": load_toml()[0]})())  # 저장소의 hub.toml이 검사를 통과한다
    assert c == renotify.NotifyConfig(True, 30, 2)


def test_작업이_다시_알림도_돌린다(db, itops):  # noqa: F811
    add(db)
    with db() as s:
        seq = s.scalars(select(SyJob).where(SyJob.task_name == "OP.ALERT.NOTIFY")).one().job_seq
    run_job(seq, manual_by=0)
    clock.set_frozen(clock.now() + 31 * MIN)
    run_job(seq, manual_by=0)
    assert len(notices(db, "긴급경보(다시)")) == 1
