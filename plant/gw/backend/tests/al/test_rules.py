"""02 5.3 결재선 규칙 저장 규칙 ①~⑤, [추천 시험], 규칙 점검(7.9·7.11 ④의 풀이), 3.5절 seed 규칙의 오늘 풀이."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Invalid, NotFound

from gw.modules.al.models import AlLineRule, AlLineRuleStep
from gw.modules.al.services import (
    line_suggest, rule_copy, rule_delete, rule_get, rule_list, rule_problems, rule_save, rule_try,
)
from gw.modules.sy.models import SyDataChangeLog

from tests.al.helpers import BAE, JUNG, KANG, KIM, LEE, LIM, NOH, form_seq_of, mk_form, mk_rule, reg_row, set_dept, step


def save(s, form, steps, **kw):
    data = {"form_seq": form, "rule_name": "시험", "priority": 90, "steps": steps}
    data.update(kw)
    return rule_save(data, session=s)


def err(e):
    return [(x.field, x.message) for x in e.value.errors]


# ---------------------------------------------------------------- 5.3 규칙 ①~④

def test_53_1_every_active_form_needs_unconditional_rule(db):  # 5.3 ①: 사용 중인 양식마다 조건 없는 규칙이 하나 있어야 저장된다
    with db() as s:
        fs = mk_form(s)
        with pytest.raises(Invalid) as e:
            save(s, fs, [step("결재", "직책", "대표", duty="대표")], cond_pjt=1)  # 조건 있는 규칙만으로는 안 된다
        assert "조건 없는 사용 중 규칙" in str(e.value)
        r = save(s, fs, [step("결재", "직책", "대표", duty="대표")])
        assert r["rule_cd"] == "R1"
        save(s, fs, [step("결재", "직책", "대표", duty="대표")], priority=10, cond_pjt=1)  # 조건 없는 규칙이 있으면 된다
        with pytest.raises(Invalid):  # 조건 없는 규칙을 사용 안 함으로 바꾸면 ① 위반
            rule_save({"use_yn": False}, rule_seq=r["rule_seq"], session=s)
        with pytest.raises(Conflict):  # 지우기도 같다
            rule_delete(r["rule_seq"], session=s)
        with pytest.raises(Invalid):  # 조건을 붙이면 조건 없는 규칙이 사라진다
            rule_save({"cond_pjt": 0}, rule_seq=r["rule_seq"], session=s)


def test_53_1_disabled_form_may_have_no_unconditional_rule(db):  # 5.3 ①은 사용 중인 양식만: 사용 안 함 양식은 조건 규칙만 있어도 된다
    with db() as s:
        fs = form_seq_of(s, "ERP_PUR")  # 2차라 꺼진 양식(R6 조건 없음)
        assert rule_list(form_seq=fs, session=s)[0]["rule_cd"] == "R6"
        save(s, fs, [step("결재", "직책", "대표", duty="대표")], cond_pjt=1, priority=5)
        rule_delete(s.scalars(select(AlLineRule.rule_seq).where(AlLineRule.rule_cd == "R6")).one(), session=s)


def test_53_2_same_priority_and_condition(db):  # 5.3 ②: 같은 양식에 순위와 조건이 같은 사용 중 규칙 둘을 저장할 수 없다
    with db() as s:
        fs = mk_form(s)
        save(s, fs, [step("결재", "직책", "대표", duty="대표")])
        with pytest.raises(Invalid) as e:
            save(s, fs, [step("결재", "직책", "대표", duty="대표")])
        assert "순위와 조건이 같은 사용 중 규칙(R1)" in str(e.value)
        save(s, fs, [step("결재", "직책", "대표", duty="대표")], priority=89)  # 순위가 다르면 된다
        save(s, fs, [step("결재", "직책", "대표", duty="대표")], cond_pjt=1)  # 조건이 다르면 된다
        save(s, fs, [step("결재", "직책", "대표", duty="대표")], use_yn=False)  # 사용 안 함은 세지 않는다


def test_53_3_steps(db):  # 5.3 ③: 결재 단계가 하나도 없는 규칙은 저장할 수 없다. 단계의 마지막 결재·협조 칸은 결재여야 한다
    with db() as s:
        fs = mk_form(s)
        with pytest.raises(Invalid) as e:
            save(s, fs, [])
        assert "결재 단계가 하나도 없는" in str(e.value)
        with pytest.raises(Invalid):
            save(s, fs, [step("협조", "직책", "대표", duty="대표")])
        with pytest.raises(Invalid) as e:
            save(s, fs, [step("결재", "직책", "대표", duty="대표"), step("협조", "지정부서장", "재무", dept="D120")])
        assert "마지막 결재·협조 칸은 결재" in str(e.value)
        save(s, fs, [step("협조", "지정부서장", "재무", dept="D120"), step("결재", "직책", "대표", duty="대표"),
                     step("수신", "지정부서장", "받는 곳", dept="D130")])  # 수신·열람은 마지막 칸 검사에 세지 않는다


def test_53_4_designated_employee_warns(db):  # 5.3 ④: 지정방식 지정사원 → 경고 "사람이 바뀌면 규칙을 고쳐야 합니다. 부서장·직책 방식을 먼저 쓰십시오"
    with db() as s:
        fs = mk_form(s)
        r = save(s, fs, [step("결재", "지정사원", "대표", emp=KANG)])
        assert r["warnings"] == ["사람이 바뀌면 규칙을 고쳐야 합니다. 부서장·직책 방식을 먼저 쓰십시오"]
        r = save(s, fs, [step("결재", "직책", "대표", duty="대표")], priority=1)
        assert r["warnings"] == []


def test_53_step_value_checks(db):  # 5.3 시트: 지정방식에 따라 값(부서·직책·사원·상위 단계 수)이 맞아야 한다
    with db() as s:
        fs = mk_form(s)
        with pytest.raises(Invalid) as e:
            save(s, fs, [step("결재", "지정부서장", "x", dept="NOPE"), step("결재", "직책", "y", duty="없는직책"),
                         step("결재", "지정사원", "z", emp="NOPE"), step("결재", "상위부서장", "w", up=0), step("결재", "직책", "", duty="대표"),
                         {"line_kind": "기안", "who_kind": "직책", "label": "q", "if_missing": "막기"}])
        fields = {(x.row, x.field) for x in e.value.errors}
        assert {(0, "who_dept_cd"), (1, "who_duty_cd"), (2, "who_emp_no"), (3, "up_level"), (4, "label"), (5, "line_kind")} <= fields
        with pytest.raises(Invalid):
            save(s, fs, [step("결재", "직책", "x", duty="대표", missing="몰라")])
        with pytest.raises(Invalid):
            save(s, fs, [step("결재", "직책", "x", duty="대표")], priority=None)
        with pytest.raises(Invalid):
            save(s, fs, [step("결재", "직책", "x", duty="대표")], cond_amount_from=100, cond_amount_to=50)
        with pytest.raises(Invalid):
            save(s, fs, [step("결재", "직책", "x", duty="대표")], cond_dept_cd="NOPE", priority=3)
        with pytest.raises(NotFound):
            rule_save({}, rule_seq=9999, session=s)


def test_53_edit_replaces_steps_and_keeps_rule(db):  # 규칙 고치기: 단계를 통째로 바꾸고 규칙 번호는 그대로
    with db() as s:
        fs = mk_form(s)
        r = save(s, fs, [step("결재", "직책", "대표", duty="대표")])
        r2 = rule_save({"rule_name": "고침", "steps": [step("협조", "지정부서장", "재무", dept="D120"), step("결재", "직책", "대표", duty="대표")]},
                       rule_seq=r["rule_seq"], session=s)
        assert r2["rule_seq"] == r["rule_seq"]
        g = rule_get(r["rule_seq"], session=s)
        assert g["rule_name"] == "고침" and [x["label"] for x in g["steps"]] == ["재무", "대표"] and [x["step_no"] for x in g["steps"]] == [1, 2]


def test_53_5_changes_are_audited(db):  # 5.3 ⑤: 저장은 변경 기록에 남는다(__change_log__)
    with db() as s:
        fs = mk_form(s)
        r = save(s, fs, [step("결재", "직책", "대표", duty="대표")])
        s.flush()
        tables = {x.table_name for x in s.scalars(select(SyDataChangeLog))}
        assert {"al_line_rule", "al_line_rule_step"} <= tables and r["rule_seq"]


def test_53_try_does_not_save_or_notify(db, notices):  # 5.3 [추천 시험]: 저장하지 않고 알리지 않는다. 결과는 line_suggest와 같다 + 판 이름
    with db() as s:
        before = s.scalar(select(AlLineRule.rule_seq).order_by(AlLineRule.rule_seq.desc()))
        r = rule_try("ERP_PJT_PUR", LEE, amount=168_300_000, pjt_no="P", pjt_pm_emp_no=KIM, sec_grade="대외비", on_date=date(2026, 11, 18), session=s)
        assert r["rule_cd"] == "R1" and r["reg_name"] == "위임전결 규정(결재 금액)"
        assert [x["emp_no"] for x in r["steps"]] == [KIM, NOH, BAE]
        set_dept(s, "D500", up=None, head=None)
        r = rule_try("ERP_PJT_PUR", LEE, amount=168_300_000, pjt_no="P", pjt_pm_emp_no=KIM, on_date=date(2026, 11, 18), session=s)
        assert [b["message"] for b in r["blocks"]] == ["구매팀장을 찾을 수 없음"] and notices == []
        assert s.scalar(select(AlLineRule.rule_seq).order_by(AlLineRule.rule_seq.desc())) == before


def test_53_copy_is_disabled_copy(db):  # 5.3 [규칙 복사]: 순위·조건 충돌(②)을 피하려고 사용 안 함으로 만든다
    with db() as s:
        src = s.scalars(select(AlLineRule).where(AlLineRule.rule_cd == "R1")).one()
        r = rule_copy(src.rule_seq, session=s)
        c = rule_get(r["rule_seq"], session=s)
        assert (c["rule_cd"], c["use_yn"], c["rule_name"]) == ("R2", False, "프로젝트 구매 결재선 (복사)")
        assert [x["label"] for x in c["steps"]] == [x["label"] for x in rule_get(src.rule_seq, session=s)["steps"]]


# ---------------------------------------------------------------- 3.5 seed 규칙의 오늘 풀이, 점검

def test_35_seed_rules_resolve_today(db):  # 3.5 오늘 풀리는 사람(기안자와 상관없는 방식만): R1 ② 노은정·③ 배성훈·④ 강태호, 기안자 방식은 "기안자마다 다름"
    with db() as s:
        g = rule_get(s.scalars(select(AlLineRule.rule_seq).where(AlLineRule.rule_cd == "R1")).one(), session=s)
        assert [x["today_who"] for x in g["steps"]] == ["프로젝트마다 다름", "노은정 차장(팀장)", "배성훈 상무(본부장)", "강태호 대표이사(대표)"]
        g = rule_get(s.scalars(select(AlLineRule.rule_seq).where(AlLineRule.rule_cd == "R4")).one(), session=s)
        assert [x["today_who"] for x in g["steps"]][:2] == ["기안자마다 다름", "기안자마다 다름"] and g["cond_summary"] == "없음"
        assert all(rule_problems(s, r) == [] for r in s.scalars(select(AlLineRule)))  # seed는 모두 풀린다


def test_79_rule_problems_kinds(db, make_user):  # 7.11 ④: 지정부서장 단계의 부서장 없음·부서 종료, 지정사원 퇴직, 직책자 없음
    make_user("T6001", dept="D310", duty="팀장", work_status="퇴직", emp_no="T6001")
    with db() as s:
        fs = mk_form(s)
        reg_row(s, fs, min_duty="팀원")
        rs = save(s, fs, [step("결재", "지정부서장", "재무", dept="D120"), step("결재", "지정부서장", "보안", dept="D130"),
                          step("결재", "지정사원", "사원", emp="T6001"), step("결재", "직책", "공장장", duty="공장장")])["rule_seq"]
        r = s.get(AlLineRule, rs)
        assert [(p["step_no"], p["kind"]) for p in rule_problems(s, r)] == [(3, "규칙 사원 퇴직·휴직"), (4, "규칙 부서장 없음")]
        set_dept(s, "D120", up="D100", head=None)
        set_dept(s, "D130", up="D100", head="110008", end=date(2025, 12, 31))
        assert [(p["step_no"], p["kind"]) for p in rule_problems(s, r)] == [(1, "규칙 부서장 없음"), (2, "규칙 부서 종료"), (3, "규칙 사원 퇴직·휴직"),
                                                                       (4, "규칙 부서장 없음")]
        assert rule_problems(s, r)[0]["summary"].startswith(f"{r.rule_cd} 1단계 재무: 재무팀의 부서장이 비어")


def test_79_rule_list_filters(db):  # 02-03 조회조건: 양식·사용 여부·점검 필요만
    with db() as s:
        assert len(rule_list(session=s)) == 8
        assert [r["rule_cd"] for r in rule_list(form_seq="ERP_SLIP", session=s)] == ["R3P", "R3"]  # 순위(10, 90) 순
        assert rule_list(use=False, session=s) == [] and rule_list(check_only=True, session=s) == []
        row = s.scalars(select(AlLineRule).where(AlLineRule.rule_cd == "R3")).one()
        row.check_yn, row.check_reason = True, "점검"
        assert [r["rule_cd"] for r in rule_list(check_only=True, session=s)] == ["R3"]
        assert rule_list(session=s)[0]["step_count"] >= 1
