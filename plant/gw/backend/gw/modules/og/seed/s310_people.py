"""사람 시연 seed: 사원·계정·권한그룹 구성원·등급 자격·2단계 인증 (그룹웨어 01 3.9절, 7.17절, 개요 10.1절).

- 사원 행은 IF-GW-01로 들어오는 것과 같은 모양으로 `apply_emp`(요청ID `SEED`)에 넣는다. 계정은 그 안의 7.4절 자동 생성이 만든다.
  사번·부서·직급·직책·직무·이메일은 ERP seed(`hr/seed/s400_people.py`)와 같다(3.9절 표의 열 + ERP가 정한 나머지 아홉 사람).
  외부직원(송지호 `X250031`·구태오 `X260001`·정민규 `X260012`)은 계정이 없다. 값은 **ERP가 IF-GW-01로 실제 보내는 행과 같다**(원천은 ERP):
  송지호는 부서코드·근무부서 `D630`·이메일 `jiho.song@example.local`, 구태오(한결비파괴검사(주))·정민규(다온비파괴검사(주))는 `D720`(NDE팀).
  외부직원 행은 ERP의 `changed_at`(구태오 2026-02-28, 정민규 2026-11-24)을 그대로 쓴다. ERP가 같은 행을 다시 보내도 같은 시각은 건너뛴다.
- **개발용 시연 계정이다.** 모든 시연 계정의 비밀번호는 아래 `DEMO_PASSWORD` 한 곳에서 정한다. 실제 비밀이 아니며 운영에서는 쓰지 않는다
  (ERP·MES 시연과 같은 방식). 3.9절대로 첫 비밀번호 설정을 마친 상태(비밀번호유형 `인증`)로 넣는다.
- 메일은 보내지 않는다. `apply_emp`가 돌려주는 사건(`계정생성` 설정 링크)을 `fire_og_events`에 넘기지 않기 때문이다.
- 관리 그룹 구성원(임수빈 `결재관리자`, 서동민 `시스템관리자`, 윤가영 `보안감사`)은 2단계 인증 E-mail을 마친 상태(`mfa_enrolled_at` 2026-02-02).
  통제기술 열람 자격은 강태호·배성훈에게 서동민이 2026-02-02에 준다(사유 "프로젝트 설계 기준서 결재").
  `GENERAL`(일반)은 구성원 행이 없다. 계정이 있는 재직 내부사원 모두가 자동으로 든다(3.5절).
"""

from __future__ import annotations

from datetime import date, datetime
from functools import lru_cache

from sqlalchemy import select

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.codes import code
from plant_common.security import hash_password

from ...sy.models import SyGradeClearance, SyUser, SyUserGroup, SyUserGroupMember
from ...sy.services import auth_log
from ..models import OgEmp
from ..services import APPLIED, apply_emp
from .s300_org import CHANGED_AT, SEED_REQUEST

ORDER = 310

# 개발용 시연 계정 비밀번호(실제 비밀이 아님). 로그인 정책(9자리 이상, 숫자·소문자·특수문자)을 만족한다.
DEMO_PASSWORD = "Demo#pass2027"
ENROLLED_AT = datetime(2026, 2, 2, 9, 0, 0)

# (사번, 이름, 부서코드, 직급, 직책, 직무, 이메일 머리, 사내전화)
PEOPLE = [
    ("050001", "강태호", "D100", "대표이사", "대표", None, "taeho.kang", None),
    ("070002", "배성훈", "D300", "상무", "본부장", "PM", "sunghoon.bae", None),
    ("080003", "정민아", "D310", "부장", "팀장", "PM", "mina.jung", None),
    ("090011", "임수빈", "D120", "부장", "팀장", "회계", "subin.lim", None),
    ("100009", "노은정", "D500", "차장", "팀장", "구매", "eunjung.noh", None),
    ("110008", "윤가영", "D130", "차장", "팀장", "정보보안", "gayoung.yoon", None),
    ("120015", "서동민", "D130", "과장", "팀원", "정보보안", "dongmin.seo", None),
    ("140019", "조현우", "D120", "과장", "파트장", "회계", "hyunwoo.jo", None),
    ("150012", "김도윤", "D310", "대리", "팀원", "PM", "doyun.kim", None),
    ("200031", "이하늘", "D500", "사원", "팀원", "구매", "haneul.lee", None),
    ("220018", "황지민", "D120", "사원", "팀원", "회계", "jimin.hwang", None),
    # 7.17절 용접팀 사원 줄(사내전화), 나머지는 ERP seed가 정한 사람
    ("190027", "박서준", "D630", "사원", "팀원", "용접", "seojun.park", "1631"),
    ("160022", "임도현", "D630", "사원", "팀원", "용접", "dohyun.lim", "1632"),
    ("180041", "장하준", "D630", "사원", "팀원", "용접", "hajun.jang", "1633"),
    ("160021", "한지우", "D410", "과장", "팀원", "기계설계", "jiwoo.han", None),
    ("170031", "오세훈", "D610", "과장", "팀원", "생산관리", "sehun.oh", None),
    ("210044", "최유진", "D720", "주임", "팀원", "NDE", "yujin.choi", None),
    ("090014", "강태민", "D710", "대리", "팀원", "품질검사", "taemin.kang", None),
    ("130027", "윤가람", "D710", "주임", "팀원", "품질검사", "garam.yoon", None),
    # ERP 인사 담당(인사발령·사원등록). 조직도에만 보이면 되므로 시연 비밀번호는 주지 않는다(NO_LOGIN, 계정은 7.4절 자동 생성이 만든다)
    ("120024", "백다은", "D110", "대리", "팀원", "인사", "daeun.baek", None),
]
NO_LOGIN = {"120024"}
# (사번, 이름, 부서코드, 직무, 사내전화, 입사일, 소속 회사, 이메일, ERP changed_at)
EXT_PEOPLE = [
    ("X250031", "송지호", "D630", "용접", "1640", date(2025, 3, 1), "한울산업(주)", "jiho.song@example.local", CHANGED_AT),
    ("X260001", "구태오", "D720", "NDE", None, None, "한결비파괴검사(주)", "taeo.gu@example.local", "2026-02-28T09:30:00"),
    ("X260012", "정민규", "D720", "NDE", None, None, "다온비파괴검사(주)", "mingyu.jung@example.local", "2026-11-24T09:30:00"),
]
# 3.9절 표: 사번 -> 일반 밖의 권한그룹, 통제기술 등급 자격
GROUPS = {"090011": "APPRADMIN", "110008": "AUDIT", "120015": "SYSADMIN"}
CLEARED = ("050001", "070002")


@lru_cache(maxsize=1)
def _demo_hash() -> str:
    """같은 비밀번호라 해시를 한 번만 만든다(테스트마다 seed를 다시 넣어도 느려지지 않게)."""
    return hash_password(DEMO_PASSWORD)


def _cv(s, major: str, name: str | None) -> dict | None:
    return {"code": code(major, name, session=s), "name": name} if name else None


def _row(s, **kw) -> dict:
    row = {"emp_kind": _cv(s, "2001", "내부사원"), "employ_type": _cv(s, "2002", "정규직"), "work_status": _cv(s, "2003", "재직"),
           "changed_at": CHANGED_AT, "deleted": False}
    row.update(kw)
    return row


def run(s):
    for no, name, dept, grade, duty, job, mail, tel in PEOPLE:
        r = apply_emp(_row(s, emp_no=no, emp_name=name, email=f"{mail}@example.local", office_tel=tel, dept_cd=dept,
                           work_dept_cd=dept, grade=_cv(s, "2004", grade), duty=_cv(s, "2005", duty),
                           job=_cv(s, "2006", job), join_date=date(2000 + int(no[:2]), 3, 2).isoformat()),
                      SEED_REQUEST, session=s)
        assert r.status == APPLIED and r.account_created, r
    for no, name, dept, job, tel, joined, company, mail, changed in EXT_PEOPLE:
        r = apply_emp(_row(s, emp_no=no, emp_name=name, email=mail, office_tel=tel, dept_cd=dept, work_dept_cd=dept,
                           job=_cv(s, "2006", job), emp_kind=_cv(s, "2001", "외부사원"),
                           employ_type=_cv(s, "2002", "소속외근로자"), join_date=joined.isoformat() if joined else None,
                           cust_name=company, changed_at=changed),
                      SEED_REQUEST, session=s)
        assert r.status == APPLIED and not r.account_created, r  # 외부직원은 계정을 만들지 않는다(8.4절)
    s.flush()

    # 첫 비밀번호 설정을 마친 상태로(3.9절)
    now = clock.now()
    users = {u.user_id: u for u in s.scalars(select(SyUser).where(SyUser.created_kind == "자동"))}
    for no, u in users.items():
        if no in NO_LOGIN:
            continue
        u.pw_hash, u.pw_type, u.pw_changed_at = _demo_hash(), code("1502", "인증", session=s), now

    admin = users["120015"]  # 서동민: 시스템관리자, 등급 자격 부여자
    groups = {g.group_cd: g for g in s.scalars(select(SyUserGroup))}
    with ctxmod.use(user_seq=admin.user_seq, actor_kind="system", actor_label="seed"):
        for no, gcd in GROUPS.items():
            u = users[no]
            s.add(SyUserGroupMember(group_seq=groups[gcd].group_seq, user_seq=u.user_seq, reason="시연 seed"))
            u.mfa_enrolled_at = ENROLLED_AT  # 관리 그룹은 2단계 인증 E-mail 필수(3.5절)
            auth_log(s, "추가", "그룹구성원", group_seq=groups[gcd].group_seq, target_user_seq=u.user_seq,
                     detail={"group_cd": gcd, "why": "시연 seed"})
        s.flush()
        for no in CLEARED:
            emp = s.scalars(select(OgEmp).where(OgEmp.emp_no == no)).one()
            s.add(SyGradeClearance(emp_seq=emp.emp_seq, sec_grade=code("1508", "통제기술", session=s),
                                   valid_from=date(2026, 2, 2), valid_to=date(2027, 2, 1), reason="프로젝트 설계 기준서 결재",
                                   granted_by=admin.user_seq, granted_at=ENROLLED_AT))
            auth_log(s, "추가", "등급자격", target_emp_seq=emp.emp_seq, sec_grade=code("1508", "통제기술", session=s),
                     detail={"valid_to": "2027-02-01"})
