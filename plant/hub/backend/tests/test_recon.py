"""시스템 간 문서 대사 `OP.RECON`(AI 28 1.3·1.4절): 제조 연동 두 흐름의 빠짐·순번 뒤짐·남음을 상태형 경보로 만든다.
업무 시스템의 IF-AI-09는 가짜 응답(서명 검증)이다. 시계는 시드 바로 뒤로 고정한다(test_watch.py와 같은 까닭)."""

import json
from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code_name

from hub.modules.ifm.models import IfLog
from hub.modules.op import recon
from hub.modules.op.jobs import op_jobs
from hub.modules.op.models import OpAlert
from hub.modules.sy.models import SyJob

from .helpers import FakeSystems, install_read_keys
from .test_investigate import agent, go, itops  # noqa: F401  (픽스처)

MIN = timedelta(minutes=1)
H = timedelta(hours=1)
D = timedelta(days=1)
PATH = "/if/v1/{}/ai/docs"
# 보낸 쪽 S → 받은 쪽 R: 흐름 이름 → (S 시스템, R 시스템, kind)
FLOW = {"wo": ("erp", "mes", "workorder"), "result": ("mes", "erp", "result")}


@pytest.fixture(autouse=True)
def _no_override(request):
    recon.set_override(None)
    if "db" in request.fixturenames:
        with request.getfixturevalue("db")() as s:
            seeded = s.scalar(select(func.max(SyJob.created_at)))
        if seeded is not None:
            clock.set_frozen(seeded + MIN)
    yield
    recon.set_override(None)


class Peers:
    """시스템·kind별 문서 표(`docs[(시스템, kind)][키] = (상태, 순번, 기준 시각)`). 기간은 [since, until]에 기준 시각이 든 것."""

    def __init__(self, db, systems=("erp", "mes")):
        install_read_keys(db, systems)
        self.fake = FakeSystems()
        self.docs: dict[tuple[str, str], dict[str, tuple[str, int | None, datetime | None]]] = {(s, k): {} for s in systems for k in ("workorder", "result")}
        self.down: set[str] = set()
        self.truncate: set[tuple[str, str]] = set()
        self.asked: list[tuple[str, dict]] = []
        for x in systems:
            self.fake.on(x, PATH.format(x), self._make(x))
        self.fake.install()

    def put(self, flow, side, key, status="진행", seq=1, at=None):
        s_sys, r_sys, kind = FLOW[flow]
        self.docs[((s_sys if side == "S" else r_sys), kind)][key] = (status, seq, at)

    def asked_keys(self, system):
        return [b["keys"] for s_, b in self.asked if s_ == system and "keys" in b]

    def asked_window(self, system):
        return [b for s_, b in self.asked if s_ == system and "since" in b]

    def _make(self, sys_):
        def fn(req: httpx.Request):
            assert req.method == "POST"
            body = json.loads(req.content)
            self.asked.append((sys_, body))
            if sys_ in self.down:
                return httpx.Response(503, json={"code": "unavailable", "message": "내려감"})
            table = self.docs[(sys_, body["kind"])]
            if "keys" in body:
                rows = [(k, table[k]) for k in body["keys"] if k in table]
            else:
                lo, hi = datetime.fromisoformat(body["since"]), datetime.fromisoformat(body["until"])
                rows = [(k, v) for k, v in table.items() if v[2] is not None and lo <= v[2] <= hi]
            items = [{"key": k, "status": v[0], "seq": v[1], "at": v[2].isoformat() if v[2] else None} for k, v in sorted(rows)]
            return httpx.Response(200, json={"items": items, "truncated": (sys_, body["kind"]) in self.truncate and "since" in body})
        return fn


def run(db, only="hub:recon:"):
    """한 번 대사한다. 만든 경보를 (점검 ID, 단계, 심각도) 목록으로 돌려준다."""
    clock.set_frozen(clock.now() + timedelta(seconds=1))  # 출처 사건 ID(시각 초)가 겹치지 않게 한 걸음씩 옮긴다
    with db() as s:
        before = {a.alert_seq for a in s.scalars(select(OpAlert))}
        recon.run(s)
    with db() as s:
        return [(a.source_event_id.rsplit("|", 2)[0], a.source_event_id.rsplit("|", 2)[1], code_name(a.severity))
                for a in s.scalars(select(OpAlert).order_by(OpAlert.alert_seq)) if a.alert_seq not in before and a.source_event_id.startswith(only)]


def alerts(db, prefix="hub:recon:"):
    with db() as s:
        return list(s.scalars(select(OpAlert).where(OpAlert.source_event_id.startswith(prefix)).order_by(OpAlert.alert_seq)))


def ago(**kw):
    return clock.now() - timedelta(**kw)


# ---------------------------------------------------------------- 빠짐
def test_빠짐은_R에_키로_다시_물어_창_밖_수신을_거르고_취소_작업지시는_뺀다(db, itops):  # noqa: F811
    p = Peers(db)
    p.put("wo", "S", "W1", at=ago(days=2))
    p.put("wo", "R", "W1", at=ago(days=2))
    p.put("wo", "S", "W2", at=ago(days=3))
    p.put("wo", "R", "W2", at=ago(days=20))  # R 창(8일) 밖에서 받았다: 키로 다시 물어 찾는다
    p.put("wo", "S", "W3", at=ago(days=3))  # 빠짐
    p.put("wo", "S", "W4", status="취소", at=ago(days=3))  # 취소는 뺀다
    assert run(db) == [("hub:recon:wo:missing", "중", "중")]
    assert p.asked_keys("mes") == [["W2", "W3"]]
    a = alerts(db, "hub:recon:wo:missing")[0]
    assert a.category == "허브 감시" and a.sample is False and "MES에 없는 작업지시가 1건" in a.title and "W3" in a.detail
    m = json.loads(a.metrics)
    assert m["count"] == 1 and m["keys"] == ["W3"] and m["level"] == "중"
    assert len(a.source_event_id) <= 100


def test_유예_안의_문서는_보지_않고_창_시작_전의_문서도_보지_않는다(db, itops):  # noqa: F811
    p = Peers(db)
    p.put("wo", "S", "W1", at=ago(minutes=60))  # 유예(120분) 안
    p.put("wo", "S", "W2", at=ago(days=8))  # 조회 기간(7일) 밖
    assert run(db) == []
    w = p.asked_window("erp")[0]
    now = clock.now()
    assert w["until"] == (now - 120 * MIN).isoformat(timespec="seconds") and w["since"] == (now - 7 * D).isoformat(timespec="seconds")
    r = p.asked_window("mes")[0]  # 받은 쪽은 시작을 하루 당기고 끝은 지금
    assert r["since"] == (now - 8 * D).isoformat(timespec="seconds") and r["until"] == now.isoformat(timespec="seconds")


def test_조회_기간이_31일이면_받은_쪽_시작은_31일을_넘지_않는다(db, itops):  # noqa: F811
    p = Peers(db)
    recon.set_override(recon.ReconConfig(lookback_days=31))
    assert run(db) == []
    r = p.asked_window("mes")[0]
    assert datetime.fromisoformat(r["until"]) - datetime.fromisoformat(r["since"]) <= 31 * D


# ---------------------------------------------------------------- 순번 뒤짐
def test_순번이_뒤지면_알리고_같거나_앞서거나_정수가_아니면_알리지_않는다(db, itops):  # noqa: F811
    p = Peers(db)
    for k, s_seq, r_seq in (("W1", 3, 2), ("W2", 2, 2), ("W3", 1, 4), ("W4", None, 1), ("W5", 5, None)):
        p.put("wo", "S", k, seq=s_seq, at=ago(days=2))
        p.put("wo", "R", k, seq=r_seq, at=ago(days=2))
    assert run(db) == [("hub:recon:wo:seq", "중", "중")]
    a = alerts(db, "hub:recon:wo:seq")[0]
    assert json.loads(a.metrics)["keys"] == ["W1"] and "MES에 반영되지 않은 작업지시 변경이 1건" in a.title


# ---------------------------------------------------------------- 남음
def test_남음은_S에_키로_다시_물어도_없고_R이_취소가_아닐_때만이다(db, itops):  # noqa: F811
    p = Peers(db)
    p.put("wo", "R", "X1", at=ago(days=2))  # S에 없다: 남음
    p.put("wo", "R", "X2", status="취소", at=ago(days=2))  # R이 취소: 제외
    p.put("wo", "R", "X3", at=ago(days=2))
    p.put("wo", "S", "X3", at=ago(days=30))  # S에는 창 밖에 있다: 키로 물어 찾는다
    p.put("wo", "R", "X4", at=ago(days=7, hours=12))  # R 기준 시각이 창 밖(7일 전보다 앞): 보지 않는다
    p.put("wo", "R", "X5", at=ago(minutes=30))  # 유예 안: 보지 않는다
    assert run(db) == [("hub:recon:wo:extra", "중", "중")]
    assert p.asked_keys("erp") == [["X1", "X2", "X3"]]
    a = alerts(db, "hub:recon:wo:extra")[0]
    assert json.loads(a.metrics)["keys"] == ["X1"] and "ERP에 없는 작업지시가 MES에 1건 남아 있습니다" in a.title


def test_생산실적_흐름은_MES가_보낸_쪽이고_ERP는_취소_실적을_남음으로_세지_않는다(db, itops):  # noqa: F811
    p = Peers(db)
    p.put("result", "S", "R1", status="종료", seq=2, at=ago(days=1))
    p.put("result", "R", "R1", status="정상", seq=1, at=ago(days=1))  # 순번 뒤짐
    p.put("result", "S", "R2", status="종료", at=ago(days=1))  # 빠짐
    p.put("result", "R", "R3", status="취소", at=ago(days=1))  # 남았지만 취소
    p.put("result", "R", "R4", status="정상", at=ago(days=1))  # 남음
    got = run(db)
    assert sorted(got) == [("hub:recon:result:extra", "중", "중"), ("hub:recon:result:missing", "중", "중"), ("hub:recon:result:seq", "중", "중")]
    assert "ERP에 없는 생산실적이 1건" in alerts(db, "hub:recon:result:missing")[0].title
    assert "ERP에 반영되지 않은 실적 정정이 1건" in alerts(db, "hub:recon:result:seq")[0].title
    assert "MES에 없는 생산실적이 ERP에 1건 남아 있습니다" in alerts(db, "hub:recon:result:extra")[0].title
    with db() as s:  # 연동 기록이 남고 본문은 없다
        logs = list(s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-09")))
        assert logs and {x.account_id for x in logs} == {"hub-to-erp", "hub-to-mes"} and all(x.body is None for x in logs)


# ---------------------------------------------------------------- 상태형 경보
def test_이상이_이어지는_동안은_건수가_바뀌어도_다시_만들지_않고_풀리면_복구_한_건(db, itops):  # noqa: F811
    p = Peers(db)
    for i in range(25):
        p.put("wo", "S", f"W{i:02d}", at=ago(days=2))
    got = run(db)
    assert got == [("hub:recon:wo:missing", "중", "중")]
    m = json.loads(alerts(db, "hub:recon:wo:missing")[0].metrics)
    assert m["count"] == 25 and len(m["keys"]) == 20 and m["keys"][0] == "W00"
    p.put("wo", "S", "W99", at=ago(days=2))  # 건수가 바뀌어도
    assert run(db) == [] and run(db) == []
    p.docs[("erp", "workorder")].clear()  # 풀림
    assert run(db) == [("hub:recon:wo:missing", "정상", "정보")]
    assert run(db) == []
    p.put("wo", "S", "W77", at=ago(days=2))  # 다시 생기면 새 경보
    assert run(db) == [("hub:recon:wo:missing", "중", "중")]
    assert len(alerts(db, "hub:recon:wo:missing")) == 3


def test_상태가_없던_흐름은_정상이면_아무것도_만들지_않는다(db, itops):  # noqa: F811
    Peers(db)
    assert run(db) == [] and alerts(db) == []


def test_중_경보는_즉시_메일이_없고_조사_건은_열지_않는다(app, db, agent, itops):  # noqa: F811
    from hub.modules.op import services as op

    p = Peers(db)
    p.put("wo", "S", "W1", at=ago(days=2))
    assert run(db)
    with db() as s:
        for a in s.scalars(select(OpAlert)):
            a.received_at = clock.now() - 5 * MIN
        r = op.notify_high(s)
    assert r["mailed"] == 0
    assert go(app)["opened"] == 0 and not agent.calls


# ---------------------------------------------------------------- 읽기 실패
def test_한쪽이_실패하면_그_흐름만_건너뛰고_read_중이며_이전_상태를_둔다(db, itops):  # noqa: F811
    p = Peers(db)
    p.put("wo", "S", "W1", at=ago(days=2))  # wo 빠짐
    p.put("result", "S", "R1", at=ago(days=2))  # result 빠짐
    assert sorted(run(db)) == [("hub:recon:result:missing", "중", "중"), ("hub:recon:wo:missing", "중", "중")]
    p.down.add("mes")  # wo의 R와 result의 S가 MES: 두 흐름 모두 읽지 못한다
    p.docs[("erp", "workorder")].clear()  # 읽지 못하는 동안은 풀림도 보지 못한다
    assert sorted(run(db)) == [("hub:recon:result:read", "중", "중"), ("hub:recon:wo:read", "중", "중")]
    assert run(db) == []  # 같은 상태면 다시 알리지 않는다
    p.down.clear()
    assert sorted(run(db)) == [("hub:recon:result:read", "정상", "정보"), ("hub:recon:wo:missing", "정상", "정보"), ("hub:recon:wo:read", "정상", "정보")]


def test_한_흐름만_실패하면_다른_흐름은_그대로_판정한다(db, itops):  # noqa: F811
    p = Peers(db)
    recon.set_override(recon.ReconConfig(flows=("wo", "result")))
    p.docs[("mes", "result")].clear()
    p.put("wo", "S", "W1", at=ago(days=2))
    p.truncate.add(("erp", "result"))  # result의 R(ERP)가 잘린다
    got = sorted(run(db))
    assert got == [("hub:recon:result:read", "중", "중"), ("hub:recon:wo:missing", "중", "중")]
    assert "잘렸습니다" in alerts(db, "hub:recon:result:read")[0].detail


def test_키가_없는_계정과_허용_밖_인터페이스는_읽기_실패로_센다(db, itops):  # noqa: F811
    # 키를 넣지 않았다(PeerUnavailable)
    assert run(db) == [("hub:recon:wo:read", "중", "중"), ("hub:recon:result:read", "중", "중")]


def test_200개씩_나누어_다시_묻는다(db, itops):  # noqa: F811
    p = Peers(db)
    for i in range(450):
        p.put("wo", "S", f"W{i:04d}", at=ago(days=2))
    assert run(db) == [("hub:recon:wo:missing", "중", "중")]
    assert [len(k) for k in p.asked_keys("mes")] == [200, 200, 50]


# ---------------------------------------------------------------- 작업
def test_작업_결과는_한_흐름이라도_못_읽으면_경고이고_꺼_두면_부르지_않는다(db, itops):  # noqa: F811
    from plant_common.jobs import JobContext

    p = Peers(db)

    def ctx(s):
        return JobContext(session=s, job_seq=0, job_name="문서 대사", task_name="OP.RECON", run_seq=0, run_kind="수동", now=clock.now())

    with db() as s:
        assert op_jobs.recon_check(ctx(s)).result is None
    p.down.add("erp")
    with db() as s:
        r = op_jobs.recon_check(ctx(s))
        assert r.result == "경고" and r.errors == 2
    recon.set_override(recon.ReconConfig(enabled=False))
    n = len(p.fake.calls)
    with db() as s:
        assert op_jobs.recon_check(ctx(s)).processed == 0 and len(p.fake.calls) == n


def test_flows에_없는_흐름은_묻지_않는다(db, itops):  # noqa: F811
    p = Peers(db)
    recon.set_override(recon.ReconConfig(flows=("result",)))
    run(db)
    assert {b["kind"] for _, b in p.asked} == {"result"}


def test_작업_행은_매일_06시_40분이다(db):
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "OP.RECON")).one()
        assert code_name(j.job_kind) == "매일" and (j.run_time.hour, j.run_time.minute) == (6, 40) and j.use_yn


# ---------------------------------------------------------------- 설정
def test_설정_기본값과_범위_검사():
    assert recon.parse(None) == recon.ReconConfig(True, ("wo", "result"), 7, 120)
    c = recon.parse({"flows": ["result"], "lookback_days": 31, "grace_min": 1440})
    assert (c.flows, c.lookback_days, c.grace_min) == (("result",), 31, 1440)
    assert recon.parse({"lookback_days": 1, "grace_min": 10}).grace_min == 10
    for bad in ({"x": 1}, {"enabled": "yes"}, {"flows": []}, {"flows": ["wo", "wo"]}, {"flows": ["pms"]}, {"flows": "wo"},
                {"lookback_days": 0}, {"lookback_days": 32}, {"lookback_days": True}, {"lookback_days": 1.5},
                {"grace_min": 9}, {"grace_min": 1441}, {"grace_min": True}):
        with pytest.raises(recon.ReconConfigError):
            recon.parse(bad)
    with pytest.raises(recon.ReconConfigError):
        recon.parse([])


def test_시작_때_설정을_검사한다():
    class S:
        toml = {"op": {"recon": {"grace_min": 5}}}

    with pytest.raises(SystemExit):
        recon.startup_check(S())
    S.toml = {"op": {"recon": {"grace_min": 30}}}
    assert recon.startup_check(S()).grace_min == 30
