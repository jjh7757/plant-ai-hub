"""사원조회 (ERP 01 5.9절) — 조회 화면과 Jump."""

from plant_common.codes import code

from tests.hr.orghelp import seq_of_bu, seq_of_dept, seq_of_emp

P = "/api/v1/hr/FrmWHREmpList"


def _q(client, **cond):
    return client.post(f"{P}/query", json={"cond": cond}).json()["sheets"]["sheet1"]["rows"]


def test_def(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["kind"] == "조회" and d["buttons"] == ["query"]
    assert [c["name"] for c in d["cond"]] == ["biz_unit_seq", "dept_seq", "emp_seq", "emp_kind", "employ_type", "work_status",
                                              "grade", "duty", "join_from", "join_to"]
    labels = [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert labels == ["사업단위", "부서", "근무부서", "사원번호", "성명", "내/외부사원유형", "고용형태", "직급", "직책", "직무", "입사일", "퇴사일",
                      "재직구분", "계약종료일", "소속업체", "사용자ID"]
    assert [(j["id"], j["target"]) for j in d["jumps"]] == [("to_emp", "FrmWHREmp"), ("to_ext", "FrmWHRExtEmp")]
    assert d["sheets"][0]["dblclick_jump"] == "to_emp" and d["sheets"][0]["editable"] is False


def test_query_all_and_filters(admin, db):
    rows = _q(admin)
    assert len(rows) == 21 and {r["emp_kind_nm"] for r in rows} == {"내부사원", "외부사원"}
    r = next(x for x in rows if x["emp_no"] == "090011")
    assert (r["biz_unit_cd"], r["dept_nm"], r["grade_nm"], r["duty_nm"], r["job_nm"], r["user_id"]) == (
        "P1", "재무팀", "부장", "팀장", "회계", "090011")
    ext = next(x for x in rows if x["emp_no"] == "X250031")
    assert ext["employ_type_nm"] == "소속외근로자" and ext["contract_to"] == "2027-02-28" and ext["user_id"] == "X250031"
    assert [x["emp_no"] for x in _q(admin, dept_seq=seq_of_dept(db, "D630"))] == ["160022", "180041", "190027", "X250031"]
    assert len(_q(admin, emp_kind=code("2001", "외부사원"))) == 1
    assert len(_q(admin, work_status=code("2003", "휴직"))) == 0
    assert {x["emp_no"] for x in _q(admin, grade=code("2004", "대표이사"))} == {"050001"}
    assert {x["emp_no"] for x in _q(admin, duty=code("2005", "팀장"))} == {"080003", "090011", "100009", "110008"}
    assert {x["emp_no"] for x in _q(admin, join_from="2020-01-01", join_to="2022-12-31")} == {"200031", "210044", "220018"}
    assert len(_q(admin, biz_unit_seq=seq_of_bu(db, "S1"))) == 0  # 서울사무소 소속 시연 인물은 없다
    assert [x["emp_no"] for x in _q(admin, emp_seq=seq_of_emp(db, "150012"))] == ["150012"]
    assert len(_q(admin, employ_type=code("2002", "정규직"))) == 20


def test_jump_routes_by_employee_kind(admin, db):
    internal = seq_of_emp(db, "190027")
    external = seq_of_emp(db, "X250031")
    for jid in ("to_emp", "to_ext"):  # 두 Jump 모두 행의 유형으로 열 화면을 정한다
        j = admin.post(f"{P}/jump/{jid}", json={"rows": [{"emp_seq": internal}]}).json()
        assert j == {"program_id": "FrmWHREmp", "key": {"emp_seq": internal}}
        j = admin.post(f"{P}/jump/{jid}", json={"rows": [{"emp_seq": external}]}).json()
        assert j == {"program_id": "FrmWHRExtEmp", "key": {"emp_seq": external}}
    assert admin.post(f"{P}/jump/to_emp", json={"rows": []}).status_code == 404
    # 열 수 있는 화면인지 다시 확인한다: 권한이 있는 사람은 두 화면 모두 연다
    q = admin.post("/api/v1/hr/FrmWHRExtEmp/query", json={"cond": {}, "key": {"emp_seq": external}})
    assert q.status_code == 200


def test_permission(make_user, login_as):
    make_user("nobody", ["회계"])  # [인사] 기본정보 권한 없음
    c = login_as("nobody")
    assert c.get(f"{P}/def").status_code == 403
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 403
    make_user("adm", ["관리자"])  # 읽기만
    assert len(_q(login_as("adm"))) >= 20
