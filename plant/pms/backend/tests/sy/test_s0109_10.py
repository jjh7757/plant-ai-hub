"""01-09 알림 규칙(알림 설정)과 01-10 알림 발송 기록 (01 5.9·5.10절)."""

from __future__ import annotations

import io
import json
from datetime import datetime, timedelta

from openpyxl import load_workbook
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.jobs import run_job
from plant_common.mail import LogMailer, mailer, set_mailer

from pms.modules.sy.models import NtItem, NtMail, NtRule, SyAuditLog, SyJob, SyJobRun, SyUser
from pms.modules.sy.nt_mail import mail_text

from .test_nt_engine import DAY, NOON, FailingMailer, daily, items, mails, put, rule, single

R = "/api/v1/pms/sy/01-09"
L = "/api/v1/pms/sy/01-10"


def rule_row(db, cd) -> NtRule:
    with db() as s:
        r = s.scalars(select(NtRule).where(NtRule.rule_cd == cd)).one()
        s.expunge(r)
        return r


def audits(db, label_part):
    with db() as s:
        return [a for a in s.scalars(select(SyAuditLog).where(SyAuditLog.event_cd == code("1014", "알림규칙변경")).order_by(SyAuditLog.audit_seq))
                if label_part in a.target_label]


def listed(admin, **cond):
    r = admin.post(f"{R}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()


def row_of(res, cd):
    return next(r for r in res["sheets"]["rules"]["rows"] if r["rule_cd"] == cd)


# ---------------------------------------------------------------- 01-09


def test_5_9_definition_has_the_spec_items(admin):
    d = admin.get(f"{R}/def").json()["def"]
    assert d["name"] == "알림 규칙" and d["menu_cd"] == "SET10" and d["buttons"] == ["query", "save"]
    assert [b["label"] for b in d["badges"]] == ["즉시", "일일", "주간", "사용 안 함", "전체"]
    assert [c["label"] for c in d["cond"]] == ["담당 문서", "발송 시점", "사용"]
    cols = [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert cols == ["규칙코드", "알림 이름", "담당 문서", "발송 시점", "중요도", "메일 묶음", "메일", "화면", "수신자", "필수",
                    "수신자가 끌 수 있음", "사용", "차수", "마지막 발송일시"]
    readonly = {c["label"] for c in d["sheets"][0]["columns"] if c.get("readonly")}
    assert {"규칙코드", "알림 이름", "담당 문서", "발송 시점", "메일 묶음", "수신자", "필수", "차수", "마지막 발송일시"} <= readonly
    assert not {"중요도", "메일", "화면", "수신자가 끌 수 있음", "사용"} & readonly
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == [
        "규칙코드", "알림 이름", "제목 틀", "줄 틀", "블록 틀", "링크 틀", "틀에 쓸 수 있는 값 이름", "대상 추출 처리"]
    assert [a["label"] for a in d["actions"]] == ["미리 보기", "시험 발송"] and d["layout"]["left"] == ["rules"]


def test_5_9_only_system_admins_open_the_screen(make_user, login_as):
    make_user("ntu1", ["GENERAL"])
    assert login_as("ntu1").get(f"{R}/def").status_code == 403
    assert login_as("ntu1").get(f"{L}/def").status_code == 403


def test_5_9_query_lists_rules_with_badges_and_filters(admin, db):
    res = listed(admin)
    rows = res["sheets"]["rules"]["rows"]
    codes_ = [r["rule_cd"] for r in rows]
    assert {"SY-ACCOUNT-NEW", "SY-MAIL-FAIL", "IF-FAILED"} <= set(codes_) and len(codes_) == len(set(codes_))
    b = res["badges"]
    assert b["all"] == len(rows) and b["imm"] + b["daily"] + b["weekly"] == b["all"] and b["off"] == sum(1 for r in rows if not r["use_yn"])
    only01 = listed(admin, owner_doc="01")
    assert {r["owner_doc"] for r in only01["sheets"]["rules"]["rows"]} == {"01"} and only01["badges"]["all"] < b["all"] + 1
    daily_rows = listed(admin, timing_cd=code("1101", "일일"))["sheets"]["rules"]["rows"]
    assert daily_rows and {r["timing_cd"] for r in daily_rows} == {code("1101", "일일")}
    assert listed(admin, use_yn="0")["sheets"]["rules"]["rows"] == [] or all(not r["use_yn"] for r in listed(admin, use_yn="0")["sheets"]["rules"]["rows"])
    badge_conds = {x["id"]: x["cond"] for x in admin.get(f"{R}/def").json()["def"]["badges"]}
    assert badge_conds["off"] == {"timing_cd": None, "use_yn": "0"} and badge_conds["imm"]["timing_cd"] == code("1101", "즉시")


def test_5_9_query_with_key_gives_the_detail_head(admin):
    seq = row_of(listed(admin), "SY-MAIL-FAIL")["rule_seq"]
    r = admin.post(f"{R}/query", json={"cond": {}, "key": {"rule_seq": seq}, "from": "rules"}).json()
    h = r["head"]
    assert h["rule_cd"] == "SY-MAIL-FAIL" and h["title_tpl"] == "알림 메일 발송 실패" and "{to_addr}" in h["line_tpl"]
    assert h["param_desc"] == "to_addr, try_count, error" and h["extractor"] is None
    assert admin.post(f"{R}/query", json={"cond": {}, "key": {"rule_seq": 999999}}).status_code == 404


def test_5_9_rule_1_4_save_changes_editable_values_and_audits_before_after(admin, db, make_user):
    rule(db, "T-E1", "고칠 규칙", timing="즉시", imp="보통", mail=True, screen=True, optout=False)
    res = listed(admin)
    row = row_of(res, "T-E1")
    changed = {**row, "_state": "U", "importance_cd": code("1102", "긴급"), "mail_yn": False, "optout_yn": True, "screen_yn": True}
    r = admin.post(f"{R}/save", json={"sheets": {"rules": [changed]}})
    assert r.status_code == 200, r.text
    now = rule_row(db, "T-E1")
    assert (code_name(now.importance_cd), now.mail_yn, now.optout_yn, now.use_yn) == ("긴급", False, True, True)
    (a,) = audits(db, "T-E1")
    before, after = json.loads(a.before_val), json.loads(a.after_val)
    assert before == {"importance": "보통", "mail_yn": True, "optout_yn": False} and after == {"importance": "긴급", "mail_yn": False,
                                                                                            "optout_yn": True}
    assert a.target_table == "nt_rule" and a.actor_label  # 처리자도 남는다
    # 바뀐 값은 이후 알림에 쓰인다
    u = make_user("ntu2", ["GENERAL"])
    put(db, "T-E1", [u])
    assert code_name(items(db, "T-E1")[0].importance_cd) == "긴급" and code_name(items(db, "T-E1")[0].mail_status_cd) == "메일없음"
    # 같은 값으로 다시 저장하면 감사 기록이 늘지 않는다
    admin.post(f"{R}/save", json={"sheets": {"rules": [{**row_of(listed(admin), "T-E1"), "_state": "U"}]}})
    assert len(audits(db, "T-E1")) == 1


def test_5_9_rule_1_fixed_columns_are_not_changed_by_a_request(admin, db):
    rule(db, "T-E2", "고정 규칙", timing="즉시", imp="높음", group="단독", mandatory=False, extractor="x_keep")
    row = row_of(listed(admin), "T-E2")
    evil = {**row, "_state": "U", "timing_cd": code("1101", "주간"), "mail_group_cd": code("1103", "일일 알림 메일"), "mandatory_yn": True,
            "recipient_desc": "바꿈", "rule_cd": "T-HACK", "owner_doc": "09", "phase": 2, "extractor": "bad"}
    assert admin.post(f"{R}/save", json={"sheets": {"rules": [evil]}}).status_code == 200
    now = rule_row(db, "T-E2")
    assert (code_name(now.timing_cd), code_name(now.mail_group_cd), now.mandatory_yn, now.rule_cd, now.owner_doc, now.phase,
            now.extractor) == ("즉시", "단독", False, "T-E2", "01", 1, "x_keep")
    assert audits(db, "T-E2") == []  # 아무것도 바뀌지 않았다


def test_5_9_rule_2_mandatory_rules_cannot_change_use_or_optout(admin, db):
    row = row_of(listed(admin), "IF-FAILED")  # 01 seed: 필수
    assert row["mandatory_yn"] is True and row["use_yn"] is True
    r = admin.post(f"{R}/save", json={"sheets": {"rules": [{**row, "_state": "U", "use_yn": False}]}})
    assert r.status_code == 422 and any(e["field"] == "use_yn" for e in r.json()["errors"]), r.text
    r = admin.post(f"{R}/save", json={"sheets": {"rules": [{**row, "_state": "U", "optout_yn": True}]}})
    assert r.status_code == 422 and any(e["field"] == "optout_yn" for e in r.json()["errors"])
    now = rule_row(db, "IF-FAILED")
    assert now.use_yn and not now.optout_yn
    # 필수 규칙의 중요도·메일은 바꿀 수 있다
    assert admin.post(f"{R}/save", json={"sheets": {"rules": [{**row, "_state": "U", "importance_cd": code("1102", "긴급")}]}}).status_code == 200
    assert code_name(rule_row(db, "IF-FAILED").importance_cd) == "긴급"
    # 필수가 아닌 규칙은 끌 수 있고 꺼진 규칙은 알림을 만들지 않는다(7.8절 넣기 1)
    rule(db, "T-E3", "끌 규칙", timing="즉시")
    admin.post(f"{R}/save", json={"sheets": {"rules": [{**row_of(listed(admin), "T-E3"), "_state": "U", "use_yn": False}]}})
    assert rule_row(db, "T-E3").use_yn is False and listed(admin)["badges"]["off"] >= 1


def test_5_9_rows_cannot_be_added_or_deleted_and_stale_edit_conflicts(admin, db):
    rule(db, "T-E4", "낙관적 잠금", timing="즉시")
    row = row_of(listed(admin), "T-E4")
    assert admin.post(f"{R}/save", json={"sheets": {"rules": [{"_state": "A", "rule_cd": "NEW", "rule_name": "x", "importance_cd": code("1102", "보통")}]}}
                      ).status_code == 422
    assert admin.post(f"{R}/save", json={"sheets": {"rules": [{**row, "_state": "D"}]}}).status_code == 422
    stale = {**row, "_state": "U", "mail_yn": False, "updated_at": "2020-01-01T00:00:00"}
    assert admin.post(f"{R}/save", json={"sheets": {"rules": [stale]}}).status_code == 409
    assert rule_row(db, "T-E4").mail_yn is True


def test_5_9_head_saves_templates_with_validation_and_audit(admin, db):
    rule(db, "T-E5", "틀 규칙", timing="즉시", title="제목 {task_name}", line="줄 {task_name}", link="/a/{task_name}")
    seq = row_of(listed(admin), "T-E5")["rule_seq"]
    head = admin.post(f"{R}/query", json={"cond": {}, "key": {"rule_seq": seq}, "from": "rules"}).json()["head"]
    blk = json.dumps({"blocks": [{"title": "표", "rows": "rows", "columns": [["작업", "task_name"]]}]}, ensure_ascii=False)
    ok = {**head, "title_tpl": "새 제목 {task_name}", "line_tpl": "새 줄 {task_name}", "link_tpl": "/b/{task_name}", "block_tpl": blk,
          "param_desc": "건드림", "extractor": "건드림"}
    r = admin.post(f"{R}/save", json={"head": ok})
    assert r.status_code == 200, r.text
    now = rule_row(db, "T-E5")
    assert (now.title_tpl, now.line_tpl, now.link_tpl, now.block_tpl) == ("새 제목 {task_name}", "새 줄 {task_name}", "/b/{task_name}", blk)
    assert now.param_desc == "" and now.extractor is None  # 값 이름 목록·추출 처리는 고칠 수 없다
    (a,) = audits(db, "T-E5")
    assert set(json.loads(a.after_val)) == {"title_tpl", "line_tpl", "link_tpl", "block_tpl"}
    fresh = admin.post(f"{R}/query", json={"cond": {}, "key": {"rule_seq": seq}, "from": "rules"}).json()["head"]
    for bad in ({"line_tpl": ""}, {"block_tpl": "이건 JSON이 아니다"}, {"block_tpl": '{"blocks": [{"title": "x"}]}'}, {"title_tpl": "가" * 201},
                {"line_tpl": "가" * 501}, {"link_tpl": "가" * 301}):
        r = admin.post(f"{R}/save", json={"head": {**fresh, **bad}})
        assert r.status_code == 422, (bad, r.text)
        assert r.json()["errors"][0]["field"] in bad
    assert rule_row(db, "T-E5").line_tpl == "새 줄 {task_name}"
    cleared = admin.post(f"{R}/save", json={"head": {**fresh, "block_tpl": ""}})
    assert cleared.status_code == 200 and rule_row(db, "T-E5").block_tpl is None


def test_5_9_rule_3_preview_fills_sample_values_without_changing_anything(admin, db):
    rule(db, "T-E6", "미리 보기", timing="즉시", title="[{site_name}] {pjt_no}", line="{task_name} {days}일", link="/x/{pjt_seq}",
         block=json.dumps({"blocks": [{"title": "표", "rows": "rows", "columns": [["작업", "task_name"], ["일수", "days"]]}]}, ensure_ascii=False))
    seq = row_of(listed(admin), "T-E6")["rule_seq"]
    r = admin.post(f"{R}/actions/preview", json={"key": {"rule_seq": seq}, "rows": []})
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert res["title"] == "[PMS] HRS-260202-001" and res["line"] == "2호기 고압 모듈 조립 21일" and res["link"] == "https://pms.example.local/x/1"
    assert res["blocks"] == [{"title": "표", "columns": ["작업", "일수"]}] and "제목: [PMS] HRS-260202-001" in r.json()["message"]
    assert items(db, "T-E6") == [] and audits(db, "T-E6") == []
    assert admin.post(f"{R}/actions/preview", json={"key": None, "rows": []}).status_code == 422


def test_5_9_rule_3_test_send_goes_to_the_caller_only_and_is_marked_as_test(db, make_user, login_as):
    rule(db, "T-E7", "시험 발송", timing="즉시", group="단독", title="[{site_name}] 시험 {task_name}", line="{task_name} 줄")
    me = make_user("ntu3", ["SYSADMIN"], email="me@example.invalid", name="관리자 갑")
    other = make_user("ntu4", ["SYSADMIN"], email="other@example.invalid")
    c = login_as("ntu3")
    seq = row_of(c.post(f"{R}/query", json={"cond": {}}).json(), "T-E7")["rule_seq"]
    n = len(mailer().sent)
    r = c.post(f"{R}/actions/test_send", json={"key": {"rule_seq": seq}, "rows": []})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["sent"] is True and "me***" not in r.json()["message"] and "@example.invalid로 보냈습니다" in r.json()["message"]
    sent = mailer().sent[n:]
    assert [m.to for m in sent] == ["me@example.invalid"] and sent[0].subject.startswith("[시험] ") and "시험 {task_name}" not in sent[0].subject
    (it,) = items(db, "T-E7")
    assert it.is_test and it.recipient_seq == me and it.screen_yn is False and it.created_src == f"user:{me}" and items(db, user_seq=other) == []
    assert code_name(mails(db, me)[-1].status_cd) == "발송" and mails(db, other) == []


def test_5_9_test_send_without_email_is_refused_and_a_mail_server_failure_is_recorded(db, make_user, login_as):
    rule(db, "T-E8", "시험 발송 둘", timing="즉시", group="단독")
    make_user("ntu6", ["SYSADMIN"], email="a@example.invalid")
    make_user("ntu7", ["SYSADMIN"], email="down@example.invalid")
    c6, c7 = login_as("ntu6"), login_as("ntu7")  # 2단계 인증 대상은 이메일이 있어야 로그인한다
    seq = row_of(c6.post(f"{R}/query", json={"cond": {}}).json(), "T-E8")["rule_seq"]
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.login_id == "ntu6")).one().email = ""
    r = c6.post(f"{R}/actions/test_send", json={"key": {"rule_seq": seq}, "rows": []})
    assert r.status_code == 422 and "이메일" in r.json()["message"] and items(db, "T-E8") == []
    set_mailer(FailingMailer())
    r = c7.post(f"{R}/actions/test_send", json={"key": {"rule_seq": seq}, "rows": []})
    assert r.status_code == 200 and r.json()["result"]["sent"] is False and "보내지 못했습니다" in r.json()["message"]
    (m,) = [x for x in mails(db) if x.to_addr == "down@example.invalid"]
    assert code_name(m.status_cd) == "실패" and items(db, "T-E8")[0].is_test


# ---------------------------------------------------------------- 01-10


def run_job_at(db, task, at, **kw):
    with db() as s:
        seq = s.scalars(select(SyJob.job_seq).where(SyJob.task_name == task)).one()
    with clock.freeze(at):
        return run_job(seq, now=at, **kw)


def q10(admin, **cond):
    r = admin.post(f"{L}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def test_5_10_definition_has_three_sub_tabs_with_per_tab_conditions(admin):
    d = admin.get(f"{L}/def").json()["def"]
    assert d["name"] == "알림 발송 기록" and d["menu_cd"] == "SET10"
    assert [(t["id"], t["label"]) for t in d["tabs"]] == [("batch", "배치 실행"), ("mail", "메일"), ("item", "알림")]
    by_tab = {}
    for c in d["cond"]:
        by_tab.setdefault(c["tab"], []).append(c["label"])
    assert by_tab["batch"] == ["실행일자(부터)", "실행일자(까지)"]
    assert by_tab["mail"] == ["발송일자(부터)", "발송일자(까지)", "수신자", "메일 묶음", "상태"]
    assert by_tab["item"] == ["생성일자(부터)", "생성일자(까지)", "규칙", "수신자", "프로젝트", "메일 상태"]
    cols = {s["id"]: [c["label"] for c in s["columns"] if not c.get("hidden")] for s in d["sheets"]}
    assert cols["batch"] == ["기준일", "예약명", "시작", "종료", "선행 대기(분)", "넣은 알림 수", "만든 메일 수", "발송", "실패", "건너뜀", "결과"]
    assert cols["mail"] == ["대기일시", "발송일시", "수신자", "받는 주소", "메일 묶음", "제목", "알림 수", "상태", "시도횟수", "마지막 오류"]
    assert cols["item"] == ["생성일시", "규칙", "수신자", "프로젝트", "문구", "중요도", "화면 읽음일시", "메일 상태", "메일 번호", "넣은 곳", "시험"]
    assert [a["label"] for a in d["actions"]] == ["다시 실행", "재발송", "본문 보기"]


def test_5_10_batch_tab_shows_runs_with_counts_and_filters_by_date(admin, db, make_user):
    rule(db, "T-F1", "배치 규칙 일일")
    rule(db, "T-F2", "배치 규칙 단독", timing="즉시", group="단독")
    u = make_user("ntv1", ["GENERAL"])
    put(db, "T-F1", [u])
    put(db, "T-F2", [u])
    now = datetime.now().replace(microsecond=0)
    run_job_at(db, "NT.MAIL.SEND", now)
    run_job_at(db, "NT.DAILY", now + timedelta(minutes=1))
    rows = q10(admin, run_from=now.date().isoformat(), run_to=now.date().isoformat())["batch"]["rows"]
    daily_row = next(r for r in rows if r["task_name"] == "NT.DAILY")
    send_row = next(r for r in rows if r["task_name"] == "NT.MAIL.SEND")
    assert daily_row["base_date"] == now.date().isoformat() and daily_row["mail_cnt"] >= 1 and daily_row["sent_cnt"] >= 1
    assert daily_row["failed_cnt"] == 0 and daily_row["put_cnt"] >= 0 and code_name(daily_row["result_cd"]) == "성공" and daily_row["wait_min"] == 0
    assert send_row["mail_cnt"] == 1 and send_row["sent_cnt"] == 1
    assert {r["task_name"] for r in rows} <= {"NT.DAILY", "NT.MAIL.SEND"}  # 이 두 작업만
    far = (now + timedelta(days=30)).date().isoformat()
    assert q10(admin, run_from=far, run_to=far)["batch"]["rows"] == []


def test_5_10_mail_tab_filters_and_shows_failures_with_last_error(admin, db, make_user):
    rule(db, "T-F3", "메일 탭 규칙", timing="즉시", group="단독")
    good, bad = make_user("ntv2", ["GENERAL"], name="받은이"), make_user("ntv3", ["GENERAL"], name="못받은이")
    put(db, "T-F3", [good])
    single(db)
    put(db, "T-F3", [bad], key="2")
    set_mailer(FailingMailer())
    for k in (0, 5, 15, 35):
        single(db, NOON + timedelta(hours=1, minutes=k))
    rows = q10(admin, mail_user="못받은이")["mail"]["rows"]
    assert len(rows) == 1 and code_name(rows[0]["status_cd"]) == "실패" and rows[0]["try_count"] == 4 and "SMTP 연결 거부" in rows[0]["last_error"]
    assert rows[0]["to_addr"] == "ntv3@example.invalid" and rows[0]["item_count"] == 1 and rows[0]["recipient_nm"] == "못받은이"
    assert {r["recipient_nm"] for r in q10(admin, mail_status_cd=code("1104", "발송"))["mail"]["rows"]} >= {"받은이"}
    assert all(code_name(r["mail_group_cd"]) == "단독" for r in q10(admin, mail_group_cd=code("1103", "단독"))["mail"]["rows"])
    assert q10(admin, mail_group_cd=code("1103", "주간 업무 보고 메일"))["mail"]["rows"] == []


def test_5_10_resend_puts_failed_mails_back_and_refuses_the_rest(admin, db, make_user):
    rule(db, "T-F4", "재발송 규칙", timing="즉시", group="단독")
    u = make_user("ntv4", ["GENERAL"])
    put(db, "T-F4", [u])
    set_mailer(FailingMailer())
    for k in (0, 5, 15, 35):
        single(db, NOON + timedelta(minutes=k))
    (m,) = mails(db, u)
    assert code_name(m.status_cd) == "실패"
    r = admin.post(f"{L}/actions/resend", json={"rows": [{"mail_seq": m.mail_seq}]})
    assert r.status_code == 200 and "1통" in r.json()["message"], r.text
    again = mails(db, u)[0]
    assert (code_name(again.status_cd), again.try_count) == ("대기", 0) and code_name(items(db, "T-F4")[0].mail_status_cd) == "대기"
    assert admin.post(f"{L}/actions/resend", json={"rows": [{"mail_seq": m.mail_seq}]}).status_code == 409  # 이제 실패가 아니다
    assert admin.post(f"{L}/actions/resend", json={"rows": []}).status_code == 422
    set_mailer(LogMailer())
    single(db, datetime.now().replace(microsecond=0) + timedelta(minutes=1))  # 다음 NT.MAIL.SEND가 보낸다
    assert code_name(mails(db, u)[0].status_cd) == "발송"


def test_5_10_body_view_shows_the_sent_body_already_masked(admin, db, make_user):
    rule(db, "T-F5", "본문 규칙", line="[{pjt_no}] {task_name}")
    u = make_user("ntv5", ["GENERAL"])
    (seq,) = put(db, "T-F5", [u], pjt_no="SEC-9", task_name="비밀 작업")
    with db() as s:
        s.get(NtItem, seq).sec_grade_cd = code("1008", "통제기술", session=s)
    daily(db)
    (m,) = mails(db, u)
    r = admin.post(f"{L}/actions/body", json={"rows": [{"mail_seq": m.mail_seq}]})
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert res["subject"] == m.subject and res["status"] == "발송" and "보안 등급 프로젝트 알림 1건" in res["text"]
    assert "비밀 작업" not in res["text"] and "비밀 작업" not in res["html"] and res["text"] == mail_text(m.body_html)
    assert admin.post(f"{L}/actions/body", json={"rows": []}).status_code == 422
    assert admin.post(f"{L}/actions/body", json={"rows": [{"mail_seq": 999999}]}).status_code == 404


def test_5_10_item_tab_shows_where_each_alert_came_from(admin, db, make_user):
    rule(db, "T-F6", "알림 탭 규칙", timing="즉시", line="{task_name}")
    u = make_user("ntv6", ["GENERAL"], name="수신 가")
    me = make_user("ntv7", ["GENERAL"], name="넣은 사람")
    put(db, "T-F6", [u], key="sys", task_name="시스템이 넣음")
    with db() as s:
        from pms.modules.sy.notify import nt_put

        nt_put("T-F6", [u], {}, {"task_name": "사람이 넣음"}, "man", src=f"user:{me}", session=s)
    rows = {r["message"]: r for r in q10(admin, item_rule="T-F6")["item"]["rows"]}
    assert rows["시스템이 넣음"]["created_src"] == "시스템" and rows["사람이 넣음"]["created_src"] == "넣은 사람"
    r = rows["시스템이 넣음"]
    assert r["rule_name"] == "알림 탭 규칙" and r["recipient_nm"] == "수신 가" and code_name(r["mail_status_cd"]) == "대기"
    assert r["read_at"] is None and r["mail_seq"] is None and r["is_test"] is False
    assert len(q10(admin, item_rule="T-F6", item_user="수신 가", item_mail_status_cd=code("1104", "대기"))["item"]["rows"]) == 2
    assert q10(admin, item_rule="T-F6", item_user="없는사람")["item"]["rows"] == []


def test_5_10_rerun_runs_nt_daily_again_for_the_selected_base_date(admin, db, make_user, monkeypatch):
    from pms.modules.sy import notify

    rule(db, "T-F7", "다시 실행 규칙", extractor="t_rerun_screen")
    u = make_user("ntv8", ["GENERAL"])
    monkeypatch.setitem(notify.EXTRACTORS, "t_rerun_screen", lambda base: [([u], {}, {"task_name": "재"}, "re", None, None)])
    today = datetime.now().replace(microsecond=0)
    run_job_at(db, "NT.DAILY", today)
    rows = q10(admin)["batch"]["rows"]
    mine = next(r for r in rows if r["task_name"] == "NT.DAILY")
    r = admin.post(f"{L}/actions/rerun", json={"rows": [mine]})
    assert r.status_code == 200, r.text
    assert str(today.date()) in r.json()["message"]
    with db() as s:
        runs = list(s.scalars(select(SyJobRun).join(SyJob, SyJob.job_seq == SyJobRun.job_seq).where(SyJob.task_name == "NT.DAILY")
                              .order_by(SyJobRun.run_seq)))
    assert len(runs) == 2 and code_name(runs[1].run_kind_cd) == "수동" and runs[1].base_date == runs[0].base_date
    assert len(items(db, "T-F7")) == 1 and len(mails(db, u)) == 1  # 같은 알림은 중복되지 않는다
    run_job_at(db, "NT.MAIL.SEND", today + timedelta(minutes=2))
    send_row = next(r for r in q10(admin)["batch"]["rows"] if r["task_name"] == "NT.MAIL.SEND")
    assert admin.post(f"{L}/actions/rerun", json={"rows": [send_row]}).status_code == 422  # NT.DAILY만 다시 실행한다
    assert admin.post(f"{L}/actions/rerun", json={"rows": []}).status_code == 422


def test_5_10_excel_download_goes_through_the_download_check(admin, db, make_user):
    rule(db, "T-F8", "엑셀 규칙", timing="즉시")
    u = make_user("ntv9", ["GENERAL"])
    put(db, "T-F8", [u])
    r = admin.get(f"{L}/excel", params={"item_rule": "T-F8"})
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    assert {"알림", "메일", "배치 실행"} <= set(wb.sheetnames)


def test_perm_2_send_log_hides_text_of_projects_the_viewer_cannot_see(admin, db, make_user):
    """# 권한 점검 2 (8.6절 관리자도 업무 데이터는 범위대로): 볼 수 없는 프로젝트의 알림은 행은 남되 문구·프로젝트 번호를 가린다.
    그 알림이 든 메일은 제목을 가리고 본문 보기를 막는다. 볼 수 있는 프로젝트의 것은 그대로 보인다. 프로젝트 조건으로 숨은 프로젝트를 찾을 수도 없다."""
    from pms.modules.pj.models import PjProject, PjTeam
    from pms.modules.sy.notify import nt_put
    from tests.pj.pjkit import project

    rule(db, "T-P2", "가림 규칙", timing="일일", line="[{pjt_no}] {task_name}")
    u = make_user("ntp2", ["GENERAL"])
    with db() as s:
        admin_seq = s.scalars(select(SyUser.user_seq).where(SyUser.login_id == "pmsadmin")).one()
        pub = project(s, "PERM2-OPEN", pjt_name="열린 프로젝트 PERM2")
        sec = project(s, "PERM2-SECRET", pjt_name="비밀 프로젝트 PERM2", sec_grade_cd=code("1008", "통제기술", session=s))
        s.add(PjTeam(pjt_seq=pub.pjt_seq, user_seq=admin_seq, join_from=clock.today(), source_cd="화면", is_active=True))
        s.flush()
        pub_seq, sec_seq = pub.pjt_seq, sec.pjt_seq
        nt_put("T-P2", [u], {"pjt_seq": pub_seq}, {"pjt_no": "PERM2-OPEN", "task_name": "열린 일"}, "p2-open", base_date=DAY, session=s)
        nt_put("T-P2", [u], {"pjt_seq": sec_seq}, {"pjt_no": "PERM2-SECRET", "task_name": "비밀 일"}, "p2-sec", base_date=DAY, session=s)
    daily(db)
    sheets = q10(admin, item_rule="T-P2")
    rows = {r["pjt_seq"]: r for r in sheets["item"]["rows"]}
    assert set(rows) == {pub_seq, sec_seq}  # 행 자체는 둘 다 남는다
    assert rows[pub_seq]["message"] == "[PERM2-OPEN] 열린 일" and rows[pub_seq]["pjt_no"] == "PERM2-OPEN"
    hid = rows[sec_seq]
    assert hid["message"] == "볼 수 없는 프로젝트의 알림" and hid["pjt_no"] is None and hid["rule_name"] == "가림 규칙" and hid["recipient_nm"]
    assert "비밀 일" not in str(sheets) and "PERM2-SECRET" not in str(sheets)
    # 프로젝트 조건으로 숨은 프로젝트를 더듬을 수 없다
    assert q10(admin, item_rule="T-P2", item_pjt="비밀 프로젝트")["item"]["rows"] == []
    assert len(q10(admin, item_rule="T-P2", item_pjt="열린 프로젝트")["item"]["rows"]) == 1
    # 메일: 일일 메일 하나에 두 프로젝트가 묶인다 → 하나라도 못 보면 제목을 가리고 본문 보기를 막는다
    (m,) = mails(db, u)
    mrow = next(r for r in q10(admin)["mail"]["rows"] if r["mail_seq"] == m.mail_seq)
    assert mrow["subject"] == "볼 수 없는 프로젝트의 알림"
    assert admin.post(f"{L}/actions/body", json={"rows": [{"mail_seq": m.mail_seq}]}).status_code == 403
    assert "비밀 일" not in str(q10(admin, mail_user=u_name(db, u))["mail"]["rows"])


def u_name(db, user_seq):
    with db() as s:
        return s.get(SyUser, user_seq).login_id
