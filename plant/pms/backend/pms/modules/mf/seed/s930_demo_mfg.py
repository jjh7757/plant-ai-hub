"""시연 seed의 05(제조 확장) 쪽 사건 도우미 (설계서 05 1.5·7.9절): ERP가 IF-PMS-08(자재·품질)·IF-PMS-09(납품)로 보내는 본문.

본문은 ERP가 보내는 모양이다(`tests/mf/mfkit.py`의 `mat_row`·`ncr_row`·`insp_row`·`ship_row`와 같다). 수신은 `demo.receive`가 연동 수신 처리에 넣는다.
사건 순서는 `rp/seed/s990_demo_timeline.py`가 정한다. `run`은 하는 일이 없다.
"""

from __future__ import annotations

from pms import demo
from pms.demo import d

ORDER = 930

PJT_NO = "HRS-260302-001"
UNIT1, UNIT2 = f"{PJT_NO}-01", f"{PJT_NO}-02"
NCR_NO = "NCR-2027-0031"
INSP_NO = "QI-2027-00118"  # MES의 검사번호(원천 MES). 결함 유형·원인도 MES 기준정보의 이름이다(DT03 융합불량, DC01 작업자 숙련)


def run(s) -> None:
    """하는 일 없음: 사건은 s990 타임라인이 날짜 순서대로 부른다."""
    return None


def mat_row(bom_serl: int, unit_no: str, item_no: str, name: str, spec: str, vendor: str, *, stage: str, due_orig, due_cur, po_no: str, in_qty="0",
            dlv_qty="0", supply=("7010003", "전용자재")) -> dict:
    return {"bom_serl": bom_serl, "unit_no": unit_no, "item_no": item_no, "item_name": name, "spec": spec, "unit": "EA",
            "supply_kind": {"code": supply[0], "name": supply[1]}, "need_qty": "1", "stage": stage, "req_qty": "1", "appr_qty": "1", "po_qty": "1",
            "dlv_qty": dlv_qty, "in_qty": in_qty, "last_po_no": po_no, "vendor_name": vendor, "orig_due_date": due_orig.isoformat(),
            "cur_due_date": due_cur.isoformat(), "delay_days": 0, "sec_grade": 2, "data_origin": 1}


def materials(header_due, *, header_orig=None) -> list[dict]:
    """2호기 자재: 고압 헤더 가공품(대성정밀) + 정상인 보일러 튜브(한빛강관). 가공품의 현재 납품예정일만 바뀐다(2026-12-28 → 2027-01-08 → 2027-01-22)."""
    return [
        mat_row(7, UNIT2, "HDR-HP-01", "고압 헤더 가공품", "SA-516 Gr.70", "대성정밀(주)", stage="발주", due_orig=header_orig or d(2026, 12, 28), due_cur=header_due,
                po_no="PUPO202611200003"),
        mat_row(3, UNIT2, "TUBE-BO-02", "보일러 튜브", "SA-213 T22", "한빛강관(주)", stage="입고", due_orig=d(2026, 11, 30), due_cur=d(2026, 11, 30),
                po_no="PUPO202611200001", in_qty="1", dlv_qty="1", supply=("7010002", "공용자재")),
    ]


def receive_materials(s, rows: list[dict], batch_id: str) -> object:
    body = {"kind": "materials", "batch_id": batch_id, "pjt_no": PJT_NO, "rows": rows, "batch_end": {"batch_id": batch_id, "row_count": len(rows)}}
    out = demo.receive(s, "IF-PMS-08", body, key=f"MAT:{PJT_NO}")
    if out.errors:
        raise RuntimeError(f"IF-PMS-08 자재 오류: {out.errors}")
    return out


def ncr_rows(task_key: str, *, status: str, disp: str | None, notice: int, rework_wo_no: str | None = None) -> list[dict]:
    """RT 검사 한 건(불합격)과 그 NCR. NCR 처리유형이 정해지면 같은 키로 `status`·`disp`만 바뀌어 다시 온다."""
    return [
        {"row_type": "insp", "insp_no": INSP_NO, "task_key": task_key, "proc_name": "비파괴검사(RT)", "judge": "불합격", "insp_date": d(2027, 1, 11).isoformat(),
         "insp_party": "자체", "report_no": "RT-0107", "repair_rev": "R0", "ncr_no": NCR_NO},
        {"row_type": "ncr", "ncr_no": NCR_NO, "found_insp_no": INSP_NO, "task_key": task_key, "unit_no": None, "proc_name": "비파괴검사(RT)",
         "disp_kind": disp, "status": status, "issue_date": d(2027, 1, 11).isoformat(), "content": "2호기 고압 모듈 원주 용접부 RT 불합격",
         "target_desc": "원주 용접부", "defect_type": "융합불량", "defect_cause": "작업자 숙련", "repair_rev": "R1", "qty": "1", "rework_wo_no": rework_wo_no,
         "notice_no": notice, "sec_grade": 2, "data_origin": 1},
    ]


def receive_quality(s, rows: list[dict]) -> object:
    out = demo.receive(s, "IF-PMS-08", {"kind": "quality", "pjt_no": PJT_NO, "rows": rows}, key=f"QUALITY:{PJT_NO}")
    if out.errors:
        raise RuntimeError(f"IF-PMS-08 품질 오류: {out.errors}")
    return out


def receive_delivery(s, rows: list[dict]) -> object:
    """ERP의 실제 모양: 봉투 없이 행 하나가 본문이다(요청 하나 = 행 하나)."""
    out = None
    for row in rows:
        out = demo.receive(s, "IF-PMS-09", row)
        if out.errors:
            raise RuntimeError(f"IF-PMS-09 오류: {out.errors}")
    return out


def unit1_shipment() -> list[dict]:
    """1호기 거래명세서 출고(2026-12-15)."""
    return [{"inv_no": "INV-2026-0042", "inv_serl": 1, "seq_no": 1, "ship_kind": "출고", "erp_pjt_no": PJT_NO, "erp_unit_no": UNIT1, "item_no": UNIT1,
             "item_name": "청솔복합 2단계 HRSG 제작 1호기", "deliv_date": d(2026, 12, 15).isoformat(), "qty": "1", "sec_grade": 3, "data_origin": 1}]
