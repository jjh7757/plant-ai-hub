"""코드별이니셜등록 (ERP 01 5.30절, 7.5절)."""

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Invalid
from plant_common.numbering import next_no

from erp.modules.da.models import DaBizUnit
from erp.modules.sy.models import SyCodeInitial, SyDataChangeLog, SyExtKeyRule
from erp.modules.sy.config_services import INITIAL_SOURCES, initial_refs, register_initial_source

P = "/api/v1/sy/FrmWSYCodeInitial"


def _open(c, kind_name):
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"initial_kind": code("1016", kind_name)}, "from": "kind"})
    assert r.status_code == 200, r.text
    return r.json()


def _save(c, kind_name, rows):
    return c.post(f"{P}/save", json={"head": {"initial_kind": code("1016", kind_name)}, "sheets": {"initial": rows}})


@pytest.fixture()
def units(db):
    with db() as s:
        a = DaBizUnit(biz_unit_cd="TX1", biz_unit_name="시험사업단위1")
        b = DaBizUnit(biz_unit_cd="TX2", biz_unit_name="시험사업단위2")
        s.add_all([a, b])
        s.flush()
        return a.biz_unit_seq, b.biz_unit_seq


def test_left_list_is_1016_units(admin):
    q = admin.post(f"{P}/query", json={"cond": {}}).json()
    assert q["head"] is None and list(q["sheets"]) == ["kind"]
    assert [r["initial_kind_nm"] for r in q["sheets"]["kind"]["rows"]] == [
        "회계단위", "사업단위", "사업자번호", "전표관리단위", "품목자산분류", "단위", "창고", "프로젝트유형"]


def test_right_sheet_lists_every_code_value(admin, units, db):
    # 5.30 규칙: 오른쪽 시트에는 그 단위의 코드가 모두 나온다(이니셜이 없어도)
    d = _open(admin, "사업단위")
    assert d["head"]["initial_kind_nm"] == "사업단위" and list(d["sheets"]) == ["initial"]
    rows = {r["ref_cd"]: r for r in d["sheets"]["initial"]["rows"]}
    assert {"TX1", "TX2"} <= set(rows) and rows["TX1"]["initial"] is None and rows["TX1"]["ref_seq"] == units[0]
    units_rows = _open(admin, "단위")["sheets"]["initial"]["rows"]
    assert {"EA", "KG"} <= {r["ref_cd"] for r in units_rows}  # 품목 기준 seed의 단위
    # 프로젝트유형의 코드값은 02가 등록한 원천이 정한다. 화면은 그 원천의 코드값을 모두(이니셜이 없어도) 보여 준다
    with db() as s:
        expect = {seq for seq, _, _ in initial_refs(s, code("1016", "프로젝트유형"))}
    assert {r["ref_seq"] for r in _open(admin, "프로젝트유형")["sheets"]["initial"]["rows"]} == expect


def test_initial_format_5_30(admin, units):
    row = _open(admin, "사업단위")["sheets"]["initial"]["rows"][0]
    for bad in ("hrs", "ABCDEF", "한글", "A-1", " "):
        r = _save(admin, "사업단위", [{**row, "_state": "U", "initial": bad}])
        assert r.status_code == 422, bad
    assert _save(admin, "사업단위", [{**row, "_state": "U", "initial": "P1"}]).status_code == 200
    again = {r["ref_seq"]: r for r in _open(admin, "사업단위")["sheets"]["initial"]["rows"]}
    assert again[row["ref_seq"]]["initial"] == "P1"
    # 고쳐 쓰기와 지우기
    assert _save(admin, "사업단위", [{**again[row["ref_seq"]], "_state": "U", "initial": "P9"}]).status_code == 200
    assert _save(admin, "사업단위", [{**again[row["ref_seq"]], "_state": "D"}]).status_code == 200
    gone = {r["ref_seq"]: r for r in _open(admin, "사업단위")["sheets"]["initial"]["rows"]}
    assert gone[row["ref_seq"]]["initial"] is None


def test_unknown_ref_rejected(admin, units):
    r = _save(admin, "사업단위", [{"_state": "U", "ref_seq": 999999, "initial": "ZZ"}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "ref_seq"
    # 이니셜관리단위(1016)가 아닌 코드는 받지 않는다
    r = admin.post(f"{P}/save", json={"head": {"initial_kind": "1101001"}, "sheets": {"initial": []}})
    assert r.status_code == 422


def test_numbering_uses_initial_7_5(admin, db, units):
    # 채번 규칙이 쓰는 단위에 이니셜이 없으면 번호를 만들 때 오류, 등록하면 번호가 나온다
    with db() as s:
        r = s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.rule_cd == "HR_EMP")).one()
        r.pattern, r.init_c = "(C)-(A)-(B)", code("1016", "사업단위", session=s)
        with pytest.raises(Invalid):
            next_no("HR_EMP", clock.today(), c=units[0], session=s)
    row = next(r for r in _open(admin, "사업단위")["sheets"]["initial"]["rows"] if r["ref_seq"] == units[0])
    assert _save(admin, "사업단위", [{**row, "_state": "U", "initial": "AB"}]).status_code == 200
    with db() as s:
        assert next_no("HR_EMP", clock.today(), c=units[0], session=s).startswith("AB-")


def test_register_source_for_later_module(admin, db):
    # 프로젝트유형은 02가 원천을 등록한다. 등록하면 같은 화면에 나온다
    saved = INITIAL_SOURCES.get("프로젝트유형")  # 02가 이미 등록했을 수 있으므로 시험 뒤 원래대로 되돌린다
    register_initial_source("프로젝트유형", lambda s: [(7, "HRS", "열회수보일러")])  # 시험 동안 02의 원천을 대신한다
    try:
        d = _open(admin, "프로젝트유형")
        assert [(r["ref_seq"], r["ref_cd"]) for r in d["sheets"]["initial"]["rows"]] == [(7, "HRS")]
        row = d["sheets"]["initial"]["rows"][0]
        assert _save(admin, "프로젝트유형", [{**row, "_state": "U", "initial": "TQ7"}]).status_code == 200
        with db() as s:
            assert s.get(SyCodeInitial, (code("1016", "프로젝트유형"), 7)).initial == "TQ7"
    finally:
        if saved is None:
            INITIAL_SOURCES.pop("프로젝트유형", None)
        else:
            INITIAL_SOURCES["프로젝트유형"] = saved


def test_change_recorded(admin, db, units):
    row = _open(admin, "사업단위")["sheets"]["initial"]["rows"][0]
    _save(admin, "사업단위", [{**row, "_state": "U", "initial": "QQ"}])
    with db() as s:
        logs = list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_code_initial")))
        assert logs and logs[-1].work_kind == "추가"
    hist = admin.get("/api/v1/sy/change-log", params={"program_id": "FrmWSYCodeInitial", "table": "sy_code_initial",
                                                      "key": code("1016", "사업단위")}).json()["rows"]
    assert any(h["after"] == "QQ" for h in hist)


def test_read_only_group_cannot_save(make_user, login_as, units):
    make_user("acc", ["회계"])
    c = login_as("acc")
    row = _open(c, "사업단위")["sheets"]["initial"]["rows"][0]
    assert _save(c, "사업단위", [{**row, "_state": "U", "initial": "ZZ"}]).status_code == 403
    make_user("prod", ["생산"])
    assert login_as("prod").get(f"{P}/def").status_code == 403


