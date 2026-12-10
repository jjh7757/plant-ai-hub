"""재작업지시 (ERP 04 5.4.8절, 7.5·7.8절, 9.1절 IF-MES-08).

여는 곳 둘: 작업실적불량수량조회의 Jump와 부적합조회(`qc`)의 Jump. 부적합조회의 Jump는 실제 화면으로 시험한다.
"""

import json
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.integration.outbox import dispatch_due

from erp.modules.ifm.models import IfOutbox
from erp.modules.pd.models import PdProc, PdWorkorder
from erp.modules.qc.models import QcNcr
from erp.modules.sy.models import SyDataChangeLog
from tests.pj.projectkit import make_confirmed_project

from .plankit import (
    BAD_LIST, REWORK, PROD_IN_WAIT, add_wbs, make_plan, make_producible_item, make_workorders, mes02, mes_in, ok, recv_result, result_of,
    set_site, setup_mes, sys_ctx, wo_obj,
)  # noqa: F401

QC_NCR = "/api/v1/qc/FrmWQCNcrList"
D = "2027-01-12"


def labels(cols):
    return [c["label"] for c in cols if not c.get("hidden")]


def code_of(db, major, name):
    with db() as s:
        return code(major, name, session=s)


@pytest.fixture()
def env(admin, db):
    item = make_producible_item(db, "TRW-001")
    wos = make_workorders(admin, db, make_plan(admin, db, item, "10"))  # 10(P50), 20(P70, 최종)
    return {"item": item, "w1": wos[0], "w2": wos[1], "plan_seq": wos[0]["plan_seq"]}


def bad_row(c, wo, result_no, **cond):
    rows = ok(c.post(f"{BAD_LIST}/query", json={"cond": {"wc_seq": wo["wc_seq"], **cond}}))["sheets"]["list"]["rows"]
    return next(r for r in rows if r["result_no"] == result_no)


def init_from_bad(c, wo, result_no):
    row = bad_row(c, wo, result_no)
    return ok(c.post(f"{BAD_LIST}/jump/to_rework", json={"rows": [row]}))["init"]


def act(c, name, head, rows=None, status=200):
    r = c.post(f"{REWORK}/actions/{name}", json={"head": head, "sheets": {"steps": rows if rows is not None else []}, "rows": [], "params": {}})
    assert r.status_code == status, r.text
    return r.json()


def step(proc_seq, wc_seq, qty="2", n=None, **kw):
    return {"_state": "A", **({"step_no": n} if n else {}), "proc_seq": proc_seq, "wc_seq": wc_seq, "wo_qty": qty, "work_date": D, **kw}


def reworks_of(db, orig_wo_seq):
    with db() as s:
        return [{c.name: getattr(w, c.name) for c in PdWorkorder.__table__.columns}
                for w in s.scalars(select(PdWorkorder).where(PdWorkorder.orig_wo_seq == orig_wo_seq).order_by(PdWorkorder.step_no, PdWorkorder.wo_seq))]


def mes08(db, wo_no=None):
    with db() as s:
        out = []
        for o in s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-08").order_by(IfOutbox.outbox_seq)):
            if wo_no and o.if_key != wo_no:
                continue
            out.append({"if_key": o.if_key, "payload": json.loads(o.payload), "sec_grade": o.sec_grade, "src_seq": o.src_seq, "state": o.state})
        return out


@pytest.fixture()
def bad(admin, db, env, mes_in):
    recv_result(mes_in, env["w1"], "WR202701120001", good="8", bad="2", work_date="2027-01-12")
    return env


# ---------------------------------------------------------------- 정의

def test_definition_matches_design(admin):  # 5.4.8 머리·시트·버튼
    d = admin.get(f"{REWORK}/def").json()["def"]
    assert d["kind"] == "처리" and d["buttons"] == []
    assert labels(d["head"]["fields"]) == ["원작업지시번호", "원부적합번호", "제품명", "프로젝트번호", "호기품명", "WBS"]
    assert labels(d["sheets"][0]["columns"]) == ["순서", "공정", "워크센터", "지시수량", "작업예정일", "비고"]
    assert [a["label"] for a in d["actions"]] == ["기본공정가져오기", "재작업지시생성"]
    assert d["sheets"][0]["id"] == "steps"


# ---------------------------------------------------------------- 불량 실적에서 열기

def test_default_rows_are_orig_process_and_following_inspection_processes(admin, db, bad):  # 5.4.8 기본 공정: 원작업지시의 공정과 그 뒤의 검사 공정
    w1 = bad["w1"]
    init = init_from_bad(admin, w1, "WR202701120001")
    assert init["head"]["orig_wo_seq"] == w1["wo_seq"] and init["head"]["rest_qty"] == "2" and init["sheets"] == {}
    rows = act(admin, "load_default", init["head"])["rows"]["steps"]  # 시연 seed의 P70(비파괴검사)은 공정검사여부가 켜진 공정이다
    assert [(r["step_no"], r["proc_cd"], r["wc_cd"], r["wo_qty"]) for r in rows] == [(1, "P50", "WC150", "2"), (2, "P70", "WC170", "2")]
    assert rows[0]["proc_seq"] == w1["proc_seq"] and rows[0]["wc_seq"] == w1["wc_seq"]
    with sys_ctx(), db() as s:  # 검사 공정이 아니면 원작업지시의 공정만 나온다
        s.get(PdProc, bad["w2"]["proc_seq"]).is_proc_insp = False
    assert [r["proc_cd"] for r in act(admin, "load_default", init["head"])["rows"]["steps"]] == ["P50"]
    with sys_ctx(), db() as s:
        s.get(PdProc, bad["w2"]["proc_seq"]).is_proc_insp = True
    # 이미 입력한 공정이 있으면 다시 가져오지 않는다
    act(admin, "load_default", init["head"], rows=[{**rows[0]}], status=409)


def test_create_from_defect_result_makes_rework_workorders_and_if_mes_08(admin, db, bad):  # 5.4.8 생성, 6.3 칼럼, 9.1 IF-MES-08
    w1, w2 = bad["w1"], bad["w2"]
    init = init_from_bad(admin, w1, "WR202701120001")
    out = act(admin, "create", init["head"], [step(w1["proc_seq"], w1["wc_seq"], "2", 1, remark="용접 보수"),
                                              step(w2["proc_seq"], w2["wc_seq"], "2", 2)])
    assert len(out["result"]["wo_seqs"]) == 2
    rows = reworks_of(db, w1["wo_seq"])
    assert [r["step_no"] for r in rows] == [1, 2] and [r["proc_seq"] for r in rows] == [w1["proc_seq"], w2["proc_seq"]]
    for r in rows:  # 같은 생산계획 아래 작업구분 재작업, 원부적합 없음, 최종 공정 아님
        assert r["work_kind"] == code_of(db, "6011", "재작업") and r["plan_seq"] == bad["plan_seq"] and r["orig_wo_seq"] == w1["wo_seq"]
        assert r["ncr_seq"] is None and r["is_last_proc"] is False and r["wo_qty"] == Decimal(2)
        assert r["status"] == code_of(db, "6012", "작성") and r["is_stopped"] is False and r["item_seq"] == bad["item"]
        assert r["mes_status"] == code_of(db, "6014", "미전송") and r["mes_notice_seq"] == 1 and r["work_date"] == date(2027, 1, 12)
        assert r["routing_seq"] == w1["routing_seq"] and r["biz_unit_seq"] == w1["biz_unit_seq"] and r["sec_grade"] == w1["sec_grade"]
    assert rows[0]["wc_seq"] == w1["wc_seq"] and rows[1]["wc_seq"] == w2["wc_seq"] and rows[0]["wo_no"] != rows[1]["wo_no"]
    # IF-MES-08: IF-MES-02의 키 전부 + orig_wo_no + ncr_no
    msgs = mes08(db)
    assert [m["if_key"] for m in msgs] == [r["wo_no"] for r in rows]
    p = msgs[0]["payload"]
    base = mes02(db, w1["wo_no"])[0]["payload"]
    assert set(p) == set(base) | {"orig_wo_no", "ncr_no"}
    assert p["orig_wo_no"] == w1["wo_no"] and p["ncr_no"] is None and p["work_kind"] == code_of(db, "6011", "재작업") and p["status"] == "작성"
    assert p["seq_no"] == 1 and p["step_no"] == 1 and p["is_last_proc"] is False and p["wo_qty"] == "2" and p["unit_cd"] == "EA"
    assert p["item_no"] == "TRW-001" and p["proc_cd"] == "P50" and p["wc_cd"] == "WC150" and p["plan_no"] == base["plan_no"] and p["wo_no"] == rows[0]["wo_no"]
    assert msgs[1]["payload"]["step_no"] == 2 and msgs[1]["payload"]["proc_cd"] == "P70"
    assert base["unit_cd"] == "EA"  # 5 IF-MES-02 본문의 unit_cd는 늘 품목의 기준단위 코드다
    # 비고는 변경내역에 남는다
    with db() as s:
        logs = list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "pd_workorder", SyDataChangeLog.work_kind == "재작업지시")))
        assert len(logs) == 1 and "용접 보수" in logs[0].changes
    # 작업실적불량수량조회가 재작업지시수량·잔량을 센다
    r = bad_row(admin, w1, "WR202701120001")
    assert r["rework_qty"] == "2" and r["rest_qty"] == "0"


def test_mes_receives_on_rework_orders_path_and_response_marks_status(admin, db, bad):  # 9.1 IF-MES-08 주소 /if/v1/mes/rework-orders, 응답 반영
    calls = setup_mes(db)
    w1 = bad["w1"]
    init = init_from_bad(admin, w1, "WR202701120001")
    out = act(admin, "create", init["head"], [step(w1["proc_seq"], w1["wc_seq"], "1", 1)])
    with sys_ctx():
        dispatch_due()
    sent = [c for c in calls if c[0] == "/if/v1/mes/rework-orders"]
    assert len(sent) == 1 and sent[0][1]["wo_no"] == out["result"]["wo_nos"][0] and sent[0][1]["orig_wo_no"] == w1["wo_no"]
    assert wo_obj(db, out["result"]["wo_seqs"][0])["mes_status"] == code_of(db, "6014", "수신확인")
    # 422 ncr_state 같은 업무 거절은 오류로 남고 다시 보내지 않는다
    import httpx

    setup_mes(db, lambda req: httpx.Response(422, json={"code": "ncr_state"}))
    init = init_from_bad(admin, w1, "WR202701120001")
    out2 = act(admin, "create", init["head"], [step(w1["proc_seq"], w1["wc_seq"], "1", 1)])
    with sys_ctx():
        dispatch_due()
    assert wo_obj(db, out2["result"]["wo_seqs"][0])["mes_status"] == code_of(db, "6014", "오류")


def test_quantity_limit_and_row_checks(admin, db, bad):  # 5.4.8 시트 필수·수량, 잔량
    w1 = bad["w1"]
    head = init_from_bad(admin, w1, "WR202701120001")["head"]
    r = act(admin, "create", head, [step(w1["proc_seq"], w1["wc_seq"], "3", 1)], status=422)
    assert r["errors"][0]["field"] == "wo_qty" and "잔량" in r["errors"][0]["message"]
    r = act(admin, "create", head, [step(w1["proc_seq"], w1["wc_seq"], "0", 1)], status=422)
    assert r["errors"][0]["field"] == "wo_qty"
    r = act(admin, "create", head, [step(None, w1["wc_seq"], "1", 1)], status=422)
    assert r["errors"][0]["field"] == "proc_seq"
    r = act(admin, "create", head, [step(w1["proc_seq"], None, "1", 1)], status=422)
    assert r["errors"][0]["field"] == "wc_seq"
    r = act(admin, "create", head, [step(w1["proc_seq"], w1["wc_seq"], "1", 1), step(w1["proc_seq"], w1["wc_seq"], "1", 1)], status=422)
    assert r["errors"][0]["field"] == "step_no"
    r = act(admin, "create", head, [{**step(w1["proc_seq"], w1["wc_seq"], "1", 1), "work_date": None}], status=422)
    assert r["errors"][0]["field"] == "work_date"
    assert act(admin, "create", head, [], status=422)["code"] == "invalid"
    assert reworks_of(db, w1["wo_seq"]) == [] and mes08(db) == []


def test_no_rest_or_wrong_origin_is_refused(admin, db, bad, mes_in):  # 5.4.8 불량 실적에서만 연다(불량수량·잔량), 서버가 머리를 믿지 않는다
    w1, w2 = bad["w1"], bad["w2"]
    head = init_from_bad(admin, w1, "WR202701120001")["head"]
    act(admin, "create", head, [step(w1["proc_seq"], w1["wc_seq"], "2", 1)])
    act(admin, "create", head, [step(w1["proc_seq"], w1["wc_seq"], "1", 1)], status=409)  # 잔량 0
    act(admin, "load_default", head, status=409)
    recv_result(mes_in, w1, "WR202701120002", good="10", bad="0", work_date="2027-01-12")
    ok_res = result_of(db, "WR202701120002")
    clean = {**head, "src_result_seq": ok_res["result_seq"]}  # 불량수량이 없는 실적
    act(admin, "create", clean, [step(w1["proc_seq"], w1["wc_seq"], "1", 1)], status=409)
    other = {**head, "orig_wo_seq": w2["wo_seq"]}  # 다른 작업지시의 실적을 가리킴
    act(admin, "create", other, [step(w2["proc_seq"], w2["wc_seq"], "1", 1)], status=409)
    act(admin, "create", {"item_seq": 1}, [step(w1["proc_seq"], w1["wc_seq"], "1", 1)], status=422)  # 연 곳이 없다
    act(admin, "create", {**head, "ncr_seq": 1}, [step(w1["proc_seq"], w1["wc_seq"], "1", 1)], status=422)  # 둘 다


def test_rework_result_is_not_a_prod_in_target_and_completes_on_proc_done(admin, db, bad, mes_in):  # 5.4.8 마지막 문장·7.5, 7.8 재작업은 공정 완료만, IF-MES-02(완료)
    w1 = bad["w1"]
    head = init_from_bad(admin, w1, "WR202701120001")["head"]
    out = act(admin, "create", head, [step(bad["w2"]["proc_seq"], bad["w2"]["wc_seq"], "2", 1)])  # 최종 공정과 같은 공정으로도 재작업 가능
    rw = wo_obj(db, out["result"]["wo_seqs"][0])
    recv_result(mes_in, rw, "WR202701120003", good="2", work_date="2027-01-12")
    r = result_of(db, "WR202701120003")
    assert r["in_status"] is None
    rows = ok(admin.post(f"{PROD_IN_WAIT}/query", json={"cond": {}}))["sheets"]["list"]["rows"]
    assert "WR202701120003" not in {x["result_no"] for x in rows}
    assert wo_obj(db, rw["wo_seq"])["status"] == code_of(db, "6012", "완료")  # 재작업은 공정 완료 표시만 본다
    assert [m["payload"]["status"] for m in mes02(db, rw["wo_no"])][-1] == "완료"  # 그 뒤 변경은 IF-MES-02로 간다


def test_project_workorder_is_inherited(admin, db, mes_in):  # 5.4.8 같은 프로젝트·호기·WBS를 잇는다
    pjt = make_confirmed_project(admin, db, units=1)
    item = make_producible_item(db, "TRW-PJ1")
    wbs = add_wbs(db, pjt.pjt_seq)
    pw = make_workorders(admin, db, make_plan(admin, db, item, "6", pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[0], wbs_key=wbs))
    recv_result(mes_in, pw[0], "WR202701120011", good="5", bad="1", work_date="2027-01-12")
    init = init_from_bad(admin, pw[0], "WR202701120011")
    assert init["head"]["pjt_seq"] == pjt.pjt_seq and init["head"]["unit_seq"] == pjt.unit_seqs[0] and init["head"]["wbs_key"] == wbs
    out = act(admin, "create", init["head"], [step(pw[0]["proc_seq"], pw[0]["wc_seq"], "1", 1)])
    rw = wo_obj(db, out["result"]["wo_seqs"][0])
    assert (rw["pjt_seq"], rw["unit_seq"], rw["wbs_key"]) == (pjt.pjt_seq, pjt.unit_seqs[0], wbs)
    p = mes08(db)[0]["payload"]
    assert p["pjt_no"] == pjt.pjt_no and p["unit_no"] and p["wbs_key"] == wbs and p["wbs_name"] == "시험 작업" and p["sec_grade"] is not None
    q = ok(admin.post(f"{REWORK}/query", json={"cond": {}, "key": {"orig_wo_seq": pw[0]["wo_seq"], "src_result_seq": result_of(db, "WR202701120011")["result_seq"]}}))
    assert q["head"]["pjt_cd"] == pjt.pjt_no and q["head"]["orig_wo_no"] == pw[0]["wo_no"] and q["head"]["rest_qty"] == "0"


def test_needs_rw_permission(admin, db, bad, make_user, login_as):  # 8.1 작업실적관리 쓰기 권한
    make_user("viewer3", ["품질"])
    c = login_as("viewer3")
    head = init_from_bad(admin, bad["w1"], "WR202701120001")["head"]
    assert act(c, "create", head, [step(bad["w1"]["proc_seq"], bad["w1"]["wc_seq"], "1", 1)], status=403)
    assert act(c, "load_default", head, status=403)
    assert reworks_of(db, bad["w1"]["wo_seq"]) == []


# ---------------------------------------------------------------- 부적합에서 열기 (qc의 [재작업지시] Jump)

def make_ncr(db, wo, no="TNCR-RW1", *, disp="재작업", status="처리중", confirmed=True, qty="2", **kw):
    with sys_ctx(), db() as s:
        n = QcNcr(ncr_no=no, wo_seq=wo["wo_seq"], proc_seq=wo["proc_seq"], disp_kind=code("6035", disp, session=s),
                  status=code("6036", status, session=s), disp_confirmed=confirmed, qty=Decimal(qty), issue_date=date(2027, 1, 12),
                  pjt_seq=wo.get("pjt_seq"), unit_seq=wo.get("unit_seq"), wbs_key=wo.get("wbs_key"), biz_unit_seq=wo["biz_unit_seq"], **kw)
        s.add(n)
        s.flush()
        return n.ncr_seq


def ncr_head(c, ncr_seq):
    j = ok(c.post(f"{QC_NCR}/jump/to_rework", json={"rows": [{"ncr_seq": ncr_seq}]}))
    assert j["program_id"] == "FrmWPDRework"
    return j["init"]["head"]


def test_open_from_ncr_creates_linked_rework(admin, db, env):  # 5.4.8 부적합에서 열기(처리중 + 처리유형확정), 원작업지시 = 결함을 만든 작업지시, 9.1 원부적합번호
    w1, w2 = env["w1"], env["w2"]
    ncr = make_ncr(db, w1)
    head = ncr_head(admin, ncr)
    assert head["orig_wo_seq"] == w1["wo_seq"] and head["ncr_seq"] == ncr and head["ncr_no"] == "TNCR-RW1"
    rows = act(admin, "load_default", head)["rows"]["steps"]
    assert [r["proc_cd"] for r in rows] == ["P50", "P70"] and rows[0]["proc_seq"] == w1["proc_seq"] and rows[0]["wo_qty"] == "2"  # 대상수량
    out = act(admin, "create", head, [step(w1["proc_seq"], w1["wc_seq"], "2", 1), step(w2["proc_seq"], w2["wc_seq"], "2", 2)])
    made = reworks_of(db, w1["wo_seq"])
    assert len(made) == 2 and all(m["ncr_seq"] == ncr and m["orig_wo_seq"] == w1["wo_seq"] for m in made)
    assert mes08(db)[0]["payload"]["ncr_no"] == "TNCR-RW1" and mes08(db)[0]["payload"]["orig_wo_no"] == w1["wo_no"]
    with db() as s:
        assert s.get(QcNcr, ncr).rework_wo_seq == out["result"]["wo_seqs"][0]  # ERP가 채움(6.5절)
    # 이미 재작업지시가 있는 부적합은 다시 열지 못한다(Jump도 서버도 막는다)
    act(admin, "create", head, [step(w1["proc_seq"], w1["wc_seq"], "1", 1)], status=409)
    assert admin.post(f"{QC_NCR}/jump/to_rework", json={"rows": [{"ncr_seq": ncr}]}).status_code == 409


def test_ncr_conditions_are_checked_by_server(admin, db, env):  # 5.4.8 처리유형 재작업·보수, 상태 처리중, 처리유형확정 = 1, 원작업지시 = 부적합의 작업지시
    w1, w2 = env["w1"], env["w2"]
    ok_ncr = make_ncr(db, w1, "TNCR-RW2", disp="보수")
    head = ncr_head(admin, ok_ncr)  # 보수도 열린다
    s1 = [step(w1["proc_seq"], w1["wc_seq"], "1", 1)]
    for no, kw in (("TNCR-RW3", {"disp": "특채"}), ("TNCR-RW4", {"disp": "폐기"}), ("TNCR-RW5", {"status": "발행"}), ("TNCR-RW6", {"status": "종결"}),
                   ("TNCR-RW7", {"confirmed": False})):
        n = make_ncr(db, w1, no, **kw)
        act(admin, "create", {**head, "ncr_seq": n}, s1, status=409)  # 머리를 고쳐 보내도 서버가 DB에서 다시 본다
        act(admin, "load_default", {**head, "ncr_seq": n}, status=409)
    other = make_ncr(db, w2, "TNCR-RW8")
    act(admin, "create", {**head, "ncr_seq": other}, s1, status=409)  # 원작업지시가 부적합의 작업지시와 다르다
    act(admin, "create", {**head, "ncr_seq": 99999999}, s1, status=404)
    assert reworks_of(db, w1["wo_seq"]) == [] and mes08(db) == []
    act(admin, "create", head, s1)  # 맞는 부적합은 된다
    assert len(reworks_of(db, w1["wo_seq"])) == 1


def test_ncr_without_qty_defaults_to_original_quantity(admin, db, env):  # 5.4.8 기본 지시수량(대상수량이 없으면 원작업지시수량)
    ncr = make_ncr(db, env["w1"], "TNCR-RW9", qty="0")
    with sys_ctx(), db() as s:
        s.get(QcNcr, ncr).qty = None
    head = ncr_head(admin, ncr)
    assert act(admin, "load_default", head)["rows"]["steps"][0]["wo_qty"] == "10"


def test_same_day_repeated_creation_cannot_exceed_bad_qty(admin, db, bad):  # 5.4.8 잔량 = 불량수량 − 그 실적에 이어진 재작업지시수량 합(같은 날 반복 생성도 합산)
    w1 = bad["w1"]
    head = init_from_bad(admin, w1, "WR202701120001")["head"]
    assert head["rest_qty"] == "2"
    act(admin, "create", head, [step(w1["proc_seq"], w1["wc_seq"], "1", 1)])
    head2 = init_from_bad(admin, w1, "WR202701120001")["head"]
    assert head2["rest_qty"] == "1"
    act(admin, "create", head2, [step(w1["proc_seq"], w1["wc_seq"], "1", 1)])  # 같은 날 두 번째: 수량이 앞과 같아도 합산한다
    r = admin.post(f"{BAD_LIST}/jump/to_rework", json={"rows": [bad_row(admin, w1, "WR202701120001")]})
    assert r.status_code == 409  # 잔량 0
    act(admin, "create", head, [step(w1["proc_seq"], w1["wc_seq"], "1", 1)], status=409)  # 서버가 다시 읽어 막는다
    assert len(reworks_of(db, w1["wo_seq"])) == 2


def test_rejected_rework_can_be_canceled_and_ncr_reopened(admin, db, env):  # 9.1 IF-MES-08 거절(오류)된 재작업지시는 취소하고 부적합을 다시 연다
    import httpx

    w1 = env["w1"]
    ncr = make_ncr(db, w1, "TNCR-RJ1")
    head = ncr_head(admin, ncr)
    setup_mes(db, lambda req: httpx.Response(422, json={"code": "ncr_state"}))
    out = act(admin, "create", head, [step(w1["proc_seq"], w1["wc_seq"], "2", 1)])
    with sys_ctx():
        dispatch_due()
    wo_seq = out["result"]["wo_seqs"][0]
    assert wo_obj(db, wo_seq)["mes_status"] == code_of(db, "6014", "오류")
    wol = "/api/v1/pd/FrmWPDWorkOrderList"
    r = admin.post(f"{wol}/actions/cancel_rework", json={"rows": [{"wo_seq": w1["wo_seq"]}]})  # 재작업이 아닌 작업지시는 못 지운다
    assert r.json()["result"]["done"] == 0 and "재작업 작업지시가 아닙니다" in r.json()["result"]["failed"][0]
    r = admin.post(f"{wol}/actions/cancel_rework", json={"rows": [{"wo_seq": wo_seq}]})
    assert r.status_code == 200 and r.json()["result"]["done"] == 1, r.text
    assert wo_obj(db, wo_seq) is None
    # 부적합이 다시 열린다: 취소가 부적합의 재작업지시 연결(`rework_wo_seq`)을 비운다(`qc.services.clear_rework_link`).
    act(admin, "create", head, [step(w1["proc_seq"], w1["wc_seq"], "2", 1)])
    assert len(reworks_of(db, w1["wo_seq"])) == 1
    # MES가 받아들인(수신확인) 재작업 작업지시는 이 길로 지우지 못한다
    ok_wo = reworks_of(db, w1["wo_seq"])[0]["wo_seq"]
    r = admin.post(f"{wol}/actions/cancel_rework", json={"rows": [{"wo_seq": ok_wo}]})
    assert r.json()["result"]["done"] == 0 and "오류" in r.json()["result"]["failed"][0]


def test_rework_cancel_clears_ncr_link_so_jump_reopens(admin, db, env):  # 재작업지시취소가 부적합의 재작업지시 연결을 비우면 부적합조회 Jump가 다시 열린다
    import httpx

    w1 = env["w1"]
    ncr = make_ncr(db, w1, "TNCR-RJ2")
    head = ncr_head(admin, ncr)
    setup_mes(db, lambda req: httpx.Response(422, json={"code": "ncr_state"}))
    out = act(admin, "create", head, [step(w1["proc_seq"], w1["wc_seq"], "2", 1)])
    with sys_ctx():
        dispatch_due()
    wo_seq = out["result"]["wo_seqs"][0]
    with db() as s:
        assert s.get(QcNcr, ncr).rework_wo_seq == wo_seq
    r = admin.post("/api/v1/pd/FrmWPDWorkOrderList/actions/cancel_rework", json={"rows": [{"wo_seq": wo_seq}]})
    assert r.json()["result"]["done"] == 1, r.text
    with db() as s:
        assert s.get(QcNcr, ncr).rework_wo_seq is None
    ncr_head(admin, ncr)  # Jump가 다시 열린다


def test_jump_to_rework_ignores_dangling_link(admin, db, env):  # 이미 지워진 작업지시를 가리키는 연결은 없는 것으로 본다
    w1 = env["w1"]
    ncr = make_ncr(db, w1, "TNCR-RJ3")
    with db() as s:
        s.get(QcNcr, ncr).rework_wo_seq = 99999999
    ncr_head(admin, ncr)
    ncr2 = make_ncr(db, w1, "TNCR-RJ4")
    with db() as s:
        s.get(QcNcr, ncr2).rework_wo_seq = w1["wo_seq"]  # 남아 있는 작업지시를 가리키면 막는다
    assert admin.post(f"{QC_NCR}/jump/to_rework", json={"rows": [{"ncr_seq": ncr2}]}).status_code == 409
