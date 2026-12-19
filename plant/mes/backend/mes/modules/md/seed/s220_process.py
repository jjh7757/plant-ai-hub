"""기준정보 견본 3: 공정·공정흐름·워크센터·검사 기준정보 (MES 01 7.8·7.16절, ERP 04 3.3~3.6절).

수신본 행(`if_request_id` = `SEED`, 작성자 `SYSTEM-ERP`). 값은 ERP seed(`pd/seed/s690_pd_master.py`, `qc/seed/s695_qc_master.py`)의 글자 그대로다.

- 공정 P10~P90(공정검사여부 모두 켬, 최종공정 기본은 P90, 순서 10씩). 공정 설명은 "담는 작업"이다.
- 공정흐름유형 6개(차수 01): HARP·HEADER·DRUM·MODULE·`CWELD`·`HWELD`. 순서 번호는 10씩, 마지막 순서가 최종공정.
- 품목별공정흐름유형(기본)과 제품별공정별워크센터(기본): 2호기 품목 셋(7.8절 끝 표). `HPHD`는 `WC150` 하나(배분은 02가 `WC151`로 한다).
  공정약명은 공정명과 같고(ERP 04 3.3절 표), 공정품명·공정품번은 품목의 품명·품번이다(ERP 시연 seed가 품목별공정별워크센터를 저장할 때 싣는 값).
  표준작업시간은 0이다.
- 워크센터 WC110~WC190(+WC151) 10개. 공장 = 생산부서의 사업단위(모두 `P1`). `WC170`(사내외주)의 외주거래처는 검사 용역 협력사
  `한결비파괴검사(주)`. 1일 가용시간은 문서에 없어 0(참고값)으로 둔다.
- 검사항목 15, 불량유형 9, 불량원인 7, 공정별검사항목(ERP 견본: 공정마다 검사주체 자체, `P80` 수압시험만 공인검사원 H 점).
- BOM은 넣지 않는다: 시연 품목은 프로젝트 비표준품이고 BOM은 표준품만 온다(ERP 04 3.2절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ..models import (
    MdCust, MdDefectCause, MdDefectType, MdDept, MdInspItem, MdItem, MdItemProcWc, MdItemRouting, MdPlant, MdProc,
    MdProcInspItem, MdRouting, MdRoutingStep, MdWorkcenter,
)
from ..seedkit import as_erp, received

ORDER = 220

# (공정코드, 공정명, 공정약명(ERP는 공정명과 같게 보낸다), 담는 작업)
PROCS = [
    ("P10", "절단", "절단", "마킹, 용해번호 이기, 절단, 개선 가공"),
    ("P20", "성형·벤딩", "성형·벤딩", "판 롤링, 경판 성형, 튜브 벤딩, 헤더 드릴링·노즐 가공"),
    ("P30", "핀튜브", "핀튜브", "튜브에 핀 스트립 고주파 용접"),
    ("P40", "조립", "조립", "가조립, 취부(fit-up), 모듈 조립"),
    ("P50", "용접", "용접", "본용접, 보수용접"),
    ("P60", "열처리", "열처리", "용접후열처리"),
    ("P70", "비파괴검사", "비파괴검사", "RT, UT, MT, PT"),
    ("P80", "수압시험", "수압시험", "공장 수압시험"),
    ("P90", "도장·포장", "도장·포장", "표면처리, 도장, 명판, 포장"),
]

# (유형코드, 유형명, 차수, [공정 순서])
ROUTINGS = [
    ("HARP", "하프(코일)", "01", ["P10", "P30", "P20", "P40", "P50", "P70", "P60", "P80", "P90"]),
    ("HEADER", "헤더", "01", ["P10", "P20", "P40", "P50", "P70", "P60"]),
    ("DRUM", "증기 드럼", "01", ["P10", "P20", "P40", "P50", "P70", "P60", "P70", "P80", "P90"]),
    ("MODULE", "모듈 조립", "01", ["P40", "P50", "P70", "P80", "P90"]),
    ("CWELD", "코일 원주 용접", "01", ["P50", "P70"]),
    ("HWELD", "헤더 용접", "01", ["P50"]),
]

# (코드, 이름, 구분, 생산부서 이름)
WORKCENTERS = [
    ("WC110", "절단 작업장", "사내생산", "제관팀"), ("WC120", "벤딩·성형 작업장", "사내생산", "제관팀"),
    ("WC130", "핀튜브 라인", "사내생산", "제관팀"), ("WC140", "조립 작업장", "사내생산", "조립팀"),
    ("WC150", "용접 1작업장", "사내생산", "용접팀"), ("WC151", "용접 2작업장", "사내생산", "용접팀"),
    ("WC160", "열처리로", "사내생산", "용접팀"), ("WC170", "비파괴검사실", "사내외주", "NDE팀"),
    ("WC180", "수압시험장", "사내생산", "검사팀"), ("WC190", "도장·포장장", "사내생산", "조립팀"),
]
OS_CUST_NAME = "한결비파괴검사(주)"

# 7.8절 끝 표: 품번 → (유형, 차수, [(순서, 워크센터)])
ITEM_FLOWS = {
    "HRS-260202-001-02-HPSH": ("CWELD", "01", [(10, "WC150"), (20, "WC170")]),
    "HRS-260202-001-02-HPEV": ("CWELD", "01", [(10, "WC150"), (20, "WC170")]),
    "HRS-260202-001-02-HPHD": ("HWELD", "01", [(10, "WC150")]),
}

# (코드, 이름, 수입, 공정, 최종, 검사방법, 판정방식, 단위)
INSP_ITEMS = [
    ("MTR", "자재성적서 대조", True, False, False, "서류", "P", ""),
    ("HEAT", "용해번호 이기 확인", False, True, False, "육안", "P", ""),
    ("DIM", "치수", True, True, True, "치수", "N", "mm"),
    ("FIN", "핀 사양 확인", False, True, False, "육안", "P", ""),
    ("FIT", "취부", False, True, False, "치수", "P", ""),
    ("VT", "용접부 육안(VT)", False, True, True, "VT", "P", ""),
    ("PT", "침투(PT)", False, True, False, "PT", "P", ""),
    ("MT", "자분(MT)", False, True, False, "MT", "P", ""),
    ("RT", "방사선투과(RT)", False, True, False, "RT", "P", ""),
    ("UT", "초음파(UT)", False, True, False, "UT", "P", ""),
    ("PWHT", "열처리 기록", False, True, False, "서류", "P", ""),
    ("HARD", "경도", False, True, False, "경도", "N", "HB"),
    ("HYDRO", "수압시험", False, True, True, "수압", "P", ""),
    ("COAT", "도막 두께", False, True, True, "두께", "N", "㎛"),
    ("NPLT", "명판", False, True, True, "육안", "P", ""),
]

# (코드, 이름, 관련 검사항목 코드)
DEFECT_TYPES = [
    ("DT01", "기공", "RT"), ("DT02", "균열", "PT"), ("DT03", "융합불량", "RT"), ("DT04", "언더컷", "VT"),
    ("DT05", "슬래그 혼입", "RT"), ("DT06", "치수 불량", "DIM"), ("DT07", "누설", "HYDRO"),
    ("DT08", "도막 불량", "COAT"), ("DT09", "자재 식별 불일치", "HEAT"),
]
DEFECT_CAUSES = [("DC01", "작업자 숙련"), ("DC02", "용접재료 관리"), ("DC03", "예열 부족"), ("DC04", "취부 불량"),
                 ("DC05", "자재 결함"), ("DC06", "설비 이상"), ("DC07", "절차 미준수")]

# 공정 → [(검사항목, 검사주체, 입회구분, 필수)]
PROC_ITEMS = {
    "P10": [("HEAT", "자체", None, True), ("DIM", "자체", None, True)],
    "P20": [("DIM", "자체", None, True)],
    "P30": [("FIN", "자체", None, True)],
    "P40": [("FIT", "자체", None, True)],
    "P50": [("VT", "자체", None, True)],
    "P60": [("PWHT", "자체", None, True), ("HARD", "자체", None, True)],
    # P70은 RT만 필수다(ERP 04 3.3절. 대조 문서 4절 16번). UT·MT·PT는 검사항목으로만 둔다
    "P70": [("RT", "자체", None, True), ("UT", "자체", None, False), ("MT", "자체", None, False), ("PT", "자체", None, False)],
    "P80": [("HYDRO", "공인검사원", "H", True)],
    "P90": [("COAT", "자체", None, True), ("NPLT", "자체", None, True)],
}


def run(s):
    with as_erp(s):
        procs = {}
        for i, (cd, name, abbr, remark) in enumerate(PROCS, start=1):
            p = MdProc(**received(proc_cd=cd, proc_name=name, proc_abbr=abbr, is_proc_insp=True, is_last_default=(cd == "P90"),
                                  sort_no=i * 10, remark=remark, use_yn=True))
            s.add(p)
            procs[cd] = p
        s.flush()

        routings = {}
        for cd, name, rev, steps in ROUTINGS:
            r = MdRouting(**received(routing_cd=cd, routing_name=name, routing_rev=rev, rev_name=f"{name} {rev}차", use_yn=True))
            s.add(r)
            s.flush()
            routings[(cd, rev)] = r
            for n, proc_cd in enumerate(steps, start=1):
                s.add(MdRoutingStep(**received(routing_seq=r.routing_seq, step_no=n * 10, proc_seq=procs[proc_cd].proc_seq,
                                               is_last=(n == len(steps)))))
        s.flush()

        plants = {p.biz_unit_cd: p for p in s.scalars(select(MdPlant))}
        os_cust = s.scalars(select(MdCust).where(MdCust.cust_name == OS_CUST_NAME)).one()
        wcs = {}
        for cd, name, kind, dept_name in WORKCENTERS:
            dept = s.scalars(select(MdDept).where(MdDept.dept_name == dept_name)).one()
            w = MdWorkcenter(**received(
                wc_cd=cd, wc_name=name, wc_kind=code("6010", kind, session=s), plant_seq=plants[dept.biz_unit_cd].plant_seq,
                prod_dept_cd=dept.dept_cd, os_cust_seq=os_cust.cust_seq if kind == "사내외주" else None, day_capa_min=0,
                use_yn=True))
            s.add(w)
            wcs[cd] = w
        s.flush()

        for item_no, (rcd, rev, flows) in ITEM_FLOWS.items():
            item = s.scalars(select(MdItem).where(MdItem.item_no == item_no)).one()
            r = routings[(rcd, rev)]
            s.add(MdItemRouting(**received(item_seq=item.item_seq, routing_seq=r.routing_seq, is_default=True)))
            for step_no, wc_cd in flows:
                s.add(MdItemProcWc(**received(item_seq=item.item_seq, routing_seq=r.routing_seq, step_no=step_no,
                                              wc_seq=wcs[wc_cd].wc_seq, is_default=True, proc_item_name=item.item_name,
                                              proc_item_no=item.item_no, std_time_min=0)))
        s.flush()

        insp = {}
        for cd, name, inc, proc, fin, method, judge, unit in INSP_ITEMS:
            it = MdInspItem(**received(insp_item_cd=cd, insp_item_name=name, is_incoming=inc, is_process=proc, is_final=fin,
                                       method=method, judge_kind=judge, std_value="", unit_name=unit, use_yn=True))
            s.add(it)
            insp[cd] = it
        s.flush()
        for cd, name, item_cd in DEFECT_TYPES:
            s.add(MdDefectType(**received(defect_type_cd=cd, defect_type_name=name, insp_item_seq=insp[item_cd].insp_item_seq,
                                          use_yn=True)))
        for cd, name in DEFECT_CAUSES:
            s.add(MdDefectCause(**received(defect_cause_cd=cd, defect_cause_name=name, use_yn=True)))
        for proc_cd, rows in PROC_ITEMS.items():
            for n, (item_cd, party, witness, required) in enumerate(rows, start=1):
                s.add(MdProcInspItem(**received(
                    proc_seq=procs[proc_cd].proc_seq, insp_item_seq=insp[item_cd].insp_item_seq,
                    insp_party=code("6032", party, session=s), sort_no=n * 10,
                    witness_kind=code("6033", witness, session=s) if witness else None, is_required=required)))
        s.flush()
