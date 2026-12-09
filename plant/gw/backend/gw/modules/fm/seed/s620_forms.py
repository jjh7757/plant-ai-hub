"""본문 틀(3.4절)과 양식(3.3절) seed. 저장 처리(`services.tpl_new_rev`·`form_save`)를 그대로 써서 넣는다 — seed도 7.1·7.2절의 검사를 받는다.

- 일반 틀의 칸 키는 설계서가 `exec_date`·`item`·`qty`·`unit_price`·`amount`(7.2절 예시)만 정했다. 나머지는 이 파일이 정했다
  (기안서 `enforce_date`·`pjt_no`·`coop_dept`, 품의서 `pjt_no`·`vendor`·`spec`·`unit`·`remark`). 연동 틀은 조각만 있고 칸이 없다(ERP가 보낸 그대로).
- 직인(3.8절)은 첨부 저장소가 없어 넣지 않는다. `GEN_DRAFT.seal_seq`는 NULL이다.
- 번호 머리 이력의 첫 행은 시작일 2026-03-02(시스템 사용 시작, 전결 규정 1판 적용 시작일과 같다)로 넣는다.
- 사용 범위(`fm_form_scope`)는 설계서가 행을 정하지 않아 모든 양식이 전사(`draft_all` = 1)다.
"""

from __future__ import annotations

from datetime import date

from ...sy.services import system_user
from ..services import form_save, tpl_new_rev

ORDER = 620
SINCE = date(2026, 3, 2)

# 칸 간략 표기: (키, 이름, 형식, 옵션)
def _f(key, label, typ, **kw):
    return {"key": key, "label": label, "type": typ, **kw}


TEMPLATES = [
    ("TPL_DRAFT", "기안서", "일반", [
        {"kind": "머리표", "src": "입력", "fields": [
            _f("enforce_date", "시행일자", "날짜"),
            _f("pjt_no", "관련 프로젝트번호", "글", max_len=20),
            _f("coop_dept", "협조 요청 부서", "부서")]},
        {"kind": "자유 본문", "src": "입력", "required": True, "title": "본문", "help_text": "제목 아래 본문"},
    ]),
    ("TPL_APPR", "품의서", "일반", [
        {"kind": "머리표", "src": "입력", "required": True, "fields": [
            _f("exec_date", "집행 예정일", "날짜", required=True),
            _f("pjt_no", "관련 프로젝트번호", "글", max_len=20),
            _f("vendor", "거래처", "글", max_len=50)]},
        {"kind": "명세표", "src": "입력", "required": True, "row_min": 1, "row_max": 100, "sum": True, "fields": [
            _f("item", "항목", "글", required=True, max_len=50),
            _f("spec", "규격", "글", max_len=50),
            _f("qty", "수량", "숫자", required=True, decimals=2),
            _f("unit", "단위", "글", max_len=10),
            _f("unit_price", "단가", "금액", required=True),
            _f("amount", "금액", "금액", calc_expr="qty*unit_price", sum=True, amount=True),
            _f("remark", "비고", "글", max_len=100)]},
        {"kind": "자유 본문", "src": "입력", "required": True, "title": "품의 사유"},
    ]),
] + [(cd, name, "연동", [{"kind": "머리표", "src": "ERP", "required": True},
                         {"kind": "명세표", "src": "ERP", "required": True, "sum": True}])
     for cd, name in [("TPL_ERP_PJT_PUR", "프로젝트 구매품의서(연동)"), ("TPL_ERP_PJT_BGT", "실행예산 품의서(연동)"),
                      ("TPL_ERP_SLIP", "회계전표(연동)"), ("TPL_ERP_PUR", "구매품의서(연동)"),
                      ("TPL_ERP_PJT_OSC", "외주계약 품의서(연동)")]]

GEN_TITLE = "{form_name}_{dept_name}_{yyyymmdd}"

# 3.3절 양식 표. quick = (전사 자주 쓰는 양식 순서)
FORMS = [
    dict(form_cd="GEN_DRAFT", form_name="기안서", form_kind="일반", no_head="GDR", use_yn=True, tpl_cd="TPL_DRAFT",
         edit_scope="자유", amount_src=None, allow_copy=True, title_tpl=GEN_TITLE, title_editable=True,
         quick_yn=True, quick_order=1, phase=1),
    dict(form_cd="GEN_APPR", form_name="품의서", form_kind="일반", no_head="GAP", use_yn=True, tpl_cd="TPL_APPR",
         edit_scope="자유", amount_src="body:2:amount:sum", allow_copy=True, title_tpl=GEN_TITLE, title_editable=True,
         quick_yn=True, quick_order=2, phase=1),
    dict(form_cd="ERP_PJT_PUR", form_name="프로젝트 구매품의서(연동)", form_kind="연동", no_head="PPR", use_yn=True,
         tpl_cd="TPL_ERP_PJT_PUR", edit_scope="더하기만", amount_src="erp", phase=1),
    dict(form_cd="ERP_PJT_BGT", form_name="실행예산 품의서(연동)", form_kind="연동", no_head="PBG", use_yn=True,
         tpl_cd="TPL_ERP_PJT_BGT", edit_scope="고정", amount_src="erp", phase=1),
    dict(form_cd="ERP_SLIP", form_name="회계전표(연동)", form_kind="연동", no_head="SLP", use_yn=True, tpl_cd="TPL_ERP_SLIP",
         edit_scope="더하기만", amount_src="erp", phase=1),
    dict(form_cd="ERP_PUR", form_name="구매품의서(연동)", form_kind="연동", no_head="PUR", use_yn=False, tpl_cd="TPL_ERP_PUR",
         edit_scope="더하기만", amount_src="erp", phase=2),
    dict(form_cd="ERP_PJT_OSC", form_name="외주계약 품의서(연동)", form_kind="연동", no_head="POC", use_yn=False,
         tpl_cd="TPL_ERP_PJT_OSC", edit_scope="더하기만", amount_src="erp", phase=2),
]


def run(s):
    sysu = system_user("SYSTEM", session=s)
    for tpl_cd, name, kind, parts in TEMPLATES:
        tpl_new_rev(tpl_cd, parts, user_seq=sysu, tpl_name=name, tpl_kind=kind,
                    remark="2차" if tpl_cd in ("TPL_ERP_PUR", "TPL_ERP_PJT_OSC") else None, session=s)
    for i, f in enumerate(FORMS, start=1):
        data = dict(default_grade="사내", retain_years=10, draft_all=True, sort_order=i * 10, title_tpl="{erp_title}")
        data.update(f)
        form_save(data, user_seq=sysu, system=True, since=SINCE, session=s)
