"""al 시험 공용 도우미: 시험용 부서·사람·양식·규칙·전결 규정 행을 직접 만든다. 시연 seed와 겹치지 않는 코드(`T…`)를 쓴다."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code

from gw.modules.al.models import AlAbsence, AlDutyRank, AlFinalReg, AlFinalRegRow, AlLineRule
from gw.modules.al.rules import rule_save
from gw.modules.fm.models import FmForm
from gw.modules.fm.services import form_save
from gw.modules.og.models import OgDept, OgEmp
from gw.modules.og.services import user_of_emp

SYSTEM_PEOPLE = {"대표": "050001", "본부장": "070002", "정민아": "080003", "임수빈": "090011", "노은정": "100009", "조현우": "140019",
                 "김도윤": "150012", "이하늘": "200031", "황지민": "220018"}
KIM, JUNG, LIM, NOH, JO, LEE, HWANG, BAE, KANG = ("150012", "080003", "090011", "100009", "140019", "200031", "220018", "070002",
                                                  "050001")


def uid(s, emp_no: str) -> int:
    return user_of_emp(emp_no, session=s)


def set_dept(s, dept_cd: str, *, up: str | None = None, head: str | None = None, end: date | None = None) -> OgDept:
    d = s.scalars(select(OgDept).where(OgDept.dept_cd == dept_cd)).one()
    d.up_dept_cd, d.head_emp_no, d.end_date = up, head, end
    s.flush()
    return d


def mk_dept(s, dept_cd: str, name: str | None = None, *, up: str | None = None, head: str | None = None) -> OgDept:
    d = OgDept(dept_cd=dept_cd, dept_name=name or f"시험부서 {dept_cd}", up_dept_cd=up, biz_unit_cd="P1", sort_order=900,
               head_emp_no=head, start_date=date(2020, 1, 1), use_yn=True)
    s.add(d)
    s.flush()
    return d


def emp_row(s, emp_no: str) -> OgEmp:
    return s.scalars(select(OgEmp).where(OgEmp.emp_no == emp_no)).one()


def set_duty(s, emp_no: str, duty: str | None) -> None:
    emp_row(s, emp_no).duty_cd = code("2005", duty, session=s) if duty else None
    s.flush()


def mk_form(s, form_cd: str = "TST_ONE", *, amount: bool = False, scope: str = "자유", no_head: str = "TS1", user: int | None = None) -> int:
    """시험용 일반 양식(사용 중). 금액 양식이면 `amount_src`를 `body:2:amount:sum`으로(전결 구간 시험용)."""
    d = dict(form_cd=form_cd, form_name=f"시험 양식 {form_cd}", form_kind="일반", tpl_cd="TPL_APPR" if amount else "TPL_DRAFT",
             no_head=no_head, default_grade="사내", title_tpl="{form_name}_{dept_name}", edit_scope=scope)
    if amount:
        d["amount_src"] = "body:2:amount:sum"
    r = form_save(d, user_seq=user if user is not None else uid(s, "090011"), session=s)
    return r["form_seq"] if isinstance(r, dict) else r.form_seq


def form_seq_of(s, form_cd: str) -> int:
    return s.scalar(select(FmForm.form_seq).where(FmForm.form_cd == form_cd))


def reg_row(s, form_seq: int, *, min_duty: str, amount_from=None, amount_to=None, no_amount: bool = True, delegate: bool = True,
            reg_rev: int = 1) -> AlFinalRegRow:
    reg = s.scalars(select(AlFinalReg).where(AlFinalReg.reg_rev == reg_rev)).one()
    n = (s.scalars(select(AlFinalRegRow.row_no).where(AlFinalRegRow.reg_seq == reg.reg_seq).order_by(AlFinalRegRow.row_no.desc())).first() or 0) + 1
    r = AlFinalRegRow(reg_seq=reg.reg_seq, row_no=n, form_seq=form_seq, no_amount_yn=no_amount, amount_from=amount_from,
                      amount_to=amount_to, min_duty_cd=code("2005", min_duty, session=s), delegate_final_yn=delegate)
    s.add(r)
    s.flush()
    return r


def step(kind: str, who: str, label: str, *, missing: str = "막기", dept: str | None = None, duty: str | None = None,
         emp: str | None = None, up: int | None = None, fixed: bool = False) -> dict:
    return {"line_kind": kind, "who_kind": who, "label": label, "if_missing": missing, "who_dept_cd": dept, "who_duty": duty,
            "who_emp_no": emp, "up_level": up, "fixed_yn": fixed}


def mk_rule(s, form_seq: int, steps: list[dict], *, rule_cd: str | None = None, priority: int = 90, **cond) -> int:
    data = {"form_seq": form_seq, "rule_cd": rule_cd, "rule_name": "시험 규칙", "priority": priority, "steps": steps, "use_yn": True}
    data.update(cond)
    return rule_save(data, session=s)["rule_seq"]


def absence(s, emp_no: str, frm: date, to: date, delegate: str | None, *, status: str = "진행", reason: str = "휴가",
            set_kind: str = "본인", set_by: int | None = None) -> AlAbsence:
    a = AlAbsence(emp_no=emp_no, from_date=frm, to_date=to, reason_cd=code("2509", reason, session=s), delegate_emp_no=delegate,
                  set_kind=code("2511", set_kind, session=s), set_by=set_by or uid(s, emp_no) or 0, status=code("2510", status, session=s),
                  check_yn=False)
    s.add(a)
    s.flush()
    return a


def ranks_of(s, reg_rev: int = 1) -> dict[str, int]:
    reg = s.scalars(select(AlFinalReg).where(AlFinalReg.reg_rev == reg_rev)).one()
    return {r.duty_name: r.rank_no for r in s.scalars(select(AlDutyRank).where(AlDutyRank.reg_seq == reg.reg_seq))}


M = Decimal
