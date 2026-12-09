"""IF-PMS-08 자재 조달 현황 송신 (ERP 03 9.1절, 연동 계약 4.2절): 예약 작업 `IF-PMS-08.PROCURE`와 대기열 본문."""

from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from plant_common import clock
from plant_common.codes import code
from plant_common.integration.outbox import dispatch_due
from plant_common.jobs import JOBS, run_job, run_task_now

from erp.modules.da.models import DaUnit
from erp.modules.ifm.models import IfOutbox
from erp.modules.pj.models import PjBom
from erp.modules.pu.models import PuPoRow
from erp.modules.sy.models import SyJob, SyJobRun

from tests.hr.orghelp import outbox_rows
from tests.pj.projectkit import setup_pms

from .pu_helpers import (
    biz_unit, bom, ctx, cust, item, make_appro, make_delv, make_in, make_po, make_request, pj_unit, project, unit_ea,
)

TODAY = clock.today()


@pytest.fixture()
def env(db):
    with ctx(), db() as s:
        p = project(s)
        p.sec_grade, p.data_origin = 3, 1
        u1, u2 = pj_unit(s, p.pjt_seq, 1), pj_unit(s, p.pjt_seq, 2)
        unit, c1 = unit_ea(s).unit_seq, cust(s, 0)
        it1, it2 = item(s, "송신 튜브"), item(s, "송신 판재")
        it1.sec_grade, it2.sec_grade = 2, 1
        bom(s, p.pjt_seq, it1.item_seq, serl=1, total="100", proc_cd=code("7010", "전용자재"), unit_seq=u1.unit_seq)
        bom(s, p.pjt_seq, it2.item_seq, serl=2, total="10", proc_cd=code("7010", "공용자재"))
        rq = make_request(s, pjt_seq=p.pjt_seq, item_seq=it1.item_seq, unit_code=unit, qty="100", unit_seq=u1.unit_seq, bom_serl=1,
                          cust_seq=c1.cust_seq)
        ap = make_appro(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=it1.item_seq, unit_code=unit, cust_seq=c1.cust_seq, qty="100", req_key=rq)
        po = make_po(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=it1.item_seq, unit_code=unit, cust_seq=c1.cust_seq, qty="100",
                     due=TODAY - timedelta(days=3), appro_key=ap, po_date=TODAY - timedelta(days=15), no="PUPOIF0001")
        s.get(PuPoRow, po).orig_due_date = TODAY - timedelta(days=13)
        dv = make_delv(s, po_key=po, qty="60", cust_seq=c1.cust_seq, item_seq=it1.item_seq, unit_code=unit, pjt_seq=p.pjt_seq,
                       unit_seq=u1.unit_seq, delv_date=TODAY - timedelta(days=6))
        make_in(s, delv_key=dv, qty="50", cust_seq=c1.cust_seq, item_seq=it1.item_seq, unit_code=unit, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq)
        return {"pjt": p.pjt_seq, "pjt_no": p.pjt_no, "u1": u1.unit_seq, "u1_no": u1.unit_no, "bu": biz_unit(s).biz_unit_seq,
                "i1": it1.item_no, "c1": c1.cust_name, "unit_name": s.get(DaUnit, unit).unit_name}


def mine(db, env):
    return [o for o in outbox_rows(db, "IF-PMS-08") if o["key"] == f"MAT:{env['pjt_no']}"]


def test_job_registered_and_scheduled(db):  # 9.1 매일 예약
    assert "IF-PMS-08.PROCURE" in JOBS
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "IF-PMS-08.PROCURE")).one()
        assert j.job_name == "조달 현황 송신(PMS)" and str(j.run_time) == "02:30:00"


def test_job_enqueues_one_message_per_project_with_contract_items(db, env):  # 9.1 본문 항목: 연동 계약 4.2절 IF-PMS-08 자재
    run = run_task_now("IF-PMS-08.PROCURE")
    with db() as s:
        r = s.get(SyJobRun, run)
        assert r.erp_result == "성공" and r.processed_count == 2  # 이 프로젝트 줄 2개(호기 지정 1 + 호기 공통 1)
    msgs = mine(db, env)
    assert len(msgs) == 1
    body = msgs[0]["payload"]
    assert body["kind"] == "materials" and body["pjt_no"] == env["pjt_no"] and body["batch_id"].startswith(f"PU{TODAY:%Y%m%d}-")
    assert body["batch_end"] == {"batch_id": body["batch_id"], "row_count": 2} and len(body["rows"]) == 2
    r1 = [x for x in body["rows"] if x["bom_serl"] == 1][0]
    assert set(r1) == {"bom_serl", "unit_no", "item_no", "item_name", "spec", "unit", "supply_kind", "need_qty", "stage", "req_qty", "appr_qty",
                       "po_qty", "dlv_qty", "in_qty", "last_po_no", "vendor_name", "orig_due_date", "cur_due_date", "delay_days", "sec_grade",
                       "data_origin"}
    assert r1["unit_no"] == env["u1_no"] and r1["item_no"] == env["i1"] and r1["item_name"] == "송신 튜브" and r1["spec"] == "규격X"
    assert r1["unit"] == env["unit_name"] and r1["supply_kind"] == {"code": code("7010", "전용자재"), "name": "전용자재"}
    assert (r1["need_qty"], r1["req_qty"], r1["appr_qty"], r1["po_qty"], r1["dlv_qty"], r1["in_qty"]) == ("100", "100", "100", "100", "60", "50")
    assert r1["stage"] == "입고" and r1["last_po_no"] == "PUPOIF0001" and r1["vendor_name"] == env["c1"]
    assert r1["orig_due_date"] == (TODAY - timedelta(days=13)).isoformat() and r1["cur_due_date"] == (TODAY - timedelta(days=3)).isoformat()
    assert r1["delay_days"] == 3 and r1["sec_grade"] == 3 and r1["data_origin"] == 1  # 7.13 프로젝트와 품목 중 높은 쪽
    r2 = [x for x in body["rows"] if x["bom_serl"] == 2][0]
    assert r2["unit_no"] == "" and r2["stage"] == "요청 전" and r2["need_qty"] == "10" and r2["cur_due_date"] is None and r2["last_po_no"] is None
    with db() as s:
        ob = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-08", IfOutbox.if_key == f"MAT:{env['pjt_no']}")).one()
        assert (ob.src_table, ob.src_seq, ob.sec_grade, ob.job_run_seq) == ("pj_project", env["pjt"], 3, run)


def test_dispatch_to_pms_path_and_same_key_replaced(db, env):  # 연동 계약 6절: 주소, 같은 연동 키의 대기 건은 새 건으로 대체
    calls = setup_pms(db)
    run_task_now("IF-PMS-08.PROCURE")
    run_task_now("IF-PMS-08.PROCURE")
    waiting = [o for o in mine(db, env) if o["state"] == code("1010", "대기")]
    assert len(waiting) == 1 and len(mine(db, env)) == 2  # 앞 건은 취소됐다
    st = dispatch_due()
    assert st.failed == 0
    assert {p for p, _ in calls} == {"/if/v1/pms/procurement-quality"}
    sent = [b for _, b in calls if b["pjt_no"] == env["pjt_no"]]
    assert len(sent) == 1 and sent[0]["batch_end"]["row_count"] == 2


def test_empty_batch_only_for_projects_sent_before(db, env):  # 일 배치: 줄이 없어져도 전에 보낸 프로젝트는 끝 표시(행 0)를 보낸다
    run_task_now("IF-PMS-08.PROCURE")
    with ctx(), db() as s:
        s.execute(delete(PjBom).where(PjBom.pjt_seq == env["pjt"]))
    run_task_now("IF-PMS-08.PROCURE")
    last = mine(db, env)[-1]["payload"]
    assert last["rows"] == [] and last["batch_end"]["row_count"] == 0 and last["pjt_no"] == env["pjt_no"]
    with ctx(), db() as s:  # 한 번도 보낸 적 없고 줄도 없는 프로젝트는 보내지 않는다
        other = project(s)
    run_task_now("IF-PMS-08.PROCURE")
    assert [o for o in outbox_rows(db, "IF-PMS-08") if o["key"] == f"MAT:{other.pjt_no}"] == []


def test_manual_run_for_one_project(db, env):  # params.pjt_seq: 그 프로젝트만 다시
    with db() as s:
        job_seq = s.scalars(select(SyJob).where(SyJob.task_name == "IF-PMS-08.PROCURE")).one().job_seq
    before = len(outbox_rows(db, "IF-PMS-08"))
    run = run_job(job_seq, manual_by=1, params={"pjt_seq": env["pjt"]})
    after = outbox_rows(db, "IF-PMS-08")
    assert len(after) == before + 1 and after[-1]["key"] == f"MAT:{env['pjt_no']}"
    with db() as s:
        assert s.get(SyJobRun, run).processed_count == 2


def test_draft_project_not_sent(db):  # 확정되지 않은 프로젝트의 재료자원은 보내지 않는다
    with ctx(), db() as s:
        d = project(s, status="작성")
        it = item(s)
        bom(s, d.pjt_seq, it.item_seq, serl=1, total="5", proc_cd=code("7010", "전용자재"))
    run_task_now("IF-PMS-08.PROCURE")
    assert [o for o in outbox_rows(db, "IF-PMS-08") if o["key"] == f"MAT:{d.pjt_no}"] == []
