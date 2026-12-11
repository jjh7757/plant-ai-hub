"""(1) 보류됐던 작업지시의 `mes_status`가 MES 수신으로 `수신확인`이 된다 (ERP 04 4.4·7.4절, 9.1절)
(2) PMS에서 이미 완료(100%)인 작업의 생산계획 확정·작업지시생성은 막지 않고 경고한다 (ERP 04 7.3·7.4절, 연동 계약 2.2절)."""

from datetime import date

import httpx
import pytest

from plant_common.codes import code, code_name

from tests.pj.pmskit import PROGRESS_PATH, make_period, pms_in, progress_body, prow  # noqa: F401
from tests.pj.projectkit import make_confirmed_project

from .plankit import (
    LABOR_PATH, PRODIN_PATH, RESULT_PATH, action, add_wbs, dispatch_mes, emp_no, labor_body, make_plan, make_producible_item, make_workorders,
    mes_in, prod_in_body, recv_result, result_body, set_wo, setup_mes, wo_obj, workorders,
)  # noqa: F401


def held_handler(req):
    return httpx.Response(200, json={"result": "ok", "processed": 0, "skipped": 0, "held": 1, "errors": [], "warnings": []})


def held_workorders(admin, db, item_no="TMR-001"):
    """IF-MES-02를 MES가 보류(`held`)로 받아 `전송`에 머문 작업지시 둘."""
    item = make_producible_item(db, item_no)
    wos = make_workorders(admin, db, make_plan(admin, db, item, "5"))
    setup_mes(db, held_handler)
    dispatch_mes(db)
    for w in wos:
        assert code_name(wo_obj(db, w["wo_seq"])["mes_status"]) == "전송"
    return wos


def status_of(db, wo):
    return code_name(wo_obj(db, wo["wo_seq"])["mes_status"])


def test_held_workorder_becomes_received_on_first_mes_result(admin, db, mes_in):  # 보류 → 전송 → IF-MES-03 수신 → 수신확인
    wos = held_workorders(admin, db)
    r = mes_in(RESULT_PATH, result_body(wos[0]["wo_no"], "WR202701050801", 1, good="5", proc_done=False))
    assert r.status_code == 200, r.text
    assert status_of(db, wos[0]) == "수신확인"
    assert status_of(db, wos[1]) == "전송"  # 다른 작업지시는 그대로


def test_error_and_unsent_workorders_are_left_alone(admin, db, mes_in):  # 오류·미전송은 건드리지 않는다
    wos = held_workorders(admin, db, "TMR-002")
    set_wo(db, wos[0]["wo_seq"], mes_status=code("6014", "오류"))
    set_wo(db, wos[1]["wo_seq"], mes_status=code("6014", "미전송"))
    for i, w in enumerate(wos):
        r = mes_in(RESULT_PATH, result_body(w["wo_no"], f"WR20270105090{i}", 1, good="1", proc_done=False))
        assert r.status_code == 200, r.text
    assert status_of(db, wos[0]) == "오류" and status_of(db, wos[1]) == "미전송"


def test_labor_and_prod_in_target_also_confirm_receipt(admin, db, mes_in):  # IF-MES-04·05도 그 작업지시를 가리키는 수신이다
    wos = held_workorders(admin, db, "TMR-003")
    no = "WR202701051001"
    assert mes_in(RESULT_PATH, result_body(wos[1]["wo_no"], no, 1, good="3")).status_code == 200
    assert status_of(db, wos[1]) == "수신확인"
    set_wo(db, wos[1]["wo_seq"], mes_status=code("6014", "전송"))
    assert mes_in(LABOR_PATH, labor_body(no, wos[1]["wo_no"], emp_no(db))).status_code == 200
    assert status_of(db, wos[1]) == "수신확인"
    set_wo(db, wos[1]["wo_seq"], mes_status=code("6014", "전송"))
    assert mes_in(PRODIN_PATH, prod_in_body(no, 2, "대상", wo_no=wos[1]["wo_no"])).status_code == 200
    assert status_of(db, wos[1]) == "수신확인"


# ---------------------------------------------------------------- PMS 완료 작업 경고

PERIOD = "2026-51W"


@pytest.fixture()
def pms_env(admin, db, pms_in):
    pjt = make_confirmed_project(admin, db, units=1)
    item = make_producible_item(db, "TMR-PMS")
    wbs = add_wbs(db, pjt.pjt_seq, "[2호기] 드럼 제작", "4.8")
    make_period(db, (pjt.pjt_seq,), PERIOD, date(2026, 12, 14))

    def report(rate):
        r = pms_in(PROGRESS_PATH, progress_body(pjt.pjt_no, PERIOD, [prow(wbs, rate)]))
        assert r.status_code == 200, r.text

    def plan(confirm=False):
        return make_plan(admin, db, item, "2", confirm=confirm, pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0], wbs_key=wbs)

    return {"report": report, "plan": plan}


def warns(res):
    return [w["warning"] for w in res["result"].get("warnings", [])]


def test_pms_done_wbs_warns_on_confirm_and_create_but_does_not_block(admin, db, pms_env):
    pms_env["report"](100)
    p = pms_env["plan"]()
    res = action(admin, "FrmWPDPlan", "confirm", [p])
    assert res["result"]["done"] == 1 and len(warns(res)) == 1  # 확정은 된다
    assert "4.8 [2호기] 드럼 제작" in warns(res)[0] and "이미 완료(100%)" in warns(res)[0] and "경고" in res["message"]
    res = action(admin, "FrmWPDPlan", "create_wo", [p])
    assert res["result"]["done"] == 1 and len(warns(res)) == 1
    assert len(workorders(db, p["plan_seq"])) == 2  # 작업지시도 만들어졌다


def test_incomplete_wbs_has_no_warning(admin, db, pms_env):
    pms_env["report"](60)
    p = pms_env["plan"]()
    res = action(admin, "FrmWPDPlan", "confirm", [p])
    assert res["result"]["done"] == 1 and warns(res) == [] and "경고" not in res["message"]
    res = action(admin, "FrmWPDPlan", "create_wo", [p])
    assert res["result"]["done"] == 1 and warns(res) == []


def test_never_reported_wbs_and_plain_plan_have_no_warning(admin, db, pms_env):
    p = pms_env["plan"]()  # PMS 진척을 받은 적 없는 작업
    assert warns(action(admin, "FrmWPDPlan", "confirm", [p])) == []
    item = make_producible_item(db, "TMR-PLAIN")
    q = make_plan(admin, db, item, "1", confirm=False)  # 프로젝트 없는 계획
    assert warns(action(admin, "FrmWPDPlan", "confirm", [q])) == []


def test_rework_on_pms_done_wbs_has_no_warning(admin, db, pms_env, mes_in):  # 완료 뒤 재작업은 정상: 경고하지 않는다
    from .test_FrmWPDRework import act, init_from_bad, step

    pms_env["report"](100)
    p = pms_env["plan"](confirm=True)
    wos = make_workorders(admin, db, p)
    recv_result(mes_in, wos[0], "WR202701120031", good="1", bad="1", work_date="2027-01-12")
    init = init_from_bad(admin, wos[0], "WR202701120031")
    out = act(admin, "create", init["head"], [step(wos[0]["proc_seq"], wos[0]["wc_seq"], "1", 1)])
    assert "경고" not in out["message"] and "warnings" not in out.get("result", {})
