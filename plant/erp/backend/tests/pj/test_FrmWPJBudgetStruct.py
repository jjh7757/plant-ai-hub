"""프로젝트예산구조(구조&대상설정) (ERP 02 5.1절 S11, 3.5절)."""

import pytest
from sqlalchemy import select

from erp.modules.ac.models import AcAccount
from erp.modules.co.models import CoCostAcct
from erp.modules.pj.models import PjBudgetAcct, PjBudgetStruct

P = "/api/v1/pj/FrmWPJBudgetStruct"


def _q(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _tree(c):
    return _q(c)["tree"]["rows"]


def _under(c, subject):
    """예산과목 아래 원가계정 이름(순서대로)."""
    rows, out, on = _tree(c), [], False
    for r in rows:
        if r["level"] == 3 and on:
            out.append(r["acct_name"])
        else:
            on = r["level"] == 2 and r["acct_name"] == subject
    return out


def _row(c, name):
    return next(r for r in _tree(c) if r["acct_name"] == name)


def _cand(c, name, **cond):
    return next(r for r in _q(c, all_items=True, **cond)["cand"]["rows"] if r["acct_name"] == name)


def _act(c, action, rows, **params):
    return c.post(f"{P}/actions/{action}", json={"rows": rows, "params": params})


@pytest.fixture()
def subj(db):
    with db() as s:
        return {a.acct_name: a.budget_acct_seq for a in s.scalars(select(PjBudgetAcct))}


def test_def(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["layout"]["left"] == ["tree"] and [s["id"] for s in d["sheets"]] == ["tree", "cand"]
    assert [a["id"] for a in d["actions"]] == ["add", "remove", "up", "down"] and d["buttons"] == ["query"]
    assert [c["label"] for c in d["cond"]] == ["재무제표항목", "계정대분류", "비용구분", "항목 전체"]


def test_tree_shape_from_seed(admin):  # 3.5절: 1레벨 > 2레벨 > 3레벨(원가계정과목)
    rows = _tree(admin)
    kinds = [r["item_kind"] for r in rows]
    assert kinds.count("예산분류") == 4 and kinds.count("예산과목") == 10 and kinds.count("원가계정과목") == 15
    assert [r["level"] for r in rows[:4]] == [1, 2, 3, 3]  # 재료비 > 직접재료비 > 원재료비·부재료비
    assert [r["acct_name"] for r in rows[:2]] == ["재료비", "직접재료비"]
    assert _under(admin, "직접재료비") == ["원재료비", "부재료비"]
    assert _under(admin, "직접노무비") == ["(제)급여", "(제)상여금", "(제)잡급"]
    leaf = _row(admin, "원재료비")
    assert leaf["item_kind"] == "원가계정과목" and leaf["struct_seq"] and leaf["account_code"]


def test_candidates_filter_and_placed(admin):
    only_free = _q(admin)["cand"]["rows"]
    everything = _q(admin, all_items=True)["cand"]["rows"]
    assert len(everything) >= 15 and all(r["item_kind"] == "원가계정과목" for r in everything)
    assert not any(r["placed_nm"] for r in only_free) and len(only_free) < len(everything)  # 이미 매단 계정은 기본 조회에서 빠진다
    assert next(r for r in everything if r["acct_name"] == "원재료비")["placed_nm"] == "직접재료비"
    assert [r["acct_name"] for r in _q(admin, all_items=True, fs_item="급여")["cand"]["rows"]] == ["(제)급여", "(제)퇴직급여"]
    from plant_common.codes import code

    mfg = _q(admin, all_items=True, cost_type=code("3001", "제조"))["cand"]["rows"]
    assert mfg and all(r["cost_type_nm"] == "제조" for r in mfg)
    assert _q(admin, all_items=True, acct_class=code("3009", "자산"))["cand"]["rows"] == []  # 원가계정은 비용 계정이다


def test_remove_then_add_elsewhere_and_unique(admin, subj):
    leaf = _row(admin, "(제)전력비")
    assert _act(admin, "remove", [leaf]).status_code == 200
    assert "(제)전력비" not in _under(admin, "기타경비")
    cand = _cand(admin, "(제)전력비")
    assert cand["placed_nm"] is None
    r = _act(admin, "add", [cand], budget_acct_seq=subj["운반비"])
    assert r.status_code == 200, r.text
    assert _under(admin, "운반비") == ["(제)운반비", "(제)전력비"]  # 새 항목은 끝에 붙는다
    # 한 원가계정은 한 예산과목 아래에만 둔다
    r = _act(admin, "add", [cand], budget_acct_seq=subj["검사비"])
    assert r.status_code == 409 and "운반비" in r.json()["message"]
    assert _act(admin, "add", [cand], budget_acct_seq=subj["운반비"]).status_code == 409


def test_add_rules(admin, subj, db):
    _act(admin, "remove", [_row(admin, "(제)전력비")])
    free = _cand(admin, "(제)전력비")
    # 원가계정은 2레벨 아래에만
    r = _act(admin, "add", [free], budget_acct_seq=subj["재료비"])
    assert r.status_code == 422 and "2레벨" in r.json()["message"]
    # 미사용 예산과목에는 넣을 수 없다
    with db() as s:
        s.get(PjBudgetAcct, subj["외주용역비"]).is_unused = True
        s.commit()
    assert _act(admin, "add", [free], budget_acct_seq=subj["외주용역비"]).status_code == 409
    # 원가계정이 아닌 계정은 넣을 수 없다
    with db() as s:
        cost_ids = {x for (x,) in s.execute(select(CoCostAcct.acct_seq))}
        other = s.scalars(select(AcAccount).where(AcAccount.acct_seq.not_in(cost_ids))).first()
    r = _act(admin, "add", [{"account_seq": other.acct_seq}], budget_acct_seq=subj["운반비"])
    assert r.status_code == 422 and "원가계정" in r.json()["message"]
    # 행을 안 골랐거나 트리 행을 골랐을 때
    assert _act(admin, "add", [], budget_acct_seq=subj["운반비"]).status_code == 422
    assert _act(admin, "add", [_row(admin, "원재료비")], budget_acct_seq=subj["운반비"]).status_code == 422
    assert _act(admin, "add", [free]).status_code == 422  # 예산과목 필수


def test_remove_only_cost_accounts(admin):
    r = _act(admin, "remove", [_row(admin, "직접재료비")])
    assert r.status_code == 422 and "프로젝트예산과목등록" in r.json()["message"]
    assert _act(admin, "remove", []).status_code == 422


def test_reorder(admin):
    assert _under(admin, "직접노무비") == ["(제)급여", "(제)상여금", "(제)잡급"]
    assert _act(admin, "up", [_row(admin, "(제)잡급")]).status_code == 200
    assert _under(admin, "직접노무비") == ["(제)급여", "(제)잡급", "(제)상여금"]
    assert _act(admin, "down", [_row(admin, "(제)급여")]).status_code == 200
    assert _under(admin, "직접노무비") == ["(제)잡급", "(제)급여", "(제)상여금"]
    # 맨 위·맨 아래는 더 옮기지 못한다(오류가 아니다)
    r = _act(admin, "up", [_row(admin, "(제)잡급")])
    assert r.status_code == 200 and "올릴 수 없" in r.json()["message"]
    r = _act(admin, "down", [_row(admin, "(제)상여금")])
    assert r.status_code == 200 and "내릴 수 없" in r.json()["message"]
    # 둘을 함께 고르면 한 칸씩 같이 움직인다
    assert _act(admin, "up", [_row(admin, "(제)급여"), _row(admin, "(제)상여금")]).status_code == 200
    assert _under(admin, "직접노무비") == ["(제)급여", "(제)상여금", "(제)잡급"]
    assert _act(admin, "up", [_row(admin, "직접노무비")]).status_code == 422  # 트리의 3레벨만


def test_reorder_with_equal_sort_numbers(admin, db, subj):
    with db() as s:
        for st in s.scalars(select(PjBudgetStruct).where(PjBudgetStruct.budget_acct_seq == subj["직접노무비"])):
            st.sort_no = 5
        s.commit()
    assert _act(admin, "up", [_row(admin, "(제)잡급")]).status_code == 200
    with db() as s:
        v = sorted(st.sort_no for st in s.scalars(select(PjBudgetStruct).where(PjBudgetStruct.budget_acct_seq == subj["직접노무비"])))
    assert v == [1, 2, 3]


def test_save_not_supported_and_permissions(admin, make_user, login_as):
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {}}).status_code == 403  # 저장 버튼이 없다
    make_user("pjcost2", ["원가"])  # 8.1절 원가: 읽고쓰기(예산구조)
    make_user("pjbuy2", ["구매/수입"])
    cost = login_as("pjcost2")
    assert cost.get(f"{P}/def").json()["auth"]["can_rw"]
    leaf = _row(cost, "(제)전력비")
    assert _act(cost, "up", [leaf]).status_code == 200
    reader = login_as("pjbuy2")
    assert reader.get(f"{P}/def").json()["auth"]["can_read"]
    assert _act(reader, "remove", [_row(reader, "(제)전력비")]).status_code == 403
    assert [a["id"] for a in reader.get(f"{P}/def").json()["def"]["actions"]] == []
