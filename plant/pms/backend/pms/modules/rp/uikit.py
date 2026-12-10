"""06 화면 묶음(비용 06-06·07, 배정 06-08·09·10)이 같이 쓰는 조회조건·열·도우미. 화면 파일은 `screens/`에 하나씩 있다."""

from __future__ import annotations

from datetime import date

from plant_common.errors import Invalid
from plant_common.screen import F

ORG_BASIS_OPTIONS = [{"value": "현재 조직", "label": "현재 조직"}, {"value": "당시 조직", "label": "당시 조직"}]
BASIS_OPTIONS = [{"value": "원가 단계", "label": "원가 단계"}, {"value": "품의 단계", "label": "품의 단계"}]
SCALE_OPTIONS = [{"value": "일", "label": "일"}, {"value": "주", "label": "주"}, {"value": "월", "label": "월"}]

COST_NOTICE = "비용은 ERP에서 받은 값입니다. 예산과 집행은 ERP에서 입력합니다."


def org_basis_cond() -> object:
    """조직 기준 선택 상자(5.0절). 기본 `현재 조직`."""
    return F("org_basis", "조직 기준", "select", options=ORG_BASIS_OPTIONS, default="현재 조직")


def check_ym_range(ym_from: str, ym_to: str) -> None:
    if ym_from > ym_to:
        raise Invalid("기간의 시작 연월이 끝 연월보다 늦습니다.")


def month_end(ym: str) -> date:
    """`YYYYMM`의 말일."""
    import calendar

    y, m = int(ym[:4]), int(ym[4:])
    return date(y, m, calendar.monthrange(y, m)[1])


# 배정현황 트리(06-08·06-10)의 열. 설계서 5.3절 표의 열 이름 그대로다. 막대·겹침·공수 날짜는 `assign.py` 머리 주석의 별도 칸이다.
TREE_COLUMNS = [
    F("row_id", "줄", hidden=True), F("parent_id", "상위 줄", hidden=True), F("level", "깊이", "int", hidden=True), F("kind", "종류", hidden=True),
    F("name", "작업명", readonly=True, width=360),
    F("badge", "재직", readonly=True, width=60),
    F("plan_days", "기간", "int", readonly=True, width=60),
    F("plan_from", "시작", "date", readonly=True, width=90),
    F("plan_to", "완료", "date", readonly=True, width=90),
    F("done_rate", "완료율", "rate", readonly=True, width=70),
    F("unit_pct", "단위(%)", "int", readonly=True, width=70),
    F("mh", "실적공수(MH)", "qty", readonly=True, width=100),
    F("mh_prov", "잠정", "check", readonly=True, width=50),
    F("task_cnt", "작업 수", "int", readonly=True, width=70),
    F("delay_cnt", "지연", "int", readonly=True, width=50),
    F("load_rate", "부하율", "rate", readonly=True, width=70),
    F("status", "상태", readonly=True, width=70),
    F("pjt_seq", "프로젝트", "int", hidden=True), F("pjt_no", "프로젝트번호", hidden=True), F("pjt_name", "프로젝트명", readonly=True, width=160),
    F("task_seq", "작업", "int", hidden=True), F("task_key", "작업 키", hidden=True), F("user_seq", "사람", "int", hidden=True),
    F("dept_seq", "부서", "int", hidden=True), F("unit_seq", "호기", "int", hidden=True), F("disp_id", "ID", "int", hidden=True),
    F("wbs_no", "WBS", hidden=True), F("act_from", "실적시작", "date", hidden=True), F("fc_to", "예상완료", "date", hidden=True),
]
