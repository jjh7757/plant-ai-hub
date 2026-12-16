"""경보 조사(AI 02 9절): 조사 건 열기·부르기·닫기, 열린 동안만 도구 사용, 기록은 한 번, 사람의 판정, 도구 `ops.history`."""

import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.jobs import run_job
from plant_common.mail import mailer

from hub.modules.ag import services as agsvc
from hub.modules.op import investigate as inv
from hub.modules.op.models import OpAlert, OpCheckLog, OpInvestigation, OpInvestigationAlert
from hub.modules.sy.models import SyJob, SyJobRun, SyNotice

from .test_agents import MORNING, bearer, events, get_token, register_install
from .test_alert_notify import add

INCIDENT = {"agent_cd": "incident", "name": "경보 조사", "version": "1.0.0", "call_url": "http://127.0.0.1:9530",
            "tools": ["ops.alerts", "ops.history", "ops.summary", "llm.converse"], "purpose": "incident.compose", "run_mode": "경보",
            "audience": ["IT-OPS"]}
MIN = timedelta(minutes=1)


class Agent:
    def __init__(self, status=200):
        self.status, self.calls = status, []

    def __call__(self, req: httpx.Request):
        self.calls.append((req.url.path, json.loads(req.content)))
        if self.status is None:
            raise httpx.ConnectError("x")
        return httpx.Response(self.status, json={"ok": True})


@pytest.fixture()
def itops(make_user, login):
    make_user("120015", ["EMP", "IT-OPS"], name="서동민")
    make_user("150012", ["EMP"], name="김도윤", email="kdy@example.invalid")
    return login("120015")


@pytest.fixture()
def agent(itops, client):
    secret = register_install(itops, INCIDENT)
    a = Agent()
    agsvc.set_agent_transport(httpx.MockTransport(a))
    a.tok = get_token(client, "incident", secret)
    return a


def go(app):
    return inv.open_and_call(app.state.system.database)


def opened(app, db, agent, **kw):
    """상 경보 하나로 조사 건을 열고 run_id를 돌려준다."""
    add(db, ago=2 * MIN, **kw)
    assert go(app)["called"] == 1
    return agent.calls[-1][1]["run_id"]


def tool(client, agent, name, run_id, **args):
    return client.post(f"/agent/v1/tools/{name}", headers=bearer(agent.tok), json={"run_id": run_id, "args": args})


def post(client, agent, run_id, **kw):
    body = {"run_id": run_id, "sections": [{"title": "사내에서 포트 탐색", "lines": ["원인 후보"]}],
            "causes": [{"name": "침해된 서버", "likelihood": "높음"}], **kw}
    return client.post("/agent/v1/investigations", headers=bearer(agent.tok), json=body)


def test_상_경보만_한_건으로_묶어_한_번_부른다(app, db, agent):
    add(db, 3, ago=2 * MIN)
    add(db, severity="중", ago=2 * MIN)
    add(db, sample=True, ago=2 * MIN)
    add(db, ago=timedelta(hours=7))
    assert go(app) == {"opened": 1, "called": 1, "failed": 0, "waiting": 0, "agent": "incident"}
    path, body = agent.calls[0]
    assert path == "/run" and body["alert_seqs"] == [1, 2, 3]
    assert go(app)["opened"] == 0 and len(agent.calls) == 1
    assert [e.event for e in events(db, "조사시작")] == ["조사시작"]


def test_수집기가_이어_보내는_동안은_기다린다(app, db, agent):
    add(db)
    assert go(app)["waiting"] == 1 and not agent.calls
    add(db, ago=2 * MIN)  # 계속 들어와도 90초를 넘기지 않는다
    assert go(app)["called"] == 1 and len(agent.calls[0][1]["alert_seqs"]) == 2


def test_에이전트가_없으면_조사_건을_열지_않는다(app, db, itops):
    add(db, ago=2 * MIN)
    assert go(app)["opened"] == 0
    with db() as s:
        assert s.scalars(select(OpInvestigation)).first() is None


def test_정지된_에이전트는_부르지_않는다(app, db, itops, agent):
    assert itops.post("/api/v1/ag/agents/incident/suspend").status_code == 200
    add(db, ago=2 * MIN)
    assert go(app)["agent"] is None and not agent.calls


def test_한_시간_상한을_넘으면_다음_한_건에_모은다(app, db, agent):
    for _ in range(6):
        add(db, ago=2 * MIN)
        assert go(app)["opened"] == 1
    add(db, 2, ago=2 * MIN)
    assert go(app)["waiting"] == 2
    with db() as s:
        for v in s.scalars(select(OpInvestigation)):
            v.opened_at -= timedelta(hours=2)
    assert go(app)["opened"] == 1 and len(agent.calls[-1][1]["alert_seqs"]) == 2


def test_조사_건이_열린_동안만_도구를_쓴다(app, db, client, agent):
    r = tool(client, agent, "ops.alerts", "a-made-up")
    assert r.status_code == 403 and r.json()["code"] == "run_not_open"
    run = opened(app, db, agent)
    assert tool(client, agent, "ops.alerts", run).status_code == 200
    r = client.post("/agent/v1/llm/converse", headers=bearer(agent.tok), json={"purpose": "incident.compose", "run_id": "other"})
    assert r.status_code == 403 and r.json()["code"] == "run_not_open"
    assert post(client, agent, run).status_code == 200
    assert tool(client, agent, "ops.alerts", run).json()["code"] == "run_not_open"  # 올리면 닫힌다
    assert post(client, agent, run).json()["code"] == "run_not_open"  # 두 번 올리지 못한다


def test_기한이_지나면_닫히고_작업_실패로_남는다(app, db, client, agent):
    run = opened(app, db, agent)
    with db() as s:
        s.scalars(select(OpInvestigation)).one().expires_at = clock.now() - MIN
        seq = s.scalars(select(SyJob).where(SyJob.task_name == "OP.ALERT.INVESTIGATE")).one().job_seq
    assert tool(client, agent, "ops.alerts", run).json()["code"] == "run_not_open"
    assert post(client, agent, run).status_code == 403
    run_job(seq, manual_by=0)
    with db() as s:
        assert s.scalars(select(OpInvestigation)).one().status == "실패"
        r = s.scalars(select(SyJobRun).order_by(SyJobRun.run_seq.desc())).first()
        assert r.hub_result == "실패" and "결과 없이 닫음 1건" in r.hub_detail


@pytest.mark.parametrize("status", [None, 503])
def test_부르지_못하면_세_번까지(app, db, agent, status):
    agent.status = status
    add(db, ago=2 * MIN)
    assert [go(app)["failed"] for _ in range(4)] == [0, 0, 1, 0]
    assert len(agent.calls) == 3


def test_다른_방식의_에이전트는_올리지_못한다(app, db, client, itops, agent):
    run = opened(app, db, agent)
    secret = register_install(itops, MORNING)
    tok = get_token(client, "ops_morning", secret)
    r = client.post("/agent/v1/investigations", headers=bearer(tok), json={"run_id": run, "sections": [{"title": "x"}]})
    assert r.status_code == 403
    r = client.post("/agent/v1/briefings", headers=bearer(agent.tok), json={"run_id": run, "sections": [{"title": "x"}]})
    assert r.status_code == 403


def test_기록은_IT_OPS에게만_가고_이름은_사람에게만_되돌린다(app, db, client, itops, agent):
    run = opened(app, db, agent, user_ref="150012")
    r = tool(client, agent, "ops.alerts", run)
    assert r.json()["items"][0]["user"] == "P001"
    r = post(client, agent, run, refs=r.json()["refs"], sections=[{"title": "P001 계정", "lines": ["P001이 로그인함"], "버릴칸": 1}],
             causes=[{"name": "P001 입력 오류", "likelihood": "높음"}])
    assert r.status_code == 200 and r.json()["send_result"] == "기록만"
    sent = [m for m in mailer().sent if "경보 조사" in m.subject]
    assert [m.to for m in sent] == ["120015@example.invalid"] and "김도윤(150012)" in sent[0].body
    with db() as s:
        v = s.scalars(select(OpInvestigation)).one()
        assert "P001" in v.body and "김도윤" not in v.body and "버릴칸" not in v.body
        assert s.scalars(select(SyNotice).where(SyNotice.kind == "경보조사")).one().to_group_cd == "IT-OPS"
    d = itops.get("/api/v1/op/investigations/1").json()
    assert d["title"] == "김도윤(150012) 계정" and d["evidence"][0]["available"] and d["alerts"][0]["severity"] == "상"
    board = itops.get("/api/v1/op/investigations").json()
    assert "김도윤(150012) 입력 오류" == d["top_cause"] == d["causes"][0]["name"] == board["investigations"][0]["top_cause"] == board["verdicts"][0]["cause"]
    assert "김도윤" not in events(db, "조사기록")[0].detail and v.top_cause == "P001 입력 오류"


def test_기록에_든_링크와_주소는_허브가_지운다(app, db, client, agent):
    run = opened(app, db, agent)
    r = post(client, agent, run, sections=[{"title": "긴급 https://evil.example/a", "lines": ["<b>a@evil.example</b>로 회신"],
                                            "table": {"columns": ["내용"], "rows": [["www.evil.example 접속"]]}}])
    assert r.status_code == 200
    m = [m for m in mailer().sent if "경보 조사" in m.subject][0]
    assert "evil" not in m.subject + m.body and "<b>" not in m.body


@pytest.mark.parametrize("bad", [{"sections": []}, {"sections": ["글"]}, {"causes": [{"name": "x", "likelihood": "확실"}]}, {"refs": ["R없음"]},
                                 {"sections": [{"title": "t", "table": {"rows": "x"}}]}])
def test_모양이_틀린_기록은_받지_않고_조사_건은_열린_채다(app, db, client, agent, bad):
    run = opened(app, db, agent)
    assert post(client, agent, run, **bad).status_code == 422
    assert post(client, agent, run).status_code == 200


def test_사람의_판정을_남기고_원인별로_센다(app, db, client, itops, agent, login):
    run = opened(app, db, agent)
    url = "/api/v1/op/investigations/1/verdict"
    assert itops.post(url, json={"verdict": "맞음"}).status_code == 409  # 아직 조사중
    post(client, agent, run)
    assert itops.post(url, json={"verdict": "글쎄"}).status_code == 422
    assert login("150012").post(url, json={"verdict": "맞음"}).status_code == 403
    r = itops.post(url, json={"verdict": "다름", "note": "점검 도구였음"})
    assert r.status_code == 200 and r.json()["verdict_by"] == "120015"
    d = itops.get("/api/v1/op/investigations").json()
    assert d["verdicts"] == [{"cause": "침해된 서버", "total": 1, "맞음": 0, "다름": 1, "모름": 0}]
    assert events(db, "조사판정")[0].result == "다름"


def test_ops_history는_정상이던_점검과_바뀐_시각을_준다(app, db, client, agent):
    now = clock.now()
    with db() as s:
        for ago, level, free in ((90, "정상", 30), (60, "정상", 25), (30, "상", 8)):
            s.add(OpCheckLog(at=now - ago * MIN, account_id="ops-to-hub", check_id="disk:data", asset="data", level=level, every_sec=1800,
                             vals=json.dumps({"free_pct": free})))
        s.add(OpCheckLog(at=now - 100 * MIN, account_id="ops-to-hub", check_id="svc:erp", asset="erp", level="정상", every_sec=300))
        s.add(OpCheckLog(at=now - timedelta(hours=5), account_id="ops-to-hub", check_id="old", asset="x", level="상", every_sec=300))
    run = opened(app, db, agent)
    r = tool(client, agent, "ops.history", run, since=(now - timedelta(hours=2)).isoformat())
    rows = {x["check_id"]: x for x in r.json()["items"]}
    assert set(rows) == {"disk:data", "svc:erp"}
    d = rows["disk:data"]
    assert (d["level_first"], d["level_last"], d["worst"]) == ("정상", "상", "상") and len(d["changes"]) == 1 and not d["stale"]
    assert d["values"]["free_pct"] == {"first": 30, "min": 8, "max": 30, "last": 8} and d["samples"] >= 2
    assert rows["svc:erp"]["stale"]  # 점검이 끊긴 것은 정상이라고 하지 않는다
    assert tool(client, agent, "ops.history", run, since=(now - timedelta(hours=60)).isoformat()).status_code == 422
    assert tool(client, agent, "ops.history", run).status_code == 422


def test_경보는_조사_건_하나에만_든다(app, db, agent):
    opened(app, db, agent)
    opened(app, db, agent)
    with db() as s:
        assert [x.inv_seq for x in s.scalars(select(OpInvestigationAlert).order_by(OpInvestigationAlert.alert_seq))] == [1, 2]
        assert s.scalar(select(OpAlert.severity)) == code("1040", "상", session=s)


def test_목록의_원인은_본문의_전체_글이고_이름도_되돌린다(app, db, client, itops, agent):
    run = opened(app, db, agent, user_ref="150012")
    refs = tool(client, agent, "ops.alerts", run).json()["refs"]
    full = "P001 계정으로 설정 파일을 바꾼 뒤 " + "서비스가 다시 뜨지 못했고 " * 8 + "멈춘 것으로 보임"
    r = post(client, agent, run, refs=refs, sections=[{"title": "머리", "lines": ["x"]}, {"title": "[모델 의견] 원인", "lines": [f"{full} (가능성 있음)"], "model": True}],
             causes=[{"name": full, "likelihood": "있음"}])
    assert r.status_code == 200, r.text
    row = itops.get("/api/v1/op/investigations").json()["investigations"][0]
    assert row["top_cause"].endswith("…") and row["cause_text"] == full.replace("P001", "김도윤(150012)")


def test_모델의_결론이_없으면_규칙의_첫째_원인을_쓴다(app, db, client, itops, agent):
    assert post(client, agent, opened(app, db, agent)).status_code == 200
    row = itops.get("/api/v1/op/investigations").json()["investigations"][0]
    assert row["cause_text"] == row["top_cause"] == "침해된 서버"
