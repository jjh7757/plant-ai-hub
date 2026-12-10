"""기준정보 견본 1: 공장·부서·거래처·창고 (MES 01 3.6·9.2절, 시연 시나리오 3절).

운영에서는 IF-MES-01로 오지만 시연·테스트가 돌도록 수신본 견본을 넣는다(`if_request_id` = `SEED`, 작성자 `SYSTEM-ERP`).
값은 ERP seed(`plant/erp/backend/erp/modules/hr/seed/s300_org.py`, `da/seed/s510_cust.py`, `s520_wh.py`)의 글자 그대로다.

- 공장: ERP 사업단위 중 생산여부가 켜진 `P1`·`P2`·`P3`(서울사무소 `S1`은 공장이 아니다). 공장 약호 = 코드, POP 사용은 `P1`만 켠다(3.6절).
- 부서: ERP 시연 부서 21개 전부(IF-MES-01 부서 묶음은 사업단위와 상관없이 온다). `S1` 소속 부서도 `biz_unit_cd`만 `S1`로 둔다.
- 거래처: 9.2절의 받는 범위 — 외주처 + 거래처분류 사내협력사·검사용역 + 외부직원의 소속업체. 시나리오 3절 여섯 중
  `대성정밀(주)`(가공외주·외주처), `한결비파괴검사(주)`(검사용역·외주처), `한울산업(주)`(사내협력사·송지호의 소속업체) 셋이다.
  청솔에너지(매출처)·한빛강관(구매처)·누리검사기술(구매처)은 받는 범위 밖이다. 거래처코드는 ERP 시연 채번 순서(`C00002`·`C00004`·`C00006`)와 같다.
  사업자번호는 ERP seed와 같은 검증번호만 맞춘 가짜다.
- 창고: ERP seed가 공장마다 만드는 자재·제품·불량 창고와 가공외주 협력사별 외주처창고(`P1-OS01` …).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ..models import MdCust, MdDept, MdPlant, MdWh
from ..seedkit import as_erp, received

ORDER = 200

# (사업단위코드, 공장명, 공장 약호, POP 사용)
PLANTS = [
    ("P1", "본사·1공장", "P1", True),
    ("P2", "2공장", "P2", False),
    ("P3", "3공장", "P3", False),
]

# (부서코드, 부서명, 상위부서코드, 사업단위코드) — ERP `s300_org.py` DEPTS
DEPTS = [
    ("D100", "경영지원본부", None, "P1"), ("D110", "인사팀", "D100", "P1"), ("D120", "재무팀", "D100", "P1"),
    ("D130", "정보보안팀", "D100", "P1"), ("D200", "영업본부", None, "S1"), ("D210", "국내영업팀", "D200", "S1"),
    ("D220", "해외영업팀", "D200", "S1"), ("D300", "사업관리본부", None, "P1"), ("D310", "PM팀", "D300", "P1"),
    ("D400", "설계본부", None, "P1"), ("D410", "기계설계팀", "D400", "P1"), ("D420", "전기설계팀", "D400", "P1"),
    ("D500", "구매팀", None, "P1"), ("D600", "생산본부", None, "P1"), ("D610", "생산관리팀", "D600", "P1"),
    ("D620", "제관팀", "D600", "P1"), ("D630", "용접팀", "D600", "P1"), ("D640", "조립팀", "D600", "P1"),
    ("D700", "품질보증팀", None, "P1"), ("D710", "검사팀", "D700", "P1"), ("D720", "NDE팀", "D700", "P1"),
]

# (거래처코드, 이름, 사업자번호 앞 9자리, 거래처분류, [거래처종류]) — ERP `s510_cust.py` CUSTS 중 MES가 받는 범위
CUSTS = [
    ("C00002", "대성정밀(주)", "999990032", "가공외주", ["구매처", "외주처"]),
    ("C00004", "한결비파괴검사(주)", "999990054", "검사용역", ["외주처"]),
    ("C00006", "한울산업(주)", "999990076", "사내협력사", ["구매처"]),
]

# 공장마다: (접미, 이름, 창고종류) — ERP `s520_wh.py` KINDS. 외주처창고는 가공외주 협력사마다 `OS{n:02d}`
WH_KINDS = [("MAT", "자재창고", "자재창고"), ("FG", "제품창고", "제품창고"), ("NG", "불량창고", "불량창고")]
OUTSOURCER_CLASS = "가공외주"


def biz_reg_no(prefix9: str) -> str:
    """사업자등록번호 검증번호를 붙인다(ERP 01 `valid_biz_reg_no`와 같은 계산)."""
    w = [1, 3, 7, 1, 3, 7, 1, 3, 5]
    d = [int(c) for c in prefix9]
    total = sum(a * b for a, b in zip(d, w)) + (d[8] * 5) // 10
    return prefix9 + str((10 - total % 10) % 10)


def run(s):
    with as_erp(s):
        for cd, name, abbr, pop in PLANTS:
            s.add(MdPlant(**received(biz_unit_cd=cd, plant_name=name, use_yn=True, plant_abbr=abbr, pop_use_yn=pop)))
        for cd, name, up, bu in DEPTS:
            s.add(MdDept(**received(dept_cd=cd, dept_name=name, up_dept_cd=up, biz_unit_cd=bu, use_yn=True)))
        s.flush()

        outsourcers = []
        for cd, name, prefix, klass, kinds in CUSTS:
            c = MdCust(**received(
                cust_cd=cd, cust_name=name, biz_reg_no=biz_reg_no(prefix), cust_class=code("1102", klass, session=s),
                cust_kinds=",".join(code("1101", k, session=s) for k in kinds),
                trade_status=code("1104", "거래중", session=s)))
            s.add(c)
            if klass == OUTSOURCER_CLASS and "외주처" in kinds:
                outsourcers.append(c)
        s.flush()

        plants = {p.biz_unit_cd: p for p in s.scalars(select(MdPlant))}
        for cd, *_ in PLANTS:
            p = plants[cd]
            for suffix, name, wtype in WH_KINDS:
                s.add(MdWh(**received(wh_cd=f"{cd}-{suffix}", wh_name=f"{p.plant_name} {name}", plant_seq=p.plant_seq,
                                      wh_type=code("1111", wtype, session=s), use_yn=True)))
            for n, c in enumerate(outsourcers, start=1):
                short = c.cust_name.replace("(주)", "")
                s.add(MdWh(**received(wh_cd=f"{cd}-OS{n:02d}", wh_name=f"{short} 외주창고", plant_seq=p.plant_seq,
                                      wh_type=code("1111", "외주처창고", session=s), os_cust_seq=c.cust_seq, use_yn=True)))
        s.flush()
