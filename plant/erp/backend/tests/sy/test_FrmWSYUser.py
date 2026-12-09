"""사용자등록 (ERP 01 5.12절, 4.1·4.3·7.6절)."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.mail import mailer

from erp.modules.hr.models import HrEmp
from erp.modules.sy.models import SyAccountChangeLog, SyUser, SyUserProgExcept, SyProgram

from .auth_bundle_helpers import action, group_seq, last_temp_password, new_emp, query, rows, save, user_seq

PG = "FrmWSYUser"


def _add_rows(admin, params=None):
    r = action(admin, PG, "add_emps", params=params or {})
    assert r.status_code == 200, r.text
    return r.json()["rows"]["sheet1"]  # 규격 2.6절 액션 응답 rows


def _create(admin, db, emp_no="N001", **kw):
    new_emp(db, emp_no, **kw)
    mine = [r for r in _add_rows(admin) if r["emp_no"] == emp_no]
    assert len(mine) == 1
    r = save(admin, PG, None, {"sheet1": mine})
    assert r.status_code == 200, r.text
    return mine[0]


def _logs(db, uid):
    with db() as s:
        return [code_name(x.work_kind) for x in s.scalars(select(SyAccountChangeLog)
                .where(SyAccountChangeLog.target_user_seq == uid).order_by(SyAccountChangeLog.log_seq))]


def test_def_buttons(admin):
    d = admin.get(f"/api/v1/sy/{PG}/def").json()["def"]
    assert d["buttons"] == ["query", "save", "delete_row"]
    assert [a["id"] for a in d["actions"]] == ["add_emps"]


def test_add_emps_create_and_temp_password(admin, db, app):
    # 5.12 규칙, 4.1: 미등록사원추가 → 저장하면 임시 비밀번호를 사원 이메일로 보내고 임시암호로 둔다
    new_emp(db, "N001", "신입")
    listed = _add_rows(admin)
    row = next(r for r in listed if r["emp_no"] == "N001")
    assert row["user_id"] == "N001" and row["_state"] == "A" and row["is_active"] is True
    assert row["login_status"] == code("1001", "영구사용") and row["pw_type"] == code("1002", "임시암호")
    assert admin.post("/api/v1/sy/FrmWSYUser/query", json={"cond": {"user_id": "N001"}}).json()["sheets"]["sheet1"]["rows"] == []  # 저장 전
    r = save(admin, PG, None, {"sheet1": [row]})
    assert r.status_code == 200, r.text
    got = rows(admin, PG, "sheet1", {"user_id": "N001"})[0]
    assert got["pw_type_nm"] == "임시암호" and got["login_status_nm"] == "영구사용" and got["user_kind_nm"] == "내부사원"
    assert "pw_hash" not in got and "password" not in str(got).lower()  # 화면에 비밀번호·해시가 없다
    mail = mailer().sent[-1]
    assert mail.to == "n001@example.invalid" and "임시 비밀번호" in mail.body
    pw = last_temp_password()
    c = TestClient(app)
    res = c.post("/api/v1/auth/login", json={"user_id": "N001", "password": pw})
    assert res.status_code == 200 and res.json()["next"] == "password"  # 4.4절 6단계: 첫 로그인은 비밀번호 변경을 강제
    uid = user_seq(db, "N001")
    assert _logs(db, uid) == ["생성", "패스워드변경"]
    with db() as s:
        detail = " ".join(x.detail for x in s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_user_seq == uid)))
        assert pw not in detail and "pw_hash" not in detail  # 기록에도 없다
        assert s.get(SyUser, uid).auth_review_needed is False


def test_id_basis_email_and_filters(admin, db):
    new_emp(db, "N002", email="kim.nine@example.invalid")
    new_emp(db, "X001", ext=True, contract_to=clock.today() + timedelta(days=60))
    mail_rows = _add_rows(admin, {"id_basis": code("1005", "이메일"), "emp_kind": "internal"})
    assert next(r for r in mail_rows if r["emp_no"] == "N002")["user_id"] == "kim.nine"
    assert all(r["emp_no"] != "X001" and r["user_kind"] == code("2001", "내부사원") for r in mail_rows)  # 내부사원만
    ext_rows = _add_rows(admin, {"emp_kind": "external"})
    assert "X001" in [r["emp_no"] for r in ext_rows] and all(r["user_kind"] == code("2001", "외부사원") for r in ext_rows)


def test_duplicate_user_id_and_one_user_per_emp(admin, db):
    # 7.6 사용자: 사용자ID 유일, 사원 하나에 사용자 하나
    _create(admin, db, "N001")
    emp2 = new_emp(db, "N002")
    r = save(admin, PG, None, {"sheet1": [{"_state": "A", "user_id": "N001", "emp_seq": emp2}]})
    assert r.status_code == 422 and (r.json()["errors"][0]["block"], r.json()["errors"][0]["field"]) == ("sheet1", "user_id")
    with db() as s:
        emp1 = s.scalars(select(HrEmp.emp_seq).where(HrEmp.emp_no == "N001")).one()
    r = save(admin, PG, None, {"sheet1": [{"_state": "A", "user_id": "other", "emp_seq": emp1}]})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "emp_seq"
    r = save(admin, PG, None, {"sheet1": [{"_state": "A", "user_id": "dup", "emp_seq": emp2},
                                          {"_state": "A", "user_id": "dup", "emp_seq": emp2}]})
    assert r.status_code == 422  # 같은 요청 안의 중복도 거절


def test_retired_cannot_be_added(admin, db):
    # 5.12 규칙: 퇴직자는 추가할 수 없다. 미등록사원추가에도 나오지 않는다
    emp = new_emp(db, "R001", retired=True)
    assert all(r["emp_no"] != "R001" for r in _add_rows(admin))
    r = save(admin, PG, None, {"sheet1": [{"_state": "A", "user_id": "R001", "emp_seq": emp}]})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "emp_seq"


def test_external_default_status_and_contract_limit(admin, db):
    # 5.12 규칙, 4.3·8.3절: 외부사원은 기간사용이 기본이고 사용종료일은 계약종료일을 넘을 수 없다
    end = clock.today() + timedelta(days=90)
    new_emp(db, "X001", "협력직원", ext=True, contract_to=end)
    row = next(r for r in _add_rows(admin) if r["emp_no"] == "X001")
    assert row["login_status"] == code("1001", "기간사용") and row["use_to"] == end.isoformat()
    over = {**row, "use_to": (end + timedelta(days=1)).isoformat()}
    r = save(admin, PG, None, {"sheet1": [over]})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "use_to"
    assert save(admin, PG, None, {"sheet1": [row]}).status_code == 200
    got = rows(admin, PG, "sheet1", {"user_id": "X001"})[0]
    assert got["login_status_nm"] == "기간사용" and got["user_kind_nm"] == "외부사원" and got["use_to"] == end.isoformat()


def test_fixed_term_employee_defaults_to_period_use(admin, db):
    end = clock.today() + timedelta(days=30)
    new_emp(db, "T001", employ="기간제", contract_to=end)
    row = next(r for r in _add_rows(admin) if r["emp_no"] == "T001")
    assert row["login_status"] == code("1001", "기간사용")


def test_row_delete_is_soft_delete(admin, db, app):
    # 5.12 규칙: 행삭제는 사용자를 지우지 않고 삭제 표시와 영구중지
    _create(admin, db, "N001")
    pw = last_temp_password()
    uid = user_seq(db, "N001")
    r = save(admin, PG, None, {"sheet1": [{"_state": "D", "user_seq": uid}]})
    assert r.status_code == 200, r.text
    assert rows(admin, PG, "sheet1", {"user_id": "N001"}) == []
    with db() as s:
        u = s.get(SyUser, uid)
        assert u.is_deleted is True and code_name(u.login_status) == "영구중지"
    assert _logs(db, uid)[-1] == "삭제"
    assert TestClient(app).post("/api/v1/auth/login", json={"user_id": "N001", "password": pw}).status_code == 401


def test_update_logs_account_changes(admin, db, app):
    # 5.12 규칙, 7.8: 모든 변경은 계정 변경 기록에 남는다. 4.3: 관리자가 상태를 영구중지로 바꾸면 로그인할 수 없다
    _create(admin, db, "N001")
    pw = last_temp_password()
    cur = rows(admin, PG, "sheet1", {"user_id": "N001"})[0]
    r = save(admin, PG, None, {"sheet1": [{**cur, "_state": "U", "email": "new@example.invalid",
                                           "login_status": code("1001", "영구중지")}]})
    assert r.status_code == 200, r.text
    uid = user_seq(db, "N001")
    assert _logs(db, uid)[-2:] == ["로그인상태변경", "수정"]
    assert TestClient(app).post("/api/v1/auth/login", json={"user_id": "N001", "password": pw}).status_code == 401
    with db() as s:
        logs = list(s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_user_seq == uid)
                              .order_by(SyAccountChangeLog.log_seq)))
        assert '"영구사용", "영구중지"' in logs[-2].detail and "new@example.invalid" in logs[-1].detail
        assert logs[-1].worker_user_seq is not None


def test_stale_update_conflict(admin, db):
    _create(admin, db, "N001")
    cur = rows(admin, PG, "sheet1", {"user_id": "N001"})[0]
    r = save(admin, PG, None, {"sheet1": [{**cur, "_state": "U", "updated_at": "2000-01-01T00:00:00"}]})
    assert r.status_code == 409


def test_retired_account_cannot_be_reactivated(admin, db):
    # 4.2·8.4 퇴사자 계정 회수: 퇴직자의 계정을 로그인 가능 상태로 되돌릴 수 없다(구현에서 더한 규칙)
    _create(admin, db, "N001")
    with db() as s:
        e = s.scalars(select(HrEmp).where(HrEmp.emp_no == "N001")).one()
        e.work_status = code("2003", "퇴직", session=s)
        u = s.scalars(select(SyUser).where(SyUser.user_id == "N001")).one()
        u.login_status = code("1001", "영구중지", session=s)
    cur = rows(admin, PG, "sheet1", {"user_id": "N001"})[0]
    r = save(admin, PG, None, {"sheet1": [{**cur, "_state": "U", "login_status": code("1001", "영구사용")}]})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "login_status"


def test_mfa_method_email_only(admin, db):
    # 2.3 만들지 않는 것: 2단계 인증 수단 SMS·알림톡은 코드값만 있다
    _create(admin, db, "N001")
    cur = rows(admin, PG, "sheet1", {"user_id": "N001"})[0]
    r = save(admin, PG, None, {"sheet1": [{**cur, "_state": "U", "mfa_method": code("1004", "SMS")}]})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "mfa_method"


def test_last_administrator_account_is_protected(admin, make_user, db):
    # 5.14 규칙의 연장: 로그인할 수 있는 Administrator 구성원이 한 명 이상 남아야 한다
    with db() as s:  # 시연 seed가 넣은 다른 관리자가 있어도 admin 하나만 남긴 상태에서 시작한다
        from erp.modules.sy.models import SyUserGroupMember

        for m in s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.group_seq == group_seq(db, "Administrator"),
                                                           SyUserGroupMember.user_seq != user_seq(db, "admin"))):
            s.delete(m)
    me = rows(admin, PG, "sheet1", {"user_id": "admin"})[0]
    r = save(admin, PG, None, {"sheet1": [{"_state": "D", "user_seq": me["user_seq"]}]})
    assert r.status_code == 409
    r = save(admin, PG, None, {"sheet1": [{**me, "_state": "U", "login_status": code("1001", "영구중지")}]})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "login_status"
    make_user("adm2", ["Administrator"])
    adm2 = user_seq(db, "adm2")
    assert save(admin, PG, None, {"sheet1": [{"_state": "D", "user_seq": adm2}]}).status_code == 200  # 다른 관리자가 있으면 된다
    # 이제 남은 관리자는 admin 하나뿐이다
    assert save(admin, PG, None, {"sheet1": [{"_state": "D", "user_seq": me["user_seq"]}]}).status_code == 409


def test_query_filters(admin, db):
    _create(admin, db, "N001")
    assert [r["user_id"] for r in rows(admin, PG, "sheet1", {"user_id": "N00"})] == ["N001"]
    assert rows(admin, PG, "sheet1", {"user_id": "ZZZ"}) == []
    assert "N001" not in [r["user_id"] for r in rows(admin, PG, "sheet1", {"user_kind": code("2001", "외부사원")})]


def test_denied_without_authority(make_user, login_as, db):
    # 8.1: 사용자·그룹·권한을 바꾸는 일은 Administrator만. 그룹 관리자는 읽기만(OPR-001 R)
    make_user("acc", ["회계"])
    assert query(login_as("acc"), PG).status_code == 403
    make_user("mgr", ["관리자"])
    m = login_as("mgr")
    assert query(m, PG).status_code == 200
    assert save(m, PG, None, {"sheet1": [{"_state": "A", "user_id": "x", "emp_seq": 1}]}).status_code == 403
    assert action(m, PG, "add_emps").status_code == 403
    # 읽고쓰기 예외를 잘못 줘도 서버가 Administrator가 아니면 한 번 더 거절한다
    with db() as s:
        p = s.scalars(select(SyProgram).where(SyProgram.program_id == PG)).one()
        s.add(SyUserProgExcept(user_seq=user_seq(db, "mgr"), program_seq=p.program_seq, can_rw=True, can_read=True))
    r = save(login_as("mgr"), PG, None, {"sheet1": [{"_state": "A", "user_id": "x", "emp_seq": 1}]})
    assert r.status_code == 403 and "Administrator" in r.json()["message"]
    assert action(login_as("mgr"), PG, "add_emps").status_code == 403
    _ = group_seq
