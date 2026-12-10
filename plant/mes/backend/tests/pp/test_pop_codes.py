"""POP 코드 목록 주소 (03 5.4·5.7·5.11절): 허용 대분류, 금지 대분류, ERP 불량유형."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from mes.modules.md.models import MdDefectType, MdProc, MdProcInspItem

from .helpers import FOREMAN, at, freeze, long_idle

pytestmark = pytest.mark.usefixtures("no_hold", "weld_done")
B = "/api/v1/pop/pp"


def test_codes_login_required(pop_terminal):  # 01 7.5: POP 세션이 없으면 401
    c = pop_terminal("WC150-A")
    assert c.get(f"{B}/codes?major=3504").status_code == 401
    assert c.get(f"{B}/defect-types").status_code == 401


def test_codes_allowed_majors(db, pop_login):  # 허용 대분류: 사용 중인 소분류를 순서대로, 추가 열은 이름으로
    freeze(at(9))
    long_idle(db)
    c = pop_login(FOREMAN)
    d = c.get(f"{B}/codes?major=3504").json()
    names = [r["name"] for r in d["rows"]]
    assert names[:2] == ["자재대기", "검사대기"] and "기타" in names and d["major"] == "3504"
    insp = next(r for r in d["rows"] if r["name"] == "검사대기")
    assert insp["attrs"] == {"권하는 호출구분": "품질"} and "attrs" not in d["rows"][0]
    assert [r["name"] for r in c.get(f"{B}/codes?major=3513").json()["rows"]] == ["각인", "스텐실", "마커", "꼬리표", "색구분"]
    assert c.get(f"{B}/codes?major=3506").json()["rows"][0]["attrs"]["호출구분"] == "작업"


@pytest.mark.parametrize("major", ["1505", "3501", "3511", "9999"])
def test_codes_forbidden_majors(db, pop_login, major):  # 허용 목록 밖은 403
    freeze(at(9))
    long_idle(db)
    r = pop_login(FOREMAN).get(f"{B}/codes?major={major}")
    assert r.status_code == 403 and r.json()["code"] == "forbidden"


def test_codes_unused_hidden(db, pop_login):  # 사용 안 함으로 바꾼 소분류는 목록에 없다
    from mes.modules.sy.models import SyCode

    freeze(at(9))
    long_idle(db)
    with db() as s:
        s.scalars(select(SyCode).where(SyCode.major_cd == "3513", SyCode.code_name == "색구분")).one().use_yn = False
    names = [r["name"] for r in pop_login(FOREMAN).get(f"{B}/codes?major=3513").json()["rows"]]
    assert "색구분" not in names and "각인" in names


def test_defect_types(db, pop_login):  # ERP 불량유형: 사용 중만, proc을 주면 그 공정의 검사항목에 걸린 것이 앞
    freeze(at(9))
    long_idle(db)
    with db() as s:
        p = s.scalars(select(MdProc).where(MdProc.proc_cd == "P10")).one()
        item = s.scalars(select(MdProcInspItem.insp_item_seq).where(MdProcInspItem.proc_seq == p.proc_seq)).first()
        assert item is not None
        s.add(MdDefectType(defect_type_cd="TPZ9", defect_type_name="시험 불량", insp_item_seq=item, use_yn=True))
        s.add(MdDefectType(defect_type_cd="TPZ8", defect_type_name="안 쓰는 불량", use_yn=False))
    c = pop_login(FOREMAN)
    plain = c.get(f"{B}/defect-types").json()["rows"]
    codes = [r["defect_type_cd"] for r in plain]
    assert "TPZ9" in codes and "TPZ8" not in codes and codes == sorted(codes)
    near = c.get(f"{B}/defect-types?proc=P10").json()["rows"]
    assert near[0]["near_proc"] is True and any(r["defect_type_cd"] == "TPZ9" and r["near_proc"] for r in near)
    flags = [r["near_proc"] for r in near]
    assert flags == sorted(flags, reverse=True)  # 걸린 것이 앞
    assert {r["defect_type_cd"] for r in near} == set(codes)
