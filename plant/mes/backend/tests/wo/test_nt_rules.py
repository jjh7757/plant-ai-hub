"""02 작업지시의 알림 규칙 seed(7.12절): 규칙 11개의 시점·중요도·수신자·메일·화면·POP·필수·줄 틀."""

from __future__ import annotations

import re

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.nt.models import NtRule
from mes.modules.wo.seed import s410_nt_rules

# 7.12절 표: 규칙코드 → (이름, 시점, 중요도, 메일 묶음 또는 None, 메일, 화면, POP, 필수, 줄 틀)
TABLE = {
    "WO-RECEIVED": ("작업지시 접수", "즉시", "보통", None, 0, 1, 0, 0, "{wo_no} {item_name} {proc_name} 접수 (생산계획 {plan_no})"),
    "WO-DISPATCHED": ("작업지시 배분·변경", "즉시", "보통", None, 0, 1, 1, 0, "{wo_no} {proc_name} {action} {plan_start}~{plan_end} {shift}"),
    "WO-CHANGED": ("ERP 작업지시 변경·완료 되돌림(배분 뒤)", "즉시", "보통", None, 0, 1, 0, 0, "{wo_no} ERP 변경: {changed_cols}"),
    "WO-STOPPED": ("작업지시 중단·중단취소", "즉시", "높음", "단독", 1, 1, 1, 1, "{wo_no} ERP {action}"),
    "WO-CANCELED": ("작업지시 취소", "즉시", "보통", None, 0, 1, 1, 0, "{wo_no} ERP 취소"),
    "WO-CANCEL-REJECTED": ("작업지시 취소 거부(실적 있음)", "즉시", "높음", "단독", 1, 1, 0, 1, "{wo_no} 취소 거부: 실적 있음 {result_no}"),
    "WO-REWORK": ("재작업지시 접수", "즉시", "높음", "단독", 1, 1, 0, 0,
                  "{wo_no} 재작업지시 접수 — 원부적합 {ncr_no}, 원작업지시 {orig_wo_no}"),
    "WO-ASSIGN-BLOCKED": ("용접사 배정 차단", "즉시", "높음", "단독", 1, 1, 0, 1,
                          "{wo_no} {worker_name} 배정 차단: {process} {welder_result} {expire_date}"),
    "WO-NOT-DISPATCHED": ("미배분 작업지시", "일일", "보통", "일일 알림 메일", 1, 1, 0, 0, "{wo_no} 미배분 — ERP 작업예정일 {work_date}"),
    "WO-LATE": ("작업지시 늦음", "일일", "보통", "일일 알림 메일", 1, 1, 0, 0, "{wo_no} {late_kind} {days}일 (예정 {plan_start}~{plan_end})"),
    "WO-ASSIGN-QUAL": ("배정 용접사 자격 재확인", "일일", "높음", "일일 알림 메일", 1, 1, 0, 1, "{wo_no} {worker_name} {result}: {message}"),
}


def _rules(s) -> dict[str, NtRule]:
    return {r.rule_cd: r for r in s.scalars(select(NtRule).where(NtRule.owner_doc == "02"))}


def test_eleven_rules(db):  # 02 7.12: 규칙 11개, 머리 WO-
    with db() as s:
        rules = _rules(s)
        assert len(rules) == 11 == len(s410_nt_rules.RULES) and set(rules) == set(TABLE)
        assert all(cd.startswith("WO-") for cd in rules)


def test_rules_match_table(db):  # 02 7.12 표 그대로: 시점·중요도·메일·화면·POP·필수·줄 틀
    with db() as s:
        rules = _rules(s)
        for cd, (name, timing, imp, group, mail, screen, pop, mand, line) in TABLE.items():
            r = rules[cd]
            assert r.rule_name == name, cd
            assert r.timing == code("1522", timing, session=s) and r.importance == code("1523", imp, session=s), cd
            assert (r.mail_yn, r.screen_yn, r.pop_yn, r.mandatory_yn) == (bool(mail), bool(screen), bool(pop), bool(mand)), cd
            if group:
                assert r.mail_group == code("1524", group, session=s), cd
            assert r.line_tpl == line, cd
            assert r.use_yn is True and r.phase == 1, cd
            assert r.optout_yn is (not mand), cd  # 필수가 아니면 수신자가 끌 수 있다


def test_mandatory_and_mail_groups(db):  # 02 7.12: 필수는 WO-STOPPED·WO-CANCEL-REJECTED·WO-ASSIGN-BLOCKED·WO-ASSIGN-QUAL
    with db() as s:
        rules = _rules(s)
        assert {cd for cd, r in rules.items() if r.mandatory_yn} == {"WO-STOPPED", "WO-CANCEL-REJECTED", "WO-ASSIGN-BLOCKED", "WO-ASSIGN-QUAL"}
        assert {cd for cd, r in rules.items() if r.mail_yn and r.mail_group == code("1524", "단독", session=s)} == {
            "WO-STOPPED", "WO-CANCEL-REJECTED", "WO-REWORK", "WO-ASSIGN-BLOCKED"}  # 메일(단독)
        assert {cd for cd, r in rules.items() if r.mail_yn and r.mail_group == code("1524", "일일 알림 메일", session=s)} == {
            "WO-NOT-DISPATCHED", "WO-LATE", "WO-ASSIGN-QUAL"}  # 메일(일일)
        assert {cd for cd, r in rules.items() if r.pop_yn} == {"WO-DISPATCHED", "WO-STOPPED", "WO-CANCELED"}  # POP 띠
        assert all(r.screen_yn for r in rules.values())  # 모두 화면
        assert {cd for cd, r in rules.items() if r.importance == code("1523", "높음", session=s)} == {
            "WO-STOPPED", "WO-CANCEL-REJECTED", "WO-REWORK", "WO-ASSIGN-BLOCKED", "WO-ASSIGN-QUAL"}


def test_daily_rules_have_extractors(db):  # 02 7.12 일일 규칙: 대상 추출 처리 이름
    with db() as s:
        rules = _rules(s)
        assert {cd: r.extractor for cd, r in rules.items() if r.extractor} == {
            "WO-NOT-DISPATCHED": "wo_ext_not_dispatched", "WO-LATE": "wo_ext_late", "WO-ASSIGN-QUAL": "wo_ext_assign_qual"}
        daily = code("1522", "일일", session=s)
        assert {cd for cd, r in rules.items() if r.timing == daily} == {"WO-NOT-DISPATCHED", "WO-LATE", "WO-ASSIGN-QUAL"}


def test_recipients_described(db):  # 02 7.12 수신자(설명 글)
    with db() as s:
        rules = _rules(s)
        assert rules["WO-RECEIVED"].recipient_desc == "생산관리"
        assert rules["WO-DISPATCHED"].recipient_desc.startswith("작업반") and "반장" in rules["WO-DISPATCHED"].recipient_desc
        assert all(x in rules["WO-STOPPED"].recipient_desc for x in ("작업반", "반장", "생산관리"))
        assert "품질책임자" in rules["WO-REWORK"].recipient_desc and "QAMGR" in rules["WO-REWORK"].recipient_desc
        assert "원작업지시 작업반 반장" in rules["WO-REWORK"].recipient_desc
        assert all(x in rules["WO-ASSIGN-BLOCKED"].recipient_desc for x in ("배정한 사람", "반장", "WELDENG"))
        assert all(x in rules["WO-ASSIGN-QUAL"].recipient_desc for x in ("반장", "생산관리", "WELDENG"))
        assert "배분이었으면" in rules["WO-CANCELED"].recipient_desc


def test_templates_and_param_desc(db):  # 줄·제목·링크 틀과 자리표시자 설명
    with db() as s:
        rules = _rules(s)
        for cd, r in rules.items():
            assert r.link_tpl.startswith("#/s/02-0"), cd  # 링크는 02-03(작업반·작업지시로 거른 화면)이나 02-02(7.12절)
            for name in ("wo_no",):
                assert "{" + name + "}" in r.line_tpl and "{" + name + "}" in r.param_desc, cd
            for n in set(re.findall(r"\{(\w+)\}", r.title_tpl + r.line_tpl + r.link_tpl)):
                assert "{" + n + "} " in r.param_desc, (cd, n)  # 줄 틀의 모든 자리표시자가 설명에 있다
        assert all(rules[cd].title_tpl for cd in ("WO-STOPPED", "WO-CANCEL-REJECTED", "WO-REWORK", "WO-ASSIGN-BLOCKED"))  # 단독 메일은 제목이 있다
        assert rules["WO-STOPPED"].link_tpl == "#/s/02-03?wo_no={wo_no}"


def test_seed_idempotent_and_keeps_admin_edits(db):  # add_nt_rule: 다시 넣어도 오류 없고 01-24에서 고친 값은 지킨다
    with db() as s:
        r = _rules(s)["WO-LATE"]
        r.mail_yn = False
        r.title_tpl = "바꾼 제목"
        s.flush()
        s410_nt_rules.run(s)
        r2 = _rules(s)["WO-LATE"]
        assert r2.mail_yn is False and r2.title_tpl == "바꾼 제목" and len(_rules(s)) == 11
        r2.rule_name = "고친 이름"
        s410_nt_rules.run(s)
        assert _rules(s)["WO-LATE"].rule_name == "작업지시 늦음"  # 구조 값은 seed가 다시 맞춘다
