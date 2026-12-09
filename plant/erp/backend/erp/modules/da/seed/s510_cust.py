"""시연 거래처 (docs/설계/02-시연-시나리오.md 3절, ERP 01 5.52절·9.4절).

이름은 시나리오 3절의 가상 이름이다. 거래처코드는 채번(`DA_CUST`)으로 받는다. 사업자번호는 검증번호만 맞춘 가짜 번호다.
담당부서는 조직 시연 seed(300대)가 만든 부서를 코드로 찾아 채운다. 부서가 없으면 담당부서를 비우고 로그에 남긴다
(담당부서는 비워도 되는 칸이다).

IF-MES-01 대기열에는 쌓지 않는다. 초기 데이터는 `연동 대기열 송신`의 [전체재전송]이 보낸다(9.1절).
"""

from __future__ import annotations

import logging

from sqlalchemy import select

from plant_common.codes import code
from plant_common.numbering import next_no

from ..models import DaCust, DaCustKind, DaCustPerson, DaDept
from ..screens.FrmWDACust import name_key, valid_biz_reg_no

ORDER = 510
log = logging.getLogger("erp.seed.da")
MISSING: list[str] = []  # 찾지 못해 비워 둔 참조(보고용)

# (이름, 약명, 국내외, 거래처분류, 종류, 사업자번호 앞 9자리, 대표자, 담당부서코드, 담당자)
CUSTS = [
    ("청솔에너지(주)", "청솔에너지", "발전사", ["매출처"], "999990021", "오민호", "D210",
     [("한도경", "품질감독", "품질팀", "tel")]),
    ("대성정밀(주)", "대성정밀", "가공외주", ["구매처", "외주처"], "999990032", "백승우", "D500",
     [("백영수", "영업", "영업부", None)]),
    ("한빛강관(주)", "한빛강관", "소재공급", ["구매처"], "999990043", "설지훈", "D500",
     [("설유나", "영업", "영업부", None)]),
    ("한결비파괴검사(주)", "한결검사", "검사용역", ["외주처"], "999990054", "구해진", "D710",
     [("구태오", "검사", "검사부", None)]),
    ("누리검사기술(주)", "누리검사", None, ["구매처"], "999990065", "민서준", None,
     [("문해성", "공인검사원", "검사부", None)]),
    ("한울산업(주)", "한울산업", "사내협력사", ["구매처"], "999990076", "도하윤", "D620", []),
]


def _check_digit(prefix9: str) -> str:
    for d in range(10):
        if valid_biz_reg_no(prefix9 + str(d)):
            return prefix9 + str(d)
    raise ValueError(prefix9)


def run(s) -> None:
    for name, short, klass, kinds, bizno, ceo, dept_cd, persons in CUSTS:
        if s.scalars(select(DaCust).where(DaCust.cust_name == name)).first() is not None:
            continue
        dept = s.scalars(select(DaDept).where(DaDept.dept_cd == dept_cd)).first() if dept_cd else None
        if dept_cd and dept is None:
            MISSING.append(f"{name}: 담당부서 {dept_cd}")
            log.warning("시연 거래처 %s의 담당부서 %s가 없어 비웠습니다(조직 시연 seed 필요).", name, dept_cd)
        c = DaCust(
            cust_cd=next_no("DA_CUST", session=s), cust_name=name, cust_short=short, biz_reg_no=_check_digit(bizno),
            ceo_name=ceo, domestic_kind=code("1103", "국내", session=s), country="KR", currency="KRW",
            cust_class=code("1102", klass, session=s) if klass else None, trade_status=code("1104", "거래중", session=s),
            charge_dept_seq=dept.dept_seq if dept else None, address="(가상) 시연용 주소", tel="000-0000-0000",
            email=f"contact@{bizno}.example.invalid", name_key=name_key(s, name))
        s.add(c)
        s.flush()
        for k in kinds:
            s.add(DaCustKind(cust_seq=c.cust_seq, cust_kind=code("1101", k, session=s)))
        for i, (pname, pos, dname, _) in enumerate(persons, start=1):
            s.add(DaCustPerson(cust_seq=c.cust_seq, serl=i, person_name=pname, position=pos, dept_name=dname,
                               is_main=(i == 1), use_yn=True))
    s.flush()
