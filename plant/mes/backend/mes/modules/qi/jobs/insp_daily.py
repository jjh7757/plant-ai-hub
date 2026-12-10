"""`QI.DAILY`의 검사 기록 단계(정함, MES 05 7.18절의 단계 등록형 — `jobs/daily.py` 머리말).

| order | 단계 | 하는 일 |
|---|---|---|
| 55 | 미확정 검사 기록 | 검사일이 기준일보다 앞인데 아직 `작성`·`정정중`인 검사 기록을 센다(ERP로 가지 않은 기록). 실행 기록의 상세에 검사번호를 남긴다. 표시만 한다 |

7.19절의 일일 알림 표에는 검사 기록 몫의 규칙이 없다(`QI-REJECT`·`QI-WITNESS-RECHECK`·`QI-TRV-REOPEN`은 즉시 알림이고 확정·정정 처리가 넣는다).
그래서 추출 처리(`@nt_extractor`)는 더하지 않는다.
"""

from __future__ import annotations

from sqlalchemy import select

from ...sy.job_services import JobContext
from ..common import cd
from ..models import QiInsp
from .daily import register_daily_step


def stale_records(base, s) -> list[QiInsp]:
    return list(s.scalars(select(QiInsp).where(QiInsp.status.in_([cd("5509", "작성", s), cd("5509", "정정중", s)]), QiInsp.insp_date < base)
                          .order_by(QiInsp.insp_date, QiInsp.insp_no)))


def step_stale(ctx: JobContext) -> dict:
    rows = stale_records(ctx.base_date, ctx.session)
    return {"processed": len(rows), "warnings": len(rows),
            "detail": ("미확정 검사 기록 " + ", ".join(i.insp_no for i in rows[:20]) + (f" 외 {len(rows) - 20}" if len(rows) > 20 else "")) if rows else ""}


register_daily_step(55, "미확정 검사 기록", step_stale)
