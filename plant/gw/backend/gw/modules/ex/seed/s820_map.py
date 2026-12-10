"""매핑(3.3절)과 전표필드 연동정의(3.4절) seed.

- 문서 종류 다섯 행: 1차 셋(`ApprovalReqPMS`·`PjtBudget`·`Slip`)은 사용, 2차 둘(`ApprovalReq`·`PjtOSContract`)은 넣고 끈다.
  연동 양식은 02 seed(`fm/seed/s620_forms.py`, ORDER 620)의 양식코드다.
- 필드 정의는 ERP 02·03·05가 정한 결재 본문 항목 그대로다(키·이름·순서). 받는 처리(`ex_receive_draft`)가 이 표로 형식을 검사한다.
  `field_no`는 조각 안의 순서(1부터). 명세표의 `field_no` 0은 명세표 설정 줄이다: `sum_yn` = 합계 행 있음, `width` = 행 수 최대(6.2절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ...fm.services import form_get
from ..models import ExDocMap, ExMapField

ORDER = 820

# 필드 한 줄: (키, 이름, 형식, 필수, 역할, 합계)
H, D, R = "머리표", "명세표", "처리결과"

_RESULT_COMMON = [("confirm_name", "확정명", "글", False, "확정명", False), ("confirmed_at", "확정일", "날짜", False, "확정일", False),
                  ("confirmer", "확정자", "글", False, "확정자", False), ("erp_status", "ERP 문서 상태", "글", False, "ERP상태", False)]

_PUR_SPEC = [("no", "No", "숫자", False, "없음", False),
             ("pjt_no", "프로젝트번호", "글", False, "프로젝트", False), ("unit_no", "호기", "글", False, "호기", False),
             ("item_name", "품명", "글", False, "없음", False), ("item_no", "품번", "글", False, "없음", False),
             ("spec", "규격", "글", False, "없음", False), ("unit", "단위", "글", False, "없음", False),
             ("currency", "통화", "글", False, "없음", False), ("qty", "수량", "숫자", False, "없음", True),
             ("price", "단가", "금액", False, "없음", False), ("amount", "금액", "금액", False, "없음", True),
             ("due_date", "납기일", "날짜", False, "없음", False), ("vendor", "구매거래처", "글", False, "거래처", False),
             ("remark", "비고", "글", False, "없음", False)]

_PUR_HEAD = [("appr_no", "품의번호", "글", True, "문서번호", False), ("appr_date", "품의일", "날짜", True, "문서일", False),
             ("appr_dept", "품의부서", "글", True, "부서", False), ("appr_emp", "품의담당자", "글", True, "담당자", False),
             ("total_qty", "총수량", "숫자", True, "없음", False), ("total_krw", "총원화금액", "금액", True, "결재금액", False),
             ("total_amt", "총금액계", "금액", True, "없음", False), ("total_vat", "총부가세액", "금액", True, "없음", False),
             ("remark", "특이사항", "긴 글", False, "없음", False)]

# 문서 종류 → {조각: 필드 줄 목록}
FIELDS: dict[str, dict[str, list[tuple]]] = {
    "ApprovalReqPMS": {H: _PUR_HEAD, D: _PUR_SPEC, R: _RESULT_COMMON},
    "PjtBudget": {
        H: [("pjt", "프로젝트", "글", True, "프로젝트", False), ("rev", "차수", "숫자", True, "없음", False),
            ("contract_amt", "계약금액", "금액", True, "없음", False), ("total_amt", "합계", "금액", True, "결재금액", False)],
        D: [("upper_class", "상위예산분류", "글", False, "없음", False), ("budget_acct", "예산과목", "글", True, "없음", False),
            ("req_amt", "예산신청금액", "금액", True, "없음", True), ("remark", "비고", "글", False, "없음", False)],
        R: [("budget_no", "실행예산번호", "글", False, "문서번호", False), ("rev", "차수", "숫자", False, "없음", False)] + _RESULT_COMMON,
    },
    "Slip": {
        H: [("slip_no", "전표번호", "글", True, "전표번호", False), ("acct_date", "회계일", "날짜", True, "문서일", False),
            ("slip_type", "전표유형", "글", True, "없음", False), ("dept", "기표부서", "글", True, "부서", False),
            ("emp", "기표자", "글", True, "담당자", False), ("dr_total", "합계", "금액", True, "결재금액", False)],
        D: [("acct", "계정과목", "글", True, "없음", False), ("dr_amt", "차변", "금액", False, "없음", True),
            ("cr_amt", "대변", "금액", False, "없음", True), ("summary", "적요", "글", False, "없음", False),
            ("vendor", "거래처", "글", False, "거래처", False), ("pjt_no", "프로젝트번호", "글", False, "프로젝트", False)],
        R: [("acct_slip_no", "회계전표번호", "글", False, "회계전표번호", False), ("confirmer", "승인자", "글", False, "확정자", False),
            ("confirmed_at", "승인일", "날짜", False, "확정일", False), ("erp_status", "전자결재진행상태", "글", False, "ERP상태", False)],
    },
    # 2차: 제품의 구매품의서(연동) 본문 그대로 = `ApprovalReqPMS`에서 명세표의 `pjt_no`·`unit_no`를 뺀 것(3.4절)
    "ApprovalReq": {H: _PUR_HEAD, D: [f for f in _PUR_SPEC if f[0] not in ("pjt_no", "unit_no")], R: _RESULT_COMMON},
    "PjtOSContract": {},  # ERP 03이 본문을 정하지 않았다. 2차에 정한다
}

# (문서 종류 코드, 이름, 양식코드, 결재 금액 칸, PM 필수, ERP 확정명, 사용, 차수)
MAPS = [
    ("ApprovalReqPMS", "(PMS)구매품의", "ERP_PJT_PUR", "total_krw", "필수", "구매품의확정", True, 1),
    ("PjtBudget", "프로젝트실행예산", "ERP_PJT_BGT", "total_amt", "필수", "예산확정", True, 1),
    ("Slip", "회계전표", "ERP_SLIP", "dr_total", "조건", "전표승인", True, 1),
    ("ApprovalReq", "구매품의", "ERP_PUR", "total_krw", "없음", "구매품의확정", False, 2),
    ("PjtOSContract", "프로젝트외주계약", "ERP_PJT_OSC", "", "필수", "외주계약확정", False, 2),
]

MAX_SPEC_ROWS = 500  # 3.2절 `ex.spec_row_max`의 기본값. 명세표 설정 줄의 `width`


def run(s):
    for order, (kind, name, form_cd, amount_key, pm, confirm, use, phase) in enumerate(MAPS, start=1):
        form = form_get(form_cd, session=s)
        if form is None:
            raise LookupError(f"연동 양식 {form_cd}이 없습니다(02 seed).")
        m = s.scalars(select(ExDocMap).where(ExDocMap.doc_kind_cd == kind)).first()
        if m is None:
            m = ExDocMap(doc_kind_cd=kind)
            s.add(m)
        m.doc_kind_name, m.form_seq, m.title_tpl, m.amount_key = name, form["form_seq"], "{erp_title}", amount_key
        m.send_coop_yn, m.comment_mode, m.pm_required = True, code("4510", "보냄", session=s), pm
        m.erp_confirm_name, m.erp_expect_use_yn, m.use_yn, m.phase, m.sort_order = confirm, use, use, phase, order
        s.flush()
        for part, rows in FIELDS[kind].items():
            part_cd = code("4503", part, session=s)
            if part == D:  # 명세표 설정 줄
                _put(s, m.map_seq, part_cd, 0, ("_spec", "명세표 설정", "글", False, "없음", True), width=MAX_SPEC_ROWS)
            for no, f in enumerate(rows, start=1):
                _put(s, m.map_seq, part_cd, no, f, width=None)
    s.flush()


def _put(s, map_seq: int, part_cd: str, no: int, f: tuple, *, width: int | None) -> None:
    key, label, typ, req, role, total = f
    row = s.get(ExMapField, (map_seq, part_cd, no))
    if row is None:
        row = ExMapField(map_seq=map_seq, part_kind=part_cd, field_no=no, ever_received_yn=False, show_doc_yn=False,
                         show_list_yn=False)
        s.add(row)
    row.field_key, row.label, row.field_type = key, label, code("2504", typ, session=s)
    row.required_yn, row.sum_yn, row.role_cd, row.width = req, total, code("4504", role, session=s), width
    if part_cd == code("4503", "처리결과", session=s):
        row.show_doc_yn = True  # 03-04 "ERP 처리 결과"에 보인다(04-02에서 바꿀 수 있다)
