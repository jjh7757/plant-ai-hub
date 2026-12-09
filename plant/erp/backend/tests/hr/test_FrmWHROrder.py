"""인사발령입력 (ERP 01 5.10절, 4.2절) + 예약 작업 HR.ORDER.APPLY."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.jobs import run_task_now

from erp.modules.hr.models import HrEmp, HrOrder, HrOrderItem
from erp.modules.sy.models import (
    SyAuthChangeLog, SyDataChangeLog, SyJobRun, SySession, SyUser, SyUserGroup, SyUserGroupMember,
)

from tests.hr.orghelp import outbox_rows, seq_of_bu, seq_of_dept, seq_of_emp

P = "/api/v1/hr/FrmWHROrder"


def _emp(db, no, *, employ="정규직", joined=False, contract_to=None, user=False, group=None, use_to=None, ext=False):
    with db() as s:
        e = HrEmp(emp_no=no, emp_name=f"시험{no}", emp_kind=code("2001", "외부사원" if ext else "내부사원"),
                  employ_type=code("2002", employ), email=f"{no}@example.local", contract_to=contract_to)
        if joined:
            d = seq_of_dept(db, "D630")
            e.biz_unit_seq, e.dept_seq, e.work_dept_seq = seq_of_bu(db, "P1"), d, d
            e.work_status = code("2003", "재직")
        s.add(e)
        s.flush()
        if user:
            u = SyUser(user_id=no, emp_seq=e.emp_seq, user_kind=e.emp_kind, login_status=code("1001", "영구사용" if not use_to else "기간사용"),
                       use_to=use_to, pw_type=code("1002", "인증암호"), email=e.email)
            s.add(u)
            s.flush()
            if group:
                g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == group)).one()
                s.add(SyUserGroupMember(group_seq=g.group_seq, user_seq=u.user_seq))
            s.add(SySession(session_id=no.ljust(64, "x"), user_seq=u.user_seq, issued_at=clock.now(), last_access_at=clock.now()))
        return e.emp_seq


def _row(emp, kind, **kw):
    return {"_state": "A", "emp_seq": emp, "order_kind": code("2007", kind), **kw}


def _save(admin, db, rows, day=None, head_extra=None, **head):
    h = {"order_date": (day or clock.today()).isoformat(), "order_title": "시험 발령", "biz_unit_seq": seq_of_bu(db, "P1"),
         **head, **(head_extra or {})}
    return admin.post(f"{P}/save", json={"head": h, "sheets": {"items": rows}})


def _open(admin, order_seq):
    return admin.post(f"{P}/query", json={"cond": {}, "key": {"order_seq": order_seq}}).json()


def _emp_row(db, seq) -> HrEmp:
    with db() as s:
        e = s.get(HrEmp, seq)
        s.expunge(e)
        return e


def _user(db, emp_seq) -> SyUser:
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.emp_seq == emp_seq)).one()
        s.expunge(u)
        return u


def test_def(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save", "delete_row", "delete"]
    assert [c["name"] for c in d["cond"]] == ["order_from", "order_to", "order_no", "biz_unit_seq"]
    assert {f["name"] for f in d["head"]["fields"] if f.get("required")} == {"order_date", "order_title", "biz_unit_seq"}
    assert {f["name"] for f in d["head"]["fields"] if f.get("readonly")} >= {"order_no", "created_by_nm"}
    cols = d["sheets"][0]["columns"]
    assert {c["name"] for c in cols if c.get("required")} == {"emp_seq", "order_kind"}
    assert {c["name"] for c in cols if c.get("readonly")} >= {"emp_no", "prev_biz_unit_seq", "prev_dept_seq", "prev_grade",
                                                              "prev_duty", "is_applied", "applied_at"}


def test_hire_is_applied_with_save_when_date_is_today(admin, db):
    seq = _emp(db, "269001")
    r = _save(admin, db, [_row(seq, "입사", biz_unit_seq=seq_of_bu(db, "P1"), dept_seq=seq_of_dept(db, "D630"),
                               grade=code("2004", "사원"), duty=code("2005", "팀원"), job=code("2006", "용접"))])
    assert r.status_code == 200, r.text
    assert "반영했습니다" in r.json()["message"]
    q = _open(admin, r.json()["key"]["order_seq"])
    assert q["head"]["order_no"] == clock.today().strftime("%Y%m%d") + "0001"  # 7.5: HR_ORDER (A)(B)
    assert q["head"]["created_by_nm"] == "admin"
    row = q["sheets"]["items"]["rows"][0]
    assert row["is_applied"] is True and row["applied_at"] and row["emp_no"] == "269001" and row["order_kind_nm"] == "입사"
    e = _emp_row(db, seq)  # 4.2 반영 내용: 입사 → 재직, 근무부서가 비면 부서와 같게
    assert (e.biz_unit_seq, e.dept_seq, e.work_dept_seq) == (seq_of_bu(db, "P1"), seq_of_dept(db, "D630"), seq_of_dept(db, "D630"))
    assert (e.grade, e.duty, e.job) == (code("2004", "사원"), code("2005", "팀원"), code("2006", "용접"))
    assert code_name(e.work_status) == "재직" and e.last_order_seq == r.json()["key"]["order_seq"]
    # 4.2 반영 뒤: 바로 IF-GW-01 (PMS도, 생산 사업단위라 MES도)
    gw = outbox_rows(db, "IF-GW-01", "employees:269001")
    assert len(gw) == 1 and gw[0]["payload"]["rows"][0]["dept_cd"] == "D630"
    assert len(outbox_rows(db, "IF-PMS-01", "employees:269001")) == 1 and len(outbox_rows(db, "IF-MES-01", "employees:269001")) == 1
    with db() as s:
        kinds = [(c.work_kind, c.table_name) for c in s.scalars(select(SyDataChangeLog))]
    assert ("반영", "hr_order_item") in kinds


def test_future_order_waits_for_job(admin, db):
    seq = _emp(db, "269002", joined=True)
    day = clock.today() + timedelta(days=3)
    r = _save(admin, db, [_row(seq, "승진", grade=code("2004", "과장"))], day=day)
    assert r.status_code == 200 and "발령일이 되면" in r.json()["message"]
    row = _open(admin, r.json()["key"]["order_seq"])["sheets"]["items"]["rows"]
    assert row[0]["is_applied"] is False and _emp_row(db, seq).grade is None  # 미래 날짜는 반영여부를 끈 채 저장
    with clock.freeze(datetime.combine(clock.today() + timedelta(days=2), datetime.min.time())):
        run = run_task_now("HR.ORDER.APPLY")
    with db() as s:
        assert s.get(SyJobRun, run).processed_count == 0
    day_time = datetime.combine(day, datetime.min.time()).replace(minute=5)  # 예약 작업은 매일 00:05
    with clock.freeze(day_time):
        run = run_task_now("HR.ORDER.APPLY")
    with db() as s:
        r1 = s.get(SyJobRun, run)
        assert r1.processed_count == 1 and r1.erp_result == "성공"
    e = _emp_row(db, seq)
    assert e.grade == code("2004", "과장")
    assert len(outbox_rows(db, "IF-GW-01", "employees:269002")) == 1  # 반영 직후 IF-GW-01
    with clock.freeze(day_time + timedelta(days=1)):
        run = run_task_now("HR.ORDER.APPLY")
    with db() as s:
        assert s.get(SyJobRun, run).processed_count == 0  # 이미 반영한 행은 다시 하지 않는다


def test_job_continues_after_a_bad_row(admin, db):
    good, bad = _emp(db, "269003", joined=True), _emp(db, "269004")
    today = clock.today()
    with db() as s:  # 화면을 거치지 않은 어긋난 행(입사인데 부서가 없다)
        o = HrOrder(order_no="X1", order_date=today - timedelta(days=1), order_title="직접", biz_unit_seq=seq_of_bu(db, "P1"))
        s.add(o)
        s.flush()
        s.add(HrOrderItem(order_seq=o.order_seq, serl=1, emp_seq=bad, order_kind=code("2007", "입사")))
        s.add(HrOrderItem(order_seq=o.order_seq, serl=2, emp_seq=good, order_kind=code("2007", "직책변경"), duty=code("2005", "파트장")))
    run = run_task_now("HR.ORDER.APPLY")
    with db() as s:
        r = s.get(SyJobRun, run)
        assert r.processed_count == 1 and r.error_count == 1 and r.erp_result == "실패" and "X1-1" in r.erp_detail
        assert s.get(HrOrderItem, (s.scalars(select(HrOrder.order_seq)).first(), 1)).is_applied is False
    assert _emp_row(db, good).duty == code("2005", "파트장") and _emp_row(db, bad).work_status is None


def test_required_columns_per_kind(admin, db):
    # 5.10 표: 발령구분별 필수 칸
    need = {"입사": {"biz_unit_seq", "dept_seq", "grade", "duty"}, "부서이동": {"dept_seq"}, "전보": {"biz_unit_seq", "dept_seq"},
            "승진": {"grade"}, "직책변경": {"duty"}, "직무변경": {"job"}, "계약연장": {"contract_to"}, "퇴사": {"retire_date"},
            "휴직": set(), "복직": set()}
    joined = _emp(db, "269010", joined=True)
    fresh = _emp(db, "269011")
    fixed = _emp(db, "269012", employ="기간제", joined=True, contract_to=clock.today() + timedelta(days=30))
    for kind, fields in need.items():
        emp = fresh if kind == "입사" else fixed if kind == "계약연장" else joined
        r = _save(admin, db, [_row(emp, kind)], day=clock.today() + timedelta(days=30))  # 미래 날짜: 검사만 본다
        if fields:
            assert r.status_code == 422, kind
            errs = r.json()["errors"]
            assert {e["field"] for e in errs} == fields and all(e["block"] == "items" and e["row"] == 0 for e in errs), kind
        else:
            assert r.status_code == 200, (kind, r.text)


def test_hire_only_for_not_yet_joined_and_extension_only_for_fixed_term(admin, db):
    active = _emp(db, "269013", joined=True)
    r = _save(admin, db, [_row(active, "입사", biz_unit_seq=seq_of_bu(db, "P1"), dept_seq=seq_of_dept(db, "D630"),
                               grade=code("2004", "사원"), duty=code("2005", "팀원"))])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "order_kind"
    r = _save(admin, db, [_row(active, "계약연장", contract_to=clock.today().isoformat())])  # 정규직
    assert r.status_code == 422 and "기간제" in r.json()["errors"][0]["message"]


def test_same_employee_once_and_external_not_allowed(admin, db):
    emp = _emp(db, "269014", joined=True)
    day = clock.today() + timedelta(days=10)
    r = _save(admin, db, [_row(emp, "승진", grade=code("2004", "과장")), _row(emp, "직책변경", duty=code("2005", "팀장"))], day=day)
    assert r.status_code == 422 and [(e["row"], e["field"]) for e in r.json()["errors"]] == [(1, "emp_seq")]
    ok = _save(admin, db, [_row(emp, "승진", grade=code("2004", "과장"))], day=day)
    assert ok.status_code == 200
    # 이미 저장된 발령에 같은 사원을 또 넣을 수 없다
    r = admin.post(f"{P}/save", json={"head": _open(admin, ok.json()["key"]["order_seq"])["head"], "sheets": {"items": [
        _row(emp, "직책변경", duty=code("2005", "팀장"))]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "emp_seq"
    ext = _emp(db, "X269001", joined=True, ext=True)
    r = _save(admin, db, [_row(ext, "승진", grade=code("2004", "과장"))], day=day)
    assert r.status_code == 422 and "외부사원" in r.json()["errors"][0]["message"]
    assert _save(admin, db, [_row(99999, "승진", grade=code("2004", "과장"))], day=day).status_code == 422


def test_prev_values_are_copied_on_save(admin, db):
    seq = seq_of_emp(db, "150012")  # 김도윤: PM팀, 대리/팀원
    r = _save(admin, db, [_row(seq, "승진", grade=code("2004", "과장"))], day=clock.today() + timedelta(days=5))
    q = _open(admin, r.json()["key"]["order_seq"])["sheets"]["items"]["rows"][0]
    assert (q["prev_biz_unit_cd"], q["prev_dept_cd"], q["prev_grade_nm"], q["prev_duty_nm"]) == ("P1", "D310", "대리", "팀원")
    assert q["emp_nm"] == "김도윤"
    # 바뀐 뒤 저장하면 (아직 반영 전이므로) 그때의 값으로 다시 복사한다
    with db() as s:
        s.get(HrEmp, seq).grade = code("2004", "차장")
    q["_state"] = "U"
    r = admin.post(f"{P}/save", json={"head": _open(admin, r.json()["key"]["order_seq"])["head"], "sheets": {"items": [q]}})
    assert r.status_code == 200
    assert _open(admin, r.json()["key"]["order_seq"])["sheets"]["items"]["rows"][0]["prev_grade_nm"] == "차장"


def test_promotion_duty_and_job_changes(admin, db):
    a, b, c = (_emp(db, n, joined=True) for n in ("269020", "269021", "269022"))
    r = _save(admin, db, [_row(a, "승진", grade=code("2004", "부장")), _row(b, "직책변경", duty=code("2005", "팀장")),
                          _row(c, "직무변경", job=code("2006", "조립"))])
    assert r.status_code == 200, r.text
    assert _emp_row(db, a).grade == code("2004", "부장") and _emp_row(db, b).duty == code("2005", "팀장")
    assert _emp_row(db, c).job == code("2006", "조립") and _emp_row(db, c).last_order_seq == r.json()["key"]["order_seq"]


def test_transfer_marks_review_without_changing_groups(admin, db):
    seq = _emp(db, "269030", joined=True, user=True, group="생산")
    r = _save(admin, db, [_row(seq, "부서이동", dept_seq=seq_of_dept(db, "D620"))])
    assert r.status_code == 200, r.text
    e = _emp_row(db, seq)
    assert e.dept_seq == e.work_dept_seq == seq_of_dept(db, "D620") and e.biz_unit_seq == seq_of_bu(db, "P1")
    u = _user(db, seq)
    assert u.auth_review_needed is True  # 발령후 권한검토 표시
    with db() as s:
        assert len(s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.user_seq == u.user_seq)).all()) == 1  # 그룹은 그대로
    # 전보: 사업단위와 부서
    r = _save(admin, db, [_row(seq, "전보", biz_unit_seq=seq_of_bu(db, "S1"), dept_seq=seq_of_dept(db, "D210"))])
    e = _emp_row(db, seq)
    assert e.biz_unit_seq == seq_of_bu(db, "S1") and e.dept_seq == seq_of_dept(db, "D210") == e.work_dept_seq


def test_leave_and_return_restore_login_status(admin, db):
    seq = _emp(db, "269031", joined=True, user=True, group="생산")
    uid = _user(db, seq).user_seq
    assert _save(admin, db, [_row(seq, "휴직")]).status_code == 200
    u = _user(db, seq)
    assert code_name(u.login_status) == "영구중지" and code_name(u.prev_login_status) == "영구사용"  # 4.2 휴직
    assert code_name(_emp_row(db, seq).work_status) == "휴직"
    with db() as s:
        assert s.get(SySession, "269031".ljust(64, "x")).revoked_at is not None
        assert len(s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.user_seq == uid)).all()) == 1  # 휴직은 그룹을 둔다
    assert _save(admin, db, [_row(seq, "복직")]).status_code == 200
    assert code_name(_user(db, seq).login_status) == "영구사용" and code_name(_emp_row(db, seq).work_status) == "재직"
    # 기간사용 계정은 기간사용으로 돌아온다
    seq2 = _emp(db, "269032", joined=True, user=True, group="생산", use_to=clock.today() + timedelta(days=100))
    _save(admin, db, [_row(seq2, "휴직")])
    _save(admin, db, [_row(seq2, "복직")])
    assert code_name(_user(db, seq2).login_status) == "기간사용"


def test_retire_revokes_account_and_sends_status(admin, db):
    seq = _emp(db, "269033", joined=True, user=True, group="회계")
    uid = _user(db, seq).user_seq
    r = _save(admin, db, [_row(seq, "퇴사", retire_date=clock.today().isoformat())])
    assert r.status_code == 200, r.text
    e = _emp_row(db, seq)
    assert code_name(e.work_status) == "퇴직" and e.retire_date == clock.today()
    assert code_name(_user(db, seq).login_status) == "영구중지"
    with db() as s:
        assert s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.user_seq == uid)).first() is None  # 그룹에서 뺀다
        assert s.get(SySession, "269033".ljust(64, "x")).revoked_at is not None  # 열린 세션 끊기
        logs = [a for a in s.scalars(select(SyAuthChangeLog)) if a.target_user_seq == uid]
        assert logs and logs[0].work_kind == "삭제" and code_name(logs[0].auth_set_kind) == "그룹구성원"
    # PMS는 퇴사를 바로 받아야 한다(연동 계약 4.2절)
    pms = outbox_rows(db, "IF-PMS-01", "employees:269033")[-1]["payload"]["emps"][0]
    assert pms["work_status"]["name"] == "퇴직"
    # 퇴직자는 사원 코드도움에서 빠진다(5.0절)
    h = admin.get("/api/v1/sy/codehelp/emp", params={"q": "269033"}).json()
    assert h["rows"] == []


def test_contract_extension_moves_user_end_date(admin, db):
    end = clock.today() + timedelta(days=30)
    seq = _emp(db, "269034", employ="기간제", joined=True, contract_to=end, user=True, group="생산", use_to=end)
    new_end = end + timedelta(days=365)
    r = _save(admin, db, [_row(seq, "계약연장", contract_to=new_end.isoformat())])
    assert r.status_code == 200, r.text
    assert _emp_row(db, seq).contract_to == new_end and _user(db, seq).use_to == new_end


def test_applied_rows_are_locked(admin, db):
    seq = _emp(db, "269040", joined=True)
    r = _save(admin, db, [_row(seq, "승진", grade=code("2004", "과장"))])
    key = r.json()["key"]
    q = _open(admin, key["order_seq"])
    row, head = q["sheets"]["items"]["rows"][0], q["head"]
    assert admin.post(f"{P}/save", json={"head": head, "sheets": {"items": [{**row, "_state": "U", "grade": code("2004", "부장")}]}}).status_code == 409
    assert admin.post(f"{P}/save", json={"head": head, "sheets": {"items": [{**row, "_state": "D"}]}}).status_code == 409
    assert admin.post(f"{P}/delete", json={"key": key}).status_code == 409  # 반영 행이 있는 발령은 삭제할 수 없다
    r = admin.post(f"{P}/save", json={"head": {**head, "order_date": (clock.today() + timedelta(days=1)).isoformat()}, "sheets": {}})
    assert r.status_code == 409
    r = admin.post(f"{P}/save", json={"head": {**head, "remark": "비고만"}, "sheets": {}})
    assert r.status_code == 200  # 그 밖의 머리 칸은 고칠 수 있다
    assert _emp_row(db, seq).grade == code("2004", "과장")  # 바로잡으려면 새 발령


def test_unapplied_order_can_be_edited_and_deleted(admin, db):
    a, b = _emp(db, "269041", joined=True), _emp(db, "269042", joined=True)
    day = clock.today() + timedelta(days=20)
    r = _save(admin, db, [_row(a, "승진", grade=code("2004", "과장")), _row(b, "승진", grade=code("2004", "대리"))], day=day)
    key = r.json()["key"]
    q = _open(admin, key["order_seq"])
    ra, rb = q["sheets"]["items"]["rows"]
    r = admin.post(f"{P}/save", json={"head": q["head"], "sheets": {"items": [
        {**ra, "_state": "U", "grade": code("2004", "부장")}, {**rb, "_state": "D"}]}})
    assert r.status_code == 200, r.text
    rows = _open(admin, key["order_seq"])["sheets"]["items"]["rows"]
    assert [(x["emp_no"], x["grade_nm"]) for x in rows] == [("269041", "부장")]
    assert admin.post(f"{P}/delete", json={"key": key}).status_code == 200
    with db() as s:
        assert s.get(HrOrder, key["order_seq"]) is None and s.scalars(select(HrOrderItem)).first() is None
    # 발령일을 과거로 고치면 그때 반영한다
    r = _save(admin, db, [_row(a, "승진", grade=code("2004", "차장"))], day=day)
    q = _open(admin, r.json()["key"]["order_seq"])
    r = admin.post(f"{P}/save", json={"head": {**q["head"], "order_date": clock.today().isoformat()}, "sheets": {
        "items": [{**q["sheets"]["items"]["rows"][0], "_state": "U"}]}})
    assert r.status_code == 200 and _emp_row(db, a).grade == code("2004", "차장")


def test_numbering_and_conditions(admin, db):
    a = _emp(db, "269050", joined=True)
    r1 = _save(admin, db, [_row(a, "승진", grade=code("2004", "과장"))], day=clock.today() + timedelta(days=40))
    r2 = _save(admin, db, [], day=clock.today() + timedelta(days=40))
    n1 = _open(admin, r1.json()["key"]["order_seq"])["head"]["order_no"]
    n2 = _open(admin, r2.json()["key"]["order_seq"])["head"]["order_no"]
    base = (clock.today() + timedelta(days=40)).strftime("%Y%m%d")
    assert (n1, n2) == (base + "0001", base + "0002")  # 기준일은 발령일
    got = admin.post(f"{P}/query", json={"cond": {"order_no": "0002"}}).json()
    assert got["head"]["order_no"] == n2 and got["sheets"]["items"]["rows"] == []
    got = admin.post(f"{P}/query", json={"cond": {"order_from": (clock.today() + timedelta(days=39)).isoformat(),
                                                  "order_to": (clock.today() + timedelta(days=41)).isoformat()}}).json()
    assert got["head"]["order_no"] == n2  # 같은 날이면 나중 것이 먼저
    assert admin.post(f"{P}/query", json={"cond": {"order_no": "nothing"}}).json()["head"] is None
    r = _save(admin, db, [], biz_unit_seq=99999)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "biz_unit_seq"
    assert admin.post(f"{P}/save", json={"head": {}, "sheets": {}}).status_code == 422  # 머리 필수


def test_permission(make_user, login_as, db):
    seq = _emp(db, "269060", joined=True)
    rows = [_row(seq, "승진", grade=code("2004", "과장"))]
    for group in ("관리자", "회계", "영업/수출"):  # [인사] 발령관리는 인사 그룹만
        make_user(f"u_{group[:1]}", [group])
        c = login_as(f"u_{group[:1]}")
        assert c.get(f"{P}/def").status_code == 403, group
        assert c.post(f"{P}/save", json={"head": {"order_date": "2026-12-09", "order_title": "t", "biz_unit_seq": 1},
                                         "sheets": {"items": rows}}).status_code == 403
    make_user("hr1", ["인사"])
    c = login_as("hr1")
    r = c.post(f"{P}/save", json={"head": {"order_date": clock.today().isoformat(), "order_title": "t",
                                           "biz_unit_seq": seq_of_bu(db, "P1")}, "sheets": {"items": rows}})
    assert r.status_code == 200, r.text
    assert _emp_row(db, seq).grade == code("2004", "과장")
    _ = pytest
