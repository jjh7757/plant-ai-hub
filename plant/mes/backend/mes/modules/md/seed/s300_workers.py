"""사람 seed 1: 작업자(사원 수신본 견본)·작업반 명단·반장 (MES 개요 10.1절, 01 3.6·7.16절).

작업자 행은 IF-MES-01 `사원` 묶음의 수신본 견본이다(`if_request_id` = `SEED`, 작성자 `SYSTEM-ERP`). 사번·부서·직무·이메일은 ERP seed
(`plant/erp/backend/erp/modules/hr/seed/s400_people.py`)의 글자 그대로다. 시연 인물 11명(7.16절 "작업자와 계정" 표)에 외부직원 한 명을 더했다.

- **POP 사용(`pop_yn`)은 7.16절 표를 따른다**: 박서준·송지호·임도현·장하준·최유진만 켠다. 4.3절의 처음 받을 때 기본값 규칙(직무가 품질검사이면 켬)대로면
  강태민·윤가람도 켜지지만, 7.16절 표가 "—"이므로 끈다(01-05에서 바꾼 상태).
- **송지호의 계약기간은 7.16절 값**(2025-03-01 ~ 2027-02-28)이다. ERP seed(`s400_people.py`)는 2025-04-01 ~ 2027-03-31로 다르다(문서끼리의 어긋남).
- **문서에 없어 이 seed가 정한 사람**: 비파괴검사실(`WC170-A`)에서 RT를 촬영하는 협력사 직원. 7.16절은 "seed가 이름을 정한다"고만 적었다.
  이름은 ERP 거래처 seed가 `한결비파괴검사(주)`의 담당자로 적은 `구태오`를 쓰고, 사번은 `X260001`(외부직원번호 `X` + 연도 두 자리 + 일련번호),
  계약기간은 2026-04-01 ~ 2027-03-31로 정했다.
- 작업반 명단: `WC150-A` 박서준(반장)·송지호, `WC151-A` 임도현·장하준, `WC170-A` 최유진·구태오(7.16절). 모두 주 작업반이고 시작일은 2026-01-01(종료 없음).
  반장은 `WC150-A`의 박서준뿐이다. 나머지 작업반의 반장은 3.6절이 "(seed)"로만 적었고 이름을 정한 문서가 없어 비워 둔다.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common.codes import code

from ..models import MdCrew, MdCrewMember, MdCust, MdDept, MdPlant, MdWorker
from ..seedkit import as_erp, received

ORDER = 300

MEMBER_FROM = date(2026, 1, 1)

# (사번, 이름, 부서코드, 근무부서코드, 직무, 고용형태, 이메일 머리, 소속업체 이름, 계약시작, 계약종료, POP 사용)
WORKERS = [
    ("170031", "오세훈", "D610", "D610", "생산관리", "정규직", "sehun.oh", None, None, None, False),
    ("190027", "박서준", "D630", "D630", "용접", "정규직", "seojun.park", None, None, None, True),
    ("X250031", "송지호", "D630", "D630", "용접", "소속외근로자", "jiho.song", "한울산업(주)", date(2025, 3, 1),
     date(2027, 2, 28), True),
    ("160022", "임도현", "D630", "D630", "용접", "정규직", "dohyun.lim", None, None, None, True),
    ("180041", "장하준", "D630", "D630", "용접", "정규직", "hajun.jang", None, None, None, True),
    ("210044", "최유진", "D720", "D720", "NDE", "정규직", "yujin.choi", None, None, None, True),
    ("090014", "강태민", "D710", "D710", "품질검사", "정규직", "taemin.kang", None, None, None, False),
    ("130027", "윤가람", "D710", "D710", "품질검사", "정규직", "garam.yoon", None, None, None, False),
    ("150012", "김도윤", "D310", "D310", "PM", "정규직", "doyun.kim", None, None, None, False),
    ("120015", "서동민", "D130", "D130", "정보보안", "정규직", "dongmin.seo", None, None, None, False),
    ("110008", "윤가영", "D130", "D130", "정보보안", "정규직", "gayoung.yoon", None, None, None, False),
    # 이 seed가 정한 사람(모듈 머리 주석)
    ("X260001", "구태오", "D720", "D720", "NDE", "소속외근로자", "taeo.gu", "한결비파괴검사(주)", date(2026, 4, 1),
     date(2027, 3, 31), True),
]

# (작업반코드, [사번…]) — 반장은 따로
MEMBERS = {
    "WC150-A": ["190027", "X250031"],
    "WC151-A": ["160022", "180041"],
    "WC170-A": ["210044", "X260001"],
}
LEADERS = {"WC150-A": "190027"}


def run(s):
    with as_erp(s):
        depts = {d.dept_cd: d for d in s.scalars(select(MdDept))}
        plants = {p.biz_unit_cd: p for p in s.scalars(select(MdPlant))}
        custs = {c.cust_name: c for c in s.scalars(select(MdCust))}
        for no, name, dept, work_dept, job, employ, mail, cust, c_from, c_to, pop in WORKERS:
            ext = no.startswith("X")
            s.add(MdWorker(**received(
                emp_no=no, worker_name=name, plant_seq=plants[depts[work_dept].biz_unit_cd].plant_seq, dept_cd=dept,
                work_dept_cd=work_dept, job=code("2006", job, session=s), employ_type=code("2002", employ, session=s),
                emp_kind=code("2001", "외부사원" if ext else "내부사원", session=s),
                cust_seq=custs[cust].cust_seq if cust else None, work_status=code("2003", "재직", session=s),
                contract_from=c_from, contract_to=c_to, email=f"{mail}@example.local", pop_yn=pop)))
        s.flush()

    workers = {w.emp_no: w for w in s.scalars(select(MdWorker))}
    crews = {c.crew_cd: c for c in s.scalars(select(MdCrew))}
    for crew_cd, emp_nos in MEMBERS.items():
        for no in emp_nos:
            s.add(MdCrewMember(crew_seq=crews[crew_cd].crew_seq, worker_seq=workers[no].worker_seq, from_date=MEMBER_FROM,
                               is_primary=True))
    for crew_cd, no in LEADERS.items():
        crews[crew_cd].leader_worker_seq = workers[no].worker_seq
    s.flush()
