"""POP 단말 인증 (01 7.4절 표의 줄마다, 5.35절 P01-01, 9.4절 GET terminal·POST terminal/enroll)."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.security import sha256_hex

from mes.modules.md.models import MdCrew, MdPlant
from mes.modules.nt.models import NtItem, NtRule
from mes.modules.sy.models import SyAccountChangeLog, SyEnv, SyPopLoginLog, SyPopTerminal
from mes.modules.sy.pop_services import ENROLL_ALPHABET, term_issue_code

from ..conftest import POP_PIN

T = "/api/v1/pop/terminal"


def _new_term(db, crew_cd="WC150-A", status="등록대기") -> int:
    with db() as s:
        c = s.scalars(select(MdCrew).where(MdCrew.crew_cd == crew_cd)).one()
        t = SyPopTerminal(term_no=f"TPE-{status}"[:20] + str(clock.now().microsecond % 97), term_name="등록 시험 단말",
                          plant_seq=c.plant_seq, crew_seq=c.crew_seq, status=code("1505", status))
        s.add(t)
        s.flush()
        return t.term_seq


def _issue(db, term_seq) -> str:
    with db() as s:
        raw, _ = term_issue_code(s, s.get(SyPopTerminal, term_seq))
        return raw


def _term(db, term_seq) -> SyPopTerminal:
    with db() as s:
        t = s.get(SyPopTerminal, term_seq)
        s.expunge(t)
        return t


def _unknown_logs(db, mark=None):
    with db() as s:
        q = select(SyPopLoginLog).where(SyPopLoginLog.result == code("1503", "단말미등록"))
        if mark is not None:
            q = q.where(SyPopLoginLog.input_emp_no == mark)
        return list(s.scalars(q))


def _set_env(db, key, value):
    with db() as s:
        s.scalars(select(SyEnv).where(SyEnv.env_key == key)).one().env_value = value


# ---------------------------------------------------------------- 등록 코드 (7.4 1행, 5.6, 5.35)


def test_enroll_code_shape_hash_and_expiry(db):  # 01 7.4 등록 코드: 8자, 30분, 해시만
    ts = _new_term(db)
    raw = _issue(db, ts)
    assert len(raw) == 8 and all(ch in ENROLL_ALPHABET for ch in raw) and not set(raw) & set("0O1I")
    t = _term(db, ts)
    assert t.enroll_code_hash == sha256_hex(raw) and raw not in (t.enroll_code_hash or "")
    assert timedelta(minutes=29) < t.enroll_expires_at - clock.now() <= timedelta(minutes=30)


def test_enroll_activates_sets_cookie_and_is_one_time(app, db):  # 01 7.4 등록 코드 한 번·단말 키, 5.35
    ts = _new_term(db)
    raw = _issue(db, ts)
    c = TestClient(app)
    r = c.post(f"{T}/enroll", json={"code": raw.lower()})  # 대소문자는 가리지 않는다
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["term"]["term_seq"] == ts and body["term"]["status"] == "사용" and body["worker"] is None
    sc = r.headers["set-cookie"]
    assert sc.startswith("pop_term=") and "HttpOnly" in sc and "Path=/api/v1/pop" in sc and "samesite=strict" in sc.lower()
    assert "Max-Age=" in sc and "expires=" in sc.lower()  # 만료 = 키 만료일
    key = c.cookies.get("pop_term")
    t = _term(db, ts)
    assert len(key) >= 43 and t.term_key_hash == sha256_hex(key)  # 32바이트 난수, 서버는 SHA-256만
    assert code_name(t.status) == "사용" and t.enroll_code_hash is None and t.key_expires_at.date() == \
        (clock.now() + timedelta(days=365)).date()
    assert c.get(T).status_code == 200  # 이제 단말 키로 열린다
    r = TestClient(app).post(f"{T}/enroll", json={"code": raw})  # 한 번 쓰면 무효
    assert r.status_code == 422 and r.json()["code"] == "enroll_code_wrong"
    with db() as s:
        kinds = [(code_name(l.work_kind), l.detail) for l in s.scalars(select(SyAccountChangeLog).where(
            SyAccountChangeLog.target_kind == "단말", SyAccountChangeLog.target_seq == ts))]
        assert [k for k, _ in kinds] == ["단말등록", "단말등록"] and all(raw not in d and key not in d for _, d in kinds)


def test_enroll_code_expired(app, db):  # 01 7.4 등록 코드 30분
    ts = _new_term(db)
    raw = _issue(db, ts)
    with clock.freeze(clock.now() + timedelta(minutes=31)):
        r = TestClient(app).post(f"{T}/enroll", json={"code": raw})
    assert r.status_code == 422


def test_enroll_reissue_replaces_old_key(app, db, pop_terminal, pop_worker, pop_login):  # 01 5.6 키오스크 교체
    old = pop_terminal()
    raw = _issue(db, old.term_seq)
    assert old.get(T).status_code == 200  # 활성화 전에는 앞 키가 그대로
    new = TestClient(app)
    assert new.post(f"{T}/enroll", json={"code": raw}).status_code == 200
    assert old.get(T).json()["code"] == "term_unknown"
    assert new.get(T).json()["term"]["term_seq"] == old.term_seq


def test_enroll_ip_block_after_five_failures(app, db):  # 01 7.4 한 IP에서 5번 틀리면 10분
    c = TestClient(app)
    ts = _new_term(db)
    raw = _issue(db, ts)
    msgs = [c.post(f"{T}/enroll", json={"code": "ZZZZZZZZ"}).json()["message"] for _ in range(5)]
    assert "남은 횟수 4번" in msgs[0]
    r = c.post(f"{T}/enroll", json={"code": raw})  # 맞는 코드여도 막힌다
    assert r.status_code == 429 and r.json()["code"] == "enroll_blocked"
    assert len(_unknown_logs(db, "(등록코드)")) == 5
    with clock.freeze(clock.now() + timedelta(minutes=11)):
        assert c.post(f"{T}/enroll", json={"code": raw}).status_code == 200


def test_enroll_not_for_stopped(db):  # 01 5.6 정지·폐기 단말에는 발급하지 않는다
    import pytest

    from plant_common.errors import Conflict

    ts = _new_term(db, status="정지")
    with pytest.raises(Conflict):
        _issue(db, ts)


# ---------------------------------------------------------------- 요청마다 확인 ①~⑤ (7.4 3행)


def test_check_1_wrong_or_missing_key(app, pop_terminal):  # 01 7.4 ①
    r = TestClient(app).get(T)
    assert r.status_code == 401 and r.json()["code"] == "term_unknown" and "company_name" in r.json()
    c = TestClient(app)
    c.cookies.set("pop_term", "not-a-key", path="/api/v1/pop")
    assert c.get(T).status_code == 401


def test_check_2_status_stopped(pop_terminal, db):  # 01 7.4 ②
    c = pop_terminal(status="정지")
    r = c.get(T)
    assert r.status_code == 403 and r.json()["code"] == "term_stopped" and r.json()["crew_cd"] == "WC150-A"
    assert r.json()["message"] == "사용이 정지된 단말입니다."


def test_check_3_key_expired(pop_terminal):  # 01 7.4 ③
    c = pop_terminal(key_days=1)
    assert c.get(T).status_code == 200
    with clock.freeze(clock.now() + timedelta(days=2)):
        r = c.get(T)
    assert r.status_code == 401 and r.json()["code"] == "term_unknown"


def test_check_4_plant_pop_off(pop_terminal, db):  # 01 7.4 ④
    c = pop_terminal()
    with db() as s:
        s.get(MdPlant, c.plant_seq).pop_use_yn = False
    r = c.get(T)
    assert r.status_code == 403 and r.json()["code"] == "term_stopped"


def test_check_5_ip_range(app, pop_terminal, db):  # 01 7.4 ⑤ (`pop.ip_check`)
    c = pop_terminal(ip_cidr="10.20.30.0/24")
    assert c.get(T).status_code == 200  # 설정이 꺼져 있으면 보지 않는다
    _set_env(db, "pop.ip_check", "1")
    assert c.get(T).status_code == 401  # 시험 클라이언트 주소는 대역 밖
    inside = TestClient(app, client=("10.20.30.7", 50000))
    inside.cookies.set("pop_term", c.cookies.get("pop_term"), path="/api/v1/pop")
    assert inside.get(T).status_code == 200


def test_check_updates_last_seen(pop_terminal, db):  # 01 7.4 통과하면 last_seen_at·last_ip
    c = pop_terminal()
    t0 = clock.now() + timedelta(minutes=3)
    with clock.freeze(t0):
        assert c.get(T).status_code == 200
    t = _term(db, c.term_seq)
    assert t.last_seen_at == t0 and t.last_ip == "testclient"
    assert t.updated_at != t0  # 접속 갱신은 행의 최종작업일시를 바꾸지 않는다(01-06 낙관적 잠금)


# ---------------------------------------------------------------- 등록되지 않은 기기 (7.4 4행)


def test_unknown_device_logged_and_alert(app, db):  # 01 7.4 기록(단말 NULL, 단말미등록) + 10분에 10번 넘으면 SY-TERM-UNKNOWN
    c = TestClient(app)
    for _ in range(10):
        c.get(T)
    logs = _unknown_logs(db)
    assert len(logs) == 10 and all(l.term_seq is None and l.client_ip == "testclient" for l in logs)
    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "SY-TERM-UNKNOWN")).one()
        assert not list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)))
    c.get(T)  # 11번째
    with db() as s:
        items = list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)))
        assert items and "testclient" in items[0].message
    n = len(items)
    c.get(T)  # 같은 10분 안에서는 다시 넣지 않는다
    with db() as s:
        assert len(list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)))) == n


# ---------------------------------------------------------------- GET terminal 본문 (백엔드-약속 2절, 5.36 머리 띠·명단·최근)


def test_terminal_view(pop_terminal, pop_login, db):  # 01 5.36 머리 띠, 명단, 최근 로그인 세 명
    c = pop_terminal("WC150-A")
    v = c.get(T).json()
    assert v["company_name"] and v["plant"]["plant_cd"] == "P1" and v["crew"]["crew_cd"] == "WC150-A"
    assert v["crew"]["leader_name"] == "박서준" and v["term"]["term_no"] == c.term_no and v["term"]["key_expire_days"] >= 364
    assert v["weekday"] in "월화수목금토일" and v["idle_logout_min"] == 5 and v["worker"] is None
    assert {"emp_no": "190027", "name": "박서준"} in v["roster"] and {"emp_no": "X250031", "name": "송지호"} in v["roster"]
    assert set(v["notice"]) == {"unread", "latest"}
    pop_login("X250031", client=c)
    pop_login("190027", client=c)
    v = c.get(T).json()
    assert [x["emp_no"] for x in v["recent"]] == ["190027", "X250031"] and v["worker"]["emp_no"] == "190027"


def test_key_expire_warning_days(pop_terminal):  # 01 5.35 단말 키 만료 30일 전 머리 띠
    c = pop_terminal(key_days=20)
    assert c.get(T).json()["term"]["key_expire_days"] == 20


def test_terminal_has_server_today_and_now(app, db):  # 화면의 "오늘"·"지금"이 서버를 따른다(시연 기준일 MES_DEMO_TODAY)
    from datetime import date

    ts = _new_term(db)
    c = TestClient(app)
    assert c.post(f"{T}/enroll", json={"code": _issue(db, ts)}).status_code == 200
    try:
        clock.set_today(date(2027, 1, 18))
        body = c.get(T).json()
        assert body["server_today"] == "2027-01-18" and body["server_now"].startswith("2027-01-18T")
    finally:
        clock.set_today(None)
