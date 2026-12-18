"""시스템 그래프(AI 10): 매니페스트, 자산 카드 선조회(기본 꺼짐), 조사 기록의 판 한 줄, 도구를 허용하지 않은 설치."""

import json
from datetime import timedelta

import httpx

from incident import config
from incident.hubclient import HubClient
from incident.run import run

from .test_incident import RULES, T0
from .test_investigate_loop import PMS, InvHub, asks, call, concludes

GRAPH = {"hash": "3f9a1c0b77e2", "generated_at": "2026-12-16T14:00", "applied_at": "2026-12-16T14:05", "pending": False}


class GraphHub(InvHub):
    """`sys.host`를 받는 허브. `sys`가 None이면 허용하지 않은 설치처럼 403을 준다."""

    def __init__(self, *a, sys_reply=None, **kw):
        super().__init__(*a, **kw)
        self.sys_reply, self.sys_calls = sys_reply, []

    def __call__(self, req):
        if req.url.path.startswith("/agent/v1/tools/sys."):
            body = json.loads(req.content)
            self.sys_calls.append((req.url.path.rsplit("/", 1)[-1], body))
            if self.sys_reply is None:
                return httpx.Response(403, json={"code": "tool_not_granted", "message": "x"})
            return httpx.Response(200, json=self.sys_reply(body))
        return super().__call__(req)


def card(body):
    return {"items": [{"ref": "RG1", "name": "app"}], "refs": ["RG1"], "counts": {"matched": 1, "graph": GRAPH}}


def go(hub, card_on=False):
    job = {"run_id": "a1", "alert_seqs": [1], "first_at": T0.isoformat(), "requested_at": (T0 + timedelta(minutes=2)).isoformat()}
    return run(HubClient("http://hub", "incident", "s", transport=httpx.MockTransport(hub)), RULES, job, card=card_on)


def test_매니페스트는_1_4_0이고_sys_도구_넷을_요청한다():
    m = json.loads((config.AGENT_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert m["version"] == "1.6.0" and {"sys.map", "sys.host", "sys.reach", "sys.where"} <= set(m["tools"])


def test_카드는_기본_꺼짐이라_sys를_부르지_않는다():
    hub = GraphHub(PMS, [asks(call(1)), concludes()], sys_reply=card)
    out = go(hub)
    assert hub.sys_calls == [] and out.inv.conclusion
    assert "data_refs" in hub.invs[0] and "RG1" not in hub.invs[0]["data_refs"]
    assert not any("시스템 구성 자료" in x for s in out.sections for x in s["lines"])


def test_카드를_켜면_자산의_sys_host_ref가_첫_자료에_들어간다():
    hub = GraphHub(PMS, [asks(call(1)), concludes()], sys_reply=card)
    out = go(hub, True)
    assert hub.sys_calls[0][0] == "sys.host" and hub.sys_calls[0][1]["args"] == {"name": "pms"} and hub.invs[0]["data_refs"][-1] == "RG1"
    proc = next(s for s in out.sections if "조사 과정" in s["title"])
    assert any("판 3f9a1c0b77e2" in x and "만든 시각 2026-12-16T14:00" in x for x in proc["lines"])


def test_도구를_허용하지_않은_설치는_카드를_건너뛰고_그대로_돈다():
    hub = GraphHub(PMS, [asks(call(1)), concludes()], sys_reply=None)
    out = go(hub, True)
    assert len(hub.sys_calls) == 1  # 한 번 물어보고 403이면 더 묻지 않는다
    assert out.inv.conclusion and "RG1" not in json.dumps(hub.invs[0])
    assert not any("시스템 구성 자료" in x for s in out.sections for x in s["lines"])


def test_그래프에_없는_이름은_카드가_아니다():
    hub = GraphHub(PMS, [asks(call(1)), concludes()], sys_reply=lambda b: {"items": [{"ref": "RX"}], "refs": ["RX"], "counts": {"matched": 0, "graph": GRAPH}})
    go(hub, True)
    assert "RX" not in hub.invs[0]["data_refs"]


def test_모델이_고른_sys_조회에서도_판을_적는다():
    hub = GraphHub(PMS, [asks(call(1, "sys.reach", src="pms", dst="db")), concludes()], sys_reply=card)
    out = go(hub)
    proc = next(s for s in out.sections if "조사 과정" in s["title"])
    assert any("판 3f9a1c0b77e2" in x for x in proc["lines"])


# ---------------------------------------------------------------- 구성표(AI 10 8.1절 table)


def table_reply(n=3, **counts):
    refs = [f"RT{i}" for i in range(n)]
    return lambda body: {"items": [{"ref": r} for r in refs], "refs": refs, "counts": {"matched": n, "graph": GRAPH, **counts}}


def go_table(hub):
    job = {"run_id": "a1", "alert_seqs": [1], "first_at": T0.isoformat(), "requested_at": (T0 + timedelta(minutes=2)).isoformat()}
    return run(HubClient("http://hub", "incident", "s", transport=httpx.MockTransport(hub)), RULES, job, table=True)


def test_구성표를_켜면_sys_map_결과_전부가_첫_자료에_들어간다():
    hub = GraphHub(PMS, [asks(call(1)), concludes()], sys_reply=table_reply(3))
    out = go_table(hub)
    assert [c[0] for c in hub.sys_calls] == ["sys.map"] and hub.sys_calls[0][1]["args"] == {}
    assert hub.invs[0]["data_refs"][-3:] == ["RT0", "RT1", "RT2"] and out.inv.conclusion
    proc = next(s for s in out.sections if "조사 과정" in s["title"])
    assert any("판 3f9a1c0b77e2" in x for x in proc["lines"])


def test_구성표가_잘렸으면_쓰지_않는다():
    """서버가 빠진 표는 없는 편이 낫다(모델이 목록에 없는 서버를 '없는 서버'로 읽을 수 있다)."""
    for reply in (table_reply(3, cut=2), lambda b: {"items": [{"ref": "R1"}], "refs": ["R1"], "counts": {"matched": 5, "graph": GRAPH}}):
        hub = GraphHub(PMS, [asks(call(1)), concludes()], sys_reply=reply)
        out = go_table(hub)
        assert out.inv.conclusion and not any(r.startswith("RT") or r == "R1" for r in hub.invs[0]["data_refs"])


def test_구성표도_도구를_허용하지_않은_설치는_건너뛴다():
    hub = GraphHub(PMS, [asks(call(1)), concludes()], sys_reply=None)
    out = go_table(hub)
    assert len(hub.sys_calls) == 1 and out.inv.conclusion


def test_구성표와_카드는_함께_넣지_않는다():
    hub = GraphHub(PMS, [asks(call(1)), concludes()], sys_reply=card)
    job = {"run_id": "a1", "alert_seqs": [1], "first_at": T0.isoformat(), "requested_at": (T0 + timedelta(minutes=2)).isoformat()}
    run(HubClient("http://hub", "incident", "s", transport=httpx.MockTransport(hub)), RULES, job, card=True, table=True)
    assert [c[0] for c in hub.sys_calls] == ["sys.host"]
