"""구매환경설정 (ERP 03 5.2절, 3.3절, 8.1절)."""

from sqlalchemy import select

from plant_common.settings import env_value

from erp.modules.sy.models import SyDataChangeLog, SyEnv

from .pu_helpers import biz_unit, ctx

P = "/api/v1/pu/FrmWPUEnv"
KEYS = ["PU_DIRECT_PO", "PU_AUTO_IN_NOINSP", "PU_AUTO_IN_PASS", "PU_OVER_DELV_RATE", "PU_BUDGET_CTRL", "PU_BUDGET_ACCT_PU",
        "PU_BUDGET_ACCT_OS_MAKE", "PU_BUDGET_ACCT_OS_SVC", "PU_KRW_ROUND"]


def _query(c, db):
    with ctx(), db() as s:
        bu = biz_unit(s).biz_unit_seq
    return c.post(f"{P}/query", json={"cond": {"biz_unit_seq": bu}}).json()["sheets"]["env"]["rows"]


def test_definition_and_rows(admin, db):  # 5.2 시트 항목, 3.3절의 키만
    d = admin.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query", "save"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "구분", "설정키", "설정명", "설정값", "기본값", "설명", "변경자", "변경일시"]
    rows = _query(admin, db)
    assert [r["env_key"] for r in rows] == KEYS
    by = {r["env_key"]: r for r in rows}
    assert by["PU_BUDGET_CTRL"]["env_value"] == "0" and by["PU_BUDGET_CTRL"]["cell_type"] == "check"
    assert by["PU_KRW_ROUND"]["env_value"] == "절사" and by["PU_KRW_ROUND"]["cell_type"] == "select"
    assert by["PU_KRW_ROUND"]["default_value"] == "절사" and by["PU_AUTO_IN_PASS"]["default_value"] == "1"
    assert by["PU_OVER_DELV_RATE"]["cell_type"] == "text" and by["PU_BUDGET_ACCT_PU"]["env_value"] == "직접재료비"


def test_save_values_and_history(admin, db):  # 5.2 변경 이력은 환경설정 이력에
    rows = _query(admin, db)
    by = {r["env_key"]: r for r in rows}
    upd = [{**by["PU_BUDGET_CTRL"], "_state": "U", "env_value": "1"},
           {**by["PU_KRW_ROUND"], "_state": "U", "env_value": "반올림"},
           {**by["PU_OVER_DELV_RATE"], "_state": "U", "env_value": "5"}]
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"env": upd}})
    assert r.status_code == 200, r.text
    assert "3건" in r.json()["message"]
    with ctx(), db() as s:
        assert env_value("PU_BUDGET_CTRL", session=s) == "1" and env_value("PU_KRW_ROUND", session=s) == "반올림"
        e = s.scalars(select(SyEnv).where(SyEnv.env_key == "PU_BUDGET_CTRL")).one()
        assert s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_env",
                                                       SyDataChangeLog.row_key.like(f"{e.env_seq}%"))).first() is not None
    again = {r["env_key"]: r for r in _query(admin, db)}
    assert again["PU_BUDGET_CTRL"]["updated_by_nm"] is not None or again["PU_BUDGET_CTRL"]["updated_at"]


def test_value_validation(admin, db):  # 형식은 01 환경설정과 같다
    by = {r["env_key"]: r for r in _query(admin, db)}
    for key, bad in (("PU_KRW_ROUND", "내림"), ("PU_OVER_DELV_RATE", "많이"), ("PU_OVER_DELV_RATE", "-1")):
        r = admin.post(f"{P}/save", json={"head": None, "sheets": {"env": [{**by[key], "_state": "U", "env_value": bad}]}})
        assert r.status_code == 422 and r.json()["errors"][0]["field"] == "env_value", (key, bad, r.text)


def test_only_pu_keys_and_no_add_delete(admin, db):
    with ctx(), db() as s:
        other = s.scalars(select(SyEnv).where(~SyEnv.env_key.like("PU_%"), SyEnv.is_developer == False)).first()  # noqa: E712
        row = {"_state": "U", "env_seq": other.env_seq, "env_value": other.env_value or "x"}
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"env": [row]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "env_seq"
    mine = _query(admin, db)[0]
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {"env": [{**mine, "_state": "D"}]}}).status_code == 422


def test_write_only_for_purchase_chief(login_as, make_user, db):  # 8.1 환경설정은 구매팀장만 쓰기(사용자 예외)
    from erp.modules.pu.programs import ENV_WRITER_USER_ID
    from erp.modules.hr.seed.s400_people import DEMO_PASSWORD

    make_user("pu_buyer2", ["구매/수입"])
    buyer = login_as("pu_buyer2")
    assert buyer.get(f"{P}/def").json()["auth"] == {"can_read": True, "can_rw": False, "can_excel": True, "can_print": False,
                                                    "can_amount": True}
    by = {r["env_key"]: r for r in _query(buyer, db)}
    body = {"head": None, "sheets": {"env": [{**by["PU_BUDGET_CTRL"], "_state": "U", "env_value": "1"}]}}
    assert buyer.post(f"{P}/save", json=body).status_code == 403
    chief = login_as(ENV_WRITER_USER_ID, DEMO_PASSWORD)
    assert chief.get(f"{P}/def").json()["auth"]["can_rw"] is True
    assert chief.post(f"{P}/save", json=body).status_code == 200
