"""조직 시연 seed: 사업단위·부서 (그룹웨어 01 7.17절 "조직 수신본 — 부서", ERP 01 3.1절 seed와 같은 코드·이름·순서).

운영에서는 ERP가 IF-GW-01로 보내 오는 행이다. 시연 seed도 같은 길(`apply_biz_unit`·`apply_dept`, 요청ID `SEED`)로 넣는다.
부서장은 ERP seed(`hr/seed/s400_people.py`의 `HEADS`)와 같다: 설계서 3.1절의 여섯 부서와, 팀에 한 명뿐이라 ERP가 정한 넷(D410·D610·D710·D720).
나머지 부서의 부서장은 비어 있다(설계서의 "(seed)"). 부서장 사원은 다음 seed(`s310_people.py`)가 넣으므로 이 파일의 반영 경고("부서장 사원 없음")는 버린다.
"""

from __future__ import annotations

from ..services import APPLIED, apply_biz_unit, apply_dept

ORDER = 300
SEED_REQUEST = "SEED"
CHANGED_AT = "2026-02-02T00:00:00"  # 시연 seed 행의 changed_at(수신 순서 거르기가 같은 시각을 건너뛰게)

# (사업단위코드, 이름)
BIZ_UNITS = [("P1", "본사·1공장"), ("P2", "2공장"), ("P3", "3공장"), ("S1", "서울사무소")]
# (부서코드, 부서명, 상위부서코드, 사업단위코드)
DEPTS = [
    ("D100", "경영지원본부", None, "P1"), ("D110", "인사팀", "D100", "P1"), ("D120", "재무팀", "D100", "P1"),
    ("D130", "정보보안팀", "D100", "P1"), ("D200", "영업본부", None, "S1"), ("D210", "국내영업팀", "D200", "S1"),
    ("D220", "해외영업팀", "D200", "S1"), ("D300", "사업관리본부", None, "P1"), ("D310", "PM팀", "D300", "P1"),
    ("D400", "설계본부", None, "P1"), ("D410", "기계설계팀", "D400", "P1"), ("D420", "전기설계팀", "D400", "P1"),
    ("D500", "구매팀", None, "P1"), ("D600", "생산본부", None, "P1"), ("D610", "생산관리팀", "D600", "P1"),
    ("D620", "제관팀", "D600", "P1"), ("D630", "용접팀", "D600", "P1"), ("D640", "조립팀", "D600", "P1"),
    ("D700", "품질보증팀", None, "P1"), ("D710", "검사팀", "D700", "P1"), ("D720", "NDE팀", "D700", "P1"),
]
HEADS = {"D100": "050001", "D120": "090011", "D130": "110008", "D300": "070002", "D310": "080003", "D500": "100009",
         "D410": "160021", "D610": "170031", "D710": "090014", "D720": "210044"}


def run(s):
    for cd, name in BIZ_UNITS:
        r = apply_biz_unit({"biz_unit_cd": cd, "biz_unit_name": name, "use_yn": True, "changed_at": CHANGED_AT}, SEED_REQUEST,
                           session=s)
        assert r.status == APPLIED, r
    for i, (cd, name, up, bu) in enumerate(DEPTS, start=1):
        r = apply_dept({"dept_cd": cd, "dept_name": name, "up_dept_cd": up, "biz_unit_cd": bu, "sort_order": i,
                        "head_emp_no": HEADS.get(cd), "begin_date": "2020-01-01", "end_date": None, "use_yn": True,
                        "changed_at": CHANGED_AT}, SEED_REQUEST, session=s)
        assert r.status == APPLIED, r
