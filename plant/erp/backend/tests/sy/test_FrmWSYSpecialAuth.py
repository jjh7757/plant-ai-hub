"""특별권한등록 (ERP 01 5.22c절, 3.7절)."""

from datetime import timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.web import Principal

from erp.modules.sy.models import SyAction, SyAuthChangeLog, SyProgram, SySpecialAuth, SyUserProgExcept
from erp.modules.sy.services import action_allowed

from .auth_bundle_helpers import query, rows, save, user_seq, P

PG = "FrmWSYSpecialAuth"
CD = "AC.SUPERUSER"


def _aseq(db, cd=CD):
    with db() as s:
        return s.scalars(select(SyAction.action_seq).where(SyAction.action_cd == cd)).one()


def _open(admin, db):
    return query(admin, PG, key={"action_seq": _aseq(db)}, frm="action").json()


def _put(admin, db, grant):
    return save(admin, PG, {"action_seq": _aseq(db)}, {"grant": grant})


def _allowed(db, user_id):
    with db() as s:
        return action_allowed(s, Principal(user_seq=user_seq(db, user_id), user_id=user_id), CD)


def _mine(admin, db, uid):
    return next(x for x in _open(admin, db)["sheets"]["grant"]["rows"] if x["user_id"] == uid)


def test_left_list_special_only(admin):
    r = query(admin, PG).json()
    assert r["head"] is None
    assert [x["action_cd"] for x in r["sheets"]["action"]["rows"]] == [CD]  # 1차는 회계SuperUser 하나
    assert admin.get(f"{P(PG)}/def").json()["def"]["layout"]["left"] == ["action"]


def test_grant_and_revoke_logged(admin, make_user, db):
    # 5.22c 규칙: 사용자에게만 준다. 부여·회수는 권한 변경 기록(특별권한)에 남는다
    make_user("lee", [])
    assert _allowed(db, "lee") is False
    today = clock.today()
    r = _put(admin, db, [{"_state": "A", "user_seq": user_seq(db, "lee"), "grant_from": str(today), "grant_to": None, "remark": "월마감"}])
    assert r.status_code == 200, r.text
    assert _allowed(db, "lee") is True
    row = _mine(admin, db, "lee")
    assert row["remark"] == "월마감" and row["grant_from"] == str(today) and row["grant_to"] is None
    assert _put(admin, db, [{**row, "_state": "D"}]).status_code == 200
    assert _allowed(db, "lee") is False
    with db() as s:
        logs = list(s.scalars(select(SyAuthChangeLog).order_by(SyAuthChangeLog.log_seq)))
        assert [(x.work_kind, code_name(x.auth_set_kind), x.target_user_seq) for x in logs] == [
            ("추가", "특별권한", user_seq(db, "lee")), ("삭제", "특별권한", user_seq(db, "lee"))]
        assert logs[0].worker_user_seq == user_seq(db, "admin") and "AC.SUPERUSER" in logs[0].detail


def test_expiry_and_start_date_decide_the_right(admin, make_user, db):
    # 5.22c 규칙: 만료일이 지나면 권한이 없다
    make_user("lee", [])
    today = clock.today()
    uid = user_seq(db, "lee")
    _put(admin, db, [{"_state": "A", "user_seq": uid, "grant_from": str(today - timedelta(days=10)), "grant_to": str(today)}])
    assert _allowed(db, "lee") is True  # 만료일 당일까지
    row = _mine(admin, db, "lee")
    assert _put(admin, db, [{**row, "_state": "U", "grant_to": str(today - timedelta(days=1))}]).status_code == 200
    assert _allowed(db, "lee") is False
    row = _mine(admin, db, "lee")
    assert _put(admin, db, [{**row, "_state": "U", "grant_from": str(today + timedelta(days=1)), "grant_to": None}]).status_code == 200
    assert _allowed(db, "lee") is False  # 부여일 전
    with db() as s:
        assert [x.work_kind for x in s.scalars(select(SyAuthChangeLog).order_by(SyAuthChangeLog.log_seq))] == ["추가", "수정", "수정"]


def test_date_order_duplicate_and_unknown(admin, make_user, db):
    make_user("lee", [])
    uid = user_seq(db, "lee")
    r = _put(admin, db, [{"_state": "A", "user_seq": uid, "grant_from": "2026-12-10", "grant_to": "2026-12-01"}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "grant_to"
    assert _put(admin, db, [{"_state": "A", "user_seq": uid}]).status_code == 200
    r = _put(admin, db, [{"_state": "A", "user_seq": uid}])
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "grant"
    assert _put(admin, db, [{"_state": "A", "user_seq": 99999}]).status_code == 422
    assert save(admin, PG, {"action_seq": 99999}, {}).status_code == 404


def test_button_action_rejected_here(admin, db):
    # 버튼 Action은 Action권한등록에서 준다
    r = save(admin, PG, {"action_seq": _aseq(db, "AC.BIZCLOSE")}, {"grant": [{"_state": "A", "user_seq": user_seq(db, "admin")}]})
    assert r.status_code == 409
    with db() as s:
        assert s.scalars(select(SySpecialAuth).where(SySpecialAuth.action_seq == _aseq(db, "AC.BIZCLOSE"))).first() is None


def test_only_administrator_opens_it(make_user, login_as, db):
    # 5.22c 규칙: 이 화면은 Administrator만 연다. 예외 권한을 잘못 줘도 서버가 거절한다(조회·저장 모두)
    for who, grp in (("acc", "회계"), ("mgr", "관리자")):
        make_user(who, [grp])
        c = login_as(who)
        assert query(c, PG).status_code == 403
        assert save(c, PG, {"action_seq": 1}, {}).status_code == 403
    with db() as s:
        p = s.scalars(select(SyProgram).where(SyProgram.program_id == PG)).one()
        s.add(SyUserProgExcept(user_seq=user_seq(db, "mgr"), program_seq=p.program_seq, can_rw=True, can_read=True))
    c = login_as("mgr")
    assert c.get(f"{P(PG)}/def").status_code == 200  # 화면 권한 자체는 예외가 주었다
    r = query(c, PG)
    assert r.status_code == 403 and "Administrator" in r.json()["message"]
    r = save(c, PG, {"action_seq": _aseq(db)}, {"grant": [{"_state": "A", "user_seq": user_seq(db, "mgr")}]})
    assert r.status_code == 403
    assert _allowed(db, "mgr") is False
    _ = rows
