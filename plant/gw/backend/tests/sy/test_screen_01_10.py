"""01-10 등급자격등록 (01 5.10절, 7.2절, 8.5절): 부여·수정·회수, 규칙, 기록·알림, grade_cleared 효력. 시연 seed가 있다는 전제다."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from gw import core
from gw.modules.nt.models import NtItem, NtRule
from gw.modules.sy.models import SyAuthChangeLog, SyFunc, SyGradeClearance, SyGroupFuncAuth

URL = "/api/v1/gw/sy/01-10"
TC = "1508004"  # 1508 등급의 넷째 소분류 통제기술
T0 = datetime(2026, 12, 9, 9, 0, 0)


@pytest.fixture()
def sysadm(make_user, login_as):
    make_user("t10adm", ["SYSADMIN"])
    return login_as("t10adm")


@pytest.fixture()
def auditor(make_user, login_as):
    make_user("t10aud", ["AUDIT"])
    return login_as("t10aud")


def rows(c, cond=None):
    r = c.post(URL + "/query", json={"cond": cond or {}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def save(c, rs):
    return c.post(URL + "/save", json={"head": None, "sheets": {"sheet1": rs}})


def new(emp_seq, **kw):
    base = {"_state": "A", "emp_seq": emp_seq, "sec_grade": TC, "valid_from": "2026-12-09", "valid_to": "2027-06-30", "reason": "설계 기준서 결재"}
    return {**base, **kw}


def mine(c, emp_no):
    found = [r for r in rows(c, {"with_closed": True}) if r["emp_no"] == emp_no]
    assert len(found) == 1, found
    return found[0]


def logs(db, emp_seq):
    with db() as s:
        return [(a.work_kind, code_name(a.auth_set_kind), json.loads(a.detail)) for a in s.scalars(
            select(SyAuthChangeLog).where(SyAuthChangeLog.target_emp_seq == emp_seq).order_by(SyAuthChangeLog.log_seq))]


def notices(db):
    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "SY-AUTH-ADMIN")).one()
        return [i.card_json for i in s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq))]


def test_definition_matches_5_10(sysadm):  # 5.10: 버튼, 조회조건, 시트 칸
    d = sysadm.get(URL + "/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save"] and [a["label"] for a in d["actions"]] == ["회수"]
    assert [f["label"] for f in d["cond"]] == ["등급", "사원", "부서", "회수·만료 포함"]
    assert next(f for f in d["cond"] if f["name"] == "sec_grade")["default"] == TC  # 기본 통제기술
    cols = d["sheets"][0]["columns"]
    assert [c["label"] for c in cols if not c.get("hidden")] == [
        "사번", "이름", "부서", "직책", "등급", "유효시작일", "유효종료일", "사유", "부여자", "부여일시", "상태", "회수자", "회수일시", "회수 사유"]
    assert {c["label"] for c in cols if c.get("required")} == {"사번", "등급", "유효시작일", "유효종료일", "사유"}  # ★
    assert d["sheets"][0]["row_delete"] is False  # 행은 지우지 않는다


def test_permissions_8_1_8_2(sysadm, auditor, make_user, login_as, db):  # 8.1: SYSADMIN 쓰기, AUDIT 읽기, 일반 403 / 8.2: SY.GRADE.GRANT
    assert rows(sysadm) is not None and rows(auditor) is not None
    assert save(auditor, []).status_code == 403 and auditor.get(URL + "/def").json()["def"]["actions"] == []
    make_user("t10gen")
    assert login_as("t10gen").post(URL + "/query", json={"cond": {}}).status_code == 403
    with db() as s:
        f = s.scalars(select(SyFunc).where(SyFunc.func_cd == "SY.GRADE.GRANT")).one()
        for a in s.scalars(select(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq)):
            s.delete(a)
    assert save(sysadm, [new(1)]).status_code == 403
    assert sysadm.post(URL + "/actions/revoke", json={"rows": [{"clr_seq": 1}], "params": {"revoke_reason": "x"}}).status_code == 403


def test_seed_rows_visible_7_17(sysadm):  # 3.9: 강태호·배성훈의 시연 자격
    r = {x["emp_no"]: x for x in rows(sysadm)}
    assert {"050001", "070002"} <= set(r) and r["050001"]["status_txt"] == "유효" and r["050001"]["sec_grade_nm"] == "통제기술"
    assert r["050001"]["granted_by_nm"] == "서동민" and r["050001"]["dept_nm"]


def test_grant_makes_grade_cleared_true_7_2_7_16(sysadm, make_user, db):  # 5.10·7.2: 부여 → grade_cleared 참, 기록 `등급자격`, 보안감사 알림
    u = make_user("t10a1", name="김자격")
    with db() as s:
        assert core.grade_cleared("t10a1", "통제기술", session=s) == {"ok": False, "reason": "등급 자격 없음"}
    r = save(sysadm, [new(u.emp_seq, valid_from=clock.today().isoformat(), valid_to=(clock.today() + timedelta(days=100)).isoformat())])
    assert r.status_code == 200, r.text
    with db() as s:
        assert core.grade_cleared("t10a1", "통제기술", session=s)["ok"] is True
    row = mine(sysadm, "t10a1")
    assert row["status_txt"] == "유효" and row["granted_by_nm"] == "시험t10adm" and row["granted_at"] and row["reason"] == "설계 기준서 결재"
    k = logs(db, u.emp_seq)
    assert [(a, b) for a, b, _ in k] == [("추가", "등급자격")] and k[0][2]["reason"] == "설계 기준서 결재"
    n = [c for c in notices(db) if "김자격" in c]
    assert len(n) == 1 and "부여" in n[0]  # SY-AUTH-ADMIN


def test_grade_must_be_controlled_tech_5_10(sysadm, make_user):  # 5.10: 자격이 필요한 등급은 통제기술뿐
    u = make_user("t10b1")
    for g in ("공개", "사내", "대외비"):
        r = save(sysadm, [new(u.emp_seq, sec_grade=code("1508", g))])
        assert r.status_code == 422
        e = r.json()["errors"][0]
        assert (e["block"], e["row"], e["field"]) == ("sheet1", 0, "sec_grade")


def test_period_at_most_one_year_5_10(sysadm, make_user):  # 5.10: 유효종료일 ≤ 시작일 + 1년
    u = make_user("t10c1")
    assert save(sysadm, [new(u.emp_seq, valid_from="2026-12-09", valid_to="2027-12-09")]).status_code == 200
    v = make_user("t10c2")
    r = save(sysadm, [new(v.emp_seq, valid_from="2026-12-09", valid_to="2027-12-10")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "valid_to" and "1년" in r.json()["errors"][0]["message"]
    r = save(sysadm, [new(v.emp_seq, valid_from="2026-12-09", valid_to="2026-12-01")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "valid_to"


def test_reason_required_5_10(sysadm, make_user):  # 사유★ (필수 검사는 서버가 거절)
    u = make_user("t10d1")
    r = save(sysadm, [new(u.emp_seq, reason="")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "reason"


def test_cannot_grant_to_self_8_5(sysadm, db):  # 8.5: 자기에게 등급 자격을 주지 못한다(403)
    with db() as s:
        from gw.modules.sy.models import SyUser
        me = s.scalars(select(SyUser).where(SyUser.user_id == "t10adm")).one().emp_seq
    r = save(sysadm, [new(me)])
    assert r.status_code == 403 and "자기 자신" in r.json()["message"]


@pytest.mark.parametrize("kind,kw,part", [
    ("ext", dict(ext=True), "외부직원"),
    ("ret", dict(work_status="퇴직", status="영구중지"), "재직"),
    ("leave", dict(work_status="휴직", status="영구중지"), "재직"),
])
def test_cannot_grant_external_retired_leave_5_10(sysadm, make_user, kind, kw, part):  # 5.10: 외부직원·퇴직·휴직에게 줄 수 없다
    u = make_user(f"t10e_{kind}", **kw)
    r = save(sysadm, [new(u.emp_seq)])
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert (e["row"], e["field"]) == (0, "emp_seq") and part in e["message"]


def test_update_only_end_date_and_reason_5_10(sysadm, make_user, db):  # 이미 준 행은 유효종료일·사유만(1년 한도 유지), 기록 `수정`
    u = make_user("t10f1")
    save(sysadm, [new(u.emp_seq, valid_from="2026-12-09", valid_to="2027-03-01")])
    row = mine(sysadm, "t10f1")
    r = save(sysadm, [{**row, "_state": "U", "valid_to": "2027-09-01", "reason": "연장", "valid_from": "2026-01-01", "sec_grade": code("1508", "공개")}])
    assert r.status_code == 200, r.text
    row2 = mine(sysadm, "t10f1")
    assert row2["valid_to"] == "2027-09-01" and row2["reason"] == "연장" and row2["valid_from"] == "2026-12-09" and row2["sec_grade"] == TC
    r = save(sysadm, [{**row2, "_state": "U", "valid_to": "2027-12-10"}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "valid_to"
    assert [a for a, _, _ in logs(db, u.emp_seq)] == ["추가", "수정"]
    assert save(sysadm, [{**row2, "_state": "D"}]).status_code == 422  # 지우지 않는다


def test_revoke_keeps_row_and_takes_effect_5_10_7_2(sysadm, make_user, db):  # 5.10 [회수]: 행은 남고 회수자·일시·사유, 판정은 바로 거짓
    u = make_user("t10g1", name="이회수")
    save(sysadm, [new(u.emp_seq, valid_from=clock.today().isoformat(), valid_to=(clock.today() + timedelta(days=30)).isoformat())])
    row = mine(sysadm, "t10g1")
    r = sysadm.post(URL + "/actions/revoke", json={"rows": [row], "params": {"revoke_reason": "프로젝트 종료"}})
    assert r.status_code == 200, r.text
    after = mine(sysadm, "t10g1")
    assert after["status_txt"] == "회수" and after["revoke_reason"] == "프로젝트 종료" and after["revoked_by_nm"] == "시험t10adm" and after["revoked_at"]
    assert after["clr_seq"] == row["clr_seq"]
    with db() as s:
        assert core.grade_cleared("t10g1", "통제기술", session=s) == {"ok": False, "reason": "등급 자격 없음"}
    assert [a for a, _, _ in logs(db, u.emp_seq)] == ["추가", "삭제"]
    assert len([c for c in notices(db) if "이회수" in c]) == 2  # 부여·회수 모두 SY-AUTH-ADMIN
    assert sysadm.post(URL + "/actions/revoke", json={"rows": [after], "params": {"revoke_reason": "또"}}).status_code == 409
    assert save(sysadm, [{**after, "_state": "U", "reason": "고침"}]).status_code == 409  # 회수된 행은 고칠 수 없다
    assert sysadm.post(URL + "/actions/revoke", json={"rows": [after], "params": {}}).status_code == 422  # 회수 사유★


def test_query_conditions_and_status_5_10(sysadm, make_user, db):  # 조회조건: 사원·부서·회수·만료 포함, 상태 유효·만료·회수
    a, b = make_user("t10h1", dept="TD1"), make_user("t10h2", dept="TD2")
    save(sysadm, [new(a.emp_seq, valid_from="2026-12-09", valid_to="2027-01-31"), new(b.emp_seq, valid_from="2026-12-09", valid_to="2027-01-31")])
    assert {r["emp_no"] for r in rows(sysadm, {"emp_seq": a.emp_seq})} == {"t10h1"}
    with db() as s:
        from gw.modules.og.models import OgDept
        td2 = s.scalars(select(OgDept).where(OgDept.dept_cd == "TD2")).one().dept_seq
    assert [r["emp_no"] for r in rows(sysadm, {"dept_seq": td2})] == ["t10h2"]
    with db() as s:  # 시각을 앞당기면 세션이 끝나므로 유효종료일이 지난 행을 직접 만든다
        for c in s.scalars(select(SyGradeClearance).where(SyGradeClearance.emp_seq == a.emp_seq)):
            c.valid_from, c.valid_to = clock.today() - timedelta(days=60), clock.today() - timedelta(days=1)
    ids = {r["emp_no"] for r in rows(sysadm)}
    assert "t10h1" not in ids  # 만료는 기본으로 빠진다
    row = [r for r in rows(sysadm, {"with_closed": True}) if r["emp_no"] == "t10h1"][0]
    assert row["status_txt"] == "만료"
    assert rows(sysadm, {"sec_grade": code("1508", "대외비")}) == []
