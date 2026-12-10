"""`FM-SEAL-USE` 일일 알림의 대상 추출 (그룹웨어 02 7.10절 "요약", 7.12절, 9.4절 `@nt_extractor`).

`NT.DAILY`가 기준일에 부르면 **기준일 전날**의 직인 사용·거부 기록 한 줄마다 결재관리자에게 한 장씩 메일(일일)로 보낸다.
같은 문서의 다른 알림과 한 카드로 합치도록 합치기 키는 `DOC:{결재 문서 ID}`다(01 7.12절 "합치기").
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.db import current_session

from ...nt.services import nt_extractor
from ...og.services import emp_label, emp_of_user
from ..models import FmSealUseLog
from ...al.util import admin_recipients


@nt_extractor("FM-SEAL-USE")
def fm_seal_use_targets(base_date: date) -> list[tuple]:
    s = current_session()
    admins = admin_recipients(s)
    if not admins:
        return []
    day = base_date - timedelta(days=1)
    start, end = datetime.combine(day, time.min), datetime.combine(base_date, time.min)
    out = []
    q = select(FmSealUseLog).where(FmSealUseLog.used_at >= start, FmSealUseLog.used_at < end).order_by(FmSealUseLog.use_seq)
    for r in s.scalars(q):
        emp = emp_of_user(r.user_seq, session=s)
        who = emp_label(emp, "dept", session=s) if emp else str(r.user_seq)
        out.append((admins, {"ref_table": "fm_seal_use_log", "ref_seq": r.use_seq},
                    {"use_no": r.use_no or "-", "doc_id": r.doc_id, "user_label": who, "result": code_name(r.result, session=s)},
                    str(r.use_seq), None, f"DOC:{r.doc_id}"))
    return out
