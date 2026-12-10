"""POP P03-01 메인·P03-02 생산품목 선택 API (03 5.1~5.3절, 9.10절)."""

from __future__ import annotations

import pytest

from .helpers import FOREMAN, at, freeze, long_idle, setup_wo

pytestmark = pytest.mark.usefixtures("no_hold", "weld_done")
B = "/api/v1/pop/pp"


def test_login_required(pop_terminal):  # 01 7.5: POP 세션이 없으면 401
    c = pop_terminal("WC150-A")
    assert c.get(f"{B}/main").status_code == 401
    assert c.get(f"{B}/work-orders").status_code == 401


def test_main_without_selection(db, pop_login):  # 03 5.1 ①②③④ 머리 띠, 규칙 ②: 고르지 않았으면 ⑤⑥⑦ 없음
    freeze(at(9, 30))
    long_idle(db)
    c = pop_login(FOREMAN)
    d = c.get(f"{B}/main").json()
    assert d["head"]["crew_cd"] == "WC150-A" and d["head"]["worker"]["emp_no"] == FOREMAN and d["head"]["worker"]["is_leader"] is True
    assert d["head"]["today"] == "2027-01-19" and d["head"]["weekday"] == "화" and "PP.PROC_DONE" in d["head"]["worker"]["funcs"]
    assert d["crew"]["input_kind_name"] == "작업지시" and d["crew"]["output_kind_name"] == "단품" and d["crew"]["wc_cd"] == "WC150"
    assert d["shift"]["kind"] == "주간" and d["shift"]["start_time"] == "08:00" and d["shift"]["elapsed_min"] == 90
    assert d["selected"] is None and d["workers"]["target"] == "ready" and d["refresh_sec"] == 30


def test_select_and_main_buttons(db, pop_login):  # 03 5.1 ⑤ 칸·버튼 상태·⑥⑦ 패널, 5.3 [선택]은 상태를 바꾸지 않는다
    freeze(at(9))
    long_idle(db)
    wo, _ = setup_wo(db, "TPM00001", proc="P10")
    c = pop_login(FOREMAN)
    rows = c.get(f"{B}/work-orders").json()["rows"]
    row = next(r for r in rows if r["wo_seq"] == wo)
    assert row["lot_no"] == "TP-PL-TPM00001-01" and row["lot_pending"] is True and row["open_count"] == 0 and row["start_ok"] is True
    assert c.post(f"{B}/select", json={"wo_seq": wo}).status_code == 200
    d = c.get(f"{B}/main").json()  # 단말이 고른 작업지시를 다시 고른다(규칙 ①)
    sel = d["selected"]
    assert sel["wo"]["erp_wo_no"] == "TPM00001" and sel["wo"]["status_name"] == "배분" and sel["result"] is None
    b = sel["buttons"]
    assert b["start"]["enabled"] is True and b["close"]["enabled"] is False and b["stop"]["enabled"] is False
    assert {p["panel_cd"] for p in sel["panels"]} == {"PP_CUT", "QI_POINT"}
    cut = next(p for p in sel["panels"] if p["panel_cd"] == "PP_CUT")
    assert cut["registered"] is True and cut["state"]["can_save"] is False and cut["state"]["frame_block"] == "PP_NO_OPEN"
    assert sel["ncr_ctx"]["channel"] == "POP" and sel["ncr_ctx"]["wo_seq"] == wo and sel["ncr_ctx"]["src"] == "MANUAL"
    r = c.post(f"{B}/results/start", json={"wo_seq": wo}).json()
    d = c.get(f"{B}/main").json()
    assert d["selected"]["result"]["result_no"] == r["result_no"] and d["selected"]["buttons"]["close"]["enabled"] is True
    assert d["workers"]["target"] == "result" and d["open_cards"][0]["mine"] is True and d["head"]["my_open"]
    cut = next(p for p in d["selected"]["panels"] if p["panel_cd"] == "PP_CUT")
    assert cut["state"]["can_save"] is True and cut["state"]["progress"]["label"] == "절단"


def test_select_other_crew_forbidden(db, pop_login):  # 03 5.3 규칙 ④ 다른 작업반의 작업지시
    freeze(at(9))
    wo, _ = setup_wo(db, "TPM00002", crew="WC151-A")
    c = pop_login(FOREMAN)
    assert c.post(f"{B}/select", json={"wo_seq": wo}).status_code == 403
    assert c.get(f"{B}/main?wo={wo}").status_code == 404
