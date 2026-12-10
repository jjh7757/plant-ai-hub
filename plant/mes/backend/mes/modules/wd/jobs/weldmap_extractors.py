"""04 이음 일람표의 일일 알림 대상 추출 처리 (MES 04 7.17절 표 `WD-WELDMAP-MISSING`, 7.8절). 01 `NT.DAILY`(06:30)가 부른다.

| 규칙 | 대상 | 수신자 | dedup_key |
|---|---|---|---|
| `WD-WELDMAP-MISSING` | 용접 공정(`wo.weld_proc_cds`) 작업지시 중 배분·진행이고 `예정 시작 − 기준일 ≤ wd.weldmap_lead_days`인데 확정된 일람표가 없는 것 | 용접관리(`WELDENG`)·생산관리(`PRODCTL`), 그 공장 읽기 권한자 | 작업지시번호 |

예정 시작이 정해지지 않은 작업지시와 재작업지시는 뽑지 않는다. 일람표가 `작성`이면 확정 전이므로 대상이다. 줄 틀의 `{wo_no}`·`{plan_start}`.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common.db import current_session

from ...md.models import MdProc
from ...nt.services import nt_extractor
from ...sy.services import code, env_int, group_members
from ...wo.services import weld_proc_cds
from ..models import WdWeldmap
from ...wo.models import WoWorkorder


@nt_extractor("WD-WELDMAP-MISSING")
def wd_ext_weldmap_missing(base_date):
    s = current_session()
    lead = env_int("wd.weldmap_lead_days", 3, session=s)
    procs = select(MdProc.proc_seq).where(MdProc.proc_cd.in_(weld_proc_cds(session=s) or {"-"}))
    open_states = [code("2501", "배분", session=s), code("2501", "진행", session=s)]
    confirmed = code("4520", "확정", session=s)
    has_map = select(WdWeldmap.wo_seq).where(WdWeldmap.status == confirmed)
    wos = s.scalars(select(WoWorkorder).where(WoWorkorder.proc_seq.in_(procs), WoWorkorder.status.in_(open_states), WoWorkorder.orig_wo_seq.is_(None),
                                              WoWorkorder.plan_start.is_not(None), WoWorkorder.plan_start <= base_date + timedelta(days=lead),
                                              WoWorkorder.wo_seq.not_in(has_map)).order_by(WoWorkorder.wo_seq))
    out = []
    for w in wos:
        users = []
        for g in ("WELDENG", "PRODCTL"):
            for u in group_members(g, w.plant_seq, session=s):
                if u not in users:
                    users.append(u)
        if not users:
            continue
        out.append(([("U", u) for u in users], {"plant_seq": w.plant_seq, "ref_table": "wo_workorder", "ref_seq": w.wo_seq, "sec_grade": w.sec_grade},
                    {"wo_no": w.erp_wo_no, "plan_start": w.plan_start.isoformat()}, f"wo:{w.erp_wo_no}", None, None))
    return out
