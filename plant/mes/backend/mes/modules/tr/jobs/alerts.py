"""06 추적의 일일 알림 대상 추출(MES 06 7.19절): `TR-INDEX-DIFF`, `TR-CASE-OPEN`. 06:30 `NT.DAILY`가 부른다.

추출 처리의 모양은 01 `@nt_extractor`: `(기준일) → [(수신자, 대상, 줄 틀 값, dedup_key, 중요도, merge_key)]`.
`TR-INDEX-LAG`는 즉시 알림이라 추출 처리가 없고 `TR.INDEX.SYNC`가 넣는다(`index_services.lag_alert`).
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select

from plant_common.db import current_session

from ...nt.services import nt_extractor
from ...sy import services as _sy
from ..models import TrCase, TrCaseItem, TrDiff


@nt_extractor("TR-INDEX-DIFF")
def tr_ext_diff(base_date: date) -> list[tuple]:
    """열린 색인 차이가 `tr.diff_alert_min` 이상이면 시스템관리자·품질책임자에게 하루 한 건(dedup_key = 기준일)."""
    s = current_session()
    open_cd = _sy.code("6506", "열림", session=s)
    rows = list(s.scalars(select(TrDiff).where(TrDiff.status == open_cd)))
    if len(rows) < max(1, _sy.env_int("tr.diff_alert_min", 1, session=s)):
        return []
    users = list(dict.fromkeys(_sy.group_members("SYSADMIN", session=s) + _sy.group_members("QAMGR", session=s)))
    if not users:
        return []
    units = sorted({r.unit_no for r in rows if r.unit_no})
    params = {"n": len(rows), "units": ", ".join(units[:5]) + (f" 외 {len(units) - 5}" if len(units) > 5 else "")}
    return [([("U", u) for u in users], None, params, base_date.isoformat(), None, None)]


@nt_extractor("TR-CASE-OPEN")
def tr_ext_case_open(base_date: date) -> list[tuple]:
    """`조사중`이고 영향 범위를 저장한 지 3일이 지난 조사 중 조치가 `미정`인 행이 남은 것. 담당자·품질책임자. 7일 이상이면 중요도 `높음`."""
    s = current_session()
    ing = _sy.code("6508", "조사중", session=s)
    undecided = _sy.code("6509", "미정", session=s)
    cutoff = datetime.combine(base_date - timedelta(days=3), time(23, 59, 59))
    out: list[tuple] = []
    for c in s.scalars(select(TrCase).where(TrCase.status == ing, TrCase.saved_at.is_not(None), TrCase.saved_at <= cutoff).order_by(TrCase.case_seq)):
        n = int(s.scalar(select(func.count()).select_from(TrCaseItem).where(TrCaseItem.case_seq == c.case_seq, TrCaseItem.action == undecided)) or 0)
        if n == 0:
            continue
        users = []
        owner = _sy.user_of_worker(c.owner_worker_seq, session=s)
        if owner:
            users.append(owner)
        users += [u for u in _sy.group_members("QAMGR", c.plant_seq, session=s) if u not in users]
        if not users:
            continue
        days = (base_date - c.saved_at.date()).days
        out.append(([("U", u) for u in users], {"plant_seq": c.plant_seq, "ref_table": "tr_case", "ref_seq": c.case_seq, "sec_grade": c.sec_grade},
                    {"case_no": c.case_no, "trigger": _sy.code_name(c.trigger, session=s), "n": n, "days": days}, c.case_no,
                    "높음" if days >= 7 else None, None))
    return out
