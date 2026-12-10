"""결재선 규칙과 단계 seed (그룹웨어 02 3.5절). 개요 10.2절의 "결재선(기본)"을 규칙 행으로 옮겼다.

규칙은 양식의 가장 긴 결재선(대표까지)이고 금액에 따른 끝은 전결 규정(3.6절)이 자른다. 순위는 작은 수가 먼저.
단계의 지정방식은 `(방식, 값)`: `("지정부서장", "D500")`, `("상위부서장", 1)`, `("직책", "대표")`, `("프로젝트PM", None)` 등.
규칙 이름·표시 이름 중 설계서가 정하지 않은 규칙 이름(`rule_name`)은 이 파일이 정했다. 2차 양식의 규칙(R6·R7)도 `use_yn` 1로 넣는다
(양식이 꺼져 있어 쓰이지 않는다. 양식을 켜면 바로 돈다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ...fm.models import FmForm
from ..models import AlLineRule, AlLineRuleStep

ORDER = 660

# (구분, 지정방식, 값, 표시 이름, 찾지 못하면, 고정)
R1 = [
    ("협조", "프로젝트PM", None, "프로젝트 PM", "건너뛰기", True),
    ("결재", "지정부서장", "D500", "구매팀장", "막기", True),
    ("결재", "지정부서장", "D300", "사업관리본부장", "막기", True),
    ("결재", "직책", "대표", "대표", "막기", True),
]
R4 = [
    ("결재", "기안자부서장", None, "팀장", "위로 올리기", True),
    ("결재", "상위부서장", 1, "본부장", "건너뛰기", False),
    ("결재", "직책", "대표", "대표", "막기", False),
]

# (규칙, 양식코드, 규칙 이름, 순위, 프로젝트 문서 조건, 단계들)
RULES = [
    ("R1", "ERP_PJT_PUR", "프로젝트 구매 결재선", 90, None, R1),
    ("R2", "ERP_PJT_BGT", "실행예산 결재선", 90, None, [
        ("결재", "기안자부서장", None, "PM팀장", "위로 올리기", True),
        ("협조", "지정부서장", "D120", "재무팀장", "막기", True),
        ("결재", "상위부서장", 1, "사업관리본부장", "위로 올리기", True),
        ("결재", "직책", "대표", "대표", "막기", True)]),
    ("R3P", "ERP_SLIP", "프로젝트 전표 결재선", 10, 1, [
        ("협조", "프로젝트PM", None, "프로젝트 PM", "건너뛰기", True),
        ("결재", "지정부서장", "D120", "재무팀장", "막기", True)]),
    ("R3", "ERP_SLIP", "전표 결재선", 90, None, [("결재", "지정부서장", "D120", "재무팀장", "막기", True)]),
    ("R4", "GEN_DRAFT", "기안서 결재선", 90, None, R4),
    ("R5", "GEN_APPR", "품의서 결재선", 90, None, R4),  # R4와 같다
    ("R6", "ERP_PUR", "구매품의 결재선", 90, None, [
        ("결재", "지정부서장", "D500", "구매팀장", "막기", True),
        ("결재", "직책", "대표", "대표", "막기", True)]),
    ("R7", "ERP_PJT_OSC", "외주계약 결재선", 90, None, R1),  # R1과 같다
]


def run(s):
    for rule_cd, form_cd, name, prio, pjt, steps in RULES:
        form_seq = s.scalar(select(FmForm.form_seq).where(FmForm.form_cd == form_cd))
        if form_seq is None:
            raise LookupError(f"양식 '{form_cd}'이 없습니다(fm seed 먼저).")
        r = AlLineRule(rule_cd=rule_cd, form_seq=form_seq, rule_name=name, priority=prio, cond_pjt=pjt, cond_dept_sub=False,
                       use_yn=True, check_yn=False)
        s.add(r)
        s.flush()
        for no, (kind, who, val, label, missing, fixed) in enumerate(steps, start=1):
            s.add(AlLineRuleStep(
                rule_seq=r.rule_seq, step_no=no, line_kind=code("2506", kind, session=s), who_kind=code("2507", who, session=s),
                who_dept_cd=val if who in ("지정부서장",) else None,
                who_duty_cd=code("2005", val, session=s) if who in ("직책", "위로찾는직책") else None,
                up_level=val if who == "상위부서장" else None, label=label,
                if_missing=code("2508", missing, session=s), fixed_yn=fixed))
        s.flush()
