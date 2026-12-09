"""코드도움 `qc_insp_req`(검사의뢰) — 수입검사입력·최종검사관리의 검사의뢰번호 칸과 검사항목 탭 (ERP 04 5.5.2·5.5.3절).

- 인자: `insp_kind`(`수입검사`·`최종검사`, 기본 수입검사), `biz_unit_seq`(주면 그 사업단위만). 남은 수량(의뢰수량 − 검사수량)이 있는 의뢰만 낸다.
- 행의 칸 이름은 이 도움을 쓰는 화면의 칸 이름과 같아(`insp_req_seq`, `insp_req_no`, `item_no`, `item_nm`, `spec`, `req_qty`, `src_no`, `cust_nm`, `lot_seq`, `lot_no`, `heat_no`,
  `mill_cert_no`, 최종검사는 `wo_seq`·`wo_no`·`result_no`·`proc_insp_judge_nm`·`open_ncr_cnt`·프로젝트 칸) 화면의 `help_map`이 그대로 채운다.
- 프로젝트 데이터 권한이 없는 프로젝트의 의뢰는 내지 않는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.screen import HelpRequest, codehelp

from ...pd.req_services import project_visible
from ..insp_services import req_rows
from ..models import QcInspReq
from ..services import open_ncr_blockers

JUDGE_CODE = {"합격": "합격", "불합격": "불합격"}


def final_extras(s, rows: list[dict]) -> None:
    """최종검사 행에 공정검사 최종판정·미결 부적합 수(7.7절 점검 결과)를 더한다. 표준품은 비워 둔다."""
    for r in rows:
        r["proc_insp_judge"] = r["proc_insp_judge_nm"] = None
        r["open_ncr_cnt"] = 0
        if not r.get("wo_seq"):
            continue
        b = open_ncr_blockers(s, wo_seq=r["wo_seq"])
        r["open_ncr_cnt"] = b.open_ncr_cnt
        if r.get("pjt_seq") and b.proc_judges:
            vals = set(b.proc_judges.values())
            nm = "불합격" if "불합격" in vals else ("미완료" if "미완료" in vals else "합격")
            if nm == "합격" and b.open_ncr_cnt:
                nm = "불합격"
            r["proc_insp_judge_nm"] = nm
            r["proc_insp_judge"] = code("6034", nm, session=s) if nm in JUDGE_CODE else None
        elif r.get("pjt_seq"):
            r["proc_insp_judge_nm"] = "합격" if not b.open_ncr_cnt else "불합격"
            r["proc_insp_judge"] = code("6034", r["proc_insp_judge_nm"], session=s)


@codehelp("qc_insp_req", columns=[("insp_req_no", "검사의뢰번호"), ("src_no", "원천번호"), ("item_nm", "품명"), ("req_qty", "의뢰수량"),
                                   ("rest_qty", "남은수량")], value="insp_req_seq")
def insp_req_help(h: HelpRequest) -> list[dict]:
    s = h.session
    kind = str(h.ctx.get("insp_kind") or "수입검사")
    q = select(QcInspReq).where(QcInspReq.insp_kind == code("6031", kind, session=s), QcInspReq.req_qty > QcInspReq.insp_qty)
    if h.ctx.get("biz_unit_seq"):
        q = q.where(QcInspReq.biz_unit_seq == int(h.ctx["biz_unit_seq"]))
    if (vis := project_visible(s, h.user, QcInspReq.pjt_seq)) is not None:
        q = q.where(vis)
    if h.q:
        q = q.where(QcInspReq.insp_req_no.contains(h.q))
    rows = req_rows(s, list(s.scalars(q.order_by(QcInspReq.req_date, QcInspReq.insp_req_no).limit(h.limit))))
    if kind == "최종검사":
        final_extras(s, rows)
    return rows
