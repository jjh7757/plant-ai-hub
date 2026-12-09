"""최종검사관리 (ERP 04 5.5.3절, 7.7절): 합격 저장 조건, 자동입고, 저장 = 확정."""

from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.pd import services as pd_services
from erp.modules.pd.models import PdWorkcenter, PdWorkResult
from erp.modules.qc.models import QcFinalInsp, QcInspReq
from tests.pd.plankit import make_plan, make_producible_item, make_workorders, set_site

from .qckit import add_insp, add_ncr, final_req, pass_all_proc_inspections, proj_wos, sysc

P = "/api/v1/qc/FrmWQCFinalInsp"
MOD = "erp.modules.qc.screens.FrmWQCFinalInsp"


@pytest.fixture()
def env(admin, db):
    return proj_wos(admin, db, "TF1")


@pytest.fixture()
def fr(env, db):
    return final_req(db, env, "P70", good="2")


def j(name):
    return code("6034", name)


def head(env, **kw):
    wo = env["wo"]["P70"]
    from tests.pd.plankit import dept_seq, emp_seq

    return {"biz_unit_seq": wo["biz_unit_seq"], "insp_date": "2027-01-10", "insp_dept_seq": dept_seq_of(), "inspector_seq": emp_of(), **kw}


_cache = {}


def dept_seq_of():
    return _cache["dept"]


def emp_of():
    return _cache["emp"]


@pytest.fixture(autouse=True)
def _people(db):
    from tests.pd.plankit import dept_seq, emp_seq

    with db() as s:
        _cache["dept"], _cache["emp"] = dept_seq(s), emp_seq(s)


def row(fr, qty="2", ok=None, fail="0", judge="합격", **kw):
    r = {"_state": "A", "insp_req_seq": fr["req_seq"], "insp_qty": qty, "pass_qty": ok if ok is not None else qty, "fail_qty": fail, "judge": j(judge)}
    r.update(kw)
    return r


def save(c, env, rows, results=(), **hkw):
    return c.post(f"{P}/save", json={"head": head(env, **hkw), "sheets": {"items": rows, "results": list(results)}})


def doc(c, insp_seq):
    return c.post(f"{P}/query", json={"cond": {}, "key": {"insp_seq": insp_seq}}).json()


def stored(db, insp_seq):
    with db() as s:
        o = s.get(QcFinalInsp, (insp_seq, 1))
        s.expunge(o)
        return o


def test_definition_matches_design(admin):  # 5.5.3 머리·시트·아래 탭 둘
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "최종검사관리" and d["buttons"] == ["new", "query", "save", "delete_row", "delete"]
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == ["사업단위", "검사일", "최종검사번호", "검사부서", "검사자", "특이사항"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "검사의뢰번호", "작업지시번호", "실적번호", "품명", "품번", "의뢰수량", "검사수량", "합격수량", "불합격수량", "판정", "공정검사최종판정", "미결부적합수",
        "LotNo", "프로젝트번호", "호기품명", "불량유형", "불량원인", "비고"]
    assert [t["label"] for t in d["tabs"]] == ["검사항목", "공정검사"]
    assert d["sheets"][2]["editable"] is False and [c["label"] for c in d["sheets"][2]["columns"] if not c.get("hidden")] == [
        "작업지시번호", "공정코드", "공정", "공정검사최종판정"]


def test_pass_blocked_when_proc_judge_not_pass(admin, env, fr, db):  # 7.7 ① 공정검사 최종판정이 합격이 아니면 합격으로 저장할 수 없다
    r = save(admin, env, [row(fr)])
    assert r.status_code == 409 and "공정" in r.json()["message"] and "미완료" in r.json()["message"], r.text
    with db() as s:
        assert s.scalars(select(QcFinalInsp).where(QcFinalInsp.insp_req_seq == fr["req_seq"])).first() is None
        q = s.get(QcInspReq, fr["req_seq"])
        assert (q.insp_qty, q.insp_status) == (0, code("6030", "미검사"))


def test_fail_only_saves_even_when_blocked_and_keeps_snapshot(admin, env, fr, db):  # 7.7 불합격수량만이면 입고 대상이 아니라 막지 않는다. 저장 시점의 판정·미결 부적합 수를 남긴다
    add_ncr(db, env, "NCR-F-001", proc_cd="P50", status="처리중")
    r = save(admin, env, [row(fr, "2", ok="0", fail="2", judge="불합격")])
    assert r.status_code == 200, r.text
    o = stored(db, r.json()["key"]["insp_seq"])
    assert (o.pass_qty, o.fail_qty, o.open_ncr_cnt, o.wo_seq, o.result_seq) == (0, 2, 1, fr["wo"]["wo_seq"], fr["result_seq"])
    assert o.proc_insp_judge == j("불합격")  # 미결 부적합 → 불합격
    assert (o.pjt_seq, o.unit_seq, o.item_seq) == (env["pjt"].pjt_seq, env["pjt"].unit_seqs[0], fr["wo"]["item_seq"])
    assert db_req(db, fr)["insp_status"] == code("6030", "불합격")
    d = doc(admin, r.json()["key"]["insp_seq"])
    got = d["sheets"]["items"]["rows"][0]
    assert got["proc_insp_judge_nm"] == "불합격" and got["open_ncr_cnt"] == 1 and got["wo_no"] == fr["wo"]["wo_no"] and got["result_no"] == "WR202701050101"


def db_req(db, fr):
    with db() as s:
        q = s.get(QcInspReq, fr["req_seq"])
        return {"insp_qty": q.insp_qty, "insp_status": q.insp_status}


def test_pass_saved_when_all_procs_pass_and_no_open_ncr(admin, env, fr, db):  # 7.7 공정검사 최종판정이 모두 합격이고 미결 부적합이 없으면 합격으로 저장된다
    pass_all_proc_inspections(db, env)
    r = save(admin, env, [row(fr)])
    assert r.status_code == 200, r.text
    o = stored(db, r.json()["key"]["insp_seq"])
    assert (o.pass_qty, o.fail_qty, o.judge, o.proc_insp_judge, o.open_ncr_cnt) == (2, 0, j("합격"), j("합격"), 0)
    assert o.insp_no and o.prod_in_seq is None  # 자동입고 조건이 아니면(생산사업장별생산품목 자동입고 꺼짐) 입고하지 않는다
    assert db_req(db, fr)["insp_status"] == code("6030", "합격")
    d = doc(admin, o.insp_seq)
    assert [(x["wo_no"], x["proc_cd"], x["judge_nm"]) for x in d["sheets"]["procs"]["rows"]] == [
        (env["wo"]["P50"]["wo_no"], "P50", "합격"), (env["wo"]["P70"]["wo_no"], "P70", "합격")]  # 공정검사 탭


def test_open_ncr_blocks_pass(admin, env, fr, db):  # 7.7 ② 그 작업지시들에 걸린 미결 부적합
    pass_all_proc_inspections(db, env)
    add_ncr(db, env, "NCR-F-010", proc_cd="P50", status="재검사대기")
    r = save(admin, env, [row(fr)])
    assert r.status_code == 409 and "NCR-F-010" in r.json()["message"]
    with sysc(), db() as s:
        from erp.modules.qc.models import QcNcr

        s.scalars(select(QcNcr).where(QcNcr.ncr_no == "NCR-F-010")).one().status = code("6036", "종결", session=s)
    assert save(admin, env, [row(fr)]).status_code == 200  # 종결되면 풀린다


def test_standard_item_not_checked(admin, db):  # 7.7 표준품은 1, 2를 보지 않는다
    item = make_producible_item(db, "TF-STD")
    plan = make_plan(admin, db, item, "3")
    wos = make_workorders(admin, db, plan)
    env2 = {"wo": {"P70": wos[-1]}, "pjt": None}
    fr2 = final_req(db, {"wo": {"P70": wos[-1]}}, "P70", good="3", no="WR202701050301")
    r = admin.post(f"{P}/save", json={"head": head(env2), "sheets": {"items": [row(fr2, "3")], "results": []}})
    assert r.status_code == 200, r.text
    o = stored(db, r.json()["key"]["insp_seq"])
    assert (o.proc_insp_judge, o.open_ncr_cnt, o.pjt_seq) == (None, 0, None)
    assert doc(admin, o.insp_seq)["sheets"]["procs"]["rows"] == []


def test_pass_needs_final_pass_action(admin, env, fr, db, monkeypatch):  # 8.2 최종검사 합격 판정 기능권한(QC.FINAL.PASS)
    pass_all_proc_inspections(db, env)
    seen = []
    monkeypatch.setattr(f"{MOD}.action_allowed", lambda s, user, cd: seen.append(cd) or False)
    assert save(admin, env, [row(fr)]).status_code == 403 and seen == ["QC.FINAL.PASS"]
    assert save(admin, env, [row(fr, "2", ok="0", fail="2", judge="불합격")]).status_code == 200  # 불합격만이면 기능권한이 필요 없다
    monkeypatch.setattr(f"{MOD}.action_allowed", lambda s, user, cd: True)
    fr2 = final_req(db, env, "P50", good="1", no="WR202701050102")
    assert admin.post(f"{P}/save", json={"head": head(env), "sheets": {"items": [row(fr2, "1")], "results": []}}).status_code == 200


def test_quality_group_has_pass_action_by_seed(env, fr, db, make_user, login_as):  # 8.2 품질 그룹은 합격 판정 기능권한이 있다. 생산은 이 화면이 읽기만이라 저장 못 한다
    pass_all_proc_inspections(db, env)
    make_user("qc_final", ["품질"])
    with db() as s:
        from erp.modules.pj.models import PjAuth
        from erp.modules.hr.models import HrEmp
        from erp.modules.sy.models import SyUser

        emp = s.scalars(select(SyUser.emp_seq).where(SyUser.user_id == "qc_final")).one()
        s.add(PjAuth(pjt_seq=env["pjt"].pjt_seq, emp_seq=emp))
    q = login_as("qc_final")
    r = q.post(f"{P}/save", json={"head": head(env), "sheets": {"items": [row(fr)], "results": []}})
    assert r.status_code == 200, r.text
    make_user("prod_final", ["생산"])
    assert login_as("prod_final").post(f"{P}/save", json={"head": head(env), "sheets": {"items": [row(fr)], "results": []}}).status_code == 403


def test_project_permission_required(env, fr, db, make_user, login_as):  # 7.1 프로젝트 권한이 없으면 저장할 수 없다
    pass_all_proc_inspections(db, env)
    make_user("qc_noproj", ["품질"])
    r = login_as("qc_noproj").post(f"{P}/save", json={"head": head(env), "sheets": {"items": [row(fr)], "results": []}})
    assert r.status_code == 422 and "프로젝트 권한" in r.json()["errors"][0]["message"]


# ---------------------------------------------------------------- 자동입고 (7.5·7.7절)

@pytest.fixture()
def auto(env, fr, db):
    """자동입고 조건을 갖춘다: 생산사업장별생산품목 자동입고, 사내생산 워크센터. 공정검사는 모두 합격."""
    pass_all_proc_inspections(db, env)
    set_site(db, fr["wo"]["item_seq"], is_auto_in=True, is_final_insp=True)
    with sysc(), db() as s:
        wc = s.scalars(select(PdWorkcenter).where(PdWorkcenter.wc_cd == "WC150")).one()
        s.get(PdWorkResult, fr["result_seq"]).wc_seq = wc.wc_seq


def test_auto_in_called_with_pass_qty_and_keys_saved(admin, env, fr, auto, db, monkeypatch):  # 7.5 최종검사 합격 → 같은 트랜잭션에서 생산입고 생성 처리, 만든 키를 남긴다
    got = {}

    def fake(s, **kw):
        got.update(kw)
        return (41, 1)

    monkeypatch.setattr(pd_services, "create_prod_in", fake)
    r = save(admin, env, [row(fr, "2", ok="2")])
    assert r.status_code == 200, r.text
    k = r.json()["key"]["insp_seq"]
    assert got == {"result_seq": fr["result_seq"], "in_qty": Decimal("2"), "in_date": __import__("datetime").date(2027, 1, 10), "is_auto": True,
                   "final_insp_seq": k}
    o = stored(db, k)
    assert (o.prod_in_seq, o.prod_in_serl) == (41, 1)


def test_auto_in_blocked_by_business_rule_keeps_inspection(admin, env, fr, auto, db, monkeypatch):  # 마감 등 업무 사유로 막히면 입고대기로 두고 경고, 검사는 저장
    from plant_common.errors import Conflict

    def boom(s, **kw):
        raise Conflict("수불이 마감된 달입니다")

    monkeypatch.setattr(pd_services, "create_prod_in", boom)
    r = save(admin, env, [row(fr)])
    assert r.status_code == 200 and "입고대기" in r.json()["message"] and "마감" in r.json()["message"]
    o = stored(db, r.json()["key"]["insp_seq"])
    assert o.prod_in_seq is None and o.judge == j("합격")


@pytest.mark.parametrize("why", ["site_off", "env_off", "outsourced_wc", "fail_only"])
def test_auto_in_not_called_when_condition_off(admin, env, fr, auto, db, monkeypatch, why):  # 7.5 자동입고 조건: 설정·생산품목 자동입고여부·사내생산 워크센터·합격수량
    calls = []
    monkeypatch.setattr(pd_services, "create_prod_in", lambda s, **kw: calls.append(kw) or (1, 1))
    rows = [row(fr)]
    if why == "site_off":
        set_site(db, fr["wo"]["item_seq"], is_auto_in=False)
    elif why == "env_off":
        from tests.pu.pu_helpers import set_env

        set_env(db, "PD_AUTO_IN", "0")
    elif why == "outsourced_wc":
        with sysc(), db() as s:
            wc = s.scalars(select(PdWorkcenter).where(PdWorkcenter.wc_cd == "WC170")).one()
            s.get(PdWorkResult, fr["result_seq"]).wc_seq = wc.wc_seq
    else:
        rows = [row(fr, "2", ok="0", fail="2", judge="불합격")]
    assert save(admin, env, rows).status_code == 200 and calls == []


# ---------------------------------------------------------------- 저장 규칙

def test_quantity_rules_and_request_kind(admin, env, fr, db):  # 검사수량 한도·합불 일치, 최종검사 의뢰만
    assert save(admin, env, [row(fr, "3", ok="3")]).status_code == 422  # 의뢰수량 2 초과
    assert save(admin, env, [row(fr, "2", ok="1", fail="0")]).status_code == 422
    assert save(admin, env, [row(fr, "2", ok="2", judge="불합격")]).status_code == 422
    assert save(admin, env, [row({"req_seq": 999999})]).status_code == 422
    from tests.qc.qckit import D0  # noqa: F401
    from erp.modules.qc import services as qs
    from tests.lg.ledgerhelp import new_item

    with sysc(), db() as s:
        it = new_item(s, "TF-INC")
        incoming = qs.create_insp_req(s, insp_kind="수입검사", src_kind="PUDELV", src_seq=991, src_serl=1, item_seq=it.item_seq, req_qty=Decimal(1),
                                      biz_unit_seq=fr["wo"]["biz_unit_seq"])
    r = save(admin, env, [row({"req_seq": incoming}, "1")])
    assert r.status_code == 422 and "최종검사 의뢰가 아닙니다" in r.json()["errors"][0]["message"]


def test_confirmed_final_inspection_locked_and_numbered(admin, env, fr, db):  # 저장 = 확정(수입검사와 같다), 최종검사번호 채번
    r = save(admin, env, [row(fr, "2", ok="0", fail="2", judge="불합격")])
    k = r.json()["key"]
    d = doc(admin, k["insp_seq"])
    assert d["head"]["insp_no"]
    assert admin.post(f"{P}/delete", json={"key": k}).status_code == 409
    saved = d["sheets"]["items"]["rows"][0]
    assert admin.post(f"{P}/save", json={"head": d["head"], "sheets": {"items": [{**saved, "_state": "U"}]}}).status_code == 409
    q = admin.post(f"{P}/query", json={"cond": {"insp_no": d["head"]["insp_no"]}}).json()
    assert q["head"]["insp_seq"] == k["insp_seq"]


def test_results_tab_saved_as_json(admin, env, fr, db):  # 검사항목 탭(검사종류 최종검사 항목)
    with db() as s:
        from erp.modules.qc.models import QcInspItem

        vt = s.scalars(select(QcInspItem).where(QcInspItem.insp_item_cd == "VT")).one()
        mtr = s.scalars(select(QcInspItem).where(QcInspItem.insp_item_cd == "MTR")).one()  # 수입검사 전용 항목
    ok = {"_state": "A", "insp_req_seq": fr["req_seq"], "insp_item_seq": vt.insp_item_seq, "result_value": "양호", "item_judge": j("합격")}
    bad = {**ok, "insp_item_seq": mtr.insp_item_seq}
    r = save(admin, env, [row(fr, "2", ok="0", fail="2", judge="불합격")], [bad])
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "results"
    other = {**ok, "insp_req_seq": 12345}
    assert save(admin, env, [row(fr, "2", ok="0", fail="2", judge="불합격")], [other]).status_code == 422
    r = save(admin, env, [row(fr, "2", ok="0", fail="2", judge="불합격")], [ok])
    assert r.status_code == 200, r.text
    rows = doc(admin, r.json()["key"]["insp_seq"])["sheets"]["results"]["rows"]
    assert [(x["insp_item_cd"], x["result_value"], x["item_judge_nm"], x["insp_req_seq"]) for x in rows] == [("VT", "양호", "합격", fr["req_seq"])]
