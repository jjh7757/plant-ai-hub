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
