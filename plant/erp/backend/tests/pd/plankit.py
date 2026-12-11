"""생산의뢰·주간생산계획·작업지시 테스트와 다음 묶음(작업실적·생산입고)이 같이 쓰는 도우미.

```python
from .plankit import make_producible_item, make_bom_row, setup_mes, dispatch_mes, make_plan, make_workorders
mes = setup_mes(db)                                   # 가짜 MES(받은 (경로, 본문) 목록). 응답은 handler로 바꾼다
item = make_producible_item(db, "TPL-001")            # CWELD(공정 순서 10 P50, 20 P70) 품목 + 기본 워크센터 + 생산사업장별생산품목
plan = make_plan(admin, db, item, qty="10")           # 직접 입력 계획을 저장 → 확정까지 (`confirm=False`면 저장만)
wos = make_workorders(admin, db, plan)                # 작업지시생성까지 → [PdWorkorder 값 사전 …] (순서대로)
dispatch_mes(db)                                      # IF-MES-02만 보낸다(응답을 반영하는 `_on_response`가 돈다)
```
시연 seed에는 품목별공정흐름유형·제품별공정별워크센터·생산사업장별생산품목이 없어(04 3.4절 끝 표는 시연 seed 몫) 여기서 만든다.
번호는 시연과 겹치지 않게 `T…`로 짓는다. 테스트는 자기가 만든 행만 본다.
"""

from __future__ import annotations

import json
import uuid
from datetime import date
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select

from plant_common import clock, context as ctxmod
from plant_common.codes import code
from plant_common.integration import accounts, client as ifclient
from plant_common.integration.outbox import dispatch_due
from plant_common.integration.signing import derive_sign_key, sign_headers

from erp.modules.da.models import DaBizUnit, DaDept, DaUnit
from erp.modules.hr.models import HrEmp
from erp.modules.ifm.models import IfAccount, IfOutbox
from erp.modules.pd.models import (
    PdItemProcWc, PdMatInput, PdPlan, PdRoutingStep, PdRoutingType, PdSiteItem, PdWorkcenter, PdWorkLabor, PdWorkorder, PdWorkResult,
)
from erp.modules.pd.services import attach_item_routing
from erp.modules.pj.models import PjBom

from .pdhelp import make_item

REQ = "/api/v1/pd/FrmWPDReq"
PLAN = "/api/v1/pd/FrmWPDPlan"
WOL = "/api/v1/pd/FrmWPDWorkOrderList"
# 시험용 기본 워크센터(공정 코드 → 워크센터 코드). 04 seed 워크센터를 쓴다
WC_OF_PROC = {"P50": "WC150", "P70": "WC170"}


def ok(r, status: int = 200):
    assert r.status_code == status, r.text
    return r.json()


def sys_ctx():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="test")


def biz_unit(s) -> DaBizUnit:
    return s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).first()


def dept_seq(s) -> int:
    return s.scalars(select(DaDept).order_by(DaDept.dept_seq)).first().dept_seq


def emp_seq(s) -> int:
    return s.scalars(select(HrEmp).order_by(HrEmp.emp_seq)).first().emp_seq


def make_producible_item(db, item_no: str, *, routing_cd: str = "CWELD", with_wc: bool = True, site: bool = True,
                         final_insp: bool = False, std_times: dict[int, int] | None = None, sec_grade: int | None = None) -> int:
    """사내제작 품목 + 공정흐름유형 + (순서별 기본 워크센터) + (생산사업장별생산품목). `item_seq`를 돌려준다."""
    with sys_ctx(), db() as s:
        item_seq = make_item(s, item_no, f"시험 제작품 {item_no}")
        if sec_grade is not None:
            from erp.modules.da.models import DaItem

            s.get(DaItem, item_seq).sec_grade = sec_grade
        rt = s.scalars(select(PdRoutingType).where(PdRoutingType.routing_cd == routing_cd)).one()
        attach_item_routing(s, item_seq=item_seq, routing_seq=rt.routing_seq)
        steps = list(s.scalars(select(PdRoutingStep).where(PdRoutingStep.routing_seq == rt.routing_seq).order_by(PdRoutingStep.step_no)))
        wcs = {w.wc_cd: w for w in s.scalars(select(PdWorkcenter))}
        if with_wc:
            from erp.modules.pd.models import PdProc

            for st in steps:
                proc = s.get(PdProc, st.proc_seq)
                s.add(PdItemProcWc(item_seq=item_seq, routing_seq=rt.routing_seq, step_no=st.step_no,
                                   wc_seq=wcs[WC_OF_PROC.get(proc.proc_cd, "WC150")].wc_seq, is_default=True,
                                   std_time_min=(std_times or {}).get(st.step_no)))
        if site:
            s.add(PdSiteItem(biz_unit_seq=biz_unit(s).biz_unit_seq, item_seq=item_seq, routing_seq=rt.routing_seq,
                             prod_dept_seq=dept_seq(s), in_wh_seq=None, is_final_insp=final_insp, is_auto_in=False))
        s.flush()
        return item_seq


def make_bom_row(db, pjt_seq: int, item_seq: int, *, serl: int = 1, total: str = "10", unit_seq: int | None = None,
                 proc: str = "사내제작", in_req: date | None = date(2027, 1, 31), **kw) -> None:
    """02 재료자원 행을 DB에 직접 넣는다(재료자원 화면이 없는 동안, 03의 pu_helpers.bom과 같은 방식)."""
    with sys_ctx(), db() as s:
        ea = s.scalars(select(DaUnit).where(DaUnit.unit_cd == "EA")).one()
        s.add(PjBom(pjt_seq=pjt_seq, serl=serl, bom_level=f"1.{serl}", item_seq=item_seq, total_qty=Decimal(total),
                    progress_qty=Decimal(0), progress_cd=code("1019", "미진행", session=s), pur_unit_seq=ea.unit_seq,
                    proc_cd=code("7010", proc, session=s), unit_seq=unit_seq, in_req_date=in_req, **kw))


def req_head(db, **kw) -> dict:
    with db() as s:
        return {"biz_unit_seq": biz_unit(s).biz_unit_seq, "req_date": clock.today().isoformat(), "req_dept_seq": dept_seq(s),
                "req_emp_seq": emp_seq(s), **kw}


def unit_of(db, item_seq: int) -> int:
    from erp.modules.da.models import DaItem

    with db() as s:
        return s.get(DaItem, item_seq).base_unit_seq


def req_row(db, item_seq: int, qty: str = "10", **kw) -> dict:
    return {"_state": "A", "item_seq": item_seq, "unit_cd": unit_of(db, item_seq), "req_qty": qty, "due_date": "2027-01-15", **kw}


def save_req(c, db, rows: list[dict], **hkw):
    return c.post(f"{REQ}/save", json={"head": req_head(db, **hkw), "sheets": {"items": rows}})


def open_req(c, req_seq: int) -> dict:
    return ok(c.post(f"{REQ}/query", json={"cond": {}, "key": {"req_seq": req_seq}}))


# ---------------------------------------------------------------- 계획·작업지시

def plan_row(db, item_seq: int, qty: str = "10", **kw) -> dict:
    with db() as s:
        bu = biz_unit(s).biz_unit_seq
    return {"_state": "A", "biz_unit_seq": bu, "item_seq": item_seq, "plan_qty": qty, "plan_start": "2027-01-04",
            "plan_end": "2027-01-15", "due_date": "2027-01-20", **kw}


def save_plans(c, rows: list[dict]):
    return c.post(f"{PLAN}/save", json={"head": None, "sheets": {"sheet1": rows}})


def list_plans(c, **cond) -> list[dict]:
    return ok(c.post(f"{PLAN}/query", json={"cond": cond}))["sheets"]["sheet1"]["rows"]


def plan_by_no(c, plan_no: str) -> dict:
    return next(r for r in list_plans(c, plan_no=plan_no))


def action(c, prog: str, act: str, rows: list[dict] | None = None, params: dict | None = None, status: int = 200):
    r = c.post(f"/api/v1/pd/{prog}/actions/{act}", json={"rows": rows or [], "params": params or {}})
    return ok(r, status) if status == 200 else r


def make_plan(c, db, item_seq: int, qty: str = "10", *, confirm: bool = True, **kw) -> dict:
    """직접 입력 계획 한 건을 저장하고(`confirm`이면 확정까지) 계획 행(조회 응답)을 돌려준다."""
    before = {r["plan_no"] for r in list_plans(c)}
    ok(save_plans(c, [plan_row(db, item_seq, qty, **kw)]))
    row = next(r for r in list_plans(c) if r["plan_no"] not in before)
    if confirm:
        res = action(c, "FrmWPDPlan", "confirm", [row])
        assert res["result"]["done"] == 1, res
        row = plan_by_no(c, row["plan_no"])
    return row


def make_workorders(c, db, plan_row_: dict) -> list[dict]:
    res = action(c, "FrmWPDPlan", "create_wo", [plan_row_])
    assert res["result"]["done"] == 1, res
    return workorders(db, plan_row_["plan_seq"])


def workorders(db, plan_seq: int) -> list[dict]:
    with db() as s:
        return [{c.name: getattr(w, c.name) for c in PdWorkorder.__table__.columns}
                for w in s.scalars(select(PdWorkorder).where(PdWorkorder.plan_seq == plan_seq).order_by(PdWorkorder.step_no))]


def set_wo(db, wo_seq: int, **kw) -> None:
    with sys_ctx(), db() as s:
        w = s.get(PdWorkorder, wo_seq)
        for k, v in kw.items():
            setattr(w, k, v)


def add_result(db, wo_seq: int, *, good: str = "0", canceled: bool = False, no: str = "WR202701050001") -> int:
    """작업실적 한 줄을 DB에 직접 넣는다(실적 화면은 다음 묶음). `result_seq`."""
    with sys_ctx(), db() as s:
        w = s.get(PdWorkorder, wo_seq)
        r = PdWorkResult(result_no=no, source=code("6013", "MES", session=s), work_date=date(2027, 1, 5), wo_seq=wo_seq,
                         wc_seq=w.wc_seq, proc_seq=w.proc_seq, item_seq=w.item_seq, prod_qty=Decimal(good), good_qty=Decimal(good),
                         bad_qty=Decimal(0), is_canceled=canceled, biz_unit_seq=w.biz_unit_seq)
        s.add(r)
        s.flush()
        return r.result_seq


# ---------------------------------------------------------------- 가짜 MES

def setup_mes(db, handler=None) -> list:
    """가짜 MES를 건다(받은 호출은 `(경로, 본문)` 목록). 응답은 `handler(req)`(없으면 200)."""
    calls: list = []
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-mes")).one()
        a.base_url = "http://mes.test"
        accounts.input_key(a, "mes-issued-key-0123456789abc")

    def _h(req):
        calls.append((req.url.path, json.loads(req.content.decode())))
        if handler:
            return handler(req)
        return httpx.Response(200, json={"result": "ok", "processed": 1, "skipped": 0, "held": 0, "errors": [], "warnings": []})

    ifclient.set_transport(httpx.MockTransport(_h))
    return calls


def dispatch_mes(db) -> None:
    """IF-MES-02 대기 건만 보낸다(다른 인터페이스의 대기 건은 취소해 둔다)."""
    with sys_ctx(), db() as s:
        wait = code("1010", "대기", session=s)
        for o in s.scalars(select(IfOutbox).where(IfOutbox.state == wait, IfOutbox.if_no != "IF-MES-02")):
            o.state = code("1010", "취소", session=s)
    with sys_ctx():
        dispatch_due()


def mes02(db, wo_no: str | None = None, state: str | None = None) -> list[dict]:
    """IF-MES-02 대기열 행(본문을 풀어서). 생성 순서대로."""
    with db() as s:
        q = select(IfOutbox).where(IfOutbox.if_no == "IF-MES-02").order_by(IfOutbox.outbox_seq)
        out = []
        for o in s.scalars(q):
            if wo_no and o.if_key != wo_no:
                continue
            if state and o.state != code("1010", state, session=s):
                continue
            out.append({"state": o.state, "if_key": o.if_key, "payload": json.loads(o.payload), "sec_grade": o.sec_grade,
                        "src_seq": o.src_seq, "last_error": o.last_error})
        return out


def plan_obj(db, plan_seq: int) -> dict:
    with db() as s:
        p = s.get(PdPlan, plan_seq)
        return {c.name: getattr(p, c.name) for c in PdPlan.__table__.columns}


def wo_obj(db, wo_seq: int) -> dict | None:
    with db() as s:
        w = s.get(PdWorkorder, wo_seq)
        return None if w is None else {c.name: getattr(w, c.name) for c in PdWorkorder.__table__.columns}


# ---------------------------------------------------------------- 작업실적 (5.4절 묶음이 만들고 다음 묶음(재작업·생산입고)이 같이 쓴다)
#
# ```python
# from .plankit import mes_in, result_body, labor_body, input_body, prod_in_body, add_wbs, result_of, labors_of, inputs_of, pms06, emp_no
# def test_x(mes_in, db): r = mes_in(RESULT_PATH, result_body(wo_no, "WR202701050001", 1, good="1"))
# ```
# 번호는 MES 형식(`WR` + YYYYMMDD + 4)이고 시연과 겹치지 않게 `WR2027…`로 짓는다.

RESULT = "/api/v1/pd/FrmWPDWorkResult"
RESULT_LIST = "/api/v1/pd/FrmWPDWorkResultList"
LABOR_LIST = "/api/v1/pd/FrmWPDWorkLaborList"
MAT_STATUS = "/api/v1/pd/FrmWPDMatInputStatus"
BAD_LIST = "/api/v1/pd/FrmWPDBadQtyList"
RESULT_PATH = "/if/v1/erp/mes/work-results"
LABOR_PATH = "/if/v1/erp/mes/labor"
INPUT_PATH = "/if/v1/erp/mes/material-inputs"
PRODIN_PATH = "/if/v1/erp/mes/prod-in-targets"


@pytest.fixture()
def mes_in(client, db):
    """`mes_in(경로, 본문, request_id=None) -> 응답`. MES가 ERP의 `/if/v1/erp/mes/…`를 서명해 부른다(계정 mes-to-erp)."""
    with db() as s:
        raw = accounts.issue_key(s.scalars(select(IfAccount).where(IfAccount.account_id == "mes-to-erp")).one())
    sk = derive_sign_key(raw)

    def call(path: str, payload, request_id: str | None = None):
        body = json.dumps(payload, ensure_ascii=False).encode()
        h = sign_headers("mes-to-erp", sk, body, method="POST", url=path, request_id=request_id or str(uuid.uuid4()))
        return client.post(path, content=body, headers=h)

    return call


def result_body(wo_no: str, result_no: str = "WR202701050001", seq: int = 1, *, good: str = "0", bad: str = "0", prod: str | None = None,
                proc_done: bool = True, work_date: str = "2027-01-05", **kw) -> dict:
    """IF-MES-03 본문(MES 03 9.3절의 키 그대로). 생산수량은 양품 + 불량이 기본이다."""
    prod = prod if prod is not None else str(Decimal(good) + Decimal(bad))
    return {"result_no": result_no, "seq_no": seq, "is_canceled": False, "wo_no": wo_no, "proc_cd": None, "wc_cd": None,
            "work_date": work_date, "prod_qty": prod, "good_qty": good, "bad_qty": bad, "defect_type_cd": None, "lot_no": None,
            "rep_emp_no": None, "start_at": f"{work_date}T08:00:00", "end_at": f"{work_date}T10:00:00", "work_min": 120, "worker_cnt": 2,
            "labor_hr": "4", "is_proc_done": proc_done, "close_kind": "정상", **kw}


def labor_body(result_no: str, wo_no: str, emp_no_: str, minutes: int = 120, result_seq_no: int = 1, **kw) -> dict:
    """IF-MES-04 본문(MES 03 9.4절). 작업공수는 비우면 분 ÷ 60이다."""
    return {"result_no": result_no, "wo_no": wo_no, "emp_no": emp_no_, "work_min": minutes, "worker_cnt": 2,
            "labor_hr": str(round(minutes / 60, 5)), "result_seq_no": result_seq_no, **kw}


def input_body(result_no: str, wo_no: str, item_no: str, qty: str, seq: int = 1, *, lot_no: str | None = None, **kw) -> dict:
    """IF-MES-06 본문(MES 03 9.6절)."""
    return {"result_no": result_no, "wo_no": wo_no, "seq_no": seq, "item_no": item_no, "lot_no": lot_no, "input_qty": qty, "unit_cd": "EA",
            "heat_no": None, "ref_text": None, **kw}


def prod_in_body(result_no: str, seq: int = 1, kind: str = "대상", **kw) -> dict:
    """IF-MES-05 ② 생산입고 대상 본문(MES 03 9.5절)."""
    return {"result_no": result_no, "seq_no": seq, "target_kind": kind, "wo_no": None, "item_no": None, "good_qty": None, "lot_no": None,
            "pjt_no": None, "unit_no": None, "proc_done_at": None, **kw}


def emp_no(db, n: int = 0) -> str:
    with db() as s:
        return list(s.scalars(select(HrEmp).order_by(HrEmp.emp_seq)))[n].emp_no


def add_wbs(db, pjt_seq: int, name: str = "시험 작업", order: str = "1.1") -> str:
    """02 `pj_wbs` 작업 하나를 직접 넣고 작업 키(GUID)를 돌려준다(WBS 화면은 PMS 수신 전용이라 시험은 직접 넣는다)."""
    from erp.modules.pj.models import PjWbs

    key = str(uuid.uuid4())
    with sys_ctx(), db() as s:
        s.add(PjWbs(pjt_seq=pjt_seq, wbs_key=key, wbs_order=order, wbs_name=name, task_type="TASK", is_leaf=True, is_deleted=False))
    return key


def result_of(db, result_no: str) -> dict | None:
    with db() as s:
        r = s.scalars(select(PdWorkResult).where(PdWorkResult.result_no == result_no)).first()
        return None if r is None else {c.name: getattr(r, c.name) for c in PdWorkResult.__table__.columns}


def labors_of(db, result_seq: int) -> list[dict]:
    with db() as s:
        return [{c.name: getattr(r, c.name) for c in PdWorkLabor.__table__.columns}
                for r in s.scalars(select(PdWorkLabor).where(PdWorkLabor.result_seq == result_seq).order_by(PdWorkLabor.emp_seq))]


def inputs_of(db, result_seq: int) -> list[dict]:
    with db() as s:
        return [{c.name: getattr(r, c.name) for c in PdMatInput.__table__.columns}
                for r in s.scalars(select(PdMatInput).where(PdMatInput.result_seq == result_seq).order_by(PdMatInput.serl))]


def pms06(db, state: str | None = None) -> list[dict]:
    """IF-PMS-06 대기열 행(본문을 풀어서). 생성 순서대로."""
    with db() as s:
        out = []
        for o in s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-06").order_by(IfOutbox.outbox_seq)):
            if state and o.state != code("1010", state, session=s):
                continue
            out.append({"state": o.state, "if_key": o.if_key, "payload": json.loads(o.payload), "sec_grade": o.sec_grade})
        return out


def set_site(db, item_seq: int, **kw) -> None:
    """생산사업장별생산품목의 최종검사·자동입고·입고창고를 바꾼다."""
    with sys_ctx(), db() as s:
        for site in s.scalars(select(PdSiteItem).where(PdSiteItem.item_seq == item_seq)):
            for k, v in kw.items():
                setattr(site, k, v)


# ---------------------------------------------------------------- 생산입고·재작업지시 (5.4.8~5.4.10절 묶음이 만들고 뒤 묶음이 같이 쓴다)
#
# ```python
# from .plankit import PROD_IN, PROD_IN_WAIT, REWORK, default_wh, recv_result, prod_in_docs
# set_site(db, item, in_wh_seq=default_wh(db))            # 생산입고기본창고
# recv_result(mes_in, wo, "WR202701050001", good="10")    # 최종 공정 실적(IF-MES-03)을 받는다 → 입고대기
# ```

PROD_IN = "/api/v1/pd/FrmWPDProdIn"
PROD_IN_WAIT = "/api/v1/pd/FrmWPDProdInWait"
REWORK = "/api/v1/pd/FrmWPDRework"


def default_wh(db) -> int:
    """사업단위 P1의 창고 하나(생산입고기본창고·입고 창고로 쓴다)."""
    from erp.modules.da.models import DaWh

    with db() as s:
        return s.scalars(select(DaWh).where(DaWh.biz_unit_seq == biz_unit(s).biz_unit_seq, DaWh.use_yn == True)  # noqa: E712
                         .order_by(DaWh.wh_cd)).first().wh_seq


def recv_result(mes_in, wo: dict, no: str = "WR202701050001", seq: int = 1, *, good: str = "10", **kw) -> dict:
    """IF-MES-03으로 실적 한 건을 받는다(응답 본문). 최종 공정 작업지시의 실적이면 입고대기가 된다."""
    r = mes_in(RESULT_PATH, result_body(wo["wo_no"], no, seq, good=good, **kw))
    assert r.status_code == 200, r.text
    return r.json()


def prod_in_docs(db, result_seq: int) -> list[dict]:
    """그 실적의 생산입고 명세(머리 값 포함), 줄 순서대로."""
    from erp.modules.pd.models import PdProdIn, PdProdInRow

    with db() as s:
        out = []
        for r in s.scalars(select(PdProdInRow).where(PdProdInRow.result_seq == result_seq).order_by(PdProdInRow.prod_in_seq, PdProdInRow.serl)):
            h = s.get(PdProdIn, r.prod_in_seq)
            out.append({**{c.name: getattr(r, c.name) for c in PdProdInRow.__table__.columns},
                        "head": {c.name: getattr(h, c.name) for c in PdProdIn.__table__.columns}})
        return out
