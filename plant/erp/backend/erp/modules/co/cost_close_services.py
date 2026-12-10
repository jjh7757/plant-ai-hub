"""프로젝트제조원가마감 (ERP 06 5.15절, 7.11절, 6.22절 `co_close`, 4.3절 결산 실행 상태 `마감`).

- [마감]: 결산 실행이 `완료`이고 재무/원가 차이(재무/원가계정별금액비교조회의 차이금액)가 0일 때만(5.15절 ②). `co_close`를 마감으로, 결산 실행을 `마감`으로,
  예산 대비 실적의 그 달 행을 확정(`is_final = 1`)으로 다시 쓰고 IF-PMS-07 확정(Y)을 보낸다(5.15절 ④).
- [마감취소]: 05의 회계SuperUser 월마감 전에만(5.15절 ③). 05의 마감 상태 조회(`ac.services.get_close_status`)를 부르고, 읽지 못하면 막는다.
  뒤 달이 이미 마감됐으면 막는다(달 순서, 7.11절) [자체]. 결산 실행을 `완료`로 되돌리고 IF-PMS-07을 잠정(N)으로 다시 보낸다.
- 마감된 달에 막히는 것(5.15절 ①)은 각자 `co.services.is_cost_closed`로 본다: 결산처리·취소(`close_engine.assert_open`), 배부방법(`alloc_services`),
  호기배부기준, 결산 전표(05 `ensure_open`, 이 모듈의 `close_slip`), 02 프로젝트마감 취소, 04 수불마감 취소.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict

from . import check_services as chk
from .budget_actual_services import fill_closing, month_rows as ba_rows, projects_of
from .close_engine import acquire, check_month, get_run, pjt_kind, release, run_status, status_code
from .close_post import fs_diff_amount
from .models import CoClose


def _close_row(s: Session, acc: int, ym: str) -> CoClose | None:
    return s.get(CoClose, (acc, ym, pjt_kind(s)))


def month_rows(s: Session, acc: int, year: int) -> list[dict]:
    """5.15절 시트: 월마다 원가연월, 결산 실행 상태, 결산 후 데이터 체크 결과, 재무/원가 차이금액, 마감여부, 마감일시, 처리자."""
    out = []
    for m in range(1, 13):
        ym = f"{year:04d}{m:02d}"
        run = get_run(s, acc, ym)
        c = _close_row(s, acc, ym)
        st = run_status(s, run)
        check, diff = None, None
        if run is not None and st != "미실행":
            res = chk.run_checks(s, acc, ym, chk.POST)
            errs = sum(1 for r in res if r["result"] == "오류")
            warns = sum(1 for r in res if r["result"] == "경고")
            check = f"오류 {errs}건" + (f", 경고 {warns}건" if warns else "") if errs else (f"경고 {warns}건" if warns else "정상")
            diff = int(c.diff_amt or 0) if c is not None and c.is_closed else fs_diff_amount(s, acc, ym)
        out.append({"acc_unit_seq": acc, "yyyymm": ym, "run_status": st, "check_result": check, "diff_amt": diff,
                    "is_closed": bool(c and c.is_closed), "closed_at": c.closed_at if c and c.is_closed else None,
                    "closed_by": c.closed_by if c and c.is_closed else None})
    return out


def _send_month(s: Session, acc: int, ym: str) -> int:
    from .interfaces.pms_budget import emptied_projects, send

    acc_pjts = set(projects_of(s, acc))  # 행이 모두 없어진 프로젝트도 이 회계단위의 것만 본다
    targets = {r.pjt_seq for r in ba_rows(s, acc, ym)} | (emptied_projects(s, ym) & acc_pjts)
    return sum(1 for p in sorted(targets) if send(s, p, ym))


def close_month(s: Session, acc: int, ym: str, user_seq: int | None) -> dict:
    ym = check_month(ym)
    run = get_run(s, acc, ym)
    st = run_status(s, run)
    c = _close_row(s, acc, ym)
    if c is not None and c.is_closed:
        raise Conflict(f"{ym}은 이미 마감되었습니다.")
    if run is None or st != "완료":
        raise Conflict(f"{ym}의 결산 실행이 완료되지 않아 마감할 수 없습니다(지금: {st}). 결산 후 데이터 체크까지 오류 없이 끝내십시오.")
    acquire(s, run, user_seq)
    diff = fs_diff_amount(s, acc, ym)
    if diff:
        raise Conflict(f"{ym}의 재무/원가 차이가 0이 아니라 마감할 수 없습니다. 재무/원가계정별금액비교조회에서 차이를 보십시오.")
    if c is None:
        c = CoClose(acc_unit_seq=acc, yyyymm=ym, close_kind=run.close_kind)
        s.add(c)
    c.is_closed, c.closed_at, c.closed_by, c.diff_amt = True, clock.now(), user_seq, diff
    run.status, run.last_worker_seq = status_code(s, "마감"), user_seq
    s.flush()
    n = fill_closing(s, run, final=True)  # 7.9절: 그 달 확정값
    sent = _send_month(s, acc, ym)
    release(s, run)
    return {"message": f"{ym}을 마감했습니다. 예산 대비 실적 {n}행을 확정하고 PMS로 {sent}건을 보냈습니다.", "sent": sent}


def assert_super_open(s: Session, acc: int, ym: str) -> None:
    """05 회계SuperUser 월마감 전인가(5.15절 ③). 05의 마감 상태를 읽지 못하면 막는다(확인할 수 없으면 통과로 두지 않는다)."""
    from ..ac import services as ac

    try:
        st = ac.get_close_status(s, on_date=date(int(ym[:4]), int(ym[4:]), 1), acc_unit_seq=acc)
    except Exception as e:  # noqa: BLE001 — 어떤 이유든 읽지 못하면 막는다
        raise Conflict(f"05 회계 월마감 상태를 확인할 수 없어 마감취소를 할 수 없습니다: {getattr(e, 'message', e)}") from e
    if st is None or st.super_closed:
        raise Conflict(f"{ym[:4]}년 {ym[4:]}월은 05 회계SuperUser 월마감이 끝나 프로젝트 제조원가마감을 취소할 수 없습니다.")


def reopen_month(s: Session, acc: int, ym: str, user_seq: int | None) -> dict:
    ym = check_month(ym)
    c = _close_row(s, acc, ym)
    if c is None or not c.is_closed:
        raise Conflict(f"{ym}은 마감되지 않았습니다.")
    later = s.scalar(select(func.min(CoClose.yyyymm)).where(CoClose.acc_unit_seq == acc, CoClose.close_kind == c.close_kind, CoClose.yyyymm > ym,
                                                            CoClose.is_closed.is_(True)))
    if later:
        raise Conflict(f"뒤 달({later})이 마감되어 있습니다. 뒤 달부터 마감취소하십시오.")
    assert_super_open(s, acc, ym)
    run = get_run(s, acc, ym)
    c.is_closed, c.closed_at, c.closed_by, c.diff_amt = False, None, None, None
    n = sent = 0
    if run is not None:
        acquire(s, run, user_seq)
        run.status, run.last_worker_seq = status_code(s, "완료"), user_seq
        s.flush()
        n = fill_closing(s, run, final=False)  # 5.15절 ④: 잠정으로 되돌려 다시 보낸다
        sent = _send_month(s, acc, ym)
        release(s, run)
    s.flush()
    return {"message": f"{ym}의 마감을 취소했습니다. 예산 대비 실적 {n}행을 잠정으로 되돌리고 PMS로 {sent}건을 보냈습니다.", "sent": sent}
