"""05 7.9절 수압시험: 시험 압력 계산과 사유, 압력계 수·교정·눈금 범위, 단계, 유지 시간, 누설, 판정, 입회(H·W 포인트)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from plant_common.codes import code_name
from plant_common.errors import Conflict, Invalid

from mes.modules.qi import hydro_services as hy
from mes.modules.qi import insp_services as ins
from mes.modules.qi.common import Actor

from .helpers import make_pgauge, make_reader, rec_scene, run_of


def _a(worker=None):
    return Actor(who=None, user_seq=1, worker_seq=worker)


def _setup(s, tag, *, top=40):
    sc = rec_scene(s, tag, n_joints=0, hydro=True)
    w = make_reader(s, f"TQHY{tag}")
    pl = sc.wos["P80"].plant_seq
    g1, g2 = make_pgauge(s, pl, f"TG-PG-{tag}1", top=top), make_pgauge(s, pl, f"TG-PG-{tag}2", top=top)
    r = hy.hydro_save({"wo_seq": sc.wos["P80"].wo_seq, "mawp_mpa": "13.2", "medium": "물", "water_temp_c": 18,
                       "gauges": [{"gauge_no": g1, "use_role": "압력계 1"}, {"gauge_no": g2, "use_role": "압력계 2"}]}, actor=_a(w), session=s)
    return sc, w, r


def test_test_pressure(db, d0118):  # 7.9 시험 압력 = MAWP × 계수(ITP 활동 1.5), 눈금 비율, 계산값과 다르면 사유★
    with db() as s:
        sc, w, r = _setup(s, "A")
        h = r["head"]
        assert Decimal(h["test_mpa"]) == Decimal("19.800") and Decimal(h["factor"]) == Decimal("1.5")
        assert Decimal(h["gauge_ratio_pct"]) == Decimal("49.5") and not r["warnings"]
        with pytest.raises(Invalid) as e:
            hy.hydro_save({"insp_seq": h["insp_seq"], "test_mpa": "20"}, actor=_a(w), session=s)
        assert e.value.code == "need_reason"
        r2 = hy.hydro_save({"insp_seq": h["insp_seq"], "test_mpa": "20", "test_mpa_reason": "발주처 사양"}, actor=_a(w), session=s)
        assert r2["head"]["test_mpa_reason"] == "발주처 사양"


def test_gauge_range_warning(db, d0118):  # 7.9 압력계: 눈금 비율이 설정 범위(25~67%) 밖이면 경고
    with db() as s:
        sc, w, r = _setup(s, "B", top=25)
        assert any("눈금 범위" in x for x in r["warnings"])


def test_gauge_count_and_validity(db, d0118):  # 7.9·8.4: 압력계 2대 이상, 만료면 단계 기록부터 막는다
    with db() as s:
        sc, w, r = _setup(s, "C")
        k = r["head"]["insp_seq"]
        g1 = r["gauges"][0]["gauge_no"]
        hy.hydro_save({"insp_seq": k, "gauges": [{"gauge_no": g1}]}, actor=_a(w), session=s)
        with pytest.raises(Conflict) as e:
            hy.hydro_step(k, {"pressure_mpa": "5"}, actor=_a(w), session=s)
        assert e.value.code == "QI_GAUGE_COUNT"
        bad = make_pgauge(s, sc.wos["P80"].plant_seq, "TG-PG-CX", valid=False)
        with pytest.raises(Conflict) as e:
            hy.hydro_save({"insp_seq": k, "gauges": [{"gauge_no": g1}, {"gauge_no": bad}]}, actor=_a(w), session=s)
        assert e.value.code == "QI_GAUGE_INVALID"


def test_hold_short_blocks_confirm(db, d0118):  # 7.9 유지: ITP hold_min(30)보다 짧으면 확정을 막는다(QI_HOLD_SHORT)
    with db() as s:
        sc, w, r = _setup(s, "D")
        k = r["head"]["insp_seq"]
        for p in ("5", "10", "15", "19.8"):
            hy.hydro_step(k, {"pressure_mpa": p, "gauge1_mpa": p, "gauge2_mpa": p}, actor=_a(w), session=s)
        hy.hydro_hold(k, {"action": "start", "at": "2027-01-18T10:42"}, actor=_a(w), session=s)
        hy.hydro_hold(k, {"action": "end", "at": "2027-01-18T11:02", "drop_mpa": "0"}, actor=_a(w), session=s)
        hy.hydro_leak(k, {"leak_yn": False, "visual_ok": True}, actor=_a(w), session=s)
        with pytest.raises(Conflict) as e:
            ins.insp_confirm(k, actor=_a(w), session=s)
        assert e.value.code == "QI_HOLD_SHORT"
        hy.hydro_hold(k, {"action": "end", "at": "2027-01-18T11:12"}, actor=_a(w), session=s)
        out = ins.insp_confirm(k, actor=_a(w), session=s)
        assert out["status_name"] == "확정" and out["judge_name"] == "합격"
        v = hy.hydro_view(k, session=s)
        assert v["head"]["hold_min"] == 30 and len(v["steps"]) == 4
        assert code_name(run_of(s, sc.itp, 40, "자체", sc.wos["P80"]).status, session=s) == "완료"
        # 외부 포인트(공인검사원 H)는 입회확인 기록으로 따로(검사 기록 하나 = 주체 하나)
        assert code_name(run_of(s, sc.itp, 40, "공인검사원", sc.wos["P80"]).status, session=s) == "미도래"


def test_leak_judge(db, d0118):  # 7.9 판정: 누설이면 불합격 기본값, 누설 위치★
    with db() as s:
        sc, w, r = _setup(s, "E")
        k = r["head"]["insp_seq"]
        hy.hydro_step(k, {"pressure_mpa": "19.8"}, actor=_a(w), session=s)
        hy.hydro_hold(k, {"action": "start", "at": "2027-01-18T08:00"}, actor=_a(w), session=s)
        hy.hydro_hold(k, {"action": "end", "at": "2027-01-18T08:40"}, actor=_a(w), session=s)
        with pytest.raises(Invalid):
            hy.hydro_leak(k, {"leak_yn": True}, actor=_a(w), session=s)
        hy.hydro_leak(k, {"leak_yn": True, "leak_location": "노즐 N3 용접부"}, actor=_a(w), session=s)
        out = ins.insp_confirm(k, actor=_a(w), session=s)
        assert out["judge_name"] == "불합격"
