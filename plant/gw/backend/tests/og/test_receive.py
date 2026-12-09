"""01 4.2·7.5 IF-GW-01 수신 `POST /if/v1/gw/org/{묶음}` — 서명한 요청으로 주소를 직접 부른다.

본문은 ERP `hr/org_sync.py`가 쌓는 `{bundle, batch_kind, rows: [행]}`(한 요청에 한 행)과 같은 모양이다.
"""

from __future__ import annotations

import json

from sqlalchemy import select

from plant_common.codes import code, code_name

from gw.modules.ifm.models import IfLog, IfOutbox
from gw.modules.ifm.services import dispatch_due
from gw.modules.og import services as og
from gw.modules.og.models import OgBizUnit, OgDept, OgEmp
from gw.modules.sy.models import SyUser

from tests.ifhelp import signed_post


def body(bundle, rows, kind="즉시"):
    """ERP가 쌓는 본문 꼴(`org_sync._enqueue`)."""
    return {"bundle": bundle, "batch_kind": kind, "rows": rows}


def post(client, bundle, rows, kind="즉시", **kw):
    return signed_post(client, f"/gw/org/{bundle}", body(bundle, rows, kind), **kw)


def _dept(db, cd):
    with db() as s:
        return s.scalars(select(OgDept).where(OgDept.dept_cd == cd)).first()


def _held(db):
    with db() as s:
        rows = list(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-01").order_by(IfOutbox.outbox_seq)))
        return [(r.if_key, code_name(r.state), r.hold_reason, r.held_rows, r.path) for r in rows]


# ERP `dept_row`가 만드는 그대로의 견본(키 이름 확인용)
ERP_DEPT = {"dept_cd": "TD9", "dept_name": "시험부서", "up_dept_cd": None, "biz_unit_cd": "P1", "sort_order": 3, "head_emp_no": None,
            "begin_date": "2027-01-01", "end_date": None, "use_yn": True, "changed_at": "2027-01-04T10:00:00"}
# 한 번도 보내지 않은 코드를 지운 사원 행(ERP `push_emp(deleted=True)`)
ERP_EMP_DELETED = {"emp_no": "T9", "deleted": True, "changed_at": "2027-02-01T09:00:00"}


# ---------------------------------------------------------------- 7.5 응답·세 묶음

def test_three_bundles_received_7_5(client, db, row_bu, row_dept, row_emp):  # 7.5: 사업단위 → 부서 → 사원, 응답 {result, processed, skipped, held, errors, warnings}
    r = post(client, "biz-units", [row_bu("TB9", "시험사업단위")])
    assert r.status_code == 200
    assert r.json() == {"result": "ok", "processed": 1, "skipped": 0, "held": 0, "errors": [], "warnings": []}
    r = post(client, "depts", [row_dept("TD9", "시험부서", bu="TB9")])
    assert r.status_code == 200 and r.json()["processed"] == 1
    r = post(client, "employees", [row_emp("T9001", "시험사원", dept="TD9")])
    assert r.status_code == 200 and r.json()["processed"] == 1 and r.json()["errors"] == []
    with db() as s:
        assert s.scalars(select(OgBizUnit).where(OgBizUnit.biz_unit_cd == "TB9")).one().biz_unit_name == "시험사업단위"
        assert s.scalars(select(OgDept).where(OgDept.dept_cd == "TD9")).one().biz_unit_cd == "TB9"
        assert s.scalars(select(OgEmp).where(OgEmp.emp_no == "T9001")).one().dept_cd == "TD9"


def test_erp_body_shape_as_is_7_5(client, db):  # ERP `dept_row` 키(begin_date 등) 그대로 받는다
    r = post(client, "depts", [ERP_DEPT])
    assert r.status_code == 200 and r.json()["processed"] == 1
    assert _dept(db, "TD9").sort_order == 3


def test_log_key_and_employee_body_summary_7_5(client, db, row_emp):  # 7.5 "기록": 연동키 = `{묶음} {행 수}행`, 사원 묶음은 본문을 요약만
    post(client, "depts", [ERP_DEPT])
    post(client, "employees", [row_emp("T9002", "개인정보", dept="D310")])
    with db() as s:
        logs = list(s.scalars(select(IfLog).where(IfLog.if_no == "IF-GW-01").order_by(IfLog.log_seq)))
    assert [lg.if_key for lg in logs] == ["depts 1행", "employees 1행"]
    assert logs[0].body_is_summary is False and "TD9" in logs[0].body
    assert logs[1].body_is_summary is True and "T9002" not in logs[1].body and "sha256" in logs[1].body
    assert logs[1].processed_count == 1


# ---------------------------------------------------------------- 7.5 순서

def test_old_changed_at_is_skipped_7_5(client, row_dept):  # 7.5 "순서": changed_at ≤ 저장된 값이면 skipped(오류 아님)
    assert post(client, "depts", [row_dept("TD9", changed_at="2027-01-04T10:00:00")]).json()["processed"] == 1
    r = post(client, "depts", [row_dept("TD9", "옛이름", changed_at="2027-01-04T09:00:00")])
    assert r.status_code == 200 and (r.json()["processed"], r.json()["skipped"], r.json()["errors"]) == (0, 1, [])
    r = post(client, "depts", [row_dept("TD9", "같은시각", changed_at="2027-01-04T10:00:00")])  # 전체 재전송: 같은 changed_at도 건너뜀
    assert r.json()["skipped"] == 1


def test_newer_changed_at_overwrites_keeps_hide_7_5(client, db, row_dept):  # 7.5 "덮어쓰기": 그룹웨어 칸(숨김)은 그대로
    post(client, "depts", [row_dept("TD9", "처음")])
    with db() as s:
        s.scalars(select(OgDept).where(OgDept.dept_cd == "TD9")).one().gw_hide_yn = True
    post(client, "depts", [row_dept("TD9", "바뀜", changed_at="2027-01-05T10:00:00")])
    d = _dept(db, "TD9")
    assert d.dept_name == "바뀜" and d.gw_hide_yn is True


# ---------------------------------------------------------------- 7.5 부모 없음·보류·풀기

def test_dept_without_biz_unit_held_then_released_7_5(client, db, row_bu, row_dept):  # 7.5 "부모 없음"·"보류 풀기"
    r = post(client, "depts", [row_dept("TD9", "고아부서", bu="TB9")])
    assert r.status_code == 200
    assert (r.json()["processed"], r.json()["held"], r.json()["errors"]) == (0, 1, [])
    assert _dept(db, "TD9") is None
    assert _held(db) == [("부서 TD9", "보류", "기준정보 대기 사업단위 TB9", 1, "/gw/org/depts")]
    # 부모가 오면 그 보류가 풀리고(대기), 송신 작업이 받는 처리를 다시 불러 반영된다
    post(client, "biz-units", [row_bu("TB9")])
    assert _held(db)[0][1] == "대기"
    assert dispatch_due().picked == 1
    assert _dept(db, "TD9").biz_unit_cd == "TB9"
    assert _held(db)[0][1] == "성공"


def test_emp_without_dept_held_then_released_7_5(client, db, row_dept, row_emp):  # 사원의 부모는 부서
    r = post(client, "employees", [row_emp("T9003", dept="TD9")])
    assert r.json()["held"] == 1
    assert _held(db)[0][:3] == ("사원 T9003", "보류", "기준정보 대기 부서 TD9")
    post(client, "depts", [row_dept("TD9", bu="P1")])
    dispatch_due()
    with db() as s:
        assert s.scalars(select(OgEmp).where(OgEmp.emp_no == "T9003")).one().dept_cd == "TD9"


def test_held_rows_do_not_replace_each_other_7_5(client, db, row_dept):  # 다른 행의 보류는 서로 대체하지 않는다. 같은 행의 새 보류는 옛 것을 대체한다
    post(client, "depts", [row_dept("TD8", bu="TB9")])
    post(client, "depts", [row_dept("TD9", bu="TB9")])
    assert [h[1] for h in _held(db)] == ["보류", "보류"]
    post(client, "depts", [row_dept("TD9", bu="TB9", changed_at="2027-01-05T10:00:00")])
    assert sorted(h[1] for h in _held(db)) == ["보류", "보류", "취소"]


def test_reprocess_holds_again_when_parent_still_missing_7_5(client, db, row_dept):  # 재처리 때 부모가 아직 없으면 그 건은 다시 보류로 남는다
    post(client, "depts", [row_dept("TD9", bu="TB9")])
    with db() as s:
        from gw.modules.ifm.services import release_hold
        assert release_hold("기준정보 대기 사업단위 TB9", session=s) == 1
    dispatch_due()
    h = _held(db)
    assert len(h) == 1 and h[0][1] == "보류" and h[0][2] == "기준정보 대기 사업단위 TB9"


def test_multi_row_request_parent_first_and_child_held_7_5(client, db, row_bu, row_dept):  # 같은 요청 안에서 부모가 앞이면 바로 처리, 뒤면 그 행만 보류
    rows = [row_bu("TB9"), row_dept("TD9", bu="TB9")]
    assert post(client, "mixed", rows).status_code == 404  # 묶음이 다르면 거절(아래 별도 시험). 여기서는 부서만 묶어 시험한다
    r = post(client, "depts", [row_dept("TD1", bu="TB9"), row_dept("TD2", bu="P1")])
    assert (r.json()["processed"], r.json()["held"]) == (1, 1)
    assert _dept(db, "TD2") is not None and _dept(db, "TD1") is None
    assert _held(db)[0][0] == "부서 TD1"
    # 보류 건의 본문은 그 행 하나만 담는다
    with db() as s:
        payload = json.loads(s.scalars(select(IfOutbox)).one().payload)
    assert [x["dept_cd"] for x in payload["rows"]] == ["TD1"]


# ---------------------------------------------------------------- 7.5 부분 실패

def test_partial_errors_rest_processed_7_5(client, db, row_dept):  # 7.5 "응답": 형식이 틀린 행은 errors[](키, 사유), 나머지는 처리
    bad = row_dept("TD7")
    bad["dept_name"] = None
    r = post(client, "depts", [row_dept("TD5"), bad, row_dept("TD6")])
    j = r.json()
    assert r.status_code == 200 and (j["processed"], j["skipped"], j["held"]) == (2, 0, 0)
    assert len(j["errors"]) == 1 and j["errors"][0]["key"] == "TD7" and "부서명" in j["errors"][0]["reason"]
    assert _dept(db, "TD5") is not None and _dept(db, "TD6") is not None and _dept(db, "TD7") is None
    with db() as s:
        lg = s.scalars(select(IfLog).where(IfLog.if_no == "IF-GW-01")).one()
    assert (lg.processed_count, lg.error_count, lg.if_key) == (2, 1, "depts 3행")


def test_whole_body_invalid_422_7_5(client):  # 7.5 "응답": 본문 전체가 틀리면 422
    assert signed_post(client, "/gw/org/depts", ["x"]).status_code == 422
    assert signed_post(client, "/gw/org/depts", {"rows": "x"}).status_code == 422
    assert signed_post(client, "/gw/org/depts", {"bundle": "depts", "batch_kind": "아무때나", "rows": []}).status_code == 422
    assert signed_post(client, "/gw/org/depts", {"bundle": "employees", "rows": []}).status_code == 422  # 주소와 본문의 묶음이 다름
    assert signed_post(client, "/gw/org/depts", raw=b"{not json").status_code == 400  # 수신 장치(7.13)가 거절


def test_bad_bundle_name_rejected_7_5(client):  # 묶음 이름이 틀리면 거절(404)
    r = signed_post(client, "/gw/org/teams", {"rows": []})
    assert r.status_code == 404 and r.json()["result"] == "error"


# ---------------------------------------------------------------- 7.5 경고 알림

def test_warnings_in_response_and_notice_7_5(client, notices, row_dept):  # 7.5 "수신 경고 알림": 경고가 있으면 IF-ORG-WARN을 시스템관리자에게
    r = post(client, "depts", [row_dept("TD9", up="NOPE")])
    assert r.status_code == 200 and r.json()["processed"] == 1
    assert len(r.json()["warnings"]) == 1 and "NOPE" in r.json()["warnings"][0]
    n = [c for c in notices if c["rule_cd"] == "IF-ORG-WARN"]
    assert len(n) == 1 and "NOPE" in n[0]["params"]["warning"]
    assert n[0]["recipients"] and all(role == "시스템관리자" for _, role in n[0]["recipients"])


def test_warning_logged_in_if_log_7_5(client, db, row_dept):  # 경고는 연동 기록에 업무경고로 남는다
    post(client, "depts", [row_dept("TD9", up="NOPE")])
    with db() as s:
        lg = s.scalars(select(IfLog).where(IfLog.if_no == "IF-GW-01")).one()
    assert code_name(lg.gw_result) == "경고" and "NOPE" in lg.warn_detail


def test_alert_goes_to_sysadmin_group_through_nt_7_5(client, db, row_dept, make_user):  # 알림 엔진까지: 시스템관리자 그룹 구성원에게 화면 알림
    from gw.modules.nt.models import NtItem
    u = make_user("sysadm1", ["SYSADMIN"])
    post(client, "depts", [row_dept("TD9", up="NOPE")])
    with db() as s:
        items = list(s.scalars(select(NtItem).where(NtItem.recipient_user_seq == u.user_seq)))
    assert len(items) == 1 and "NOPE" in items[0].card_json


# ---------------------------------------------------------------- 7.4·7.6 사원 뒤처리

def test_new_internal_employee_gets_account_and_link_mail_after_commit_7_4(client, db, row_emp, mails):  # 7.4: 새 재직 내부사원 → 계정 + 커밋 뒤 설정 링크 메일
    r = post(client, "employees", [row_emp("T9010", "새사원", dept="D310", email="t9010@example.local")])
    assert r.status_code == 200 and r.json()["processed"] == 1
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "T9010")).one()
        assert code_name(u.pw_type) == "미설정"
    assert [m.to for m in mails()] == ["t9010@example.local"]


def test_external_employee_has_no_account_8_4(client, db, row_emp, mails):  # 8.4: 외부직원은 계정을 만들지 않는다. 7.17 송지호처럼 근무부서만 있어도 받는다
    row = row_emp("X9001", "송외부", dept=None, work_dept="D310", kind="외부사원", employ="소속외근로자", grade=None, duty=None, email=None)
    row["cust_name"] = "시험협력사"
    r = post(client, "employees", [row])
    assert r.status_code == 200 and r.json()["processed"] == 1 and r.json()["held"] == 0
    with db() as s:
        e = s.scalars(select(OgEmp).where(OgEmp.emp_no == "X9001")).one()
        assert e.ext_company_name == "시험협력사" and e.work_dept_cd == "D310"
        assert s.scalars(select(SyUser).where(SyUser.user_id == "X9001")).first() is None
    assert mails() == []


def test_retire_stops_account_ends_sessions_calls_listener_7_6(client, db, row_emp, make_user, login_as):  # 7.6 → 퇴직: 계정 영구중지·세션 종료, 커밋 뒤 리스너
    u = make_user("T9020", name="곧퇴직", dept="D310")
    c = login_as("T9020")
    assert c.get("/api/v1/gw/auth/me").status_code == 200
    seen = []

    @og.og_listener("퇴직")
    def _l(emp_no, before, after):
        seen.append((emp_no, before["work_status"], after["work_status"]))

    # 처음 받는 사원이 아니라 이미 있는 사원: 같은 사번으로 재직을 먼저 받아 두고 퇴직으로 바꾼다
    post(client, "employees", [row_emp("T9020", "곧퇴직", dept="D310", changed_at="2027-01-04T10:00:00")])
    r = post(client, "employees", [row_emp("T9020", "곧퇴직", dept="D310", status="퇴직", changed_at="2027-03-01T10:00:00",
                                           retire_date="2027-02-28")])
    assert r.status_code == 200 and r.json()["processed"] == 1
    with db() as s:
        assert code_name(s.get(SyUser, u.user_seq).user_status) == "영구중지"
    assert c.get("/api/v1/gw/auth/me").status_code == 401  # 세션이 끝났다
    assert seen == [("T9020", "재직", "퇴직")]


def test_listener_not_called_when_rolled_back_7_6(client, db, row_emp):  # 롤백되면 커밋 뒤 처리도 부르지 않는다(본문 전체가 거절되는 경우는 행을 반영하지 않는다)
    seen = []

    @og.og_listener(["직책변경", "퇴직", "휴직", "복직", "부서이동"])
    def _l(emp_no, before, after):
        seen.append(emp_no)

    post(client, "employees", [row_emp("T9021", dept="D310")])
    signed_post(client, "/gw/org/employees", {"batch_kind": "아무때나", "rows": [row_emp("T9021", dept="D310", duty="팀장")]})
    assert seen == []


def test_listener_after_reprocess_of_held_emp_7_6(client, db, row_emp, row_dept):  # 보류됐다 재처리로 반영된 사원도 커밋 뒤 사건을 부른다(계정 설정 링크 메일)
    from gw.modules.sy.models import SyUser as U
    post(client, "employees", [row_emp("T9022", dept="TD9", email="t9022@example.local")])
    post(client, "depts", [row_dept("TD9", bu="P1")])
    dispatch_due()
    with db() as s:
        assert s.scalars(select(U).where(U.user_id == "T9022")).first() is not None


def test_deleted_emp_row_retires_account_7_5(client, db, row_emp, make_user):  # 7.5 "삭제": 계정이 있는 사원이면 퇴직과 같은 계정 처리. ERP 삭제 행은 사번·deleted·changed_at만 온다
    u = make_user("T9", name="지운사원", dept="D310")
    post(client, "employees", [row_emp("T9", "지운사원", dept="D310", changed_at="2027-01-04T10:00:00")])
    r = post(client, "employees", [ERP_EMP_DELETED])
    assert r.json()["processed"] == 1 and r.json()["errors"] == []
    with db() as s:
        assert s.scalars(select(OgEmp).where(OgEmp.emp_no == "T9")).one().erp_deleted is True
        assert code_name(s.get(SyUser, u.user_seq).user_status) == "영구중지"


def test_emp_codes_created_from_row_7_5(client, db, row_emp):  # 7.5 "코드": 사원 행의 코드가 ERP 행으로 만들어진다
    row = row_emp("T9030", dept="D310")
    row["grade"] = {"code": "2004098", "name": "수석연구원"}
    assert post(client, "employees", [row]).json()["processed"] == 1
    with db() as s:
        assert code("2004", "수석연구원", session=s) == "2004098"


# ---------------------------------------------------------------- 7.13 수신 공통

def test_same_request_id_replayed_not_reprocessed_7_13(client, db, row_dept):  # 같은 요청ID가 다시 오면 처리하지 않고 앞의 응답을 돌려준다
    rid = "11111111-1111-4111-8111-111111111111"
    r1 = post(client, "depts", [row_dept("TD9", "처음")], request_id=rid)
    r2 = post(client, "depts", [row_dept("TD9", "다시", changed_at="2027-02-01T10:00:00")], request_id=rid)
    assert r1.status_code == r2.status_code == 200
    assert r2.json()["processed"] == 1 and r2.json() == r1.json()
    assert _dept(db, "TD9").dept_name == "처음"


def test_account_without_permission_403_7_13(client, db, row_dept):  # 허용 안 된 계정은 403
    from gw.modules.ifm.models import IfAccount
    with db() as s:
        s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-gw")).one().allowed_if = "IF-GW-02"
    r = post(client, "depts", [row_dept("TD9")])
    assert r.status_code == 403 and _dept(db, "TD9") is None


def test_bad_signature_401_7_13(client, row_dept):  # 서명이 틀리면 401
    r = post(client, "depts", [row_dept("TD9")], key="wrong-key-0123456789abcdef0123456789abcdef")
    assert r.status_code == 401
