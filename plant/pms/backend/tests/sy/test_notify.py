"""알림 넣기 `nt_put` (01 7.8절 "넣기" 1~6)와 대상 추출 처리 등록부."""

from datetime import date

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from pms.modules.sy import notify
from pms.modules.sy.models import NtItem, NtRule, NtUserPref, SyUser
from pms.modules.sy.seed.s150_rules import add_rule
from pms.modules.sy.services import nt_extractor, nt_put


@pytest.fixture()
def rule(db):
    """즉시·단독·메일+화면 규칙 하나(시험용 코드)."""
    with db() as s:
        add_rule(s, "TST-RULE", "시험 알림", "01", "즉시", "보통", "단독", mail=True, screen=True,
                 title_tpl="제목 {pjt_no}", line_tpl="[{pjt_no}] {task_name}이(가) {n}일 늦었습니다 {missing}",
                 link_tpl="/projects/{pjt_seq}/tasks?task={task_key}", sort_no=1)


def _items(db, user_seq=None):
    with db() as s:
        q = select(NtItem).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(NtRule.rule_cd == "TST-RULE")
        if user_seq is not None:
            q = q.where(NtItem.recipient_seq == user_seq)
        return s.scalars(q.order_by(NtItem.item_seq)).all()


def _put(db, recipients, **kw):
    params = kw.pop("params", {"pjt_no": "HRS-1", "task_name": "용접", "n": 3})
    target = kw.pop("target", {"pjt_seq": 7, "task_key": "11111111-2222-3333-4444-555555555555"})
    with db() as s:
        return nt_put("TST-RULE", recipients, target, params, kw.pop("dedup_key", "k1"), session=s, **kw)


def test_7_8_1_inactive_rule_does_nothing(make_user, rule, db):
    u = make_user("nt1", ["GENERAL"])
    with db() as s:
        s.scalars(select(NtRule).where(NtRule.rule_cd == "TST-RULE")).one().use_yn = False
    assert _put(db, [u]) == [] and _items(db) == []


def test_7_8_unknown_rule_is_an_error(db):
    with pytest.raises(LookupError):
        with db() as s:
            nt_put("NOPE", [1], {}, {}, "k", session=s)


def test_7_8_4_message_link_and_fields(make_user, rule, db):
    u = make_user("nt2", ["GENERAL"])
    ids = _put(db, [u], merge_key="TASK:abc")
    (it,) = _items(db, u)
    assert ids == [it.item_seq]
    # 줄 틀·링크 틀을 채운다. 값이 없는 자리표시자는 그대로 남는다(빠진 값이 눈에 띄게)
    assert it.message == "[HRS-1] 용접이(가) 3일 늦었습니다 {missing}"
    assert it.link_url == "/projects/7/tasks?task=11111111-2222-3333-4444-555555555555"
    assert it.pjt_seq == 7 and it.task_key == "11111111-2222-3333-4444-555555555555" and it.merge_key == "TASK:abc"
    assert it.base_date == clock.today() and it.dedup_key == "k1" and it.read_at is None and not it.is_test
    assert it.screen_yn is True and code_name(it.mail_status_cd) == "대기"
    assert code_name(it.importance_cd) == "보통" and it.created_src == "시스템"
    assert "n" in it.params


def test_7_8_4_security_grade_defaults_to_internal_without_pj_module(make_user, rule, db):
    u = make_user("nt3", ["GENERAL"])
    _put(db, [u])
    assert code_name(_items(db)[0].sec_grade_cd) == "사내"  # 02의 pj_project가 아직 없다


def test_7_8_4_security_grade_copied_from_project(make_user, rule, db, monkeypatch):
    u = make_user("nt4", ["GENERAL"])
    monkeypatch.setattr(notify, "_project_grade", lambda s, pjt_seq: code("1008", "통제기술", session=s))
    _put(db, [u])
    assert code_name(_items(db)[0].sec_grade_cd) == "통제기술"


def test_7_8_4_importance_can_be_raised_not_lowered(make_user, rule, db):
    u = make_user("nt5", ["GENERAL"])
    _put(db, [u], importance="긴급", dedup_key="a")
    _put(db, [u], importance=code("1102", "높음"), dedup_key="b")
    with db() as s:
        s.scalars(select(NtRule).where(NtRule.rule_cd == "TST-RULE")).one().importance_cd = code("1102", "높음", session=s)
    _put(db, [u], importance="보통", dedup_key="c")  # 규칙보다 낮은 값은 규칙 값을 쓴다
    got = [code_name(i.importance_cd) for i in _items(db, u)]
    assert got == ["긴급", "높음", "높음"]


def test_7_8_2_inactive_account_gets_no_notification_only_a_skipped_record(make_user, rule, db):
    live, gone = make_user("nt6", ["GENERAL"]), make_user("nt7", ["GENERAL"])
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.login_id == "nt7")).one().acct_status_cd = code("1006", "중지", session=s)
    made = _put(db, [live, gone])
    assert len(made) == 1  # 반환은 실제로 넣은 알림만
    (rec,) = _items(db, gone)
    assert rec.screen_yn is False and code_name(rec.mail_status_cd) == "건너뜀"  # 기록만 건너뜀으로 한 줄
    assert _items(db, live)[0].screen_yn is True


def test_7_8_2_user_pref_applies_only_when_rule_allows_optout(make_user, rule, db):
    u = make_user("nt8", ["GENERAL"])
    with db() as s:
        rule_seq = s.scalars(select(NtRule).where(NtRule.rule_cd == "TST-RULE")).one().rule_seq
        uid = s.scalars(select(SyUser).where(SyUser.login_id == "nt8")).one().user_seq
        s.add(NtUserPref(user_seq=uid, rule_seq=rule_seq, mail_yn=False, screen_yn=False))
    _put(db, [u], dedup_key="a")  # optout가 아닌 규칙은 설정이 있어도 규칙 기본값
    first = _items(db, u)[0]
    assert first.screen_yn is True and code_name(first.mail_status_cd) == "대기"
    with db() as s:
        s.scalars(select(NtRule).where(NtRule.rule_cd == "TST-RULE")).one().optout_yn = True
    _put(db, [u], dedup_key="b")
    second = _items(db, u)[1]
    assert second.screen_yn is False and code_name(second.mail_status_cd) == "건너뜀"  # 메일을 껐다


def test_7_8_2_mail_status_none_when_rule_is_screen_only_or_no_email(make_user, rule, db):
    no_mail = make_user("nt9", ["GENERAL"], email="")
    _put(db, [no_mail], dedup_key="a")
    assert code_name(_items(db, no_mail)[0].mail_status_cd) == "메일없음"
    with db() as s:
        s.scalars(select(NtRule).where(NtRule.rule_cd == "TST-RULE")).one().mail_yn = False
    other = make_user("nt10", ["GENERAL"])
    _put(db, [other], dedup_key="b")
    assert code_name(_items(db, other)[0].mail_status_cd) == "메일없음"


def test_7_8_3_dedup_same_rule_recipient_key_day(make_user, rule, db):
    u, v = make_user("nt11", ["GENERAL"]), make_user("nt12", ["GENERAL"])
    assert len(_put(db, [u, u, v])) == 2  # 같은 수신자를 두 번 줘도 한 건
    assert _put(db, [u, v]) == []  # 배치를 다시 돌려도 같은 알림이 두 번 생기지 않는다
    assert len(_put(db, [u], dedup_key="other")) == 1  # 키가 다르면 새 알림
    assert len(_put(db, [u], base_date=date(2030, 1, 1))) == 1  # 기준일이 다르면 새 알림
    assert len(_items(db)) == 4


def test_7_8_3_without_dedup_key_never_deduplicates(make_user, rule, db):
    u = make_user("nt13", ["GENERAL"])
    with db() as s:
        nt_put("TST-RULE", [u], {}, {}, None, session=s)
        nt_put("TST-RULE", [u], {}, {}, None, session=s)
    assert len(_items(db, u)) == 2


def test_7_8_6_rolled_back_with_the_business_transaction(make_user, rule, db):
    u = make_user("nt14", ["GENERAL"])
    with pytest.raises(RuntimeError):
        with db() as s:
            nt_put("TST-RULE", [u], {"pjt_seq": 1}, {"pjt_no": "X"}, "k", session=s)
            raise RuntimeError("업무 처리 실패")
    assert _items(db, u) == []


def test_7_8_uses_current_session_when_not_given(make_user, rule, db):
    u = make_user("nt15", ["GENERAL"])
    with db():
        assert len(nt_put("TST-RULE", [u], {}, {"pjt_no": "A"}, "k")) == 1
    assert len(_items(db, u)) == 1


def test_7_8_created_src_user_and_explicit(make_user, rule, db):
    from plant_common import context as ctxmod

    u = make_user("nt16", ["GENERAL"])
    with ctxmod.use(user_seq=u, actor_kind="user"):
        _put(db, [u], dedup_key="a")
    _put(db, [u], dedup_key="b", src="WK.DELAY.JUDGE")
    assert [i.created_src for i in _items(db, u)] == [f"user:{u}", "WK.DELAY.JUDGE"]


def test_seeded_01_rules_render_their_templates(make_user, db):
    admin_like = make_user("nt17", ["GENERAL"])
    with db() as s:
        nt_put("IF-FAILED", [admin_like], {}, {"if_no": "IF-PMS-05", "if_key": "R1", "try_count": 6, "error": "HTTP 503"},
               "x", session=s)
    with db() as s:
        it = s.scalars(select(NtItem).where(NtItem.recipient_seq == admin_like)).one()
        assert it.message == "IF-PMS-05 R1 연동이 6회 시도 끝에 실패했습니다: HTTP 503"
        assert it.link_url == "/settings/integration" and code_name(it.importance_cd) == "높음"


def test_extractor_registry(db):
    @nt_extractor("TST-EXTRACT")
    def _fn(base_date):
        return [([1], {}, {}, "k", None, None)]

    assert notify.EXTRACTORS["TST-EXTRACT"] is _fn
    assert notify.EXTRACTORS["TST-EXTRACT"](date(2027, 1, 1))[0][0] == [1]
    del notify.EXTRACTORS["TST-EXTRACT"]
