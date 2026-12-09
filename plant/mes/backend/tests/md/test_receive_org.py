"""IF-MES-01 받는 처리 — 사업단위·부서·사원·거래처 (MES 01 7.8절, 연동 요청 1~12번)."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.ifm.models import IfLog
from mes.modules.md.models import MdCrew, MdCrewMember, MdCust, MdDept, MdPlant, MdWorker
from mes.modules.sy.models import SyAccountChangeLog, SyAuthChangeLog, SyPopSession, SyUser, SyUserGroupMember, SyWorkerPin
from mes.modules.sy.pin_services import issue_pin

from .helpers import make_crew, make_term, make_wc, open_session
from .recv_util import TS, TS2, cv, get, held, plant_row, run_dispatch, send, worker_row


# ---------------------------------------------------------------- 사업단위

def test_biz_units_normal_defaults(erp_call, db):  # 01 7.8 사업단위: 처음 받으면 MES 칸 기본값과 경고
    r = send(erp_call, "biz-units", plant_row("TPA1B2C", "시험공장"))
    assert r.status_code == 200 and r.json()["processed"] == 1
    assert any(w.startswith("새 공장 — POP 사용 설정 필요") for w in r.json()["warnings"])
    p = get(db, MdPlant, MdPlant.biz_unit_cd == "TPA1B2C")
    assert (p.plant_name, p.plant_abbr, p.pop_use_yn, p.use_yn) == ("시험공장", "TPA1B", False, True)
    assert p.erp_changed_at == datetime.fromisoformat(TS) and p.if_request_id and p.erp_deleted is False
    with db() as s:  # created_by = SYSTEM-ERP
        from mes.modules.sy.services import system_user

        assert p.created_by == system_user("SYSTEM-ERP", session=s)


def test_biz_units_order_skip_only_when_older(erp_call, db):  # 01 7.8 순서 + 연동 요청 7번: 작을 때만 건너뛴다
    send(erp_call, "biz-units", plant_row("TP7", "원래", ts=TS2))
    r = send(erp_call, "biz-units", plant_row("TP7", "옛것", ts=TS))
    assert r.json()["skipped"] == 1 and r.json()["processed"] == 0
    assert get(db, MdPlant, MdPlant.biz_unit_cd == "TP7").plant_name == "원래"
    r = send(erp_call, "biz-units", plant_row("TP7", "같은 시각", ts=TS2))  # 같으면 덮어쓴다
    assert r.json()["processed"] == 1
    assert get(db, MdPlant, MdPlant.biz_unit_cd == "TP7").plant_name == "같은 시각"


def test_biz_units_mes_columns_kept_and_delete(erp_call, db):  # 01 7.8 덮어쓰기(MES 칸 그대로), 삭제(use_yn 0)
    send(erp_call, "biz-units", plant_row("TP7"))
    with db() as s:
        p = s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "TP7")).one()
        p.plant_abbr, p.pop_use_yn, p.remark = "ZZ", True, "메모"
    send(erp_call, "biz-units", plant_row("TP7", "새 이름", ts=TS2))
    p = get(db, MdPlant, MdPlant.biz_unit_cd == "TP7")
    assert (p.plant_name, p.plant_abbr, p.pop_use_yn, p.remark) == ("새 이름", "ZZ", True, "메모")
    r = send(erp_call, "biz-units", {"biz_unit_cd": "TP7", "deleted": True, "changed_at": "2026-12-09T12:00:00"})
    assert r.json()["processed"] == 1
    p = get(db, MdPlant, MdPlant.biz_unit_cd == "TP7")
    assert p.use_yn is False and p.plant_abbr == "ZZ"


def test_all_rows_rejected_422_and_signature_401(erp_call, db):  # 연동 요청 10번, 7.13 서명
    r = send(erp_call, "biz-units", {"biz_unit_cd": "TP7", "use_yn": True, "changed_at": TS})  # 이름 없음
    assert r.status_code == 422 and r.json()["result"] == "error" and r.json()["errors"][0]["key"] == "TP7"
    assert get(db, MdPlant, MdPlant.biz_unit_cd == "TP7") is None
    r = erp_call("/mes/master/biz-units", {"bundle": "biz-units", "rows": [plant_row()]}, allow=["IF-MES-01"],
                 sign_key=b"x" * 32)
    assert r.status_code == 401


def test_body_checks_422(erp_call):  # 7.8 응답: 본문 전체가 틀리면 422
    assert erp_call("/mes/master/depts", {"rows": []}, allow=["IF-MES-01"]).status_code == 422
    assert erp_call("/mes/master/depts", {"bundle": "items", "rows": [{}]}, allow=["IF-MES-01"]).status_code == 422
    assert erp_call("/mes/master/depts", {"rows": [{}], "batch_kind": "가끔"}, allow=["IF-MES-01"]).status_code == 422


def test_batch_kind_optional(erp_call, db):  # 연동 요청 1번: batch_kind는 선택, bundle은 주소와 같은지만
    r = erp_call("/mes/master/biz-units", {"rows": [plant_row("TP7")]}, allow=["IF-MES-01"])
    assert r.status_code == 200


# ---------------------------------------------------------------- 부서

def test_depts_normal_and_missing_parent_warning(erp_call, db):  # 01 7.8 부서: 상위부서가 없으면 저장하고 경고
    row = {"dept_cd": "TD10", "dept_name": "시험부서", "up_dept_cd": "TD00", "biz_unit_cd": "TP7", "use_yn": True,
           "changed_at": TS}
    r = send(erp_call, "depts", row)
    assert r.json()["processed"] == 1 and any("상위부서 없음 TD00" in w for w in r.json()["warnings"])
    d = get(db, MdDept, MdDept.dept_cd == "TD10")
    assert (d.dept_name, d.up_dept_cd, d.biz_unit_cd) == ("시험부서", "TD00", "TP7")
    r = send(erp_call, "depts", {"dept_cd": "TD10", "dept_name": "개칭", "up_dept_cd": None, "biz_unit_cd": None,
                                  "use_yn": False, "changed_at": TS2})
    d = get(db, MdDept, MdDept.dept_cd == "TD10")
    assert (d.dept_name, d.up_dept_cd, d.biz_unit_cd, d.use_yn) == ("개칭", None, "", False)  # 글 칸 null → 빈 글


# ---------------------------------------------------------------- 사원

def test_employees_normal_pop_default(erp_call, db, make_plant):  # 01 7.8 사원: 처음 받은 행의 pop_yn 기본값
    make_plant("TP7")
    r = send(erp_call, "employees", worker_row("TW001"))
    assert r.status_code == 200 and r.json()["processed"] == 1
    w = get(db, MdWorker, MdWorker.emp_no == "TW001")
    assert w.worker_name == "시험TW001" and w.pop_yn is True  # 직무 용접
    assert w.work_status == code("2003", "재직") and w.job == code("2006", "용접") and w.plant_seq
    send(erp_call, "employees", worker_row("TW002", job=None))
    assert get(db, MdWorker, MdWorker.emp_no == "TW002").pop_yn is False
    send(erp_call, "employees", worker_row("XTW03", job=None, emp_kind=cv("2001", "외부사원"),
                                            employ_type=cv("2002", "소속외근로자")))
    assert get(db, MdWorker, MdWorker.emp_no == "XTW03").pop_yn is True  # 외부직원
    with db() as s:  # MES 칸은 수신이 덮어쓰지 않는다
        s.scalars(select(MdWorker).where(MdWorker.emp_no == "TW002")).one().pop_yn = True
    send(erp_call, "employees", worker_row("TW002", job=None, ts=TS2, emp_name="새이름"))
    w = get(db, MdWorker, MdWorker.emp_no == "TW002")
    assert w.pop_yn is True and w.worker_name == "새이름"


def test_employees_parent_missing_hold_then_release(erp_call, db):  # 01 7.8 부모 없음: 그 행 보류 → 부모 수신 뒤 풀림
    r = send(erp_call, "employees", worker_row("TW010", plant="TP8"))
    assert r.status_code == 200 and r.json()["held"] == 1 and r.json()["processed"] == 0
    assert get(db, MdWorker, MdWorker.emp_no == "TW010") is None
    hs = held(db, "기준정보 대기 사업단위 TP8")
    assert len(hs) == 1 and hs[0].held_rows == 1
    send(erp_call, "biz-units", plant_row("TP8", "시험공장 8"))
    run_dispatch()
    w = get(db, MdWorker, MdWorker.emp_no == "TW010")
    assert w is not None and w.plant_seq == get(db, MdPlant, MdPlant.biz_unit_cd == "TP8").plant_seq
    assert held(db, "기준정보 대기 사업단위 TP8") == []


def test_employees_null_and_cust_warning(erp_call, db, make_plant):  # 연동 요청 6번: 코드 칸 null 거절, 글 칸 null 빈 글. 소속업체 없음 경고
    make_plant("TP7")
    r = send(erp_call, "employees", worker_row("TW020", employ_type=None))
    assert r.status_code == 422 and "고용형태" in r.json()["errors"][0]["message"]
    r = send(erp_call, "employees", worker_row("TW021", dept_cd=None, work_dept_cd=None, cust_cd="TC999"))
    assert r.status_code == 200 and any("소속업체 없음 TC999" in w for w in r.json()["warnings"])
    w = get(db, MdWorker, MdWorker.emp_no == "TW021")
    assert w.dept_cd == "" and w.cust_seq is None


def test_employees_plant_from_dept_when_biz_unit_null(erp_call, db, make_plant):  # 6.6 plant_seq: 없으면 근무부서의 사업단위
    pseq = make_plant("TP7")
    send(erp_call, "depts", {"dept_cd": "TD11", "dept_name": "부서", "up_dept_cd": None, "biz_unit_cd": "TP7",
                             "use_yn": True, "changed_at": TS})
    send(erp_call, "employees", worker_row("TW022", plant=None, work_dept_cd="TD11"))
    assert get(db, MdWorker, MdWorker.emp_no == "TW022").plant_seq == pseq


def _setup_worker_with_everything(db, make_user, make_plant, erp_call, emp_no="TW100"):
    """계정·그룹·PIN·POP 세션·작업반 명단·반장을 가진 재직 작업자."""
    u = make_user("twu1", ["PRODCTL"], plant="TP1", emp_no=emp_no)
    pseq = make_plant("TP1")
    with db() as s:
        s.get(MdWorker, u.worker_seq).pop_yn = True
    with db() as s:
        issue_pin(u.worker_seq, None, session=s)
    wc = make_wc(db, pseq, "TWC1")
    crew = make_crew(db, pseq, wc, "TWC1-A")
    term = make_term(db, pseq, crew, "TW-TERM1")
    with db() as s:
        s.add(MdCrewMember(crew_seq=crew, worker_seq=u.worker_seq, from_date=date(2026, 1, 1), to_date=None, is_primary=True))
        s.get(MdCrew, crew).leader_worker_seq = u.worker_seq
    open_session(db, term, u.worker_seq)
    return u, crew


def test_employee_retire_transition(erp_call, db, make_user, make_plant):  # 01 7.8 표: → 퇴직
    u, crew = _setup_worker_with_everything(db, make_user, make_plant, erp_call)
    row = worker_row("TW100", plant="TP1", status="퇴직", ts="2027-01-01T09:00:00", job=None)
    r = send(erp_call, "employees", row)
    assert r.status_code == 200 and any("반장 퇴직" in w and "TWC1-A" in w for w in r.json()["warnings"])
    with db() as s:
        usr = s.get(SyUser, u.user_seq)
        assert usr.user_status == code("1501", "영구중지") and usr.prev_status == code("1501", "영구사용")
        assert s.get(SyWorkerPin, u.worker_seq).locked_at is not None  # PIN 잠금
        sess = s.scalars(select(SyPopSession).where(SyPopSession.worker_seq == u.worker_seq)).one()
        assert sess.ended_at is not None  # POP 세션 종료
        assert s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.worker_seq == u.worker_seq)).first() is None
        al = s.scalars(select(SyAuthChangeLog).where(SyAuthChangeLog.target_worker_seq == u.worker_seq)).all()
        assert len(al) == 1 and al[0].work_kind == "삭제"  # 권한 변경 기록
        m = s.scalars(select(MdCrewMember).where(MdCrewMember.worker_seq == u.worker_seq)).one()
        assert m.to_date == date.today() or m.to_date is not None  # 명단 종료일
        assert s.get(MdCrew, crew).leader_worker_seq is None  # 반장 비움
        from mes.modules.sy.services import system_user

        log = s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == u.user_seq,
                                                         SyAccountChangeLog.target_kind == "사용자")).all()
        assert log and log[-1].actor_user_seq == system_user("SYSTEM-ERP", session=s)  # 작업자 SYSTEM-ERP


def test_employee_leave_and_return_transition(erp_call, db, make_user, make_plant):  # 01 7.8 표: → 휴직, 휴직 → 재직
    u, crew = _setup_worker_with_everything(db, make_user, make_plant, erp_call, "TW101")
    send(erp_call, "employees", worker_row("TW101", plant="TP1", status="휴직", ts="2027-01-01T09:00:00", job=None))
    with db() as s:
        usr = s.get(SyUser, u.user_seq)
        assert usr.user_status == code("1501", "영구중지") and usr.prev_status == code("1501", "영구사용")
        assert s.get(SyWorkerPin, u.worker_seq).locked_at is not None
        assert s.scalars(select(SyPopSession).where(SyPopSession.worker_seq == u.worker_seq)).one().ended_at is not None
        assert s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.worker_seq == u.worker_seq)).first() is not None  # 그룹 둠
        assert s.get(MdCrew, crew).leader_worker_seq == u.worker_seq  # 명단·반장 둠
    send(erp_call, "employees", worker_row("TW101", plant="TP1", status="재직", ts="2027-01-02T09:00:00", job=None))
    with db() as s:
        usr = s.get(SyUser, u.user_seq)
        assert usr.user_status == code("1501", "영구사용") and usr.prev_status is None
        assert s.get(SyWorkerPin, u.worker_seq).locked_at is not None  # PIN 잠금은 그대로


def test_employee_deleted_same_as_retire(erp_call, db, make_user, make_plant):  # 연동 요청 8번
    u, crew = _setup_worker_with_everything(db, make_user, make_plant, erp_call, "TW102")
    r = send(erp_call, "employees", {"emp_no": "TW102", "deleted": True, "changed_at": "2027-01-01T09:00:00"})
    assert r.status_code == 200 and r.json()["processed"] == 1
    w = get(db, MdWorker, MdWorker.emp_no == "TW102")
    assert w.erp_deleted is True and w.work_status == code("2003", "퇴직")
    with db() as s:
        assert s.get(SyUser, u.user_seq).user_status == code("1501", "영구중지")
        assert s.get(SyWorkerPin, u.worker_seq).locked_at is not None


def test_employees_log_is_summary(erp_call, db, make_plant):  # 7.13 본문 기록: 사원 묶음은 늘 요약
    make_plant("TP7")
    send(erp_call, "employees", worker_row("TW030"))
    with db() as s:
        lg = s.scalars(select(IfLog).where(IfLog.if_key == "사원 1행")).first()
        assert lg.body_is_summary is True and "TW030" not in lg.body and lg.processed_count == 1


# ---------------------------------------------------------------- 거래처

def _cust(cd="TC001", **kw):
    row = {"cust_cd": cd, "cust_name": "시험거래처", "biz_reg_no": "9999900322", "trade_status": cv("1104", "거래중"),
           "cust_class": cv("1102", "가공외주"), "cust_kinds": [cv("1101", "구매처"), cv("1101", "외주처")],
           "changed_at": TS}
    row.update(kw)
    return row


def test_customers_normal_and_kinds(erp_call, db):  # 01 6.6 md_cust: 거래처종류는 코드를 쉼표로
    r = send(erp_call, "customers", _cust())
    assert r.status_code == 200
    c = get(db, MdCust, MdCust.cust_cd == "TC001")
    assert c.cust_kinds == f"{code('1101', '구매처')},{code('1101', '외주처')}" and c.cust_class == code("1102", "가공외주")
    send(erp_call, "customers", _cust(biz_reg_no=None, cust_class=None, ts=None, changed_at=TS2))
    c = get(db, MdCust, MdCust.cust_cd == "TC001")
    assert c.biz_reg_no == "" and c.cust_class is None
    r = send(erp_call, "customers", _cust("TC002", trade_status=None))  # 코드 칸 null → 거절
    assert r.status_code == 422


def test_warnings_make_if_md_warn_notice(erp_call, db, make_user):  # 7.8 수신 경고 알림 IF-MD-WARN(생산관리, 화면)
    from mes.modules.nt.models import NtItem, NtRule

    u = make_user("twprod", ["PRODCTL"])
    send(erp_call, "biz-units", plant_row("TP7"))
    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "IF-MD-WARN")).one()
        items = s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq, NtItem.recipient_user_seq == u.user_seq)).all()
        assert len(items) == 1 and "새 공장" in items[0].message and "사업단위" in items[0].message
