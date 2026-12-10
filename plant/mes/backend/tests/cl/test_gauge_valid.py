"""`gauge_valid(gauge_no, d)` 판정의 갈래마다 하나(05 7.16절, 9.4절)."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from mes.modules.cl.calib_services import gauge_set_status
from mes.modules.cl.services import gauge_valid
from mes.modules.sy.models import SyEnv
from sqlalchemy import select

from .helpers import make_calib, make_gauge


pytestmark = pytest.mark.usefixtures("d0118")


def _plant(make_plant):
    return make_plant("TP1")


def _off(s):
    e = s.scalars(select(SyEnv).where(SyEnv.env_key == "cl.block_expired")).one()
    e.env_value = "0"
    s.flush()


def test_unknown_gauge(db):  # 7.16 1: 계측기가 있다
    with db() as s:
        r = gauge_valid("TG-NONE", date(2027, 1, 18), session=s)
    assert r["valid"] is False and r["message"] == "등록되지 않은 계측기 TG-NONE" and r["gauge_name"] is None
    assert r["block"] is True and r["calib_date"] is None and r["cert_no"] is None


def test_status_not_in_use(db, make_plant):  # 7.16 2: 상태가 `사용`
    p = _plant(make_plant)
    with db() as s:
        g = make_gauge(s, p, "TG-ST", status="사용중지")
        r = gauge_valid("TG-ST", date(2027, 1, 18), session=s)
        assert (r["valid"], r["message"], r["gauge_name"]) == (False, "사용중지 계측기", g.gauge_name)
        make_gauge(s, p, "TG-ST2", status="교정중")
        assert gauge_valid("TG-ST2", date(2027, 1, 18), session=s)["message"] == "교정중 계측기"


def test_no_approved_record(db, make_plant):  # 7.16 3: 승인된 교정 기록이 없다(승인 전 기록은 쓰지 않는다)
    p = _plant(make_plant)
    with db() as s:
        make_gauge(s, p, "TG-NC")
        assert gauge_valid("TG-NC", date(2027, 1, 18), session=s)["message"] == "교정 기록 없음"
        make_calib(s, "TG-NC", date(2027, 1, 10), approved=False)
        r = gauge_valid("TG-NC", date(2027, 1, 18), session=s)
        assert r["valid"] is False and r["message"] == "교정 기록 없음" and r["calib_date"] is None


def test_failed_record(db, make_plant):  # 7.16 3: 판정이 합격·조정후합격이 아니다
    p = _plant(make_plant)
    with db() as s:
        g = make_gauge(s, p, "TG-F")
        make_calib(s, "TG-F", date(2027, 1, 10), judge="불합격")
        assert gauge_valid("TG-F", date(2027, 1, 18), session=s)["message"] == "사용중지 계측기"  # 불합격 승인이 사용중지로 바꾼다(7.16)
        gauge_set_status(g.gauge_seq, "사용", session=s)  # 재개해도 마지막 교정이 불합격이면 쓸 수 없다
        r = gauge_valid("TG-F", date(2027, 1, 18), session=s)
        assert r["valid"] is False and r["message"] == "교정 불합격" and r["cert_no"] is not None


def test_valid_and_boundaries(db, make_plant):  # 7.16 4: calib_date ≤ d ≤ due_date (양 끝 포함), 조정후합격도 유효
    p = _plant(make_plant)
    with db() as s:
        make_gauge(s, p, "TG-V", cycle=6)
        c = make_calib(s, "TG-V", date(2027, 1, 10), judge="조정후합격")
        assert c.due_date == date(2027, 7, 9)  # 5.22: 교정일 + 주기 − 1일
        for d, ok in ((date(2027, 1, 10), True), (date(2027, 7, 9), True), (date(2027, 7, 10), False), (date(2027, 1, 9), False)):
            r = gauge_valid("TG-V", d, session=s)
            assert r["valid"] is ok, d
        r = gauge_valid("TG-V", datetime(2027, 3, 1, 15, 30), session=s)  # datetime이면 날짜만 본다
        assert r["valid"] is True and r["message"] == "" and r["block"] is False
        assert r["calib_date"] == date(2027, 1, 10) and r["due_date"] == date(2027, 7, 9) and r["gauge_name"] == "시험계측기 TG-V"
        assert gauge_valid("TG-V", date(2027, 8, 1), session=s)["message"] == "교정 만료 2027-07-09"


def test_past_date_uses_record_of_that_day(db, make_plant):  # 7.16: 과거 날짜로 물으면 그날 유효했던 교정 기록으로 판정
    p = _plant(make_plant)
    with db() as s:
        make_gauge(s, p, "TG-P", cycle=12)
        make_calib(s, "TG-P", date(2026, 1, 10), cert_no="C-OLD")
        make_calib(s, "TG-P", date(2027, 1, 5), cert_no="C-NEW")
        old = gauge_valid("TG-P", date(2026, 6, 1), session=s)
        assert old["valid"] is True and old["cert_no"] == "C-OLD" and old["due_date"] == date(2027, 1, 9)
        new = gauge_valid("TG-P", date(2027, 2, 1), session=s)
        assert new["valid"] is True and new["cert_no"] == "C-NEW"
        before_all = gauge_valid("TG-P", date(2025, 12, 31), session=s)  # 그날엔 기록이 없었다
        assert before_all["valid"] is False and before_all["message"] == "교정 기록 없음"


def test_block_follows_setting(db, make_plant):  # 7.16 block: 거짓이고 cl.block_expired가 켜져 있으면 참, 꺼지면 경고만
    p = _plant(make_plant)
    with db() as s:
        make_gauge(s, p, "TG-B", cycle=1)
        make_calib(s, "TG-B", date(2027, 1, 1))
        assert gauge_valid("TG-B", date(2027, 3, 1), session=s) | {} and gauge_valid("TG-B", date(2027, 3, 1), session=s)["block"] is True
        assert gauge_valid("TG-B", date(2027, 1, 15), session=s)["block"] is False  # 참이면 block 거짓
        _off(s)
        r = gauge_valid("TG-B", date(2027, 3, 1), session=s)
        assert r["valid"] is False and r["block"] is False and r["message"].startswith("교정 만료")


def test_order_first_failure_wins(db, make_plant):  # 판정 순서: 상태(2)가 기록(3)보다 먼저
    p = _plant(make_plant)
    with db() as s:
        make_gauge(s, p, "TG-O", status="폐기")
        assert gauge_valid("TG-O", date(2027, 1, 18), session=s)["message"] == "폐기 계측기"


# ---------------------------------------------------------------- CL-BLOCKED (7.16절 "거짓이고 막았으면", 7.19절)


def _blocked_items(s):
    from mes.modules.nt.models import NtItem, NtRule

    rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "CL-BLOCKED")).one()
    return list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)))


def test_blocked_notifies_qa_and_crew_once_a_day(db, make_plant, make_user):  # 막았을 때만, 품질책임자·그 작업반에, 같은 계측기·같은 날 한 번
    from datetime import date as _d

    from mes.modules.md.models import MdCrew

    from ..md.helpers import grant_plants

    p = _plant(make_plant)
    qa = make_user("tgb1", ["QAMGR"])
    grant_plants(db, qa.worker_seq, r=[p])
    with db() as s:
        crew = s.scalars(select(MdCrew).where(MdCrew.plant_seq == p)).first()
        crew_seq = crew.crew_seq if crew else None
        make_gauge(s, p, "TG-BL1", cycle=1)
        make_calib(s, "TG-BL1", _d(2026, 12, 1))  # 차기 2026-12-31 → 1/18은 만료
        r = gauge_valid("TG-BL1", date(2027, 1, 18), session=s)  # notify_ctx 없음 — 읽기만
        assert r["block"] is True and _blocked_items(s) == []
        r = gauge_valid("TG-BL1", date(2027, 1, 18), session=s, notify_ctx={"where": "수압시험 저장", "crew_seq": crew_seq})
        items = _blocked_items(s)
        assert r["valid"] is False and any(i.recipient_user_seq == qa.user_seq for i in items)
        assert "TG-BL1" in items[0].message and "2026-12-31" in items[0].message and "수압시험 저장" in items[0].message
        n = len(items)
        gauge_valid("TG-BL1", date(2027, 1, 18), session=s, notify_ctx={"where": "수압시험 저장", "crew_seq": crew_seq})
        assert len(_blocked_items(s)) == n  # 같은 날 한 번
        # 유효한 계측기, 경고만(block 꺼짐)이면 알리지 않는다
        make_gauge(s, p, "TG-BL2", cycle=12)
        make_calib(s, "TG-BL2", _d(2027, 1, 5))
        assert gauge_valid("TG-BL2", date(2027, 1, 18), session=s, notify_ctx={"where": "x"})["valid"] is True
        _off(s)
        gauge_valid("TG-BL1", date(2027, 1, 19), session=s, notify_ctx={"where": "수압시험 저장"})
        assert len(_blocked_items(s)) == n


def test_pop_gauge_valid_api(db, make_plant, pop_login, pop_worker):  # 9.3: GET /api/v1/pop/cl/gauges/{번호}/valid?d=
    from datetime import date as _d

    p = _plant(make_plant)
    with db() as s:
        make_gauge(s, p, "TG-PV1", cycle=12)
        make_calib(s, "TG-PV1", _d(2027, 1, 5))
    c = pop_login("190027")
    r = c.get("/api/v1/pop/cl/gauges/TG-PV1/valid", params={"d": "2027-01-18"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["valid"] is True and b["gauge_name"] == "시험계측기 TG-PV1" and b["due_date"] == "2028-01-04" and b["message"] == "" and b["block"] is False
    assert set(b) >= {"valid", "gauge_name", "calib_date", "due_date", "cert_no", "message", "block"}
    old = c.get("/api/v1/pop/cl/gauges/TG-PV1/valid", params={"d": "2028-02-01"}).json()
    assert old["valid"] is False and old["message"].startswith("교정 만료")
    assert c.get("/api/v1/pop/cl/gauges/TG-PV1/valid").json()["valid"] is True  # d를 빼면 오늘
    assert c.get("/api/v1/pop/cl/gauges/NONE/valid").json()["message"] == "등록되지 않은 계측기 NONE"
    assert c.get("/api/v1/pop/cl/gauges/TG-PV1/valid", params={"d": "abc"}).status_code == 422
