"""프로젝트구매납기정보등록 (ERP 03 5.10절, 7.7절)."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from erp.modules.pj.models import PjAuth
from erp.modules.pu.models import PuPoDueHist, PuPoRow
from erp.modules.sy.models import SyUser

from .pu_helpers import biz_unit, ctx, cust, item, make_po, pj_unit, project, unit_ea

P = "/api/v1/pu/FrmWPUPjtDue"
TODAY = clock.today()


def d(n: int) -> str:
    return (TODAY + timedelta(days=n)).isoformat()


@pytest.fixture()
def env(db):
    with ctx(), db() as s:
        p = project(s)
        u1 = pj_unit(s, p.pjt_seq, 1)
        it = item(s, "고압 튜브")
        e = {"pjt": p.pjt_seq, "pjt_no": p.pjt_no, "u1": u1.unit_seq, "item": it.item_seq, "unit": unit_ea(s).unit_seq,
             "bu": biz_unit(s).biz_unit_seq, "c1": cust(s, 0).cust_seq, "c2": cust(s, 1).cust_seq}

        def mk(n, **kw):
            base = dict(pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=it.item_seq, unit_code=e["unit"], cust_seq=e["c1"], qty="100",
                        due=TODAY + timedelta(days=30), po_date=TODAY)
            base.update(kw)
            e[f"p{n}"] = make_po(s, no=f"PUPODT{n:04d}", **base)

        mk(1)
        mk(2, due=TODAY - timedelta(days=4), cust_seq=e["c2"])
        mk(3, stopped=True)
        return e


def q(c, env, **cond):
    r = c.post(f"{P}/query", json={"cond": {"biz_unit_seq": env["bu"], "po_no": "PUPODT", **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def rowof(c, env, n):
    return [r for r in q(c, env)["list"]["rows"] if r["po_no"] == f"PUPODT{n:04d}"][0]


def save(c, row, **inputs):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"list": [{**row, "_state": "U", **inputs}]}})


def hist(db, key):
    with ctx(), db() as s:
        return list(s.scalars(select(PuPoDueHist).where(PuPoDueHist.po_seq == key[0], PuPoDueHist.po_serl == key[1]).order_by(PuPoDueHist.chg_no)))


def test_definition_matches_design(admin):  # 5.10 조회조건, 위·아래 시트 항목, 버튼
    df = admin.get(f"{P}/def").json()["def"]
    assert [f["label"] for f in df["cond"]] == [
        "사업단위", "발주일(부터)", "발주일(까지)", "납품예정일(부터)", "납품예정일(까지)", "구매거래처", "발주번호", "발주담당자", "프로젝트", "호기", "지연만"]
    top, low = df["sheets"]
    assert [c["label"] for c in top["columns"] if not c.get("hidden")] == [
        "발주번호", "발주일", "구매거래처", "프로젝트번호", "호기품명", "품명", "품번", "발주수량", "미납수량", "최초납품예정일", "현재납품예정일",
        "변경납품예정일", "변경사유", "협력사회신일", "지연사유", "지연일수", "변경횟수"]
    assert top["select_query"] is True
    assert [c["label"] for c in low["columns"] if not c.get("hidden")] == [
        "변경순번", "변경전 납품예정일", "변경후 납품예정일", "변경사유", "협력사회신일", "지연사유", "입력자", "입력일시"]
    assert low["editable"] is False
    assert df["buttons"] == ["query", "save"] and [a["id"] for a in df["actions"]] == ["history"]
    assert {c["name"] for c in top["columns"] if c.get("readonly")} >= {"orig_due_date", "due_date", "delay_days", "chg_count"}


def test_query_and_filters(admin, env):  # 5.10 위 시트, 지연일수(7.7), 지연만
    rows = q(admin, env)["list"]["rows"]
    assert [r["po_no"] for r in rows] == ["PUPODT0001", "PUPODT0002", "PUPODT0003"]
    r2 = rows[1]
    assert r2["delay_days"] == 4 and r2["undelv_qty"] == "100" and r2["orig_due_date"] == r2["due_date"] == d(-4) and r2["chg_count"] == 0
    assert r2["pjt_cd"] == env["pjt_no"] and r2["cust_nm"] and r2["item_no"].startswith("TPU-") and r2["is_locked"] is False
    assert rows[2]["is_locked"] is True and rows[2]["delay_days"] == 0  # 중단
    assert [r["po_no"] for r in q(admin, env, late_only=True)["list"]["rows"]] == ["PUPODT0002"]
    assert [r["po_no"] for r in q(admin, env, cust_seq=env["c2"])["list"]["rows"]] == ["PUPODT0002"]
    assert [r["po_no"] for r in q(admin, env, due_from=d(-10), due_to=d(0))["list"]["rows"]] == ["PUPODT0002"]
    assert len(q(admin, env, po_date_from=d(-1), po_date_to=d(1), pjt_seq=env["pjt"], unit_seq=env["u1"])["list"]["rows"]) == 3
    assert q(admin, env, po_date_from=d(1))["list"]["rows"] == []


def test_due_change_updates_row_and_leaves_history(admin, env, db):  # 5.10 변경납품예정일 저장 → due_date 변경, 이력 한 줄, 최초 값 불변
    row = rowof(admin, env, 1)
    r = save(admin, row, new_due_date=d(45), chg_reason=code("5009", "협력사 생산 지연"), vendor_reply_date=d(-1), delay_reason="소재 입고 늦음")
    assert r.status_code == 200, r.text
    with ctx(), db() as s:
        x = s.get(PuPoRow, env["p1"])
        assert x.due_date == TODAY + timedelta(days=45) and x.orig_due_date == TODAY + timedelta(days=30) and x.delay_reason == "소재 입고 늦음"
    h = hist(db, env["p1"])
    assert len(h) == 1 and h[0].before_due_date == TODAY + timedelta(days=30) and h[0].after_due_date == TODAY + timedelta(days=45)
    assert h[0].chg_reason == code("5009", "협력사 생산 지연") and h[0].vendor_reply_date == TODAY - timedelta(days=1)
    assert h[0].delay_reason == "소재 입고 늦음" and h[0].entry_screen == "납기정보등록" and h[0].chg_no == 1 and h[0].created_by is not None
    again = rowof(admin, env, 1)
    assert again["due_date"] == d(45) and again["orig_due_date"] == d(30) and again["chg_count"] == 1
    # 아래 시트: 위 시트 행을 고르면 그 행의 이력만 온다(select_query)
    low = admin.post(f"{P}/query", json={"cond": {"biz_unit_seq": env["bu"]}, "key": {"po_seq": env["p1"][0], "serl": 1}, "from": "list"}).json()
    assert low.get("head") is None and list(low["sheets"]) == ["hist"]
    hr = low["sheets"]["hist"]["rows"]
    assert len(hr) == 1 and hr[0]["chg_no"] == 1 and hr[0]["before_due_date"] == d(30) and hr[0]["after_due_date"] == d(45)
    assert hr[0]["chg_reason_nm"] == "협력사 생산 지연" and hr[0]["created_by_nm"]
    # 두 번째 변경은 변경순번 2
    assert save(admin, again, new_due_date=d(60), chg_reason=code("5009", "사양 변경")).status_code == 200
    assert [x.chg_no for x in hist(db, env["p1"])] == [1, 2]


def test_reason_only_keeps_due_and_records_line(admin, env, db):  # 5.10 지연사유만 넣으면 납품예정일은 그대로, 이력에 사유만
    row = rowof(admin, env, 2)
    assert save(admin, row, delay_reason="협력사 설비 고장").status_code == 200
    h = hist(db, env["p2"])
    assert len(h) == 1 and h[0].before_due_date == h[0].after_due_date == TODAY - timedelta(days=4)
    assert h[0].delay_reason == "협력사 설비 고장" and h[0].chg_reason == code("5009", "기타")
    with ctx(), db() as s:
        x = s.get(PuPoRow, env["p2"])
        assert x.due_date == TODAY - timedelta(days=4) and x.delay_reason == "협력사 설비 고장"
    assert rowof(admin, env, 2)["chg_count"] == 0  # 납기를 바꾼 횟수에는 세지 않는다
    # 같은 사유를 다시 보내면(화면에 적힌 값 그대로) 새로 넣은 것이 아니다
    again = rowof(admin, env, 2)
    assert again["delay_reason"] == "협력사 설비 고장"
    assert save(admin, again).status_code == 200 and len(hist(db, env["p2"])) == 1
    # 변경사유를 골라 사유만 남길 수도 있다
    assert save(admin, again, delay_reason="두 번째 사유", chg_reason=code("5009", "원소재 입고 지연")).status_code == 200
    assert hist(db, env["p2"])[1].chg_reason == code("5009", "원소재 입고 지연")


def test_due_change_needs_reason(admin, env, db):  # 5.10 납기를 바꾸면 변경사유가 있어야 한다
    r = save(admin, rowof(admin, env, 1), new_due_date=d(50))
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert (e["block"], e["row"], e["field"]) == ("list", 0, "chg_reason")
    assert hist(db, env["p1"]) == []
    with ctx(), db() as s:
        assert s.get(PuPoRow, env["p1"]).due_date == TODAY + timedelta(days=30)  # 실패하면 되돌아간다


def test_completed_or_stopped_rows_cannot_change(admin, env, db):  # 5.10 완료·중단된 발주 행은 바꿀 수 없다
    r = save(admin, rowof(admin, env, 3), delay_reason="x")
    assert r.status_code == 422 and "완료·중단" in r.json()["errors"][0]["message"]
    with ctx(), db() as s:
        x = s.get(PuPoRow, env["p1"])
        x.delv_qty, x.delv_progress = Decimal(100), code("5006", "완료")
    r = save(admin, rowof(admin, env, 1), new_due_date=d(50), chg_reason=code("5009", "기타"))
    assert r.status_code == 422 and "완료·중단" in r.json()["errors"][0]["message"]
    assert hist(db, env["p3"]) == [] and hist(db, env["p1"]) == []


def test_history_is_immutable_and_rows_fixed(admin, env, db):  # 5.10 이력은 지우거나 고칠 수 없다. 행을 더하거나 지울 수 없다
    row = rowof(admin, env, 1)
    assert save(admin, row, new_due_date=d(40), chg_reason=code("5009", "기타")).status_code == 200
    hr = admin.post(f"{P}/query", json={"cond": {"biz_unit_seq": env["bu"]}, "key": {"po_seq": env["p1"][0], "serl": 1}}).json()["sheets"]["hist"]["rows"]
    # 아래 시트(editable=False)의 행은 공용 틀이 422로 거절한다. 이력은 바뀌지 않는다
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"hist": [{**hr[0], "_state": "D"}, {**hr[0], "_state": "U", "after_due_date": d(99)}]}})
    assert r.status_code == 422
    h = hist(db, env["p1"])
    assert len(h) == 1 and h[0].after_due_date == TODAY + timedelta(days=40)
    for st in ("A", "D"):
        r = admin.post(f"{P}/save", json={"head": None, "sheets": {"list": [{**row, "_state": st}]}})
        assert r.status_code == 422


def test_history_action(admin, env):  # 5.10 [이력조회]
    row = rowof(admin, env, 1)
    save(admin, row, new_due_date=d(40), chg_reason=code("5009", "기타"))
    r = admin.post(f"{P}/actions/history", json={"rows": [row]})
    assert r.status_code == 200, r.text
    assert len(r.json()["result"]["rows"]) == 1 and r.json()["result"]["rows"][0]["chg_no"] == 1


def test_optimistic_lock(admin, env):  # 2.2
    row = rowof(admin, env, 1)
    r = save(admin, {**row, "updated_at": "2000-01-01T00:00:00"}, new_due_date=d(40), chg_reason=code("5009", "기타"))
    assert r.status_code == 409


def test_project_data_permission(make_user, login_as, admin, env, db):  # 8.1 프로젝트 데이터 권한, 읽기 권한
    make_user("pu_due_b", ["구매/수입"])
    b = login_as("pu_due_b")
    assert b.get(f"{P}/def").json()["auth"]["can_rw"] is True and q(b, env)["list"]["rows"] == []  # 프로젝트권한 없음
    row = rowof(admin, env, 1)
    assert save(b, row, delay_reason="x").status_code == 403
    assert b.post(f"{P}/query", json={"cond": {"biz_unit_seq": env["bu"]}, "key": {"po_seq": env["p1"][0], "serl": 1}}).status_code == 403
    with ctx(), db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "pu_due_b")).one()
        s.add(PjAuth(pjt_seq=env["pjt"], emp_seq=u.emp_seq))
    assert len(q(b, env)["list"]["rows"]) == 3
    assert save(b, row, delay_reason="x").status_code == 200
    make_user("pu_due_r", ["프로젝트"])  # 읽기만
    assert save(login_as("pu_due_r"), row, delay_reason="y").status_code == 403
