"""IF-PMS-09 납품 실적 송신 (ERP 02 S47 규칙 3, 9절, 연동 계약 4.2절, PMS 05 6.13·7.6절).

보내는 주소는 `POST /if/v1/pms/deliveries`다(PMS 01 9.3절). 계기는 프로젝트거래명세서(S47)의 [출고/취소]다. 출고하면 구분 `출고`,
출고를 취소하면 구분 `출고취소`를 행마다 한 건씩 대기열에 쌓는다(같은 트랜잭션).

연동 키는 거래명세서번호 + 행 + 구분 순번(연동 계약 4.2절)이라 건마다 키가 달라 대기열이 서로를 취소하지 않는다. 구분 순번은 같은 거래명세서·행에
쌓은 통지의 순서(1부터)다. PMS는 같은 (거래명세서번호, 행, 구분 순번)이 다시 오면 무시한다(PMS 05 7.6절 1).

본문 항목 — 키 이름은 PMS 05 6.13절 `mf_shipment`의 받는 칸과 PMS 00 개요의 코드 이름(`erp_pjt_no`, `erp_unit_no`)을 따른다.
PMS 설계서에 본문 JSON의 키를 적은 표는 없다(연동 계약 4.2절은 항목만 정함):

| 키 | 값 | PMS 칸 |
|---|---|---|
| `inv_no` | 거래명세서번호 | `inv_no` |
| `inv_serl` | 거래명세서 행 | `inv_serl` |
| `seq_no` | 구분 순번 | `seq_no` |
| `ship_kind` | `출고` / `출고취소` | `ship_kind_cd`(5009) |
| `erp_pjt_no` | 프로젝트번호 | 프로젝트 찾기 |
| `erp_unit_no` | 호기번호(호기가 없으면 null) | `unit_seq` |
| `item_no`, `item_name` | 납품품목 품번·품명 | `item_no`, `item_name` |
| `deliv_date` | 납품일(= 거래명세서일) | `deliv_date` |
| `qty` | 수량(양수 문자열. 출고취소도 양수) | `qty` |
| `sec_grade`, `data_origin` | 프로젝트의 등급·출처(정수) | — |
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.integration.accounts import direction_code
from plant_common.integration.outbox import enqueue, outbound

from ...da.models import DaItem
from ...ifm.models import IfOutbox
from ..models import PjProject, PjUnit, SlPjtInvoice, SlPjtInvoiceRow

IF_NO = "IF-PMS-09"
PATH = "/if/v1/pms/deliveries"
KIND_OUT, KIND_CANCEL = "출고", "출고취소"
DEFAULT_GRADE, DEFAULT_ORIGIN = 1, 1

outbound(IF_NO, path=PATH)


def if_key(inv_no: str, serl: int, seq: int) -> str:
    return f"{inv_no}-{serl}-{seq}"


def next_seq(s: Session, inv_no: str, serl: int) -> int:
    """이 거래명세서·행에 이미 쌓은(대기·성공·실패·취소 모두) 통지의 가장 큰 구분 순번 + 1."""
    top = 0
    prefix = f"{inv_no}-{serl}-"
    for key in s.scalars(select(IfOutbox.if_key).where(IfOutbox.if_no == IF_NO, IfOutbox.direction == direction_code("보냄"),
                                                      IfOutbox.if_key.like(prefix + "%"))):
        tail = str(key)[len(prefix):]
        if tail.isdigit():
            top = max(top, int(tail))
    return top + 1


def _qty(v) -> str:
    d = Decimal(str(v or 0))
    return format(d.quantize(Decimal("0.00001")).normalize(), "f")


def payload_of(s: Session, inv: SlPjtInvoice, row: SlPjtInvoiceRow, kind: str, seq: int) -> dict:
    p = s.scalars(select(PjProject).where(PjProject.pjt_seq == row.pjt_seq, PjProject.is_current == True)).first() if row.pjt_seq else None  # noqa: E712
    u = s.get(PjUnit, row.unit_seq) if row.unit_seq else None
    it = s.get(DaItem, row.item_seq) if row.item_seq else None
    inv_date: date | None = inv.inv_date
    return {
        "inv_no": inv.inv_no, "inv_serl": row.serl, "seq_no": seq, "ship_kind": kind,
        "erp_pjt_no": p.pjt_no if p else None, "erp_unit_no": u.unit_no if u else None,
        "item_no": it.item_no if it else None, "item_name": it.item_name if it else None,
        "deliv_date": inv_date.isoformat() if inv_date else None, "qty": _qty(row.qty),
        # 문서와 명세 행은 프로젝트와 품목의 속성 중 높은 쪽을 따른다(00 개요 4.6절)
        "sec_grade": max(int(getattr(p, "sec_grade", None) or DEFAULT_GRADE), int(getattr(it, "sec_grade", None) or DEFAULT_GRADE)),
        "data_origin": max(int(getattr(p, "data_origin", None) or DEFAULT_ORIGIN), int(getattr(it, "data_origin", None) or DEFAULT_ORIGIN)),
    }


def enqueue_delivery(s: Session, inv: SlPjtInvoice, row: SlPjtInvoiceRow, kind: str) -> dict:
    """한 행의 납품 실적을 대기열에 쌓는다(같은 트랜잭션). 쌓은 본문을 돌려준다."""
    seq = next_seq(s, inv.inv_no, row.serl)
    body = payload_of(s, inv, row, kind, seq)
    enqueue(IF_NO, if_key(inv.inv_no, row.serl, seq), body, src=("sl_pjt_invoice", inv.inv_seq), sec_grade=body["sec_grade"], session=s)
    return body
