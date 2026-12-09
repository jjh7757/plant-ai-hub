"""01-02 내 프로필 (5.2절, 7.5절)."""

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from pms.modules.sy.models import NtRule, NtUserPref, SyAuditLog, SyLoginLog, SyUser
from pms.modules.sy.services import set_config

P = "/api/v1/pms/sy/01-02"
NEW_PW = "Fresh!pw2027"


def query(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return r.json()


def pw_action(c, cur, new, again=None):
    return c.post(f"{P}/actions/change_pw", json={"params": {"current_password": cur, "new_password": new,
                                                             "new_password2": new if again is None else again}})


# ---------------------------------------------------------------- 정의와 권한

def test_5_2_definition_tabs_and_open_to_everyone(make_user, login_as):
    make_user("pf01", ["GENERAL"])
    c = login_as("pf01")
    d = c.get(f"{P}/def").json()
    df = d["def"]
    assert df["name"] == "내 프로필" and d["auth"]["can_read"] and d["auth"]["can_rw"]
    assert df["buttons"] == ["query", "save"] and [a["id"] for a in df["actions"]] == ["change_pw"]
    assert [t["label"] for t in df["tabs"]] == ["기본정보", "비밀번호 변경", "알림 수신", "접속 기록"]
    heads = {f["name"]: f for f in df["head"]["fields"]}
    assert all(f.get("readonly") for n, f in heads.items() if not f.get("hidden"))  # 기본정보는 모두 회색
    assert [c["label"] for c in df["sheets"][0]["columns"] if not c.get("hidden")] == ["알림 이름", "담당(문서)", "발송 시점", "메일", "화면"]
    pw = next(a for a in df["actions"] if a["id"] == "change_pw")
    assert [p["type"] for p in pw["params"]] == ["password"] * 3
    # 메뉴 트리에는 나오지 않는다(상단 막대에서 연다)
    assert "01-02" not in str(c.get("/api/v1/pms/sy/menu").json())


def test_5_2_partner_account_can_open_it_too(make_user, login_as):
    make_user("pf02", ["PARTNER"], kind="협력업체")
    assert login_as("pf02").post(f"{P}/query", json={}).status_code == 200


# ---------------------------------------------------------------- 기본정보 (본인 것만, 고칠 수 없다)

def test_5_2_basic_info_is_my_own(make_user, login_as, make_dept):
    d = make_dept("PFD1", "프로필부서")
    make_user("pf03", ["GENERAL", "PM"], name="프로필주인", dept_seq=d, duty="팀원")
    make_user("pf04", ["GENERAL"], name="다른사람")
    c = login_as("pf03")
    h = query(c)["head"]
    assert (h["emp_no"], h["user_name"], h["dept_name"], h["biz_unit_name"]) == ("pf03", "프로필주인", "프로필부서", "시험사업부")
    assert h["duty_cd_nm"] == "팀원" and h["emp_type_cd_nm"] == "정규직"
    assert set(h["groups"].split(", ")) == {"PM", "일반"}
    assert h["partner_name"] is None and "ID" not in h["notice"] and "인사 시스템" in h["notice"]
    # 요청의 key로 다른 사람 것을 열 수 없다
    other = c.post(f"{P}/query", json={"cond": {}, "key": {"user_seq": 1}}).json()["head"]
    assert other["emp_no"] == "pf03"
    # 머리 값을 보내도 아무 칸도 바뀌지 않는다
    r = c.post(f"{P}/save", json={"head": {"user_seq": 1, "user_name": "해킹", "email": "x@example.invalid", "dept_seq": 1}, "sheets": {}})
    assert r.status_code == 200, r.text
    h2 = query(c)["head"]
    assert (h2["user_name"], h2["email"], h2["dept_name"]) == ("프로필주인", h["email"], "프로필부서")


def test_5_2_partner_sees_partner_name(make_user, login_as):
    make_user("pf05", ["PARTNER"], kind="협력업체")
    assert query(login_as("pf05"))["head"]["partner_name"] == "시험비파괴검사(주)"


# ---------------------------------------------------------------- 비밀번호 변경 (7.5절)

def test_7_5_change_password_ok_audits_and_new_login_works(make_user, login_as, db, client):
    make_user("pf06", ["GENERAL"])
    c = login_as("pf06")
    r = pw_action(c, "Test!pass1", NEW_PW)
    assert r.status_code == 200, r.text
    assert NEW_PW not in r.text and "Test!pass1" not in r.text
    assert client.post("/api/v1/pms/auth/login", json={"user_id": "pf06", "password": NEW_PW}).json()["next"] == "done"
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.login_id == "pf06")).one()
        logs = s.scalars(select(SyAuditLog).where(SyAuditLog.target_label == "pf06")).all()
        assert code_name(u.pw_type_cd) == "정상"
        ev = [x for x in logs if code_name(x.event_cd) == "비밀번호변경"]
        assert len(ev) == 1 and NEW_PW not in (ev[0].after_val or "") and "Test!pass1" not in (ev[0].after_val or "")


def test_7_5_wrong_current_password_is_422_on_that_field(make_user, login_as):
    make_user("pf07", ["GENERAL"])
    r = pw_action(login_as("pf07"), "Wrong!pass9", NEW_PW)
    assert r.status_code == 422
    assert any(e["block"] == "params" and e["field"] == "current_password" for e in r.json()["errors"])


def test_7_5_confirmation_must_match(make_user, login_as):
    make_user("pf08", ["GENERAL"])
    r = pw_action(login_as("pf08"), "Test!pass1", NEW_PW, again="Other!pw2027")
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "new_password2"


def test_7_5_policy_is_the_same_as_login(make_user, login_as, db):
    make_user("pf09", ["GENERAL"], name="정책시험")
    c = login_as("pf09")
    for bad in ("short1!", "nodigits!!!!", "NoSpecial1234", "aaa!Pass1234", "pf09!Pass123", "정책시험!pass1", "Test!pass1"):
        r = pw_action(c, "Test!pass1", bad)
        assert r.status_code == 422, bad
        assert all(e["block"] == "params" and e["field"] == "new_password" for e in r.json()["errors"])
    with db() as s:
        set_config("01.login.pw_min_len", 14, session=s)  # 정책 값은 요청마다 읽는다
    assert pw_action(c, "Test!pass1", NEW_PW).status_code == 422  # 12자라 모자란다
    assert pw_action(c, "Test!pass1", NEW_PW + "abcd").status_code == 200


def test_7_5_required_params(make_user, login_as):
    make_user("pf10", ["GENERAL"])
    r = login_as("pf10").post(f"{P}/actions/change_pw", json={"params": {"current_password": "Test!pass1"}})
    assert r.status_code == 422 and {e["field"] for e in r.json()["errors"]} >= {"new_password", "new_password2"}


# ---------------------------------------------------------------- 알림 수신

def uid_of(db, login_id):
    with db() as s:
        return s.scalars(select(SyUser.user_seq).where(SyUser.login_id == login_id)).one()


def optout_rules(c):
    rows = query(c)["sheets"]["prefs"]["rows"]
    return rows


def test_5_2_prefs_list_only_optout_rules_with_doc_label(make_user, login_as, db):
    make_user("pf11", ["GENERAL"])
    c = login_as("pf11")
    rows = optout_rules(c)
    with db() as s:
        want = {r.rule_name for r in s.scalars(select(NtRule).where(NtRule.optout_yn == True, NtRule.use_yn == True))}  # noqa: E712
        mandatory = {r.rule_name for r in s.scalars(select(NtRule).where(NtRule.optout_yn == False))}  # noqa: E712
    assert rows and {r["rule_name"] for r in rows} == want and not ({r["rule_name"] for r in rows} & mandatory)
    assert all(r["owner_doc"][:2] in ("01", "02", "03", "04", "05", "06") and " " in r["owner_doc"] for r in rows)
    assert all(r["timing_cd_nm"] for r in rows)


def test_5_2_prefs_save_changes_my_own_only(make_user, login_as, db):
    make_user("pf12", ["GENERAL"])
    make_user("pf13", ["GENERAL"])
    c = login_as("pf12")
    first = optout_rules(c)[0]
    # 요청에 다른 사람의 user_seq가 실려 와도 무시하고 로그인한 본인 것만 쓴다
    other_seq = next(s for s in range(1, 100000) if s != uid_of(db, "pf12"))
    row = {"rule_seq": first["rule_seq"], "mail_yn": False, "screen_yn": True, "user_seq": other_seq, "_state": "U"}
    r = c.post(f"{P}/save", json={"head": {"user_seq": other_seq}, "sheets": {"prefs": [row]}})
    assert r.status_code == 200, r.text
    with db() as s:
        assert s.scalars(select(NtUserPref).where(NtUserPref.user_seq == other_seq)).first() is None
    again = next(x for x in optout_rules(c) if x["rule_seq"] == first["rule_seq"])
    assert again["mail_yn"] is False and again["screen_yn"] is True
    other = next(x for x in optout_rules(login_as("pf13")) if x["rule_seq"] == first["rule_seq"])
    assert other["mail_yn"] == first["mail_yn"]  # 다른 사람의 설정은 그대로


def test_5_2_prefs_cannot_switch_off_mandatory_rule(make_user, login_as, db):
    make_user("pf14", ["GENERAL"])
    with db() as s:
        seq = s.scalars(select(NtRule.rule_seq).where(NtRule.optout_yn == False)).first()  # noqa: E712
    r = login_as("pf14").post(f"{P}/save", json={"head": None, "sheets": {"prefs": [
        {"rule_seq": seq, "mail_yn": False, "screen_yn": False, "_state": "U"}]}})
    assert r.status_code == 409
    with db() as s:
        assert s.scalars(select(NtUserPref).where(NtUserPref.rule_seq == seq)).first() is None


def test_5_2_prefs_save_without_changes_is_a_noop(make_user, login_as):
    make_user("pf15", ["GENERAL"])
    r = login_as("pf15").post(f"{P}/save", json={"head": None, "sheets": {"prefs": []}})
    assert r.status_code == 200 and "바뀐 내용이 없습니다" in r.json()["message"]


# ---------------------------------------------------------------- 접속 기록

def test_5_2_login_history_is_mine_and_latest_20(make_user, login_as, db):
    make_user("pf16", ["GENERAL"])
    make_user("pf17", ["GENERAL"])
    c = login_as("pf16")
    login_as("pf17")
    with db() as s:
        seq = s.scalars(select(SyUser.user_seq).where(SyUser.login_id == "pf16")).one()
        for i in range(25):
            s.add(SyLoginLog(attempted_at=clock.now(), login_id="pf16", user_seq=seq, result_cd=code("1013", "비밀번호오류"),
                             auth_method="자체", client_ip=f"10.0.0.{i}"))
    rows = query(c)["sheets"]["logins"]["rows"]
    assert len(rows) == 20 and all(r["result_cd_nm"] for r in rows)
    with db() as s:
        mine = {x.login_seq for x in s.scalars(select(SyLoginLog).where(SyLoginLog.user_seq == seq))}
    assert {r["login_seq"] for r in rows} <= mine  # 다른 사람(pf17)의 접속은 없다
