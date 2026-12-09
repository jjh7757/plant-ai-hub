"""조직 시연 seed (ERP 01 3.1절): 법인 이름·사업자·회계단위·전표관리단위·사업단위·부서.

- 회사 이름은 `sy_company` 한 줄뿐이다. 앞 seed(`s105_company.py`)가 임시 이름을 넣었으므로 여기서 `해담중공업(가칭)`으로 바꾼다
  (기존 seed 파일은 고치지 않는다). 다른 곳은 모두 이 값을 읽는다.
- 사업자번호는 검증번호만 맞춘 가짜다(`9999900010` 꼴). 법인등록번호도 가짜다.
- 3.1절 표가 2공장이 쓰는 사업자를 적지 않았다. 본사 사업자를 쓰게 했다(본사·1공장·서울사무소가 쓰는 사업자와 같은 사업장 부근이라 가정).
- 부서장(`head_emp_seq`)은 사원이 있어야 하므로 `s400_people.py`가 채운다.
- 환경설정 `HR_EMAIL_DOMAIN`(사원 이메일 도메인)은 설계서 시연 이메일(`@example.local`)을 따른다.
"""

from __future__ import annotations

from datetime import date

from plant_common.codes import code
from sqlalchemy import select

from ...da.models import DaAccUnit, DaBizReg, DaBizUnit, DaDept, DaSlipUnit
from ...sy.models import SyCompany
from ...sy.seed.s150_env import add_env

ORDER = 300

COMPANY_NAME = "해담중공업(가칭)"
BEGIN = date(2020, 1, 1)

# (사업자번호, 사업자명, 대표자, 업태, 종목, 주소, 주사업장)
BIZ_REGS = [
    ("9999900010", "해담중공업(가칭) 본사", "강태호", "제조업", "발전용 보일러·열교환기", "(가칭) 본사 소재지", True),
    ("9999900024", "해담중공업(가칭) 3공장", "강태호", "제조업", "발전용 보일러·열교환기", "(가칭) 3공장 소재지", False),
]
# (코드, 이름, 사업자 인덱스, 구분, 생산여부)
BIZ_UNITS = [
    ("P1", "본사·1공장", 0, "본사", True),
    ("P2", "2공장", 0, "공장", True),
    ("P3", "3공장", 1, "공장", True),
    ("S1", "서울사무소", 0, "사무소", False),
]
# (부서코드, 부서명, 상위부서코드, 사업단위코드)
DEPTS = [
    ("D100", "경영지원본부", None, "P1"),
    ("D110", "인사팀", "D100", "P1"),
    ("D120", "재무팀", "D100", "P1"),
    ("D130", "정보보안팀", "D100", "P1"),
    ("D200", "영업본부", None, "S1"),
    ("D210", "국내영업팀", "D200", "S1"),
    ("D220", "해외영업팀", "D200", "S1"),
    ("D300", "사업관리본부", None, "P1"),
    ("D310", "PM팀", "D300", "P1"),
    ("D400", "설계본부", None, "P1"),
    ("D410", "기계설계팀", "D400", "P1"),
    ("D420", "전기설계팀", "D400", "P1"),
    ("D500", "구매팀", None, "P1"),
    ("D600", "생산본부", None, "P1"),
    ("D610", "생산관리팀", "D600", "P1"),
    ("D620", "제관팀", "D600", "P1"),
    ("D630", "용접팀", "D600", "P1"),
    ("D640", "조립팀", "D600", "P1"),
    ("D700", "품질보증팀", None, "P1"),
    ("D710", "검사팀", "D700", "P1"),
    ("D720", "NDE팀", "D700", "P1"),
]


def run(s):
    company = s.scalars(select(SyCompany)).one()
    company.company_name = COMPANY_NAME
    company.company_name_en = "Haedam Heavy Industries (tentative)"
    company.ceo_name = "강태호"
    company.corp_reg_no = "9999990000011"
    company.address = "(가칭) 본사 소재지"
    company.tel = "02-0000-0000"

    regs = []
    for no, name, ceo, biz_type, item, addr, main in BIZ_REGS:
        r = DaBizReg(biz_reg_no=no, biz_reg_name=name, ceo_name=ceo, biz_type=biz_type, biz_item=item, address=addr,
                     is_main=main, use_yn=True)
        s.add(r)
        regs.append(r)
    s.flush()

    acc = DaAccUnit(acc_unit_cd="A01", acc_unit_name="본사", biz_reg_seq=regs[0].biz_reg_seq, sort_order=1, use_yn=True)
    s.add(acc)
    s.flush()
    s.add(DaSlipUnit(acc_unit_seq=acc.acc_unit_seq, slip_unit_name="본사", sort_order=1, use_yn=True))

    bus = {}
    for i, (cd, name, reg_i, kind, factory) in enumerate(BIZ_UNITS, start=1):
        b = DaBizUnit(biz_unit_cd=cd, biz_unit_name=name, acc_unit_seq=acc.acc_unit_seq, biz_reg_seq=regs[reg_i].biz_reg_seq,
                      biz_unit_kind=code("1023", kind, session=s), is_factory=factory, sort_order=i, use_yn=True)
        s.add(b)
        bus[cd] = b
    s.flush()

    depts: dict[str, DaDept] = {}
    for i, (cd, name, up, bu_cd) in enumerate(DEPTS, start=1):
        bu = bus[bu_cd]
        d = DaDept(dept_cd=cd, dept_name=name, biz_unit_seq=bu.biz_unit_seq, biz_reg_seq=bu.biz_reg_seq,
                   up_dept_seq=depts[up].dept_seq if up else None, begin_date=BEGIN, sort_order=i, use_yn=True)
        s.add(d)
        s.flush()
        depts[cd] = d

    add_env(s, "운영공통", "HR_EMAIL_DOMAIN", "사원 이메일 회사 도메인", "text", "example.local",
            description="사원등록은 이 도메인 주소만 받는다(ERP 01 5.7절)", sort_order=100)
