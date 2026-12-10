"""회사 표준 STAGE 7개와 프로젝트유형 (PMS 02 3.3절).

- `wb_stage`: 표 그대로(순서, STAGE, 게이트 코드, 게이트 이름). 주 담당 부서(`main_dept_seq`)는 01의 `sy_dept`가 가리키는 값인데
  시연 조직이 800번대 seed에서 들어오므로 지금은 비우고, 부서 이름을 `description`에 적어 둔다(02 12절).
- `pj_type`: `HRSG 제작(납품기준)`(1~6 STAGE, 1차), `보일러 제작(설치감독 포함)`(1~7, 2차 유형), `자체 투자`(STAGE 선택 없음, 2차).
  2차 유형 둘은 1차 화면에서 고르지 못하게 `use_yn`을 끈 채 둔다. 기본 템플릿 `default_tmpl_seq`는 s240이 채운다.
- `자체 투자`: 3.3절 문장 "1·2·7을 빼고 고를 수 있게 모두 해제"를 "STAGE 체크를 모두 해제"로 읽었다(02 12절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ..models import PjType, WbStage, WbTypeStage

ORDER = 230

# (순서, STAGE, 게이트 코드, 게이트 이름, 주 담당 부서)
STAGES = [
    (1, "착수", "GR1", "착수 검토", "사업관리"),
    (2, "설계", "GR2", "설계 검토", "설계"),
    (3, "조달", "GR3", "조달 점검", "구매"),
    (4, "제작", "GR4", "제작 점검", "생산"),
    (5, "검사·시험", "GR5", "출하 전 검사", "품질"),
    (6, "출하·납품", "GR6", "납품 확인", "사업관리"),
    (7, "설치·시운전 지원", "GR7", "인수", "사업관리"),
]

HRSG_TYPE = "HRSG 제작(납품기준)"

# (유형 이름, 기본 구분, 쓰는 STAGE 순서 목록, 1차에서 쓰는가)
TYPES = [
    (HRSG_TYPE, "국내 수주", [1, 2, 3, 4, 5, 6], True),
    ("보일러 제작(설치감독 포함)", "국내 수주", [1, 2, 3, 4, 5, 6, 7], False),
    ("자체 투자", "자체 투자", [], False),
]


def run(s):
    seq_by_order: dict[int, int] = {}
    for order, name, gate_code, gate_name, dept in STAGES:
        row = s.scalars(select(WbStage).where(WbStage.stage_name == name)).first()
        if row is None:
            row = WbStage(stage_order=order, stage_name=name, gate_code=gate_code, gate_name=gate_name, main_dept_seq=None,
                          description=f"주 담당 부서: {dept}", use_yn=True)
            s.add(row)
            s.flush()
        seq_by_order[order] = row.stage_seq

    for name, kind, orders, usable in TYPES:
        t = s.scalars(select(PjType).where(PjType.type_name == name)).first()
        if t is None:
            t = PjType(erp_type_cd=None, type_name=name, kind_cd=code("2003", kind, session=s), default_tmpl_seq=None,
                       is_auto_created=False, use_yn=usable)
            s.add(t)
            s.flush()
        have = set(s.scalars(select(WbTypeStage.stage_seq).where(WbTypeStage.type_seq == t.type_seq)))
        for o in orders:
            if seq_by_order[o] not in have:
                s.add(WbTypeStage(type_seq=t.type_seq, stage_seq=seq_by_order[o]))
    s.flush()
