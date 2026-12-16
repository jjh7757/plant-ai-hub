"""조사 화면에서 바로 하는 조치(AI 02 9.8절): 요청, 실행기, 조치 서버 호출, 결과."""

import json
from datetime import timedelta
from urllib.parse import urlsplit

import httpx
import pytest
from sqlalchemy import update

from plant_common import clock
from plant_common.integration import client as ifclient
from plant_common.integration.signing import derive_sign_key, verify

from hub.modules.ap import executor
from hub.modules.ifm import keys
from hub.modules.op.models import OpAction
from hub.modules.tl import peers

from .helpers import EXEC_KEY
from .test_agents import events
from .test_investigate_todo import AT, alert, rec, steps
from .test_investigation_archive import itops, run_cli, sample, write  # noqa: F401

RAW = {a: f"{a}-raw-key-0123456789" for a in ("hub-to-ops", "hubx-to-ops")}


class Ops:
    """조치 서버 흉내. 서명과 계정을 검증한다."""

    def __init__(self):
        self.active, self.calls, self.fail, self.down = [], [], None, False

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("down")
        path, acct = urlsplit(str(req.url)).path, req.headers["X-IF-Account"]
        assert acct == ("hubx-to-ops" if req.method == "POST" else "hub-to-ops")
        verify(dict(req.headers), req.content, [derive_sign_key(RAW[acct])], method=req.method, path=path, query=req.url.query)
        if path == "/if/v1/ops/state":
            return httpx.Response(200, json={"label": "시험 방화벽", "can": ["주소차단"], "active": self.active, "sessions": [], "errors": [], "x": 1})
        self.calls.append(json.loads(req.content))
        return self.fail or httpx.Response(200, json={"result": "ok", "verified": True})


@pytest.fixture()
def ops(db):
    with db() as s:
        keys.ifkey_input(s, "hub-to-ops", RAW["hub-to-ops"])
        keys.ifkey_input(s, "hubx-to-ops", RAW["hubx-to-ops"], exec_key=EXEC_KEY)
    o = Ops()
    ifclient.set_transport(httpx.MockTransport(o))
    yield o
    ifclient.set_transport(None)


@pytest.fixture()
def url(tmp_path, run_cli, itops):  # noqa: F811
    ok = {"host": "remote", "src": "10.0.0.9", "src_name": "outside"}
    view = {"shown": steps("접속 주소를 방화벽에서 차단하십시오.", "본인이 아니면 계정을 잠그십시오."), "alerts": [alert("remote")], "turn_items": [],
            "evidence": [rec("rec.logins", "R1", at=AT + "01", action="실패", **ok), rec("rec.logins", "R2", at=AT + "31", user="ext01", action="성공", **ok)]}
    write(tmp_path, "a.json", sample(view=view))
    assert run_cli(tmp_path) == 0
    return f"/api/v1/op/investigations/{itops.get('/api/v1/op/investigations').json()['investigations'][0]['inv_seq']}/actions"


BLOCK = {"kind": "주소차단", "op": "적용", "target": "10.0.0.9", "minutes": 60}


def test_누르면_실행기가_한_번_실행하고_결과가_남는다(ops, url, itops, db):  # noqa: F811
    a = itops.post(url, json=BLOCK).json()
    assert (a["state"], a["target"], a["minutes"]) == ("대기", "10.0.0.9", 60) and ops.calls == []  # 허브 서버는 실행하지 않는다
    assert itops.post(url, json=BLOCK).status_code == 409  # 두 번 눌러도 한 건
    assert executor.run_once(EXEC_KEY) == [(f"action:{a['action_seq']}", "성공")] and executor.run_once(EXEC_KEY) == []
    assert ops.calls == [{"action_no": a["action_seq"], "kind": "주소차단", "op": "적용", "target": "10.0.0.9", "minutes": 60, "requested_by": "120015"}]
    assert itops.get(f"/api/v1/op/actions/{a['action_seq']}").json()["state"] == "성공"
    ops.active = [{"kind": "주소차단", "target": "10.0.0.9", "left_sec": 3599}]
    d = itops.get(url).json()
    assert d["device"]["connected"] and d["device"]["active"] == ops.active and "x" not in d["device"]
    assert [(x["op"], x["by"], x["state"]) for x in d["log"]] == [("적용", "서동민", "성공")]
    u = itops.post(url, json={**BLOCK, "op": "해제"}).json()
    assert executor.run_once(EXEC_KEY) == [(f"action:{u['action_seq']}", "성공")] and ops.calls[-1]["op"] == "해제" and ops.calls[-1]["minutes"] is None
    assert [e.result for e in events(db, "조치요청")] == ["성공", "성공"] and len(events(db, "조치실행")) == 2


def test_이_조사에_나온_대상만_받는다(ops, url, itops, login):  # noqa: F811
    for bad in ({"target": "10.0.0.1"}, {"kind": "서버분리"}, {"op": "삭제"}, {"minutes": 99999}, {"minutes": None}, {"minutes": True}, {"target": None}):
        assert itops.post(url, json={**BLOCK, **bad}).status_code == 422, bad
    assert login("150012").post(url, json=BLOCK).status_code == 403 and login("150012").get(url).status_code == 403
    assert itops.post("/api/v1/op/investigations/999/actions", json=BLOCK).status_code == 404 and itops.get("/api/v1/op/actions/999").status_code == 404
    assert itops.post(url, json={"kind": "계정잠금", "op": "적용", "target": "ext01", "minutes": 60}).json()["minutes"] is None
    assert executor.run_once(EXEC_KEY)[0][1] == "성공" and len(ops.calls) == 1


def test_거절과_끊김은_실패로_적고_다시_부르지_않는다(ops, url, itops, db):  # noqa: F811
    ops.fail = httpx.Response(409, json={"code": "protected", "message": "막으면 복구할 길까지 끊기는 주소입니다."})
    a = itops.post(url, json=BLOCK).json()
    assert executor.run_once(EXEC_KEY)[0][1] == "실패" and executor.run_once(EXEC_KEY) == [] and len(ops.calls) == 1
    assert "복구할 길" in itops.get(f"/api/v1/op/actions/{a['action_seq']}").json()["message"]
    ops.down = True
    b = itops.post(url, json=BLOCK).json()
    assert executor.run_once(EXEC_KEY)[0][1] == "실패"
    assert "지금 상태를 확인" in itops.get(f"/api/v1/op/actions/{b['action_seq']}").json()["message"]  # 막았는지 모르는 것을 안 됐다고 하지 않는다
    d = itops.get(url).json()["device"]
    assert d["connected"] is False and d["can"] == [] and d["errors"]
    assert [e.result for e in events(db, "조치실패")] == ["protected", "connection_error"]


def test_오래된_요청은_실행하지_않는다(ops, url, itops, db):  # noqa: F811
    a = itops.post(url, json=BLOCK).json()
    with db() as s:
        s.execute(update(OpAction).values(requested_at=clock.now() - timedelta(minutes=6)))
    assert executor.run_once(EXEC_KEY) == [] and ops.calls == []
    assert itops.get(f"/api/v1/op/actions/{a['action_seq']}").json()["state"] == "실패"


def test_허브_서버는_조치_계정을_쓸_수_없다(ops, db):
    with db() as s, pytest.raises(PermissionError):
        peers.call(s, "hubx-to-ops", "IF-AI-32", "POST", "/if/v1/ops/act", payload={})
    assert ops.calls == []


def test_키가_없으면_연결되지_않았다고_한다(url, itops):  # noqa: F811
    d = itops.get(url).json()["device"]
    assert d["connected"] is False and d["errors"] == ["조치 서버가 연결되어 있지 않습니다."]
