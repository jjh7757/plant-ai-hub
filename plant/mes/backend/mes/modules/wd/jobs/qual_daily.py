"""`WD.QUAL.DAILY` 용접사 자격 판정 (매일 05:10, 선행 `SY.MD.CHECK`, MES 04 7.16절)과 일일 알림 대상 추출(7.17절).

1. WPS 개정 시행(`wps_effective_due`, 7.1절). 2. 상태 `사용`인 용접사의 WPQ가 있는 프로세스 전부를 3. 다시 판정해 바뀐 것을 `wd_qual_state`·`wd_qual_hist`
(판정변경, `SYSTEM`, `job_run_seq`)에 남긴다. 4. 알림은 여기서 넣지 않는다 — 06:30 `NT.DAILY`가 아래 추출 처리로 뽑는다.
5. 용접사마다 저장점(`begin_nested`)을 두고 오류는 실행 기록에 남기고 다음으로 간다.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta

from sqlalchemy import select

from plant_common.db import current_session

from ...md.models import MdCrewMember, MdWorker
from ...md.services import crew_leader
from ...nt.services import nt_extractor
from ...sy.job_services import JobContext, JobResult, job
from ...sy.services import code, env_int, group_members, system_user
from ..models import WdQualHist, WdQualState, WdWelder, WdWpq
from ..qual_services import qual_refresh
from ..wps_services import wps_effective_due

log = logging.getLogger("mes.wd")


@job("WD.QUAL.DAILY", prereq=["SY.MD.CHECK"])
def wd_qual_daily(ctx: JobContext) -> JobResult:
    s = ctx.session
    try:
        with s.begin_nested():
            wps_changed = len(wps_effective_due(ctx.base_date, session=s))
    except Exception as e:  # noqa: BLE001 — WPS 시행 실패가 자격 판정을 막지 않는다
        wps_changed = 0
        log.warning("WPS 시행 실패", exc_info=True)
        wps_err = f"{type(e).__name__}: {e}"
    else:
        wps_err = None
    try:
        sysu = system_user("SYSTEM", session=s)
    except LookupError:
        sysu = None
    active = code("4517", "사용", session=s)
    judged = to_soon = to_expired = recovered = errors = 0
    errs: list[str] = []
    for w in list(s.scalars(select(WdWelder).where(WdWelder.status == active).order_by(WdWelder.welder_seq))):
        procs = sorted(set(s.scalars(select(WdWpq.process).where(WdWpq.welder_seq == w.welder_seq))))
        for p in procs:
            try:
                with s.begin_nested():
                    r = qual_refresh(w.welder_seq, p, by_user=sysu, job_run_seq=ctx.run_seq, today=ctx.base_date, session=s)
            except Exception as e:  # noqa: BLE001
                errors += 1
                errs.append(f"{w.stamp_no} {p}: {type(e).__name__}: {e}")
                log.warning("WD.QUAL.DAILY 판정 실패 %s", w.stamp_no, exc_info=True)
                continue
            judged += 1
            if r["changed"] and r["from_state"] is not None:
                to_soon += r["state"] == "만료임박"
                to_expired += r["state"] == "만료"
                recovered += r["state"] == "유효" and r["from_state"] in ("만료", "만료임박")
    changed = to_soon + to_expired + recovered
    detail = f"WPS 시행 {wps_changed}건, 판정 {judged}건, 바뀜 {changed}건(만료임박 {to_soon}, 만료 {to_expired}, 회복 {recovered}), 오류 {errors}건"
    if wps_err:
        detail += f" / WPS 시행 오류 {wps_err}"
    if errs:
        detail += " / " + "; ".join(errs[:5])
    return JobResult(processed=judged, warnings=to_soon + to_expired, errors=errors, detail=detail[:2000])


# ================================================================ 일일 알림의 대상 추출 (7.17절)


def _recipients(s, wk: MdWorker, *, groups: tuple[str, ...]) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    for g in groups:
        out += [("U", u) for u in group_members(g, wk.plant_seq, session=s)]
    return out


def _crew_side(s, wk: MdWorker, base: date, *, leader: bool = True) -> list[tuple[str, int]]:
    """그 용접사 주 작업반의 반장(계정이 있으면)과 작업반(POP 띠)."""
    m = s.scalars(select(MdCrewMember).where(MdCrewMember.worker_seq == wk.worker_seq, MdCrewMember.is_primary == True,  # noqa: E712
                                             MdCrewMember.from_date <= base).order_by(MdCrewMember.from_date.desc())).first()
    if m is None or (m.to_date is not None and m.to_date < base):
        return []
    out: list[tuple[str, int]] = []
    ld = crew_leader(m.crew_seq, session=s) if leader else None
    if ld and ld.get("user_seq"):
        out.append(("U", ld["user_seq"]))
    out.append(("C", m.crew_seq))
    return out


def _hist_rows(s, base: date, to_state: str):
    lo, hi = datetime.combine(base, time.min), datetime.combine(base + timedelta(days=1), time.min)
    return list(s.scalars(select(WdQualHist).where(
        WdQualHist.event == code("4516", "판정변경", session=s), WdQualHist.to_state == code("4503", to_state, session=s),
        WdQualHist.job_run_seq.is_not(None), WdQualHist.at >= lo, WdQualHist.at < hi).order_by(WdQualHist.hist_seq)))


def _line(s, st: WdQualState, w: WdWelder, wk: MdWorker, base: date, groups: tuple[str, ...], dedup: str):
    from ...sy.services import code_name

    days = (st.expire_date - base).days if st.expire_date else None
    return (_recipients(s, wk, groups=groups) + _crew_side(s, wk, base),
            {"plant_seq": wk.plant_seq, "ref_table": "wd_welder", "ref_seq": w.welder_seq},
            {"stamp": w.stamp_no, "worker_name": wk.worker_name, "process": code_name(st.process, session=s),
             "expire_date": st.expire_date, "days": days}, dedup, None, None)


@nt_extractor("WD-QUAL-SOON")
def wd_ext_qual_soon(base_date: date) -> list[tuple]:
    """그날 `WD.QUAL.DAILY`에서 `만료임박`이 된 행 + 만료일 − 기준일 = `wd.qual_remind_days`인 `만료임박` 행. dedup = 용접사 + 프로세스 + 만료일 + 남은 일수 구간."""
    s = current_session()
    remind = env_int("wd.qual_remind_days", 7, session=s)
    soon = code("4503", "만료임박", session=s)
    seen: set[tuple[int, str]] = set()
    rows: list[tuple[WdQualState, str]] = []
    for h in _hist_rows(s, base_date, "만료임박"):
        st = s.get(WdQualState, (h.welder_seq, h.process))
        if st is not None and st.qual_state == soon and (st.welder_seq, st.process) not in seen:
            seen.add((st.welder_seq, st.process))
            rows.append((st, "new"))
    for st in s.scalars(select(WdQualState).where(WdQualState.qual_state == soon)):
        if st.expire_date and (st.expire_date - base_date).days == remind and (st.welder_seq, st.process) not in seen:
            seen.add((st.welder_seq, st.process))
            rows.append((st, f"d{remind}"))
    out = []
    for st, band in rows:
        w = s.get(WdWelder, st.welder_seq)
        wk = s.get(MdWorker, w.worker_seq) if w else None
        if wk is None:
            continue
        out.append(_line(s, st, w, wk, base_date, ("WELDENG",), f"{w.welder_seq}:{st.process}:{st.expire_date}:{band}"))
    return out


@nt_extractor("WD-QUAL-EXPIRED")
def wd_ext_qual_expired(base_date: date) -> list[tuple]:
    """그날 `만료`가 된 행. dedup = 용접사 + 프로세스 + 만료일."""
    s = current_session()
    expired = code("4503", "만료", session=s)
    out, seen = [], set()
    for h in _hist_rows(s, base_date, "만료"):
        st = s.get(WdQualState, (h.welder_seq, h.process))
        if st is None or st.qual_state != expired or (st.welder_seq, st.process) in seen:
            continue
        seen.add((st.welder_seq, st.process))
        w = s.get(WdWelder, st.welder_seq)
        wk = s.get(MdWorker, w.worker_seq) if w else None
        if wk is None:
            continue
        out.append(_line(s, st, w, wk, base_date, ("WELDENG", "PRODCTL"), f"{w.welder_seq}:{st.process}:{st.expire_date}"))
    return out
