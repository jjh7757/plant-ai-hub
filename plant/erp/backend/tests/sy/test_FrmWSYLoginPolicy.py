"""사용자로그인정책 (ERP 01 5.33절, 4.4·7.4절). 바꾼 값이 로그인·비밀번호 변경·세션에 바로 반영되는지도 본다."""

from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common import clock

from erp.modules.sy.models import SyDataChangeLog, SySession

from ..conftest import PASSWORD, do_login

P = "/api/v1/sy/FrmWSYLoginPolicy"


def _head(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return r.json()["head"]


def _save(c, **kw):
    h = {**_head(c), **kw}
    return c.post(f"{P}/save", json={"head": h, "sheets": {}})


def test_def_buttons_and_seed_values(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query", "save"] and d["head"]["key"] == ["company_seq"]
    h = _head(admin)
    # 5.33 seed: 9자리, 같은 문자 3번 연속 금지, 숫자·영문·특수문자 필수, 90일, 5회, 3회, 세션 30분, 화면잠금 15분, 휴면 90일
    assert (h["pw_min_len"], h["pw_repeat_limit"], h["pw_valid_days"], h["fail_limit"], h["reuse_limit"]) == (9, 3, 90, 5, 3)
    assert (h["req_digit"], h["req_upper"], h["req_lower"], h["req_special"]) == (True, False, True, True)
    assert (h["session_timeout_min"], h["lock_screen_min"], h["dormant_days"]) == (30, 15, 90)
    assert h["mfa_use"] is True and h["mfa_target"] == "ext_admin" and h["mfa_email"] is True and h["mfa_sms"] is False
    assert h["mfa_code_valid_min"] == 5


def test_ranges_5_33(admin):
    for field, bad in [("pw_min_len", 0), ("pw_min_len", 65), ("pw_repeat_limit", 1), ("pw_valid_days", -1),
                       ("fail_limit", 0), ("reuse_limit", 100), ("session_timeout_min", 0), ("lock_screen_min", 2000),
                       ("dormant_days", 0)]:
        r = _save(admin, **{field: bad})
        assert r.status_code == 422 and r.json()["errors"][0]["field"] == field, (field, bad, r.text)
    assert _save(admin, pw_repeat_limit=0).status_code == 200  # 0 = 제한 없음
    r = _save(admin, pw_min_len=None)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "pw_min_len"  # 필수(★)


def test_mfa_rules(admin):
    # 2.3절: 1차는 E-mail만 구현한다
    assert _save(admin, mfa_sms=True).status_code == 422
    assert _save(admin, mfa_talk=True).status_code == 422
    assert _save(admin, mfa_email=False).status_code == 422  # 쓰려면 수단이 하나는 있어야 한다
    assert _save(admin, mfa_target="nobody").status_code == 422
    assert _save(admin, mfa_code_valid_min=0).status_code == 422
    assert _save(admin, mfa_code_valid_min=10, mfa_target="all").status_code == 200
    assert _head(admin)["mfa_code_valid_min"] == 10 and _head(admin)["mfa_target"] == "all"


def test_password_policy_applies_to_next_change_7_4(admin, app, make_user):
    # 바꾼 값은 다음 비밀번호 변경부터 적용된다
    make_user("lee", ["구매/수입"])
    c = TestClient(app)
    do_login(c, "lee", PASSWORD)
    r = c.post("/api/v1/auth/password", json={"current_password": PASSWORD, "new_password": "Sh0rt!pw1"})
    assert r.status_code == 200  # 9자리는 지금 정책에 맞다
    assert _save(admin, pw_min_len=14, req_upper=True).status_code == 200
    r = c.post("/api/v1/auth/password", json={"current_password": "Sh0rt!pw1", "new_password": "short!pw1x"})
    assert r.status_code == 422
    msgs = " ".join(e["message"] for e in r.json()["errors"])
    assert "14자" in msgs and "대문자" in msgs
    r = c.post("/api/v1/auth/password", json={"current_password": "Sh0rt!pw1", "new_password": "Another!Passw0rd"})
    assert r.status_code == 200, r.text


def test_fail_limit_applies_to_next_login_4_4(admin, app, make_user):
    assert _save(admin, fail_limit=3).status_code == 200
    make_user("kim", ["구매/수입"])
    c = TestClient(app)
    for _ in range(3):  # 비밀번호가 맞기 전에는 잠기는 순간에도 같은 문구다
        r = c.post("/api/v1/auth/login", json={"user_id": "kim", "password": "Wrong!pass1"})
        assert r.status_code == 401 and "잠겼" not in r.json()["message"]
    r = c.post("/api/v1/auth/login", json={"user_id": "kim", "password": PASSWORD})  # 잠겼다: 맞는 비밀번호로만 알려 준다
    assert r.status_code == 401 and "잠겼" in r.json()["message"]


def test_policy_floors_and_ceilings_and_company_key(admin, db):
    """관리자 그룹이 정책을 무력화하지 못하게 하한·상한을 둔다. 법인 키(hidden)는 요청 값으로 바뀌지 않는다."""
    for field, bad in [("pw_min_len", 7), ("fail_limit", 2), ("fail_limit", 11), ("session_timeout_min", 4),
                       ("session_timeout_min", 481), ("mfa_code_valid_min", 0), ("mfa_code_valid_min", 11)]:
        r = _save(admin, **{field: bad})
        assert r.status_code == 422 and r.json()["errors"][0]["field"] == field, (field, bad, r.text)
    # 2단계 인증을 끄고 보내도 값은 범위 안이어야 한다
    assert _save(admin, mfa_use=False, mfa_code_valid_min=999).status_code == 422
    for field, ok in [("pw_min_len", 8), ("fail_limit", 10), ("session_timeout_min", 480), ("mfa_code_valid_min", 10)]:
        assert _save(admin, **{field: ok}).status_code == 200, field
    from erp.modules.sy.models import SyLoginPolicy

    r = _save(admin, company_seq=2, pw_valid_days=45)
    assert r.status_code == 200, r.text
    with db() as s:
        assert [p.company_seq for p in s.scalars(select(SyLoginPolicy))] == [1]
        assert s.get(SyLoginPolicy, 1).pw_valid_days == 45


def test_mfa_target_applies_to_login(admin, app, make_user):
    make_user("park", ["생산"])
    c = TestClient(app)
    assert c.post("/api/v1/auth/login", json={"user_id": "park", "password": PASSWORD}).json()["next"] == "done"
    assert _save(admin, mfa_target="all").status_code == 200
    c2 = TestClient(app)
    assert c2.post("/api/v1/auth/login", json={"user_id": "park", "password": PASSWORD}).json()["next"] == "mfa"
    assert _save(admin, mfa_use=False).status_code == 200
    c3 = TestClient(app)
    assert c3.post("/api/v1/auth/login", json={"user_id": "park", "password": PASSWORD}).json()["next"] == "done"


def test_session_and_lock_screen_apply(admin, app, make_user, db):
    assert _save(admin, session_timeout_min=5, lock_screen_min=3).status_code == 200
    seq = make_user("cho", ["생산"])
    c = TestClient(app)
    do_login(c, "cho", PASSWORD)
    assert c.get("/api/v1/auth/me").json()["screen_lock_minutes"] == 3
    with db() as s:
        sess = s.scalars(select(SySession).where(SySession.user_seq == seq)).first()
        sess.last_access_at = clock.now() - timedelta(minutes=6)
    assert c.get("/api/v1/auth/me").status_code == 401  # 세션종료 기준시간 5분


def test_change_recorded_and_no_change_message(admin, db):
    r = _save(admin, pw_valid_days=60)
    assert r.status_code == 200 and "다음 로그인" in r.json()["message"]
    with db() as s:
        logs = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_login_policy")).all()
        assert logs and '"pw_valid_days": [90, 60]' in logs[-1].changes
    hist = admin.get("/api/v1/sy/change-log", params={"program_id": "FrmWSYLoginPolicy", "table": "sy_login_policy",
                                                      "key": "1"}).json()["rows"]
    assert any(h["field"] == "pw_valid_days" and h["after"] == 60 for h in hist)
    assert _save(admin).json()["message"] == "바뀐 내용이 없습니다."


def test_optimistic_lock(admin):
    h = _head(admin)
    assert _save(admin, pw_valid_days=61).status_code == 200
    stale = (datetime.fromisoformat(h["updated_at"]) - timedelta(hours=1)).isoformat()  # 다른 사람이 먼저 고친 뒤의 옛 화면
    r = admin.post(f"{P}/save", json={"head": {**h, "pw_valid_days": 62, "updated_at": stale}, "sheets": {}})
    assert r.status_code == 409


def test_read_only_group_cannot_save(make_user, login_as):
    make_user("acc", ["회계"])
    c = login_as("acc")
    assert _head(c)["pw_min_len"] == 9
    assert c.post(f"{P}/save", json={"head": {**_head(c), "pw_min_len": 4}, "sheets": {}}).status_code == 403
    make_user("prod", ["생산"])
    assert login_as("prod").get(f"{P}/def").status_code == 403


def test_me_gives_server_today_and_acc_unit(admin, app, make_user, db):
    """`/auth/me`의 사용자 정보: 서버의 오늘(`today`. 시연 기준일로 날짜를 옮기면 화면의 기본값도 따라가게)과 회계단위(기본값 `my_acc_unit`)."""
    from datetime import date

    from erp.modules.da.models import DaAccUnit

    u = admin.get("/api/v1/auth/me").json()["user"]
    assert u["today"] == clock.today().isoformat()
    with db() as s:
        units = list(s.scalars(select(DaAccUnit).where(DaAccUnit.use_yn == True)))  # noqa: E712
    if len(units) == 1:  # 소속이 없는 관리자는 쓰는 회계단위가 하나뿐일 때 그 회계단위
        assert (u["acc_unit_seq"], u["acc_unit_cd"], u["acc_unit_nm"]) == (units[0].acc_unit_seq, units[0].acc_unit_cd, units[0].acc_unit_name)
    else:
        assert u["acc_unit_seq"] is None
    make_user("today1", ["생산"])
    clock.set_today(date(2027, 1, 18))  # 날짜를 옮기면 시각도 함께 옮겨지므로(앞서 만든 세션은 만료된다) 옮긴 뒤에 로그인한다
    try:
        c = TestClient(app)
        do_login(c, "today1", PASSWORD)
        assert c.get("/api/v1/auth/me").json()["user"]["today"] == "2027-01-18"
    finally:
        clock.set_today(None)
