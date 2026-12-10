"""PWHT 판정 대기 일일 알림 대상 추출 (MES 04 7.17절 표 `HT-JUDGE-WAIT`). 01 `NT.DAILY`(06:30)가 부른다.

대상: `판정대기`로 `ht.judge_wait_hours`(기본 24시간)가 지난 차지(차트 판독을 넣은 시각 기준, 없으면 출로 끝).
수신자 `용접관리`·`품질책임자`. dedup_key = 차지번호. 줄 틀의 `{hours}` = 판정대기 경과 시간.
"""

from __future__ import annotations

from datetime import datetime, time

from sqlalchemy import select

from plant_common import clock
from plant_common.db import current_session

from ...nt.services import nt_extractor
from ...sy.services import code, env_int, group_members
from ..models import HtCharge


@nt_extractor("HT-JUDGE-WAIT")
def ht_ext_judge_wait(base_date):
    s = current_session()
    limit = env_int("ht.judge_wait_hours", 24, session=s)
    now = clock.now()
    # 경과 시간은 받은 기준일로 잰다: 기준일이 오늘이면 지금 시각, 아니면 그날 끝 시각(03 `mt_ext_recv_wait`와 같은 방식)
    ref = now if base_date == now.date() else datetime.combine(base_date, time(23, 59, 59))
    out = []
    for ch in s.scalars(select(HtCharge).where(HtCharge.status == code("4514", "판정대기", session=s)).order_by(HtCharge.charge_seq)):
        since = ch.chart_at or ch.unload_end_at
        if since is None:
            continue
        hours = int((ref - since).total_seconds() // 3600)
        if hours < limit:
            continue
        recips = []
        for g in ("WELDENG", "QAMGR"):
            for u in group_members(g, ch.plant_seq, session=s):
                if ("U", u) not in recips:
                    recips.append(("U", u))
        out.append((recips, {"plant_seq": ch.plant_seq, "ref_table": "ht_charge", "ref_seq": ch.charge_seq, "sec_grade": "사내"},
                    {"charge_no": ch.charge_no, "hours": hours}, ch.charge_no, None, None))
    return out
