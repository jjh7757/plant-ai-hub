"""프로젝트조회 (ERP 02 S17)와 프로젝트차수조회 (S16)."""

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.pj.models import PjAuth

from .projectkit import (
    CONFIRM, LIST, P, REV, confirm, create_project, head_values, make_confirmed_project, ok, open_doc, save,
)


def _q(c, cond):
    return c.post(f"{LIST}/query", json={"cond": cond}).json()["sheets"]["sheet1"]


def test_def_and_menu(admin):
    d = admin.get(f"{LIST}/def").json()["def"]
    assert d["name"] == "프로젝트조회" and d["sheets"][0]["dblclick_jump"] == "to_project"
    assert {j["id"] for j in d["jumps"]} == {"to_project", "to_org", "to_budget", "to_wbs", "to_bom"}
    assert {"biz_unit_seq", "plan_from", "write_date_from", "type_seq", "pjt_name", "pjt_no", "sales_basis_cd", "status_cd", "cust_seq",
            "resp_dept_seq", "resp_emp_seq", "pm_emp_seq"} <= {f["name"] for f in d["cond"]}
    assert {f["name"] for f in d["cond_more"]} == {"dom_exp_cd", "related_pjt_seq", "sec_grade"}
    cols = [c["name"] for c in d["sheets"][0]["columns"]]
    assert cols[:4] == ["pjt_seq", "rev", "is_confirmed", "status_cd"] and "unit_count" in cols and "item_seq" in cols
    menu = admin.get("/api/v1/sy/menu").json()

    def walk(n):
        yield n
        for c in n.get("children", []):
            yield from walk(c)

    nodes = [x for n in menu["menu"] for x in walk(n) if x.get("program_id") in ("FrmWPJProjectList", "FrmWPJProjectDone", "FrmWPJProject")]
    assert len(nodes) >= 3 and all(n.get("implemented", True) for n in nodes)


def test_conditions_total_and_jump(admin, db):
    a = make_confirmed_project(admin, db, units=2, price="1000", write_date="2026-11-02")
    b = create_project(admin, db, units=1, price="500", write_date="2026-12-05")
    rows = _q(admin, {"pjt_name": "T프로젝트"})
    mine = {r["pjt_no"]: r for r in rows["rows"]}
    assert {a.pjt_no, b.pjt_no} <= set(mine)
    assert mine[a.pjt_no]["status_cd_nm"] == "확정" and mine[a.pjt_no]["is_confirmed"] is True and mine[a.pjt_no]["unit_count"] == 2
    assert mine[b.pjt_no]["status_cd_nm"] == "작성" and mine[a.pjt_no]["item_nm"] == a.pjt_name and mine[a.pjt_no]["item_no"] == a.pjt_no
    assert rows["total"]["pjt_amt"] and int(rows["total"]["pjt_amt"]) >= 1500
    only = _q(admin, {"pjt_no": a.pjt_no})
    assert [r["pjt_no"] for r in only["rows"]] == [a.pjt_no] and only["total"]["pjt_amt"] == "1000"
    assert [r["pjt_no"] for r in _q(admin, {"pjt_no": "HRS-%-001", "write_date_from": "2026-11-01", "write_date_to": "2026-11-30"})["rows"]
            if r["pjt_no"] == a.pjt_no] == [a.pjt_no]  # 번호의 % 와일드카드, 작성일 기간
    assert a.pjt_no not in [r["pjt_no"] for r in _q(admin, {"write_date_from": "2026-12-01"})["rows"]]
    st = code("7003", "작성")
    assert [r["pjt_no"] for r in _q(admin, {"pjt_name": "T프로젝트", "status_cd": st})["rows"] if r["pjt_no"] in (a.pjt_no, b.pjt_no)] == [b.pjt_no]
    # 계획기간은 조회 기간과 겹치는 프로젝트
    assert a.pjt_no in [r["pjt_no"] for r in _q(admin, {"plan_from": "2027-12-01", "plan_to": "2028-03-01"})["rows"]]
    assert a.pjt_no not in [r["pjt_no"] for r in _q(admin, {"plan_from": "2028-01-01"})["rows"]]
    j = ok(admin.post(f"{LIST}/jump/to_project", json={"rows": [mine[a.pjt_no]]}))
    assert j["program_id"] == "FrmWPJProject" and j["key"] == {"pjt_seq": a.pjt_seq, "rev": "00"}
    j = ok(admin.post(f"{LIST}/jump/to_wbs", json={"rows": [mine[a.pjt_no]]}))
    assert j["cond"] == {"pjt_seq": a.pjt_seq}


def test_only_permitted_projects_are_listed(admin, db, make_user, login_as):  # 02 8.3
    a = make_confirmed_project(admin, db, units=1)
    make_user("pjlist", ["영업/수출"])
    c = login_as("pjlist")
    assert a.pjt_no not in [r["pjt_no"] for r in _q(c, {})["rows"]]
    with db() as s:
        from erp.modules.sy.models import SyUser

        u = s.scalars(select(SyUser).where(SyUser.user_id == "pjlist")).one()
        s.add(PjAuth(pjt_seq=a.pjt_seq, emp_seq=u.emp_seq, grant_kind="수동"))
    assert a.pjt_no in [r["pjt_no"] for r in _q(c, {})["rows"]]


# ---------------------------------------------------------------- S16 프로젝트차수조회
def test_rev_popup_lists_revisions_and_compares(admin, db):
    info = make_confirmed_project(admin, db, units=1, price="2000")
    doc = open_doc(admin, info.pjt_seq)
    c0 = doc["sheets"]["contract"]["rows"][0]
    h = doc["head"]
    ok(admin.post(f"{P}/actions/new_rev", json={"key": {"pjt_seq": h["pjt_seq"], "rev": h["rev"]}, "head": h | {"plan_to": "2028-06-30"},
                                               "sheets": {"contract": [c0 | {"_state": "U", "price": "2500"}]},
                                               "params": {"rev_reason": "납기 연장"}}))  # [차수등록]
    d = admin.get(f"{REV}/def").json()["def"]
    assert d["name"] == "프로젝트차수조회" and d["sheets"][0]["select_query"] is True
    q = ok(admin.post(f"{REV}/query", json={"cond": {"pjt_no": info.pjt_no}}))
    revs = q["sheets"]["rev"]["rows"]
    assert [r["rev"] for r in revs] == ["00", "01"] and revs[1]["rev_reason"] == "납기 연장" and revs[1]["plan_to"] == "2028-06-30"
    assert revs[0]["rev_date"] and revs[1]["rev_by_nm"] and revs[1]["pjt_amt"] == "2500" and revs[0]["pjt_amt"] == "2000"
    assert q["sheets"]["contract"]["rows"][0]["price"] == "2500"  # 처음에는 현재 차수의 탭
    low = ok(admin.post(f"{REV}/query", json={"cond": {"pjt_no": info.pjt_no}, "key": {"pjt_seq": info.pjt_seq, "rev": "00"}, "from": "rev"}))
    assert set(low["sheets"]) == {"contract", "bill", "deliv"} and low["sheets"]["contract"]["rows"][0]["price"] == "2000"
    r = ok(admin.post(f"{REV}/actions/compare", json={"rows": [{"pjt_seq": info.pjt_seq, "rev": "01"}, {"pjt_seq": info.pjt_seq, "rev": "00"}]}))
    diff = {(x["area"], x["field"]) for x in r["result"]["diff"]}
    assert ("head", "plan_to") in diff and ("contract", "price") in diff and ("head", "pjt_name") not in diff
    assert r["result"]["rev_a"] == "00"
    assert admin.post(f"{REV}/actions/compare", json={"rows": [{"pjt_seq": info.pjt_seq, "rev": "00"}]}).status_code == 422
    # S15 [차수조회] Jump는 프로젝트번호로 이 화면을 연다
    j = ok(admin.post(f"{P}/jump/to_rev", json={"rows": [doc["head"]]}))
    assert j["program_id"] == "FrmWPJProjectRev" and j["cond"] == {"pjt_no": info.pjt_no}


def test_rev_popup_needs_permission(admin, db, make_user, login_as):
    info = make_confirmed_project(admin, db, units=1)
    make_user("pjrevx", ["영업/수출"])
    r = login_as("pjrevx").post(f"{REV}/query", json={"cond": {"pjt_no": info.pjt_no}})
    assert r.status_code == 403
    assert admin.post(f"{REV}/query", json={"cond": {"pjt_no": "없는번호"}}).status_code == 404
    _ = (CONFIRM, confirm, head_values)
