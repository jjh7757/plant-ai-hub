"""01 7.12 알림 메일 — 단독 메일, 기록만·발송, 다시 보내기, 일일 메일, 합치기, 가림, 링크, 비밀 값 메일 (NT.MAIL.SEND, NT.DAILY)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock, mail
from plant_common.codes import code_name
from plant_common.jobs import run_task_now

from gw.modules.nt import mailing
from gw.modules.nt import services as nt
from gw.modules.nt.models import NtItem, NtMail, NtRule
from gw.modules.sy.models import SyJobRun
from gw.modules.sy.services import env_set

from tests.nt.conftest import PARAMS


def _send(db):
    with db() as s:
        return mailing.send_pending(s)


def test_single_mail_is_recorded_only_when_smtp_off_7_12(make_user, rule, put, items, mail_rows, db):  # 7.12 메일: nt.smtp_enabled가 꺼져 있으면 메일을 만들어 `기록만`
    u = make_user("a1")
    rule()
    put("AP-TST", [(u.user_seq, "결재자")])
    r = _send(db)
    assert r["made"] == 1 and r["sent"] == 1
    (m,) = mail_rows()
    assert code_name(m.status) == "기록만" and m.sent_at is None and m.to_addr == "a1@example.local" and m.item_count == 1
    assert m.subject == "[결재요청] 일반전표 0012" and "일반전표 0012" in m.body_html
    assert code_name(items("AP-TST")[0].mail_status) == "기록만"
    assert [x.to for x in mail.mailer().sent] == ["a1@example.local"]  # 기록 메일러에 맡긴다
    assert _send(db) == {"made": 0, "sent": 0, "failed": 0, "retried": 0}  # 다시 만들지 않는다


def test_single_mail_sent_when_smtp_on_7_12(make_user, rule, put, mail_rows, db):  # nt.smtp_enabled가 켜져 있으면 `발송`
    u = make_user("a1")
    rule()
    with db() as s:
        env_set("nt.smtp_enabled", "1", session=s)
    put("AP-TST", [(u.user_seq, "결재자")])
    _send(db)
    (m,) = mail_rows()
    assert code_name(m.status) == "발송" and m.sent_at is not None


def test_no_email_is_mail_none_7_12(make_user, rule, put, items, mail_rows, db):  # 이메일이 없으면 메일 상태 `메일없음`, 메일 행도 없다
    u = make_user("a1", email="")
    rule()
    put("AP-TST", [(u.user_seq, "결재자")])
    assert code_name(items()[0].mail_status) == "메일없음"
    _send(db)
    assert mail_rows() == []


def test_mail_retry_5_10_20_then_fail_alert_7_12(make_user, rule, put, items, mail_rows, db):  # 7.12 메일: 실패하면 5·10·20분 뒤 다시, 그래도 실패면 `실패`와 SY-MAIL-FAIL(화면)
    admin_user = make_user("sa1", ["SYSADMIN"])
    u = make_user("a1")
    rule()
    put("AP-TST", [(u.user_seq, "결재자")])

    class Boom:
        def send(self, m):
            raise OSError("연결 거부")

    mail.set_mailer(Boom())
    t0 = clock.now()
    with db() as s:
        mailing.send_pending(s, now=t0)
    (m,) = mail_rows()
    assert (code_name(m.status), m.try_count, m.next_try_at, m.last_error) == ("대기", 1, t0 + timedelta(minutes=5), "연결 거부")
    for wait, tries in ((5, 2), (10, 3)):  # 그 시각 전에는 다시 보내지 않고, 시각이 되면 다시 보낸다
        with db() as s:
            assert mailing.send_pending(s, now=m.next_try_at - timedelta(minutes=1))["retried"] == 0
        with db() as s:
            mailing.send_pending(s, now=m.next_try_at)
        (m,) = mail_rows()
        assert (m.try_count, m.next_try_at) == (tries, m.next_try_at) and code_name(m.status) == "대기"
    assert m.next_try_at == t0 + timedelta(minutes=5 + 10 + 20)
    with db() as s:
        mailing.send_pending(s, now=m.next_try_at)
    (m,) = mail_rows()
    assert (code_name(m.status), m.try_count, m.next_try_at) == ("실패", 4, None)
    fail = items("SY-MAIL-FAIL")
    assert admin_user.user_seq in {f.recipient_user_seq for f in fail}  # 시스템관리자 모두에게(설치 관리자 포함)
    assert all(code_name(f.role_cd) == "시스템관리자" for f in fail)
    assert code_name(items("AP-TST")[0].mail_status) == "실패"


def test_mail_retry_succeeds_later_7_12(make_user, rule, put, mail_rows, db):  # 다시 보내다 성공하면 그 상태로 끝난다
    u = make_user("a1")
    rule()
    put("AP-TST", [(u.user_seq, "결재자")])
    calls = []

    class Flaky:
        def send(self, m):
            calls.append(m)
            if len(calls) == 1:
                raise OSError("일시 오류")

    mail.set_mailer(Flaky())
    t0 = clock.now()
    with db() as s:
        mailing.send_pending(s, now=t0)
    with db() as s:
        assert mailing.send_pending(s, now=t0 + timedelta(minutes=5))["retried"] == 1
    (m,) = mail_rows()
    assert code_name(m.status) == "기록만" and m.try_count == 2 and m.last_error is None and len(calls) == 2


def test_link_is_base_url_plus_path_without_token_7_12(make_user, rule, put, mail_rows, db):  # 7.12 링크: sy.base_url + link_url, 토큰·개인 정보를 넣지 않는다
    u = make_user("a1")
    rule()
    with db() as s:
        env_set("sy.base_url", "https://gw.example.test", session=s)
    put("AP-TST", [(u.user_seq, "결재자")])
    _send(db)
    body = mail_rows()[0].body_html
    assert "https://gw.example.test/approval/docs/GW20270115-000003" in body and "token" not in body.lower()


def test_mail_masks_restricted_grade_7_12(make_user, rule, put, mail_rows, items, db):  # 7.12 가림: 통제기술이면 건수와 링크 하나만. 알림함 카드는 가리지 않는다
    u = make_user("a1")
    rule()
    put("AP-TST", [(u.user_seq, "결재자")], target={"sec_grade": "통제기술"})
    _send(db)
    (m,) = mail_rows()
    assert "보안 등급 알림 1건 — 그룹웨어에서 확인하세요" in m.body_html
    assert "일반전표" not in m.body_html and "금액 확인" not in m.body_html and "일반전표" not in m.subject
    assert "일반전표" in items()[0].card_json  # 화면 카드는 그대로


def test_mail_masks_opinion_lines_for_confidential_7_12(make_user, rule, put, mail_rows, items, db):  # 7.12 가림: 대외비면 라벨이 `의견`으로 끝나는 줄을 뺀다
    u = make_user("a1")
    rule()
    put("AP-TST", [(u.user_seq, "결재자")], target={"sec_grade": "대외비"})
    put("AP-TST", [(u.user_seq, "결재자")], dedup="D2", target={"sec_grade": "사내"})
    _send(db)
    confidential, internal = mail_rows()
    assert "일반전표" in confidential.body_html and "금액 확인 바람" not in confidential.body_html
    assert "금액 확인 바람" in internal.body_html
    assert "금액 확인 바람" in items()[0].card_json


def _daily_rule(rule, **kw):
    rule("AP-DLY", name="시험 일일 알림", timing="일일", mail_group="일일 알림 메일", title="(전자결재) 오래된 보류",
         head="[보류] {doc_title}", lines=[("문서 제목", "{doc_title}")], link="/approval/docs/{doc_id}",
         subject="보류 {doc_title}", params={"doc_title": "문서 제목", "doc_id": "문서 ID"}, **kw)


def test_daily_mail_bundles_per_person_sorted_by_importance_7_12(make_user, rule, put, mail_rows, items, db):  # 7.12 일일 메일: 사람마다 한 통, 절은 중요도 → 규칙 순서, 카드마다 [자세히 보기]
    u, v = make_user("a1"), make_user("a2")
    rule(importance="보통", sort_no=1)
    rule("AP-URG", name="시험 긴급", importance="높음", sort_no=2, mail_group="일일 알림 메일", title="(전자결재) 긴급",
         head="[긴급] {doc_title}", lines=[], link="/approval/docs/{doc_id}", subject="긴급", params={"doc_title": "t", "doc_id": "d"})
    _daily_rule(rule)
    # 일일 알림 메일 묶음이 아닌 단독 규칙은 건드리지 않는다
    put("AP-TST", [(u.user_seq, "결재자")])
    put("AP-DLY", [(u.user_seq, "결재자")], params={"doc_title": "보류 문서", "doc_id": "X1"}, dedup="H1")
    put("AP-DLY", [(u.user_seq, "결재자")], params={"doc_title": "보류 문서2", "doc_id": "X2"}, dedup="H2")
    put("AP-URG", [(u.user_seq, "결재자")], params={"doc_title": "긴급 문서", "doc_id": "X3"}, dedup="U1")
    put("AP-DLY", [(v.user_seq, "결재자")], params={"doc_title": "보류 문서", "doc_id": "X1"}, dedup="H1")
    with db() as s:
        r = mailing.send_daily(s)
    assert r["mails"] == 2 and r["items"] == 4
    rows = [m for m in mail_rows() if code_name(m.mail_group) == "일일 알림 메일"]
    assert [m.recipient_user_seq for m in rows] == [u.user_seq, v.user_seq] and [m.item_count for m in rows] == [3, 1]
    body = rows[0].body_html
    assert body.index("긴급 문서") < body.index("보류 문서")  # 높음이 보통보다 앞
    assert body.count("자세히 보기") == 3
    assert rows[0].subject.startswith("[") and "일일 알림 3건" in rows[0].subject
    assert {code_name(i.mail_status) for i in items("AP-DLY")} == {"기록만"}
    assert code_name(items("AP-TST")[0].mail_status) == "대기"  # 단독 알림은 NT.MAIL.SEND의 몫


def test_daily_mail_merges_same_merge_key_7_12(make_user, rule, put, mail_rows, db):  # 7.12 합치기: 같은 사람·같은 대상(merge_key)이면 일일 메일에서 한 카드로
    u = make_user("a1")
    _daily_rule(rule)
    rule("AP-DL2", name="시험 일일2", timing="일일", mail_group="일일 알림 메일", title="(전자결재) 오래된 반려",
         head="[반려] {doc_title}", lines=[("문서 제목", "{doc_title}"), ("사유", "{why}")], link="/approval/docs/{doc_id}",
         subject="반려", params={"doc_title": "t", "doc_id": "d", "why": "w"})
    put("AP-DLY", [(u.user_seq, "결재자")], params={"doc_title": "합칠 문서", "doc_id": "D9"}, dedup="a", merge_key="DOC:D9")
    put("AP-DL2", [(u.user_seq, "결재자")], params={"doc_title": "합칠 문서", "doc_id": "D9", "why": "서류 미비"}, dedup="b",
        merge_key="DOC:D9")
    with db() as s:
        mailing.send_daily(s)
    (m,) = mail_rows()
    assert m.item_count == 2 and m.body_html.count("자세히 보기") == 1  # 두 알림 한 카드
    assert "서류 미비" in m.body_html and "함께 온 알림" in m.body_html


def test_daily_mail_restricted_items_are_counted_only_7_12(make_user, rule, put, mail_rows, db):  # 7.12 가림: 일일 메일에서도 통제기술은 건수와 링크 하나
    u = make_user("a1")
    _daily_rule(rule)
    put("AP-DLY", [(u.user_seq, "결재자")], params={"doc_title": "비밀 문서", "doc_id": "S1"}, dedup="s1",
        target={"sec_grade": "통제기술"})
    put("AP-DLY", [(u.user_seq, "결재자")], params={"doc_title": "일반 문서", "doc_id": "S2"}, dedup="s2")
    with db() as s:
        mailing.send_daily(s)
    (m,) = mail_rows()
    assert "비밀 문서" not in m.body_html and "일반 문서" in m.body_html and "보안 등급 알림 1건" in m.body_html


def test_secret_mail_masks_record_but_sends_real_body_7_12_7_4(make_user, db, mail_rows):  # 7.12: 인증번호·링크는 메일 기록에 남기지 않는다(7.4: "(설정 링크 — 메일에서만 보입니다)")
    u = make_user("a1")
    with db() as s:
        mailing.send_secret_mail("SY-ACCOUNT-NEW", u.user_seq, "a1@example.local", "[회사] 링크",
                                 "아래 링크\nhttps://gw.test/setup#TOKEN123\n끝", secrets={
                                     "https://gw.test/setup#TOKEN123": mailing.SECRET_MASKS["link"], "TOKEN123": "(가림)"},
                                 session=s)
    (m,) = mail_rows()
    assert "TOKEN123" not in m.body_html and "(설정 링크 — 메일에서만 보입니다)" in m.body_html
    assert code_name(m.status) == "기록만" and m.item_count == 0
    assert "TOKEN123" in mail.mailer().sent[-1].body  # 받는 사람에게는 그대로


def test_nt_mail_send_job_runs_and_records_7_15(make_user, rule, put, db, mail_rows):  # 4.7: NT.MAIL.SEND 작업이 실행 기록을 남기고 메일을 보낸다
    u = make_user("a1")
    rule()
    put("AP-TST", [(u.user_seq, "결재자")])
    run_seq = run_task_now("NT.MAIL.SEND")
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert code_name(run.gw_result) == "성공" and run.processed_count == 1
    assert mail_rows()[0].job_run_seq == run_seq
