"""확정권한등록 (ERP 01 5.21절, 3.8·7.3절)."""

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Forbidden
from plant_common.web import Principal

from erp.modules.sy.models import SyAuthChangeLog, SyConfirmAuth, SyProgram, SyUserProgExcept
from erp.modules.sy.services import check_confirm

from .auth_bundle_helpers import action, group_seq, query, rows, save, user_seq, P

PG = "FrmWSYConfirmAuth"


def _open(admin, target):
    return query(admin, PG, key={"confirm_target": code("1020", target)}, frm="target").json()


def _put(admin, db, target, grp=None, usr=None):
    head = {"confirm_target": code("1020", target)}
    return save(admin, PG, head, {k: v for k, v in (("grp", grp), ("usr", usr)) if v is not None})


def _can(db, target, user_id, groups):
    with db() as s:
        u = Principal(user_seq=user_seq(db, user_id), user_id=user_id, group_seqs=tuple(group_seq(db, g) for g in groups))
        try:
            check_confirm(target, u, session=s)
            return True
        except Forbidden:
            return False


def test_def_layout_tabs(admin):
    d = admin.get(f"{P(PG)}/def").json()["def"]
    assert d["layout"]["left"] == ["target"] and [t["label"] for t in d["tabs"]] == ["그룹", "사용자"]
    assert d["head"]["key"] == ["confirm_target"]


def test_left_list_has_every_target_with_use_flag(admin):
    r = query(admin, PG).json()
    assert r["head"] is None and list(r["sheets"]) == ["target"]
    got = {x["confirm_target_nm"]: x for x in r["sheets"]["target"]["rows"]}
    assert {"프로젝트", "프로젝트실행예산", "프로젝트외주계약", "구매요청"} <= set(got)  # 3.8: 대분류 1020의 소분류마다 한 줄
    assert got["프로젝트"]["use_yn"] is True and got["구매요청"]["use_yn"] is False and got["프로젝트"]["owner_doc"] == "02"
    assert [x["confirm_target_nm"] for x in rows(admin, PG, "target", {"confirm_target": code("1020", "구매요청")})] == ["구매요청"]


def test_group_grant_takes_effect_and_logged(admin, make_user, db):
    # 5.21 규칙·7.3: 확정권한이 있는 그룹 구성원만 확정한다. 변경은 권한 변경 기록(확정권한)에 남는다
    make_user("pm", ["품질"])
    assert _can(db, "프로젝트", "pm", ["품질"]) is False
    r = _put(admin, db, "프로젝트", grp=[{"_state": "A", "group_seq": group_seq(db, "품질"), "can_confirm": True, "can_cancel": False}])
    assert r.status_code == 200, r.text
    assert _can(db, "프로젝트", "pm", ["품질"]) is True
    def mine():
        return next(x for x in _open(admin, "프로젝트")["sheets"]["grp"]["rows"] if x["group_nm"] == "품질")

    g = [mine()]
    assert g[0]["can_confirm"] is True and g[0]["can_cancel"] is False
    with db() as s:
        log = s.scalars(select(SyAuthChangeLog).order_by(SyAuthChangeLog.log_seq.desc())).first()
        assert (log.work_kind, code_name(log.auth_set_kind), log.target_group_seq) == ("추가", "확정권한", group_seq(db, "품질"))
        assert '"프로젝트"' in log.detail and '"can_confirm": true' in log.detail
        assert log.worker_user_seq == user_seq(db, "admin")
    # 수정: 확정을 끄고 확정취소를 켠다
    row = {**g[0], "_state": "U", "can_confirm": False, "can_cancel": True}
    assert _put(admin, db, "프로젝트", grp=[row]).status_code == 200
    assert _can(db, "프로젝트", "pm", ["품질"]) is False
    with db() as s:
        log = s.scalars(select(SyAuthChangeLog).order_by(SyAuthChangeLog.log_seq.desc())).first()
        assert log.work_kind == "수정" and '"before"' in log.detail
    # 삭제
    assert _put(admin, db, "프로젝트", grp=[{**mine(), "_state": "D"}]).status_code == 200
    assert "품질" not in [x["group_nm"] for x in _open(admin, "프로젝트")["sheets"]["grp"]["rows"]]
    with db() as s:
        assert [x.work_kind for x in s.scalars(select(SyAuthChangeLog))] == ["추가", "수정", "삭제"]


def test_user_grant(admin, make_user, db):
    make_user("lee", [])
    r = _put(admin, db, "프로젝트실행예산", usr=[{"_state": "A", "user_seq": user_seq(db, "lee"), "can_confirm": True, "can_cancel": True}])
    assert r.status_code == 200, r.text
    u = _open(admin, "프로젝트실행예산")["sheets"]["usr"]["rows"]
    assert [x for x in u if x["user_id"] == "lee"][0]["can_cancel"] is True
    with db() as s:
        a = s.scalars(select(SyConfirmAuth).where(SyConfirmAuth.user_seq == user_seq(db, "lee"))).one()
        assert a.group_seq is None  # 둘 중 하나만 채운다(6.3절)


def test_unused_target_can_be_registered_beforehand(admin, db):
    # 5.21 규칙: 확정기능사용여부가 꺼진 업무도 권한을 미리 등록할 수 있다(구매요청은 꺼져 있다)
    r = _put(admin, db, "구매요청", grp=[{"_state": "A", "group_seq": group_seq(db, "구매/수입"), "can_confirm": True}])
    assert r.status_code == 200, r.text
    assert "구매/수입" in [x["group_nm"] for x in _open(admin, "구매요청")["sheets"]["grp"]["rows"]]


def test_duplicate_and_unknown_rejected(admin, make_user, db):
    gs = group_seq(db, "품질")
    _put(admin, db, "프로젝트", grp=[{"_state": "A", "group_seq": gs, "can_confirm": True}])
    r = _put(admin, db, "프로젝트", grp=[{"_state": "A", "group_seq": gs, "can_confirm": True}])
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "grp"
    r = _put(admin, db, "프로젝트", grp=[{"_state": "A", "group_seq": 99999, "can_confirm": True}])
    assert r.status_code == 422
    r = _put(admin, db, "프로젝트", usr=[{"_state": "A", "user_seq": 99999, "can_confirm": True}])
    assert r.status_code == 422
    assert save(admin, PG, {"confirm_target": "9999999"}, {}).status_code == 422  # 없는 코드
    assert save(admin, PG, None, {}).status_code == 404
    assert query(admin, PG, key={"confirm_target": "9999999"}, frm="target").status_code == 404


def test_other_targets_rows_are_not_touched(admin, db):
    gs = group_seq(db, "품질")
    _put(admin, db, "프로젝트", grp=[{"_state": "A", "group_seq": gs, "can_confirm": True}])
    seq = next(x for x in _open(admin, "프로젝트")["sheets"]["grp"]["rows"] if x["group_nm"] == "품질")["confirm_auth_seq"]
    # 다른 업무의 화면 값으로 그 행을 고치려 해도 안 된다
    r = _put(admin, db, "구매요청", grp=[{"_state": "D", "confirm_auth_seq": seq, "group_seq": gs}])
    assert r.status_code == 422
    assert "품질" in [x["group_nm"] for x in _open(admin, "프로젝트")["sheets"]["grp"]["rows"]]


def test_denied_without_authority(make_user, login_as, db):
    for who, grp in (("acc", "회계"), ("mgr", "관리자")):
        make_user(who, [grp])
        c = login_as(who)
        assert query(c, PG).status_code == 403
        assert save(c, PG, {"confirm_target": code("1020", "프로젝트")}, {}).status_code == 403
    with db() as s:
        p = s.scalars(select(SyProgram).where(SyProgram.program_id == PG)).one()
        s.add(SyUserProgExcept(user_seq=user_seq(db, "mgr"), program_seq=p.program_seq, can_rw=True, can_read=True))
    mine = [{"_state": "A", "group_seq": group_seq(db, "관리자"), "can_confirm": True}]
    r = save(login_as("mgr"), PG, {"confirm_target": code("1020", "프로젝트")}, {"grp": mine})
    assert r.status_code == 403 and "Administrator" in r.json()["message"]
    with db() as s:
        assert s.scalars(select(SyConfirmAuth).where(SyConfirmAuth.group_seq == group_seq(db, "관리자"))).first() is None
    _ = (pytest, action, rows)
