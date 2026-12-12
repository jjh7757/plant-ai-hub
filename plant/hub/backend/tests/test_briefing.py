"""브리핑 마무리(bf): 가명 토큰 되돌리기(그 실행 범위만), IT-OPS 메일, 감사 `브리핑발송`, 예약 작업 `OPS.MORNING`."""

import json

import httpx
import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.jobs import run_job
from plant_common.mail import Mail, SmtpMailer, mailer, set_mailer

from hub.modules.ag import services as agsvc
from hub.modules.bf.models import BfBriefing
from hub.modules.bf import services as bf
from hub.modules.op.models import OpAlert
from hub.modules.sy.models import SyJob

from .test_agents import MORNING, bearer, events, get_token, register_install
from .test_agents import FakeAgent as _HelpdeskFake  # noqa: F401  (서명 검증 방식을 따른다)


@pytest.fixture()
def itops(make_user, login):
    make_user("120015", ["EMP", "IT-OPS"], name="서동민")
    make_user("120016", ["EMP", "IT-OPS"], name="이보안")
    make_user("150012", ["EMP"], name="김도윤", email="kdy@example.invalid")
    return login("120015")


@pytest.fixture()
def morning(itops, client):
    secret = register_install(itops, MORNING)
    return {"secret": secret, "tok": get_token(client, "ops_morning", secret)}


def add_user_alert(db, user_ref="150012"):
    now = clock.now()
    with db() as s:
        s.add(OpAlert(source=code("1041", "VPN"), source_event_id="v1", severity=code("1040", "중"), title="업무시간 밖 로그인 실패 반복",
                      user_ref=user_ref, occurred_at=now, grade=2, sample=True, received_at=now))


def alert_refs(client, tok, run_id):
    r = client.post("/agent/v1/tools/ops.alerts", headers=bearer(tok), json={"run_id": run_id, "args": {"min_severity": "하"}})
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert items and items[0]["user"] == "P001"
    return r.json()["refs"]


def post_brief(client, tok, run_id, refs, lines):
    return client.post("/agent/v1/briefings", headers=bearer(tok), json={
        "run_id": run_id, "refs": refs,
        "sections": [{"title": "[IT 운영 아침 점검] 2027-01-19 (화)", "lines": ["상 0 · 중 1 · 하 0"]},
                     {"title": "중", "lines": lines, "table": {"columns": ["시스템", "건수"], "rows": [["erp", 1]]}}]})


def test_reveal_only_in_scope_and_mail_to_itops(client, db, morning):
    add_user_alert(db)
    refs = alert_refs(client, morning["tok"], "r1")
    # 같은 사람이 다른 실행에서도 P001을 받는다: 다른 실행의 대응표는 이 브리핑에 쓰이지 않는다
    other = client.post("/agent/v1/tools/ops.alerts", headers=bearer(morning["tok"]),
                        json={"run_id": "r2", "args": {"min_severity": "하"}})
    assert other.status_code == 200
    r = post_brief(client, morning["tok"], "r1", refs, ["P001 계정 로그인 실패 반복 (R1)", "P002는 이 실행에 없는 토큰", "C001도 없음"])
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["send_result"] == "기록만" and out["recipients"] == 2 and out["sent"] == 2
    sent = [m for m in mailer().sent if m.subject.startswith("[IT 운영")]
    assert {m.to for m in sent} == {"120015@example.invalid", "120016@example.invalid"}  # IT-OPS만. 일반 직원은 받지 않는다
    body = sent[0].body
    assert "김도윤(150012) 계정 로그인 실패 반복" in body  # 이 실행의 P001은 성명과 사번으로
    assert "P002" in body and "C001" in body  # 대응표에 없으면 토큰 그대로
    assert "시스템 | 건수" in body and "erp | 1" in body
    assert sent[0].subject == "[IT 운영 아침 점검] 2027-01-19 (화)"
    # 저장된 본문은 토큰 그대로다
    with db() as s:
        b = s.scalars(select(BfBriefing)).one()
        assert "P001" in b.body and "김도윤" not in b.body
        assert b.send_result == "기록만" and json.loads(b.recipients) == ["120015", "120016"]
    ev = events(db, "브리핑발송")
    assert len(ev) == 1 and ev[0].result == "기록만"
    detail = json.loads(ev[0].detail)
    assert detail["revealed_tokens"] == 1 and detail["sent"] == 2
    assert "kdy@example.invalid" not in ev[0].detail and "김도윤" not in ev[0].detail  # 감사에는 건수·사번만


def test_reveal_text_unit(client, db, morning):
    add_user_alert(db)
    alert_refs(client, morning["tok"], "r1")
    with db() as s:
        out, n = bf.reveal_text(s, "run:ops_morning:r1", "P001, P001, C009")
        assert n == 2 and out.startswith("김도윤(150012), 김도윤(150012)") and out.endswith("C009")
        assert bf.reveal_text(s, "run:ops_morning:zzz", "P001") == ("P001", 0)


def test_mail_failure_keeps_briefing(client, db, morning):
    class Broken:
        def send(self, mail: Mail):
            raise OSError("relay down")

    set_mailer(Broken())
    r = post_brief(client, morning["tok"], "r9", [], ["줄"])
    assert r.status_code == 200
    assert r.json()["send_result"] == "실패" and r.json()["failed"] == 2
    with db() as s:
        assert s.scalars(select(BfBriefing)).one().send_result == "실패"
    assert events(db, "브리핑발송")[0].result == "실패"


def test_no_recipients(client, db, make_user, login):
    make_user("120015", ["EMP", "IT-OPS"], name="서동민", email="")
    itops = login("120015")
    secret = register_install(itops, MORNING)
    tok = get_token(client, "ops_morning", secret)
    r = post_brief(client, tok, "r1", [], ["줄"])
    assert r.status_code == 200 and r.json()["send_result"] == "수신자없음"


def test_smtp_marks_sent(client, db, morning, monkeypatch):
    sent = []
    monkeypatch.setattr(SmtpMailer, "send", lambda self, mail: sent.append(mail))
    set_mailer(SmtpMailer("127.0.0.1", 2525))
    r = post_brief(client, morning["tok"], "r1", [], ["줄"])
    assert r.json()["send_result"] == "발송" and len(sent) == 2


class RunCatcher:
    def __init__(self, secret):
        self.key = agsvc.derive_agent_sign_key(secret)
        self.calls = []

    def __call__(self, req: httpx.Request):
        from plant_common.integration.signing import signature, split_url

        path, query = split_url(str(req.url))
        h = req.headers
        ok = signature(self.key, h["X-Hub-Timestamp"], h["X-Hub-Request-Id"], "POST", path, query, req.content) == h["X-Hub-Signature"]
        self.calls.append((path, ok, json.loads(req.content)))
        return httpx.Response(200 if ok else 401, json={"ok": True})


def job_seq(db):
    with db() as s:
        return s.scalars(select(SyJob).where(SyJob.task_name == "OPS.MORNING")).one().job_seq


def test_job_seeded_daily_0730(db):
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "OPS.MORNING")).one()
        assert j.run_time.strftime("%H:%M") == "07:30" and j.use_yn


def test_job_notifies_agent(client, db, morning):
    c = RunCatcher(morning["secret"])
    agsvc.set_agent_transport(httpx.MockTransport(c))
    run_job(job_seq(db), manual_by=0, params={"since": (clock.now()).replace(hour=0, minute=0, second=0).isoformat()})
    path, ok, body = c.calls[0]
    assert path == "/run" and ok and body["run_id"].startswith("m") and body["since"].endswith("T00:00:00")
    # 두 번째: 지난 브리핑이 있으면 그 시각부터(48시간 이내)
    post_brief(client, morning["tok"], "r1", [], ["줄"])
    run_job(job_seq(db), manual_by=0)
    assert c.calls[1][2]["since"] != body["since"]


def test_job_fails_when_agent_unreachable_or_missing(client, db, itops):
    from hub.modules.sy.models import SyJobRun

    run_job(job_seq(db), manual_by=0)  # 설치된 에이전트가 없다
    with db() as s:
        r = s.scalars(select(SyJobRun).order_by(SyJobRun.run_seq.desc())).first()
        assert r.hub_result == "실패" and "설치" in (r.hub_detail or "")
    secret = register_install(itops, MORNING)
    agsvc.set_agent_transport(httpx.MockTransport(lambda req: (_ for _ in ()).throw(httpx.ConnectError("x"))))
    run_job(job_seq(db), manual_by=0)
    with db() as s:
        r = s.scalars(select(SyJobRun).order_by(SyJobRun.run_seq.desc())).first()
        assert r.hub_result == "실패" and "연결" in (r.hub_detail or "")


def test_pick_since():
    from datetime import datetime, timedelta

    from hub.modules.bf.jobs.bf_jobs import pick_since

    now = datetime(2027, 1, 19, 7, 30)
    assert pick_since(None, now) == now - timedelta(hours=24)
    assert pick_since(now - timedelta(days=5), now) == now - timedelta(hours=48)
    assert pick_since(None, now, "2027-01-18T00:00:00") == datetime(2027, 1, 18)
