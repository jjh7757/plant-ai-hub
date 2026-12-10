"""산출물 종류 견본 (PMS 04 3.6절 표 그대로, 24종).

권장 STAGE는 개요 4.3절의 표준 STAGE 순서(`wb_stage.stage_order` 1~6)로 02 `wb_stage`를 테이블 이름으로 조회해 채운다.
표가 없거나 행이 없으면 비워 두고(= 모든 STAGE) 로그에 남긴다(04 12절). `(모든 STAGE)`인 종류는 처음부터 비운다.
"""

from __future__ import annotations

import logging

from sqlalchemy import inspect, select, text

from plant_common.codes import code

from ..models import DvKind

ORDER = 420
log = logging.getLogger("pms.gr.seed")

STAGE_ORDER = {"착수": 1, "설계": 2, "조달": 3, "제작": 4, "검사·시험": 5, "출하·납품": 6}

# (이름, 권장 STAGE, 기본 등급, 기본 출처, 평가 대상)
KINDS = [
    ("계약 기술 사양서", "착수", "대외비", "발주처 제공", False),
    ("사양 검토서", "착수", "대외비", "자사", True),
    ("착수 검토 보고서", "착수", "사내", "자사", False),
    ("열정산서", "설계", "대외비", "자사", True),
    ("강도계산서", "설계", "대외비", "자사", True),
    ("라이선서 설계 기준서", "설계", "통제기술", "라이선서 제공", False),
    ("승인도면", "설계", "대외비", "자사", True),
    ("도면 승인 회신", "설계", "대외비", "발주처 제공", False),
    ("제작도면", "설계", "대외비", "자사", True),
    ("용접절차서(WPS·PQR)", "설계", "대외비", "자사", True),
    ("검사시험계획서(ITP)", "설계", "사내", "자사", True),
    ("설계 검토 보고서", "설계", "사내", "자사", False),
    ("자재성적서(MTR)", "조달", "사내", "자사", True),
    ("입고 검사 성적서", "조달", "사내", "자사", True),
    ("용접 기록", "제작", "사내", "자사", True),
    ("NDE 보고서", "제작", "사내", "자사", True),
    ("수압시험 성적서", "검사·시험", "사내", "자사", True),
    ("최종검사 성적서", "검사·시험", "사내", "자사", True),
    ("데이터북", "검사·시험", "대외비", "자사", True),
    ("출하 검사 기록", "출하·납품", "사내", "자사", False),
    ("인수증", "출하·납품", "사내", "발주처 제공", False),
    ("게이트 심사 보고서", None, "사내", "자사", False),
    ("회의록", None, "사내", "자사", False),
    ("기타", None, "사내", "자사", False),
]


def stage_seq_by_order(s) -> dict[int, int]:
    if not inspect(s.connection()).has_table("wb_stage"):
        return {}
    rows = s.execute(text("select stage_order, min(stage_seq) from wb_stage group by stage_order")).all()
    return {r[0]: r[1] for r in rows}


def run(s):
    stages = stage_seq_by_order(s)
    if not stages:
        log.warning("wb_stage가 비어 있어 산출물 종류의 권장 STAGE(stage_seq)를 비워 둡니다.")
    for i, (name, stage, grade, origin, need_eval) in enumerate(KINDS, start=1):
        if s.scalars(select(DvKind.kind_seq).where(DvKind.kind_name == name)).first() is not None:
            continue
        s.add(DvKind(kind_name=name, stage_seq=stages.get(STAGE_ORDER[stage]) if stage else None,
                     def_sec_grade=code("1008", grade, session=s), def_data_origin=code("1009", origin, session=s),
                     need_eval=need_eval, allow_ext=None, sort_no=i, is_used=True))
    s.flush()
    link_template(s)


def link_template(s) -> int:
    """종류를 넣은 직후 02 표준 템플릿 작업의 지정 산출물 종류(`wb_template_task.deliv_kind_seq`)를 이름으로 잇는다(02 seed `link_template_deliv_kinds`).
    02 모듈이 없으면 건너뛴다. 연결한 행 수."""
    try:
        from pms.modules.pj.seed.s240_template import link_template_deliv_kinds
    except ImportError:
        return 0
    return link_template_deliv_kinds(_SameConnection(s))


class _SameConnection:
    """02의 `link_template_deliv_kinds`는 `inspect(s.get_bind())`로 표를 찾는다. 메모리 SQLite(테스트)에서는 그것이 세션이 쓰는 연결을 닫아
    아직 커밋하지 않은 seed를 되돌린다. 세션의 연결을 그대로 쓰게 `get_bind`만 바꿔 넘긴다(02 파일은 고치지 않는다)."""

    def __init__(self, s):
        self._s = s

    def get_bind(self):
        return self._s.connection()

    def __getattr__(self, name):
        return getattr(self._s, name)
