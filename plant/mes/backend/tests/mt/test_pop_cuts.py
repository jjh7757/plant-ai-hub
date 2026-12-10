"""POP P03-10 절단 패널 `PP_CUT` API (03 5.11절, 7.15절, 9.10절): 열린 실적·정지 중 막기, 미리 보기, 저장, 이기 확인(다른 사람), 바로 투입,
절단이 있는 실적의 취소 막기(7.8절 `linked_records`)."""

from __future__ import annotations

import pytest

from ..conftest import POP_PIN
from ..pp.helpers import EXT, FOREMAN, at, freeze, long_idle, setup_wo, worker_seq
from .util import receive_tag

B = "/api/v1/pop/mt"
PJT = dict(pjt_no="HRS-260302-001", unit_no="2")


@pytest.fixture(autouse=True)
def _no_hold(monkeypatch):
    from mes.modules.qi import services as qi_s

    monkeypatch.setattr(qi_s, "hold_check", lambda wo_seq, *, session=None: {"waiting": False, "points": [], "message": ""})


def _body(wo, t, **kw):
    return {"wo_seq": wo, "src": {"tag_seq": t}, "stock_length_mm": 12000,
            "pieces": [{"length_mm": 3250, "transfer_method": "마커"}, {"length_mm": 2900, "transfer_method": "마커"}], **kw}


def test_cut_panel_flow(db, pop_login):  # 03 5.11 규칙 ①②③, 7.22 견본(3,250·2,900 → 잔재 5,844mm)
    freeze(at(9))
    long_idle(db)
    fm = worker_seq(db, FOREMAN)
    wo, _ = setup_wo(db, "TPU00001", proc="P10", **PJT)
    _i, t, tag_no = receive_tag(db, "TOU0000001", qty="480", worker=fm)
    c = pop_login(EXT)  # 송지호(외부직원, 작업자)가 자른다
    r = c.post(f"{B}/cuts", json=_body(wo, t))
    assert r.status_code == 409 and r.json()["code"] == "no_open_result"
    res = c.post("/api/v1/pop/pp/results/start", json={"wo_seq": wo}).json()
    pv = c.post(f"{B}/cuts/preview", json=_body(wo, t)).json()
    assert pv["remnant"]["length_mm"] == 5844 and pv["consumed_qty"] == "12" and pv["kerf_mm"] == 6
    r = c.post(f"{B}/cuts", json=_body(wo, t, pieces=[{"length_mm": 3250, "transfer_method": "마커", "input_now": True},
                                                      {"length_mm": 2900, "transfer_method": "마커"}]))
    assert r.status_code == 200, r.text
    out = r.json()
    assert [p["piece_no"] for p in out["pieces"]] == [f"{tag_no}-01", f"{tag_no}-02", f"{tag_no}-03"] and out["pieces"][2]["is_remnant"]
    assert out["inputs"][0]["code"] == "transfer_unverified"  # 이기 확인 전이라 바로 투입은 막힌다(절단은 저장)
    p1 = out["pieces"][0]["piece_seq"]
    r = c.post(f"{B}/pieces/{p1}/transfer-verify", json={})
    assert r.status_code == 403 and r.json()["code"] == "need_foreman"  # 자른 사람(작업자)은 확인할 수 없다
    tok = c.post("/api/v1/pop/auth/foreman-confirm", json={"emp_no": FOREMAN, "pin": POP_PIN, "func_cd": "MT.TRANSFER.VERIFY",
                                                            "ref": f"piece:{p1}"}).json()
    r = c.post(f"{B}/pieces/{p1}/transfer-verify", json={"confirm_token": tok["confirm_token"]})
    assert r.status_code == 200 and r.json()["status_name"] == "사용가능" and r.json()["verified_by"] == fm
    lst = c.get(f"{B}/cuts?wo={wo}").json()
    assert lst["open_result"]["result_seq"] == res["result_seq"] and len(lst["cuts"]) == 1 and lst["cuts"][0]["tag_no"] == tag_no
    main = c.get(f"/api/v1/pop/pp/main?wo={wo}").json()
    cut = next(p for p in main["selected"]["panels"] if p["panel_cd"] == "PP_CUT")
    assert cut["state"]["progress"]["done"] == 1 and len(cut["state"]["selection"]["targets"]) == 3
    seq = res["result_seq"]
    st = c.post(f"/api/v1/pop/pp/results/{seq}/start-cancel", json={})
    assert st.status_code == 409 and st.json()["code"] == "linked_records"  # 절단이 묶인 실적
    s1 = c.post(f"/api/v1/pop/pp/results/{seq}/stops", json={"stop_reason": "자재대기"})
    r = c.post(f"{B}/cuts", json=_body(wo, t))
    assert s1.status_code == 200 and r.status_code == 409 and r.json()["code"] == "paused"


def test_cut_needs_func(db, pop_login, pop_worker):  # 03 8.2 MT.CUT(작업자·반장): 검사원은 403
    freeze(at(9))
    pop_worker("TPU0011", groups=("INSPECTOR",))
    wo, _ = setup_wo(db, "TPU00011", proc="P10", **PJT)
    c = pop_login("TPU0011")
    r = c.post(f"{B}/cuts", json={"wo_seq": wo, "src": {"tag_seq": 1}, "pieces": []})
    assert r.status_code == 403 and r.json()["code"] == "forbidden"


def test_piece_label_print(db, pop_login, pop_worker):  # 03 5.11 [라벨 재출력]: 피스 라벨 PDF, 출력 횟수, MT.CUT, 단말 공장
    from mes.modules.mt.models import MtPiece

    freeze(at(9))
    long_idle(db)
    fm = worker_seq(db, FOREMAN)
    wo, _ = setup_wo(db, "TPU00021", proc="P10", **PJT)
    _i, t, tag_no = receive_tag(db, "TOU0000021", qty="480", worker=fm)
    pop_worker("TPU0021", groups=("INSPECTOR",))
    c = pop_login(EXT)
    c.post("/api/v1/pop/pp/results/start", json={"wo_seq": wo})
    out = c.post(f"{B}/cuts", json=_body(wo, t)).json()
    p1 = out["pieces"][0]["piece_seq"]
    r = c.post(f"{B}/pieces/{p1}/print")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF")
    assert r.headers["x-print-count"] == "1" and r.headers["cache-control"] == "no-store"
    assert c.post(f"{B}/pieces/{p1}/print").headers["x-print-count"] == "2"  # 재출력은 횟수가 오른다
    assert c.post(f"{B}/pieces/999999/print").status_code == 404
    with db() as s:  # 다른 공장의 피스
        s.get(MtPiece, p1).plant_seq += 1000
    r = c.post(f"{B}/pieces/{p1}/print")
    assert r.status_code == 403
    with db() as s:
        s.get(MtPiece, p1).plant_seq -= 1000
    c2 = pop_login("TPU0021")  # 검사원은 MT.CUT이 없다
    assert c2.post(f"{B}/pieces/{p1}/print").status_code == 403


def test_cut_uses_only_own_open_result(db, pop_login, pop_worker):  # 03 7.19·8.2: 절단은 본문에서 실적을 고르지 않는다. 다른 작업반 단말은 열린 실적이 없다
    freeze(at(9))
    long_idle(db)
    fm = worker_seq(db, FOREMAN)
    pop_worker("TPU00091", crew="WC151-A")
    wo, _ = setup_wo(db, "TPU00009", proc="P10", **PJT)
    _i, t, _n = receive_tag(db, "TOU0000009", qty="480", worker=fm)
    mine = pop_login(FOREMAN)
    assert mine.post("/api/v1/pop/pp/results/start", json={"wo_seq": wo}).status_code == 200
    other = pop_login("TPU00091", crew="WC151-A")
    r = other.post(f"{B}/cuts", json=_body(wo, t, result_seq=1))  # 본문의 result_seq는 무시되고, 이 사람·단말의 열린 실적이 없으니 막힌다
    assert r.status_code == 409 and r.json()["code"] == "no_open_result"
    assert other.get(f"{B}/cuts?wo={wo}").json()["open_result"] is None
