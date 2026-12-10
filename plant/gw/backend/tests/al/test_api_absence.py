"""02-06 부재설정 JSON API (02 5.6절, 7.6절, 8.3·8.4절, 9.3절): `GET/POST /api/v1/gw/al/my-absences`, `…/{id}`, `…/cancel`, `…/end-today`, `…/preview`, `…/candidates`, `…/acts`,
`POST /al/delegations/{id}/decline`. 로그인부터 부른다. 사번은 세션에서 얻고 본문의 사번으로 남의 부재를 다루지 못한다. 시각은 2027-01-08(로그인도 그 안에서)."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code

from gw.modules.al.models import AlAbsence
from gw.modules.og.seed.s310_people import DEMO_PASSWORD
from gw.modules.sy.models import SyProgUseLog, SyProgram

from .helpers import BAE, HWANG, JO, JUNG, KIM, LIM, NOH, absence, uid

API = "/api/v1/gw/al"
NOW = datetime(2027, 1, 8, 10, 12)
SEO = "120015"  # 시스템관리자


@pytest.fixture(autouse=True)
def _now():
    with clock.freeze(NOW):
        yield


@pytest.fixture()
def who(login_as):
    return lambda emp: login_as(emp, DEMO_PASSWORD)


def body(**over):
    b = {"from_date": "2027-01-15", "to_date": "2027-01-19", "reason": "휴가", "delegate_emp_no": JO}
    b.update(over)
    return b


def ok(r, code=200):
    assert r.status_code == code, f"{r.status_code} {r.text[:500]}"
    return r.json()


def seqs_of(db, emp):
    with db() as s:
        return [a.absence_seq for a in s.scalars(select(AlAbsence).where(AlAbsence.emp_no == emp).order_by(AlAbsence.absence_seq))]


# ---------------------------------------------------------------- 로그인·CSRF

def test_96_requires_login(client):  # 9.3: 모든 주소는 로그인한 사람만(세션이 없으면 401)
    assert client.get(f"{API}/my-absences").status_code == 401
    assert client.post(f"{API}/my-absences", json=body()).status_code == 401
    assert client.get(f"{API}/my-fav-lines").status_code == 401


def test_96_csrf_on_state_changing_requests(who, app):  # 7.3: 상태를 바꾸는 요청은 CSRF 헤더가 있어야 한다
    c = who(LIM)
    bare = TestClient(app)
    bare.cookies.update(c.cookies)  # 세션 쿠키만 있고 CSRF 헤더가 없다
    assert bare.post(f"{API}/my-absences", json=body()).status_code == 403
    assert bare.get(f"{API}/my-absences").status_code == 200  # 읽기는 된다
    c.headers["X-CSRF-Token"] = "wrong-token"
    assert c.post(f"{API}/my-absences", json=body()).status_code == 403


def test_83_all_staff_even_system_admin(who):  # 8.1: 02-06은 `all_staff`다(시스템관리자도 자기 부재는 설정한다)
    c = who(SEO)
    ok(c.get(f"{API}/my-absences"))
    assert ok(c.post(f"{API}/my-absences", json=body(delegate_emp_no="110008")))["status"] == "예정"  # 같은 부서의 팀장


# ---------------------------------------------------------------- 7.13 임수빈의 부재

def test_713_lim_sets_absence_then_list(who, db, ap, notices):  # 7.13: 임수빈이 1/15~1/19 부재, 대결자 조현우
    ap.waiting[LIM] = [{"doc_id": "D1"}]
    c = who(LIM)
    r = ok(c.post(f"{API}/my-absences", json=body()))
    assert (r["status"], r["set_kind"], r["warnings"]) == ("예정", "본인", [])
    lst = ok(c.get(f"{API}/my-absences"))
    [m] = lst["mine"]
    assert (m["from_date"], m["to_date"], m["reason"], m["delegate_emp_no"], m["status"], m["set_kind"]) == ("2027-01-15", "2027-01-19", "휴가", JO, "예정", "본인")
    assert m["delegate_label"].startswith("조현우 과장") and m["can_cancel"] and not m["can_end_today"] and m["set_by_label"] is None
    assert lst["as_delegate"] == [] and lst["badge"] is None and lst["limits"] == {"today": "2027-01-08", "max_days": 30}
    n = [x for x in notices if x["rule_cd"] == "AL-DELEGATE-SET"]
    assert len(n) == 1 and n[0]["recipients"] == [(uid_(db, JO), "대결자")]


def uid_(db, emp):
    with db() as s:
        return uid(s, emp)


def test_56_header_badge_while_absent(who, db):  # 5.6 머리 띠: 지금 부재 중이면 배지 "부재 중 01-15 ~ 01-19 · 대결 조현우"
    with db() as s:
        absence(s, LIM, date(2027, 1, 15), date(2027, 1, 19), JO, status="진행")
        s.commit()
    with clock.freeze(datetime(2027, 1, 16, 9, 0)):
        c = who(LIM)
        b = ok(c.get(f"{API}/my-absences"))["badge"]
        assert b["text"] == "부재 중 01-15 ~ 01-19 · 대결 조현우" and b["delegate_emp_no"] == JO


# ---------------------------------------------------------------- 8.3·8.4 본인 것만

def test_84_session_emp_only_body_emp_is_ignored(who, db):  # 8.4: 요청 본문의 사번·설정 사유로 남의 부재를 만들 수 없다
    c = who(JO)
    r = ok(c.post(f"{API}/my-absences", json=body(emp_no=LIM, owner_emp_no=LIM, set_reason="몰래 설정", delegate_emp_no=LIM)))
    assert r["set_kind"] == "본인"
    assert seqs_of(db, LIM) == [] and len(seqs_of(db, JO)) == 1
    with db() as s:
        a = s.get(AlAbsence, seqs_of(db, JO)[0])
        assert a.emp_no == JO and a.set_reason is None


def test_84_others_absence_is_404_for_every_action(who, db):  # 8.3·8.4: 남의 부재는 보이지도 고치지도 못한다(없는 것과 같은 404)
    with db() as s:
        a = absence(s, LIM, date(2027, 1, 15), date(2027, 1, 19), JO, status="예정", reason="휴가")
        a.reason_text = "병원 진료"
        s.commit()
        seq = a.absence_seq
    c = who(JUNG)  # 같은 부서가 아닌 일반 사원
    assert ok(c.get(f"{API}/my-absences"))["mine"] == []
    assert c.post(f"{API}/my-absences/{seq}", json=body()).status_code == 404
    assert c.post(f"{API}/my-absences/{seq}/cancel", json={"reason": "x"}).status_code == 404
    assert c.post(f"{API}/my-absences/{seq}/end-today").status_code == 404
    assert c.post(f"{API}/my-absences/preview", json=dict(body(), absence_seq=seq)).status_code == 404
    assert c.post(f"{API}/delegations/{seq}/decline", json={"reason": "x"}).status_code == 404  # 대결자가 아니다
    assert c.post(f"{API}/my-absences/99999/cancel", json={"reason": "x"}).status_code == 404
    with db() as s:
        assert s.get(AlAbsence, seq).status == code("2510", "예정", session=s)  # 아무것도 바뀌지 않았다


def test_84_admin_has_no_exception_on_02_06(who, db):  # 5.5 ②·8.4: 결재관리자도 02-06에서는 본인 규칙(30일 한도·대결자 조건, 남의 것 불가)
    c = who(LIM)
    r = c.post(f"{API}/my-absences", json=body(to_date="2027-03-20"))
    assert r.status_code == 422 and "30일" in r.json()["message"]
    r = c.post(f"{API}/my-absences", json=body(delegate_emp_no=NOH))  # 다른 부서 → 본인 규칙이라 막음
    assert r.status_code == 422 and any(e["field"] == "delegate_emp_no" for e in r.json()["errors"])
    ok(c.post(f"{API}/my-absences", json=body(emp_no=JUNG, delegate_emp_no=JO)))
    assert seqs_of(db, JUNG) == [] and len(seqs_of(db, LIM)) == 1  # 본문의 emp_no는 버려진다


def test_83_delegate_sees_period_and_kind_not_text(who, db):  # 8.3: 나를 대결자로 정한 부재의 원 결재자·기간·사유 구분은 보이고 사유 설명·설정 사유는 보이지 않는다
    c = who(LIM)
    ok(c.post(f"{API}/my-absences", json=body(reason_text="병원 진료")))
    mine = ok(c.get(f"{API}/my-absences"))["mine"][0]
    assert mine["reason_text"] == "병원 진료"
    d = ok(who(JO).get(f"{API}/my-absences"))
    [x] = d["as_delegate"]
    assert (x["emp_no"], x["from_date"], x["to_date"], x["reason"], x["status"], x["can_decline"]) == (LIM, "2027-01-15", "2027-01-19", "휴가", "예정", True)
    assert x["emp_label"].startswith("임수빈") and "reason_text" not in x and "set_reason" not in x and d["mine"] == []


def test_56_admin_set_absence_shows_setter_and_reason(who, db):  # 5.6 [내 부재]: 결재관리자가 대신 설정했으면 그 사람과 설정 사유가 보인다
    with db() as s:
        a = absence(s, JUNG, date(2027, 2, 1), date(2027, 2, 5), BAE, status="예정", set_kind="결재관리자", set_by=uid(s, LIM))
        a.set_reason = "장기 출장 대행 설정"
        s.commit()
    [m] = ok(who(JUNG).get(f"{API}/my-absences"))["mine"]
    assert m["set_kind"] == "결재관리자" and m["set_by_label"].startswith("임수빈") and m["set_reason"] == "장기 출장 대행 설정"


# ---------------------------------------------------------------- 저장·취소·오늘 끝내기

def test_56_update_cancel_end_today(who, db, ap):  # 같은 부재를 고치고(POST {id}), 취소하고(사유 필수), 진행 중이면 오늘 끝낸다
    c = who(LIM)
    seq = ok(c.post(f"{API}/my-absences", json=body()))["absence_seq"]
    r = ok(c.post(f"{API}/my-absences/{seq}", json={"to_date": "2027-01-21"}))
    assert r["absence_seq"] == seq and ok(c.get(f"{API}/my-absences"))["mine"][0]["to_date"] == "2027-01-21"
    assert c.post(f"{API}/my-absences/{seq}/end-today").status_code == 409  # 예정은 오늘 끝낼 수 없다
    assert c.post(f"{API}/my-absences/{seq}/cancel", json={}).status_code == 422  # 사유 필수
    assert ok(c.post(f"{API}/my-absences/{seq}/cancel", json={"reason": "일정 변경"}))["status"] == "취소"
    assert c.post(f"{API}/my-absences/{seq}/cancel", json={"reason": "또"}).status_code == 409
    seq2 = ok(c.post(f"{API}/my-absences", json=body(from_date="2027-01-08", to_date="2027-01-12")))["absence_seq"]  # 시작일 = 오늘 → 진행
    assert ap.absence_calls[-1][1] == "시작"
    out = ok(c.post(f"{API}/my-absences/{seq2}/end-today"))
    assert out["to_date"] == "2027-01-08"


def test_76_rules_return_422_with_fields(who):  # 7.6: 시작일이 지난 날·겹침 → 422(칸별 오류)
    c = who(LIM)
    r = c.post(f"{API}/my-absences", json=body(from_date="2027-01-07"))
    assert r.status_code == 422 and any(e["field"] == "from_date" for e in r.json()["errors"])
    ok(c.post(f"{API}/my-absences", json=body()))
    r = c.post(f"{API}/my-absences", json=body(from_date="2027-01-19", to_date="2027-01-20"))
    assert r.status_code == 422 and "겹칩니다" in r.json()["message"]
    assert c.post(f"{API}/my-absences", json=body(from_date="01/15")).status_code == 422  # 날짜 형식
    assert c.post(f"{API}/my-absences", json={}).status_code == 422


def test_56_preview_guidance(who, ap):  # 안내 구역: 대결자 검사 결과와 "지금 내 차례인 진행 문서 n건은 …부터 …에게 갑니다"
    ap.waiting[LIM] = [{"doc_id": "D1"}, {"doc_id": "D2"}, {"doc_id": "D3"}]
    c = who(LIM)
    p = ok(c.post(f"{API}/my-absences/preview", json={"from_date": "2027-01-15", "to_date": "2027-01-19", "delegate_emp_no": JO}))
    assert p["blocks"] == [] and p["waiting_count"] == 3 and "3건" in p["message"] and "2027-01-15부터 조현우 과장" in p["message"]
    bad = ok(c.post(f"{API}/my-absences/preview", json={"from_date": "2027-01-15", "to_date": "2027-01-19", "delegate_emp_no": HWANG}))
    assert [b["code"] for b in bad["blocks"]] == ["최소 직책"]  # 본인 설정은 파트장 미만이 막음(결재관리자라도 02-06에서는)
    assert c.post(f"{API}/my-absences/preview", json={"from_date": "2027-01-15"}).status_code == 422


def test_76_candidates_order_and_search(who):  # 대결자 후보: 같은 부서의 서열 높은 순 → 위 부서의 부서장, 본인 설정은 최소 직책 이상만
    c = who(LIM)
    rows = ok(c.get(f"{API}/my-absences/candidates"))["rows"]
    assert rows[0]["emp_no"] == JO and rows[0]["group"] == "같은 부서" and all(r["emp_no"] != HWANG for r in rows)
    assert [r["emp_no"] for r in ok(c.get(f"{API}/my-absences/candidates", params={"q": "조현우"}))["rows"]] == [JO]


# ---------------------------------------------------------------- 대결 거절 · 대결 처리 내역

def test_56_rule3_delegate_declines(who, db, notices, ap):  # 5.6 ③: [대결 거절]은 대결자를 비우고 점검 필요를 켜고 원 결재자·결재관리자에게 AL-DELEGATE-INVALID
    c = who(LIM)
    seq = ok(c.post(f"{API}/my-absences", json=body()))["absence_seq"]
    jo = who(JO)
    assert jo.post(f"{API}/delegations/{seq}/decline", json={}).status_code == 422  # 사유 필수
    assert who(HWANG).post(f"{API}/delegations/{seq}/decline", json={"reason": "x"}).status_code == 404  # 대결자가 아닌 사람
    assert c.post(f"{API}/delegations/{seq}/decline", json={"reason": "x"}).status_code == 404  # 원 결재자도 아니다
    notices.clear()
    assert ok(jo.post(f"{API}/delegations/{seq}/decline", json={"reason": "휴가 중입니다"}))["absence_seq"] == seq
    m = ok(c.get(f"{API}/my-absences"))["mine"][0]
    assert m["delegate_emp_no"] is None and m["check_yn"] is True and m["declined_at"] and m["decline_reason"] == "휴가 중입니다"
    assert [x for x in notices if x["rule_cd"] == "AL-DELEGATE-INVALID"]
    assert jo.post(f"{API}/delegations/{seq}/decline", json={"reason": "또"}).status_code == 404  # 이제 대결자가 아니다


def test_56_acts_tabs(who, db, ap):  # 탭 [대결 처리 내역]: 내 부재 중 대결자가 처리한 것 / 내가 대결로 처리한 것
    c, jo = who(LIM), who(JO)
    seq = ok(c.post(f"{API}/my-absences", json=body()))["absence_seq"]
    ap.actions[seq] = [{"acted_at": datetime(2027, 1, 16, 9, 30), "doc_id": "GW20270116-000001", "form_name": "기안서", "title": "장비 구매 기안",
                        "action": "승인", "actor_emp_no": JO},
                       {"acted_at": datetime(2027, 1, 17, 9, 30), "doc_id": "GW20270117-000002", "form_name": "품의서", "title": "소모품 품의",
                        "action": "반려", "actor_emp_no": JO}]
    mine = ok(c.get(f"{API}/my-absences/acts"))
    assert [x["doc_id"] for x in mine["by_delegate"]] == ["GW20270117-000002", "GW20270116-000001"] and mine["as_delegate"] == []
    assert mine["by_delegate"][0]["actor_label"].startswith("조현우") and mine["by_delegate"][0]["action"] == "반려"
    theirs = ok(jo.get(f"{API}/my-absences/acts"))
    assert len(theirs["as_delegate"]) == 2 and theirs["by_delegate"] == [] and theirs["as_delegate"][0]["owner_label"].startswith("임수빈")
    assert ok(who(JUNG).get(f"{API}/my-absences/acts")) == {"by_delegate": [], "as_delegate": []}  # 남의 내역은 보이지 않는다


def test_96_use_log(who, db):  # 9.3: 프로그램 사용 기록(조회·저장·처리)
    c = who(LIM)
    ok(c.get(f"{API}/my-absences"))
    ok(c.post(f"{API}/my-absences", json=body()))
    with db() as s:
        p = s.scalars(select(SyProgram).where(SyProgram.program_id == "02-06")).one()
        n = s.scalar(select(func.count()).select_from(SyProgUseLog).where(SyProgUseLog.program_seq == p.program_seq))
    assert n >= 2
