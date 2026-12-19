"""시연 조직·사용자 seed (01 3.4절): ERP seed가 IF-PMS-01로 넘어온 모습(800번대 seed)."""

from sqlalchemy import func, select

from plant_common.codes import code_name
from plant_common.security import verify_password

from pms.modules.sy.models import (
    NtItem, NtRule, SyAuditLog, SyBizUnit, SyDept, SyDeptHist, SyRoleGroup, SyRoleGroupMember, SyUser, SyUserHist,
)
from pms.modules.sy.seed import s800_demo_org as demo
from pms.modules.sy.services import dept_of

from .test_s0104 import row, rows_of

# 3.4절 표: (사번, 이름, 부서, 직책, 고용형태, 권한그룹)
TABLE = [
    ("080003", "정민아", "PM팀", "팀장", "정규직", {"PMO", "GENERAL"}),
    ("150012", "김도윤", "PM팀", "팀원", "정규직", {"PM", "GENERAL"}),
    ("160021", "한지우", "기계설계팀", "팀원", "정규직", {"GENERAL"}),
    ("200031", "이하늘", "구매팀", "팀원", "정규직", {"GENERAL"}),
    ("170031", "오세훈", "생산관리팀", "팀원", "정규직", {"GENERAL"}),
    ("190027", "박서준", "용접팀", "팀원", "정규직", {"GENERAL"}),
    ("210044", "최유진", "NDE팀", "팀원", "정규직", {"GENERAL"}),
    ("X260012", "정민규", "NDE팀", None, "소속외근로자", {"PARTNER"}),
    ("110008", "윤가영", "정보보안팀", "팀장", "정규직", {"AUDIT", "GENERAL"}),
    ("120015", "서동민", "정보보안팀", "팀원", "정규직", {"SYSADMIN", "GENERAL"}),
    ("050001", "강태호", "경영지원본부", "대표", "정규직", {"EXEC", "GENERAL"}),
]


def users(s):
    return {u.emp_no: u for u in s.scalars(select(SyUser).where(SyUser.emp_no.is_not(None)))}


def test_3_4_business_units_and_departments(db):
    with db() as s:
        assert [b.biz_unit_name for b in s.scalars(select(SyBizUnit).where(SyBizUnit.biz_unit_cd.in_(["P1", "P2", "P3", "S1"])).order_by(SyBizUnit.sort_no))] \
            == ["본사·1공장", "2공장", "3공장", "서울사무소"]
        depts = {d.dept_cd: d for d in s.scalars(select(SyDept).where(SyDept.dept_cd.like("D%")))}
        assert len(depts) == 21
        name = {d.dept_cd: d.dept_name for d in depts.values()}
        up = {d.dept_name: (name[next(c for c, x in depts.items() if x.dept_seq == d.up_dept_seq)] if d.up_dept_seq else None) for d in depts.values()}
        # 3.4절: 경영지원본부(인사팀, 재무팀, 정보보안팀), 영업본부(국내·해외영업팀), 사업관리본부(PM팀), 설계본부(기계·전기설계팀), 구매팀,
        # 생산본부(생산관리·제관·용접·조립팀), 품질보증팀(검사팀, NDE팀)
        assert {k: v for k, v in up.items() if v} == {
            "인사팀": "경영지원본부", "재무팀": "경영지원본부", "정보보안팀": "경영지원본부", "국내영업팀": "영업본부", "해외영업팀": "영업본부",
            "PM팀": "사업관리본부", "기계설계팀": "설계본부", "전기설계팀": "설계본부", "생산관리팀": "생산본부", "제관팀": "생산본부",
            "용접팀": "생산본부", "조립팀": "생산본부", "검사팀": "품질보증팀", "NDE팀": "품질보증팀"}
        assert {k for k, v in up.items() if v is None} == {"경영지원본부", "영업본부", "사업관리본부", "설계본부", "구매팀", "생산본부", "품질보증팀"}
        bus = {d.dept_cd: s.get(SyBizUnit, d.biz_unit_seq).biz_unit_cd for d in depts.values()}
        assert bus["D200"] == bus["D210"] == "S1" and bus["D310"] == "P1"
        # 부서마다 이력 한 줄(열린 줄)
        assert s.scalar(select(func.count()).select_from(SyDeptHist).where(SyDeptHist.dept_seq.in_([d.dept_seq for d in depts.values()]))) == 21


def test_3_4_the_eleven_people_match_the_table(db):
    with db() as s:
        u = users(s)
        for no, name, dept, duty, etype, groups in TABLE:
            x = u[no]
            assert x.login_id == no and x.user_name == name, no
            assert s.get(SyDept, x.dept_seq).dept_name == dept, no
            assert code_name(x.duty_cd) == duty, no
            assert code_name(x.emp_type_cd) == etype and code_name(x.emp_status_cd) == "재직" and code_name(x.acct_status_cd) == "사용", no
            assert {g.group_cd for g in s.scalars(select(SyRoleGroup).join(SyRoleGroupMember).where(SyRoleGroupMember.user_seq == x.user_seq))} == groups, no
            assert x.email and x.email.endswith("@example.local") and not x.is_deleted and not x.role_review_yn, no
        p = u["X260012"]
        assert code_name(p.user_kind_cd) == "협력업체" and p.partner_name == "다온비파괴검사(주)" and p.grade_cd is None
        assert code_name(u["150012"].user_kind_cd) == "내부" and u["150012"].partner_name is None
        # ERP 시연에만 있는 사람도 같이 넘어온다(사번 형식 YY+4자리, 외부직원 X 머리)
        assert {"090014", "130027", "X250031"} <= set(u) and u["X250031"].partner_name == "한울산업(주)"
        # ERP가 실제로 보낸 외부직원 구태오(X260001)도 같이 있다. 값은 ERP 본문 그대로(이메일·소속업체)다
        assert u["X260001"].partner_name == "한결비파괴검사(주)" and u["X260001"].email == "taeo.gu@example.local"
        assert len([x for x in u if x[0].isdigit() or x[0] == "X"]) == 23  # 사원 20(인사 담당 백다은 포함) + 외부직원 3


def test_3_4_groups_default_vs_explicit_membership(db):
    with db() as s:
        u = users(s)
        gid = {g.group_cd: g.group_seq for g in s.scalars(select(SyRoleGroup))}
        auto = lambda no, g: s.get(SyRoleGroupMember, (gid[g], u[no].user_seq)).auto_yn  # noqa: E731
        assert auto("150012", "GENERAL") is True and auto("X260012", "PARTNER") is True  # 기본 그룹은 동기화가 `auto_yn` 1로
        for no, g in (("080003", "PMO"), ("150012", "PM"), ("110008", "AUDIT"), ("120015", "SYSADMIN"), ("050001", "EXEC")):
            assert auto(no, g) is False  # 표의 배정은 `auto_yn` 0
        # 협력업체는 GENERAL에 들지 않는다
        assert s.get(SyRoleGroupMember, (gid["GENERAL"], u["X260012"].user_seq)) is None


def test_3_4_history_and_dept_of(db):
    with db() as s:
        u = users(s)
        for no, *_ in TABLE:
            h = s.scalars(select(SyUserHist).where(SyUserHist.user_seq == u[no].user_seq)).one()
            assert h.cause == "최초" and h.dept_seq == u[no].dept_seq
            assert dept_of(u[no].user_seq, session=s) == u[no].dept_seq


def test_3_4_demo_password_login_150012(client):
    r = client.post("/api/v1/pms/auth/login", json={"user_id": "150012", "password": demo.DEMO_PASSWORD})
    assert r.status_code == 200 and r.json()["next"] == "done"  # 비밀번호유형 `정상`: 변경을 강제하지 않는다
    assert set(client.get("/api/v1/pms/auth/me").json()["user"]["groups"]) == {"PM", "GENERAL"}
    assert client.post("/api/v1/pms/auth/login", json={"user_id": "150012", "password": "Wrong!pass1"}).status_code == 401


def test_3_4_demo_users_in_mfa_groups_log_in_with_the_same_password(login_as):
    for no in ("120015", "X260012"):  # SYSADMIN·PARTNER는 2단계 인증 대상(인증번호는 기록된 메일에서)
        c = login_as(no, demo.DEMO_PASSWORD)
        assert c.get("/api/v1/pms/auth/me").status_code == 200
    assert login_as("120015", demo.DEMO_PASSWORD).get("/api/v1/pms/sy/01-04/def").status_code == 200  # 시스템 관리자는 사용자 관리를 연다


def test_3_4_one_hash_for_all_and_no_mail_was_sent(db):
    with db() as s:
        u = [x for x in users(s).values() if (x.emp_no[0].isdigit() or x.emp_no[0] == "X") and x.emp_no not in demo.NO_LOGIN]
        # 인사 담당(ERP 인사발령·사원등록 담당)은 PMS에서 로그인하지 않아 시연 비밀번호가 없다. 계정은 조직 동기화가 자동으로 만든다
        assert {x.emp_no: x.pw_hash for x in users(s).values() if x.emp_no in demo.NO_LOGIN} == {"120024": None}
        assert len({x.pw_hash for x in u}) == 1 and verify_password(u[0].pw_hash, demo.DEMO_PASSWORD)
        assert {code_name(x.pw_type_cd) for x in u} == {"정상"} and all(x.pw_changed_at for x in u)
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "SY-ACCOUNT-NEW")).one()
        assert s.scalar(select(func.count()).select_from(NtItem).where(NtItem.rule_seq == rule.rule_seq)) == 0  # seed 중에는 메일을 쌓지 않는다
        # 반영은 연동 행위자로 감사 기록에 남았다(계정생성·권한그룹구성원변경)
        ev = s.scalars(select(SyAuditLog).where(SyAuditLog.target_label.like("150012%"))).all()
        assert {code_name(e.event_cd) for e in ev} == {"계정생성", "권한그룹구성원변경"} and {e.actor_label for e in ev} == {"연동:erp-to-pms", "seed"}


def test_3_4_seed_is_idempotent_and_demo_users_show_in_the_admin_list(db, admin):
    with db() as s:
        before = (s.scalar(select(func.count()).select_from(SyUser)), s.scalar(select(func.count()).select_from(SyRoleGroupMember)),
                  s.scalar(select(func.count()).select_from(SyDeptHist)), s.scalar(select(func.count()).select_from(SyUserHist)))
        demo.run(s)  # 다시 돌려도 같다
        after = (s.scalar(select(func.count()).select_from(SyUser)), s.scalar(select(func.count()).select_from(SyRoleGroupMember)),
                 s.scalar(select(func.count()).select_from(SyDeptHist)), s.scalar(select(func.count()).select_from(SyUserHist)))
    assert before == after
    r = row(admin, "110008")
    assert r["user_name"] == "윤가영" and r["dept_name"] == "정보보안팀" and set(r["groups"].split(", ")) == {"보안감사", "일반"}
    assert len(rows_of(admin)) >= 25


def test_3_4_sync_base_time_is_fixed_and_older_than_any_erp_sync(db):
    """# 동기화 기준 시각(`sync_changed_at`)은 reset 시각이 아니라 고정된 옛 시각이다. PMS를 ERP보다 늦게 reset해도 ERP의 실제 동기화(`changed_at` = ERP reset 시각)가
    "옛 값"으로 버려지지 않는다. 외부직원 둘은 ERP가 실제로 보낸 행의 `changed_at`(2026-02-28·2026-11-24)이다."""
    from datetime import datetime

    with db() as s:
        stamps = {u.emp_no: u.sync_changed_at for u in users(s).values() if u.emp_no[0].isdigit() or u.emp_no[0] == "X"}
        assert {v for k, v in stamps.items() if k not in ("X260001", "X260012")} == {datetime(2026, 2, 1, 0, 0)}
        assert stamps["X260001"] == datetime(2026, 2, 28, 9, 30) and stamps["X260012"] == datetime(2026, 11, 24, 9, 30)
        assert {b.sync_changed_at for b in s.scalars(select(SyBizUnit).where(SyBizUnit.biz_unit_cd.in_(["P1", "P2", "P3", "S1"])))} == {datetime(2026, 2, 1, 0, 0)}
        assert {d.sync_changed_at for d in s.scalars(select(SyDept).where(SyDept.dept_cd.like("D%")))} == {datetime(2026, 2, 1, 0, 0)}
