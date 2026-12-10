"""03-09 자재투입조회 (03 5.21절): 정의·두 보기·조회조건·취소 표시·Jump·데이터 권한(공장·등급)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.mt import cut_services as cs
from mes.modules.mt import input_services as mi
from mes.modules.mt.models import MtInput, MtIssue
from mes.modules.mt.services import mt_input_add

from ..pp.scr import quiet_panels  # noqa: F401
from ..pp.helpers import FOREMAN, at, freeze, setup_wo, start, worker_seq
from .util import p1_seq, receive_tag, user_as

P = "/api/v1/mes/mt/03-09"
PJT = dict(pjt_no="HRS-260302-001", unit_no="2")


@pytest.fixture(autouse=True)
def _no_hold(quiet_panels, monkeypatch):
    from mes.modules.qi import services as qi_s

    monkeypatch.setattr(qi_s, "hold_check", lambda wo_seq, *, session=None: {"waiting": False, "points": [], "message": ""})


@pytest.fixture()
def world(db, pop_worker):
    """작업지시 둘, 각 실적에 식별표 투입(하나는 취소), 두 번째에 피스 투입."""
    freeze(at(9))
    fm = worker_seq(db, FOREMAN)
    out = {"fm": fm}
    w2 = pop_worker("TS09002")
    for n, wo_no, who in ((1, "TS090001", fm), (2, "TS090002", w2)):
        wo, _ = setup_wo(db, wo_no, **PJT)
        out[f"wo{n}"] = wo
        out[f"r{n}"] = start(db, wo, who)["result_seq"]
    _i, t1, out["tag1"] = receive_tag(db, "TO20260901", qty="10", worker=fm, heat="T-HEAT-S1", lot="TL-LOT-S1")
    _i, t2, out["tag2"] = receive_tag(db, "TO20260902", qty="12", worker=fm, heat="T-HEAT-S2", lot="TL-LOT-S2")
    with db() as s:
        out["in1"] = mt_input_add(out["r1"], {"tag_seq": t1}, "4", {"worker_seq": fm}, session=s)
        out["in1c"] = mt_input_add(out["r1"], {"tag_seq": t1}, "2", {"worker_seq": fm}, session=s)
        mi.input_cancel(out["in1c"], "잘못 투입", {"worker_seq": fm}, session=s)
        cut = cs.mt_cut_save(out["r2"], {"tag_seq": t2}, [{"length_mm": 3000, "transfer_method": "마커"}], {"worker_seq": worker_seq(db, "X250031")},
                             stock_length_mm=12000, session=s)
        p = cut["pieces"][0]["piece_seq"]
        cs.mt_piece_transfer_verify(p, fm, session=s)
        out["in2"] = mt_input_add(out["r2"], {"piece_seq": p}, None, {"worker_seq": w2}, session=s)
    freeze(at(10))
    return out


def _q(c, db, **cond):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db), "view": "작업지시별", **cond}})
    assert r.status_code == 200, r.text
    return r.json()


def test_def(admin):  # 5.21 버튼·조회조건·두 보기의 시트 열(항목명 글자 그대로)
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "자재투입조회" and d["kind"] == "조회" and d["buttons"] == ["query"]
    assert [f["label"] for f in d["cond"]] == ["공장", "투입일(부터)", "투입일(까지)", "보기", "프로젝트", "호기", "작업지시번호", "실적번호", "품명", "LotNo", "용해번호",
                                             "투입구분", "상태"]
    assert d["cond"][3]["required"] is True and d["cond"][3]["default"] == "작업지시별" and d["cond"][12]["default"] == "3516001"
    by = {s["id"]: [f["label"] for f in s["columns"] if not f.get("hidden")] for s in d["sheets"]}
    assert by["by_wo"] == ["프로젝트번호", "호기품명", "작업지시번호", "공정", "제품명", "실적번호", "투입구분", "자재명", "자재번호", "규격", "LotNo", "용해번호",
                          "자재성적서번호", "식별표", "피스", "투입수량", "단위", "투입일시", "투입한 사람", "상태", "송신 상태"]
    assert by["by_item"] == ["자재명", "자재번호", "LotNo", "용해번호", "식별표", "피스", "투입수량", "단위", "투입된 작업지시번호", "투입된 품명", "투입된 프로젝트번호",
                            "투입된 호기", "실적번호", "투입일시"]
    assert [j["label"] for j in d["jumps"]] == ["공정실적조회", "절단피스조회", "생산Lot조회"]


def test_view_by_workorder_and_default_status(db, world, make_user, login_as):  # 5.21 작업지시별 + 규칙: 취소된 투입은 기본 조회에서 빠진다
    c = user_as(make_user, login_as, "t_pc_s09a", ["PRODCTL"])
    j = _q(c, db, erp_wo_no="TS09")
    rows = j["sheets"]["by_wo"]["rows"]
    assert j["sheets"]["by_item"]["rows"] == [] and len(rows) == 2 and all(r["status_nm"] == "투입" for r in rows)
    a = next(r for r in rows if r["erp_wo_no"] == "TS090001")
    assert a["input_kind_nm"] == "식별표" and a["tag_no"] == world["tag1"] and a["heat_no"] == "T-HEAT-S1" and a["lot_no"] == "TL-LOT-S1"
    assert a["pjt_no"] == "HRS-260302-001" and a["unit_name"] and a["proc_name"] and a["wo_item_name"] and a["item_name"] and a["item_no"] and a["spec"]
    assert a["qty"] == "4" and a["unit_cd"] == "M" and a["input_by_name"] and a["send_state_name"] is None and a["mill_cert_no"] == "T-MTC-0001"
    b = next(r for r in rows if r["erp_wo_no"] == "TS090002")
    assert b["input_kind_nm"] == "피스" and b["piece_no"] and b["qty"] == "3"
    tot = j["sheets"]["by_wo"]["total"]
    assert tot["result_no"] == "합계 2건" and tot["qty"] == "7" and tot["hidden_rows"] == 0
    both = _q(c, db, erp_wo_no="TS09", status="3516001,3516002")["sheets"]["by_wo"]["rows"]  # 취소 포함
    assert len(both) == 3 and [r["status_nm"] for r in both].count("취소") == 1
    assert [r["status_nm"] for r in _q(c, db, erp_wo_no="TS09", status="3516002")["sheets"]["by_wo"]["rows"]] == ["취소"]


def test_view_by_item(db, world, make_user, login_as):  # 5.21 자재별: 자재 → 투입된 작업지시·품명·프로젝트·호기
    c = user_as(make_user, login_as, "t_pc_s09b", ["PRODCTL"])
    j = _q(c, db, view="자재별", erp_wo_no="TS09")
    rows = j["sheets"]["by_item"]["rows"]
    assert j["sheets"]["by_wo"]["rows"] == [] and len(rows) == 2 and j["sheets"]["by_item"]["total"]["item_name"] == "합계 2건"
    a = next(r for r in rows if r["erp_wo_no"] == "TS090001")
    assert a["item_name"] and a["wo_item_name"] and a["pjt_no"] == "HRS-260302-001" and a["unit_no"] == "2" and a["result_no"] and a["input_at"]
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db), "view": "엉뚱"}}).status_code == 422


def test_filters(db, world, make_user, login_as):  # 5.21 조회조건: 투입일, 프로젝트·호기, 작업지시·실적, 품명, LotNo, 용해번호, 투입구분
    c = user_as(make_user, login_as, "t_pc_s09c", ["PRODCTL"])
    n = lambda **k: len(_q(c, db, **k)["sheets"]["by_wo"]["rows"])  # noqa: E731
    assert n(input_from="2027-01-19", input_to="2027-01-19", erp_wo_no="TS09") == 2 and n(input_from="2027-01-20") == 0 and n(input_to="2027-01-18") == 0
    assert n(pjt_no="HRS-260302", erp_wo_no="TS09") == 2 and n(unit_no="9", erp_wo_no="TS09") == 0
    assert n(erp_wo_no="TS090002") == 1
    from mes.modules.pp.models import PpResult

    with db() as s:
        no = s.get(PpResult, world["r1"]).result_no
    assert n(result_no=no) == 1
    assert n(item_name="보일러", erp_wo_no="TS09") == 2 and n(item_name="없는품명") == 0
    assert n(lot_no="TL-LOT-S1") == 1 and n(heat_no="T-HEAT-S2") == 1 and n(heat_no="XX") == 0
    assert n(input_kind=code("3515", "피스"), erp_wo_no="TS09") == 1 and n(input_kind=code("3515", "식별표"), erp_wo_no="TS09") == 1


def test_jumps(db, world, make_user, login_as):  # 5.21 Jump [공정실적조회]·[절단피스조회], 규칙: 생산 Lot 투입은 03-10으로
    c = user_as(make_user, login_as, "t_pc_s09d", ["PRODCTL"])
    rows = _q(c, db, erp_wo_no="TS09")["sheets"]["by_wo"]["rows"]
    a = next(r for r in rows if r["erp_wo_no"] == "TS090001")
    assert c.post(f"{P}/jump/to_results", json={"rows": [a]}).json() == {"program_id": "03-01", "cond": {"plant_seq": p1_seq(db), "erp_wo_no": "TS090001"}}
    assert c.post(f"{P}/jump/to_pieces", json={"rows": [a]}).json()["cond"] == {"plant_seq": p1_seq(db), "input_wo_no": "TS090001"}
    assert c.post(f"{P}/jump/to_lot", json={"rows": [a]}).status_code == 422  # 생산 Lot 투입이 아니다
    with db() as s:  # 생산 Lot 투입 행으로 만든다
        from mes.modules.mt.models import MtProdLot

        lot = s.scalars(select(MtProdLot)).first()
        i = s.get(MtInput, world["in1"])
        i.prod_lot_seq, i.piece_seq, i.tag_seq, i.input_kind = lot.prod_lot_seq, None, None, code("3515", "생산Lot", session=s)
        lot_no = lot.lot_no
    a = next(r for r in _q(c, db, erp_wo_no="TS090001")["sheets"]["by_wo"]["rows"] if r["erp_wo_no"] == "TS090001")
    assert a["prod_lot_no"] == lot_no
    assert c.post(f"{P}/jump/to_lot", json={"rows": [a]}).json() == {"program_id": "03-10", "cond": {"plant_seq": p1_seq(db), "prod_lot_no": lot_no}}
    assert c.post(f"{P}/jump/to_results", json={"rows": []}).status_code == 422


def test_plant_and_grade_scope(db, world, make_user, login_as, make_plant):  # 8.3 공장 범위 밖 403, 등급이 열람 상한보다 높은 행은 보이지 않고 합계에는 센다
    c = user_as(make_user, login_as, "t_pc_s09e", ["PRODCTL"])
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": make_plant("TP1"), "view": "작업지시별"}}).status_code == 403
    assert c.post(f"{P}/query", json={"cond": {"view": "작업지시별"}}).status_code == 422
    with db() as s:  # 두 번째 출고 통지를 통제기술 등급으로
        i = s.get(MtInput, world["in2"])
        s.get(MtIssue, i.issue_seq).sec_grade = code("1511", "통제기술", session=s)
    j = _q(c, db, erp_wo_no="TS09")
    assert [r["erp_wo_no"] for r in j["sheets"]["by_wo"]["rows"]] == ["TS090001"] and j["sheets"]["by_wo"]["total"]["hidden_rows"] == 1
    assert user_as(make_user, login_as, "t_wk_s09e", ["WORKER"]).post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}}).status_code == 403
    assert user_as(make_user, login_as, "t_vw_s09e", ["VIEWER"]).post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db), "view": "자재별"}}).status_code == 200
    with db() as s:
        i = s.get(MtInput, world["in1"])
        i.plant_seq = make_plant("TP1")
    assert _q(c, db, erp_wo_no="TS090001")["sheets"]["by_wo"]["rows"] == []  # 다른 공장의 투입은 안 보인다
