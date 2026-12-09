"""프로젝트권한등록 (ERP 02 5.1절 S12, 3.8·8.3절). 권한등록 화면이 쓰는 테이블을 `pj.services.has_project_access`가 읽는지도 맞대어 본다."""

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.web.principal import Principal

from erp.modules.pj import services
from erp.modules.pj.models import PjAuth, PjOrg, PjSuperAuth
from erp.modules.sy.models import SyAuthChangeLog, SyDataChangeLog, SyUser

from .masterkit import ctx_system, make_emp, make_project, make_resource

P = "/api/v1/pj/FrmWPJAuth"


@pytest.fixture()
def world(db):
    """프로젝트 둘, 인적자원이 있는 사원 셋, 인적자원이 없는 사원 하나. 첫 사원 둘은 프로젝트 A의 수행조직이다."""
    with ctx_system(), db() as s:
        a, b = make_project(s, "T-AU-A"), make_project(s, "T-AU-B")
        e1, e2, e3, e4 = (make_emp(s, f"TA{n}") for n in range(1, 5))
        for e in (e1, e2, e3):
            make_resource(s, e)
        from erp.modules.pj.models import PjPosition

        pos = s.scalars(select(PjPosition).where(PjPosition.position_name == "설계")).one()
        for n, e in enumerate((e1, e2), start=1):
            r = make_resource_of(s, e)
            s.add(PjOrg(pjt_seq=a.pjt_seq, serl=n, res_seq=r, position_seq=pos.position_seq))
        s.commit()
        return {"a": a.pjt_seq, "b": b.pjt_seq, "e1": e1.emp_seq, "e2": e2.emp_seq, "e3": e3.emp_seq, "e4": e4.emp_seq}


def make_resource_of(s, emp):
    from erp.modules.pj.models import PjResource

    return s.scalars(select(PjResource).where(PjResource.emp_seq == emp.emp_seq)).one().res_seq


def _open(c, pjt):
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"pjt_seq": pjt}, "from": "project"})
    assert r.status_code == 200, r.text
    return r.json()


def _save(c, pjt, *rows):
    return c.post(f"{P}/save", json={"head": {"pjt_seq": pjt}, "sheets": {"auth": list(rows)}})


def _auth_emps(c, pjt):
    return sorted(r["emp_seq"] for r in _open(c, pjt)["sheets"]["auth"]["rows"])


def test_def(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["layout"]["left"] == ["project"] and [s["id"] for s in d["sheets"]] == ["project", "auth", "nonauth"]
    assert d["sheets"][0]["select_query"] and d["actions"][0]["id"] == "grant"
    assert [c["label"] for c in d["cond"]] == ["사업단위", "프로젝트유형", "프로젝트명", "프로젝트번호", "진행구분"]


def test_project_list_filters(admin, world):
    rows = admin.post(f"{P}/query", json={"cond": {"pjt_no": "T-AU-"}}).json()
    assert rows["head"] is None and [r["pjt_no"] for r in rows["sheets"]["project"]["rows"]] == ["T-AU-A", "T-AU-B"]
    only = admin.post(f"{P}/query", json={"cond": {"pjt_name": "시험프로젝트T-AU-B"}}).json()["sheets"]["project"]["rows"]
    assert [r["pjt_no"] for r in only] == ["T-AU-B"] and only[0]["status_cd_nm"] == "확정"


def test_open_shows_nonauth_org_members(admin, world):  # 수행조직 중 권한 없는 사원
    q = _open(admin, world["a"])
    assert q["head"]["pjt_no"] == "T-AU-A" and q["sheets"]["auth"]["rows"] == []
    non = q["sheets"]["nonauth"]["rows"]
    assert sorted(r["emp_seq"] for r in non) == sorted([world["e1"], world["e2"]]) and non[0]["position_nm"] == "설계"
    assert _open(admin, world["b"])["sheets"]["nonauth"]["rows"] == []  # 수행조직이 없는 프로젝트


# ---- 3.8절: 인적자원에 사원이 연결된 사람만
def test_add_requires_resource_link(admin, world):
    r = _save(admin, world["b"], {"_state": "A", "emp_seq": world["e4"]})  # 인적자원 없음
    assert r.status_code == 422
    assert any(e["block"] == "auth" and e["row"] == 0 and e["field"] == "emp_seq" for e in r.json()["errors"])
    r = _save(admin, world["b"], {"_state": "A", "emp_seq": world["e3"]})  # 수행조직에 없어도 고를 수 있다
    assert r.status_code == 200, r.text
    got = _open(admin, world["b"])["sheets"]["auth"]["rows"]
    assert [x["emp_seq"] for x in got] == [world["e3"]] and got[0]["emp_no"] == "TA3" and got[0]["grant_kind"] == "수동"
    assert got[0]["granted_by_nm"] == "admin" and got[0]["granted_at"]


def test_duplicate_refused(admin, world):
    assert _save(admin, world["a"], {"_state": "A", "emp_seq": world["e1"]}).status_code == 200
    r = _save(admin, world["a"], {"_state": "A", "emp_seq": world["e1"]})
    assert r.status_code == 422 and any(e["field"] == "emp_seq" for e in r.json()["errors"])
    r = _save(admin, world["b"], {"_state": "A", "emp_seq": world["e2"]}, {"_state": "A", "emp_seq": world["e2"]})
    assert r.status_code == 422 and any(e["row"] == 1 for e in r.json()["errors"])
    assert _auth_emps(admin, world["b"]) == []  # 한 건이라도 틀리면 모두 저장하지 않는다


def test_grant_moves_nonauth_to_auth(admin, world):
    non = _open(admin, world["a"])["sheets"]["nonauth"]["rows"]
    r = admin.post(f"{P}/actions/grant", json={"rows": [non[0]]})
    assert r.status_code == 200 and "1명" in r.json()["message"]
    q = _open(admin, world["a"])
    assert [x["emp_seq"] for x in q["sheets"]["auth"]["rows"]] == [non[0]["emp_seq"]]
    assert len(q["sheets"]["nonauth"]["rows"]) == 1
    assert admin.post(f"{P}/actions/grant", json={"rows": []}).status_code == 422
    # 이미 있으면 다시 만들지 않는다
    r = admin.post(f"{P}/actions/grant", json={"rows": [non[0]]})
    assert r.status_code == 200 and "0명" in r.json()["message"]


def test_delete_row(admin, world):
    _save(admin, world["a"], {"_state": "A", "emp_seq": world["e1"]}, {"_state": "A", "emp_seq": world["e3"]})
    rows = _open(admin, world["a"])["sheets"]["auth"]["rows"]
    gone = next(r for r in rows if r["emp_seq"] == world["e3"])
    assert _save(admin, world["a"], {**gone, "_state": "D"}).status_code == 200
    assert _auth_emps(admin, world["a"]) == [world["e1"]]
    # 다른 프로젝트의 권한 행을 지우려 하면 거절
    r = _save(admin, world["b"], {**rows[0], "_state": "D"})
    assert r.status_code == 422


# ---- S12 규칙: 권한 변경은 변경 이력에 남긴다
def test_changes_are_logged(admin, world, db):
    _save(admin, world["a"], {"_state": "A", "emp_seq": world["e1"]})
    rows = _open(admin, world["a"])["sheets"]["auth"]["rows"]
    _save(admin, world["a"], {**rows[0], "_state": "D"})
    with db() as s:
        logs = list(s.scalars(select(SyAuthChangeLog).order_by(SyAuthChangeLog.log_seq)))
        mine = [x for x in logs if "T-AU-A" in (x.detail or "")]
        assert [x.work_kind for x in mine] == ["추가", "삭제"]
        assert "프로젝트" in mine[0].detail and "TA1" in mine[0].detail
        kinds = [x.work_kind for x in s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "pj_auth"))]
        assert "추가" in kinds and "삭제" in kinds  # 테이블 변경 이력(`__change_log__`)도 같이


# ---- 이 화면이 쓰는 테이블을 has_project_access가 읽는다(8.3절)
def test_screen_and_has_project_access_agree(admin, world, db):
    who = Principal(user_seq=99, user_id="x", emp_seq=world["e1"])
    with db() as s:
        assert not services.has_project_access(s, world["a"], who)
    _save(admin, world["a"], {"_state": "A", "emp_seq": world["e1"]})
    with db() as s:
        assert services.has_project_access(s, world["a"], who) and not services.has_project_access(s, world["b"], who)
        assert services.accessible_pjt_seqs(s, who) == {world["a"]}
    row = _open(admin, world["a"])["sheets"]["auth"]["rows"][0]
    _save(admin, world["a"], {**row, "_state": "D"})
    with db() as s:
        assert not services.has_project_access(s, world["a"], who)


# ---- 8.3절: 이 화면에도 프로젝트 데이터 권한이 걸린다
def test_data_auth_applies_to_this_screen(admin, world, db, make_user, login_as):
    make_user("pjpmo1", ["프로젝트"])
    with db() as s:
        emp = s.scalars(select(SyUser).where(SyUser.user_id == "pjpmo1")).one().emp_seq
    c = login_as("pjpmo1")
    assert c.post(f"{P}/query", json={"cond": {"pjt_no": "T-AU-"}}).json()["sheets"]["project"]["rows"] == []
    assert c.post(f"{P}/query", json={"cond": {}, "key": {"pjt_seq": world["a"]}}).status_code == 403
    assert _save(c, world["a"], {"_state": "A", "emp_seq": world["e1"]}).status_code == 403
    # 권한이 생기면 자기 프로젝트만 보인다
    with ctx_system(), db() as s:
        s.add(PjAuth(pjt_seq=world["a"], emp_seq=emp))
        s.commit()
    rows = c.post(f"{P}/query", json={"cond": {"pjt_no": "T-AU-"}}).json()["sheets"]["project"]["rows"]
    assert [r["pjt_no"] for r in rows] == ["T-AU-A"]
    assert _save(c, world["a"], {"_state": "A", "emp_seq": world["e1"]}).status_code == 200
    assert c.post(f"{P}/query", json={"cond": {}, "key": {"pjt_seq": world["b"]}}).status_code == 403
    # 슈퍼 권한자는 모두 본다
    with ctx_system(), db() as s:
        s.add(PjSuperAuth(emp_seq=emp, granted_at=clock.now()))
        s.commit()
    assert len(c.post(f"{P}/query", json={"cond": {"pjt_no": "T-AU-"}}).json()["sheets"]["project"]["rows"]) == 2


def test_auth_emp_codehelp_only_resource_linked(admin, world):
    rows = admin.get("/api/v1/sy/codehelp/pj_auth_emp", params={"q": "TA"}).json()["rows"]
    assert sorted(r["emp_no"] for r in rows) == ["TA1", "TA2", "TA3"]  # TA4는 인적자원이 없다
    assert rows[0]["res_nm"] and rows[0]["emp_seq"]


def test_rw_needed(make_user, login_as, world):
    make_user("pjpmo2", ["프로젝트"])
    make_user("pjsales2", ["영업/수출"])
    assert login_as("pjpmo2").get(f"{P}/def").json()["auth"]["can_rw"]
    c = login_as("pjsales2")
    assert c.get(f"{P}/def").json()["auth"]["can_read"] and not c.get(f"{P}/def").json()["auth"]["can_rw"]
    assert c.post(f"{P}/actions/grant", json={"rows": [{"pjt_seq": world["a"], "emp_seq": world["e1"]}]}).status_code == 403
