"""01 5.17 01-17 알림설정 — 조회·저장·권한·미리 보기·시험 발송·발송 기록 (화면 API `/api/v1/gw/nt/01-17`)."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from plant_common import mail
from plant_common.codes import code, code_name

from gw.modules.nt.models import NtMail, NtRule, NtRuleRole
from gw.modules.sy.models import SyDataChangeLog

BASE = "/api/v1/gw/nt/01-17"


def _query(c, cond=None):
    r = c.post(f"{BASE}/query", json={"cond": cond or {}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _row(sheet, rule_cd):
    return next(r for r in sheet["rows"] if r["rule_cd"] == rule_cd)


def _save(c, sheets):
    return c.post(f"{BASE}/save", json={"sheets": sheets})


def test_def_has_tabs_buttons_and_sheets_5_17(admin):  # 5.17: 버튼 조회·저장·[미리 보기]·[시험 발송], 탭 다섯
    r = admin.get(f"{BASE}/def")
    assert r.status_code == 200
    d = r.json()["def"]
    assert d["program_id"] == "01-17" and d["name"] == "알림설정" and d["kind"] == "설정"
    assert [t["label"] for t in d["tabs"]] == ["규칙", "사용자 알림 구성표", "알림 메시지 템플릿", "리마인더", "발송 기록"]
    assert {a["label"] for a in d["actions"]} >= {"미리 보기", "시험 발송"}
    assert {"query", "save"} <= set(d["buttons"])
    assert [s["label"] for s in d["sheets"] if s["id"] in ("runs", "mails", "items")] == ["배치 실행", "메일", "알림"]


def test_query_lists_the_16_rules_of_01_with_readonly_columns_5_17(admin):  # 5.17 [규칙]: 01이 seed한 규칙 16개, 담당 문서·시점·메일 묶음·필수·리마인더는 회색
    sheets = _query(admin)
    codes = {r["rule_cd"] for r in sheets["rules"]["rows"]}
    assert {"SY-ACCOUNT-NEW", "SY-MFA-CODE", "IF-FAILED", "IF-KEY-EXPIRE", "SY-REMIND-LIMIT"} <= codes
    assert len([c for c in codes if c.startswith(("SY-", "IF-"))]) == 16
    cols = {c["name"]: c for s in admin.get(f"{BASE}/def").json()["def"]["sheets"] if s["id"] == "rules" for c in s["columns"]}
    for name in ("rule_cd", "owner_doc", "timing", "mail_group", "mandatory_yn", "remind_yn", "last_sent_at"):
        assert cols[name].get("readonly"), name
    row = _row(sheets["rules"], "IF-FAILED")
    assert row["mandatory_yn"] is True and row["importance_nm"] == "높음" and row["use_yn"] is True


def test_matrix_shows_default_cells_5_17(admin):  # 5.17 [사용자 알림 구성표]: 행 = 규칙, 열 = 수신 역할 × (화면·메일)
    sheets = _query(admin)
    row = _row(sheets["matrix"], "SY-ACCOUNT-LOCKED")
    roles = ["본인", "기안자", "결재자", "협조자", "수신자", "열람자", "원결재자", "대결자", "결재관리자", "시스템관리자", "보안감사"]
    on = {roles[i] for i in range(11) if row[f"s{i}"] or row[f"m{i}"]}
    assert on == {"시스템관리자", "본인"} and row["s9"] is True and row["m9"] is True
    assert "시스템관리자" in row["allowed"]
    mfa = _row(sheets["matrix"], "SY-MFA-CODE")
    assert mfa["s0"] is False and mfa["m0"] is True  # 알림함에는 넣지 않는다


def test_save_rule_values_and_change_log_5_17(admin, db):  # 5.17: 사용·화면·메일·중요도·수신자가 끌 수 있음을 고치고 데이터 변경 기록에 남는다
    sheets = _query(admin)
    row = dict(_row(sheets["rules"], "SY-MAIL-FAIL"), _state="U", importance=code("1522", "높음"), mail_yn=True, optout_yn=False)
    r = _save(admin, {"rules": [row]})
    assert r.status_code == 200, r.text
    again = _row(_query(admin)["rules"], "SY-MAIL-FAIL")
    assert again["importance_nm"] == "높음" and again["mail_yn"] is True and again["optout_yn"] is False
    with db() as s:
        logs = list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "nt_rule")))
        assert logs, "데이터 변경 기록이 남아야 한다"


def test_mandatory_rule_cannot_be_turned_off_5_17(admin):  # 5.17: 필수 규칙은 사용과 끌 수 있음을 바꿀 수 없다
    row = _row(_query(admin)["rules"], "IF-FAILED")
    r = _save(admin, {"rules": [dict(row, _state="U", use_yn=False)]})
    assert r.status_code == 422 and "필수 규칙" in json.dumps(r.json(), ensure_ascii=False)
    r = _save(admin, {"rules": [dict(row, _state="U", optout_yn=True)]})
    assert r.status_code == 422
    assert _row(_query(admin)["rules"], "IF-FAILED")["use_yn"] is True


def test_readonly_columns_are_ignored_on_save_5_17(admin):  # 규칙코드·담당 문서 같은 회색 칸은 요청 값을 믿지 않는다
    row = dict(_row(_query(admin)["rules"], "SY-MAIL-FAIL"), _state="U", owner_doc="03", mandatory_yn=True, rule_cd="X")
    assert _save(admin, {"rules": [row]}).status_code == 200
    again = _row(_query(admin)["rules"], "SY-MAIL-FAIL")
    assert again["owner_doc"] == "01" and again["mandatory_yn"] is False


def test_save_matrix_changes_cells_and_deletes_empty_rows_5_17(admin, db):  # 5.17: 칸 하나가 한 행. 둘 다 끄면 행을 지운다
    row = dict(_row(_query(admin)["matrix"], "SY-ACCOUNT-LOCKED"), _state="U")
    row.update(s0=False, m0=False, s9=True, m9=False)  # 본인 꺼짐, 시스템관리자는 화면만
    assert _save(admin, {"matrix": [row]}).status_code == 200
    with db() as s:
        rid = s.scalars(select(NtRule.rule_seq).where(NtRule.rule_cd == "SY-ACCOUNT-LOCKED")).one()
        cells = {code_name(c.role_cd): (c.screen_yn, c.mail_yn) for c in s.scalars(select(NtRuleRole).where(NtRuleRole.rule_seq == rid))}
    assert cells == {"시스템관리자": (True, False)}


def test_matrix_refuses_role_not_allowed_by_rule_5_17(admin):  # 5.17: 규칙을 등록한 문서가 허용하지 않은 역할은 켤 수 없다
    row = dict(_row(_query(admin)["matrix"], "SY-ACCOUNT-LOCKED"), _state="U", s7=True)  # 7 = 대결자
    r = _save(admin, {"matrix": [row]})
    assert r.status_code == 422 and "쓸 수 없습니다" in json.dumps(r.json(), ensure_ascii=False)


def test_save_template_and_placeholder_check_5_17(admin, db):  # 5.17: 틀에는 자리표시자 목록에 있는 이름만 쓸 수 있다(저장 때 검사)
    row = dict(_row(_query(admin)["tpl"], "SY-ACCOUNT-LOCKED"), _state="U")
    ok = dict(row, card_title_tpl="(계정) 잠김", card_lines_text="사용자ID | {user_id}\n이름 | {name}", button_label="열기")
    assert _save(admin, {"tpl": [ok]}).status_code == 200
    got = _row(_query(admin)["tpl"], "SY-ACCOUNT-LOCKED")
    assert got["card_title_tpl"] == "(계정) 잠김" and got["button_label"] == "열기"
    assert got["card_lines_text"].splitlines() == ["사용자ID | {user_id}", "이름 | {name}"]
    bad = dict(row, card_head_tpl="{nope} 잠김")
    r = _save(admin, {"tpl": [bad]})
    assert r.status_code == 422 and "nope" in json.dumps(r.json(), ensure_ascii=False)
    r = _save(admin, {"tpl": [dict(row, card_lines_text="줄바꿈만 있고 구분자 없음")]})
    assert r.status_code == 422


def test_remind_sheet_lists_only_remind_rules_and_saves_5_17(admin, db, rule):  # 5.17 [리마인더]: 리마인더를 쓰는 규칙마다 첫 기준·간격·최대 횟수·알릴 역할. 비우면 환경설정 값
    rule(remind=True, remind_checker="chk")
    sheets = _query(admin)
    with db() as s:  # 03이 더한 리마인더 규칙(AP-REQUEST·AP-COOP-REQUEST)도 이 시트에 있다. 시트는 리마인더를 쓰는 규칙만, 그 전부를 낸다
        want = sorted(s.scalars(select(NtRule.rule_cd).where(NtRule.remind_yn.is_(True))))
    assert "AP-TST" in want and sorted(r["rule_cd"] for r in sheets["remind"]["rows"]) == want
    assert "IF-FAILED" not in want
    row = dict(_row(sheets["remind"], "AP-TST"), _state="U", remind_first_days=3, remind_interval_days=2, remind_max=5,
               remind_escalate_role=code("1525", "시스템관리자"))
    assert _save(admin, {"remind": [row]}).status_code == 200
    got = _row(_query(admin)["remind"], "AP-TST")
    assert (got["remind_first_days"], got["remind_interval_days"], got["remind_max"]) == (3, 2, 5)
    assert got["remind_escalate_role_nm"] == "시스템관리자" and got["env_hint"] == "2 / 1 / 3"
    assert _save(admin, {"remind": [dict(row, remind_max=99)]}).status_code == 422
    rule_row = _row(_query(admin)["rules"], "IF-FAILED")  # 리마인더를 쓰지 않는 규칙은 저장할 수 없다
    assert _save(admin, {"remind": [dict(rule_row, _state="U")]}).status_code == 422


def test_preview_fills_sample_values_5_17(admin):  # 5.17 [미리 보기]: 견본 값으로 카드 모양
    row = _row(_query(admin)["tpl"], "IF-FAILED")
    r = admin.post(f"{BASE}/actions/preview", json={"rows": [row]})
    assert r.status_code == 200, r.text
    card = r.json()["result"]["card"]
    assert card["title"] == "(연동) 연동 실패" and card["head"] == "[연동 실패] 〈if_no〉 〈if_key〉"
    assert card["lines"][0] == {"label": "인터페이스", "value": "〈if_no〉"}
    edited = dict(row, card_title_tpl="(수정 중) {if_no}")  # 저장 전의 편집 내용으로도 보인다
    assert admin.post(f"{BASE}/actions/preview", json={"rows": [edited]}).json()["result"]["card"]["title"] == "(수정 중) 〈if_no〉"
    assert admin.post(f"{BASE}/actions/preview", json={"rows": []}).status_code == 422


def test_test_send_goes_only_to_me_5_17(make_user, login_as, mail_rows):  # 5.17 [시험 발송]: 누른 사람에게만 견본 한 통
    make_user("sa1", ["SYSADMIN"])
    c = login_as("sa1")
    mail.mailer().sent.clear()
    row = _row(_query(c)["tpl"], "IF-FAILED")
    r = c.post(f"{BASE}/actions/test_send", json={"rows": [row]})
    assert r.status_code == 200, r.text
    assert [m.to for m in mail.mailer().sent] == ["sa1@example.local"] and mail.mailer().sent[0].subject.startswith("[시험]")
    assert len(mail_rows()) >= 1 and r.json()["result"]["status"] == "기록만"


def test_permissions_sysadmin_rw_appradmin_read_only_8_1(make_user, login_as, admin):  # 8.1: 이 화면은 SYSADMIN이 쓰고 APPRADMIN이 읽는다. 일반 사원은 못 연다
    make_user("ap1", ["APPRADMIN"])
    make_user("sa1", ["SYSADMIN"])
    make_user("gn1")
    ap, sa, gn = login_as("ap1"), login_as("sa1"), login_as("gn1")
    assert ap.get(f"{BASE}/def").json()["auth"]["can_rw"] is False
    assert sa.get(f"{BASE}/def").json()["auth"]["can_rw"] is True
    assert ap.post(f"{BASE}/query", json={}).status_code == 200
    row = _row(_query(ap)["rules"], "SY-MAIL-FAIL")
    assert _save(ap, {"rules": [dict(row, _state="U", use_yn=False)]}).status_code == 403
    assert _save(sa, {"rules": [dict(row, _state="U", use_yn=False)]}).status_code == 200
    assert gn.get(f"{BASE}/def").status_code == 403 and gn.post(f"{BASE}/query", json={}).status_code == 403


def test_log_sheets_runs_mails_items_5_17(make_user, rule, put, db, admin):  # 5.17 [발송 기록]: 배치 실행·메일·알림
    from plant_common.jobs import run_task_now

    u = make_user("a1")
    rule()
    put("AP-TST", [(u.user_seq, "결재자")])
    run_task_now("NT.MAIL.SEND")
    sheets = _query(admin)
    runs, mails, items = sheets["runs"]["rows"], sheets["mails"]["rows"], sheets["items"]["rows"]
    assert runs[0]["task_name"] == "NT.MAIL.SEND" and runs[0]["n_mail"] == 1 and runs[0]["result"] == "성공"
    m = next(r for r in mails if r["to_masked"] and r["to_masked"].endswith("@example.local"))
    assert "***" in m["to_masked"] and "a1@" not in m["to_masked"]  # 받는 주소는 가려 보인다
    assert m["status_nm"] == "기록만" and m["item_count"] == 1
    it = next(r for r in items if r["rule_cd"] == "AP-TST")
    assert it["recipient"] == "a1" and it["title"] == "(전자결재) 결재요청" and it["mail_status_nm"] == "기록만"
    assert [r["rule_cd"] for r in _query(admin, {"rule_cd": "AP-TST"})["items"]["rows"]] == ["AP-TST"]
    assert _query(admin, {"base_from": "2030-01-01"})["items"]["rows"] == []


def test_mail_body_view_hides_confidential_7_12(make_user, rule, put, db, admin):  # 5.17 [본문 보기]: 대외비 이상 알림이 든 메일은 요약만(시스템관리자는 결재 문서 내용을 보지 못한다)
    from plant_common.jobs import run_task_now

    u = make_user("a1")
    rule()
    put("AP-TST", [(u.user_seq, "결재자")], dedup="p", target={"sec_grade": "사내"})
    put("AP-TST", [(u.user_seq, "결재자")], dedup="c", target={"sec_grade": "대외비"})
    run_task_now("NT.MAIL.SEND")
    mails = _query(admin)["mails"]["rows"]
    assert len(mails) == 2
    results = [admin.post(f"{BASE}/actions/mail_body", json={"rows": [m]}).json()["result"] for m in mails]
    bodies = sorted(results, key=lambda r: r["body"] is None)
    assert bodies[0]["body"] and "일반전표" in bodies[0]["body"]
    assert bodies[1]["body"] is None and "알림 1건" in bodies[1]["summary"]
