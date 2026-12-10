"""사용자계정변경내역조회 (ERP 01 5.24절, 7.8절)."""

import json

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from erp.modules.sy.models import SyAccountChangeLog

from ..conftest import PASSWORD
from .auth_bundle_helpers import P, action, new_emp, period_cond, query, rows, save, user_seq

PG = "FrmWSYAccountChgList"


def _list(c, **cond):
    r = query(c, PG, {**period_cond(), **cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def _mk(admin, db, emp_no="N001"):
    new_emp(db, emp_no)
    row = action(admin, "FrmWSYUser", "add_emps").json()["rows"]["sheet1"]
    row = next(r for r in row if r["emp_no"] == emp_no)
    assert save(admin, "FrmWSYUser", None, {"sheet1": [row]}).status_code == 200
    return user_seq(db, emp_no)


def test_def_and_required_period(admin):
    d = admin.get(f"{P(PG)}/def").json()["def"]
    assert d["buttons"] == ["query"]
    req = {c["name"] for c in d["cond"] if c.get("required")}
    assert req == {"work_from", "work_to"}  # 일자★
    r = query(admin, PG, {})
    assert r.status_code == 422 and {e["block"] for e in r.json()["errors"]} == {"cond"}
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "작업일시", "작업자", "작업자ID", "처리유형", "사용자", "사용자ID", "작업프로그램", "접속IP", "변경내용"]


def test_shows_worker_target_kind_and_program(admin, db):
    uid = _mk(admin, db)
    got = _list(admin, target_user_seq=uid)
    assert [r["work_kind_nm"] for r in got] == ["패스워드변경", "생성"]  # 최근 것이 위
    r = got[1]
    assert r["worker_id"] == "admin" and r["target_id"] == "N001" and r["program_nm"] == "사용자등록"
    assert json.loads(r["detail"])["user_id"] == "N001" and r["work_at"][:4] == str(clock.today().year)


def test_filters_user_kind_and_period(admin, db):
    uid = _mk(admin, db)
    _mk(admin, db, "N002")
    assert {r["target_id"] for r in _list(admin, target_user_seq=uid)} == {"N001"}
    kinds = {r["work_kind_nm"] for r in _list(admin, work_kind=code("1006", "생성"))}
    assert kinds == {"생성"}
    past = {"work_from": "2020-01-01", "work_to": "2020-01-31"}
    assert query(admin, PG, past).json()["sheets"]["sheet1"]["rows"] == []


def test_system_work_has_no_worker(admin, make_user, client, db):
    # 7.8절: 로그인 실패는 계정 변경 기록에 남고 작업자가 없다(시스템 작업)
    make_user("kim", ["구매/수입"])
    assert client.post("/api/v1/auth/login", json={"user_id": "kim", "password": "Wrong!pass1"}).status_code == 401
    got = [r for r in _list(admin, work_kind=code("1006", "로그인실패"))]
    r = next(x for x in got if x["target_id"] == "kim")
    assert r["worker_nm"] == "시스템" and r["worker_id"] is None and json.loads(r["detail"]) == {"fail_count": 1}


def test_password_never_shown_even_if_a_log_has_it(admin, make_user, db):
    # 6.6절: 비밀번호와 키는 기록에 넣지 않는다. 혹시 들어간 항목이 있어도 조회에서 가린다
    make_user("kim", ["구매/수입"])
    secret = "Sup3r!secretvalue"
    with db() as s:
        s.add(SyAccountChangeLog(work_at=clock.now(), worker_user_seq=None, work_kind=code("1006", "수정", session=s),
                                 target_user_seq=user_seq(db, "kim"),
                                 detail=json.dumps({"password": secret, "pw_hash": "$argon2id$x", "email": ["a", "b"]})))
    text = query(admin, PG, period_cond()).text
    assert secret not in text and "$argon2" not in text and "(가림)" in text and '\\"email\\"' in text


def test_password_change_flow_leaves_no_secret(admin, make_user, db):
    make_user("kim", ["구매/수입"])
    cur = rows(admin, "FrmWSYUserPw", "sheet1", {"user_id": "kim"})[0]
    good = "Changed!pw2027q"
    assert save(admin, "FrmWSYUserPw", None, {"sheet1": [{**cur, "_state": "U", "new_password": good}]}).status_code == 200
    text = query(admin, PG, period_cond()).text
    assert good not in text and "argon2" not in text and "패스워드변경" in text


def test_records_cannot_be_changed_through_the_api(admin, db):
    # 7.8절: 기록 테이블은 화면과 API 어디에서도 고치거나 지울 수 없다
    # (공용 틀이 editable=False·row_delete=False 시트의 변경 행을 먼저 422로 거절한다)
    assert save(admin, PG, None, {"sheet1": [{"_state": "D", "log_seq": 1}]}).status_code == 422
    assert admin.post(f"{P(PG)}/delete", json={"key": {"log_seq": 1}}).status_code == 403
    assert action(admin, PG, "x").status_code == 404
    assert "save" not in admin.get(f"{P(PG)}/def").json()["def"]["buttons"]


def test_manager_group_reads_but_others_denied(admin, make_user, login_as, db):
    _mk(admin, db)
    make_user("mgr", ["관리자"])  # 8.1: OPR-001 읽기
    m = login_as("mgr")
    assert m.get(f"{P(PG)}/def").json()["auth"]["can_rw"] is False
    assert len(_list(m)) >= 2
    assert save(m, PG, None, {"sheet1": []}).status_code == 403
    for who, grp in (("acc", "회계"), ("hr", "인사")):
        make_user(who, [grp])
        assert query(login_as(who), PG, period_cond()).status_code == 403
    _ = (PASSWORD, select)
