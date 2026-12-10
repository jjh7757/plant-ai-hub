"""확정기능사용여부 (ERP 01 5.31절, 4.5절·7.3절)."""

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict

from erp.modules.sy.models import SyConfirmUse, SyDataChangeLog, SyMinorCode
from erp.modules.sy.services import check_confirm, is_confirm_used

P = "/api/v1/sy/FrmWSYConfirmUse"


def _q(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return {r_["confirm_target_nm"]: r_ for r_ in r.json()["sheets"]["sheet1"]["rows"]}


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": rows}})


def test_rows_follow_1020_and_seed_3_8(admin):
    rows = _q(admin)
    assert list(rows)[:4] == ["프로젝트", "프로젝트실행예산", "프로젝트외주계약", "구매요청"]  # 뒤는 다른 모듈이 더한 업무
    assert [rows[k]["use_yn"] for k in list(rows)[:4]] == [True, True, True, False]  # 3.8절 seed
    assert rows["구매요청"]["owner_doc"] == "03" and rows["프로젝트"]["owner_doc"] == "02"


def test_turn_off_changes_confirm_rules_4_5(admin, db, make_user):
    # 4.5절: 끄면 저장 즉시 확정으로 보고 확정 화면의 확정은 막힌다(check_confirm). 켜면 확정권한자만
    row = _q(admin)["프로젝트"]
    with db() as s:
        assert is_confirm_used("프로젝트", session=s)
    assert _save(admin, [{**row, "_state": "U", "use_yn": False}]).status_code == 200
    with db() as s:
        assert not is_confirm_used("프로젝트", session=s)
    # 다른 업무는 그대로
    assert _q(admin)["프로젝트실행예산"]["use_yn"] is True
    assert _q(admin)["프로젝트"]["use_yn"] is False
    row = _q(admin)["구매요청"]
    assert _save(admin, [{**row, "_state": "U", "use_yn": True}]).status_code == 200
    with db() as s:
        assert is_confirm_used("구매요청", session=s)


def test_rows_fixed_by_1020(admin):
    # 5.31 규칙: 행은 1020의 소분류로 정해진다. 더하거나 지우지 않는다(공용 틀이 row_add·row_delete=False 시트를 먼저 422로 거절한다)
    row = _q(admin)["프로젝트"]
    assert _save(admin, [{**row, "_state": "D"}]).status_code == 422
    assert _save(admin, [{"_state": "A", "confirm_target": code("1020", "프로젝트"), "use_yn": True}]).status_code == 422
    r = _save(admin, [{**row, "_state": "U", "confirm_target": "1018002"}])
    assert r.status_code == 422  # 1020이 아닌 코드는 값 변환에서 막힌다


def test_new_1020_minor_gets_row_on_save(admin, db):
    # 다른 모듈이 1020에 소분류를 더하면 이 화면에 꺼진 상태로 보이고, 저장하면 행이 생긴다
    with db() as s:
        s.add(SyMinorCode(minor_cd="1020005", major_cd="1020", minor_name="시험업무", sort_order=5, use_yn=True))
    from plant_common import codes

    codes.invalidate()  # 코드를 고치는 화면은 저장 뒤 이 호출을 한다
    rows = _q(admin)
    assert rows["시험업무"]["use_yn"] is False
    assert _save(admin, [{**rows["시험업무"], "_state": "U", "use_yn": True, "owner_doc": "09"}]).status_code == 200
    with db() as s:
        row = s.get(SyConfirmUse, "1020005")
        assert row.use_yn is True and row.owner_doc is None  # 담당 문서(회색)는 요청 값을 믿지 않는다


def test_change_recorded_7_8(admin, db):
    row = _q(admin)["프로젝트"]
    _save(admin, [{**row, "_state": "U", "use_yn": False}])
    with db() as s:
        log = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_confirm_use")).all()
        assert log and log[-1].row_key == code("1020", "프로젝트")
    hist = admin.get("/api/v1/sy/change-log", params={"program_id": "FrmWSYConfirmUse", "table": "sy_confirm_use",
                                                      "key": code("1020", "프로젝트")}).json()["rows"]
    assert any(h["field"] == "use_yn" and h["after"] is False for h in hist)


def test_existing_docs_unchanged_message_only(admin, db):
    # 5.31 규칙: 끈다고 확정된 문서를 되돌리지 않는다. 이 화면은 설정 한 줄만 바꾼다
    row = _q(admin)["프로젝트실행예산"]
    assert _save(admin, [{**row, "_state": "U", "use_yn": False}]).status_code == 200
    with db() as s:
        with pytest.raises(Conflict):
            check_confirm("프로젝트실행예산", None, session=s)  # 확정기능을 쓰지 않으면 확정 화면은 쓸 수 없다


def test_read_only_group_cannot_save(make_user, login_as):
    make_user("acc", ["회계"])
    c = login_as("acc")
    assert _q(c)["프로젝트"]["use_yn"] is True
    assert _save(c, [{**_q(c)["프로젝트"], "_state": "U", "use_yn": False}]).status_code == 403
    make_user("prod", ["생산"])
    assert login_as("prod").get(f"{P}/def").status_code == 403
