"""ERP 01 검토 지적 7·9번(da): 품목자산분류의 시스템 행·평가 구분 보호, 변경 이력, 거래처코드 자동 채번 꺼짐, 휴대전화 변경 이력."""

import json

from sqlalchemy import select

from plant_common import context as ctxmod
from plant_common.codes import code

from erp.modules.da import services
from erp.modules.da.models import DaCust, DaCustPerson
from erp.modules.sy.models import SyDataChangeLog, SyExtKeyRule

from .itemhelp import item_kw
from .test_FrmWDACust import _head, _save as _save_cust

P = "/api/v1/da/FrmWDAItemAsset"


def _rows(c):
    return {r["asset_name"]: r for r in c.post(f"{P}/query", json={"cond": {}}).json()["sheets"]["asset"]["rows"]}


def _upd(c, row, **over):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"asset": [{**row, "_state": "U", **over}]}})


def test_system_row_name_and_group_cannot_change(admin):  # 지적 7: 시스템 행
    row = _rows(admin)["프로젝트제품"]
    r = _upd(admin, row, asset_name="프로젝트상품")
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "asset_name"
    r = _upd(admin, row, item_group=code("1115", "자재"))
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "item_group"
    r = _upd(admin, row, eval_group=code("1116", "자재"))
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "eval_group"
    assert _rows(admin)["프로젝트제품"]["asset_name"] == "프로젝트제품"
    # 이름·구분이 아닌 칸(순서)은 고칠 수 있다
    assert _upd(admin, row, sort_order=77).status_code == 200


def test_group_change_blocked_when_items_exist(admin, db):  # 지적 7: 품목이 달린 분류(7.12절)
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="t"), db() as s:
        services.create_item(s, **item_kw(s, "RV-1", asset_name="상품", class_name="밸브"))
    rows = _rows(admin)
    r = _upd(admin, rows["상품"], eval_group=code("1116", "자재"))
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "eval_group"
    r = _upd(admin, rows["상품"], item_group=code("1115", "자재"))
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "item_group"
    # 품목이 없는 분류는 구분을 바꿀 수 있고, 품목이 있어도 이름·순서는 바꿀 수 있다
    assert _upd(admin, rows["저장품"], eval_group=code("1116", "자재")).status_code == 200
    assert _upd(admin, rows["상품"], sort_order=55).status_code == 200


def test_master_tables_write_change_log(admin, db):  # 지적 7: 세 모델의 변경 이력
    admin.post(f"{P}/save", json={"head": None, "sheets": {"asset": [
        {"_state": "A", "asset_name": "이력분류", "item_group": code("1115", "자재"), "eval_group": code("1116", "자재")}]}})
    admin.post("/api/v1/da/FrmWDAUnit/save", json={"head": None, "sheets": {"unit": [
        {"_state": "A", "unit_cd": "ZQ", "unit_name": "시험단위", "dec_places": 1}]}})
    with db() as s:
        tables = {c.table_name for c in s.scalars(select(SyDataChangeLog))}
    assert {"da_item_asset", "da_unit"} <= tables
    from erp.modules.da.models import DaItemAsset, DaItemClass, DaUnit

    assert all(getattr(m, "__change_log__", False) for m in (DaItemAsset, DaItemClass, DaUnit))


def test_cust_save_without_auto_numbering_asks_for_code(admin, db):  # 지적 9: next_no가 None일 때
    with db() as s:
        s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.rule_cd == "DA_CUST")).one().auto_yn = False
    r = _save_cust(admin, _head())
    assert r.status_code == 422, r.text
    err = r.json()["errors"][0]
    assert err["field"] == "cust_cd" and "거래처코드를 입력하십시오" in err["message"]
    with db() as s:
        assert s.scalars(select(DaCust).where(DaCust.cust_name == _head()["cust_name"])).first() is None


def test_mobile_is_not_in_change_log(admin, db):  # 지적 9: 휴대전화 평문
    r = _save_cust(admin, _head(), persons=[{"person_name": "담당1", "mobile": "010-1234-5678", "tel": "02-111-2222"}])
    assert r.status_code == 200, r.text
    with db() as s:
        assert s.scalars(select(DaCustPerson).where(DaCustPerson.person_name == "담당1")).one().mobile == "010-1234-5678"
        logs = [c.changes for c in s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "da_cust_person"))]
    assert logs and all("010-1234-5678" not in (x or "") for x in logs)
    assert any("02-111-2222" in (x or "") for x in logs)  # 다른 칸은 그대로 남는다
    assert all("mobile" not in json.loads(x) for x in logs if x)
