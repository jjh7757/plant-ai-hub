"""기준정보 코드도움 보충: 부서·품목·거래처·공정·워크센터·공정흐름·창고 (`GET /api/v1/mes/sy/codehelp/{종류}`).

`plant`·`worker`·`crew`는 `sy/codehelps/md_helps.py`, `crew_wc`는 `md/screens/_common.py`에 이미 있다. 행은 `{종류}_seq`·`{종류}_cd`
(품목은 `_no`)·`{종류}_nm`을 가진다(화면 정의 규격 2.5절, `mes.lookups`와 같은 이름). 공장에 매인 것(`wc`·`wh`)은 읽기 공장만 보이고
`ctx.plant_seq`가 오면 그 공장 것만 준다. 사용 중이고 ERP가 지우지 않은 행만 낸다. 품목은 등급 상한(7.2절)을 넘으면 품명을 `***`로 가린다.
`mes.lookups`에 없는 `routing`·`wh` 조회 종류도 여기서 더한다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.screen import HelpRequest, codehelp

from .... import lookups
from ...sy.services import data_scope, grade_ceiling, grade_level
from ..models import MdCust, MdDept, MdItem, MdProc, MdRouting, MdWh, MdWorkcenter

if "routing" not in lookups.LOOKUPS:
    lookups.register_lookup("routing", MdRouting, "routing_seq", "routing_cd", "routing_name")
if "wh" not in lookups.LOOKUPS:
    lookups.register_lookup("wh", MdWh, "wh_seq", "wh_cd", "wh_name")


def _read_plants(h: HelpRequest) -> list[int]:
    return data_scope(h.user, "공장", session=h.session)["read"]


def _ctx_plant(h: HelpRequest) -> int | None:
    v = h.ctx.get("plant_seq")
    try:
        return int(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


@codehelp("dept", columns=[("dept_cd", "부서코드"), ("dept_nm", "부서명")], value="dept_seq")
def dept_help(h: HelpRequest) -> list[dict]:
    q = select(MdDept).where(MdDept.use_yn == True, MdDept.erp_deleted == False)  # noqa: E712
    if h.q:
        q = q.where(MdDept.dept_cd.contains(h.q) | MdDept.dept_name.contains(h.q))
    return [{"dept_seq": d.dept_seq, "dept_cd": d.dept_cd, "dept_nm": d.dept_name, "biz_unit_cd": d.biz_unit_cd}
            for d in h.session.scalars(q.order_by(MdDept.dept_cd).limit(h.limit))]


@codehelp("item", columns=[("item_no", "품번"), ("item_nm", "품명"), ("spec", "규격")], value="item_seq")
def item_help(h: HelpRequest) -> list[dict]:
    s = h.session
    q = select(MdItem).where(MdItem.erp_deleted == False, MdItem.item_status == code("1105", "사용", session=s))  # noqa: E712
    if h.q:
        q = q.where(MdItem.item_no.contains(h.q) | MdItem.item_name.contains(h.q))
    ceiling = grade_level(grade_ceiling(h.user, session=s), session=s)
    out = []
    for it in s.scalars(q.order_by(MdItem.item_no).limit(h.limit)):
        hide = grade_level(it.sec_grade, session=s) > ceiling
        out.append({"item_seq": it.item_seq, "item_no": it.item_no, "item_nm": "***" if hide else it.item_name,
                    "spec": "***" if hide else it.spec, "item_abbr": it.item_abbr})
    return out


@codehelp("cust", columns=[("cust_cd", "거래처코드"), ("cust_nm", "거래처명")], value="cust_seq")
def cust_help(h: HelpRequest) -> list[dict]:
    q = select(MdCust).where(MdCust.erp_deleted == False)  # noqa: E712
    if h.q:
        q = q.where(MdCust.cust_cd.contains(h.q) | MdCust.cust_name.contains(h.q))
    return [{"cust_seq": c.cust_seq, "cust_cd": c.cust_cd, "cust_nm": c.cust_name}
            for c in h.session.scalars(q.order_by(MdCust.cust_cd).limit(h.limit))]


@codehelp("proc", columns=[("proc_cd", "공정코드"), ("proc_nm", "공정명")], value="proc_seq")
def proc_help(h: HelpRequest) -> list[dict]:
    q = select(MdProc).where(MdProc.use_yn == True, MdProc.erp_deleted == False)  # noqa: E712
    if h.q:
        q = q.where(MdProc.proc_cd.contains(h.q) | MdProc.proc_name.contains(h.q))
    return [{"proc_seq": p.proc_seq, "proc_cd": p.proc_cd, "proc_nm": p.proc_name}
            for p in h.session.scalars(q.order_by(MdProc.sort_no, MdProc.proc_cd).limit(h.limit))]


@codehelp("wc", columns=[("wc_cd", "워크센터코드"), ("wc_nm", "워크센터명")], value="wc_seq")
def wc_help(h: HelpRequest) -> list[dict]:
    q = select(MdWorkcenter).where(MdWorkcenter.use_yn == True, MdWorkcenter.erp_deleted == False,  # noqa: E712
                                   MdWorkcenter.plant_seq.in_(_read_plants(h) or [-1]))
    if (p := _ctx_plant(h)) is not None:
        q = q.where(MdWorkcenter.plant_seq == p)
    if h.q:
        q = q.where(MdWorkcenter.wc_cd.contains(h.q) | MdWorkcenter.wc_name.contains(h.q))
    return [{"wc_seq": w.wc_seq, "wc_cd": w.wc_cd, "wc_nm": w.wc_name, "plant_seq": w.plant_seq}
            for w in h.session.scalars(q.order_by(MdWorkcenter.wc_cd).limit(h.limit))]


@codehelp("routing", columns=[("routing_cd", "공정흐름유형"), ("routing_rev", "차수"), ("routing_nm", "유형명")],
          value="routing_seq")
def routing_help(h: HelpRequest) -> list[dict]:
    q = select(MdRouting).where(MdRouting.use_yn == True, MdRouting.erp_deleted == False)  # noqa: E712
    if h.q:
        q = q.where(MdRouting.routing_cd.contains(h.q) | MdRouting.routing_name.contains(h.q))
    return [{"routing_seq": r.routing_seq, "routing_cd": r.routing_cd, "routing_rev": r.routing_rev,
             "routing_nm": r.routing_name}
            for r in h.session.scalars(q.order_by(MdRouting.routing_cd, MdRouting.routing_rev).limit(h.limit))]


@codehelp("wh", columns=[("wh_cd", "창고코드"), ("wh_nm", "창고명")], value="wh_seq")
def wh_help(h: HelpRequest) -> list[dict]:
    q = select(MdWh).where(MdWh.use_yn == True, MdWh.erp_deleted == False,  # noqa: E712
                           MdWh.plant_seq.in_(_read_plants(h) or [-1]))
    if (p := _ctx_plant(h)) is not None:
        q = q.where(MdWh.plant_seq == p)
    if h.q:
        q = q.where(MdWh.wh_cd.contains(h.q) | MdWh.wh_name.contains(h.q))
    return [{"wh_seq": w.wh_seq, "wh_cd": w.wh_cd, "wh_nm": w.wh_name, "plant_seq": w.plant_seq}
            for w in h.session.scalars(q.order_by(MdWh.wh_cd).limit(h.limit))]
