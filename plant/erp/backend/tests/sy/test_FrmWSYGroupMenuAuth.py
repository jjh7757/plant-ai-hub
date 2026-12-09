"""그룹별권한등록 (ERP 01 5.15절, 7.1절)."""

from sqlalchemy import select

from plant_common.codes import code_name

from erp.modules.sy.models import (
    SyAuthChangeLog, SyGroupDetailAuth, SyGroupMenuAuth, SyProcMenu, SyProgram, SyUserProgExcept,
)

from erp.modules.sy.seed.s130_groups import GROUPS as ERP01_GROUPS

from .auth_bundle_helpers import action, group_seq, query, rows, save, user_seq, P

PG = "FrmWSYGroupMenuAuth"


def _menu_seq(db, menu_id):
    with db() as s:
        return s.scalars(select(SyProcMenu.proc_menu_seq).where(SyProcMenu.proc_menu_id == menu_id)).one()


def _grid(admin):
    r = query(admin, PG).json()
    return r["sheets"]["menu"]["columns"], {x["proc_menu_id"]: x for x in r["sheets"]["menu"]["rows"]}


def _col(db, group):
    return f"g{group_seq(db, group)}"


def _set(admin, db, menu_id, group, value):
    return save(admin, PG, None, {"menu": [{"_state": "U", "proc_menu_seq": _menu_seq(db, menu_id), _col(db, group): value}]})


def test_def_buttons_jump_layout(admin):
    d = admin.get(f"{P(PG)}/def").json()["def"]
    assert d["buttons"] == ["query", "save"] and [a["label"] for a in d["actions"]] == ["Tree조회"]
    assert d["jumps"][0]["target"] == "FrmWSYGroupDetailAuth" and d["jumps"][0]["from"] == "menu"
    assert d["layout"]["left"] == ["tree"]


def test_dynamic_group_columns_follow_group_order(admin, db):
    cols, grid = _grid(admin)
    names = [c["label"] for c in cols[3:]]
    own = [g[0] for g in ERP01_GROUPS]  # 다른 모듈이 더한 그룹(원가·경영진)은 ERP 01 그룹 뒤에 붙는다
    assert own == ["Administrator", "관리자", "인사", "회계", "영업/수출", "구매/수입", "생산", "품질", "프로젝트", "협력사"]
    assert names[:len(own)] == own
    admin_col = next(c for c in cols if c["label"] == "Administrator")
    assert admin_col["readonly"] is True and admin_col["type"] == "check"
    row = grid["OPR-001"]  # 8.1 seed: 관리자 R
    assert row[_col(db, "Administrator")] is True and row[_col(db, "관리자")] is True and row[_col(db, "인사")] is False
    assert grid["BAS-001"][_col(db, "구매/수입")] is True


def test_conditions_and_left_tree(admin, db):
    q = query(admin, PG, {"proc_menu_name": "사용자등록"}).json()
    assert [r["proc_menu_id"] for r in q["sheets"]["menu"]["rows"]] == ["OPR-001"]
    tree = q["sheets"]["tree"]["rows"]
    assert tree[0]["main_menu_nm"] and any(r["proc_menu_id"] == "OPR-001" for r in tree)
    q = query(admin, PG, {"group_name": "인사"}).json()
    assert [c["label"] for c in q["sheets"]["menu"]["columns"][3:]] == ["인사"]
    # 왼쪽 행을 고르면 그 프로세스 메뉴 한 줄만 준다
    one = query(admin, PG, key={"proc_menu_seq": _menu_seq(db, "BAS-001")}, frm="tree").json()
    assert [r["proc_menu_id"] for r in one["sheets"]["menu"]["rows"]] == ["BAS-001"] and "tree" not in one["sheets"]
    t = action(admin, PG, "tree").json()["result"]["tree"]
    assert any(n["children"] for n in t) and {c["id"] for n in t for c in n["children"]} >= {"OPR-001", "BAS-001"}


def test_check_creates_all_five_details_and_takes_effect(admin, make_user, login_as, db):
    # 5.15 규칙: 체크하면 프로세스 메뉴 권한이 생기고 세부권한 다섯 개가 모두 켜진 채로 만들어진다
    make_user("hr", ["인사"])
    assert login_as("hr").get("/api/v1/sy/FrmWSYUser/def").status_code == 403
    r = _set(admin, db, "OPR-001", "인사", True)
    assert r.status_code == 200, r.text
    gs, ms = group_seq(db, "인사"), _menu_seq(db, "OPR-001")
    with db() as s:
        assert s.get(SyGroupMenuAuth, (gs, ms)) is not None
        d = s.get(SyGroupDetailAuth, (gs, ms))
        assert (d.can_rw, d.can_read, d.can_excel, d.can_print, d.can_amount) == (True,) * 5
    a = login_as("hr").get("/api/v1/sy/FrmWSYUser/def").json()["auth"]  # 7.1: 다음 로그인부터 효력
    assert a["can_read"] and a["can_rw"]
    menu = login_as("hr").get("/api/v1/sy/menu").json()["menu"]
    assert any(c["id"] == "OPR-001" for n in menu for c in n["children"])
    with db() as s:
        log = s.scalars(select(SyAuthChangeLog).order_by(SyAuthChangeLog.log_seq.desc())).first()
        assert (log.work_kind, code_name(log.auth_set_kind), log.proc_menu_seq, log.target_group_seq) == ("추가", "그룹", ms, gs)
        assert (log.can_rw, log.can_read, log.can_excel, log.can_print, log.can_amount) == (True,) * 5
        assert log.worker_user_seq == user_seq(db, "admin")


def test_uncheck_deletes_menu_and_details(admin, make_user, login_as, db):
    make_user("buyer", ["구매/수입"])
    assert login_as("buyer").get("/api/v1/da/FrmWDACust/def").status_code == 200
    gs, ms = group_seq(db, "구매/수입"), _menu_seq(db, "BAS-002")
    assert _set(admin, db, "BAS-002", "구매/수입", False).status_code == 200
    with db() as s:
        assert s.get(SyGroupMenuAuth, (gs, ms)) is None and s.get(SyGroupDetailAuth, (gs, ms)) is None
        log = s.scalars(select(SyAuthChangeLog).order_by(SyAuthChangeLog.log_seq.desc())).first()
        assert (log.work_kind, code_name(log.auth_set_kind)) == ("삭제", "그룹") and "can_rw" in log.detail
    assert login_as("buyer").get("/api/v1/da/FrmWDACust/def").status_code == 403
    # 같은 값으로 다시 저장하면 바뀐 것이 없다
    assert _set(admin, db, "BAS-002", "구매/수입", False).status_code == 200
    with db() as s:
        assert len(list(s.scalars(select(SyAuthChangeLog).where(SyAuthChangeLog.work_kind == "삭제")))) == 1


def test_administrator_column_cannot_be_changed(admin, db):
    # 5.15 규칙: Administrator 열은 보이되 고칠 수 없다(항상 전체 권한)
    r = _set(admin, db, "OPR-003", "Administrator", False)
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert e["block"] == "menu" and e["field"] == _col(db, "Administrator")
    assert _set(admin, db, "OPR-003", "Administrator", True).status_code == 200  # 체크된 채로 오는 것은 그대로 둔다
    with db() as s:
        assert s.scalars(select(SyGroupMenuAuth).where(SyGroupMenuAuth.group_seq == group_seq(db, "Administrator"))).first() is None


def test_unknown_menu_or_group_rejected(admin, db):
    r = save(admin, PG, None, {"menu": [{"_state": "U", "proc_menu_seq": 99999, "g1": True}]})
    assert r.status_code == 422
    r = save(admin, PG, None, {"menu": [{"_state": "U", "proc_menu_seq": _menu_seq(db, "OPR-001"), "g99999": True}]})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "g99999"


def test_jump_to_detail_picks_a_group_holding_the_menu(admin, db):
    r = admin.post(f"{P(PG)}/jump/to_detail", json={"rows": [{"proc_menu_seq": _menu_seq(db, "BAS-001")}]})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["program_id"] == "FrmWSYGroupDetailAuth" and j["cond"]["proc_menu_seq"] == _menu_seq(db, "BAS-001")  # 응답 ③
    assert j["cond"]["group_seq"] == group_seq(db, "관리자")  # 이 메뉴를 가진 첫 그룹(Administrator 제외)
    assert admin.post(f"{P(PG)}/jump/to_detail", json={"rows": []}).status_code == 404


def test_denied_without_authority(make_user, login_as, db):
    # 8.1: 권한 화면은 Administrator만. 그룹 관리자도 못 연다
    for who, grp in (("acc", "회계"), ("mgr", "관리자")):
        make_user(who, [grp])
        c = login_as(who)
        assert query(c, PG).status_code == 403
        assert save(c, PG, None, {"menu": [{"_state": "U", "proc_menu_seq": 1, "g1": True}]}).status_code == 403
    # 자기 그룹에 권한을 주는 우회: 예외 권한으로 화면이 열려도 서버가 Administrator가 아니면 거절한다
    with db() as s:
        p = s.scalars(select(SyProgram).where(SyProgram.program_id == PG)).one()
        s.add(SyUserProgExcept(user_seq=user_seq(db, "mgr"), program_seq=p.program_seq, can_rw=True, can_read=True))
    c = login_as("mgr")
    gm = f"g{group_seq(db, '관리자')}"
    r = save(c, PG, None, {"menu": [{"_state": "U", "proc_menu_seq": _menu_seq(db, "OPR-003"), gm: True}]})
    assert r.status_code == 403 and "Administrator" in r.json()["message"]
    with db() as s:
        assert s.get(SyGroupMenuAuth, (group_seq(db, "관리자"), _menu_seq(db, "OPR-003"))) is None
