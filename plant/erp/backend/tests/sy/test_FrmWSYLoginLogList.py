"""로그인내역조회 (ERP 01 5.34절) — sy_login_log 조회."""

from datetime import timedelta

from fastapi.testclient import TestClient

from plant_common import clock
from plant_common.codes import code

from erp.modules.da.models import DaDept
from erp.modules.hr.models import HrEmp

from ..conftest import PASSWORD, do_login

P = "/api/v1/sy/FrmWSYLoginLogList"


def _q(c, **cond):
    today = clock.today().isoformat()
    body = {"login_from": today, "login_to": today, **cond}
    r = c.post(f"{P}/query", json={"cond": body})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def _attempts(app, make_user):
    make_user("lee", ["구매/수입"])
    c = TestClient(app)
    c.post("/api/v1/auth/login", json={"user_id": "lee", "password": "Wrong!pass1"})
    c.post("/api/v1/auth/login", json={"user_id": "nobody", "password": "x"})
    do_login(TestClient(app), "lee", PASSWORD)


def test_def_is_query_only_with_required_period(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["kind"] == "조회" and d["buttons"] == ["query"]
    required = {f["name"] for f in d["cond"] if f.get("required")}
    assert required == {"login_from", "login_to"}
    r = admin.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 422 and {e["field"] for e in r.json()["errors"]} == {"login_from", "login_to"}


def test_rows_columns_5_34(admin, app, make_user):
    _attempts(app, make_user)
    rows = _q(admin)
    lee_ok = next(r for r in rows if r["input_user_id"] == "lee" and r["result_nm"] == "성공")
    assert lee_ok["emp_name"] == "lee님" and lee_ok["client_ip"] and lee_ok["login_at"]
    unknown = next(r for r in rows if r["input_user_id"] == "no***")  # 없는 ID는 앞 몇 글자만 남긴다
    assert not any(r["input_user_id"] == "nobody" for r in rows)
    assert unknown["result_nm"] == "없는사용자" and unknown["emp_name"] is None
    assert any(r["input_user_id"] == "admin" and r["result_nm"] == "성공" and r["mfa_method_nm"] == "E-mail" for r in rows)
    assert rows[0]["login_at"] >= rows[-1]["login_at"]  # 최근 것이 위


def test_filters(admin, app, make_user, db):
    _attempts(app, make_user)
    assert {r["input_user_id"] for r in _q(admin, user_id="lee")} == {"lee"}
    assert {r["result_nm"] for r in _q(admin, only_fail=True)} == {"비밀번호오류", "없는사용자"}
    assert {r["result_nm"] for r in _q(admin, result=code("1022", "성공"))} == {"성공"}
    # 부서 조건: 그 부서 소속 사원의 기록만
    with db() as s:
        d = DaDept(dept_cd="TD1", dept_name="시험부서")
        s.add(d)
        s.flush()
        s.query(HrEmp).filter_by(emp_no="Elee").one().dept_seq = d.dept_seq
        dept_seq = d.dept_seq
    rows = _q(admin, dept_seq=dept_seq)
    assert rows and {r["input_user_id"] for r in rows} == {"lee"} and rows[0]["dept_name"] == "시험부서"


def test_period_boundaries(admin, app, make_user):
    _attempts(app, make_user)
    tomorrow = (clock.today() + timedelta(days=1)).isoformat()
    r = admin.post(f"{P}/query", json={"cond": {"login_from": tomorrow, "login_to": tomorrow}})
    assert r.json()["sheets"]["sheet1"]["rows"] == []
    y = (clock.today() - timedelta(days=1)).isoformat()
    r = admin.post(f"{P}/query", json={"cond": {"login_from": y, "login_to": clock.today().isoformat()}})
    assert r.json()["sheets"]["sheet1"]["rows"]
    r = admin.post(f"{P}/query", json={"cond": {"login_from": clock.today().isoformat(), "login_to": y}})
    assert r.status_code == 422


def test_read_group_can_open_but_not_write(make_user, login_as):
    # 8.1절: 회계 그룹은 [운영] 사용자정의코드/운영정보 R
    make_user("acc", ["회계"])
    c = login_as("acc")
    assert c.get(f"{P}/def").json()["auth"]["can_rw"] is False
    assert _q(c) is not None
    make_user("prod", ["생산"])
    assert login_as("prod").post(f"{P}/query", json={"cond": {}}).status_code == 403


def test_excel_export(admin):
    today = clock.today().isoformat()
    r = admin.get(f"{P}/excel", params={"login_from": today, "login_to": today})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
