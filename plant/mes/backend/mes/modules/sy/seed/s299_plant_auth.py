"""8.3절 공장 데이터 권한 중 `모든 그룹 — P1 읽기·쓰기`.

공장 `P1`은 200대 seed(md, 3.6절 견본)가 넣으므로 그 뒤(299)에 돈다. `P1`이 아직 없으면 건너뛴다.
"""

from __future__ import annotations

from sqlalchemy import select

from ...md.models import MdPlant
from .s120_groups import GROUPS, add_data_auth

ORDER = 299


def run(s):
    p1 = s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P1")).first()
    if p1 is None:
        return
    for cd, *_ in GROUPS:
        add_data_auth(s, "공장", group_cd=cd, plant_seq=p1.plant_seq, read=True, write=True, remark="8.3 P1")
