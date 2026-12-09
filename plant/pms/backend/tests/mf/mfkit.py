"""05 테스트 도우미: 시연 모양(2호기 고압 모듈 용접)의 프로젝트·호기·모듈·작업을 직접 만들고, IF-PMS-08 품질 본문을 서명해 보낸다."""

from __future__ import annotations

import json
from datetime import date

from sqlalchemy import select

from plant_common.integration.signing import derive_sign_key, sign_headers

from pms.modules.mf import services as mf
from pms.modules.mf.models import MfUnit
from pms.modules.sy.models import NtItem, NtRule

from ..gr.grkit import join, mkgates, mkproj
from ..pj.pjkit import mk, root

D = date
PQ = "/if/v1/pms/procurement-quality"


def unit(s, p, no: str, order: int, due=D(2027, 3, 31)) -> MfUnit:
    u = MfUnit(pjt_seq=p.pjt_seq, erp_unit_no=no, unit_order=order, unit_name=f"{p.pjt_name} {order}호기", orig_deliv_date=due, deliv_plan_date=due,
               ship_status="N", sec_grade=p.sec_grade_cd, data_origin=p.data_origin_cd)
    s.add(u)
    s.flush()
    return u


def build(s, no: str, *, pm: int, pmo: int, dev: int, qa: int, grade: str = "사내") -> dict:
    """프로젝트 + 팀 + 호기 2기 + STAGE `제작`(모듈 `[2호기] 고압 모듈` 아래 작업 넷) + STAGE `검사·시험`(작업 하나) + 게이트 GR1~GR3 통과."""
    from ..pj.pjkit import assign

    p = mkproj(s, no, pm=pm, pmo=pmo, name="청솔복합 2단계 HRSG 제작", grade=grade)
    join(s, p, dev, "팀원")
    join(s, p, qa, "팀원")
    u1, u2 = unit(s, p, f"{no}-01", 1), unit(s, p, f"{no}-02", 2)
    r = root(s, p.pjt_seq, "시험 WBS")
    make = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="제작")
    make.is_leaf = False
    make.disp_id = 4
    mod = mk(s, p.pjt_seq, "[2호기] 고압 모듈", make, typ="모듈", unit_seq=u2.unit_seq)
    mod.is_leaf, mod.disp_id = False, 45
    leaves = {}
    for i, (name, proc) in enumerate([("[2호기] 고압 튜브 벤딩·핀 가공", "조립"), ("[2호기] 고압 모듈 조립 (헤더 취부)", "조립"),
                                       ("[2호기] 고압 모듈 용접", "용접"), ("[2호기] 고압 모듈 비파괴검사(RT)", "검사")], start=1):
        t = mk(s, p.pjt_seq, name, mod, frm=D(2027, 1, 4), to=D(2027, 2, 28), proc=proc, unit_seq=u2.unit_seq)
        t.disp_id = 450 + i
        leaves[i] = t
    assign(s, leaves[3], dev)
    insp = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="검사·시험")
    insp.is_leaf, insp.disp_id = False, 5
    final = mk(s, p.pjt_seq, "최종 검사", insp, frm=D(2027, 3, 1), to=D(2027, 3, 10), proc="검사")
    final.disp_id = 51
    assign(s, final, qa)
    s.flush()
    gates = mkgates(s, p, GR1="통과", GR2="통과", GR3="통과")
    res = mf.register_module(s, pjt_seq=p.pjt_seq, task_seq=mod.task_seq, task_key=mod.task_key, unit_seq=u2.unit_seq, task_name=mod.task_name)
    return {"p": p, "pjt": p.pjt_seq, "u1": u1.unit_seq, "u2": u2.unit_seq, "mod": mod, "module_seq": res["module_seq"], "tasks": leaves, "final": final,
            "gates": gates, "no": no}


def ncr_row(no="NCR-2027-0031", *, task_key=None, notice=1, status="발행", disp=None, unit_no=None, **kw) -> dict:
    row = {"row_type": "ncr", "ncr_no": no, "found_insp_no": "INS-2027-0107", "task_key": task_key, "unit_no": unit_no, "proc_name": "비파괴검사(RT)",
           "disp_kind": disp, "status": status, "issue_date": "2027-01-11", "content": "원주 용접부 RT 불합격", "target_desc": "원주 용접부",
           "defect_type": "용접결함", "defect_cause": "용접불량", "repair_rev": "R1", "qty": "1", "rework_wo_no": None, "notice_no": notice,
           "sec_grade": 2, "data_origin": 1}
    row.update(kw)
    return row


def insp_row(no="INS-2027-0107", *, task_key=None, judge="불합격", ncr_no=None, **kw) -> dict:
    row = {"row_type": "insp", "insp_no": no, "task_key": task_key, "proc_name": "비파괴검사(RT)", "judge": judge, "insp_date": "2027-01-11",
           "insp_party": "자체", "report_no": "RT-0107", "repair_rev": "R0", "ncr_no": ncr_no}
    row.update(kw)
    return row


def post(client, raw_key, pjt_no, rows, *, kind="quality", request_id=None, **extra):
    body = json.dumps({"kind": kind, "pjt_no": pjt_no, "rows": rows, **extra}, ensure_ascii=False).encode()
    h = sign_headers("erp-to-pms", derive_sign_key(raw_key), body, request_id=request_id)
    return client.post(PQ, content=body, headers=h)


def items(s, rule_cd: str, pjt_seq: int | None = None) -> list[NtItem]:
    q = select(NtItem).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(NtRule.rule_cd == rule_cd).order_by(NtItem.item_seq)
    if pjt_seq is not None:
        q = q.where(NtItem.pjt_seq == pjt_seq)
    return list(s.scalars(q))
