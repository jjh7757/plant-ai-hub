"""알림 엔진 — MES 01 7.12절(넣기·메일·일일·합치기·가림·작업반 알림), 7.15절(비밀 값), 9.5절 `nt_put`·`@nt_extractor`·`nt_crew_unread`."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Invalid, NotFound

from mes import core
from mes.modules.md.models import MdCrew
from mes.modules.nt import services as nt
from mes.modules.nt.models import NtItem, NtMail, NtRule, NtUserPref
from mes.modules.nt.seed.s170_rules import RULES
from mes.modules.sy.job_services import JOBS
from mes.modules.sy.models import SyDocViewLog, SyEnv, SyPopTerminal, SyUser

DAY = date(2027, 1, 18)
SECRET = "Tmp!Pw-9x8y7z"


def nm(db, cd):
    with db() as s:
        return code_name(cd, session=s)


def put(db, cd, recips, params=None, dedup="k1", target=None, **kw):
    with db() as s:
        return nt.nt_put(cd, recips, target or {}, params if params is not None else {"n": 1, "who": "가"}, dedup,
                         session=s, **kw)


def _row(o):
    return SimpleNamespace(**{c.name: getattr(o, c.name) for c in type(o).__table__.columns})


def items(db, cd):
    with db() as s:
        seq = s.scalars(select(NtRule.rule_seq).where(NtRule.rule_cd == cd)).one()
        return [_row(i) for i in s.scalars(select(NtItem).where(NtItem.rule_seq == seq).order_by(NtItem.item_seq))]


def mails(db):
    with db() as s:
        return [_row(m) for m in s.scalars(select(NtMail).order_by(NtMail.mail_seq))]


def deliver(db, **kw):
    with db() as s:
        return nt.deliver_mails(session=s, **kw)


def crew_seq_of(db, cd="WC150-A"):
    with db() as s:
        return s.scalars(select(MdCrew).where(MdCrew.crew_cd == cd)).one().crew_seq


@pytest.fixture()
def people(make_user, give_email):
    a = make_user("nta", ["PRODCTL"])
    b = make_user("ntb", ["PRODCTL"])
    give_email(a.worker_seq, "a@test.local")
    give_email(b.worker_seq, "b@test.local")
    return a, b


# ---------------------------------------------------------------- seed (7.12절 "01이 seed하는 규칙")


def test_seed_rules_cover_the_table(db):  # 7.12 01이 seed하는 규칙 열네 개
    assert len(RULES) == 14
    with db() as s:
        got = {r.rule_cd: r for r in s.scalars(select(NtRule).where(NtRule.owner_doc == "01"))}
        for cd in ("SY-ACCOUNT-NEW", "SY-PW-RESET", "SY-ACCOUNT-LOCKED", "SY-PIN-LOCKED", "SY-TERM-UNKNOWN",
                   "SY-TERM-EXPIRE", "SY-AUTH-ADMIN", "SY-DOC-REV", "SY-DOC-DENIED", "SY-MAIL-FAIL", "IF-FAILED",
                   "IF-HOLD-AGED", "IF-MD-MISSING", "IF-MD-WARN"):
            assert cd in got, cd
        r = got["SY-AUTH-ADMIN"]
        assert code_name(r.timing, session=s) == "즉시" and code_name(r.importance, session=s) == "높음"
        assert code_name(r.mail_group, session=s) == "단독" and r.mail_yn and r.screen_yn and r.mandatory_yn
        assert not r.optout_yn  # 필수는 끌 수 없다
        assert code_name(got["SY-TERM-EXPIRE"].timing, session=s) == "일일" and got["SY-TERM-EXPIRE"].extractor
        assert code_name(got["IF-MD-MISSING"].mail_group, session=s) == "일일 알림 메일"
        assert got["SY-PIN-LOCKED"].pop_yn and not got["SY-PIN-LOCKED"].mail_yn
        assert got["SY-ACCOUNT-NEW"].mail_yn and not got["SY-ACCOUNT-NEW"].screen_yn
        assert got["SY-MAIL-FAIL"].recipient_desc == "SYSADMIN"


def test_add_nt_rule_is_repeatable_and_keeps_admin_edits(db, rule):  # 12 seed 도우미의 다시 부르기
    rule("TST-R", importance="높음")
    with db() as s:
        r = s.scalars(select(NtRule).where(NtRule.rule_cd == "TST-R")).one()
        r.use_yn = False
        r.line_tpl = "고친 틀 {n}"
    rule("TST-R", rule_name="새 이름", importance="보통")
    with db() as s:
        r = s.scalars(select(NtRule).where(NtRule.rule_cd == "TST-R")).one()
        assert r.rule_name == "새 이름"  # 구조는 이 호출의 값
        assert not r.use_yn and r.line_tpl == "고친 틀 {n}" and code_name(r.importance, session=s) == "높음"  # 사람이 고친 값은 그대로
        assert s.scalar(select(func.count()).select_from(NtRule).where(NtRule.rule_cd == "TST-R")) == 1


def test_core_exports():  # 9.5 mes.core가 세 처리를 내보낸다
    assert core.nt_put is nt.nt_put and core.nt_extractor is nt.nt_extractor and core.nt_crew_unread is nt.nt_crew_unread


# ---------------------------------------------------------------- 넣기 (7.12절 "넣기")


def test_put_user_and_crew_recipients(db, rule, people):  # 7.12 넣기 2번: 수신자는 사용자 또는 작업반
    a, _ = people
    rule("TST-P", pop_yn=True)
    crew = crew_seq_of(db)
    ids = put(db, "TST-P", [("U", a.user_seq), ("C", crew)],
              target={"plant_seq": 1, "ref_table": "wo_order", "ref_seq": 7})
    assert len(ids) == 2
    u, c = items(db, "TST-P")
    assert nm(db, u.recipient_kind) == "사용자" and u.recipient_user_seq == a.user_seq and u.recipient_crew_seq is None
    assert nm(db, c.recipient_kind) == "작업반" and c.recipient_crew_seq == crew and c.recipient_user_seq is None
    assert u.message == "1번 알림 가" and u.link_url == "#/s/01-23?n=1" and (u.ref_table, u.ref_seq) == ("wo_order", 7)
    assert nm(db, c.mail_status) == "메일없음"  # 작업반 알림은 메일이 없다
    assert nm(db, u.sec_grade) == "사내"  # 등급을 안 주면 사내
    assert u.base_date == clock.today() and u.created_src


def test_put_crew_needs_active_crew_and_pop_rule(db, rule, people):  # 7.12 넣기 2번: 사용 중인 작업반만
    rule("TST-NOPOP", pop_yn=False)
    rule("TST-POP", pop_yn=True)
    crew = crew_seq_of(db)
    assert put(db, "TST-NOPOP", [("C", crew)]) == []  # POP 띠를 안 쓰는 규칙
    assert put(db, "TST-POP", [("C", 999999)]) == []  # 없는 작업반
    with db() as s:
        s.get(MdCrew, crew).use_yn = False
    assert put(db, "TST-POP", [("C", crew)]) == []  # 사용 안 하는 작업반
    with pytest.raises(Invalid):
        put(db, "TST-POP", [("X", 1)])


def test_put_dedup(db, rule, people):  # 7.12 넣기 3번: (규칙, 수신자, dedup_key, 기준일)이 같으면 한 건
    a, b = people
    rule("TST-D")
    assert len(put(db, "TST-D", [("U", a.user_seq)], dedup="x1")) == 1
    assert put(db, "TST-D", [("U", a.user_seq)], dedup="x1") == []
    assert len(items(db, "TST-D")) == 1
    assert len(put(db, "TST-D", [("U", a.user_seq), ("U", b.user_seq)], dedup="x1")) == 1  # 다른 수신자는 새로
    assert len(put(db, "TST-D", [("U", a.user_seq)], dedup="x2")) == 1  # 다른 키
    assert len(put(db, "TST-D", [("U", a.user_seq)], dedup="x1", base_date=DAY)) == 1  # 다른 기준일
    assert len(items(db, "TST-D")) == 4


def test_put_disabled_rule_and_unknown_rule(db, rule, people):  # 7.12 넣기 1번: 꺼진 규칙은 아무것도 안 한다
    a, _ = people
    rule("TST-OFF", use_yn=False)
    assert put(db, "TST-OFF", [("U", a.user_seq)]) == [] and items(db, "TST-OFF") == []
    with pytest.raises(LookupError):
        put(db, "TST-NOPE", [("U", a.user_seq)])


def test_put_importance_default_and_override(db, rule, people):  # 7.12 중요도: 규칙 기본값, 넣을 때 바꿀 수 있다
    a, _ = people
    rule("TST-I", importance="높음")
    put(db, "TST-I", [("U", a.user_seq)], dedup="d")
    put(db, "TST-I", [("U", a.user_seq)], dedup="e", importance="긴급")
    d, e = items(db, "TST-I")
    assert nm(db, d.importance) == "높음" and nm(db, e.importance) == "긴급"


def test_put_skips_user_who_cannot_login(db, rule, make_user, people):  # 7.12 넣기 2번: 로그인 불가 계정은 건너뜀
    a, _ = people
    c = make_user("ntlocked", status="잠김")
    rule("TST-L", mail_yn=True)
    put(db, "TST-L", [("U", c.user_seq), ("U", a.user_seq)])
    got = {i.recipient_user_seq: nm(db, i.mail_status) for i in items(db, "TST-L")}
    assert got[c.user_seq] == "건너뜀" and got[a.user_seq] == "대기"
    assert put(db, "TST-L", [("U", 987654)], dedup="z") == []  # 없는 계정은 넣지 않는다


def test_put_user_pref_follows_optout(db, rule, people):  # 7.12 넣기 2번: 수신 설정이 있으면 따른다(필수 규칙은 못 끈다)
    a, b = people
    seq = rule("TST-O", mail_yn=True, optout_yn=True)
    mand = rule("TST-M", mail_yn=True, mandatory_yn=True)
    with db() as s:
        for r in (seq, mand):
            s.add(NtUserPref(user_seq=a.user_seq, rule_seq=r, mail_yn=False, screen_yn=False))
    put(db, "TST-O", [("U", a.user_seq)])
    put(db, "TST-M", [("U", a.user_seq)])
    assert nm(db, items(db, "TST-O")[0].mail_status) == "건너뜀"
    assert nm(db, items(db, "TST-M")[0].mail_status) == "대기"  # 필수: 설정을 무시
    with db() as s:  # 화면 알림도 끈 규칙은 알림함에 안 보인다
        assert [r["rule_cd"] for r in nt.nt_user_list(a.user_seq, session=s)] == ["TST-M"]


def test_put_message_masks_secret_params(db, rule, people):  # 7.15 비밀 값은 기록에 없다
    a, _ = people
    rule("TST-S", mail_yn=True, line_tpl="계정 {user_id} 임시 비밀번호 {temp_password}",
         param_desc="{user_id}, {temp_password}", link_tpl="#/s/x?p={temp_password}&u={user_id}")
    put(db, "TST-S", [("U", a.user_seq)], params={"user_id": "u1", "temp_password": "Zq9!hunter2"})
    [i] = items(db, "TST-S")
    assert "Zq9!hunter2" not in i.message and "(가림)" in i.message and "u1" in i.message
    assert "Zq9" not in i.link_url and "u=u1" in i.link_url  # 링크에도 비밀 값이 안 들어간다


# ---------------------------------------------------------------- 메일 (7.12절 "메일")


def test_mail_status_when_smtp_disabled_is_record_only(db, rule, people, mailer):  # 7.12 메일: 꺼져 있으면 기록만
    a, _ = people
    rule("TST-ML", mail_yn=True)
    put(db, "TST-ML", [("U", a.user_seq)])
    [m] = mails(db)
    assert nm(db, m.status) == "대기" and m.to_addr == "a@test.local" and m.item_count == 1
    assert m.subject == "[시험] 1" and "1번 알림 가" in m.body_html
    assert deliver(db) == {"발송": 0, "기록만": 1, "실패": 0, "대기": 0}
    [m] = mails(db)
    assert nm(db, m.status) == "기록만" and m.sent_at is None
    assert nm(db, items(db, "TST-ML")[0].mail_status) == "기록만"
    assert mailer.sent == []  # 시연 환경: 보내지 않고 남기기만


def test_mail_sent_when_smtp_enabled(db, rule, people, mailer, smtp):  # 7.12 메일: 켜져 있으면 보낸다
    a, _ = people
    smtp(True)
    rule("TST-MS", mail_yn=True)
    put(db, "TST-MS", [("U", a.user_seq)])
    assert deliver(db)["발송"] == 1
    [m] = mails(db)
    assert nm(db, m.status) == "발송" and m.sent_at is not None and m.try_count == 0
    [sent] = mailer.sent
    assert sent.to == "a@test.local" and sent.subject == "[시험] 1" and "1번 알림 가" in sent.body
    assert nm(db, items(db, "TST-MS")[0].mail_status) == "발송"


def test_mail_none_when_no_address_or_rule_without_mail(db, rule, make_user, people):  # 1525 메일없음
    a, _ = people
    no_addr = make_user("ntnoaddr")  # 이메일 없음
    rule("TST-N1", mail_yn=True)
    rule("TST-N2", mail_yn=False)
    put(db, "TST-N1", [("U", no_addr.user_seq)])
    put(db, "TST-N2", [("U", a.user_seq)])
    assert nm(db, items(db, "TST-N1")[0].mail_status) == "메일없음"
    assert nm(db, items(db, "TST-N2")[0].mail_status) == "메일없음"
    assert mails(db) == []


class Boom:
    def send(self, mail):
        raise RuntimeError("smtp down")


def test_mail_retry_then_fail_notifies_sysadmin(db, rule, people, mailer, smtp, make_user):  # 7.12 메일: 5·10·20분 뒤 재시도, 그래도 실패면 실패 + SY-MAIL-FAIL
    a, _ = people
    adm = make_user("ntadm", ["SYSADMIN"])
    nt.set_sender(Boom())
    smtp(True)
    rule("TST-F", mail_yn=True)
    t0 = datetime(2027, 1, 18, 9, 0, 0)
    with clock.freeze(t0):
        put(db, "TST-F", [("U", a.user_seq)])
        assert deliver(db)["대기"] == 1
    [m] = mails(db)
    assert m.try_count == 1 and m.next_try_at == t0 + timedelta(minutes=5) and nm(db, m.status) == "대기"
    with clock.freeze(t0 + timedelta(minutes=4)):
        assert deliver(db) == {"발송": 0, "기록만": 0, "실패": 0, "대기": 0}  # 아직 때가 아니다
    for k, wait in ((2, 10), (3, 20)):
        now = mails(db)[0].next_try_at
        with clock.freeze(now):
            assert deliver(db)["대기"] == 1
        assert mails(db)[0].try_count == k and mails(db)[0].next_try_at == now + timedelta(minutes=wait)
    with clock.freeze(mails(db)[0].next_try_at):
        assert deliver(db)["실패"] == 1
    m = mails(db)[0]
    assert nm(db, m.status) == "실패" and m.try_count == 4 and "smtp down" in m.last_error
    assert nm(db, items(db, "TST-F")[0].mail_status) == "실패"
    [alert] = [i for i in items(db, "SY-MAIL-FAIL") if i.recipient_user_seq == adm.user_seq]
    assert alert.recipient_user_seq == adm.user_seq and "a@test.local" in alert.message


def test_mail_masks_controlled_grade_and_external_recipient(db, rule, make_user, give_email, mailer):  # 7.12 가림
    ins = make_user("ntins")
    ext = make_user("ntext", ext=True)
    for u in (ins, ext):
        give_email(u.worker_seq, f"{u.user_id}@test.local")
    rule("TST-G", mail_yn=True)
    for key, grade in (("c", "통제기술"), ("d", "대외비"), ("s", "사내")):
        put(db, "TST-G", [("U", ins.user_seq), ("U", ext.user_seq)], dedup=key, target={"sec_grade": grade})
    by = {}
    for m in mails(db):
        by.setdefault(m.recipient_user_seq, []).append(m)
    ins_c, ins_d, ins_s = by[ins.user_seq]
    ext_c, ext_d, ext_s = by[ext.user_seq]
    assert "보안 등급 알림 1건 — 시스템에서 확인하세요" in ins_c.body_html and "1번 알림" not in ins_c.body_html  # 통제기술은 모두 가림
    assert "1번 알림" in ins_d.body_html  # 내부직원은 대외비를 본다
    assert "보안 등급 알림 1건" in ext_d.body_html and "1번 알림" not in ext_d.body_html  # 외부직원은 대외비부터 가림
    assert "1번 알림" in ext_s.body_html and "#/s/01-23" in ins_c.body_html  # 사내는 보이고, 가린 쪽은 알림함 링크 하나
    assert "[시험]" not in ins_c.subject and "보안 등급" in ins_c.subject  # 제목에도 대상이 드러나지 않는다


def test_mail_html_escapes_values(db, rule, people):  # 7.12 메일 본문: 값을 그대로 HTML에 넣지 않는다
    a, _ = people
    rule("TST-X", mail_yn=True)
    put(db, "TST-X", [("U", a.user_seq)], params={"n": "<script>x</script>", "who": "&"})
    assert "<script>" not in mails(db)[0].body_html and "&lt;script&gt;" in mails(db)[0].body_html


def test_mail_link_uses_base_url(db, rule, people):  # 7.12 링크: sy.base_url + link_url
    a, _ = people
    with db() as s:
        s.scalars(select(SyEnv).where(SyEnv.env_key == "sy.base_url")).one().env_value = "https://mes.test"
    rule("TST-U", mail_yn=True)
    put(db, "TST-U", [("U", a.user_seq)])
    assert 'href="https://mes.test/#/s/01-23?n=1"' in mails(db)[0].body_html


# ---------------------------------------------------------------- 비밀 값 (7.12절 SY-ACCOUNT-NEW, 7.15절)


def _all_nt_text(db):
    with db() as s:
        parts = []
        for model in (NtItem, NtMail):
            for row in s.scalars(select(model)):
                parts.append(" ".join(str(getattr(row, c.name)) for c in model.__table__.columns))
        return "\n".join(parts)


def test_temp_password_only_in_sent_mail(db, make_user, give_email, mailer, smtp):  # 7.12·7.15 임시 비밀번호는 메일에만
    u = make_user("ntnew")
    give_email(u.worker_seq, "new@test.local")
    smtp(True)
    with db() as s:
        nt.nt_put("SY-ACCOUNT-NEW", [("U", u.user_seq)], {}, {"user_id": "ntnew", "temp_password": SECRET},
                  "SY-ACCOUNT-NEW:1", session=s)
    [sent] = mailer.sent
    assert SECRET in sent.body and sent.to == "new@test.local"  # 받는 사람에게는 실제 값
    assert SECRET not in _all_nt_text(db)  # 저장된 문구·본문·기록 어디에도 없다
    [i] = items(db, "SY-ACCOUNT-NEW")
    assert "(가림)" in i.message and nm(db, i.mail_status) == "발송"
    [m] = mails(db)
    assert "(가림)" in m.body_html and nm(db, m.status) == "발송"


def test_temp_password_not_stored_when_smtp_off_or_failing(db, make_user, give_email, mailer, smtp):  # 7.15 기록만·실패에도 값이 없다
    u = make_user("ntnew2")
    give_email(u.worker_seq, "new2@test.local")
    with db() as s:  # SMTP 꺼짐: 기록만, 값은 어디에도 남지 않는다
        nt.nt_put("SY-PW-RESET", [("U", u.user_seq)], {}, {"user_id": "ntnew2", "temp_password": SECRET}, "r1", session=s)
    assert mailer.sent == [] and nm(db, mails(db)[0].status) == "기록만" and SECRET not in _all_nt_text(db)
    nt.set_sender(Boom())
    smtp(True)
    with db() as s:
        nt.nt_put("SY-PW-RESET", [("U", u.user_seq)], {}, {"user_id": "ntnew2", "temp_password": SECRET}, "r2", session=s)
    last = mails(db)[-1]
    assert nm(db, last.status) == "실패" and last.try_count == 1  # 본문을 저장하지 않으므로 다시 보내지 않는다
    assert SECRET not in _all_nt_text(db)


def test_secret_param_names():  # 7.15 담지 않는 것: 비밀번호·PIN·인증키·토큰
    got = nt.secret_param_names({"temp_password": 1, "pin": 2, "new_pin": 3, "auth_key": 4, "api_token": 5, "if_key": 6,
                                 "user_id": 7, "pinned": 8, "dedup_key": 9})
    assert got == {"temp_password", "pin", "new_pin", "auth_key", "api_token"}


# ---------------------------------------------------------------- 합치기 (7.12절 "합치기")


def test_merge_key_counts_once_and_mail_line_merged(db, rule, people):  # 7.12 합치기, 5.23 같은 합치기 키는 하나로 센다
    a, _ = people
    rule("TST-MG1", mail_yn=True, mail_group="일일 알림 메일", importance="보통", line_tpl="재작업 {n}", sort_no=10)
    rule("TST-MG2", mail_yn=True, mail_group="일일 알림 메일", importance="높음", line_tpl="부적합 {n}", sort_no=20)
    put(db, "TST-MG1", [("U", a.user_seq)], dedup="m1", merge_key="NCR:NCR-2027-0031")
    put(db, "TST-MG2", [("U", a.user_seq)], dedup="m2", merge_key="NCR:NCR-2027-0031")
    put(db, "TST-MG2", [("U", a.user_seq)], dedup="m3", merge_key="NCR:NCR-2027-0099")
    with db() as s:
        assert nt.nt_unread_count(a.user_seq, session=s) == 2  # 합친 키는 하나
        assert len(nt.nt_user_list(a.user_seq, session=s)) == 3
        assert nt.compose_daily_mails(clock.today(), session=s) == 1
    [m] = mails(db)
    assert m.item_count == 3 and m.body_html.count("<li>") == 2  # 세 건이 두 줄
    assert "재작업 1 / 부적합 1" in m.body_html or "부적합 1 / 재작업 1" in m.body_html
    with db() as s:  # 한 줄을 읽으면 같은 키가 함께 읽힌다
        merged = [r for r in nt.nt_user_list(a.user_seq, session=s) if r["merge_key"] == "NCR:NCR-2027-0031"]
        assert len(merged) == 2
        assert nt.nt_mark_read(a.user_seq, [merged[0]["item_seq"]], session=s) == 2
        assert nt.nt_unread_count(a.user_seq, session=s) == 1


# ---------------------------------------------------------------- 일일 (7.12절 "일일 메일", 4.8절)


def test_daily_runs_extractors_and_bundles_one_mail_per_person(db, rule, people, mailer, smtp):  # 7.12 일일 메일: 수신자마다 한 통
    a, b = people
    smtp(True)
    rule("TST-DA", timing="일일", mail_yn=True, mail_group="일일 알림 메일", importance="높음", sort_no=5)
    rule("TST-DB", timing="일일", mail_yn=True, mail_group="일일 알림 메일", importance="긴급", sort_no=9)
    calls = []

    @nt.nt_extractor("TST-DA")
    def _da(base):
        calls.append(("A", base))
        return [([("U", a.user_seq), ("U", b.user_seq)], {}, {"n": 1, "who": "A"}, "d1", None, None)]

    @nt.nt_extractor("TST-DB")
    def _dbx(base):
        calls.append(("B", base))
        return [([("U", a.user_seq)], {}, {"n": 2, "who": "B"}, "d2", None, None),
                ([("U", a.user_seq)], {}, {"n": 3, "who": "B"}, "d3", "보통", "K:1")]

    try:
        with db() as s:
            r = nt.nt_daily(DAY, session=s)
        assert {("A", DAY), ("B", DAY)} <= set(calls) and r.errors == 0 and r.items == 4
        ms = {m.recipient_user_seq: m for m in mails(db)}
        assert len(ms) == 2 and ms[a.user_seq].item_count == 3 and ms[b.user_seq].item_count == 1
        body = ms[a.user_seq].body_html
        assert body.index("[긴급]") < body.index("[높음]") < body.index("[보통]")  # 절은 중요도 순
        assert ms[a.user_seq].subject == "[MES] 일일 알림 2027-01-18 — 3건" and "[바로가기]" in body
        assert {m.to for m in mailer.sent} == {"a@test.local", "b@test.local"}
        assert all(nm(db, i.mail_status) == "발송" for i in items(db, "TST-DA"))
        assert items(db, "TST-DA")[0].base_date == DAY and items(db, "TST-DA")[0].created_src == "NT.DAILY:TST-DA"
        with db() as s:  # 다시 돌려도 중복이 없다
            r2 = nt.nt_daily(DAY, session=s)
        assert r2.items == 0 and r2.mails == 0 and len(mails(db)) == 2
    finally:
        nt.EXTRACTORS.pop("TST-DA", None)
        nt.EXTRACTORS.pop("TST-DB", None)


def test_daily_one_failing_extractor_does_not_stop_others(db, rule, people):  # 7.12 NT.DAILY: 규칙 하나의 실패가 다른 규칙을 막지 않는다
    a, _ = people
    rule("TST-OK", timing="일일", sort_no=2)
    rule("TST-BAD", timing="일일", sort_no=1)
    rule("TST-OFFD", timing="일일", use_yn=False)

    @nt.nt_extractor("TST-BAD")
    def _bad(base):
        raise RuntimeError("원천 읽기 실패")

    @nt.nt_extractor("TST-OK")
    def _ok(base):
        return [([("U", a.user_seq)], {}, {"n": 1, "who": "z"}, "k", None, None)]

    @nt.nt_extractor("TST-OFFD")
    def _off(base):
        raise AssertionError("꺼진 규칙의 추출 처리는 부르지 않는다")

    try:
        with db() as s:
            r = nt.nt_daily(DAY, session=s)
        assert r.errors == 1 and r.items == 1 and "TST-BAD" in r.details[0] and "원천 읽기 실패" in r.details[0]
        assert len(items(db, "TST-OK")) == 1
    finally:
        for k in ("TST-OK", "TST-BAD", "TST-OFFD"):
            nt.EXTRACTORS.pop(k, None)


def test_daily_duplicate_extractor_registration_is_rejected():  # 9.5 @nt_extractor: 규칙 하나에 처리 하나
    @nt.nt_extractor("TST-ONE")
    def _a(base):
        return []

    try:
        with pytest.raises(ValueError):
            @nt.nt_extractor("TST-ONE")
            def _b(base):
                return []
    finally:
        nt.EXTRACTORS.pop("TST-ONE", None)


def test_jobs_registered(app):  # 4.8 NT.DAILY, NT.MAIL.SEND (모듈의 jobs/ 폴더를 앱이 불러와 등록한다)
    assert "NT.DAILY" in JOBS and "NT.MAIL.SEND" in JOBS


def test_job_nt_daily_runs_through_runner(db, rule, people):  # 4.8 NT.DAILY를 예약 실행기로
    from mes.modules.sy.job_services import run_task_now
    from mes.modules.sy.models import SyJobRun

    run_seq = run_task_now("NT.DAILY", manual_by=None, now=datetime(2027, 1, 18, 6, 30, 5))
    with db() as s:
        r = s.get(SyJobRun, run_seq)
        assert code_name(r.mes_result, session=s) in ("성공", "경고") and r.base_date == DAY


# ---------------------------------------------------------------- 01의 일일 추출 (7.12절 규칙 표 ◎)


def test_extractor_doc_denied(db, make_user, make_worker):  # 7.12 SY-DOC-DENIED: 전날 거부 건수를 AUDIT에게
    aud = make_user("ntaud", ["AUDIT"])
    w = make_worker("TDENY1")
    with db() as s:
        for hh in (9, 15):
            s.add(SyDocViewLog(viewed_at=datetime(2027, 1, 17, hh), channel=code("1514", "POP", session=s), worker_seq=w,
                               doc_table="x", attach_group_seq=1, serl=1, sec_grade=code("1511", "대외비", session=s),
                               result=code("1513", "거부", session=s), client_ip="1.1.1.1"))
        s.add(SyDocViewLog(viewed_at=datetime(2027, 1, 17, 10), channel=code("1514", "POP", session=s), worker_seq=w,
                           doc_table="x", attach_group_seq=1, serl=2, sec_grade=code("1511", "사내", session=s),
                           result=code("1513", "보기", session=s), client_ip="1.1.1.1"))
        nt.nt_daily(DAY, session=s)
    [i] = [x for x in items(db, "SY-DOC-DENIED") if x.recipient_user_seq == aud.user_seq]
    assert "2건" in i.message and "2027-01-17" in i.message
    with db() as s:  # 거부가 없는 날은 알리지 않는다
        nt.nt_daily(DAY + timedelta(days=5), session=s)
    assert len([x for x in items(db, "SY-DOC-DENIED") if x.recipient_user_seq == aud.user_seq]) == 1


def test_extractor_hold_aged(db, make_user):  # 7.12 IF-HOLD-AGED: 하루 넘은 보류 수신
    from mes.modules.ifm.models import IfOutbox

    adm = make_user("ntadm2", ["SYSADMIN"])
    with clock.freeze(datetime(2027, 1, 18, 6, 30)):
        with db() as s:
            for k, created in (("old", datetime(2027, 1, 16, 9)), ("fresh", datetime(2027, 1, 18, 5))):
                o = IfOutbox(direction=code("1517", "받음", session=s), if_no="IF-MES-02", if_key=k,
                             state=code("1516", "보류", session=s), try_count=0)
                s.add(o)
                s.flush()
                o.created_at = created
            nt.nt_daily(DAY, session=s)
    mine = [i for i in items(db, "IF-HOLD-AGED") if i.recipient_user_seq == adm.user_seq]
    assert len(mine) == 1 and "1건" in mine[0].message and "24시간" in mine[0].message


def test_extractor_term_expire_once_per_terminal(db, make_user):  # 7.12 SY-TERM-EXPIRE: 만료 30일 전, 단말마다 한 번
    adm = make_user("ntadm3", ["SYSADMIN"])
    with db() as s:
        terms = list(s.scalars(select(SyPopTerminal).where(SyPopTerminal.status == code("1505", "사용", session=s))))
        for t in terms:
            t.key_expires_at = datetime(2030, 1, 1)
        terms[0].key_expires_at = datetime(2027, 2, 10, 12)
        term_no = terms[0].term_no
    with db() as s:
        nt.nt_daily(DAY, session=s)  # 23일 남음
    mine = [i for i in items(db, "SY-TERM-EXPIRE") if i.recipient_user_seq == adm.user_seq]
    assert len(mine) == 1 and term_no in mine[0].message and "23일" in mine[0].message
    with db() as s:
        nt.nt_daily(DAY + timedelta(days=1), session=s)
    assert len([i for i in items(db, "SY-TERM-EXPIRE") if i.recipient_user_seq == adm.user_seq]) == 1


# ---------------------------------------------------------------- 사용자 알림 (5.23절)


def test_user_list_filters_and_read(db, rule, people):  # 5.23 안 읽은 것만·중요도·알림 이름, 읽음
    a, b = people
    rule("TST-V1", rule_name="시험 하나", importance="높음")
    rule("TST-V2", rule_name="시험 둘", importance="보통")
    rule("TST-VS", screen_yn=False)  # 화면 알림이 아닌 규칙은 알림함에 없다
    with clock.freeze(datetime(2027, 1, 18, 8, 0)):
        put(db, "TST-V1", [("U", a.user_seq), ("U", b.user_seq)], dedup="1")
    with clock.freeze(datetime(2027, 1, 18, 8, 1)):
        put(db, "TST-V2", [("U", a.user_seq)], dedup="2")
        put(db, "TST-VS", [("U", a.user_seq)], dedup="3")
    with db() as s:
        rows = nt.nt_user_list(a.user_seq, session=s)
        assert [r["rule_cd"] for r in rows] == ["TST-V2", "TST-V1"]  # 최근 것이 먼저
        assert nt.nt_unread_count(a.user_seq, session=s) == 2 and nt.nt_unread_count(b.user_seq, session=s) == 1
        high = code("1523", "높음", session=s)
        assert [r["rule_cd"] for r in nt.nt_user_list(a.user_seq, importance=high, session=s)] == ["TST-V1"]
        assert [r["rule_cd"] for r in nt.nt_user_list(a.user_seq, rule_name="둘", session=s)] == ["TST-V2"]
        other = nt.nt_user_list(b.user_seq, session=s)[0]["item_seq"]  # 남의 알림은 읽음 처리되지 않는다
        assert nt.nt_mark_read(a.user_seq, [other], session=s) == 0
        assert nt.nt_mark_read(a.user_seq, [rows[0]["item_seq"]], session=s) == 1
        assert [r["rule_cd"] for r in nt.nt_user_list(a.user_seq, only_unread=True, session=s)] == ["TST-V1"]
        assert nt.nt_mark_read(a.user_seq, None, session=s) == 1  # 모두 읽음
        assert nt.nt_unread_count(a.user_seq, session=s) == 0
        got = s.get(NtItem, rows[0]["item_seq"])
        assert got.read_at is not None and got.read_by_worker_seq == s.get(SyUser, a.user_seq).worker_seq


def test_read_items_hidden_after_30_days(db, rule, people):  # 5.23 읽은 지 30일이 지난 알림은 목록에서 숨긴다(기록은 남는다)
    a, _ = people
    rule("TST-H")
    put(db, "TST-H", [("U", a.user_seq)])
    t0 = clock.now()
    with db() as s:
        nt.nt_mark_read(a.user_seq, None, session=s)
    with clock.freeze(t0 + timedelta(days=29)):
        with db() as s:
            assert len(nt.nt_user_list(a.user_seq, session=s)) == 1
    with clock.freeze(t0 + timedelta(days=31)):
        with db() as s:
            assert nt.nt_user_list(a.user_seq, session=s) == []
    assert len(items(db, "TST-H")) == 1


# ---------------------------------------------------------------- 작업반 알림 (7.12절 "작업반 알림", 9.5절 nt_crew_unread)


def test_crew_unread_latest_and_ack(db, rule, make_worker):  # 7.12 작업반 알림: 안 읽은 수와 최근 한 줄, [확인]하면 작업반 전체에서 읽음
    rule("TST-K", pop_yn=True, importance="높음", line_tpl="{who} 정지")
    crew = crew_seq_of(db)
    other = crew_seq_of(db, "WC151-A")
    with db() as s:
        assert nt.nt_crew_unread(crew, session=s) == {"unread_cnt": 0, "latest": None}
    w = make_worker("TCREW1")
    with clock.freeze(datetime(2027, 1, 18, 8, 0)):
        put(db, "TST-K", [("C", crew)], params={"n": 1, "who": "첫째"}, dedup="a")
    with clock.freeze(datetime(2027, 1, 18, 8, 5)):
        put(db, "TST-K", [("C", crew), ("C", other)], params={"n": 2, "who": "둘째"}, dedup="b")
    with db() as s:
        u = nt.nt_crew_unread(crew, session=s)
        assert u["unread_cnt"] == 2 and u["latest"]["text"] == "둘째 정지" and u["latest"]["rule_cd"] == "TST-K"
        assert u["latest"]["importance"] == "높음" and u["latest"]["created_at"] == datetime(2027, 1, 18, 8, 5)
        assert set(u["latest"]) >= {"item_seq", "rule_cd", "text", "importance", "created_at"}
        assert nt.nt_crew_unread(other, session=s)["unread_cnt"] == 1  # 다른 작업반은 따로
        lst = nt.nt_crew_notices(crew, session=s)
        assert [x["text"] for x in lst] == ["둘째 정지", "첫째 정지"]
        r = nt.nt_crew_ack(lst[0]["item_seq"], crew, w, session=s)
        assert r["unread_cnt"] == 1 and r["read_by_worker_seq"] == w and r["already"] is False
        assert nt.nt_crew_unread(crew, session=s)["latest"]["text"] == "첫째 정지"
        again = nt.nt_crew_ack(lst[0]["item_seq"], crew, 999, session=s)  # 이미 읽음: 처음 읽은 사람을 그대로 둔다
        assert again["already"] is True and again["read_by_worker_seq"] == w
        other_item = nt.nt_crew_notices(other, session=s)[0]["item_seq"]
        with pytest.raises(NotFound):  # 다른 작업반의 알림은 없는 알림
            nt.nt_crew_ack(other_item, crew, w, session=s)
        with pytest.raises(NotFound):
            nt.nt_crew_ack(987654, crew, w, session=s)


def test_crew_items_not_in_user_inbox(db, rule, people):  # 5.23 작업반 앞으로 온 알림은 POP 머리 띠에만 보인다
    a, _ = people
    rule("TST-C", pop_yn=True)
    put(db, "TST-C", [("C", crew_seq_of(db)), ("U", a.user_seq)])
    with db() as s:
        assert len(nt.nt_user_list(a.user_seq, session=s)) == 1  # 사용자 몫만


def test_crew_unread_hides_rule_without_pop(db, rule):  # 7.12 POP 띠: 규칙이 POP 띠를 끄면 띠에 안 나온다
    seq = rule("TST-K2", pop_yn=True)
    crew = crew_seq_of(db)
    put(db, "TST-K2", [("C", crew)])
    with db() as s:
        assert nt.nt_crew_unread(crew, session=s)["unread_cnt"] == 1
        s.get(NtRule, seq).pop_yn = False
        s.flush()
        assert nt.nt_crew_unread(crew, session=s)["unread_cnt"] == 0


# ---------------------------------------------------------------- 다른 화면과의 이음


def test_account_locked_notifies_sysadmin(db, make_user, client):  # 7.3 3번 SY-ACCOUNT-LOCKED → SYSADMIN
    adm = make_user("ntadm4", ["SYSADMIN"])
    make_user("ntvictim")
    for _ in range(12):
        r = client.post("/api/v1/mes/auth/login", json={"user_id": "ntvictim", "password": "틀린비밀번호1!"})
        assert r.status_code == 401
    got = [i for i in items(db, "SY-ACCOUNT-LOCKED") if i.recipient_user_seq == adm.user_seq]
    assert len(got) == 1 and "ntvictim" in got[0].message and nm(db, got[0].importance) == "높음"


def test_deliver_temp_password_uses_engine(db, make_user, give_email, mailer, smtp):  # 5.7 SY-ACCOUNT-NEW가 엔진에 붙는다
    from mes.modules.sy import admin_services as adm

    u = make_user("ntnew3")
    give_email(u.worker_seq, "n3@test.local")
    smtp(True)
    with db() as s:
        user = s.get(SyUser, u.user_seq)
        assert adm.deliver_temp_password(s, user, SECRET, "n3@test.local") is True
    assert mailer.sent and SECRET in mailer.sent[0].body and SECRET not in _all_nt_text(db)
