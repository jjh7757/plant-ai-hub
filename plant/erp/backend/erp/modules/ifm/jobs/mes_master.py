"""기준정보 동기화(MES) 예약 작업 `IF-MES-01.DAILY` (매일 02:20, ERP 01 9.1·9.4절, 04 9.1절, 연동 계약 IF-MES-01).

- 지난 성공 실행 뒤에 바뀐 행만 쌓는다(차분). 지난 성공 실행이 없거나 `params.full`이면 모두 쌓는다([전체재전송]).
- 01 몫: 사업단위·부서·사원(`hr/org_sync.py`의 `push_*`에 `targets=(MES,)`. 대상 거르기와 외부직원 소속업체 거래처도 거기서 한다),
  거래처·품목·창고(`da/services.py`의 대상 판정과 본문), 코드(9.4절의 대상 대분류).
- 04 몫: 생산(`pd.interfaces.master.enqueue_all`)과 품질(`qc.interfaces.master.enqueue_all`) 묶음. 04가 정한 차분 규칙을 그대로 쓴다.
- 묶음 순서(부모 먼저)는 송신 쪽이 `ifm/interfaces/master.py`의 `ORDER`로 지킨다. 같은 키의 아직 보내지 않은 옛 건은 취소된다(7.10절).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.integration.outbox import enqueue
from plant_common.jobs import JobContext, JobResult, job

from ...da.models import DaCust, DaCustKind, DaItem, DaWh
from ...da.services import is_mes_target_cust, is_mes_target_wh, mes_cust_row, mes_item_row, mes_wh_row
from ...hr import org_sync as osync
from ...hr.jobs.org_sync import collect_changed, last_success_start
from ...sy.models import SyMajorCode, SyMinorCode

MES = osync.MES

# 9.4절 코드 묶음의 대상 대분류: MES 01 3.2절 표 + 6011·6012·6031, 거래처 행을 풀기 위한 1101
MES_CODE_MAJORS = ("1101", "1102", "1104", "1105", "1107", "1111", "1114", "2001", "2002", "2003", "2006",
                   "6010", "6011", "6012", "6031", "6032", "6033", "6034", "6035", "6036")


def _newer(obj, since: datetime | None) -> bool:
    return since is None or (obj.updated_at is not None and obj.updated_at > since)


def _enqueue(s: Session, bundle: str, key: str, row: dict, src: tuple[str, int], batch: str, sec_grade=None) -> None:
    enqueue(MES, f"{bundle}:{key}", {"bundle": bundle, "batch_kind": batch, "rows": [row]}, src=src,
            sec_grade=sec_grade, session=s)


def code_row(s: Session, m: SyMajorCode) -> dict:
    """코드 묶음 행 하나 = 대분류 하나와 그 소분류 전부(MES 01 7.8절: 연동 키는 대분류코드)."""
    minors = s.scalars(select(SyMinorCode).where(SyMinorCode.major_cd == m.major_cd)
                       .order_by(SyMinorCode.sort_order, SyMinorCode.minor_cd)).all()
    changed = max([x.updated_at for x in [m, *minors] if x.updated_at is not None], default=None)
    return {"major_cd": m.major_cd, "major_name": m.major_name,
            "minors": [{"code": x.minor_cd, "name": x.minor_name, "sort_order": x.sort_order,
                        "use_yn": bool(x.use_yn)} for x in minors],
            "changed_at": changed.isoformat() if changed else None}


def push_master_01(s: Session, since: datetime | None, batch: str) -> int:
    """01 몫의 묶음을 쌓는다. 쌓은 건수."""
    n = 0
    bus, depts, emps = collect_changed(s, since)
    for b in bus:
        n += osync.push_biz_unit(s, b, targets=(MES,), batch=batch)
    for d in depts:
        n += osync.push_dept(s, d, targets=(MES,), batch=batch)
    for e in emps:
        n += osync.push_emp(s, e, targets=(MES,), batch=batch)  # 외부직원의 소속업체 거래처도 쌓는다
    for c in s.scalars(select(DaCust).order_by(DaCust.cust_cd)):
        kinds = s.scalars(select(DaCustKind).where(DaCustKind.cust_seq == c.cust_seq)).all()
        if (_newer(c, since) or any(_newer(k, since) for k in kinds)) and is_mes_target_cust(s, c):
            _enqueue(s, "customers", c.cust_cd, mes_cust_row(s, c), ("da_cust", c.cust_seq), batch)
            n += 1
    for it in s.scalars(select(DaItem).order_by(DaItem.item_no)):
        if _newer(it, since):  # 품목은 상태·등급과 무관하게 모두(9.4절)
            _enqueue(s, "items", it.item_no, mes_item_row(s, it), ("da_item", it.item_seq), batch, sec_grade=it.sec_grade)
            n += 1
    for w in s.scalars(select(DaWh).order_by(DaWh.wh_cd)):
        if _newer(w, since) and is_mes_target_wh(s, w):
            _enqueue(s, "warehouses", w.wh_cd, mes_wh_row(s, w), ("da_wh", w.wh_seq), batch)
            n += 1
    for m in s.scalars(select(SyMajorCode).where(SyMajorCode.major_cd.in_(MES_CODE_MAJORS)).order_by(SyMajorCode.major_cd)):
        minors = s.scalars(select(SyMinorCode).where(SyMinorCode.major_cd == m.major_cd)).all()
        if _newer(m, since) or any(_newer(x, since) for x in minors):
            _enqueue(s, "codes", m.major_cd, code_row(s, m), ("sy_major_code", None), batch)
            n += 1
    return n


@job("IF-MES-01.DAILY")
def mes_daily(ctx: JobContext) -> JobResult:
    from ...pd.interfaces import master as pd_master
    from ...qc.interfaces import master as qc_master

    s = ctx.session
    full = bool(ctx.params.get("full"))
    since = None if full else last_success_start(s, ctx)
    batch = "전체" if since is None else "매일"
    n = push_master_01(s, since, batch)
    n += pd_master.enqueue_all(s, since)
    n += qc_master.enqueue_all(s, since)
    return JobResult(processed=n)
