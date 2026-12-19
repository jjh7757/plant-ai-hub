"""알림 엔진: 묶기·본문·합치기·가림·보내기·대상 추출·수신 설정 (01 7.8절, 4.7절, 4.10절 견본).

시각은 `clock.freeze`로 고정한다. 규칙 코드는 `T-`로 시작하는 시험용이다(다른 문서의 규칙과 겹치지 않게).
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Forbidden, Invalid
from plant_common.mail import LogMailer, mailer, set_mailer

from pms.modules.sy import notify
from pms.modules.sy.models import NtItem, NtMail, NtRule, NtUserPref, SyUser
from pms.modules.sy.nt_mail import (NtStats, mail_text, parse_detail, preview, process_group, resend, run_daily, run_mail_send,
                                    send_test, weekly_today)
from pms.modules.sy.notify import list_user_prefs, mark_read, nt_put, save_user_prefs, unread_count
from pms.modules.sy.seed.s150_rules import add_rule
from pms.modules.sy.services import config, set_config, user_by_emp_no

DAY = date(2027, 1, 12)  # 화요일
NOON = datetime(2027, 1, 12, 9, 0, 0)

# 01 4.10절 김도윤이 받는 메일의 본문 (글자까지 같아야 한다). 시나리오를 한 달 앞당겨(2026-12-19) 2027-01-12 → 2026-12-12다.
# 설계서(`docs/설계/20-PMS/01-기본관리.md`)의 견본은 아직 옛 날짜라 `test_4_10_sample_in_the_design_doc_is_the_same_text`는 옛 견본과 견준다.
SAMPLE_DAY, SAMPLE_AT = date(2026, 12, 12), datetime(2026, 12, 12, 9, 0, 0)
SAMPLE = (
    "[PMS] 2026-12-12 오늘의 알림" + " " * 27 + "기준 2026-12-12 09:00\n"
    "김도윤님, 즉시 확인할 알림이 1건 있습니다.\n"
    "\n"
    "■ 공정 부적합(NCR) 발행 (높음)\n"
    "  [HRS-260202-001] 청솔복합 2단계 HRSG 제작 · NCR-2026-0031 2호기 고압 모듈\n"
    "  원주 용접부 RT 불합격(보수) — GR4 제작 점검 블로커\n"
    + " " * 34 + "(함께: 심각도 H 이슈 등록, GR 블로커 지정) [바로가기]\n"
    "\n"
    "알림 수신 설정: 내 프로필 > 알림 수신" + " " * 20 + "이 메일은 발신 전용입니다."
)


# ---------------------------------------------------------------- 도우미


def rule(db, cd, name="시험 알림", *, timing="일일", imp="보통", group="일일 알림 메일", mail=True, screen=True, mandatory=False,
         optout=False, sort_no=900, line="{task_name} 확인", title="[{site_name}] {task_name}", link="/t/{task_name}", block=None,
         extractor=None, phase=1):
    with db() as s:
        add_rule(s, cd, name, "01", timing, imp, group, mail=mail, screen=screen, mandatory=mandatory, optout=optout, extractor=extractor,
                 title_tpl=title, line_tpl=line, link_tpl=link, block_tpl=block, sort_no=sort_no, phase=phase)


def put(db, cd, users, *, key="k1", base=DAY, merge=None, imp=None, **params):
    params.setdefault("task_name", "작업")
    with db() as s:
        return nt_put(cd, users, {}, params, key, imp, merge, base_date=base, session=s)


def mails(db, user_seq=None, group=None):
    with db() as s:
        q = select(NtMail).order_by(NtMail.mail_seq)
        if user_seq is not None:
            q = q.where(NtMail.recipient_seq == user_seq)
        out = list(s.scalars(q))
        return [m for m in out if group is None or code_name(m.mail_group_cd) == group]


def items(db, cd=None, user_seq=None):
    with db() as s:
        q = select(NtItem).order_by(NtItem.item_seq)
        if cd:
            q = q.join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(NtRule.rule_cd == cd)
        if user_seq is not None:
            q = q.where(NtItem.recipient_seq == user_seq)
        return list(s.scalars(q))


def daily(db, base=DAY, at=NOON) -> NtStats:
    with clock.freeze(at), db() as s:
        return run_daily(s, base)


def single(db, at=NOON) -> NtStats:
    with clock.freeze(at), db() as s:
        return run_mail_send(s)


class FailingMailer(LogMailer):
    def __init__(self, fail_times=10**6):
        super().__init__()
        self.fail_times = fail_times
        self.calls = 0

    def send(self, mail):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise ConnectionError("SMTP 연결 거부")
        super().send(mail)


def set_grade(db, item_seq, grade):
    with db() as s:
        s.get(NtItem, item_seq).sec_grade_cd = code("1008", grade, session=s)


# ---------------------------------------------------------------- 4.10 견본


def _ncr_rules(db):
    rule(db, "T-MF-01", "공정 부적합(NCR) 발행", timing="즉시", imp="높음", sort_no=1,
         line="[{pjt_no}] {pjt_name} · {ncr_no} {title} — GR4 제작 점검 블로커", link="/ncr/{ncr_no}")
    rule(db, "T-IS-02", "심각도 H 이슈 등록", timing="즉시", imp="높음", sort_no=2, line="심각도 H 이슈 {ncr_no}", link="/ncr/{ncr_no}")
    rule(db, "T-IS-05", "GR 블로커 지정", timing="즉시", imp="높음", sort_no=3, line="GR 블로커 {ncr_no}", link="/ncr/{ncr_no}")


def _put_ncr(db, user):
    p = dict(pjt_no="HRS-260202-001", pjt_name="청솔복합 2단계 HRSG 제작", ncr_no="NCR-2026-0031",
             title="2호기 고압 모듈 원주 용접부 RT 불합격(보수)")
    for cd in ("T-MF-01", "T-IS-02", "T-IS-05"):
        put(db, cd, [user], key=f"{cd}:1", base=date(2026, 12, 11), merge="NCR:NCR-2026-0031", **p)


def _kim(db) -> int:
    with db() as s:
        return user_by_emp_no("150012", session=s)


def test_4_10_kim_doyun_daily_mail_matches_the_sample_to_the_letter(app, db):  # 01 4.10 견본
    _ncr_rules(db)
    kim = _kim(db)
    _put_ncr(db, kim)
    st = daily(db, SAMPLE_DAY, SAMPLE_AT)
    (m,) = [x for x in mails(db, kim) if x.subject == "[PMS] 2026-12-12 오늘의 알림"]  # 시연 seed가 만든 다른 날의 메일은 거른다
    assert mail_text(m.body_html) == SAMPLE
    assert m.subject == "[PMS] 2026-12-12 오늘의 알림" and code_name(m.mail_group_cd) == "일일 알림 메일"
    assert m.to_addr == "doyun.kim@example.local" and m.item_count == 3 and code_name(m.status_cd) == "발송"
    assert 'href="https://pms.example.local/ncr/NCR-2026-0031">[바로가기]</a>' in m.body_html  # 바로가기 = 시스템 주소 + 링크
    assert st.mails >= 1 and st.sent >= 1
    assert [mm.subject for mm in mailer().sent if mm.to == "doyun.kim@example.local"] == ["[PMS] 2026-12-12 오늘의 알림"]
    assert {code_name(i.mail_status_cd) for i in items(db, user_seq=kim) if i.mail_seq == m.mail_seq} == {"발송"}
    assert len([i for i in items(db, user_seq=kim) if i.mail_seq == m.mail_seq]) == 3  # 시연 seed가 쌓은 다른 알림은 거른다


def test_4_10_sample_in_the_design_doc_is_the_same_text():  # 설계서의 견본이 이 테스트의 견본과 같다
    doc = Path(__file__).resolve().parents[5] / "docs" / "설계" / "20-PMS" / "01-기본관리.md"
    if not doc.exists():
        pytest.skip("설계서 파일이 없다")
    text = doc.read_text(encoding="utf-8")
    m = re.search(r"김도윤이 받는 (2027-01-12|2026-12-12) 09:00 메일의 본문.*?```\n(.*?)\n```", text, re.S)
    old = m and m.group(1) == "2027-01-12"  # 설계서를 아직 옮기지 않았으면 옛 날짜·옛 프로젝트 번호로 견준다
    want = SAMPLE.replace("2026-12-12", "2027-01-12").replace("HRS-260202-001", "HRS-260302-001").replace("NCR-2026-0031", "NCR-2027-0031") if old else SAMPLE
    assert m is not None and m.group(2) == want


# ---------------------------------------------------------------- 묶기


def test_7_8_daily_sections_sorted_by_importance_then_sort_no_and_summary_counts_urgent_and_high(app, db, make_user):
    rule(db, "T-S1", "보통 알림 하나", imp="보통", sort_no=1)
    rule(db, "T-S2", "높음 알림 뒤", imp="높음", sort_no=20)
    rule(db, "T-S3", "높음 알림 앞", imp="높음", sort_no=10)
    rule(db, "T-S4", "긴급 알림", imp="긴급", sort_no=99)
    u = make_user("ntb1", ["GENERAL"], name="이시험")
    for cd in ("T-S1", "T-S2", "T-S3", "T-S4"):
        put(db, cd, [u], task_name=cd)
    put(db, "T-S3", [u], key="k2", task_name="T-S3 두번째")
    daily(db)
    (m,) = mails(db, u)
    text = mail_text(m.body_html)
    assert [x for x in re.findall(r"■ (.+?) \(", text)] == ["긴급 알림", "높음 알림 앞", "높음 알림 뒤", "보통 알림 하나"]  # 중요도 → sort_no
    assert text.splitlines()[1] == "이시험님, 즉시 확인할 알림이 4건 있습니다."  # 긴급·높음 줄 수(보통 1건 제외)
    assert text.count("[바로가기]") == 5 and "T-S3 두번째 확인" in text
    assert m.item_count == 5


def test_7_8_summary_without_urgent_lines_says_how_many_alerts(app, db, make_user):
    rule(db, "T-S5", "보통 알림", imp="보통")
    u = make_user("ntb2", ["GENERAL"], name="박시험")
    put(db, "T-S5", [u])
    daily(db)
    assert mail_text(mails(db, u)[0].body_html).splitlines()[1] == "박시험님, 오늘의 알림이 1건 있습니다."


def test_7_8_merge_key_merges_to_one_line_in_the_highest_rule_section_with_tags(app, db, make_user):
    rule(db, "T-M1", "낮은 규칙", imp="보통", sort_no=1)
    rule(db, "T-M2", "높은 규칙", imp="긴급", sort_no=50)
    rule(db, "T-M3", "중간 규칙", imp="높음", sort_no=5)
    u = make_user("ntb3", ["GENERAL"])
    for cd in ("T-M1", "T-M2", "T-M3"):
        put(db, cd, [u], merge="TASK:1", task_name=cd)
    daily(db)
    text = mail_text(mails(db, u)[0].body_html)
    assert re.findall(r"■ (.+?) \(", text) == ["높은 규칙"]  # 중요도가 가장 높은 규칙의 절에 한 줄만
    assert text.count("[바로가기]") == 1 and "T-M2 확인" in text and "T-M1 확인" not in text
    assert "(함께: 중간 규칙, 낮은 규칙) [바로가기]" in text  # 나머지 규칙 이름은 꼬리표(중요도 순)


def test_7_8_without_merge_key_nothing_is_merged(app, db, make_user):
    rule(db, "T-N1", "규칙 가", sort_no=1)
    rule(db, "T-N2", "규칙 나", sort_no=2)
    u = make_user("ntb4", ["GENERAL"])
    put(db, "T-N1", [u])
    put(db, "T-N2", [u])
    daily(db)
    text = mail_text(mails(db, u)[0].body_html)
    assert re.findall(r"■ (.+?) \(", text) == ["규칙 가", "규칙 나"] and "함께" not in text


def test_7_8_one_mail_per_recipient_and_group_and_screen_only_rules_are_not_mailed(app, db, make_user):
    rule(db, "T-O1", "화면만", mail=False)
    rule(db, "T-O2", "메일도")
    a, b = make_user("ntb5", ["GENERAL"]), make_user("ntb6", ["GENERAL"])
    put(db, "T-O1", [a, b])
    put(db, "T-O2", [a])
    daily(db)
    assert len(mails(db, a)) == 1 and mails(db, b) == []
    assert {code_name(i.mail_status_cd) for i in items(db, "T-O1")} == {"메일없음"}  # 규칙이 화면 알림만 쓴다


def test_7_8_single_group_mail_has_rule_title_and_one_line_with_link(app, db, make_user):
    rule(db, "T-W1", "즉시 단독", timing="즉시", imp="긴급", group="단독", title="[{site_name}] Over-run: {task_name}",
         line="{task_name}에 Over-run {days}일", link="/over/{task_name}")
    u = make_user("ntb7", ["GENERAL"])
    put(db, "T-W1", [u], task_name="2호기 용접", days=21)
    assert mails(db, u) == []  # 메일은 NT.MAIL.SEND가 보낸다
    st = single(db)
    (m,) = mails(db, u)
    assert m.subject == "[PMS] Over-run: 2호기 용접" and code_name(m.mail_group_cd) == "단독" and st.sent >= 1
    text = mail_text(m.body_html)
    assert text.splitlines()[0] == "2호기 용접에 Over-run 21일" and text.splitlines()[1].strip() == "[바로가기]"
    assert text.endswith("이 메일은 발신 전용입니다.") and "https://pms.example.local/over/2호기 용접" in m.body_html
    assert code_name(items(db, "T-W1")[0].mail_status_cd) == "발송"


def test_7_8_block_template_renders_table_rows_in_the_section(app, db, make_user):
    import json

    blk = json.dumps({"blocks": [{"title": "지연 작업 알림", "rows": "rows", "columns": [["프로젝트 코드", "pjt_no"], ["작업", "task_name"]]},
                                 {"title": "예정", "rows": "this_week", "columns": [["작업", "task_name"], ["승인자", "approver"]]}]},
                     ensure_ascii=False)
    rule(db, "T-B1", "블록 규칙", block=blk, line="[{pjt_no}] {task_name} 지연")
    u = make_user("ntb8", ["GENERAL"])
    put(db, "T-B1", [u], key="a", pjt_no="P-1", task_name="조립")
    put(db, "T-B1", [u], key="b", pjt_no="P-2", task_name="용접", this_week=[{"task_name": "RT", "approver": "정민아"}])
    daily(db)
    text = mail_text(mails(db, u)[0].body_html)
    assert "  ▸ 지연 작업 알림\n    프로젝트 코드 | 작업\n    P-1 | 조립\n    P-2 | 용접" in text  # 알림 하나가 표 한 줄(M1 꼴)
    assert "  ▸ 예정\n    작업 | 승인자\n    RT | 정민아" in text  # 목록 이름이 가리키는 행(M2 꼴)


# ---------------------------------------------------------------- 주간


def test_4_7_weekly_rules_and_weekly_mail_only_on_the_weekly_day(app, db, make_user, monkeypatch):
    import json

    blk = json.dumps({"blocks": [{"title": "이번 주 요약", "rows": "summary", "columns": [["지연 위험 작업", "risk_cnt"]]},
                                 {"title": "위험", "rows": "risk_rows", "columns": [["작업", "task_name"], ["상황", "delay_text"]]}]},
                     ensure_ascii=False)
    rule(db, "T-WK", "주간 보고", timing="주간", group="주간 업무 보고 메일", block=blk, line="", extractor="t_weekly")
    u = make_user("ntc1", ["GENERAL"], name="최주간")
    calls = []

    def ex(base):
        calls.append(base)
        return [([u], {}, {"summary": {"risk_cnt": 2}, "risk_rows": [{"task_name": "용접", "delay_text": "착수 1일 지연"}]}, "wk", None, None)]

    monkeypatch.setitem(notify.EXTRACTORS, "t_weekly", ex)
    with db() as s:
        assert weekly_today(s, date(2027, 1, 18)) and not weekly_today(s, DAY)
    daily(db, DAY)
    assert calls == [] and mails(db, u) == []  # 화요일에는 주간 규칙을 뽑지 않는다
    daily(db, date(2027, 1, 18), datetime(2027, 1, 18, 9, 0, 0))
    (m,) = mails(db, u, "주간 업무 보고 메일")
    assert calls == [date(2027, 1, 18)] and m.subject == "[PMS] 2027년 3주차 · 01.18~01.24 주간 업무 보고"
    text = mail_text(m.body_html).splitlines()
    assert text[0].startswith("2027년 3주차 · 01.18~01.24") and text[0].endswith("주간 업무 보고") and len(text[0]) == 69
    assert text[1] == "최주간님, 이번 주 업무 보고입니다. 지연 위험 작업 2건이 있습니다."
    assert "  ▸ 이번 주 요약\n    지연 위험 작업\n    2" in "\n".join(text) and "    용접 | 착수 1일 지연" in "\n".join(text)


def test_4_7_weekly_day_follows_the_setting(app, db):
    with db() as s:
        set_config("01.nt.weekly_day", "수", session=s)
        assert weekly_today(s, date(2027, 1, 13)) and not weekly_today(s, date(2027, 1, 18))


# ---------------------------------------------------------------- 합침(단독으로 이미 나감)


def test_7_8_merge_skip_when_the_same_key_already_went_out_as_a_single_mail(app, db, make_user):
    rule(db, "T-J1", "단독 규칙", timing="즉시", group="단독", sort_no=1)
    rule(db, "T-J2", "일일 규칙", timing="즉시", group="일일 알림 메일", sort_no=2)
    u = make_user("ntd1", ["GENERAL"])
    put(db, "T-J1", [u], merge="NCR:A")
    single(db)
    put(db, "T-J2", [u], merge="NCR:A")  # 뒤 알림
    other_day = put(db, "T-J2", [u], key="k2", merge="NCR:A", base=date(2027, 1, 11))  # 다른 날은 합치지 않는다
    daily(db)
    (late,) = [i for i in items(db, "T-J2") if i.base_date == DAY]
    assert code_name(late.mail_status_cd) == "건너뜀" and '"_skip": "합침"' in late.params and late.mail_seq is None
    assert late.screen_yn is True  # 화면 알림은 남는다
    kept = [i for i in items(db, "T-J2") if i.item_seq == other_day[0]][0]
    assert code_name(kept.mail_status_cd) == "발송"
    assert [m.subject for m in mails(db, u, "일일 알림 메일")] == ["[PMS] 2027-01-12 오늘의 알림"]  # 합친 알림 하나만 빠졌다
    assert mails(db, u, "일일 알림 메일")[0].item_count == 1


def test_7_8_two_singles_with_the_same_key_send_only_the_first(app, db, make_user):
    rule(db, "T-J3", "단독 가", timing="즉시", group="단독", sort_no=1)
    rule(db, "T-J4", "단독 나", timing="즉시", group="단독", sort_no=2)
    u = make_user("ntd2", ["GENERAL"])
    put(db, "T-J3", [u], merge="NCR:B")
    put(db, "T-J4", [u], merge="NCR:B")
    single(db)
    assert len(mails(db, u)) == 1
    assert [code_name(i.mail_status_cd) for i in items(db, user_seq=u)] == ["발송", "건너뜀"]


# ---------------------------------------------------------------- 가림


def _masked_text(db, u, grade, *, group="일일 알림 메일", kind_msg="비밀 작업"):
    cd = f"T-K{abs(hash((grade, group))) % 10000}"
    rule(db, cd, "가림 규칙", timing="즉시", group=group, line="[{pjt_no}] {task_name} 지연", title="[{site_name}] {pjt_no} {task_name}")
    (seq,) = put(db, cd, [u], pjt_no="HRS-9", task_name=kind_msg)
    set_grade(db, seq, grade)
    single(db) if group == "단독" else daily(db)
    (m,) = mails(db, u)
    return m


def test_7_8_mask_controlled_tech_grade_for_everyone(app, db, make_user):
    u = make_user("ntm1", ["GENERAL"])
    m = _masked_text(db, u, "통제기술")
    text = mail_text(m.body_html)
    assert "보안 등급 프로젝트 알림 1건 — 시스템에서 확인하세요\n" in text and "비밀 작업" not in text and "HRS-9" not in text
    assert "https://pms.example.local/notifications" in m.body_html and text.count("[바로가기]") == 1 and "■" not in text
    assert items(db, user_seq=u)[0].message == "[HRS-9] 비밀 작업 지연"  # 화면 알림은 가리지 않는다


def test_7_8_mask_partner_with_confidential_or_higher(app, db, make_user):
    partner = make_user("ntm2", ["GENERAL"], kind="협력업체")
    m = _masked_text(db, partner, "대외비")
    assert "보안 등급 프로젝트 알림 1건" in mail_text(m.body_html) and "비밀 작업" not in mail_text(m.body_html)


def test_7_8_no_mask_for_internal_user_with_confidential_or_partner_with_internal_grade(app, db, make_user):
    insider = make_user("ntm3", ["GENERAL"])
    assert "[HRS-9] 비밀 작업 지연" in mail_text(_masked_text(db, insider, "대외비").body_html)  # 내부 × 대외비 = 그대로(4.10)
    partner = make_user("ntm4", ["GENERAL"], kind="협력업체")
    assert "[HRS-9] 비밀 작업 지연" in mail_text(_masked_text(db, partner, "사내").body_html)  # 협력업체 × 사내 = 그대로


def test_7_8_mask_applies_to_single_mail_subject_and_body_too(app, db, make_user):
    u = make_user("ntm5", ["GENERAL"])
    m = _masked_text(db, u, "통제기술", group="단독")
    assert m.subject == "[PMS] 보안 등급 프로젝트 알림 1건" and "비밀 작업" not in m.body_html and "HRS-9" not in m.subject


def test_7_8_mask_keeps_other_lines_of_the_same_mail_visible(app, db, make_user):
    rule(db, "T-K1", "가림 규칙", sort_no=1, line="[{pjt_no}] {task_name}")
    u = make_user("ntm6", ["GENERAL"])
    (secret,) = put(db, "T-K1", [u], key="s", pjt_no="SEC", task_name="비밀")
    put(db, "T-K1", [u], key="o", pjt_no="OPEN", task_name="공개")
    set_grade(db, secret, "통제기술")
    daily(db)
    text = mail_text(mails(db, u)[0].body_html)
    assert "[OPEN] 공개" in text and "비밀" not in text and "보안 등급 프로젝트 알림 1건" in text


# ---------------------------------------------------------------- 보내기


def test_7_8_retry_after_5_10_20_minutes_then_failed_with_admin_notice(app, db, make_user):
    rule(db, "T-R1", "재시도 규칙", timing="즉시", group="단독")
    u = make_user("nte1", ["GENERAL"])
    (seq,) = put(db, "T-R1", [u])
    set_mailer(FailingMailer())
    t0 = NOON
    single(db, t0)
    (m,) = mails(db, u)
    assert (code_name(m.status_cd), m.try_count, m.next_try_at) == ("대기", 1, t0 + timedelta(minutes=5))
    assert "SMTP 연결 거부" in m.last_error
    single(db, t0 + timedelta(minutes=4))  # 아직 때가 아니다
    assert mails(db, u)[0].try_count == 1
    single(db, t0 + timedelta(minutes=5))
    m = mails(db, u)[0]
    assert (m.try_count, m.next_try_at) == (2, t0 + timedelta(minutes=15))  # 5 + 10
    single(db, t0 + timedelta(minutes=15))
    m = mails(db, u)[0]
    assert (m.try_count, m.next_try_at) == (3, t0 + timedelta(minutes=35))  # 15 + 20
    single(db, t0 + timedelta(minutes=35))
    m = mails(db, u)[0]
    assert (code_name(m.status_cd), m.try_count, m.next_try_at) == ("실패", 4, None)  # 처음 + 재시도 3번
    assert {code_name(i.mail_status_cd) for i in items(db, "T-R1")} == {"실패"}
    fail = items(db, "SY-MAIL-FAIL")  # 시스템 관리자에게 화면 알림(메일 아님)
    assert fail and all(i.screen_yn and code_name(i.mail_status_cd) == "메일없음" for i in fail)
    assert "nte1@example.invalid로 보내는 알림 메일이 4회 실패했습니다" in fail[0].message
    n = len(mailer().sent)
    single(db, t0 + timedelta(hours=3))  # 실패한 메일은 더 보내지 않는다
    assert len(mailer().sent) == n and len(items(db, "SY-MAIL-FAIL")) == len(fail)


def test_7_8_retry_count_follows_the_setting(app, db, make_user):
    with db() as s:
        set_config("01.nt.mail_retry", 1, session=s)
    rule(db, "T-R2", "재시도 규칙 둘", timing="즉시", group="단독")
    u = make_user("nte2", ["GENERAL"])
    put(db, "T-R2", [u])
    set_mailer(FailingMailer())
    single(db, NOON)
    single(db, NOON + timedelta(minutes=5))
    assert (code_name(mails(db, u)[0].status_cd), mails(db, u)[0].try_count) == ("실패", 2)


def test_7_8_retry_succeeds_and_resend_puts_a_failed_mail_back_in_the_queue(app, db, make_user):
    rule(db, "T-R3", "재발송 규칙", timing="즉시", group="단독")
    u = make_user("nte3", ["GENERAL"])
    put(db, "T-R3", [u])
    set_mailer(FailingMailer(fail_times=1))  # 한 번만 실패
    single(db, NOON)
    single(db, NOON + timedelta(minutes=5))
    m = mails(db, u)[0]
    assert (code_name(m.status_cd), m.try_count, m.sent_at, m.last_error) == ("발송", 2, NOON + timedelta(minutes=5), None)
    assert code_name(items(db, "T-R3")[0].mail_status_cd) == "발송"
    # 재발송: 실패 → 대기
    rule(db, "T-R4", "재발송 규칙 둘", timing="즉시", group="단독")
    put(db, "T-R4", [u])
    set_mailer(FailingMailer())
    for k in (0, 5, 15, 35):
        single(db, NOON + timedelta(hours=1, minutes=k))
    failed = [x for x in mails(db, u) if code_name(x.status_cd) == "실패"]
    assert len(failed) == 1
    with db() as s:
        assert resend(s, failed[0].mail_seq).try_count == 0
        with pytest.raises(Exception):
            resend(s, failed[0].mail_seq)  # 이제 실패가 아니다
    set_mailer(LogMailer())
    single(db, NOON + timedelta(hours=2))
    assert code_name(mails(db, u)[-1].status_cd) == "발송" and code_name(items(db, "T-R4")[0].mail_status_cd) == "발송"


def test_4_7_five_mail_states_wait_sent_failed_skipped_none(app, db, make_user):
    rule(db, "T-T1", "상태 규칙", timing="즉시", group="단독", optout=True)
    ok = make_user("ntf1", ["GENERAL"])
    gone = make_user("ntf2", ["GENERAL"])
    noaddr = make_user("ntf3", ["GENERAL"], email="")
    muted = make_user("ntf4", ["GENERAL"])
    with db() as s:
        rs = s.scalars(select(NtRule).where(NtRule.rule_cd == "T-T1")).one().rule_seq
        s.add(NtUserPref(user_seq=muted, rule_seq=rs, mail_yn=False, screen_yn=True))
    for u in (ok, gone, noaddr, muted):
        put(db, "T-T1", [u])
    assert {code_name(i.mail_status_cd) for i in items(db, "T-T1")} == {"대기", "메일없음", "건너뜀"}
    with db() as s:  # 넣은 뒤 계정이 잠겼다 → 묶을 때 건너뜀
        s.get(SyUser, gone).acct_status_cd = code("1006", "잠김", session=s)
    single(db)
    got = {i.recipient_seq: code_name(i.mail_status_cd) for i in items(db, "T-T1")}
    assert got == {ok: "발송", gone: "건너뜀", noaddr: "메일없음", muted: "건너뜀"}
    # 실패
    rule(db, "T-T2", "상태 규칙 둘", timing="즉시", group="단독")
    put(db, "T-T2", [ok])
    set_mailer(FailingMailer())
    for k in (0, 5, 15, 35):
        single(db, NOON + timedelta(hours=1, minutes=k))
    assert code_name(items(db, "T-T2")[0].mail_status_cd) == "실패"


def test_4_7_no_mail_for_stopped_or_locked_recipient_and_no_address(app, db, make_user):
    rule(db, "T-T3", "수신자 상태", imp="보통")
    stopped = make_user("ntf5", ["GENERAL"])
    put(db, "T-T3", [stopped])
    with db() as s:
        s.get(SyUser, stopped).acct_status_cd = code("1006", "중지", session=s)
    daily(db)
    assert mails(db, stopped) == [] and code_name(items(db, "T-T3")[0].mail_status_cd) == "건너뜀"


# ---------------------------------------------------------------- 대상 추출


def test_7_8_extractor_failure_is_a_warning_and_other_rules_continue(app, db, make_user, monkeypatch):
    rule(db, "T-X1", "추출 실패 규칙", extractor="t_boom", sort_no=1)
    rule(db, "T-X2", "추출 성공 규칙", extractor="t_ok", sort_no=2)
    u = make_user("ntg1", ["GENERAL"])

    def boom(base):
        nt_put("T-X1", [u], {}, {"task_name": "쓰고 터짐"}, "half")  # 일부를 넣고 터져도 되돌린다
        raise RuntimeError("추출 처리가 터졌다")

    monkeypatch.setitem(notify.EXTRACTORS, "t_boom", boom)
    monkeypatch.setitem(notify.EXTRACTORS, "t_ok", lambda base: [([u], {}, {"task_name": "정상"}, "ok1", None, None)])
    st = daily(db)
    assert any("T-X1" in w and "RuntimeError" in w for w in st.warnings) and not any("T-X2" in w for w in st.warnings)
    assert items(db, "T-X1") == [] and len(items(db, "T-X2")) == 1  # 실패한 처리의 일부 결과도 남지 않는다
    assert "정상 확인" in mail_text(mails(db, u)[0].body_html)


def test_7_8_extractor_is_found_by_the_extractor_column_first_then_by_rule_code(app, db, make_user, monkeypatch):
    rule(db, "T-X3", "이름으로 찾는 규칙", extractor="t_by_name", sort_no=1)
    rule(db, "T-X4", "코드로 찾는 규칙", extractor="t_not_registered", sort_no=2)
    rule(db, "T-X5", "처리 없는 규칙", extractor="t_missing", sort_no=3)
    rule(db, "T-X6", "둘 다 있으면 칸 이름이 먼저", extractor="t_first", sort_no=4)
    u = make_user("ntg2", ["GENERAL"])
    mk = lambda tag: (lambda base: [([u], {}, {"task_name": tag}, tag, None, None)])  # noqa: E731
    monkeypatch.setitem(notify.EXTRACTORS, "t_by_name", mk("이름"))
    monkeypatch.setitem(notify.EXTRACTORS, "T-X4", mk("코드"))
    monkeypatch.setitem(notify.EXTRACTORS, "t_first", mk("칸"))
    monkeypatch.setitem(notify.EXTRACTORS, "T-X6", mk("코드가 아님"))
    st = daily(db)
    assert st.warnings == []  # 등록된 처리가 없는 규칙은 조용히 건너뛴다
    text = mail_text(mails(db, u)[0].body_html)
    assert "이름 확인" in text and "코드 확인" in text and "칸 확인" in text and "코드가 아님" not in text
    assert items(db, "T-X5") == []


def test_7_8_rerun_of_the_same_batch_makes_no_duplicates(app, db, make_user, monkeypatch):
    rule(db, "T-X7", "다시 돌려도", extractor="t_again")
    u = make_user("ntg3", ["GENERAL"])
    monkeypatch.setitem(notify.EXTRACTORS, "t_again", lambda base: [([u], {}, {"task_name": "한 번만"}, "once", None, None)])
    first = daily(db)
    second = daily(db)
    assert first.put >= 1 and second.put == 0 and second.mails == 0  # 중복 키로 걸러지고 이미 보낸 알림은 다시 묶지 않는다
    assert len(items(db, "T-X7")) == 1 and len(mails(db, u)) == 1
    # 다음 날은 새 알림(기준일이 다르다)
    third = daily(db, date(2027, 1, 13), datetime(2027, 1, 13, 9, 0, 0))
    assert third.put >= 1 and len(items(db, "T-X7")) == 2 and len(mails(db, u)) == 2


def test_7_8_unfinished_waiting_items_are_gathered_by_a_later_batch(app, db, make_user):
    rule(db, "T-X8", "늦게 묶임")
    u = make_user("ntg4", ["GENERAL"])
    put(db, "T-X8", [u], base=date(2027, 1, 10))  # 그제 넣은 대기 알림
    assert daily(db).mails >= 1 and len(mails(db, u)) == 1
    put(db, "T-X8", [u], key="later", base=date(2027, 1, 13))  # 기준일 뒤의 알림은 이번 묶음에 넣지 않는다
    daily(db)
    assert len(mails(db, u)) == 1


def test_4_7_item_waits_when_no_mail_has_been_built(app, db, make_user):
    rule(db, "T-X9", "대기 상태")
    u = make_user("ntg5", ["GENERAL"])
    put(db, "T-X9", [u])
    assert code_name(items(db, "T-X9")[0].mail_status_cd) == "대기" and items(db, "T-X9")[0].mail_seq is None


# ---------------------------------------------------------------- 읽음·세기·수신 설정


def test_7_8_unread_count_counts_one_per_merge_key_and_read_marks_siblings(app, db, make_user):
    rule(db, "T-U1", "읽음 가", sort_no=1)
    rule(db, "T-U2", "읽음 나", sort_no=2)
    u, v = make_user("nth1", ["GENERAL"]), make_user("nth2", ["GENERAL"])
    a = put(db, "T-U1", [u], merge="NCR:Z", key="a")[0]
    put(db, "T-U2", [u], merge="NCR:Z", key="b")
    put(db, "T-U1", [u], key="c")  # 키 없음: 하나씩
    put(db, "T-U1", [u], key="d")
    other = put(db, "T-U1", [v], key="e")[0]
    with db() as s:
        assert unread_count(s, u) == 3 and unread_count(s, v) == 1  # 합친 둘은 1
    with db() as s:
        with pytest.raises(Forbidden):
            mark_read(s, u, [other])  # 남의 알림
    with db() as s:
        assert mark_read(s, u, [a]) == 2  # 같은 키의 안 읽은 줄도 함께
    with db() as s:
        assert unread_count(s, u) == 2
        assert mark_read(s, u, all_=True) == 2 and unread_count(s, u) == 0 and unread_count(s, v) == 1


def test_7_8_unread_count_ignores_screen_off_and_test_items(app, db, make_user):
    rule(db, "T-U3", "읽음 셋", screen=False)
    rule(db, "T-U4", "읽음 넷")
    u = make_user("nth3", ["GENERAL"])
    put(db, "T-U3", [u])
    (seq,) = put(db, "T-U4", [u])
    with db() as s:
        assert unread_count(s, u) == 1
        s.get(NtItem, seq).is_test = True
    with db() as s:
        assert unread_count(s, u) == 0


def test_5_2_user_prefs_list_and_save_only_optout_rules(app, db, make_user):
    rule(db, "T-P1", "끌 수 있는 규칙", optout=True, sort_no=1)
    rule(db, "T-P2", "끌 수 없는 규칙", optout=False, sort_no=2)
    rule(db, "T-P3", "필수 규칙", optout=True, mandatory=True, sort_no=3)
    u = make_user("nti1", ["GENERAL"])
    with db() as s:
        rows = {r["rule_cd"]: r for r in list_user_prefs(s, u)}
    assert "T-P1" in rows and "T-P2" not in rows  # optout가 켜진 규칙만
    assert rows["T-P1"]["mail_yn"] and rows["T-P1"]["screen_yn"]  # 행이 없으면 규칙 기본값
    with db() as s:
        assert save_user_prefs(s, u, [{"rule_cd": "T-P1", "mail_yn": False, "screen_yn": True}]) == 1
    with db() as s:
        r = {x["rule_cd"]: x for x in list_user_prefs(s, u)}["T-P1"]
        assert (r["mail_yn"], r["screen_yn"]) == (False, True)
        with pytest.raises(Invalid):
            save_user_prefs(s, u, [{"rule_cd": "T-P1", "mail_yn": True, "screen_yn": True}, {"rule_cd": "T-P2", "mail_yn": False,
                                                                                            "screen_yn": False}])
        with pytest.raises(Invalid):
            save_user_prefs(s, u, [{"rule_cd": "T-P3", "mail_yn": False, "screen_yn": False}])  # 필수 규칙은 끌 수 없다
    with db() as s:  # 거절한 묶음은 하나도 저장하지 않았다
        assert {x["rule_cd"]: x for x in list_user_prefs(s, u)}["T-P1"]["mail_yn"] is False
    put(db, "T-P1", [u])  # 설정이 nt_put에 반영된다
    assert code_name(items(db, "T-P1")[0].mail_status_cd) == "건너뜀"


# ---------------------------------------------------------------- 미리 보기·시험 발송


def test_5_9_preview_fills_templates_with_sample_values_and_test_send_goes_only_to_the_caller(app, db, make_user):
    rule(db, "T-V1", "미리 보기 규칙", timing="즉시", group="단독", title="[{site_name}] {pjt_no} {task_name}",
         line="[{pjt_no}] {task_name}이 {mystery} 중", link="/p/{pjt_seq}")
    me = make_user("ntj1", ["GENERAL"], name="시험자", email="tester@example.invalid")
    with db() as s:
        r = s.scalars(select(NtRule).where(NtRule.rule_cd == "T-V1")).one()
        pv = preview(s, r)
        assert pv["title"] == "[PMS] HRS-260202-001 2호기 고압 모듈 조립" and pv["line"] == "[HRS-260202-001] 2호기 고압 모듈 조립이 〈mystery〉 중"
        assert pv["link"] == "https://pms.example.local/p/1"
        m = send_test(s, r, s.get(SyUser, me))
        assert code_name(m.status_cd) == "발송" and m.to_addr == "tester@example.invalid" and m.subject.startswith("[시험] ")
        assert s.scalars(select(NtItem).where(NtItem.mail_seq == m.mail_seq)).one().is_test
    assert [x.to for x in mailer().sent] == ["tester@example.invalid"]  # 누른 사람에게만
    with db() as s:
        assert unread_count(s, me) == 0  # 시험 알림은 종에 나타나지 않는다
        assert mark_read(s, me, all_=True) == 0


def test_5_9_test_send_needs_an_email_and_failure_is_recorded(app, db, make_user):
    rule(db, "T-V2", "시험 둘", timing="즉시", group="단독")
    noaddr = make_user("ntj2", ["GENERAL"], email="")
    withaddr = make_user("ntj3", ["GENERAL"])
    with db() as s:
        r = s.scalars(select(NtRule).where(NtRule.rule_cd == "T-V2")).one()
        with pytest.raises(Invalid):
            send_test(s, r, s.get(SyUser, noaddr))
    set_mailer(FailingMailer())
    with db() as s:
        r = s.scalars(select(NtRule).where(NtRule.rule_cd == "T-V2")).one()
        m = send_test(s, r, s.get(SyUser, withaddr))
        assert code_name(m.status_cd) == "실패" and m.try_count == 1


# ---------------------------------------------------------------- 그 밖

def test_4_7_secrets_never_reach_mail_records(app, db, make_user):  # 7.10 비밀번호는 어느 기록에도 넣지 않는다
    from pms.modules.sy.org_sync import send_temp_password

    u = make_user("ntk1", ["GENERAL"])
    with db() as s:
        assert send_temp_password(s, s.get(SyUser, u), "SY-PW-RESET")
    st = single(db)  # 엔진이 이 알림(이미 발송 처리됨)을 다시 보내지 않는다
    assert st.mails == 0 and len([m for m in mailer().sent if m.to == "ntk1@example.invalid"]) == 1
    (rec,) = mails(db, u)
    assert "********" in rec.body_html and mailer().sent[-1].body.count("임시 비밀번호:") == 1
    assert parse_detail("넣은 알림 3건, 만든 메일 2통(발송 1, 실패 1, 재시도 0), 건너뜀 4건") == {
        "put": 3, "mails": 2, "sent": 1, "failed": 1, "retry": 0, "skipped": 4}
    assert code("1104", "대기") and config("01.nt.mail_retry") == 3
