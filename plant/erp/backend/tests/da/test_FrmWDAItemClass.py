"""품목대중소분류 (ERP 01 5.45절)."""

from sqlalchemy import select

from plant_common import context as ctxmod

from erp.modules.da import services
from erp.modules.da.models import DaItemClass

from .itemhelp import cls, item_kw

P = "/api/v1/da/FrmWDAItemClass"


def _tree(c):
    return c.post(f"{P}/query", json={"cond": {}}).json()


def _all(c, seq=0):
    return c.post(f"{P}/query", json={"cond": {}, "key": {"class_seq": seq}, "from": "tree"}).json()["sheets"]["class"]["rows"]


def test_left_tree_and_right_sheet(admin):  # 5.45 왼쪽 분류 트리, 오른쪽 시트
    d = admin.get(f"{P}/def").json()["def"]
    assert d["layout"]["left"] == ["tree"] and d["sheets"][0]["select_query"] is True
    t = _tree(admin)
    assert t["head"] is None and "class" not in t["sheets"]  # key 없는 조회는 왼쪽만
    names = [r["tree_name"] for r in t["sheets"]["tree"]["rows"]]
    assert names[0] == "(전체)" and names[1] == "프로젝트제품" and names[2].strip() == "보일러" and names[2].startswith("　")
    # 대분류 하나를 고르면 그 아래만
    big = next(r for r in t["sheets"]["tree"]["rows"] if r["tree_name"] == "원자재")
    rows = _all(admin, big["class_seq"])
    assert {r["class_name"] for r in rows} == {"원자재", "구매자재", "강재", "구매품(전용)", "구매품(공용)", "가공품", "강판", "강관", "단조품"}
    assert next(r for r in rows if r["class_name"] == "강판")["up_class_nm"] == "강재"
    assert len(_all(admin, 0)) == 26  # (전체)는 seed 전부: 대 5 + 중 6 + 소 15(5.45 표)


def test_add_levels_and_rules(admin, db):  # 5.45 상위분류는 중·소일 때 필수, 바로 위 층
    def row(level, cd, name, up=None, **kw):
        return {"_state": "A", "class_level": level, "class_cd": cd, "class_name": name, "up_class_seq": up, "use_yn": True, **kw}

    def save(*rows):
        return admin.post(f"{P}/save", json={"head": None, "sheets": {"class": list(rows)}})

    r = save(row(1, "L90", "시험대분류"))
    assert r.status_code == 200, r.text
    big = next(x for x in _all(admin) if x["class_cd"] == "L90")
    assert save(row(2, "M90", "시험중분류")).status_code == 422  # 상위분류 필수
    assert save(row(1, "L91", "대2", up=big["class_seq"])).status_code == 422  # 대분류는 상위를 비운다
    assert save(row(3, "S90", "소", up=big["class_seq"])).status_code == 422  # 소분류의 상위는 중분류
    assert save(row(2, "M90", "시험중분류", up=big["class_seq"])).status_code == 200
    mid = next(x for x in _all(admin) if x["class_cd"] == "M90")
    assert save(row(3, "S90", "시험소분류", up=mid["class_seq"])).status_code == 200
    r = save(row(3, "S90", "또", up=mid["class_seq"]))
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "class_cd"  # 분류코드 유일
    # 층은 새 행에서만 정한다(수정 요청의 class_level은 무시)
    s90 = next(x for x in _all(admin) if x["class_cd"] == "S90")
    assert save({**s90, "_state": "U", "class_level": 1, "class_name": "이름바꿈"}).status_code == 200
    again = next(x for x in _all(admin) if x["class_cd"] == "S90")
    assert again["class_level"] == 3 and again["class_name"] == "이름바꿈"
    # 필수(분류명)
    assert save(row(1, "L92", "")).status_code == 422


def test_delete_rules(admin, db):  # 5.45 품목이 쓰는 분류는 지울 수 없다. 아래 분류가 있어도 지울 수 없다
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="t"), db() as s:
        services.create_item(s, **item_kw(s, "CL-1", class_name="강판"))
        sheet = cls(s, "강판")
        mid, big = s.get(DaItemClass, sheet.up_class_seq), None
        big = s.get(DaItemClass, mid.up_class_seq)
        other = cls(s, "밸브")
        ids = (sheet.class_seq, mid.class_seq, big.class_seq, other.class_seq)
    rows = {r["class_seq"]: r for r in _all(admin)}

    def delete(seq):
        return admin.post(f"{P}/save", json={"head": None, "sheets": {"class": [{**rows[seq], "_state": "D"}]}})

    for seq in ids[:3]:
        r = delete(seq)
        assert r.status_code == 409, seq
    assert "품목" in delete(ids[0]).json()["message"] and "아래" in delete(ids[1]).json()["message"]
    # 품목이 쓰는 분류의 상위분류는 바꿀 수 없다
    other_mid = next(r for r in rows.values() if r["class_name"] == "구매자재")
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"class": [{**rows[ids[0]], "_state": "U",
                                                                          "up_class_seq": other_mid["class_seq"]}]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "up_class_seq"
    # 품목이 없는 소분류는 지워진다
    assert delete(ids[3]).status_code == 200
    with db() as s:
        assert s.scalars(select(DaItemClass).where(DaItemClass.class_name == "밸브")).first() is None


def test_permissions(make_user, login_as):  # 8.1
    make_user("acct", ["회계"])
    make_user("ext", ["협력사"], ext=True)
    acct, ext = login_as("acct"), login_as("ext")
    assert ext.post(f"{P}/query", json={"cond": {}}).status_code == 403
    assert acct.post(f"{P}/query", json={"cond": {}}).status_code == 200
    assert acct.post(f"{P}/save", json={"head": None, "sheets": {"class": []}}).status_code == 403
