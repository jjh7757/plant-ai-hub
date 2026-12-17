"""조사 체험(AI 02 9.9절): 실습망 기록을 지금 시각으로 옮겨 넣고 바로 조사시킨다. 체험과 실제 자료는 허브가 가른다."""

import json
import re
from datetime import datetime, timedelta
from itertools import count

import pytest
from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code

from hub.modules.ag import services as agsvc
from hub.modules.op import drill
from hub.modules.op.models import OpAlert, OpCheckLog, OpDrill, OpInvestigation, OpInvestigationAlert, OpRecord

from .test_agents import events, register_install
from .test_alert_notify import add
from .test_investigate import INCIDENT, MIN, Agent, agent, go, itops, opened, post, tool  # noqa: F401

TOOLS = [*INCIDENT["tools"], "rec.flows", "rec.logins", "rec.logs", "rec.processes", "rec.transfers", "rec.sources"]


@pytest.fixture()
def on(monkeypatch):
    monkeypatch.setenv("HUB_DRILL_PER_DAY", "2")
    monkeypatch.setitem(INCIDENT, "tools", TOOLS)
    real, n = clock.epoch_seconds, count()  # 시험은 같은 초에 여러 번 시작한다. 경보의 사건 번호가 초 단위라 1초씩 흐르게 한다
    monkeypatch.setattr(clock, "epoch_seconds", lambda: real() + next(n))


def start(itops, case="dlp-stolen"):
    return itops.post("/api/v1/op/drills", json={"case": case})


def run_of(agent):
    return agent.calls[-1][1]["run_id"]


def test_기본은_꺼져_있다(app, db, itops, agent):
    assert itops.get("/api/v1/op/drills").json() == {"on": False}
    assert start(itops).status_code == 404 and not agent.calls


def test_it_운영만_본다(on, app, make_user, login):
    make_user("150012", ["EMP"])
    c = login("150012")
    assert c.get("/api/v1/op/drills").status_code == 403 and start(c).status_code == 403


@pytest.mark.parametrize("case", drill.ORDER)
def test_누르면_기록을_지금_시각으로_넣고_바로_부른다(on, app, db, itops, agent, case):
    r = start(itops, case)
    assert r.status_code == 200, r.text
    path, body = agent.calls[-1]
    src = drill.cases()[case]
    assert path == "/run" and len(body["alert_seqs"]) == len(src["alerts"])
    with db() as s:
        v, now = s.get(OpInvestigation, r.json()["inv_seq"]), clock.now()
        assert v.status == "조사중" and s.scalar(select(func.count()).select_from(OpRecord)) == len({x["source_id"] for x in src["records"]})
        last = s.scalar(select(func.max(OpRecord.at)))
        assert now - timedelta(minutes=2) < last <= now
        for a in s.scalars(select(OpAlert)):
            assert now - 3 * MIN < a.occurred_at <= now and re.fullmatch(r"[a-z]+:.+\|[상중]\|\d{10}", a.source_event_id)
        # 글과 값 속의 시각도 모두 경보와 같은 폭으로 옮겨졌다(시험을 몇 시에 돌리든 같다)
        by = s.get(OpAlert, body["alert_seqs"][0]).occurred_at - datetime.fromisoformat(src["alerts"][0]["occurred_at"])
        times = lambda x: [datetime.fromisoformat(f"{m[1]}T{m[3]}:{m[5]}:{m[7]}") for m in drill.FULL_TIME.finditer(x)]  # noqa: E731
        was = {x["source_id"]: x for x in src["records"]}
        for x in s.scalars(select(OpRecord)):
            o = was[x.source_id]
            assert times(x.body or "") == [m + by for m in times(o.get("text") or "")]
            assert sorted(times(x.vals or "")) == sorted(m + by for m in times(json.dumps(o.get("values") or {}, ensure_ascii=False)))
    assert events(db, "조사시작")[-1].actor_id == "120015"


def test_글_속의_시각도_같은_폭으로_옮긴다():
    by = timedelta(days=34, hours=2)
    assert drill.shift("2026-12-16 05:18:52.202 UTC LOG", by) == "2027-01-19 07:18:52.202 UTC LOG"
    assert drill.shift("2026-12-16T23:17:01.87+09:00 x", by) == "2027-01-20T01:17:01.87+09:00 x"
    assert drill.shift("since=2026-12-16T08%3A35%3A12&", by) == "since=2027-01-19T10%3A35%3A12&"
    assert drill.shift("23:16:51.911 [pool-1] INFO", by) == "01:16:51.911 [pool-1] INFO"
    assert drill.shift({"first": "2026-12-16T14:14:52", "count": 4}, by) == {"first": "2027-01-19T16:14:52", "count": 4}
    assert drill.shift("10.90.20.11 실패 12번", by) == "10.90.20.11 실패 12번"


def test_한_번에_하나_24시간에_정한_횟수만(on, app, db, client, itops, agent):
    assert start(itops).status_code == 200
    b = itops.get("/api/v1/op/drills").json()
    assert (b["left"], b["running"]) == (1, 1) and [c["case"] for c in b["cases"]] == list(drill.ORDER)
    assert start(itops, "planted").json()["code"] == "drill_running"
    assert post(client, agent, run_of(agent)).status_code == 200
    assert start(itops, "planted").status_code == 200 and post(client, agent, run_of(agent)).status_code == 200
    r = start(itops, "planted")
    assert r.status_code == 409 and r.json()["code"] == "drill_limit"
    with db() as s:  # 하루가 지나면 다시 된다. 옮긴 날짜가 아니라 실제 시각으로 센다
        for d in s.scalars(select(OpDrill)):
            d.started_epoch -= drill.DAY_SEC
    b = itops.get("/api/v1/op/drills").json()
    assert b["left"] == 2 and {c["case"]: c["last"] for c in b["cases"] if c["last"]} == {"dlp-stolen": 1, "planted": 2}


def test_제한을_없애면_횟수를_세지_않고_한_번에_하나만_지킨다(on, app, db, client, itops, agent, monkeypatch):
    monkeypatch.setenv("HUB_DRILL_PER_DAY", "unlimited")
    for _ in range(3):  # 픽스처의 2번을 넘긴다
        assert start(itops).status_code == 200
        assert start(itops, "planted").json()["code"] == "drill_running"
        assert post(client, agent, run_of(agent)).status_code == 200
    b = itops.get("/api/v1/op/drills").json()
    assert b["on"] and b["per_day"] is None and b["left"] is None
    for v in ("", "0", "-1", "abc"):  # 잘못 적으면 열리지 않고 꺼진다
        monkeypatch.setenv("HUB_DRILL_PER_DAY", v)
        assert itops.get("/api/v1/op/drills").json() == {"on": False}


def test_지난_체험의_기록은_지우고_조사_기록은_남긴다(on, app, db, client, itops, agent):
    first = start(itops, "dlp-stolen").json()["inv_seq"]
    run = run_of(agent)
    ref = tool(client, agent, "rec.logins", run, result="성공").json()["refs"][0]
    assert post(client, agent, run, refs=[ref]).status_code == 200
    r = start(itops, "planted")
    assert r.status_code == 200, r.text
    with db() as s:
        assert s.scalar(select(func.count()).select_from(OpRecord)) == len(drill.cases()["planted"]["records"])
    d = itops.get(f"/api/v1/op/investigations/{first}").json()
    assert d["status"] == "완료" and d["drill"]["case"] == "dlp-stolen" and d["evidence"][0]["available"]
    assert [x["drill"] for x in itops.get("/api/v1/op/investigations").json()["investigations"]] == [True, True]


def test_체험_조사는_자기_자료만_실제_조사는_실제_자료만_본다(on, app, db, client, itops, agent):
    real = opened(app, db, agent)
    with db() as s:
        now = clock.now()
        s.add(OpRecord(account_id="ops-to-hub", source_id="r1", kind="로그인", at=now - MIN, host="hubsrv", action="성공", user_ref="u1", received_at=now))
        s.add(OpCheckLog(at=now - MIN, account_id="ops-to-hub", check_id="svc:erp", asset="erp", level="상", every_sec=300))
    start(itops)
    mine, span = run_of(agent), {"since": (clock.now() - timedelta(hours=1)).isoformat()}
    hosts = lambda run, name, **a: {x["host"] for x in tool(client, agent, name, run, **a).json()["items"]}  # noqa: E731
    assert hosts(real, "rec.logins") == {"hubsrv"} and hosts(mine, "rec.logins") == {"remote"}
    assert hosts(real, "rec.sources") == {"hubsrv"} and "hubsrv" not in hosts(mine, "rec.sources")
    assert not hosts(real, "rec.processes", host="desktop") and hosts(mine, "rec.processes", host="desktop") == {"desktop"}
    alerts = lambda run: {x["alert_seq"] for x in tool(client, agent, "ops.alerts", run, **span).json()["items"]}  # noqa: E731
    assert alerts(real) == {1} and alerts(mine) == set(agent.calls[-1][1]["alert_seqs"])
    checks = lambda run: {x["check_id"]: x["level_last"] for x in tool(client, agent, "ops.history", run, **span).json()["items"]}  # noqa: E731
    assert checks(real) == {"svc:erp": "상"} and checks(mine)["svc:erp"] == "정상" and checks(mine)["remote:guessed"] == "상"
    m = json.dumps(itops.get("/api/v1/op/monitor").json(), ensure_ascii=False)
    assert "원격 접속 5회" not in m and "remote:guessed" not in m
    assert go(app)["opened"] == 0  # 체험 경보로 조사 건을 또 열지 않는다


def test_시작하면_실습_자리에_알리고_알리지_못해도_조사한다(on, app, db, itops, agent, monkeypatch, tmp_path):
    monkeypatch.setenv("HUB_DRILL_SIGNAL", str(tmp_path / "want"))
    assert start(itops).status_code == 200 and (tmp_path / "want").read_text().split()[1] == "dlp-stolen"


def test_알릴_곳이_없어도_조사는_시작한다(on, app, db, itops, agent, monkeypatch, tmp_path):
    monkeypatch.setenv("HUB_DRILL_SIGNAL", str(tmp_path / "없는 폴더" / "want"))
    assert start(itops).status_code == 200 and agent.calls


def test_에이전트가_없으면_아무것도_넣지_않는다(on, app, db, itops):
    r = start(itops)
    assert r.status_code == 409 and r.json()["code"] == "no_agent"
    with db() as s:
        assert s.scalar(select(func.count()).select_from(OpRecord)) == 0


def test_못_부르면_예약_작업이_이어서_부른다(on, app, db, itops, agent):
    agent.status = None
    assert start(itops).status_code == 200
    agent.status = 200
    assert go(app)["called"] == 1


def test_날짜를_옮긴_서버도_실제_날짜로_한도를_센다(app, db):
    from hub.modules.lg import gateway

    real_day = datetime.now(clock.KST).date()
    clock.set_today(real_day + timedelta(days=34))
    try:
        assert gateway._period_day(clock.now()) == f"D{real_day}"
    finally:
        clock.set_today(None)


# ---------------------------------------------------------------- 업무 ERP를 실제로 멈추는 문제


@pytest.fixture()
def live(on, monkeypatch, tmp_path):
    """따라가는 실을 바로 돌리지 않고 모아 둔다."""
    monkeypatch.setenv("HUB_DRILL_LIVE", "erpconf, dblog, disklog, planted")  # 일으킬 수 없는 문제는 적어도 무시한다
    monkeypatch.setenv("HUB_DRILL_SIGNAL", str(tmp_path / "want"))
    jobs = []

    class Later:
        def __init__(self, target, args, **_):
            self.go = lambda **k: target(*args, **k)

        def start(self):
            jobs.append(self.go)

    monkeypatch.setattr(drill.threading, "Thread", Later)
    return jobs


def down(db, at=None, sid="svc:erp|상|1800000000", account="ops-to-hub", level="상", asset="erp"):
    with db() as s:
        s.add(OpAlert(source=code("1041", "서버점검", session=s), source_event_id=sid, severity=code("1040", level, session=s), category="서비스",
                      title="ERP 응답 실패(2회 연속)", asset=asset, occurred_at=at or clock.now(), received_at=at or clock.now(), grade=2, sample=False, account_id=account))


def test_ERP_문제는_기록을_넣지_않고_운영_경보를_기다려_조사한다(live, app, db, client, itops, agent):
    board = {c["case"]: c["live"] for c in itops.get("/api/v1/op/drills").json()["cases"]}
    assert [k for k, v in board.items() if v] == ["erpconf", "dblog", "disklog"]
    down(db, clock.now() - 2 * MIN, "svc:erp|상|1700000000")  # 시작하기 전의 경보는 이 조사의 것이 아니다
    with db() as s:
        s.add(OpRecord(account_id="ops-to-hub", source_id="r1", kind="로그", at=clock.now(), host="erp", service="erp-api", level="오류", body="끝났습니다(종료 코드 1)", received_at=clock.now()))
    seq = start(itops, "erpconf").json()["inv_seq"]
    assert not agent.calls and len(live) == 1
    d = itops.get(f"/api/v1/op/investigations/{seq}").json()
    assert d["status"] == "대기" and d["alerts"] == [] and d["drill"]["live"] and d["drill"]["captured_at"] is None
    assert start(itops, "planted").json()["code"] == "drill_running"
    live[0](sleep=lambda _: down(db))  # 한 바퀴 기다리는 사이에 수집기가 경보를 보냈다
    assert agent.calls[-1][1]["alert_seqs"] == [2]
    with db() as s:
        assert s.scalar(select(func.count()).select_from(OpRecord)) == 1 and not s.scalar(select(func.count()).select_from(OpCheckLog))
    got = tool(client, agent, "rec.logs", run_of(agent), host="erp").json()["items"]
    assert [x["host"] for x in got] == ["erp"]  # 실제 조사와 같이 실제 자료를 본다
    assert post(client, agent, run_of(agent)).status_code == 200


def test_경보가_오지_않으면_저장된_기록으로_대신하지_않고_실패로_끝낸다(live, app, db, itops, agent):
    seq = start(itops, "erpconf").json()["inv_seq"]
    live[0](sleep=lambda _: None, tries=3)
    d = itops.get(f"/api/v1/op/investigations/{seq}").json()
    assert d["status"] == "실패" and not agent.calls and itops.get("/api/v1/op/drills").json()["running"] is None


def test_기다리던_허브가_다시_시작하면_예약_작업이_닫는다(live, app, db, itops, agent):
    seq = start(itops, "erpconf").json()["inv_seq"]
    assert go(app)["called"] == 0 and not agent.calls  # 경보가 없는 조사 건으로 에이전트를 부르지 않는다
    with db() as s:
        s.get(OpInvestigation, seq).opened_at -= 6 * MIN
    assert go(app)["failed"] == 1 and itops.get(f"/api/v1/op/investigations/{seq}").json()["status"] == "실패"


def test_신호를_보내지_못하면_기다리지_않는다(live, app, db, itops, agent, monkeypatch, tmp_path):
    monkeypatch.setenv("HUB_DRILL_SIGNAL", str(tmp_path / "없는 폴더" / "want"))
    seq = start(itops, "erpconf").json()["inv_seq"]
    assert not live and itops.get(f"/api/v1/op/investigations/{seq}").json()["status"] == "실패"


@pytest.mark.parametrize("case,sid,level,asset", [("dblog", "sql:erp:logused|중|1800000000", "중", "erp"), ("disklog", "disk:app|중|1800000000", "중", "app")])
def test_DB_로그와_로그_볼륨도_자기_경보만_묶는다(live, app, db, itops, agent, case, sid, level, asset):
    seq = start(itops, case).json()["inv_seq"]
    live[0](sleep=lambda _: (down(db), down(db, sid=sid, level=level, asset=asset)))  # ERP 경보는 이 문제의 것이 아니다
    with db() as s:
        got = [a.source_event_id for a in s.scalars(select(OpAlert).join(OpInvestigationAlert, OpInvestigationAlert.alert_seq == OpAlert.alert_seq)
                                                   .where(OpInvestigationAlert.inv_seq == seq))]
    assert got == [sid] and agent.calls


def test_실패_사유는_일으킨_일에_맞는다(live, app, db, itops, agent, monkeypatch):
    whys = []
    monkeypatch.setattr(drill, "_give_up", lambda database, seq, why: whys.append(why))
    start(itops, "disklog")
    live[0](sleep=lambda _: None, tries=2)
    assert len(whys) == 1 and "로그 볼륨" in whys[0] and "ERP" not in whys[0]
