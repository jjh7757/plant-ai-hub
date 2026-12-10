"""03-10 생산Lot조회 (03 5.22절, 7.17절): 정의·조회·아래 탭·[Lot 나누기]·[입고대상 다시 보내기]·Jump·데이터 권한."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.ifm.models import IfOutbox
from mes.modules.mt.models import MtProdLot
from mes.modules.mt.services import mt_input_add
from mes.modules.wo.models import WoPlan

from ..pp.scr import quiet_panels  # noqa: F401
from ..pp.helpers import FOREMAN, at, freeze, outbox, pctx, save, setup_wo, start, worker_seq
from .util import p1_seq, receive_tag, user_as

P = "/api/v1/mes/mt/03-10"
PJT = dict(pjt_no="HRS-260302-001", unit_no="2")


@pytest.fixture(autouse=True)
def _stubs(quiet_panels, monkeypatch):
    from mes.modules.qi import services as qi_s
    from mes.modules.wd import services as wd_s

    monkeypatch.setattr(qi_s, "hold_check", lambda wo_seq, *, session=None: {"waiting": False, "points": [], "message": ""})
    monkeypatch.setattr(wd_s, "wo_weld_done", lambda wo_seq, *, session=None: {"done": True, "welded": 1, "total": 1, "pending_joints": [], "message": ""})


@pytest.fixture()
def world(db):
    """계획 A: P50 → P70(최종). 둘 다 실적을 끝내 Lot이 완성이고 입고 대상 통지가 대기. 계획 B: 시작만(생산중)."""
    fm = worker_seq(db, FOREMAN)
    freeze(at(8))
    wo1, plan = setup_wo(db, "TS100001", proc="P50", plan_no="TS-PLAN-A", **PJT)
    wo2, _ = setup_wo(db, "TS100002", proc="P70", last=True, plan_seq=plan, **PJT)
    r1 = start(db, wo1, fm)["result_seq"]
    _i, t, tag_no = receive_tag(db, "TO20261001", qty="10", worker=fm, heat="T-HEAT-L1", lot="TL-LOT-L1")
    with db() as s:
        out_in = mt_input_add(r1, {"tag_seq": t}, "3", {"worker_seq": fm}, session=s)
    freeze(at(9))
    save(db, "종료", pctx(fm), {"result_seq": r1, "is_proc_done": True})
    r2 = start(db, wo2, fm)["result_seq"]
    freeze(at(10))
    save(db, "종료", pctx(fm), {"result_seq": r2, "is_proc_done": True})
    wo3, plan_b = setup_wo(db, "TS100003", proc="P50", plan_no="TS-PLAN-B", **PJT)
    freeze(at(10, 30))
    start(db, wo3, fm)
    freeze(at(11))
    return {"fm": fm, "plan": plan, "plan_b": plan_b, "wo1": wo1, "wo2": wo2, "r1": r1, "r2": r2, "tag_no": tag_no, "input": out_in}


def _q(c, db, **cond):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db), **cond}})
    assert r.status_code == 200, r.text
    return r.json()


def _lot(rows, plan_no):
    return next(r for r in rows if r["erp_plan_no"] == plan_no and r["lot_no"].endswith("-01"))


def test_def(admin):  # 5.22 버튼·조회조건·시트 열·탭·Jump
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "생산Lot조회" and d["kind"] == "처리"
    assert [f["label"] for f in d["cond"]] == ["공장", "생산계획번호", "생산 LotNo", "품명", "프로젝트", "호기", "상태"]
    assert [a["label"] for a in d["actions"]] == ["Lot 나누기", "입고대상 다시 보내기"] and [j["label"] for j in d["jumps"]] == ["공정실적조회"]
    assert [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")] == [
        "생산 LotNo", "생산계획번호", "품번", "품명", "수량", "상태", "생성일시", "마지막 공정 작업지시번호", "공정완료 실적번호", "공정완료일시",
        "생산입고 대상 통지 순번", "생산입고 대상 송신 상태", "상위 투입 작업지시번호", "상위 투입 실적번호", "상위 투입일시"]
    assert [t["label"] for t in d["tabs"]] == ["공정별 실적", "투입 자재"]
    assert d["actions"][0]["params"][0]["required"] and d["actions"][0]["params"][1]["required"]


def test_query_rows_and_filters(db, world, make_user, login_as):  # 5.22 위 시트와 조회조건
    c = user_as(make_user, login_as, "t_pc_s10a", ["PRODCTL"])
    j = _q(c, db, erp_plan_no="TS-PLAN")
    rows = j["sheets"]["lots"]["rows"]
    a, b = _lot(rows, "TS-PLAN-A"), _lot(rows, "TS-PLAN-B")
    assert a["lot_no"] == "TS-PLAN-A-01" and a["status_nm"] == "완성" and a["qty"] == "2" and a["last_wo_no"] == "TS100002" and a["item_no"] and a["item_name"]
    assert a["done_result_no"] and a["done_at"] and a["in_target_seq_no"] == 1 and a["in_target_state"] == "대기" and a["used_wo_no"] is None
    assert b["status_nm"] == "생산중" and b["done_result_no"] is None and b["in_target_state"] is None and b["created_at"]
    assert j["sheets"]["lots"]["total"]["lot_no"] == "합계 2건" and j["sheets"]["lots"]["total"]["hidden_rows"] == 0
    n = lambda **k: len(_q(c, db, **k)["sheets"]["lots"]["rows"])  # noqa: E731
    assert n(prod_lot_no="TS-PLAN-A-01") == 1 and n(status=code("3517", "생산중")) >= 1 and n(erp_plan_no="TS-PLAN", status=code("3517", "완성")) == 1
    assert n(item_name=a["item_name"][:2], erp_plan_no="TS-PLAN") == 2 and n(item_name="없는품명") == 0
    assert n(pjt_no="T-PJ", erp_plan_no="TS-PLAN") == 2 and n(unit_no="T-U", erp_plan_no="TS-PLAN") == 2 and n(unit_no="9", erp_plan_no="TS-PLAN") == 0
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 422


def test_detail_tabs(db, world, make_user, login_as):  # 5.22 [공정별 실적](02 wo_siblings 순서)·[투입 자재](mt_lineage_input)
    c = user_as(make_user, login_as, "t_pc_s10b", ["PRODCTL"])
    lot = _lot(_q(c, db, erp_plan_no="TS-PLAN")["sheets"]["lots"]["rows"], "TS-PLAN-A")
    k = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": {"prod_lot_seq": lot["prod_lot_seq"]}, "from": "lots"}).json()
    assert "lots" not in k["sheets"]
    procs = k["sheets"]["procs"]["rows"]
    assert [p["erp_wo_no"] for p in procs] == ["TS100001", "TS100002"] and all(p["result_cnt"] == 1 and p["is_proc_done"] for p in procs)
    assert procs[0]["proc_name"] and procs[0]["status_nm"] if "status_nm" in procs[0] else procs[0]["status_name"]
    ins = k["sheets"]["inputs"]["rows"]
    assert len(ins) == 1 and ins[0]["erp_wo_no"] == "TS100001" and ins[0]["tag_no"] == world["tag_no"] and ins[0]["heat_no"] == "T-HEAT-L1" and ins[0]["qty"] == "3"
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}, "key": {"prod_lot_seq": 99999}, "from": "lots"}).status_code == 404


def test_split_lot(db, world, make_user, login_as):  # 7.17 나누기: MT.LOT.SPLIT, 수량·사유★, 생산중 Lot만, -02 이후
    c = user_as(make_user, login_as, "t_pc_s10c", ["PRODCTL"])
    rows = _q(c, db, erp_plan_no="TS-PLAN")["sheets"]["lots"]["rows"]
    a, b = _lot(rows, "TS-PLAN-A"), _lot(rows, "TS-PLAN-B")
    split = lambda row, **p: c.post(f"{P}/actions/split", json={"rows": [row], "params": p})  # noqa: E731
    assert split(b, qty="1").status_code == 422 and split(b, reason="x").status_code == 422  # 필수 칸
    r = split(b, qty="2", reason="분리")
    assert r.status_code == 422 and r.json()["code"] == "bad_qty"  # 떼는 수량이 Lot 수량 이상
    assert split(b, qty="0", reason="분리").status_code == 422
    assert split(a, qty="1", reason="분리").status_code == 409 and split(a, qty="1", reason="분리").json()["code"] == "bad_status"  # 완성 Lot
    r = split(b, qty="1", reason="폐기로 다시 만든 단품")
    assert r.status_code == 200 and "TS-PLAN-B-01에서 1을(를) 떼어 TS-PLAN-B-02" in r.json()["message"]
    with db() as s:
        lots = {m.lot_no: m for m in s.scalars(select(MtProdLot).where(MtProdLot.plan_seq == world["plan_b"]))}
        assert lots["TS-PLAN-B-01"].qty == Decimal("1") and lots["TS-PLAN-B-02"].qty == Decimal("1")
        assert lots["TS-PLAN-B-02"].is_default is False and lots["TS-PLAN-B-02"].split_reason == "폐기로 다시 만든 단품"
        assert lots["TS-PLAN-B-02"].status == code("3517", "생산중", session=s)
    assert c.post(f"{P}/actions/split", json={"rows": [a, b], "params": {"qty": "1", "reason": "x"}}).status_code == 422  # 하나만
    assert c.post(f"{P}/actions/split", json={"rows": [], "params": {"qty": "1", "reason": "x"}}).status_code == 422
    fm = user_as(make_user, login_as, "t_fm_s10c", ["FOREMAN"])  # 기능 MT.LOT.SPLIT은 PRODCTL만
    assert fm.post(f"{P}/actions/split", json={"rows": [b], "params": {"qty": "1", "reason": "x"}}).status_code == 403
    assert len(_q(c, db, erp_plan_no="TS-PLAN-B")["sheets"]["lots"]["rows"]) == 2


def test_resend_target(db, world, make_user, login_as):  # 5.22 [입고대상 다시 보내기]: 송신이 실패로 끝난 통지만 같은 키로 다시
    c = user_as(make_user, login_as, "t_pc_s10d", ["PRODCTL"])
    rows = _q(c, db, erp_plan_no="TS-PLAN")["sheets"]["lots"]["rows"]
    a, b = _lot(rows, "TS-PLAN-A"), _lot(rows, "TS-PLAN-B")
    act = lambda row: c.post(f"{P}/actions/resend", json={"rows": [row]})  # noqa: E731
    r = act(a)
    assert r.status_code == 409 and r.json()["code"] == "bad_status" and "대기" in r.json()["message"]  # 아직 실패가 아니다
    assert act(b).status_code == 409  # 공정완료 실적이 없다
    with db() as s:
        for o in s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-05", IfOutbox.if_key == a["done_result_no"])):
            o.state = code("1516", "실패", session=s)
            o.last_error = "ERP 오류"
    j = _q(c, db, erp_plan_no="TS-PLAN-A")
    assert _lot(j["sheets"]["lots"]["rows"], "TS-PLAN-A")["in_target_state"] == "실패"
    r = act(a)
    assert r.status_code == 200 and a["done_result_no"] in r.json()["message"]
    rows2 = outbox(db, "IF-MES-05", a["done_result_no"], states=("대기",))
    assert len(rows2) == 1 and rows2[0]["seq_no"] == 2 and rows2[0]["body"]["target_kind"] == "대상" and rows2[0]["body"]["result_no"] == a["done_result_no"]
    j = _q(c, db, erp_plan_no="TS-PLAN-A")
    lot = _lot(j["sheets"]["lots"]["rows"], "TS-PLAN-A")
    assert lot["in_target_seq_no"] == 2 and lot["in_target_state"] == "대기"
    assert act(a).status_code == 409  # 다시 쌓은 건은 대기
    assert user_as(make_user, login_as, "t_fm_s10d", ["FOREMAN"]).post(f"{P}/actions/resend", json={"rows": [a]}).status_code == 403


def test_jump_and_scope(db, world, make_user, login_as, make_plant):  # 5.22 Jump [공정실적조회], 8.3 공장·등급
    c = user_as(make_user, login_as, "t_pc_s10e", ["PRODCTL"])
    a = _lot(_q(c, db, erp_plan_no="TS-PLAN")["sheets"]["lots"]["rows"], "TS-PLAN-A")
    assert c.post(f"{P}/jump/to_results", json={"rows": [a]}).json() == {"program_id": "03-01", "cond": {"plant_seq": p1_seq(db), "erp_plan_no": "TS-PLAN-A"}}
    assert c.post(f"{P}/jump/to_results", json={"rows": []}).status_code == 422
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": make_plant("TP1")}}).status_code == 403
    with db() as s:  # 계획 B를 통제기술 등급으로
        s.get(WoPlan, world["plan_b"]).sec_grade = code("1511", "통제기술", session=s)
    j = _q(c, db, erp_plan_no="TS-PLAN")
    assert [r["lot_no"] for r in j["sheets"]["lots"]["rows"]] == ["TS-PLAN-A-01"] and j["sheets"]["lots"]["total"]["hidden_rows"] == 1
    with db() as s:
        s.get(MtProdLot, a["prod_lot_seq"]).plant_seq = make_plant("TP1")
    assert _q(c, db, erp_plan_no="TS-PLAN")["sheets"]["lots"]["rows"] == []
    assert c.post(f"{P}/actions/resend", json={"rows": [a]}).status_code == 403  # 쓰기 공장이 아니다
    assert user_as(make_user, login_as, "t_wk_s10e", ["WORKER"]).post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}}).status_code == 403
