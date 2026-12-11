"""인사 시연 seed (ERP 01 3.1절 표, 시연 시나리오 2절): 시연 인물의 사원·외부직원, 사용자 계정, 그룹 구성원, 사람에게 주는 Action권한.

- 사번·부서·직급·직책·직무는 시연 시나리오 2절을 따른다. 인사팀 인사 담당 백다은(`120024`)은 인사발령·사원등록을 관리자 계정이 아니라 업무 담당자가 하게 하려고 더했다. 표에 `—`로 비어 있는 직급·직책·직무는 여기서 정했다(`GAPS` 표시).
- 사용자ID는 환경설정 `사용자ID생성기준`(사원번호)에 따라 사원번호다. 외부직원 송지호의 계정은 `기간사용`이고 사용종료일이 계약종료일이다.
- **개발용 시연 계정이다.** 모든 시연 계정의 비밀번호는 아래 `DEMO_PASSWORD` 한 곳에서 정하고, 비밀번호유형은 `인증암호`라
  처음 로그인에서 변경을 강제하지 않는다(관리자 `admin`처럼 운영에서는 쓰지 않는다). 송지호는 소속 외 근로자라 2단계 인증을 거친다
  (인증번호는 `data/mail.log`).
- **사내전화(`office_tel`)는 ERP가 원천이다.** 그룹웨어 조직도에 보이는 생산팀 현장 인원의 사내전화(`OFFICE_TEL`)를 ERP가 가지고 IF-GW-01 조직 동기화로 내보낸다
  (ERP가 비워 두면 동기화가 그룹웨어 seed의 값을 지운다).
- 발령 이력은 seed하지 않는다(사원은 입사 발령을 거치지 않고 바로 재직으로 넣었다). `last_order_seq`는 비어 있다.
- 사원번호 채번 현재값(`sy_ext_key_seq`)을 시연 사번의 최대 일련번호로 맞춰 새 사원이 같은 번호를 받지 않게 한다.
- 거래처 `한울산업(주)`는 기준 마스터 시연 seed(500대)가 만든다. 송지호의 소속업체 연결은 `s590_ext_cust_link.py`가 한다.
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.security import hash_password

from ...da.models import DaBizUnit, DaDept
from ...sy.models import (
    SyAction, SyActionAuth, SyExtKeyRule, SyExtKeySeq, SySpecialAuth, SyUser, SyUserGroup, SyUserGroupMember,
)
from ..models import HrEmp

ORDER = 400

# 개발용 시연 계정 비밀번호. 로그인 정책(9자리 이상, 숫자·소문자·특수문자)을 만족한다.
DEMO_PASSWORD = "Demo#pass2027"

# (사번, 이름, 부서코드, 직급, 직책, 직무, 영문 이메일 머리, 그룹)  — GAPS: 시나리오 표에서 `—`라 여기서 정한 값
PEOPLE = [
    ("150012", "김도윤", "D310", "대리", "팀원", "PM", "doyun.kim", "프로젝트"),
    ("080003", "정민아", "D310", "부장", "팀장", "PM", "mina.jung", "프로젝트"),
    ("160021", "한지우", "D410", "과장", "팀원", "기계설계", "jiwoo.han", "프로젝트"),  # GAPS: 직급
    ("200031", "이하늘", "D500", "사원", "팀원", "구매", "haneul.lee", "구매/수입"),
    ("170031", "오세훈", "D610", "과장", "팀원", "생산관리", "sehun.oh", "생산"),  # GAPS: 직급
    ("190027", "박서준", "D630", "사원", "팀원", "용접", "seojun.park", "생산"),
    ("210044", "최유진", "D720", "주임", "팀원", "NDE", "yujin.choi", "품질"),  # GAPS: 직급
    ("090014", "강태민", "D710", "대리", "팀원", "품질검사", "taemin.kang", "품질"),  # GAPS: 직책
    ("130027", "윤가람", "D710", "주임", "팀원", "품질검사", "garam.yoon", "품질"),  # GAPS: 직급·직책
    ("160022", "임도현", "D630", "사원", "팀원", "용접", "dohyun.lim", "생산"),  # GAPS: 직책
    ("180041", "장하준", "D630", "사원", "팀원", "용접", "hajun.jang", "생산"),  # GAPS: 직책
    ("050001", "강태호", "D100", "대표이사", "대표", None, "taeho.kang", None),
    ("070002", "배성훈", "D300", "상무", "본부장", "PM", "sunghoon.bae", "프로젝트"),
    ("090011", "임수빈", "D120", "부장", "팀장", "회계", "subin.lim", "회계"),
    ("100009", "노은정", "D500", "차장", "팀장", "구매", "eunjung.noh", "구매/수입"),
    ("140019", "조현우", "D120", "과장", "파트장", "회계", "hyunwoo.jo", "회계"),
    ("220018", "황지민", "D120", "사원", "팀원", "회계", "jimin.hwang", "회계"),
    ("110008", "윤가영", "D130", "차장", "팀장", "정보보안", "gayoung.yoon", "관리자"),
    ("120015", "서동민", "D130", "과장", "팀원", "정보보안", "dongmin.seo", "관리자"),
    # 인사 담당(D110 인사팀). 인사발령입력·사원등록을 업무 담당자가 하게 하려고 둔 사람이다(`인사` 그룹은 그 두 화면의 쓰기 권한을 가진다).
    # 시나리오 표에 없어 정한 값(GAPS): 사번·이름·직급·직책. 부서장은 두지 않았다(인사팀의 팀장은 시연에 나오지 않는다).
    ("120024", "백다은", "D110", "대리", "팀원", "인사", "daeun.baek", "인사"),  # GAPS: 인사 담당 전체
]
# 부서장(3.1절의 여섯 + 팀에 한 명뿐이라 정한 넷). 나머지 부서의 부서장은 비워 둔다.
HEADS = {"D100": "050001", "D120": "090011", "D130": "110008", "D300": "070002", "D310": "080003", "D500": "100009",
         "D410": "160021", "D610": "170031", "D710": "090014", "D720": "210044"}
# (사번, 이름, 근무부서, 직무, 이메일, 계약시작, 계약종료, 입사 연도 두 자리는 번호에서) — 소속업체는 s590이 잇는다
# 사내전화(생산팀 현장 인원). 나머지 사원은 비워 둔다.
OFFICE_TEL = {"190027": "1631", "160022": "1632", "180041": "1633", "X250031": "1640"}
EXT_PEOPLE = [("X250031", "송지호", "D630", "용접", "jiho.song", date(2025, 4, 1), date(2027, 3, 31), "협력사")]


@lru_cache(maxsize=1)
def _demo_hash() -> str:
    """같은 비밀번호라 해시를 한 번만 만든다(테스트마다 seed를 다시 넣어도 느려지지 않게)."""
    return hash_password(DEMO_PASSWORD)


def _user(s, emp: HrEmp, *, ext: bool, use_from=None, use_to=None) -> SyUser:
    u = SyUser(user_id=emp.emp_no, emp_seq=emp.emp_seq, user_kind=emp.emp_kind, pw_hash=_demo_hash(),
               pw_type=code("1002", "인증암호", session=s), pw_changed_at=clock.now(),
               login_status=code("1001", "기간사용" if ext else "영구사용", session=s), use_from=use_from, use_to=use_to,
               login_type=code("1003", "비밀번호", session=s), email=emp.email, fail_count=0)
    s.add(u)
    s.flush()
    return u


def _serial(emp_no: str) -> tuple[str, str, int]:
    """사원번호 → (규칙, 줄기, 일련번호). `260001` → HR_EMP, `26`, 1 / `X260001` → HR_EXT_EMP, `X26`, 1."""
    if emp_no.startswith("X"):
        return "HR_EXT_EMP", emp_no[:3], int(emp_no[3:])
    return "HR_EMP", emp_no[:2], int(emp_no[2:])


def run(s):
    depts = {d.dept_cd: d for d in s.scalars(select(DaDept))}
    bus = {b.biz_unit_seq: b for b in s.scalars(select(DaBizUnit))}
    groups = {g.group_name: g for g in s.scalars(select(SyUserGroup))}
    emps: dict[str, HrEmp] = {}
    serials: dict[tuple[str, str], int] = {}
    internal = code("2001", "내부사원", session=s)

    for no, name, dept_cd, grade, duty, job, mail, group in PEOPLE:
        d = depts[dept_cd]
        yy = int(no[:2])
        e = HrEmp(emp_no=no, emp_name=name, emp_kind=internal, employ_type=code("2002", "정규직", session=s),
                  work_status=code("2003", "재직", session=s), join_date=date(2000 + yy, 3, 2), biz_unit_seq=d.biz_unit_seq,
                  dept_seq=d.dept_seq, work_dept_seq=d.dept_seq, grade=code("2004", grade, session=s),
                  duty=code("2005", duty, session=s), job=code("2006", job, session=s) if job else None,
                  email=f"{mail}@example.local", office_tel=OFFICE_TEL.get(no))
        s.add(e)
        s.flush()
        emps[no] = e
        rule, stem, n = _serial(no)
        serials[(rule, stem)] = max(serials.get((rule, stem), 0), n)
        u = _user(s, e, ext=False)
        if group:
            s.add(SyUserGroupMember(group_seq=groups[group].group_seq, user_seq=u.user_seq))

    for no, name, dept_cd, job, mail, c_from, c_to, group in EXT_PEOPLE:
        d = depts[dept_cd]
        e = HrEmp(emp_no=no, emp_name=name, emp_kind=code("2001", "외부사원", session=s),
                  employ_type=code("2002", "소속외근로자", session=s), work_status=code("2003", "재직", session=s),
                  join_date=c_from, biz_unit_seq=d.biz_unit_seq, dept_seq=d.dept_seq, work_dept_seq=d.dept_seq,
                  job=code("2006", job, session=s), email=f"{mail}@example.local", contract_from=c_from, contract_to=c_to,
                  office_tel=OFFICE_TEL.get(no))
        s.add(e)
        s.flush()
        emps[no] = e
        rule, stem, n = _serial(no)
        serials[(rule, stem)] = max(serials.get((rule, stem), 0), n)
        u = _user(s, e, ext=True, use_from=c_from, use_to=c_to)
        s.add(SyUserGroupMember(group_seq=groups[group].group_seq, user_seq=u.user_seq))

    for dept_cd, emp_no in HEADS.items():
        depts[dept_cd].head_emp_seq = emps[emp_no].emp_seq

    for (rule_cd, stem), last in serials.items():
        rule = s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.rule_cd == rule_cd)).one()
        s.add(SyExtKeySeq(rule_seq=rule.rule_seq, stem=stem, unit_key="", last_serial=last, updated_at=clock.now()))

    # 3.7절 "사용자: 재무팀장"에게 주는 Action권한과 특별권한
    boss = s.scalars(select(SyUser).where(SyUser.user_id == "090011")).one()
    actions = {a.action_cd: a for a in s.scalars(select(SyAction))}
    for cd in ("AC.SUPERCLOSE", "CO.MONTHCLOSE"):
        s.add(SyActionAuth(action_seq=actions[cd].action_seq, auth_serl=1, user_seq=boss.user_seq, remark="재무팀장"))
    s.add(SySpecialAuth(action_seq=actions["AC.SUPERUSER"].action_seq, user_seq=boss.user_seq, remark="재무팀장"))
    _ = bus
