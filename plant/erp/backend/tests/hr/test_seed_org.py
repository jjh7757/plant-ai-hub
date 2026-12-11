"""조직·인사 시연 seed (ERP 01 3.1·3.7절, 시연 시나리오 2절)."""

from datetime import date

from sqlalchemy import func, select

from plant_common.codes import code_name
from plant_common.numbering import next_no
from plant_common.web import Principal

from erp.modules.da.models import DaAccUnit, DaBizReg, DaBizUnit, DaDept, DaSlipUnit
from erp.modules.hr.models import HrEmp
from erp.modules.sy.models import SyCompany, SyUser, SyUserGroup, SyUserGroupMember
from erp.modules.sy.seed.s130_groups import GROUPS as ERP01_GROUPS
from erp.modules.sy.services import action_allowed

from tests.hr.orghelp import DEMO_PASSWORD

# 시연 시나리오 2절 표(사번, 이름, 부서, 직급, 직책) 가운데 직급·직책이 정해진 사람
PEOPLE = [
    ("150012", "김도윤", "D310", "대리", "팀원"), ("080003", "정민아", "D310", "부장", "팀장"),
    ("200031", "이하늘", "D500", "사원", "팀원"), ("190027", "박서준", "D630", "사원", "팀원"),
    ("050001", "강태호", "D100", "대표이사", "대표"), ("070002", "배성훈", "D300", "상무", "본부장"),
    ("090011", "임수빈", "D120", "부장", "팀장"), ("100009", "노은정", "D500", "차장", "팀장"),
    ("140019", "조현우", "D120", "과장", "파트장"), ("220018", "황지민", "D120", "사원", "팀원"),
    ("110008", "윤가영", "D130", "차장", "팀장"), ("120015", "서동민", "D130", "과장", "팀원"),
    ("120024", "백다은", "D110", "대리", "팀원"),  # 인사팀 인사 담당(시나리오 2절에 더함, 실연동 점검 D12)
]


def test_company_name_and_org_structure(db):
    with db() as s:
        c = s.scalars(select(SyCompany)).one()
        assert c.company_name == "해담중공업(가칭)" and c.ceo_name == "강태호"  # 가칭 이름은 seed 한 곳
        regs = s.scalars(select(DaBizReg).order_by(DaBizReg.biz_reg_no)).all()
        assert [(r.biz_reg_no, r.is_main) for r in regs] == [("9999900010", True), ("9999900024", False)]  # 본사, 3공장
        acc = s.scalars(select(DaAccUnit)).one()
        assert acc.acc_unit_cd == "A01" and acc.biz_reg_seq == regs[0].biz_reg_seq
        assert s.scalars(select(DaSlipUnit)).one().acc_unit_seq == acc.acc_unit_seq  # 전표관리단위 1개
        bus = {b.biz_unit_cd: b for b in s.scalars(select(DaBizUnit))}
        assert {k: (b.is_factory, code_name(b.biz_unit_kind)) for k, b in bus.items()} == {
            "P1": (True, "본사"), "P2": (True, "공장"), "P3": (True, "공장"), "S1": (False, "사무소")}
        assert bus["P3"].biz_reg_seq == regs[1].biz_reg_seq and bus["S1"].biz_reg_seq == regs[0].biz_reg_seq
        depts = {d.dept_cd: d for d in s.scalars(select(DaDept))}
        assert len(depts) == 21
        by_seq = {d.dept_seq: d.dept_cd for d in depts.values()}
        assert {k: by_seq.get(d.up_dept_seq) for k, d in depts.items() if d.up_dept_seq} == {
            "D110": "D100", "D120": "D100", "D130": "D100", "D210": "D200", "D220": "D200", "D310": "D300", "D410": "D400",
            "D420": "D400", "D610": "D600", "D620": "D600", "D630": "D600", "D640": "D600", "D710": "D700", "D720": "D700"}
        assert depts["D500"].up_dept_seq is None  # 구매팀은 본부 아래가 아닌 독립 팀
        assert {k for k, d in depts.items() if d.biz_unit_seq == bus["S1"].biz_unit_seq} == {"D200", "D210", "D220"}
        heads = {k: s.get(HrEmp, d.head_emp_seq).emp_no for k, d in depts.items() if d.head_emp_seq}
        for k, no in {"D100": "050001", "D120": "090011", "D130": "110008", "D300": "070002", "D310": "080003", "D500": "100009"}.items():
            assert heads[k] == no  # 3.1절: 그룹웨어 결재선 자동 구성이 도는 부서장


def test_people_match_scenario_table(db):
    with db() as s:
        emps = {e.emp_no: e for e in s.scalars(select(HrEmp))}
        depts = {d.dept_seq: d.dept_cd for d in s.scalars(select(DaDept))}
        assert len(emps) == 21
        for no, name, dept, grade, duty in PEOPLE:
            e = emps[no]
            assert (e.emp_name, depts[e.dept_seq], code_name(e.grade), code_name(e.duty)) == (name, dept, grade, duty), no
            assert e.work_dept_seq == e.dept_seq and code_name(e.work_status) == "재직" and e.email.endswith("@example.local")
        x = emps["X250031"]  # 사내 협력사 소속 외부직원
        assert (x.emp_name, depts[x.dept_seq], code_name(x.emp_kind), code_name(x.employ_type)) == ("송지호", "D630", "외부사원", "소속외근로자")
        assert x.contract_from and x.contract_to and x.cust_seq  # 소속업체 한울산업(주)는 s590이 잇는다
        assert all(emps[n].cust_seq is None for n in emps if n != "X250031")


def test_users_groups_and_login(db, client, make_user, login_as):
    with db() as s:
        users = {u.user_id: u for u in s.scalars(select(SyUser)) if u.user_id != "admin"}
        assert len(users) == 21 and set(users) == {e.emp_no for e in s.scalars(select(HrEmp))}  # 사용자ID = 사원번호
        groups = {u.user_id: sorted(g.group_name for g in s.scalars(
            select(SyUserGroup).join(SyUserGroupMember, SyUserGroupMember.group_seq == SyUserGroup.group_seq)
            .where(SyUserGroupMember.user_seq == u.user_seq))) for u in users.values()}
        assert groups["090011"] == ["회계"] and groups["100009"] == ["구매/수입"] and groups["190027"] == ["생산"]
        assert groups["120015"] == ["관리자"] and groups["150012"] == ["프로젝트"] and groups["X250031"] == ["협력사"]
        assert groups["050001"] == [] and groups["120024"] == ["인사"]  # 인사 그룹의 구성원은 인사 담당 한 명
        ext = users["X250031"]
        assert code_name(ext.login_status) == "기간사용" and ext.use_to == s.scalars(select(HrEmp).where(HrEmp.emp_no == "X250031")).one().contract_to
        assert code_name(users["090011"].login_status) == "영구사용" and code_name(users["090011"].pw_type) == "인증암호"
        # 그룹은 ERP 01 seed의 10개가 먼저 있고, 뒤 모듈(02·06)이 더한 그룹은 그 뒤에 온다
        names = [g.group_name for g in s.scalars(select(SyUserGroup).order_by(SyUserGroup.group_seq))]
        assert names[:len(ERP01_GROUPS)] == [g[0] for g in ERP01_GROUPS] and len(ERP01_GROUPS) == 10
    # 시연 계정으로 로그인: 내부 직원은 바로, 외부직원은 2단계 인증(8.3절)
    r = client.post("/api/v1/auth/login", json={"user_id": "090011", "password": DEMO_PASSWORD})
    assert r.status_code == 200 and r.json()["next"] == "done"
    assert r.json()["user"]["dept_cd"] == "D120" and r.json()["user"]["biz_unit_cd"] == "P1" and r.json()["user"]["name"] == "임수빈"
    r = client.post("/api/v1/auth/login", json={"user_id": "X250031", "password": DEMO_PASSWORD})
    assert r.status_code == 200 and r.json()["next"] == "mfa"
    assert client.post("/api/v1/auth/login", json={"user_id": "090011", "password": "wrong"}).status_code == 401
    # 시연 인물이 권한 판정(8.1절)을 받는다: 재무팀장은 회계 그룹이라 전사정보 읽기만
    c = login_as("090011", DEMO_PASSWORD)
    assert c.get("/api/v1/sy/FrmWSYDept/def").json()["auth"]["can_rw"] is False
    hr = login_as("120015", DEMO_PASSWORD)  # 서동민: 관리자 그룹 → [인사] 기본정보 읽기
    assert hr.get("/api/v1/hr/FrmWHREmpList/def").status_code == 200 and hr.get("/api/v1/hr/FrmWHROrder/def").status_code == 403
    officer = login_as("120024", DEMO_PASSWORD)  # 백다은: 인사 그룹 → 인사발령입력·사원등록 읽고쓰기(관리자 계정이 대신하지 않는다)
    for prog in ("FrmWHROrder", "FrmWHREmp"):
        assert officer.get(f"/api/v1/hr/{prog}/def").json()["auth"]["can_rw"] is True, prog
    _ = make_user


def test_action_auth_for_finance_lead(db):
    """3.7절: `AC.SUPERCLOSE`·`AC.SUPERUSER`·`CO.MONTHCLOSE`는 재무팀장에게 사용자로 준다."""
    with db() as s:
        def p(no):
            u = s.scalars(select(SyUser).where(SyUser.user_id == no)).one()
            gs = tuple(m.group_seq for m in s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.user_seq == u.user_seq)))
            return Principal(user_seq=u.user_seq, user_id=no, group_seqs=gs)

        boss, clerk = p("090011"), p("220018")  # 임수빈(재무팀장), 황지민(재무팀원, 같은 회계 그룹)
        for cd in ("AC.SUPERCLOSE", "AC.SUPERUSER", "CO.MONTHCLOSE"):
            assert action_allowed(s, boss, cd) is True, cd
            assert action_allowed(s, clerk, cd) is False, cd
        assert action_allowed(s, clerk, "AC.BIZCLOSE") is True  # 그룹 회계에 준 Action은 팀원도 쓴다
        assert action_allowed(s, p("100009"), "AC.SUPERCLOSE") is False


def test_employee_numbering_continues_after_seed(db):
    with db() as s:
        assert next_no("HR_EMP", date(2015, 1, 1), session=s) == "150013"  # 시연 사번 150012 다음
        assert next_no("HR_EMP", date(2015, 1, 1), session=s) == "150014"
        assert next_no("HR_EXT_EMP", date(2025, 1, 1), session=s) == "X250032"
        assert next_no("HR_EMP", date(2030, 1, 1), session=s) == "300001"
