"""IF-PMS-08 송신(자재 조달 현황) 경로와 본문 (ERP 03 9.1절, 연동 계약 4.2절, PMS 05 6.9·7.4절).

보내는 주소는 `POST /if/v1/pms/procurement-quality`다(PMS 01 9.3절). 같은 인터페이스의 품질 부분은 04가 같은 주소로 따로 보낸다. 그래서 대기열의
연동 키는 `MAT:{프로젝트번호}`로 두어(품질은 검사 번호·부적합 번호) 키가 겹쳐 서로의 대기 건을 취소하는 일이 없게 한다.

본문(프로젝트 하나에 대기열 한 건, 연동 키 `MAT:{프로젝트번호}`):

```
{"kind": "materials", "batch_id": "PU20261209-17", "pjt_no": "HRS-260302-001",
 "rows": [행, ...],
 "batch_end": {"batch_id": "PU20261209-17", "row_count": 행 수}}      # 프로젝트별 끝 표시. PMS가 이 배치에 없는 행을 "ERP에서 없어짐"으로 가린다
```

행(연동 키 = 프로젝트번호 + `bom_serl` + `unit_no`, 호기 공통 줄은 `unit_no = ""`). 수량은 문자열이다(소수 5자리까지, 뒤 0 없이):
`bom_serl`(재료자원 행), `unit_no`(호기번호), `item_no`·`item_name`·`spec`, `unit`(단위 이름), `supply_kind`(조달구분 `{code, name}`), `need_qty`(필요수량),
`stage`(진행 단계 이름: 요청 전·요청·품의·발주·납품·입고), `req_qty`·`appr_qty`·`po_qty`·`dlv_qty`·`in_qty`(단계별 수량), `last_po_no`, `vendor_name`(구매거래처),
`orig_due_date`·`cur_due_date`(최초·현재 납품예정일), `delay_days`(지연 일수), `sec_grade`·`data_origin`(7.13절).
PMS가 납기 변경일수(현재 − 최초)를 계산한다. 연동 계약의 "단계별 수량(요청·품의·발주·납품·입고)"에 맞춰 출고·재고는 보내지 않는다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.integration.outbox import outbound

from ...da.models import DaCust, DaItem, DaUnit
from ...pj import services as pj
from ...pj.models import PjUnit
from ..doc_common import fmt_dec

IF_NO = "IF-PMS-08"
PATH = "/if/v1/pms/procurement-quality"
outbound(IF_NO, path=PATH)


def if_key(pjt_no: str) -> str:
    return f"MAT:{pjt_no}"


def _iso(d) -> str | None:
    return d.isoformat() if d else None


def build_payload(s: Session, pjt_seq: int, rows: list[dict], batch_id: str) -> dict:
    """프로젝트 하나의 본문. `rows`는 `procurement_status_rows`가 준 그 프로젝트의 줄."""
    p = pj.current_project(s, pjt_seq)
    items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_({r["item_seq"] for r in rows if r["item_seq"]} or [-1])))}
    units = {u.unit_seq: u for u in s.scalars(select(PjUnit).where(PjUnit.pjt_seq == pjt_seq))}
    unit_names = {u.unit_seq: u.unit_name for u in s.scalars(select(DaUnit).where(DaUnit.unit_seq.in_({r["pur_unit_seq"] for r in rows if r["pur_unit_seq"]} or [-1])))}
    custs = {c.cust_seq: c.cust_name for c in s.scalars(select(DaCust).where(DaCust.cust_seq.in_({r["cust_seq"] for r in rows if r["cust_seq"]} or [-1])))}
    out = []
    for r in rows:
        it = items.get(r["item_seq"])
        u = units.get(r["unit_seq"]) if r["unit_seq"] else None
        out.append({
            "bom_serl": r["bom_serl"], "unit_no": (u.unit_no if u else "") or "", "item_no": it.item_no if it else None,
            "item_name": it.item_name if it else None, "spec": it.spec if it else None, "unit": unit_names.get(r["pur_unit_seq"]),
            "supply_kind": {"code": r["proc_cd"], "name": r["proc_kind"]}, "need_qty": fmt_dec(r["req_qty"]), "stage": r["stage"],
            "req_qty": fmt_dec(r["req_row_qty"]), "appr_qty": fmt_dec(r["appro_qty"]), "po_qty": fmt_dec(r["po_qty"]),
            "dlv_qty": fmt_dec(r["delv_qty"]), "in_qty": fmt_dec(r["in_qty"]), "last_po_no": r["last_po_no"],
            "vendor_name": custs.get(r["cust_seq"]), "orig_due_date": _iso(r["orig_due_date"]), "cur_due_date": _iso(r["due_date"]),
            "delay_days": r["delay_days"], "sec_grade": r["sec_grade"], "data_origin": r["data_origin"]})
    return {"kind": "materials", "batch_id": batch_id, "pjt_no": p.pjt_no if p else None, "rows": out,
            "batch_end": {"batch_id": batch_id, "row_count": len(out)}}
