"""IF-GW-02 요청 본문 견본: ERP가 실제로 보내는 모양 그대로(ERP `sy/appr.py`의 `submit`, `pu/services.py`의 `build_appro_body`,
`pj/budget_services.py`의 `build_budget_body`, `ac/approvals/slip.py`의 `slip_body`를 옮겼다).

ERP가 보내는 모양(설계서 04 7.13의 견본과 다른 점):
- 명세 열 `type`이 영어(`text`·`amount`·`int`·`qty`·`price`·`date`)다. 설계서 견본은 한글(`글`·`금액`)이다.
- 구매품의의 총수량·수량·단가·금액은 문자열 숫자(`fmt_dec`: 뒤 0 없는 글)다. 머리표 금액(총원화금액 …)은 정수다.
- `sec_grade`(1~4)·`data_origin`(1~3)은 정수다. 설계서 견본은 이름이다.
- `pjt_no`·`pjt_pm_emp_no`가 없으면 빈 문자열이다. 첨부 `url`은 `/if/v1/erp/files/{키}` 상대 주소다.
값은 7.13절의 시연 값이다: B-2 구매품의 168,300,000원, A 실행예산 3,280,000,000원, C 전표 4,620,000원.
"""

from __future__ import annotations

import copy

PJT = "HRS-260302-001"
LEE, KIM, HWANG, JO, YUN, NOH = "200031", "150012", "220018", "140019", "110008", "100009"
HASH = "9c1e" + "0" * 60


def pur_pms() -> dict:
    """B-2 (PMS)구매품의. 이하늘(200031, D500), 회차 2."""
    head = [
        {"key": "appr_no", "label": "품의번호", "value": "PUApproReq202611160002"},
        {"key": "appr_date", "label": "품의일", "value": "2026-11-16"},
        {"key": "appr_dept", "label": "품의부서", "value": "구매팀"},
        {"key": "appr_emp", "label": "품의담당자", "value": "이하늘"},
        {"key": "total_qty", "label": "총수량", "value": "3"},
        {"key": "total_krw", "label": "총원화금액", "value": 168300000},
        {"key": "total_amt", "label": "총금액계", "value": 185130000},
        {"key": "total_vat", "label": "총부가세액", "value": 16830000},
        {"key": "remark", "label": "특이사항", "value": "견적비교표 첨부(회차 2)"},
    ]
    cols = [{"key": "no", "label": "No", "type": "int"}, {"key": "pjt_no", "label": "프로젝트번호", "type": "text"},
            {"key": "unit_no", "label": "호기", "type": "text"}, {"key": "item_name", "label": "품명", "type": "text"},
            {"key": "item_no", "label": "품번", "type": "text"}, {"key": "spec", "label": "규격", "type": "text"},
            {"key": "unit", "label": "단위", "type": "text"}, {"key": "currency", "label": "통화", "type": "text"},
            {"key": "qty", "label": "수량", "type": "qty"}, {"key": "price", "label": "단가", "type": "price"},
            {"key": "amount", "label": "금액", "type": "price"}, {"key": "due_date", "label": "납기일", "type": "date"},
            {"key": "vendor", "label": "구매거래처", "type": "text"}, {"key": "remark", "label": "비고", "type": "text"}]
    rows = [
        {"no": 1, "pjt_no": PJT, "unit_no": PJT + "-02", "item_name": "고압 헤더 가공품(HP 헤더 A)", "item_no": "PH-HPHDR-A01",
         "spec": "SA-335 P91 가공", "unit": "EA", "currency": "KRW", "qty": "2", "price": "51000000", "amount": "102000000",
         "due_date": "2026-12-28", "vendor": "대성정밀(주)", "remark": ""},
        {"no": 2, "pjt_no": PJT, "unit_no": PJT + "-02", "item_name": "고압 헤더 가공품(HP 헤더 B)", "item_no": "PH-HPHDR-B01",
         "spec": "SA-335 P91 가공", "unit": "EA", "currency": "KRW", "qty": "1", "price": "66300000", "amount": "66300000",
         "due_date": "2026-12-28", "vendor": "대성정밀(주)", "remark": ""},
    ]
    return {"doc_kind_cd": "ApprovalReqPMS", "erp_doc_no": "PUApproReq202611160002", "appr_round": 2,
            "gw_form_cd": "ERP_PJT_PUR", "doc_kind_name": "(PMS)구매품의", "confirm_name": "구매품의확정",
            "drafter_emp_no": LEE, "draft_dept_cd": "D500", "erp_user_id": "haneul.lee",
            "title": "구매품의_구매팀_PUApproReq202611160002", "amount": 168300000, "pjt_no": PJT, "pjt_pm_emp_no": KIM,
            "sec_grade": 3, "data_origin": 1,
            "body": {"head": head, "spec": {"cols": cols, "rows": rows, "total": {"qty": "3", "amount": "168300000"}}},
            "attachments": []}


def attachment(name="견적비교표_대성정밀.pdf", key="1203-1", *, url=None) -> dict:
    return {"file_name": name, "size": 482113, "hash": HASH, "url": url or f"/if/v1/erp/files/{key}"}


def budget() -> dict:
    """A 프로젝트실행예산. 김도윤(150012, D310), 회차 1."""
    head = [
        {"key": "pjt", "label": "프로젝트", "value": f"증기터빈 열회수 보일러 ({PJT})"},
        {"key": "rev", "label": "차수", "value": 0},
        {"key": "contract_amt", "label": "계약금액", "value": 4100000000},
        {"key": "total_amt", "label": "합계", "value": 3280000000},
    ]
    cols = [{"key": "upper_class", "label": "상위예산분류", "type": "text"}, {"key": "budget_acct", "label": "예산과목", "type": "text"},
            {"key": "req_amt", "label": "예산신청금액", "type": "amount"}, {"key": "remark", "label": "비고", "type": "text"}]
    # ERP가 보내는 본문의 모양: 예산과목 10줄(시연 자료 대조 3.8절), 합계 3,280,000,000
    rows = [{"upper_class": up, "budget_acct": acct, "req_amt": amt, "remark": ""} for up, acct, amt in [
        ("재료비", "직접재료비", 1800000000), ("재료비", "간접재료비", 100000000), ("노무비", "직접노무비", 480000000),
        ("노무비", "간접노무비", 100000000), ("경비", "여비교통비", 100000000), ("경비", "운반비", 100000000),
        ("경비", "검사비", 150000000), ("경비", "기타경비", 100000000), ("외주비", "외주가공비", 300000000),
        ("외주비", "외주용역비", 50000000)]]
    return {"doc_kind_cd": "PjtBudget", "erp_doc_no": "202603090001", "appr_round": 1, "gw_form_cd": "ERP_PJT_BGT",
            "doc_kind_name": "프로젝트실행예산", "confirm_name": "예산확정", "drafter_emp_no": KIM, "draft_dept_cd": "D310",
            "erp_user_id": "doyun.kim", "title": "실행예산_PM팀_202603090001", "amount": 3280000000, "pjt_no": PJT,
            "pjt_pm_emp_no": KIM, "sec_grade": 3, "data_origin": 1,
            "body": {"head": head, "spec": {"cols": cols, "rows": rows, "total": {"req_amt": 3280000000}}}, "attachments": []}


def slip() -> dict:
    """C 회계전표. 황지민(220018, D120), 회차 1. 프로젝트 없는 일반전표(PM 사번은 빈 값)."""
    head = [
        {"key": "slip_no", "label": "전표번호", "value": "20270115-0012"},
        {"key": "acct_date", "label": "회계일", "value": "2027-01-15"},
        {"key": "slip_type", "label": "전표유형", "value": "일반전표"},
        {"key": "dept", "label": "기표부서", "value": "재무팀"},
        {"key": "emp", "label": "기표자", "value": "황지민"},
        {"key": "dr_total", "label": "합계", "value": 4620000},
    ]
    cols = [{"key": "acct", "label": "계정과목", "type": "text"}, {"key": "dr_amt", "label": "차변", "type": "amount"},
            {"key": "cr_amt", "label": "대변", "type": "amount"}, {"key": "summary", "label": "적요", "type": "text"},
            {"key": "vendor", "label": "거래처", "type": "text"}, {"key": "pjt_no", "label": "프로젝트번호", "type": "text"}]
    rows = [{"acct": "(제)소모품비", "dr_amt": 4200000, "cr_amt": 0, "summary": "사무용품", "vendor": "한빛상사", "pjt_no": ""},
            {"acct": "부가세대급금", "dr_amt": 420000, "cr_amt": 0, "summary": "부가세", "vendor": "한빛상사", "pjt_no": ""},
            {"acct": "미지급금", "dr_amt": 0, "cr_amt": 4620000, "summary": "사무용품 대금", "vendor": "한빛상사", "pjt_no": ""}]
    return {"doc_kind_cd": "Slip", "erp_doc_no": "20270115-0012", "appr_round": 1, "gw_form_cd": "ERP_SLIP",
            "doc_kind_name": "회계전표", "confirm_name": "전표승인", "drafter_emp_no": HWANG, "draft_dept_cd": "D120",
            "erp_user_id": "jimin.hwang", "title": "회계전표_일반전표_20270115-0012", "amount": 4620000, "pjt_no": "",
            "pjt_pm_emp_no": "", "sec_grade": 2, "data_origin": 1,
            "body": {"head": head, "spec": {"cols": cols, "rows": rows, "total": {"dr_amt": 4620000, "cr_amt": 4620000}}},
            "attachments": []}


def clone(p: dict) -> dict:
    return copy.deepcopy(p)


def head_item(p: dict, key: str) -> dict:
    return next(i for i in p["body"]["head"] if i["key"] == key)
