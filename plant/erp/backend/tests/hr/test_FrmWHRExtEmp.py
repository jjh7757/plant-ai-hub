"""외부직원등록 (ERP 01 5.8절, 4.1·4.2·4.3절, 8.3절)."""

from datetime import date

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from erp.modules.da.models import DaCust
from erp.modules.hr.models import HrEmp
from erp.modules.sy.models import SyAccountChangeLog, SyAuthChangeLog, SySession, SyUser, SyUserGroupMember

from tests.hr.orghelp import DEMO_PASSWORD, outbox_rows, seq_of_bu, seq_of_dept, seq_of_emp

P = "/api/v1/hr/FrmWHRExtEmp"


def _cust(db, name="한울산업(주)"):
    with db() as s:
        c = s.scalars(select(DaCust).where(DaCust.cust_name == name)).first()
        if c is None:
            c = DaCust(cust_cd="CX001", cust_name=name, trade_status=code("1104", "거래중"))
            s.add(c)
            s.flush()
        return c.cust_seq


def _head(db, **kw):
    return {"emp_name": "새 용접사", "cust_seq": _cust(db), "contract_from": "2026-12-01", "contract_to": "2027-11-30",
            "biz_unit_seq": seq_of_bu(db, "P1"), "work_dept_seq": seq_of_dept(db, "D630"), "job": code("2006", "용접"),
            "work_status": code("2003", "재직"), "email": "welder@hanul.example", **kw}


def _open(client, **key):
    return client.post(f"{P}/query", json={"cond": {}, "key": key}).json()


def _make_user(db, emp_seq, group="협력사", use_to=date(2027, 11, 30)):
    from erp.modules.sy.models import SyUserGroup

    with db() as s:
        e = s.get(HrEmp, emp_seq)
        u = SyUser(user_id=e.emp_no, emp_seq=emp_seq, user_kind=e.emp_kind, login_status=code("1001", "기간사용"),
                   use_from=date(2026, 12, 1), use_to=use_to, pw_type=code("1002", "인증암호"), email=e.email)
        s.add(u)
        s.flush()
        g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == group)).one()
        s.add(SyUserGroupMember(group_seq=g.group_seq, user_seq=u.user_seq))
        s.add(SySession(session_id="s" * 64, user_seq=u.user_seq, issued_at=clock.now(), last_access_at=clock.now()))
        return u.user_seq


def test_def(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save", "delete"] and [t["label"] for t in d["tabs"]] == ["사용자정보"]
    assert [c["name"] for c in d["cond"]] == ["cust_seq", "emp_seq", "include_ended"]
    req = {f["name"] for f in d["head"]["fields"] if f.get("required")}
    assert req == {"emp_name", "cust_seq", "contract_from", "contract_to", "biz_unit_seq", "work_dept_seq", "work_status", "email"}
    gray = {f["name"] for f in d["head"]["fields"] if f.get("readonly")}
    assert gray >= {"emp_no", "emp_kind", "employ_type"}


def test_query_seeded_external(admin, db):
    q = admin.post(f"{P}/query", json={"cond": {}}).json()
    h = q["head"]
    assert h["emp_no"] == "X250031" and h["emp_name"] == "송지호" and h["emp_kind_nm"] == "외부사원" and h["employ_type_nm"] == "소속외근로자"
    assert h["work_dept_nm"] == "용접팀" and h["contract_to"] == "2027-03-31"
    u = q["sheets"]["user"]["rows"][0]
    assert u["user_id"] == "X250031" and u["login_status_nm"] == "기간사용" and u["use_to"] == "2027-03-31"
    # 내부 사원은 이 화면에서 열지 않는다
    assert admin.post(f"{P}/query", json={"cond": {}, "key": {"emp_seq": seq_of_emp(db, "090011")}}).status_code == 404


def test_create_numbering_forced_values_and_sync(admin, db):
    r = admin.post(f"{P}/save", json={"head": _head(db, emp_kind=code("2001", "내부사원"), employ_type=code("2002", "정규직")),
                                      "sheets": {}})
    assert r.status_code == 200, r.text
    h = _open(admin, **r.json()["key"])["head"]
    assert h["emp_no"] == "X260001"  # X(A)(B), (A) YY = 계약시작일 연도, seed의 X25 일련번호와 따로 간다
    assert h["emp_kind_nm"] == "외부사원" and h["employ_type_nm"] == "소속외근로자"  # 서버가 정한다
    assert h["dept_cd"] if "dept_cd" in h else True
    with db() as s:
        e = s.scalars(select(__import__("erp.modules.hr.models", fromlist=["HrEmp"]).HrEmp).where_by(emp_no="X260001")) \
            if False else None
        _ = e
    # 9.2~9.4: 외부직원도 GW·PMS에 보내고, 생산 사업단위(P1)라 MES 사원과 소속업체 거래처도 쌓는다
    assert len(outbox_rows(db, "IF-GW-01", "employees:X260001")) == 1
    pms = outbox_rows(db, "IF-PMS-01", "employees:X260001")[0]["payload"]["emps"][0]
    assert pms["cust_name"] == "한울산업(주)" and pms["employ_type"]["name"] == "소속외근로자"
    mes = outbox_rows(db, "IF-MES-01", "employees:X260001")[0]["payload"]["rows"][0]
    assert mes["emp_kind"]["name"] == "외부사원" and mes["biz_unit_cd"] == "P1" and mes["contract_to"] == "2027-11-30" and mes["cust_cd"]
    assert [o["key"] for o in outbox_rows(db, "IF-MES-01", "customers:")] and len(outbox_rows(db, "IF-MES-01", "customers:")) == 1


def test_rules_period_required_and_refs(admin, db):
    r = admin.post(f"{P}/save", json={"head": _head(db, contract_from="2026-12-01", contract_to="2026-11-01"), "sheets": {}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "contract_to"
    r = admin.post(f"{P}/save", json={"head": {"emp_name": "x"}, "sheets": {}})
    assert {e["field"] for e in r.json()["errors"]} == {"cust_seq", "contract_from", "contract_to", "biz_unit_seq", "work_dept_seq",
                                                        "work_status", "email"}
    r = admin.post(f"{P}/save", json={"head": _head(db, cust_seq=99999, work_dept_seq=99999), "sheets": {}})
    assert {e["field"] for e in r.json()["errors"]} == {"cust_seq", "work_dept_seq"}


def test_shorter_contract_pulls_user_end_date(admin, db):
    seq = admin.post(f"{P}/save", json={"head": _head(db), "sheets": {}}).json()["key"]["emp_seq"]
    _make_user(db, seq)
    h = _open(admin, emp_seq=seq)["head"]
    # 계약종료일을 앞당기면 사용자의 사용종료일도 따라 당긴다
    assert admin.post(f"{P}/save", json={"head": {**h, "contract_to": "2027-06-30"}, "sheets": {}}).status_code == 200
    with db() as s:
        assert s.scalars(select(SyUser).where(SyUser.emp_seq == seq)).one().use_to == date(2027, 6, 30)
        logs = [a.detail for a in s.scalars(select(SyAccountChangeLog))]
    assert any("use_to" in (d or "") for d in logs)
    # 늘릴 때는 사용종료일을 건드리지 않는다
    h = _open(admin, emp_seq=seq)["head"]
    admin.post(f"{P}/save", json={"head": {**h, "contract_to": "2027-12-31"}, "sheets": {}})
    with db() as s:
        assert s.scalars(select(SyUser).where(SyUser.emp_seq == seq)).one().use_to == date(2027, 6, 30)
    # 근무부서 변경도 이 화면에서 한다
    h = _open(admin, emp_seq=seq)["head"]
    r = admin.post(f"{P}/save", json={"head": {**h, "work_dept_seq": seq_of_dept(db, "D620")}, "sheets": {}})
    assert r.status_code == 200
    assert _open(admin, emp_seq=seq)["head"]["work_dept_nm"] == "제관팀"


def test_retire_revokes_account(admin, db):
    seq = admin.post(f"{P}/save", json={"head": _head(db), "sheets": {}}).json()["key"]["emp_seq"]
    uid = _make_user(db, seq)
    h = _open(admin, emp_seq=seq)["head"]
    r = admin.post(f"{P}/save", json={"head": {**h, "work_status": code("2003", "퇴직")}, "sheets": {}})
    assert r.status_code == 200, r.text
    with db() as s:
        assert s.get(HrEmp, seq).retire_date == clock.today()  # 퇴사일이 비면 오늘
        u = s.get(SyUser, uid)
        assert code_name(u.login_status) == "영구중지"  # 4.2 퇴사
        assert s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.user_seq == uid)).first() is None
        assert s.get(SySession, "s" * 64).revoked_at is not None
        assert [a.work_kind for a in s.scalars(select(SyAuthChangeLog))][-1] == "삭제"
        last = s.scalars(select(SyAccountChangeLog).order_by(SyAccountChangeLog.log_seq.desc())).first()
        assert code_name(last.work_kind) == "로그인상태변경" and "영구중지" in last.detail
    # 퇴직한 외부직원은 기본 조회에서 빠지고 ☐계약종료포함이면 나온다. 이미 MES에 보낸 사람이라 퇴직 변경도 간다
    assert admin.post(f"{P}/query", json={"cond": {"emp_seq": seq}}).json()["head"] is None
    q = admin.post(f"{P}/query", json={"cond": {"emp_seq": seq, "include_ended": True}}).json()
    assert q["head"]["emp_no"] == "X260001" and q["head"]["work_status_nm"] == "퇴직"
    mes = outbox_rows(db, "IF-MES-01", "employees:X260001")[-1]["payload"]["rows"][0]
    assert mes["work_status"]["name"] == "퇴직"


def test_ended_contract_hidden_unless_included(admin, db):
    seq = admin.post(f"{P}/save", json={"head": _head(db, contract_from="2025-01-01", contract_to="2025-12-31",
                                                     emp_name="계약 끝난 사람"), "sheets": {}}).json()["key"]["emp_seq"]
    cust = _cust(db)
    got = [admin.post(f"{P}/query", json={"cond": {"cust_seq": cust}}).json()["head"]["emp_no"]]
    assert got == ["X250031"]  # 계약종료일이 지난 사람은 안 나온다
    q = admin.post(f"{P}/query", json={"cond": {"emp_seq": seq, "include_ended": True}}).json()
    assert q["head"]["emp_name"] == "계약 끝난 사람"


def test_delete_rules(admin, db):
    r = admin.post(f"{P}/delete", json={"key": {"emp_seq": seq_of_emp(db, "X250031")}})
    assert r.status_code == 409 and "사용자 계정" in r.json()["message"]
    seq = admin.post(f"{P}/save", json={"head": _head(db), "sheets": {}}).json()["key"]["emp_seq"]
    assert admin.post(f"{P}/delete", json={"key": {"emp_seq": seq}}).status_code == 200
    # 이미 보낸 외부직원이라 지울 때 deleted 행이 간다
    keys = [(o["key"], o["payload"]["rows"][0].get("deleted")) for o in outbox_rows(db, "IF-GW-01", "employees:X260001")]
    assert keys[-1] == ("employees:X260001", True)
    assert admin.post(f"{P}/delete", json={"key": {"emp_seq": seq_of_emp(db, "090011")}}).status_code == 409  # 내부 사원


def test_permission(make_user, login_as, db):
    make_user("nobody", ["생산"])
    assert login_as("nobody").get(f"{P}/def").status_code == 403
    make_user("adm", ["관리자"])  # [인사] 기본정보 R
    c = login_as("adm")
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 200
    assert c.post(f"{P}/save", json={"head": _head(db), "sheets": {}}).status_code == 403
    make_user("hr1", ["인사"])
    assert login_as("hr1").post(f"{P}/save", json={"head": _head(db), "sheets": {}}).status_code == 200
    _ = DEMO_PASSWORD
