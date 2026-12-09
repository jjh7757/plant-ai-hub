"""01 7.12 "01이 seed하는 규칙" 표 16개와 알림 환경설정·작업 표 (규칙 행의 모양)."""

from __future__ import annotations

import json

from sqlalchemy import func, select

from plant_common.codes import code_name

from gw.modules.nt import cards
from gw.modules.nt.models import NtRule, NtRuleRole

# 규칙코드 → (시점, 중요도, 메일 묶음, 화면, 메일, 필수, 구성표 역할)
TABLE = {
    "SY-ACCOUNT-NEW": ("즉시", "보통", "단독", False, True, True, {"본인"}),
    "SY-PW-LINK": ("즉시", "보통", "단독", False, True, True, {"본인"}),
    "SY-ACCOUNT-NOMAIL": ("즉시", "보통", "단독", True, False, False, {"시스템관리자"}),
    "SY-ACCOUNT-LOCKED": ("즉시", "높음", "단독", True, True, False, {"시스템관리자", "본인"}),
    "SY-MFA-CODE": ("즉시", "긴급", "단독", False, True, True, {"본인"}),
    "SY-AUTH-ADMIN": ("즉시", "높음", "단독", True, True, True, {"보안감사"}),
    "SY-AUTH-REVIEW": ("즉시", "보통", "단독", True, False, False, {"시스템관리자", "보안감사"}),
    "SY-POLICY-CHANGE": ("즉시", "높음", "단독", True, True, True, {"보안감사"}),
    "SY-LEAVER-LINES": ("즉시", "높음", "단독", True, True, False, {"결재관리자", "기안자"}),
    "SY-REMIND-LIMIT": ("즉시", "높음", "일일 알림 메일", True, True, False, {"결재관리자"}),
    "SY-MAIL-FAIL": ("즉시", "보통", "단독", True, False, False, {"시스템관리자"}),
    "IF-FAILED": ("즉시", "높음", "단독", True, True, True, {"시스템관리자", "결재관리자"}),
    "IF-HOLD-AGED": ("일일", "보통", "일일 알림 메일", True, True, False, {"시스템관리자"}),
    "IF-ORG-MISSING": ("즉시", "높음", "단독", True, True, True, {"시스템관리자"}),
    "IF-ORG-WARN": ("즉시", "보통", "단독", True, False, False, {"시스템관리자"}),
    "IF-KEY-EXPIRE": ("일일", "높음", "일일 알림 메일", True, True, True, {"시스템관리자"}),
}


def test_seed_has_the_16_rules_of_01_7_12(db):  # 7.12 표: 01이 seed하는 규칙 16개(시점·중요도·메일 묶음·화면·메일·필수·구성표 역할)
    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(NtRule).where(NtRule.owner_doc == "01"))}
        assert set(rules) == set(TABLE)
        for cd, (timing, imp, group, scr, ml, mand, roles) in TABLE.items():
            r = rules[cd]
            got_roles = {code_name(x.role_cd) for x in s.scalars(select(NtRuleRole).where(NtRuleRole.rule_seq == r.rule_seq))}
            assert (code_name(r.timing), code_name(r.importance), code_name(r.mail_group), r.screen_yn, r.mail_yn,
                    r.mandatory_yn, got_roles) == (timing, imp, group, scr, ml, mand, roles), cd
            assert r.use_yn and r.owner_doc == "01" and r.phase == 1


def test_seed_rules_have_cards_and_only_declared_placeholders_6_8(db):  # 6.8: 카드 틀과 자리표시자 목록. 틀이 쓰는 이름은 목록(또는 엔진이 채우는 값)에 있다
    with db() as s:
        for r in s.scalars(select(NtRule)):
            names = cards.param_names(r.param_desc) | set(cards.BUILTIN)
            used = cards.placeholders(r.card_title_tpl, r.card_head_tpl, r.link_tpl, r.mail_subject_tpl,
                                      *[ln["value_tpl"] for ln in cards.lines_of(r.card_lines)])
            assert used <= names, (r.rule_cd, used - names)
            assert r.card_title_tpl and r.link_tpl.startswith("/") and r.button_label == "자세히 보기"
            assert isinstance(json.loads(r.card_lines), list)


def test_seed_extractor_name_and_allowed_roles(db):  # 6.8: 일일 규칙의 추출 처리 이름, 허용 역할은 1525 코드 목록
    from gw.modules.nt import services as nt

    with db() as s:
        r = s.scalars(select(NtRule).where(NtRule.rule_cd == "IF-HOLD-AGED")).one()
        assert r.extractor == "hold_aged_targets" and r.extractor in nt.EXTRACTORS
        f = s.scalars(select(NtRule).where(NtRule.rule_cd == "IF-FAILED")).one()
        assert {code_name(c) for c in f.allowed_roles.split(",")} == {"시스템관리자", "결재관리자"}
        # 리마인더 규칙은 01 seed에 없고 03(결재)이 더한다(03 7.10절): 결재 요청·협조 요청
        assert set(s.scalars(select(NtRule.rule_cd).where(NtRule.remind_yn.is_(True)))) == {"AP-REQUEST", "AP-COOP-REQUEST"}


def test_seed_sends_no_mail_and_no_items(db, mails):  # seed는 알림·메일을 만들지 않는다
    from gw.modules.nt.models import NtItem, NtMail

    assert mails() == []
    with db() as s:
        assert s.scalar(select(func.count()).select_from(NtItem)) == 0 and s.scalar(select(func.count()).select_from(NtMail)) == 0
