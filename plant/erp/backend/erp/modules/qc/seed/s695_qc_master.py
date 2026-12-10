"""품질 기준정보 seed (ERP 04 3.6절): 검사항목 15개, 불량유형 9개, 불량원인 7개, 공정별 검사항목 견본(3.3절 끝 열).

- 공정별검사항목은 `pd_proc`(공정 seed, ORDER 690)가 먼저 있어야 한다.
- 검사종류 체크: 수입검사 `MTR`·`DIM`, 공정검사 전부(`MTR` 제외), 최종검사 `DIM`·`VT`·`HYDRO`·`COAT`·`NPLT`. 체크 구성은 설계서가
  항목마다 정하지 않아 정했다.
- 필수 검사항목의 주체는 자체이고, 포기될 수 있는 외부 주체(발주처 W 점)는 필수로 두지 않는다(5.2.2절 운영 규칙).
  수압시험은 포기할 수 없는 H 점의 공인검사원을 필수로 둔다.
- 공정별검사항목의 키는 (`proc_seq`, `insp_item_seq`, `insp_party`)다(6.2절). 견본은 공정·항목마다 주체 하나만 넣는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ...pd.models import PdProc
from ..models import QcDefectCause, QcDefectType, QcInspItem, QcProcInspItem

ORDER = 695

# (코드, 이름, 수입, 공정, 최종, 검사방법, 판정방식, 단위)
ITEMS = [
    ("MTR", "자재성적서 대조", True, False, False, "서류", "P", None),
    ("HEAT", "용해번호 이기 확인", False, True, False, "육안", "P", None),
    ("DIM", "치수", True, True, True, "치수", "N", "mm"),
    ("FIN", "핀 사양 확인", False, True, False, "육안", "P", None),
    ("FIT", "취부", False, True, False, "치수", "P", None),
    ("VT", "용접부 육안(VT)", False, True, True, "VT", "P", None),
    ("PT", "침투(PT)", False, True, False, "PT", "P", None),
    ("MT", "자분(MT)", False, True, False, "MT", "P", None),
    ("RT", "방사선투과(RT)", False, True, False, "RT", "P", None),
    ("UT", "초음파(UT)", False, True, False, "UT", "P", None),
    ("PWHT", "열처리 기록", False, True, False, "서류", "P", None),
    ("HARD", "경도", False, True, False, "경도", "N", "HB"),
    ("HYDRO", "수압시험", False, True, True, "수압", "P", None),
    ("COAT", "도막 두께", False, True, True, "두께", "N", "㎛"),
    ("NPLT", "명판", False, True, True, "육안", "P", None),
]

# (코드, 이름, 관련 검사항목 코드 또는 None)
DEFECT_TYPES = [
    ("DT01", "기공", "RT"), ("DT02", "균열", "PT"), ("DT03", "융합불량", "RT"), ("DT04", "언더컷", "VT"),
    ("DT05", "슬래그 혼입", "RT"), ("DT06", "치수 불량", "DIM"), ("DT07", "누설", "HYDRO"),
    ("DT08", "도막 불량", "COAT"), ("DT09", "자재 식별 불일치", "HEAT"),
]
DEFECT_CAUSES = [("DC01", "작업자 숙련"), ("DC02", "용접재료 관리"), ("DC03", "예열 부족"), ("DC04", "취부 불량"),
                 ("DC05", "자재 결함"), ("DC06", "설비 이상"), ("DC07", "절차 미준수")]

# 공정별 검사항목 견본: 공정 → [(검사항목, 검사주체, 입회구분, 필수)]
PROC_ITEMS = {
    "P10": [("HEAT", "자체", None, True), ("DIM", "자체", None, True)],
    "P20": [("DIM", "자체", None, True)],
    "P30": [("FIN", "자체", None, True)],
    "P40": [("FIT", "자체", None, True)],
    "P50": [("VT", "자체", None, True)],
    "P60": [("PWHT", "자체", None, True), ("HARD", "자체", None, True)],
    # 비파괴검사는 이음 종류에 따라 방법이 갈린다(맞대기 용접은 RT, 필릿·부착물은 MT·PT, UT는 RT의 대체). 네 가지를 모두 필수로 두면
    # 한 가지만 하는 물건은 공정검사 최종판정이 영원히 `미완료`라 생산입고가 막힌다(04 7.6·7.7절). RT만 필수, 나머지는 필요할 때 한다.
    "P70": [("RT", "자체", None, True), ("UT", "자체", None, False), ("MT", "자체", None, False),
            ("PT", "자체", None, False)],
    "P80": [("HYDRO", "공인검사원", "H", True)],
    "P90": [("COAT", "자체", None, True), ("NPLT", "자체", None, True)],
}


def run(s):
    items = {}
    for cd, name, inc, proc, fin, method, judge, unit in ITEMS:
        it = QcInspItem(insp_item_cd=cd, insp_item_name=name, is_incoming=inc, is_process=proc, is_final=fin,
                        method=method, judge_kind=judge, unit_name=unit, use_yn=True)
        s.add(it)
        items[cd] = it
    s.flush()
    for cd, name, item_cd in DEFECT_TYPES:
        s.add(QcDefectType(defect_type_cd=cd, defect_type_name=name,
                           insp_item_seq=items[item_cd].insp_item_seq if item_cd else None, use_yn=True))
    for cd, name in DEFECT_CAUSES:
        s.add(QcDefectCause(defect_cause_cd=cd, defect_cause_name=name, use_yn=True))
    procs = {p.proc_cd: p for p in s.scalars(select(PdProc))}
    for proc_cd, rows in PROC_ITEMS.items():
        for n, (item_cd, party, witness, required) in enumerate(rows, start=1):
            s.add(QcProcInspItem(proc_seq=procs[proc_cd].proc_seq, insp_item_seq=items[item_cd].insp_item_seq,
                                 sort_no=n * 10, insp_party=code("6032", party, session=s),
                                 witness_kind=code("6033", witness, session=s) if witness else None,
                                 is_required=required))
    s.flush()
