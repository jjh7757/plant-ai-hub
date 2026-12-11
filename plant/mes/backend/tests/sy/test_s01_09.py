"""01-09 그룹별권한등록 (01 5.9절, 7.1·8.1·8.2·8.6절)."""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.web import Principal

from mes import core
from mes.modules.sy.models import SyAuthChangeLog, SyFunc, SyGroupFuncAuth, SyGroupMenuAuth, SyProgExcept, SyProgram, SyUser, SyUserGroup
from mes.modules.sy.seed.s120_groups import add_func, add_group
from mes.modules.sy.services import screen_auth

P = "/api/v1/mes/sy/01-09"


def _sysadmin(make_user, login_as, uid="tgaadm"):
    make_user(uid, ["SYSADMIN"])
    return login_as(uid)


def _group(db, cd="TG9A", name="시험9"):
    with db() as s:
        g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == cd)).first() or add_group(s, cd, name)
        return g.group_seq


def _query(c, gseq, **kw):
    r = c.post(f"{P}/query", json={"cond": {"group_seq": gseq}, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def _save(c, gseq, **sheets):
    return c.post(f"{P}/save", json={"head": {"group_seq": gseq}, "sheets": sheets})


def _menu_row(body, cd="MES-BAS"):
    return [m for m in body["sheets"]["menu"]["rows"] if m["proc_menu_cd"] == cd][0]


def _auth(db, user_id, pid):
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).one()
        a = screen_auth(s, Principal(user_seq=u.user_seq, user_id=u.user_id, emp_seq=u.worker_seq), pid)
        return (a.can_rw, a.can_read, a.can_excel, a.can_print)


def _logs(db, kind, **where):
    with db() as s:
        q = select(SyAuthChangeLog).where(SyAuthChangeLog.auth_set_kind == code("1531", kind))
        for k, v in where.items():
            q = q.where(getattr(SyAuthChangeLog, k) == v)
        return list(s.scalars(q.order_by(SyAuthChangeLog.log_seq)))


def test_def(make_user, login_as):  # 01 5.9: 조회조건·탭·열
    c = _sysadmin(make_user, login_as)
    d = c.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query", "save"]
    assert [f["label"] for f in d["cond"]] == ["권한그룹"] and d["cond"][0]["required"] is True
    assert [t["label"] for t in d["tabs"]] == ["프로세스 메뉴", "예외", "사용자 예외", "기능 권한"]
    cols = {s["id"]: [f["label"] for f in s["columns"] if not f.get("hidden")] for s in d["sheets"]}
    assert cols["menu"] == ["프로세스메뉴ID", "프로세스메뉴명", "부여", "읽고쓰기", "읽기", "엑셀", "출력"]
    assert cols["prog_except"] == ["화면ID", "화면명", "예외설정여부", "읽고쓰기", "읽기", "엑셀", "출력"]
    assert cols["user_except"] == ["작업자", "화면", "읽고쓰기", "읽기", "엑셀", "출력"]
    assert cols["func"] == ["기능코드", "기능명", "구분", "담당 문서", "화면", "부여"]
    assert "금액" not in sum(cols.values(), [])  # MES에는 금액 권한이 없다


def test_group_is_required(make_user, login_as):  # 5.9 조회조건 권한그룹★
    c = _sysadmin(make_user, login_as)
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "cond"


def test_query_shows_seed_values(make_user, login_as, db):  # 8.1절 seed가 그대로 보인다
    c = _sysadmin(make_user, login_as)
    with db() as s:
        gseq = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == "PRODCTL")).one().group_seq
    b = _query(c, gseq)
    bas = _menu_row(b)
    assert bas["granted"] is True and bas["can_read"] is True and bas["can_excel"] is True and bas["can_rw"] is False
    assert _menu_row(b, "MES-WO")["can_rw"] is True
    assert b["head"] == {"group_seq": gseq}
    assert "columns" not in b["sheets"]["menu"]  # 시스템 그룹이 아니면 열을 그대로 둔다
    funcs = {f["func_cd"]: f["granted"] for f in b["sheets"]["func"]["rows"]}
    assert funcs["SY.PIN.ISSUE"] is True and funcs["SY.TERM.ENROLL"] is False


def test_menu_grant_change_revoke_and_log(make_user, login_as, db):  # 5.9 프로세스 메뉴 탭, 권한 변경 기록
    c = _sysadmin(make_user, login_as)
    gseq = _group(db)
    m = _menu_row(_query(c, gseq))
    assert m["granted"] is False
    r = _save(c, gseq, menu=[{**m, "_state": "U", "granted": True, "can_read": True, "can_excel": True}])
    assert r.status_code == 200, r.text
    row = _menu_row(_query(c, gseq))
    assert (row["granted"], row["can_rw"], row["can_read"], row["can_excel"], row["can_print"]) == (True, False, True, True, False)
    lg = _logs(db, "그룹", group_seq=gseq)
    assert len(lg) == 1 and lg[0].work_kind == "추가" and lg[0].can_read and lg[0].can_excel and not lg[0].can_rw
    # 읽고쓰기를 켜면 읽기도 켜진다
    r = _save(c, gseq, menu=[{**row, "_state": "U", "can_rw": True, "can_read": False}])
    assert r.status_code == 200
    row = _menu_row(_query(c, gseq))
    assert row["can_rw"] is True and row["can_read"] is True
    lg = _logs(db, "그룹", group_seq=gseq)
    assert lg[-1].work_kind == "수정" and "before" in lg[-1].detail and "after" in lg[-1].detail and lg[-1].can_read
    # 부여를 끄면 지운다
    r = _save(c, gseq, menu=[{**row, "_state": "U", "granted": False}])
    assert r.status_code == 200
    assert _menu_row(_query(c, gseq))["granted"] is False
    with db() as s:
        assert s.scalars(select(SyGroupMenuAuth).where(SyGroupMenuAuth.group_seq == gseq)).first() is None
    assert _logs(db, "그룹", group_seq=gseq)[-1].work_kind == "삭제"


def test_menu_grant_without_bits_turns_all_on(make_user, login_as, db):  # ERP와 같은 체크 동작(12절)
    c = _sysadmin(make_user, login_as)
    gseq = _group(db)
    m = _menu_row(_query(c, gseq), "MES-QI")
    assert _save(c, gseq, menu=[{**m, "_state": "U", "granted": True}]).status_code == 200
    row = _menu_row(_query(c, gseq), "MES-QI")
    assert (row["can_rw"], row["can_read"], row["can_excel"], row["can_print"]) == (True, True, True, True)


def test_menu_change_takes_effect(make_user, login_as, db):  # 7.1: 판정은 이 표를 읽는다
    c = _sysadmin(make_user, login_as)
    gseq = _group(db)
    make_user("tgauser", ["TG9A"])
    assert _auth(db, "tgauser", "01-15") == (False, False, False, False)
    m = _menu_row(_query(c, gseq))
    assert _save(c, gseq, menu=[{**m, "_state": "U", "granted": True, "can_read": True}]).status_code == 200
    assert _auth(db, "tgauser", "01-15") == (False, True, False, False)


def test_menu_unknown_row_422(make_user, login_as, db):
    c = _sysadmin(make_user, login_as)
    gseq = _group(db)
    r = _save(c, gseq, menu=[{"_state": "U", "proc_menu_seq": 99999, "granted": True}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "proc_menu_seq"
    assert _save(c, gseq, menu=[{"_state": "A", "proc_menu_seq": 1}]).status_code == 422  # 행을 더하거나 지울 수 없다(화면 틀)


def test_system_groups_are_read_only(make_user, login_as, db):  # 5.9, 8.6: SYSADMIN·AUDIT 그룹 권한은 seed로만
    c = _sysadmin(make_user, login_as)
    for cd in ("SYSADMIN", "AUDIT"):
        with db() as s:
            gseq = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == cd)).one().group_seq
        b = _query(c, gseq)
        ro = {f["name"]: f.get("readonly") for f in b["sheets"]["menu"]["columns"]}
        assert ro["granted"] is True and ro["can_rw"] is True  # 열이 회색
        m = _menu_row(b)
        r = _save(c, gseq, menu=[{**m, "_state": "U", "can_rw": not m["can_rw"]}])
        assert r.status_code == 409 and cd in r.json()["message"]
        f = b["sheets"]["func"]["rows"][0]
        assert _save(c, gseq, func=[{**f, "_state": "U", "granted": not f["granted"]}]).status_code == 409


def test_group_exception_tab(make_user, login_as, db):  # 5.9 탭 [예외]: 프로세스 메뉴를 고르면 그 화면들
    c = _sysadmin(make_user, login_as)
    gseq = _group(db)
    make_user("tgexc", ["TG9A"])
    b = _query(c, gseq)
    assert b["sheets"]["prog_except"]["rows"] == []  # 메뉴를 고르기 전
    tree = {t["proc_menu_cd"]: t for t in b["sheets"]["tree"]["rows"]}
    sel = c.post(f"{P}/query", json={"cond": {"group_seq": gseq}, "key": {"proc_menu_seq": tree["MES-BAS"]["proc_menu_seq"]},
                                     "from": "tree"})
    assert sel.status_code == 200, sel.text
    assert set(sel.json()["sheets"]) == {"prog_except"} and sel.json()["head"] == {"group_seq": gseq}
    rows = {r["program_id"]: r for r in sel.json()["sheets"]["prog_except"]["rows"]}
    assert "01-02" in rows and rows["01-02"]["has_except"] is False
    r = _save(c, gseq, prog_except=[{**rows["01-02"], "_state": "U", "can_rw": True, "can_read": True}])
    assert r.status_code == 200, r.text
    assert _auth(db, "tgexc", "01-02")[:2] == (True, True)
    lg = _logs(db, "그룹예외", group_seq=gseq)
    assert len(lg) == 1 and lg[0].work_kind == "추가" and lg[0].program_seq
    again = c.post(f"{P}/query", json={"cond": {"group_seq": gseq}, "key": {"proc_menu_seq": tree["MES-BAS"]["proc_menu_seq"]},
                                       "from": "tree"}).json()["sheets"]["prog_except"]["rows"]
    row = [x for x in again if x["program_id"] == "01-02"][0]
    assert row["has_except"] is True
    r = _save(c, gseq, prog_except=[{**row, "_state": "U", "can_rw": False, "can_read": False, "can_excel": False}])
    assert r.status_code == 200 and _auth(db, "tgexc", "01-02") == (False, False, False, False)  # 모두 끔도 예외다
    assert _logs(db, "그룹예외", group_seq=gseq)[-1].work_kind == "수정"
    assert _save(c, gseq, prog_except=[{**row, "_state": "D"}]).status_code == 200  # 예외를 지우면 폴더 권한으로 돌아간다
    with db() as s:
        assert s.scalars(select(SyProgExcept).where(SyProgExcept.group_seq == gseq)).first() is None
    assert _logs(db, "그룹예외", group_seq=gseq)[-1].work_kind == "삭제"


def test_user_exception_tab(make_user, login_as, db, make_worker):  # 5.9 하위 탭 [사용자 예외]
    c = _sysadmin(make_user, login_as)
    gseq = _group(db)
    u = make_user("tgue", ["TG9A"])
    with db() as s:
        pseq = s.scalars(select(SyProgram).where(SyProgram.program_id == "01-15")).one().program_seq
    r = _save(c, gseq, user_except=[{"_state": "A", "worker_seq": u.worker_seq, "program_seq": pseq, "can_read": True}])
    assert r.status_code == 200, r.text
    assert _auth(db, "tgue", "01-15") == (False, True, False, False)
    rows = _query(c, gseq)["sheets"]["user_except"]["rows"]
    assert len(rows) == 1 and rows[0]["worker_no"] == "Ttgue" and rows[0]["program_cd"] == "01-15" and rows[0]["can_read"]
    lg = _logs(db, "사용자예외", group_seq=gseq, target_worker_seq=u.worker_seq)
    assert len(lg) == 1 and lg[0].work_kind == "추가" and lg[0].program_seq == pseq
    # 같은 작업자·화면 둘째 예외 → 422
    r = _save(c, gseq, user_except=[{"_state": "A", "worker_seq": u.worker_seq, "program_seq": pseq, "can_read": True}])
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "user_except"
    # 구성원이 아닌 작업자
    other = make_worker("TGUE2")
    r = _save(c, gseq, user_except=[{"_state": "A", "worker_seq": other, "program_seq": pseq, "can_read": True}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "worker_seq"
    # POP 화면은 못 고른다
    with db() as s:
        pop = s.scalars(select(SyProgram).where(SyProgram.program_id == "P01-02")).one().program_seq
    r = _save(c, gseq, user_except=[{"_state": "A", "worker_seq": u.worker_seq, "program_seq": pop, "can_read": True}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "program_seq"
    # 수정과 삭제
    r = _save(c, gseq, user_except=[{**rows[0], "_state": "U", "can_rw": True}])
    assert r.status_code == 200 and _auth(db, "tgue", "01-15")[0] is True
    assert _save(c, gseq, user_except=[{**rows[0], "_state": "D"}]).status_code == 200
    assert _auth(db, "tgue", "01-15") == (False, False, False, False)
    assert [l.work_kind for l in _logs(db, "사용자예외", group_seq=gseq)] == ["추가", "수정", "삭제"]


def test_func_tab(make_user, login_as, db):  # 5.9 탭 [기능 권한], 7.1 기능 권한
    c = _sysadmin(make_user, login_as)
    gseq = _group(db)
    u = make_user("tgfn", ["TG9A"])
    with db() as s:
        add_func(s, "TS.G9.FUNC", "시험기능9", "SCR", "01", program_id="01-07")
    with db():
        assert core.has_func(u.worker_seq, "TS.G9.FUNC") is False
    row = [f for f in _query(c, gseq)["sheets"]["func"]["rows"] if f["func_cd"] == "TS.G9.FUNC"][0]
    assert row["func_kind_nm"] == "관리화면" and row["owner_doc"] == "01" and row["program_id"] == "01-07"
    assert _save(c, gseq, func=[{**row, "_state": "U", "granted": True}]).status_code == 200
    with db():
        assert core.has_func(u.worker_seq, "TS.G9.FUNC") is True
    lg = _logs(db, "기능권한", group_seq=gseq)
    assert len(lg) == 1 and lg[0].func_seq == row["func_seq"] and lg[0].work_kind == "추가"
    row["granted"] = True
    assert _save(c, gseq, func=[{**row, "_state": "U", "granted": False}]).status_code == 200
    with db():
        assert core.has_func(u.worker_seq, "TS.G9.FUNC") is False
    assert _logs(db, "기능권한", group_seq=gseq)[-1].work_kind == "삭제"
    with db() as s:
        assert s.scalars(select(SyGroupFuncAuth).where(SyGroupFuncAuth.group_seq == gseq)).first() is None
        assert s.scalars(select(SyFunc).where(SyFunc.func_cd == "TS.G9.FUNC")).first() is not None


def test_save_needs_group(make_user, login_as):
    c = _sysadmin(make_user, login_as)
    r = c.post(f"{P}/save", json={"head": None, "sheets": {}})
    assert r.status_code == 422


def test_permissions_403(make_user, login_as, db):  # 7.1, 8.6: SYSADMIN만
    gseq = _group(db)
    make_user("tgav", ["VIEWER"])
    c = login_as("tgav")
    assert c.get(f"{P}/def").status_code == 403
    assert c.post(f"{P}/query", json={"cond": {"group_seq": gseq}}).status_code == 403
    assert _save(c, gseq).status_code == 403
    from mes.modules.sy.seed.s120_groups import grant_except

    u = make_user("tgav2", ["PRODCTL"])
    with db() as s:
        grant_except(s, "01-09", "RW", worker_seq=u.worker_seq)
    c2 = login_as("tgav2")  # 화면 권한을 예외로 받아도 SYSADMIN이 아니면 거절
    assert c2.post(f"{P}/query", json={"cond": {"group_seq": gseq}}).status_code == 403
    assert _save(c2, gseq, menu=[]).status_code == 403
