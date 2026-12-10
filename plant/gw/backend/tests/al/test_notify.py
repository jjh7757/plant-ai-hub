"""02 7.12 알림: 규칙 행 아홉(표와 같은가), 카드 항목, 부르는 자리 일곱 규칙이 실제로 `nt_item`을 만드는가, 같은 것은 하루 한 번,
일일 대상 추출(`AL-RULE-CHECK`)."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from gw.modules.al import notify
from gw.modules.al.daily import run_daily
from gw.modules.al.models import AlCheckItem
from gw.modules.al.services import absence_save, al_on_org_change, delegate_problem, fav_save, reg_confirm, reg_new_draft, reg_save
from gw.modules.fm.models import FmSealGrant
from gw.modules.nt import services as nt
from gw.modules.nt.models import NtItem, NtRule, NtRuleRole
from gw.modules.og.models import OgEmp

from tests.al.helpers import BAE, JO, JUNG, KIM, LIM, NOH, absence, form_seq_of, set_dept, uid
from tests.al.test_org_change import mk_seal

D = date
J15, J19 = D(2027, 1, 15), D(2027, 1, 19)

# 7.12 표: 규칙코드 → (시점, 중요도, 메일 묶음, 화면, 메일, 필수, 수신 역할(구성표 기본), 카드 항목 이름)
TABLE = {
    "AL-DELEGATE-SET": ("즉시", "보통", "단독", True, True, True, {"대결자", "원결재자"},
                        ["원 결재자", "기간", "사유 구분", "설정한 사람", "지금 원 결재자 차례인 문서 수"]),
    "AL-ABSENCE-END": ("즉시", "보통", "일일 알림 메일", True, True, False, {"원결재자"},
                       ["기간", "대결자", "대결 처리 건수(처리별)", "되돌아온 문서 수"]),
    "AL-DELEGATE-INVALID": ("즉시", "높음", "단독", True, True, False, {"원결재자", "결재관리자"},
                            ["원 결재자", "기간", "대결자", "사유", "머무는 문서 수"]),
    "AL-FAV-STALE": ("즉시", "보통", "단독", True, False, False, {"본인"}, ["결재선 이름", "빠질 사람"]),
    "AL-RULE-CHECK": ("일일", "높음", "일일 알림 메일", True, True, False, {"결재관리자"}, ["양식", "규칙", "단계", "사유"]),
    "AL-REG-CHANGE": ("즉시", "높음", "단독", True, True, True, {"결재관리자", "보안감사"},
                      ["판 번호", "적용 시작일", "확정자", "근거 결재 문서 ID", "바뀐 행 수"]),
    "FM-FORM-CHANGE": ("즉시", "보통", "단독", True, False, False, {"결재관리자", "보안감사"}, ["양식", "바뀐 칸(전 → 후)", "바꾼 사람"]),
    "FM-SEAL-CHANGE": ("즉시", "높음", "단독", True, True, True, {"보안감사", "결재관리자"}, ["직인", "바뀐 것", "바꾼 사람", "사유"]),
    "FM-SEAL-USE": ("일일", "보통", "일일 알림 메일", False, True, False, {"결재관리자"}, ["사용번호", "문서 ID", "사용자", "결과"]),
}


def items_of(s, rule_cd, user_seq=None):
    q = (select(NtItem).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(NtRule.rule_cd == rule_cd)
         .order_by(NtItem.item_seq))
    if user_seq is not None:
        q = q.where(NtItem.recipient_user_seq == user_seq)
    return list(s.scalars(q))


def card(it):
    return json.loads(it.card_json)


@pytest.mark.parametrize("rule_cd", list(TABLE))
def test_712_rule_row_matches_table(db, rule_cd):  # 7.12 표: 시점·중요도·메일 묶음·화면·메일·필수·수신 역할·카드 항목
    timing, imp, group, scr, ml, mand, roles, labels = TABLE[rule_cd]
    with db() as s:
        r = s.scalars(select(NtRule).where(NtRule.rule_cd == rule_cd)).one()
        got_roles = {code_name(x.role_cd) for x in s.scalars(select(NtRuleRole).where(NtRuleRole.rule_seq == r.rule_seq))}
        assert (code_name(r.timing), code_name(r.importance), code_name(r.mail_group), r.screen_yn, r.mail_yn, r.mandatory_yn,
                got_roles) == (timing, imp, group, scr, ml, mand, roles)
        assert r.owner_doc == "02" and r.use_yn and r.phase == 1
        assert [ln["label"] for ln in json.loads(r.card_lines)] == labels
        assert r.link_tpl.startswith("/") and r.button_label == "자세히 보기"


def test_712_nine_rules_and_extractors(db):  # 7.12: 02 규칙 아홉, 일일 규칙 둘은 대상 추출 처리가 있다
    with db() as s:
        rules = {r.rule_cd for r in s.scalars(select(NtRule).where(NtRule.owner_doc == "02"))}
        assert rules == set(TABLE)
        for cd in ("AL-RULE-CHECK", "FM-SEAL-USE"):
            r = s.scalars(select(NtRule).where(NtRule.rule_cd == cd)).one()
            assert r.extractor in nt.EXTRACTORS and cd in nt.EXTRACTORS


def test_712_notify_still_calls_hooks_for_tests(db):  # NOTIFY_HOOKS는 시험용으로 남아 있고 엔진 호출과 같이 돈다
    got = []
    notify.NOTIFY_HOOKS.append(lambda rule_cd, ctx: got.append(rule_cd))
    with db() as s:
        notify._notify("AL-FAV-STALE", [(uid(s, KIM), "본인")], {"ref_table": "al_fav_line", "ref_key": "9"},
                       {"fav_name": "x", "people": [NOH], "text": "t"}, dedup_key="h1", session=s)
        assert got == ["AL-FAV-STALE"] and len(items_of(s, "AL-FAV-STALE")) == 1


def test_712_failed_notice_does_not_undo_work(db, caplog):  # 알림이 실패해도 부른 업무는 되돌리지 않는다(nt/hooks.py와 같은 방식)
    with db() as s:
        a = absence(s, LIM, J15, J19, JO)
        notify._notify("AL-DELEGATE-SET", [(uid(s, JO), "결재관리자")], {}, {}, session=s)  # 허용 역할이 아니라 엔진이 ValueError
        assert s.get(type(a), a.absence_seq) is not None and items_of(s, "AL-DELEGATE-SET") == []


# ---------------------------------------------------------------- 부르는 자리 일곱 규칙이 nt_item을 만든다

def test_712_delegate_set_makes_item_for_delegate(db, ap):  # 부재 저장 → AL-DELEGATE-SET(대결자), 카드 항목
    ap.waiting[LIM] = [{"doc_id": "D1"}, {"doc_id": "D2"}]
    with clock.freeze(datetime(2027, 1, 8, 10, 12)):
        with db() as s:
            absence_save({"from_date": J15, "to_date": J19, "reason": "휴가", "delegate_emp_no": JO}, user=uid(s, LIM), session=s)
            [it] = items_of(s, "AL-DELEGATE-SET")
            assert it.recipient_user_seq == uid(s, JO) and code_name(it.role_cd) == "대결자"
            c = card(it)
            assert c["head"].startswith("[대결자 지정]") and "2027-01-15 ~ 2027-01-19" in c["head"]
            lines = {ln["label"]: ln["value"] for ln in c["lines"]}
            assert (lines["기간"], lines["사유 구분"], lines["설정한 사람"], lines["지금 원 결재자 차례인 문서 수"]) == (
                "2027-01-15 ~ 2027-01-19", "휴가", "본인", "2건") and "임수빈" in lines["원 결재자"]
            assert (it.ref_table, it.ref_seq) == ("al_absence", int(it.ref_seq)) and it.link_url == "/approval/settings/absence"
            assert code_name(it.mail_status) in ("대기", "메일없음")


def test_712_delegate_set_by_admin_also_original(db, ap):  # 결재관리자가 대신 설정하면 원 결재자에게도(역할 원결재자)
    with clock.freeze(datetime(2027, 1, 8, 10, 12)):
        with db() as s:
            absence_save({"emp_no": JUNG, "from_date": D(2027, 2, 1), "to_date": D(2027, 2, 5), "reason": "출장", "delegate_emp_no": BAE,
                          "set_reason": "출장 중"}, user=uid(s, LIM), session=s)
            got = {code_name(i.role_cd): i.recipient_user_seq for i in items_of(s, "AL-DELEGATE-SET")}
            assert got == {"원결재자": uid(s, JUNG), "대결자": uid(s, BAE)}
            assert "임수빈" in [ln["value"] for ln in card(items_of(s, "AL-DELEGATE-SET")[0])["lines"] if ln["label"] == "설정한 사람"][0]


def test_712_delegate_invalid_once_a_day(db):  # AL-DELEGATE-INVALID: 같은 부재·같은 사유는 하루 한 번(dedup_key), 날이 바뀌면 다시
    with db() as s:
        a = absence(s, JUNG, J15, J19, KIM)
        with clock.freeze(datetime(2027, 1, 15, 10, 0)):
            delegate_problem(a.absence_seq, "DOC-9", "기안자 본인", session=s)
            delegate_problem(a.absence_seq, "DOC-10", "기안자 본인", session=s)
        mine = items_of(s, "AL-DELEGATE-INVALID", uid(s, JUNG))
        admin = items_of(s, "AL-DELEGATE-INVALID", uid(s, LIM))
        assert len(mine) == 1 and len(admin) == 1
        assert code_name(mine[0].role_cd) == "원결재자" and code_name(admin[0].role_cd) == "결재관리자"
        c = card(mine[0])
        assert "기안자 본인" in c["head"] and {ln["label"]: ln["value"] for ln in c["lines"]}["사유"] == "기안자 본인"
        with clock.freeze(datetime(2027, 1, 16, 10, 0)):
            delegate_problem(a.absence_seq, "DOC-9", "기안자 본인", session=s)
        assert len(items_of(s, "AL-DELEGATE-INVALID", uid(s, JUNG))) == 2


def test_712_absence_end_item(db, ap):  # AL.DAILY: 부재가 끝나면 원 결재자에게 AL-ABSENCE-END(대결 처리 건수 처리별)
    with db() as s:
        a = absence(s, LIM, J15, J19, JO)
        ap.actions[a.absence_seq] = [{"action": "결재", "doc_id": "D1"}, {"action": "결재", "doc_id": "D2"}, {"action": "반려", "doc_id": "D3"}]
        ap.moved = 1
        now = datetime(2027, 1, 20, 5, 10)
        with clock.freeze(now):
            run_daily(s, since=now - timedelta(days=1), today=D(2027, 1, 20))
        [it] = items_of(s, "AL-ABSENCE-END")
        assert it.recipient_user_seq == uid(s, LIM) and code_name(it.role_cd) == "원결재자"
        lines = {ln["label"]: ln["value"] for ln in card(it)["lines"]}
        assert lines["대결 처리 건수(처리별)"] == "결재 2건, 반려 1건" and lines["되돌아온 문서 수"] == "1건"
        assert lines["기간"] == "2027-01-15 ~ 2027-01-19"


def test_712_fav_stale_and_seal_change_on_retire(db):  # 퇴직: AL-FAV-STALE(주인), FM-SEAL-CHANGE(허용 회수), AL-RULE-CHECK(직인 관리 담당)
    with clock.freeze(datetime(2027, 1, 14, 9, 0)):
        with db() as s:
            fav_save(KIM, "내 결재선", [{"line_kind": "결재", "emp_no": NOH}], session=s)
            seal = mk_seal(s, custodian=NOH)
            s.add(FmSealGrant(seal_seq=seal.seal_seq, grant_kind=code("2517", "사원", session=s), emp_no=NOH, reason="출력",
                              granted_by=uid(s, LIM), granted_at=D(2026, 3, 2)))
            s.scalars(select(OgEmp).where(OgEmp.emp_no == NOH)).one().work_status = code("2003", "퇴직", session=s)
            s.flush()
            al_on_org_change(NOH, {"emp_no": NOH}, {"emp_no": NOH, "kind": "퇴직"}, session=s)
            [fav] = items_of(s, "AL-FAV-STALE")
            assert fav.recipient_user_seq == uid(s, KIM) and code_name(fav.role_cd) == "본인"
            assert {ln["label"]: ln["value"] for ln in card(fav)["lines"]} == {"결재선 이름": "내 결재선", "빠질 사람": "노은정 차장"}
            sc = items_of(s, "FM-SEAL-CHANGE", uid(s, LIM))
            assert len(sc) == 1 and {code_name(i.role_cd) for i in items_of(s, "FM-SEAL-CHANGE")} >= {"결재관리자"}
            lines = {ln["label"]: ln["value"] for ln in card(sc[0])["lines"]}
            assert lines["직인"] == "시험 직인" and "사용 허용 회수" in lines["바뀐 것"] and "노은정" in lines["바뀐 것"] and lines["바꾼 사람"] == "시스템"
            rc = items_of(s, "AL-RULE-CHECK", uid(s, LIM))
            assert len(rc) == 1
            rl = {ln["label"]: ln["value"] for ln in card(rc[0])["lines"]}
            assert rl["규칙"] == "직인 관리 담당" and rl["단계"] == "시험 직인" and rl["양식"] == "-"
            # 같은 사건을 두 번 받아도 한 번(열린 점검 항목·dedup)
            al_on_org_change(NOH, {"emp_no": NOH}, {"emp_no": NOH, "kind": "퇴직"}, session=s)
            assert len(items_of(s, "FM-SEAL-CHANGE", uid(s, LIM))) == 1 and len(items_of(s, "AL-RULE-CHECK", uid(s, LIM))) == 1


def test_712_reg_change_confirm_and_start(db, ap):  # 규정 확정 → AL-REG-CHANGE(결재관리자·보안감사), 적용 시작 날 AL.DAILY에서 또 한 번
    ap.briefs["DOC-1"] = {"doc_id": "DOC-1", "form_seq": None, "status": "완료"}
    with db() as s:
        ap.briefs["DOC-1"]["form_seq"] = form_seq_of(s, "GEN_DRAFT")
        with clock.freeze(datetime(2027, 1, 20, 9, 0)):
            reg_new_draft(session=s)
            reg_save(2, {"change_reason": "시험", "basis_doc_id": "DOC-1", "effective_from": D(2027, 2, 1)}, session=s)
            reg_confirm(2, user=uid(s, LIM), session=s)
        first = items_of(s, "AL-REG-CHANGE", uid(s, LIM))
        assert len(first) == 1 and code_name(first[0].role_cd) == "결재관리자"
        lines = {ln["label"]: ln["value"] for ln in card(first[0])["lines"]}
        assert lines["판 번호"] == "2판" and lines["적용 시작일"] == "2027-02-01" and lines["근거 결재 문서 ID"] == "DOC-1"
        assert "임수빈" in lines["확정자"] and "확정" in card(first[0])["title"]
        audit = {code_name(i.role_cd) for i in items_of(s, "AL-REG-CHANGE")}
        assert "보안감사" in audit  # 시연 seed에 보안감사 계정이 있다
        now = datetime(2027, 2, 1, 5, 10)
        with clock.freeze(now):
            run_daily(s, since=now - timedelta(days=1), today=D(2027, 2, 1))
        second = items_of(s, "AL-REG-CHANGE", uid(s, LIM))
        assert len(second) == 2 and "적용 시작" in card(second[1])["title"] and "오늘부터 2판 적용" in card(second[1])["head"]
        assert {ln["label"]: ln["value"] for ln in card(second[1])["lines"]}["확정자"] == "시스템"


def test_712_rule_check_immediate_dedup_and_daily_extractor(db):  # AL-RULE-CHECK: 생긴 날 즉시(하루 한 번), 다음 날 NT.DAILY 대상 추출은 열려 있는 항목만
    with db() as s:
        set_dept(s, "D500", up=None, head=None)  # 구매팀장 자리가 빔
        now = datetime(2027, 1, 14, 5, 10)
        with clock.freeze(now):
            r = run_daily(s, since=now - timedelta(days=1), today=D(2027, 1, 14))
            run_daily(s, since=now - timedelta(days=1), today=D(2027, 1, 14))  # 같은 날 다시 돌려도
        assert r["checks"] == 3
        mine = items_of(s, "AL-RULE-CHECK", uid(s, LIM))
        assert len(mine) == 3
        c = card(mine[0])
        assert {ln["label"] for ln in c["lines"]} == {"양식", "규칙", "단계", "사유"} and "구매팀장" in c["lines"][3]["value"]
        assert nt.EXTRACTORS["AL-RULE-CHECK"](D(2027, 1, 14)) == []  # 오늘 생긴 것은 이미 즉시 알렸다
        with clock.freeze(datetime(2027, 1, 15, 8, 10)):
            rows = nt.EXTRACTORS["AL-RULE-CHECK"](D(2027, 1, 15))
        assert len(rows) == 3 and all({r for _, r in x[0]} == {"결재관리자"} for x in rows)  # R1과 2차 양식 R6·R7
        # 날이 지났을 때 NT.DAILY가 넣는다: 열린 항목마다 한 장, 같은 날 두 번 돌려도 한 장
        with clock.freeze(datetime(2027, 1, 15, 8, 10)):
            out1 = nt.run_extractors(s, D(2027, 1, 15))
            out2 = nt.run_extractors(s, D(2027, 1, 15))
        assert out1["errors"] == [] and out2["errors"] == []
        assert len(items_of(s, "AL-RULE-CHECK", uid(s, LIM))) == 3 + 3
        # 처리됨으로 닫으면 더는 나오지 않는다
        for it in s.scalars(select(AlCheckItem)):
            it.status = code("2514", "처리됨", session=s)
        s.flush()
        with clock.freeze(datetime(2027, 1, 16, 8, 10)):
            assert nt.EXTRACTORS["AL-RULE-CHECK"](D(2027, 1, 16)) == []
