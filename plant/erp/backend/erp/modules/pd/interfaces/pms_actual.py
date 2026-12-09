"""IF-PMS-06 제작 실적 송신 (ERP 04 7.12절, 연동 계약 4.2절, PMS 03 7.12절·9.1절).

계기: 프로젝트 작업지시의 실적이 저장(수신)되거나 작업지시가 완료·완료 되돌림으로 바뀌고 작업지시에 WBS(작업 키)가 있을 때.
보내는 주소는 PMS 03 9.1절의 `POST /if/v1/pms/actuals`다.

본문 키는 PMS 03의 `wk_erp_actual`(6.3절) 칸 이름을 따랐다(PMS 설계서가 본문 모양을 따로 적지 않았다). 한 통지 = 프로젝트 하나의 작업(WBS) 하나:

```
{"erp_pjt_no": "HRS-…", "sec_grade": 2, "data_origin": 1,
 "rows": [{"task_key": "<WBS 키>", "notice_no": 3, "act_from": "2027-01-05", "act_to": null,
           "rate_raw": "0.4", "wo_done": 2, "wo_total": 5, "wo_rework": 1, "last_result_at": "2027-01-08T15:12:00"}]}
```

- `rate_raw` = 그 작업에 걸린 작업지시 중 `완료`인 수 ÷ 전체 수(재작업 작업지시는 분자·분모에서 뺀다). 0~1 소수 문자열이다(PMS가 ×100해 정수로 내린다).
- `act_from` = 그 작업의 실적 가운데 가장 이른 작업일, `act_to` = 재작업 아닌 작업지시가 모두 완료일 때 가장 늦은 작업일(아니면 null).
  `last_result_at` = 가장 늦은 수신(없으면 수정) 시각.
- `sec_grade`·`data_origin`은 작업지시의 등급·출처(정수, 구현 공통 지시 4절 7항).
- 연동 키 = 프로젝트번호 + 작업 키 + 통지 순번(`{프로젝트번호}|{작업 키}|{순번}`). 통지 순번은 그 (프로젝트, 작업 키)의 지금까지 쌓은 통지 수 + 1이다.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.codes import code
from plant_common.integration.outbox import enqueue, outbound

from ...ifm.models import IfOutbox
from ...pj import services as pj
from ..models import PdWorkorder, PdWorkResult

IF_NO = "IF-PMS-06"
PATH = "/if/v1/pms/actuals"
outbound(IF_NO, path=PATH)


def if_key(pjt_no: str, task_key: str, notice_no: int) -> str:
    return f"{pjt_no}|{task_key}|{notice_no}"


def next_notice_no(s: Session, pjt_no: str, task_key: str) -> int:
    n = s.scalar(select(func.count()).select_from(IfOutbox).where(
        IfOutbox.if_no == IF_NO, IfOutbox.if_key.like(f"{pjt_no}|{task_key}|%")))
    return int(n or 0) + 1


def _iso(d) -> str | None:
    return d.isoformat() if d else None


def build_row(s: Session, wo: PdWorkorder, notice_no: int) -> dict:
    """WBS(작업) 하나의 지금 값. `wo`는 그 작업에 걸린 작업지시 가운데 하나."""
    rework = code("6011", "재작업", session=s)
    done_cd = code("6012", "완료", session=s)
    wos = list(s.scalars(select(PdWorkorder).where(PdWorkorder.pjt_seq == wo.pjt_seq, PdWorkorder.wbs_key == wo.wbs_key)))
    normal = [w for w in wos if w.work_kind != rework]
    total, done = len(normal), sum(1 for w in normal if w.status == done_cd)
    results = list(s.scalars(select(PdWorkResult).where(
        PdWorkResult.wo_seq.in_([w.wo_seq for w in wos] or [-1]), PdWorkResult.is_canceled == False)))  # noqa: E712
    act_from = min((r.work_date for r in results), default=None)
    act_to = max((r.work_date for r in results), default=None) if total and done == total else None
    last = max(((r.mes_recv_at or r.updated_at) for r in results if (r.mes_recv_at or r.updated_at)), default=None)
    rate = (Decimal(done) / Decimal(total)).quantize(Decimal("0.0001")) if total else Decimal(0)
    return {"task_key": wo.wbs_key, "notice_no": notice_no, "act_from": _iso(act_from), "act_to": _iso(act_to),
            "rate_raw": format(rate.normalize(), "f"), "wo_done": done, "wo_total": total,
            "wo_rework": len(wos) - total, "last_result_at": last.replace(microsecond=0).isoformat() if last else None}


def enqueue_actual(s: Session, wo: PdWorkorder) -> dict | None:
    """작업지시에 프로젝트와 WBS가 있으면 IF-PMS-06을 대기열에 쌓는다(저장 처리와 같은 트랜잭션). 쌓은 본문, 안 쌓았으면 `None`."""
    if not wo.pjt_seq or not wo.wbs_key:
        return None
    pjt_no = pj.pjt_no_of(s, wo.pjt_seq)
    if not pjt_no:
        return None
    s.flush()  # 방금 바뀐 작업지시·실적 값을 읽도록
    notice = next_notice_no(s, pjt_no, wo.wbs_key)
    payload = {"erp_pjt_no": pjt_no, "sec_grade": wo.sec_grade, "data_origin": wo.data_origin,
               "rows": [build_row(s, wo, notice)]}
    enqueue(IF_NO, if_key(pjt_no, wo.wbs_key, notice), payload, src=("pd_workorder", wo.wo_seq), sec_grade=wo.sec_grade, session=s)
    return payload
