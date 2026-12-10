"""부서등록 (ERP 01 5.5절, 3.1절, 9.7절) — 왼쪽 부서 트리 + 오른쪽 부서 시트."""

from datetime import date

from sqlalchemy import select

from plant_common.errors import Conflict

from erp.modules.da.models import DaDept
from erp.modules.sy.org_services import COST_CENTER_HANDLERS, register_cost_center_handler

from tests.hr.orghelp import outbox_rows, seq_of_bu, seq_of_dept, seq_of_emp

P = "/api/v1/sy/FrmWSYDept"


def _q(admin, key=None, **cond):
    body = {"cond": cond}
    if key:
        body.update(key=key, **{"from": "tree"})
    return admin.post(f"{P}/query", json=body).json()


def _dept(admin, cd):
    return next(r for r in _q(admin, include_ended=True)["sheets"]["dept"]["rows"] if r["dept_cd"] == cd)


def _new(db, cd, name, up=None, bu="P1", **kw):
    return {"_state": "A", "dept_cd": cd, "dept_name": name, "biz_unit_seq": seq_of_bu(db, bu),
            "up_dept_seq": seq_of_dept(db, up) if up else None, "begin_date": "2020-01-04", "use_yn": True, **kw}


def _save(admin, rows):
    return admin.post(f"{P}/save", json={"head": None, "sheets": {"dept": rows}})


def _cc(calls):
    def fn(s, p):
        calls.append((p["action"], p["name"], p["source_kind"], p["dept_seq"]))
    return register_cost_center_handler(fn)


def test_def_tree_and_conditions(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["layout"]["left"] == ["tree"] and d["buttons"] == ["new", "query", "save"]  # 부서는 지우지 않는다
    assert [c["name"] for c in d["cond"]] == ["biz_unit_seq", "dept_name", "include_ended"]
    labels = [c["label"] for c in d["sheets"][1]["columns"] if not c.get("hidden")]
    assert labels == ["부서코드", "부서명", "부서약명", "사업단위", "상위부서", "사업자", "부서장", "시작일", "종료일", "순서", "사용여부"]
    q = _q(admin)
    tree = [r["node_nm"] for r in q["sheets"]["tree"]["rows"]]
    assert tree[0] == "본사·1공장" and "　경영지원본부" in tree and "　　재무팀" in tree  # 사업단위 > 상위부서 > 부서
    assert tree.index("서울사무소") > tree.index("　　NDE팀")
    assert len(q["sheets"]["dept"]["rows"]) == 21 and q["head"] is None


def test_select_tree_node_narrows_sheet(admin, db):
    key = {"node_key": f"D:{seq_of_dept(db, 'D600')}"}
    rows = _q(admin, key)["sheets"]["dept"]["rows"]
    assert [r["dept_cd"] for r in rows] == ["D600", "D610", "D620", "D630", "D640"]  # 그 부서와 하위 부서만
    rows = _q(admin, {"node_key": f"B:{seq_of_bu(db, 'S1')}"})["sheets"]["dept"]["rows"]
    assert [r["dept_cd"] for r in rows] == ["D200", "D210", "D220"]
    r = _dept(admin, "D120")
    assert r["head_emp_no"] == "090011" and r["head_emp_nm"] == "임수빈" and r["up_dept_cd"] == "D100"


def test_new_dept_defaults_sync_and_cost_center(admin, db):
    calls: list = []
    h = _cc(calls)
    try:
        r = _save(admin, [_new(db, "D800", "신규팀", "D100")])
        assert r.status_code == 200, r.text
    finally:
        COST_CENTER_HANDLERS.remove(h)
    row = _dept(admin, "D800")
    assert row["biz_reg_no"] == "9999900010"  # 사업자를 비우면 사업단위의 사업자
    assert calls == [("생성", "신규팀", "부서", row["dept_seq"])]  # 9.7: 처음 저장은 생성
    # 5.5 규칙: IF-GW-01·IF-PMS-01·IF-MES-01(P1은 생산)
    keys = {i: [o["key"] for o in outbox_rows(db, i)] for i in ("IF-GW-01", "IF-PMS-01", "IF-MES-01")}
    assert keys == {"IF-GW-01": ["depts:D800"], "IF-PMS-01": ["depts:D800"], "IF-MES-01": ["depts:D800"]}
    gw = outbox_rows(db, "IF-GW-01")[0]["payload"]["rows"][0]
    assert gw["up_dept_cd"] == "D100" and gw["biz_unit_cd"] == "P1" and gw["begin_date"] == "2020-01-04" and gw["use_yn"] is True
    pms = outbox_rows(db, "IF-PMS-01")[0]["payload"]
    assert pms["depts"][0]["dept_name"] == "신규팀" and "head_emp_no" not in pms["depts"][0]  # PMS 항목은 9.3절


def test_non_factory_dept_not_sent_to_mes(admin, db):
    assert _save(admin, [_new(db, "D230", "영업지원팀", "D200", "S1")]).status_code == 200
    assert [o["key"] for o in outbox_rows(db, "IF-GW-01")] == ["depts:D230"]
    assert outbox_rows(db, "IF-MES-01") == []  # 서울사무소는 생산 사업단위가 아니다(9.4절)


def test_cost_center_change_and_stop_actions(admin, db):
    _save(admin, [_new(db, "D800", "신규팀", "D100")])
    calls: list = []
    h = _cc(calls)
    try:
        r = _dept(admin, "D800")
        _save(admin, [{**r, "_state": "U", "dept_name": "이름 바꾼 팀"}])
        r = _dept(admin, "D800")
        _save(admin, [{**r, "_state": "U", "dept_short": "약칭만"}])  # 이름·부서장이 아니면 호출하지 않는다
        boss = seq_of_emp(db, "090011")
        _save(admin, [{**_dept(admin, "D800"), "_state": "U", "head_emp_seq": boss}])
        # 종료일 입력 = 사용중지
        assert _save(admin, [{**_dept(admin, "D800"), "_state": "U", "end_date": "2027-02-01"}]).status_code == 200
        # 사용여부 해제 = 사용중지
        _save(admin, [_new(db, "D810", "둘째 신규팀", "D100")])
        _save(admin, [{**_dept(admin, "D810"), "_state": "U", "use_yn": False}])
    finally:
        COST_CENTER_HANDLERS.remove(h)
    assert [(a, n) for a, n, *_ in calls] == [("변경", "이름 바꾼 팀"), ("변경", "이름 바꾼 팀"), ("사용중지", "이름 바꾼 팀"),
                                            ("생성", "둘째 신규팀"), ("사용중지", "둘째 신규팀")]


def test_cost_center_failure_rolls_back_dept(admin, db):
    def failing(s, p):
        raise Conflict("코스트센터를 만들 수 없습니다.")

    register_cost_center_handler(failing)
    try:
        r = _save(admin, [_new(db, "D800", "신규팀")])
    finally:
        COST_CENTER_HANDLERS.remove(failing)
    assert r.status_code == 409  # 06이 실패를 돌려주면 부서 저장도 되돌린다
    with db() as s:
        assert s.scalars(select(DaDept).where(DaDept.dept_cd == "D800")).first() is None
    assert outbox_rows(db, "IF-GW-01") == []


def test_code_unique_required_and_references(admin, db):
    r = _save(admin, [_new(db, "D100", "중복")])
    assert r.status_code == 422 and r.json()["errors"][0] == {
        "block": "dept", "row": 0, "field": "dept_cd", "message": "부서코드 D100가 이미 있습니다."}  # 7.6
    r = _save(admin, [{"_state": "A", "dept_cd": "D801"}])
    assert {e["field"] for e in r.json()["errors"]} == {"dept_name", "biz_unit_seq", "begin_date"}
    r = _save(admin, [_new(db, "D801", "잘못된 참조", up_dept_seq=99999, head_emp_seq=99999)])
    assert {e["field"] for e in r.json()["errors"]} == {"up_dept_seq", "head_emp_seq"}
    r = _save(admin, [_new(db, "D801", "기간 오류", end_date="2019-01-01")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "end_date"


def test_parent_cannot_form_a_cycle(admin, db):
    d600 = _dept(admin, "D600")
    r = _save(admin, [{**d600, "_state": "U", "up_dept_seq": seq_of_dept(db, "D630")}])  # 자기 하위 부서를 상위로
    assert r.status_code == 422 and r.json()["errors"][0] == {
        "block": "dept", "row": 0, "field": "up_dept_seq", "message": "상위부서가 순환합니다."}
    r = _save(admin, [{**d600, "_state": "U", "up_dept_seq": d600["dept_seq"]}])  # 자기 자신
    assert r.status_code == 422
    # 한 요청 안에서 둘을 맞바꾸는 순환도 막는다
    a, b = _dept(admin, "D610"), _dept(admin, "D620")
    r = _save(admin, [{**a, "_state": "U", "up_dept_seq": b["dept_seq"]}, {**b, "_state": "U", "up_dept_seq": a["dept_seq"]}])
    assert r.status_code == 422
    # 순환이 아니면 옮길 수 있다
    assert _save(admin, [{**_dept(admin, "D640"), "_state": "U", "up_dept_seq": seq_of_dept(db, "D610")}]).status_code == 200
    assert _dept(admin, "D640")["up_dept_cd"] == "D610"


def test_end_date_needs_no_active_employee_or_child(admin, db):
    # 5.5 규칙: 종료일을 넣으려면 재직 사원과 하위 부서가 없어야 한다
    r = _save(admin, [{**_dept(admin, "D310"), "_state": "U", "end_date": "2027-03-01"}])  # PM팀: 재직 사원 둘
    assert r.status_code == 422 and "재직 사원 2명" in r.json()["errors"][0]["message"]
    r = _save(admin, [{**_dept(admin, "D600"), "_state": "U", "end_date": "2027-03-01"}])  # 하위 부서 있음
    assert r.status_code == 422 and "하위 부서" in r.json()["errors"][0]["message"]
    # 빈 부서(하위·사원 없음)는 종료할 수 있고, 하위 부서와 함께 종료하는 것도 된다
    _save(admin, [_new(db, "D800", "임시본부", "D100"), _new(db, "D801", "임시팀", "D100")])
    assert _save(admin, [{**_dept(admin, "D800"), "_state": "U", "end_date": "2027-03-01"}]).status_code == 200
    d801 = _dept(admin, "D801")
    _save(admin, [_new(db, "D802", "임시하위", "D801")])
    both = [{**d801, "_state": "U", "end_date": "2027-03-01"}, {**_dept(admin, "D802"), "_state": "U", "end_date": "2027-03-01"}]
    assert _save(admin, both).status_code == 200
    # 종료 부서는 기본 조회에서 빠지고 ☐종료부서포함이면 나온다(종료일이 지난 경우)
    _save(admin, [{**_dept(admin, "D800"), "_state": "U", "end_date": "2026-01-01"}])
    assert "D800" not in [r["dept_cd"] for r in _q(admin)["sheets"]["dept"]["rows"]]
    assert "D800" in [r["dept_cd"] for r in _q(admin, include_ended=True)["sheets"]["dept"]["rows"]]
    _ = date


def test_dept_is_not_deleted(admin, db):
    _save(admin, [_new(db, "D800", "임시팀", "D100")])
    r = _save(admin, [{**_dept(admin, "D800"), "_state": "D"}])
    assert r.status_code == 422  # 부서는 지우지 않고 종료한다: 공용 틀이 row_delete=False 시트의 D 행을 먼저 거절한다
    assert admin.post(f"{P}/delete", json={"key": {"dept_seq": 1}}).status_code == 403


def test_permission(make_user, login_as, db):
    make_user("nobody", ["영업/수출"])
    assert login_as("nobody").get(f"{P}/def").status_code == 403
    make_user("acct", ["회계"])
    c = login_as("acct")
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 200
    assert c.post(f"{P}/save", json={"head": None, "sheets": {"dept": [_new(db, "D800", "x")]}}).status_code == 403
