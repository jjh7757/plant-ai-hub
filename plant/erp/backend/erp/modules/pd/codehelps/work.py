"""코드도움 `pd_wo`(작업지시) — 작업실적입력의 작업지시번호 (ERP 04 5.4.1절).

행 키는 `pd_wo_seq`·`pd_wo_cd`(작업지시번호)·`pd_wo_nm`(제품명)이고, 고른 작업지시의 제품·공정·워크센터·프로젝트 값을 화면 칸에 채우도록
`wc_seq`·`proc_seq`·`routing_seq`·`item_*`·`wo_qty`·`pjt_*`·`unit_*`·`wbs_*`도 함께 낸다. `ctx.biz_unit_seq`·`ctx.wc_seq`로 좁힐 수 있다.
프로젝트 데이터 권한(7.1절)이 없는 프로젝트의 작업지시는 내지 않는다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.screen import HelpRequest, codehelp

from ...da.models import DaItem
from .. import req_services
from ..models import PdWorkorder
from ..result_services import fill_result_rows


@codehelp("pd_wo", columns=[("pd_wo_cd", "작업지시번호"), ("pd_wo_nm", "제품명"), ("proc_nm", "공정"), ("wc_nm", "워크센터")],
          value="pd_wo_seq")
def wo_help(h: HelpRequest) -> list[dict]:
    s = h.session
    q = select(PdWorkorder).join(DaItem, DaItem.item_seq == PdWorkorder.item_seq).order_by(PdWorkorder.wo_no.desc())
    if h.ctx.get("biz_unit_seq"):
        q = q.where(PdWorkorder.biz_unit_seq == int(h.ctx["biz_unit_seq"]))
    if h.ctx.get("wc_seq"):
        q = q.where(PdWorkorder.wc_seq == int(h.ctx["wc_seq"]))
    if (vis := req_services.project_visible(s, h.user, PdWorkorder.pjt_seq)) is not None:
        q = q.where(vis)
    if h.q:
        q = q.where(or_(PdWorkorder.wo_no.contains(h.q), DaItem.item_name.contains(h.q), DaItem.item_no.contains(h.q)))
    rows = [{"wo_seq": w.wo_seq, "step_no": w.step_no} for w in s.scalars(q.limit(h.limit))]
    fill_result_rows(s, rows)
    return [{"pd_wo_seq": r["wo_seq"], "pd_wo_cd": r["wo_cd"], "pd_wo_nm": r["item_nm"], "proc_nm": r.get("proc_nm"),
             "wc_nm": r.get("wc_nm"), **{k: r.get(k) for k in (
                 "wc_seq", "wc_cd", "proc_seq", "proc_cd", "routing_seq", "routing_cd", "item_seq", "item_no", "item_nm", "spec",
                 "wo_qty", "pjt_seq", "pjt_cd", "pjt_nm", "unit_seq", "pj_unit_no", "unit_nm", "wbs_key", "wbs_name", "step_no")}}
            for r in rows]
