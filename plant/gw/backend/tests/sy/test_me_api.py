"""01-06 내 정보 API (01 5.6절, 9.5절 `/api/v1/gw/me/…`): 기본·2단계 인증·부재 배지, 알림 수신 설정(필수 규칙은 끌 수 없다), 바로가기 붙이기·떼기,
내 로그인 기록, 비밀번호 변경(기존 `auth/password`), 본인 것만·CSRF·권한. 시연 seed가 있다는 전제다."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from gw.modules.nt.models import NtRule, NtRuleRole, NtUserPref
from gw.modules.nt.services import channels
from gw.modules.og.models import OgEmp
from gw.modules.sy.models import SyLoginLog, SyProgUseLog, SyProgram, SyShortcut, SyUserShortcut

from tests.al.helpers import absence
from tests.conftest import PASSWORD

URL = "/api/v1/gw/me"


@pytest.fixture()
def me(make_user, login_as):
    u = make_user("t06me", name="이시험", grade="대리", duty="팀원")
    return login_as("t06me"), u


def pref_rules(c):
    r = c.get(URL + "/prefs")
    assert r.status_code == 200, r.text
    return {x["rule_cd"]: x for x in r.json()["rules"]}


def put_prefs(c, items):
    return c.put(URL + "/prefs", json={"items": items})


def err(r):
    return [(e["block"], e["row"], e["field"]) for e in r.json()["errors"]]


def stored(db, user_seq):
    with db() as s:
        out = {}
        for p in s.scalars(select(NtUserPref).where(NtUserPref.user_seq == user_seq)):
            out[s.get(NtRule, p.rule_seq).rule_cd] = (p.screen_yn, p.mail_yn)
        return out


# ---------------------------------------------------------------- [기본]·[2단계 인증]·부재 배지


def test_profile_basic_tab_5_6(me, db):  # 5.6 [기본]: 사번, 이름, 영문성명, 부서, 근무부서, 직급, 직책, 이메일, 사내전화
    c, u = me
    with db() as s:
        e = s.get(OgEmp, u.emp_seq)
        e.emp_name_en, e.office_tel = "Lee Sihum", "02-555-0101"
    d = c.get(URL).json()
    assert d["user"] == {"user_id": "t06me", "emp_no": "t06me", "name": "이시험", "name_en": "Lee Sihum", "dept_cd": "TD1", "dept_name": "시험부서 TD1",
                         "work_dept_cd": "TD1", "work_dept_name": "시험부서 TD1", "grade": "대리", "duty": "팀원", "email": "t06me@example.local",
                         "office_tel": "02-555-0101"}
    assert d["label"] == "이시험 대리" and d["absence"] is None  # 머리 띠 `이름 직급`
    assert "no-store" in c.get(URL).headers["Cache-Control"]


def test_profile_mfa_tab_5_6(make_user, login_as):  # 5.6 [2단계 인증]: 대상 여부, 수단(E-mail), 받는 주소(가림). 관리 그룹은 늘 대상(7.3절)
    make_user("t06gen", email="gildong@example.local")
    g = login_as("t06gen").get(URL).json()["mfa"]
    assert g == {"required": False, "method": "E-mail", "sent_to": "gi***@example.local"}
    make_user("t06adm", ["SYSADMIN"])
    assert login_as("t06adm").get(URL).json()["mfa"]["required"] is True


def test_absence_badge_5_6(db, login_as, make_user):  # 5.6: 부재 중이면 02의 배지 — "부재 중 01-15 ~ 01-19 · 대결 조현우". 판정은 02의 `absence_of`
    make_user("t06ab", name="부재자")
    make_user("t06dl", name="조대결")
    with clock.freeze(datetime(2027, 1, 8, 10, 0)), db() as s:
        absence(s, "t06ab", date(2027, 1, 15), date(2027, 1, 19), "t06dl")
    with clock.freeze(datetime(2027, 1, 18, 9, 0)):
        c = login_as("t06ab")
        d = c.get(URL).json()
        assert d["absence"]["text"] == "부재 중 01-15 ~ 01-19 · 대결 조대결" and d["absence"]["delegate_emp_no"] == "t06dl"
        assert login_as("t06dl").get(URL).json()["absence"] is None  # 대결자는 부재 중이 아니다
    with clock.freeze(datetime(2027, 1, 20, 9, 0)):
        assert login_as("t06ab").get(URL).json()["absence"] is None


# ---------------------------------------------------------------- [알림 수신 설정]


def test_prefs_list_rules_5_6(me, make_user, login_as):  # 5.6: 규칙마다 화면·메일. 필수 규칙과 `수신자가 끌 수 있음`이 꺼진 규칙은 회색(locked). 받을 수 없는 관리 규칙은 보이지 않는다
    c, _ = me
    r = pref_rules(c)
    assert r["AP-REQUEST"]["locked"] and r["AP-REQUEST"]["mandatory"] and r["AP-REQUEST"]["locked_reason"]
    assert (r["AP-REQUEST"]["screen"], r["AP-REQUEST"]["mail"]) == (True, True)
    assert not r["AP-DONE"]["locked"] and (r["AP-DONE"]["screen"], r["AP-DONE"]["mail"]) == (True, True)
    assert r["AP-COMMENT"]["mail_available"] is False and r["AP-COMMENT"]["mail"] is False  # 메일을 보내지 않는 규칙
    assert r["SY-MFA-CODE"]["screen_available"] is False
    assert "SY-MAIL-FAIL" not in r and "IF-FAILED" not in r and "AP-DENY-BURST" not in r  # 관리 그룹 몫
    make_user("t06sa", ["SYSADMIN"])
    adm = pref_rules(login_as("t06sa"))
    assert "SY-MAIL-FAIL" in adm and "IF-FAILED" in adm and "AP-DENY-BURST" not in adm  # 시스템관리자는 보안감사 규칙을 받지 않는다


def test_prefs_turn_off_mail_and_engine_reads_it_5_6(me, db):  # 5.6: 끌 수 있는 규칙의 메일을 끄면 nt_user_pref에 쓰이고, 알림 엔진이 읽는 값(`channels`)이 바뀐다
    c, u = me
    r = put_prefs(c, [{"rule_cd": "AP-DONE", "mail": False}])
    assert r.status_code == 200 and r.json()["updated"] == 1
    assert stored(db, u.user_seq) == {"AP-DONE": (True, False)}
    got = r.json()["rules"]
    assert next(x for x in got if x["rule_cd"] == "AP-DONE")["mail"] is False
    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "AP-DONE")).one()
        roles = {x.role_cd: x for x in s.scalars(select(NtRuleRole).where(NtRuleRole.rule_seq == rule.rule_seq))}
        assert channels(s, rule, code("1525", "기안자", session=s), u.user_seq, roles) == (True, False, True)  # (화면, 메일, 수신자가 껐음)
    assert put_prefs(c, [{"rule_cd": "AP-DONE", "screen": False}]).status_code == 200
    assert stored(db, u.user_seq) == {"AP-DONE": (False, False)}  # 안 준 채널은 지금 값을 지킨다(메일은 계속 꺼짐)
    with db() as s:
        assert channels(s, rule, code("1525", "기안자", session=s), u.user_seq, roles)[:2] == (False, False)


def test_prefs_both_on_removes_row(me, db):  # 두 채널이 모두 켜지면 구성표대로 — 행을 지운다
    c, u = me
    put_prefs(c, [{"rule_cd": "AP-DONE", "mail": False}])
    assert put_prefs(c, [{"rule_cd": "AP-DONE", "screen": True, "mail": True}]).json()["updated"] == 1
    assert stored(db, u.user_seq) == {}


def test_required_rules_cannot_be_turned_off_5_6(me, db):  # 5.6: 필수 규칙과 `수신자가 끌 수 있음`이 꺼진 규칙은 끌 수 없다(422). 켜 두는 요청은 그대로 받는다
    c, u = me
    r = put_prefs(c, [{"rule_cd": "AP-DONE", "mail": False}, {"rule_cd": "AP-REQUEST", "mail": False}, {"rule_cd": "AP-HOLD", "screen": False}])
    assert r.status_code == 422 and err(r) == [("items", 1, "mail"), ("items", 2, "screen")]
    assert stored(db, u.user_seq) == {}  # 한 줄이 틀리면 모두 되돌린다
    ok = put_prefs(c, [{"rule_cd": "AP-REQUEST", "screen": True, "mail": True}])
    assert ok.status_code == 200 and ok.json()["updated"] == 0 and stored(db, u.user_seq) == {}
    with db() as s:  # `수신자가 끌 수 있음`만 꺼진 규칙(필수는 아님)도 끌 수 없다
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "AP-DONE")).one()
        rule.optout_yn = False
    assert put_prefs(c, [{"rule_cd": "AP-DONE", "mail": False}]).status_code == 422
    assert pref_rules(c)["AP-DONE"]["locked"] and "끌 수 없는" in pref_rules(c)["AP-DONE"]["locked_reason"]


def test_prefs_bad_requests(me):  # 모르는 규칙·받을 수 없는 규칙·잘못된 값은 422(items 행·칸)
    c, _ = me
    assert err(put_prefs(c, [{"rule_cd": "NO-SUCH"}])) == [("items", 0, "rule_cd")]
    assert err(put_prefs(c, [{"rule_cd": "SY-MAIL-FAIL", "mail": False}])) == [("items", 0, "rule_cd")]  # 시스템관리자의 규칙
    assert err(put_prefs(c, [{"rule_cd": "AP-DONE", "mail": "아니오"}])) == [("items", 0, "mail")]
    assert c.put(URL + "/prefs", json={"items": "x"}).status_code == 422
    assert put_prefs(c, [{"rule_cd": "AP-COMMENT", "mail": False}]).json()["updated"] == 0  # 메일이 없는 규칙의 메일 칸은 무시한다


def test_prefs_only_own_rows(me, make_user, login_as, db):  # 남의 설정은 보이지도 고쳐지지도 않는다(본문의 user_seq는 받지 않는다)
    c, u = me
    other = make_user("t06ot")
    r = c.put(URL + "/prefs", json={"user_seq": other.user_seq, "items": [{"rule_cd": "AP-DONE", "mail": False, "user_seq": other.user_seq}]})
    assert r.status_code == 200
    assert stored(db, u.user_seq) == {"AP-DONE": (True, False)} and stored(db, other.user_seq) == {}
    assert pref_rules(login_as("t06ot"))["AP-DONE"]["mail"] is True


# ---------------------------------------------------------------- [바로가기]


@pytest.fixture()
def links(db):
    with db() as s:
        sel = code("1527", "선택", session=s)
        rows = [SyShortcut(kind=sel, label=n, url=f"https://{n}.example.local/", sort_order=10 + i, new_tab_yn=True, use_yn=True)
                for i, n in enumerate(["경비", "지식", "회의실"])]
        s.add_all(rows)
        s.flush()
        return [r.shortcut_seq for r in rows]


def labels(d, key):
    return [x["label"] for x in d[key]]


def test_shortcuts_get_attach_detach_5_6(me, links):  # 5.6 [바로가기]·5.3 `+`: 선택 링크 목록에서 붙이고 뗀다. 시스템 링크는 늘 나온다
    c, _ = me
    d = c.get(URL + "/shortcuts").json()
    assert labels(d, "system") == ["ERP", "PMS", "MES"] and d["selected"] == [] and labels(d, "available") == ["경비", "지식", "회의실"]
    d = c.post(f"{URL}/shortcuts/{links[1]}").json()
    assert labels(d, "selected") == ["지식"] and labels(d, "available") == ["경비", "회의실"]
    c.post(f"{URL}/shortcuts/{links[0]}")
    assert c.post(f"{URL}/shortcuts/{links[0]}").status_code == 200  # 두 번 눌러도 한 번만
    assert labels(c.get(URL + "/shortcuts").json(), "selected") == ["지식", "경비"]  # 붙인 순서
    dash = c.get("/api/v1/gw/dashboard").json()["shortcuts"]
    assert [x["label"] for x in dash] == ["ERP", "PMS", "MES", "지식", "경비"] and dash[-1]["removable"]  # 대시보드 카드에도 같은 순서
    d = c.delete(f"{URL}/shortcuts/{links[1]}").json()
    assert labels(d, "selected") == ["경비"] and "지식" in labels(d, "available")
    assert c.delete(f"{URL}/shortcuts/{links[1]}").status_code == 404  # 붙이지 않은 것을 떼려 함


def test_shortcuts_put_order_and_validation_5_6(me, links, db):  # 5.6 "붙일 것과 순서": 목록 전체를 순서대로 바꾼다. 관리자가 등록한 사용 중인 선택 링크만
    c, u = me
    d = c.put(URL + "/shortcuts", json={"shortcut_seqs": [links[2], links[0], links[2]]}).json()  # 겹친 번호는 한 번
    assert labels(d, "selected") == ["회의실", "경비"] and [x["sort_order"] for x in d["selected"]] == [1, 2]
    assert labels(c.put(URL + "/shortcuts", json={"shortcut_seqs": []}).json(), "selected") == []
    sys_seq = next(x["shortcut_seq"] for x in c.get(URL + "/shortcuts").json()["system"])
    assert c.put(URL + "/shortcuts", json={"shortcut_seqs": [sys_seq]}).status_code == 422  # 시스템 링크는 붙이고 떼는 것이 아니다
    assert c.post(f"{URL}/shortcuts/{sys_seq}").status_code == 422
    assert c.post(f"{URL}/shortcuts/99999").status_code == 404
    assert c.put(URL + "/shortcuts", json={}).status_code == 422
    assert c.put(URL + "/shortcuts", json={"shortcut_seqs": ["x"]}).status_code == 404
    with db() as s:  # 사용을 끈 링크는 붙일 수 없다
        s.get(SyShortcut, links[0]).use_yn = False
    assert c.post(f"{URL}/shortcuts/{links[0]}").status_code == 404
    assert "경비" not in labels(c.get(URL + "/shortcuts").json(), "available")


def test_shortcuts_are_per_user(me, links, make_user, login_as, db):  # 남이 붙인 링크는 내 목록에 없다. 한 사람의 PUT은 그 사람의 행만 바꾼다
    c, u = me
    other = make_user("t06ot")
    o = login_as("t06ot")
    c.post(f"{URL}/shortcuts/{links[0]}")
    o.put(URL + "/shortcuts", json={"shortcut_seqs": [links[1]]})
    assert labels(c.get(URL + "/shortcuts").json(), "selected") == ["경비"] and labels(o.get(URL + "/shortcuts").json(), "selected") == ["지식"]
    with db() as s:
        rows = {(r.user_seq, r.shortcut_seq) for r in s.scalars(select(SyUserShortcut))}
        assert rows == {(u.user_seq, links[0]), (other.user_seq, links[1])}


# ---------------------------------------------------------------- [내 로그인 기록]


def test_my_logins_latest_20_5_6(make_user, login_as, db):  # 5.6: 최근 20건 — 일시, 접속 IP, 결과, 로그아웃구분. 내 것만, 최신순
    u = make_user("t06lg")
    make_user("t06xx")
    with db() as s:
        ok, wrong = code("1503", "성공", session=s), code("1503", "비밀번호오류", session=s)
        for i in range(25):
            s.add(SyLoginLog(login_at=datetime(2026, 11, 1, 9, i), input_user_id="t06lg", user_seq=u.user_seq, client_ip=f"10.0.0.{i}",
                             user_agent="t", result=wrong if i == 3 else ok))
        s.add(SyLoginLog(login_at=datetime(2026, 11, 1, 10, 0), input_user_id="t06xx", user_seq=None, client_ip="9.9.9.9", user_agent="t", result=wrong))
    c = login_as("t06lg")
    rows = c.get(URL + "/logins").json()["rows"]
    assert len(rows) == 20 and set(rows[0]) == {"login_at", "client_ip", "result", "logout_at", "logout_kind"}
    assert rows[0]["login_at"] >= rows[1]["login_at"] and rows[0]["result"] == "성공"  # 방금 로그인한 것이 맨 위
    assert all(r["client_ip"] != "9.9.9.9" for r in rows)
    with db() as s:
        old = s.scalars(select(SyLoginLog).where(SyLoginLog.user_seq == u.user_seq, SyLoginLog.client_ip == "10.0.0.3")).one()
        old.logout_at, old.logout_kind = datetime(2026, 11, 1, 10, 30), code("1504", "세션만료", session=s)
    r2 = c.get(URL + "/logins").json()["rows"]
    assert len(r2) == 20 and not any(r["client_ip"] == "10.0.0.0" for r in r2)  # 오래된 것부터 밀려난다


def test_failed_login_shows_in_my_logins(make_user, login_as, client):  # 5.6 "내가 아닌 로그인이 있으면 알리세요": 내 계정에 실패한 시도도 결과가 `비밀번호오류`로 보인다
    make_user("t06fl")
    r = client.post("/api/v1/gw/auth/login", json={"user_id": "t06fl", "password": "틀린비밀번호!1"})
    assert r.status_code == 401
    rows = login_as("t06fl").get(URL + "/logins").json()["rows"]
    assert [x["result"] for x in rows][:2] == ["성공", "비밀번호오류"]


# ---------------------------------------------------------------- 비밀번호 변경(기존 auth/password)


def test_password_change_uses_existing_auth_password_5_6(me, login_as):  # 5.6 [비밀번호 변경]: 현재·새 비밀번호 — 이미 있는 `auth/password`를 쓴다(이 API에는 따로 없다)
    c, _ = me
    assert c.post(URL + "/password", json={}).status_code in (404, 405)
    bad = c.post("/api/v1/gw/auth/password", json={"current_password": "틀림", "new_password": "New!pass2026"})
    assert bad.status_code == 422 and bad.json()["errors"][0]["field"] == "current_password"
    ok = c.post("/api/v1/gw/auth/password", json={"current_password": PASSWORD, "new_password": "New!pass2026"})
    assert ok.status_code == 200, ok.text
    c.headers["X-CSRF-Token"] = ok.json()["csrf_token"] if "csrf_token" in ok.json() else c.headers["X-CSRF-Token"]
    assert c.get(URL).status_code == 200  # 변경 뒤에도 이어서 쓴다
    login_as("t06me", "New!pass2026")


# ---------------------------------------------------------------- 권한·CSRF·기록


def test_csrf_required_for_changes(me, links):  # 7.3·9.5: 상태를 바꾸는 요청은 CSRF 토큰 필요(403). 조회는 필요 없다
    c, _ = me
    token = c.headers.pop("X-CSRF-Token")
    assert c.get(URL).status_code == 200 and c.get(URL + "/prefs").status_code == 200
    assert c.put(URL + "/prefs", json={"items": [{"rule_cd": "AP-DONE", "mail": False}]}).status_code == 403
    assert c.put(URL + "/shortcuts", json={"shortcut_seqs": []}).status_code == 403
    assert c.post(f"{URL}/shortcuts/{links[0]}").status_code == 403
    assert c.delete(f"{URL}/shortcuts/{links[0]}").status_code == 403
    c.headers["X-CSRF-Token"] = "wrong-token"
    assert c.put(URL + "/shortcuts", json={"shortcut_seqs": []}).status_code == 403
    c.headers["X-CSRF-Token"] = token
    assert c.put(URL + "/shortcuts", json={"shortcut_seqs": []}).status_code == 200


def test_login_required_and_all_staff_only(client, admin):  # 01-06은 `all_staff`: 로그인하지 않으면 401, 사원이 없는 설치 계정은 403
    for path in ("", "/prefs", "/shortcuts", "/logins"):
        assert client.get(URL + path).status_code == 401, path
    for path in ("", "/prefs", "/shortcuts", "/logins"):
        assert admin.get(URL + path).status_code == 403, path
    assert admin.put(URL + "/prefs", json={"items": []}).status_code == 403


def test_program_use_log_7_16(me, db):  # 7.16: 조회·저장은 프로그램 사용 기록(01-06)에 남는다
    c, u = me
    c.get(URL)
    put_prefs(c, [{"rule_cd": "AP-DONE", "mail": False}])
    with db() as s:
        seq = s.scalars(select(SyProgram.program_seq).where(SyProgram.program_id == "01-06")).one()
        acts = [code_name(a) for a in s.scalars(select(SyProgUseLog.action).where(
            SyProgUseLog.program_seq == seq, SyProgUseLog.user_seq == u.user_seq).order_by(SyProgUseLog.log_seq))]
    assert acts == ["조회", "저장"]
