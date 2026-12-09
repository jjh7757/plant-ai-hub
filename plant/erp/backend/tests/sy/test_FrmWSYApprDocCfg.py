"""전자결재문서설정 (ERP 01 5.43절, 4.6·7.9절). 환경설정(개발자) 아래 화면이라 Administrator만 연다(8.1절)."""

import pytest
from sqlalchemy import select

from plant_common import approval as reg
from plant_common import clock
from plant_common.codes import code

from erp.modules.sy import appr
from erp.modules.sy.models import SyApprDocCfg, SyApprDocProg, SyApprLink, SyProgram
from erp.modules.sy.seed.s120_menus import add_program

P = "/api/v1/sy/FrmWSYApprDocCfg"


@reg.appr_confirm("시험확정")
def _confirm(s, doc_seq, confirmer):
    return {}


@reg.appr_body("TstDoc.body")
def _body(s, doc_seq):
    return reg.ApprBody(head=[], spec={}, amount=0)


def _q(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _save(c, doc=(), prog=()):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"doc": list(doc), "prog": list(prog)}})


def _doc(cd="TstDoc", **kw):
    return {"_state": "A", "doc_kind_cd": cd, "doc_kind_name": "시험문서", "gw_form_cd": "ERP_TST", "gw_form_name": "시험 양식",
            "title_format": "{문서명}_{부서}_{문서번호}", "use_yn": True, "confirm_yn": True, "confirm_name": "시험확정",
            "print_service": "TstDoc.body", "cancel_check_level": 1, **kw}


@pytest.fixture()
def tt_prog(db):
    with db() as s:
        add_program(s, "FrmWTTDoc", "시험문서", "입력", 1, "회계")


def _prog(cd="TstDoc", **kw):
    return {"_state": "A", "doc_kind_cd": cd, "seq_ctrl_name": "doc_seq", "no_ctrl_name": "doc_no", **kw}


def _prog_seq(db, pid="FrmWTTDoc"):
    with db() as s:
        return s.scalars(select(SyProgram).where(SyProgram.program_id == pid)).one().program_seq


def test_def_and_seed_5_43(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert [s["id"] for s in d["sheets"]] == ["doc", "prog"]
    assert {f["name"] for f in d["sheets"][0]["columns"] if f.get("required")} == {
        "doc_kind_cd", "doc_kind_name", "gw_form_cd", "title_format"}
    sh = _q(admin)
    docs = {r["doc_kind_cd"]: r for r in sh["doc"]["rows"]}
    assert list(docs)[:5] == ["ApprovalReqPMS", "PjtBudget", "Slip", "ApprovalReq", "PjtOSContract"]
    assert docs["PjtBudget"]["confirm_target_nm"] == "프로젝트실행예산" and docs["PjtBudget"]["gw_form_cd"] == "ERP_PJT_BGT"
    assert [docs[k]["use_yn"] for k in list(docs)[:5]] == [True, True, True, False, False]  # 2차 행은 사용여부를 끈다


def test_dev_only_administrator_8_1(make_user, login_as):
    make_user("mgr", ["관리자"])
    c = login_as("mgr")
    assert c.get(f"{P}/def").status_code == 403
    assert _save(c, [_doc()]).status_code == 403
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 403


def test_add_doc_with_program_sets_head_table(admin, db, tt_prog):
    r = _save(admin, [_doc()], [_prog(program_seq=_prog_seq(db))])
    assert r.status_code == 200, r.text
    sh = _q(admin)
    p = next(x for x in sh["prog"]["rows"] if x["doc_kind_cd"] == "TstDoc")
    assert p["head_table"] == "tt_appr_doc" and p["program_cd"] == "FrmWTTDoc" and p["serl"] == 1
    # 결재 연동 엔진이 이 설정을 그대로 읽는다(7.9절)
    with db() as s:
        c = appr.doc_cfg(s, "TstDoc")
        pr = appr.doc_prog(s, c)
        assert pr.head_table == "tt_appr_doc" and pr.seq_ctrl_name == "doc_seq" and c.confirm_name == "시험확정"
    # 변경 이력 팝업(sy_appr_doc_cfg는 변경 이력 대상)
    seq = next(x for x in sh["doc"]["rows"] if x["doc_kind_cd"] == "TstDoc")["doc_kind_seq"]
    hist = admin.get("/api/v1/sy/change-log", params={"program_id": "FrmWSYApprDocCfg", "table": "sy_appr_doc_cfg",
                                                      "key": str(seq)}).json()["rows"]
    assert any(h["action"] == "추가" for h in hist)


def test_head_table_and_control_names(admin, db, tt_prog):
    ps = _prog_seq(db)
    r = _save(admin, [_doc()], [_prog(program_seq=ps, seq_ctrl_name="no_such")])
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "prog"
    r = _save(admin, [_doc()], [_prog(program_seq=ps, no_ctrl_name="doc_no_x")])
    assert r.status_code == 422
    r = _save(admin, [_doc()], [_prog(program_seq=999999)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "program_seq"
    r = _save(admin, [], [_prog("NoSuchDoc", program_seq=ps)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "doc_kind_cd"
    # 문서번호 칸이 다르면 테이블 구분이 다른 칸을 가진 것으로 보지 않는다
    assert _save(admin, [_doc()], [_prog(program_seq=ps, no_ctrl_name="appr_status")]).status_code == 200


def test_required_and_unique_and_level(admin):
    assert _save(admin, [_doc(gw_form_cd=None)]).status_code == 422
    assert _save(admin, [_doc("PjtBudget")]).status_code == 422                     # 결재문서번호 중복
    assert _save(admin, [_doc(cancel_check_level=3)]).status_code == 422
    assert _save(admin, [_doc(cancel_check_level=2)]).status_code == 200


def test_registered_handlers_only_5_43(admin):
    # 확정명·진행명·출력서비스명은 코드에 등록된 처리를 고른다
    assert _save(admin, [_doc(confirm_name="없는처리")]).status_code == 422
    assert _save(admin, [_doc(progress_yn=True, progress_name="없는진행")]).status_code == 422
    assert _save(admin, [_doc(print_service="없는본문")]).status_code == 422
    assert _save(admin, [_doc()]).status_code == 200
    # seed에 들어 있는(아직 02·03·05가 등록하지 않은) 이름은 바꾸지 않는 한 그대로 둘 수 있다
    row = next(r for r in _q(admin)["doc"]["rows"] if r["doc_kind_cd"] == "PjtBudget")
    assert row["confirm_name"] == "예산확정"
    assert _save(admin, [{**row, "_state": "U", "sort_order": 9}]).status_code == 200
    row = next(r for r in _q(admin)["doc"]["rows"] if r["doc_kind_cd"] == "PjtBudget")
    assert _save(admin, [{**row, "_state": "U", "confirm_name": "예산확정2"}]).status_code == 422


def test_doc_kind_cd_fixed_after_save(admin):
    row = next(r for r in _q(admin)["doc"]["rows"] if r["doc_kind_cd"] == "Slip")
    r = _save(admin, [{**row, "_state": "U", "doc_kind_cd": "Slip2"}])
    assert r.status_code == 422 and "바꿀 수 없" in r.json()["errors"][0]["message"]
    assert _save(admin, [{**row, "_state": "U", "doc_kind_name": "회계전표(고침)"}]).status_code == 200


def _link(db, doc_cd, status, doc_seq=1, rnd=1):
    with db() as s:
        c = s.scalars(select(SyApprDocCfg).where(SyApprDocCfg.doc_kind_cd == doc_cd)).one()
        s.add(SyApprLink(doc_kind_seq=c.doc_kind_seq, erp_doc_seq=doc_seq, erp_doc_no=f"N{doc_seq}", appr_round=rnd,
                         link_status=code("1009", status), requested_at=clock.now(), last_event_serl=0, last_reply_serl=0))


@pytest.mark.parametrize("status", ["작성중", "결재중", "보류"])
def test_cannot_turn_off_while_in_progress_5_43(admin, db, status):
    _link(db, "PjtBudget", status)
    row = next(r for r in _q(admin)["doc"]["rows"] if r["doc_kind_cd"] == "PjtBudget")
    r = _save(admin, [{**row, "_state": "U", "use_yn": False}])
    assert r.status_code == 409 and "진행 중" in r.json()["message"]
    assert _save(admin, [{**row, "_state": "U", "remark": None, "doc_kind_name": "고침"}]).status_code == 200


def test_can_turn_off_when_finished_and_delete_rules(admin, db):
    _link(db, "PjtBudget", "결재완료")
    row = next(r for r in _q(admin)["doc"]["rows"] if r["doc_kind_cd"] == "PjtBudget")
    assert _save(admin, [{**row, "_state": "U", "use_yn": False}]).status_code == 200
    # 상신 이력이 있는 문서 종류는 지울 수 없다
    row = next(r for r in _q(admin)["doc"]["rows"] if r["doc_kind_cd"] == "PjtBudget")
    r = _save(admin, [{**row, "_state": "D"}])
    assert r.status_code == 409 and "사용여부" in r.json()["message"]


def test_delete_without_history_removes_program_rows(admin, db, tt_prog):
    assert _save(admin, [_doc()], [_prog(program_seq=_prog_seq(db))]).status_code == 200
    row = next(r for r in _q(admin)["doc"]["rows"] if r["doc_kind_cd"] == "TstDoc")
    assert _save(admin, [{**row, "_state": "D"}]).status_code == 200
    with db() as s:
        assert s.scalars(select(SyApprDocCfg).where(SyApprDocCfg.doc_kind_cd == "TstDoc")).first() is None
        assert s.scalars(select(SyApprDocProg).where(SyApprDocProg.doc_kind_seq == row["doc_kind_seq"])).first() is None


def test_program_rows_update_delete(admin, db, tt_prog):
    assert _save(admin, [_doc()], [_prog(program_seq=_prog_seq(db))]).status_code == 200
    p = next(x for x in _q(admin)["prog"]["rows"] if x["doc_kind_cd"] == "TstDoc")
    assert _save(admin, [], [{**p, "_state": "U", "seq_ctrl_name": "doc_no", "no_ctrl_name": "doc_seq"}]).status_code == 200
    again = next(x for x in _q(admin)["prog"]["rows"] if x["doc_kind_cd"] == "TstDoc")
    assert again["seq_ctrl_name"] == "doc_no"
    # 행을 다른 결재문서번호로 옮길 수 없다
    assert _save(admin, [], [{**again, "_state": "U", "doc_kind_cd": "Slip"}]).status_code == 422
    assert _save(admin, [], [{**again, "_state": "D"}]).status_code == 200
    assert not [x for x in _q(admin)["prog"]["rows"] if x["doc_kind_cd"] == "TstDoc"]
