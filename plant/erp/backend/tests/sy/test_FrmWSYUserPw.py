"""사용자비밀번호수정 (ERP 01 5.13절, 4.3절 초기화, 7.4절 비밀번호 정책)."""

import json

from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.mail import mailer

from erp.modules.hr.models import HrEmp
from erp.modules.sy.models import SyAccountChangeLog, SyPwHistory, SyUser

from ..conftest import PASSWORD
from .auth_bundle_helpers import action, group_seq, last_temp_password, query, rows, save, user_seq

PG = "FrmWSYUserPw"


def _row(admin, user_id):
    r = [x for x in rows(admin, PG, "sheet1", {"user_id": user_id}) if x["user_id"] == user_id]
    assert len(r) == 1
    return r[0]


def _kinds(db, uid):
    with db() as s:
        return [code_name(x.work_kind) for x in s.scalars(select(SyAccountChangeLog)
                .where(SyAccountChangeLog.target_user_seq == uid).order_by(SyAccountChangeLog.log_seq))]


def test_def_and_query_hide_password(admin, make_user):
    make_user("kim", ["구매/수입"])
    d = admin.get(f"/api/v1/sy/{PG}/def").json()["def"]
    assert d["buttons"] == ["query", "save"] and [a["id"] for a in d["actions"]] == ["reset"]
    r = _row(admin, "kim")
    # password 칸은 응답에 없다(규격 2.6절)
    assert "new_password" not in r and "pw_hash" not in r and r["email"] == "kim@example.invalid"
    assert "pw_hash" not in query(admin, PG).text


def test_set_password_makes_temp_and_policy_checked(admin, make_user, db, app):
    # 5.13 규칙, 7.4: 정책 검사를 거쳐 바꾸고 비밀번호유형을 임시암호로 둔다
    make_user("kim", ["구매/수입"])
    cur = _row(admin, "kim")
    # 짧음·숫자/특수문자 없음·반복·개인정보: 각각 거절. 바뀌지 않는다
    for bad in ("Ab1!", "abcdefghijk", "aaa1!bcdefg", "kim1!abcdefg"):
        r = save(admin, PG, None, {"sheet1": [{**cur, "_state": "U", "new_password": bad}]})
        assert r.status_code == 422, bad
        e = r.json()["errors"][0]
        assert (e["block"], e["row"], e["field"]) == ("sheet1", 0, "new_password")
    with db() as s:
        assert code_name(s.scalars(select(SyUser).where(SyUser.user_id == "kim")).one().pw_type) == "인증암호"
    good = "Newpass!2027x"
    r = save(admin, PG, None, {"sheet1": [{**cur, "_state": "U", "new_password": good}]})
    assert r.status_code == 200, r.text
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "kim")).one()
        assert code_name(u.pw_type) == "임시암호" and u.pw_hash != good
        assert len(list(s.scalars(select(SyPwHistory).where(SyPwHistory.user_seq == u.user_seq)))) == 1
    res = TestClient(app).post("/api/v1/auth/login", json={"user_id": "kim", "password": good})
    assert res.status_code == 200 and res.json()["next"] == "password"  # 임시암호라 변경을 강제
    assert _kinds(db, user_seq(db, "kim"))[-1] == "패스워드변경"
    # 최근에 쓴 비밀번호 재사용 금지(7.4)
    r = save(admin, PG, None, {"sheet1": [{**cur, "_state": "U", "new_password": good}]})
    assert r.status_code == 422


def test_password_never_in_response_or_log(admin, make_user, db):
    make_user("kim", ["구매/수입"])
    cur = _row(admin, "kim")
    good = "Secret!pw2027z"
    r = save(admin, PG, None, {"sheet1": [{**cur, "_state": "U", "new_password": good}]})
    assert good not in r.text and good not in query(admin, PG).text
    with db() as s:
        text = " ".join(x.detail or "" for x in s.scalars(select(SyAccountChangeLog)))
        assert good not in text and "pw_hash" not in text and "$argon2" not in text


def test_rows_without_password_are_ignored(admin, make_user, db):
    make_user("kim", ["구매/수입"])
    cur = _row(admin, "kim")
    assert save(admin, PG, None, {"sheet1": [{**cur, "_state": "U", "new_password": ""}]}).status_code == 200
    assert "패스워드변경" not in _kinds(db, user_seq(db, "kim"))


def test_reset_unlocks_and_issues_temp_password(admin, make_user, db, app):
    # 4.3: 초기화는 실패 횟수를 0으로 하고 영구사용으로 돌리고 임시 비밀번호를 발급한다. 계정 변경 기록 `초기화`
    make_user("kim", ["구매/수입"])
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "kim")).one()
        u.login_status, u.fail_count = code("1001", "잠김", session=s), 5
    assert "잠김" in _row(admin, "kim")["remark"]
    r = action(admin, PG, "reset", rows=[_row(admin, "kim")])
    assert r.status_code == 200, r.text
    pw = last_temp_password()
    assert mailer().sent[-1].to == "kim@example.invalid"
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "kim")).one()
        assert (code_name(u.login_status), u.fail_count, code_name(u.pw_type)) == ("영구사용", 0, "임시암호")
    assert _kinds(db, user_seq(db, "kim"))[-2:] == ["패스워드변경", "초기화"]
    assert TestClient(app).post("/api/v1/auth/login", json={"user_id": "kim", "password": pw}).json()["next"] == "password"
    assert pw not in r.text


def test_reset_period_user_goes_back_to_period_use(admin, make_user, db):
    make_user("kim", ["구매/수입"])
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "kim")).one()
        u.use_to, u.login_status = clock.today(), code("1001", "영구중지", session=s)
    assert action(admin, PG, "reset", rows=[_row(admin, "kim")]).status_code == 200
    with db() as s:
        assert code_name(s.scalars(select(SyUser).where(SyUser.user_id == "kim")).one().login_status) == "기간사용"


def test_reset_retired_denied(admin, make_user, db):
    # 4.3: 퇴직자는 초기화할 수 없다
    make_user("gone", ["구매/수입"])
    with db() as s:
        e = s.scalars(select(HrEmp).where(HrEmp.emp_no == "Egone")).one()
        e.work_status = code("2003", "퇴직", session=s)
    assert "퇴직자" in _row(admin, "gone")["remark"]
    r = action(admin, PG, "reset", rows=[_row(admin, "gone")])
    assert r.status_code == 409 and "퇴직자" in r.json()["message"]
    assert "초기화" not in _kinds(db, user_seq(db, "gone"))


def test_reset_needs_selection_and_user(admin):
    assert action(admin, PG, "reset", rows=[]).status_code == 422
    assert action(admin, PG, "reset", rows=[{"user_seq": 99999}]).status_code == 409


def test_manager_group_can_reset_but_not_administrators(admin, make_user, login_as, db):
    # 8.1 예외 seed: 그룹 관리자는 이 화면만 읽고쓰기. Administrator 구성원의 비밀번호는 건드릴 수 없다(구현에서 더한 규칙)
    make_user("mgr", ["관리자"])
    make_user("kim", ["구매/수입"])
    make_user("adm2", ["Administrator"])
    m = login_as("mgr")
    assert m.get(f"/api/v1/sy/{PG}/def").json()["auth"]["can_rw"] is True
    assert action(m, PG, "reset", rows=[_row(m, "kim")]).status_code == 200
    r = action(m, PG, "reset", rows=[_row(m, "adm2")])
    assert r.status_code == 403 and "Administrator" in r.json()["message"]
    r = save(m, PG, None, {"sheet1": [{**_row(m, "adm2"), "_state": "U", "new_password": "Hacked!pass2027"}]})
    assert r.status_code == 403
    # Administrator는 할 수 있다
    assert save(admin, PG, None, {"sheet1": [{**_row(admin, "adm2"), "_state": "U", "new_password": "Okay!pass2027x"}]}).status_code == 200


def test_denied_without_authority(make_user, login_as):
    make_user("acc", ["회계"])
    c = login_as("acc")
    assert query(c, PG).status_code == 403
    assert action(c, PG, "reset", rows=[{"user_seq": 1}]).status_code == 403
    assert save(c, PG, None, {"sheet1": []}).status_code == 403
    make_user("hr", ["인사"])
    assert query(login_as("hr"), PG).status_code == 403
    _ = (PASSWORD, group_seq, json)


def test_admin_change_and_reset_revoke_all_sessions_of_target(admin, make_user, login_as, db):
    """관리자가 비밀번호를 바꾸거나 초기화하면 그 사용자의 살아 있는 세션은 모두 끝난다(훔친 세션이 살아남지 못하게)."""
    make_user("kim", ["구매/수입"])
    make_user("lee", ["구매/수입"])
    k1, k2 = login_as("kim"), login_as("kim")
    l1 = login_as("lee")
    assert k1.get("/api/v1/auth/me").status_code == 200 and k2.get("/api/v1/auth/me").status_code == 200
    cur = _row(admin, "kim")
    r = save(admin, PG, None, {"sheet1": [{**cur, "_state": "U", "new_password": "Newpass!2027x"}]})
    assert r.status_code == 200, r.text
    assert k1.get("/api/v1/auth/me").status_code == 401 and k2.get("/api/v1/auth/me").status_code == 401
    assert l1.get("/api/v1/auth/me").status_code == 200  # 다른 사용자는 그대로
    assert admin.get("/api/v1/auth/me").status_code == 200
    # 초기화도 같다
    l2 = login_as("lee")
    r = action(admin, PG, "reset", rows=[_row(admin, "lee")])
    assert r.status_code == 200, r.text
    assert l1.get("/api/v1/auth/me").status_code == 401 and l2.get("/api/v1/auth/me").status_code == 401
