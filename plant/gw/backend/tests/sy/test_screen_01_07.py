"""01-07 사용자관리 (01 5.7절, 4.3·4.5절, 8.1·8.2·8.4·8.5절): 조회, 저장, 처리 버튼, 권한. 시연 seed가 있다는 전제다."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from gw.modules.sy.models import (
    SyAccountChangeLog, SyGroupFuncAuth, SyFunc, SyLoginLog, SyPwSetupToken, SySession, SyUser, SyUserGroup,
)
from tests.conftest import PASSWORD

URL = "/api/v1/gw/sy/01-07"


@pytest.fixture()
def sysadm(make_user, login_as):
    make_user("t07adm", ["SYSADMIN"])
    return login_as("t07adm")


@pytest.fixture()
def auditor(make_user, login_as):
    make_user("t07aud", ["AUDIT"])
    return login_as("t07aud")


def q(c, cond=None):
    r = c.post(URL + "/query", json={"cond": cond or {}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def row_of(c, user_id):
    found = [r for r in q(c, {"user_id": user_id}) if r["user_id"] == user_id]
    assert len(found) == 1, found
    return found[0]


def act(c, aid, rows=None, params=None):
    return c.post(f"{URL}/actions/{aid}", json={"rows": rows or [], "params": params or {}})


def save(c, rows):
    return c.post(URL + "/save", json={"head": None, "sheets": {"sheet1": rows}})


def logs(db, user_seq):
    with db() as s:
        return [(code_name(a.work_kind), a.detail) for a in s.scalars(
            select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == user_seq, SyAccountChangeLog.target_kind == "사용자")
            .order_by(SyAccountChangeLog.log_seq))]


# ---------------------------------------------------------------- 정의·권한 (5.7, 8.1, 8.2)


def test_definition_matches_5_7(sysadm):  # 5.7: 버튼·조회조건·시트 칸
    d = sysadm.get(URL + "/def").json()
    assert d["auth"]["can_rw"] and d["def"]["name"] == "사용자관리"
    assert d["def"]["buttons"] == ["query", "save"]
    assert [a["label"] for a in d["def"]["actions"]] == ["미등록사원추가", "설정 링크 보내기", "임시 비밀번호 발급", "로그인정보 초기화",
                                                       "세션 끊기", "권한검토 완료"]
    assert [f["label"] for f in d["def"]["cond"]] == ["사용자ID", "이름", "부서", "사용자상태", "비밀번호유형", "권한검토 대상만",
                                                     "계정 없는 재직 사원만"]
    cols = {c["name"]: c for c in d["def"]["sheets"][0]["columns"]}
    assert [c["label"] for c in d["def"]["sheets"][0]["columns"] if not c.get("hidden")] == [
        "선택", "사용자ID", "이름", "부서", "직급·직책", "재직구분", "고용형태", "이메일", "사용자상태", "비밀번호유형", "사용시작일",
        "사용종료일", "2단계 인증", "최종로그인일시", "실패 횟수", "권한그룹", "권한검토"]
    editable = {n for n, c in cols.items() if not c.get("readonly") and not c.get("hidden") and n != "sel"}
    assert editable == {"user_status", "use_from", "use_to"}  # 고치는 것은 사용자상태와 사용기간뿐
    assert d["def"]["sheets"][0]["row_delete"] is False  # 행삭제는 없다
    assert d["def"]["sheets"][0]["row_add"] is True  # [미등록사원추가]가 채운 새 행을 저장하므로 켠다(화면-정의-규격 2.7절)


def test_permissions_8_1_8_2(sysadm, auditor, make_user, login_as, client):  # 8.1: SYSADMIN 읽고쓰기, AUDIT 읽기, 일반·결재관리자 403
    assert sysadm.post(URL + "/query", json={"cond": {}}).status_code == 200
    assert auditor.post(URL + "/query", json={"cond": {}}).status_code == 200
    ad = auditor.get(URL + "/def").json()
    assert not ad["auth"]["can_rw"] and ad["def"]["actions"] == []  # 버튼이 모두 숨는다
    assert save(auditor, []).status_code == 403
    assert act(auditor, "send_link", [{"user_seq": 1}]).status_code == 403
    make_user("t07gen")
    make_user("t07appr", ["APPRADMIN"])
    assert login_as("t07gen").post(URL + "/query", json={"cond": {}}).status_code == 403
    assert login_as("t07appr").post(URL + "/query", json={"cond": {}}).status_code == 403
    assert client.post(URL + "/query", json={"cond": {}}).status_code == 401


def test_func_right_needed_for_reset_buttons_8_2(sysadm, db):  # 8.2: SY.USER.RESET이 없으면 버튼이 숨고 API는 403, 저장은 된다
    with db() as s:
        f = s.scalars(select(SyFunc).where(SyFunc.func_cd == "SY.USER.RESET")).one()
        for a in s.scalars(select(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq)):
            s.delete(a)
    labels = [a["label"] for a in sysadm.get(URL + "/def").json()["def"]["actions"]]
    assert labels == ["미등록사원추가", "권한검토 완료"]
    for aid in ("send_link", "temp_password", "reset_login", "kill_sessions"):
        assert act(sysadm, aid, [{"user_seq": 1}]).status_code == 403
    assert save(sysadm, []).status_code == 200


# ---------------------------------------------------------------- 조회 (5.7)


def test_query_rows_and_masked_email_5_7(sysadm, make_user):  # 5.7: 이메일은 앞 세 글자만, 권한그룹은 목록, 2단계 인증 대상
    r = row_of(sysadm, "090011")  # 임수빈(시연): 일반 + 결재관리자
    assert r["emp_name"] == "임수빈" and r["email_mask"] == "sub***" and "@" not in r["email_mask"]
    assert r["user_status_nm"] == "영구사용" and r["pw_type_nm"] == "인증" and r["work_status_nm"] == "재직"
    assert r["mfa_yn"] is True and "결재관리자" in r["group_names"] and "일반" in r["group_names"]
    assert row_of(sysadm, "100009")["mfa_yn"] is False
    ids = {x["user_id"] for x in q(sysadm)}
    assert "SYSTEM" not in ids and "SYSTEM-ERP" not in ids  # 로그인 불가 시스템 계정은 보이지 않는다


def test_query_conditions_5_7(sysadm, make_user, db):  # 5.7 조회조건: 사용자ID·이름·부서·사용자상태·비밀번호유형·권한검토 대상만
    make_user("t07a", name="가나다", dept="TD1")
    make_user("t07b", name="라마바", dept="TD2", status="잠김", unset=True)
    assert {r["user_id"] for r in q(sysadm, {"user_id": "t07a"})} >= {"t07a", "t07adm"}
    assert [r["user_id"] for r in q(sysadm, {"emp_name": "가나다"})] == ["t07a"]
    with db() as s:
        from gw.modules.og.models import OgDept
        td2 = s.scalars(select(OgDept).where(OgDept.dept_cd == "TD2")).one().dept_seq
        s.scalars(select(SyUser).where(SyUser.user_id == "t07a")).one().auth_review_yn = True
    assert [r["user_id"] for r in q(sysadm, {"dept_seq": td2})] == ["t07b"]
    assert [r["user_id"] for r in q(sysadm, {"user_id": "t07", "user_status": code("1501", "잠김")})] == ["t07b"]
    assert [r["user_id"] for r in q(sysadm, {"user_id": "t07", "pw_type": code("1502", "미설정")})] == ["t07b"]
    assert [r["user_id"] for r in q(sysadm, {"review_only": True})] == ["t07a"]


def test_query_accountless_only_5_7(sysadm, make_user, db):  # 5.7 ☐계정 없는 재직 사원만: 재직 내부사원만(외부·퇴직 제외)
    from gw.modules.og.models import OgEmp
    make_user("t07x", ext=True)
    make_user("t07ret", work_status="퇴직")
    with db() as s:
        e = OgEmp(emp_no="T07N1", emp_name="미등록", email="n1@example.local", dept_cd="TD1", work_dept_cd="TD1",
                  work_status=code("2003", "재직"), employ_type=code("2002", "정규직"), emp_kind=code("2001", "내부사원"))
        s.add(e)
        s.flush()
        s.delete(s.scalars(select(SyUser).where(SyUser.user_id == "t07ret")).one())
    rows = q(sysadm, {"no_account": True})
    ids = {r["user_id"] for r in rows}
    assert "T07N1" in ids and "t07x" not in ids and "t07ret" not in ids and "X250031" not in ids
    assert all(r["user_seq"] is None for r in rows)  # 읽기 전용 행


# ---------------------------------------------------------------- 미등록사원추가·계정 만들기 (5.7, 8.4)


def _new_emp(db, emp_no, *, kind="내부사원", work="재직", employ="정규직", email="m@example.local", retire=None):
    from gw.modules.og.models import OgEmp
    with db() as s:
        s.add(OgEmp(emp_no=emp_no, emp_name=f"신입{emp_no}", email=email, dept_cd="D120", work_dept_cd="D120",
                    work_status=code("2003", work), employ_type=code("2002", employ), emp_kind=code("2001", kind),
                    retire_date=retire))


def test_add_missing_then_save_creates_account_5_7(sysadm, db):  # 5.7 [미등록사원추가] → [저장]: 계정은 저장해야 생긴다
    _new_emp(db, "T07N2")
    r = act(sysadm, "add_missing", params={"emp_no": "T07N2"})
    assert r.status_code == 200, r.text
    new = r.json()["rows"]["sheet1"]
    assert len(new) == 1 and new[0]["_state"] == "A" and new[0]["user_id"] == "T07N2" and new[0]["user_status_nm"] == "영구사용"
    with db() as s:
        assert s.scalars(select(SyUser).where(SyUser.user_id == "T07N2")).first() is None  # 아직 없다
    assert save(sysadm, new).status_code == 200
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "T07N2")).one()
        assert code_name(u.user_status) == "영구사용" and code_name(u.pw_type) == "미설정" and u.created_kind == "수동"
        assert u.pw_hash is None and u.can_login and not u.is_super
        seq = u.user_seq
    kinds = [k for k, _ in logs(db, seq)]
    assert kinds == ["생성"]  # 7.16 계정 변경 기록
    assert [r for r in q(sysadm, {"user_id": "T07N2"})][0]["user_seq"] == seq


def test_add_missing_all_lists_only_active_internal_8_4(sysadm, db):  # 8.4: 외부직원은 시트에 넣지 않는다
    _new_emp(db, "T07N3")
    _new_emp(db, "T07X3", kind="외부사원", employ="소속외근로자")
    ids = {r["user_id"] for r in act(sysadm, "add_missing").json()["rows"]["sheet1"]}
    assert "T07N3" in ids and "T07X3" not in ids and "X250031" not in ids


@pytest.mark.parametrize("emp_no,kw,part", [
    ("T07X4", dict(kind="외부사원", employ="소속외근로자"), "외부직원"),
    ("T07R4", dict(work="퇴직"), "재직"),
    ("T07H4", dict(work="휴직"), "재직"),
])
def test_cannot_create_account_for_external_or_not_active_8_4(sysadm, db, emp_no, kw, part):  # 4.3·8.4: 외부직원·퇴직·휴직은 계정 금지
    _new_emp(db, emp_no, **kw)
    r = act(sysadm, "add_missing", params={"emp_no": emp_no})
    assert r.status_code == 422 and part in r.json()["message"]
    assert r.json()["errors"][0]["block"] == "params" and r.json()["errors"][0]["field"] == "emp_no"
    # 요청을 직접 만들어 저장해도 서버가 거절한다
    r = save(sysadm, [{"_state": "A", "user_id": emp_no, "user_status": code("1501", "영구사용")}])
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert (e["block"], e["row"], e["field"]) == ("sheet1", 0, "user_id") and part in e["message"]
    with db() as s:
        assert s.scalars(select(SyUser).where(SyUser.user_id == emp_no)).first() is None


def test_create_rejects_existing_account_and_unknown_5_7(sysadm):  # 이미 계정이 있는 사원·없는 사번
    for uid in ("090011", "NOPE99"):
        r = save(sysadm, [{"_state": "A", "user_id": uid}])
        assert r.status_code == 422 and r.json()["errors"][0]["field"] == "user_id"


def test_term_employee_default_period_5_7_4_3(sysadm, db):  # 4.3·7.4: 기간제는 기간사용, 사용종료일 = 계약종료일
    end = date(2027, 6, 30)
    _new_emp(db, "T07T1", employ="기간제", retire=end)
    row = act(sysadm, "add_missing", params={"emp_no": "T07T1"}).json()["rows"]["sheet1"][0]
    assert row["user_status_nm"] == "기간사용" and row["use_to"] == end.isoformat()
    assert save(sysadm, [row]).status_code == 200
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "T07T1")).one()
        assert code_name(u.user_status) == "기간사용" and u.use_to == end
    over = {**row, "user_id": "T07T1", "use_to": (end + timedelta(days=1)).isoformat()}
    _new_emp(db, "T07T2", employ="기간제", retire=end)
    r = save(sysadm, [{**over, "user_id": "T07T2"}])
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert (e["block"], e["row"], e["field"]) == ("sheet1", 0, "use_to") and "계약종료일" in e["message"]  # 5.7 사용종료일 ≤ 계약종료일


# ---------------------------------------------------------------- 사용자상태 저장 (5.7, 4.3·4.5)


def _status_row(c, user_id, **chg):
    r = row_of(c, user_id)
    return {**{k: r[k] for k in ("user_seq", "user_id", "user_status", "use_from", "use_to", "updated_at")}, "_state": "U", **chg}


def test_stop_account_ends_sessions_and_logs_4_3(sysadm, make_user, login_as, db):  # 4.3·7.3: 영구중지 → 세션 종료, 앞 상태 보관, 상태변경 기록
    u = make_user("t07s1")
    victim = login_as("t07s1")
    assert victim.get("/api/v1/gw/auth/me").status_code == 200
    r = save(sysadm, [_status_row(sysadm, "t07s1", user_status=code("1501", "영구중지"))])
    assert r.status_code == 200, r.text
    assert victim.get("/api/v1/gw/auth/me").status_code == 401  # 열린 세션이 끝났다
    with db() as s:
        row = s.scalars(select(SyUser).where(SyUser.user_id == "t07s1")).one()
        assert code_name(row.user_status) == "영구중지" and code_name(row.prev_status) == "영구사용"
        assert all(x.ended_at is not None for x in s.scalars(select(SySession).where(SySession.user_seq == u.user_seq)))
    kinds = {k: d for k, d in logs(db, u.user_seq)}
    assert "상태변경" in kinds and "영구사용" in kinds["상태변경"] and "영구중지" in kinds["상태변경"]
    r = victim.post("/api/v1/gw/auth/login", json={"user_id": "t07s1", "password": PASSWORD})
    assert r.status_code == 401  # 영구중지 계정은 로그인할 수 없다 (7.3)


def test_unlock_by_status_5_7_4_5(sysadm, make_user, db):  # 4.5: 잠김 → 영구사용(잠금 해제): 실패 횟수 0
    make_user("t07s2", status="잠김")
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "t07s2")).one()
        u.fail_count, u.prev_status = 5, code("1501", "영구사용")
    assert save(sysadm, [_status_row(sysadm, "t07s2", user_status=code("1501", "영구사용"))]).status_code == 200
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "t07s2")).one()
        assert code_name(u.user_status) == "영구사용" and u.fail_count == 0 and u.prev_status is None


def test_status_limited_to_three_values_5_7(sysadm, make_user):  # 5.7: 사용자상태는 영구사용·기간사용·영구중지로만
    make_user("t07s3")
    for name in ("잠김", "휴면"):
        r = save(sysadm, [_status_row(sysadm, "t07s3", user_status=code("1501", name))])
        assert r.status_code == 422
        e = r.json()["errors"][0]
        assert (e["block"], e["row"], e["field"]) == ("sheet1", 0, "user_status")


def test_status_unchanged_locked_row_may_save_5_7(sysadm, make_user):  # 잠김 행을 그대로 두고 저장해도 오류가 아니다
    make_user("t07s4", status="잠김")
    assert save(sysadm, [_status_row(sysadm, "t07s4")]).status_code == 200


def test_period_needed_for_term_status_5_7(sysadm, make_user):  # 5.7: 기간사용은 사용종료일이 필요하다
    make_user("t07s5")
    r = save(sysadm, [_status_row(sysadm, "t07s5", user_status=code("1501", "기간사용"), use_to=None)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "use_to"
    ok = save(sysadm, [_status_row(sysadm, "t07s5", user_status=code("1501", "기간사용"),
                                   use_from="2027-01-01", use_to="2027-12-31")])
    assert ok.status_code == 200
    bad = save(sysadm, [_status_row(sysadm, "t07s5", user_status=code("1501", "기간사용"),
                                    use_from="2027-05-01", use_to="2027-04-01")])
    assert bad.status_code == 422 and bad.json()["errors"][0]["field"] == "use_to"


def test_term_use_to_not_beyond_contract_5_7(sysadm, make_user, db):  # 5.7: 사용종료일은 기간제의 계약종료일을 넘을 수 없다
    end = date(2027, 3, 31)
    make_user("t07s6", employ_type="기간제")
    with db() as s:
        from gw.modules.og.models import OgEmp
        s.scalars(select(OgEmp).where(OgEmp.emp_no == "t07s6")).one().retire_date = end
    r = save(sysadm, [_status_row(sysadm, "t07s6", user_status=code("1501", "기간사용"), use_to="2027-04-01")])
    assert r.status_code == 422 and "계약종료일" in r.json()["errors"][0]["message"]
    assert save(sysadm, [_status_row(sysadm, "t07s6", user_status=code("1501", "기간사용"), use_to=end.isoformat())]).status_code == 200


def test_retired_stays_stopped_5_7_4_3(sysadm, make_user, db):  # 5.7: 퇴직 사원은 영구중지에서 바꿀 수 없다
    make_user("t07s7", work_status="퇴직", status="영구중지")
    r = save(sysadm, [_status_row(sysadm, "t07s7", user_status=code("1501", "영구사용"))])
    assert r.status_code == 422 and "퇴직" in r.json()["errors"][0]["message"]
    assert r.json()["errors"][0]["field"] == "user_status"


def test_cannot_change_own_status_8_5(auditor, sysadm, make_user, login_as, db):  # 8.5: 자기 계정 상태는 바꿀 수 없다(403)
    row = _status_row(sysadm, "t07adm", user_status=code("1501", "영구중지"))
    r = save(sysadm, [row])
    assert r.status_code == 403 and "자기 자신" in r.json()["message"]
    with db() as s:
        assert code_name(s.scalars(select(SyUser).where(SyUser.user_id == "t07adm")).one().user_status) == "영구사용"
    r2 = act(sysadm, "reset_login", [{"user_seq": row["user_seq"]}])
    assert r2.status_code == 403  # 초기화로 자기 상태를 바꾸는 길도 막는다


def test_row_delete_and_readonly_ignored_5_7(sysadm, make_user, db):  # 5.7: 행삭제는 없다. 회색 칸은 요청 값을 믿지 않는다
    make_user("t07s8")
    base = _status_row(sysadm, "t07s8")
    r = save(sysadm, [{**base, "_state": "D"}])
    assert r.status_code == 422 and r.json()["errors"][0]["row"] == 0
    r = save(sysadm, [{**base, "pw_type": code("1502", "임시"), "fail_count": 3, "email_mask": "x", "user_id": "hack"}])
    assert r.status_code == 200
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "t07s8")).one()
        assert code_name(u.pw_type) == "인증" and u.fail_count == 0
        assert s.scalars(select(SyUser).where(SyUser.user_id == "hack")).first() is None


def test_stale_update_409_2_2(sysadm, make_user):  # 규격 2.2: 낙관적 잠금
    make_user("t07s9")
    row = _status_row(sysadm, "t07s9", user_status=code("1501", "영구중지"), updated_at="2020-01-01T00:00:00")
    assert save(sysadm, [row]).status_code == 409


# ---------------------------------------------------------------- 설정 링크·임시 비밀번호·초기화·세션 끊기 (5.7, 7.3, 7.4)


def test_send_link_5_7_7_4(sysadm, make_user, mails, setup_token, db):  # 5.7 [설정 링크 보내기]: 메일 링크(30분), 가려서 기록
    u = make_user("t07l1", unset=True, email="t07l1@example.local")
    r = act(sysadm, "send_link", [{"user_seq": u.user_seq}])
    assert r.status_code == 200, r.text
    assert r.json()["result"]["sent"] == [{"user_id": "t07l1", "sent_to": "t0***@example.local"}]  # 받는 주소는 가려서
    tok = setup_token("t07l1@example.local")
    assert tok not in r.text  # 응답에 토큰이 없다
    with db() as s:
        row = s.scalars(select(SyPwSetupToken).where(SyPwSetupToken.user_seq == u.user_seq)).one()
        assert row.purpose == "첫설정" and row.requested_by is not None and row.used_at is None
        assert row.expires_at - row.requested_at == timedelta(minutes=30)
        assert tok not in " ".join(d for _, d in logs(db, u.user_seq))
    assert "설정링크발송" in [k for k, _ in logs(db, u.user_seq)]


def test_send_link_purpose_reset_for_existing_password(sysadm, make_user, db):  # 비밀번호가 있는 계정은 `초기화` 링크
    u = make_user("t07l2")
    assert act(sysadm, "send_link", [{"user_seq": u.user_seq}]).status_code == 200
    with db() as s:
        assert s.scalars(select(SyPwSetupToken).where(SyPwSetupToken.user_seq == u.user_seq)).one().purpose == "초기화"


def test_send_link_without_email_or_stopped_409(sysadm, make_user):  # 이메일이 없거나 영구중지면 거절
    a = make_user("t07l3", email="")
    r = act(sysadm, "send_link", [{"user_seq": a.user_seq}])
    assert r.status_code == 409 and "임시 비밀번호" in r.json()["message"]
    b = make_user("t07l4", status="영구중지")
    assert act(sysadm, "send_link", [{"user_seq": b.user_seq}]).status_code == 409


def test_buttons_need_a_real_account_row_5_7(sysadm):  # 계정 없는 행·행 없음
    assert act(sysadm, "send_link", [{"user_seq": None, "user_id": "T0"}]).status_code == 422
    assert act(sysadm, "send_link", []).status_code == 422
    assert act(sysadm, "send_link", [{"user_seq": 999999}]).status_code == 404


def test_temp_password_shown_once_not_mailed_5_7(sysadm, make_user, mails, login_as, db):  # 5.7: 발급자 화면에 한 번만, 메일 없음, 임시 → 첫 로그인 변경
    u = make_user("t07t1", email="t07t1@example.local", unset=True)
    before = len(mails())
    r = act(sysadm, "temp_password", [{"user_seq": u.user_seq}])
    assert r.status_code == 200, r.text
    shown = r.json()["show"]
    assert len(shown) == 1 and shown[0]["copy"] is True
    pw = shown[0]["value"]
    assert len(mails()) == before  # 메일로 보내지 않는다
    assert pw not in str(r.json()["result"]) and pw not in r.json()["message"]
    with db() as s:
        row = s.scalars(select(SyUser).where(SyUser.user_id == "t07t1")).one()
        assert code_name(row.pw_type) == "임시" and row.pw_hash and pw not in row.pw_hash
        assert pw not in " ".join(d for _, d in logs(db, u.user_seq))  # 기록에 원문이 없다
    c = login_as("t07t1", pw)  # 로그인은 되지만 변경 화면만 열린다
    me = c.get("/api/v1/gw/auth/me").json()
    assert me["must_change_password"] is True
    q2 = act(sysadm, "temp_password", [{"user_seq": u.user_seq}]).json()["show"][0]["value"]
    assert q2 != pw  # 다시 발급하면 다른 값
    assert pw not in sysadm.post(URL + "/query", json={"cond": {"user_id": "t07t1"}}).text  # 조회에도 없다


def test_temp_password_stopped_409_and_ends_sessions(sysadm, make_user, login_as):  # 영구중지는 불가, 쓰면 열린 세션이 끝난다
    stopped = make_user("t07t2", status="영구중지")
    assert act(sysadm, "temp_password", [{"user_seq": stopped.user_seq}]).status_code == 409
    u = make_user("t07t3")
    c = login_as("t07t3")
    assert act(sysadm, "temp_password", [{"user_seq": u.user_seq}]).status_code == 200
    assert c.get("/api/v1/gw/auth/me").status_code == 401


def test_reset_login_info_4_3_5_7(sysadm, make_user, mails, setup_token, db):  # 4.3·5.7: 실패 0, 앞 상태, 비밀번호 미설정, 설정 링크
    u = make_user("t07r1", status="잠김", email="t07r1@example.local")
    with db() as s:
        row = s.scalars(select(SyUser).where(SyUser.user_id == "t07r1")).one()
        row.fail_count, row.prev_status = 5, code("1501", "영구사용")
    r = act(sysadm, "reset_login", [{"user_seq": u.user_seq}])
    assert r.status_code == 200, r.text
    assert r.json()["result"]["rows"][0]["link_sent"] is True
    with db() as s:
        row = s.scalars(select(SyUser).where(SyUser.user_id == "t07r1")).one()
        assert row.fail_count == 0 and code_name(row.user_status) == "영구사용" and code_name(row.pw_type) == "미설정"
        assert row.pw_hash is None and row.prev_status is None
        assert s.scalars(select(SyPwSetupToken).where(SyPwSetupToken.user_seq == u.user_seq)).one().purpose == "초기화"
    assert setup_token("t07r1@example.local")
    assert "초기화" in [k for k, _ in logs(db, u.user_seq)]


def test_reset_login_info_dormant_and_stopped_no_email_4_3(sysadm, make_user, db):  # 휴면·영구중지(퇴직 아님)도 초기화. 메일이 없으면 링크 없이
    a = make_user("t07r2", status="휴면")
    b = make_user("t07r3", status="영구중지", email="")
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.user_id == "t07r3")).one().prev_status = code("1501", "기간사용")
    r = act(sysadm, "reset_login", [{"user_seq": a.user_seq}, {"user_seq": b.user_seq}])
    assert r.status_code == 200
    res = {x["user_id"]: x for x in r.json()["result"]["rows"]}
    assert res["t07r2"]["user_status"] == "영구사용" and res["t07r3"]["user_status"] == "기간사용"
    assert res["t07r3"]["link_sent"] is False and "t07r3" in r.json()["message"]


def test_reset_login_retired_409_5_7(sysadm, make_user):  # 5.7: 퇴직자는 불가
    u = make_user("t07r4", work_status="퇴직", status="영구중지")
    r = act(sysadm, "reset_login", [{"user_seq": u.user_seq}])
    assert r.status_code == 409 and "퇴직" in r.json()["message"]


def test_kill_sessions_5_7(sysadm, make_user, login_as, db):  # 5.7 [세션 끊기]: 열린 세션을 모두 끝낸다
    u = make_user("t07k1")
    c1, c2 = login_as("t07k1"), login_as("t07k1")
    r = act(sysadm, "kill_sessions", [{"user_seq": u.user_seq}])
    assert r.status_code == 200 and r.json()["result"]["ended"] == 2
    assert c1.get("/api/v1/gw/auth/me").status_code == 401 and c2.get("/api/v1/gw/auth/me").status_code == 401
    with db() as s:
        assert {code_name(x.end_kind) for x in s.scalars(select(SySession).where(SySession.user_seq == u.user_seq))} == {"강제"}
        assert all(x.logout_at is not None for x in s.scalars(select(SyLoginLog).where(SyLoginLog.user_seq == u.user_seq, SyLoginLog.result == code("1503", "성공"))))
    assert act(sysadm, "kill_sessions", [{"user_seq": u.user_seq}]).json()["result"]["ended"] == 0


def test_auth_review_done_5_7_7_6(sysadm, make_user, db):  # 5.7 [권한검토 완료]
    u = make_user("t07v1")
    ok = make_user("t07v2")
    with db() as s:
        row = s.scalars(select(SyUser).where(SyUser.user_id == "t07v1")).one()
        row.auth_review_yn, row.auth_review_reason = True, "부서이동 재무팀 → 인사팀 2027-01-04"
    assert row_of(sysadm, "t07v1")["auth_review_yn"] is True
    assert act(sysadm, "review_done", [{"user_seq": ok.user_seq}]).status_code == 422  # 대상이 아니면 거절
    assert act(sysadm, "review_done", [{"user_seq": u.user_seq}]).status_code == 200
    with db() as s:
        row = s.scalars(select(SyUser).where(SyUser.user_id == "t07v1")).one()
        assert row.auth_review_yn is False and row.auth_review_reason is None
    assert "권한검토완료" in [k for k, _ in logs(db, u.user_seq)]


def test_every_action_is_logged_7_16(sysadm, make_user, db):  # 7.16: 모든 처리는 계정 변경 기록에 남는다(작업자·화면)
    u = make_user("t07g1")
    act(sysadm, "kill_sessions", [{"user_seq": u.user_seq}])
    act(sysadm, "temp_password", [{"user_seq": u.user_seq}])
    with db() as s:
        rows = list(s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == u.user_seq)))
        assert rows and all(r.actor_user_seq is not None and r.program_seq is not None for r in rows)
