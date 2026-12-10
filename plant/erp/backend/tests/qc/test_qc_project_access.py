"""04 품질 프로젝트 데이터 권한 (ERP 04 7.1절, 8.3절): Jump·검사 문서 머리 조회가 권한 없는 프로젝트의 값을 내지 않는다."""

import pytest

from plant_common.codes import code

from .qckit import add_ncr, delv_env, final_req, make_delv, proj_wos, req_of, sysc

REQ_LIST = "/api/v1/qc/FrmWQCInspReqList"
NCR_LIST = "/api/v1/qc/FrmWQCNcrList"
INC = "/api/v1/qc/FrmWQCIncomingInsp"
FIN = "/api/v1/qc/FrmWQCFinalInsp"


@pytest.fixture()
def outsider(make_user, login_as):
    """품질 그룹이지만 어떤 프로젝트의 권한도 없는 사용자."""
    make_user("qc_outsider", ["품질"])
    return login_as("qc_outsider")


# ---------------------------------------------------------------- Q1 검사의뢰조회 Jump


def test_q1_req_list_jump_needs_project_access(admin, outsider, db):  # 7.1 의뢰의 프로젝트에 권한이 없으면 init를 내지 않는다
    denv = delv_env(db)
    a = req_of(db, make_delv(admin, denv, "po_plain_it", "10"))
    r = outsider.post(f"{REQ_LIST}/jump/to_incoming", json={"rows": [{"insp_req_seq": a["insp_req_seq"]}]})
    assert r.status_code == 403, r.text
    assert a["insp_req_no"] not in r.text
    env = proj_wos(admin, db, "TQ1")
    fr = final_req(db, env, "P70", good="2")
    r = outsider.post(f"{REQ_LIST}/jump/to_final", json={"rows": [{"insp_req_seq": fr["req_seq"]}]})
    assert r.status_code == 403, r.text
    assert admin.post(f"{REQ_LIST}/jump/to_incoming", json={"rows": [{"insp_req_seq": a["insp_req_seq"]}]}).status_code == 200
    assert admin.post(f"{REQ_LIST}/jump/to_final", json={"rows": [{"insp_req_seq": fr["req_seq"]}]}).status_code == 200


# ---------------------------------------------------------------- Q2 부적합조회 Jump


def test_q2_ncr_list_jumps_need_project_access(admin, outsider, db):  # 8.3 부적합의 프로젝트에 권한이 없으면 세 Jump 모두 막는다
    env = proj_wos(admin, db, "TQ2")
    n = add_ncr(db, env, "NCR-ACC-1", status="처리중", qty=1)
    with sysc(), db() as s:
        from erp.modules.qc.models import QcNcr

        x = s.get(QcNcr, n)
        x.disp_kind, x.disp_confirmed = code("6035", "재작업", session=s), True
    for jid in ("to_rework", "to_etc_out", "to_proc_insp"):
        r = outsider.post(f"{NCR_LIST}/jump/{jid}", json={"rows": [{"ncr_seq": n}]})
        assert r.status_code == 403, (jid, r.text)
    assert admin.post(f"{NCR_LIST}/jump/to_rework", json={"rows": [{"ncr_seq": n}]}).status_code == 200
    assert admin.post(f"{NCR_LIST}/jump/to_proc_insp", json={"rows": [{"ncr_seq": n}]}).status_code == 200


# ---------------------------------------------------------------- 검사 문서 머리 조회


def _save_incoming(admin, db):
    denv = delv_env(db)
    a = req_of(db, make_delv(admin, denv, "po_plain_it", "10"))
    init = admin.post(f"{REQ_LIST}/jump/to_incoming", json={"rows": [{"insp_req_seq": a["insp_req_seq"]}]}).json()["init"]
    it = init["sheets"]["items"][0]
    it["judge"] = code("6034", "합격")
    head = {"biz_unit_seq": denv["bu"], "insp_date": "2027-01-10", "inspector_seq": denv["emp"], "insp_dept_seq": denv["dept"]}
    r = admin.post(f"{INC}/save", json={"head": head, "sheets": {"items": [it], "results": []}})
    assert r.status_code == 200, r.text
    return r.json()["key"]["insp_seq"]


def test_incoming_doc_head_hidden_from_outsider(admin, outsider, db):  # 7.1 권한 없는 프로젝트의 행이 있는 문서는 머리째 403
    insp_seq = _save_incoming(admin, db)
    key = {"insp_seq": insp_seq}
    assert outsider.post(f"{INC}/query", json={"cond": {}, "key": key}).status_code == 403
    got = outsider.post(f"{INC}/query", json={"cond": {}, "key": None}).json()
    assert got["head"] is None or got["head"]["insp_seq"] != insp_seq
    assert admin.post(f"{INC}/query", json={"cond": {}, "key": key}).status_code == 200


def test_final_doc_head_hidden_from_outsider(admin, outsider, db):
    from tests.pd.plankit import dept_seq, emp_seq

    env = proj_wos(admin, db, "TQ3")
    fr = final_req(db, env, "P70", good="2")
    wo = env["wo"]["P70"]
    with db() as s:
        d, e = dept_seq(s), emp_seq(s)
    row = {"_state": "A", "insp_req_seq": fr["req_seq"], "insp_qty": "2", "pass_qty": "0", "fail_qty": "2", "judge": code("6034", "불합격")}
    r = admin.post(f"{FIN}/save", json={"head": {"biz_unit_seq": wo["biz_unit_seq"], "insp_date": "2027-01-10", "insp_dept_seq": d, "inspector_seq": e},
                                        "sheets": {"items": [row], "results": []}})
    assert r.status_code == 200, r.text
    insp_seq = r.json()["key"]["insp_seq"]
    assert outsider.post(f"{FIN}/query", json={"cond": {}, "key": {"insp_seq": insp_seq}}).status_code == 403
    got = outsider.post(f"{FIN}/query", json={"cond": {}, "key": None}).json()
    assert got["head"] is None or got["head"]["insp_seq"] != insp_seq
    assert admin.post(f"{FIN}/query", json={"cond": {}, "key": {"insp_seq": insp_seq}}).status_code == 200
