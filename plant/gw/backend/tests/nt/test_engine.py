"""01 7.12 알림 — 넣기·닫기·수신 설정·중복 키·카드 틀·seed 도우미 (nt_put, nt_close, add_nt_rule)."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code, code_name

from gw.modules.nt import services as nt
from gw.modules.nt.models import NtItem, NtRule, NtRuleRole, NtUserPref
from gw.modules.nt.seed.s200_rules import add_nt_rule

from tests.nt.conftest import PARAMS


def test_put_fills_card_and_makes_item_7_12_1_5_6(make_user, rule, put, items):  # 7.12 넣기 1·5·6: 카드 틀 채움, 화면은 바로, 메일은 대기
    u = make_user("a1")
    rule()
    made = put("AP-TST", [(u.user_seq, "결재자")], target={"ref_table": "ap_doc", "ref_seq": 7, "sec_grade": "사내"})
    assert len(made) == 1
    it = items("AP-TST")[0]
    card = json.loads(it.card_json)
    assert card["title"] == "(전자결재) 결재요청"
    assert card["head"] == "[결재요청] 황지민 - 일반전표 0012"
    assert card["lines"][0] == {"label": "문서 제목", "value": "일반전표 0012"}
    assert card["button"] == "자세히 보기" and "screen" not in card
    assert it.link_url == "/approval/docs/GW20270115-000003"
    assert (it.ref_table, it.ref_seq) == ("ap_doc", 7)
    assert code_name(it.mail_status) == "대기" and code_name(it.role_cd) == "결재자" and code_name(it.sec_grade) == "사내"
    assert it.read_at is None and it.remind_round == 0 and it.closed_at is None


def test_put_unknown_rule_raises(db):  # 규칙이 없으면 LookupError
    with db() as s, pytest.raises(LookupError):
        nt.nt_put("AP-NOPE", [], None, {}, "k", session=s)


def test_rule_off_does_nothing_7_12_1(make_user, rule, put, items, db):  # 7.12 넣기 1: 규칙 use_yn이 꺼져 있으면 아무것도 하지 않는다
    u = make_user("a1")
    rule()
    with db() as s:
        s.scalars(select(NtRule).where(NtRule.rule_cd == "AP-TST")).one().use_yn = False
    assert put("AP-TST", [(u.user_seq, "결재자")]) == []
    assert items() == []


def test_same_person_two_roles_keeps_first_7_12_2(make_user, rule, put, items):  # 7.12 넣기 2: 한 사람이 두 역할로 오면 앞의 것 하나
    u = make_user("a1")
    rule()
    made = put("AP-TST", [(u.user_seq, "기안자"), (u.user_seq, "열람자")])
    assert len(made) == 1
    assert code_name(items("AP-TST")[0].role_cd) == "기안자"


def test_role_not_allowed_is_error_7_12_2(make_user, rule, put):  # 7.12 넣기 2: allowed_roles에 없는 역할은 오류(부른 문서의 실수)
    u = make_user("a1")
    rule()
    with pytest.raises(ValueError, match="쓸 수 없습니다"):
        put("AP-TST", [(u.user_seq, "보안감사")])


def test_role_without_matrix_row_is_not_received_7_12_3(make_user, rule, put, items):  # 7.12 넣기 3: 구성표에 행이 없는 역할은 받지 않는다
    u = make_user("a1")
    rule(roles=["결재자"], allowed_roles=["결재자", "열람자"])
    assert put("AP-TST", [(u.user_seq, "열람자")]) == []
    assert len(put("AP-TST", [(u.user_seq, "결재자")], dedup="D2")) == 1


def test_matrix_cell_controls_channels_7_12_3(make_user, rule, put, items, db):  # 7.12 넣기 3: 구성표의 화면·메일 칸. 둘 다 꺼지면 넣지 않는다
    u = make_user("a1")
    rule(roles=[("결재자", True, False), ("열람자", False, False)], allowed_roles=["결재자", "열람자"])
    put("AP-TST", [(u.user_seq, "결재자")])
    assert code_name(items()[0].mail_status) == "메일없음"  # 메일 칸이 꺼졌다
    assert put("AP-TST", [(u.user_seq, "열람자")], dedup="D2") == []


def test_user_pref_turns_off_when_optout_7_12_3(make_user, rule, put, items, db):  # 7.12 넣기 3: 사람의 수신 설정이 끈 것을 뺀다
    u = make_user("a1")
    rid = rule()
    with db() as s:
        s.add(NtUserPref(user_seq=u.user_seq, rule_seq=rid, screen_yn=True, mail_yn=False))
    put("AP-TST", [(u.user_seq, "결재자")])
    assert code_name(items()[0].mail_status) == "건너뜀"  # 수신자가 메일을 껐다
    with db() as s:
        s.get(NtUserPref, (u.user_seq, rid)).screen_yn = False
    assert put("AP-TST", [(u.user_seq, "결재자")], dedup="D2") == []  # 둘 다 꺼짐


def test_mandatory_rule_ignores_user_pref_7_12_3(make_user, rule, put, items, db):  # 7.12 넣기 3: 필수 규칙은 끌 수 없다
    u = make_user("a1")
    rid = rule(mandatory=True)
    with db() as s:
        assert s.scalars(select(NtRule).where(NtRule.rule_seq == rid)).one().optout_yn is False
        s.add(NtUserPref(user_seq=u.user_seq, rule_seq=rid, screen_yn=False, mail_yn=False))
    assert len(put("AP-TST", [(u.user_seq, "결재자")])) == 1


def test_not_optout_rule_ignores_user_pref_7_12_3(make_user, rule, put, db):  # 수신자가 끌 수 있음이 꺼진 규칙도 끌 수 없다
    u = make_user("a1")
    rid = rule(optout=False)
    with db() as s:
        s.add(NtUserPref(user_seq=u.user_seq, rule_seq=rid, screen_yn=False, mail_yn=False))
    assert len(put("AP-TST", [(u.user_seq, "결재자")])) == 1


@pytest.mark.parametrize("status", ["영구중지", "휴면"])
def test_inactive_account_not_put_7_12_3(make_user, rule, put, items, status):  # 7.12 넣기 3: 로그인 가능 상태가 아니면 넣지 않는다(건너뜀 기록)
    u = make_user("a1", status=status)
    rule()
    assert put("AP-TST", [(u.user_seq, "결재자")]) == []
    rows = items()
    assert len(rows) == 1 and code_name(rows[0].mail_status) == "건너뜀"
    assert json.loads(rows[0].card_json)["screen"] is False  # 알림함에는 보이지 않는다


def test_dedup_key_same_day_7_12_4(make_user, rule, put, items):  # 7.12 넣기 4: (규칙, 수신자, 중복 키, 기준일, 회차 0)이 있으면 넣지 않는다
    u = make_user("a1")
    v = make_user("a2")
    rule()
    assert len(put("AP-TST", [(u.user_seq, "결재자")])) == 1
    assert put("AP-TST", [(u.user_seq, "결재자")]) == []  # 같은 날 같은 키
    assert len(put("AP-TST", [(v.user_seq, "결재자")])) == 1  # 수신자가 다르면 따로
    assert len(put("AP-TST", [(u.user_seq, "결재자")], dedup="D2")) == 1  # 키가 다르면 따로
    clock.set_frozen(clock.now() + timedelta(days=1))
    assert len(put("AP-TST", [(u.user_seq, "결재자")])) == 1  # 기준일이 다르면 따로
    assert len(items()) == 4


def test_missing_param_is_error_and_none_is_blank_7_12_5(make_user, rule, put, items):  # 7.12 넣기 5: params에 없는 자리표시자는 오류, 값이 None이면 빈칸
    u = make_user("a1")
    rule()
    bad = {k: v for k, v in PARAMS.items() if k != "doc_title"}
    with pytest.raises(ValueError, match="doc_title"):
        put("AP-TST", [(u.user_seq, "결재자")], params=bad)
    assert items() == []  # 오류면 행이 생기지 않는다
    put("AP-TST", [(u.user_seq, "결재자")], params={**PARAMS, "opinion": None})
    assert json.loads(items()[0].card_json)["lines"][2] == {"label": "의견", "value": ""}


def test_importance_override_per_call_7_12(make_user, rule, put, items):  # 7.12 중요도: 규칙 값은 기본값, 부른 쪽이 그 호출의 중요도를 바꿀 수 있다
    u = make_user("a1")
    rule(importance="높음")
    put("AP-TST", [(u.user_seq, "결재자")])
    put("AP-TST", [(u.user_seq, "결재자")], dedup="D2", importance="보통")
    assert [code_name(i.importance) for i in items()] == ["높음", "보통"]


def test_put_sets_dedup_none_means_no_dedup(make_user, rule, db):  # dedup_key가 None이면 중복을 거르지 않는다
    u = make_user("a1")
    rule()
    with db() as s:
        a = nt.nt_put("AP-TST", [(u.user_seq, "결재자")], None, PARAMS, None, session=s)
        b = nt.nt_put("AP-TST", [(u.user_seq, "결재자")], None, PARAMS, None, session=s)
        assert len(a) == len(b) == 1


def test_put_rolls_back_with_business_transaction_7_12_8(make_user, rule, db):  # 7.12 넣기 8: 업무가 되돌려지면 알림도 생기지 않는다(커밋하지 않는다)
    u = make_user("a1")
    rule()
    with pytest.raises(RuntimeError):
        with db() as s:
            nt.nt_put("AP-TST", [(u.user_seq, "결재자")], None, PARAMS, "D1", session=s)
            raise RuntimeError("업무 실패")
    with db() as s:
        assert s.scalars(select(NtItem)).first() is None


def test_remind_next_on_is_first_business_days_7_12_7(make_user, rule, put, items, monday):  # 7.12 넣기 7: next_remind_on = 넣은 날 + 첫 기준 영업일(기본 2)
    u = make_user("a1")
    rule(remind=True, remind_checker="chk")
    put("AP-TST", [(u.user_seq, "결재자")])
    assert items()[0].next_remind_on == (monday + timedelta(days=2)).date()  # 월 → 수


def test_remind_next_on_skips_weekend_and_rule_value_7_12_5(make_user, rule, put, items):  # 영업일은 토·일을 뺀다. 규칙의 첫 기준이 있으면 환경설정보다 앞선다
    u = make_user("a1")
    rule(remind=True, remind_checker="chk", remind_first_days=3)
    clock.set_frozen(clock.now().replace(year=2027, month=1, day=14, hour=9))  # 목요일 + 3영업일 = 다음 월요일
    put("AP-TST", [(u.user_seq, "결재자")])
    assert items()[0].next_remind_on.isoformat() == "2027-01-19"  # 14(목) → 15(금)·18(월)·19(화)


def test_business_days_helpers_7_12_5():  # 영업일 = 토·일을 뺀 날(공휴일은 2차)
    from datetime import date

    fri, mon = date(2027, 1, 15), date(2027, 1, 18)
    assert nt.add_business_days(fri, 1) == mon and nt.add_business_days(fri, 0) == fri
    assert nt.add_business_days(date(2027, 1, 11), 5) == date(2027, 1, 18)
    assert nt.business_days_between(fri, mon) == 1 and nt.business_days_between(date(2027, 1, 11), date(2027, 1, 18)) == 5
    assert nt.business_days_between(mon, fri) == 0


def test_close_marks_item_and_counts_7_12_6(make_user, rule, put, items, db):  # 7.12 리마인더 6: nt_close가 그 알림을 닫고 건수를 돌려준다
    u, v = make_user("a1"), make_user("a2")
    rule(remind=True, remind_checker="chk")
    put("AP-TST", [(u.user_seq, "결재자"), (v.user_seq, "결재자")])
    with db() as s:
        assert nt.nt_close("AP-TST", "D1", u.user_seq, session=s) == 1  # 그 사람 것만
        assert nt.nt_close("AP-TST", "D1", u.user_seq, session=s) == 0  # 이미 닫힘
        assert nt.nt_close("AP-TST", "D1", session=s) == 1  # 나머지 모두
    done = items()
    assert all(i.closed_at is not None and i.next_remind_on is None for i in done)


def test_add_nt_rule_helper_validates(db):  # 7.12 "다른 문서가 규칙을 더하는 방식": 담당 문서의 머리, 자리표시자 목록, 역할 검사
    with db() as s:
        with pytest.raises(ValueError, match="영역"):
            add_nt_rule(s, "AP-X", "x", "02", title="t")  # AP-는 03의 영역
        with pytest.raises(ValueError, match="자리표시자"):
            add_nt_rule(s, "AP-X", "x", "03", title="t {a}", params={"b": "b"}, roles=["결재자"])
        with pytest.raises(ValueError, match="수신 역할"):
            add_nt_rule(s, "AP-X", "x", "03", title="t", roles=["없는역할"])


def test_add_nt_rule_is_rerunnable_and_keeps_admin_values(db, rule):  # 다시 불러도 화면에서 바꾼 사용·메일은 지키고 정의는 고친다
    rid = rule()
    with db() as s:
        r = s.get(NtRule, rid)
        r.use_yn, r.mail_yn = False, False
    rule(name="바뀐 이름")
    with db() as s:
        r = s.get(NtRule, rid)
        assert (r.rule_name, r.use_yn, r.mail_yn) == ("바뀐 이름", False, False)
        assert s.scalar(select(func.count()).select_from(NtRuleRole).where(NtRuleRole.rule_seq == rid)) == 4
