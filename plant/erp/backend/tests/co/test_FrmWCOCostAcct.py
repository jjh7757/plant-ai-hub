"""원가계정등록 (ERP 06 5.5절, 3.4절)."""

from sqlalchemy import select

from erp.modules.ac.models import AcAccount
from erp.modules.co.models import CoCostAcct
from erp.modules.pj.models import PjBudgetStruct

P = "/api/v1/co/FrmWCOCostAcct"


def _q(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    sh = r.json()["sheets"]
    return sh["registered"]["rows"], sh["unregistered"]["rows"]


def _act(c, action, sheet, rows):
    return c.post(f"{P}/actions/{action}", json={"sheets": {sheet: [{**r, "sel": True, "_state": "U"} for r in rows]}})


def _free_account(db):
    """02 예산구조에서 뺀 원가계정(취소할 수 있는 것). seed는 모든 원가계정을 예산구조에 매달아 둔다."""
    with db() as s:
        st = s.scalars(select(PjBudgetStruct).order_by(PjBudgetStruct.struct_seq.desc())).first()
        ca = s.scalars(select(CoCostAcct).where(CoCostAcct.acct_seq == st.account_seq)).one()
        out = (ca.cost_acct_seq, ca.acct_seq, ca.cost_acct_name)
        s.delete(st)
        return out


def test_def(admin):  # 5.5 버튼·조회조건·시트 항목
    d = admin.get(f"{P}/def").json()["def"]
    assert [a["label"] for a in d["actions"]] == ["등록된 원가계정 취소", "변경된 원가계정과목 명칭반영", "회계 계정 원가계정으로 등록"]
    assert [c["label"] for c in d["cond"]] == ["원가계정과목", "명칭이 변경된 원가계정과목만 조회"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "선택", "원가계정과목", "원가계정과목(변경)", "생성일", "계정과목", "비용구분", "원가요소", "외주가공비"]
    assert [c["label"] for c in d["sheets"][1]["columns"]] == ["선택", "원가계정과목", "계정과목", "비용구분", "관리항목값", "원가요소"]


def test_seed_is_all_registered(admin):  # 3.4 seed: 범위의 계정은 모두 원가계정으로 등록돼 있고 미등록은 비어 있다
    reg, unreg = _q(admin)
    names = {r["cost_acct_name"]: r for r in reg}
    assert unreg == []
    assert names["(제)급여(제조)"]["cost_elem_nm"] == "노무비" and names["원재료비(제조)"]["cost_elem_nm"] == "재료비"
    assert names["(제)전력비(제조)"]["cost_elem_nm"] == "경비" and not names["(제)급여(제조)"]["new_name"]
    assert _q(admin, cost_acct_name="급여")[0] and all("급여" in r["cost_acct_name"] for r in _q(admin, cost_acct_name="급여")[0])


def test_cancel_then_register_roundtrip(admin, db):  # 5.5 [등록된 원가계정 취소] → 미등록에 나오고 [회계 계정 원가계정으로 등록]으로 되돌린다
    seq, acct_seq, name = _free_account(db)
    reg, _ = _q(admin)
    row = next(r for r in reg if r["cost_acct_seq"] == seq)
    r = _act(admin, "cancel", "registered", [row])
    assert r.status_code == 200, r.text
    reg, unreg = _q(admin)
    assert all(x["cost_acct_seq"] != seq for x in reg)
    (u,) = [x for x in unreg if x["acct_seq"] == acct_seq]
    assert u["cost_acct_name"] == name and u["cost_elem_nm"] == row["cost_elem_nm"]
    r = _act(admin, "register", "unregistered", [u])
    assert r.status_code == 200, r.text
    reg, unreg = _q(admin)
    again = next(x for x in reg if x["acct_seq"] == acct_seq)
    assert again["cost_acct_name"] == name and again["cost_elem"] == row["cost_elem"] and unreg == []


def test_buttons_need_a_selection(admin):
    for a in ("cancel", "apply_name", "register"):
        r = admin.post(f"{P}/actions/{a}", json={"sheets": {}})
        assert r.status_code == 422, (a, r.text)


def test_cancel_blocked_when_used_in_budget_struct(admin, db):  # 02 예산구조에 매달린 원가계정은 취소 못 한다
    with db() as s:
        acct = s.scalars(select(PjBudgetStruct.account_seq)).first()
        seq = s.scalars(select(CoCostAcct.cost_acct_seq).where(CoCostAcct.acct_seq == acct)).first()
    row = next(r for r in _q(admin)[0] if r["cost_acct_seq"] == seq)
    r = _act(admin, "cancel", "registered", [row])
    assert r.status_code == 409 and "프로젝트예산구조" in r.json()["message"]


def test_name_change_flag_and_apply(admin, db):  # 5.5 명칭이 변경된 계정만 조회, [변경된 원가계정과목 명칭반영]
    _, acct_seq, name = _free_account(db)
    with db() as s:
        a = s.get(AcAccount, acct_seq)
        old = a.acct_name
        a.acct_name = old + "(개칭)"
    reg, _ = _q(admin)
    row = next(r for r in reg if r["acct_seq"] == acct_seq)
    assert row["new_name"].startswith(old + "(개칭)(") and row["cost_acct_name"] == name
    only = _q(admin, only_changed=True)[0]
    assert [r["acct_seq"] for r in only] == [acct_seq]
    r = _act(admin, "apply_name", "registered", [row])
    assert r.status_code == 200 and "1건" in r.json()["message"]
    row = next(r for r in _q(admin)[0] if r["acct_seq"] == acct_seq)
    assert row["cost_acct_name"] == row["cost_acct_name"] and "(개칭)" in row["cost_acct_name"] and not row["new_name"]
    with db() as s:
        assert s.scalars(select(CoCostAcct).where(CoCostAcct.acct_seq == acct_seq)).one().name_changed is False
    assert _q(admin, only_changed=True)[0] == []


def test_register_rejects_account_outside_scope(admin, db):  # 5.5 규칙: 범위에 든 계정만 등록한다
    with db() as s:
        out = s.scalars(select(AcAccount).where(AcAccount.cost_acct_kind.is_(None))).first().acct_seq
    r = _act(admin, "register", "unregistered", [{"acct_seq": out}])
    assert r.status_code == 409 and "범위" in r.json()["message"]


def test_permissions(make_user, login_as):
    make_user("co_acc4", ["회계"])
    c = login_as("co_acc4")
    d = c.get(f"{P}/def").json()
    assert d["auth"]["can_rw"] is False and d["def"]["actions"] == []
    assert c.post(f"{P}/actions/cancel", json={"sheets": {}}).status_code == 403
