"""원가계정범위등록 (ERP 06 5.4절, 3.4절)."""

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ac.models import AcAccount
from erp.modules.co.models import CoAcctScope, CoCostAcct, CoProfitStruct, CoProfitStructRow

P = "/api/v1/co/FrmWCOAcctScope"


def _q(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _save(c, scope=(), mat=()):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"scope": list(scope), "mat": list(mat)}})


def _acct(db, name):
    with db() as s:
        return s.scalars(select(AcAccount).where(AcAccount.acct_name == name)).one().acct_seq


def test_def(admin):  # 5.4 시트 1·2의 항목
    d = admin.get(f"{P}/def").json()["def"]
    assert [s["label"] for s in d["sheets"]] == ["재무제표 종류별 원가계정 범위설정", "원가 재료비 계정설정"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "재무제표종류명", "원가명세서 구조명", "노무비계정 항목종류", "노무비계정 재무제표항목", "경비계정 항목종류", "경비계정 재무제표항목"]
    assert [c["label"] for c in d["sheets"][1]["columns"] if not c.get("hidden")] == ["계정과목명", "비용구분"]


def test_seed_values_and_resave_unchanged(admin, db):  # 3.4 seed를 화면으로 다시 저장해도 같다
    sh = _q(admin)
    (row,) = sh["scope"]["rows"]
    assert row["fs_kind"] == "제조원가명세서" and row["labor_kind"] == "재무제표항목"
    names = {o["value"]: o["label"] for o in row["cell_options"]}
    assert names[row["labor_row"]] == "Ⅱ.노무비" and names[row["exp_row"]] == "Ⅲ.경비"
    mats = {m["acct_nm"] for m in sh["mat"]["rows"]}
    assert {"원재료비", "부재료비"} <= mats and all(m["cost_type_nm"] == "제조" for m in sh["mat"]["rows"])
    with db() as s:
        before = sorted((x.scope_kind, x.fs_row_seq, x.acct_seq, x.cost_type) for x in s.scalars(select(CoAcctScope)))
    r = _save(admin, [{**row, "_state": "U"}], [{**m, "_state": "U"} for m in sh["mat"]["rows"]])
    assert r.status_code == 200, r.text
    with db() as s:
        after = sorted((x.scope_kind, x.fs_row_seq, x.acct_seq, x.cost_type) for x in s.scalars(select(CoAcctScope)))
    assert before == after


def test_scope_rows_cannot_be_added_or_deleted(admin):
    (row,) = _q(admin)["scope"]["rows"]
    assert _save(admin, [{**row, "_state": "D"}]).status_code == 403
    assert _save(admin, [{**row, "_state": "A"}]).status_code == 403


def test_change_labor_item_and_validations(admin, db):  # 5.4 규칙: 항목 아래 매단 계정이 범위
    (row,) = _q(admin)["scope"]["rows"]
    opts = {o["label"]: o["value"] for o in row["cell_options"]}
    same = _save(admin, [{**row, "_state": "U", "exp_row": row["labor_row"]}])
    assert same.status_code == 422 and same.json()["errors"][0]["field"] == "exp_row"
    bad = _save(admin, [{**row, "_state": "U", "labor_row": "9999"}])
    assert bad.status_code == 422 and bad.json()["errors"][0]["field"] == "labor_row"
    ok = _save(admin, [{**row, "_state": "U", "labor_row": opts["Ⅰ.재료비"]}])
    assert ok.status_code == 200, ok.text
    assert _q(admin)["scope"]["rows"][0]["labor_row"] == opts["Ⅰ.재료비"]


def test_add_and_delete_material_account(admin, db):  # 5.4 시트 2: 재료비 계정 설정
    with db() as s:
        # 범위에 없는 계정: 집합계정이 아닌 비용 계정 가운데 재료비 범위가 아닌 것 하나
        in_scope = {x.acct_seq for x in s.scalars(select(CoAcctScope)) if x.acct_seq}
        cand = next(a for a in s.scalars(select(AcAccount).where(AcAccount.cost_type == code("3001", "판관", session=s))) if a.acct_seq not in in_scope)
        seq, name, ct = cand.acct_seq, cand.acct_name, code("3001", "제조", session=s)
    r = _save(admin, mat=[{"_state": "A", "acct_seq": seq, "cost_type": ct}])
    assert r.status_code == 200, r.text
    mats = {m["acct_nm"]: m for m in _q(admin)["mat"]["rows"]}
    assert name in mats
    with db() as s:  # 양식(제조원가명세서)의 재료비 항목 아래에도 매달린다
        cost_form = s.scalars(select(CoProfitStruct).where(CoProfitStruct.fs_kind == "제조원가명세서")).one().struct_seq
        row = s.scalars(select(CoProfitStructRow).where(CoProfitStructRow.struct_seq == cost_form, CoProfitStructRow.acct_seq == seq)).one()
        parent = s.scalars(select(CoProfitStructRow).where(CoProfitStructRow.struct_seq == row.struct_seq,
                                                           CoProfitStructRow.row_seq == row.parent_row_seq)).one()
        assert parent.item_name == "Ⅰ.재료비"
    dup = _save(admin, mat=[{"_state": "A", "acct_seq": seq, "cost_type": ct}])
    assert dup.status_code == 422 and dup.json()["errors"][0]["field"] == "acct_seq"
    r = _save(admin, mat=[{**mats[name], "_state": "D"}])
    assert r.status_code == 200, r.text
    assert name not in {m["acct_nm"] for m in _q(admin)["mat"]["rows"]}
    with db() as s:
        cost_form = s.scalars(select(CoProfitStruct).where(CoProfitStruct.fs_kind == "제조원가명세서")).one().struct_seq
        assert s.scalars(select(CoProfitStructRow).where(CoProfitStructRow.struct_seq == cost_form, CoProfitStructRow.acct_seq == seq)).first() is None


def test_cannot_add_labor_account_as_material(admin, db):  # 노무비 범위에 든 계정은 재료비로 못 넣는다
    seq = _acct(db, "(제)급여")
    r = _save(admin, mat=[{"_state": "A", "acct_seq": seq, "cost_type": None}])
    assert r.status_code == 422  # 비용구분 필수
    with db() as s:
        ct = code("3001", "제조", session=s)
    r = _save(admin, mat=[{"_state": "A", "acct_seq": seq, "cost_type": ct}])
    assert r.status_code == 422 and "노무비" in r.json()["errors"][0]["message"]


def test_cannot_remove_registered_material_account(admin, db):  # 원가계정으로 등록된 계정은 범위에서 뺄 수 없다
    mats = {m["acct_nm"]: m for m in _q(admin)["mat"]["rows"]}
    with db() as s:
        assert s.scalars(select(CoCostAcct).where(CoCostAcct.acct_seq == mats["원재료비"]["acct_seq"])).first() is not None
    r = _save(admin, mat=[{**mats["원재료비"], "_state": "D"}])
    assert r.status_code == 409 and "원가계정" in r.json()["message"]


def test_permissions(make_user, login_as):
    make_user("co_acc3", ["회계"])
    c = login_as("co_acc3")
    assert c.get(f"{P}/def").json()["auth"]["can_rw"] is False
    assert _save(c).status_code == 403
