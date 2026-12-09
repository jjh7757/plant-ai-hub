"""검사의뢰조회 (ERP 04 5.5.1절, 6.5절): 조회, 프로젝트 권한, Jump로 수입검사입력·최종검사관리 새 문서 열기."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.qc import services
from tests.lg.ledgerhelp import new_item

from .qckit import delv_env, final_req, make_delv, proj_wos, req_of, sysc

P = "/api/v1/qc/FrmWQCInspReqList"
INC = "/api/v1/qc/FrmWQCIncomingInsp"
FIN = "/api/v1/qc/FrmWQCFinalInsp"


@pytest.fixture()
def denv(db):
    return delv_env(db)


def q(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["list"]["rows"]


def test_definition_matches_design(admin):  # 5.5.1 버튼·조회조건·시트, Jump 둘
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "검사의뢰조회" and d["buttons"] == ["query"]
    assert [c["label"] for c in d["cond"]] == ["의뢰일(부터)", "의뢰일(까지)", "검사종류", "거래처", "품명", "프로젝트", "검사구분"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "의뢰일", "검사의뢰번호", "검사종류", "원천번호", "거래처", "품명", "품번", "규격", "의뢰수량", "검사수량", "LotNo", "용해번호", "프로젝트번호", "호기품명", "검사구분"]
    assert [(j["label"], j["target"]) for j in d["jumps"]] == [("수입검사입력", "FrmWQCIncomingInsp"), ("최종검사관리", "FrmWQCFinalInsp")]


def test_query_shows_requests_with_display_columns_and_filters(admin, denv, db):  # 5.5.1 조회조건
    dk = make_delv(admin, denv, "po_plain_it", "40")
    dk2 = make_delv(admin, denv, "po_lot_it", "30", lot_no="L-RQ-1", heat_no="HT-RQ-1")
    a, b = req_of(db, dk), req_of(db, dk2)
    rows = {r["insp_req_no"]: r for r in q(admin, pjt_seq=denv["pjt"])}
    ra, rb = rows[a["insp_req_no"]], rows[b["insp_req_no"]]
    assert ra["insp_kind_nm"] == "수입검사" and ra["insp_status_nm"] == "미검사" and ra["item_nm"] == "검사 튜브" and ra["src_no"].startswith("PUDelv")
    assert ra["src_no"].endswith("-1") and ra["cust_nm"] and Decimal(ra["req_qty"]) == 40 and Decimal(ra["insp_qty"]) == 0 and ra["pjt_cd"] == denv["pjt_no"]
    assert (rb["lot_no"], rb["heat_no"]) == ("L-RQ-1", "HT-RQ-1") and ra["lot_no"] is None
    assert {r["insp_req_no"] for r in q(admin, pjt_seq=denv["pjt"], item_name="판재")} == {b["insp_req_no"]}
    assert {r["insp_req_no"] for r in q(admin, pjt_seq=denv["pjt"], insp_kind="최종검사")} == set()
    assert {r["insp_req_no"] for r in q(admin, pjt_seq=denv["pjt"], insp_kind="수입검사")} == {a["insp_req_no"], b["insp_req_no"]}
    assert {r["insp_req_no"] for r in q(admin, pjt_seq=denv["pjt"], insp_status=code("6030", "합격"))} == set()
    assert {r["insp_req_no"] for r in q(admin, pjt_seq=denv["pjt"], cust_seq=denv["c1"])} == {a["insp_req_no"], b["insp_req_no"]}
    assert q(admin, pjt_seq=denv["pjt"], req_date_from="2999-01-01") == []
    assert q(admin, pjt_seq=999999) == []


def test_final_request_rows_show_result_number(admin, db):  # 최종검사 의뢰의 원천번호 = 실적번호
    env = proj_wos(admin, db, "TL1")
    fr = final_req(db, env, "P70", good="2")
    row = next(r for r in q(admin, pjt_seq=env["pjt"].pjt_seq))
    assert row["src_no"] == "WR202701050101" and row["insp_kind_nm"] == "최종검사" and Decimal(row["req_qty"]) == 2 and row["unit_nm"]


def test_project_data_permission_hides_requests(admin, denv, db, make_user, login_as):  # 7.1 프로젝트 권한이 없으면 그 프로젝트의 의뢰는 안 나온다
    a = req_of(db, make_delv(admin, denv, "po_plain_it", "10"))
    make_user("qc_reader1", ["품질"])
    c = login_as("qc_reader1")
    assert [r for r in q(c, pjt_seq=denv["pjt"])] == []
    with db() as s:
        from erp.modules.pj.models import PjAuth
        from erp.modules.sy.models import SyUser

        s.add(PjAuth(pjt_seq=denv["pjt"], emp_seq=s.scalars(select(SyUser.emp_seq).where(SyUser.user_id == "qc_reader1")).one()))
    assert [r["insp_req_no"] for r in q(c, pjt_seq=denv["pjt"])] == [a["insp_req_no"]]


# ---------------------------------------------------------------- Jump

def jump(c, jid, rows):
    return c.post(f"{P}/jump/{jid}", json={"rows": rows})


def project_user(db, make_user, login_as, user_id, pjt_seq):
    """품질 그룹 사용자 하나와 그 프로젝트의 데이터 권한."""
    make_user(user_id, ["품질"])
    with db() as s:
        from erp.modules.pj.models import PjAuth
        from erp.modules.sy.models import SyUser

        s.add(PjAuth(pjt_seq=pjt_seq, emp_seq=s.scalars(select(SyUser.emp_seq).where(SyUser.user_id == user_id)).one()))
    return login_as(user_id)


def test_jump_to_incoming_fills_new_document(admin, denv, db, make_user, login_as):  # 5.5.1 수입검사입력(Jump): 남은 수량이 기본, 판정은 비움
    a = req_of(db, make_delv(admin, denv, "po_plain_it", "40"))
    admin = project_user(db, make_user, login_as, "qc_jump1", denv["pjt"])  # 검사부서·검사자 기본값은 그 사용자의 것
    r = jump(admin, "to_incoming", [{"insp_req_seq": a["insp_req_seq"]}])
    assert r.status_code == 200, r.text
    init = r.json()["init"]
    assert init["head"]["biz_unit_seq"] == denv["bu"] and init["head"]["inspector_seq"] and init["head"]["insp_date"]
    assert init["head"]["biz_unit_nm"] and init["head"]["inspector_nm"]
    it = init["sheets"]["items"][0]
    assert (it["_state"], it["insp_req_seq"], it["insp_req_no"], it["item_nm"]) == ("A", a["insp_req_seq"], a["insp_req_no"], "검사 튜브")
    assert (Decimal(it["insp_qty"]), Decimal(it["pass_qty"]), it["fail_qty"], it["judge"], Decimal(it["req_qty"])) == (40, 40, 0, None, 40)
    assert it["src_no"].startswith("PUDelv") and it["cust_nm"]
    # 받은 값으로 판정만 고르면 그대로 저장된다
    it["judge"] = code("6034", "합격")
    head = {k: v for k, v in init["head"].items() if k in ("biz_unit_seq", "insp_date", "inspector_seq")} | {"insp_dept_seq": denv["dept"], "insp_date": "2026-12-11"}  # 시험 사용자는 부서가 없다
    s = admin.post(f"{INC}/save", json={"head": head, "sheets": {"items": [it], "results": []}})
    assert s.status_code == 200, s.text


def test_jump_to_incoming_rules(admin, denv, db):  # 수입검사 의뢰만, 남은 수량이 있는 것만, 같은 사업단위끼리, 고르지 않으면 막음
    a = req_of(db, make_delv(admin, denv, "po_plain_it", "10"))
    assert jump(admin, "to_incoming", []).status_code == 409
    assert jump(admin, "to_incoming", [{"insp_req_seq": 999999}]).status_code == 409
    env2 = proj_wos(admin, db, "TL2")
    fr = final_req(db, env2, "P70", good="2")
    r = jump(admin, "to_incoming", [{"insp_req_seq": fr["req_seq"]}])
    assert r.status_code == 409 and "수입검사 의뢰가 아닙니다" in r.json()["message"]
    with sysc(), db() as s:
        item = new_item(s, "TL-OTHER")
        other_bu = services.create_insp_req(s, insp_kind="수입검사", src_kind="PUDELV", src_seq=9701, src_serl=1, item_seq=item.item_seq,
                                            req_qty=Decimal(1), biz_unit_seq=a["biz_unit_seq"] + 1)
    r = jump(admin, "to_incoming", [{"insp_req_seq": a["insp_req_seq"]}, {"insp_req_seq": other_bu}])
    assert r.status_code == 409 and "사업단위" in r.json()["message"]
    # 검사가 끝난 의뢰
    with sysc(), db() as s:
        from erp.modules.qc.models import QcInspReq

        x = s.get(QcInspReq, a["insp_req_seq"])
        x.insp_qty = x.req_qty
    r = jump(admin, "to_incoming", [{"insp_req_seq": a["insp_req_seq"]}])
    assert r.status_code == 409 and "남은 수량 없음" in r.json()["message"]


def test_jump_to_final_fills_new_document_with_proc_judges(admin, db, make_user, login_as):  # 5.5.1 최종검사관리(Jump): 공정검사 최종판정·미결 부적합 수, 공정검사 탭
    env = proj_wos(admin, db, "TL3")
    fr = final_req(db, env, "P70", good="2")
    admin = project_user(db, make_user, login_as, "qc_jump2", env["pjt"].pjt_seq)
    r = jump(admin, "to_final", [{"insp_req_seq": fr["req_seq"]}])
    assert r.status_code == 200, r.text
    init = r.json()["init"]
    it = init["sheets"]["items"][0]
    assert (it["wo_no"], it["result_no"], it["proc_insp_judge_nm"], it["open_ncr_cnt"], Decimal(it["insp_qty"])) == (fr["wo"]["wo_no"], "WR202701050101", "미완료", 0, Decimal(2))
    assert [(x["proc_cd"], x["judge_nm"]) for x in init["sheets"]["procs"]] == [("P50", "미완료"), ("P70", "미완료")]
    assert jump(admin, "to_final", [{"insp_req_seq": 999999}]).status_code == 409
