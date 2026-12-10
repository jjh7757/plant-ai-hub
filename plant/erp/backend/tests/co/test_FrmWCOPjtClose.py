"""프로젝트제조결산처리(통합) 화면 (ERP 06 5.10절, 8절 권한). 단계 계산은 test_co_close_prep·calc·e2e가 본다."""

from sqlalchemy import select


from erp.modules.co import close_engine as ce
from erp.modules.co.models import CoCloseStep
from erp.modules.da.models import DaAccUnit

from tests.co import closekit as ck
from tests.co.costkit import system_ctx

P = "/api/v1/co/FrmWCOPjtClose"


def _acc(db) -> int:
    with db() as s:
        return s.scalars(select(DaAccUnit).where(DaAccUnit.acc_unit_cd == "A01")).one().acc_unit_seq


def test_def(admin):  # 5.10 머리·탭·열·버튼
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["cond"]] == ["회계단위", "원가연월", "전체선택"]
    assert [t["label"] for t in d["tabs"]] == ["1. 원가계산준비(마감 및 집계)", "2. 원가 계산"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "선택", "표준재고단가에적용", "결산처리명", "처리화면실행", "완료여부", "오류여부", "시작시간", "종료시간", "처리결과", "조회화면실행", "작업자"]
    assert {a["label"] for a in d["actions"]} == {"결산처리", "결산처리취소", "전월 배부방법 복사처리"}


def test_query_lists_fixed_steps(admin, db):
    r = admin.post(f"{P}/query", json={"cond": {"acc_unit_seq": _acc(db), "yyyymm": "202612"}})
    assert r.status_code == 200, r.text
    t1 = r.json()["sheets"]["tab1"]["rows"]
    assert t1[0]["step_name"] == "1. 원가계산 전 체크" and t1[0]["is_header"]
    assert [x["step_name"] for x in t1 if not x["is_header"]][:2] == ["1) 결산 전 데이터 체크", "2) 수불마감 처리 (1) 자재"]
    assert len(r.json()["sheets"]["tab2"]["rows"]) == len([d for d in ce.STEPS if d.tab == 2])


def test_run_records_error_and_cancel(admin, db):  # 5.10 실행·기록, 오류는 처리결과에 남고 응답은 200
    acc = _acc(db)
    cond = {"acc_unit_seq": acc, "yyyymm": "202612"}
    sheets = {"tab1": [{"_state": "U", "step_code": "T1_1_1_PRECHECK", "sel": True}, {"_state": "U", "step_code": "T1_1", "sel": True}]}
    r = admin.post(f"{P}/actions/run", json={"cond": cond, "sheets": sheets})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["error"]["step_code"] == "T1_1_1_PRECHECK" and "업무마감" in r.json()["message"]
    rows = admin.post(f"{P}/query", json={"cond": cond}).json()["sheets"]["tab1"]["rows"]
    pre = next(x for x in rows if x["step_code"] == "T1_1_1_PRECHECK")
    assert pre["is_error"] and "업무마감 5종" in pre["result_msg"] and pre["worker_nm"]
    with system_ctx(), db() as s:
        ck.close_month(s)
    r = admin.post(f"{P}/actions/run", json={"cond": cond, "sheets": sheets})
    assert r.json()["result"]["error"] is None, r.text
    r = admin.post(f"{P}/actions/cancel", json={"cond": cond, "sheets": sheets})
    assert r.status_code == 200 and r.json()["result"]["cleared"] == len(ce.RUN_STEPS)
    with db() as s:
        st = s.scalars(select(CoCloseStep).where(CoCloseStep.step_code == "T1_1_1_PRECHECK")).one()
        assert not st.is_done


def test_nothing_picked_is_422(admin, db):
    r = admin.post(f"{P}/actions/run", json={"cond": {"acc_unit_seq": _acc(db), "yyyymm": "202612"}, "sheets": {}})
    assert r.status_code == 422


def test_action_permission(make_user, login_as, db):  # 8절: [결산처리]는 Action권한, 회계 그룹은 읽기만
    make_user("tco_acct", ["회계"])
    c = login_as("tco_acct")
    d = c.get(f"{P}/def").json()
    assert d["auth"]["can_read"] and not d["auth"]["can_rw"]
    r = c.post(f"{P}/actions/run", json={"cond": {"acc_unit_seq": _acc(db), "yyyymm": "202612", "select_all": True}})
    assert r.status_code == 403
    make_user("tco_cost", ["원가"])
    c2 = login_as("tco_cost")
    r = c2.post(f"{P}/actions/run", json={"cond": {"acc_unit_seq": _acc(db), "yyyymm": "202612"},
                                          "sheets": {"tab1": [{"_state": "U", "step_code": "T1_1_1_PRECHECK", "sel": True}]}})
    assert r.status_code == 200, r.text


def test_jump_opens_view_screen(admin, db):
    acc = _acc(db)
    r = admin.post(f"{P}/jump/view_t1", json={"rows": [{"step_code": "T1_2_2_PRICE_MAT", "view_program": "FrmWCOPjtStockList",
                                                         "acc_unit_seq": acc, "yyyymm": "202612"}]})
    assert r.status_code == 200, r.text
    assert r.json()["program_id"] == "FrmWCOPjtStockList" and r.json()["cond"]["yyyymm_from"] == "202612"


