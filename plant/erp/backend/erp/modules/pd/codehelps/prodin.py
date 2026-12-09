"""코드도움 `pd_result_in`(생산입고 대상 실적) — 생산입고입력의 실적번호 (ERP 04 5.4.10절).

입고대기수량이 남은 최종 공정 실적만 낸다(`prodin_services.wait_rows`, 7.7절 미결 부적합이 있으면 `blocked`). 행 키는 `pd_result_in_seq`·`pd_result_in_cd`(실적번호)·
`pd_result_in_nm`(제품명)이고, 고른 실적의 작업지시·제품·창고·실적부서·Lot·프로젝트 값을 화면 칸에 채우도록 함께 낸다.
`ctx.biz_unit_seq`로 좁힐 수 있다. 프로젝트 데이터 권한(7.1절)이 없는 프로젝트의 실적은 내지 않는다.
"""

from __future__ import annotations

from plant_common.screen import HelpRequest, codehelp

from .. import prodin_services as ps


@codehelp("pd_result_in", columns=[("pd_result_in_cd", "실적번호"), ("pd_result_in_nm", "제품명"), ("wo_cd", "작업지시번호"), ("wait_qty", "입고대기수량")],
          value="pd_result_in_seq")
def result_in_help(h: HelpRequest) -> list[dict]:
    cond: dict = {}
    if h.ctx.get("biz_unit_seq"):
        cond["biz_unit_seq"] = int(h.ctx["biz_unit_seq"])
    rows = ps.wait_rows(h.session, h.user, cond)
    if h.q:  # 실적번호·작업지시번호·제품명·품번 어느 것으로든 찾는다
        rows = [r for r in rows if any(h.q in (r.get(k) or "") for k in ("result_no", "wo_no", "item_nm", "item_no"))]
    out = []
    for r in rows[: h.limit]:
        out.append({"pd_result_in_seq": r["result_seq"], "pd_result_in_cd": r["result_no"], "pd_result_in_nm": r["item_nm"],
                    "wo_seq": r["wo_seq"], "wo_cd": r["wo_no"], "item_seq": r["item_seq"], "item_no": r["item_no"], "item_nm": r["item_nm"],
                    "spec": r["spec"], "wait_qty": r["wait_qty"], "in_qty": r["wait_qty"], "wh_seq": r["in_wh_seq"],
                    "result_dept_seq": r["result_dept_seq"], "lot_no": r["lot_no"], "valid_date": r["valid_date"],
                    "insp_status": r["insp_status"], "pjt_seq": r["pjt_seq"], "pjt_cd": r.get("pjt_cd"), "unit_seq": r["unit_seq"],
                    "unit_nm": r.get("unit_nm"), "wbs_key": r["wbs_key"], "wbs_name": r.get("wbs_name")})
    return out
