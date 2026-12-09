"""02 7.4 `line_suggest` 1~10번과 7.13 시연 견본(문서 A·B-1·B-2·C·D, [추천 시험] 네 건), 3.5절 규칙 seed의 동작."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from gw.modules.al.models import AlFinalReg, AlLineRule
from gw.modules.al.services import line_suggest, reg_new_draft, rule_save
from gw.modules.og.models import OgEmp

from tests.al.helpers import (
    BAE, HWANG, JO, JUNG, KANG, KIM, LEE, LIM, NOH, absence, form_seq_of, mk_dept, mk_form, mk_rule, reg_row, set_dept, set_duty, step, uid,
)

D = date
PJT = "HRS-260302-001"


def sug(s, form, drafter, dept=None, amount=None, pjt=None, pm=None, grade=None, on=D(2027, 1, 14), **kw):
    return line_suggest(form, drafter, dept, amount, pjt, {"pjt_pm_emp_no": pm, "sec_grade": grade}, on, session=s, **kw)


def who(r):
    """[(구분, 사번)] 결재·협조 칸."""
    return [(x["line_kind"], x["emp_no"]) for x in r["steps"]]


def msgs(r, key):
    return [m["message"] for m in r[key]]


def codes(r, key):
    return [m["code"] for m in r[key]]


def one_step_form(s, kind, who_kind, *, missing="막기", min_duty="팀원", **kw):
    """결재 한 칸짜리 규칙을 가진 시험 양식(전결은 팀원 이상이면 그 칸)."""
    fs = mk_form(s)
    reg_row(s, fs, min_duty=min_duty)
    mk_rule(s, fs, [step(kind, who_kind, "시험칸", missing=missing, **kw)])
    return "TST_ONE"


# ---------------------------------------------------------------- 7.4 ① 입력 정리

def test_74_1_input_draft_dept_overrides_drafter_dept(db):  # 7.4 1번: 기안 부서 = draft_dept_cd(IF-GW-02의 기안부서코드) 또는 소속 부서
    with db() as s:
        r = sug(s, "GEN_DRAFT", KIM)  # D310 → 정민아 → 배성훈
        assert who(r) == [("결재", JUNG), ("결재", BAE)]
        r = sug(s, "GEN_DRAFT", KIM, dept="D120")  # 기안부서 재무팀: 임수빈 → (본부장 단계는 D100의 장 강태호)
        assert who(r) == [("결재", LIM), ("결재", KANG)]


def test_74_1_input_reg_is_the_one_on_on_date(db):  # 7.4 1번: 판 = on_date에 적용되는 전결 규정 판
    with db() as s:
        d = reg_new_draft(session=s)
        reg = s.scalars(select(AlFinalReg).where(AlFinalReg.reg_rev == 2)).one()
        reg.status, reg.effective_from = code("2512", "확정", session=s), D(2027, 6, 1)
        assert sug(s, "GEN_DRAFT", KIM, on=D(2027, 5, 31))["reg_rev"] == 1
        assert sug(s, "GEN_DRAFT", KIM, on=D(2027, 6, 1))["reg_rev"] == 2 and d["reg_rev"] == 2


def test_74_output_keys(db):  # 7.4 출력 줄: 키 그대로
    with db() as s:
        r = sug(s, "GEN_DRAFT", KIM)
        for k in ("rule_seq", "rule_cd", "reg_rev", "reg_row_no", "band_label", "edit_scope", "steps", "receivers", "viewers", "skipped",
                  "blocks", "warnings", "infos"):
            assert k in r
        st = r["steps"][0]
        for k in ("order", "line_kind", "emp_no", "label", "dept_name", "duty_name", "rule_step_no", "fixed_yn", "final_auth_yn",
                  "candidates", "notes", "delegate"):
            assert k in st
        assert st["label"] == "정민아 부장(팀장)" and st["dept_name"] == "PM팀" and st["duty_name"] == "팀장"


# ---------------------------------------------------------------- 7.4 ② 규칙 고르기

def _rule_form(s):
    fs = mk_form(s, amount=True)
    reg_row(s, fs, min_duty="팀원", no_amount=False, amount_from=Decimal(0), amount_to=None)
    return fs


def test_74_2_rule_lowest_priority_number_first(db):  # 7.4 2번: 조건이 맞는 것 가운데 순위가 가장 작은 것
    with db() as s:
        fs = _rule_form(s)
        mk_rule(s, fs, [step("결재", "직책", "대표", duty="대표")], rule_cd="R1", priority=90)
        mk_rule(s, fs, [step("결재", "직책", "대표", duty="대표")], rule_cd="R2", priority=50, cond_pjt=1)
        assert sug(s, "TST_ONE", KIM, amount=1, pjt=None)["rule_cd"] == "R1"
        assert sug(s, "TST_ONE", KIM, amount=1, pjt="P")["rule_cd"] == "R2"


def test_74_2_rule_tie_more_conditions_then_rule_seq(db):  # 7.4 2번: 순위가 같으면 조건 칸이 많은 것, 그래도 같으면 rule_seq가 작은 것
    with db() as s:
        fs = _rule_form(s)
        mk_rule(s, fs, [step("결재", "직책", "대표", duty="대표")], rule_cd="R1", priority=90)
        mk_rule(s, fs, [step("결재", "직책", "대표", duty="대표")], rule_cd="RA", priority=10, cond_dept_cd="D310")
        mk_rule(s, fs, [step("결재", "직책", "대표", duty="대표")], rule_cd="RB", priority=10, cond_pjt=1)
        assert sug(s, "TST_ONE", KIM, amount=1, pjt="P")["rule_cd"] == "RA"  # 둘 다 한 칸 → rule_seq가 작은 RA
        mk_rule(s, fs, [step("결재", "직책", "대표", duty="대표")], rule_cd="RC", priority=10, cond_dept_cd="D310", cond_pjt=1)
        assert sug(s, "TST_ONE", KIM, amount=1, pjt="P")["rule_cd"] == "RC"  # 조건 두 칸이 이긴다


def test_74_2_rule_conditions_amount_dept_project(db):  # 7.4 2번: 조건 = 금액 구간(이상 ≤ < 미만)·기안 부서(아래 포함이면 dept_chain)·프로젝트 문서
    with db() as s:
        fs = _rule_form(s)
        mk_rule(s, fs, [step("결재", "직책", "대표", duty="대표")], rule_cd="R1", priority=90)
        mk_rule(s, fs, [step("결재", "직책", "대표", duty="대표")], rule_cd="RM", priority=10, cond_amount_from=1000, cond_amount_to=2000)
        mk_rule(s, fs, [step("결재", "직책", "대표", duty="대표")], rule_cd="RD", priority=20, cond_dept_cd="D300")
        mk_rule(s, fs, [step("결재", "직책", "대표", duty="대표")], rule_cd="RS", priority=30, cond_dept_cd="D300", cond_dept_sub=True)
        mk_rule(s, fs, [step("결재", "직책", "대표", duty="대표")], rule_cd="RN", priority=40, cond_pjt=0)
        assert sug(s, "TST_ONE", HWANG, amount=999)["rule_cd"] == "RN"  # 금액 구간 밖, 재무팀, 프로젝트 아님 → RN(40)
        assert sug(s, "TST_ONE", HWANG, amount=1000)["rule_cd"] == "RM"
        assert sug(s, "TST_ONE", HWANG, amount=1999)["rule_cd"] == "RM"
        assert sug(s, "TST_ONE", HWANG, amount=2000)["rule_cd"] == "RN"  # 금액 미만은 포함하지 않는다
        assert sug(s, "TST_ONE", BAE, amount=1)["rule_cd"] == "RD"  # 기안 부서가 D300 그대로
        assert sug(s, "TST_ONE", KIM, amount=1, pjt="P")["rule_cd"] == "RS"  # D310은 D300 아래(아래 부서 포함) · RD는 정확히 D300만
        assert sug(s, "TST_ONE", HWANG, amount=1, pjt="P")["rule_cd"] == "R1"  # 프로젝트 문서라 RN(프로젝트 아님)이 빠진다
        assert sug(s, "TST_ONE", KIM, amount=None)["rule_cd"] == "RS"  # 금액이 없으면 금액 조건 규칙은 맞지 않는다


def test_74_2_no_rule_blocks_and_notifies(db, notices):  # 7.4 2번: 없으면 막음 규칙 없음과 AL-RULE-CHECK
    with db() as s:
        fs = mk_form(s)
        reg_row(s, fs, min_duty="팀원")
        from gw.modules.al.models import AlLineRule
        s.add(AlLineRule(rule_cd="RX", form_seq=fs, rule_name="프로젝트만", priority=1, cond_pjt=1, cond_dept_sub=False, use_yn=True,
                         check_yn=False))
        s.flush()
        with clock.freeze(datetime(2027, 1, 14, 9, 0)):
            r = sug(s, "TST_ONE", KIM)
        assert codes(r, "blocks") == ["규칙 없음"] and r["steps"] == [] and r["rule_seq"] is None
        assert notices[0]["rule_cd"] == "AL-RULE-CHECK" and notices[0]["dedup_key"] == f"norule:{fs}:2027-01-14"
        assert dict(notices[0]["recipients"])[uid(s, LIM)] == "결재관리자"


# ---------------------------------------------------------------- 7.4 ③ 단계 풀기: 지정방식 일곱 (7.4절 표)

@pytest.mark.parametrize("who_kind,kw,drafter,pm,expect", [
    ("기안자부서장", {}, KIM, None, JUNG),  # dept_head('D310')
    ("상위부서장", {"up": 1}, KIM, None, BAE),  # dept_chain('D310')의 1번째 D300
    ("지정부서장", {"dept": "D500"}, KIM, None, NOH),
    ("직책", {"duty": "대표"}, KIM, None, KANG),  # emp_by_duty(None, 대표)
    ("위로찾는직책", {"duty": "본부장"}, KIM, None, BAE),  # emp_by_duty('D310', 본부장, up=True)
    ("지정사원", {"emp": LIM}, KIM, None, LIM),
    ("프로젝트PM", {}, LEE, KIM, KIM),  # ctx.pjt_pm_emp_no
])
def test_74_3_resolve_each_who_kind(db, who_kind, kw, drafter, pm, expect):  # 7.4 3번 + 표: 지정방식마다 찾는 처리
    with db() as s:
        form = one_step_form(s, "결재", who_kind, **kw)
        r = sug(s, form, drafter, pm=pm, pjt="P" if pm else None)
        assert who(r) == [("결재", expect)] and r["blocks"] == []


def test_74_3_upper_dept_number_counts_from_self_zero(db):  # 7.4 표 상위부서장: 자기 부서가 0번째. 이하늘(D500) n=1 → 없음
    with db() as s:
        form = one_step_form(s, "결재", "상위부서장", up=1, missing="막기")
        r = sug(s, form, LEE)
        assert codes(r, "blocks") == ["찾을 수 없음"] and msgs(r, "blocks") == ["시험칸을 찾을 수 없음"]
        assert who(sug(s, form, KIM)) == [("결재", BAE)]


def test_74_3_found_person_must_join_line(db, make_user):  # 7.4 3번: 찾은 사람이 emp_can_join_line 거짓이면 "찾지 못함"으로 본다
    make_user("T8001", dept="D310", duty="팀장", work_status="휴직", emp_no="T8001")
    with db() as s:
        form = one_step_form(s, "결재", "지정사원", emp="T8001", missing="건너뛰기")
        r = sug(s, form, KIM)
        assert r["steps"] == [] and msgs(r, "warnings") == ["시험칸 없음"] and r["skipped"][0]["reason"] == "찾지 못함"
        form2_rule = rule_save({"form_seq": form_seq_of(s, "TST_ONE"), "rule_cd": "R9", "rule_name": "통제", "priority": 1, "cond_pjt": 1,
                                "steps": [step("결재", "기안자부서장", "팀장", missing="막기")]}, session=s)
        assert form2_rule["rule_seq"]
        # 통제기술 문서: 정민아는 자격이 없어 찾지 못함 → 막기
        r = sug(s, "TST_ONE", KIM, pjt="P", grade="통제기술")
        assert codes(r, "blocks") == ["찾을 수 없음"]
        assert who(sug(s, "TST_ONE", KIM, pjt="P", grade="사내")) == [("결재", JUNG)]


# ---------------------------------------------------------------- 7.4 ④ 찾지 못함 처리 (부서장이 비었을 때, if_missing 넷)

@pytest.fixture()
def empty_dept(db, make_user):
    """부서장이 없는 시험 부서 TQ1(사업관리본부 D300 아래). 기안자 T8101."""
    make_user("T8101", dept="TQ1", duty="팀원", emp_no="T8101")
    with db() as s:
        set_dept(s, "TQ1", up="D300", head=None)
    return "T8101"


def test_74_4_missing_raise_up(db, empty_dept):  # 7.4 4번 위로 올리기: dept_chain을 따라 위 부서장을 차례로 → 사업관리본부장
    with db() as s:
        form = one_step_form(s, "결재", "기안자부서장", missing="위로 올리기")
        r = sug(s, form, empty_dept)
        assert who(r) == [("결재", BAE)] and r["blocks"] == [] and r["steps"][0]["notes"] == ["위로 올림"]


def test_74_4_missing_skip(db, empty_dept):  # 7.4 4번 건너뛰기: 그 단계를 빼고 경고 {표시 이름} 없음
    with db() as s:
        fs = mk_form(s)
        reg_row(s, fs, min_duty="팀원")
        mk_rule(s, fs, [step("결재", "기안자부서장", "팀장", missing="건너뛰기"), step("결재", "직책", "대표", duty="대표")])
        r = sug(s, "TST_ONE", empty_dept)
        assert who(r) == [("결재", KANG)] and msgs(r, "warnings") == ["팀장 없음"]
        assert r["skipped"] == [{"rule_step_no": 1, "label": "팀장", "reason": "찾지 못함", "who_kind": "기안자부서장"}]


def test_74_4_missing_drafter_chooses(db, empty_dept):  # 7.4 4번 기안자가 고름: 빈 칸으로 두고 막음 결재자 고르기
    with db() as s:
        fs = mk_form(s)
        reg_row(s, fs, min_duty="팀원")
        mk_rule(s, fs, [step("결재", "기안자부서장", "팀장", missing="기안자가 고름"), step("결재", "직책", "대표", duty="대표")])
        r = sug(s, "TST_ONE", empty_dept)
        assert codes(r, "blocks") == ["결재자 고르기"]
        assert [(x["emp_no"], x["label"]) for x in r["steps"]] == [(None, "팀장"), (KANG, "강태호 대표이사(대표)")]


def test_74_4_missing_block_notifies_once_a_day(db, empty_dept, notices):  # 7.4 4번 막기: 막음 {표시 이름}을 찾을 수 없음 + AL-RULE-CHECK(같은 단계는 하루 한 번)
    with db() as s:
        form = one_step_form(s, "결재", "기안자부서장", missing="막기")
        with clock.freeze(datetime(2027, 1, 14, 9, 0)):
            r = sug(s, form, empty_dept)
            sug(s, form, empty_dept)
        assert msgs(r, "blocks") == ["시험칸을 찾을 수 없음"]
        n = [x for x in notices if x["rule_cd"] == "AL-RULE-CHECK"]
        assert len(n) == 2 and n[0]["dedup_key"] == n[1]["dedup_key"]  # 같은 키 = 엔진이 하루 한 번만 넣는다
        assert n[0]["dedup_key"].endswith(":1:2027-01-14") and n[0]["params"]["label"] == "시험칸"
        assert sug(s, form, empty_dept, notify=False) and len([x for x in notices if x["rule_cd"] == "AL-RULE-CHECK"]) == 2  # [추천 시험]은 알리지 않는다


def test_74_4_dept_head_none_for_seed_steps(db, empty_dept):  # 7.4 표 아래: seed의 팀장 단계 위로 올리기 / 본부장 건너뛰기 / 지정부서장 막기
    with db() as s:
        # R4 ① 팀장(위로 올리기): 팀장이 없으면 본부장이 결재 → ② 본부장(건너뛰기)도 같은 사람이라 합쳐 배성훈 하나
        r = sug(s, "GEN_DRAFT", empty_dept)
        assert who(r) == [("결재", BAE)] and r["blocks"] == []
        # D500 팀장 자리를 비우면 R1 ② 구매팀장(막기): 막음
        set_dept(s, "D500", up=None, head=None)
        r = sug(s, "ERP_PJT_PUR", LEE, amount=1_000_000, pjt=PJT, pm=KIM, on=D(2026, 11, 18))
        assert msgs(r, "blocks") == ["구매팀장을 찾을 수 없음"]


# ---------------------------------------------------------------- 7.4 ⑤ 여러 명

def test_74_5_many_by_duty_returns_candidates(db, make_user):  # 7.4 5번: 직책 방식에서 사람이 둘 이상이면 후보를 돌려주고 막음 결재자 고르기. 아무나 고르지 않는다
    make_user("T8201", dept="D100", duty="대표", emp_no="T8201", grade="대표이사")
    with db() as s:
        form = one_step_form(s, "결재", "직책", duty="대표")
        r = sug(s, form, KIM)
        assert codes(r, "blocks") == ["결재자 고르기"]
        only = r["steps"][0]
        assert only["emp_no"] is None and sorted(c["emp_no"] for c in only["candidates"]) == sorted([KANG, "T8201"])
        # 전결 구간에서 잘리는 칸의 막음은 남기지 않는다: 기안서 R4는 본부장(배성훈)에서 끝나 대표 칸이 빠진다
        assert sug(s, "GEN_DRAFT", KIM)["blocks"] == []


# ---------------------------------------------------------------- 7.4 ⑥ 기안자 본인 칸

def test_74_6_drafter_is_dept_head_goes_up_once(db):  # 7.4 6번: 풀린 사람이 기안자면 그 단계의 부서에서 위로 올리기를 한 번 → 바로 위 부서장. 안내 기안자 본인 칸: A → B
    with db() as s:
        r = sug(s, "GEN_DRAFT", JUNG)
        assert who(r) == [("결재", BAE)]
        assert "기안자 본인 칸: 정민아 부장 → 배성훈 상무" in msgs(r, "infos")


def test_74_6_no_upper_dept_drops_the_step(db):  # 7.4 6번: 위 부서가 없으면 그 단계를 뺀다
    with db() as s:
        r = sug(s, "ERP_PJT_PUR", NOH, amount=30_000_000, pjt=PJT, pm=KIM, on=D(2027, 1, 14))
        assert who(r) == [("협조", KIM), ("결재", BAE)]
        assert {"rule_step_no": 2, "label": "구매팀장", "reason": "기안자 본인", "who_kind": "지정부서장"} in r["skipped"]
        assert "기안자 본인 칸: 노은정 차장 → (위 부서 없음, 칸 뺌)" in msgs(r, "infos")


def test_74_6_drafter_never_in_receivers_or_line(db):  # 7.3·7.4: 결재선에는 기안자가 없다(수신·열람에 있으면 뺀다)
    with db() as s:
        fs = mk_form(s)
        reg_row(s, fs, min_duty="팀원")
        mk_rule(s, fs, [step("결재", "직책", "대표", duty="대표"), step("수신", "지정사원", "받는 이", emp=KIM),
                        step("열람", "지정사원", "보는 이", emp=KANG)])
        r = sug(s, "TST_ONE", KIM)
        assert r["receivers"] == [] and r["viewers"] == []
        assert msgs(r, "infos").count("수신·열람에서 뺌: 김도윤 대리") == 1 and "수신·열람에서 뺌: 강태호 대표이사" in msgs(r, "infos")


# ---------------------------------------------------------------- 7.4 ⑦ 같은 사람 합치기

def test_74_7_merge_cooperation_then_approval_becomes_one_approval(db):  # 7.4 7번 (협조 → 결재 합침)
    with db() as s:
        fs = mk_form(s)
        reg_row(s, fs, min_duty="팀원")
        mk_rule(s, fs, [step("협조", "지정부서장", "재무협조", dept="D120", fixed=True), step("결재", "지정부서장", "재무결재", dept="D120")])
        r = sug(s, "TST_ONE", KIM)
        assert who(r) == [("결재", LIM)] and "같은 사람 합침" in r["steps"][0]["notes"]
        assert r["steps"][0]["rule_step_no"] == 2 and r["steps"][0]["fixed_yn"] is True and "같은 사람 합침: 임수빈 부장" in msgs(r, "infos")


def test_74_7_merge_approval_then_cooperation_still_approval(db):  # 7.4 7번 (결재 → 협조 합침: 구분은 결재, 자리는 마지막)
    with db() as s:
        fs = mk_form(s)
        reg_row(s, fs, min_duty="대표")
        mk_rule(s, fs, [step("결재", "지정부서장", "재무결재", dept="D120"), step("결재", "지정부서장", "구매", dept="D500"),
                        step("협조", "지정부서장", "재무협조", dept="D120"), step("결재", "직책", "대표", duty="대표")])
        r = sug(s, "TST_ONE", KIM)
        assert who(r) == [("결재", NOH), ("결재", LIM), ("결재", KANG)]


def test_74_7_seed_r4_drafter_head_and_upper_merge(db):  # 7.13 [추천 시험] 2: 정민아 기안서 → 정민아 칸이 배성훈으로 올라가고 ②도 배성훈 → 합침
    with db() as s:
        r = sug(s, "GEN_DRAFT", JUNG)
        assert who(r) == [("결재", BAE)] and "같은 사람 합침" in r["steps"][0]["notes"]


# ---------------------------------------------------------------- 7.4 ⑧ 전결 자르기

def test_74_8_cut_after_first_qualified_step(db):  # 7.4 8번: 전결 최소 직책 이상인 첫 결재 칸이 전결 단계, 뒤 결재·협조 칸을 모두 뺀다(안내 전결 구간이라 생략)
    with db() as s:
        r = sug(s, "ERP_PJT_PUR", LEE, amount=49_999_999, pjt=PJT, pm=KIM, on=D(2026, 11, 18))  # 행 1(팀장)
        assert who(r) == [("협조", KIM), ("결재", NOH)] and r["steps"][-1]["final_auth_yn"] is True and r["final_auth_order"] == 2
        assert r["band_label"] == "5천만 원 미만 · 팀장 전결" and r["reg_row_no"] == 1
        assert msgs(r, "infos") == ["전결 구간이라 생략: 사업관리본부장", "전결 구간이라 생략: 대표"]
        assert [x["reason"] for x in r["skipped"]] == ["전결 구간", "전결 구간"]
        r = sug(s, "ERP_PJT_PUR", LEE, amount=50_000_000, pjt=PJT, pm=KIM, on=D(2026, 11, 18))  # 행 2(본부장)
        assert who(r) == [("협조", KIM), ("결재", NOH), ("결재", BAE)] and r["final_auth_order"] == 3
        r = sug(s, "ERP_PJT_PUR", LEE, amount=500_000_000, pjt=PJT, pm=KIM, on=D(2026, 11, 18))  # 행 3(전결 없음): 자르지 않는다
        assert who(r)[-1] == ("결재", KANG) and len(r["steps"]) == 4 and r["final_auth_order"] is None
        assert all(not x["final_auth_yn"] for x in r["steps"]) and r["band_label"] == "5억 원 이상 · 전결 없음"
        assert r["infos"] == []


def test_74_8_cooperation_step_never_final(db):  # 7.4 8번: 결재 칸만 본다. 협조 칸은 전결 단계가 될 수 없다(김도윤은 팀원이라 어차피 서열 미달)
    with db() as s:
        fs = mk_form(s)
        reg_row(s, fs, min_duty="팀장")
        mk_rule(s, fs, [step("협조", "지정부서장", "협조", dept="D120"), step("결재", "지정부서장", "결재", dept="D500")])
        r = sug(s, "TST_ONE", KIM)
        assert who(r) == [("협조", LIM), ("결재", NOH)] and r["steps"][0]["final_auth_yn"] is False and r["final_auth_order"] == 2


def test_74_8_no_final_approver_blocks_and_notifies(db, notices):  # 7.4 8번: 맞는 칸이 없으면 자르지 않고 막음 전결권자 없음 + AL-RULE-CHECK
    with db() as s:
        fs = mk_form(s)
        reg_row(s, fs, min_duty="본부장")
        mk_rule(s, fs, [step("결재", "지정부서장", "구매", dept="D500"), step("결재", "지정부서장", "재무", dept="D120")])
        with clock.freeze(datetime(2027, 1, 14, 9, 0)):
            r = sug(s, "TST_ONE", KIM)
        assert codes(r, "blocks") == ["전결권자 없음"] and len(r["steps"]) == 2 and r["final_auth_order"] is None
        n = [x for x in notices if x["rule_cd"] == "AL-RULE-CHECK"]
        assert len(n) == 1 and n[0]["params"]["reason"] == "전결권자 없음"


def test_74_8_amount_missing_on_amount_form(db):  # 금액 양식인데 금액이 없으면 자르지 않고 경고 결재 금액 없음(작성 화면이 금액 입력 전에 열릴 수 있다)
    with db() as s:
        r = sug(s, "GEN_APPR", KIM)
        assert who(r) == [("결재", JUNG), ("결재", BAE), ("결재", KANG)] and codes(r, "warnings") == ["결재 금액 없음"]
        assert r["reg_row_no"] is None and r["blocks"] == []


def test_74_8_no_reg_row_blocks(db):  # 판에 그 양식의 행이 없으면 막음 규정 없음
    with db() as s:
        fs = mk_form(s)
        mk_rule(s, fs, [step("결재", "직책", "대표", duty="대표")])
        r = sug(s, "TST_ONE", KIM)
        assert codes(r, "blocks") == ["규정 없음"]


def test_74_8_cut_drops_blocks_of_cut_steps(db):  # 잘린 뒤 칸의 막음·경고는 남기지 않는다(전결 구간에서 끝나는 문서가 뒤 칸 때문에 막히지 않게)
    with db() as s:
        set_dept(s, "D300", up=None, head=None)  # 사업관리본부장 자리가 빔
        r = sug(s, "ERP_PJT_PUR", LEE, amount=1_000_000, pjt=PJT, pm=KIM, on=D(2026, 11, 18))  # 팀장 전결: ③ 막기는 잘린 칸
        assert who(r) == [("협조", KIM), ("결재", NOH)] and r["blocks"] == []
        r = sug(s, "ERP_PJT_PUR", LEE, amount=100_000_000, pjt=PJT, pm=KIM, on=D(2026, 11, 18))  # 본부장 전결인데 본부장이 비었다
        assert msgs(r, "blocks") == ["사업관리본부장을 찾을 수 없음"] and r["steps"][2]["emp_no"] is None


# ---------------------------------------------------------------- 7.4 ⑨ 수신·열람 단계

def test_74_9_receivers_and_viewers(db):  # 7.4 9번: 결재·협조와 같은 방식으로 풀되 부서 수신은 부서 그대로. 7.3 중복 규칙으로 거른다
    with db() as s:
        fs = mk_form(s)
        reg_row(s, fs, min_duty="팀원")
        mk_rule(s, fs, [step("결재", "지정부서장", "재무", dept="D120"), step("수신", "지정부서장", "보안팀 수신", dept="D130"),
                        step("수신", "지정사원", "사원 수신", emp=NOH), step("열람", "직책", "대표 열람", duty="대표"),
                        step("열람", "지정사원", "재무 열람", emp=LIM)])
        r = sug(s, "TST_ONE", KIM)
        assert r["receivers"] == [{"kind": "부서", "emp_no": None, "dept_cd": "D130", "label": "정보보안팀"},
                                  {"kind": "사원", "emp_no": NOH, "dept_cd": None, "label": "노은정 차장(팀장)"}]
        assert r["viewers"] == [{"emp_no": KANG, "label": "강태호 대표이사(대표)"}]  # 임수빈은 결재선에 있어 뺀다
        assert "수신·열람에서 뺌: 임수빈 부장" in msgs(r, "infos")


def test_74_9_ended_dept_receiver_follows_if_missing(db):  # 7.3 수신 부서: 종료된 부서는 넣지 않는다(찾지 못함 처리)
    with db() as s:
        fs = mk_form(s)
        reg_row(s, fs, min_duty="팀원")
        mk_rule(s, fs, [step("결재", "직책", "대표", duty="대표"), step("수신", "지정부서장", "수신", dept="D130", missing="건너뛰기")])
        set_dept(s, "D130", up="D100", head="110008", end=D(2025, 12, 31))
        r = sug(s, "TST_ONE", KIM)
        assert r["receivers"] == [] and msgs(r, "warnings") == ["수신 없음"]


# ---------------------------------------------------------------- 7.4 ⑩ 대결 예고

def test_74_10_delegation_notice(db):  # 7.4 10번: 결재·협조의 사람마다 delegate_of로 안내 부재 {기간} → {대결자}. 7.13 문서 C
    with db() as s:
        absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), JO, status="예정")
        r = sug(s, "ERP_SLIP", HWANG, amount=4_620_000, grade="사내", on=D(2027, 1, 15))
        assert who(r) == [("결재", LIM)] and r["steps"][0]["final_auth_yn"] is True
        assert r["steps"][0]["delegate"] == {"emp_no": JO, "label": "조현우 과장(파트장)", "from": D(2027, 1, 15), "to": D(2027, 1, 19)}
        assert "부재 2027-01-15 ~ 2027-01-19 → 조현우 과장" in msgs(r, "infos")
        assert sug(s, "ERP_SLIP", HWANG, amount=4_620_000, on=D(2027, 1, 14))["steps"][0]["delegate"] is None


# ---------------------------------------------------------------- 7.13 시연 견본

def test_713_doc_a_budget(db):  # 7.13 문서 A: 김도윤 → 정민아 → 협조 임수빈 → 배성훈 → 강태호. 규칙 R2, 판 1 행 4, 수정 범위 고정
    with db() as s:
        r = sug(s, "ERP_PJT_BGT", KIM, dept="D310", amount=3_280_000_000, pjt=PJT, pm=KIM, grade="대외비", on=D(2026, 3, 9))
        assert (r["rule_cd"], r["reg_rev"], r["reg_row_no"], r["edit_scope"]) == ("R2", 1, 4, "고정")
        assert who(r) == [("결재", JUNG), ("협조", LIM), ("결재", BAE), ("결재", KANG)]
        assert [x["rule_step_no"] for x in r["steps"]] == [1, 2, 3, 4] and all(x["fixed_yn"] for x in r["steps"])
        assert r["final_auth_order"] is None and r["infos"] == [] and r["blocks"] == [] and r["warnings"] == []
        assert r["steps"][1]["dept_name"] == "재무팀" and r["steps"][2]["label"] == "배성훈 상무(본부장)"


@pytest.mark.parametrize("on", [D(2026, 11, 16), D(2026, 11, 18)])
def test_713_doc_b1_b2_project_purchase(db, on):  # 7.13 문서 B-1·B-2: 이하늘 → 협조 김도윤 → 노은정 → 배성훈(전결 단계), 대표 칸 없음
    with db() as s:
        r = sug(s, "ERP_PJT_PUR", LEE, dept="D500", amount=168_300_000, pjt=PJT, pm=KIM, grade="대외비", on=on)
        assert (r["rule_cd"], r["reg_rev"], r["reg_row_no"], r["edit_scope"]) == ("R1", 1, 2, "더하기만")
        assert who(r) == [("협조", KIM), ("결재", NOH), ("결재", BAE)]
        assert [x["final_auth_yn"] for x in r["steps"]] == [False, False, True] and r["final_auth_order"] == 3
        assert r["band_label"] == "5천만 원 이상 5억 원 미만 · 본부장 전결"
        assert msgs(r, "infos") == ["전결 구간이라 생략: 대표"] and r["skipped"][0]["rule_step_no"] == 4
        assert r["steps"][0]["label"] == "김도윤 대리(팀원)" and r["steps"][0]["rule_step_no"] == 1


def test_713_purchase_team_is_independent_so_division_head_is_d300(db):  # 7.13 구매팀 독립: R1 ③이 지정부서장 D300이라 이하늘도 막히지 않는다(상위부서장(1)이면 막혔을 것)
    with db() as s:
        r = sug(s, "ERP_PJT_PUR", LEE, amount=168_300_000, pjt=PJT, pm=KIM)
        assert r["blocks"] == [] and r["steps"][2]["emp_no"] == BAE and r["steps"][2]["dept_name"] == "사업관리본부"


def test_713_doc_c_slip_without_and_with_project(db):  # 7.13 문서 C: 프로젝트 번호 없는 것은 R3, 있는 것은 R3P(협조 PM + 재무팀장)
    with db() as s:
        r = sug(s, "ERP_SLIP", HWANG, amount=4_620_000, grade="사내", on=D(2027, 1, 15))
        assert (r["rule_cd"], r["reg_row_no"]) == ("R3", 5) and who(r) == [("결재", LIM)]
        r = sug(s, "ERP_SLIP", HWANG, amount=4_620_000, pjt=PJT, pm=KIM, grade="사내", on=D(2027, 1, 15))
        assert (r["rule_cd"], r["reg_row_no"]) == ("R3P", 5) and who(r) == [("협조", KIM), ("결재", LIM)]
        r = sug(s, "ERP_SLIP", HWANG, amount=4_620_000, pjt=PJT, pm=None, on=D(2027, 1, 15))  # PM이 없으면 건너뛰기: 경고
        assert who(r) == [("결재", LIM)] and msgs(r, "warnings") == ["프로젝트 PM 없음"]


def test_713_doc_d_draft(db):  # 7.13 문서 D: 김도윤 → 정민아 → 배성훈(전결 단계), 대표는 "전결 구간이라 생략: 대표"
    with db() as s:
        r = sug(s, "GEN_DRAFT", KIM, dept="D310", grade="사내", on=D(2027, 1, 14))
        assert (r["rule_cd"], r["reg_row_no"], r["band_label"]) == ("R4", 6, "금액 없음 · 본부장 전결")
        assert who(r) == [("결재", JUNG), ("결재", BAE)] and r["steps"][1]["final_auth_yn"] is True
        assert msgs(r, "infos") == ["전결 구간이라 생략: 대표"]


def test_713_trial_1_purchase_team_draft_goes_to_ceo(db):  # 7.13 [추천 시험] 1: 이하늘(D500) 기안서 → 노은정 → 강태호(전결 단계). 경고 "본부장 없음"
    with db() as s:
        r = sug(s, "GEN_DRAFT", LEE)
        assert who(r) == [("결재", NOH), ("결재", KANG)] and r["steps"][1]["final_auth_yn"] is True
        assert msgs(r, "warnings") == ["본부장 없음"] and r["infos"] == []


def test_713_trial_2_team_head_draft(db):  # 7.13 [추천 시험] 2: 정민아 → 배성훈(전결 단계), 안내 "기안자 본인 칸: 정민아 → 배성훈"
    with db() as s:
        r = sug(s, "GEN_DRAFT", JUNG)
        assert who(r) == [("결재", BAE)] and r["steps"][0]["final_auth_yn"] is True
        assert "기안자 본인 칸: 정민아 부장 → 배성훈 상무" in msgs(r, "infos")


def test_713_trial_3_purchase_head_drafts_project_purchase(db):  # 7.13 [추천 시험] 3: 노은정, 3천만 원, PM 김도윤 → 노은정 → 협조 김도윤 → 배성훈(전결 단계)
    with db() as s:
        r = sug(s, "ERP_PJT_PUR", NOH, amount=30_000_000, pjt=PJT, pm=KIM)
        assert (r["reg_row_no"], who(r)) == (1, [("협조", KIM), ("결재", BAE)]) and r["steps"][-1]["final_auth_yn"] is True
        assert r["blocks"] == []


def test_713_trial_4_finance_head_drafts_slip(db):  # 7.13 [추천 시험] 4: 임수빈, 120만 원 → 강태호(전결 단계), D120 위 D100의 장으로 올림
    with db() as s:
        r = sug(s, "ERP_SLIP", LIM, amount=1_200_000)
        assert who(r) == [("결재", KANG)] and r["steps"][0]["final_auth_yn"] is True
        assert "기안자 본인 칸: 임수빈 부장 → 강태호 대표이사" in msgs(r, "infos")


def test_74_pure_same_input_same_output(db):  # 7.4: 같은 입력·같은 DB 상태면 같은 답(캐시하지 않는다)
    with db() as s:
        a = sug(s, "ERP_PJT_PUR", LEE, amount=168_300_000, pjt=PJT, pm=KIM)
        assert a == sug(s, "ERP_PJT_PUR", LEE, amount=168_300_000, pjt=PJT, pm=KIM)
        set_duty(s, NOH, "본부장")  # 구매팀장의 직책이 올라가면 전결 단계가 바뀐다
        assert sug(s, "ERP_PJT_PUR", LEE, amount=168_300_000, pjt=PJT, pm=KIM)["final_auth_order"] == 2
