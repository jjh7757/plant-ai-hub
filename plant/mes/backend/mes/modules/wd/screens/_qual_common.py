"""04-04·04-05·04-06(용접사·자격·연속성 화면)이 함께 쓰는 도우미와 코드도움 `welder`.

- 데이터 권한(8.3절): 용접사는 그 작업자의 공장(`md_worker.plant_seq`)이 읽기 공장일 때만 보인다. 공장이 비어 있는 작업자는 읽기 공장 어디에도 속하지 않아 가린다.
- 상태 줄(`state_line`): 04-04 [프로세스별 상태] 탭과 04-05 시트가 같은 모양을 쓴다. 기준일이 오늘이면 `wd_qual_state`를 그대로, 아니면 7.4절 계산을 한다.
  용접사 정지·재직 아님·계약기간 밖이면 상태는 `자격없음`(4.3절, `qual_services.welder_blocked` — `welder_check`와 같은 판정).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Forbidden
from plant_common.screen import F, HelpRequest, ScreenContext, codehelp

from .... import lookups
from ...md.models import MdCrew, MdCrewMember, MdCust, MdWorker
from ...sy.services import code, code_name, has_func
from .. import qual_services as qs
from ..models import WdQualState, WdWelder
from ._common import need_read_plant, read_plants, require_func

__all__ = ["F", "require_func", "plant_ok", "welder_scope", "state_line", "primary_crew", "worker_cols", "need_welder_plant"]

if "welder" not in lookups.LOOKUPS:
    lookups.register_lookup("welder", WdWelder, "welder_seq", "stamp_no", "stamp_no")


@codehelp("welder", columns=[("welder_cd", "스탬프"), ("welder_nm", "성명"), ("emp_no", "사번")], value="welder_seq")
def welder_help(h: HelpRequest) -> list[dict]:
    """등록된 용접사(읽기 공장의 것만). `welder_nm`은 성명."""
    from ...sy.services import data_scope

    s = h.session
    plants = data_scope(h.user, "공장", session=s)["read"]
    q = (select(WdWelder, MdWorker).join(MdWorker, MdWorker.worker_seq == WdWelder.worker_seq)
         .where(MdWorker.plant_seq.in_(plants or [-1])))
    if h.q:
        q = q.where(WdWelder.stamp_no.contains(h.q) | MdWorker.worker_name.contains(h.q) | MdWorker.emp_no.contains(h.q))
    return [{"welder_seq": w.welder_seq, "welder_cd": w.stamp_no, "welder_nm": k.worker_name, "emp_no": k.emp_no}
            for w, k in s.execute(q.order_by(WdWelder.stamp_no).limit(h.limit))]


def plant_ok(ctx: ScreenContext, worker: MdWorker | None) -> bool:
    return worker is not None and worker.plant_seq in read_plants(ctx)


def need_welder_plant(ctx: ScreenContext, w: WdWelder) -> MdWorker:
    wk = ctx.session.get(MdWorker, w.worker_seq)
    if not plant_ok(ctx, wk):
        raise Forbidden("이 용접사의 공장을 볼 수 있는 데이터 권한이 없습니다.")
    return wk


def welder_scope(ctx: ScreenContext, cond: dict) -> list[tuple[WdWelder, MdWorker]]:
    """조회조건(공장·성명·사번·스탬프·소속·용접사 상태)에 맞는, 읽기 공장의 용접사 목록."""
    s = ctx.session
    if cond.get("plant_seq"):
        need_read_plant(ctx, int(cond["plant_seq"]))
    q = select(WdWelder, MdWorker).join(MdWorker, MdWorker.worker_seq == WdWelder.worker_seq).where(
        MdWorker.plant_seq.in_(read_plants(ctx) or [-1]))
    if cond.get("plant_seq"):
        q = q.where(MdWorker.plant_seq == int(cond["plant_seq"]))
    if cond.get("worker_name"):
        q = q.where(MdWorker.worker_name.contains(cond["worker_name"].strip()))
    if cond.get("emp_no"):
        q = q.where(MdWorker.emp_no.contains(cond["emp_no"].strip()))
    if cond.get("stamp_no"):
        q = q.where(WdWelder.stamp_no.contains(cond["stamp_no"].strip()))
    if cond.get("kind") in ("internal", "external"):
        ext = code("2001", "외부사원", session=s)
        q = q.where(MdWorker.emp_kind == ext) if cond["kind"] == "external" else q.where(MdWorker.emp_kind != ext)
    if cond.get("cust_seq"):
        q = q.where(MdWorker.cust_seq == int(cond["cust_seq"]))
    if cond.get("status"):
        q = q.where(WdWelder.status == cond["status"])
    return [(w, k) for w, k in s.execute(q.order_by(WdWelder.stamp_no))]


def worker_cols(s, wk: MdWorker, today: date | None = None) -> dict:
    """머리의 회색 칸: 사번·성명·부서·고용형태·소속업체·재직·계약기간."""
    cust = s.get(MdCust, wk.cust_seq) if wk.cust_seq else None
    return {"worker_no": wk.emp_no, "worker_nm": wk.worker_name, "emp_no": wk.emp_no, "worker_name": wk.worker_name, "dept_cd": wk.dept_cd,
            "emp_kind_nm": code_name(wk.emp_kind, session=s), "cust_name": cust.cust_name if cust else None,
            "work_status_nm": code_name(wk.work_status, session=s), "contract_from": wk.contract_from, "contract_to": wk.contract_to}


def primary_crew(s, worker_seq: int, d: date) -> MdCrew | None:
    m = s.scalars(select(MdCrewMember).where(MdCrewMember.worker_seq == worker_seq, MdCrewMember.is_primary == True,  # noqa: E712
                                             MdCrewMember.from_date <= d).order_by(MdCrewMember.from_date.desc())).first()
    if m is None or (m.to_date is not None and m.to_date < d):
        return None
    return s.get(MdCrew, m.crew_seq)


def state_line(s, w: WdWelder, wk: MdWorker, pc: str, base: date, *, with_wos: bool = False) -> dict:
    """한 (용접사, 프로세스)의 상태 줄. 기준일이 오늘이고 상태 행이 있으면 그 값을, 아니면 7.4절 계산."""
    st = s.get(WdQualState, (w.welder_seq, pc))
    if base == clock.today() and st is not None:
        j = {"state": code_name(st.qual_state, session=s), "last_used_date": st.last_used_date, "last_used_src": st.last_used_src,
             "expire_date": st.expire_date, "gov_wpq_seq": st.gov_wpq_seq}
        from ..models import WdWpq

        gov = s.get(WdWpq, st.gov_wpq_seq) if st.gov_wpq_seq else None
        j["gov_wpq_no"] = gov.wpq_no if gov else None
    else:
        j = qs.qual_judge(w.welder_seq, pc, base, session=s)
    if qs.welder_blocked(w, base, session=s):  # 4.3절: 정지·재직 아님·계약기간 밖이면 판정과 상관없이 `자격없음`
        j = {**j, "state": "자격없음"}
    crew = primary_crew(s, wk.worker_seq, base)
    pn = code_name(pc, session=s)
    out = {"welder_seq": w.welder_seq, "process": pc, "stamp_no": w.stamp_no, "worker_name": wk.worker_name, "emp_no": wk.emp_no,
           "cust_name": (s.get(MdCust, wk.cust_seq).cust_name if wk.cust_seq else None), "crew_name": crew.crew_name if crew else None,
           "crew_seq": crew.crew_seq if crew else None, "qual_state": code("4503", j["state"], session=s), "last_used_date": j["last_used_date"],
           "last_used_src": j["last_used_src"], "expire_date": j["expire_date"],
           "days_left": (j["expire_date"] - base).days if j["expire_date"] else None, "gov_wpq_no": j["gov_wpq_no"],
           "retest_plan_date": st.retest_plan_date if st else None}
    if with_wos:
        wos = qs.assigned_wos(s, wk.worker_seq, pn)
        out["wo_text"] = ", ".join(f"{n}({d.isoformat() if d else '-'})" for n, d in wos)
    return out
