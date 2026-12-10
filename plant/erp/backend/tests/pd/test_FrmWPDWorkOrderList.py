"""작업지시조회 (ERP 04 5.3.4절, 7.1·7.4·7.8절, IF-MES-02 중단·완료)."""

from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from erp.modules.pd import plan_services as ps
from erp.modules.pd.models import PdWorkorder, PdWorkResult
from erp.modules.pj.models import PjAuth
from tests.pj.projectkit import make_confirmed_project

from .plankit import (
    WOL, action, add_result, dispatch_mes, make_plan, make_producible_item, make_workorders, mes02, ok, set_wo, setup_mes, sys_ctx,
    wo_obj,
)


@pytest.fixture()
def env(admin, db):
    pjt = make_confirmed_project(admin, db, units=2)
    item = make_producible_item(db, "TWO-001")
    return {"pjt": pjt, "item": item}


def query(c, **cond):
    return ok(c.post(f"{WOL}/query", json={"cond": cond}))["sheets"]["list"]["rows"]


def make_wos(admin, db, item, qty="10", **kw):
    plan = make_plan(admin, db, item, qty, **kw)
    return plan, make_workorders(admin, db, plan)


def test_definition_matches_design(admin):  # 5.3.4 버튼, 조회조건, 시트 항목
    d = admin.get(f"{WOL}/def").json()["def"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "중단", "작업예정일", "작업지시번호", "진행상태", "워크센터", "생산부서", "공정", "작업구분", "품목소분류", "제품명", "제품번호", "제품규격",
        "공정차수", "지시수량", "순서", "실적수량", "프로젝트번호", "호기품명", "WBS", "생산계획번호", "원작업지시번호", "MES전송상태", "MES배분워크센터"]
    assert [c["label"] for c in d["cond"]][1:] == [
        "작업예정일(부터)", "작업예정일(까지)", "작업지시번호", "진행상태", "워크센터", "생산부서", "공정", "작업구분", "제품명", "제품번호", "제품규격",
        "작업지시일(부터)", "작업지시일(까지)"]
    assert [c["label"] for c in d["cond_more"]] == ["프로젝트", "호기", "WBS", "MES전송상태"]
    assert d["buttons"] == ["query"]
    assert [a["label"] for a in d["actions"]] == ["중단", "중단취소", "재작업지시취소"]  # 마지막은 설계서에 없는 버튼(MES가 거절한 재작업 작업지시 치우기)
    assert [(j["label"], j["target"]) for j in d["jumps"]] == [("작업실적", "FrmWPDWorkResult"), ("자재출고요청", "FrmWPJMatOutReq")]


def test_query_columns_and_filters(admin, db, env):  # 5.3.4 조회
    pjt = env["pjt"]
    plan, wos = make_wos(admin, db, env["item"], "10", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0])
    other_plan, other = make_wos(admin, db, make_producible_item(db, "TWO-002", routing_cd="HWELD"), "3")
    rows = query(admin, wo_no=wos[0]["wo_no"])
    assert len(rows) == 1
    r = rows[0]
    assert r["wo_no"] == wos[0]["wo_no"] and r["status_nm"] == "작성" and r["work_kind_nm"] == "생산계획" and r["mes_status_nm"] == "미전송"
    assert r["wc_cd"] == "WC150" and r["proc_cd"] == "P50" and r["routing_cd"] == "CWELD" and r["item_no"] == "TWO-001"
    assert r["step_no"] == 10 and r["wo_qty"] == "10" and r["good_qty_sum"] == "0" and r["is_stopped"] is False
    assert r["pjt_cd"] == pjt.pjt_no and r["pj_unit_no"].endswith("-01") and r["plan_no"] == plan["plan_no"] and r["orig_wo_no"] is None
    assert r["mes_wc_cd"] is None and r["class_nm"] == "강관" and r["spec"] == "시험 규격" and r["prod_dept_nm"]
    assert [x["step_no"] for x in query(admin, item_no="TWO-001")] == [10, 20]
    assert len(query(admin, item_name="시험 제작품 TWO-002")) == 1 and query(admin, item_no="TWO-002")[0]["routing_cd"] == "HWELD"
    assert len(query(admin, pjt_seq=pjt.pjt_seq)) == 2 and len(query(admin, unit_seq=pjt.unit_seqs[1])) == 0
    assert len(query(admin, work_date_from="2027-01-10", work_date_to="2027-01-15", item_no="TWO-001")) == 1  # 마지막 공정만
    assert len(query(admin, status=code("6012", "완료"), item_no="TWO-001")) == 0
    assert len(query(admin, mes_status=code("6014", "미전송"), item_no="TWO-00")) == 3
    assert len(query(admin, wc_seq=wos[1]["wc_seq"], item_no="TWO-001")) == 1 and len(query(admin, work_kind=code("6011", "재작업"))) == 0
    assert other and other_plan


def test_stop_and_unstop_send_if_mes_02(admin, db, env):  # 5.3.4 [중단]·[중단취소] → IF-MES-02 중단 여부
    plan, wos = make_wos(admin, db, env["item"], "10")
    rows = query(admin, item_no="TWO-001")
    res = action(admin, "FrmWPDWorkOrderList", "stop", rows[:1])
    assert res["result"]["changed"] == 1 and wo_obj(db, wos[0]["wo_seq"])["is_stopped"] is True
    assert wo_obj(db, wos[1]["wo_seq"])["is_stopped"] is False  # 고른 작업지시만
    n = [m["payload"] for m in mes02(db, wos[0]["wo_no"], "대기")]
    assert n[-1]["is_stopped"] is True and n[-1]["seq_no"] == 2 and n[-1]["status"] == "작성"
    again = action(admin, "FrmWPDWorkOrderList", "stop", rows[:1])
    assert again["result"]["changed"] == 0 and again["result"]["same"] == 1  # 이미 중단
    assert query(admin, wo_no=wos[0]["wo_no"])[0]["is_stopped"] is True
    action(admin, "FrmWPDWorkOrderList", "unstop", rows[:1])
    assert wo_obj(db, wos[0]["wo_seq"])["is_stopped"] is False
    assert [m["payload"]["is_stopped"] for m in mes02(db, wos[0]["wo_no"], "대기")] == [False] and mes02(db, wos[0]["wo_no"], "대기")[-1]["payload"]["seq_no"] == 3
    assert admin.post(f"{WOL}/actions/stop", json={"rows": []}).status_code == 422
    assert action(admin, "FrmWPDWorkOrderList", "stop", [{"wo_seq": 999999}])["result"]["failed"]
    assert plan


def test_stop_needs_rw_and_project_permission(admin, db, env, make_user, login_as):  # 8.1 권한, 7.1 프로젝트 권한
    pjt = env["pjt"]
    plan, wos = make_wos(admin, db, env["item"], "4", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0])
    make_user("pd_wol_q", ["품질"])
    c = login_as("pd_wol_q")
    assert c.post(f"{WOL}/actions/stop", json={"rows": [{"wo_seq": wos[0]["wo_seq"]}]}).status_code == 403  # [생산] 주간생산계획은 품질 읽기
    assert "stop" not in [a["id"] for a in c.get(f"{WOL}/def").json()["def"]["actions"]]
    make_user("pd_wol_p", ["생산"])
    c = login_as("pd_wol_p")
    assert query(c, item_no="TWO-001") == []  # 프로젝트 권한이 없으면 행이 보이지 않는다
    res = action(c, "FrmWPDWorkOrderList", "stop", [{"wo_seq": wos[0]["wo_seq"]}])["result"]
    assert res["changed"] == 0 and "권한" in res["failed"][0]
    with sys_ctx(), db() as s:
        from erp.modules.sy.models import SyUser

        s.add(PjAuth(pjt_seq=pjt.pjt_seq, emp_seq=s.scalars(select(SyUser).where(SyUser.user_id == "pd_wol_p")).one().emp_seq))
    assert len(query(c, item_no="TWO-001")) == 2
    assert action(c, "FrmWPDWorkOrderList", "stop", [{"wo_seq": wos[0]["wo_seq"]}])["result"]["changed"] == 1


def test_jump_to_matout_for_project_workorders(admin, db, env):  # 5.3.4·4.2 프로젝트 작업지시는 02 프로젝트자재출고요청입력으로
    pjt = env["pjt"]
    plan, wos = make_wos(admin, db, env["item"], "4", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[1])
    r = ok(admin.post(f"{WOL}/jump/to_matout", json={"rows": [{"wo_seq": wos[0]["wo_seq"]}]}))
    assert r["program_id"] == "FrmWPJMatOutReq"
    row = r["init"]["sheets"]["items"][0]
    assert (row["pjt_seq"], row["unit_seq"], row["wo_seq"], row["wo_no"]) == (pjt.pjt_seq, pjt.unit_seqs[1], wos[0]["wo_seq"], wos[0]["wo_no"])
    assert r["init"]["head"]["req_date"] and r["init"]["head"]["biz_unit_seq"]
    # 표준품은 자재출고입력(2차)이라 막는다
    _, std = make_wos(admin, db, env["item"], "2")
    res = admin.post(f"{WOL}/jump/to_matout", json={"rows": [{"wo_seq": std[0]["wo_seq"]}]})
    assert res.status_code == 409 and "표준품" in res.json()["message"]
    other = make_confirmed_project(admin, db, units=1)
    _, wos2 = make_wos(admin, db, env["item"], "2", pjt_seq=other.pjt_seq, unit_seq=other.unit_seqs[0])
    res = admin.post(f"{WOL}/jump/to_matout", json={"rows": [{"wo_seq": wos[0]["wo_seq"]}, {"wo_seq": wos2[0]["wo_seq"]}]})
    assert res.status_code == 409
    assert admin.post(f"{WOL}/jump/to_matout", json={"rows": []}).status_code == 409


def test_jump_to_work_result_opens_new_document(admin, db, env):  # 5.3.4 [작업실적]: 고른 작업지시로 작업실적입력을 연다
    _, wos = make_wos(admin, db, env["item"], "4")
    r = ok(admin.post(f"{WOL}/jump/to_result", json={"rows": [{"wo_seq": wos[1]["wo_seq"]}, {"wo_seq": wos[0]["wo_seq"]}]}))
    assert r["program_id"] == "FrmWPDWorkResult"
    assert r["init"]["head"]["work_date"] and r["init"]["head"]["wc_seq"] == wos[1]["wc_seq"] and r["init"]["head"]["biz_unit_cd"] == "P1"
    assert [x["wo_no"] for x in r["init"]["sheets"]["sheet1"]] == [wos[1]["wo_no"], wos[0]["wo_no"]]


# ---------------------------------------------------------------- 작업지시 완료와 되돌림 (7.8)

def refresh(db, wo_seq):
    with sys_ctx(), db() as s:
        return ps.refresh_completion(s, s.get(PdWorkorder, wo_seq))


def test_completion_of_inner_process(admin, db, env):  # 7.8 최종 공정이 아닌 작업지시: 양품 누계 ≥ 지시수량 그리고 공정 완료 표시
    plan, wos = make_wos(admin, db, env["item"], "10")
    w = wos[0]
    set_wo(db, w["wo_seq"], good_qty_sum=Decimal(10))
    assert refresh(db, w["wo_seq"]) is None  # 공정 완료 표시가 없다
    set_wo(db, w["wo_seq"], is_proc_done=True, good_qty_sum=Decimal(9))
    assert refresh(db, w["wo_seq"]) is None  # 양품이 모자란다(불량으로 끝낸 작업지시는 작성에 둔다)
    set_wo(db, w["wo_seq"], good_qty_sum=Decimal(10))
    assert refresh(db, w["wo_seq"]) == "완료"
    assert wo_obj(db, w["wo_seq"])["status"] == code("6012", "완료") and wo_obj(db, w["wo_seq"])["mes_status"] == code("6014", "미전송")
    n = mes02(db, w["wo_no"], "대기")[-1]["payload"]
    assert n["status"] == "완료" and n["seq_no"] == 2
    assert refresh(db, w["wo_seq"]) is None  # 이미 완료
    # 완료 되돌림: 실적 취소로 양품 누계가 줄면 작성으로 되돌리고 IF-MES-02(작성)
    set_wo(db, w["wo_seq"], good_qty_sum=Decimal(4), is_proc_done=False)
    assert refresh(db, w["wo_seq"]) == "작성"
    n = mes02(db, w["wo_no"], "대기")[-1]["payload"]
    assert wo_obj(db, w["wo_seq"])["status"] == code("6012", "작성") and n["status"] == "작성" and n["seq_no"] == 3
    calls = setup_mes(db)
    dispatch_mes(db)
    assert [c[1]["status"] for c in calls if c[1]["wo_no"] == w["wo_no"]] == ["작성"]  # 같은 키의 옛 통지는 대기열이 취소하고 마지막 값만 나간다
    assert plan


def test_completion_of_last_process_needs_prod_in(admin, db, env):  # 7.8 최종 공정은 생산입고 누계 ≥ 지시수량까지
    plan, wos = make_wos(admin, db, env["item"], "10")
    last = wos[1]
    set_wo(db, last["wo_seq"], good_qty_sum=Decimal(10), is_proc_done=True)
    assert refresh(db, last["wo_seq"]) is None
    rid = add_result(db, last["wo_seq"], good="10", no="WR202701050020")
    with sys_ctx(), db() as s:
        s.get(PdWorkResult, rid).in_qty = Decimal(6)
    assert refresh(db, last["wo_seq"]) is None  # 입고 누계 6 < 10
    with sys_ctx(), db() as s:
        s.get(PdWorkResult, rid).in_qty = Decimal(10)
    assert refresh(db, last["wo_seq"]) == "완료"
    with sys_ctx(), db() as s:  # 입고된 실적이 취소되면 되돌린다
        s.get(PdWorkResult, rid).is_canceled = True
    assert refresh(db, last["wo_seq"]) == "작성"


def test_completion_of_rework_ignores_quantity(admin, db, env):  # 7.8 재작업 작업지시는 공정 완료 표시만
    plan, wos = make_wos(admin, db, env["item"], "10")
    w = wos[0]
    with sys_ctx(), db() as s:
        s.get(PdWorkorder, w["wo_seq"]).work_kind = code("6011", "재작업", session=s)
    assert refresh(db, w["wo_seq"]) is None
    set_wo(db, w["wo_seq"], is_proc_done=True)
    assert refresh(db, w["wo_seq"]) == "완료"
    assert code_name(wo_obj(db, w["wo_seq"])["status"]) == "완료"


def test_completed_workorder_row_shows_status_and_quantity(admin, db, env):  # 5.3.4 진행상태·실적수량 열
    plan, wos = make_wos(admin, db, env["item"], "10")
    set_wo(db, wos[0]["wo_seq"], good_qty_sum=Decimal("10"), is_proc_done=True, mes_wc_cd="WC151")
    refresh(db, wos[0]["wo_seq"])
    r = query(admin, wo_no=wos[0]["wo_no"])[0]
    assert r["status_nm"] == "완료" and r["good_qty_sum"] == "10" and r["mes_wc_cd"] == "WC151"
    assert len(query(admin, status=code("6012", "완료"), item_no="TWO-001")) == 1
