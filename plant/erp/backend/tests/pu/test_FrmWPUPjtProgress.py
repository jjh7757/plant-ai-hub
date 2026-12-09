"""프로젝트자재구매진행조회 (ERP 03 5.8절, 7.1·7.7절). 줄을 만드는 `procurement_status_rows`(IF-PMS-08 자재 부분의 원천)도 여기서 시험한다."""

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from erp.modules.lg.models import LgStock
from erp.modules.pj.models import PjAuth, PjMatOut, PjMatOutReq, PjMatOutReqRow, PjMatOutRow
from erp.modules.pu import services as pu
from erp.modules.pu.models import PuApproRow, PuPoRow, PuReqRow
from erp.modules.sy.models import SyUser

from .pu_helpers import (
    biz_unit, bom, budget_acct, ctx, cust, dept, emp, item, make_appro, make_delv, make_in, make_po, make_request, pj_unit, project,
    unit_ea, wh,
)

P = "/api/v1/pu/FrmWPUPjtProgress"
TODAY = clock.today()


def pc(name):
    return code("7010", name)


@pytest.fixture()
def env(db):
    """프로젝트 하나, 호기 2개, 재료자원 4행:
    1(전용자재, 호기 u1 지정, 총 100): 요청 → 품의 → 발주(납기 지연) → 납품 40 → 입고 30까지 진행한 줄
    2(공용자재, 호기 없음, 총 100): 요청이 u1 30 · u2 20 · 호기 없이 10 → 줄 3개(+ 공통 줄의 필요수량은 나머지 50)
    3(사내제작): 구매여부가 꺼져 있어 줄이 없다
    4(전용자재, 호기 없음, 총 40): 요청 전"""
    with ctx(), db() as s:
        p = project(s)
        u1, u2 = pj_unit(s, p.pjt_seq, 1), pj_unit(s, p.pjt_seq, 2)
        unit, c1, c2 = unit_ea(s).unit_seq, cust(s, 0).cust_seq, cust(s, 1).cust_seq
        acct = budget_acct(s)
        it1, it2, it3, it4 = (item(s, f"진행자재{n}") for n in range(1, 5))
        e = {"pjt": p.pjt_seq, "pjt_no": p.pjt_no, "u1": u1.unit_seq, "u2": u2.unit_seq, "unit": unit, "c1": c1, "c2": c2,
             "bu": biz_unit(s).biz_unit_seq, "i1": it1.item_seq, "i2": it2.item_seq, "i3": it3.item_seq, "i4": it4.item_seq,
             "acct": acct.budget_acct_seq}
        bom(s, p.pjt_seq, it1.item_seq, serl=1, total="100", proc_cd=pc("전용자재"), unit_seq=u1.unit_seq)
        bom(s, p.pjt_seq, it2.item_seq, serl=2, total="100", proc_cd=pc("공용자재"))
        bom(s, p.pjt_seq, it3.item_seq, serl=3, total="5", proc_cd=pc("사내제작"))
        bom(s, p.pjt_seq, it4.item_seq, serl=4, total="40", proc_cd=pc("전용자재"), change_note="수량 30 → 40", check_yn=True)
        # 재료자원 1: 요청 100 → 품의 100 → 발주 100(납기 5일 전, 최초 10일 전) → 납품 40 → 입고 30
        rq = make_request(s, pjt_seq=p.pjt_seq, item_seq=it1.item_seq, unit_code=unit, qty="100", unit_seq=u1.unit_seq, bom_serl=1, cust_seq=c1)
        ap = make_appro(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=it1.item_seq, unit_code=unit, cust_seq=c1, qty="100", req_key=rq)
        po = make_po(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=it1.item_seq, unit_code=unit, cust_seq=c2, qty="100",
                     due=TODAY - timedelta(days=5), appro_key=ap, po_date=TODAY - timedelta(days=20), no="PUPOPG0001")
        s.get(PuPoRow, po).orig_due_date = TODAY - timedelta(days=10)
        dv = make_delv(s, po_key=po, qty="40", cust_seq=c2, item_seq=it1.item_seq, unit_code=unit, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq,
                       delv_date=TODAY - timedelta(days=8))
        make_in(s, delv_key=dv, qty="30", cust_seq=c2, item_seq=it1.item_seq, unit_code=unit, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq)
        e["po1"] = po
        # 재료자원 2: 호기별 요청
        make_request(s, pjt_seq=p.pjt_seq, item_seq=it2.item_seq, unit_code=unit, qty="30", unit_seq=u1.unit_seq, bom_serl=2, cust_seq=c1)
        make_request(s, pjt_seq=p.pjt_seq, item_seq=it2.item_seq, unit_code=unit, qty="20", unit_seq=u2.unit_seq, bom_serl=2, cust_seq=c1)
        make_request(s, pjt_seq=p.pjt_seq, item_seq=it2.item_seq, unit_code=unit, qty="10", unit_seq=None, bom_serl=2, cust_seq=c1)
        return e


def rows(db, env, **kw):
    with ctx(), db() as s:
        return pu.procurement_status_rows(s, biz_unit_seq=env["bu"], pjt_seq=env["pjt"], **kw)


def by(rs, bom_serl, unit_seq="*"):
    return [r for r in rs if r["bom_serl"] == bom_serl and (unit_seq == "*" or r["unit_seq"] == unit_seq)]


def test_rows_basis_only_purchase_bom_rows(db, env):  # 5.8 행의 기준 = 구매여부가 켜진 재료자원 행(사내제작은 없다), 요청 전 자재도 나온다
    rs = rows(db, env)
    assert sorted({r["bom_serl"] for r in rs}) == [1, 2, 4]
    r4 = by(rs, 4)[0]
    assert r4["stage"] == "요청 전" and r4["req_qty"] == 40 and r4["req_row_qty"] == 0 and r4["unit_seq"] is None
    assert r4["bom_check"] is True and r4["bom_change_note"] == "수량 30 → 40" and r4["proc_kind"] == "전용자재"
    assert all(set(r) >= {"pjt_seq", "bom_serl", "unit_seq", "item_seq", "proc_kind", "req_qty", "req_row_qty", "appro_qty", "po_qty", "delv_qty",
                          "in_qty", "out_req_qty", "out_qty", "pjt_stock_qty", "stage", "last_po_no", "cust_seq", "orig_due_date",
                          "due_date", "delay_days"} for r in rs)  # 서명 docstring의 키


def test_unit_axis_and_need_sum_equals_total(db, env):  # 5.8 호기 축: 지정된 호기 한 줄, 빈 행은 요청의 호기별 + 호기 공통 줄. 필요수량 합 = 총소요량
    rs = rows(db, env)
    assert [r["unit_seq"] for r in by(rs, 1)] == [env["u1"]] and by(rs, 1)[0]["req_qty"] == 100
    lines = {r["unit_seq"]: r for r in by(rs, 2)}
    assert set(lines) == {env["u1"], env["u2"], None}
    assert (lines[env["u1"]]["req_qty"], lines[env["u2"]]["req_qty"], lines[None]["req_qty"]) == (30, 20, 50)
    assert (lines[env["u1"]]["req_row_qty"], lines[env["u2"]]["req_row_qty"], lines[None]["req_row_qty"]) == (30, 20, 10)
    assert sum(r["req_qty"] for r in by(rs, 2)) == 100
    assert [r["unit_seq"] for r in by(rs, 2)] == [None, env["u1"], env["u2"]]  # 호기 공통 줄이 먼저


def test_stage_quantities_and_stage(db, env):  # 5.8 요청 이후 수량은 from_* 을 따라 모은다. 진행 단계 = 가장 앞선 단계
    r1 = by(rows(db, env), 1)[0]
    assert (r1["req_row_qty"], r1["appro_qty"], r1["po_qty"], r1["delv_qty"], r1["in_qty"]) == (100, 100, 100, 40, 30)
    assert r1["stage"] == "입고" and r1["last_po_no"] == "PUPOPG0001" and r1["cust_seq"] == env["c2"]  # 가장 늦은 단계(발주)의 거래처
    r2 = by(rows(db, env), 2, env["u1"])[0]
    assert r2["stage"] == "요청" and r2["appro_qty"] == 0 and r2["cust_seq"] == env["c1"] and r2["last_po_no"] is None
    # 입고가 없으면 납품, 납품이 없으면 발주, 발주가 없으면 품의
    with ctx(), db() as s:
        from erp.modules.pu.models import PuInRow
        for x in s.scalars(select(PuInRow)):
            if x.pjt_seq == env["pjt"]:
                s.delete(x)
    assert by(rows(db, env), 1)[0]["stage"] == "납품" and by(rows(db, env), 1)[0]["in_qty"] == 0
    from erp.modules.pu.models import PuDelvRow
    with ctx(), db() as s:
        for x in s.scalars(select(PuDelvRow)):
            if x.from_seq == env["po1"][0]:
                s.delete(x)
    assert by(rows(db, env), 1)[0]["stage"] == "발주"
    with ctx(), db() as s:
        s.delete(s.get(PuPoRow, env["po1"]))
    assert by(rows(db, env), 1)[0]["stage"] == "품의"


def test_delay_and_due_dates(db, env):  # 7.7 지연일수 = 기준일 − 현재 납품예정일, 최초·현재 납품예정일
    r1 = by(rows(db, env), 1)[0]
    assert r1["due_date"] == TODAY - timedelta(days=5) and r1["orig_due_date"] == TODAY - timedelta(days=10) and r1["delay_days"] == 5
    assert by(rows(db, env, base_date=TODAY + timedelta(days=3)), 1)[0]["delay_days"] == 8  # 기준일은 인자
    with ctx(), db() as s:  # 다 납품되면 기준일 = 마지막 납품일(납품 + 4일 전)
        make_delv(s, po_key=env["po1"], qty="60", cust_seq=env["c2"], item_seq=env["i1"], unit_code=env["unit"], pjt_seq=env["pjt"],
                  unit_seq=env["u1"], delv_date=TODAY - timedelta(days=3))
    assert by(rows(db, env), 1)[0]["delay_days"] == 2  # 납품예정일 5일 전, 마지막 납품은 3일 전 → 2일
    assert by(rows(db, env), 2, None)[0]["delay_days"] == 0 and by(rows(db, env), 2, None)[0]["due_date"] is None


def test_split_po_rows_use_latest_open_row(db, env):  # 7.7 분할 납품: 미납이 남은 행 중 가장 늦은 납품예정일, 지연은 행별 최대
    with ctx(), db() as s:
        from erp.modules.pu.models import PuApproRow
        a = s.scalars(select(PuApproRow).where(PuApproRow.appro_seq == s.get(PuPoRow, env["po1"]).from_seq)).one()
        s.get(PuPoRow, env["po1"]).po_qty = Decimal(60)
        po2 = make_po(s, pjt_seq=env["pjt"], unit_seq=env["u1"], item_seq=env["i1"], unit_code=env["unit"], cust_seq=env["c2"], qty="40",
                      due=TODAY + timedelta(days=20), appro_key=(a.appro_seq, a.serl), po_date=TODAY - timedelta(days=10), no="PUPOPG0002")
        s.get(PuPoRow, po2).orig_due_date = TODAY + timedelta(days=15)
    r1 = by(rows(db, env), 1)[0]
    assert r1["po_qty"] == 100 and r1["last_po_no"] == "PUPOPG0002"  # 가장 최근 발주
    assert r1["due_date"] == TODAY + timedelta(days=20) and r1["orig_due_date"] == TODAY + timedelta(days=15)
    assert r1["delay_days"] == 5  # 첫 행이 5일 늦었다


def test_stopped_rows_count_only_progress(db, env):  # 7.1 중단된 행은 이미 진행한 만큼만 센다
    with ctx(), db() as s:
        rr = s.scalars(select(PuReqRow).where(PuReqRow.from_seq == env["pjt"], PuReqRow.from_serl == 2, PuReqRow.unit_seq == env["u2"])).one()
        rr.is_stopped = True  # 요청 20, 품의 0 → 미진행 잔량 20이 재료자원 잔량으로 돌아간다
        po = s.get(PuPoRow, env["po1"])
        po.is_stopped = True  # 발주 100, 납품 40 → 납품한 40만 센다
        ap = s.get(PuApproRow, (po.from_seq, po.from_serl))
        ap.is_stopped = True
    rs = rows(db, env)
    u2 = by(rs, 2, env["u2"])
    assert u2 == [] or u2[0]["req_qty"] == 0  # 호기 줄의 필요수량은 요청수량이라 0
    common = by(rs, 2, None)[0]
    assert common["req_qty"] == 70 and sum(r["req_qty"] for r in by(rs, 2)) == 100  # 줄 합은 그대로 총소요량
    r1 = by(rs, 1)[0]
    assert r1["req_stopped"] is False and r1["appro_stopped"] is True and r1["po_stopped"] is True
    assert r1["po_qty"] == 40 and r1["appro_qty"] == 100 and r1["delv_qty"] == 40
    assert r1["delay_days"] == 0 and r1["due_date"] is None  # 중단된 발주 행은 납기 추적에서 빠진다


def test_out_req_out_and_stock_on_project_unit_item_axis(db, env):  # 5.8 출고요청수량·출고수량(02), 프로젝트재고(04 lg_stock)
    with ctx(), db() as s:
        h = PjMatOutReq(req_no="OR-PG-1", req_kind="출고요청", biz_unit_seq=env["bu"])
        s.add(h)
        s.flush()
        s.add(PjMatOutReqRow(req_seq=h.req_seq, serl=1, pjt_seq=env["pjt"], unit_seq=env["u1"], item_seq=env["i1"], req_qty=Decimal(12)))
        s.add(PjMatOutReqRow(req_seq=h.req_seq, serl=2, pjt_seq=env["pjt"], unit_seq=env["u1"], item_seq=env["i1"], req_qty=Decimal(3)))
        h2 = PjMatOutReq(req_no="RR-PG-1", req_kind="반품요청", biz_unit_seq=env["bu"])
        s.add(h2)
        s.flush()
        s.add(PjMatOutReqRow(req_seq=h2.req_seq, serl=1, pjt_seq=env["pjt"], unit_seq=env["u1"], item_seq=env["i1"], req_qty=Decimal(99)))
        o = PjMatOut(out_no="OUT-PG-1", out_kind_cd=code("7011", "프로젝트출고"), biz_unit_seq=env["bu"])
        s.add(o)
        r = PjMatOut(out_no="RET-PG-1", out_kind_cd=code("7011", "프로젝트반품"), biz_unit_seq=env["bu"])
        z = PjMatOut(out_no="ZZZ-PG-1", out_kind_cd=code("7011", "매출대상외출고"), biz_unit_seq=env["bu"])
        s.add_all([r, z])
        s.flush()
        s.add(PjMatOutRow(out_seq=o.out_seq, serl=1, pjt_seq=env["pjt"], unit_seq=env["u1"], item_seq=env["i1"], qty=Decimal(10)))
        s.add(PjMatOutRow(out_seq=r.out_seq, serl=1, pjt_seq=env["pjt"], unit_seq=env["u1"], item_seq=env["i1"], qty=Decimal(2)))
        s.add(PjMatOutRow(out_seq=z.out_seq, serl=1, pjt_seq=env["pjt"], unit_seq=env["u1"], item_seq=env["i1"], qty=Decimal(500)))
        s.add(LgStock(biz_unit_seq=env["bu"], wh_seq=wh(s).wh_seq, item_seq=env["i1"], lot_seq=0, pjt_seq=env["pjt"], unit_seq=env["u1"], qty=Decimal(18)))
        s.add(LgStock(biz_unit_seq=env["bu"], wh_seq=wh(s).wh_seq, item_seq=env["i1"], lot_seq=0, pjt_seq=0, unit_seq=0, qty=Decimal(777)))  # 공용 재고
    r1 = by(rows(db, env), 1)[0]
    assert (r1["out_req_qty"], r1["out_qty"], r1["pjt_stock_qty"]) == (15, 8, 18)  # 반품은 출고에서 빼고, 반품요청·매출대상외·공용 재고는 세지 않는다
    assert by(rows(db, env), 4)[0]["pjt_stock_qty"] == 0


def test_other_unit_or_project_not_mixed(db, env):  # 5.8 프로젝트별, 사업단위별
    with ctx(), db() as s:
        other = project(s)
        bom(s, other.pjt_seq, env["i1"], serl=1, total="7", proc_cd=pc("전용자재"))
    with ctx(), db() as s:
        every = pu.procurement_status_rows(s, biz_unit_seq=env["bu"])
        assert {r["pjt_seq"] for r in every} >= {env["pjt"], other.pjt_seq}
        assert [r["pjt_seq"] for r in pu.procurement_status_rows(s, biz_unit_seq=env["bu"], pjt_seq=other.pjt_seq)] == [other.pjt_seq]
        assert pu.procurement_status_rows(s, biz_unit_seq=-1) == []
        draft = project(s, status="작성")  # 확정되지 않은 프로젝트는 나오지 않는다
        bom(s, draft.pjt_seq, env["i1"], serl=1, total="7", proc_cd=pc("전용자재"))
        assert pu.procurement_status_rows(s, biz_unit_seq=env["bu"], pjt_seq=draft.pjt_seq) == []


def test_status_rows_pending_cleared():
    assert "procurement_status_rows" not in pu.PENDING


# ---------------------------------------------------------------- 화면


def q(c, env, **cond):
    r = c.post(f"{P}/query", json={"cond": {"biz_unit_seq": env["bu"], "pjt_seq": env["pjt"], **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["list"]["rows"]


def test_definition_matches_design(admin):  # 5.8 조회조건·시트 항목, 버튼, Jump
    d = admin.get(f"{P}/def").json()["def"]
    assert [f["label"] for f in d["cond"]] == [
        "사업단위", "프로젝트유형", "프로젝트", "프로젝트번호", "호기", "조달구분", "진행 단계", "구매요청일", "구매요청번호", "구매거래처", "품목자산분류",
        "자재명", "자재번호", "지연만", "구매요청중단 건 제외"]
    assert {f["name"] for f in d["cond"] if f.get("required")} == {"biz_unit_seq", "pjt_seq"}
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "프로젝트", "프로젝트번호", "구매요청중단", "품의중단", "발주중단", "BOM레벨", "조달구분", "호기품명", "호기품번", "자재번호", "자재명", "규격", "단위",
        "필요수량", "구매요청수량", "품의수량", "발주수량", "납품수량", "입고수량", "출고요청수량", "출고수량", "프로젝트재고", "진행 단계", "최근 발주번호",
        "구매거래처", "최초납품예정일", "현재납품예정일", "지연일수", "재료자원변경"]
    assert d["buttons"] == ["query"] and [j["target"] for j in d["jumps"]] == ["FrmWPJMatOutReq"]


def test_query_rows_display(admin, env):
    rs = q(admin, env)
    assert len(rs) == 5  # 재료자원 1(1줄) + 2(호기 2 + 공통 1) + 4(1줄)
    r1 = [r for r in rs if r["bom_serl"] == 1][0]
    assert r1["pjt_cd"] == env["pjt_no"] and r1["item_no"].startswith("TPU-") and r1["spec"] == "규격X" and r1["unit_nm"] == "1호기"
    assert r1["cust_nm"] and r1["proc_cd_nm"] == "전용자재" and r1["stage"] == "입고" and r1["delay_days"] == 5 and r1["in_qty"] == "30"
    assert r1["req_qty"] == "100" and r1["req_row_qty"] == "100" and r1["last_po_no"] == "PUPOPG0001"
    r4 = [r for r in rs if r["bom_serl"] == 4][0]
    assert r4["bom_change"] == "[확인필요] 수량 30 → 40" and r4["unit_seq"] is None and r4["stage"] == "요청 전"


def test_filters(admin, env, db):  # 5.8 조회조건
    assert {r["bom_serl"] for r in q(admin, env, stage="요청 전")} == {4}
    assert {r["bom_serl"] for r in q(admin, env, stage="요청")} == {2}
    assert [r["bom_serl"] for r in q(admin, env, late_only=True)] == [1]
    assert {r["bom_serl"] for r in q(admin, env, proc_cd=code("7010", "공용자재"))} == {2}
    assert {r["bom_serl"] for r in q(admin, env, unit_seq=env["u2"])} == {2} and len(q(admin, env, unit_seq=env["u2"])) == 1
    assert {r["bom_serl"] for r in q(admin, env, item_name="진행자재1")} == {1} and q(admin, env, item_name="없는자재") == []
    assert {r["bom_serl"] for r in q(admin, env, item_no="TPU-")} == {1, 2, 4}
    assert {r["bom_serl"] for r in q(admin, env, cust_seq=env["c2"])} == {1}
    assert q(admin, env, pjt_no="NOPE") == [] and len(q(admin, env, pjt_no=env["pjt_no"])) == 5
    assert {r["bom_serl"] for r in q(admin, env, req_no="PUPOReqT")} == {1, 2}
    assert {r["bom_serl"] for r in q(admin, env, req_date="2026-12-01")} == {1, 2} and q(admin, env, req_date="2026-11-01") == []
    with ctx(), db() as s:
        rr = s.scalars(select(PuReqRow).where(PuReqRow.from_serl == 2, PuReqRow.unit_seq == env["u2"])).one()
        rr.is_stopped = True
    stopped = q(admin, env)
    assert [(r["bom_serl"], r["unit_seq"]) for r in stopped if r["req_stopped"]] == [(2, env["u2"])]
    assert not any(r["bom_serl"] == 2 and r["unit_seq"] == env["u2"] for r in q(admin, env, no_stopped=True))
    with ctx(), db() as s:
        from erp.modules.pj.models import PjProject
        t = s.scalars(select(PjProject).where(PjProject.pjt_seq == env["pjt"])).one().type_seq
    assert len(q(admin, env, type_seq=t)) == 5 and q(admin, env, type_seq=t + 999) == []


def test_project_required_and_permission(make_user, login_as, admin, env, db):  # 5.8 프로젝트*, 8.1 프로젝트 데이터 권한
    r = admin.post(f"{P}/query", json={"cond": {"biz_unit_seq": env["bu"]}})
    assert r.status_code == 422
    make_user("pu_pg_pm", ["프로젝트"])
    c = login_as("pu_pg_pm")
    assert c.post(f"{P}/query", json={"cond": {"biz_unit_seq": env["bu"], "pjt_seq": env["pjt"]}}).status_code == 403
    with ctx(), db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "pu_pg_pm")).one()
        s.add(PjAuth(pjt_seq=env["pjt"], emp_seq=u.emp_seq))
    assert len(q(c, env)) == 5


def test_jump_to_out_req(admin, env, db):  # 5.8 [프로젝트자재출고요청]: 입고 − 출고요청 = 요청수량
    rs = q(admin, env)
    pick = lambda n: [r for r in rs if r["bom_serl"] == n]  # noqa: E731
    r = admin.post(f"{P}/jump/to_out_req", json={"rows": pick(1)})
    assert r.status_code == 200, r.text
    assert r.json()["program_id"] == "FrmWPJMatOutReq"
    init = r.json()["init"]
    it = init["sheets"]["items"][0]
    assert it["req_qty"] == "30" and it["pjt_seq"] == env["pjt"] and it["unit_seq"] == env["u1"] and it["item_seq"] == env["i1"]
    assert (it["from_kind"], it["from_seq"], it["from_serl"]) == ("PJBOM", env["pjt"], 1) and init["head"]["biz_unit_seq"] == env["bu"]
    assert init["head"]["req_kind"] == "출고요청" and it["pjt_cd"] == env["pjt_no"]
    with ctx(), db() as s:  # 입고분을 모두 요청했으면 넘길 것이 없다
        h = PjMatOutReq(req_no="OR-PG-2", req_kind="출고요청", biz_unit_seq=env["bu"])
        s.add(h)
        s.flush()
        s.add(PjMatOutReqRow(req_seq=h.req_seq, serl=1, pjt_seq=env["pjt"], unit_seq=env["u1"], item_seq=env["i1"], req_qty=Decimal(30)))
    assert admin.post(f"{P}/jump/to_out_req", json={"rows": pick(1)}).status_code == 409
    assert admin.post(f"{P}/jump/to_out_req", json={"rows": pick(4)}).status_code == 409  # 입고 없음
    assert admin.post(f"{P}/jump/to_out_req", json={"rows": []}).status_code == 404
