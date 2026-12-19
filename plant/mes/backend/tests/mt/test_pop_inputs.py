"""POP P03-07 자재투입 API (03 5.8절, 7.16절, 9.10절 `/api/v1/pop/mt/inputs`)."""

from __future__ import annotations

import pytest

from ..pp.helpers import FOREMAN, at, freeze, long_idle, setup_wo, worker_seq
from .util import receive_tag

B = "/api/v1/pop/mt"
PJT = dict(pjt_no="HRS-260202-001", unit_no="2")


@pytest.fixture(autouse=True)
def _no_hold(monkeypatch):
    from mes.modules.qi import services as qi_s

    monkeypatch.setattr(qi_s, "hold_check", lambda wo_seq, *, session=None: {"waiting": False, "points": [], "message": ""})


def test_input_tab_flow(db, pop_login):  # 03 5.8 탭: 열린 실적, 후보, QR 읽기, [투입], [투입취소], 정지 중 막기
    freeze(at(9))
    long_idle(db)
    fm = worker_seq(db, FOREMAN)
    wo, _ = setup_wo(db, "TPN00001", **PJT)
    _i, t, tag_no = receive_tag(db, "TON0000001", qty="8", worker=fm)
    c = pop_login(FOREMAN)
    r = c.post(f"{B}/inputs", json={"wo_seq": wo, "src": {"tag_seq": t}, "qty": "1"})
    assert r.status_code == 409 and r.json()["code"] == "no_open_result"
    res = c.post("/api/v1/pop/pp/results/start", json={"wo_seq": wo}).json()
    d = c.get(f"{B}/inputs?wo={wo}").json()
    assert d["open_result"]["result_seq"] == res["result_seq"] and d["targets"][0]["default"] is True
    assert any(x["tag_no"] == tag_no and x["can_input"] for x in d["candidates"])
    sc = c.get(f"{B}/inputs/scan?wo={wo}&code={tag_no}").json()
    assert sc["kind"] == "식별표" and sc["can_input"] is True and sc["src"] == {"tag_seq": t}
    assert c.get(f"{B}/inputs/scan?wo={wo}&code=MI209912310001").status_code == 404  # 출고되지 않은 자재
    r = c.post(f"{B}/inputs", json={"wo_seq": wo, "code": tag_no, "qty": "3"})
    assert r.status_code == 200, r.text
    inp = r.json()["input"]
    assert inp["input_kind_name"] == "식별표" and inp["qty"] == "3" and inp["status_name"] == "투입" and inp["result_no"] == res["result_no"]
    r = c.post(f"{B}/inputs", json={"wo_seq": wo, "src": {"tag_seq": t}, "qty": "99"})
    assert r.status_code == 422 and r.json()["code"] == "over_qty"
    assert c.post(f"{B}/inputs/{inp['input_seq']}/cancel", json={"reason": ""}).status_code == 422
    r = c.post(f"{B}/inputs/{inp['input_seq']}/cancel", json={"reason": "잘못 읽음"})
    assert r.status_code == 200 and r.json()["status_name"] == "취소"
    st = c.post(f"/api/v1/pop/pp/results/{res['result_seq']}/stops", json={"stop_reason": "자재대기"})
    assert st.status_code == 200
    r = c.post(f"{B}/inputs", json={"wo_seq": wo, "src": {"tag_seq": t}, "qty": "1"})
    assert r.status_code == 409 and r.json()["code"] == "paused"
    rows = c.get(f"{B}/inputs?wo={wo}").json()["inputs"]
    assert [x["status_name"] for x in rows] == ["취소"]



def test_input_result_must_be_of_terminal_crew(db, pop_login, pop_worker):  # 03 7.16·8.2: 본문의 실적이 이 단말 작업반의 실적이어야 한다
    freeze(at(9))
    long_idle(db)
    fm = worker_seq(db, FOREMAN)
    pop_worker("TPN00091", crew="WC151-A")
    wo, _ = setup_wo(db, "TPN00009", **PJT)
    _i, t, _n = receive_tag(db, "TON0000009", qty="8", worker=fm)
    mine = pop_login(FOREMAN)
    res = mine.post("/api/v1/pop/pp/results/start", json={"wo_seq": wo}).json()["result_seq"]
    other = pop_login("TPN00091", crew="WC151-A")  # 같은 공장 다른 작업반 단말
    r = other.post(f"{B}/inputs", json={"wo_seq": wo, "result_seq": res, "src": {"tag_seq": t}, "qty": "1"})
    assert r.status_code == 403 and r.json()["message"] == "이 단말의 작업반 실적이 아닙니다."
    r = mine.post(f"{B}/inputs", json={"wo_seq": wo, "result_seq": res, "src": {"tag_seq": t}, "qty": "1"})
    assert r.status_code == 200, r.text
    mine.post(f"/api/v1/pop/pp/results/{res}/stops", json={"stop_reason": "자재대기"})  # 정지 중이면 같은 작업반이라도 막는다
    r = mine.post(f"{B}/inputs", json={"wo_seq": wo, "result_seq": res, "src": {"tag_seq": t}, "qty": "1"})
    assert r.status_code == 409 and r.json()["code"] == "paused"
    r = mine.post(f"{B}/inputs", json={"wo_seq": wo, "result_seq": 999999999, "src": {"tag_seq": t}, "qty": "1"})
    assert r.status_code == 404


def test_input_source_must_be_of_result_plant(db, pop_login):  # 투입 대상(식별표)의 공장은 실적의 공장이어야 한다(절단 `_src_check`와 같은 대조)
    from sqlalchemy import select

    from mes.modules.md.models import MdPlant
    from mes.modules.mt.models import MtIdtag, MtInput
    from mes.modules.wo.models import WoWorkorder

    freeze(at(9))
    long_idle(db)
    fm = worker_seq(db, FOREMAN)
    wo, _ = setup_wo(db, "TPN00002", **PJT)
    _i, t, tag_no = receive_tag(db, "TON0000002", qty="8", worker=fm)
    c = pop_login(FOREMAN)
    assert c.post("/api/v1/pop/pp/results/start", json={"wo_seq": wo}).status_code == 200
    with db() as s:  # 식별표가 다른 공장 것이 된다(출고 통지의 프로젝트·호기는 이 작업지시와 같다)
        p2 = s.scalars(select(MdPlant.plant_seq).where(MdPlant.biz_unit_cd == "P2")).one()
        s.get(MtIdtag, t).plant_seq = p2
    assert c.get(f"{B}/inputs/scan?wo={wo}&code={tag_no}").status_code == 404  # 다른 공장 식별표 정보는 돌려주지 않는다
    r = c.post(f"{B}/inputs", json={"wo_seq": wo, "src": {"tag_seq": t}, "qty": "1"})
    assert r.status_code == 403, r.text
    r = c.post(f"{B}/inputs", json={"wo_seq": wo, "code": tag_no, "qty": "1"})
    assert r.status_code == 404, r.text
    with db() as s:
        assert s.scalars(select(MtInput).where(MtInput.tag_seq == t)).first() is None
        s.get(MtIdtag, t).plant_seq = s.get(WoWorkorder, wo).plant_seq
    assert c.post(f"{B}/inputs", json={"wo_seq": wo, "src": {"tag_seq": t}, "qty": "1"}).status_code == 200  # 같은 공장이면 된다
