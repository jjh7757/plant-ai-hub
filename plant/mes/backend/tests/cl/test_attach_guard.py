"""첨부 API가 05-14 교정 성적서 묶음의 문서(계측기)의 공장을 데이터 범위로 대조한다 (01 7.11절, 12절 2026-12-10)."""

from __future__ import annotations

from datetime import date

import pytest

from .helpers import PDF, actor, make_calib, make_gauge

pytestmark = pytest.mark.usefixtures("d0118")

A = "/api/v1/mes/sy/attach"


def _calib_group(db, make_plant):
    with db() as s:
        g = make_gauge(s, make_plant("TP1"), "TG-AG1")
        c = make_calib(s, "TG-AG1", date(2027, 1, 10), approved=False)
        return c.attach_group_seq


def test_other_plant_cannot_touch_calib_attachment(make_user, login_as, db, make_plant):
    grp = _calib_group(db, make_plant)
    make_plant("TP2")
    own, _ = actor(make_user, login_as, db, make_plant, "tag_own", ["INSPECTOR"], rw=("TP1",))
    other, _ = actor(make_user, login_as, db, make_plant, "tag_oth", ["INSPECTOR"], rw=("TP2",))
    ro, _ = actor(make_user, login_as, db, make_plant, "tag_ro", ["INSPECTOR"], rw=(), r=("TP1",))
    # 다른 공장 사용자: 목록·내려받기·올리기·삭제 모두 403 (고치기 전에는 200)
    assert other.get(f"{A}/{grp}?program_id=05-14").status_code == 403
    assert other.get(f"{A}/{grp}/1?program_id=05-14").status_code == 403
    assert other.post(f"{A}?program_id=05-14", files={"file": ("a.pdf", PDF)}, data={"group_seq": str(grp)}).status_code == 403
    assert other.delete(f"{A}/{grp}/1?program_id=05-14").status_code == 403
    # 읽기 공장만 있는 사용자: 보기는 되고 올리기·삭제는 막힌다(쓰기 범위)
    assert ro.get(f"{A}/{grp}?program_id=05-14").status_code == 200
    assert ro.post(f"{A}?program_id=05-14", files={"file": ("a.pdf", PDF)}, data={"group_seq": str(grp)}).status_code == 403
    assert ro.delete(f"{A}/{grp}/1?program_id=05-14").status_code == 403
    # 정상: 그 공장 쓰기 권한자는 읽고 올리고 지운다
    assert own.get(f"{A}/{grp}?program_id=05-14").status_code == 200
    assert own.get(f"{A}/{grp}/1?program_id=05-14").status_code == 200
    up = own.post(f"{A}?program_id=05-14", files={"file": ("b.pdf", PDF + b"2")}, data={"group_seq": str(grp), "sec_grade": "2"})
    assert up.status_code == 200, up.text
    assert own.delete(f"{A}/{grp}/{up.json()['serl']}?program_id=05-14").status_code == 200
