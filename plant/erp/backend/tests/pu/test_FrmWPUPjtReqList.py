"""프로젝트구매요청품목조회 (ERP 03 5.4절, 7.1·7.10절)."""

from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.pj.models import PjAuth, PjBom
from erp.modules.pu.models import PuApproRow, PuReq, PuReqRow
from erp.modules.sy.models import SyUser

from .pu_helpers import (
    biz_unit, bom, budget_acct, cust, ctx, dept, emp, item, make_request, pj_unit, project, unit_ea,
)

P = "/api/v1/pu/FrmWPUPjtReqList"


@pytest.fixture()
def env(db):
    with ctx(), db() as s:
        p = project(s)
        u1 = pj_unit(s, p.pjt_seq, 1)
        it = item(s, "고압 튜브")
        acct = budget_acct(s)
        bom(s, p.pjt_seq, it.item_seq, serl=1, total="100", budget_acct_seq=acct.budget_acct_seq)
        req = make_request(s, pjt_seq=p.pjt_seq, item_seq=it.item_seq, unit_code=unit_ea(s).unit_seq, qty="100",
                           unit_seq=u1.unit_seq, bom_serl=1, budget_acct_seq=acct.budget_acct_seq, cust_seq=cust(s).cust_seq)
        r = s.get(PuReq, req[0])
        return {"pjt": p.pjt_seq, "pjt_no": p.pjt_no, "pjt_name": p.pjt_name, "u1": u1.unit_seq, "item": it.item_seq,
                "req": req, "req_no": r.req_no, "bu": biz_unit(s).biz_unit_seq, "unit": unit_ea(s).unit_seq,
                "dept": dept(s).dept_seq, "emp": emp(s).emp_seq, "acct": acct.budget_acct_seq}


def q(c, env, **cond):
    base = {"biz_unit_seq": env["bu"], "req_date_from": "2026-12-01", "req_date_to": "2026-12-31", "req_no": env["req_no"]}
    r = c.post(f"{P}/query", json={"cond": {**base, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["list"]


def test_definition_matches_design(admin):  # 5.4 조회조건·시트 항목, 버튼, Jump
    d = admin.get(f"{P}/def").json()["def"]
    assert [f["label"] for f in d["cond"]] == [
        "사업단위", "요청일(부터)", "요청일(까지)", "구매요청번호", "요청부서", "요청담당자", "구매요청구분", "내외자구분", "진행상태",
        "품목자산분류", "품명", "품번", "규격", "요청납기일", "창고", "프로젝트명", "프로젝트번호", "호기"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "중단", "구매요청번호", "구매요청구분", "요청일", "요청부서", "요청담당자", "프로젝트명", "프로젝트번호", "호기품명", "품명", "품번", "규격",
        "품목자산분류", "단위", "구매요청수량", "품의진행수량", "미품의수량", "내외자구분", "요청납기일", "진행상태", "창고", "재료자원변경"]
    assert d["buttons"] == ["query", "save"] and d["sheets"][0]["total_row"] is True
    assert [j["target"] for j in d["jumps"]] == ["FrmWPUPjtAppro"]
    assert {f["name"]: f.get("default") for f in d["cond"]}["progress"] == "작성"


def test_query_rows_and_total(admin, env):
    out = q(admin, env)
    assert len(out["rows"]) == 1
    row = out["rows"][0]
    assert row["req_no"] == env["req_no"] and row["pjt_cd"] == env["pjt_no"] and row["pjt_nm"] == env["pjt_name"]
    assert row["req_qty"] == "100" and row["appro_qty"] == "0" and row["unappro_qty"] == "100" and row["progress_nm"] == "작성"
    assert row["item_no"].startswith("TPU-") and row["spec"] == "규격X" and row["unit_cd"].endswith("-01")
    assert row["req_kind_nm"] == "프로젝트재료자원" and row["in_out_kind_nm"] == "내수"
    assert {k: out["total"][k] for k in ("req_qty", "appro_qty", "unappro_qty")} == {"req_qty": "100", "appro_qty": "0", "unappro_qty": "100"}


def test_filters(admin, env, db):
    assert len(q(admin, env, pjt_no=env["pjt_no"])["rows"]) == 1
    assert q(admin, env, pjt_no="NOPE")["rows"] == []
    assert len(q(admin, env, pjt_name=env["pjt_name"][:6])["rows"]) == 1
    assert len(q(admin, env, item_name="고압")["rows"]) == 1 and q(admin, env, item_name="저압")["rows"] == []
    assert len(q(admin, env, unit_seq=env["u1"])["rows"]) == 1
    assert q(admin, env, req_date_from="2026-12-02")["rows"] == []  # 요청일 2026-12-01
    assert len(q(admin, env, req_kind=code("5001", "프로젝트재료자원"))["rows"]) == 1
    assert q(admin, env, req_kind=code("5001", "기타요청"))["rows"] == []
    assert len(q(admin, env, due_req_date="2026-12-31")["rows"]) == 1
    assert q(admin, env, progress="완료")["rows"] == [] and q(admin, env, progress="중단")["rows"] == []
    assert len(q(admin, env, progress="전체")["rows"]) == 1


def test_general_requests_not_listed(admin, env, db):  # 프로젝트 화면이라 일반(GEN) 요청은 나오지 않는다
    with ctx(), db() as s:
        s.get(PuReq, env["req"][0]).doc_kind = "GEN"
    assert q(admin, env)["rows"] == []


def test_stop_saves_status_and_returns_bom_remainder(admin, env, db):  # 5.4 중단 체크 저장, 7.1 재료자원 잔량 복귀
    from erp.modules.pj.services import refresh_bom_progress

    with ctx(), db() as s:
        s.get(PuReqRow, env["req"]).appro_qty = Decimal(30)  # 30은 품의됨
        refresh_bom_progress(s, env["pjt"], 1)
        assert s.get(PjBom, (env["pjt"], 1)).progress_qty == Decimal(100)
    row = q(admin, env)["rows"][0]
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"list": [{**row, "_state": "U", "is_stopped": True}]}})
    assert r.status_code == 200, r.text
    with ctx(), db() as s:
        rr = s.get(PuReqRow, env["req"])
        assert rr.is_stopped and rr.stopped_at and rr.stopped_by is not None
        assert s.get(PjBom, (env["pjt"], 1)).progress_qty == Decimal(30)  # 미품의 70은 재료자원 잔량으로 돌아간다
    assert q(admin, env)["rows"] == []  # 기본 진행상태(작성)에서 빠진다
    stopped = q(admin, env, progress="중단")["rows"][0]
    assert stopped["progress"] == code("5005", "중단") and stopped["progress_nm"] == "중단" and stopped["is_stopped"] is True
    # 중단 취소
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"list": [{**stopped, "_state": "U", "is_stopped": False}]}})
    assert r.status_code == 200
    with ctx(), db() as s:
        assert not s.get(PuReqRow, env["req"]).is_stopped and s.get(PjBom, (env["pjt"], 1)).progress_qty == Decimal(100)


def test_completed_row_cannot_be_stopped(admin, env, db):
    with ctx(), db() as s:
        rr = s.get(PuReqRow, env["req"])
        rr.appro_qty, rr.progress = Decimal(100), code("5005", "완료")
    row = q(admin, env, progress="완료")["rows"][0]
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"list": [{**row, "_state": "U", "is_stopped": True}]}})
    assert r.status_code == 422 and "품의가 끝난" in r.json()["errors"][0]["message"]


def test_only_stop_flag_is_saved_and_no_add_delete(admin, env, db):
    row = q(admin, env)["rows"][0]
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"list": [{**row, "_state": "U", "req_qty": "5", "is_stopped": False}]}})
    assert r.status_code == 200 and "바뀐 내용이 없습니다" in r.json()["message"]
    with ctx(), db() as s:
        assert s.get(PuReqRow, env["req"]).req_qty == Decimal(100)  # 수량은 이 화면에서 바뀌지 않는다
    for st in ("A", "D"):
        assert admin.post(f"{P}/save", json={"head": None, "sheets": {"list": [{**row, "_state": st}]}}).status_code == 422


def test_bom_change_column_shows_check_needed_and_note(admin, env, db):  # 5.4 재료자원변경 열, 7.10
    with ctx(), db() as s:
        b = s.get(PjBom, (env["pjt"], 1))
        b.check_yn, b.change_note = True, "수량 100 → 130, 구매요청 진행 건"
    assert q(admin, env)["rows"][0]["bom_change"] == "[확인필요] 수량 100 → 130, 구매요청 진행 건"
    with ctx(), db() as s:  # 시스템은 요청을 고치거나 중단하지 않는다
        rr = s.get(PuReqRow, env["req"])
        assert rr.req_qty == Decimal(100) and not rr.is_stopped


def test_project_data_permission_hides_rows(make_user, login_as, admin, env, db):  # 8.1
    make_user("pu_pm4", ["프로젝트"])
    c = login_as("pu_pm4")
    assert q(c, env)["rows"] == []
    with ctx(), db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "pu_pm4")).one()
        s.add(PjAuth(pjt_seq=env["pjt"], emp_seq=u.emp_seq))
    assert len(q(c, env)["rows"]) == 1


def test_jump_to_appro(admin, env, db):  # 5.4 Jump: 확정된 요청의 작성 행
    row = q(admin, env)["rows"][0]
    r = admin.post(f"{P}/jump/to_appro", json={"rows": [row]})
    assert r.status_code == 200, r.text
    assert r.json()["program_id"] == "FrmWPUPjtAppro"
    init = r.json()["init"]
    assert init["sheets"]["items"][0]["appro_qty"] == "100" and init["head"]["biz_unit_seq"] == env["bu"]
    with ctx(), db() as s:
        s.get(PuReq, env["req"][0]).is_confirmed = False
    r = admin.post(f"{P}/jump/to_appro", json={"rows": [row]})
    assert r.status_code == 409 and "확정된" in r.json()["message"]
    with ctx(), db() as s:
        s.get(PuReq, env["req"][0]).is_confirmed = True
        s.get(PuReqRow, env["req"]).appro_qty = Decimal(100)
    r = admin.post(f"{P}/jump/to_appro", json={"rows": [row]})
    assert r.status_code == 409 and "잔량" in r.json()["message"]
    assert admin.post(f"{P}/jump/to_appro", json={"rows": []}).status_code == 404


def test_jump_two_businesses_rejected(admin, env, db):
    with ctx(), db() as s:
        from erp.modules.da.models import DaBizUnit

        other_bu = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_seq != env["bu"])).first().biz_unit_seq
        e2 = make_request(s, pjt_seq=None, item_seq=env["item"], unit_code=env["unit"], qty="5")
        s.get(PuReq, e2[0]).biz_unit_seq = other_bu
    r = admin.post(f"{P}/jump/to_appro", json={"rows": [
        {"req_seq": env["req"][0], "serl": 1}, {"req_seq": e2[0], "serl": 1}]})
    assert r.status_code == 409 and "사업단위" in r.json()["message"]


def test_read_only_for_other_groups(make_user, login_as):  # 8.1: PUR-004 구매팀 읽고쓰기, 그 밖은 읽기
    make_user("pu_acct5", ["회계"])
    assert login_as("pu_acct5").get(f"{P}/def").json()["auth"]["can_rw"] is False
    make_user("pu_pm5", ["프로젝트"])
    assert login_as("pu_pm5").get(f"{P}/def").json()["auth"]["can_rw"] is False  # 설계·PM: 진행조회 읽기
