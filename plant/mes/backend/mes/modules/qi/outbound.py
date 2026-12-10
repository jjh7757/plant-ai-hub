"""IF-MES-07 검사결과의 검사 갈래 쌓기 — MES 05 7.15절, 9.2절, 연동 계약 4.3절(C4·C13). 부적합 갈래는 부적합 에이전트(`nc`)가 만든다.

주소 `POST /if/v1/erp/mes/inspections`(01 `if_route`), 연동 키 = 검사번호. 확정·정정 확정·취소마다 원천 저장과 같은 트랜잭션에서 01 `if_enqueue`로 쌓는다.
같은 키의 아직 성공하지 않은 옛 건은 01이 취소하고 새 건이 **그 검사의 지금 값 전체**를 싣는다. 통지 순번은 01 `if_next_seq`(키마다 1부터)로 받아
`qi_insp.last_seq_no`와 이력 행(`qi_insp_log.seq_no`)에 남긴다.

## 본문 (JSON 키는 ERP가 먼저 정했다: `plant/mes/연동-요청.md` "IF-MES-07의 키", ERP `qc/interfaces/mes_quality.py`)

| 키 | 값 | MES 원천 |
|---|---|---|
| `insp_no`, `seq_no` | 검사번호, 통지 순번 | `qi_insp.insp_no`, 01 `if_next_seq` |
| `insp_date` | `YYYY-MM-DD` | `insp_date` |
| `wo_no` | 검사한 작업지시의 ERP 번호 | 02 `erp_wo_no` |
| `pjt_no`, `unit_no`, `wbs_key` | 프로젝트·호기·WBS | 기록의 같은 칸(작업지시에서 복사) |
| `proc_cd` | 공정코드 | 01 `md_proc` |
| `insp_kind` | 늘 `공정검사`(ERP 6031 이름) | 01 3.2절, 개요 C7 |
| `insp_party`, `witness_kind`, `judge` | ERP 6032·6033·6034의 **이름** | `insp_party`, `witness_kind`(없으면 null), `judge` |
| `inspector_emp_no`, `inspector_name` | 자체: 검사자 사번·성명. 입회확인: 사번 null, 성명 = "입회자 성명(소속)"(C4) | 01 `md_worker`, `qi_witness` + 거래처명 |
| `report_no` | 성적서번호 | `report_no` |
| `repair_rev` | `R0`·`R1` … | `repair_rev` |
| `ncr_no` | 이 검사에서 발행한 부적합 번호(번호가 있을 때만) | `ncr_seq` → `nc_ncr.ncr_no` |
| `link_insp_no` | 연결 검사번호(입회확인 → 자체) | `link_insp_seq` |
| `sec_grade`, `data_origin` | 정수(등급 1~4, 출처 1~3) | 01 `grade_level`, 1512의 순번 |
| `items` | `[{insp_item_cd, result_value, item_judge(이름)}]` 항목 줄 **전부**, 취소는 0줄 | `qi_insp_item` |

- 보내지 않는 것(7.15절): 작성 중·정정중 기록, 항목이 없는 서류검토 기록(`sendable`이 거짓). 비파괴검사의 이음 합격·불합격·면제 수는 계약에 없어 싣지 않는다(9.2절).
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ifm.services import if_enqueue, if_next_seq
from ..md.models import MdCust, MdInspItem, MdProc, MdWorker
from ..sy import services as _sy
from ..wo.models import WoWorkorder
from .common import free_witness_text, nm
from .models import QiInsp, QiInspItem, QiWitness

IF_NO = "IF-MES-07"
IF_PATH = "inspections"

__all__ = ["insp_payload", "enqueue_insp", "sendable", "origin_level"]


def _iso(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return str(v)


def origin_level(origin_cd: str | None, s: Session) -> int | None:
    """출처 1512 코드 → 정수(1 자사, 2 발주처 제공, 3 라이선서 제공 — 1512의 순번, `연동-요청.md` 2번)."""
    if not origin_cd:
        return None
    for n, r in enumerate(_sy.code_list("1512", session=s), start=1):
        if r["code"] == origin_cd:
            return n
    return None


def sendable(i: QiInsp, s: Session) -> bool:
    """항목이 없는 서류검토 기록은 보내지 않는다(7.15절 "보내지 않는 것")."""
    return s.scalars(select(QiInspItem.insp_item_seq).where(QiInspItem.insp_seq == i.insp_seq).limit(1)).first() is not None


def _inspector(i: QiInsp, s: Session) -> tuple[str | None, str | None]:
    if nm(i.insp_party, s) == "자체":
        w = s.get(MdWorker, i.inspector_seq) if i.inspector_seq else None
        return (w.emp_no if w else None), (w.worker_name if w else None)
    wit = s.get(QiWitness, i.witness_seq) if i.witness_seq else None
    if wit is not None:
        c = s.get(MdCust, wit.cust_seq)
        return None, f"{wit.witness_name}({c.cust_name})" if c else wit.witness_name
    free = free_witness_text(i)  # 명부 밖 입회자(이름 (소속))
    if free:
        return None, free.replace(" (", "(")[:100]
    return None, None


def insp_payload(i: QiInsp, s: Session, *, canceled: bool = False) -> dict:
    """검사 갈래 본문(머리말 표). `seq_no`는 `if_enqueue`가 넣는다."""
    from ..nc.models import NcNcr

    w = s.get(WoWorkorder, i.wo_seq)
    p = s.get(MdProc, i.proc_seq)
    link = s.get(QiInsp, i.link_insp_seq) if i.link_insp_seq else None
    ncr = s.get(NcNcr, i.ncr_seq) if i.ncr_seq else None
    emp_no, name = _inspector(i, s)
    items = []
    if not canceled:
        codes = {m.insp_item_seq: m.insp_item_cd for m in s.scalars(select(MdInspItem))}
        for it in s.scalars(select(QiInspItem).where(QiInspItem.insp_seq == i.insp_seq).order_by(QiInspItem.sort_no)):
            items.append({"insp_item_cd": codes.get(it.insp_item_seq), "result_value": it.result_value, "item_judge": nm(it.item_judge, s)})
    return {
        "insp_no": i.insp_no, "insp_date": _iso(i.insp_date), "wo_no": w.erp_wo_no if w else None, "pjt_no": i.pjt_no, "unit_no": i.unit_no,
        "wbs_key": i.wbs_key, "proc_cd": p.proc_cd if p else None, "insp_kind": "공정검사", "insp_party": nm(i.insp_party, s),
        "witness_kind": nm(i.witness_kind, s), "judge": nm(i.judge, s), "inspector_emp_no": emp_no, "inspector_name": name,
        "report_no": i.report_no, "repair_rev": f"R{int(i.repair_rev or 0)}", "ncr_no": ncr.ncr_no if ncr is not None else None,
        "link_insp_no": link.insp_no if link else None, "sec_grade": _sy.grade_level(i.sec_grade, session=s) or None,
        "data_origin": origin_level(i.data_origin, s), "items": items,
    }


def enqueue_insp(i: QiInsp, s: Session, *, canceled: bool = False) -> int:
    """IF-MES-07(검사)을 쌓고 통지 순번을 `last_seq_no`에 남긴다. 반환 = 순번."""
    seq = if_next_seq(IF_NO, i.insp_no, session=s)
    i.last_seq_no = seq
    if_enqueue(IF_NO, i.insp_no, insp_payload(i, s, canceled=canceled), "qi_insp", i.insp_seq, i.sec_grade, path=IF_PATH, seq_no=seq, session=s)
    s.flush()
    return seq
