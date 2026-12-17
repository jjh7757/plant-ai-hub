"""아침 점검 날짜는 실제 날짜로 보인다(시연에서 허브 시계가 날짜를 옮겨도).

- 저장 값(`brief_date`·`created_at`)은 옮긴 날짜 그대로 둔다: 대시보드의 "오늘" 판단과 다음 실행의 since가 그 값을 쓴다.
- 화면 API(목록·상세·대시보드)와 메일 제목의 대체 날짜만 `clock.to_real`로 옮긴 폭을 뺀다. 기간 필터는 실제 날짜로 받는다.
- 모델에게 넘기는 자료(`briefing.compose`)의 날짜도 실제 날짜로 바꾼다. 경보 조사 등 다른 목적은 그대로다.
"""

import json
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.mail import mailer

from hub.modules.bf import services as bf
from hub.modules.bf.models import BfBriefing
from hub.modules.lg import gateway, providers
from hub.modules.lg import investigate as inv_lg

from .test_briefing import add_user_alert, alert_refs, itops, morning, post_brief  # noqa: F401  (itops·morning은 픽스처)
from .test_agents import bearer
from .test_investigate import agent, opened, tool  # noqa: F401  (agent는 픽스처)

SHIFT = timedelta(days=34)  # SHOWCASE_TODAY=2027-01-19@2026-12-16


@pytest.fixture()
def shifted():
    """시연 서버처럼 날짜를 34일 옮긴다. 로그인·토큰보다 먼저 옮겨야 세션 시각이 맞는다(테스트 인자의 맨 앞에 둔다)."""
    real = clock._real_ms().date()
    clock.set_today(real + SHIFT)
    yield real
    clock.set_today(None)


def add_stored(db, *pairs):
    """이미 저장된 브리핑(옮긴 날짜·시각)을 넣는다."""
    seqs = []
    with db() as s:
        for i, at in enumerate(pairs):
            b = BfBriefing(brief_date=at.date(), run_id=f"old{i}", agent_cd="ops_morning",
                           body=json.dumps([{"title": f"[IT 운영 아침 점검] {at:%Y-%m-%d}", "lines": []}], ensure_ascii=False),
                           refs="[]", model_used=False, created_at=at)
            s.add(b)
            s.flush()
            seqs.append(b.briefing_seq)
    return seqs


STORED = (datetime(2027, 1, 19, 22, 42, 0), datetime(2027, 1, 20, 15, 38, 0))


def test_list_and_detail_show_real_dates(shifted, db, itops):  # noqa: F811
    s1, s2 = add_stored(db, *STORED)
    lst = itops.get("/api/v1/bf/briefings").json()["briefings"]
    got = {b["briefing_seq"]: (b["brief_date"], b["created_at"]) for b in lst}
    assert got[s1] == ("2026-12-16", "2026-12-16T22:42:00")
    assert got[s2] == ("2026-12-17", "2026-12-17T15:38:00")
    d = itops.get(f"/api/v1/bf/briefings/{s2}").json()
    assert d["brief_date"] == "2026-12-17" and d["created_at"] == "2026-12-17T15:38:00"
    # 저장된 본문 글은 바꾸지 않는다(새 브리핑부터 에이전트가 실제 날짜로 쓴다)
    assert d["sections"][0]["title"] == "[IT 운영 아침 점검] 2027-01-20"
    # 저장 값은 옮긴 날짜 그대로
    with db() as s:
        assert s.get(BfBriefing, s2).brief_date == date(2027, 1, 20)


def test_filter_takes_real_dates(shifted, db, itops):  # noqa: F811
    s1, s2 = add_stored(db, *STORED)
    seqs = lambda q: [b["briefing_seq"] for b in itops.get(f"/api/v1/bf/briefings{q}").json()["briefings"]]  # noqa: E731
    assert seqs("?from=2026-12-17") == [s2]
    assert seqs("?to=2026-12-16") == [s1]
    assert seqs("?from=2026-12-16&to=2026-12-17") == [s2, s1]
    assert seqs("?from=2027-01-19") == []  # 옮긴 날짜로 고르면 나오지 않는다


def test_new_briefing_and_dashboard_and_evidence(shifted, db, client, itops, morning):  # noqa: F811
    add_user_alert(db)
    refs = alert_refs(client, morning["tok"], "r1")
    assert post_brief(client, morning["tok"], "r1", refs, ["P001 계정 로그인 실패 반복"]).status_code == 200
    with db() as s:
        b = s.scalars(select(BfBriefing)).one()
        stored_day, stored_at = b.brief_date, b.created_at
    assert stored_day == clock.today()  # 저장은 옮긴 날짜
    lst = itops.get("/api/v1/bf/briefings").json()["briefings"]
    assert lst[0]["brief_date"] == shifted.isoformat()  # 화면은 실제 오늘
    assert lst[0]["created_at"] == (stored_at - SHIFT).isoformat(timespec="seconds")
    d = itops.get(f"/api/v1/bf/briefings/{lst[0]['briefing_seq']}").json()
    ev = d["evidence"][0]
    assert ev["created_at"].startswith(shifted.isoformat()) and ev["expires_at"] > ev["created_at"]
    assert str(ev["value"]["occurred_at"]).startswith(shifted.isoformat())  # 근거 값 안의 시각도 실제 날짜
    dash = itops.get("/api/v1/sy/dashboard").json()["briefing"]
    assert dash["is_today"] is True and dash["brief_date"] == shifted.isoformat()
    assert dash["created_at"] == lst[0]["created_at"]


def test_subject_fallback_uses_real_date(shifted, db, client, morning):  # noqa: F811
    r = client.post("/agent/v1/briefings", headers=bearer(morning["tok"]),
                    json={"run_id": "r1", "refs": [], "sections": [{"title": "", "lines": ["줄"]}]})
    assert r.status_code == 200, r.text
    sent = [m for m in mailer().sent if m.subject.startswith(bf.DEFAULT_SUBJECT)]
    assert sent and sent[-1].subject == f"{bf.DEFAULT_SUBJECT} {shifted.isoformat()}"


def test_model_input_dates_are_real_for_briefing_only(shifted, db, client, morning):  # noqa: F811
    p = providers.StubProvider()
    gateway.set_provider(p)
    add_user_alert(db)
    refs = alert_refs(client, morning["tok"], "m1")
    demo_day, real_day = clock.today().isoformat(), shifted.isoformat()
    r = client.post("/agent/v1/llm/converse", headers=bearer(morning["tok"]),
                    json={"purpose": "briefing.compose", "run_id": "m1", "data_refs": refs})
    assert r.status_code == 200, r.text
    user = p.calls[-1].user
    assert real_day in user and demo_day not in user
    # 다른 목적(경보 조사 등)이 쓰는 기본 조립은 옮긴 날짜 그대로
    with db() as s:
        plain = gateway.assemble(s, "run:ops_morning:m1", refs, agent_cd="ops_morning")
    assert demo_day in "".join(plain.blocks)


def test_detail_shifted_days(shifted, db, itops):  # noqa: F811
    (s1,) = add_stored(db, STORED[0])
    assert itops.get(f"/api/v1/bf/briefings/{s1}").json()["shifted_days"] == 34
    clock.set_today(None)
    assert itops.get(f"/api/v1/bf/briefings/{s1}").json()["shifted_days"] == 0


def test_incident_model_input_keeps_demo_dates(shifted, app, db, client, itops, agent):  # noqa: F811
    """경보 조사(`incident.compose`)가 모델에 넘기는 자료의 날짜는 옮긴(시연) 날짜 그대로다. 같은 자료를 아침 점검 조립으로 만들면 실제 날짜가 된다."""
    p = providers.StubProvider()
    gateway.set_provider(p)
    run = opened(app, db, agent)
    refs = tool(client, agent, "ops.alerts", run).json()["refs"]
    assert refs
    demo_day, real_day = clock.today().isoformat(), shifted.isoformat()
    r = client.post("/agent/v1/llm/converse", headers=bearer(agent.tok),
                    json={"purpose": "incident.compose", "run_id": run, "data_refs": refs})
    assert r.status_code == 200, r.text
    user = p.calls[-1].user
    assert demo_day in user and real_day not in user
    # 같은 자료를 아침 점검 방식으로 조립하면 실제 날짜가 된다(대조)
    with db() as s:
        scope = f"run:incident:{run}"
        as_briefing = gateway.assemble(s, scope, refs, agent_cd="incident", real_dates=True)
        as_plain = gateway.assemble(s, scope, refs, agent_cd="incident")
    assert real_day in "".join(as_briefing.blocks) and demo_day not in "".join(as_briefing.blocks)
    assert demo_day in "".join(as_plain.blocks)


def test_investigate_material_keeps_demo_dates(shifted, app, db, client, itops, agent):  # noqa: F811
    """단계별 조사(`lg/investigate.py`)가 모델에 보이는 자료 글(`Material.block`)도 옮긴 날짜 그대로다."""
    run = opened(app, db, agent)
    refs = tool(client, agent, "ops.alerts", run).json()["refs"]
    with db() as s:
        m = inv_lg.Material.load(s, f"run:incident:{run}")
        text = "".join(m.block(r)[0] for r in refs)
    assert clock.today().isoformat() in text and shifted.isoformat() not in text
    assert f"{clock.now():%Y-%m-%d %H:%M}" in inv_lg.build_system(3, 3, False)


def test_no_shift_keeps_stored_dates(db, itops):  # noqa: F811
    clock.set_today(None)
    s1, _ = add_stored(db, *STORED)
    lst = itops.get("/api/v1/bf/briefings?from=2027-01-19&to=2027-01-19").json()["briefings"]
    assert [(b["briefing_seq"], b["brief_date"], b["created_at"]) for b in lst] == [(s1, "2027-01-19", "2027-01-19T22:42:00")]
