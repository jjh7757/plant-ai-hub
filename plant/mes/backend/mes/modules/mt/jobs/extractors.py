"""03 자재(mt)의 일일 알림 대상 추출 처리 (MES 03 4.8·7.20절). 01 `NT.DAILY`(06:30)가 부른다.

| 규칙 | 대상 | 수신자 | dedup_key |
|---|---|---|---|
| `MT-RECV-WAIT` | 수령대기이고 첫 수신 뒤 `mt.recv_wait_hours`(24시간)가 지난 출고 통지 | 그 공장의 생산관리(`PRODCTL`) | 출고번호 + 행 |

`mt_ext_recv_wait(기준일) → [(수신자, 대상, 값, dedup_key, 중요도, merge_key)]`. 기준일이 오늘이면 지금 시각, 아니면 그날 끝 시각으로 경과 시간을 잰다.
출고취소된 행은 수령상태가 `출고취소`라 대상이 아니다.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.db import current_session

from ...md.models import MdItem
from ...nt.services import nt_extractor
from ...sy.job_services import purge
from ...sy.services import code, env_int, group_members
from ..models import MtIssue

purge("mt_issue_log", "received_at", "pp.log_years", default=10)  # 6.0절: 출고 통지 수신 기록 보관(`pp.log_years`)


@nt_extractor("MT-RECV-WAIT")
def mt_ext_recv_wait(base_date):
    s = current_session()
    hours = env_int("mt.recv_wait_hours", 24, session=s)
    now = clock.now()
    ref = now if base_date == now.date() else datetime.combine(base_date, time(23, 59, 59))
    cutoff = ref - timedelta(hours=hours)
    out = []
    members: dict[int, list] = {}
    q = (select(MtIssue).where(MtIssue.recv_status == code("3509", "수령대기", session=s), MtIssue.first_recv_at <= cutoff)
         .order_by(MtIssue.erp_out_no, MtIssue.erp_out_serl))
    for iss in s.scalars(q):
        if iss.plant_seq not in members:
            members[iss.plant_seq] = [("U", u) for u in group_members("PRODCTL", iss.plant_seq, session=s)]
        if not members[iss.plant_seq]:
            continue
        item = s.get(MdItem, iss.item_seq)
        waited = int((ref - iss.first_recv_at).total_seconds() // 3600)
        out.append((members[iss.plant_seq],
                    {"plant_seq": iss.plant_seq, "ref_table": "mt_issue", "ref_seq": iss.issue_seq, "sec_grade": iss.sec_grade},
                    {"out_no": iss.erp_out_no, "serl": iss.erp_out_serl, "item_name": item.item_name if item else "", "hours": waited},
                    f"{iss.erp_out_no}-{iss.erp_out_serl}", None, None))
    return out
