"""연동 본문의 등급 수준(정수)을 PMS의 등급 코드(1008)로 바꾼다(공용 `grade_of_level`, 보류 건의 등급 칸에 쓴다)."""

from __future__ import annotations

from plant_common.system import cfg

from pms.modules.sy.services import grade_level


def test_grade_of_level_maps_level_to_code(app, db):
    with db():
        c = cfg()
        assert c.grade_of_level(0) is None
        for n in (1, 2, 3, 4):
            assert grade_level(c.grade_of_level(n)) == n
        assert grade_level(c.grade_of_level(9)) == 4  # 4를 넘으면 가장 높은 등급
        for n in (1, 2):
            assert not c.is_secret(n) and not c.is_secret(c.grade_of_level(n))
        for n in (3, 4):
            assert c.is_secret(n) and c.is_secret(c.grade_of_level(n))  # 수준(정수)과 저장 값을 모두 받는다
