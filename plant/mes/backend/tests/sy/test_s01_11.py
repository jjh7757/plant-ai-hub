"""01-11 사용자로그인정책 (01 5.11절, 7.3절)."""

from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Invalid

from mes.modules.sy.login import set_password
from mes.modules.sy.models import SyDataChangeLog, SyEnv, SyLoginPolicy, SyUser

from ..conftest import PASSWORD

P = "/api/v1/mes/sy/01-11"


def _sysadmin(make_user, login_as, uid="tlpadm"):
    make_user(uid, ["SYSADMIN"])
    return login_as(uid)


def _head(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return r.json()["head"]


def _save(c, head):
    return c.post(f"{P}/save", json={"head": head, "sheets": {}})


def _changes(db, table):
    with db() as s:
        return [r for r in s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == table)
                                     .order_by(SyDataChangeLog.log_seq))]


def test_def(make_user, login_as):  # 01 5.11: 머리 세 구역, 항목 이름
    c = _sysadmin(make_user, login_as)
    d = c.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query", "save"] and d["sheets"] == []
    assert [t["label"] for t in d["tabs"]] == ["비밀번호", "세션", "POP"]
    byname = {f["name"]: f for f in d["head"]["fields"]}
    labels = {t["id"]: [byname[n]["label"] for n in t["head_fields"]] for t in d["tabs"]}
    assert labels["pw"] == ["비밀번호 최소 자리수", "같은 문자 반복 제한", "필수: 숫자", "필수: 대문자", "필수: 소문자", "필수: 특수문자",
                           "비밀번호 유효일수", "실패허용 횟수", "최근 n회 재사용 제한"]
    assert labels["session"] == ["세션종료 기준시간(분)", "화면잠금 기준시간(분)", "휴면처리 기간(일)"]
    assert labels["pop"] == ["자동 로그아웃(분)", "PIN 자리수", "PIN 실패 허용"]
    assert byname["pop_pin_fail_limit"]["readonly"] is True and byname["pw_min_len"]["required"] is True
    assert byname["pop_pin_len"].get("required") is not True


def test_query_seed_values(make_user, login_as):  # 5.11 seed
    c = _sysadmin(make_user, login_as)
    h = _head(c)
    assert (h["pw_min_len"], h["pw_repeat_limit"], h["req_digit"], h["req_upper"], h["req_lower"], h["req_special"]) == \
        (9, 3, True, False, True, True)
    assert (h["pw_valid_days"], h["fail_limit"], h["reuse_limit"], h["session_timeout_min"], h["lock_screen_min"],
            h["dormant_days"]) == (90, 5, 3, 30, 15, 90)
    assert (h["pop_idle_logout_min"], h["pop_pin_len"], h["pop_pin_fail_limit"]) == (5, 6, 5)  # 01-14의 POP 노드 값


def test_save_changes_policy_and_logs(make_user, login_as, db):  # 5.11, 변경 기록
    c = _sysadmin(make_user, login_as)
    h = _head(c)
    r = _save(c, {**h, "pw_min_len": 12, "req_upper": True, "fail_limit": 3})
    assert r.status_code == 200 and "다음" in r.json()["message"], r.text
    with db() as s:
        p = s.get(SyLoginPolicy, 1)
        assert (p.pw_min_len, p.req_upper, p.fail_limit) == (12, True, 3)
    log = _changes(db, "sy_login_policy")
    assert len(log) == 1 and json.loads(log[0].changes)["pw_min_len"] == [9, 12]
    r = _save(c, _head(c))  # 같은 값이면 바뀐 내용이 없다
    assert r.status_code == 200 and "바뀐 내용이 없습니다" in r.json()["message"]
    assert len(_changes(db, "sy_login_policy")) == 1


def test_changed_policy_applies_to_password_check(make_user, login_as, db):  # 5.11 "다음 비밀번호 변경부터 쓴다"
    c = _sysadmin(make_user, login_as)
    u = make_user("tlpu", ["VIEWER"])
    with db() as s:
        assert set_password(s, s.get(SyUser, u.user_seq), "Short!1aZ", temp=False) == []  # 9자리는 지금 통과
    assert _save(c, {**_head(c), "pw_min_len": 14}).status_code == 200
    with db() as s:
        errs = set_password(s, s.get(SyUser, u.user_seq), "Other!pass1", temp=False)
        assert errs and "14자" in errs[0]


def test_changed_session_timeout_applies(make_user, login_as, db):  # 7.3: 세션은 마지막 요청 뒤 N분
    c = _sysadmin(make_user, login_as)
    assert _save(c, {**_head(c), "session_timeout_min": 1}).status_code == 200
    make_user("tlps", ["VIEWER"])
    c2 = login_as("tlps")
    assert c2.get("/api/v1/mes/auth/me").status_code == 200
    with clock.freeze(clock.now() + timedelta(minutes=2)):
        assert c2.get("/api/v1/mes/auth/me").status_code == 401


def test_pop_values_write_environment_settings(make_user, login_as, db):  # 5.11 [POP]: 값은 01-14의 POP 노드
    c = _sysadmin(make_user, login_as)
    assert _save(c, {**_head(c), "pop_idle_logout_min": 10, "pop_pin_len": 8}).status_code == 200
    with db() as s:
        v = {e.env_key: e.env_value for e in s.scalars(select(SyEnv).where(SyEnv.env_key.in_(["pop.idle_logout_min", "pop.pin_len"])))}
    assert v == {"pop.idle_logout_min": "10", "pop.pin_len": "8"}
    log = [x for x in _changes(db, "sy_env") if x.work_kind == "수정"]  # 환경설정의 변경 이력이 자동으로 남는다
    assert len(log) == 2
    h = _head(c)
    assert (h["pop_idle_logout_min"], h["pop_pin_len"]) == (10, 8)


def test_pin_fail_limit_is_readonly(make_user, login_as, db):  # 5.11 PIN 실패 허용(회색)
    c = _sysadmin(make_user, login_as)
    assert _save(c, {**_head(c), "pop_pin_fail_limit": 9}).status_code == 200
    with db() as s:
        assert s.scalars(select(SyEnv).where(SyEnv.env_key == "pop.pin_fail_limit")).one().env_value == "5"


def test_range_validation(make_user, login_as):  # 422 head
    c = _sysadmin(make_user, login_as)
    h = _head(c)
    for name, bad in [("pw_min_len", 0), ("pw_min_len", 65), ("fail_limit", 0), ("session_timeout_min", 0),
                      ("lock_screen_min", 2000), ("dormant_days", 0), ("pw_repeat_limit", 1), ("pop_pin_len", 3),
                      ("pop_idle_logout_min", 0), ("pop_pin_len", 11)]:
        r = _save(c, {**h, name: bad})
        assert r.status_code == 422, (name, bad)
        e = r.json()["errors"][0]
        assert (e["block"], e["field"]) == ("head", name)
    assert _save(c, {**h, "pw_repeat_limit": 0, "pw_valid_days": 0, "reuse_limit": 0}).status_code == 200  # 0은 "없음"
    r = _save(c, {**h, "pw_min_len": None})  # 필수
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "pw_min_len"


def test_optimistic_lock(make_user, login_as):
    c = _sysadmin(make_user, login_as)
    h = _head(c)
    r = _save(c, {**h, "pw_min_len": 10, "updated_at": "2001-01-01T00:00:00"})
    assert r.status_code == 409


def test_permissions_403(make_user, login_as):  # 7.1: 01-11은 SYSADMIN만(8.1)
    make_user("tlpv", ["VIEWER"])
    c = login_as("tlpv")
    assert c.get(f"{P}/def").status_code == 403
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 403
    assert _save(c, {"policy_seq": 1, "pw_min_len": 5}).status_code == 403
    make_user("tlpa", ["AUDIT"])
    assert login_as("tlpa").get(f"{P}/def").status_code == 403


_ = (Invalid, PASSWORD)
