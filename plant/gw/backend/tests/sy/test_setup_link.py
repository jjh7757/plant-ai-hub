"""계정 첫 비밀번호 설정 링크 (01 7.4절, 5.2절 01-02). 계정 자동 생성(7.4절 위쪽 표)은 조직 수신 단계의 몫이라 여기서 다루지 않는다."""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.security import sha256_hex, verify_password

from gw.modules.sy.models import SyAccountChangeLog, SyPwSetupToken, SySession, SyUser
from tests.conftest import PASSWORD, do_login

BASE = "/api/v1/gw/auth"
T0 = datetime(2026, 12, 9, 9, 0, 0)
NEW_PW = "Fresh!pass42"


def _request(c, emp_no, email):
    return c.post(f"{BASE}/setup-link", json={"emp_no": emp_no, "email": email})


def _user(s, uid):
    return s.scalars(select(SyUser).where(SyUser.user_id == uid)).one()


def test_setup_link_flow_first_password_74_52(app, db, client, make_user, mails, setup_token):  # 7.4·5.2: 사번+이메일 → 일회용 링크 → 새 비밀번호 → 로그인
    make_user("n1", unset=True, name="김도윤", email="n1@example.local")
    r = _request(client, "n1", "n1@example.local")
    assert r.status_code == 200 and "메일을 보냈습니다" in r.json()["message"]
    sent = mails("n1@example.local")
    assert len(sent) == 1 and "https://gw.example.local/setup#" in sent[0].body
    token = setup_token("n1@example.local")
    assert len(token) >= 43  # 32바이트 난수(urlsafe)
    with db() as s:
        row = s.scalars(select(SyPwSetupToken)).one()
        assert row.token_hash == sha256_hex(token) and token not in row.token_hash  # 해시만
        assert row.purpose == "첫설정" and row.sent_to == "***@example.local"  # 받는 주소는 가려서 둔다
        assert row.expires_at - row.requested_at == timedelta(minutes=30) and row.used_at is None and row.requested_by is None
        assert token not in " ".join(a.detail for a in s.scalars(select(SyAccountChangeLog)))  # 계정 변경 기록에 토큰이 없다
        assert "설정링크발송" in [code_name(a.work_kind) for a in s.scalars(select(SyAccountChangeLog))]
    # 아직 비밀번호가 없으니 로그인은 안 된다
    assert client.post(f"{BASE}/login", json={"user_id": "n1", "password": NEW_PW}).status_code == 401
    peek = client.post(f"{BASE}/setup/peek", json={"token": token})
    assert peek.status_code == 200 and peek.json() == {"name_masked": "김*윤", "emp_no": "n1"}  # 이름은 가림
    with db() as s:
        assert s.scalars(select(SyPwSetupToken)).one().used_at is None  # peek는 토큰을 쓰지 않는다
    r = client.post(f"{BASE}/setup", json={"token": token, "new_password": NEW_PW})
    assert r.status_code == 200
    with db() as s:
        u = _user(s, "n1")
        assert code_name(u.pw_type) == "인증" and verify_password(u.pw_hash, NEW_PW) and u.fail_count == 0
        tok = s.scalars(select(SyPwSetupToken)).one()
        assert tok.used_at is not None and tok.used_ip is not None
        assert "비밀번호변경" in [code_name(a.work_kind) for a in s.scalars(select(SyAccountChangeLog))]
    assert do_login(TestClient(app), "n1", NEW_PW)["next"] == "done"


def test_setup_token_is_single_use_and_expires_74(app, db, client, make_user, setup_token):  # 7.4: 30분, 한 번 쓰면 무효
    make_user("n1", unset=True)
    make_user("n2", unset=True)
    clock.set_frozen(T0)
    _request(client, "n1", "n1@example.local")
    t1 = setup_token("n1@example.local")
    assert client.post(f"{BASE}/setup", json={"token": t1, "new_password": NEW_PW}).status_code == 200
    r = client.post(f"{BASE}/setup", json={"token": t1, "new_password": "Second!pass43"})  # 두 번째는 안 된다
    assert r.status_code == 422 and "이미 사용" in r.json()["message"]
    assert client.post(f"{BASE}/setup/peek", json={"token": t1}).status_code == 422
    _request(client, "n2", "n2@example.local")
    t2 = setup_token("n2@example.local")
    clock.set_frozen(T0 + timedelta(minutes=29))
    assert client.post(f"{BASE}/setup/peek", json={"token": t2}).status_code == 200
    clock.set_frozen(T0 + timedelta(minutes=31))
    assert client.post(f"{BASE}/setup/peek", json={"token": t2}).status_code == 422
    assert client.post(f"{BASE}/setup", json={"token": t2, "new_password": NEW_PW}).status_code == 422
    assert client.post(f"{BASE}/setup/peek", json={"token": "not-a-token"}).status_code == 422
    with db() as s:
        assert verify_password(_user(s, "n2").pw_hash, NEW_PW) is False


def test_setup_request_gives_same_answer_without_mail_when_unmatched_52(app, db, client, make_user, mails):  # 5.2: 맞든 틀리든 같은 200, 맞는 때만 메일
    make_user("n1", unset=True, email="n1@example.local")
    make_user("stop1", unset=True, status="영구중지")
    make_user("ok1")  # 이미 비밀번호가 있는 사원도 `찾기`로 받을 수 있다
    ext = make_user("x1", ext=True, email="x1@example.local")
    answers = {
        "wrong-email": _request(client, "n1", "other@example.local"), "no-emp": _request(client, "NOBODY", "n1@example.local"),
        "stopped": _request(client, "stop1", "stop1@example.local"), "external": _request(client, ext.emp_no, "x1@example.local"),
        "blank": _request(client, "", ""), "system": _request(client, "SYSTEM", "a@b.c"),
    }
    assert {k: (r.status_code, r.json()) for k, r in answers.items()} == {
        k: (200, answers["blank"].json()) for k in answers}  # 모두 같은 응답
    assert mails() == []
    assert _request(client, "ok1", "OK1@Example.Local").status_code == 200  # 이메일은 대소문자 구분 없이
    assert len(mails("ok1@example.local")) == 1
    with db() as s:
        assert s.scalars(select(SyPwSetupToken)).one().purpose == "찾기"


def test_setup_request_daily_limit_74(app, db, client, make_user, mails):  # 7.4: 사람마다 하루 3번, 넘으면 조용히 보내지 않는다
    make_user("n1", unset=True, email="n1@example.local")
    clock.set_frozen(T0)
    for _ in range(5):
        assert _request(client, "n1", "n1@example.local").status_code == 200
    assert len(mails("n1@example.local")) == 3
    clock.set_frozen(T0 + timedelta(days=1))  # 다음 날은 다시 받을 수 있다
    _request(client, "n1", "n1@example.local")
    assert len(mails("n1@example.local")) == 4


def test_setup_policy_violation_keeps_token_74(app, db, client, make_user, setup_token):  # 비밀번호 규칙을 어기면 422, 토큰은 그대로(다시 시도)
    make_user("emp123", unset=True)
    _request(client, "emp123", "emp123@example.local")
    t = setup_token()
    r = client.post(f"{BASE}/setup", json={"token": t, "new_password": "short1!"})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "new_password"
    assert client.post(f"{BASE}/setup/peek", json={"token": t}).status_code == 200
    r = client.post(f"{BASE}/setup", json={"token": t, "new_password": "Xemp123Ab!"})  # 사번이 들어 있다
    assert r.status_code == 422
    assert client.post(f"{BASE}/setup", json={"token": t, "new_password": NEW_PW}).status_code == 200


def test_setup_ends_sessions_and_unlocks_locked_but_not_dormant_52(app, db, make_user, setup_token):  # 5.2: 열린 세션을 모두 끊고, 잠김은 앞 상태로, 휴면은 풀지 않는다
    make_user("u1")
    c = TestClient(app)
    do_login(c, "u1", PASSWORD)
    for _ in range(5):
        TestClient(app).post(f"{BASE}/login", json={"user_id": "u1", "password": "bad-pass-1!"})
    with db() as s:
        assert code_name(_user(s, "u1").user_status) == "잠김"
    assert _request(TestClient(app), "u1", "u1@example.local").status_code == 200
    t = setup_token("u1@example.local")
    assert TestClient(app).post(f"{BASE}/setup", json={"token": t, "new_password": NEW_PW}).status_code == 200
    with db() as s:
        u = _user(s, "u1")
        assert code_name(u.user_status) == "영구사용" and u.prev_status is None and u.fail_count == 0
        assert all(x.ended_at is not None for x in s.scalars(select(SySession)))  # 열린 세션 없음
        kinds = {code_name(x.end_kind) for x in s.scalars(select(SySession))}
        assert "계정변경" in kinds
    assert c.get(f"{BASE}/me").status_code == 401  # 먼저 열려 있던 세션도 끊겼다
    assert do_login(TestClient(app), "u1", NEW_PW)["next"] == "done"
    # 휴면은 풀지 않는다
    make_user("d1")
    with db() as s:
        _user(s, "d1").user_status = code("1501", "휴면", session=s)
    _request(TestClient(app), "d1", "d1@example.local")
    t = setup_token("d1@example.local")
    assert TestClient(app).post(f"{BASE}/setup", json={"token": t, "new_password": NEW_PW}).status_code == 200
    with db() as s:
        assert code_name(_user(s, "d1").user_status) == "휴면"
    assert TestClient(app).post(f"{BASE}/login", json={"user_id": "d1", "password": NEW_PW}).status_code == 401


def test_setup_token_for_stopped_account_is_refused_74(app, db, client, make_user, setup_token):  # 링크를 받은 뒤 계정이 영구중지되면 쓸 수 없다
    make_user("n1", unset=True)
    _request(client, "n1", "n1@example.local")
    t = setup_token()
    with db() as s:
        _user(s, "n1").user_status = code("1501", "영구중지", session=s)
    assert client.post(f"{BASE}/setup", json={"token": t, "new_password": NEW_PW}).status_code == 422
