"""시연 자료(`run_all(s, demo=True)`)로 06 추적을 돌려 본다 — 색인은 시연 seed의 마지막 파일(`tr/seed/s890_demo_index.py`)이 이미 만들어 두었다.
(옛 설명) 시연 자료로 06 추적을 돌려 본다 — 06 7.20절 견본: 용해번호 `6A2107K` 정추적, 이음 `HPEV-CW-017` 역추적, 용접재료 `S2-70522`.

시연 seed가 색인까지 만들지는 않는다(06 시연 seed 2단계의 몫). 이 시험은 증분(`sync_drain`)으로 색인을 만든 뒤 추적한다. 시연 DB는 세션에 한 번만 만들어 모든 시험이 나눠
쓰므로 색인은 이 모듈이 처음 쓸 때 한 번 만들고 `tr_*` 테이블에만 쓴다(다른 시연 시험은 `tr_*`를 읽지 않는다).
추적조사는 시연 사례에 없다(7.20절 끝 "시연 사례에 추적조사는 없다").
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from mes.modules.md.models import MdPlant
from mes.modules.tr import index_services as ix
from mes.modules.tr import services as tr
from mes.modules.tr import trace_services as ts
from mes.modules.tr.models import TrNode

HEAT, TAG, JOINT, UNIT = "6A2107K", "MI202612180003", "HPEV-CW-017", "HRS-260302-001-02"


@pytest.fixture(scope="module")
def traced(demo_db):
    with demo_db() as s:
        r = ix.sync_drain(s)  # 이미 만들어진 색인에서는 읽을 것이 없다
        assert r["errors"] == 0, r["warnings"]
        plant = s.scalars(select(MdPlant.plant_seq).where(MdPlant.biz_unit_cd == "P1")).one()
    return plant


def keys(res, kind):
    return sorted(n["key"] for n in res["nodes"] if n["kind"] == kind)


def test_forward_from_heat_no(demo_db, traced):  # 06 7.20: 용해번호 6A2107K → 식별표 MI202612180003, 피스 -01·-02·-03, 이음 HPEV-CW-…, 호기 2호기
    with demo_db() as s:
        r = tr.trace_forward({"kind": "용해번호", "key": HEAT}, {"plant_seq": traced}, session=s)
        assert len(r["start_nodes"]) == 1 and r["as_of"] is not None
        assert keys(r, "식별표") == [TAG]
        assert {f"{TAG}-01", f"{TAG}-02", f"{TAG}-03"} <= set(keys(r, "피스"))
        joints = keys(r, "이음")
        assert JOINT in joints and all(j.startswith("HPEV-CW-") for j in joints) and len(joints) == 60  # 7.20: 같은 용해번호가 증발기 코일 이음 60개에 들어갔다
        assert UNIT in keys(r, "호기") and "202612160003" in keys(r, "작업지시") and "202612150002" in keys(r, "생산계획")
        j = next(x for x in r["joints"] if x["joint_no"] == JOINT)
        assert j["state"] == "불합격" and j["welders"] == ["W-07"] and j["wps"].startswith("WPS-GT-012 Rev.")
        u = next(x for x in r["units"] if x["unit_no"] == UNIT)
        assert u["joint_cnt"] == 60 and u["item_cnt"] >= 1
        rem = {x["key"]: x for x in r["remains"]}
        assert f"{TAG}-03" in rem and rem[f"{TAG}-03"]["state"] == "사용가능"  # 남은 자재: 잔재 -03


def test_backward_from_joint_017(demo_db, traced):  # 06 7.20: HPEV-CW-017 → 모재 A -02·B -01(용해번호 6A2107K, 성적서 HBS-MTC-2611-0457), 용접사 W-07, 용접재료 MI202612170005, WPS-GT-012
    with demo_db() as s:
        r = tr.trace_backward({"kind": "이음", "key": JOINT}, {"plant_seq": traced}, session=s)
        assert r["target"]["key"] == JOINT and r["target"]["state"] == "불합격"
        by_role = {m["role"]: m for m in r["materials"]}
        assert by_role["A"]["piece_no"] == f"{TAG}-02" and by_role["B"]["piece_no"] == f"{TAG}-01"
        for m in (by_role["A"], by_role["B"]):
            assert m["heat_no"] == HEAT and m["tag_no"] == TAG and m["lot_no"] == "HB2611-A1-0457" and m["cert_no"] == "HBS-MTC-2611-0457"
            assert m["item_no"] == "RM-TB-210A1-3832" and m["match_result"] == "일치"
        assert r["welds"] and {w["welder_stamp"] for w in r["welds"]} == {"W-07"} and {w["process"] for w in r["welds"]} == {"GTAW"}
        assert {w["wps_no"] for w in r["welds"]} == {"WPS-GT-012"} and {w["tag_no"] for w in r["welds"]} == {"MI202612170005"}
        assert {w["mfr_lot"] for w in r["welds"]} == {"S2-70522"} and {w["repair_rev"] for w in r["welds"]} == {0}
        assert sorted(w["pass_no"] for w in r["welds"]) == [0, 1, 2, 3]  # 가용접·루트·필러·캡
        assert r["pwht"] == [] and r["sub_lots"] == []  # PWHT 요구 없는 조합, 튜브 원자재만


def test_forward_from_welder_and_wps_and_consumable(demo_db, traced):  # 06 7.6: 용접사 W-07, WPS-GT-012, 용접재료 제조 Lot S2-70522로 영향 범위
    with demo_db() as s:
        w = tr.trace_forward({"kind": "용접사", "key": "W-07"}, {"plant_seq": traced}, session=s)
        assert JOINT in keys(w, "이음") and UNIT in keys(w, "호기")
        p = tr.trace_forward({"kind": "WPS", "key": "WPS-GT-012"}, {"plant_seq": traced}, session=s)
        assert JOINT in keys(p, "이음")
        m = tr.trace_forward({"kind": "용접재료", "key": "S2-70522"}, {"plant_seq": traced}, session=s)
        assert JOINT in keys(m, "이음") and len(keys(m, "이음")) >= 60  # 0003의 이음 60개(7.20절)
        n = tr.trace_forward({"kind": "용접재료", "key": "S2-70522"}, {"plant_seq": traced, "unit_no": UNIT}, session=s)
        assert keys(n, "호기") == [UNIT]


def test_graph_and_verify_on_demo(demo_db, traced):  # 06 5.3·5.1: 이음 마디의 계보도와 [원본으로 다시 보기]
    with demo_db() as s:
        g = ts.graph("이음", JOINT, direction="둘 다", depth=3, plants=[traced], session=s)
        names = {n["key"] for n in g["nodes"]}
        assert {JOINT, f"{TAG}-02", f"{TAG}-01", "W-07", "202612160003", UNIT} <= names and not g["truncated"]
        n = s.scalars(select(TrNode).where(TrNode.node_key == JOINT)).one()
        assert ts.verify_node(n.node_seq, session=s)["ok"]


def test_daily_check_is_clean_on_fresh_index(demo_db, traced):  # 06 7.20 "색인 대조 — 차이 0": 막 만든 색인은 원본과 같다
    with demo_db() as s:
        for plant, unit in ((traced, UNIT),):
            assert ix.compare_unit(s, plant, unit) == []


def test_reindex_unit_keeps_remnant_piece_and_stays_clean(demo_db, traced):  # S1: 호기 재색인 뒤에도 잔재 피스 -03(2호기 식별표에서 잘라 쓰지 않음)이 남고 정추적 "남은 자재"에 나온다
    with demo_db() as s:
        r = ix.reindex(s, "호기", UNIT, plant_seq=traced)
        assert not r["warnings"] and r["units"] == 1
        res = tr.trace_forward({"kind": "용해번호", "key": HEAT}, {"plant_seq": traced}, session=s)
        assert f"{TAG}-03" in keys(res, "피스")
        rem = {x["key"]: x for x in res["remains"]}
        assert f"{TAG}-03" in rem and rem[f"{TAG}-03"]["state"] == "사용가능"
        assert len(keys(res, "이음")) == 60
        assert ix.compare_unit(s, traced, UNIT) == []  # 재색인 뒤에도 원본 처리로 읽은 계보와 차이 0
        d = ix.daily_check(s, ix.clock.today(), extra_units=[(traced, UNIT)])
        assert d["found"] == 0 and d["open"] == 0


def test_index_already_built_with_inspection_and_ncr_nodes(demo_db):  # 시연 seed가 색인을 이미 만들었다: 마디·간선 > 0, 검사·부적합 마디, 대조 차이 0
    from sqlalchemy import func

    from mes.modules.tr.models import TrEdge

    with demo_db() as s:
        assert s.scalar(select(func.count()).select_from(TrNode)) > 0 and s.scalar(select(func.count()).select_from(TrEdge)) > 0
        keys_ = {n.node_key for n in s.scalars(select(TrNode))}
        assert {"QI-2027-00118", "QI-2027-00087", "NCR-2027-0031", "202701120001"} <= keys_
        plant = s.scalars(select(MdPlant.plant_seq).where(MdPlant.biz_unit_cd == "P1")).one()
        assert ix.compare_unit(s, plant, UNIT) == []
