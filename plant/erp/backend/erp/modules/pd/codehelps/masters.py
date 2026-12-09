"""코드도움: 공정(`proc`), 공정흐름유형·차수(`routing`), 워크센터(`wc`) (ERP 04 5.1절).

행의 칸 이름 약속은 ERP 01과 같다(`{종류}_seq`, `{종류}_cd`, `{종류}_nm`). 사용 중지 행은 새 입력에 내지 않는다.
`ctx.include_unused`가 참이면(조회조건용) 낸다. 같은 칸 이름 규칙으로 `fill_help(s, rows, "wc_seq", "wc")`를 쓴다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.codes import code, code_name
from plant_common.screen import HelpRequest, codehelp

from ....lookups import register_lookup
from ..models import PdProc, PdRoutingType, PdWorkcenter

register_lookup("proc", PdProc, "proc_seq", "proc_cd", "proc_name")
register_lookup("routing", PdRoutingType, "routing_seq", "routing_cd", "routing_name")
register_lookup("wc", PdWorkcenter, "wc_seq", "wc_cd", "wc_name")


@codehelp("proc", columns=[("proc_cd", "공정코드"), ("proc_nm", "공정명"), ("is_proc_insp_nm", "공정검사")], value="proc_seq")
def proc_help(h: HelpRequest) -> list[dict]:
    """`ctx.insp_only`가 참이면 공정검사여부가 켜진 공정만 낸다. 공정별검사항목등록(`FrmWQCProcInspItem`, 5.2.2절)에서 부르면 기본으로 그렇다."""
    q = select(PdProc).order_by(PdProc.sort_no, PdProc.proc_cd)
    if not h.ctx.get("include_unused"):
        q = q.where(PdProc.use_yn == True)  # noqa: E712
    if h.ctx.get("insp_only") or h.program_id == "FrmWQCProcInspItem":
        q = q.where(PdProc.is_proc_insp == True)  # noqa: E712
    if h.q:
        q = q.where(or_(PdProc.proc_cd.contains(h.q), PdProc.proc_name.contains(h.q)))
    return [{"proc_seq": p.proc_seq, "proc_cd": p.proc_cd, "proc_nm": p.proc_name,
             "is_proc_insp_nm": "예" if p.is_proc_insp else "아니오"} for p in h.session.scalars(q.limit(h.limit))]


@codehelp("routing", columns=[("routing_cd", "공정흐름유형코드"), ("routing_nm", "공정흐름유형명"), ("routing_rev", "차수")],
          value="routing_seq")
def routing_help(h: HelpRequest) -> list[dict]:
    q = select(PdRoutingType).order_by(PdRoutingType.routing_cd, PdRoutingType.routing_rev)
    if not h.ctx.get("include_unused"):
        q = q.where(PdRoutingType.use_yn == True)  # noqa: E712
    if h.q:
        q = q.where(or_(PdRoutingType.routing_cd.contains(h.q), PdRoutingType.routing_name.contains(h.q)))
    return [{"routing_seq": r.routing_seq, "routing_cd": r.routing_cd, "routing_nm": r.routing_name,
             "routing_rev": r.routing_rev} for r in h.session.scalars(q.limit(h.limit))]


@codehelp("wc", columns=[("wc_cd", "워크센터코드"), ("wc_nm", "워크센터명"), ("wc_kind_nm", "워크센터구분")], value="wc_seq",
          code_auth_kind="워크센터")
def wc_help(h: HelpRequest) -> list[dict]:
    """`ctx.wc_kind`(워크센터구분 이름·코드)·`ctx.biz_unit_seq`·`ctx.prod_dept_seq`로 거를 수 있다."""
    q = select(PdWorkcenter).order_by(PdWorkcenter.wc_cd)
    if not h.ctx.get("include_unused"):
        q = q.where(PdWorkcenter.use_yn == True)  # noqa: E712
    kind = h.ctx.get("wc_kind")
    if kind:
        q = q.where(PdWorkcenter.wc_kind == (kind if str(kind).isdigit() else code("6010", kind, session=h.session)))
    if h.ctx.get("biz_unit_seq"):
        q = q.where(PdWorkcenter.biz_unit_seq == int(h.ctx["biz_unit_seq"]))
    if h.ctx.get("prod_dept_seq"):
        q = q.where(PdWorkcenter.prod_dept_seq == int(h.ctx["prod_dept_seq"]))
    if h.q:
        q = q.where(or_(PdWorkcenter.wc_cd.contains(h.q), PdWorkcenter.wc_name.contains(h.q)))
    return [{"wc_seq": w.wc_seq, "wc_cd": w.wc_cd, "wc_nm": w.wc_name, "wc_kind_nm": code_name(w.wc_kind, session=h.session)}
            for w in h.session.scalars(q.limit(h.limit))]
