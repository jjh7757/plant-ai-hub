"""프로젝트예산과목등록 (ERP 02 5.1절 S10, 3.5절)."""

import pytest
from sqlalchemy import select

from erp.modules.pj.models import PjBom, PjBudget, PjBudgetAcct, PjBudgetRow

from .masterkit import ctx_system, make_project

P = "/api/v1/pj/FrmWPJBudgetAcct"


def _q(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return r.json()


def _rows(c):
    return _q(c)["sheets"]["acct"]["rows"]


def _by_name(c, name):
    return next(r for r in _rows(c) if r["acct_name"] == name)


def _save(c, *rows):
    return c.post(f"{P}/save", json={"head": {"fs_group": "프로젝트예산구조"}, "sheets": {"acct": list(rows)}})


def test_def_and_head(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["head"]["fields"][0]["label"] == "재무제표항목그룹" and d["head"]["fields"][0]["readonly"]
    assert [c["name"] for c in d["sheets"][0]["columns"] if c["required"]] == ["acct_name"]
    assert {c["name"] for c in d["sheets"][0]["columns"] if c["readonly"]} >= {"acct_level"}
    assert _q(admin)["head"] == {"fs_group": "프로젝트예산구조"}


def test_query_tree_order(admin):  # 3.5절 견본: 4개 분류와 10개 예산과목이 분류 아래에 이어진다
    rows = _rows(admin)
    names = [r["acct_name"] for r in rows]
    i = names.index("재료비")
    assert names[i:i + 3] == ["재료비", "직접재료비", "간접재료비"]
    top = _by_name(admin, "재료비")
    assert top["acct_level"] == 1 and top["parent_seq"] is None and top["progress_sales_yn"] is False
    sub = _by_name(admin, "직접재료비")
    assert sub["acct_level"] == 2 and sub["parent_nm"] == "재료비" and sub["progress_sales_yn"] is True


def test_add_class_then_subject_levels(admin):
    assert _save(admin, {"_state": "A", "acct_name": "T-시험분류", "progress_sales_yn": True}).status_code == 200
    top = _by_name(admin, "T-시험분류")
    assert top["acct_level"] == 1 and top["progress_sales_yn"] is False and top["sort_no"] is not None  # 1레벨은 진행률매출 끈다
    r = _save(admin, {"_state": "A", "acct_name": "T-시험과목", "parent_seq": top["budget_acct_seq"], "progress_sales_yn": True})
    assert r.status_code == 200, r.text
    sub = _by_name(admin, "T-시험과목")
    assert sub["acct_level"] == 2 and sub["progress_sales_yn"] is True and sub["parent_nm"] == "T-시험분류"
    rows = _rows(admin)
    names = [x["acct_name"] for x in rows]
    assert names.index("T-시험과목") == names.index("T-시험분류") + 1
    # 레벨은 둘까지: 2레벨 과목을 상위항목으로 쓸 수 없다
    r = _save(admin, {"_state": "A", "acct_name": "T-셋째", "parent_seq": sub["budget_acct_seq"]})
    assert r.status_code == 422 and any(e["field"] == "parent_seq" and e["block"] == "acct" for e in r.json()["errors"])
    # 하위 과목이 있는 분류는 다른 분류 아래로 둘 수 없다
    other = _by_name(admin, "재료비")
    r = _save(admin, {**top, "_state": "U", "parent_seq": other["budget_acct_seq"]})
    assert r.status_code == 422 and any(e["field"] == "parent_seq" for e in r.json()["errors"])
    # 과목을 다른 분류로 옮기면 레벨 2는 그대로
    assert _save(admin, {**sub, "_state": "U", "parent_seq": other["budget_acct_seq"]}).status_code == 200
    assert _by_name(admin, "T-시험과목")["parent_nm"] == "재료비"


def test_name_required_and_unique_under_parent(admin):
    r = _save(admin, {"_state": "A", "acct_name": ""})
    assert r.status_code == 422
    top = _by_name(admin, "노무비")
    r = _save(admin, {"_state": "A", "acct_name": "직접노무비", "parent_seq": top["budget_acct_seq"]})
    assert r.status_code == 422 and any(e["field"] == "acct_name" for e in r.json()["errors"])
    # 같은 이름이라도 위치가 다르면 둘 수 있다(최상위)
    assert _save(admin, {"_state": "A", "acct_name": "직접노무비"}).status_code == 200


def test_update_flags_and_unused(admin):
    sub = _by_name(admin, "운반비")
    assert _save(admin, {**sub, "_state": "U", "progress_sales_yn": False, "is_unused": True}).status_code == 200
    got = _by_name(admin, "운반비")
    assert got["progress_sales_yn"] is False and got["is_unused"] is True
    # 미사용은 코드도움에서 빠진다
    rows = admin.get("/api/v1/sy/codehelp/pj_budget_subject").json()["rows"]
    assert "운반비" not in {r["pj_budget_subject_nm"] for r in rows} and "직접재료비" in {r["pj_budget_subject_nm"] for r in rows}
    assert all(r["pj_budget_class_nm"] != "직접재료비" for r in admin.get("/api/v1/sy/codehelp/pj_budget_class").json()["rows"])
    assert "재료비" in {r["pj_budget_class_nm"] for r in admin.get("/api/v1/sy/codehelp/pj_budget_class").json()["rows"]}


# ---- S10 규칙: 쓰인 과목은 지울 수 없고 미사용만 할 수 있다
def test_delete_unused_ok_children_and_used_refused(admin, db):
    _save(admin, {"_state": "A", "acct_name": "T-삭제분류"})
    top = _by_name(admin, "T-삭제분류")
    _save(admin, {"_state": "A", "acct_name": "T-삭제과목", "parent_seq": top["budget_acct_seq"]})
    sub = _by_name(admin, "T-삭제과목")
    r = _save(admin, {**top, "_state": "D"})
    assert r.status_code == 409 and "T-삭제분류" in r.json()["message"]  # 하위 과목이 있다
    # 실행예산에 쓰인 과목
    with ctx_system(), db() as s:
        p = make_project(s, "T-BA-1")
        b = PjBudget(pjt_seq=p.pjt_seq, rev=0, budget_no="T-BA-0001")
        s.add(b)
        s.flush()
        s.add(PjBudgetRow(budget_seq=b.budget_seq, serl=1, budget_acct_seq=sub["budget_acct_seq"], req_amt=100))
        s.commit()
    r = _save(admin, {**sub, "_state": "D"})
    assert r.status_code == 409 and "실행예산" in r.json()["message"] and "미사용" in r.json()["message"]
    assert _save(admin, {**sub, "_state": "U", "is_unused": True}).status_code == 200  # 미사용만 할 수 있다
    # 쓰인 과목은 상위항목(레벨)도 바꿀 수 없다
    other = _by_name(admin, "재료비")
    r = _save(admin, {**_by_name(admin, "T-삭제과목"), "_state": "U", "parent_seq": other["budget_acct_seq"]})
    assert r.status_code == 422 and any(e["field"] == "parent_seq" for e in r.json()["errors"])
    # 쓰인 곳이 없으면 지운다
    _save(admin, {"_state": "A", "acct_name": "T-쓰이지않음", "parent_seq": top["budget_acct_seq"]})
    assert _save(admin, {**_by_name(admin, "T-쓰이지않음"), "_state": "D"}).status_code == 200
    assert "T-쓰이지않음" not in [r["acct_name"] for r in _rows(admin)]


def test_delete_refused_when_in_structure_or_bom(admin, db):
    r = _save(admin, {**_by_name(admin, "직접재료비"), "_state": "D"})  # seed의 예산구조(원가계정)가 매달려 있다
    assert r.status_code == 409 and "예산구조" in r.json()["message"]
    _save(admin, {"_state": "A", "acct_name": "T-재료자원분류"})
    top = _by_name(admin, "T-재료자원분류")
    _save(admin, {"_state": "A", "acct_name": "T-재료자원과목", "parent_seq": top["budget_acct_seq"]})
    sub = _by_name(admin, "T-재료자원과목")
    with ctx_system(), db() as s:
        p = make_project(s, "T-BA-2")
        s.add(PjBom(pjt_seq=p.pjt_seq, serl=1, bom_level="1", budget_acct_seq=sub["budget_acct_seq"]))
        s.commit()
    r = _save(admin, {**sub, "_state": "D"})
    assert r.status_code == 409 and "재료자원" in r.json()["message"]
    with db() as s:
        assert s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.budget_acct_seq == sub["budget_acct_seq"])).one()


def test_permissions(make_user, login_as):
    make_user("pjcost1", ["원가"])  # 8.1절: 원가는 예산과목·예산구조만 읽고쓰기
    make_user("pjbuy1", ["구매/수입"])
    assert login_as("pjcost1").get(f"{P}/def").json()["auth"]["can_rw"]
    c = login_as("pjbuy1")
    assert c.get(f"{P}/def").json()["auth"]["can_read"] and not c.get(f"{P}/def").json()["auth"]["can_rw"]
    assert _save(c, {"_state": "A", "acct_name": "T-권한"}).status_code == 403
