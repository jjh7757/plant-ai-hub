"""02-08 결재선점검현황 (02 5.8절, 4.5절, 7.9절, 8.1·8.2절): 화면 권한, 조회조건과 시트 칸, 규칙 ①~④(즐겨찾기는 건수만, [처리됨]의 재검사, [무시]의 메모, 처리자·일시·변경 기록),
기능 권한 `AL.CHECK.CLOSE`, [대상 열기] Jump. 시각은 `clock.freeze`로 2027-01-14."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from gw.modules.al.checkitems import open_check
from gw.modules.al.models import AlCheckItem, AlLineRule
from gw.modules.og.models import OgEmp
from gw.modules.og.seed.s310_people import DEMO_PASSWORD
from gw.modules.sy.models import SyDataChangeLog, SyFunc, SyGroupFuncAuth, SyUserGroup

from .helpers import JO, LIM, absence

URL = "/api/v1/gw/al/02-08"
NOW = datetime(2027, 1, 14, 9, 0)
YOON, SEO = "110008", "120015"


@pytest.fixture(autouse=True)
def _now():
    with clock.freeze(NOW):
        yield


@pytest.fixture()
def who(login_as):
    return lambda emp: login_as(emp, DEMO_PASSWORD)


def eseq(db, emp_no):
    with db() as s:
        return s.scalar(select(OgEmp.emp_seq).where(OgEmp.emp_no == emp_no))


def q(c, **cond):
    r = c.post(URL + "/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["items"]["rows"]


def absence_item(db):
    """대결자 퇴직으로 열린 점검 항목 하나(부재 설정 대상)."""
    with db() as s:
        a = absence(s, LIM, date(2027, 1, 15), date(2027, 1, 19), JO, status="예정")
        s.scalars(select(OgEmp).where(OgEmp.emp_no == JO)).one().work_status = code("2003", "퇴직", session=s)
        it, _ = open_check(s, "대결자 퇴직·휴직", "al_absence", str(a.absence_seq), "임수빈 부장의 대결자를 쓸 수 없음(재직 아님)", emp_no=JO,
                           change_text="퇴직 2027-01-31", source="조직변동")
        s.commit()
        return a.absence_seq, it.check_seq


def fav_item(db):
    with db() as s:
        it, _ = open_check(s, "즐겨찾기 사람 빠짐", "al_fav_line", JO, "개인 결재선 3개(주인 2명): 조현우 과장 퇴직", emp_no=JO,
                           change_text="퇴직 2027-01-31", source="매일점검")
        s.commit()
        return it.check_seq


def rule_item(db):
    with db() as s:
        rule = s.scalars(select(AlLineRule).where(AlLineRule.rule_cd == "R1")).first()
        it, _ = open_check(s, "규칙 부서장 없음", "al_line_rule_step", f"{rule.rule_seq}:2", "R1 2단계 구매팀장: 부서장이 비어 있습니다.", source="매일점검")
        s.commit()
        return rule.rule_seq, rule.form_seq, it.check_seq


# ---------------------------------------------------------------- 8.1 화면 권한

def test_81_screen_auth(who):  # 8.1: 결재관리자 읽고쓰기, 시스템관리자·보안감사 읽기, 일반 사원 불가
    a = who(LIM).get(URL + "/def").json()
    assert a["auth"]["can_rw"] and [x["label"] for x in a["def"]["actions"]] == ["처리됨", "무시"]
    for emp in (SEO, YOON):
        r = who(emp).get(URL + "/def").json()
        assert r["auth"]["can_read"] and not r["auth"]["can_rw"] and r["def"]["actions"] == []
    assert who(JO).get(URL + "/def").status_code == 403


def test_58_definition(who):  # 5.8: 버튼·조회조건·시트 열·Jump
    d = who(LIM).get(URL + "/def").json()["def"]
    assert d["kind"] == "처리" and d["buttons"] == ["query", "excel"]
    assert [(j["label"], j["target"]) for j in d["jumps"]] == [("대상 열기", "02-05")] and d["sheets"][0]["dblclick_jump"] == "open_target"
    assert [f["label"] for f in d["cond"]] == ["발견일 시작", "발견일 끝", "점검종류", "상태", "원인 사원"]
    status = next(f for f in d["cond"] if f["name"] == "status")
    assert status["default"] == "열림" and [o["value"] for o in status["options"]] == ["열림", "처리됨", "무시", "전체"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "발견일시", "종류", "원인 사람", "대상", "요약", "상태", "처리자", "처리일시", "처리 메모", "출처"]


# ---------------------------------------------------------------- 조회

def test_58_list_display_and_filters(who, db):  # 시트: 발견일시·종류·원인 사람(이름 직급 · 사번 · 변동)·대상·상태·출처
    aseq, cseq = absence_item(db)
    c = who(LIM)
    [x] = q(c)
    assert x["check_seq"] == cseq and x["kind"] == "대결자 퇴직·휴직" and x["status"] == "열림"
    assert x["emp_text"] == "조현우 과장 · 140019 · 퇴직 2027-01-31"
    assert x["target_text"] == "부재 설정: 임수빈 부장 2027-01-15 ~ 2027-01-19" and x["source_text"] == "조직 변동"
    assert q(c, kind=code("2513", "규칙 부서 종료")) == [] and q(c, status="처리됨") == [] and len(q(c, status="전체")) == 1
    assert len(q(c, emp_seq=eseq(db, JO))) == 1 and q(c, emp_seq=eseq(db, LIM)) == []
    assert len(q(c, found_from="2027-01-14", found_to="2027-01-14")) == 1 and q(c, found_from="2026-12-01", found_to="2026-12-31") == []


def test_58_default_period_is_last_30_days(who, db):  # 발견일 기본: 최근 30일
    absence_item(db)
    with db() as s:
        it = s.scalars(select(AlCheckItem)).one()
        it.found_at = datetime(2026, 11, 1, 9, 0)
        s.commit()
    c = who(LIM)
    assert q(c) == []
    assert len(q(c, found_from="2026-10-01", found_to="2026-12-31")) == 1


def test_79_rule1_favorites_show_count_only(who, db):  # 7.9 ①: 개인 즐겨찾는 결재선은 주인과 이름을 보이지 않고 건수만
    fav_item(db)
    [x] = q(who(LIM))
    assert x["kind"] == "즐겨찾기 사람 빠짐" and x["target_text"] == "개인 결재선 3개(주인 2명): 조현우 과장 퇴직"
    assert set(x) == {"check_seq", "ref_table", "ref_key", "found_at", "kind", "emp_text", "target_text", "summary", "status", "handled_by_nm",
                      "handled_at", "handle_note", "source_text"}


# ---------------------------------------------------------------- 규칙 ②~④

def test_58_rule2_done_rechecks_target(who, db):  # ②: [처리됨]은 대상을 다시 검사해 문제가 남아 있으면 메모 없이는 닫지 않는다
    aseq, cseq = absence_item(db)  # 대결자는 아직 퇴직 상태
    c = who(LIM)
    r = c.post(URL + "/actions/done", json={"rows": [{"check_seq": cseq}], "params": {}})
    assert r.status_code == 422 and "아직 문제가 남아 있습니다" in r.json()["message"] and q(c)[0]["status"] == "열림"
    r = c.post(URL + "/actions/done", json={"rows": [{"check_seq": cseq}], "params": {"note": "알고 있음. 다음 주 정리"}})
    assert r.status_code == 200, r.text
    assert "문제가 남아 있었지만" in r.json()["message"]
    [x] = q(c, status="처리됨")
    assert x["status"] == "처리됨" and x["handle_note"] == "알고 있음. 다음 주 정리" and x["handled_by_nm"].startswith("임수빈") and x["handled_at"]


def test_58_rule2_done_without_problem_needs_no_note(who, db):  # 문제가 없어졌으면 메모 없이 닫힌다
    aseq, cseq = absence_item(db)
    with db() as s:
        s.scalars(select(OgEmp).where(OgEmp.emp_no == JO)).one().work_status = code("2003", "재직", session=s)
        s.commit()
    c = who(LIM)
    assert c.post(URL + "/actions/done", json={"rows": [{"check_seq": cseq}], "params": {}}).status_code == 200
    assert q(c, status="처리됨")[0]["handle_note"] is None


def test_58_rule3_ignore_needs_note(who, db):  # ③: [무시]는 메모 필수
    fseq = fav_item(db)
    c = who(LIM)
    assert c.post(URL + "/actions/ignore", json={"rows": [{"check_seq": fseq}], "params": {}}).status_code == 422
    r = c.post(URL + "/actions/ignore", json={"rows": [{"check_seq": fseq}], "params": {"note": "개인 설정이라 주인이 고친다"}})
    assert r.status_code == 200, r.text
    [x] = q(c, status="무시")
    assert x["status"] == "무시" and x["handle_note"].startswith("개인 설정")


def test_58_rule4_close_is_recorded(who, db):  # ④: 처리자·일시는 시트에, 상태 변경은 데이터 변경 기록에 남는다
    fseq = fav_item(db)
    who(LIM).post(URL + "/actions/ignore", json={"rows": [{"check_seq": fseq}], "params": {"note": "무시"}})
    with db() as s:
        n = s.scalar(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "al_check_item", SyDataChangeLog.row_key == str(fseq)).limit(1))
        assert n is not None
        it = s.get(AlCheckItem, fseq)
        assert it.handled_by and it.handled_at == NOW


def test_58_closed_item_cannot_be_closed_again(who, db):
    fseq = fav_item(db)
    c = who(LIM)
    c.post(URL + "/actions/ignore", json={"rows": [{"check_seq": fseq}], "params": {"note": "무시"}})
    assert c.post(URL + "/actions/ignore", json={"rows": [{"check_seq": fseq}], "params": {"note": "또"}}).status_code == 409
    assert c.post(URL + "/actions/ignore", json={"rows": [], "params": {"note": "x"}}).status_code == 422  # 고른 항목이 없다


def test_82_close_needs_function_authority(who, db):  # 8.2: 기능 권한 AL.CHECK.CLOSE가 없으면 버튼이 숨고 API가 거절한다
    fseq = fav_item(db)
    with db() as s:
        func = s.scalars(select(SyFunc).where(SyFunc.func_cd == "AL.CHECK.CLOSE")).one()
        grp = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == "APPRADMIN")).one()
        s.query(SyGroupFuncAuth).filter(SyGroupFuncAuth.func_seq == func.func_seq, SyGroupFuncAuth.group_seq == grp.group_seq).delete()
        s.commit()
    c = who(LIM)
    assert c.get(URL + "/def").json()["def"]["actions"] == []
    assert c.post(URL + "/actions/ignore", json={"rows": [{"check_seq": fseq}], "params": {"note": "x"}}).status_code == 403
    assert c.post(URL + "/actions/done", json={"rows": [{"check_seq": fseq}], "params": {}}).status_code == 403


def test_82_read_only_cannot_close(who, db):
    fseq = fav_item(db)
    for emp in (YOON, SEO):
        assert who(emp).post(URL + "/actions/ignore", json={"rows": [{"check_seq": fseq}], "params": {"note": "x"}}).status_code == 403


# ---------------------------------------------------------------- [대상 열기]

def test_58_jump_targets(who, db):  # Jump: 부재 → 02-05(원 결재자·기간), 규칙 → 02-03(양식), 직책 서열 → 02-04, 즐겨찾기는 열 수 없다
    aseq, cseq = absence_item(db)
    rseq, fseq_, rcheck = rule_item(db)
    fav = fav_item(db)
    c = who(LIM)
    rows = {x["check_seq"]: x for x in q(c)}
    j = c.post(URL + "/jump/open_target", json={"rows": [rows[cseq]]}).json()
    assert j["program_id"] == "02-05" and j["cond"]["emp_no"] == LIM and j["cond"]["period_from"] == "2027-01-15" and j["cond"]["emp_seq"]
    j = c.post(URL + "/jump/open_target", json={"rows": [rows[rcheck]]}).json()
    assert j == {"program_id": "02-03", "cond": {"form_seq": fseq_}}
    with db() as s:
        it, _ = open_check(s, "규칙 부서장 없음", "al_duty_rank", "2005003", "직책 서열이 아직 없습니다.")
        s.commit()
        dseq = it.check_seq
    rows = {x["check_seq"]: x for x in q(c)}
    assert c.post(URL + "/jump/open_target", json={"rows": [rows[dseq]]}).json() == {"program_id": "02-04", "cond": {}}
    r = c.post(URL + "/jump/open_target", json={"rows": [rows[fav]]})
    assert r.status_code == 422 and "개인" in r.json()["message"]
    assert c.post(URL + "/jump/open_target", json={"rows": []}).status_code == 422


def test_58_excel(who, db):
    fav_item(db)
    r = who(LIM).get(URL + "/excel")
    assert r.status_code == 200 and len(r.content) > 1000
