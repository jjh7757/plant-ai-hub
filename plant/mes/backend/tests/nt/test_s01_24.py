"""01-24 알림설정 (MES 01 5.24절, 7.12절, 7.15절 변경 기록)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.nt import services as nt
from mes.modules.nt.models import NtMail, NtRule
from mes.modules.sy.models import SyDataChangeLog

P = "/api/v1/mes/nt/01-24"


@pytest.fixture()
def adm(make_user, login_as):
    make_user("n24adm", ["SYSADMIN"])
    return login_as("n24adm")


def _q(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _rule(c, cd):
    return next(r for r in _q(c)["rules"]["rows"] if r["rule_cd"] == cd)


def _save(c, *rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"rules": [{"_state": "U", **r} for r in rows]}})


def test_permission_sysadmin_only(adm, login_as, make_user, rule):  # 8.6 알림설정은 SYSADMIN
    assert adm.get(f"{P}/def").status_code == 200
    make_user("n24prod", ["PRODCTL"])
    c = login_as("n24prod")
    assert c.get(f"{P}/def").status_code == 403
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 403
    assert _save(c, {"rule_seq": 1}).status_code == 403


def test_definition_matches_5_24(adm):  # 5.24 버튼·탭·열
    d = adm.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query", "save"]
    assert [a["label"] for a in d["actions"]] == ["미리 보기", "시험 발송", "본문 보기"]
    assert [t["label"] for t in d["tabs"]] == ["규칙", "배치 실행", "메일", "알림"]
    sheets = {s["id"]: s for s in d["sheets"]}
    rules = sheets["rules"]["columns"]
    ro = {c["label"] for c in rules if c.get("readonly")}
    assert {"규칙코드", "담당 문서", "시점", "메일 묶음", "수신자", "필수", "마지막 발송일시", "자리표시자 목록", "대상 추출 처리"} <= ro
    assert not {"중요도", "메일", "화면", "POP 띠", "수신자가 끌 수 있음", "사용", "제목 틀", "줄 틀", "링크 틀"} & ro
    assert [c["label"] for c in sheets["runs"]["columns"]] == [
        "기준일", "시작", "종료", "선행 대기", "넣은 알림 수", "메일 수", "결과", "상세"]
    assert [c["label"] for c in sheets["mails"]["columns"] if not c.get("hidden")] == [
        "대기일시", "발송일시", "수신자", "받는 주소", "제목", "알림 수", "상태", "시도횟수", "마지막 오류"]
    assert [c["label"] for c in sheets["items"]["columns"] if not c.get("hidden")] == [
        "생성일시", "규칙", "수신자 또는 작업반", "문구", "중요도", "읽은 시각", "읽은 사람", "메일 상태", "넣은 곳"]
    assert not sheets["rules"]["row_add"] and not sheets["rules"]["row_delete"]


def test_query_lists_seed_and_added_rules(adm, rule):  # 5.24 규칙 행은 담당 문서가 seed로 넣는다
    rule("T24-X", rule_name="시험 규칙", owner_doc="03")
    rows = _q(adm)["rules"]["rows"]
    cds = {r["rule_cd"] for r in rows}
    assert {"SY-AUTH-ADMIN", "IF-FAILED", "T24-X"} <= cds
    r = next(x for x in rows if x["rule_cd"] == "SY-AUTH-ADMIN")
    assert r["mandatory_yn"] and r["use_yn"] and r["extractor"] is None and "{work}" in r["param_desc"]
    assert next(x for x in rows if x["rule_cd"] == "SY-DOC-DENIED")["extractor"] == "doc_denied"


def test_save_edits_and_logs_change(adm, rule, db):  # 5.24 사용·메일·화면·POP·중요도·끌 수 있음·문구 틀만 고친다, 7.15 변경은 데이터 변경 기록
    rule("T24-E", mail_yn=False, screen_yn=True, optout_yn=True)
    r = _rule(adm, "T24-E")
    with db() as s:
        high = code("1523", "높음", session=s)
    res = _save(adm, {**r, "mail_yn": True, "screen_yn": False, "pop_yn": True, "importance": high, "optout_yn": False,
                      "use_yn": False, "title_tpl": "[고침] {n}", "line_tpl": "고친 {n} {who}", "link_tpl": ""})
    assert res.status_code == 200, res.text
    g = _rule(adm, "T24-E")
    assert (g["mail_yn"], g["screen_yn"], g["pop_yn"], g["optout_yn"], g["use_yn"]) == (True, False, True, False, False)
    assert g["importance"] == high and g["title_tpl"] == "[고침] {n}" and g["line_tpl"] == "고친 {n} {who}" and g["link_tpl"] == ""
    with db() as s:
        seq = s.scalars(select(NtRule.rule_seq).where(NtRule.rule_cd == "T24-E")).one()
        logs = list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "nt_rule",
                                                           SyDataChangeLog.row_key == str(seq))))
        text = " ".join(x.changes for x in logs)
        assert logs and all(k in text for k in ("use_yn", "line_tpl", "importance")) and "수정" in {x.work_kind for x in logs}
    assert "바뀐 내용이 없습니다" in _save(adm, _rule(adm, "T24-E")).json()["message"]


def test_save_cannot_change_readonly_columns(adm, rule):  # 5.24 담당 문서·시점·메일 묶음·필수 등은 회색(서버도 안 바꾼다)
    rule("T24-R", mail_yn=False)
    r = _rule(adm, "T24-R")
    assert _save(adm, {**r, "rule_name": "바꾼 이름", "owner_doc": "09", "mandatory_yn": True, "recipient_desc": "다른"}).status_code == 200
    g = _rule(adm, "T24-R")
    assert g["rule_name"] == "시험 T24-R" and g["owner_doc"] == "01" and not g["mandatory_yn"] and g["recipient_desc"] == ""


def test_mandatory_rule_cannot_change_use_or_optout(adm):  # 5.24 필수 규칙은 사용과 끌 수 있음을 바꿀 수 없다
    r = _rule(adm, "SY-AUTH-ADMIN")
    res = _save(adm, {**r, "use_yn": False})
    assert res.status_code == 422 and "필수 규칙" in res.json()["errors"][0]["message"]
    assert _save(adm, {**r, "optout_yn": True}).status_code == 422
    assert _rule(adm, "SY-AUTH-ADMIN")["use_yn"] is True
    assert _save(adm, {**r, "mail_yn": False}).status_code == 200  # 그 밖의 값은 바꿀 수 있다


def test_template_validation(adm, rule):  # 5.24 문구 틀: 길이와 자리표시자 목록
    rule("T24-T")
    r = _rule(adm, "T24-T")
    bad = _save(adm, {**r, "line_tpl": "{n} {모르는이름}"})
    assert bad.status_code == 422 and "목록에 없는 자리표시자" in bad.json()["errors"][0]["message"]
    assert _save(adm, {**r, "line_tpl": "가" * 501}).status_code == 422
    assert _save(adm, {**r, "importance": "1234567"}).status_code == 422


def test_save_rejects_add_delete_and_unknown(adm):  # 5.24 규칙은 담당 문서가 정한다
    assert adm.post(f"{P}/save", json={"head": None, "sheets": {"rules": [{"_state": "A", "rule_cd": "NEW"}]}}).status_code == 422  # 화면 틀이 row_add=False를 강제
    assert adm.post(f"{P}/save", json={"head": None, "sheets": {"rules": [{"_state": "D", "rule_seq": 1}]}}).status_code == 422
    assert _save(adm, {"rule_seq": 999999}).status_code == 422


def test_preview_and_view_body(adm, rule, db, make_user):  # 5.24 [미리 보기], [본문 보기]
    rule("T24-P", mail_yn=True)
    r = _rule(adm, "T24-P")
    p = adm.post(f"{P}/actions/preview", json={"rows": [r]})
    assert p.status_code == 200 and p.json()["result"]["line"] == "‹n›번 알림 ‹who›" and "‹n›" in p.json()["message"]
    u = make_user("n24u")
    with db() as s:
        nt.nt_put("T24-P", [("U", u.user_seq)], {}, {"n": 1, "who": "a"}, "k", session=s)
        from mes.modules.md.models import MdWorker
        from mes.modules.sy.models import SyUser

        s.get(MdWorker, s.get(SyUser, u.user_seq).worker_seq).email = "u@test.local"
        nt.nt_put("T24-P", [("U", u.user_seq)], {}, {"n": 2, "who": "b"}, "k2", session=s)
        mail_seq = s.scalars(select(NtMail.mail_seq)).first()
    mrows = _q(adm)["mails"]["rows"]
    assert mrows and mrows[0]["to_addr"] == "u@test.local"
    b = adm.post(f"{P}/actions/view_body", json={"rows": [{"mail_seq": mrows[0]["mail_seq"]}]})
    assert b.status_code == 200 and "2번 알림 b" in b.json()["show"][0]["value"] and "<" not in b.json()["show"][0]["value"]
    assert adm.post(f"{P}/actions/view_body", json={"rows": []}).status_code == 422
    assert mail_seq is not None


def test_test_send_goes_only_to_me(adm, rule, db, mailer, smtp):  # 5.24 [시험 발송]은 누른 사람에게만 견본 한 통
    from mes.modules.md.models import MdWorker
    from mes.modules.sy.models import SyUser

    rule("T24-S", mail_yn=True)
    r = _rule(adm, "T24-S")
    res = adm.post(f"{P}/actions/test_send", json={"rows": [r]})
    assert res.status_code == 422 and "이메일이 없어" in res.json()["message"]  # 내 이메일이 없다
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "n24adm")).one()
        s.get(MdWorker, u.worker_seq).email = "me@test.local"
    ok = adm.post(f"{P}/actions/test_send", json={"rows": [r]})
    assert ok.status_code == 200 and "기록만" in ok.json()["message"] and mailer.sent == []  # SMTP 꺼짐: 기록만
    smtp(True)
    ok = adm.post(f"{P}/actions/test_send", json={"rows": [r]})
    assert ok.status_code == 200 and "me@test.local" in ok.json()["message"]
    [sent] = mailer.sent
    assert sent.to == "me@test.local" and "(시험)" in sent.subject and "‹n›" in sent.body
    mails = _q(adm)["mails"]["rows"]
    assert [m["to_addr"] for m in mails[:2]] == ["me@test.local"] * 2 and mails[0]["item_count"] == 0
    assert adm.post(f"{P}/actions/test_send", json={"rows": []}).status_code == 422


def test_history_tabs(adm, rule, db, make_user, give_email):  # 5.24 [발송 기록]: 배치 실행·메일·알림
    from mes.modules.nt.jobs import daily  # noqa: F401
    from mes.modules.sy.job_services import run_task_now

    u = make_user("n24h")
    give_email(u.worker_seq, "h@test.local")
    rule("T24-H", mail_yn=True, mail_group="일일 알림 메일")
    with db() as s:
        nt.nt_put("T24-H", [("U", u.user_seq)], {}, {"n": 5, "who": "h"}, "h", session=s)
    run_task_now("NT.DAILY", now=__import__("datetime").datetime(2027, 1, 18, 6, 30, 5))
    sh = _q(adm)
    run = sh["runs"]["rows"][0]
    assert run["base_date"] == "2027-01-18" and run["result_nm"] in ("성공", "경고") and run["mail_cnt"] >= 1
    item = next(i for i in sh["items"]["rows"] if i["rule_cd"] == "T24-H")
    assert item["message"] == "5번 알림 h" and item["recipient"] and item["created_src"]
    assert any(m["to_addr"] == "h@test.local" and m["item_count"] == 1 for m in sh["mails"]["rows"])
    assert _q(adm, base_date_from="2099-01-01")["items"]["rows"] == []  # 기간 조건
