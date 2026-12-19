"""02 작업지시 시연 거래 자료 (개요 10.2절, 02 7.13절). `uv run mes reset`에만 들어간다.

ERP에서 온 것처럼 IF-MES-02 받는 처리(`wo_receive`)로 생산계획 수신본·작업지시를 넣고, 오세훈이 배분한 것처럼 `wo_dispatch`를 부른다.

넣는 것
- 2026-11-16 13:42 IF-MES-02: 202611160001~0005(생산계획 202611150001~0003).
- 2026-11-17 배분(오세훈): 0001·0003 → WC150-A, 0002·0004 → WC170-A, 0005 → WC151-A. 2026-12-07 0005 예정일 변경, 2026-12-12 0004 예정 종료 변경.
- 2026-12-07 IF-MES-02: 3호기 seed 생산계획 202612060001, 작업지시 202612070001·0002. (2026-12-15 16:10 0001 -> WC150-A 야간 배분은 s750이 한다.)

재작업지시 202612120001(IF-MES-08, 원부적합 `NCR-2026-0031`)은 05 부적합이 있어야 해서 2단계 `nc/seed/s750_demo_ncr.py`가 받는다.
용접사 배정(`wo_assign_add`)은 04의 이음 일람표·자격이 있어야 검사가 돌아서 `wd/seed/s690_demo.py`가 한다.
완료(ERP 수신) 통지는 공정완료가 일어나는 `s690`에서 보낸다.
"""

from __future__ import annotations

import uuid

from mes.demo_util import close_outbox, freeze_at, principal, unfreeze, receive, crew_seq
from mes.modules.wo import dispatch_services as ds
from mes.modules.wo.receive import wo_receive
from plant_common.codes import code

ORDER = 490
DEMO = True

PJT = {"pjt_no": "HRS-260202-001", "pjt_name": "청솔복합 2단계 HRSG 제작", "cust_name": "청솔에너지(주)"}
# 호기 납품예정일은 ERP 호기 값이다(대조 문서 3.2절: 2호기 2027-02-28, 3호기 2027-05-31)
U2 = {"unit_no": "HRS-260202-001-02", "unit_name": "청솔복합 2단계 HRSG 제작 2호기", "unit_due_date": "2027-02-28"}
U3 = {"unit_no": "HRS-260202-001-03", "unit_name": "청솔복합 2단계 HRSG 제작 3호기", "unit_due_date": "2027-05-31"}


def wbs_key(pjt_no: str, wbs_no: str) -> str:
    """시연 프로젝트의 작업 키 규칙(`plant/docs/시연-자료-대조.md` 3.3절). PMS·ERP 시연 seed와 같은 값이 나온다."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"plant-demo/{pjt_no}/{wbs_no}"))


WBS2 = {"wbs_key": wbs_key("HRS-260202-001", "4.5.3"), "wbs_no": "4.5.3", "wbs_name": "[2호기] 고압 모듈 용접"}
# 3호기 고압 모듈 용접은 PMS 템플릿에서 4.9.3이다(조립 4.9.2. 4.6은 중압 모듈)
WBS3 = {"wbs_key": wbs_key("HRS-260202-001", "4.9.3"), "wbs_no": "4.9.3", "wbs_name": "[3호기] 고압 모듈 용접"}

# (작업지시번호, 생산계획번호, 품번 끝, 공정흐름, 순서, 공정, 마지막공정, 워크센터, 작업예정일, 납기일, 호기/WBS, 도면)
ROWS = [
    ("202611160001", "202611150001", "HPSH", "CWELD", 10, "P50", False, "WC150", "2026-11-18", "2026-12-08", (U2, WBS2), "D-HRS260202-HPSH-001"),
    ("202611160002", "202611150001", "HPSH", "CWELD", 20, "P70", True, "WC170", "2026-12-08", "2026-12-08", (U2, WBS2), "D-HRS260202-HPSH-001"),
    ("202611160003", "202611150002", "HPEV", "CWELD", 10, "P50", False, "WC150", "2026-11-27", "2026-12-20", (U2, WBS2), "D-HRS260202-HPEV-001"),
    ("202611160004", "202611150002", "HPEV", "CWELD", 20, "P70", True, "WC170", "2026-12-20", "2026-12-20", (U2, WBS2), "D-HRS260202-HPEV-001"),
    ("202611160005", "202611150003", "HPHD", "HWELD", 10, "P50", True, "WC150", "2026-12-04", "2026-12-08", (U2, WBS2), "D-HRS260202-HPHD-001"),
]
ROWS3 = [
    ("202612070001", "202612060001", "HPSH", "CWELD", 10, "P50", False, "WC150", "2026-12-18", "2027-01-05", (U3, WBS3), "D-HRS260202-HPSH-001"),
    ("202612070002", "202612060001", "HPSH", "CWELD", 20, "P70", True, "WC170", "2027-01-05", "2027-01-05", (U3, WBS3), "D-HRS260202-HPSH-001"),
]


def body(row, s, seq_no: int = 1, status: str = "작성") -> dict:
    wo, plan, tail, routing, step, proc, last, wc, work, due, (unit, wbs), dwg = row
    unit_no = unit["unit_no"]
    return {
        "wo_no": wo, "seq_no": seq_no, "biz_unit_cd": "P1", "prod_dept_cd": "D630", "item_no": f"{unit_no}-{tail}", "proc_cd": proc,
        "routing_cd": routing, "routing_rev": "01", "step_no": step, "is_last_proc": last, "wc_cd": wc, "wo_qty": "1", "unit_cd": "EA",
        "wo_date": "2026-11-16" if wo.startswith("2026") else "2026-12-07", "work_date": work, "due_date": due,
        "work_kind": code("6011", "생산계획", session=s), "status": status, "is_stopped": False, "plan_no": plan, **PJT, **unit,
        **wbs, "drawing_no": dwg, "sec_grade": 3, "data_origin": 1,
    }


def recv(s, row, when: str, **kw):
    receive(s, wo_receive, "IF-MES-02", "/if/v1/mes/work-orders", body(row, s, **kw), when, key=row[0])


def dispatch(s, wo_no, wc_cd, crew_cd, start, end, shift, when, *, note=None, reason=None):
    from mes.demo_util import wo_seq
    from mes.modules.md.models import MdWorkcenter
    from sqlalchemy import select

    freeze_at(when)
    wc = s.scalar(select(MdWorkcenter.wc_seq).where(MdWorkcenter.wc_cd == wc_cd))
    ds.wo_dispatch([wo_seq(s, wo_no)], {"disp_wc_seq": wc, "crew_seq": crew_seq(s, crew_cd), "plan_start": start, "plan_end": end,
                                        "plan_shift": shift, "dispatch_note": note}, reason, principal(s, "170031"), session=s)


def run(s):
    from datetime import date

    for r in ROWS:
        recv(s, r, "2026-11-16 13:42")
    d = date.fromisoformat
    # 11-17 배분. 0001·0003은 02-02 왼쪽 시트에서 함께 골라 저장했지만 예정일이 달라 두 번에 나눠 부른다(작업 순서 10, 20은 같다)
    dispatch(s, "202611160001", "WC150", "WC150-A", d("2026-11-18"), d("2026-11-29"), "주간", "2026-11-17 09:20")
    dispatch(s, "202611160003", "WC150", "WC150-A", d("2026-11-30"), d("2026-12-15"), "주간", "2026-11-17 09:20")
    dispatch(s, "202611160002", "WC170", "WC170-A", d("2026-11-27"), d("2026-12-08"), "주간", "2026-11-17 09:22")
    dispatch(s, "202611160004", "WC170", "WC170-A", d("2026-12-11"), d("2026-12-20"), "주간", "2026-11-17 09:22")
    dispatch(s, "202611160005", "WC151", "WC151-A", d("2026-12-04"), d("2026-12-08"), "주간", "2026-11-17 09:24",
             note="헤더 용접 자격자 배치. 1작업장은 코일 용접으로 참")
    for r in ROWS3:
        recv(s, r, "2026-12-07 09:00")
    dispatch(s, "202611160005", "WC151", "WC151-A", d("2026-12-25"), d("2026-12-29"), "주간", "2026-12-07 10:15",
             note="헤더 용접 자격자 배치. 1작업장은 코일 용접으로 참",
             reason="헤더 가공품 납품예정일 12-22로 변경(발주 PUPO202610200003)")
    dispatch(s, "202611160004", "WC170", "WC170-A", d("2026-12-11"), d("2026-12-26"), "주간", "2026-12-12 15:50",
             reason="HPEV-CW-017 보수 뒤 재검사 RT(12-25)를 이 작업지시에서 함")
    # 2026-12-15 16:10 3호기 202612070001의 야간 배분은 재작업지시 202612120001의 배분(12-12 15:35, 작업 순서 30)보다 늦어 `nc/seed/s750_demo_ncr.py`가 이어서 한다
    # (작업 순서가 설계서의 30 → 40이 되도록 시각 순서대로 부른다)
    close_outbox(s)
    unfreeze()
