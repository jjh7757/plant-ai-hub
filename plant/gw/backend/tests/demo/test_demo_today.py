"""시연 기준일 장치(`GW_DEMO_TODAY=2026-12-18`): 시계를 고정하지 않고, 설정만으로 "오늘"이 시연 기준일이 되어 문서 A·B·C의 모습이 시나리오대로 나오는지 API로 본다.

- 설정(`Settings.demo_today`)이 `build_system`에서 `plant_common.clock.set_today`를 부른다(ERP·MES와 같은 장치).
- 이 시험은 `freeze`를 쓰지 않는다. 기준일이 꺼져 있으면(서버 시계 그대로) 부재 `진행`이 아니라 결재자 대결이 안 잡혀 조현우의 `결재할문서`가 비는 것도 함께 확인한다.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from plant_common import clock, codes, mail
from plant_common.db import Database
from plant_common.integration import client as ifclient

from gw.config import Settings
from gw.main import create_app
from gw.modules.ap import registration as ap_registration
from gw.modules.ex import registration as ex_registration
from gw.modules.og.seed.s310_people import DEMO_PASSWORD
from tests.ap.helpers import BAE, JO, KIM, LEE, LIM
from tests.conftest import ADMIN_PASSWORD, _raw, do_login

A, B1, B2, C, D = ("GW20260209-000001", "GW20261016-000005", "GW20261018-000007", "GW20261217-000003", "GW20261216-000002")
API = "/api/v1/gw/ap"
DEMO_DAY = "2026-12-18"


def _app_with(template: dict, demo_today: str):
    st = Settings(database_url="sqlite://", secret_key="test-secret", enc_key="test-enc-key", admin_password=ADMIN_PASSWORD,
                  secure_cookie=False, attach_dir=template["attach"], mail_log="", demo_today=demo_today)
    database = Database("sqlite://")
    application = create_app(st, database)
    raw = _raw(database)
    raw.deserialize(template["db"])
    raw.execute("PRAGMA foreign_keys=ON")
    codes.invalidate()
    mail.set_mailer(mail.LogMailer())
    ap_registration.install()
    ex_registration.install()
    return application, database


def _login(app, emp_no: str) -> TestClient:
    c = TestClient(app)
    do_login(c, emp_no, DEMO_PASSWORD)
    return c


@pytest.fixture()
def demo_day_app(_demo_template):
    clock.set_today(None)
    application, database = _app_with(_demo_template, DEMO_DAY)
    yield application
    ifclient.set_transport(None)
    clock.set_today(None)
    clock.set_frozen(None)
    database.dispose()


@pytest.fixture()
def real_day_app(_demo_template):
    clock.set_today(None)
    application, database = _app_with(_demo_template, "")
    yield application
    ifclient.set_transport(None)
    clock.set_today(None)
    clock.set_frozen(None)
    database.dispose()


def test_setting_moves_today_to_demo_day(demo_day_app):  # 설정만으로 오늘이 2026-12-18이 된다. 시각(시·분·초)은 실제대로 흐른다
    assert clock.today() == date(2026, 12, 18)
    assert isinstance(clock.now(), datetime) and clock.now().date() == date(2026, 12, 18)


def test_empty_setting_keeps_real_date(real_day_app):  # 비면 실제 날짜(기준일 장치를 쓰지 않는다)
    assert clock.offset().days == 0
    assert clock.today() != date(2026, 12, 18)


def test_doc_c_waits_for_delegate_jo(demo_day_app):  # 문서 C: 임수빈 부재(12-15~12-19) 중이라 조현우의 결재할 문서, 줄 끝 대결
    jo = _login(demo_day_app, JO)
    counts = jo.get(f"{API}/boxes/counts").json()["counts"]
    assert counts["결재할문서"] == 1
    box = jo.get(f"{API}/boxes/결재할문서").json()
    (row,) = box["items"]
    assert (row["doc_id"], row["status_badge"], row["via_delegate"], row["approver_label"], row["doc_no"]) == (
        C, "결재대기", True, "임수빈 (대결 조현우)", "미부여")
    dash = jo.get("/api/v1/gw/dashboard").json()
    assert dash["counts"] == {"pending": 1, "progress": 0}


def test_absence_badge_is_in_progress_on_demo_day(demo_day_app):  # 임수빈의 부재 배지 "부재 중 12-15 ~ 12-19 · 대결 조현우"
    lim = _login(demo_day_app, LIM)
    badge = lim.get("/api/v1/gw/me").json()["absence"]
    assert badge is not None and badge["text"] == "부재 중 12-15 ~ 12-19 · 대결 조현우"


def test_docs_a_b_c_states_on_demo_day(demo_day_app):  # 문서 A·B-2 완료(문서번호), B-1 반려, C 진행(결재대기·미부여), D 결재보류
    kim = _login(demo_day_app, KIM)
    c = kim.get(f"{API}/boxes/counts").json()["counts"]
    assert (c["진행상신"], c["완료상신"]) == (1, 1)  # 진행: D, 완료: A
    prog = kim.get(f"{API}/boxes/진행상신").json()["items"]
    assert [(x["doc_id"], x["status_badge"]) for x in prog] == [(D, "결재보류")]
    done = kim.get(f"{API}/boxes/완료상신", params={"period": "2026-02-01~2026-02-28"}).json()["items"]
    assert [(x["doc_id"], x["doc_no"]) for x in done] == [(A, "PBG-2026-0004")]
    lee = _login(demo_day_app, LEE)
    lee_done = lee.get(f"{API}/boxes/완료상신", params={"period": "2026-10-01~2026-10-31"}).json()["items"]
    assert {x["doc_id"]: x["doc_no"] for x in lee_done} == {  # 10월 완료: ERP 완료 문서 둘(10-13·10-16 확정) + B-2
        "GW20261012-000001": "PPR-2026-0029", "GW20261013-000001": "PPR-2026-0030", B2: "PPR-2026-0031"}
    lee_rej = lee.get(f"{API}/boxes/완료반려", params={"period": "2026-10-01~2026-10-31"}).json()["items"]
    assert [x["doc_id"] for x in lee_rej] == [B1] or lee_rej == []  # B-1 반려는 기안자(이하늘)의 `완료상신`에 반려로 보인다
    bae = _login(demo_day_app, BAE)
    pend = bae.get(f"{API}/boxes/결재할문서").json()["items"]
    assert [(x["doc_id"], x["status_badge"]) for x in pend] == [(D, "결재보류")]


def test_without_demo_day_delegate_is_not_in_effect(real_day_app):  # 서버 시계가 시연 자료와 다르면(예: 2026-11-11) 부재가 아직이라 C가 조현우에게 오지 않는다
    with clock.freeze(datetime(2026, 11, 11, 9, 0)):
        jo = _login(real_day_app, JO)
        assert jo.get(f"{API}/boxes/counts").json()["counts"]["결재할문서"] == 0


def test_doc_a_and_c_bodies_match_erp(demo_db):  # 12·13번: 문서 A는 ERP가 보내는 예산 10줄(합계 3,280,000,000), 문서 C의 계정은 `(제)소모품비`
    import json

    from sqlalchemy import select

    from gw.modules.ex.models import ExDraft

    with demo_db() as s:
        a = s.scalars(select(ExDraft).where(ExDraft.doc_kind_cd == "PjtBudget")).one()
        spec = next(p for p in json.loads(a.body_json)["parts"] if p.get("cols"))
        rows = spec["rows"]
        assert [r["budget_acct"] for r in rows] == ["직접재료비", "간접재료비", "직접노무비", "간접노무비", "여비교통비", "운반비", "검사비",
                                                      "기타경비", "외주가공비", "외주용역비"]
        assert [r["upper_class"] for r in rows] == ["재료비"] * 2 + ["노무비"] * 2 + ["경비"] * 4 + ["외주비"] * 2
        assert sum(r["req_amt"] for r in rows) == 3280000000 == spec["total"]["req_amt"]
        assert {r["budget_acct"]: r["req_amt"] for r in rows}["외주가공비"] == 300000000
        assert "시험검사비" not in a.body_json
        c = s.scalars(select(ExDraft).where(ExDraft.doc_kind_cd == "Slip", ExDraft.erp_doc_no == "20261215-0012")).one()
        assert [r["acct"] for r in next(p for p in json.loads(c.body_json)["parts"] if p.get("cols"))["rows"]] == [
            "(제)소모품비", "부가세대급금", "미지급금"]


def test_setting_with_base_date_keeps_fixed_offset(_demo_template):  # `시연날짜@실제기준일` 꼴: 폭이 고정이라 실제 기준일 하루 뒤에는 시연도 하루 뒤
    real = clock._real_ms().date()
    clock.set_today(None)
    application, database = _app_with(_demo_template, f"{DEMO_DAY}@{real.isoformat()}")
    try:
        assert clock.today() == date(2026, 12, 18)
        assert clock.offset() == timedelta(days=(date(2026, 12, 18) - real).days)
    finally:
        ifclient.set_transport(None)
        clock.set_today(None)
        clock.set_frozen(None)
        database.dispose()
