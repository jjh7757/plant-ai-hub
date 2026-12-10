"""프로젝트원가결산전표처리 화면 (ERP 06 5.14절: [내역조회] → 저장 → [전표처리] → 전표입력(자동전표) 창, 규칙 ①②③, 8절 권한)."""

import pytest
from sqlalchemy import select

from erp.modules.ac.models import AcSlip
from erp.modules.co import close_engine as ce
from erp.modules.co import close_slip as cs
from erp.modules.co.models import CoCloseStep

from tests.co import closekit as ck
from tests.co.costkit import acc, system_ctx
from tests.co.test_co_close_calc import build, compute

P = "/api/v1/co/FrmWCOCloseSlip"


@pytest.fixture()
def env(db):
    with system_ctx(), db() as s:
        e = build(s)
        run = compute(s)
        s.commit()
        return {"acc": acc(s), "run": run.run_seq, "p1": e["p1"].pjt_seq}


def _cond(env, kind="프로젝트원가대체"):
    return {"acc_unit_seq": env["acc"], "yyyymm": ck.YM, "slip_kind": kind}


def _steps_done(db, upto: str = "T2_2_3_UNIT_ALLOC"):
    with db() as s:
        run = ce.get_run(s, acc(s), ck.YM)
        rows = ce.ensure_steps(s, run)
        for d in ce.RUN_STEPS[:ce.step_index(upto) + 1]:
            rows[d.code].is_done = True
        s.commit()


def test_def(admin):  # 5.14 머리·버튼
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["cond"]] == ["회계단위", "원가연월", "전표처리구분", "부서", "처리자", "비고"]
    assert {a["label"] for a in d["actions"]} == {"내역조회", "전표처리"}
    assert next(c for c in d["cond"] if c["name"] == "slip_kind")["options"] == [
        {"value": k, "label": k} for k in ("프로젝트재료비대체", "프로젝트원가대체", "프로젝트매출원가")]


def test_flow_refresh_save_post(admin, db, env):  # 5.14 절차, 규칙 ① 결산 결과를 다시 읽음 ② 전표가 있으면 막음
    r = admin.post(f"{P}/actions/refresh", json={"cond": _cond(env)})
    assert r.status_code == 409 and "완료되지" in r.json()["message"]  # 앞 결산 단계가 끝나지 않았다
    _steps_done(db, "T2_3_1_SLIP_MAT")  # 앞 단계가 모두 완료여야 한다(5.10절 실행 규칙)
    r = admin.post(f"{P}/actions/refresh", json={"cond": _cond(env)})
    assert r.status_code == 200, r.text
    q = admin.post(f"{P}/query", json={"cond": _cond(env)}).json()["sheets"]["rows"]
    assert [c["label"] for c in q["columns"] if not c.get("hidden")] == ["처리내역", "프로젝트번호", "원가요소", "차변계정명", "차변금액", "대변계정명",
                                                                          "대변금액", "담당부서", "최종작업시간", "전표행번호"]
    p1 = [x for x in q["rows"] if x["pjt_no"] == "TCL-HRS"]
    assert sum(x["dr_amt"] for x in p1) == 137080000 and {x["cr_acct_nm"] for x in p1} == {"재료비집합계정", "노무비집합계정", "경비집합계정"}
    row = dict(p1[0]) | {"_state": "U", "proc_desc": "12월 원가대체"}
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {"rows": [row]}}).status_code == 200
    r = admin.post(f"{P}/actions/post", json={"cond": _cond(env) | {"remark": "시험 결산"}})
    assert r.status_code == 200, r.text
    key = r.json()["open"]["key"]
    assert r.json()["open"]["program_id"] == "FrmWACSlipAuto" and key == {"origin_kind": "COCLOSE", "origin_seq": env["run"] * 10 + 2}
    w = admin.post("/api/v1/ac/FrmWACSlipAuto/query", json={"cond": {}, "key": key})  # 전표입력(자동전표) 창이 그 전표를 연다
    assert w.status_code == 200, w.text
    with db() as s:
        sl = s.scalars(select(AcSlip).where(AcSlip.origin_kind == "COCLOSE", AcSlip.origin_seq == key["origin_seq"])).one()
        assert not sl.is_approved and sl.remark == "시험 결산" and sl.close_run_seq == env["run"]
        assert w.json()["head"]["slip_no"] == sl.slip_no
        st = s.get(CoCloseStep, (env["run"], "T2_3_2_SLIP_PJT"))
        assert st.is_done and sl.slip_no in st.result_msg  # 처리화면에서 한 일도 결산 단계 기록에 남는다
        assert any(x.proc_desc == "12월 원가대체" for x in cs.saved_rows(s, ce.get_run(s, env["acc"], ck.YM), cs.PJT))
    q = admin.post(f"{P}/query", json={"cond": _cond(env)}).json()["sheets"]["rows"]["rows"]
    assert all(x["slip_row_no"] and x["slip_row_no"].startswith(sl.slip_no) for x in q)
    r = admin.post(f"{P}/actions/refresh", json={"cond": _cond(env)})
    assert r.status_code == 409 and "기존 전표를 지운 뒤 조회하십시오" in r.json()["message"]
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {"rows": [dict(q[0]) | {"_state": "U", "proc_desc": "x"}]}}).status_code == 409
    assert admin.post(f"{P}/actions/post", json={"cond": _cond(env)}).status_code == 409  # 이미 전표가 있다


def test_rows_cannot_be_added_or_deleted(admin, db, env):  # 내역은 [내역조회]로만 만든다
    _steps_done(db, "T2_3_2_SLIP_PJT")
    admin.post(f"{P}/actions/refresh", json={"cond": _cond(env, "프로젝트매출원가")})
    q = admin.post(f"{P}/query", json={"cond": _cond(env, "프로젝트매출원가")}).json()["sheets"]["rows"]["rows"]
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"rows": [dict(q[0]) | {"_state": "D"}]}})
    assert r.status_code in (403, 409, 422)


def test_permission(make_user, login_as, db, env):  # 8절: 회계 그룹은 읽기만
    make_user("tcs_acct", ["회계"])
    c = login_as("tcs_acct")
    d = c.get(f"{P}/def").json()
    assert d["auth"]["can_read"] and not d["auth"]["can_rw"]
    assert c.post(f"{P}/actions/post", json={"cond": _cond(env)}).status_code == 403
