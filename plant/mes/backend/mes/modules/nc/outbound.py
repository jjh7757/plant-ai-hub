"""IF-MES-07 검사결과의 **부적합 갈래** 쌓기 — MES 05 7.15절, 9.2절, 연동 계약 4.3절(C5·C13). 검사 갈래는 `qi/outbound.py`.

주소 `POST /if/v1/erp/mes/ncrs`(01 `if_route`), 연동 키 = 부적합번호. 원천 저장과 같은 트랜잭션에서 01 `if_enqueue`로 쌓는다.
같은 키의 아직 성공하지 않은 옛 건은 01이 취소하고 새 건이 **그 부적합의 지금 값 전체**를 싣는다. 통지 순번은 01 `if_next_seq`(키마다 1부터)로 받아
`nc_ncr.last_seq_no`와 이력 행(`nc_ncr_hist.seq_no`)에 남긴다.

## 본문 (JSON 키는 ERP가 먼저 정했다: `plant/mes/연동-요청.md` "IF-MES-07의 키", ERP `qc/interfaces/mes_quality.py`)

| 키 | 값 | MES 원천 |
|---|---|---|
| `ncr_no`, `seq_no` | 부적합번호, 통지 순번(`if_enqueue`가 넣는다) | `ncr_no`, 01 `if_next_seq` |
| `issue_date` | `YYYY-MM-DD` | `issue_date` |
| `wo_no` | **결함을 만든 작업지시**의 ERP 번호(C5) | `wo_seq` → 02 `erp_wo_no` |
| `proc_cd` | 그 작업지시의 공정코드 | `proc_seq` |
| `found_insp_no` | 발견 검사번호 | `found_insp_seq` → `qi_insp.insp_no` |
| `target_desc` | 대상 글(이음유형 이름 + 이음번호, "외 n") | `target_text` |
| `content`, `defect_type_cd`, `defect_cause_cd` | 내용, 불량유형·원인 **코드**(ERP 기준정보 코드) | `content`, 01 `md_defect_type`·`md_defect_cause` |
| `disp_kind` | ERP 6035 **이름**: 결정한 처리유형, 없으면 제안 처리유형 | `disp_kind` 또는 `proposed_disp` |
| `disp_confirmed` | 정수 1·0 | 아래 "처리유형확정" |
| `repair_rev` | `R1`…(처리유형확정일 때만, 아니면 null) | `repair_rev` |
| `status` | ERP 6036 **이름**(발행·처리중·재검사대기·종결) | `status` |
| `closed_date`, `close_kind` | 종결일, 종결구분 이름(처리완료·부적합아님) | `closed_date`, `close_kind` |
| `lot_no`, `item_no`, `qty` | 대상 LotNo, 그 Lot의 품번(자재·생산 Lot 대상일 때), 대상수량(문자열 10진) | `lot_no`, 대상 행의 품목, `qty` |
| `pjt_no`, `unit_no`, `wbs_key` | 결함을 만든 작업지시의 것 | 행의 같은 칸 |
| `sec_grade`, `data_origin` | 정수(등급 1~4, 출처 1~3) | 01 `grade_level`, 1512의 순번 |

- **처리유형확정(정함, 7.12절)**: 처리유형(`disp_kind`)이 있고 세부 진행이 결정 중(`결정대기`·`동의대기`·`승인대기`)·초안이 아니면 1. 그래서 발행 통지의
  제안값은 0, 동의를 받아 `처리중`이 되는 통지부터 1, 재검사 불합격·처리유형 변경으로 `결정대기`로 돌아가면 다시 0이다(ERP는 1이고 처리중일 때만 재작업지시를 연다).
- 보내지 않는 것(7.15절): 부적합 초안(번호 없음), 세부 진행만 바뀐 것. 쌓는 때는 처리(`ncr_services`)가 정한다: 발행, ERP 상태가 바뀔 때
  (처리중·재검사대기·종결·재개, 재검사 불합격·처리유형 변경으로 결정대기), 발행 뒤 내용·불량유형·원인·대상·수량·LotNo를 고칠 때.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ifm.services import if_enqueue, if_next_seq
from ..md.models import MdDefectCause, MdDefectType, MdItem, MdProc
from ..qi.outbound import origin_level
from ..sy import services as _sy
from ..wo.models import WoWorkorder
from .common import DECIDING, nm
from .models import NcNcr, NcNcrTarget

IF_NO = "IF-MES-07"
IF_PATH = "ncrs"

__all__ = ["ncr_payload", "enqueue_ncr", "disp_confirmed", "IF_NO", "IF_PATH"]


def _iso(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return str(v)


def disp_confirmed(n: NcNcr, s: Session) -> bool:
    return bool(n.disp_kind) and nm(n.detail_step, s) not in (*DECIDING, "초안")


def _item_no(n: NcNcr, s: Session) -> str | None:
    """대상 Lot의 품번(Lot은 (품목, LotNo)가 키 — ERP가 정함). 대상 행에 품목이 있으면 그것, 없으면 결함을 만든 작업지시의 품목."""
    if not n.lot_no:
        return None
    t = s.scalars(select(NcNcrTarget).where(NcNcrTarget.ncr_seq == n.ncr_seq, NcNcrTarget.item_seq.is_not(None))
                  .order_by(NcNcrTarget.serl)).first()
    item_seq = t.item_seq if t is not None else None
    if item_seq is None:
        w = s.get(WoWorkorder, n.wo_seq)
        item_seq = w.item_seq if w else None
    it = s.get(MdItem, item_seq) if item_seq else None
    return it.item_no if it else None


def _qty(v) -> str | None:
    if v is None:
        return None
    d = Decimal(str(v)).normalize()
    return format(d, "f")


def ncr_payload(n: NcNcr, s: Session) -> dict:
    """부적합 갈래 본문(머리말 표). `seq_no`는 `if_enqueue`가 넣는다."""
    from ..qi.models import QiInsp

    w = s.get(WoWorkorder, n.wo_seq)
    p = s.get(MdProc, n.proc_seq)
    fi = s.get(QiInsp, n.found_insp_seq) if n.found_insp_seq else None
    dt = s.get(MdDefectType, n.defect_type_seq) if n.defect_type_seq else None
    dc = s.get(MdDefectCause, n.defect_cause_seq) if n.defect_cause_seq else None
    conf = disp_confirmed(n, s)
    return {
        "ncr_no": n.ncr_no, "issue_date": _iso(n.issue_date), "wo_no": w.erp_wo_no if w else None, "proc_cd": p.proc_cd if p else None,
        "found_insp_no": fi.insp_no if fi else None, "target_desc": n.target_text, "content": n.content,
        "defect_type_cd": dt.defect_type_cd if dt else None, "defect_cause_cd": dc.defect_cause_cd if dc else None,
        "disp_kind": nm(n.disp_kind or n.proposed_disp, s), "disp_confirmed": 1 if conf else 0,
        "repair_rev": f"R{int(n.repair_rev)}" if (conf and n.repair_rev is not None) else None,
        "status": nm(n.status, s), "closed_date": _iso(n.closed_date), "close_kind": nm(n.close_kind, s),
        "lot_no": n.lot_no, "item_no": _item_no(n, s), "qty": _qty(n.qty), "pjt_no": n.pjt_no, "unit_no": n.unit_no, "wbs_key": n.wbs_key,
        "sec_grade": _sy.grade_level(n.sec_grade, session=s) or None, "data_origin": origin_level(n.data_origin, s),
    }


def enqueue_ncr(n: NcNcr, s: Session) -> int | None:
    """IF-MES-07(부적합)을 쌓고 통지 순번을 `last_seq_no`에 남긴다. 반환 = 순번(번호가 없는 초안이면 None — 보내지 않는다)."""
    if not n.ncr_no or not n.status:
        return None
    s.flush()
    seq = if_next_seq(IF_NO, n.ncr_no, session=s)
    n.last_seq_no = seq
    if_enqueue(IF_NO, n.ncr_no, ncr_payload(n, s), "nc_ncr", n.ncr_seq, n.sec_grade, path=IF_PATH, seq_no=seq, session=s)
    s.flush()
    return seq
