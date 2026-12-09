"""금융기관계좌등록 (ERP 05 5.11절)."""

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ac.models import AcAccount, AcBankAccount
from erp.modules.da.models import DaAccUnit

P = "/api/v1/ac/FrmWACBankAcct"


def _ids(db):
    with db() as s:
        unit = s.scalars(select(DaAccUnit).where(DaAccUnit.acc_unit_cd == "A01")).one().acc_unit_seq
        acct = {a.acct_code: a.acct_seq for a in s.scalars(select(AcAccount))}
    return unit, acct


def _rows(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": rows}})


def _new(unit, acct, **kw):
    return {"_state": "A", "acc_unit_seq": unit, "bank_name": "시험은행", "branch_name": "본점", "account_no": "110-123-456789",
            "acct_seq": acct["10300"], "deposit_kind": code("3012", "보통예금"), "io_use": code("3013", "공용"), "use_yn": True, **kw}


def test_definition(acc):  # 5.11 시트 열
    d = acc.get(f"{P}/def").json()["def"]
    names = [c["name"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert names == ["acc_unit_seq", "bank_name", "branch_name", "account_no", "deposit_kind", "acct_seq", "io_use", "is_default_in", "use_yn"]
    assert [f["name"] for f in d["cond"]] == ["acc_unit_seq", "include_unused"]


def test_add_update_delete_and_help_fill(acc, db):
    unit, a = _ids(db)
    r = _save(acc, [_new(unit, a, is_default_in=True)])
    assert r.status_code == 200, r.text
    row = next(x for x in _rows(acc, acc_unit_seq=unit) if x["bank_name"] == "시험은행")
    assert row["account_no"] == "110-123-456789" and row["acct_cd"] == "10300" and row["acct_nm"] == "보통예금"
    assert row["acc_unit_cd"] == "A01" and row["io_use_nm"] == "공용" and row["is_default_in"]
    assert _save(acc, [{**row, "_state": "U", "branch_name": "강남지점"}]).status_code == 200
    assert next(x for x in _rows(acc) if x["bank_name"] == "시험은행")["branch_name"] == "강남지점"
    assert _save(acc, [{**row, "_state": "D"}]).status_code == 200
    assert all(x["bank_name"] != "시험은행" for x in _rows(acc))


def test_account_no_masked_for_read_only(acc, make_user, login_as, db):  # 8절 계좌번호 전체 보기는 읽고쓰기 권한자만
    unit, a = _ids(db)
    assert _save(acc, [_new(unit, a)]).status_code == 200
    assert next(x for x in _rows(acc) if x["bank_name"] == "시험은행")["account_no"] == "110-123-456789"
    make_user("cost4", ["원가"])
    c = login_as("cost4")
    d = c.get(f"{P}/def").json()
    assert d["auth"]["can_read"] and not d["auth"]["can_rw"]
    masked = next(x for x in _rows(c) if x["bank_name"] == "시험은행")["account_no"]
    assert masked == "**********6789" and masked.endswith("6789")
    assert _save(c, [_new(unit, a, account_no="999")]).status_code == 403


def test_rules(acc, db):  # 중복 계좌·기본입금계좌 하나·연결계정 검사
    unit, a = _ids(db)
    assert _save(acc, [_new(unit, a, is_default_in=True)]).status_code == 200
    r = _save(acc, [_new(unit, a)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "account_no"
    r = _save(acc, [_new(unit, a, account_no="222-2", is_default_in=True)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "is_default_in"
    assert _save(acc, [_new(unit, a, account_no="222-2", is_default_in=False)]).status_code == 200
    # 기본입금계좌를 옮기려면 한 번에 끄고 켠다
    rows = {x["account_no"]: x for x in _rows(acc)}
    r = _save(acc, [{**rows["110-123-456789"], "_state": "U", "is_default_in": False}, {**rows["222-2"], "_state": "U", "is_default_in": True}])
    assert r.status_code == 200, r.text
    assert [x["account_no"] for x in _rows(acc) if x["is_default_in"]] == ["222-2"]
    # 연결계정과목: 기표불가(집합계정)·사용 중지 계정은 쓸 수 없다
    r = _save(acc, [_new(unit, a, account_no="333-3", acct_seq=a["59100"])])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "acct_seq"
    # 필수 항목
    r = _save(acc, [_new(unit, a, account_no=None)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "account_no"


def test_unused_hidden_by_default(acc, db):
    unit, a = _ids(db)
    assert _save(acc, [_new(unit, a, use_yn=False)]).status_code == 200
    assert all(x["bank_name"] != "시험은행" for x in _rows(acc))
    assert any(x["bank_name"] == "시험은행" for x in _rows(acc, include_unused=True))
