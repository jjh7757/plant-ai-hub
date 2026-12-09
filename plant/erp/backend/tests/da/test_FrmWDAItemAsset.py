"""품목자산분류 (ERP 01 5.44절, 3.4절 seed)."""

from sqlalchemy import select

from plant_common import context as ctxmod
from plant_common.codes import code

from erp.modules.da import services
from erp.modules.da.models import DaItemAsset

from .itemhelp import asset, item_kw

P = "/api/v1/da/FrmWDAItemAsset"


def _q(c):
    return c.post(f"{P}/query", json={"cond": {}}).json()


def test_def_and_seed(admin):  # 5.44 머리 라디오, 시트 셋, 3.4 seed
    d = admin.get(f"{P}/def").json()["def"]
    assert d["head"]["fields"][0]["label"] == "품목자산분류설정구분"
    assert [o["label"] for o in d["head"]["fields"][0]["options"]] == ["품목자산분류등록", "처리계정등록", "코드도움설정"]
    assert [s["id"] for s in d["sheets"]] == ["asset", "acct", "help"]
    assert d["buttons"] == ["query", "save", "delete_row"]
    q = _q(admin)
    rows = {r["asset_name"]: r for r in q["sheets"]["asset"]["rows"]}
    assert len(rows) == 8 and rows["프로젝트제품"]["is_system"] is True and rows["프로젝트제품"]["is_stock"] is False  # 3.4
    assert rows["원자재"]["item_group_nm"] == "자재" and rows["원자재"]["eval_group_nm"] == "자재"
    h = {r["asset_name"]: r for r in q["sheets"]["help"]["rows"]}
    assert h["원자재"]["help_mat"] is True and h["제품"]["help_mat"] is False and h["제품"]["help_sales"] is True


def test_add_update_and_unique(admin):  # 5.44 등록, 6.7 자산분류명 유일
    row = {"_state": "A", "asset_name": "시험분류", "item_group": code("1115", "자재"), "eval_group": code("1116", "자재"),
           "is_stock": True, "use_yn": True, "sort_order": 20}
    r = admin.post(f"{P}/save", json={"head": {"setting_kind": "asset"}, "sheets": {"asset": [row]}})
    assert r.status_code == 200, r.text
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"asset": [row]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "asset_name"
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"asset": [{**row, "asset_name": "", "asset_seq": None}]}})
    assert r.status_code == 422  # 필수
    new = next(x for x in _q(admin)["sheets"]["asset"]["rows"] if x["asset_name"] == "시험분류")
    assert new["is_system"] is False  # 시스템 칸은 요청 값을 믿지 않는다
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"asset": [{**new, "_state": "U", "asset_name": "시험분류2", "is_system": True}]}})
    assert r.status_code == 200
    again = next(x for x in _q(admin)["sheets"]["asset"]["rows"] if x["asset_seq"] == new["asset_seq"])
    assert again["asset_name"] == "시험분류2" and again["is_system"] is False


def test_acct_and_help_sheets(admin):  # 5.44 처리계정등록·코드도움설정은 같은 행의 다른 열
    q = _q(admin)
    acct = next(x for x in q["sheets"]["acct"]["rows"] if x["asset_name"] == "제품")
    hlp = next(x for x in q["sheets"]["help"]["rows"] if x["asset_name"] == "제품")
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {
        "acct": [{**acct, "_state": "U", "inv_acc_seq": 11, "sales_acc_seq": 12, "asset_name": "무시"}],
        "help": [{**hlp, "_state": "U", "help_mat": True}]}})
    assert r.status_code == 200, r.text
    q = _q(admin)
    a = next(x for x in q["sheets"]["acct"]["rows"] if x["asset_seq"] == acct["asset_seq"])
    assert (a["inv_acc_seq"], a["sales_acc_seq"], a["asset_name"]) == (11, 12, "제품")
    assert next(x for x in q["sheets"]["help"]["rows"] if x["asset_seq"] == acct["asset_seq"])["help_mat"] is True
    # 이 시트들에서는 행을 더하거나 지우지 못한다
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"acct": [{**acct, "_state": "D"}]}})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "acct"


def test_delete_rules(admin, db):  # 5.44 시스템 행·품목이 있는 자산분류는 지울 수 없다
    rows = {r["asset_name"]: r for r in _q(admin)["sheets"]["asset"]["rows"]}
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"asset": [{**rows["프로젝트제품"], "_state": "D"}]}})
    assert r.status_code == 409 and "시스템" in r.json()["message"]
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="t"), db() as s:
        services.create_item(s, **item_kw(s, "AS-1", asset_name="상품", class_name="밸브"))
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"asset": [{**rows["상품"], "_state": "D"}]}})
    assert r.status_code == 409 and "품목" in r.json()["message"]
    # 품목이 없는 일반 행은 지워진다
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"asset": [{**rows["저장품"], "_state": "D"}]}})
    assert r.status_code == 200
    with db() as s:
        assert s.scalars(select(DaItemAsset).where(DaItemAsset.asset_name == "저장품")).first() is None
        assert asset(s, "상품")


def test_permissions(make_user, login_as):  # 8.1 [기본] 품목정보
    make_user("acct", ["회계"])
    make_user("ext", ["협력사"], ext=True)
    acct, ext = login_as("acct"), login_as("ext")
    assert ext.get(f"{P}/def").status_code == 403 and ext.post(f"{P}/query", json={"cond": {}}).status_code == 403
    assert acct.post(f"{P}/query", json={"cond": {}}).status_code == 200
    assert acct.post(f"{P}/save", json={"head": None, "sheets": {}}).status_code == 403
