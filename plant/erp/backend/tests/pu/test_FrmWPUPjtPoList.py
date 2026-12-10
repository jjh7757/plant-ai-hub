"""프로젝트구매발주품목조회 (ERP 03 5.9절, 7.1·7.2·7.7절)."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from erp.modules.pj.models import PjAuth
from erp.modules.pu.models import PuDelv, PuDelvRow, PuPoRow
from erp.modules.sy.models import SyUser

from .pu_helpers import biz_unit, ctx, cust, dept, emp, item, make_po, pj_unit, project, unit_ea, wh

P = "/api/v1/pu/FrmWPUPjtPoList"
TODAY = clock.today()


@pytest.fixture()
def env(db):
    with ctx(), db() as s:
        p = project(s)
        u1 = pj_unit(s, p.pjt_seq, 1)
        it = item(s, "고압 튜브")
        e = {"pjt": p.pjt_seq, "pjt_no": p.pjt_no, "pjt_name": p.pjt_name, "u1": u1.unit_seq, "item": it.item_seq, "unit": unit_ea(s).unit_seq,
             "bu": biz_unit(s).biz_unit_seq, "c1": cust(s, 0).cust_seq, "c2": cust(s, 1).cust_seq}

        def mk(n, **kw):
            base = dict(pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=it.item_seq, unit_code=e["unit"], cust_seq=e["c1"], qty="100",
                        due=TODAY + timedelta(days=30), po_date=TODAY)
            base.update(kw)
            e[f"p{n}"] = make_po(s, no=f"PUPOLT{n:04d}", **base)

        mk(1)
        mk(2, qty="50", due=TODAY - timedelta(days=5))  # 5일 지연(미납)
        mk(3, cust_seq=e["c2"], qty="10")
        mk(4, cur="USD")
        mk(5, qty="20", due=TODAY - timedelta(days=9))
        return e


def q(c, env, **cond):
    base = {"biz_unit_seq": env["bu"], "po_date_from": (TODAY - timedelta(days=1)).isoformat(), "po_date_to": (TODAY + timedelta(days=1)).isoformat(),
            "po_no": "PUPOLT"}
    r = c.post(f"{P}/query", json={"cond": {**base, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["list"]


def pick(rows, *ns):
    return [r for r in rows if r["po_no"] in [f"PUPOLT{n:04d}" for n in ns]]


def test_definition_matches_design(admin):  # 5.9 조회조건·시트 항목, 버튼, Jump
    d = admin.get(f"{P}/def").json()["def"]
    assert [f["label"] for f in d["cond"]] == [
        "사업단위", "발주일(부터)", "발주일(까지)", "발주번호", "발주부서", "발주담당자", "구매거래처", "품목자산분류", "품명", "납품진행상태",
        "입고진행상태", "프로젝트명", "프로젝트번호", "호기", "지연만"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "중단", "발주일", "발주번호", "프로젝트", "프로젝트번호", "호기품명", "구매거래처", "발주품번", "발주품명", "규격", "발주수량", "납품수량",
        "미납수량", "발주단가", "발주금액", "납품예정일", "지연일수", "납품진행상태"]
    assert d["buttons"] == ["query", "save"] and d["sheets"][0]["total_row"] is True
    assert [j["target"] for j in d["jumps"]] == ["FrmWPUPjtDelv"]
    assert {f["name"]: f.get("default") for f in d["cond"]}["delv_progress"] == "미완료"


def test_query_rows_total_and_delay(admin, env):  # 5.9 첫 행 합계, 미납수량, 지연일수(7.7)
    out = q(admin, env)
    assert [r["po_no"] for r in out["rows"]] == [f"PUPOLT{n:04d}" for n in range(1, 6)]
    r1, r2 = out["rows"][0], out["rows"][1]
    assert r1["po_qty"] == "100" and r1["delv_qty"] == "0" and r1["undelv_qty"] == "100" and r1["amt"] == "100000"
    assert r1["pjt_cd"] == env["pjt_no"] and r1["pjt_nm"] == env["pjt_name"] and r1["cust_nm"] and r1["delv_progress_nm"] == "미완료"
    assert r1["item_no"].startswith("TPU-") and r1["spec"] == "규격X" and r1["delay_days"] == 0 and r1["is_late"] is False
    assert r2["delay_days"] == 5 and r2["is_late"] is True  # 납품예정일이 지난 미완료 행
    assert out["total"]["po_qty"] == "280" and out["total"]["undelv_qty"] == "280"


def test_delay_basis_is_last_delivery_when_fully_delivered(admin, env, db):  # 7.7 다 납품됐으면 기준일은 마지막 납품일
    with ctx(), db() as s:
        r = s.get(PuPoRow, env["p5"])
        r.delv_qty, r.delv_progress = Decimal(20), code("5006", "완료")
        dv = PuDelv(delv_no="PUDelvLT01", doc_kind="PJT", delv_date=TODAY - timedelta(days=6), dept_seq=dept(s).dept_seq, emp_seq=emp(s).emp_seq,
                    biz_unit_seq=env["bu"], cust_seq=env["c1"], in_out_kind=code("5003", "내수"), cur_code="KRW", ex_rate=Decimal(1))
        s.add(dv)
        s.flush()
        s.add(PuDelvRow(delv_seq=dv.delv_seq, serl=1, item_seq=env["item"], unit_code=env["unit"], delv_qty=Decimal(20), wh_seq=wh(s).wh_seq,
                        insp_kind=code("6030", "무검사"), in_progress=code("5007", "미입고"), from_kind="PUPO", from_seq=env["p5"][0],
                        from_serl=1))
    row = pick(q(admin, env, delv_progress="완료")["rows"], 5)[0]
    assert row["delay_days"] == 3 and row["is_late"] is False  # 납품예정일 9일 전, 납품은 6일 전 → 3일 늦었다. 이미 완료라 색은 없다


def test_filters(admin, env, db):  # 5.9 조회조건
    assert [r["po_no"] for r in q(admin, env, cust_seq=env["c2"])["rows"]] == ["PUPOLT0003"]
    assert len(q(admin, env, pjt_no=env["pjt_no"])["rows"]) == 5 and q(admin, env, pjt_no="NOPE")["rows"] == []
    assert len(q(admin, env, pjt_name=env["pjt_name"])["rows"]) == 5
    assert len(q(admin, env, item_name="고압")["rows"]) == 5 and q(admin, env, item_name="없는품명")["rows"] == []
    assert len(q(admin, env, unit_seq=env["u1"])["rows"]) == 5
    assert q(admin, env, po_date_from=(TODAY + timedelta(days=2)).isoformat(), po_date_to=(TODAY + timedelta(days=3)).isoformat())["rows"] == []
    assert [r["po_no"] for r in q(admin, env, late_only=True)["rows"]] == ["PUPOLT0002", "PUPOLT0005"]
    with ctx(), db() as s:
        s.get(PuPoRow, env["p1"]).delv_progress = code("5006", "완료")
        s.get(PuPoRow, env["p2"]).is_stopped = True
        s.get(PuPoRow, env["p3"]).in_progress = code("5006", "완료")
    assert [x["po_no"] for x in q(admin, env, delv_progress="완료")["rows"]] == ["PUPOLT0001"]
    assert [x["po_no"] for x in q(admin, env, delv_progress="중단")["rows"]] == ["PUPOLT0002"]
    assert len(q(admin, env, delv_progress="미완료")["rows"]) == 3 and len(q(admin, env, delv_progress="전체")["rows"]) == 5
    assert [x["po_no"] for x in q(admin, env, delv_progress="전체", in_progress="완료")["rows"]] == ["PUPOLT0003"]
    assert q(admin, env, late_only=True)["rows"][0]["po_no"] == "PUPOLT0005"  # 중단한 행은 지연이 아니다


def test_stop_check_save(admin, env, db):  # 5.9 저장(중단 체크 저장)
    row = pick(q(admin, env)["rows"], 2)[0]
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"list": [{**row, "_state": "U", "is_stopped": True}]}})
    assert r.status_code == 200, r.text
    with ctx(), db() as s:
        x = s.get(PuPoRow, env["p2"])
        assert x.is_stopped and x.stopped_at and x.stopped_by is not None
    stopped = pick(q(admin, env, delv_progress="중단")["rows"], 2)[0]
    assert stopped["is_stopped"] is True and stopped["delay_days"] == 0
    r = admin.post(f"{P}/jump/to_delv", json={"rows": [stopped]})  # 중단한 행은 납품으로 넘길 수 없다
    assert r.status_code == 409 and "중단" in r.json()["message"]
    back = admin.post(f"{P}/save", json={"head": None, "sheets": {"list": [{**stopped, "_state": "U", "is_stopped": False}]}})
    assert back.status_code == 200
    with ctx(), db() as s:
        x = s.get(PuPoRow, env["p2"])
        assert not x.is_stopped and x.stopped_at is None
    with ctx(), db() as s:
        s.get(PuPoRow, env["p1"]).delv_qty = Decimal(100)
    done = pick(q(admin, env)["rows"], 1)[0]
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"list": [{**done, "_state": "U", "is_stopped": True}]}})
    assert r.status_code == 422 and "납품이 끝난" in r.json()["errors"][0]["message"]
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {"list": [{**done, "_state": "D"}]}}).status_code == 422


def test_jump_to_delv_same_vendor_and_open_qty(admin, env, db):  # 5.9 미납수량이 있는 미완료 행만, 같은 구매거래처 행끼리만
    rows = q(admin, env)["rows"]
    r = admin.post(f"{P}/jump/to_delv", json={"rows": pick(rows, 1, 2)})
    assert r.status_code == 200, r.text
    assert r.json()["program_id"] == "FrmWPUPjtDelv"
    init = r.json()["init"]
    assert [x["delv_qty"] for x in init["sheets"]["items"]] == ["100", "50"]
    assert init["head"]["cust_seq"] == env["c1"] and init["head"]["cur_code"] == "KRW" and init["head"]["krw_amt_sum"] == 150000
    assert all(x["from_kind"] == "PUPO" for x in init["sheets"]["items"]) and init["sheets"]["items"][0]["po_no"] == "PUPOLT0001"
    r = admin.post(f"{P}/jump/to_delv", json={"rows": pick(rows, 1, 3)})  # 거래처가 다르다
    assert r.status_code == 409 and "같은 구매거래처" in r.json()["message"]
    r = admin.post(f"{P}/jump/to_delv", json={"rows": pick(rows, 1, 4)})  # 같은 거래처라도 통화가 다르면 한 납품 머리에 담을 수 없다
    assert r.status_code == 409
    with ctx(), db() as s:
        s.get(PuPoRow, env["p1"]).delv_qty = Decimal(100)
        s.get(PuPoRow, env["p1"]).delv_progress = code("5006", "완료")
    r = admin.post(f"{P}/jump/to_delv", json={"rows": pick(rows, 1)})
    assert r.status_code == 409 and "미납수량" in r.json()["message"]
    assert admin.post(f"{P}/jump/to_delv", json={"rows": []}).status_code == 404
    with ctx(), db() as s:  # 일부만 납품된 행은 남은 수량만 넘어간다
        x = s.get(PuPoRow, env["p5"])
        x.delv_qty = Decimal(5)
    r = admin.post(f"{P}/jump/to_delv", json={"rows": pick(q(admin, env)["rows"], 5)})
    assert r.json()["init"]["sheets"]["items"][0]["delv_qty"] == "15"


def test_project_data_permission(make_user, login_as, admin, env, db):  # 8.1 프로젝트 데이터 권한
    make_user("pu_pol_pm", ["프로젝트"])
    c = login_as("pu_pol_pm")
    assert q(c, env)["rows"] == []
    with ctx(), db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "pu_pol_pm")).one()
        s.add(PjAuth(pjt_seq=env["pjt"], emp_seq=u.emp_seq))
    assert len(q(c, env)["rows"]) == 5
    row = q(c, env)["rows"][0]
    assert c.post(f"{P}/save", json={"head": None, "sheets": {"list": [{**row, "_state": "U", "is_stopped": True}]}}).status_code == 403  # 읽기만
    make_user("pu_pol_b", ["구매/수입"])
    b = login_as("pu_pol_b")
    assert b.get(f"{P}/def").json()["auth"]["can_rw"] is True and q(b, env)["rows"] == []
    assert b.post(f"{P}/save", json={"head": None, "sheets": {"list": [{**row, "_state": "U", "is_stopped": True}]}}).status_code == 403
