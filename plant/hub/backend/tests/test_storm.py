"""경보 폭주의 원인 표시(AI 25 1절)와 DB까지 보는 생존 확인(AI 25 2.3절)."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.mail import mailer

from hub.modules.op import renotify, storm
from hub.modules.op import services as op
from hub.modules.op.models import OpAlert
from hub.modules.sy.models import SyNotice

from .test_alert_notify import add, itops  # noqa: F401  (픽스처)
from .test_renotify import step

MIN = timedelta(minutes=1)
DEP = {"mssql": ["erp", "pms"]}


@pytest.fixture(autouse=True)
def _no_override():
    storm.set_override(None)
    renotify.set_override(None)
    yield
    storm.set_override(None)
    renotify.set_override(None)


def on(depends=None):
    storm.set_override(storm.parse({"depends": depends or DEP}))


def seqs(db, asset):
    with db() as s:
        return [a.alert_seq for a in s.scalars(select(OpAlert).where(OpAlert.asset == asset).order_by(OpAlert.alert_seq))]


def a_high(s):
    from plant_common.codes import code

    return code("1040", "상", session=s)


def first_notice(db):
    with db() as s:
        n = s.scalars(select(SyNotice).where(SyNotice.kind == "긴급경보").order_by(SyNotice.notice_seq)).first()
        return n.title, json.loads(n.body)


def test_공용_기반과_기대는_경보가_한_묶음이면_공용_기반이_앞에_온다(db, itops):  # noqa: F811
    on()
    add(db, title="erp 응답 없음", asset="erp")
    add(db, title="pms 응답 없음", asset="pms")
    add(db, title="기타 경보", asset="vpn")
    add(db, title="DB 연결 실패", asset="mssql")
    with db() as s:
        op.notify_high(s)
    title, body = first_notice(db)
    assert title.startswith("[") and "DB 연결 실패 외 3건(영향으로 보이는 경보 2건)" in title
    assert body["roots"] == seqs(db, "mssql") and sorted(body["affected"]) == sorted(seqs(db, "erp") + seqs(db, "pms"))
    assert body["count"] == 4 and len(body["alert_seqs"]) == 4  # 경보는 하나도 줄지 않는다
    m = mailer().sent[0]
    assert m.subject == f"[AI 허브 긴급] {title}"
    text = m.body
    assert text.index("[원인으로 보이는 공용 기반 경보]") < text.index("DB 연결 실패") < text.index("[영향으로 보이는 경보 2건]")
    assert text.index("[영향으로 보이는 경보 2건]") < text.index("erp 응답 없음") < text.index("[그 밖의 경보]") < text.index("기타 경보")
    assert "앞서 알린" not in text


def test_공용_기반이_없으면_지금과_같다(db, itops):  # noqa: F811
    on()
    add(db, title="erp 응답 없음", asset="erp")
    add(db, title="vpn 경보", asset="vpn")
    with db() as s:
        op.notify_high(s)
    title, body = first_notice(db)
    assert "영향" not in title and set(body) == {"alert_seqs", "count"}
    assert "[원인" not in mailer().sent[0].body and "[영향" not in mailer().sent[0].body


def test_공용_기반만_있어도_바꾸지_않는다(db, itops):  # noqa: F811
    on()
    add(db, title="DB 연결 실패", asset="mssql")
    add(db, title="vpn 경보", asset="vpn")
    with db() as s:
        op.notify_high(s)
    title, body = first_notice(db)
    assert "영향" not in title and "roots" not in body


def test_설정이_비면_섞여_있어도_그대로다(db, itops):  # noqa: F811
    storm.set_override(storm.StormConfig())
    add(db, title="erp 응답 없음", asset="erp")
    add(db, title="DB 연결 실패", asset="mssql")
    with db() as s:
        op.notify_high(s)
    title, body = first_notice(db)
    assert "영향" not in title and set(body) == {"alert_seqs", "count"}
    assert "[원인" not in mailer().sent[0].body


def test_앞_묶음에서_알린_공용_기반이_아직_이상이면_한_줄_붙고_복구되면_안_붙는다(db, itops):  # noqa: F811
    on()
    add(db, title="DB 연결 실패", asset="mssql")
    with db() as s:
        a = s.scalars(select(OpAlert)).one()
        a.source_event_id = "sql:conn|상|1"
        op.notify_high(s)
    clock.set_frozen(clock.now() + MIN)
    add(db, title="erp 응답 없음", asset="erp")
    with db() as s:
        op.notify_high(s)
    text = mailer().sent[-1].body
    assert "앞서 알린 mssql 경보의 영향으로 보입니다." in text and "[원인" not in text
    with db() as s:  # 제목은 그대로, 화면 알림 본문에도 roots·affected는 없다
        n = s.scalars(select(SyNotice).where(SyNotice.kind == "긴급경보").order_by(SyNotice.notice_seq.desc())).first()
        assert "영향" not in n.title and "roots" not in json.loads(n.body)
    # 복구: 같은 점검 ID의 더 나중 경보가 정상
    clock.set_frozen(clock.now() + MIN)
    add(db, severity="정보", title="DB 복구", asset="mssql", metrics=json.dumps({"level": "정상"}))
    with db() as s:
        s.scalars(select(OpAlert).where(OpAlert.severity != a_high(s))).one().source_event_id = "sql:conn|정상|2"
    add(db, title="pms 응답 없음", asset="pms")
    with db() as s:
        op.notify_high(s)
    assert "앞서 알린" not in mailer().sent[-1].body


def test_앞서_알리지_못한_공용_기반_경보는_한_줄을_붙이지_않는다(db, itops):  # noqa: F811
    on()
    add(db, title="DB 연결 실패", asset="mssql", sample=True)  # 견본은 알리지 않는다
    add(db, title="erp 응답 없음", asset="erp")
    with db() as s:
        op.notify_high(s)
    assert "앞서 알린" not in mailer().sent[0].body


def test_다시_알림도_같은_규칙을_따른다(db, itops):  # noqa: F811
    on()
    add(db, title="erp 응답 없음", asset="erp")
    add(db, title="DB 연결 실패", asset="mssql")
    step(db)
    first_title, first_body = first_notice(db)
    step(db, 30)
    with db() as s:
        again = s.scalars(select(SyNotice).where(SyNotice.kind == "긴급경보(다시)")).one()
        b = json.loads(again.body)
    assert b["roots"] == first_body["roots"] and b["affected"] == first_body["affected"]
    assert again.title == "[다시 알림] " + first_title
    m = mailer().sent[-1]
    assert m.subject.startswith("[다시 알림] ") and "영향으로 보이는 경보 1건" in m.subject
    assert m.body.index("[원인으로 보이는 공용 기반 경보]") < m.body.index("[영향으로 보이는 경보 1건]")


def test_영향으로_보이는_경보가_많아도_열_줄까지만_싣고_모두_센다(db, itops):  # noqa: F811
    on({"mssql": ["erp"]})
    add(db, n=12, title="erp 응답 없음", asset="erp")
    add(db, title="DB 연결 실패", asset="mssql")
    with db() as s:
        op.notify_high(s)
    text = mailer().sent[0].body
    assert "심각도 상 경보 13건" in text and "그 밖에 3건" in text and "\n10. " in text and "\n11. " not in text
    assert text.index("DB 연결 실패") < text.index("[영향으로 보이는 경보 12건]")


def test_설정을_검사한다():
    assert storm.parse(None) == storm.StormConfig() and not storm.parse({}).on
    c = storm.parse({"depends": {"mssql": ["erp", "erp-db", "a.b:c/d@e"]}})
    assert c.on and c.roots_of("erp-db") == ["mssql"]
    for bad in ({"모르는키": 1}, {"depends": []}, {"depends": {"mssql": "erp"}}, {"depends": {"mssql": ["mssql"]}},
                {"depends": {"a": ["x"], "b": ["x"]}}, {"depends": {"a": ["x", "x"]}}, {"depends": {"a": ["x y"]}}, {"depends": {"a_b": ["x"]}},
                {"depends": {"": ["x"]}}, {"depends": {"a": [1]}}, {"depends": {"a": ["x" * 101]}}, [1]):
        with pytest.raises(SystemExit):
            storm.parse(bad)


def test_허브가_뜰_때_설정을_검사한다_저장소_기본값은_통과한다():
    from hub.config import load_toml

    assert not storm.from_settings(type("S", (), {"toml": load_toml()[0]})()).on
    with pytest.raises(SystemExit):
        storm.startup_check(type("S", (), {"toml": {"op": {"storm": {"depends": {"a": ["a"]}}}}})())


# ---------------------------------------------------------------- /api/v1/health/db
def test_health_db_성공은_200이고_로그인과_기록이_필요_없다(client, db):
    from hub.modules.au.models import AuEvent as AuAudit

    with db() as s:
        before = s.query(AuAudit).count()
    r = client.get("/api/v1/health/db")
    assert r.status_code == 200 and r.json() == {"status": "ok", "db": "ok"}
    with db() as s:
        assert s.query(AuAudit).count() == before
    assert client.get("/api/v1/health").json() == {"status": "ok"}  # 기존 응답은 그대로


def test_health_db_실패는_503이고_오류_글이_없다(app, client, monkeypatch):
    database = app.state.system.database

    class Boom:
        def connect(self):
            raise RuntimeError("password=secret host=db.internal")

    monkeypatch.setattr(database, "engine", Boom())
    r = client.get("/api/v1/health/db")
    assert r.status_code == 503 and r.json() == {"status": "fail", "db": "fail"}
    assert "secret" not in r.text and "internal" not in r.text
    assert client.get("/api/v1/health").json() == {"status": "ok"}


def test_health_db는_시간_제한을_넘기면_실패다(app, client, monkeypatch):
    import threading

    from plant_common import health

    release = threading.Event()

    class Slow:
        def connect(self):
            release.wait(5)
            raise RuntimeError("late")

    monkeypatch.setattr(app.state.system.database, "engine", Slow())
    monkeypatch.setattr(health, "DB_CHECK_TIMEOUT", 0.2)
    monkeypatch.setattr(health.db_health_response, "__defaults__", (0.2,))
    r = client.get("/api/v1/health/db")
    release.set()
    assert r.status_code == 503 and r.json() == {"status": "fail", "db": "fail"}
