"""P04-08 내 자격 POP API (MES 04 5.8절, 9.2절 `GET /api/v1/pop/wd/welders/{작업자}/card`).

| 주소 (`/api/v1/pop/wd`) | 기능 | 응답 |
|---|---|---|
| `GET welders/{worker_seq}/card` | — (로그인한 작업자) | `{worker, processes, ranges, recent, can_pick}` 아래 |
| `GET welders` | — | 이 단말 작업반 명단의 등록 용접사 `{rows: [{worker_seq, stamp_no, worker_name, emp_no}], can_pick}`(반장만 `can_pick`) |

- 규칙(5.8절): 로그인한 작업자 자신을 보인다. **반장은 자기 작업반 명단(오늘)의 용접사**를 고를 수 있다. 읽기만 한다. 그 밖의 사람은 403.
- `worker`: 성명·사번·스탬프·소속(외부직원이면 소속업체)·용접사 상태. `processes`: 프로세스별 상태(색은 화면이 입힌다)·마지막 사용일·만료일·남은 일수·재시험 예정일.
  `ranges`: 유효 WPQ마다 번호·시험일·두께·외경·자세·F번호·백킹 범위. `recent`: 승인된 연속성 기록 최근 10줄(정정된 줄은 뺀다).
- 용접사로 등록되지 않은 작업자는 404 `not_welder`.
"""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Forbidden, NotFound
from plant_common.screen.values import to_json_value

from ...md.models import MdCust, MdWorker
from ...md.services import crew_leader, crew_members
from ...sy.pop_services import PopCtx, pop_api
from ...sy.services import code, code_name
from .. import qual_services as qs
from ..models import WdQualState, WdWelder, WdWelderLog, WdWpq

router = APIRouter(prefix="/api/v1/pop/wd", tags=["pop-wd"])

PROGRAM = "P04-08"


def _is_leader(ctx: PopCtx) -> bool:
    ld = crew_leader(ctx.crew_seq, session=ctx.session) if ctx.crew_seq else None
    return bool(ld and ld["worker_seq"] == ctx.worker_seq)


def _crew_welders(ctx: PopCtx) -> list[dict]:
    s = ctx.session
    out = []
    for m in crew_members(ctx.crew_seq, clock.today(), session=s):
        w = qs.welder_of(m["worker_seq"], session=s)
        wk = s.get(MdWorker, m["worker_seq"])
        if w is not None and wk is not None:
            out.append({"worker_seq": wk.worker_seq, "stamp_no": w.stamp_no, "worker_name": wk.worker_name, "emp_no": wk.emp_no})
    return sorted(out, key=lambda r: r["stamp_no"])


@router.get("/welders")
@pop_api(program=PROGRAM)
def list_welders(ctx: PopCtx):
    leader = _is_leader(ctx)
    return to_json_value({"rows": _crew_welders(ctx) if leader else [], "can_pick": leader})


@router.get("/welders/{worker_seq}/card")
@pop_api(program=PROGRAM)
def welder_card(worker_seq: int, ctx: PopCtx):
    s = ctx.session
    if worker_seq != ctx.worker_seq:
        if not _is_leader(ctx):
            raise Forbidden("본인의 자격만 볼 수 있습니다.")
        if worker_seq not in {m["worker_seq"] for m in crew_members(ctx.crew_seq, clock.today(), session=s)}:
            raise Forbidden("이 작업반 명단의 용접사가 아닙니다.")
    w = qs.welder_of(worker_seq, session=s)
    wk = s.get(MdWorker, worker_seq)
    if w is None or wk is None:
        raise NotFound("용접사로 등록된 작업자가 아닙니다.", code="not_welder")
    today = clock.today()
    cust = s.get(MdCust, wk.cust_seq) if wk.cust_seq else None
    procs = sorted({p.process for p in s.scalars(select(WdWpq).where(WdWpq.welder_seq == w.welder_seq))})
    processes = []
    for p in procs:
        j = qs.qual_display(w.welder_seq, p, today, session=s)  # 정지·계약기간 밖이면 `자격없음`(4.3절)
        st = s.get(WdQualState, (w.welder_seq, p))
        processes.append({"process": code_name(p, session=s), "state": j["state"], "last_used_date": j["last_used_date"],
                          "expire_date": j["expire_date"], "days_left": (j["expire_date"] - today).days if j["expire_date"] else None,
                          "gov_wpq_no": j["gov_wpq_no"], "retest_plan_date": st.retest_plan_date if st else None})
    ranges = [{"wpq_no": p.wpq_no, "process": code_name(p.process, session=s), "test_date": p.test_date, "thk_max_mm": p.rng_thk_max_mm,
               "od_min_mm": p.rng_od_min_mm, "positions": p.rng_positions, "f_nos": p.rng_f_nos, "backing": p.rng_backing}
              for p in s.scalars(select(WdWpq).where(WdWpq.welder_seq == w.welder_seq, WdWpq.status == code("4519", "유효", session=s))
                                 .order_by(WdWpq.process, WdWpq.test_date.desc()))]
    logs = s.scalars(select(WdWelderLog).where(WdWelderLog.welder_seq == w.welder_seq, WdWelderLog.is_corrected == False,  # noqa: E712
                                              WdWelderLog.approval == code("4507", "승인", session=s))
                     .order_by(WdWelderLog.used_date.desc(), WdWelderLog.log_seq.desc()).limit(10))
    recent = [{"used_date": lg.used_date, "process": code_name(lg.process, session=s), "src_kind": code_name(lg.src_kind, session=s),
               "pass_count": lg.pass_count, "joint_nos": [x for x in dict.fromkeys((lg.first_joint_no, lg.last_joint_no)) if x],
               "wo_nos": [x for x in (lg.wo_nos or "").split(",") if x]} for lg in logs]
    return to_json_value({
        "worker": {"worker_seq": wk.worker_seq, "worker_name": wk.worker_name, "emp_no": wk.emp_no, "stamp_no": w.stamp_no,
                   "affiliation": cust.cust_name if cust else wk.dept_cd, "is_external": cust is not None,
                   "status": code_name(w.status, session=s)},
        "processes": processes, "ranges": ranges, "recent": recent, "can_pick": _is_leader(ctx)})
