"""그룹별세부권한등록 (ERP 01 5.16절, 7.1절)."""

from sqlalchemy import select

from plant_common.codes import code_name

from erp.modules.sy.models import SyAuthChangeLog, SyGroupDetailAuth, SyProgram, SyUserProgExcept

from .auth_bundle_helpers import group_seq, query, rows, save, user_seq, P

PG = "FrmWSYGroupDetailAuth"
BITS = ("can_rw", "can_read", "can_excel", "can_print", "can_amount")


def _rows(admin, db, group="구매/수입", **cond):
    return {r["proc_menu_id"]: r for r in rows(admin, PG, "sheet1", {"group_seq": group_seq(db, group), **cond})}


def _put(admin, row, **bits):
    return save(admin, PG, None, {"sheet1": [{**row, "_state": "U", **bits}]})


def _get(db, group, menu_id):
    with db() as s:
        from erp.modules.sy.models import SyProcMenu

        ms = s.scalars(select(SyProcMenu.proc_menu_seq).where(SyProcMenu.proc_menu_id == menu_id)).one()
        d = s.get(SyGroupDetailAuth, (group_seq(db, group), ms))
        return {b: bool(getattr(d, b)) for b in BITS}


def test_group_required_and_only_granted_menus(admin, db):
    r = query(admin, PG, {})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "cond"
    got = _rows(admin, db)
    assert {"BAS-001", "BAS-002", "LGS-001"} <= set(got)  # 8.1: 구매/수입이 받은 프로세스 메뉴
    assert "OPR-001" not in got  # 체크되지 않은 메뉴는 나오지 않는다
    r = got["BAS-001"]
    assert (r["can_rw"], r["can_read"], r["can_excel"], r["can_print"], r["can_amount"]) == (True, True, True, True, False)
    assert r["main_menu_nm"] == "운영/기본" and r["group_name"] == "구매/수입" and r["proc_menu_name"] == "[기본] 품목정보"
    assert "BAS-002" in _rows(admin, db, proc_menu_name="거래처") and "BAS-001" not in _rows(admin, db, proc_menu_name="거래처")
    assert {"BAS-001", "BAS-002"} <= set(_rows(admin, db, main_menu=r["main_menu"]))


def test_rw_on_turns_read_on_and_read_off_turns_rw_off(admin, db):
    # 5.16 규칙: 읽고쓰기를 켜면 읽기도 켜지고, 읽기를 끄면 읽고쓰기도 꺼진다
    row = _rows(admin, db)["BAS-001"]
    assert _put(admin, row, can_read=False).status_code == 200  # rw가 켜져 있던 행에서 읽기를 끔
    assert _get(db, "구매/수입", "BAS-001") == {"can_rw": False, "can_read": False, "can_excel": True, "can_print": True, "can_amount": False}
    row = _rows(admin, db)["BAS-001"]
    assert row["can_rw"] is False
    assert _put(admin, row, can_rw=True).status_code == 200  # 읽기가 꺼진 행에서 읽고쓰기를 켬
    assert _get(db, "구매/수입", "BAS-001")["can_read"] is True and _get(db, "구매/수입", "BAS-001")["can_rw"] is True


def test_change_takes_effect_and_is_logged(admin, make_user, login_as, db):
    make_user("buyer", ["구매/수입"])
    assert login_as("buyer").get("/api/v1/da/FrmWDACust/def").json()["auth"]["can_rw"] is True
    row = _rows(admin, db)["BAS-002"]
    r = _put(admin, row, can_rw=False, can_amount=True)
    assert r.status_code == 200, r.text
    a = login_as("buyer").get("/api/v1/da/FrmWDACust/def").json()
    assert a["auth"]["can_rw"] is False and a["auth"]["can_read"] is True and "save" not in a["def"]["buttons"]
    with db() as s:
        log = s.scalars(select(SyAuthChangeLog).order_by(SyAuthChangeLog.log_seq.desc())).first()
        assert (log.work_kind, code_name(log.auth_set_kind), log.target_group_seq) == ("수정", "그룹세부", group_seq(db, "구매/수입"))
        assert (log.can_rw, log.can_read, log.can_amount) == (False, True, True)
        assert '"before"' in log.detail and '"after"' in log.detail
        assert log.worker_user_seq == user_seq(db, "admin")
    # 바뀐 것이 없으면 기록하지 않는다
    n = len(list_logs(db))
    assert _put(admin, _rows(admin, db)["BAS-002"]).status_code == 200
    assert len(list_logs(db)) == n


def list_logs(db):
    with db() as s:
        return list(s.scalars(select(SyAuthChangeLog)))


def test_administrator_group_cannot_be_edited(admin, db):
    # 7.1 1단계: Administrator는 항상 전체 권한
    ag = group_seq(db, "Administrator")
    r = save(admin, PG, None, {"sheet1": [{"_state": "U", "group_seq": ag, "proc_menu_seq": 1, "can_rw": False}]})
    assert r.status_code == 409
    assert rows(admin, PG, "sheet1", {"group_seq": ag}) == []  # Administrator에는 세부권한 행이 없다


def test_row_must_exist_and_stale_conflict(admin, db):
    row = _rows(admin, db)["BAS-001"]
    r = save(admin, PG, None, {"sheet1": [{**row, "_state": "U", "proc_menu_seq": 99999}]})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "sheet1"
    assert _put(admin, row, updated_at="2000-01-01T00:00:00", can_excel=False).status_code == 409


def test_open_by_cond_from_jump(admin, db):
    ms = rows(admin, "FrmWSYGroupMenuAuth", "tree")
    seq = next(r["proc_menu_seq"] for r in ms if r["proc_menu_id"] == "BAS-001")
    # 그룹별권한등록의 Jump는 응답 ③(cond)으로 연다
    r = query(admin, PG, {"proc_menu_seq": seq, "group_seq": group_seq(db, "구매/수입")}).json()
    assert [x["proc_menu_id"] for x in r["sheets"]["sheet1"]["rows"]] == ["BAS-001"]


def test_denied_without_authority(make_user, login_as, db):
    for who, grp in (("acc", "회계"), ("mgr", "관리자")):
        make_user(who, [grp])
        c = login_as(who)
        assert query(c, PG, {"group_seq": 1}).status_code == 403
        assert save(c, PG, None, {"sheet1": []}).status_code == 403
    # 예외 권한으로 열려도 서버가 Administrator가 아니면 거절 — 자기 그룹의 권한을 스스로 올릴 수 없다
    with db() as s:
        p = s.scalars(select(SyProgram).where(SyProgram.program_id == PG)).one()
        s.add(SyUserProgExcept(user_seq=user_seq(db, "mgr"), program_seq=p.program_seq, can_rw=True, can_read=True))
    mgr_row = {"_state": "U", "group_seq": group_seq(db, "관리자"), "proc_menu_seq": 1, "can_rw": True, "can_read": True}
    r = save(login_as("mgr"), PG, None, {"sheet1": [mgr_row]})
    assert r.status_code == 403 and "Administrator" in r.json()["message"]
    _ = P
