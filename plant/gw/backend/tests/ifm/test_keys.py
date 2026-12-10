"""01 7.14 인증키 관리: 발급·재발급·입력·폐기·만료·재확인, 키 이력, 저장 방식."""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from sqlalchemy import select, text

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Conflict, Forbidden, Invalid
from plant_common.integration.signing import derive_sign_key, key_hash
from plant_common.jobs import run_task_now

from gw.modules.ifm import keys
from gw.modules.ifm.models import IfAccount, IfKeyHistory
from gw.modules.sy.models import SyAccountChangeLog, SyMfaChallenge

from tests.ifhelp import ERP_KEY


def _acct(s, account_id="erp-to-gw") -> IfAccount:
    return s.scalars(select(IfAccount).where(IfAccount.account_id == account_id)).one()


def _hist(s, acct_seq):
    return [(code_name(h.op_kind), h.key_hint, h.op_by, h.reason, h.overlap_min)
            for h in s.scalars(select(IfKeyHistory).where(IfKeyHistory.acct_seq == acct_seq).order_by(IfKeyHistory.hist_seq))]


def test_seed_accounts_have_no_key(db):  # 3.7: 키는 설치 때 발급
    with db() as s:
        a, b = _acct(s), _acct(s, "gw-to-erp")
        assert (a.key_status, a.key_hash, a.sig_key_enc, a.key_hint) == ("없음", None, None, None)
        assert (b.key_status, b.key_enc) == ("없음", None)


def test_issue_stores_only_hash_hint_and_encrypted_sign_key(app, db):  # 7.14 발급(받음): 64자, 해시·끝 4자리·암호화한 서명 키(sig_key_enc), 원문 없음
    with db() as s:
        a = _acct(s)
        raw = keys.issue_key(s, a, by_user=None, reason="설치")
        seq = a.acct_seq
        assert re.fullmatch(r"[0-9a-f]{64}", raw)
        assert (a.key_status, a.key_hint, a.key_hash) == ("유효", raw[-4:], key_hash(raw))
        assert a.sig_key_enc and a.key_enc is None  # 받음은 sig_key_enc, key_enc는 보냄의 칸
        assert keys.sign_keys_for_verify(a) == [derive_sign_key(raw)]  # 서명 키 = HMAC-SHA256("IF-SIGN-v1", 인증키)
        assert a.sig_key_enc != derive_sign_key(raw) and raw.encode() not in a.sig_key_enc  # 암호화되어 있다
        assert a.issued_at and a.valid_to >= clock.today() + timedelta(days=364)
    # 원문은 DB 어디에도 없다(모든 테이블의 모든 칸을 훑는다)
    with db() as s:
        conn = s.connection()
        names = [r[0] for r in conn.execute(text("select name from sqlite_master where type='table'"))]
        for n in names:
            for row in conn.execute(text(f'select * from "{n}"')):
                assert all(raw not in str(v) for v in row), n
        assert _hist(s, seq) == [("발급", raw[-4:], None, "설치", None)]


def test_issue_twice_conflict_and_wrong_direction(app, db):  # 7.14: 발급은 받음 계정만, 키가 있으면 재발급
    with db() as s:
        a, send = _acct(s), _acct(s, "gw-to-erp")
        keys.issue_key(s, a, by_user=None, reason="설치")
        with pytest.raises(Conflict):
            keys.issue_key(s, a, by_user=None, reason="또")
        with pytest.raises(Conflict):
            keys.issue_key(s, send, by_user=None, reason="x")
        with pytest.raises(Conflict):
            keys.reissue_key(s, send, by_user=None, reason="x")
    with db() as s:
        b = _acct(s)
        keys.revoke_key(s, b, by_user=None, reason="폐기")
        with pytest.raises(Invalid):  # 사유는 필수
            keys.issue_key(s, b, by_user=None, reason="")


def test_reissue_overlap_rules(app, db):  # 7.14 재발급: 옛 키를 prev_*로, 겹침 0~60분, 0이면 바로 버림
    with db() as s:
        a = _acct(s)
        old = keys.issue_key(s, a, by_user=None, reason="설치")
        old_enc = a.sig_key_enc
        new = keys.reissue_key(s, a, by_user=None, reason="정기", overlap_min=15)
        assert new != old and a.key_status == "겹침" and a.prev_sig_key_enc == old_enc and a.prev_key_hash == key_hash(old)
        assert a.prev_valid_until == clock.now() + timedelta(minutes=15) and a.key_hash == key_hash(new)
        assert keys.sign_keys_for_verify(a) == [derive_sign_key(new), derive_sign_key(old)]
        with pytest.raises(Invalid):
            keys.reissue_key(s, a, by_user=None, reason="x", overlap_min=61)
        with pytest.raises(Invalid):
            keys.reissue_key(s, a, by_user=None, reason="x", overlap_min=-1)
        third = keys.reissue_key(s, a, by_user=None, reason="의심")  # 기본 10분
        assert a.prev_valid_until == clock.now() + timedelta(minutes=10)
        zero = keys.reissue_key(s, a, by_user=None, reason="유출 의심", overlap_min=0)
        assert (a.key_status, a.prev_sig_key_enc, a.prev_valid_until) == ("유효", None, None)
        assert keys.sign_keys_for_verify(a) == [derive_sign_key(zero)] and third != zero
        assert [h[0] for h in _hist(s, a.acct_seq)] == ["발급", "재발급", "재발급", "재발급"]
        assert [h[4] for h in _hist(s, a.acct_seq)] == [None, 15, 10, 0]


def test_overlap_max_follows_env(app, db):  # 3.4 if.key_overlap_max_min
    from gw.modules.sy.services import env_set

    with db() as s:
        env_set("if.key_overlap_max_min", "20")
        a = _acct(s)
        keys.issue_key(s, a, by_user=None, reason="x")
        with pytest.raises(Invalid):
            keys.reissue_key(s, a, by_user=None, reason="x", overlap_min=30)
        keys.reissue_key(s, a, by_user=None, reason="x", overlap_min=20)


def test_expired_overlap_ignored_even_before_check_job(app, db):  # 7.14: 겹침 시각이 지난 옛 키는 점검 작업 전에도 쓰이지 않는다
    t0 = clock.now()
    with clock.freeze(t0), db() as s:
        a = _acct(s)
        keys.issue_key(s, a, by_user=None, reason="x")
        keys.reissue_key(s, a, by_user=None, reason="x", overlap_min=5)
    with clock.freeze(t0 + timedelta(minutes=6)), db() as s:
        assert len(keys.sign_keys_for_verify(_acct(s))) == 1


def test_key_check_job_clears_old_key_after_overlap(app, db):  # 4.7·7.14 IF.KEY.CHECK: 겹침이 끝난 옛 키를 지우고 상태를 유효로
    t0 = clock.now()
    with clock.freeze(t0), db() as s:
        a = _acct(s)
        keys.issue_key(s, a, by_user=None, reason="x")
        keys.reissue_key(s, a, by_user=None, reason="x", overlap_min=5)
    with clock.freeze(t0 + timedelta(minutes=3)):
        run_task_now("IF.KEY.CHECK")
    with db() as s:
        assert _acct(s).key_status == "겹침"  # 아직
    with clock.freeze(t0 + timedelta(minutes=6)):
        run_seq = run_task_now("IF.KEY.CHECK")
    with db() as s:
        a = _acct(s)
        assert (a.key_status, a.prev_sig_key_enc, a.prev_key_hash, a.prev_valid_until) == ("유효", None, None, None)
        from gw.modules.sy.models import SyJobRun

        assert code_name(s.get(SyJobRun, run_seq).gw_result) == "성공" and "옛 키 무효 1" in s.get(SyJobRun, run_seq).gw_detail


def test_revoke_is_immediate(app, db):  # 7.14 폐기: 바로 무효. 해시·암호문·끝 4자리를 지우고 이력은 폐기 전 끝 4자리
    with db() as s:
        a = _acct(s)
        raw = keys.issue_key(s, a, by_user=None, reason="x")
        keys.revoke_key(s, a, by_user=None, reason="유출")
        assert (a.key_status, a.key_hash, a.sig_key_enc, a.key_hint) == ("폐기", None, None, None)
        assert keys.unusable_reason(a) and "폐기" in keys.unusable_reason(a)
        assert _hist(s, a.acct_seq)[-1] == ("폐기", raw[-4:], None, "유출", None)
        with pytest.raises(Conflict):
            keys.revoke_key(s, a, by_user=None, reason="또")
        again = keys.issue_key(s, a, by_user=None, reason="다시")  # 폐기 뒤 다시 발급할 수 있다
        assert a.key_status == "유효" and again != raw


def test_expiry_by_key_check_job(app, db):  # 7.14 유효기간: 지나면 만료(폐기와 같다). 이력의 한 사람은 SYSTEM 계정
    with db() as s:
        a = _acct(s)
        keys.issue_key(s, a, by_user=None, reason="x")
        a.valid_to = clock.today() - timedelta(days=1)
        seq = a.acct_seq
    run_task_now("IF.KEY.CHECK")
    with db() as s:
        a = _acct(s)
        assert (a.key_status, a.sig_key_enc, a.key_hint) == ("만료", None, None)
        last = _hist(s, seq)[-1]
        assert last[0] == "만료" and last[2] is not None and "유효종료일" in last[3]
        from gw.modules.sy.models import SyUser

        assert s.get(SyUser, last[2]).user_id == "SYSTEM"


def test_expire_warning_within_days(app, db, notified):  # 7.14·4.7: 유효종료일이 if.key_expire_warn_days(30일) 안이면 IF-KEY-EXPIRE 자리
    with db() as s:
        a = _acct(s)
        keys.issue_key(s, a, by_user=None, reason="x")
        a.valid_to = clock.today() + timedelta(days=30)
        b = _acct(s, "gw-to-erp")
        keys.input_key(s, b, ERP_KEY, by_user=None, reason="x")
        b.valid_to = clock.today() + timedelta(days=31)
    run_seq = run_task_now("IF.KEY.CHECK")
    warned = [c for rule, c in notified if rule == "IF-KEY-EXPIRE"]
    assert [w["account_id"] for w in warned] == ["erp-to-gw"] and warned[0]["days_left"] == 30
    with db() as s:
        from gw.modules.sy.models import SyJobRun

        assert s.get(SyJobRun, run_seq).warn_count == 1


def test_input_key_for_sending_account(app, db):  # 7.14 입력(보냄): 해시·서명 키(key_enc)·끝 4자리, 원문 없음, 같은 키는 바꾸지 않음
    with db() as s:
        b = _acct(s, "gw-to-erp")
        assert keys.input_key(s, b, ERP_KEY, by_user=None, reason="설치") is True
        assert (b.key_status, b.key_hint, b.key_hash) == ("유효", ERP_KEY[-4:], key_hash(ERP_KEY))
        assert b.key_enc and b.sig_key_enc is None and keys.sign_key_for_send(b) == derive_sign_key(ERP_KEY)
        assert keys.input_key(s, b, ERP_KEY, by_user=None, reason="다시") is False  # 같은 키(해시 대조)
        assert len(_hist(s, b.acct_seq)) == 1
        assert keys.input_key(s, b, ERP_KEY + "2", by_user=None, reason="교체") is True and len(_hist(s, b.acct_seq)) == 2
        with pytest.raises(Invalid):
            keys.input_key(s, b, "short", by_user=None, reason="x")
        with pytest.raises(Conflict):
            keys.input_key(s, _acct(s), ERP_KEY, by_user=None, reason="x")  # 받음 계정에는 입력하지 않는다


def test_account_change_log_records_key_ops_without_key(app, db):  # 7.14 조작 통제: 계정 변경 기록에도 남고 키는 없다
    with db() as s:
        a = _acct(s)
        raw = keys.issue_key(s, a, by_user=None, reason="설치")
        keys.reissue_key(s, a, by_user=None, reason="정기", overlap_min=5)
        logs = s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_kind == "연동계정")).all()
        assert len(logs) == 2 and '"work": "연동키발급"' in logs[0].detail and "연동키재발급" in logs[1].detail
        assert all(raw not in lg.detail for lg in logs) and all(lg.target_seq == a.acct_seq for lg in logs)


def test_security_audit_notification_slot(app, db, notified):  # 7.14: SY-AUTH-ADMIN으로 보안감사에 알림
    with db() as s:
        keys.issue_key(s, _acct(s), by_user=None, reason="설치")
    hits = [c for rule, c in notified if rule == "SY-AUTH-ADMIN"]
    assert hits and hits[0]["op"] == "연동키발급" and "key" not in " ".join(hits[0]).replace("key_hint", "")


# ---------------------------------------------------------------- 재확인(2단계 인증)


def test_reconfirm_flow(make_user, db, mails, app):  # 7.14 조작 통제: 조작 직전 2단계 인증 재확인(purpose=재확인)
    from plant_common.web import Principal

    u = make_user("keyadm", ["SYSADMIN"])
    p = Principal(user_seq=u.user_seq, user_id="keyadm")
    with db() as s:
        sent_to = keys.reconfirm_send(s, p)
        assert "***" in sent_to
    code_ = re.search(r"인증번호: (\d+)", mails("keyadm@example.local")[-1].body).group(1)
    with db() as s:
        ch = s.scalars(select(SyMfaChallenge).where(SyMfaChallenge.purpose == "재확인")).one()
        assert ch.code_hash != code_ and ch.used_at is None
        keys.reconfirm_verify(s, p, code_)  # 맞으면 쓴 것으로 한다
    with db() as s:
        with pytest.raises(Forbidden):
            keys.reconfirm_verify(s, p, code_)  # 한 번만


def test_reconfirm_wrong_code_counts_and_locks(make_user, db, mails):
    from plant_common.web import Principal

    u = make_user("keyadm2", ["SYSADMIN"])
    p = Principal(user_seq=u.user_seq, user_id="keyadm2")
    with db() as s:
        keys.reconfirm_send(s, p)
    good = re.search(r"인증번호: (\d+)", mails("keyadm2@example.local")[-1].body).group(1)
    bad = "000000" if good != "000000" else "111111"
    for _ in range(5):  # 틀린 횟수는 요청이 롤백돼도 남는다(mfa_fail_limit 5)
        with pytest.raises(Forbidden):
            with db() as s:
                keys.reconfirm_verify(s, p, bad)
    with pytest.raises(Forbidden):
        with db() as s:
            keys.reconfirm_verify(s, p, good)  # 5회를 틀리면 그 번호는 무효


def test_reconfirm_expires_and_needs_sending(make_user, db, mails):
    from plant_common.web import Principal

    u = make_user("keyadm3", ["SYSADMIN"])
    p = Principal(user_seq=u.user_seq, user_id="keyadm3")
    with db() as s:
        with pytest.raises(Forbidden):
            keys.reconfirm_verify(s, p, "123456")  # 받지 않았다
        keys.reconfirm_send(s, p)
    good = re.search(r"인증번호: (\d+)", mails("keyadm3@example.local")[-1].body).group(1)
    with clock.freeze(clock.now() + timedelta(minutes=6)), db() as s:
        with pytest.raises(Forbidden):
            keys.reconfirm_verify(s, p, good)  # 5분이 지났다


def test_reconfirm_new_code_voids_old(make_user, db, mails):
    from plant_common.web import Principal

    u = make_user("keyadm4", ["SYSADMIN"])
    p = Principal(user_seq=u.user_seq, user_id="keyadm4")
    with db() as s:
        keys.reconfirm_send(s, p)
    first = re.search(r"인증번호: (\d+)", mails("keyadm4@example.local")[-1].body).group(1)
    with db() as s:
        keys.reconfirm_send(s, p)
    second = re.search(r"인증번호: (\d+)", mails("keyadm4@example.local")[-1].body).group(1)
    if first != second:
        with pytest.raises(Forbidden):
            with db() as s:
                keys.reconfirm_verify(s, p, first)
    with db() as s:
        keys.reconfirm_verify(s, p, second)


def test_reconfirm_needs_mail_address(db):  # 메일 주소가 없는 계정(설치 관리자 gwadmin)은 인증번호를 받을 수 없다
    from plant_common.web import Principal
    from gw.modules.sy.models import SyUser

    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "gwadmin")).one()
        with pytest.raises(Conflict):
            keys.reconfirm_send(s, Principal(user_seq=u.user_seq, user_id="gwadmin"))
