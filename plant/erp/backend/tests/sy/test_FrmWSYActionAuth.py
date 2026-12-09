"""Action권한등록 (ERP 01 5.22b절, 3.7절)."""

from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.web import Principal

from erp.modules.sy.models import SyAction, SyAuthChangeLog, SyProgram, SyUserProgExcept
from erp.modules.sy.services import action_allowed

from .auth_bundle_helpers import group_seq, query, rows, save, user_seq, P

PG = "FrmWSYActionAuth"


def _aseq(db, cd):
    with db() as s:
        return s.scalars(select(SyAction.action_seq).where(SyAction.action_cd == cd)).one()


def _open(admin, db, cd):
    return query(admin, PG, key={"action_seq": _aseq(db, cd)}, frm="action").json()


def _put(admin, db, cd, grp=None, usr=None):
    return save(admin, PG, {"action_seq": _aseq(db, cd)}, {k: v for k, v in (("grp", grp), ("usr", usr)) if v is not None})


def _allowed(db, cd, user_id, groups=()):
    with db() as s:
        u = Principal(user_seq=user_seq(db, user_id), user_id=user_id, group_seqs=tuple(group_seq(db, g) for g in groups))
        return action_allowed(s, u, cd)


def test_left_list_is_button_kind_only(admin):
    r = query(admin, PG).json()
    assert r["head"] is None
    cds = [x["action_cd"] for x in r["sheets"]["action"]["rows"]]
    assert "AC.SLIP.APPROVE" in cds and "IF.OUTBOX.RESEND" in cds
    assert "AC.SUPERUSER" not in cds  # 특별은 특별권한등록에서
    found = rows(admin, PG, "action", {"action_cd": "RESEND"})
    assert [x["action_cd"] for x in found] == ["IF.OUTBOX.RESEND"] and found[0]["program_name"] == "연동대기열조회"
    ops = {x["action_cd"] for x in rows(admin, PG, "action", {"main_menu": code("1021", "운영/기본")})}
    assert {"IF.OUTBOX.RESEND", "SY.APPR.RECONFIRM"} <= ops and "AC.SLIP.APPROVE" not in ops  # 업무기능은 화면의 대메뉴로 거른다


def test_seed_group_rows_shown(admin, db):
    d = _open(admin, db, "IF.OUTBOX.RESEND")
    assert d["head"]["action_name"] == "연동 재전송·보류·취소"
    assert "관리자" in [x["group_nm"] for x in d["sheets"]["grp"]["rows"]]


def test_group_grant_and_revoke_changes_action_allowed(admin, make_user, db):
    # 5.22b 규칙, 3.7: 행이 있으면 허용이다
    make_user("buyer", [])
    assert _allowed(db, "PU.SETTLE.CANCEL", "buyer", ["구매/수입"]) is False
    r = _put(admin, db, "PU.SETTLE.CANCEL", grp=[{"_state": "A", "group_seq": group_seq(db, "구매/수입"), "remark": "정산 담당"}])
    assert r.status_code == 200, r.text
    assert _allowed(db, "PU.SETTLE.CANCEL", "buyer", ["구매/수입"]) is True
    rowsg = _open(admin, db, "PU.SETTLE.CANCEL")["sheets"]["grp"]["rows"]
    assert {"회계", "구매/수입"} <= {x["group_nm"] for x in rowsg}
    mine = next(x for x in rowsg if x["group_nm"] == "구매/수입")
    assert mine["remark"] == "정산 담당"
    assert _put(admin, db, "PU.SETTLE.CANCEL", grp=[{**mine, "_state": "D"}]).status_code == 200
    assert _allowed(db, "PU.SETTLE.CANCEL", "buyer", ["구매/수입"]) is False
    with db() as s:
        logs = [(x.work_kind, code_name(x.auth_set_kind), x.target_group_seq) for x in s.scalars(select(SyAuthChangeLog))]
        assert logs == [("추가", "Action", group_seq(db, "구매/수입")), ("삭제", "Action", group_seq(db, "구매/수입"))]


def test_button_hidden_for_screen_user_without_action(admin, make_user, login_as, db):
    # 3.7: 화면 권한이 있어도 Action권한이 없으면 그 버튼은 숨는다. 이 화면에서 주면 보인다
    make_user("acc", ["회계"])
    make_user("ifm", [])
    gs = group_seq(db, "관리자")
    assert _allowed(db, "IF.OUTBOX.RESEND", "ifm", ["회계"]) is False
    _put(admin, db, "IF.OUTBOX.RESEND", usr=[{"_state": "A", "user_seq": user_seq(db, "acc")}])
    assert _allowed(db, "IF.OUTBOX.RESEND", "acc") is True
    _ = gs


def test_user_grant_remark_update_and_logs(admin, make_user, db):
    make_user("lee", [])
    assert _put(admin, db, "CO.MONTHCLOSE", usr=[{"_state": "A", "user_seq": user_seq(db, "lee"), "remark": "임시"}]).status_code == 200
    assert _allowed(db, "CO.MONTHCLOSE", "lee") is True
    def mine():
        return next(x for x in _open(admin, db, "CO.MONTHCLOSE")["sheets"]["usr"]["rows"] if x["user_id"] == "lee")

    u = mine()
    assert u["remark"] == "임시"
    assert _put(admin, db, "CO.MONTHCLOSE", usr=[{**u, "_state": "U", "remark": "연장"}]).status_code == 200
    assert mine()["remark"] == "연장"
    with db() as s:
        logs = list(s.scalars(select(SyAuthChangeLog).order_by(SyAuthChangeLog.log_seq)))
        assert [x.work_kind for x in logs] == ["추가", "수정"]
        assert logs[0].worker_user_seq == user_seq(db, "admin") and logs[0].target_user_seq == user_seq(db, "lee")


def test_special_action_rejected_here(admin, make_user, db):
    # 3.7: 구분 특별은 사용자에게만, 특별권한등록에서
    make_user("lee", [])
    r = _put(admin, db, "AC.SUPERUSER", usr=[{"_state": "A", "user_seq": user_seq(db, "lee")}])
    assert r.status_code == 409
    with db() as s:
        assert s.scalars(select(SyAuthChangeLog)).first() is None


def test_duplicate_and_unknown(admin, make_user, db):
    gs = group_seq(db, "회계")
    r = _put(admin, db, "PU.SETTLE.CANCEL", grp=[{"_state": "A", "group_seq": gs}])  # 이미 seed로 있다
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "grp"
    assert _put(admin, db, "PU.SETTLE.CANCEL", grp=[{"_state": "A", "group_seq": 99999}]).status_code == 422
    assert _put(admin, db, "PU.SETTLE.CANCEL", usr=[{"_state": "A", "user_seq": 99999}]).status_code == 422
    assert save(admin, PG, {"action_seq": 99999}, {}).status_code == 404


def test_denied_without_authority(make_user, login_as, db):
    for who, grp in (("acc", "회계"), ("mgr", "관리자")):
        make_user(who, [grp])
        c = login_as(who)
        assert query(c, PG).status_code == 403
        assert save(c, PG, {"action_seq": 1}, {}).status_code == 403
    with db() as s:
        p = s.scalars(select(SyProgram).where(SyProgram.program_id == PG)).one()
        s.add(SyUserProgExcept(user_seq=user_seq(db, "mgr"), program_seq=p.program_seq, can_rw=True, can_read=True))
    mine = [{"_state": "A", "user_seq": user_seq(db, "mgr")}]
    r = save(login_as("mgr"), PG, {"action_seq": _aseq(db, "CO.MONTHCLOSE")}, {"usr": mine})
    assert r.status_code == 403 and "Administrator" in r.json()["message"]
    assert _allowed(db, "CO.MONTHCLOSE", "mgr") is False
    _ = P
