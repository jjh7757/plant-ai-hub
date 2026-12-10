"""01-16 시스템 설정 (5.16절, 3.5절)."""

import smtplib

from sqlalchemy import select

from plant_common import codes
from plant_common.codes import code_name
from plant_common.mail import mailer

from pms.modules.sy.admin import SECRET_MASK
from pms.modules.sy.models import SyAuditLog, SyConfig, SyUser
from pms.modules.sy.services import config

P = "/api/v1/pms/sy/01-16"


def groups(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["groups"]["rows"]


def rows(c, group):
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"config_group": group}, "from": "groups"})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["configs"]["rows"]


def find(c, group, key):
    return next(r for r in rows(c, group) if r["config_key"] == key)


def put(c, group, key, value):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"configs": [{**find(c, group, key), "value": value, "_state": "U"}]}})


def audits(db, key=None):
    with db() as s:
        out = [r for r in s.scalars(select(SyAuditLog).order_by(SyAuditLog.audit_seq)) if code_name(r.event_cd) == "시스템설정변경"]
        return [r for r in out if key is None or r.target_label == key]


def val(db, key):
    with db() as s:
        return config(key, session=s)


# ---------------------------------------------------------------- 정의·권한·조회

def test_5_16_definition_matches_the_design(admin):
    df = admin.get(f"{P}/def").json()["def"]
    assert (df["name"], df["menu_cd"]) == ("시스템 설정", "SET13")
    assert [c["label"] for c in df["sheets"][1]["columns"] if not c.get("hidden")] == [
        "키", "설정명", "값", "형식", "설명", "최종 수정자", "최종 수정일시"]
    value = next(c for c in df["sheets"][1]["columns"] if c["name"] == "value")
    assert value["type_from"] == "cell_type" and value["options_from"] == "cell_options"
    assert [a["label"] for a in df["actions"]] == ["SMTP 시험"] and df["layout"]["left"] == ["groups"]
    assert "SET13:01-16" in str(admin.get("/api/v1/pms/sy/menu").json())


def test_5_16_only_system_admins_open_it(make_user, login_as):
    make_user("cf01", ["GENERAL"])
    make_user("cf02", ["AUDIT"])
    for u in ("cf01", "cf02"):
        c = login_as(u)
        assert c.get(f"{P}/def").status_code == 403 and c.post(f"{P}/query", json={}).status_code == 403
        assert c.post(f"{P}/save", json={"head": None, "sheets": {"configs": []}}).status_code == 403
        assert c.post(f"{P}/actions/smtp_test", json={}).status_code == 403


def test_5_16_left_groups_in_design_order_with_other_docs_after(admin):
    names = [r["config_group"] for r in groups(admin)]
    first = ["일반", "로그인·비밀번호", "조직·사용자", "알림·메일", "엑셀 다운로드", "연동", "기록 보관"]
    assert names[:7] == first and len(names) > 7  # 02~06이 넣은 묶음은 그 뒤에
    assert names[7:] == sorted(names[7:])
    assert next(r for r in groups(admin) if r["config_group"] == "일반")["cnt"] == 2


def test_5_16_cells_depend_on_the_value_type(admin):
    pw = find(admin, "로그인·비밀번호", "01.login.pw_min_len")
    assert (pw["cell_type"], pw["value"], pw["value_type"], pw["config_name"]) == ("int", "9", "숫자", "비밀번호 최소 길이")
    sso = find(admin, "로그인·비밀번호", "01.login.sso_use")
    assert (sso["cell_type"], sso["value"], sso["value_type"]) == ("check", "0", "예아니오")
    assert find(admin, "일반", "01.site.name")["cell_type"] == "text"
    daily = find(admin, "알림·메일", "01.nt.daily_time")
    assert (daily["cell_type"], daily["value"], daily["value_type"]) == ("text", "09:00", "시각")
    week = find(admin, "알림·메일", "01.nt.weekly_day")
    assert week["cell_type"] == "select" and [o["value"] for o in week["cell_options"]] == ["월", "화", "수", "목", "금", "토", "일"]
    assert pw["description"]


def test_5_16_other_docs_keys_are_listed_by_their_own_groups(admin):
    others = [r["config_group"] for r in groups(admin)][7:]
    assert others
    keys = [r["config_key"] for r in rows(admin, others[0])]
    assert keys and not any(k.startswith("01.") for k in keys)


# ---------------------------------------------------------------- 저장: 값 검사와 적용

def test_5_16_save_number_applies_from_the_next_request_and_records_who_and_when(admin, db):
    assert put(admin, "로그인·비밀번호", "01.login.fail_limit", "4").status_code == 200
    assert val(db, "01.login.fail_limit") == 4
    r = find(admin, "로그인·비밀번호", "01.login.fail_limit")
    assert r["value"] == "4" and r["updated_by_nm"] and r["updated_at"] is not None
    (a,) = audits(db, "01.login.fail_limit")
    assert a.before_val == '{"value": "5"}' and a.after_val == '{"value": "4"}'


def test_5_16_number_range_and_format_are_checked_with_row_and_field(admin, db):
    for bad in ("2", "11", "abc", "1.5"):
        r = put(admin, "로그인·비밀번호", "01.login.fail_limit", bad)
        assert r.status_code == 422, bad
        e = r.json()["errors"][0]
        assert (e["block"], e["row"], e["field"]) == ("configs", 0, "value")
    assert "3~10" in put(admin, "로그인·비밀번호", "01.login.fail_limit", "2").json()["message"]
    assert val(db, "01.login.fail_limit") == 5 and audits(db, "01.login.fail_limit") == []
    # 비밀번호 최소 길이는 8~20(설계서 5.16절)
    assert put(admin, "로그인·비밀번호", "01.login.pw_min_len", "7").status_code == 422
    assert put(admin, "로그인·비밀번호", "01.login.pw_min_len", "21").status_code == 422
    assert put(admin, "로그인·비밀번호", "01.login.pw_min_len", "8").status_code == 200


def test_5_16_time_and_yes_no_and_choice_formats(admin, db):
    assert put(admin, "알림·메일", "01.nt.daily_time", "25:00").status_code == 422
    assert put(admin, "알림·메일", "01.nt.daily_time", "9시").status_code == 422
    assert put(admin, "알림·메일", "01.nt.daily_time", "08:30").status_code == 200
    assert str(val(db, "01.nt.daily_time")) == "08:30:00"
    assert put(admin, "로그인·비밀번호", "01.login.sso_use", "1").status_code == 200 and val(db, "01.login.sso_use") is True
    assert put(admin, "로그인·비밀번호", "01.login.sso_use", "0").status_code == 200 and val(db, "01.login.sso_use") is False
    assert put(admin, "알림·메일", "01.nt.weekly_day", "수요일").status_code == 422
    assert put(admin, "알림·메일", "01.nt.weekly_day", "금").status_code == 200 and val(db, "01.nt.weekly_day") == "금"


def test_5_16_blank_number_is_refused_except_smtp_fields(admin, db):
    assert put(admin, "로그인·비밀번호", "01.login.session_min", "").status_code == 422
    assert val(db, "01.login.session_min") == 30
    assert put(admin, "알림·메일", "01.nt.smtp_host", "smtp.example.invalid").status_code == 200
    assert put(admin, "알림·메일", "01.nt.smtp_port", "587").status_code == 200 and val(db, "01.nt.smtp_port") == 587
    assert put(admin, "알림·메일", "01.nt.smtp_port", "").status_code == 200 and val(db, "01.nt.smtp_port") is None


def test_5_16_unchanged_value_is_not_saved_or_audited(admin, db):
    assert put(admin, "로그인·비밀번호", "01.login.fail_limit", "5").status_code == 200
    assert audits(db, "01.login.fail_limit") == []
    assert put(admin, "알림·메일", "01.nt.daily_time", "09:00").status_code == 200 and audits(db, "01.nt.daily_time") == []


def test_5_16_one_bad_row_saves_nothing(admin, db):
    ok = {**find(admin, "로그인·비밀번호", "01.login.fail_limit"), "value": "6", "_state": "U"}
    bad = {**find(admin, "로그인·비밀번호", "01.login.session_min"), "value": "1", "_state": "U"}
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"configs": [ok, bad]}})
    assert r.status_code == 422 and r.json()["errors"][0]["row"] == 1
    assert val(db, "01.login.fail_limit") == 5 and audits(db, "01.login.fail_limit") == []


def test_5_16_unknown_key_is_404(admin):
    row = {**find(admin, "일반", "01.site.name"), "config_key": "01.nope", "value": "x", "_state": "U"}
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {"configs": [row]}}).status_code == 404


def test_5_16_changes_apply_to_the_policy_from_the_next_password_change(admin, db, make_user, login_as):
    make_user("cf03", ["GENERAL"])
    c = login_as("cf03")
    pw = lambda new: c.post("/api/v1/pms/sy/01-02/actions/change_pw", json={"params": {  # noqa: E731
        "current_password": "Test!pass1", "new_password": new, "new_password2": new}})
    assert put(admin, "로그인·비밀번호", "01.login.pw_min_len", "16").status_code == 200
    assert pw("Fresh!pw2027").status_code == 422  # 12자는 이제 모자란다
    assert put(admin, "로그인·비밀번호", "01.login.pw_min_len", "9").status_code == 200
    assert pw("Fresh!pw2027").status_code == 200


# ---------------------------------------------------------------- 비밀

def test_5_16_secret_is_masked_and_only_changes_when_a_new_one_is_typed(admin, db):
    smtp = lambda: find(admin, "알림·메일", "01.nt.smtp_password")  # noqa: E731
    assert smtp()["value"] == "" and smtp()["cell_type"] == "text" and smtp()["value_type"] == "비밀"
    r = put(admin, "알림·메일", "01.nt.smtp_password", "S3cret!value")
    assert r.status_code == 200 and "S3cret!value" not in r.text
    assert smtp()["value"] == SECRET_MASK  # 원문은 어디에도 돌아오지 않는다
    assert val(db, "01.nt.smtp_password") == "S3cret!value"
    with db() as s:
        row = s.get(SyConfig, "01.nt.smtp_password")
        assert row.value_text is None and row.value_enc and b"S3cret" not in row.value_enc  # 암호화 저장
    # 감사 기록: 값 없이 `변경됨`만
    (a,) = audits(db, "01.nt.smtp_password")
    assert "S3cret" not in (a.before_val or "") + (a.after_val or "") and "변경됨" in a.after_val
    # 마스크 그대로, 또는 비우고 저장하면 바꾸지 않는다
    assert put(admin, "알림·메일", "01.nt.smtp_password", SECRET_MASK).status_code == 200
    assert put(admin, "알림·메일", "01.nt.smtp_password", "").status_code == 200
    assert val(db, "01.nt.smtp_password") == "S3cret!value" and len(audits(db, "01.nt.smtp_password")) == 1
    # 새로 넣으면 바뀐다
    assert put(admin, "알림·메일", "01.nt.smtp_password", "Another!pw1").status_code == 200
    assert val(db, "01.nt.smtp_password") == "Another!pw1" and len(audits(db, "01.nt.smtp_password")) == 2
    for a in audits(db, "01.nt.smtp_password"):
        assert "Another" not in (a.after_val or "") and "S3cret" not in (a.after_val or "")
    codes.invalidate()


# ---------------------------------------------------------------- SMTP 시험

def test_5_16_smtp_test_without_server_goes_through_the_recording_mailer(admin, db):
    admin_email = "admin-mail@example.invalid"
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.login_id == "pmsadmin")).one().email = admin_email
    n = len(mailer().sent)
    r = admin.post(f"{P}/actions/smtp_test", json={})
    assert r.status_code == 200, r.text
    assert "기록 메일러" in r.json()["message"] and admin_email in r.json()["message"]
    assert len(mailer().sent) == n + 1 and mailer().sent[-1].to == admin_email and "SMTP 시험" in mailer().sent[-1].subject


def test_5_16_smtp_test_needs_my_email(make_user, login_as, db):
    # 시스템 관리자는 2단계 인증 때문에 이메일이 있어야 로그인하므로, 로그인한 뒤에 이메일을 비운다
    make_user("cf04", ["SYSADMIN"])
    c = login_as("cf04")
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.login_id == "cf04")).one().email = ""
    r = c.post(f"{P}/actions/smtp_test", json={})
    assert r.status_code == 422 and "이메일" in r.json()["message"]


class FakeSmtp:
    sent: list = []
    fail = False

    def __init__(self, host, port, timeout=None):
        self.host, self.port, self.logged = host, port, None
        if FakeSmtp.fail:
            raise smtplib.SMTPConnectError(421, "연결 거부")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def has_extn(self, name):
        return False

    def login(self, user, password):
        self.logged = (user, password)

    def send_message(self, msg):
        FakeSmtp.sent.append((self.host, self.port, self.logged, msg["To"], msg["From"], msg["Subject"]))


def test_5_16_smtp_test_with_server_uses_the_saved_settings(admin, db, monkeypatch):
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.login_id == "pmsadmin")).one().email = "admin-mail@example.invalid"
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    FakeSmtp.sent, FakeSmtp.fail = [], False
    for key, v in (("01.nt.smtp_host", "smtp.example.invalid"), ("01.nt.smtp_port", "2525"), ("01.nt.smtp_user", "mailer")):
        assert put(admin, "알림·메일", key, v).status_code == 200
    assert put(admin, "알림·메일", "01.nt.smtp_password", "Mail!pw2027").status_code == 200
    n = len(mailer().sent)
    r = admin.post(f"{P}/actions/smtp_test", json={})
    assert r.status_code == 200, r.text
    assert "smtp.example.invalid:2525" in r.json()["message"] and "Mail!pw2027" not in r.text
    assert FakeSmtp.sent == [("smtp.example.invalid", 2525, ("mailer", "Mail!pw2027"), "admin-mail@example.invalid",
                              "pms-noreply@example.local", "[PMS] SMTP 시험 메일")]
    assert len(mailer().sent) == n  # 기록 메일러로는 보내지 않았다
    FakeSmtp.fail = True
    r = admin.post(f"{P}/actions/smtp_test", json={})
    assert r.status_code == 409 and "SMTPConnectError" in r.json()["message"] and "Mail!pw2027" not in r.text
