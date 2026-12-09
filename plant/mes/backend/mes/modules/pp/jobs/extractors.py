"""03 POP 실적(pp)의 일일 알림 대상 추출 처리 (MES 03 4.8·7.10·7.20절). 01 `NT.DAILY`(06:30)가 부른다.

| 규칙 | 대상 | 수신자 | dedup_key |
|---|---|---|---|
| `PP-UNCONFIRMED` | 기준일 이전 근무일의 `종료` 실적 중 반장 확인이 없는 것이 있는 작업반(작업반 + 근무일마다 한 줄) | 그 작업반의 반장(관리 화면 계정) | `{작업반코드}:{근무일}` |

기준일 31일 전까지만 본다(정함: 오래된 미확인이 매일 수십 줄 쌓이지 않게. 03-03의 조회는 기간 제한이 없다).
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import timedelta

from sqlalchemy import select

from plant_common.db import current_session

from ...md.models import MdCrew
from ...nt.services import nt_extractor
from ...sy.services import code, user_of_worker
from ..models import PpResult

LOOKBACK_DAYS = 31


@nt_extractor("PP-UNCONFIRMED")
def pp_ext_unconfirmed(base_date):
    s = current_session()
    done = code("3501", "종료", session=s)
    q = (select(PpResult).where(PpResult.status == done, PpResult.confirmed_at.is_(None), PpResult.work_date < base_date,
                                PpResult.work_date >= base_date - timedelta(days=LOOKBACK_DAYS))
         .order_by(PpResult.crew_seq, PpResult.work_date, PpResult.result_seq))
    groups: OrderedDict[tuple[int, object], list[PpResult]] = OrderedDict()
    for r in s.scalars(q):
        groups.setdefault((r.crew_seq, r.work_date), []).append(r)
    out = []
    for (crew_seq, wd), rows in groups.items():
        crew = s.get(MdCrew, crew_seq)
        if crew is None or not crew.leader_worker_seq:
            continue
        u = user_of_worker(crew.leader_worker_seq, session=s)
        if not u:
            continue
        out.append(([("U", u)], {"plant_seq": crew.plant_seq, "ref_table": "md_crew", "ref_seq": crew.crew_seq, "sec_grade": None},
                    {"crew": crew.crew_cd, "work_date": wd.isoformat(), "n": len(rows)}, f"{crew.crew_cd}:{wd.isoformat()}", None, None))
    return out
