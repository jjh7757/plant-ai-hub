"""02 3.5 결재선 규칙, 3.6 전결 규정 1판, 3.7 직책 서열 seed가 설계서 표·개요 10.2절·7.13절과 같은지."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from gw.modules.al.models import AlDutyRank, AlFinalReg, AlFinalRegRow, AlLineRule, AlLineRuleStep
from gw.modules.fm.models import FmForm
from gw.modules.og.services import dept_head, emp_get
from gw.modules.sy.models import SyEnv, SyUser

M = Decimal


def _forms(s):
    return {f.form_cd: f.form_seq for f in s.scalars(select(FmForm))}


def _rules(s):
    """{(양식코드, 규칙): (규칙 행, [단계 이름 튜플])}"""
    forms = {v: k for k, v in _forms(s).items()}
    out = {}
    for r in s.scalars(select(AlLineRule)):
        steps = list(s.scalars(select(AlLineRuleStep).where(AlLineRuleStep.rule_seq == r.rule_seq).order_by(AlLineRuleStep.step_no)))
        out[(forms[r.form_seq], r.rule_cd)] = (r, [(
            code_name(x.line_kind, session=s), code_name(x.who_kind, session=s), x.who_dept_cd, code_name(x.who_duty_cd, session=s),
            x.up_level, x.label, code_name(x.if_missing, session=s), bool(x.fixed_yn)) for x in steps])
    return out


# (구분, 지정방식, 부서, 직책, 상위 단계, 표시 이름, 찾지 못하면, 고정)
R1 = [("협조", "프로젝트PM", None, None, None, "프로젝트 PM", "건너뛰기", True),
      ("결재", "지정부서장", "D500", None, None, "구매팀장", "막기", True),
      ("결재", "지정부서장", "D300", None, None, "사업관리본부장", "막기", True),
      ("결재", "직책", None, "대표", None, "대표", "막기", True)]
R4 = [("결재", "기안자부서장", None, None, None, "팀장", "위로 올리기", True),
      ("결재", "상위부서장", None, None, 1, "본부장", "건너뛰기", False),
      ("결재", "직책", None, "대표", None, "대표", "막기", False)]
WANT_RULES = {
    ("ERP_PJT_PUR", "R1"): (90, None, R1),
    ("ERP_PJT_BGT", "R2"): (90, None, [
        ("결재", "기안자부서장", None, None, None, "PM팀장", "위로 올리기", True),
        ("협조", "지정부서장", "D120", None, None, "재무팀장", "막기", True),
        ("결재", "상위부서장", None, None, 1, "사업관리본부장", "위로 올리기", True),
        ("결재", "직책", None, "대표", None, "대표", "막기", True)]),
    ("ERP_SLIP", "R3P"): (10, 1, [("협조", "프로젝트PM", None, None, None, "프로젝트 PM", "건너뛰기", True),
                                  ("결재", "지정부서장", "D120", None, None, "재무팀장", "막기", True)]),
    ("ERP_SLIP", "R3"): (90, None, [("결재", "지정부서장", "D120", None, None, "재무팀장", "막기", True)]),
    ("GEN_DRAFT", "R4"): (90, None, R4),
    ("GEN_APPR", "R5"): (90, None, R4),  # R4와 같다
    ("ERP_PUR", "R6"): (90, None, [("결재", "지정부서장", "D500", None, None, "구매팀장", "막기", True),
                                   ("결재", "직책", None, "대표", None, "대표", "막기", True)]),
    ("ERP_PJT_OSC", "R7"): (90, None, R1),  # R1과 같다
}


def test_rules_35(db):  # 02 3.5: 규칙 여덟과 단계(순서·지정방식·찾지 못하면·고정), 순위, 프로젝트 문서 조건
    with db() as s:
        got = _rules(s)
        assert set(got) == set(WANT_RULES) and len(got) == 8
        for key, (prio, pjt, steps) in WANT_RULES.items():
            r, have = got[key]
            assert (r.priority, r.cond_pjt) == (prio, pjt), key
            assert have == steps, key
            assert r.use_yn and not r.check_yn and r.cond_amount_from is None and r.cond_amount_to is None
            assert r.cond_dept_cd is None and not r.cond_dept_sub
        assert sum(len(v[1]) for v in got.values()) == 23


def test_rule_shape_constraints_65(db):  # 02 6.5: rule_cd는 양식 안에서 유일, 직책·부서·상위 단계 칸은 지정방식에 맞는 것만 채운다
    with db() as s:
        rules = list(s.scalars(select(AlLineRule)))
        assert len({(r.form_seq, r.rule_cd) for r in rules}) == len(rules)
        for x in s.scalars(select(AlLineRuleStep)):
            who = code_name(x.who_kind, session=s)
            assert (x.who_dept_cd is not None) == (who == "지정부서장"), (x.rule_seq, x.step_no)
            assert (x.who_duty_cd is not None) == (who in ("직책", "위로찾는직책")), (x.rule_seq, x.step_no)
            assert (x.up_level is not None) == (who == "상위부서장"), (x.rule_seq, x.step_no)
            assert x.who_emp_no is None and code_name(x.line_kind, session=s) in ("결재", "협조")
        steps = {(x.rule_seq, x.step_no) for x in s.scalars(select(AlLineRuleStep))}
        for r in rules:  # 순번은 1부터 빠짐없이
            n = sum(1 for k in steps if k[0] == r.rule_seq)
            assert {k[1] for k in steps if k[0] == r.rule_seq} == set(range(1, n + 1))


def test_rules_target_existing_demo_org_35(db):  # 02 3.5·7.13: 지정부서장의 부서가 시연 조직에 있고 부서장이 설계서 사람이다
    with db() as s:
        assert dept_head("D500", session=s) == "100009" and dept_head("D300", session=s) == "070002" and dept_head("D120", session=s) == "090011"
        assert emp_get("070002", session=s)["duty"]["name"] == "본부장" and emp_get("050001", session=s)["duty"]["name"] == "대표"
        used = {x.who_dept_cd for x in s.scalars(select(AlLineRuleStep)) if x.who_dept_cd}
        assert used == {"D500", "D300", "D120"}


# ---------------------------------------------------------------- 전결 규정 1판

BANDS = [  # (행, 양식, 금액 없음, 이상, 미만, 최소 직책, 대결자 전결)
    (1, "ERP_PJT_PUR", False, M(0), M(50_000_000), "팀장", True),
    (2, "ERP_PJT_PUR", False, M(50_000_000), M(500_000_000), "본부장", True),
    (3, "ERP_PJT_PUR", False, M(500_000_000), None, "대표", False),
    (4, "ERP_PJT_BGT", False, M(0), None, "대표", False),
    (5, "ERP_SLIP", False, M(0), None, "팀장", True),
    (6, "GEN_DRAFT", True, None, None, "본부장", True),
    (7, "GEN_APPR", False, M(0), M(10_000_000), "팀장", True),
    (8, "GEN_APPR", False, M(10_000_000), M(100_000_000), "본부장", True),
    (9, "GEN_APPR", False, M(100_000_000), None, "대표", False),
    (10, "ERP_PUR", False, M(0), M(50_000_000), "팀장", True),
    (11, "ERP_PUR", False, M(50_000_000), M(500_000_000), "본부장", True),
    (12, "ERP_PUR", False, M(500_000_000), None, "대표", False),
    (13, "ERP_PJT_OSC", False, M(0), M(50_000_000), "팀장", True),
    (14, "ERP_PJT_OSC", False, M(50_000_000), M(500_000_000), "본부장", True),
    (15, "ERP_PJT_OSC", False, M(500_000_000), None, "대표", False),
]


def test_final_reg_rev1_36(db):  # 02 3.6: 1판 한 건. 적용 시작일·상태·확정자·근거 문서 없음·개정 사유
    with db() as s:
        regs = list(s.scalars(select(AlFinalReg)))
        assert len(regs) == 1
        r = regs[0]
        assert (r.reg_rev, r.effective_from, code_name(r.status, session=s), r.basis_doc_id, r.change_reason) == \
               (1, date(2026, 3, 2), "확정", None, "시스템 사용 시작")
        assert r.confirmed_by == s.scalar(select(SyUser.user_seq).where(SyUser.user_id == "SYSTEM"))  # 확정자 SYSTEM
        assert r.confirmed_at == datetime(2026, 3, 2, 0, 0, 0) and r.superseded_on is None and r.unconfirm_reason is None
        assert r.reg_name == "위임전결 규정(결재 금액)"


def test_final_reg_rows_36(db):  # 02 3.6: 열다섯 행의 양식·구간·최소 직책·대결자 전결
    with db() as s:
        forms = {v: k for k, v in _forms(s).items()}
        rows = list(s.scalars(select(AlFinalRegRow).order_by(AlFinalRegRow.row_no)))
        got = [(r.row_no, forms[r.form_seq], bool(r.no_amount_yn), r.amount_from, r.amount_to,
                code_name(r.min_duty_cd, session=s), bool(r.delegate_final_yn)) for r in rows]
        want = [(n, f, na, a, b, d, dl) for n, f, na, a, b, d, dl in BANDS]
        assert got == want


def test_band_boundaries_36(db):  # 02 3.6·개요 10.2: 구간 경계 5천만·5억(구매), 1천만·1억(품의서): 이상 ~ 미만, 빈틈·겹침 없음
    with db() as s:
        forms = {v: k for k, v in _forms(s).items()}
        rows = list(s.scalars(select(AlFinalRegRow).order_by(AlFinalRegRow.row_no)))

        def row_for(form_cd, amount):
            hit = [r for r in rows if forms[r.form_seq] == form_cd and not r.no_amount_yn and r.amount_from <= amount
                   and (r.amount_to is None or amount < r.amount_to)]
            assert len(hit) == 1, (form_cd, amount)  # 모든 금액이 정확히 한 행에 든다
            return hit[0].row_no

        for form_cd, edges, first in (("ERP_PJT_PUR", (49_999_999, 50_000_000, 499_999_999, 500_000_000), 1),
                                      ("GEN_APPR", (9_999_999, 10_000_000, 99_999_999, 100_000_000), 7)):
            a, b, c, d = (row_for(form_cd, M(x)) for x in edges)
            assert (a, b, c, d) == (first, first + 1, first + 1, first + 2), form_cd
        assert row_for("ERP_PJT_PUR", M(0)) == 1 and row_for("ERP_PJT_PUR", M(10**12)) == 3
        for cd in ("ERP_PJT_BGT", "ERP_SLIP"):  # 전 구간
            assert row_for(cd, M(0)) == row_for(cd, M(10**12))
        assert row_for("ERP_PJT_BGT", M(3_280_000_000)) == 4 and row_for("ERP_SLIP", M(4_620_000)) == 5  # 7.13 문서 A·C
        assert row_for("ERP_PJT_PUR", M(168_300_000)) == 2  # 7.13 문서 B
        d = [r for r in rows if forms[r.form_seq] == "GEN_DRAFT"]
        assert len(d) == 1 and d[0].no_amount_yn and d[0].amount_from is None and d[0].amount_to is None  # 금액 없음


def test_no_final_means_representative_36(db):  # 02 3.6: 최소 직책이 `대표`인 행이 "전결 없음"(대결자 전결 끔)
    with db() as s:
        for r in s.scalars(select(AlFinalRegRow)):
            if code_name(r.min_duty_cd, session=s) == "대표":
                assert not r.delegate_final_yn and r.remark in ("전결 없음", "전결 없음(대표 결재)"), r.row_no
            else:
                assert r.delegate_final_yn, r.row_no  # 1판은 전결이 있는 행 모두 대결자 전결 허용(개요 10.2)


def test_duty_ranks_37(db):  # 02 3.7: 팀원10 파트장20 팀장30 공장장40 본부장50 대표60, 1판의 행
    with db() as s:
        reg = s.scalars(select(AlFinalReg)).one()
        rows = list(s.scalars(select(AlDutyRank).where(AlDutyRank.reg_seq == reg.reg_seq)))
        by_name = {r.duty_name: r.rank_no for r in rows}
        assert by_name == {"팀원": 10, "파트장": 20, "팀장": 30, "공장장": 40, "본부장": 50, "대표": 60}
        assert [r.duty_name for r in sorted(rows, key=lambda r: r.rank_no)] == ["팀원", "파트장", "팀장", "공장장", "본부장", "대표"]
        for r in rows:  # 직책 코드는 ERP 2005
            assert r.duty_cd == code("2005", r.duty_name, session=s) and r.duty_cd.startswith("2005")
        # 대결자 최소 직책(al.delegate_min_duty)은 서열 20
        env = s.scalars(select(SyEnv).where(SyEnv.env_key == "al.delegate_min_duty")).one()
        assert {r.duty_cd: r.rank_no for r in rows}[env.env_value] == 20


def test_demo_cases_follow_seed_713(db):  # 02 7.13: 문서 B-2는 R1 ③(본부장, 서열 50 ≥ 행 2의 본부장)이 전결 단계, 문서 A·D의 전결 최소 직책
    with db() as s:
        reg = s.scalars(select(AlFinalReg)).one()
        rank = {r.duty_cd: r.rank_no for r in s.scalars(select(AlDutyRank).where(AlDutyRank.reg_seq == reg.reg_seq))}
        rows = {r.row_no: r for r in s.scalars(select(AlFinalRegRow))}
        need = lambda n: rank[rows[n].min_duty_cd]  # noqa: E731
        person_rank = lambda emp_no: rank[emp_get(emp_no, session=s)["duty"]["cd"]]  # noqa: E731
        # B-2: 노은정(구매팀장, 서열 30)은 50 미만이라 전결 단계가 아니고, 배성훈(본부장 50)이 처음 닿는 사람
        assert person_rank(dept_head("D500", session=s)) == 30 < need(2) == 50 <= person_rank(dept_head("D300", session=s))
        # A: 행 4는 대표(60)뿐, 본부장(배성훈 50)은 닿지 않는다
        assert need(4) == 60 > person_rank("070002")
        # C: 행 5는 팀장(30), 재무팀장 임수빈이 전결 단계
        assert need(5) == 30 <= person_rank(dept_head("D120", session=s))
        # D: 행 6은 본부장(50)
        assert need(6) == 50
        # 대결자 조현우(파트장 20)는 팀장(30) 전결 행에서 원 결재자의 직책(팀장)으로 판정된다(개요 4.5) — 서열 20 < 30이라 본인 직책으로는 안 된다
        assert person_rank("140019") == 20 < need(5)
