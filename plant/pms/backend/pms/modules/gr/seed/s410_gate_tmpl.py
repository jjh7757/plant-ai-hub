"""게이트 점검 기준 견본 (PMS 04 3.3절 표 그대로, GR1~GR7 29항목).

표준 STAGE(02 `wb_stage`)는 모델을 가져오지 않고 테이블 이름으로 조회한다. 02 seed(ORDER 200대)가 먼저 돌므로 보통 찾는다.
`wb_stage` 테이블이 없거나 그 게이트 코드의 행이 없으면 `stage_seq`를 비워 둔 채 항목만 넣고 경고를 로그에 남긴다(04 12절).
같은 항목(STAGE + 점검 항목 이름)이 이미 있으면 건너뛴다.
"""

from __future__ import annotations

import logging

from sqlalchemy import inspect, select, text

from plant_common.codes import code

from ..models import GrCheckTmpl

ORDER = 410
log = logging.getLogger("pms.gr.seed")

# (게이트 코드, 영역, 점검 항목, 점검 기준, 참고값 출처, 필수)
ITEMS = [
    ("GR1", "품질", "계약 기술 사양 검토", "사양 검토서 등록(계약 기술 사양서 대조, 사양 이견 목록)", "DELIV", True),
    ("GR1", "일정", "기준 일정 확정", "초기계획 저장, 납품예정일과 STAGE 일정 일치", "NONE", True),
    ("GR1", "원가", "실행예산 확정 여부", "ERP 실행예산 확정 (참고만)", "COST", False),
    ("GR1", "이슈·리스크", "착수 리스크 식별", "리스크 3건 이상 등록", "RISK", True),
    ("GR1", "산출물", "착수 회의", "착수 회의(Kick-off) 회의록 등록", "DELIV", False),
    ("GR2", "산출물", "승인도면 발주처 승인", "승인도면 최종 버전, 도면 승인 회신 등록", "DELIV", True),
    ("GR2", "산출물", "제작도면 발행", "제작도면 등록, 호기 공통/호기별 구분", "DELIV", True),
    ("GR2", "품질", "압력부 설계 계산", "열정산서·강도계산서(두께·강도) 검토", "DELIV", True),
    ("GR2", "품질", "용접 절차 준비", "WPS·PQR 등록, 신규 강종은 PQR 시험 계획", "DELIV", True),
    ("GR2", "일정", "장납기 자재 구매 착수", "튜브·헤더·드럼 판재의 구매 진행 단계 `품의` 이상", "PROC", False),
    ("GR2", "이슈·리스크", "설계 미결 이슈", "설계 STAGE 작업에 걸린 미결 이슈 0건", "ISSUE", True),
    ("GR3", "일정", "주요 자재 입고", "주요 자재 진행 단계 `입고`, 지연 일수 0", "PROC", True),
    ("GR3", "품질", "자재성적서 대조", "입고 검사 성적서·MTR과 발주 사양·용해번호 대조 완료", "DELIV", True),
    ("GR3", "일정", "가공 협력사 납기", "가공품 현재 납품예정일이 제작 착수일 이전", "PROC", True),
    ("GR3", "원가", "구매 집행률", "품의 단계 집행액 ÷ 예산 (참고만)", "COST", False),
    ("GR3", "이슈·리스크", "조달 미결 이슈", "조달 STAGE 미결 이슈 0건", "ISSUE", True),
    ("GR4", "일정", "모듈 제작 완료", "모듈 하위 작업 완료 수 = 전체", "NONE", True),
    ("GR4", "품질", "용접 기록", "용접 이음별 용접사·WPS 기록 (MES 기록, ERP 경유)", "NONE", True),
    ("GR4", "품질", "비파괴검사 합격", "RT·UT·MT·PT 판정 합격(NDE 보고서), 미결 NCR 0건", "NCR", True),
    ("GR4", "이슈·리스크", "제작 미결 이슈", "제작 STAGE 미결 이슈 0건", "ISSUE", True),
    ("GR5", "품질", "수압시험", "수압시험 성적서, 발주처·공인검사원 입회 서명", "DELIV", True),
    ("GR5", "품질", "최종검사", "최종검사 성적서(치수·명판·도막 두께)", "DELIV", True),
    ("GR5", "산출물", "데이터북", "데이터북 편철 완료(성적서·NDE·용접 기록 포함)", "DELIV", True),
    ("GR5", "품질", "미결 부적합", "미결 NCR 0건", "NCR", True),
    ("GR6", "일정", "호기별 출하", "납품품목·호기 출하 실적", "NONE", True),  # 참고값은 없음(05 납기·출하)
    ("GR6", "산출물", "출하 검사·인수증", "출하 검사 기록, 인수증", "DELIV", True),
    ("GR6", "품질", "운송 손상", "도착 검사 이상 없음", "NONE", False),
    ("GR7", "산출물", "시운전 완료", "인수 확인서", "DELIV", True),
    ("GR7", "이슈·리스크", "펀치 리스트", "현장 이슈 미결 0건", "ISSUE", True),
]


def stage_seq_by_gate_code(s) -> dict[str, int]:
    """게이트 코드 → 02 `wb_stage.stage_seq`. 표가 없으면 빈 딕셔너리."""
    if not inspect(s.connection()).has_table("wb_stage"):
        return {}
    rows = s.execute(text("select gate_code, min(stage_seq) from wb_stage where gate_code is not null group by gate_code")).all()
    return {r[0]: r[1] for r in rows}


def run(s):
    stages = stage_seq_by_gate_code(s)
    missing = sorted({g for g, *_ in ITEMS if g not in stages})
    if missing:
        log.warning("wb_stage에서 %s의 STAGE를 찾지 못해 게이트 점검 기준의 stage_seq를 비워 둡니다.", ", ".join(missing))
    sort_no: dict[str, int] = {}
    for gate_code, area, name, criteria, ref_src, required in ITEMS:
        stage_seq = stages.get(gate_code)
        sort_no[gate_code] = sort_no.get(gate_code, 0) + 1
        q = select(GrCheckTmpl.tmpl_seq).where(GrCheckTmpl.item_name == name, GrCheckTmpl.area_cd == code("4004", area, session=s))
        q = q.where(GrCheckTmpl.stage_seq == stage_seq) if stage_seq is not None else q.where(GrCheckTmpl.stage_seq.is_(None))
        if s.scalars(q).first() is not None:
            continue
        s.add(GrCheckTmpl(stage_seq=stage_seq, sort_no=sort_no[gate_code], area_cd=code("4004", area, session=s),
                          item_name=name, criteria=criteria, ref_src=ref_src, is_required=required, is_used=True))
    s.flush()
