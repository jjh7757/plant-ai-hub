"""프로젝트구매납품품목조회 (ERP 03 5.12절)."""

from decimal import Decimal

import pytest

from .pu_helpers import biz_unit, ctx, cust, delv_head, delv_row, dept, emp, item, make_po, pj_unit, project, set_env, unit_ea, wh

P = "/api/v1/pu/FrmWPUPjtDelvList"
D = "/api/v1/pu/FrmWPUPjtDelv"
COND = {"delv_date_from": "2026-12-01", "delv_date_to": "2026-12-31"}


@pytest.fixture()
def env(db):
    with ctx(), db() as s:
        p = project(s)
        u1 = pj_unit(s, p.pjt_seq, 1)
        unit = unit_ea(s).unit_seq
        plain = item(s, "조회 일반 튜브")
        insp_it = item(s, "조회 검사 튜브", in_insp_yn=True)
        e = {"pjt": p.pjt_seq, "pjt_no": p.pjt_no, "u1": u1.unit_seq, "unit": unit, "dept": dept(s).dept_seq, "emp": emp(s).emp_seq,
             "bu": biz_unit(s).biz_unit_seq, "c1": cust(s, 0).cust_seq, "c2": cust(s, 1).cust_seq, "wh": wh(s).wh_seq,
             "plain": plain.item_seq, "insp_it": insp_it.item_seq}
        e["po_plain"] = make_po(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=plain.item_seq, unit_code=unit, cust_seq=e["c1"], qty="100")
        e["po_insp"] = make_po(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=insp_it.item_seq, unit_code=unit, cust_seq=e["c1"], qty="100")
        e["po_c2"] = make_po(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=plain.item_seq, unit_code=unit, cust_seq=e["c2"], qty="100")
        return e


def deliver(c, env, key, qty, **hkw):
    r = c.post(f"{D}/save", json={"head": delv_head(env, **hkw), "sheets": {"items": [delv_row(env, env[key], qty)]}})
    assert r.status_code == 200, r.text
    return r.json()["key"]["delv_seq"]


def query(c, env, **cond):
    r = c.post(f"{P}/query", json={"cond": {"biz_unit_seq": env["bu"], **COND, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["list"]


def test_definition_matches_design(admin):  # 5.12 조회조건·시트 항목, 버튼, Jump
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "프로젝트구매납품품목조회" and d["buttons"] == ["query"]
    assert [f["label"] for f in d["cond"]] == [
        "사업단위", "납품일(부터)", "납품일(까지)", "납품번호", "구매거래처", "납품부서", "납품담당자", "검사구분", "입고진행상태", "프로젝트", "프로젝트번호", "품명"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "납품일", "납품번호", "구매거래처", "프로젝트", "프로젝트번호", "호기품명", "품명", "품번", "규격", "납품수량", "입고수량", "미입고수량", "단가", "금액",
        "창고", "검사구분", "검사결과", "진행상태"]
    assert d["sheets"][0]["total_row"] is True
    assert [j["target"] for j in d["jumps"]] == ["FrmWPUPjtIn"]
    assert next(f for f in d["cond"] if f["name"] == "in_progress")["default"] == "미입고"


def test_query_total_filters_and_result_text(admin, env, db):  # 5.12 미입고 기본, 합계, 검사결과
    set_env(db, "PU_AUTO_IN_NOINSP", "0")
    d1 = deliver(admin, env, "po_plain", "40")
    d2 = deliver(admin, env, "po_insp", "60")
    res = query(admin, env, delv_no=None, pjt_no=env["pjt_no"])
    rows = {r["delv_seq"]: r for r in res["rows"]}
    assert set(rows) >= {d1, d2}
    a, b = rows[d1], rows[d2]
    assert (a["insp_kind_nm"], Decimal(a["uin_qty"]), a["insp_result"], a["in_progress_nm"]) == ("무검사", 40, None, "미입고")
    assert (b["insp_kind_nm"], b["insp_result"]) == ("미검사", "검사 전") and b["pjt_cd"] == env["pjt_no"] and b["wh_cd"]
    assert Decimal(res["total"]["delv_qty"]) == sum(Decimal(r["delv_qty"]) for r in res["rows"])
    only = query(admin, env, insp_kind="미검사", pjt_no=env["pjt_no"])["rows"]
    assert [r["delv_seq"] for r in only] == [d2]
    assert query(admin, env, in_progress="입고완료", pjt_no=env["pjt_no"])["rows"] == []
    assert [r["delv_seq"] for r in query(admin, env, cust_seq=env["c2"], pjt_no=env["pjt_no"])["rows"]] == []


def test_auto_in_rows_leave_unreceived_list_and_show_in_done(admin, env, db):  # 자동입고된 행은 입고완료로 나온다
    d1 = deliver(admin, env, "po_plain", "25")
    assert query(admin, env, pjt_no=env["pjt_no"])["rows"] == []
    done = query(admin, env, in_progress="입고완료", pjt_no=env["pjt_no"])["rows"]
    assert [(r["delv_seq"], Decimal(r["in_qty"]), Decimal(r["uin_qty"])) for r in done] == [(d1, 25, 0)]


def test_other_customer_and_period_filter(admin, env, db):  # 조회조건: 거래처·기간
    set_env(db, "PU_AUTO_IN_NOINSP", "0")
    d3 = deliver(admin, env, "po_c2", "10", cust_seq=env["c2"])
    assert [r["delv_seq"] for r in query(admin, env, cust_seq=env["c2"], pjt_no=env["pjt_no"])["rows"]] == [d3]
    assert query(admin, env, delv_date_from="2026-11-01", delv_date_to="2026-11-30", pjt_no=env["pjt_no"])["rows"] == []


def test_jump_to_in_rules(admin, env, db):  # 5.12 규칙: 입고 가능 행만, 같은 거래처끼리
    set_env(db, "PU_AUTO_IN_NOINSP", "0")
    d1 = deliver(admin, env, "po_plain", "40")
    d2 = deliver(admin, env, "po_insp", "60")
    d3 = deliver(admin, env, "po_c2", "10", cust_seq=env["c2"])
    j = admin.post(f"{P}/jump/to_in", json={"rows": [{"delv_seq": d1, "serl": 1}]})
    assert j.status_code == 200, j.text
    init = j.json()["init"]
    assert j.json()["program_id"] == "FrmWPUPjtIn" and Decimal(init["sheets"]["items"][0]["in_qty"]) == 40 and init["head"]["cust_seq"] == env["c1"]
    assert admin.post(f"{P}/jump/to_in", json={"rows": [{"delv_seq": d2, "serl": 1}]}).status_code == 409  # 미검사, 검사 전
    mixed = admin.post(f"{P}/jump/to_in", json={"rows": [{"delv_seq": d1, "serl": 1}, {"delv_seq": d3, "serl": 1}]})
    assert mixed.status_code == 409 and "구매거래처" in mixed.json()["message"]
    assert admin.post(f"{P}/jump/to_in", json={"rows": []}).status_code == 404


def test_hidden_project_rows_are_filtered(admin, env, db, make_user, login_as):  # 8.1 프로젝트 권한이 없으면 그 프로젝트의 행은 뺀다
    set_env(db, "PU_AUTO_IN_NOINSP", "0")
    deliver(admin, env, "po_plain", "10")
    make_user("viewer_dl", ["구매/수입"])
    c = login_as("viewer_dl")
    res = c.post(f"{P}/query", json={"cond": {"biz_unit_seq": env["bu"], **COND, "pjt_no": env["pjt_no"]}})
    assert res.status_code == 200
    assert res.json()["sheets"]["list"]["rows"] == []  # 사용자에게 프로젝트권한이 없다
