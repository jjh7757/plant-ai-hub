"""프로젝트슈퍼권한등록 (ERP 02 5.1절 S13, 3.8·8.3절)."""

import pytest
from sqlalchemy import select

from plant_common.web.principal import Principal

from erp.modules.pj import services
from erp.modules.pj.models import PjProject, PjSuperAuth
from erp.modules.sy.models import SyAuthChangeLog

from .masterkit import ctx_system, make_emp, make_project

P = "/api/v1/pj/FrmWPJSuperAuth"


@pytest.fixture()
def emps(db):
    with ctx_system(), db() as s:
        e1, e2 = make_emp(s, "TS1"), make_emp(s, "TS2")
        make_project(s, "T-SU-A")
        s.commit()
        return {"e1": e1.emp_seq, "e2": e2.emp_seq}


def _rows(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def _save(c, *rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": list(rows)}})


def test_def(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["head"] is None and [c["name"] for c in d["sheets"][0]["columns"] if c["required"]] == ["emp_seq"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c["hidden"]] == ["사원", "사번", "부서", "등록일", "등록자", "비고"]


def test_add_update_delete_by_administrator(admin, emps):
    assert _save(admin, {"_state": "A", "emp_seq": emps["e1"], "note": "PMO 총괄"}).status_code == 200
    rows = _rows(admin)
    assert len(rows) == 1 and rows[0]["emp_no"] == "TS1" and rows[0]["note"] == "PMO 총괄"
    assert rows[0]["granted_by_nm"] == "admin" and rows[0]["granted_at"]  # 등록자·등록일은 서버가 정한다
    # 비고는 고칠 수 있고 등록일은 그대로다
    assert _save(admin, {**rows[0], "_state": "U", "note": "고침", "granted_at": "2001-01-01T00:00:00"}).status_code == 200
    again = _rows(admin)[0]
    assert again["note"] == "고침" and again["granted_at"] == rows[0]["granted_at"]
    assert _save(admin, {**again, "_state": "D"}).status_code == 200 and _rows(admin) == []


def test_unique_and_existing_emp(admin, emps):
    assert _save(admin, {"_state": "A", "emp_seq": emps["e1"]}).status_code == 200
    r = _save(admin, {"_state": "A", "emp_seq": emps["e1"]})
    assert r.status_code == 422 and any(e["field"] == "emp_seq" and e["block"] == "sheet1" for e in r.json()["errors"])
    r = _save(admin, {"_state": "A", "emp_seq": emps["e2"]}, {"_state": "A", "emp_seq": emps["e2"]})
    assert r.status_code == 422 and any(e["row"] == 1 for e in r.json()["errors"])
    assert _save(admin, {"_state": "A", "emp_seq": 987654}).status_code == 422
    assert _save(admin, {"_state": "A"}).status_code == 422  # 사원은 필수


# ---- S13 규칙: 등록·삭제는 Administrator만
def test_only_administrator_can_change(admin, emps, make_user, login_as):
    _save(admin, {"_state": "A", "emp_seq": emps["e1"]})
    make_user("pjpmo3", ["프로젝트"])
    c = login_as("pjpmo3")
    auth = c.get(f"{P}/def").json()["auth"]
    assert auth["can_read"] and not auth["can_rw"]  # seed가 읽기만 준다
    assert _save(c, {"_state": "A", "emp_seq": emps["e2"]}).status_code == 403
    assert [r["emp_no"] for r in _rows(c)] == ["TS1"]  # 읽을 수는 있다
    assert admin.get(f"{P}/def").json()["auth"]["can_rw"]


def test_rw_group_without_admin_is_refused_by_server(admin, emps, make_user, login_as, db):
    from erp.modules.sy.models import SyGroupProgExcept, SyProgram, SyUserGroup

    with db() as s:  # 읽기만 주는 그룹 예외를 지워 8.1절 표 그대로 읽고쓰기가 되게 한다
        g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == "프로젝트")).one()
        p = s.scalars(select(SyProgram).where(SyProgram.program_id == "FrmWPJSuperAuth")).one()
        for ex in s.scalars(select(SyGroupProgExcept).where(SyGroupProgExcept.group_seq == g.group_seq,
                                                            SyGroupProgExcept.program_seq == p.program_seq)):
            s.delete(ex)
        s.commit()
    make_user("pjpmo4", ["프로젝트"])
    c = login_as("pjpmo4")
    assert c.get(f"{P}/def").json()["auth"]["can_rw"]
    r = _save(c, {"_state": "A", "emp_seq": emps["e2"]})
    assert r.status_code == 403 and "Administrator" in r.json()["message"]
    assert _rows(admin) == []


def test_super_auth_sees_all_projects(admin, emps, db):  # 8.3절: has_project_access·accessible_pjt_seqs가 이 테이블을 읽는다
    who = Principal(user_seq=99, user_id="x", emp_seq=emps["e1"])
    with db() as s:
        assert services.accessible_pjt_seqs(s, who) == set()
    _save(admin, {"_state": "A", "emp_seq": emps["e1"]})
    with db() as s:
        assert services.accessible_pjt_seqs(s, who) is None  # 모든 프로젝트
        p = s.scalars(select(PjProject.pjt_seq)).first()
        assert services.has_project_access(s, p, who)
    row = _rows(admin)[0]
    _save(admin, {**row, "_state": "D"})
    with db() as s:
        assert services.accessible_pjt_seqs(s, who) == set()


def test_changes_logged(admin, emps, db):
    _save(admin, {"_state": "A", "emp_seq": emps["e1"]})
    _save(admin, {**_rows(admin)[0], "_state": "D"})
    with db() as s:
        mine = [x for x in s.scalars(select(SyAuthChangeLog).order_by(SyAuthChangeLog.log_seq)) if "슈퍼권한" in (x.detail or "")]
        assert [x.work_kind for x in mine] == ["추가", "삭제"] and "TS1" in mine[0].detail
        assert s.scalars(select(PjSuperAuth)).first() is None
