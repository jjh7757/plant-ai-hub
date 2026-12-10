"""P06-01 LOT-추적 POP API (MES 06 5.17절, 8.4절, 9.2절 `GET /api/v1/pop/tr/lookup?code=`). 번호와 상태만, 단말 공장 대조, 원본 처리로 한 건 읽기."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.sy.models import SyEnv

from .helpers import add_ncr, make_prod_lot, scene

B = "/api/v1/pop/tr"
FOREMAN, WORKER = "190027", "TW6101"  # 박서준(WC150-A 반장, FOREMAN·WORKER), 시험 작업자


def lookup(c, code_):
    return c.get(f"{B}/lookup", params={"code": code_})


def test_login_required_and_function(db, pop_terminal, pop_worker, pop_login):  # 06 5.17 규칙 ①: 로그인이 있어야 하고 기능 TR.POP.LOOKUP이 필요하다(작업자·반장·검사원)
    from mes.modules.sy.models import SyFunc, SyGroupFuncAuth, SyUserGroup

    c = pop_terminal("WC150-A")
    assert lookup(c, "X").status_code == 401
    pop_worker("TW6102", groups=("WORKER",))
    with db() as s:  # 작업자 그룹에서 이 기능을 뺀다(8.2절 부여 그룹: WORKER·FOREMAN·INSPECTOR)
        f = s.scalars(select(SyFunc).where(SyFunc.func_cd == "TR.POP.LOOKUP")).one()
        g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == "WORKER")).one()
        granted = {x.group_seq for x in s.scalars(select(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq))}
        assert g.group_seq in granted and {x.group_cd for x in s.scalars(select(SyUserGroup).where(SyUserGroup.group_seq.in_(granted)))} == {"WORKER", "FOREMAN", "INSPECTOR"}
        s.delete(s.scalars(select(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq, SyGroupFuncAuth.group_seq == g.group_seq)).one())
    assert lookup(pop_login("TW6102"), "X").status_code == 403
    pop_worker("TW6103", groups=("INSPECTOR",))
    assert lookup(pop_login("TW6103"), "없는번호").status_code == 404
    assert lookup(pop_login(FOREMAN), "없는번호").status_code == 404


def test_tag_and_piece_cards(db, pop_login):  # 06 5.17 결과 카드: 식별표·피스 — 번호, 품명·규격, LotNo, 용해번호, 성적서번호, 대조 결과, 상태, 남은 수량, 위치, 원 식별표·원 피스, 투입, 모재로 쓰인 이음
    with db() as s:
        sc = scene(s, "A")
        sc.pieces[0].location = "작업장 R-1"
        s.flush()
    c = pop_login(FOREMAN)
    r = lookup(c, sc.tag.tag_no.lower())
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["kind"] == "식별표" and b["no"] == sc.tag.tag_no
    k = b["card"]
    assert (k["item_no"], k["lot_no"], k["heat_no"], k["cert_no"], k["status_name"], k["location"]) == ("RM-TB-213T22-3840", sc.lot, sc.heat, f"MTC-{sc.lot}", "대조완료", "잔재 랙 R-2")
    assert float(k["remain_qty"]) == 468 and k["spec"] is not None and k["input"] is None and set(k["joints"]) == {j.joint_no for j in sc.joints}
    r = lookup(c, sc.pieces[1].piece_no).json()
    assert r["kind"] == "피스" and r["card"]["status_name"] == "투입" and r["card"]["origin"]["tag_no"] == sc.tag.tag_no and r["card"]["origin"]["parent_chain"] == []
    assert r["card"]["input"]["wo_no"] == sc.wo.erp_wo_no and set(r["card"]["joints"]) == {j.joint_no for j in sc.joints}
    r = lookup(c, sc.pieces[2].piece_no).json()["card"]
    assert r["status_name"] == "사용가능" and r["input"] is None and r["joints"] == [] and float(r["remain_qty"]) == 3


def test_prod_lot_card(db, pop_login):  # 06 5.17: 생산 Lot — LotNo, 품명, 상태, 완성일, 상위 투입 작업지시
    with db() as s:
        sc = scene(s, "A")
        lot = make_prod_lot(s, sc.plan, status="상위투입")
        lot.used_wo_seq, lot.done_at = sc.wo.wo_seq, datetime(2027, 1, 18, 17, 0)
        s.flush()
    r = lookup(pop_login(FOREMAN), lot.lot_no)
    assert r.status_code == 200
    b = r.json()
    assert b["kind"] == "생산Lot" and b["card"]["status_name"] == "상위투입" and b["card"]["upper_wo_no"] == sc.wo.erp_wo_no and b["card"]["done_at"].startswith("2027-01-18T17:00")


def test_joint_card_falls_back_to_04_when_not_a_03_code(db, pop_login):  # 06 5.17 ④: 03 `mt_scan_resolve`가 모르면 04 이음 꼬리표로 보고 `joint_get`으로 읽는다
    with db() as s:
        sc = scene(s, "A")
        add_ncr(s, sc, "T-NCR-TR-1", status="처리중")
        add_ncr(s, sc, "T-NCR-TR-2", status="종결")
        sc.joints[0].last_insp_no = sc.insp.insp_no
        s.flush()
    r = lookup(pop_login(FOREMAN), sc.joints[0].joint_no)
    assert r.status_code == 200
    k = r.json()["card"]
    assert r.json()["kind"] == "이음" and k["no"] == sc.joints[0].joint_no and k["status_name"] == "검사대기" and k["repair_rev"] == 0
    assert k["base_a"]["no"] == sc.pieces[1].piece_no and k["base_b"]["heat_no"] == sc.heat and k["wps"] == f"{sc.wps.wps.wps_no} Rev.2"
    assert k["welders"] == [sc.welder.stamp_no] and k["last_insp_no"] == sc.insp.insp_no and k["last_insp_judge"] == "합격" and k["open_ncr_no"] == "T-NCR-TR-1"  # 종결은 빠진다


def test_cert_no_hidden_by_env(db, pop_login):  # 06 3.2 `tr.pop_show_cert_no`: 끄면 성적서 번호를 보이지 않는다
    with db() as s:
        sc = scene(s, "A")
        s.scalars(select(SyEnv).where(SyEnv.env_key == "tr.pop_show_cert_no")).one().env_value = "0"
    c = pop_login(FOREMAN)
    assert lookup(c, sc.tag.tag_no).json()["card"]["cert_no"] is None and lookup(c, sc.pieces[0].piece_no).json()["card"]["cert_no"] is None


def test_other_plant_is_rejected_for_every_kind(db, make_plant, pop_login):  # 06 8.4: 단말 공장과 다른 공장의 번호는 "다른 공장"으로 거절한다(식별표·피스·생산 Lot·이음)
    with db() as s:
        other = make_plant("TQ9")
        sc = scene(s, "A", plant=other)
        lot = make_prod_lot(s, sc.plan)
    c = pop_login(FOREMAN)  # WC150-A = 시연 공장 P1
    for no in (sc.tag.tag_no, sc.pieces[0].piece_no, lot.lot_no, sc.joints[0].joint_no):
        r = lookup(c, no)
        assert r.status_code == 403 and r.json()["code"] == "other_plant", no


def test_pop_cannot_call_admin_api(pop_login):  # 06 8.4: POP 세션으로 관리 화면 API를 부르면 401
    c = pop_login(FOREMAN)
    r = c.post("/api/v1/mes/tr/06-01/query", json={"cond": {"plant_seq": 1, "start_kind": "용해번호", "start_value": "X"}})
    assert r.status_code == 401
    assert c.get("/api/v1/mes/tr/graph", params={"plant_seq": 1, "kind": "식별표", "key": "X"}).status_code == 401


def test_lookup_does_not_use_index(db, pop_login):  # 06 5.17 ③: 색인이 아니라 원본 처리로 읽는다 — 색인이 비어 있어도, 색인에 없는 이음도 보인다
    with db() as s:
        sc = scene(s, "A")  # build_index를 부르지 않았다
    c = pop_login(FOREMAN)
    assert lookup(c, sc.tag.tag_no).status_code == 200 and lookup(c, sc.joints[1].joint_no).status_code == 200
