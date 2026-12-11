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


def ncr_row(no="NCR-2027-9931", *, task_key=None, notice=1, status="발행", disp=None, unit_no=None, **kw) -> dict:
    row = {"row_type": "ncr", "ncr_no": no, "found_insp_no": "INS-T-0107", "task_key": task_key, "unit_no": unit_no, "proc_name": "비파괴검사(RT)",
           "disp_kind": disp, "status": status, "issue_date": "2027-01-11", "content": "원주 용접부 RT 불합격", "target_desc": "원주 용접부",
           "defect_type": "용접결함", "defect_cause": "용접불량", "repair_rev": "R1", "qty": "1", "rework_wo_no": None, "notice_no": notice,
           "sec_grade": 2, "data_origin": 1}
    row.update(kw)
    return row


def insp_row(no="INS-T-0107", *, task_key=None, judge="불합격", ncr_no=None, **kw) -> dict:
    row = {"row_type": "insp", "insp_no": no, "task_key": task_key, "proc_name": "비파괴검사(RT)", "judge": judge, "insp_date": "2027-01-11",
           "insp_party": "자체", "report_no": "RT-0107", "repair_rev": "R0", "ncr_no": ncr_no}
    row.update(kw)
    return row


def post(client, raw_key, pjt_no, rows, *, kind="quality", request_id=None, **extra):
    body = json.dumps({"kind": kind, "pjt_no": pjt_no, "rows": rows, **extra}, ensure_ascii=False).encode()
    h = sign_headers("erp-to-pms", derive_sign_key(raw_key), body, method="POST", url=PQ, request_id=request_id)
    return client.post(PQ, content=body, headers=h)


def items(s, rule_cd: str, pjt_seq: int | None = None) -> list[NtItem]:
    q = select(NtItem).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(NtRule.rule_cd == rule_cd).order_by(NtItem.item_seq)
    if pjt_seq is not None:
        q = q.where(NtItem.pjt_seq == pjt_seq)
    return list(s.scalars(q))


# ---------------------------------------------------------------- 조달·납기(뒤 절반)

SH = "/if/v1/pms/deliveries"
BATCH = "PU20270118-17"


def mat_row(bom_serl: int = 7, unit_no: str = "MFW-1-02", **kw) -> dict:
    """ERP `build_payload`가 보내는 행 모양 그대로(키 이름, 수량은 문자열, 조달구분은 `{code, name}`, 등급·출처는 정수). 기본값은 시연의 고압 헤더 가공품."""
    row = {"bom_serl": bom_serl, "unit_no": unit_no, "item_no": "HDR-T-01", "item_name": "고압 헤더 가공품", "spec": "SA-516 Gr.70", "unit": "EA",
           "supply_kind": {"code": "7010003", "name": "전용자재"}, "need_qty": "1", "stage": "발주", "req_qty": "1", "appr_qty": "1", "po_qty": "1",
           "dlv_qty": "0", "in_qty": "0", "last_po_no": "PO-2026-0112", "vendor_name": "대성정밀(주)", "orig_due_date": "2026-12-28",
           "cur_due_date": "2027-01-22", "delay_days": 0, "sec_grade": 2, "data_origin": 1}
    row.update(kw)
    return row


def post_mat(client, raw_key, pjt_no, rows, *, batch_id: str = BATCH, end: bool | int = True, request_id=None):
    """ERP 본문 그대로: `{kind, batch_id, pjt_no, rows, batch_end: {batch_id, row_count}}`. `end`가 정수면 그 값을 행 수로 적는다, False면 끝 표시 없음."""
    body = {"kind": "materials", "batch_id": batch_id, "pjt_no": pjt_no, "rows": rows}
    if end is not False:
        body["batch_end"] = {"batch_id": batch_id, "row_count": len(rows) if end is True else end}
    raw = json.dumps(body, ensure_ascii=False).encode()
    return client.post(PQ, content=raw, headers=sign_headers("erp-to-pms", derive_sign_key(raw_key), raw, method="POST", url=PQ,
                                                          request_id=request_id))


def ship_row(inv_no: str = "INV-T-0042", serl: int = 1, seq: int = 1, kind: str = "출고", unit_no: str | None = "MFW-1-01", item_no: str | None = None,
             qty: str = "1", deliv_date: str = "2026-12-15", **kw) -> dict:
    row = {"inv_no": inv_no, "inv_serl": serl, "seq_no": seq, "ship_kind": kind, "unit_no": unit_no, "item_no": item_no if item_no is not None else unit_no,
           "item_name": "HRSG 1호기", "deliv_date": deliv_date, "qty": qty}
    row.update(kw)
    return row


def post_ship(client, raw_key, rows, *, erp_pjt_no: str = "MFW-1", request_id=None, **extra):
    body = {"erp_pjt_no": erp_pjt_no, "sec_grade": 2, "data_origin": 1, "rows": rows, **extra}
    raw = json.dumps(body, ensure_ascii=False).encode()
    return client.post(SH, content=raw, headers=sign_headers("erp-to-pms", derive_sign_key(raw_key), raw, method="POST", url=SH,
                                                          request_id=request_id))


def add_deliv_items(s, w, *, spare: bool = False):
    """납품품목: 1·2호기의 호기 품목 행(품번 = 호기번호). `spare`면 2호기 예비품 행(품번 `SPARE-01`)도."""
    from pms.modules.mf.models import MfDelivItem

    rows = []
    for i, key in enumerate(("u1", "u2"), start=1):
        rows.append(MfDelivItem(pjt_seq=w["pjt"], erp_serl=i, unit_seq=w[key], item_no=f"{w['no']}-0{i}", item_name=f"HRSG {i}호기", qty=1,
                                delivered_qty=0, deliv_plan_date=D(2027, 3, 31), orig_deliv_date=D(2027, 3, 31), is_unit_item=True))
    if spare:
        rows.append(MfDelivItem(pjt_seq=w["pjt"], erp_serl=3, unit_seq=w["u2"], item_no="SPARE-01", item_name="예비 튜브", qty=10, delivered_qty=0,
                                deliv_plan_date=D(2027, 3, 31), orig_deliv_date=D(2027, 3, 31), is_unit_item=False))
    s.add_all(rows)
    s.flush()
    return {r.erp_serl: r.deliv_seq for r in rows}


def add_procure(s, w, *, proc_to=D(2026, 12, 31)) -> dict:
    """STAGE `조달` 아래 조달 작업 `[2호기] 가공품 입고`(계획완료 12-31, 담당 `dev`)를 더한다. 반환 `{proc_key, proc_seq, use_key, use_seq}`(소요 작업 = 4.5.2 조립)."""
    from sqlalchemy import select as sel

    from pms.modules.pj.models import WbTask

    from ..pj.pjkit import assign

    root_task = s.scalars(sel(WbTask).where(WbTask.pjt_seq == w["pjt"], WbTask.parent_seq.is_(None))).one()
    stage = mk(s, w["pjt"], None, root_task, typ="STAGE", stage="조달")
    stage.is_leaf, stage.disp_id = False, 3
    proc = mk(s, w["pjt"], "[2호기] 가공품 입고", stage, frm=D(2026, 12, 1), to=proc_to, proc="구매", unit_seq=w["u2"])
    proc.disp_id = 36
    assign(s, proc, w["dev"])
    use = s.get(WbTask, w["tseq"][2])
    use.plan_from, use.plan_to = D(2027, 1, 4), D(2027, 1, 17)
    s.flush()
    return {"proc_key": proc.task_key, "proc_seq": proc.task_seq, "use_key": use.task_key, "use_seq": use.task_seq}


def add_ship_milestone(s, w, unit_key: str, *, fc_to: date, plan_to: date | None = None):
    """호기의 출하 마일스톤(공정 `출하`, 마일스톤). 02 `unit_forecast`가 읽는 예상완료 `fc_to`를 직접 둔다(`recalc_forecast`를 돌리지 않는다)."""
    from sqlalchemy import select as sel

    from pms.modules.pj.models import WbTask

    root_task = s.scalars(sel(WbTask).where(WbTask.pjt_seq == w["pjt"], WbTask.parent_seq.is_(None))).one()
    t = mk(s, w["pjt"], f"[{unit_key[-1]}호기] 출하", root_task, ms=True, proc="출하", unit_seq=w[unit_key], to=plan_to or fc_to, frm=plan_to or fc_to)
    t.fc_to, t.fc_from = fc_to, fc_to
    s.flush()
    return t


def set_unit_due(s, w, unit_key: str, due: date):
    u = s.get(MfUnit, w[unit_key])
    u.deliv_plan_date = due
    s.flush()
