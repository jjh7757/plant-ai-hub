"""생산의뢰입력 (ERP 04 5.3.1절, 7.1·7.2절)."""

import re
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict
from plant_common.web import Principal

from erp.modules.pd import req_services
from erp.modules.pd.services import req_progress_qty
from erp.modules.pj.models import PjAuth, PjBom
from tests.pj.projectkit import create_project, make_confirmed_project

from .plankit import REQ, make_bom_row, make_producible_item, ok, open_req, req_row, save_plans, save_req, sys_ctx


@pytest.fixture()
def env(admin, db):
    pjt = make_confirmed_project(admin, db, units=2)
    item = make_producible_item(db, "TRQ-001")
    make_bom_row(db, pjt.pjt_seq, item, serl=1, total="100", unit_seq=pjt.unit_seqs[0])
    return {"pjt": pjt, "item": item}


def bom_row(env, db, qty="40", serl=1, unit=0, **kw):
    pjt = env["pjt"]
    return req_row(db, env["item"], qty, pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[unit], from_kind="PJBOM", from_seq=pjt.pjt_seq,
                   from_serl=serl, **kw)


def bom_progress(db, env, serl=1):
    with sys_ctx(), db() as s:
        b = s.get(PjBom, (env["pjt"].pjt_seq, serl))
        return b.progress_qty, code_name(b.progress_cd)


def admin_user(db):
    return Principal(user_seq=1, user_id="admin", is_admin=True, dept_seq=None, emp_seq=None, biz_unit_seq=1)


def test_definition_matches_design(admin):  # 5.3.1 머리·시트 항목, 버튼, Jump
    d = admin.get(f"{REQ}/def").json()["def"]
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == [
        "사업단위", "의뢰일", "생산의뢰번호", "의뢰부서", "의뢰담당자", "특이사항", "최종작업일시"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "프로젝트", "프로젝트번호", "호기품명", "호기품번", "WBS", "품명", "품번", "규격", "단위", "의뢰수량", "완료요청일", "계획수량",
        "진행상태", "BOM레벨", "비고"]
    assert d["buttons"] == ["new", "query", "save", "delete_row", "delete"]
    assert [j["target"] for j in d["jumps"]] == ["FrmWPDPlan"]


def test_save_from_bom_updates_02_progress(admin, db, env):  # 5.3.1 규칙, 7.2 진행수량 갱신(같은 트랜잭션)
    r = save_req(admin, db, [bom_row(env, db, "40")])
    assert r.status_code == 200, r.text
    q = open_req(admin, r.json()["key"]["req_seq"])
    h, row = q["head"], q["sheets"]["items"]["rows"][0]
    assert re.fullmatch(r"\d{8}\d{4}", h["req_no"]) and h["req_no"].startswith(clock.today().strftime("%Y%m%d"))
    assert row["from_kind"] == "PJBOM" and row["from_seq"] == env["pjt"].pjt_seq and row["from_serl"] == 1
    assert row["bom_level"] == "1.1" and row["progress_nm"] == "작성" and row["plan_qty"] == "0"
    assert row["pjt_cd"] == env["pjt"].pjt_no and row["pj_unit_no"].endswith("-01") and row["item_no"] == "TRQ-001"
    assert row["unit_cd_cd"] == "EA"
    assert bom_progress(db, env) == (Decimal(40), "진행중")
    with sys_ctx(), db() as s:
        assert req_progress_qty(s, pjt_seq=env["pjt"].pjt_seq, bom_serl=1).total == Decimal(40)


def test_init_from_bom_is_the_receiving_side_of_02_jump(admin, db, env):  # 5.3.1 규칙: 잔량 = 총소요량 − 진행수량
    assert save_req(admin, db, [bom_row(env, db, "30")]).status_code == 200
    make_bom_row(db, env["pjt"].pjt_seq, env["item"], serl=2, total="12.5", unit_seq=env["pjt"].unit_seqs[1])
    with sys_ctx(), db() as s:
        init = req_services.init_from_bom(s, admin_user(db), env["pjt"].pjt_seq, [1, 2])
        rows = init["sheets"]["items"]
        assert [(r["from_kind"], r["from_seq"], r["from_serl"]) for r in rows] == [("PJBOM", env["pjt"].pjt_seq, 1), ("PJBOM", env["pjt"].pjt_seq, 2)]
        assert rows[0]["req_qty"] == Decimal(70) and rows[1]["req_qty"] == Decimal("12.5")  # 잔량
        assert rows[1]["unit_seq"] == env["pjt"].unit_seqs[1] and rows[0]["bom_level"] == "1.1"
        assert rows[0]["due_date"] == date(2027, 1, 31) and rows[0]["item_no"] == "TRQ-001" and rows[0]["unit_cd_cd"] == "EA"
        assert init["head"]["req_date"] == clock.today()  # 오늘
        b2 = s.get(PjBom, (env["pjt"].pjt_seq, 2))
        b2.check_yn = True  # 확인필요가 켜진 행은 넘기지 않는다
        with pytest.raises(Conflict):
            req_services.init_from_bom(s, admin_user(db), env["pjt"].pjt_seq, [2])
        b2.check_yn, b2.proc_cd = False, code("7010", "외주제작", session=s)  # 사내제작이 아닌 행
        with pytest.raises(Conflict, match="사내제작"):
            req_services.init_from_bom(s, admin_user(db), env["pjt"].pjt_seq, [2])
        s.rollback()
    # init을 그대로 저장한다(저장은 입력 화면이 한다)
    with sys_ctx(), db() as s:
        init = req_services.init_from_bom(s, admin_user(db), env["pjt"].pjt_seq, [1])
        rows = [{k: (str(v) if isinstance(v, Decimal) else (v.isoformat() if hasattr(v, "isoformat") else v)) for k, v in r.items()}
                for r in init["sheets"]["items"]]
    r = save_req(admin, db, rows)
    assert r.status_code == 200, r.text
    assert bom_progress(db, env) == (Decimal(100), "완료")


def test_over_total_warns_but_saves(admin, db, env):  # 7.2 총소요량 초과는 경고만
    r = save_req(admin, db, [bom_row(env, db, "130")])
    assert r.status_code == 200, r.text
    assert "경고" in r.json()["message"] and "총소요량" in r.json()["message"]
    assert bom_progress(db, env) == (Decimal(130), "완료")


def test_progress_states_and_stop_refresh_02(admin, db, env):  # 4.4·7.2 진행상태, 중단 때 진행수량 갱신
    key = save_req(admin, db, [bom_row(env, db, "40")]).json()["key"]
    row = open_req(admin, key["req_seq"])["sheets"]["items"]["rows"][0]
    row["_state"], row["progress"] = "U", code("6016", "중단")
    r = admin.post(f"{REQ}/save", json={"head": open_req(admin, key["req_seq"])["head"], "sheets": {"items": [row]}})
    assert r.status_code == 200, r.text
    assert open_req(admin, key["req_seq"])["sheets"]["items"]["rows"][0]["progress_nm"] == "중단"
    assert bom_progress(db, env) == (Decimal(0), "미진행")  # 중단한 행의 잔량(의뢰 − 계획)은 02로 돌아간다
    row = open_req(admin, key["req_seq"])["sheets"]["items"]["rows"][0]
    row["_state"], row["progress"] = "U", code("6016", "작성")  # 중단 해제
    assert admin.post(f"{REQ}/save", json={"head": open_req(admin, key["req_seq"])["head"], "sheets": {"items": [row]}}).status_code == 200
    assert open_req(admin, key["req_seq"])["sheets"]["items"]["rows"][0]["progress_nm"] == "작성"
    assert bom_progress(db, env) == (Decimal(40), "진행중")


def test_delete_row_and_doc_refresh_02(admin, db, env):  # 7.2 행삭제·삭제 때 진행수량 갱신
    pjt = env["pjt"]
    make_bom_row(db, pjt.pjt_seq, env["item"], serl=2, total="50", unit_seq=pjt.unit_seqs[1])
    r = save_req(admin, db, [bom_row(env, db, "40"), bom_row(env, db, "20", serl=2, unit=1)])
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    assert bom_progress(db, env, 1)[0] == Decimal(40) and bom_progress(db, env, 2)[0] == Decimal(20)
    q = open_req(admin, key["req_seq"])
    row2 = q["sheets"]["items"]["rows"][1]
    row2["_state"] = "D"
    assert admin.post(f"{REQ}/save", json={"head": q["head"], "sheets": {"items": [row2]}}).status_code == 200
    assert bom_progress(db, env, 2) == (Decimal(0), "미진행") and bom_progress(db, env, 1)[0] == Decimal(40)
    assert admin.post(f"{REQ}/delete", json={"key": key}).status_code == 200
    assert bom_progress(db, env, 1) == (Decimal(0), "미진행")


def test_unit_must_be_item_base_unit_and_item_required(admin, db, env):  # 자체: 기준단위 수량(계획·작업지시가 기준단위)
    from erp.modules.da.models import DaUnit

    with db() as s:
        other = s.scalars(select(DaUnit).where(DaUnit.unit_cd != "EA")).first().unit_seq
    row = req_row(db, env["item"], "5", unit_cd=other)
    r = save_req(admin, db, [row])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "unit_cd"
    r = save_req(admin, db, [req_row(db, env["item"], "0")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "req_qty"


def test_standard_item_request_without_project(admin, db, env):  # 5.3.1 프로젝트 없이 표준품도 의뢰
    r = save_req(admin, db, [req_row(db, env["item"], "5")])
    assert r.status_code == 200, r.text
    row = open_req(admin, r.json()["key"]["req_seq"])["sheets"]["items"]["rows"][0]
    assert row["pjt_seq"] is None and row["progress_nm"] == "작성"
    r = save_req(admin, db, [req_row(db, env["item"], "5", unit_seq=env["pjt"].unit_seqs[0])])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "unit_seq"  # 프로젝트 없이 호기 불가


def test_project_state_and_unit_ownership(admin, db, env):  # 7.1 확정 프로젝트만, 호기는 그 프로젝트의 것
    draft = create_project(admin, db, units=1)  # 작성 상태
    r = save_req(admin, db, [req_row(db, env["item"], "5", pjt_seq=draft.pjt_seq)])
    assert r.status_code == 409 and "확정되지 않은" in r.json()["message"]
    other = make_confirmed_project(admin, db, units=1)
    r = save_req(admin, db, [req_row(db, env["item"], "5", pjt_seq=env["pjt"].pjt_seq, unit_seq=other.unit_seqs[0])])
    assert r.status_code == 422


def test_in_progress_row_of_done_project_stays_editable_but_new_row_refused(admin, db, env):  # 7.1 진행 중인 문서는 계속 처리
    from erp.modules.pj.models import PjProject

    key = save_req(admin, db, [bom_row(env, db, "10")]).json()["key"]
    with sys_ctx(), db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == env["pjt"].pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        p.status_cd = code("7003", "완료", session=s)
    q = open_req(admin, key["req_seq"])
    row = q["sheets"]["items"]["rows"][0]
    row.update(_state="U", remark="계속 처리")
    assert admin.post(f"{REQ}/save", json={"head": q["head"], "sheets": {"items": [row]}}).status_code == 200
    r = save_req(admin, db, [req_row(db, env["item"], "5", pjt_seq=env["pjt"].pjt_seq)])
    assert r.status_code == 409 and "완료" in r.json()["message"]


def test_rows_used_in_plan_are_locked(admin, db, env):  # 5.3.1 계획에 쓰인 행은 수정·삭제하지 않는다
    key = save_req(admin, db, [bom_row(env, db, "40")]).json()["key"]
    row = open_req(admin, key["req_seq"])["sheets"]["items"]["rows"][0]
    init = ok(admin.post(f"{REQ}/jump/to_plan", json={"rows": [row]}))
    assert init["program_id"] == "FrmWPDPlan" and init["init"]["sheets"]["sheet1"][0]["plan_qty"] == "40"
    plan_rows = [{**r, "_state": "A"} for r in init["init"]["sheets"]["sheet1"]]
    ok(save_plans(admin, plan_rows))
    q = open_req(admin, key["req_seq"])
    row = q["sheets"]["items"]["rows"][0]
    assert row["plan_qty"] == "40" and row["progress_nm"] == "완료"  # 계획수량 ≥ 의뢰수량 → 완료(7.2)
    h = q["head"]
    r = admin.post(f"{REQ}/save", json={"head": h, "sheets": {"items": [{**row, "_state": "U", "req_qty": "50"}]}})
    assert r.status_code == 422 and "계획에 쓰인" in r.json()["errors"][0]["message"]
    r = admin.post(f"{REQ}/save", json={"head": h, "sheets": {"items": [{**row, "_state": "D"}]}})
    assert r.status_code == 409
    assert admin.post(f"{REQ}/delete", json={"key": key}).status_code == 409
    ok(admin.post(f"{REQ}/save", json={"head": h, "sheets": {"items": [{**row, "_state": "U", "remark": "비고만"}]}}))  # 비고는 가능
    # 중단은 가능하고 중단된 행의 미반영 잔량(여기선 0)이 02로 돌아간다
    ok(admin.post(f"{REQ}/save", json={"head": h, "sheets": {"items": [{**row, "_state": "U", "progress": code("6016", "중단")}]}}))
    assert open_req(admin, key["req_seq"])["sheets"]["items"]["rows"][0]["progress_nm"] == "중단"


def test_jump_to_plan_needs_saved_rows(admin):  # 5.3.1 Jump
    assert admin.post(f"{REQ}/jump/to_plan", json={"rows": [{"req_seq": None}]}).status_code == 409


def test_project_data_permission_hides_rows(admin, db, env, make_user, login_as):  # 7.1 프로젝트 권한
    key = save_req(admin, db, [bom_row(env, db, "10"), req_row(db, env["item"], "3")]).json()["key"]
    make_user("pd_req_user", ["생산"])
    c = login_as("pd_req_user")
    r = c.post(f"{REQ}/query", json={"cond": {}, "key": {"req_seq": key["req_seq"]}})
    assert r.status_code == 403  # 권한 없는 프로젝트의 행이 든 문서는 머리째 숨긴다(행만 빼면 머리의 번호·특이사항이 새므로)
    with sys_ctx(), db() as s:
        from erp.modules.sy.models import SyUser

        u = s.scalars(select(SyUser).where(SyUser.user_id == "pd_req_user")).one()
        s.add(PjAuth(pjt_seq=env["pjt"].pjt_seq, emp_seq=u.emp_seq))
    assert len(open_req(c, key["req_seq"])["sheets"]["items"]["rows"]) == 2


def test_read_only_group_cannot_save(make_user, login_as, db, env):  # 8.1 [생산] 주간생산계획 — 품질은 읽기
    make_user("pd_req_q", ["품질"])
    c = login_as("pd_req_q")
    assert c.get(f"{REQ}/def").json()["auth"]["can_rw"] is False
    assert save_req(c, db, [req_row(db, env["item"], "1")]).status_code == 403

