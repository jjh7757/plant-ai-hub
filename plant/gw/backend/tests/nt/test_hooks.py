"""이은 자리: og·ifm·sy가 남긴 알림 자리가 실제로 알림·메일 기록을 만든다 (01 7.3·7.4·7.12절)."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock, mail
from plant_common.codes import code, code_name

from gw.main import create_app
from gw.modules.ifm import keys, notify as ifm_notify
from gw.modules.ifm.models import IfAccount
from gw.modules.nt import hooks, mailing
from gw.modules.nt.models import NtItem, NtMail, NtRule
from gw.modules.og import services as og
from gw.modules.sy import services as sy_services
from gw.modules.sy.login import send_setup_link
from gw.modules.sy.models import SyUser

from tests.conftest import _settings


def _who(items, rule_cd):
    return sorted((i.recipient_user_seq, code_name(i.role_cd)) for i in items(rule_cd))


def _login(client, user_id, password):
    return client.post("/api/v1/gw/auth/login", json={"user_id": user_id, "password": password})


def test_install_is_idempotent_and_hooks_are_connected(app):  # 앱을 더 만들어도 같은 자리에 겹쳐 걸리지 않는다
    for _ in range(3):
        create_app(_settings(), app.state.system.database)
    assert sum(h.__name__ == "ifm_hook" for h in ifm_notify.NOTIFY_HOOKS) == 1
    assert sum(h.__name__ == "account_locked" for h in sy_services.ACCOUNT_LOCKED_LISTENERS) == 1
    assert og._NOTIFIER is not None


def test_account_locked_notifies_admin_and_self_7_3_4(app, db, client, make_user, items, mail_rows):  # 7.3 4번·7.12: 5번 틀려 잠기면 SY-ACCOUNT-LOCKED를 시스템관리자와 본인에게(화면·메일)
    boss = make_user("sa1", ["SYSADMIN"])
    u = make_user("a1")
    for _ in range(5):
        assert _login(client, "a1", "bad-pass-1!").status_code == 401
    got = items("SY-ACCOUNT-LOCKED")
    assert (u.user_seq, "본인") in _who(items, "SY-ACCOUNT-LOCKED") and (boss.user_seq, "시스템관리자") in _who(items, "SY-ACCOUNT-LOCKED")
    mine = next(i for i in got if i.recipient_user_seq == u.user_seq)
    assert "a1" in json.loads(mine.card_json)["head"] and code_name(mine.importance) == "높음"
    with db() as s:
        assert mailing.send_pending(s)["made"] >= 2
    assert any(m.to_addr == "a1@example.local" and "계정 잠김" in m.subject for m in mail_rows())  # 잠긴 본인이 메일로 받는다


def test_account_locked_not_double_hooked_when_locked_twice(app, db, client, make_user, items):  # 잠김 알림은 한 번만(리스너가 겹쳐 걸리지 않는다)
    make_user("sa1", ["SYSADMIN"])
    make_user("a1")
    for _ in range(5):
        _login(client, "a1", "bad-pass-1!")
    assert len([i for i in items("SY-ACCOUNT-LOCKED") if code_name(i.role_cd) == "본인"]) == 1


def test_setup_link_goes_through_engine_and_masks_token_7_4(app, db, make_user, mail_rows, setup_token, items):  # 7.4: 설정 링크 메일은 nt_mail에 링크를 가려 남기고 받는 사람에게는 그대로 간다
    u = make_user("n1", unset=True)
    with db() as s:
        send_setup_link(s, s.get(SyUser, u.user_seq), "n1@example.local", purpose="첫설정", request_ip="")
    token = setup_token("n1@example.local")
    (m,) = mail_rows()
    assert token not in m.body_html and "(설정 링크 — 메일에서만 보입니다)" in m.body_html
    assert code_name(m.status) == "기록만" and m.subject.endswith("비밀번호 설정 링크")
    assert items("SY-ACCOUNT-NEW") == []  # 알림함에는 넣지 않는다(화면 알림 없음)
    with db() as s:
        assert s.scalars(select(NtRule).where(NtRule.rule_cd == "SY-ACCOUNT-NEW")).one().last_sent_at is not None


def test_setup_link_request_uses_pw_link_rule_after_first_7_12(app, db, client, make_user, mail_rows, setup_token):  # 이미 비밀번호가 있는 사람의 요청(찾기)도 같은 길, 링크는 가려진다
    make_user("n2", emp_no="E200")
    r = client.post("/api/v1/gw/auth/setup-link", json={"emp_no": "E200", "email": "n2@example.local"})
    assert r.status_code == 200
    token = setup_token("n2@example.local")
    (m,) = mail_rows()
    assert token not in m.body_html and "메일에서만 보입니다" in m.body_html


def test_mfa_code_mail_masks_code_in_record_7_3_7_12(app, db, make_user, login_as, mail_rows, items):  # 7.3·7.12: 인증번호는 받는 사람에게만, nt_mail 기록에는 남기지 않고 알림함에도 넣지 않는다
    make_user("sa1", ["SYSADMIN"])
    c = login_as("sa1")  # 2단계 인증 대상(관리 그룹): 기록 메일에서 번호를 읽어 통과한다
    assert c.get("/api/v1/gw/auth/me").status_code == 200
    real = [m for m in mail.mailer().sent if "인증번호" in m.body]
    assert real
    digits = real[-1].body.split("인증번호: ")[1].split("\n")[0]
    rows = mail_rows()
    assert rows and all(digits not in m.body_html for m in rows)
    assert any("(인증번호 — 메일에서만 보입니다)" in m.body_html for m in rows)
    assert items("SY-MFA-CODE") == []


def test_og_notifier_creates_items_7_4_7_6(app, db, make_user, items):  # og의 `_notify` 자리: SY-ACCOUNT-NOMAIL·SY-AUTH-REVIEW·SY-LEAVER-LINES
    sysadm = make_user("sa1", ["SYSADMIN"])
    audit = make_user("au1", ["AUDIT"])
    appr = make_user("ap1", ["APPRADMIN"])
    with db() as s:
        og._notify("SY-ACCOUNT-NOMAIL", session=s, recipients=og._admins(s, ("SYSADMIN", "시스템관리자")),
                   target={"ref_table": "sy_user", "ref_seq": 5, "sec_grade": None},
                   params={"emp_no": "E9", "emp_name": "무메일"}, dedup_key="5")
        og._notify("SY-AUTH-REVIEW", session=s, recipients=og._admins(s, ("SYSADMIN", "시스템관리자"), ("AUDIT", "보안감사")),
                   target={"ref_table": "sy_user", "ref_seq": 5, "sec_grade": None},
                   params={"emp_no": "E9", "emp_name": "무메일", "reason": "부서이동 A → B"}, dedup_key="5:d")
        og._notify("SY-LEAVER-LINES", session=s, recipients=og._admins(s, ("APPRADMIN", "결재관리자")),
                   target={"ref_table": "og_emp", "ref_seq": None, "sec_grade": None},
                   params={"emp_no": "E9", "kind": "퇴직"}, dedup_key="E9:퇴직")
    assert sysadm.user_seq in {i.recipient_user_seq for i in items("SY-ACCOUNT-NOMAIL")}
    assert {(sysadm.user_seq, "시스템관리자"), (audit.user_seq, "보안감사")} <= set(_who(items, "SY-AUTH-REVIEW"))
    leaver = [i for i in items("SY-LEAVER-LINES") if i.recipient_user_seq == appr.user_seq]
    assert leaver and "퇴직" in json.loads(leaver[0].card_json)["head"]


def test_og_notifier_keeps_test_recorder(app, db, make_user, items):  # 시험이 걸어 둔 기록기는 앱을 다시 만들어도 덮어쓰지 않는다
    calls = []
    og.set_notifier(lambda rule_cd, **kw: calls.append(rule_cd))
    try:
        create_app(_settings(), app.state.system.database)
        with db() as s:
            og._notify("SY-ACCOUNT-NOMAIL", session=s, recipients=[], params={}, dedup_key="x")
        assert calls == ["SY-ACCOUNT-NOMAIL"]
    finally:
        og.set_notifier(None)


def test_if_failed_goes_to_sysadmin_and_appradmin_for_gw03_7_13(app, db, make_user, items):  # 7.12·7.13: IF-FAILED = 시스템관리자(IF-GW-03이면 결재관리자도)
    sa = make_user("sa1", ["SYSADMIN"])
    ap = make_user("ap1", ["APPRADMIN"])
    with db() as s:
        ifm_notify._notify("IF-FAILED", if_no="IF-GW-03", if_key="GW20270115-000003", outbox_seq=11, error="ERP 응답 409",
                           http_status=409, waiting_later=2, receivers=["SYSADMIN", "APPRADMIN"])
        ifm_notify._notify("IF-FAILED", if_no="IF-GW-05", if_key="K", outbox_seq=12, error="시간 초과", http_status=None,
                           waiting_later=0, receivers=["SYSADMIN"])
    roles = _who(items, "IF-FAILED")
    assert (sa.user_seq, "시스템관리자") in roles and (ap.user_seq, "결재관리자") in roles
    only_sys = [i for i in items("IF-FAILED") if "IF-GW-05" in i.card_json]
    assert only_sys and all(code_name(i.role_cd) == "시스템관리자" for i in only_sys)
    c = json.loads([i for i in items("IF-FAILED") if "IF-GW-03" in i.card_json][0].card_json)
    assert "ERP 응답 409" in json.dumps(c, ensure_ascii=False) and "뒤 순번 대기" in json.dumps(c, ensure_ascii=False)


def test_key_expire_warning_and_auth_admin_7_14(app, db, make_user, items):  # 7.14: 만료 30일 전부터 IF-KEY-EXPIRE(시스템관리자), 키 조작은 SY-AUTH-ADMIN(보안감사)
    sa = make_user("sa1", ["SYSADMIN"])
    au = make_user("au1", ["AUDIT"])
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-gw")).one()
        keys.issue_key(s, a, by_user=sa.user_seq, reason="설치")  # → SY-AUTH-ADMIN
        a.valid_to = clock.today() + timedelta(days=10)
        r = keys.check_keys(s)
    assert r["warned"] >= 1
    assert sa.user_seq in {i.recipient_user_seq for i in items("IF-KEY-EXPIRE")}
    admin_items = items("SY-AUTH-ADMIN")
    assert au.user_seq in {i.recipient_user_seq for i in admin_items} and all(code_name(i.role_cd) == "보안감사" for i in admin_items)
    assert "연동키발급" in admin_items[0].card_json and "erp-to-gw" in admin_items[0].card_json


def test_reconfirm_mail_is_recorded_masked_7_14(app, db, make_user, mail_rows):  # 7.14: 인증키 조작 재확인 인증번호 메일도 같은 길(기록에는 번호를 남기지 않는다)
    sa = make_user("sa1", ["SYSADMIN"])
    from plant_common.web import Principal

    with db() as s:
        keys.reconfirm_send(s, Principal(user_seq=sa.user_seq, user_id="sa1"))
    digits = mail.mailer().sent[-1].body.split("인증번호: ")[1].split("\n")[0]
    (m,) = mail_rows()
    assert digits not in m.body_html and "재확인" in m.subject


def test_hold_aged_extractor_registered_7_13(app, db, make_user, items):  # 7.13 오래된 보류: IF-HOLD-AGED의 일일 대상 추출 처리가 등록되어 있다
    from gw.modules.nt import services as nt

    assert "IF-HOLD-AGED" in nt.EXTRACTORS
    make_user("sa1", ["SYSADMIN"])
    for key in [k for k in nt.EXTRACTORS if k not in ("IF-HOLD-AGED", "hold_aged_targets")]:  # 다른 문서의 추출 처리는 이 시험과 상관없다
        del nt.EXTRACTORS[key]
    with db() as s:
        assert nt.run_extractors(s)["errors"] == []  # 보류 건이 없으면 알림도 없다


def test_hold_aged_extractor_puts_alert_for_old_hold_7_13(app, db, make_user, items):  # 7.13: 보류가 24시간을 넘으면 IF-HOLD-AGED의 일일 대상(시스템관리자)
    from gw.modules.ifm.models import IfOutbox
    from gw.modules.nt import services as nt

    sa = make_user("sa1", ["SYSADMIN"])
    t0 = clock.now()
    clock.set_frozen(t0 - timedelta(hours=30))
    with db() as s:
        s.add(IfOutbox(direction=code("1515", "받음", session=s), if_no="IF-GW-01", if_key="D310", state=code("1514", "보류", session=s),
                       hold_reason="기준정보 대기 부서 D999", held_rows=1, try_count=0))
        s.add(IfOutbox(direction=code("1515", "받음", session=s), if_no="IF-GW-01", if_key="D311", state=code("1514", "보류", session=s),
                       hold_reason="새 보류", held_rows=1, try_count=0))
    clock.set_frozen(t0 - timedelta(hours=2))
    with db() as s:  # 두 번째 보류는 2시간 전에 생긴 것처럼
        s.scalars(select(IfOutbox).where(IfOutbox.if_key == "D311")).one().created_at = clock.now()
    clock.set_frozen(t0)
    # 이 시험은 IF-HOLD-AGED의 추출 처리만 본다. 03·02가 등록한 다른 일일 추출 처리(AP-HOLD-AGED 등)는 다른 시험이 남긴 훅·문서에 따라 오류를 낼 수 있어
    # 이 시험에서는 빼 둔다(`_clean_registries`가 시험이 끝나면 되돌린다)
    for key in [k for k in nt.EXTRACTORS if k not in ("IF-HOLD-AGED", "hold_aged_targets")]:
        del nt.EXTRACTORS[key]
    with db() as s:
        r = nt.run_extractors(s)
    assert r["errors"] == [] and r["put"] >= 1
    got = items("IF-HOLD-AGED")
    assert sa.user_seq in {i.recipient_user_seq for i in got} and any("D310" in i.card_json for i in got)
    assert not any("D311" in i.card_json for i in got)
