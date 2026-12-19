"""조직·사원 동기화 (ERP 01 9.1~9.4절, 4.8절): IF-GW-01·IF-PMS-01 매일 작업과 대기열 본문. IF-MES-01.DAILY는 `tests/ifm/test_mes_daily.py`."""

import json
from datetime import datetime, timedelta

import httpx
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.integration import accounts, client as ifclient
from plant_common.integration.outbox import dispatch_due
from plant_common.jobs import JOBS, run_task_now

from erp.modules.da.models import DaBizUnit, DaDept
from erp.modules.hr import org_sync
from erp.modules.hr.models import HrEmp
from erp.modules.ifm.models import IfAccount
from erp.modules.sy.models import SyEnv, SyJob, SyJobRun

from tests.hr.orghelp import outbox_rows, seq_of_dept, seq_of_emp

N_BU, N_DEPT, N_EMP = 4, 21, 21  # 시연 seed: 사업단위 4, 부서 21, 사원 20(인사 담당 백다은 포함) + 외부직원 1


def _bundles(rows):
    out = {}
    for o in rows:
        out.setdefault(o["payload"].get("bundle") or next(k for k in ("biz_units", "depts", "emps") if k in o["payload"]), []).append(o)
    return out


def _env(db, key, value):
    with db() as s:
        s.scalars(select(SyEnv).where(SyEnv.env_key == key)).one().env_value = value


def test_jobs_registered_and_scheduled(db):
    assert {"HR.ORDER.APPLY", "IF-GW-01.DAILY", "IF-PMS-01.DAILY"} <= set(JOBS)
    assert "IF-MES-01.DAILY" in JOBS  # 여러 묶음에 걸쳐 있어 ifm/jobs/mes_master.py가 만든다(tests/ifm/test_mes_daily.py)
    with db() as s:
        times = {j.task_name: (j.job_name, str(j.run_time)) for j in s.scalars(select(SyJob))}
    assert times["HR.ORDER.APPLY"] == ("발령 반영", "00:05:00")
    assert times["IF-GW-01.DAILY"][1] == "02:00:00" and times["IF-PMS-01.DAILY"][1] == "02:10:00"


def test_gw_daily_first_run_sends_everything_then_only_changes(admin, db):
    now = clock.now()
    with clock.freeze(now + timedelta(minutes=5)):
        run = run_task_now("IF-GW-01.DAILY")
    with db() as s:
        r = s.get(SyJobRun, run)
        assert r.erp_result == "성공" and r.processed_count == N_BU + N_DEPT + N_EMP
    first = outbox_rows(db, "IF-GW-01")
    b = _bundles(first)
    assert {k: len(v) for k, v in b.items()} == {"biz-units": N_BU, "depts": N_DEPT, "employees": N_EMP}
    assert {o["payload"]["batch_kind"] for o in first} == {"전체"}  # 처음에는 모두
    last = max(o["seq"] for o in first)
    # 부서 하나만 고치면 다음 매일 작업은 그 행만 쌓는다(차분)
    with clock.freeze(now + timedelta(minutes=10)):
        d = next(x for x in admin.post("/api/v1/sy/FrmWSYDept/query", json={"cond": {"include_ended": True}}).json()["sheets"]["dept"]["rows"]
                 if x["dept_cd"] == "D630")
        assert admin.post("/api/v1/sy/FrmWSYDept/save", json={"head": None, "sheets": {"dept": [{**d, "_state": "U", "dept_name": "용접1팀"}]}}).status_code == 200
    saved_at_save = [o for o in outbox_rows(db, "IF-GW-01") if o["seq"] > last]
    assert [o["key"] for o in saved_at_save] == ["depts:D630"] and saved_at_save[0]["payload"]["batch_kind"] == "즉시"
    mid = max(o["seq"] for o in outbox_rows(db, "IF-GW-01"))
    with clock.freeze(now + timedelta(minutes=15)):
        run = run_task_now("IF-GW-01.DAILY")
    with db() as s:
        assert s.get(SyJobRun, run).processed_count == 1
    new = [o for o in outbox_rows(db, "IF-GW-01") if o["seq"] > mid]
    assert [o["key"] for o in new] == ["depts:D630"] and new[0]["payload"]["batch_kind"] == "매일"
    assert new[0]["payload"]["rows"][0]["dept_name"] == "용접1팀"
    # [전체재전송]: params.full이면 다시 모두
    from plant_common.jobs import run_job

    with db() as s:
        job_seq = s.scalars(select(SyJob).where(SyJob.task_name == "IF-GW-01.DAILY")).one().job_seq
    with clock.freeze(now + timedelta(minutes=20)):
        run = run_job(job_seq, manual_by=1, params={"full": True})
    with db() as s:
        assert s.get(SyJobRun, run).processed_count == N_BU + N_DEPT + N_EMP


def test_gw_daily_off_when_org_sync_disabled(db):
    _env(db, "SY_GW_ORG_SYNC", "0")
    run = run_task_now("IF-GW-01.DAILY")
    with db() as s:
        r = s.get(SyJobRun, run)
        assert r.processed_count == 0 and "꺼져" in (r.erp_detail or "")
    assert outbox_rows(db, "IF-GW-01") == []


def test_gw_target_biz_units(db):
    _env(db, "SY_GW_ORG_SYNC_BIZ_UNITS", "S1")  # 서울사무소만(9.2절: 조직도연결관리의 대상 사업단위)
    run_task_now("IF-GW-01.DAILY")
    keys = [o["key"] for o in outbox_rows(db, "IF-GW-01")]
    assert sorted(keys) == ["biz-units:S1", "depts:D200", "depts:D210", "depts:D220"]
    assert not [k for k in keys if k.startswith("employees:")]  # 서울사무소 소속 사원이 없다


def test_pms_daily_payload_and_resend_of_unprocessed_keys(db):
    with db() as s:
        # erp-to-pms는 seed에 있다(키는 운영 때 넣는다). 시험 주소와 키만 넣는다
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-pms")).one()
        a.base_url = "http://pms.test"
        accounts.input_key(a, "pms-issued-key-0123456789abc")
    calls = []

    def handler(req):
        body = req.content.decode()
        calls.append((req.url.path, json.loads(body)))
        errors = [{"key": "150012"}] if '"150012"' in body else []
        return httpx.Response(200, json={"result": "ok", "processed": 1, "errors": errors, "warnings": []})

    ifclient.set_transport(httpx.MockTransport(handler))
    now = clock.now()
    with clock.freeze(now + timedelta(minutes=5)):
        run = run_task_now("IF-PMS-01.DAILY")
    with db() as s:
        assert s.get(SyJobRun, run).processed_count == N_BU + N_DEPT + N_EMP
    with clock.freeze(now + timedelta(minutes=6)):
        st = dispatch_due()
    assert st.success == N_BU + N_DEPT + N_EMP and st.failed == 0
    assert {p for p, _ in calls} == {"/if/v1/pms/org-sync"}  # PMS 01 9.3절의 받는 주소
    order = [next(k for k in ("biz_units", "depts", "emps") if k in b) for _, b in calls]
    assert order == sorted(order, key=("biz_units", "depts", "emps").index)  # 사업단위 → 부서 → 사원
    body = next(b for _, b in calls if "emps" in b and b["emps"][0]["emp_no"] == "X250031")
    assert body["kind"] == "full"
    e = body["emps"][0]  # 9.3절 사원 항목
    assert set(e) == {"emp_no", "emp_name", "email", "dept_cd", "grade", "duty", "work_status", "employ_type", "cust_name",
                      "changed_at"} and e["cust_name"] == "한울산업(주)" and e["employ_type"]["name"] == "소속외근로자"
    d = next(b for _, b in calls if "depts" in b and b["depts"][0]["dept_cd"] == "D630")["depts"][0]
    assert set(d) == {"dept_cd", "dept_name", "up_dept_cd", "biz_unit_cd", "use_yn", "changed_at"} and d["up_dept_cd"] == "D600"
    # PMS가 150012를 처리하지 못했다고 돌려줬다 → 그 건에 표시
    marked = [o for o in outbox_rows(db, "IF-PMS-01") if (o["last_error"] or "").startswith("PMS 미처리:")]
    assert [o["key"] for o in marked] == ["employees:150012"] and marked[0]["last_error"] == "PMS 미처리: 150012"
    # 다음 매일 작업은 바뀐 것이 없어도 그 행을 다시 쌓는다
    mid = max(o["seq"] for o in outbox_rows(db, "IF-PMS-01"))
    with clock.freeze(now + timedelta(minutes=10)):
        run = run_task_now("IF-PMS-01.DAILY")
    new = [o for o in outbox_rows(db, "IF-PMS-01") if o["seq"] > mid]
    assert [o["key"] for o in new] == ["employees:150012"] and new[0]["payload"]["kind"] == "diff"
    after = [o for o in outbox_rows(db, "IF-PMS-01") if o["key"] == "employees:150012"][0]
    assert after["last_error"] == "PMS 재송신: 150012"  # 같은 건을 두 번 다시 쌓지 않는다
    with clock.freeze(now + timedelta(minutes=12)):
        run_task_now("IF-PMS-01.DAILY")
    assert len([o for o in outbox_rows(db, "IF-PMS-01") if o["seq"] > max(o2["seq"] for o2 in new)]) == 0
    _ = run


def test_row_items_per_interface(db):
    """9.2·9.4절 항목. 휴대전화는 어디에도 없다."""
    with db() as s:
        s.get(HrEmp, seq_of_emp(db, "X250031")).mobile = "010-9999-8888"
        e = s.get(HrEmp, seq_of_emp(db, "X250031"))
        e.mobile = "010-9999-8888"
        s.flush()
        assert org_sync.push_emp(s, e) == 4  # GW, PMS, MES + MES 거래처(소속업체)
    gw = outbox_rows(db, "IF-GW-01", "employees:X250031")[0]["payload"]["rows"][0]
    assert set(gw) == {"emp_no", "emp_name", "emp_name_en", "email", "office_tel", "dept_cd", "work_dept_cd", "grade", "duty", "job",
                       "work_status", "employ_type", "emp_kind", "join_date", "retire_date", "cust_name", "changed_at"}
    assert gw["emp_kind"]["name"] == "외부사원" and gw["job"]["name"] == "용접" and gw["cust_name"] == "한울산업(주)"
    mes = outbox_rows(db, "IF-MES-01", "employees:X250031")[0]["payload"]["rows"][0]
    assert set(mes) == {"emp_no", "emp_name", "dept_cd", "work_dept_cd", "job", "employ_type", "emp_kind", "cust_cd", "work_status",
                        "biz_unit_cd", "email", "contract_from", "contract_to", "changed_at"}
    assert mes["biz_unit_cd"] == "P1" and mes["contract_from"] == "2025-03-01" and mes["cust_cd"]
    assert "010-9999-8888" not in json.dumps(outbox_rows(db), ensure_ascii=False)


def test_mes_scope_for_dept_and_employee(db):
    with db() as s:
        s1 = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "S1")).one()
        d = s.scalars(select(DaDept).where(DaDept.dept_cd == "D210")).one()
        e = HrEmp(emp_no="269100", emp_name="사무소 직원", emp_kind=code("2001", "내부사원"), work_status=code("2003", "재직"),
                  biz_unit_seq=s1.biz_unit_seq, dept_seq=d.dept_seq, work_dept_seq=d.dept_seq, email="a@example.local")
        s.add(e)
        s.flush()
        assert org_sync.push_emp(s, e) == 2  # GW, PMS. 생산 사업단위가 아니라 MES는 없다
        assert org_sync.push_dept(s, d) == 2 and org_sync.push_biz_unit(s, s1) == 2
        # 이미 보낸 적이 있는 사원이 퇴직하면 MES에 다시 보내지만, 보낸 적 없는 퇴직자는 보내지 않는다
        p = s.scalars(select(HrEmp).where(HrEmp.emp_no == "190027")).one()
        p.work_status = code("2003", "퇴직")
        s.flush()
        assert org_sync.push_emp(s, p, targets=(org_sync.MES,)) == 0  # 시연 seed는 아직 아무것도 보내지 않았다
        org_sync.push_emp(s, s.scalars(select(HrEmp).where(HrEmp.emp_no == "160022")).one(), targets=(org_sync.MES,))
        q = s.scalars(select(HrEmp).where(HrEmp.emp_no == "160022")).one()
        q.work_status = code("2003", "퇴직")
        s.flush()
        assert org_sync.push_emp(s, q, targets=(org_sync.MES,)) == 1
    assert outbox_rows(db, "IF-MES-01", "employees:269100") == []
    assert outbox_rows(db, "IF-MES-01", "employees:190027") == []
    assert outbox_rows(db, "IF-MES-01", "employees:160022")[-1]["payload"]["rows"][0]["work_status"]["name"] == "퇴직"


def test_employee_before_joining_is_not_sent(db):
    with db() as s:
        e = HrEmp(emp_no="269101", emp_name="입사 전", emp_kind=code("2001", "내부사원"), email="b@example.local")
        s.add(e)
        s.flush()
        assert org_sync.push_emp(s, e) == 0
    assert seq_of_dept(db, "D630")
    _ = datetime


def test_mes_customer_is_queued_before_external_employee_row(db):
    """받는 쪽은 거래처가 먼저 있어야 사원의 소속업체를 채운다(9.4절)."""
    with db() as s:
        e = s.get(HrEmp, seq_of_emp(db, "X250031"))
        assert org_sync.push_emp(s, e, targets=(org_sync.MES,)) == 2
    rows = outbox_rows(db, "IF-MES-01")
    keys = [o["key"] for o in rows]
    assert keys == ["customers:" + rows[0]["key"].split(":", 1)[1], "employees:X250031"]
    assert rows[0]["seq"] < rows[1]["seq"]


def test_gw_daily_heartbeat_when_nothing_changed(admin, db):
    """바뀐 것이 없는 날도 빈 묶음 한 건을 보낸다(그룹웨어의 '조직 미수신' 경고 방지). 건수에는 세지 않는다."""
    now = clock.now()
    with clock.freeze(now + timedelta(minutes=5)):
        run_task_now("IF-GW-01.DAILY")  # 처음에는 모두
    before = max(o["seq"] for o in outbox_rows(db, "IF-GW-01"))
    with clock.freeze(now + timedelta(minutes=15)):
        run = run_task_now("IF-GW-01.DAILY")  # 바뀐 것 없음
    with db() as s:
        assert s.get(SyJobRun, run).processed_count == 0
    new = [o for o in outbox_rows(db, "IF-GW-01") if o["seq"] > before]
    assert len(new) == 1
    assert new[0]["key"] == f"heartbeat:{(now + timedelta(minutes=15)):%Y%m%d}"
    assert new[0]["payload"] == {"bundle": "biz-units", "batch_kind": "매일", "rows": []}
    # 바뀐 것이 있는 날은 하트비트를 따로 쌓지 않는다
    with clock.freeze(now + timedelta(minutes=20)):
        d = next(x for x in admin.post("/api/v1/sy/FrmWSYDept/query", json={"cond": {"include_ended": True}}).json()["sheets"]["dept"]["rows"]
                 if x["dept_cd"] == "D630")
        assert admin.post("/api/v1/sy/FrmWSYDept/save", json={"head": None, "sheets": {"dept": [{**d, "_state": "U", "dept_name": "용접2팀"}]}}).status_code == 200
    mid = max(o["seq"] for o in outbox_rows(db, "IF-GW-01"))
    with clock.freeze(now + timedelta(minutes=25)):
        run_task_now("IF-GW-01.DAILY")
    assert [o["key"] for o in outbox_rows(db, "IF-GW-01") if o["seq"] > mid] == ["depts:D630"]
