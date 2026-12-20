"""퇴직자 계정 대조 `OP.ACCOUNTS`(AI 26 1.2·1.3절): 퇴직자 계정이 업무 시스템에 살아 있으면 상태형 경보를 만든다.
업무 시스템의 IF-AI-04는 가짜 응답(서명 검증)이다."""

import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from hub.modules.ifm.models import IfLog
from hub.modules.op import accounts, watch
from hub.modules.op.models import OpAlert
from hub.modules.sy.models import SyEmp, SyJob

from .helpers import FakeSystems, install_read_keys
from .test_investigate import agent, go, itops  # noqa: F401  (픽스처)

H = timedelta(hours=1)
PATH = "/if/v1/{}/ai/accounts/retired"


@pytest.fixture(autouse=True)
def _no_override():
    accounts.set_override(None)
    yield
    accounts.set_override(None)


def emp(db, no, status="퇴직", ago=timedelta(days=3)):
    with db() as s:
        s.add(SyEmp(emp_no=no, emp_name=f"이름{no}", work_status=code("2003", status, session=s), src_changed_at=clock.now() - ago,
                    synced_at=clock.now()))


class Peers:
    """시스템별 계정 상태 표(`state[sys][사번] = (status, last_login_at)`, 없는 사번은 exists=False)."""

    def __init__(self, db, systems=("erp", "pms", "mes", "gw")):
        install_read_keys(db, systems)
        self.fake = FakeSystems()
        self.state = {x: {} for x in systems}
        self.down: set[str] = set()
        self.asked: dict[str, list[list[str]]] = {x: [] for x in systems}
        for x in systems:
            self.fake.on(x, PATH.format(x), self._make(x))
        self.fake.install()

    def _make(self, sys_):
        def fn(req: httpx.Request):
            assert req.method == "POST"
            nos = json.loads(req.content)["emp_nos"]
            self.asked[sys_].append(nos)
            if sys_ in self.down:
                return httpx.Response(503, json={"code": "unavailable", "message": "내려감"})
            items = []
            for n in nos:
                st = self.state[sys_].get(n)
                items.append({"emp_no": n, "exists": st is not None, "status": st[0] if st else None, "last_login_at": st[1] if st else None})
            return httpx.Response(200, json={"items": items})
        return fn


def run(db, only="hub:retired:"):
    """한 번 대조한다. 만든 경보를 (점검 ID, 단계, 심각도) 목록으로 돌려준다."""
    clock.set_frozen(clock.now() + timedelta(seconds=1))  # 출처 사건 ID(시각 초)가 겹치지 않게 한 걸음씩 옮긴다
    with db() as s:
        before = {a.alert_seq for a in s.scalars(select(OpAlert))}
        accounts.run(s)
    with db() as s:
        return [(a.source_event_id.rsplit("|", 2)[0], a.source_event_id.rsplit("|", 2)[1], code_name(a.severity))
                for a in s.scalars(select(OpAlert).order_by(OpAlert.alert_seq)) if a.alert_seq not in before and a.source_event_id.startswith(only)]


def alerts(db, prefix="hub:retired:"):
    with db() as s:
        return list(s.scalars(select(OpAlert).where(OpAlert.source_event_id.startswith(prefix)).order_by(OpAlert.alert_seq)))


# ---------------------------------------------------------------- 대상
def test_유예_안의_퇴직자와_재직자와_조회_기간_밖은_묻지_않는다(db, itops):  # noqa: F811
    p = Peers(db)
    emp(db, "R1", ago=timedelta(days=3))
    emp(db, "R2", ago=29 * H)  # 유예(30시간) 안
    emp(db, "A1", status="재직", ago=timedelta(days=3))
    emp(db, "R3", ago=timedelta(days=400))  # 조회 기간(365일) 밖
    with db() as s:
        assert list(accounts.targets(s, clock.now(), accounts.AccountsConfig())) == ["R1"]
    assert run(db) == []
    assert all(q == ["R1"] for x in p.asked for q in p.asked[x]) and len(p.asked["erp"]) == 1


def test_대상이_없으면_업무_시스템을_부르지_않는다(db, itops):  # noqa: F811
    p = Peers(db)
    emp(db, "R2", ago=29 * H)
    assert run(db) == [] and not p.fake.calls


# ---------------------------------------------------------------- 상태형 경보
def test_살아_있으면_상_한_건_다음_날_같으면_없고_멈추면_복구(db, itops):  # noqa: F811
    p = Peers(db)
    emp(db, "R1")
    p.state["gw"]["R1"] = ("사용", None)
    p.state["pms"]["R1"] = ("중지", None)
    p.state["erp"]["R1"] = ("잠김", None)  # 잠김도 이상
    got = run(db)
    assert sorted(got) == [("hub:retired:erp:R1", "상", "상"), ("hub:retired:gw:R1", "상", "상")]
    assert run(db) == [] and run(db) == []
    p.state["gw"]["R1"] = ("중지", None)
    del p.state["erp"]["R1"]  # 계정이 사라짐
    assert sorted(run(db)) == [("hub:retired:erp:R1", "정상", "정보"), ("hub:retired:gw:R1", "정상", "정보")]
    assert run(db) == []
    p.state["gw"]["R1"] = ("사용", None)  # 다시 살아나면 새 경보
    assert run(db) == [("hub:retired:gw:R1", "상", "상")]
    a = alerts(db, "hub:retired:gw")
    assert [x.category for x in a] == ["허브 감시"] * 3 and a[0].user_ref == "R1" and a[0].asset == "gw" and a[0].sample is False
    assert "그룹웨어" in a[0].title and "이름" not in (a[0].detail + a[0].title + (a[0].metrics or ""))  # 이름은 싣지 않는다
    assert len(a[0].source_event_id) <= 100


def test_퇴직_뒤_로그인이_있으면_문구를_더한다(db, itops):  # noqa: F811
    p = Peers(db)
    emp(db, "R1", ago=timedelta(days=3))
    emp(db, "R2", ago=timedelta(days=3))
    after = (clock.now() - timedelta(days=1)).isoformat(timespec="seconds")
    before = (clock.now() - timedelta(days=9)).isoformat(timespec="seconds")
    p.state["erp"]["R1"] = ("사용", after)
    p.state["erp"]["R2"] = ("사용", before)
    run(db)
    a = {x.user_ref: x for x in alerts(db, "hub:retired:erp")}
    assert "퇴직 처리 뒤 로그인 기록이 있습니다" in a["R1"].detail and "퇴직 처리 뒤 로그인 기록이 있습니다" not in a["R2"].detail


def test_재직으로_돌아오면_복구하고_조회_기간을_넘긴_것은_그대로_둔다(db, itops):  # noqa: F811
    p = Peers(db, ("erp",))
    accounts.set_override(accounts.AccountsConfig(systems=("erp",)))
    emp(db, "R1")
    emp(db, "R2")
    p.state["erp"] = {"R1": ("사용", None), "R2": ("사용", None)}
    assert len(run(db)) == 2
    with db() as s:
        s.get(SyEmp, "R1").work_status = code("2003", "재직", session=s)  # 복직
        s.get(SyEmp, "R2").src_changed_at = clock.now() - timedelta(days=500)  # 조회 기간을 넘김
    assert run(db) == [("hub:retired:erp:R1", "정상", "정보")]
    assert run(db) == []


def test_상_경보라서_IT_OPS에게_바로_가고_조사_건은_열지_않는다(app, db, agent, itops):  # noqa: F811
    from hub.modules.op import services as op

    p = Peers(db)
    emp(db, "R1")
    p.state["mes"]["R1"] = ("사용", None)
    assert run(db)
    with db() as s:
        for a in s.scalars(select(OpAlert)):
            a.received_at = clock.now() - 5 * timedelta(minutes=1)
        r = op.notify_high(s)
    assert r["new"] == 1 and r["mailed"] == 1
    assert go(app)["opened"] == 0 and not agent.calls


# ---------------------------------------------------------------- 읽기 실패
def test_한_시스템이_실패하면_그_시스템만_중_알리고_이전_상태를_둔다(db, itops):  # noqa: F811
    p = Peers(db)
    emp(db, "R1")
    p.state["gw"]["R1"] = ("사용", None)
    p.state["pms"]["R1"] = ("사용", None)
    assert len(run(db)) == 2
    p.down.add("gw")
    p.state["gw"]["R1"] = ("중지", None)  # 실패하는 동안은 읽지 못하므로 복구도 없다
    assert run(db) == [("hub:retired:gw:read", "중", "중")]
    assert run(db) == []  # 같은 상태면 다시 알리지 않는다
    p.down.clear()
    got = sorted(run(db))
    assert got == [("hub:retired:gw:R1", "정상", "정보"), ("hub:retired:gw:read", "정상", "정보")]
    with db() as s:  # 읽지 못한 동안 만든 `상` 경보가 없고, pms 판정은 그대로다
        assert not s.scalars(select(OpAlert).where(OpAlert.source_event_id.startswith("hub:retired:pms:read"))).first()


def test_읽기_실패와_계정_없음_허용_밖_인터페이스는_실패로_센다(db, itops):  # noqa: F811
    emp(db, "R1")  # 키를 넣지 않았다(PeerUnavailable)
    assert run(db) == [(f"hub:retired:{x}:read", "중", "중") for x in ("erp", "pms", "mes", "gw")]


def test_200명씩_나누어_묻는다(db, itops):  # noqa: F811
    p = Peers(db, ("erp",))
    accounts.set_override(accounts.AccountsConfig(systems=("erp",)))
    for i in range(450):
        emp(db, f"R{i:04d}")
    p.state["erp"]["R0449"] = ("사용", None)
    assert run(db) == [("hub:retired:erp:R0449", "상", "상")]
    assert [len(q) for q in p.asked["erp"]] == [200, 200, 50]
    with db() as s:  # 연동 기록이 남고 본문은 없다
        logs = list(s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-04")))
        assert len(logs) == 3 and all(x.account_id == "hub-to-erp" and x.body is None for x in logs)


def test_systems에_없는_시스템은_묻지_않고_꺼_두면_아무것도_안_한다(db, itops):  # noqa: F811
    p = Peers(db)
    emp(db, "R1")
    p.state["gw"]["R1"] = ("사용", None)
    accounts.set_override(accounts.AccountsConfig(systems=("erp",)))
    assert run(db) == [] and not p.asked["gw"] and p.asked["erp"]
    accounts.set_override(accounts.AccountsConfig(enabled=False))
    n = len(p.fake.calls)
    with db() as s:
        assert accounts.run(s)["skipped"] and len(p.fake.calls) == n


def test_OP_WATCH는_퇴직자_경보를_건드리지_않는다(db, itops):  # noqa: F811
    p = Peers(db)
    emp(db, "R1")
    p.state["erp"]["R1"] = ("사용", None)
    run(db)
    with db() as s:
        r = watch.run(s)
    assert r["recovered"] == 0
    with db() as s:
        assert s.scalars(select(SyJob).where(SyJob.task_name == "OP.ACCOUNTS")).one().use_yn is True


def test_작업_행은_매일_06시_30분이다(db):
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "OP.ACCOUNTS")).one()
        assert code_name(j.job_kind) == "매일" and (j.run_time.hour, j.run_time.minute) == (6, 30) and j.use_yn


# ---------------------------------------------------------------- 설정
def test_설정_기본값과_범위_검사():
    c = accounts.parse(None)
    assert c == accounts.AccountsConfig(True, ("erp", "pms", "mes", "gw"), 30, 365)
    assert accounts.parse({"systems": ["gw"], "retired_grace_hours": 720, "retired_lookback_days": 3650}).systems == ("gw",)
    for bad in ({"x": 1}, {"enabled": "yes"}, {"systems": []}, {"systems": ["erp", "erp"]}, {"systems": ["hub"]}, {"systems": "erp"},
                {"retired_grace_hours": 0}, {"retired_grace_hours": 721}, {"retired_grace_hours": True}, {"retired_grace_hours": 1.5},
                {"retired_lookback_days": 0}, {"retired_lookback_days": 3651}):
        with pytest.raises(accounts.AccountsConfigError):
            accounts.parse(bad)
    with pytest.raises(accounts.AccountsConfigError):
        accounts.parse([])


def test_시작_때_설정을_검사한다():
    class S:
        toml = {"op": {"accounts": {"retired_grace_hours": 0}}}

    with pytest.raises(SystemExit):
        accounts.startup_check(S())
    S.toml = {"op": {"accounts": {"retired_grace_hours": 12}}}
    assert accounts.startup_check(S()).retired_grace_hours == 12
