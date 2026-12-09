"""코스트센터등록 (ERP 06 5.3절, 4.5절)."""

from datetime import datetime

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from erp.modules.co import services
from erp.modules.co.models import CoCcCost, CoClose, CoCloseRun, CoCostCenter
from erp.modules.da.models import DaBizUnit, DaDept
from erp.modules.hr.models import HrEmp

P = "/api/v1/co/FrmWCOCostCenter"


def _list(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return {x["cc_code"]: x for x in r.json()["sheets"]["sheet1"]["rows"]}


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": rows}})


def _manual_row(db, code_="", name="시험 코스트센터", **kw):
    with db() as s:
        bu = s.scalars(select(DaBizUnit).where(DaBizUnit.acc_unit_seq.is_not(None))).first().biz_unit_seq
        return {"_state": "A", "cc_code": code_, "cc_name": name, "cc_class": code("8001", "프로젝트공통", session=s),
                "cost_type": code("3001", "제조", session=s), "biz_unit_seq": bu, "use_yn": True, **kw}


def _dept_cc(db, dept_name):
    with db() as s:
        d = s.scalars(select(DaDept).where(DaDept.dept_name == dept_name)).one()
        return d.dept_seq, s.scalars(select(CoCostCenter).where(CoCostCenter.src_dept_seq == d.dept_seq)).one().cc_code


def test_def_and_columns(admin):  # 5.3 조회조건·시트 항목
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["cond"]] == ["코스트센터", "코스트센터분류", "코스트센터유형", "비용구분", "책임자", "등록일(부터)", "등록일(까지)"]
    cols = [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert cols == ["코스트센터코드", "코스트센터명", "코스트센터분류", "책임자", "책임부서", "비용구분", "비고", "사업단위", "회계단위",
                    "코스트센터유형", "원천", "사용여부"]


def test_seed_listing_and_resave_unchanged(admin, db):  # 3.3 시연 코스트센터를 그대로 다시 저장해도 같다
    rows = _list(admin)
    wc = [r for r in rows.values() if r["cc_kind_nm"] == "WorkCenter"]
    assert wc and all(r["src_nm"].startswith("WorkCenter ") for r in wc)
    dept = next(r for r in rows.values() if r["cc_kind_nm"] == "부서")
    assert dept["src_nm"].startswith("부서 ") and dept["biz_unit_nm"]
    before = {r["cc_seq"]: (r["cc_name"], r["cc_class"], r["cost_type"], r["resp_emp_seq"], r["use_yn"]) for r in rows.values()}
    r = _save(admin, [{**v, "_state": "U"} for v in rows.values()])
    assert r.status_code == 200, r.text
    after = {x["cc_seq"]: (x["cc_name"], x["cc_class"], x["cost_type"], x["resp_emp_seq"], x["use_yn"]) for x in _list(admin).values()}
    assert before == after


def test_filters(admin, db):
    rows = _list(admin, cc_kind=code("8002", "WorkCenter"))
    assert rows and {r["cc_kind_nm"] for r in rows.values()} == {"WorkCenter"}
    rows = _list(admin, cc_class=code("8001", "판매직접"))
    assert rows and {r["cc_class_nm"] for r in rows.values()} == {"판매직접"}
    assert len(_list(admin, cc_text="영업")) >= 1
    assert _list(admin, reg_from="2999-01-01") == {}


def test_manual_add_and_edit(admin, db):  # 5.3 수기입력 유형은 모든 칸을 고친다
    r = _save(admin, [_manual_row(db, name="수기 센터 A", remark="비고1"), _manual_row(db, name="수기 센터 B")])
    assert r.status_code == 200, r.text
    rows = _list(admin)
    mine = [x for x in rows.values() if x["cc_name"].startswith("수기 센터")]
    assert len(mine) == 2 and {x["cc_kind_nm"] for x in mine} == {"수기입력"} and len({x["cc_code"] for x in mine}) == 2
    assert all(x["cc_code"].startswith("CC") and x["acc_unit_seq"] and x["src_nm"] is None for x in mine)
    a = next(x for x in mine if x["cc_name"] == "수기 센터 A")
    r = _save(admin, [{**a, "_state": "U", "cc_name": "수기 센터 A2", "cc_class": code("8001", "일반관리"), "cost_type": code("3001", "판관")}])
    assert r.status_code == 200, r.text
    a2 = _list(admin)[a["cc_code"]]
    assert a2["cc_name"] == "수기 센터 A2" and a2["cc_class_nm"] == "일반관리" and a2["cost_type_nm"] == "판관"


def test_duplicate_code_and_required(admin, db):
    assert _save(admin, [_manual_row(db, "TCC01")]).status_code == 200
    r = _save(admin, [_manual_row(db, "TCC01")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "cc_code"
    r = _save(admin, [_manual_row(db, name=None)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "cc_name"


def test_source_rows_lock_name_and_origin(admin, db):  # 5.3 규칙 ①
    _seq, cd = _dept_cc(db, "제관팀")
    row = _list(admin)[cd]
    for f, v in (("cc_name", "다른 이름"), ("biz_unit_seq", row["biz_unit_seq"] + 1000), ("resp_dept_seq", None)):
        r = _save(admin, [{**row, "_state": "U", f: v}])
        assert r.status_code == 422 and r.json()["errors"][0]["field"] == f, (f, r.text)
    # 분류·비용구분·책임자·사용여부는 고친다
    with db() as s:
        emp = s.scalars(select(HrEmp)).first().emp_seq
    r = _save(admin, [{**row, "_state": "U", "cc_class": code("8001", "프로젝트간접"), "cost_type": code("3001", "제조"),
                       "resp_emp_seq": emp, "use_yn": False}])
    assert r.status_code == 200, r.text
    after = _list(admin)[cd]
    assert after["cc_class_nm"] == "프로젝트간접" and after["cost_type_nm"] == "제조" and after["resp_emp_seq"] == emp and after["use_yn"] is False
    assert after["cc_name"] == row["cc_name"]


def test_screen_values_survive_source_save(admin, db):  # 4.5 변경: 분류·비용구분은 원천 변경으로 덮지 않는다
    seq, cd = _dept_cc(db, "조립팀")
    row = _list(admin)[cd]
    assert _save(admin, [{**row, "_state": "U", "cc_class": code("8001", "프로젝트공통"), "cost_type": code("3001", "제조")}]).status_code == 200
    with db() as s:
        d = s.get(DaDept, seq)
        services.update_cost_center(s, "부서", seq, name="조립팀(개편)", resp_emp_seq=d.head_emp_seq, resp_dept_seq=seq,
                                    cc_class="일반관리", cost_type="판관")
    after = _list(admin)[cd]
    assert after["cc_name"] == "조립팀(개편)"  # 이름은 원천을 따른다
    assert after["cc_class_nm"] == "프로젝트공통" and after["cost_type_nm"] == "제조"  # 화면이 고친 값을 덮지 않는다


def test_delete_unused_manual(admin, db):  # 5.3 규칙 ②: 쓰이지 않았으면 지운다
    assert _save(admin, [_manual_row(db, "TCC10")]).status_code == 200
    row = _list(admin)["TCC10"]
    r = _save(admin, [{**row, "_state": "D"}])
    assert r.status_code == 200 and "지운 것 1건" in r.json()["message"]
    assert "TCC10" not in _list(admin)


def test_delete_used_becomes_inactive(admin, db):  # 5.3 규칙 ②: 쓰였으면 지우지 못하고 사용중지로
    assert _save(admin, [_manual_row(db, "TCC11")]).status_code == 200
    row = _list(admin)["TCC11"]
    with db() as s:
        run = CoCloseRun(acc_unit_seq=1, yyyymm="202611", close_kind=code("8004", "PJT", session=s), status=code("8005", "진행중", session=s))
        s.add(run)
        s.flush()
        s.add(CoCcCost(run_seq=run.run_seq, cc_seq=row["cc_seq"], cost_acct_seq=1, amt_kind=code("8006", "자체발생", session=s), amt=1000))
    r = _save(admin, [{**row, "_state": "D"}])
    assert r.status_code == 200 and "사용중지" in r.json()["message"]
    after = _list(admin)["TCC11"]
    assert after["use_yn"] is False


def test_cannot_delete_source_row(admin, db):  # 규칙 ①·②: 원천이 있는 코스트센터는 원천이 지운다
    _seq, cd = _dept_cc(db, "검사팀")
    row = _list(admin)[cd]
    r = _save(admin, [{**row, "_state": "D"}])
    assert r.status_code == 422 and "원천" in r.json()["errors"][0]["message"]
    assert cd in _list(admin)


def test_class_locked_in_closed_month(admin, db):  # 4.5 마감: 원가 마감된 달에 쓰인 코스트센터의 분류는 바꿀 수 없다
    assert _save(admin, [_manual_row(db, "TCC12")]).status_code == 200
    row = _list(admin)["TCC12"]
    with db() as s:
        kind = code("8004", "PJT", session=s)
        run = CoCloseRun(acc_unit_seq=1, yyyymm="202601", close_kind=kind, status=code("8005", "마감", session=s))
        s.add(run)
        s.flush()
        s.add(CoCcCost(run_seq=run.run_seq, cc_seq=row["cc_seq"], cost_acct_seq=1, amt_kind=code("8006", "자체발생", session=s), amt=1))
        s.add(CoClose(acc_unit_seq=1, yyyymm="202601", close_kind=kind, is_closed=True, closed_at=clock.now()))
    r = _save(admin, [{**row, "_state": "U", "cc_class": code("8001", "일반관리")}])
    assert r.status_code == 409 and "분류" in r.json()["message"]
    # 분류를 안 바꾸면 다른 칸은 고칠 수 있다
    assert _save(admin, [{**row, "_state": "U", "remark": "메모"}]).status_code == 200
    assert _list(admin)["TCC12"]["remark"] == "메모"


def test_stale_row_is_rejected(admin, db):
    assert _save(admin, [_manual_row(db, "TCC13")]).status_code == 200
    row = _list(admin)["TCC13"]
    r = _save(admin, [{**row, "_state": "U", "remark": "x", "updated_at": datetime(2000, 1, 1).isoformat()}])
    assert r.status_code == 409


def test_permissions(make_user, login_as, db):  # 8 권한: 회계는 읽기
    make_user("co_acc2", ["회계"])
    c = login_as("co_acc2")
    assert c.get(f"{P}/def").json()["auth"]["can_rw"] is False
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 200
    assert _save(c, [_manual_row(db)]).status_code == 403
