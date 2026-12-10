"""권한변경내역조회(프로세스메뉴) (ERP 01 5.25절, 7.8절)."""

import json

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from erp.modules.sy.models import SyAuthChangeLog, SyProcMenu

from .auth_bundle_helpers import P, action, group_seq, period_cond, query, save, user_seq

PG = "FrmWSYAuthChgList"


def _list(c, **cond):
    r = query(c, PG, {**period_cond(), **cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def _menu_seq(db, menu_id):
    with db() as s:
        return s.scalars(select(SyProcMenu.proc_menu_seq).where(SyProcMenu.proc_menu_id == menu_id)).one()


def _grant_menu(admin, db, group, menu_id, value=True):
    return save(admin, "FrmWSYGroupMenuAuth", None,
                {"menu": [{"_state": "U", "proc_menu_seq": _menu_seq(db, menu_id), f"g{group_seq(db, group)}": value}]})


def _add_member(admin, db, group, uid):
    return save(admin, "FrmWSYUserGroup", {"group_seq": group_seq(db, group)},
                {"member": [{"_state": "A", "user_seq": user_seq(db, uid)}]})


def test_def_and_required_period(admin):
    d = admin.get(f"{P(PG)}/def").json()["def"]
    assert d["buttons"] == ["query"] and {c["name"] for c in d["cond"] if c.get("required")} == {"work_from", "work_to"}
    r = query(admin, PG, {})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "cond"
    labels = [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert labels[:12] == ["프로세스메뉴명", "작업일시", "작업자", "작업자ID", "처리유형", "작업프로그램", "권한설정유형", "권한대상",
                           "읽고쓰기", "읽기", "엑셀", "출력"]


def test_menu_grant_row_has_menu_name_target_and_bits(admin, db):
    assert _grant_menu(admin, db, "인사", "OPR-001").status_code == 200
    r = _list(admin)[0]
    assert (r["proc_menu_name"], r["work_kind"], r["auth_set_kind_nm"], r["target"]) == ("[운영] 사용자등록/권한", "추가", "그룹", "인사")
    assert (r["can_rw"], r["can_read"], r["can_excel"], r["can_print"], r["can_amount"]) == (True,) * 5
    assert r["worker_id"] == "admin" and r["program_nm"] == "그룹별권한등록"
    assert json.loads(r["detail"])["proc_menu_id"] == "OPR-001"


def test_member_change_has_no_menu_name(admin, make_user, db):
    # 5.25 규칙: 그룹 구성원 변경은 프로세스메뉴명이 비어 있는 행으로 나온다
    make_user("kim", [])
    assert _add_member(admin, db, "구매/수입", "kim").status_code == 200
    r = _list(admin)[0]
    assert r["proc_menu_name"] is None and r["auth_set_kind_nm"] == "그룹구성원" and r["target"] == "구매/수입"
    assert r["can_rw"] is None and json.loads(r["detail"])["user_id"] == "kim"
    assert r["program_nm"] == "사용자그룹등록"


def test_user_target_shown_as_user_id(admin, make_user, db):
    make_user("lee", [])
    save(admin, "FrmWSYSpecialAuth", {"action_seq": next(
        x["action_seq"] for x in query(admin, "FrmWSYSpecialAuth").json()["sheets"]["action"]["rows"])},
        {"grant": [{"_state": "A", "user_seq": user_seq(db, "lee")}]})
    r = _list(admin, work_kind="추가")[0]
    assert r["auth_set_kind_nm"] == "특별권한" and r["target"] == "lee"


def test_filters_group_kind_menu_and_period(admin, make_user, db):
    make_user("kim", [])
    _grant_menu(admin, db, "인사", "OPR-001")
    _grant_menu(admin, db, "회계", "OPR-003")
    _add_member(admin, db, "구매/수입", "kim")
    _grant_menu(admin, db, "회계", "OPR-003", False)
    assert {r["target"] for r in _list(admin, group_seq=group_seq(db, "회계"))} == {"회계"}
    assert {r["work_kind"] for r in _list(admin, group_seq=group_seq(db, "회계"))} == {"추가", "삭제"}
    assert [r["work_kind"] for r in _list(admin, work_kind="삭제")] == ["삭제"]
    assert {r["proc_menu_name"] for r in _list(admin, proc_menu_name="사용자등록")} == {"[운영] 사용자등록/권한"}
    assert query(admin, PG, {"work_from": "2020-01-01", "work_to": "2020-01-31"}).json()["sheets"]["sheet1"]["rows"] == []
    assert len(_list(admin)) == 4


def test_detail_and_confirm_changes_are_listed(admin, db):
    # 7.8절 권한 변경 기록 대상: 세부권한·확정권한
    rows_ = [r for r in query(admin, "FrmWSYGroupDetailAuth", {"group_seq": group_seq(db, "구매/수입")}).json()["sheets"]["sheet1"]["rows"]
             if r["proc_menu_id"] == "BAS-002"]
    save(admin, "FrmWSYGroupDetailAuth", None, {"sheet1": [{**rows_[0], "_state": "U", "can_excel": False}]})
    save(admin, "FrmWSYConfirmAuth", {"confirm_target": code("1020", "프로젝트")},
         {"grp": [{"_state": "A", "group_seq": group_seq(db, "품질"), "can_confirm": True}]})
    got = _list(admin)
    kinds = [r["auth_set_kind_nm"] for r in got]
    assert kinds == ["확정권한", "그룹세부"]
    assert got[1]["can_excel"] is False and got[1]["proc_menu_name"] == "[기본] 거래처정보"
    assert got[0]["proc_menu_name"] is None


def test_secret_in_detail_is_hidden(admin, db):
    with db() as s:
        s.add(SyAuthChangeLog(work_at=clock.now(), worker_user_seq=None, work_kind="수정",
                              auth_set_kind=code("1007", "그룹", session=s), detail=json.dumps({"token": "abc123", "ok": 1})))
    r = _list(admin)[0]
    assert r["worker_nm"] == "시스템" and "abc123" not in r["detail"] and json.loads(r["detail"])["ok"] == 1


def test_records_cannot_be_changed_and_access_control(admin, make_user, login_as, db):
    assert save(admin, PG, None, {"sheet1": [{"_state": "D", "log_seq": 1}]}).status_code == 422  # 공용 틀이 editable=False·row_delete=False 시트의 변경 행을 먼저 거절한다
    assert admin.post(f"{P(PG)}/delete", json={"key": {"log_seq": 1}}).status_code == 403
    make_user("mgr", ["관리자"])
    m = login_as("mgr")
    assert query(m, PG, period_cond()).status_code == 200 and save(m, PG, None, {"sheet1": []}).status_code == 403
    make_user("acc", ["회계"])
    assert query(login_as("acc"), PG, period_cond()).status_code == 403
    _ = action
