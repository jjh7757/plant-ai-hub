"""04 용접재료의 일일 알림 대상 추출 처리 (MES 04 7.17절 표 `WD-CONS-UNRETURNED`). 01 `NT.DAILY`(06:30)가 부른다.

| 규칙 | 대상 | 수신자 | dedup_key |
|---|---|---|---|
| `WD-CONS-UNRETURNED` | 불출 시각이 기준일 0시 이전(어제 이전)이고 `사용중`·`한도초과`인 불출 | 그 작업반의 반장(계정이 있는 반장) | 불출 키 |

`wd_ext_cons_unreturned(기준일) → [(수신자, 대상, 값, dedup_key, 중요도, merge_key)]`. 설정 `wd.cons_return_at_shift_end`(조업 끝 미반납 알림)가
꺼져 있으면 아무것도 뽑지 않는다. 줄 틀의 `{n}`은 그 작업반의 미반납 불출 수다(불출마다 한 줄이지만 같은 작업반 줄은 `merge_key`로 묶인다).
"""

from __future__ import annotations

from datetime import datetime, time

from sqlalchemy import select

from plant_common.db import current_session

from ...md.models import MdCrew
from ...nt.services import nt_extractor
from ...sy.services import code, env_bool
from ...md.services import crew_leader
from ..models import WdConsIssue


@nt_extractor("WD-CONS-UNRETURNED")
def wd_ext_cons_unreturned(base_date):
    s = current_session()
    if not env_bool("wd.cons_return_at_shift_end", True, session=s):
        return []
    cutoff = datetime.combine(base_date, time.min)
    open_codes = [code("4512", n, session=s) for n in ("사용중", "한도초과")]
    issues = list(s.scalars(select(WdConsIssue).where(WdConsIssue.status.in_(open_codes), WdConsIssue.issued_at < cutoff)
                            .order_by(WdConsIssue.issue_seq)))
    by_crew: dict[int, list[WdConsIssue]] = {}
    for i in issues:
        by_crew.setdefault(i.crew_seq, []).append(i)
    out = []
    for crew_seq, rows in by_crew.items():
        leader = crew_leader(crew_seq, session=s)
        if not leader or not leader.get("user_seq"):
            continue
        crew = s.get(MdCrew, crew_seq)
        for i in rows:
            out.append(([("U", leader["user_seq"])],
                        {"plant_seq": i.plant_seq, "ref_table": "wd_cons_issue", "ref_seq": i.issue_seq, "sec_grade": "사내"},
                        {"crew": crew.crew_name if crew else str(crew_seq), "n": len(rows)},
                        f"issue:{i.issue_seq}", None, f"CONS-UNRETURNED:{crew_seq}"))
    return out
