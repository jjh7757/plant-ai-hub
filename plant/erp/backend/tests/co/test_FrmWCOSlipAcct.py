"""원가전표대체계정등록 (ERP 06 5.6절, 3.5절)."""

from sqlalchemy import select

from erp.modules.ac.models import AcAccount
from erp.modules.co.models import CoSlipAcct

P = "/api/v1/co/FrmWCOSlipAcct"
FS = "제조원가명세서"


def _fs(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return r.json()


def _items(c):
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"fs_kind": FS}, "from": "fs"})
    assert r.status_code == 200, r.text
    return {x["item_code"]: x for x in r.json()["sheets"]["items"]["rows"]}


def _save(c, fs=(), items=()):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"fs": list(fs), "items": list(items)}})


def _acct(db, name):
    with db() as s:
        return s.scalars(select(AcAccount).where(AcAccount.acct_name == name)).one().acct_seq


def test_def_layout(admin):  # 5.6 왼쪽 목록 + 오른쪽 상세
    d = admin.get(f"{P}/def").json()["def"]
    assert d["layout"]["left"] == ["fs"] and d["sheets"][0]["select_query"] is True
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == ["재무제표종류명", "원가명세서 구조명", "사용여부"]
    assert [c["label"] for c in d["sheets"][1]["columns"] if not c.get("hidden")] == [
        "원가전표 사용계정항목", "계정과목", "비용구분", "짝이 되는 재고 계정"]


def test_left_list_and_right_detail_from_seed(admin):  # 3.5 seed 9행
    body = _fs(admin)
    assert body["head"] is None and "items" not in body["sheets"]
    (fs,) = body["sheets"]["fs"]["rows"]
    assert fs["fs_kind"] == FS and fs["struct_nm"] == "제조원가명세서(기본)" and fs["use_yn"] is True
    items = _items(admin)
    assert len(items) == 9
    assert items["재료비집합계정"]["acct_nm"] == "재료비집합계정"
    assert items["프로젝트 매출원가계정"]["acct_nm"] == "제품매출원가"
    assert items["프로젝트 재료비계정(원재료)"]["acct_nm"] == "원재료비" and items["프로젝트 재료비계정(원재료)"]["inv_acct_nm"] == "원재료"
    assert items["프로젝트 재료비계정(부재료)"]["inv_acct_nm"] == "부재료"


def test_resave_seed_unchanged(admin, db):  # seed 값을 화면으로 다시 저장해도 같다
    (fs,) = _fs(admin)["sheets"]["fs"]["rows"]
    items = list(_items(admin).values())
    with db() as s:
        before = sorted((x.item_code, x.acct_seq, x.cost_type, x.inv_acct_seq, x.use_yn) for x in s.scalars(select(CoSlipAcct)))
    r = _save(admin, [{**fs, "_state": "U"}], [{**i, "_state": "U"} for i in items])
    assert r.status_code == 200 and "바뀐 내용이 없습니다" in r.json()["message"], r.text
    with db() as s:
        assert before == sorted((x.item_code, x.acct_seq, x.cost_type, x.inv_acct_seq, x.use_yn) for x in s.scalars(select(CoSlipAcct)))


def test_change_account(admin, db):
    row = _items(admin)["프로젝트 재공품계정"]
    new = _acct(db, "제품제조원가")
    r = _save(admin, items=[{**row, "_state": "U", "acct_seq": new, "cost_type": None}])
    assert r.status_code == 200, r.text
    after = _items(admin)["프로젝트 재공품계정"]
    assert after["acct_nm"] == "제품제조원가" and after["cost_type"]  # 비용구분은 비우면 계정의 것으로
    assert _items(admin)["제품의 재공품계정"]["acct_nm"] == "재공품"


def test_use_yn_is_per_financial_statement_kind(admin, db):  # 6.5 행마다 칸이 있어 종류의 모든 행에 같은 값
    (fs,) = _fs(admin)["sheets"]["fs"]["rows"]
    assert _save(admin, fs=[{**fs, "_state": "U", "use_yn": False}]).status_code == 200
    with db() as s:
        assert {x.use_yn for x in s.scalars(select(CoSlipAcct))} == {False}
    assert _fs(admin)["sheets"]["fs"]["rows"][0]["use_yn"] is False


def test_inventory_account_pairing(admin, db):  # 프로젝트 재료비계정은 재고 계정 필수, 그 밖의 행은 둘 수 없다
    items = _items(admin)
    r = _save(admin, items=[{**items["프로젝트 재료비계정(원재료)"], "_state": "U", "inv_acct_seq": None}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "inv_acct_seq"
    r = _save(admin, items=[{**items["경비집합계정"], "_state": "U", "inv_acct_seq": _acct(db, "원재료")}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "inv_acct_seq"
    r = _save(admin, items=[{**items["경비집합계정"], "_state": "U", "acct_seq": 999999}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "acct_seq"


def test_no_add_or_delete(admin):  # 재무제표종류는 시스템이 주고 사용자가 더하지 못한다
    (fs,) = _fs(admin)["sheets"]["fs"]["rows"]
    assert _save(admin, fs=[{**fs, "_state": "A", "fs_kind": "손익계산서"}]).status_code == 403
    assert _save(admin, fs=[{**fs, "_state": "D"}]).status_code == 403
    row = _items(admin)["재료비집합계정"]
    assert _save(admin, items=[{**row, "_state": "D"}]).status_code == 403


def test_codehelp_includes_aggregate_accounts(admin):  # 집합계정도 고를 수 있다(05 account 코드도움은 기표불가를 뺀다)
    r = admin.get("/api/v1/sy/codehelp/co_account", params={"q": "집합"}).json()
    assert {x["co_account_nm"] for x in r["rows"]} >= {"재료비집합계정", "노무비집합계정", "경비집합계정"}


def test_permissions(make_user, login_as):
    make_user("co_acc5", ["회계"])
    c = login_as("co_acc5")
    assert c.get(f"{P}/def").json()["auth"]["can_rw"] is False and _save(c).status_code == 403
