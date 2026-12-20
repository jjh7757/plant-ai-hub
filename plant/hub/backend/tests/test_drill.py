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
    monkeypatch.setenv("HUB_DRILL_LIVE", "erpconf, dblog, disklog, dns, dlp-stolen, planted, dlp-mistake, 없는-문제")  # 일으킬 수 없는 문제는 적어도 무시한다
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
    assert [k for k, v in board.items() if v] == ["erpconf", "dblog", "disklog", "dns", "dlp-stolen", "planted", "dlp-mistake"]
    down(db, clock.now() - 2 * MIN, "svc:erp|상|1700000000")  # 시작하기 전의 경보는 이 조사의 것이 아니다
    with db() as s:
        s.add(OpRecord(account_id="ops-to-hub", source_id="r1", kind="로그", at=clock.now(), host="erp", service="erp-api", level="오류", body="끝났습니다(종료 코드 1)", received_at=clock.now()))
    seq = start(itops, "erpconf").json()["inv_seq"]
    assert not agent.calls and len(live) == 1
    d = itops.get(f"/api/v1/op/investigations/{seq}").json()
    assert d["status"] == "대기" and d["alerts"] == [] and d["drill"]["live"] and d["drill"]["captured_at"] is None
    assert start(itops, "planted").json()["code"] == "drill_running"
    live[0](sleep=once(lambda: down(db)))  # 한 바퀴 기다리는 사이에 수집기가 경보를 보냈다(DB 생존 확인 경보는 끝내 오지 않았다)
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


def test_ERP를_멈추면_DB_생존_확인_경보도_같은_조사에_묶어_조사가_하나만_열린다(live, app, db, itops, agent, monkeypatch):
    monkeypatch.setattr(drill.inv, "SETTLE", timedelta(0))
    seq = start(itops, "erpconf").json()["inv_seq"]
    down(db)
    down(db, sid="svc:erp-db|상|1800000000", asset="erp-db")  # ERP 웹을 거쳐 DB를 묻는 생존 확인도 같은 때 실패한다
    assert go(app)["opened"] == 0  # 체험이 기다리는 동안 예약 작업은 둘 중 어느 것으로도 조사를 열지 않는다
    live[0](sleep=lambda _: None)
    assert alerts_of(db, seq) == ["svc:erp", "svc:erp-db"] and len(agent.calls[-1][1]["alert_seqs"]) == 2
    assert go(app)["opened"] == 0


def test_실패_사유는_일으킨_일에_맞는다(live, app, db, itops, agent, monkeypatch):
    whys = []
    monkeypatch.setattr(drill, "_give_up", lambda database, seq, why: whys.append(why))
    start(itops, "disklog")
    live[0](sleep=lambda _: None, tries=2)
    assert len(whys) == 1 and "로그 볼륨" in whys[0] and "ERP" not in whys[0]


# ---------------------------------------------------------------- 경보가 여러 개인 문제와 예약 작업


def alerts_of(db, seq):
    with db() as s:
        return sorted(a.source_event_id.split("|")[0] for a in s.scalars(select(OpAlert).join(OpInvestigationAlert, OpInvestigationAlert.alert_seq == OpAlert.alert_seq)
                                                                         .where(OpInvestigationAlert.inv_seq == seq)))


def test_훔친_계정은_앞의_경보들을_주_경보와_함께_한_조사로_묶고_그_밖의_경보는_묶지_않는다(live, app, db, itops, agent):
    seq = start(itops, "dlp-stolen").json()["inv_seq"]
    naps = []
    step = iter([
        lambda: (down(db, sid="remote:guessed|상|1", level="상", asset="remote"), down(db, sid="remote:fail|중|1", level="중", asset="remote"),
                 down(db, sid="dlp:volume:choi.mj|상|1", asset="desktop")),  # 앞의 경보 + 이 문제의 것이 아닌 경보
        lambda: down(db, sid="dlp:send:choi.mj|상|1", asset="desktop"),  # 주 경보
    ] + [lambda: None] * 40)

    def sleep(sec):
        naps.append(sec)
        next(step, lambda: None)()
        if len(naps) == 17:  # 주 경보 뒤 15초째에 탐색 경보가 늦게 왔다
            down(db, sid="fw:scan-in|상|1", asset="desktop")

    live[0](sleep=sleep)
    assert alerts_of(db, seq) == ["dlp:send:choi.mj", "fw:scan-in", "remote:fail", "remote:guessed"] and len(naps) >= 16
    assert agent.calls and len(agent.calls[-1][1]["alert_seqs"]) == 4


def test_체험이_기다리는_동안은_예약_작업이_그_경보로_다른_조사_건을_열지_않는다(live, app, db, itops, agent, monkeypatch):
    monkeypatch.setattr(drill.inv, "SETTLE", timedelta(0))
    seq = start(itops, "dlp-stolen").json()["inv_seq"]
    down(db, sid="remote:guessed|상|1", asset="remote")
    down(db, sid="dlp:volume:choi.mj|상|1", asset="desktop")  # 이 문제의 것이 아닌 경보는 평소처럼 조사된다
    out = go(app)
    assert out["opened"] == 1 and not alerts_of(db, seq)  # 체험 조사 건에는 아직 경보가 없고, 다른 경보는 따로 조사 건이 열렸다
    with db() as s:
        assert s.scalar(select(func.count()).select_from(OpInvestigation)) == 2
    assert alerts_of(db, seq + 1) == ["dlp:volume:choi.mj"]


def test_체험이_실패로_끝나면_기다리던_경보도_평소처럼_조사된다(live, app, db, itops, agent, monkeypatch):
    monkeypatch.setattr(drill.inv, "SETTLE", timedelta(0))
    seq = start(itops, "dlp-stolen").json()["inv_seq"]
    down(db, sid="remote:guessed|상|1", asset="remote")
    assert go(app)["opened"] == 0
    live[0](sleep=lambda _: None, tries=1)  # 주 경보가 오지 않았다
    with db() as s:
        assert s.get(OpInvestigation, seq).status == "실패"
    assert go(app)["opened"] == 1  # 지금은 그 경보가 새 조사 건으로 열린다
    assert alerts_of(db, seq + 1) == ["remote:guessed"]


def test_조사가_끝난_체험에_같은_문제의_늦은_경보가_오면_조용히_묶고_새_조사_건을_열지_않는다(live, app, db, itops, agent, monkeypatch):
    monkeypatch.setattr(drill.inv, "SETTLE", timedelta(0))
    seq = start(itops, "planted").json()["inv_seq"]
    live[0](sleep=lambda _: down(db, sid="fw:scan-in|상|1", asset="app"))
    assert alerts_of(db, seq) == ["fw:scan-in"]
    down(db, sid="fw:scan-in|상|2", asset="app")  # 분리해도 탐색이 이어져 새 경보가 왔다
    out = go(app)
    assert out["opened"] == 0 and alerts_of(db, seq) == ["fw:scan-in", "fw:scan-in"]
    with db() as s:
        assert s.scalar(select(func.count()).select_from(OpInvestigation)) == 1


# ---------------------------------------------------------------- 한 번만 부르기, 저장된 기록·다른 문제와 섞이지 않기


def once(*fns):
    """기다리는 걸음마다 하나씩 부른다."""
    it = iter(fns)
    return lambda _=None: next(it, lambda: None)()


def test_주_경보를_본_뒤_더_기다리는_동안은_예약_작업이_에이전트를_먼저_부르지_않고_모두_묶은_뒤_한_번만_부른다(live, app, db, itops, agent, monkeypatch):
    monkeypatch.setattr(drill.inv, "SETTLE", timedelta(0))
    seq = start(itops, "dlp-stolen").json()["inv_seq"]
    seen = []

    def midway():
        out = go(app)  # 예약 작업이 도는 때: 주 경보는 와 있다
        seen.append((out["called"], out["opened"], list(agent.calls), alerts_of(db, seq)))

    naps = []

    def sleep(sec):
        naps.append(sec)
        n = len(naps)
        if n == 1:
            down(db, sid="remote:guessed|상|1", asset="remote")
            down(db, sid="remote:fail|중|1", level="중", asset="remote")
        elif n == 2:
            down(db, sid="dlp:send:choi.mj|상|1", asset="desktop")
        elif n == 6:
            midway()
        elif n == 18:  # 주 경보를 본 지 16초 뒤에 탐색 경보가 왔다(실서버 실측)
            down(db, sid="fw:scan-in|상|1", asset="desktop(10.90.20.11)")

    live[0](sleep=sleep)
    assert seen == [(0, 0, [], [])]  # 그때는 경보를 묶지도 에이전트를 부르지도 않았다
    assert alerts_of(db, seq) == ["dlp:send:choi.mj", "fw:scan-in", "remote:fail", "remote:guessed"] and len(agent.calls) == 1 and len(agent.calls[0][1]["alert_seqs"]) == 4
    assert len(naps) == 18  # 다 오자 바로 시작했다(45초를 채우지 않는다)
    assert go(app)["called"] == 0 and len(agent.calls) == 1  # 묶은 뒤 예약 작업이 다시 부르지 않는다


def test_저장된_기록으로_한_체험은_같은_앞부분의_실제_경보를_삼키지_않는다(live, app, db, itops, agent, monkeypatch):
    monkeypatch.setattr(drill.inv, "SETTLE", timedelta(0))
    monkeypatch.setenv("HUB_DRILL_LIVE", "")  # 장비가 없는 서버: 저장된 기록으로 한다
    seq = start(itops, "planted").json()["inv_seq"]
    with db() as s:
        s.get(OpInvestigation, seq).status = "완료"
    down(db, sid="fw:scan-in|상|9", asset="app(10.90.40.11)")  # 실제 경보
    assert go(app)["opened"] == 1


def test_조용히_묶는_것은_탐색_경보뿐이다_ERP를_되돌린_뒤_다시_멈추면_새_조사가_열린다(live, app, db, itops, agent, monkeypatch):
    monkeypatch.setattr(drill.inv, "SETTLE", timedelta(0))
    seq = start(itops, "erpconf").json()["inv_seq"]
    live[0](sleep=once(lambda: down(db)))
    with db() as s:
        s.get(OpInvestigation, seq).status = "완료"
    down(db, sid="svc:erp|상|2")  # ERP가 정말로 다시 멈췄다
    assert go(app)["opened"] == 1


def test_탐색_경보는_자산까지_맞아야_받는다_앞_문제의_늦은_경보가_다음_문제로_넘어가지_않는다(live, app, db, itops, agent, monkeypatch):
    monkeypatch.setattr(drill.inv, "SETTLE", timedelta(0))
    s1 = start(itops, "planted").json()["inv_seq"]
    live[0](sleep=once(lambda: down(db, sid="fw:scan-in|상|1", asset="app(10.90.40.11)")))
    assert alerts_of(db, s1) == ["fw:scan-in"]
    with db() as s:
        s.get(OpInvestigation, s1).status = "완료"
    s2 = start(itops, "dlp-stolen").json()["inv_seq"]
    down(db, sid="fw:scan-in|상|2", asset="app(10.90.40.11)")  # planted의 탐색이 이어서 왔다
    down(db, sid="fw:scan-in|상|3", asset="desktop(10.90.20.11)")  # dlp-stolen의 탐색
    out = go(app)
    assert out["opened"] == 0 and alerts_of(db, s1) == ["fw:scan-in", "fw:scan-in"] and alerts_of(db, s2) == []  # 앞은 앞 조사 건에, 뒤는 기다리는 체험에 남는다
    live[1](sleep=once(lambda: down(db, sid="dlp:send:choi.mj|상|1", asset="desktop")))
    assert alerts_of(db, s2) == ["dlp:send:choi.mj", "fw:scan-in"]


# ---------------------------------------------------------------- 앞 체험의 흔적이 다음 체험에 섞이지 않게


def logs(db, check, *rows, account="ops-to-hub"):
    """(분 전, 단계) 줄들을 점검 이력으로 넣는다."""
    with db() as s:
        for ago, level in rows:
            s.add(OpCheckLog(at=clock.now() - ago * MIN, account_id=account, check_id=check, asset="erp", level=level, every_sec=10))


def seen(db, v_scope):
    from hub.modules.op.investigate import scope_of  # noqa: PLC0415

    with db() as s:
        v = s.get(OpInvestigation, v_scope)
        sc = scope_of(v)
        alerts = sorted(s.scalars(select(OpAlert.source_event_id).where(drill.only_alerts(s, sc))))
        rows = sorted((r.check_id, r.level) for r in s.scalars(select(OpCheckLog).where(drill.only(s, sc, OpCheckLog))))
        recs = s.scalar(select(func.count()).select_from(OpRecord).where(drill.only(s, sc, OpRecord)))
        return alerts, rows, recs


def done(db, seq):
    with db() as s:
        s.get(OpInvestigation, seq).status = "완료"


def test_앞에_한_다른_체험의_경보와_정상이_아닌_점검_이력은_다음_체험에_넣지_않는다(live, app, db, itops, agent, monkeypatch):
    monkeypatch.setattr(drill.inv, "SETTLE", timedelta(0))
    monkeypatch.setenv("HUB_DRILL_PER_DAY", "unlimited")
    a = start(itops, "dblog").json()["inv_seq"]
    logs(db, "sql:erp:logused", (30, "정상"), (5, "중"), (3, "중"), (1, "정상"))
    live[0](sleep=once(lambda: down(db, sid="sql:erp:logused|중|1", level="중", asset="erp")))
    with db() as s:
        s.add(OpRecord(account_id="ops-to-hub", source_id="r1", kind="용량", at=clock.now(), host="erp", service="db-log", level="경고", body="로그 86%", received_at=clock.now()))
    done(db, a)
    b = start(itops, "disklog").json()["inv_seq"]
    down(db, sid="fw:scan-in|상|7", asset="x")  # 어느 체험에도 묶이지 않은 실제 경보
    logs(db, "disk:app", (0, "중"))  # 이번 문제 자신의 점검
    live[1](sleep=once(lambda: down(db, sid="disk:app|중|1", level="중", asset="app")))
    alerts, rows, recs = seen(db, b)
    assert alerts == ["disk:app|중|1", "fw:scan-in|상|7"]  # 앞 체험(dblog)의 경보는 빠진다
    assert rows == [("disk:app", "중"), ("sql:erp:logused", "정상"), ("sql:erp:logused", "정상")]  # 앞 체험의 중은 빠지고 정상은 남는다
    assert recs == 1  # 수집 기록은 거르지 않는다
    # 같은 문제를 두 번 할 때는 이번 문제 자신의 점검을 거르지 않는다
    done(db, b)
    c = start(itops, "dblog").json()["inv_seq"]
    live[2](sleep=once(lambda: down(db, sid="sql:erp:logused|중|2", level="중", asset="erp")))
    _, rows_c, _ = seen(db, c)
    assert ("sql:erp:logused", "중") in rows_c


def test_체험이_아닌_조사는_앞_체험의_경보와_이력도_그대로_본다(live, app, db, itops, agent, monkeypatch):
    monkeypatch.setattr(drill.inv, "SETTLE", timedelta(0))
    a = start(itops, "dblog").json()["inv_seq"]
    logs(db, "sql:erp:logused", (5, "중"))
    live[0](sleep=once(lambda: down(db, sid="sql:erp:logused|중|1", level="중", asset="erp")))
    done(db, a)
    with db() as s:
        assert s.scalar(select(func.count()).select_from(OpAlert).where(drill.only_alerts(s, "run:incident:없는-조사"))) == 1
        assert s.scalar(select(func.count()).select_from(OpCheckLog).where(drill.only(s, "run:incident:없는-조사", OpCheckLog))) == 1
        assert s.scalar(select(func.count()).select_from(OpCheckLog).where(drill.only(s, None, OpCheckLog))) == 1


def test_여섯_시간_전의_체험은_빼지_않는다(live, app, db, itops, agent, monkeypatch):
    monkeypatch.setattr(drill.inv, "SETTLE", timedelta(0))
    a = start(itops, "dblog").json()["inv_seq"]
    live[0](sleep=once(lambda: down(db, sid="sql:erp:logused|중|1", level="중", asset="erp")))
    with db() as s:
        v = s.get(OpInvestigation, a)
        v.status, v.opened_at = "완료", v.opened_at - timedelta(hours=7)
        d = s.scalar(select(OpDrill).where(OpDrill.inv_seq == a))
        d.started_epoch -= 7 * 3600
    b = start(itops, "disklog").json()["inv_seq"]
    live[1](sleep=once(lambda: down(db, sid="disk:app|중|1", level="중", asset="app")))
    assert "sql:erp:logused|중|1" in seen(db, b)[0]


def test_앞_체험의_이상이_조사_건을_연_뒤에도_이어지는_동안만_뺀다_정상으로_돌아온_뒤의_새_이상은_남긴다(live, app, db, itops, agent, monkeypatch):
    monkeypatch.setattr(drill.inv, "SETTLE", timedelta(0))
    monkeypatch.setenv("HUB_DRILL_PER_DAY", "unlimited")
    a = start(itops, "dblog").json()["inv_seq"]
    live[0](sleep=once(lambda: down(db, sid="sql:erp:logused|중|1", level="중", asset="erp")))
    done(db, a)
    b = start(itops, "disklog").json()["inv_seq"]
    live[1](sleep=once(lambda: down(db, sid="disk:app|중|1", level="중", asset="app")))
    with db() as s:
        t0 = s.get(OpInvestigation, b).opened_at
        for sec, level, acct in ((-30, "중", "ops-to-hub"), (2, "중", "ops-to-hub"), (5, "정상", "drill"), (8, "중", "ops-to-hub"), (12, "정상", "ops-to-hub"), (30, "중", "ops-to-hub")):
            # 앞 체험의 이상이 이어지다 정상으로 돌아왔고, 그 뒤 새 이상이 났다. 저장된 기록으로 한 체험(계정 drill)의 정상 줄은 복구로 보지 않는다
            s.add(OpCheckLog(at=t0 + timedelta(seconds=sec), account_id=acct, check_id="sql:erp:logused", asset="erp", level=level, every_sec=10))
    _, rows, _ = seen(db, b)
    assert [r for r in rows if r[0] == "sql:erp:logused"] == [("sql:erp:logused", "정상"), ("sql:erp:logused", "중")]


# ---------------------------------------------------------------- 한 시간 한도는 예약 작업이 연 조사 건만 센다


def fill(db, n, *, drill):
    """최근 한 시간에 끝난 조사 건 n개(체험이면 `OpDrill`도)."""
    from hub.modules.op import investigate as invmod  # noqa: PLC0415

    with db() as s:
        a = invmod.find_agent(s)
        for i in range(n):
            v = OpInvestigation(run_id=f"x{drill}{i}", agent_cd=a.agent_cd, status="완료", tries=0, opened_at=clock.now() - 10 * MIN, expires_at=clock.now() + 20 * MIN, model_used=False)
            s.add(v)
            s.flush()
            if drill:
                s.add(OpDrill(case_cd="dblog", inv_seq=v.inv_seq, started_by="120015", started_at=clock.now(), started_epoch=clock.epoch_seconds()))


def test_체험_여섯_건_뒤에_온_실제_경보는_바로_조사된다(on, app, db, itops, agent):
    fill(db, 6, drill=True)
    add(db, ago=2 * MIN)
    out = go(app)
    assert out["opened"] == 1 and out["called"] == 1 and not out["waiting"]


def test_실제_조사_여섯_건_뒤에는_지금처럼_기다린다(on, app, db, itops, agent):
    fill(db, 6, drill=False)
    add(db, ago=2 * MIN)
    out = go(app)
    assert out["opened"] == 0 and out["called"] == 0 and out["waiting"] == 1


# ---------------------------------------------------------------- 앞 체험의 수집 기록도 그 시간대만 뺀다


def rec(db, source_id, kind, minutes_ago, *, account="ops-to-hub", host="desktop"):
    with db() as s:
        s.add(OpRecord(account_id=account, source_id=source_id, kind=kind, at=clock.now() - minutes_ago * MIN, host=host, service="x", level="정보",
                       body=source_id, received_at=clock.now()))


def kept(db, seq):
    from hub.modules.op.investigate import scope_of  # noqa: PLC0415

    with db() as s:
        sc = scope_of(s.get(OpInvestigation, seq))
        return sorted(s.scalars(select(OpRecord.source_id).where(drill.only(s, sc, OpRecord))))


def test_앞_체험의_시간대에_남은_수집_기록은_다음_체험에_넣지_않고_체험_사이와_이번_기록은_남긴다(live, app, db, itops, agent, monkeypatch):
    monkeypatch.setattr(drill.inv, "SETTLE", timedelta(0))
    monkeypatch.setenv("HUB_DRILL_PER_DAY", "unlimited")
    a = start(itops, "dlp-stolen").json()["inv_seq"]
    live[0](sleep=once(lambda: down(db, sid="dlp:send:choi.mj|상|1", asset="desktop")))
    with db() as s:
        v = s.get(OpInvestigation, a)
        v.status, v.opened_at = "완료", clock.now() - 40 * MIN  # 앞 체험: 40분 전에 열렸다(8분 안에 되돌려졌다)
    c = start(itops, "dlp-stolen").json()["inv_seq"]  # 같은 문제를 이어서
    rec(db, "before", "로그인", 50)  # 앞 체험 전의 평소 기록
    rec(db, "in_a_login", "로그인", 38)  # 앞 체험의 시간대(40분 전 + 10분 안)
    rec(db, "in_a_mail", "반출", 31)
    rec(db, "between", "로그인", 25)  # 체험 사이의 평소 기록
    rec(db, "mine", "로그인", 0)  # 이번 조사 건을 연 때부터
    rec(db, "mine_replay", "로그인", 0, account="drill")  # 저장된 기록의 계정은 그대로 따로 가른다
    assert kept(db, c) == ["before", "between", "mine"]
    # 체험이 아닌 조사와 앞 체험 자신은 모두 본다
    with db() as s:
        assert sorted(s.scalars(select(OpRecord.source_id).where(drill.only(s, "run:incident:없는-조사", OpRecord)))) == ["before", "between", "in_a_login", "in_a_mail", "mine"]
    assert "in_a_login" in kept(db, a) and "mine" in kept(db, a)


def test_실패로_끝난_체험의_시간대도_뺀다_다음_체험을_연_때까지만(live, app, db, itops, agent, monkeypatch):
    monkeypatch.setattr(drill.inv, "SETTLE", timedelta(0))
    monkeypatch.setenv("HUB_DRILL_PER_DAY", "unlimited")
    a = start(itops, "planted").json()["inv_seq"]
    live[0](sleep=lambda _: None, tries=1)  # 경보가 오지 않아 실패
    with db() as s:
        v = s.get(OpInvestigation, a)
        assert v.status == "실패"
        v.opened_at = clock.now() - 30 * MIN
    b = start(itops, "dns").json()["inv_seq"]
    with db() as s:
        s.get(OpInvestigation, b).opened_at = clock.now() - 25 * MIN  # 앞 체험을 연 지 5분 뒤에 다음 체험을 열었다
        s.get(OpInvestigation, b).status = "완료"
    c = start(itops, "dns").json()["inv_seq"]
    rec(db, "a_only", "로그", 28)  # 앞(planted)의 시간대
    rec(db, "b_window", "로그", 20)  # 다음(dns) 체험의 시간대(25분 전 + 10분 안)
    rec(db, "after_b", "로그", 10)  # 두 체험 모두 지난 뒤
    assert kept(db, c) == ["after_b"]


def test_모델이_보지_않은_변경_묶음에도_앞_체험의_변경은_나오지_않는다(live, app, db, itops, agent, monkeypatch):
    from types import SimpleNamespace  # noqa: PLC0415

    from hub.modules.lg import investigate as lginv  # noqa: PLC0415
    from hub.modules.op.investigate import scope_of  # noqa: PLC0415

    monkeypatch.setattr(drill.inv, "SETTLE", timedelta(0))
    monkeypatch.setenv("HUB_DRILL_PER_DAY", "unlimited")
    a = start(itops, "dns").json()["inv_seq"]
    live[0](sleep=once(lambda: down(db, sid="mailauth:own|상|1", asset="mail-relay")))
    with db() as s:
        v = s.get(OpInvestigation, a)
        v.status, v.opened_at = "완료", clock.now() - 40 * MIN
    b = start(itops, "dns").json()["inv_seq"]
    rec(db, "ha", "변경", 38, host="ha")  # 앞 체험의 시간대
    rec(db, "hb", "변경", 25, host="hb")  # 체험 사이
    rec(db, "hc", "변경", 0, host="hc")  # 이번 조사 건을 연 뒤
    plan = SimpleNamespace(window=(clock.now() - 2 * 60 * MIN, clock.now() + 60 * MIN), groups=[])
    with db() as s:
        mine = sorted(x["host"] for x in lginv._unseen(s, plan, scope_of(s.get(OpInvestigation, b))))
        real = sorted(x["host"] for x in lginv._unseen(s, plan, "run:incident:없는-조사"))
    assert mine == ["hb", "hc"] and real == ["ha", "hb", "hc"]


def lives(db, seq_case, live, itops, *, scan: bool, midway_at: int | None = None, app=None):
    """주 경보와 앞 경보가 오고(탐색 경보는 `scan`일 때만) 기다리는 걸음 수와 묶인 경보를 돌려준다."""
    seq = start(itops, seq_case).json()["inv_seq"]
    naps, seen = [], []

    def sleep(_):
        naps.append(1)
        n = len(naps)
        if n == 1:
            down(db, sid="remote:guessed|상|1", asset="remote")
            down(db, sid="remote:fail|중|1", level="중", asset="remote")
            down(db, sid="dlp:send:choi.mj|상|1", asset="desktop")
            if scan:
                down(db, sid="fw:scan-in|상|1", asset="desktop(10.90.20.11)")
        if midway_at == n:
            seen.append(go(app)["called"])

    live[0](sleep=sleep)
    return seq, len(naps), seen


def test_함께_올_경보가_다_와_있으면_더_기다리지_않고_바로_시작한다(live, app, db, itops, agent, monkeypatch):
    monkeypatch.setattr(drill.inv, "SETTLE", timedelta(0))
    seq, n, _ = lives(db, "dlp-stolen", live, itops, scan=True)
    assert n == 1 and len(alerts_of(db, seq)) == 4 and len(agent.calls) == 1


def test_하나가_끝내_안_오면_45초_뒤_온_것만으로_시작하고_그동안_예약_작업이_먼저_가져가지_않는다(live, app, db, itops, agent, monkeypatch):
    monkeypatch.setattr(drill.inv, "SETTLE", timedelta(0))
    seq, n, seen = lives(db, "dlp-stolen", live, itops, scan=False, midway_at=40, app=app)
    assert n == 1 + 45 and seen == [0] and not agent.calls[:0]  # 45초를 채웠고, 40초째 예약 작업은 아무것도 부르지 않았다
    assert alerts_of(db, seq) == ["dlp:send:choi.mj", "remote:fail", "remote:guessed"] and len(agent.calls) == 1


def test_예약_작업이_경보를_가져가는_시간은_기다리는_시간을_덮는다():
    assert drill.HOLD_SEC >= drill.WATCH_SEC + 45 + 10 and drill.WATCH_SEC + 45 < 300  # 방치 정리(5분) 전에 시작한다
