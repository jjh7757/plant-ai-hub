"""기준정보 코드도움: 공장·작업자·작업반 (`GET /api/v1/mes/sy/codehelp/{종류}`).

행은 `{종류}_seq`, `{종류}_cd`(작업자는 `_no`), `{종류}_nm`을 가진다(화면 정의 규격 2.5절, `mes.lookups`와 같은 이름).
공장 축 데이터 권한(7.2절): 읽기 공장만 보인다. `ctx`에 `plant_seq`가 오면 그 공장 것만.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.screen import HelpRequest, codehelp

from ...md.models import MdCrew, MdPlant, MdWorker
from ..services import code_name, data_scope


def _read_plants(h: HelpRequest) -> list[int]:
    return data_scope(h.user, "공장", session=h.session)["read"]


def _ctx_plant(h: HelpRequest) -> int | None:
    v = h.ctx.get("plant_seq")
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


@codehelp("plant", columns=[("plant_cd", "공장코드"), ("plant_nm", "공장명"), ("plant_abbr", "공장 약호")],
          value="plant_seq")
def plant_help(h: HelpRequest) -> list[dict]:
    q = select(MdPlant).where(MdPlant.use_yn == True, MdPlant.erp_deleted == False,  # noqa: E712
                              MdPlant.plant_seq.in_(_read_plants(h) or [-1]))
    if h.q:
        q = q.where(MdPlant.biz_unit_cd.contains(h.q) | MdPlant.plant_name.contains(h.q))
    return [{"plant_seq": p.plant_seq, "plant_cd": p.biz_unit_cd, "plant_nm": p.plant_name, "plant_abbr": p.plant_abbr}
            for p in h.session.scalars(q.order_by(MdPlant.biz_unit_cd).limit(h.limit))]


@codehelp("worker", columns=[("worker_no", "사번"), ("worker_nm", "성명"), ("dept_cd", "부서"), ("emp_kind_nm", "내/외부")],
          value="worker_seq")
def worker_help(h: HelpRequest) -> list[dict]:
    """재직 중인 작업자만(새 입력의 코드도움에 퇴직자를 내지 않는다)."""
    plants = _read_plants(h)
    q = select(MdWorker).where(MdWorker.erp_deleted == False, MdWorker.plant_seq.in_(plants or [-1]))  # noqa: E712
    if (p := _ctx_plant(h)) is not None:
        q = q.where(MdWorker.plant_seq == p)
    if h.q:
        q = q.where(MdWorker.emp_no.contains(h.q) | MdWorker.worker_name.contains(h.q))
    out = []
    for w in h.session.scalars(q.order_by(MdWorker.emp_no)):
        if code_name(w.work_status, session=h.session) != "재직":
            continue
        out.append({"worker_seq": w.worker_seq, "worker_no": w.emp_no, "worker_nm": w.worker_name,
                    "emp_no": w.emp_no, "dept_cd": w.dept_cd, "plant_seq": w.plant_seq,
                    "emp_kind_nm": code_name(w.emp_kind, session=h.session)})
        if len(out) >= h.limit:
            break
    return out


@codehelp("crew", columns=[("crew_cd", "작업반코드"), ("crew_nm", "작업반명")], value="crew_seq")
def crew_help(h: HelpRequest) -> list[dict]:
    q = select(MdCrew).where(MdCrew.use_yn == True, MdCrew.plant_seq.in_(_read_plants(h) or [-1]))  # noqa: E712
    if (p := _ctx_plant(h)) is not None:
        q = q.where(MdCrew.plant_seq == p)
    if h.q:
        q = q.where(MdCrew.crew_cd.contains(h.q) | MdCrew.crew_name.contains(h.q))
    return [{"crew_seq": c.crew_seq, "crew_cd": c.crew_cd, "crew_nm": c.crew_name, "plant_seq": c.plant_seq,
             "wc_seq": c.wc_seq} for c in h.session.scalars(q.order_by(MdCrew.sort_order, MdCrew.crew_cd).limit(h.limit))]
