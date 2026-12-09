"""단위관리 (ERP 01 5.47절, 7.6 코드 유일, 7.7 단위 환산)."""

from decimal import Decimal

from sqlalchemy import select

from plant_common import context as ctxmod

from erp.modules.da import services
from erp.modules.da.models import DaItemUnit, DaUnit

from .itemhelp import item_kw, unit

P = "/api/v1/da/FrmWDAUnit"


def _save(c, unit_rows=(), iu_rows=()):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"unit": list(unit_rows), "item_unit": list(iu_rows)}})


def _q(c, item_seq=None):
    return c.post(f"{P}/query", json={"cond": {"item_seq": item_seq} if item_seq else {}}).json()


def _item(db, no="U-1", **kw):
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="t"), db() as s:
        return services.create_item(s, **item_kw(s, no, **kw))


def test_def_and_seed(admin):  # 5.47 탭, seed EA SET KG TON M M2 L LOT
    d = admin.get(f"{P}/def").json()["def"]
    assert [t["label"] for t in d["tabs"]] == ["단위등록", "품목별단위"]
    assert d["cond"][0]["name"] == "item_seq" and d["cond"][0]["tab"] == "item_unit"
    assert [r["unit_cd"] for r in _q(admin)["sheets"]["unit"]["rows"]] == ["EA", "KG", "L", "LOT", "M", "M2", "SET", "TON"]
    assert _q(admin)["sheets"]["item_unit"]["rows"] == []


def test_unit_register_rules(admin, db):  # 5.47 단위등록, 7.6 단위 코드 유일
    r = _save(admin, [{"_state": "A", "unit_cd": "BOX", "unit_name": "박스", "dec_places": 0, "use_yn": True}])
    assert r.status_code == 200, r.text
    r = _save(admin, [{"_state": "A", "unit_cd": "BOX", "unit_name": "또", "dec_places": 0}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "unit_cd"
    r = _save(admin, [{"_state": "A", "unit_cd": "XX", "unit_name": "", "dec_places": 0}])
    assert r.status_code == 422
    r = _save(admin, [{"_state": "A", "unit_cd": "XX", "unit_name": "엑스", "dec_places": 9}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "dec_places"
    box = next(x for x in _q(admin)["sheets"]["unit"]["rows"] if x["unit_cd"] == "BOX")
    r = _save(admin, [{**box, "_state": "U", "unit_cd": "CHG", "unit_name": "상자", "dec_places": 2}])  # 코드는 key_edit
    assert r.status_code == 200
    box = next(x for x in _q(admin)["sheets"]["unit"]["rows"] if x["unit_name"] == "상자")
    assert box["unit_cd"] == "BOX" and box["dec_places"] == 2
    assert _save(admin, [{**box, "_state": "D"}]).status_code == 200  # 쓰지 않는 단위는 지워진다


def test_unit_in_use_cannot_delete(admin, db):  # 5.47 품목이 쓰는 단위는 지울 수 없다
    _item(db)
    kg = next(x for x in _q(admin)["sheets"]["unit"]["rows"] if x["unit_cd"] == "KG")
    r = _save(admin, [{**kg, "_state": "D"}])
    assert r.status_code == 409 and "품목" in r.json()["message"]
    # 사용여부를 끄는 것은 된다
    assert _save(admin, [{**kg, "_state": "U", "use_yn": False}]).status_code == 200
    ev = next(x for x in admin.get("/api/v1/sy/codehelp/unit").json()["rows"] if x["unit_cd"] == "TON")
    assert ev["unit_nm"] == "TON" and "KG" not in {x["unit_cd"] for x in admin.get("/api/v1/sy/codehelp/unit").json()["rows"]}


def test_item_unit_tab(admin, db):  # 5.47 품목별단위: 기준단위 행 자동, 환산 등록·수정·삭제, 7.7 환산
    seq = _item(db)
    rows = _q(admin, seq)["sheets"]["item_unit"]["rows"]
    assert [(r["unit_cd"], r["is_base"]) for r in rows] == [("KG", True)]
    with db() as s:
        ton = unit(s, "TON").unit_seq
    new = {"_state": "A", "item_seq": seq, "unit_seq": ton, "conv_num": "1000", "conv_den": "1", "use_purchase": True}
    assert _save(admin, iu_rows=[new]).status_code == 200
    rows = _q(admin, seq)["sheets"]["item_unit"]["rows"]
    t = next(r for r in rows if r["unit_cd"] == "TON")
    assert (t["conv_num"], t["conv_den"], t["use_purchase"], t["is_base"]) == ("1000", "1", True, False)
    with db() as s:
        assert services.convert_to_base(s, seq, ton, "2") == Decimal("2000.000")
    # 같은 단위 중복·기준단위 행 추가·0 이하 환산·품목 없음
    assert _save(admin, iu_rows=[new]).status_code == 422
    base = next(r for r in rows if r["is_base"])
    r = _save(admin, iu_rows=[{**new, "unit_seq": base["unit_seq"]}])
    assert r.status_code == 422 and "자동" in r.json()["errors"][0]["message"]
    with db() as s:
        m = unit(s, "M").unit_seq
    r = _save(admin, iu_rows=[{**new, "unit_seq": m, "conv_num": "0"}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "conv_num"
    r = _save(admin, iu_rows=[{**new, "unit_seq": m, "item_seq": None}])
    assert r.status_code == 422 and "품목을 먼저" in r.json()["errors"][0]["message"]
    # 기준단위 행은 고치거나 지울 수 없다
    assert _save(admin, iu_rows=[{**base, "_state": "U", "conv_num": "2"}]).status_code == 422
    assert _save(admin, iu_rows=[{**base, "_state": "D"}]).status_code == 422
    # 환산 수정과 삭제
    assert _save(admin, iu_rows=[{**t, "_state": "U", "conv_num": "907.18474"}]).status_code == 200
    assert _save(admin, iu_rows=[{**t, "_state": "D"}]).status_code == 200
    assert [r["unit_cd"] for r in _q(admin, seq)["sheets"]["item_unit"]["rows"]] == ["KG"]


def test_used_unit_conversion_locked(admin, db):  # 5.47 문서가 쓴 단위의 환산값은 바꿀 수 없다
    seq = _item(db)
    with db() as s:
        ton = unit(s, "TON").unit_seq
    _save(admin, iu_rows=[{"_state": "A", "item_seq": seq, "unit_seq": ton, "conv_num": "1000", "conv_den": "1"}])
    t = next(r for r in _q(admin, seq)["sheets"]["item_unit"]["rows"] if r["unit_cd"] == "TON")
    fn = lambda s, item, u: "구매발주가 쓴 단위"  # noqa: E731
    services.register_item_unit_use_check(fn)
    try:
        r = _save(admin, iu_rows=[{**t, "_state": "U", "conv_num": "900"}])
        assert r.status_code == 409 and "문서가 쓴" in r.json()["message"]
        assert _save(admin, iu_rows=[{**t, "_state": "U", "use_sales": True}]).status_code == 200  # 환산값 밖은 된다
        assert _save(admin, iu_rows=[{**t, "_state": "D"}]).status_code == 409
    finally:
        services.ITEM_UNIT_USE_CHECKS.remove(fn)


def test_purchase_unit_cannot_be_deleted(admin, db):  # 품목의 구매단위로 쓰는 환산은 지울 수 없다
    seq = _item(db)
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="t"), db() as s:
        ton = unit(s, "TON").unit_seq
        s.add(DaItemUnit(item_seq=seq, unit_seq=ton, conv_num=1000, conv_den=1))
        s.flush()
        services.update_item(s, seq, {"purchase_unit_seq": ton})
    t = next(r for r in _q(admin, seq)["sheets"]["item_unit"]["rows"] if r["unit_cd"] == "TON")
    assert _save(admin, iu_rows=[{**t, "_state": "D"}]).status_code == 409
    with db() as s:
        assert s.scalars(select(DaUnit).where(DaUnit.unit_cd == "TON")).one()


def test_permissions(make_user, login_as):  # 8.1
    make_user("acct", ["회계"])
    make_user("ext", ["협력사"], ext=True)
    acct, ext = login_as("acct"), login_as("ext")
    assert ext.post(f"{P}/query", json={"cond": {}}).status_code == 403
    assert acct.post(f"{P}/query", json={"cond": {}}).status_code == 200
    assert acct.post(f"{P}/save", json={"head": None, "sheets": {"unit": []}}).status_code == 403
