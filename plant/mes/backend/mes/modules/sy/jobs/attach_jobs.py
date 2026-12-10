"""첨부 예약 작업 (MES 01 4.8절, 7.11절).

- `SY.ATTACH.FETCH`(간격 1분): ERP 사본(IF-MES-09 파일 목록)을 받아 크기·해시를 대조한다(`attach_fetch_pending`).
  이번에 실패로 끝난 파일이 있으면 `IF-FAILED` 알림을 낸다(대기열 건이 없어 `notify_if_failed` 대신 같은 규칙·수신자로 직접).
- `SY.ATTACH.PURGE`(매월 1일 03:30): 삭제 표시된 파일 중 묶음의 보존 기한(`retain_until`)이 지난 것의 실제 파일을 지운다
  (7.11절 "삭제"·"보존", 6.5절). 행은 열람 기록과 이어지므로 남긴다(저장소 파일만 지운다). 이미 지운 파일은 세지 않는다.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select

from plant_common.system import cfg

from ..attach_services import attach_fetch_pending
from ..job_services import JobContext, JobResult, job
from ..models import SyAttachFile, SyAttachGroup
from ..services import group_members


@job("SY.ATTACH.FETCH")
def attach_fetch(ctx: JobContext) -> JobResult:
    r = attach_fetch_pending(now=ctx.now, session=ctx.session)
    detail = f"완료 {r['done']}, 실패 {r['failed']}, 재시도 {r['retry']}, 대기 {r['waiting']}"
    if r["failed"]:
        _notify_failed(ctx, r["failed"])
    return JobResult(processed=r["done"], errors=r["failed"], detail=detail)


def _notify_failed(ctx: JobContext, n: int) -> None:
    """`IF-FAILED`(7.12절): 파일 대조 실패. 알림 엔진이 없거나 실패해도 작업 결과는 그대로다."""
    import logging

    from ...ifm.services import if_failed_groups

    try:
        from ...nt.services import nt_put

        users = list(dict.fromkeys(u for g in if_failed_groups("IF-MES-09") for u in group_members(g, session=ctx.session)))
        nt_put("IF-FAILED", [("U", u) for u in users], {"ref_table": "sy_attach_file"},
               {"if_no": "IF-MES-09", "if_key": "ERP 파일", "reason": f"ERP 파일 {n}건 가져오기 실패(크기·해시 불일치 또는 재시도 끝)"},
               f"IF-FAILED:ATTACH:{ctx.run_seq}", session=ctx.session)
    except Exception:  # noqa: BLE001
        logging.getLogger("mes.jobs").warning("IF-FAILED 알림(첨부 가져오기)을 넣지 못했습니다", exc_info=True)


@job("SY.ATTACH.PURGE")
def attach_purge(ctx: JobContext) -> JobResult:
    s = ctx.session
    today = ctx.base_date
    q = (select(SyAttachFile).join(SyAttachGroup, SyAttachGroup.attach_group_seq == SyAttachFile.attach_group_seq)
         .where(SyAttachFile.is_deleted == True, SyAttachGroup.retain_until < today))  # noqa: E712
    root = Path(cfg().attach_dir) if cfg().attach_dir else None
    n = 0
    for f in s.scalars(q):
        if root is None or not f.storage_key:
            continue
        p = root / f.storage_key
        if p.is_file():
            p.unlink()
            n += 1
    return JobResult(processed=n, detail=f"보존 기한이 지난 삭제 파일 {n}개 지움")
