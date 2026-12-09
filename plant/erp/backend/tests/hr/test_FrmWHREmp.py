"""사원등록 (ERP 01 5.7절, 4.1절, 7.5·7.6·7.8절)."""

from datetime import date

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.da.services import IN_USE, register_in_use_check
from erp.modules.hr.models import HrEmp
from erp.modules.sy.models import SyDataChangeLog

from tests.hr.orghelp import DEMO_PASSWORD, outbox_rows, seq_of_emp

P = "/api/v1/hr/FrmWHREmp"


def _head(**kw):
    return {"emp_name": "신입사원", "employ_type": code("2002", "정규직"), "join_date": "2026-12-01",
            "email": "newbie@example.local", **kw}


def _open(client, **key):
    return client.post(f"{P}/query", json={"cond": {}, "key": key}).json()


def test_def_buttons_jumps_tabs(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save", "delete"]  # 5.7 버튼: 신규·조회·저장·삭제 (행삭제 없음)
    assert [(j["id"], j["target"]) for j in d["jumps"]] == [("to_order", "FrmWHROrder"), ("to_user", "FrmWSYUser")]
    assert [t["label"] for t in d["tabs"]] == ["발령이력", "사용자정보"]
    req = {f["name"] for f in d["head"]["fields"] if f.get("required")}
    assert req == {"emp_name", "employ_type", "join_date", "email"}
    gray = {f["name"] for f in d["head"]["fields"] if f.get("readonly")}
    assert gray >= {"emp_no", "emp_kind", "biz_unit_seq", "dept_seq", "work_dept_seq", "grade", "duty", "job", "work_status",
                    "retire_date"}  # 발령으로만 바뀌는 칸은 회색


def test_query_seeded_person_with_tabs(admin, db):
    q = _open(admin, emp_seq=seq_of_emp(db, "090011"))
    h = q["head"]
    assert (h["emp_name"], h["dept_cd"], h["dept_nm"], h["biz_unit_cd"]) == ("임수빈", "D120", "재무팀", "P1")
    assert h["grade_nm"] == "부장" and h["duty_nm"] == "팀장" and h["work_status_nm"] == "재직" and h["emp_kind_nm"] == "내부사원"
    assert q["sheets"]["user"]["rows"][0]["user_id"] == "090011"
    # 조회조건: 사원번호
    q = admin.post(f"{P}/query", json={"cond": {"emp_no": "1500"}}).json()
    assert q["head"]["emp_no"] == "150012"
    # 키 없이 조회하면 첫 한 건
    assert admin.post(f"{P}/query", json={"cond": {}}).json()["head"]["emp_no"] == "050001"


def test_create_numbering_by_join_year_and_seed_serial(admin, db):
    # 7.5: 사원번호 (A)(B) = YY + 4자리. seed 시연 사번(150012)의 현재값 뒤로 이어 간다
    r = admin.post(f"{P}/save", json={"head": _head(join_date="2015-05-01"), "sheets": {}})
    assert r.status_code == 200, r.text
    assert _open(admin, **r.json()["key"])["head"]["emp_no"] == "150013"
    r2 = admin.post(f"{P}/save", json={"head": _head(emp_name="둘째", join_date="2026-12-01", email="n2@example.local"), "sheets": {}})
    assert _open(admin, **r2.json()["key"])["head"]["emp_no"] == "260001"
    h = _open(admin, **r2.json()["key"])["head"]
    assert h["emp_kind_nm"] == "내부사원" and h["work_status"] is None and h["dept_seq"] is None  # 부서·재직구분은 입사 발령 뒤
    # 입사 전 사원은 연동에 쌓지 않는다
    assert outbox_rows(db) == []


def test_readonly_fields_ignore_request(admin, db):
    r = admin.post(f"{P}/save", json={"head": _head(dept_seq=1, grade=code("2004", "대리"), work_status=code("2003", "재직"),
                                                  emp_no="999999", emp_kind=code("2001", "외부사원")), "sheets": {}})
    assert r.status_code == 200, r.text
    h = _open(admin, **r.json()["key"])["head"]
    assert h["dept_seq"] is None and h["grade"] is None and h["work_status"] is None
    assert h["emp_no"] != "999999" and h["emp_kind_nm"] == "내부사원"  # 7.7절 3: 서버가 다시 정한다
    # 이미 입사한 사원도 부서·직급·재직구분은 이 화면으로 바뀌지 않는다
    seq = seq_of_emp(db, "090011")
    h = _open(admin, emp_seq=seq)["head"]
    r = admin.post(f"{P}/save", json={"head": {**h, "dept_seq": 1, "grade": code("2004", "사원"), "office_tel": "02-1"}, "sheets": {}})
    assert r.status_code == 200
    h2 = _open(admin, emp_seq=seq)["head"]
    assert h2["dept_cd"] == "D120" and h2["grade_nm"] == "부장" and h2["office_tel"] == "02-1"


def test_fixed_term_needs_contract_period(admin):
    r = admin.post(f"{P}/save", json={"head": _head(employ_type=code("2002", "기간제")), "sheets": {}})
    assert r.status_code == 422
    assert {e["field"] for e in r.json()["errors"]} == {"contract_from", "contract_to"}
    r = admin.post(f"{P}/save", json={"head": _head(employ_type=code("2002", "기간제"), contract_from="2026-12-01",
                                                  contract_to="2026-01-01"), "sheets": {}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "contract_to"
    r = admin.post(f"{P}/save", json={"head": _head(employ_type=code("2002", "기간제"), contract_from="2026-12-01",
                                                  contract_to="2027-11-30"), "sheets": {}})
    assert r.status_code == 200, r.text


def test_external_employ_type_and_email_domain(admin):
    r = admin.post(f"{P}/save", json={"head": _head(employ_type=code("2002", "소속외근로자")), "sheets": {}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "employ_type"
    r = admin.post(f"{P}/save", json={"head": _head(email="someone@gmail.com"), "sheets": {}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "email" and "example.local" in r.json()["errors"][0]["message"]
    r = admin.post(f"{P}/save", json={"head": _head(emp_name="", join_date=None, email=None), "sheets": {}})
    assert {e["field"] for e in r.json()["errors"]} == {"emp_name", "join_date", "email"}


def test_edit_updates_and_syncs_joined_employee(admin, db):
    seq = seq_of_emp(db, "190027")  # 박서준(용접팀, 생산 사업단위 P1)
    h = _open(admin, emp_seq=seq)["head"]
    r = admin.post(f"{P}/save", json={"head": {**h, "mobile": "010-1234-5678", "office_tel": "031-111"}, "sheets": {}})
    assert r.status_code == 200, r.text
    # 9.2·9.3·9.4: GW·PMS·MES 대기열. 휴대전화는 어디에도 싣지 않는다
    for if_no in ("IF-GW-01", "IF-PMS-01", "IF-MES-01"):
        rows = outbox_rows(db, if_no, "employees:190027")
        assert len(rows) == 1, if_no
        assert "010-1234-5678" not in str(rows[0]["payload"]) and "mobile" not in str(rows[0]["payload"])
    gw = outbox_rows(db, "IF-GW-01")[0]["payload"]
    assert gw["bundle"] == "employees" and gw["rows"][0]["dept_cd"] == "D630"
    assert gw["rows"][0]["grade"] == {"code": code("2004", "사원"), "name": "사원"} and gw["rows"][0]["office_tel"] == "031-111"
    with db() as s:  # 7.8 변경 이력
        kinds = [(c.work_kind, c.table_name) for c in s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "hr_emp"))]
    assert ("수정", "hr_emp") in kinds


def test_optimistic_lock(admin, db):
    h = _open(admin, emp_seq=seq_of_emp(db, "190027"))["head"]
    r = admin.post(f"{P}/save", json={"head": {**h, "updated_at": "2000-01-01T00:00:00"}, "sheets": {}})
    assert r.status_code == 409


def test_external_employee_not_opened_here(admin, db):
    r = admin.post(f"{P}/query", json={"cond": {}, "key": {"emp_seq": seq_of_emp(db, "X250031")}})
    assert r.status_code == 404 and "외부직원등록" in r.json()["message"]
    # 조회조건으로 찾을 때도 외부직원은 나오지 않는다
    assert admin.post(f"{P}/query", json={"cond": {"emp_no": "X25"}}).json()["head"] is None


def test_delete_rules(admin, db):
    # 5.7: 발령 이력이나 사용자가 있는 사원은 지울 수 없다
    r = admin.post(f"{P}/delete", json={"key": {"emp_seq": seq_of_emp(db, "190027")}})
    assert r.status_code == 409 and "사용자 계정" in r.json()["message"]
    # 부서장은 지울 수 없다(사용자를 지운 경우를 흉내)
    r = admin.post(f"{P}/save", json={"head": _head(), "sheets": {}})
    seq = r.json()["key"]["emp_seq"]
    register_in_use_check("hr_emp", lambda s, e: "다른 모듈의 문서가 쓰는 사원")
    try:
        assert admin.post(f"{P}/delete", json={"key": {"emp_seq": seq}}).status_code == 409
    finally:
        IN_USE.pop("hr_emp", None)
    assert admin.post(f"{P}/delete", json={"key": {"emp_seq": seq}}).status_code == 200
    with db() as s:
        assert s.get(HrEmp, seq) is None
    assert outbox_rows(db) == []  # 보낸 적 없는 코드를 지울 때는 deleted도 보내지 않는다


def test_deleted_employee_sent_only_if_sent_before(admin, db):
    # 9.1 동기화 공통 규칙: 지운 코드는 이미 보낸 적이 있을 때만 deleted: true로 보낸다
    with db() as s:
        from erp.modules.da.models import DaDept

        d = s.scalars(select(DaDept).where(DaDept.dept_cd == "D630")).one()
        e = HrEmp(emp_no="269999", emp_name="임시", emp_kind=code("2001", "내부사원"), work_status=code("2003", "재직"),
                  employ_type=code("2002", "정규직"), join_date=date(2026, 12, 1), dept_seq=d.dept_seq, work_dept_seq=d.dept_seq, biz_unit_seq=d.biz_unit_seq, email="t@example.local")
        s.add(e)
        s.flush()
        seq = e.emp_seq
    h = _open(admin, emp_seq=seq)["head"]
    assert admin.post(f"{P}/save", json={"head": h, "sheets": {}}).status_code == 200  # 한 번 보낸다
    assert admin.post(f"{P}/delete", json={"key": {"emp_seq": seq}}).status_code == 200
    gw = outbox_rows(db, "IF-GW-01", "employees:269999")
    assert len(gw) == 2 and gw[0]["state"] == code("1010", "취소")  # 아직 안 보낸 옛 건은 취소되고
    assert gw[1]["payload"]["rows"][0]["deleted"] is True  # deleted 행이 대신 간다


def test_jump_to_order_and_user(admin, db):
    seq = seq_of_emp(db, "090011")
    r = admin.post(f"{P}/jump/to_order", json={"rows": [{"emp_seq": seq}]})
    assert r.status_code == 200
    j = r.json()
    assert j["program_id"] == "FrmWHROrder" and j["init"]["sheets"]["items"][0]["emp_seq"] == seq
    r = admin.post(f"{P}/jump/to_user", json={"rows": [{"emp_seq": seq}]})
    assert r.json()["program_id"] == "FrmWSYUser" and r.json()["cond"]["emp_no"] == "090011"  # 응답 ③


def test_permission(make_user, login_as, db):
    make_user("nobody", ["영업/수출"])
    assert login_as("nobody").get(f"{P}/def").status_code == 403
    # [인사] 기본정보: 관리자 R, 인사 RW
    make_user("adm", ["관리자"])
    c = login_as("adm")
    h = c.post(f"{P}/query", json={"cond": {}}).json()["head"]
    assert c.post(f"{P}/save", json={"head": {**h, "office_tel": "1"}, "sheets": {}}).status_code == 403
    assert c.post(f"{P}/delete", json={"key": {"emp_seq": h["emp_seq"]}}).status_code == 403
    make_user("hr1", ["인사"])
    hc = login_as("hr1")
    assert hc.post(f"{P}/save", json={"head": _head(), "sheets": {}}).status_code == 200
    # 시연 인물도 같은 그룹 권한으로 로그인한다(시연 seed의 사용자 계정)
    hr_like = login_as("090011", DEMO_PASSWORD)  # 회계 그룹 → 사원등록 권한 없음
    assert hr_like.get(f"{P}/def").status_code == 403
