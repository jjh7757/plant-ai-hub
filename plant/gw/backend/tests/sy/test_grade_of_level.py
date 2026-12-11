"""연동 본문의 등급 수준(정수)을 이 시스템의 등급 코드(1508)로 바꾼다(공용 `grade_of_level`, 보류 건의 등급 칸에 쓴다)."""

from __future__ import annotations

from plant_common.codes import code
from plant_common.system import cfg


def test_grade_of_level_maps_level_to_code(app, db):
    with db() as s:
        c = cfg()
        assert c.grade_of_level(0) is None
        assert c.grade_of_level(1) == code("1508", "공개", session=s) and c.grade_of_level(3) == code("1508", "대외비", session=s)
        assert c.grade_of_level(9) == code("1508", "통제기술", session=s)  # 4를 넘으면 가장 높은 등급
        for n in (1, 2):
            assert not c.is_secret(n) and not c.is_secret(c.grade_of_level(n))
        for n in (3, 4):
            assert c.is_secret(n) and c.is_secret(c.grade_of_level(n))  # 수준(정수)과 저장 값을 모두 받는다
