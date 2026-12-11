"""결재 연동 문서 `Slip`(회계전표)의 본문·확정·확정취소 (ERP 05 4.3·7.4·9절, 연동 계약 4.1·5.1절).

전자결재문서설정(01 `s170_confirm_appr.py`)의 `Slip` 행: 출력서비스명 `Slip.body`, 확정명 `전표승인`.
흐름(회차·잠금·IF-GW-02~05)은 01 `sy/appr.py`가 하고 여기는 전표에 맞는 처리만 한다.

- 본문(7.4절 "결재 본문"): 머리표 키 `slip_no`·`acct_date`·`slip_type`·`dept`·`emp`·`dr_total`, 명세표 열 `acct`·`dr_amt`·`cr_amt`·
  `summary`·`vendor`·`pjt_no`, 합계 행은 차변·대변. 결재 금액 `amount` = 차변 합계(부가세대급금 행 포함, 연동 계약 4.1절).
  프로젝트번호·PM 사번: 행의 프로젝트가 하나면 그것, 둘 이상이면 차변 금액 합이 가장 큰 프로젝트(같으면 앞 행).
  제목 자리표시자 `{전표유형}`·`{전표번호}`를 준다(제목형식 `회계전표_{전표유형}_{전표번호}`, `seed/s645_ac_slip_appr.py`).
- 확정(결재 완료): `approve_slip(by_appr=True)`. 승인자 = 실제 처리자(대결이면 대결자)의 사용자(01 엔진이 넘긴다).
  저장 검사(7.1절)와 승인 검사(7.4절: 계정과목 사용중지·거래처 거래중지)에 걸리면 `AppError` → 01 엔진이 `확정실패`로 회신하고
  전표는 결재중에 머문다(4.3절). [승인재시도]는 전표조회 화면.
- 확정취소: 결재로 승인된 전표는 승인취소할 수 없다(7.4절 "승인취소"). 늘 거절한다.
"""

from __future__ import annotations

from plant_common.approval import ApprBody, appr_body, appr_cancel, appr_confirm
from plant_common.errors import Conflict, NotFound

from ...da.models import DaCust, DaDept
from ...hr.models import HrEmp
from ..models import AcAccount, AcSlip
from .. import services
from .. import slip_services as ss


def _slip(s, slip_seq: int) -> AcSlip:
    slip = s.get(AcSlip, slip_seq)
    if slip is None:
        raise NotFound("전표가 없습니다.")
    return slip


def main_project(rows) -> int | None:
    """행의 프로젝트가 둘 이상이면 차변 금액 합이 가장 큰 프로젝트(같으면 앞 행에 먼저 나온 것). 7.4절."""
    sums: dict[int, int] = {}
    first: dict[int, int] = {}
    for i, r in enumerate(rows):
        if r.pjt_seq:
            sums[r.pjt_seq] = sums.get(r.pjt_seq, 0) + int(r.dr_amt or 0)
            first.setdefault(r.pjt_seq, i)
    if not sums:
        return None
    return sorted(sums, key=lambda p: (-sums[p], first[p]))[0]


@appr_body("Slip.body")
def slip_body(s, slip_seq: int) -> ApprBody:
    from ...pj.services import current_project

    slip = _slip(s, slip_seq)
    t = ss.slip_type_of(s, slip)
    if not t.need_appr:
        raise Conflict(f"전표유형 {t.slip_type_name}은 결재연동 유형이 아니라 결재상신할 수 없습니다. 승인처리로 승인하십시오.")
    if slip.is_approved:
        raise Conflict("이미 승인된 전표입니다.")
    rows = ss.slip_rows(s, slip.slip_seq)
    errs = ss.validate_rows(s, t, rows)
    if errs:
        raise Conflict(f"전표를 고친 뒤 상신하십시오: {errs.items[0].message}")
    dept = s.get(DaDept, slip.dept_seq) if slip.dept_seq else None
    emp = s.get(HrEmp, slip.emp_seq) if slip.emp_seq else None
    pjt_no_of: dict[int, str] = {}

    def pjt_no(seq):
        if not seq:
            return ""
        if seq not in pjt_no_of:
            p = current_project(s, seq)
            pjt_no_of[seq] = p.pjt_no if p else ""
        return pjt_no_of[seq]

    spec_rows = []
    for r in rows:
        a = s.get(AcAccount, r.acct_seq)
        c = s.get(DaCust, r.cust_seq) if r.cust_seq else None
        spec_rows.append({"acct": a.acct_name if a else "", "dr_amt": int(r.dr_amt or 0), "cr_amt": int(r.cr_amt or 0),
                          "summary": r.summary or "", "vendor": c.cust_name if c else "", "pjt_no": pjt_no(r.pjt_seq)})
    dr_total, cr_total = int(slip.dr_total or 0), int(slip.cr_total or 0)
    head = [
        {"key": "slip_no", "label": "전표번호", "value": slip.slip_no},
        {"key": "acct_date", "label": "회계일", "value": slip.acct_date.isoformat()},
        {"key": "slip_type", "label": "전표유형", "value": t.slip_type_name},
        {"key": "dept", "label": "기표부서", "value": dept.dept_name if dept else ""},
        {"key": "emp", "label": "기표자", "value": emp.emp_name if emp else ""},
        {"key": "dr_total", "label": "합계", "value": dr_total},
    ]
    spec = {"cols": [{"key": "acct", "label": "계정과목", "type": "text"}, {"key": "dr_amt", "label": "차변", "type": "amount"},
                     {"key": "cr_amt", "label": "대변", "type": "amount"}, {"key": "summary", "label": "적요", "type": "text"},
                     {"key": "vendor", "label": "거래처", "type": "text"}, {"key": "pjt_no", "label": "프로젝트번호", "type": "text"}],
            "rows": spec_rows, "total": {"dr_amt": dr_total, "cr_amt": cr_total}}
    # 등급·출처(개요 4.6절, 01 7.9절 4번): 전표에는 등급 칸이 없으므로 행의 프로젝트 속성 중 높은 쪽. 프로젝트가 없으면 None을
    # 돌려주고 01 결재상신이 문서 종류의 기본값(사내·자사)을 싣는다. 비워 보내면 그룹웨어가 422 `본문형식`으로 거절한다.
    grade = origin = None
    for seq in {r.pjt_seq for r in rows if r.pjt_seq}:
        p = current_project(s, seq)
        if p is not None:
            if p.sec_grade is not None and (grade is None or p.sec_grade > grade):
                grade = p.sec_grade
            if p.data_origin is not None and (origin is None or p.data_origin > origin):
                origin = p.data_origin
    main = main_project(rows)
    pm_no = None
    if main:
        p = current_project(s, main)
        pm = s.get(HrEmp, p.pm_emp_seq) if p is not None and p.pm_emp_seq else None
        pm_no = pm.emp_no if pm else None
    return ApprBody(head=head, spec=spec, amount=dr_total,
                    title_values={"전표유형": t.slip_type_name, "전표번호": slip.slip_no},
                    pjt_no=pjt_no(main) or None, pjt_pm_emp_no=pm_no, sec_grade=grade, data_origin=origin)


@appr_confirm("전표승인")
def slip_confirm(s, slip_seq: int, confirmer_user_seq: int | None) -> dict:
    """결재 완료 → 자동 승인과 회계전표번호(4.3·7.4절). 처리결과 필드는 그룹웨어 04-02 `Slip` [처리 결과]의 키다."""
    r = services.approve_slip(s, slip_seq, user_seq=confirmer_user_seq, by_appr=True)
    slip = _slip(s, slip_seq)
    return {"slip_no": slip.slip_no, "acct_slip_no": r.acct_slip_no, "confirmer": ss.user_name(s, confirmer_user_seq),
            "confirmed_at": r.approved_at.isoformat() if r.approved_at else None, "erp_status": "전자결재진행완료"}


@appr_cancel("전표승인")
def slip_cancel(s, slip_seq: int, user_seq: int | None) -> None:
    slip = _slip(s, slip_seq)
    raise Conflict(f"전표 {slip.slip_no}는 결재로 승인되어 승인취소할 수 없습니다. 고치려면 반대 전표를 새로 만드십시오.")

