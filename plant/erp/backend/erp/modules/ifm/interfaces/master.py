"""기준정보 동기화의 송신 경로 등록 (ERP 01 9.1~9.5절, 연동 계약 4.1~4.3절).

- IF-MES-01: MES `POST /if/v1/mes/master/{묶음}` (MES 01 9.3절의 묶음 이름)
- IF-GW-01: 그룹웨어 `POST /if/v1/gw/org/{biz-units·depts·employees}` (ERP 01 9.5절)

본문은 `{"bundle": 묶음, "rows": [행]}`이다. 같은 실행 안에서는 부모가 먼저 가도록 묶음 순서를 지킨다
(사업단위 → 부서 → 사원 → 거래처 → 품목 → 창고, 7.10절).
IF-PMS-01은 PMS 받는 주소가 정해지면 같은 방식으로 등록한다(동기화 본문을 만드는 묶음이 맡는다).

모듈은 저장 처리에서 `enqueue_master("IF-MES-01", "warehouses", wh.wh_cd, row, src=("da_wh", wh.wh_seq))`로 쌓는다.
"""

from __future__ import annotations

from typing import Any

from plant_common.integration.outbox import enqueue, outbound

ORDER = ["biz-units", "depts", "employees", "customers", "items", "warehouses", "codes", "processes", "routings",
         "item-routings", "workcenters", "item-proc-wcs", "boms", "insp-items", "proc-insp-items", "defect-types",
         "defect-causes"]


def _rank(payload: dict) -> int:
    b = payload.get("bundle")
    return ORDER.index(b) if b in ORDER else len(ORDER)


outbound("IF-MES-01", path=lambda p: f"/if/v1/mes/master/{p['bundle']}", rank=_rank)
outbound("IF-GW-01", path=lambda p: f"/if/v1/gw/org/{p['bundle']}", rank=_rank)


def enqueue_master(if_no: str, bundle: str, key: str, row: dict[str, Any], *, src: tuple[str, int] | None = None,
                   sec_grade: Any = None):
    """연동 키는 `{묶음}:{코드}`. 같은 키의 아직 보내지 않은 옛 건은 취소된다(7.10절)."""
    return enqueue(if_no, f"{bundle}:{key}", {"bundle": bundle, "rows": [row]}, src=src, sec_grade=sec_grade)
