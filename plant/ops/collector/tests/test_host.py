"""서버 CPU·메모리: exporter 응답 → 판정."""

import httpx
import pytest
from .conftest import at

from plantcollect.checks.host import NotExporter, check_hosts, parse
from plantcollect.config import Config
from plantcollect.runner import Hooks, run_cycle, status_report

GB = 1024 ** 3


def linux(idle: float, free: float = 8, total: float = 16, cores: int = 4) -> str:
    cpu = "".join(f'node_cpu_seconds_total{{cpu="{i}",mode="idle"}} {idle}\nnode_cpu_seconds_total{{cpu="{i}",mode="user"}} 12.5\n' for i in range(cores))
    return f"# TYPE node_cpu_seconds_total counter\n{cpu}node_memory_MemAvailable_bytes {free * GB:.12e}\nnode_memory_MemTotal_bytes {total * GB:.12e}\n"


WINDOWS = ('windows_cpu_time_seconds_total{core="0,0",mode="idle"} 100.5\nwindows_cpu_time_seconds_total{core="0,0",mode="privileged"} 9\n'
           'windows_cpu_time_seconds_total{core="0,1",mode="idle"} 99.5\nwindows_memory_available_bytes 1.073741824e+09\n'
           'windows_memory_physical_total_bytes 4.294967296e+09\nwindows_memory_physical_free_bytes 1\n')


class Server:
    """시각과 논 시간을 손으로 움직이는 가짜 서버."""

    def __init__(self, cfg: Config, **kw):
        cfg.hosts = [("srv1", "http://srv1.test:9100/metrics")]
        self.cfg, self.prev, self.t, self.idle, self.kw, self.status = cfg, {}, 1000.0, 50_000.0, kw, 200

    def after(self, sec: float, busy: float, **kw) -> dict:
        self.t += sec
        self.idle += sec * (1 - busy / 100)
        body = linux(self.idle, **{**self.kw, **kw})
        res = check_hosts(self.cfg, self.prev, transport=httpx.MockTransport(lambda r: httpx.Response(self.status, text=body)), clock=lambda: self.t)
        return {r.check_id.rsplit(":", 1)[1]: r for r in res}


def test_두_운영체제의_지표를_읽는다():
    assert parse(linux(10, free=4, total=16)) == {"idle": 40, "cores": 4, "mem_free": 4 * GB, "mem_total": 16 * GB}
    assert parse(WINDOWS) == {"idle": 200, "cores": 2, "mem_free": GB, "mem_total": 4 * GB}


@pytest.mark.parametrize("text", ["<html>로그인</html>", "", 'node_cpu_seconds_total{cpu="0",mode="idle"} 1\n', "node_memory_MemTotal_bytes nope\n"])
def test_exporter가_아닌_응답은_정상이_아니다(text):
    with pytest.raises(NotExporter):
        parse(text)


def test_CPU는_두_번째부터_알고_세_번_이어져야_알린다(cfg):
    s = Server(cfg)
    first = s.after(0, 0)
    assert "cpu" not in first and first["up"].level == "정상" and first["mem"].metrics["mem_pct"] == 50.0
    assert s.after(300, 25)["cpu"].metrics["cpu_pct"] == 25.0
    assert [s.after(300, 95)["cpu"].level for _ in range(4)] == ["정상", "정상", "중", "중"]
    assert s.after(300, 40)["cpu"].level == "정상"
    assert [s.after(300, 95)["cpu"].level for _ in range(2)] == ["정상", "정상"]  # 처음부터 다시 센다


def test_재부팅하거나_오래_쉬었으면_CPU를_판정하지_않는다(cfg):
    s = Server(cfg)
    s.after(0, 0)
    s.idle = 5.0  # 재부팅: 누적이 0부터 다시
    assert "cpu" not in s.after(300, 0)
    assert "cpu" in s.after(300, 0)
    assert "cpu" not in s.after(3600, 0)  # 수집기가 한 시간 쉬었다
    assert "cpu" not in s.after(3, 0)  # 손으로 바로 다시 돌렸다
    assert "cpu" not in s.after(300, 0, cores=8)


def test_메모리_경계(cfg):
    s = Server(cfg)
    got = {free: s.after(300, 0, free=free, total=100)["mem"].level for free in (50, 10, 9.9, 5, 4.9)}
    assert got == {50: "정상", 10: "정상", 9.9: "중", 5: "중", 4.9: "상"}


def test_응답이_없으면_CPU와_메모리는_모른다(cfg):
    s = Server(cfg)
    s.after(0, 0)
    s.status = 503
    r = s.after(300, 0)
    assert list(r) == ["up"] and r["up"].failed and r["up"].fail_threshold == 2 and "503" in r["up"].detail


def test_한_주기에서_지난_값이_상태_파일에_남는다(cfg, state):
    s = Server(cfg)

    def host(c, prev):
        s.prev = prev
        return list(s.after(300, 10).values())

    def run(minute):
        run_cycle(cfg, state, now=at(minute), only={"host"}, send=False, hooks=Hooks(host=host))
        return {c["check_id"]: c for c in status_report(cfg, state, at(minute))["checks"]}

    assert set(run(0)) == {"host:srv1:up", "host:srv1:mem"}
    assert state.data["host_prev"]["srv1"]["cores"] == 4
    got = run(5)
    assert got["host:srv1:cpu"]["metrics"]["cpu_pct"] == 10.0 and got["host:srv1:cpu"]["every_sec"] == 300
    # 응답이 끊기면 CPU·메모리 줄은 지우지 않고 점검 시각만 늙는다(허브가 "수집 안 됨"으로 본다)
    s.status = 503
    got = run(10)
    assert got["host:srv1:cpu"]["age_sec"] == 300 and got["host:srv1:up"]["level"] == "정상"
    assert got["host:srv1:up"]["age_sec"] == 300  # 한 번 실패: 아직 알리지 않지만, 정상을 확인한 시각은 지난번이다
    assert run(15)["host:srv1:up"]["level"] == "상"
    # 설정에서 지운 서버는 사라진다
    cfg.hosts = [("srv2", "http://srv2.test/metrics")]
    run_cycle(cfg, state, now=at(20), only={"host"}, send=False, hooks=Hooks(host=lambda c, prev: []))
    assert not status_report(cfg, state, at(20))["checks"]


def test_한_번도_확인하지_못한_서버를_정상이라고_하지_않는다(cfg, state):
    s = Server(cfg)
    s.status = 503
    seen = []
    for m in (0, 5):
        run_cycle(cfg, state, now=at(m), only={"host"}, send=False, hooks=Hooks(host=lambda c, prev: list(s.after(300, 0).values())))
        seen.append([(c["check_id"], c["level"]) for c in status_report(cfg, state, at(m))["checks"]])
    assert seen == [[], [("host:srv1:up", "상")]]


def test_설정하지_않으면_돌지_않는다(cfg, state):
    assert run_cycle(cfg, state, now=at(0), only={"host"}, send=False).ran == []
    assert Config.from_env({"PLANTCOLLECT_HOSTS": "dc01=http://10.0.0.1:9182/metrics"}).hosts == [("dc01", "http://10.0.0.1:9182/metrics")]


# ---- Windows 서비스 상태(AI 25 3절) ----

AD = ["NTDS", "DNS", "Kdc", "Netlogon", "W32Time"]


def win_services(**states: float) -> str:
    """windows_exporter 응답 견본: CPU·메모리 + 서비스마다 state 줄 여럿(실행 줄 값만 우리가 읽는다). 서비스 이름은 소문자로 나온다."""
    lines = ""
    for svc, running in states.items():
        for st in ("running", "stopped", "start pending"):
            v = running if st == "running" else (0 if running else 1) if st == "stopped" else 0
            lines += f'windows_service_state{{name="{svc.lower()}",state="{st}"}} {v}\n'
    lines += 'windows_service_state{name="spooler",state="running"} 0\n'
    return WINDOWS + lines


def svc_run(cfg: Config, body: str, services: dict | None = None):
    cfg.hosts = [("dc01", "http://dc01.test:9182/metrics")]
    cfg.host_services = {"dc01": AD} if services is None else services
    res = check_hosts(cfg, {}, transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body)), clock=lambda: 1000.0)
    return {r.check_id: r for r in res}


def test_서비스가_실행_중이면_정상(cfg):
    res = svc_run(cfg, win_services(NTDS=1, DNS=1, Kdc=1, Netlogon=1, W32Time=1))
    svc = {k: v for k, v in res.items() if ":svc:" in k}
    assert sorted(svc) == sorted(f"host:dc01:svc:{s}" for s in AD)
    assert {r.level for r in svc.values()} == {"정상"} and all(r.asset == "dc01" and r.source == "서버점검" for r in svc.values())
    assert "host:dc01:mem" in res and "host:dc01:up" in res  # 기존 점검은 그대로


def test_멈춘_서비스는_상이고_두_번_이어져야_한다(cfg):
    res = svc_run(cfg, win_services(NTDS=1, DNS=0, Kdc=1, Netlogon=1, W32Time=1))
    d = res["host:dc01:svc:DNS"]
    assert d.level == "상" and d.failed and d.fail_threshold == 2 and "DNS" in d.title and d.ok_title
    assert res["host:dc01:svc:NTDS"].level == "정상"  # 설정에 없는 서비스(spooler)는 보지 않는다
    assert not [k for k in res if "spooler" in k.lower()]


def test_지표에_없는_서비스는_중(cfg):
    res = svc_run(cfg, win_services(NTDS=1, DNS=1, Kdc=1, Netlogon=1))  # W32Time 없음
    w = res["host:dc01:svc:W32Time"]
    assert w.level == "중" and not w.failed and "지표 없음" in w.title


def test_서비스_이름은_대소문자를_가리지_않고_service_라벨도_읽는다(cfg):
    body = WINDOWS + 'windows_service_state{service="NTDS",state="running"} 1\nwindows_service_state{service="NTDS",state="stopped"} 0\n'
    res = svc_run(cfg, body, {"dc01": ["ntds"]})
    assert res["host:dc01:svc:ntds"].level == "정상"


def test_Linux_지표인데_서비스를_설정하면_중_한_건(cfg):
    res = svc_run(cfg, linux(100), {"dc01": AD})
    svcs = {k: r for k, r in res.items() if "svc" in k}
    assert list(svcs) == ["host:dc01:svcs"] and svcs["host:dc01:svcs"].level == "중" and "설정 확인" in svcs["host:dc01:svcs"].title


def test_서비스를_설정하지_않으면_서비스_점검이_없다(cfg):
    res = svc_run(cfg, win_services(NTDS=0), {})
    assert not [k for k in res if "svc" in k]


def test_서버가_응답하지_않으면_서비스는_판정하지_않는다(cfg):
    cfg.hosts, cfg.host_services = [("dc01", "http://dc01.test:9182/metrics")], {"dc01": AD}
    res = check_hosts(cfg, {}, transport=httpx.MockTransport(lambda r: httpx.Response(503)), clock=lambda: 1.0)
    assert [r.check_id for r in res] == ["host:dc01:up"]


def test_멈춘_서비스는_두_번째에_알리고_되살아나면_복구(cfg, state):
    cfg.hosts, cfg.host_services = [("dc01", "http://dc01.test:9182/metrics")], {"dc01": ["NTDS"]}
    body = {"v": win_services(NTDS=0)}

    def host(c, prev):
        return check_hosts(c, prev, transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body["v"])), clock=lambda: 1000.0)
    hooks = Hooks(host=host)
    assert run_cycle(cfg, state, now=at(0), only={"host"}, send=False, hooks=hooks).new_events == []
    ev = run_cycle(cfg, state, now=at(5), only={"host"}, send=False, hooks=hooks, force=True).new_events
    assert [(e["severity"], e["source_event_id"].split("|")[0]) for e in ev] == [("상", "host:dc01:svc:NTDS")]
    body["v"] = win_services(NTDS=1)
    ev = run_cycle(cfg, state, now=at(10), only={"host"}, send=False, hooks=hooks, force=True).new_events
    assert [(e["severity"], e["source_event_id"].split("|")[0]) for e in ev] == [("정보", "host:dc01:svc:NTDS")]
    # 설정에서 서비스를 빼면 지금 상태에서도 빠진다
    cfg.host_services = {}
    run_cycle(cfg, state, now=at(15), only={"host"}, send=False, hooks=Hooks(host=lambda c, prev: []), force=True)
    assert not [k for k in status_report(cfg, state, at(15))["checks"] if ":svc" in k["check_id"]]


def test_서비스_설정을_읽는다():
    env = {"PLANTCOLLECT_HOSTS": "dc01=http://10.0.0.1:9182/metrics,web=http://10.0.0.2:9100/metrics", "PLANTCOLLECT_HOST_SERVICES": "dc01=NTDS|DNS|Kdc"}
    assert Config.from_env(env).host_services == {"dc01": ["NTDS", "DNS", "Kdc"]}
    assert Config.from_env({}).host_services == {}


@pytest.mark.parametrize("text", ["dc01", "dc01=", "dc01=NTDS||DNS", "=NTDS", "dc01=NTDS|ntds", "dc01=ND TS", "dc01=NTDS,dc01=DNS", "dc01=NTDS|", "web=NTDS"])
def test_서비스_설정_형식이_틀리면_멈춘다(text):
    from plantcollect.config import ConfigError
    with pytest.raises(ConfigError):
        Config.from_env({"PLANTCOLLECT_HOSTS": "dc01=http://10.0.0.1:9182/metrics", "PLANTCOLLECT_HOST_SERVICES": text})  # web은 HOSTS에 없다
