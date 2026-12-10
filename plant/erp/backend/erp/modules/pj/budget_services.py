"""실행예산 처리 (ERP 02 5.4절 S27~S29, 4.4절, 6.6절, 7.6절, 9절 IF-GW-02~05, 연동 계약 4.1·5.1절).

프로젝트실행예산수립(S27)·조회(S28)·예산확정처리(S29)와 결재 연동(`approvals/budget.py`)이 같이 쓴다.

| 처리 | 함수 |
|---|---|
| 예산금액계산(7.6절) | `calc_amounts` |
| 행 저장(A·U·D), 합계·계산구분 | `apply_rows` |
| 새 차수 만들기(S27 규칙 5) | `revise` |
| 확정·확정취소(결재완료 때, S29) | `confirm_budget`, `cancel_confirm` |
| 결재 본문(IF-GW-02) | `build_budget_body` |

실행예산 금액은 `pj.services.confirmed_budget_amounts`가 읽는다(03·06). 그 함수는 `pj_budget.is_confirmed`가 켜진 차수 중 `rev`가 가장 큰 것의 `pj_budget_row.req_amt`를
읽으므로 여기서 쓰는 칸(`is_confirmed`·`rev`·`req_amt`)과 같다. 앞 차수의 `is_confirmed`는 이력으로 켜 둔다(새 차수가 확정되기 전까지 앞 확정 차수를 쓴다).
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.approval import ApprBody
from plant_common.audit import log_change
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.web.principal import Principal

from ..da.models import DaDept
from ..hr.models import HrEmp
from . import services as pj
from .models import PjBom, PjBudget, PjBudgetAcct, PjBudgetRow, PjOrg, PjProject, SlPjtProgressSales

APPR_DOC = "PjtBudget"  # 전자결재문서설정의 결재문서번호(01 seed)
CONFIRM_TARGET = "프로젝트실행예산"  # 확정대상업무(1020)
CALC, INPUT = "계산", "입력"
DEFAULT_LABOR_ACCT = "직접노무비"  # 수행조직의 예산과목 기본값(S21)


def won(v) -> int:
    return int(Decimal(str(v or 0)).quantize(Decimal(1), ROUND_HALF_UP))


# ---------------------------------------------------------------- 예산과목

def level2_accts(s: Session, *, include_unused: bool = False) -> list[PjBudgetAcct]:
    """예산구조의 2레벨 예산과목을 상위 예산분류 순서, 그 안의 순서로. 실행예산은 이 과목으로만 세운다(3.5절)."""
    allrows = list(s.scalars(select(PjBudgetAcct)))
    top = {a.budget_acct_seq: a for a in allrows if a.acct_level == 1}

    def key(a: PjBudgetAcct):
        up = top.get(a.parent_seq)
        return ((up.sort_no if up and up.sort_no is not None else 10**6), a.parent_seq or 0,
                (a.sort_no if a.sort_no is not None else 10**6), a.budget_acct_seq)

    out = [a for a in allrows if a.acct_level == 2 and (include_unused or not a.is_unused)]
    return sorted(out, key=key)


def acct_names(s: Session) -> dict[int, tuple[str | None, str]]:
    """예산과목 → (상위 예산분류 이름, 과목 이름)."""
    allrows = {a.budget_acct_seq: a for a in s.scalars(select(PjBudgetAcct))}
    return {a.budget_acct_seq: ((allrows[a.parent_seq].acct_name if a.parent_seq in allrows else None), a.acct_name)
            for a in allrows.values()}


# ---------------------------------------------------------------- 조회

def contract_krw(p: PjProject) -> int:
    """계약금액 = 작성 당시 프로젝트금액(원화). 프로젝트금액은 계약품목 합계(프로젝트 통화)라 환율을 곱한다(7.2절 원 미만 반올림)."""
    return won(Decimal(p.pjt_amt or 0) * Decimal(p.exch_rate or 1))


def budgets_of(s: Session, pjt_seq: int) -> list[PjBudget]:
    return list(s.scalars(select(PjBudget).where(PjBudget.pjt_seq == pjt_seq).order_by(PjBudget.rev)))


def latest_budget(s: Session, pjt_seq: int) -> PjBudget | None:
    return s.scalars(select(PjBudget).where(PjBudget.pjt_seq == pjt_seq, PjBudget.is_current == True)).first()  # noqa: E712


def rows_of(s: Session, budget_seq: int) -> list[PjBudgetRow]:
    rows = list(s.scalars(select(PjBudgetRow).where(PjBudgetRow.budget_seq == budget_seq)))
    order = {a.budget_acct_seq: i for i, a in enumerate(level2_accts(s, include_unused=True))}
    return sorted(rows, key=lambda r: (order.get(r.budget_acct_seq, 10**6), r.serl))


def used_by_progress_sales(s: Session, budget_seq: int) -> bool:
    """뒤 단계(진행률 매출, 2차)가 이 차수를 쓴 적이 있는가(S29 확정취소 조건)."""
    return s.scalars(select(SlPjtProgressSales.prog_sales_seq).where(SlPjtProgressSales.budget_seq == budget_seq).limit(1)).first() is not None


def user_label(s: Session, user_seq: int | None) -> str | None:
    from ..sy.models import SyUser

    u = s.get(SyUser, user_seq) if user_seq else None
    if u is None:
        return None
    e = s.get(HrEmp, u.emp_seq) if u.emp_seq else None
    return e.emp_name if e else u.user_id


# ---------------------------------------------------------------- 예산금액계산 (7.6절)

def calc_amounts(s: Session, pjt_seq: int) -> dict[int, int]:
    """예산과목 → 채울 금액. 수행조직 행이 가리키는 과목(비면 직접노무비)은 그 과목을 가리키는 수행조직 금액의 합, 재료자원 행이 가리키는 과목은
    그 과목을 가리키는 재료자원 행 금액의 합(삭제여부 행과 BOM 조회(phantom) 행 제외). 나머지 과목은 0이다."""
    out: dict[int, int] = {a.budget_acct_seq: 0 for a in level2_accts(s)}
    labor = next((a.budget_acct_seq for a in level2_accts(s) if a.acct_name == DEFAULT_LABOR_ACCT), None)
    for r in s.scalars(select(PjOrg).where(PjOrg.pjt_seq == pjt_seq)):
        acct = r.budget_acct_seq or labor
        if acct in out:
            out[acct] += int(r.amt or 0)
    phantom = code("7010", "BOM 조회", session=s)
    for b in s.scalars(select(PjBom).where(PjBom.pjt_seq == pjt_seq, PjBom.del_yn == False)):  # noqa: E712
        if b.proc_cd == phantom or b.budget_acct_seq not in out:
            continue
        out[b.budget_acct_seq] += int(b.amt or 0)
    return out


# ---------------------------------------------------------------- 행 저장

def _amount(v) -> int | None:
    return None if v in (None, "") else won(v)


def apply_rows(s: Session, b: PjBudget, rows: list[dict], *, amounts_visible: bool = True) -> None:
    """시트의 `_state` 행을 저장한다. 행의 열쇠는 예산과목(한 실행예산에 한 번)이다. 새 행은 2레벨이고 미사용이 아닌 과목만, 쓰인 행의 과목은 못 바꾼다.

    저장한 뒤 합계와 `계산구분`을 서버가 정한다: 금액이 그 과목의 예산금액계산 값(7.6절)과 같으면 `계산`, 다르면 `입력`(사용자가 고친 행).
    금액 권한이 없으면 화면이 금액을 못 보므로 보낸 금액을 받지 않는다(기존 행은 그대로, 새 행은 0).
    """
    errs = Errors()
    cur = {r.budget_acct_seq: r for r in s.scalars(select(PjBudgetRow).where(PjBudgetRow.budget_seq == b.budget_seq))}
    by_serl = {r.serl: r for r in cur.values()}
    subjects = {a.budget_acct_seq: a for a in level2_accts(s, include_unused=True)}
    deleting = {int(r["budget_acct_seq"]) for r in rows if r.get("_state") == "D" and r.get("budget_acct_seq") is not None}
    taken = {a for a in cur if a not in deleting}
    for i, row in enumerate(rows):
        st = row.get("_state")
        if st == "A":
            acct = row.get("budget_acct_seq")
            a = subjects.get(acct)
            if a is None:
                errs.add("rows", i, "budget_acct_seq", "예산구조의 2레벨 예산과목을 고르십시오(1레벨 예산분류와 구조에 없는 과목은 쓸 수 없습니다).")
            elif a.is_unused:
                errs.add("rows", i, "budget_acct_seq", f"미사용 예산과목({a.acct_name})은 쓸 수 없습니다.")
            elif acct in taken:
                errs.add("rows", i, "budget_acct_seq", f"예산과목 {a.acct_name}이(가) 이미 있습니다.")
            else:
                taken.add(acct)
        elif st == "U":
            obj = by_serl.get(row.get("serl")) or cur.get(row.get("budget_acct_seq"))
            if obj is None:
                errs.add("rows", i, "budget_acct_seq", "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
            elif row.get("budget_acct_seq") not in (None, obj.budget_acct_seq):
                errs.add("rows", i, "budget_acct_seq", "저장한 행의 예산과목은 바꿀 수 없습니다. 행을 지우고 새로 넣으십시오.")
        elif st == "D":
            obj = by_serl.get(row.get("serl")) or cur.get(row.get("budget_acct_seq"))
            if obj is None:
                errs.add("rows", i, "budget_acct_seq", "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
    errs.raise_if_any()
    for row in rows:
        if row.get("_state") == "D":
            obj = by_serl.get(row.get("serl")) or cur.get(row.get("budget_acct_seq"))
            s.delete(obj)
    s.flush()
    next_serl = int(s.scalar(select(func.max(PjBudgetRow.serl)).where(PjBudgetRow.budget_seq == b.budget_seq)) or 0) + 1
    for row in rows:
        st = row.get("_state")
        amt = _amount(row.get("req_amt")) if amounts_visible else None
        if st == "A":
            s.add(PjBudgetRow(budget_seq=b.budget_seq, serl=next_serl, budget_acct_seq=row["budget_acct_seq"], req_amt=amt or 0,
                              calc_kind=INPUT, note=(row.get("note") or None)))
            next_serl += 1
        elif st == "U":
            obj = by_serl.get(row.get("serl")) or cur.get(row.get("budget_acct_seq"))
            if amt is not None:
                obj.req_amt = amt
            obj.note = row.get("note") or None
    s.flush()
    refresh_totals(s, b)


def refresh_totals(s: Session, b: PjBudget) -> None:
    calc = calc_amounts(s, b.pjt_seq)
    total = 0
    for r in s.scalars(select(PjBudgetRow).where(PjBudgetRow.budget_seq == b.budget_seq)):
        total += int(r.req_amt or 0)
        r.calc_kind = CALC if int(r.req_amt or 0) == calc.get(r.budget_acct_seq, 0) else INPUT
    b.total_amt = total
    s.flush()


def check_project_open(s: Session, pjt_seq: int, user=None, *, new_input: bool, edit: bool = False) -> PjProject:
    """프로젝트 확정 상태와 데이터 권한(8.3절). 새 실행예산·새 차수는 확정 프로젝트만 쓴다(4.2절).

    `edit`: 작성 차수를 고치거나 지울 때. 완료·중단 프로젝트는 "수정 불가"라 막는다(4.2절 표). 확정취소·확정 처리는 `edit`를 켜지 않는다."""
    p = pj.validate_project_ref(s, pjt_seq, user=user, new_input=new_input)
    st = code_name(p.status_cd)
    if edit and st in ("완료", "중단"):
        raise Conflict(f"{st}된 프로젝트({p.pjt_no})의 실행예산은 고치거나 지울 수 없습니다. 먼저 {st}취소하십시오.")
    return p


# ---------------------------------------------------------------- 차수 (S27 규칙 5)

def next_no(s: Session, d: date) -> str | None:
    from plant_common.numbering import next_no as _next

    return _next("PJ_BUDGET", d, session=s)


def writer_defaults(user) -> dict:
    return {"writer_emp_seq": user.emp_seq, "write_dept_seq": getattr(user, "dept_seq", None)}


def revise(s: Session, old: PjBudget, *, reason: str, writer_emp_seq: int | None, write_dept_seq: int | None,
           note: str | None = None) -> PjBudget:
    """확정된 최종 차수를 복사해 새 차수(미확정·상신전)를 만든다. 앞 차수는 이력(`is_current` 해제)이고 `is_confirmed`는 그대로 둔다.

    새 차수가 확정되기 전까지 `confirmed_budget_amounts`가 앞 확정 차수를 돌려준다(S27 규칙 5). 행의 `계산구분`은 복사한다.
    """
    p = pj.current_project(s, old.pjt_seq)
    d = clock.today()
    no = next_no(s, d)
    if no is None:
        raise Conflict("실행예산번호 자동 채번이 꺼져 있어 새 차수를 만들 수 없습니다(01의 업무별외부키생성정의등록).")
    old.is_current = False
    s.flush()
    new = PjBudget(pjt_seq=old.pjt_seq, rev=old.rev + 1, is_current=True, budget_no=no, rev_reason=reason, write_date=d,
                   writer_emp_seq=writer_emp_seq, write_dept_seq=write_dept_seq, contract_amt=contract_krw(p) if p else old.contract_amt,
                   total_amt=old.total_amt, status_cd=code("7003", "작성", session=s), is_confirmed=False,
                   appr_status=code("1008", "상신전", session=s), biz_unit_seq=old.biz_unit_seq, note=note or old.note)
    s.add(new)
    s.flush()
    for r in rows_of(s, old.budget_seq):
        s.add(PjBudgetRow(budget_seq=new.budget_seq, serl=r.serl, budget_acct_seq=r.budget_acct_seq, req_amt=r.req_amt,
                          calc_kind=r.calc_kind, note=r.note))
    s.flush()
    log_change("pj_budget", new.budget_seq, "차수등록", {"rev": [old.rev, new.rev], "reason": [None, reason]}, session=s)
    return new


# ---------------------------------------------------------------- 확정·확정취소

def confirm_result(b: PjBudget) -> dict:
    """처리결과 필드(IF-GW-04 `result`): 실행예산번호와 차수(S27 규칙 4)."""
    return {"budget_no": b.budget_no, "rev": b.rev}


def confirm_budget(s: Session, budget_seq: int, confirmer_user_seq: int | None) -> dict:
    """예산확정 (S27 규칙 4, S29). 결재 완료 때 01의 결재 연동이 `@appr_confirm("예산확정")`으로 부르고, 결재를 쓰지 않는 설정이면 S29 [확정]이 부른다.

    확정권한 검사는 하지 않는다(결재가 이미 승인했다, 01 4.5절. S29는 부른 쪽이 검사한다).
    막는 것: 최종 차수가 아님, 프로젝트가 완료·중단됨, 앞 차수가 미확정(IF-GW-04 실패 사유 예). 이미 확정이면 같은 결과를 돌려준다.
    """
    b = s.get(PjBudget, budget_seq)
    if b is None:
        raise NotFound("실행예산이 없습니다.")
    if b.is_confirmed:
        return confirm_result(b)
    p = pj.current_project(s, b.pjt_seq)
    st = code_name(p.status_cd) if p else None
    if p is None:
        raise NotFound("프로젝트가 없습니다.")
    if st in ("완료", "중단"):
        raise Conflict(f"프로젝트 {p.pjt_no}가 {st}되어 실행예산을 확정할 수 없습니다.")
    if st == "작성" or not p.is_confirmed:
        raise Conflict(f"확정되지 않은 프로젝트({p.pjt_no})의 실행예산은 확정할 수 없습니다.")
    if not b.is_current:
        raise Conflict(f"차수 {b.rev}는 최종 차수가 아니라 확정할 수 없습니다.")
    prev = s.scalars(select(PjBudget).where(PjBudget.pjt_seq == b.pjt_seq, PjBudget.rev < b.rev).order_by(PjBudget.rev.desc())).first()
    if prev is not None and not prev.is_confirmed:
        raise Conflict(f"앞 차수({prev.rev})가 확정되지 않아 차수 {b.rev}를 확정할 수 없습니다.")
    b.is_confirmed = True
    b.status_cd = code("7003", "확정", session=s)
    b.confirmed_at = clock.now().replace(microsecond=0)
    b.confirmed_by = confirmer_user_seq
    s.flush()
    log_change("pj_budget", b.budget_seq, "확정", {"is_confirmed": [False, True]}, session=s)
    return confirm_result(b)


def cancel_confirm(s: Session, budget_seq: int, user_seq: int | None) -> None:
    """확정취소 (S29): 그 차수가 최종 차수이고 뒤 단계(진행률 매출)에 쓰이지 않았을 때만. 확정권한(확정취소) 검사는 부른 쪽이 한다.

    풀면 작성·미확정이 되고 결재상태는 상신전이다. 앞 차수의 확정은 그대로라 `confirmed_budget_amounts`는 앞 차수를 돌려준다.
    """
    b = s.get(PjBudget, budget_seq)
    if b is None:
        raise NotFound("실행예산이 없습니다.")
    if not b.is_confirmed:
        raise Conflict("확정되지 않은 실행예산입니다.")
    if not b.is_current:
        raise Conflict(f"차수 {b.rev}는 최종 차수가 아니라 확정취소할 수 없습니다. 최종 차수만 확정취소할 수 있습니다.")
    if used_by_progress_sales(s, b.budget_seq):
        raise Conflict(f"차수 {b.rev}는 진행률 매출에 쓰여 확정취소할 수 없습니다.")
    b.is_confirmed = False
    b.status_cd = code("7003", "작성", session=s)
    b.confirmed_at = b.confirmed_by = None
    b.appr_status = code("1008", "상신전", session=s)
    s.flush()
    log_change("pj_budget", b.budget_seq, "확정취소", {"is_confirmed": [True, False]}, session=s)


# ---------------------------------------------------------------- 결재 본문 (IF-GW-02, S27 규칙 4)

def build_budget_body(s: Session, budget_seq: int, user: Principal | None = None) -> ApprBody:
    """실행예산 품의서(연동)의 본문. 머리표 키 `pjt`·`rev`·`contract_amt`·`total_amt`, 명세표 열 `upper_class`·`budget_acct`·`req_amt`·`remark`(계산구분은 싣지 않는다).

    결재 금액 `amount`는 실행예산 합계(`total_amt`)이고 머리표 `total_amt`와 같다. 프로젝트번호는 이 실행예산의 프로젝트, PM 사번은 그 프로젝트의 PM이다.
    제목은 `실행예산_{작성부서}_{실행예산번호}`(자리표시자 문서명·부서를 덮는다). 이미 확정됐거나 행이 없으면 상신할 수 없다.
    `user`(상신하는 사람)가 있으면 그 프로젝트의 데이터 권한을 보고(8.3절), 완료·중단된 프로젝트는 상신할 수 없다(4.2절).
    """
    b = s.get(PjBudget, budget_seq)
    if b is None:
        raise NotFound("실행예산이 없습니다.")
    if b.is_confirmed:
        raise Conflict("이미 확정된 실행예산은 상신할 수 없습니다. 금액을 고친 뒤 차수등록으로 새 차수를 만드십시오.")
    p = pj.current_project(s, b.pjt_seq)
    if p is None:
        raise NotFound("프로젝트가 없습니다.")
    pj.assert_projects_access(s, user, [b.pjt_seq])
    if code_name(p.status_cd) in ("완료", "중단"):
        raise Conflict(f"{code_name(p.status_cd)}된 프로젝트({p.pjt_no})의 실행예산은 상신할 수 없습니다.")
    if not b.is_current:
        raise Conflict("앞 차수는 상신할 수 없습니다. 최종 차수를 여십시오.")
    rows = rows_of(s, b.budget_seq)
    if not rows:
        raise Conflict("예산과목 행이 없는 실행예산은 상신할 수 없습니다.")
    names = acct_names(s)
    total = int(b.total_amt or 0)
    dept = s.get(DaDept, b.write_dept_seq) if b.write_dept_seq else None
    head = [{"key": "pjt", "label": "프로젝트", "value": f"{p.pjt_name} ({p.pjt_no})"},
            {"key": "rev", "label": "차수", "value": b.rev},
            {"key": "contract_amt", "label": "계약금액", "value": int(b.contract_amt or 0)},
            {"key": "total_amt", "label": "합계", "value": total}]
    cols = [{"key": "upper_class", "label": "상위예산분류", "type": "text"}, {"key": "budget_acct", "label": "예산과목", "type": "text"},
            {"key": "req_amt", "label": "예산신청금액", "type": "amount"}, {"key": "remark", "label": "비고", "type": "text"}]
    spec_rows = [{"upper_class": names.get(r.budget_acct_seq, ("", ""))[0] or "", "budget_acct": names.get(r.budget_acct_seq, ("", ""))[1],
                  "req_amt": int(r.req_amt or 0), "remark": r.note or ""} for r in rows]
    pm = s.get(HrEmp, p.pm_emp_seq) if p.pm_emp_seq else None
    return ApprBody(head=head, spec={"cols": cols, "rows": spec_rows, "total": {"req_amt": total}}, amount=total,
                    title_values={"문서명": "실행예산", "부서": dept.dept_name if dept else ""}, pjt_no=p.pjt_no,
                    pjt_pm_emp_no=pm.emp_no if pm else None, sec_grade=p.sec_grade, data_origin=p.data_origin)
