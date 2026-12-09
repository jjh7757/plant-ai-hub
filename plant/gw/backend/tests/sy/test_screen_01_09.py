"""01-09 화면권한등록 (01 5.9절, 7.1절, 8.1·8.2·8.5절): 메뉴 묶음·예외·사용자 예외·기능 권한 탭, 규칙, 권한 변경 기록. 시연 seed가 있다는 전제다."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from plant_common.codes import code_name

from gw import core
from gw.modules.sy.models import (
    SyAuthChangeLog, SyFunc, SyGroupFuncAuth, SyGroupMenuAuth, SyProcMenu, SyProgExcept, SyProgram, SyUser, SyUserGroup,
)

URL = "/api/v1/gw/sy/01-09"


@pytest.fixture()
def sysadm(make_user, login_as):
    make_user("t09adm", ["SYSADMIN"])
    return login_as("t09adm")


@pytest.fixture()
def auditor(make_user, login_as):
    make_user("t09aud", ["AUDIT"])
    return login_as("t09aud")


def gseq(db, cd):
    with db() as s:
        return s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == cd)).one().group_seq


def new_group(db, cd="T09G"):
    with db() as s:
        g = SyUserGroup(group_cd=cd, group_name=f"시험{cd}", mfa_required=False, is_auto=False, is_system=False, sort_order=99)
        s.add(g)
        s.flush()
        return g.group_seq


def query(c, group_seq, key=None):
    body = {"cond": {"group_seq": group_seq}}
    if key:
        body.update({"key": key, "from": "tree"})
    r = c.post(URL + "/query", json=body)
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def menu_rows(c, group_seq):
    return {r["proc_menu_cd"]: r for r in query(c, group_seq)["menu"]["rows"]}


def prog_rows(c, group_seq, menu_cd, db):
    with db() as s:
        seq = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_cd == menu_cd)).one().proc_menu_seq
    return {r["program_id"]: r for r in query(c, group_seq, {"proc_menu_seq": seq})["prog"]["rows"]}


def save(c, **sheets):
    return c.post(URL + "/save", json={"head": None, "sheets": sheets})


def logs(db, kind=None, **kw):
    with db() as s:
        out = []
        for a in s.scalars(select(SyAuthChangeLog).order_by(SyAuthChangeLog.log_seq)):
            if kind and code_name(a.auth_set_kind) != kind:
                continue
            if all(getattr(a, k) == v for k, v in kw.items()):
                out.append(a)
        return [(a.work_kind, code_name(a.auth_set_kind), json.loads(a.detail), a) for a in out]


# ---------------------------------------------------------------- 정의·권한 (5.9, 8.1, 8.2)


def test_definition_matches_5_9(sysadm):  # 5.9: 버튼, 조회조건 권한그룹★, 탭, 시트 칸
    d = sysadm.get(URL + "/def").json()["def"]
    assert d["buttons"] == ["query", "save", "delete_row"]
    assert [(f["label"], f["required"]) for f in d["cond"]] == [("권한그룹", True)]
    assert [t["label"] for t in d["tabs"]] == ["메뉴 묶음", "예외", "사용자 예외", "기능 권한"]
    assert d["tabs"][1]["left"] == ["tree"]  # 예외: 왼쪽 묶음 트리
    sh = {s["id"]: s for s in d["sheets"]}
    vis = lambda sid: [c["label"] for c in sh[sid]["columns"] if not c.get("hidden")]  # noqa: E731
    assert vis("menu") == ["묶음ID", "묶음명", "부여", "읽고쓰기", "읽기", "엑셀", "출력"]
    assert vis("prog") == ["화면ID", "화면명", "예외설정여부", "읽고쓰기", "읽기", "엑셀", "출력"]
    assert vis("uexcept") == ["사번", "화면", "읽고쓰기", "읽기", "엑셀", "출력"]
    assert vis("func") == ["기능코드", "기능명", "담당 문서", "화면", "부여"]
    gray = {s: {c["name"] for c in sh[s]["columns"] if c.get("readonly")} for s in sh}
    assert {"proc_menu_cd", "proc_menu_name"} <= gray["menu"] and {"except_set", "program_id"} <= gray["prog"]
    assert {"func_cd", "func_name", "owner_doc", "program_id"} <= gray["func"]
    assert not any(c["name"] == "can_amount" for s in sh.values() for c in s["columns"])  # 금액 칸은 두지 않는다


def test_permissions_8_1_8_2(sysadm, auditor, make_user, login_as, db):  # 8.1: SYSADMIN 읽고쓰기, AUDIT 읽기(저장 403), 일반 403
    g = gseq(db, "APPRADMIN")
    assert sysadm.post(URL + "/query", json={"cond": {"group_seq": g}}).status_code == 200
    assert auditor.post(URL + "/query", json={"cond": {"group_seq": g}}).status_code == 200
    assert save(auditor).status_code == 403
    make_user("t09gen")
    assert login_as("t09gen").post(URL + "/query", json={"cond": {"group_seq": g}}).status_code == 403
    with db() as s:  # 8.2: SY.AUTH.GRANT이 없으면 저장 403
        f = s.scalars(select(SyFunc).where(SyFunc.func_cd == "SY.AUTH.GRANT")).one()
        for a in s.scalars(select(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq)):
            s.delete(a)
    assert save(sysadm, menu=[]).status_code == 403


def test_group_condition_is_required_5_9(sysadm):  # 조회조건 권한그룹★
    r = sysadm.post(URL + "/query", json={"cond": {}})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "cond" and r.json()["errors"][0]["field"] == "group_seq"


# ---------------------------------------------------------------- [메뉴 묶음] (5.9, 8.1)


def test_menu_tab_matches_seed_8_1(sysadm, db):  # 8.1: 설정 탭의 여덟 묶음, 값은 seed 표대로
    rows = menu_rows(sysadm, gseq(db, "APPRADMIN"))
    assert set(rows) == {"SY-USER", "SY-ORGFORM", "SY-ERPMAP", "SY-SLIPFLD", "SY-NOTICE", "SY-AUDIT", "SY-IF", "SY-SYS"}  # 상단 탭 TOP 없음
    assert rows["SY-ORGFORM"]["granted"] and all(rows["SY-ORGFORM"][k] for k in ("can_rw", "can_read", "can_excel", "can_print"))
    assert rows["SY-NOTICE"]["granted"] and rows["SY-NOTICE"]["can_read"] and not rows["SY-NOTICE"]["can_rw"]  # r
    assert not rows["SY-USER"]["granted"] and rows["SY-USER"]["proc_menu_name"]
    audit = menu_rows(sysadm, gseq(db, "AUDIT"))
    assert audit["SY-USER"]["can_read"] and audit["SY-USER"]["can_excel"] and not audit["SY-USER"]["can_rw"] and not audit["SY-USER"]["can_print"]  # R
    sysrows = menu_rows(sysadm, gseq(db, "SYSADMIN"))
    assert sysrows["SY-USER"]["can_rw"] and sysrows["SY-ORGFORM"]["can_read"] and not sysrows["SY-ORGFORM"]["can_excel"]  # RW, r


def test_menu_grant_and_revoke_logged_5_9_7_16(sysadm, db):  # 부여·변경·거둠, 권한 변경 기록(변경 전·후)
    g = new_group(db)
    row = menu_rows(sysadm, g)["SY-SYS"]
    assert not row["granted"]
    r = save(sysadm, menu=[{**row, "_state": "U", "granted": True, "can_read": True, "can_excel": True}])
    assert r.status_code == 200, r.text
    now = menu_rows(sysadm, g)["SY-SYS"]
    assert now["granted"] and now["can_read"] and now["can_excel"] and not now["can_rw"]
    assert save(sysadm, menu=[{**now, "_state": "U", "can_print": True}]).status_code == 200
    assert save(sysadm, menu=[{**menu_rows(sysadm, g)["SY-SYS"], "_state": "U", "granted": False}]).status_code == 200
    assert not menu_rows(sysadm, g)["SY-SYS"]["granted"]
    with db() as s:
        assert s.get(SyGroupMenuAuth, (g, row["proc_menu_seq"])) is None
    kinds = [(k, d.get("before"), d.get("after")) for k, n, d, a in logs(db, "그룹", group_seq=g)]
    assert [k for k, _, _ in kinds] == ["추가", "수정", "삭제"]
    assert kinds[1][1]["can_print"] is False and kinds[1][2]["can_print"] is True  # 변경 전·후
    a = logs(db, "그룹", group_seq=g)[0][3]
    assert a.can_read is True and a.can_rw is False and a.proc_menu_seq == row["proc_menu_seq"] and a.actor_user_seq


def test_rights_normalization_5_9(sysadm, db):  # 5.9: 읽고쓰기를 켜면 읽기도 켜진다(읽기를 끄면 읽고쓰기도 꺼진다)
    g = new_group(db)
    row = menu_rows(sysadm, g)["SY-NOTICE"]
    assert save(sysadm, menu=[{**row, "_state": "U", "granted": True, "can_rw": True, "can_read": False}]).status_code == 200
    now = menu_rows(sysadm, g)["SY-NOTICE"]
    assert now["can_rw"] and now["can_read"]
    assert save(sysadm, menu=[{**now, "_state": "U", "can_read": False, "can_excel": True}]).status_code == 200
    now = menu_rows(sysadm, g)["SY-NOTICE"]
    assert now["can_rw"] is False and now["can_read"] is False and now["can_excel"] is True


def test_granted_needs_a_right_5_9(sysadm, db):  # 부여했는데 권한이 하나도 없으면 422(행 번호·칸까지)
    g = new_group(db)
    row = menu_rows(sysadm, g)["SY-IF"]
    r = save(sysadm, menu=[{**row, "_state": "U", "granted": True}])
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert (e["block"], e["row"], e["field"]) == ("menu", 0, "can_read")


def test_seed_only_groups_409_and_audit_no_rw_5_9(sysadm, db):  # 5.9: SYSADMIN·AUDIT 그룹의 권한은 seed로만(409). AUDIT에는 읽고쓰기 불가(422)
    for cd in ("SYSADMIN", "AUDIT"):
        row = menu_rows(sysadm, gseq(db, cd))["SY-SYS"]
        r = save(sysadm, menu=[{**row, "_state": "U", "can_excel": not row["can_excel"]}])
        assert r.status_code == 409 and "seed" in r.json()["message"], cd
    row = menu_rows(sysadm, gseq(db, "AUDIT"))["SY-USER"]
    r = save(sysadm, menu=[{**row, "_state": "U", "can_rw": True}])
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert (e["block"], e["row"], e["field"]) == ("menu", 0, "can_rw") and "읽기만" in e["message"]
    with db() as s:
        a = s.get(SyGroupMenuAuth, (gseq(db, "AUDIT"), row["proc_menu_seq"]))
        assert not a.can_rw  # 바뀌지 않았다
    assert not logs(db, "그룹", group_seq=gseq(db, "AUDIT"))


def test_menu_top_not_assignable_5_9(sysadm, db):  # 상단 탭 묶음은 권한을 주지 않는다
    g = new_group(db)
    with db() as s:
        top = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_cd == "TOP")).one()
    r = save(sysadm, menu=[{"_state": "U", "group_seq": g, "proc_menu_seq": top.proc_menu_seq, "granted": True, "can_read": True}])
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "menu"


def test_menu_grant_changes_what_a_member_can_open_7_1(sysadm, db, make_user, login_as):  # 7.1: 묶음 권한이 화면 판정에 쓰인다
    g = new_group(db, "T09H")
    with db() as s:
        from gw.modules.sy.models import SyUserGroupMember
        u = make_user("t09h1")
        s.add(SyUserGroupMember(group_seq=g, user_seq=u.user_seq, reason="시험"))
    c = login_as("t09h1")
    assert c.get("/api/v1/gw/og/01-12/def").status_code == 403
    row = menu_rows(sysadm, g)["SY-ORGFORM"]
    assert save(sysadm, menu=[{**row, "_state": "U", "granted": True, "can_read": True}]).status_code == 200
    d = c.get("/api/v1/gw/og/01-12/def")
    assert d.status_code == 200 and d.json()["auth"]["can_read"] and not d.json()["auth"]["can_rw"]


# ---------------------------------------------------------------- [예외] (그룹 예외, 5.9)


def test_except_tab_shows_inherited_and_seed_exceptions_5_9_8_1(sysadm, db):  # 8.1 화면 예외 seed: 01-12 APPRADMIN `-`, SYSADMIN RW
    progs = prog_rows(sysadm, gseq(db, "APPRADMIN"), "SY-ORGFORM", db)
    assert {"01-12"} <= set(progs)
    p = progs["01-12"]
    assert p["except_set"] is True and not any(p[k] for k in ("can_rw", "can_read", "can_excel", "can_print"))  # `-`
    other = [v for k, v in progs.items() if k != "01-12"]
    if other:  # 02~04 seed가 있으면 묶음 값(RW)을 물려받는다
        assert all(not v["except_set"] for v in other)
    sys_p = prog_rows(sysadm, gseq(db, "SYSADMIN"), "SY-ORGFORM", db)["01-12"]
    assert sys_p["except_set"] and sys_p["can_rw"]
    # 예외가 없는 화면은 묶음 값을 보인다
    g = new_group(db)
    row = menu_rows(sysadm, g)["SY-ORGFORM"]
    save(sysadm, menu=[{**row, "_state": "U", "granted": True, "can_read": True}])
    q = prog_rows(sysadm, g, "SY-ORGFORM", db)["01-12"]
    assert q["except_set"] is False and q["can_read"] and not q["can_rw"]


def test_group_except_add_update_delete_5_9_7_1(sysadm, db, make_user, login_as):  # 그룹 예외 추가·수정·삭제와 7.1 판정, 변경 기록 `그룹예외`
    g = new_group(db, "T09I")
    with db() as s:
        from gw.modules.sy.models import SyUserGroupMember
        u = make_user("t09i1")
        s.add(SyUserGroupMember(group_seq=g, user_seq=u.user_seq, reason="시험"))
    c = login_as("t09i1")
    p = prog_rows(sysadm, g, "SY-ORGFORM", db)["01-12"]
    r = save(sysadm, prog=[{**p, "_state": "U", "can_read": True, "can_excel": True}])
    assert r.status_code == 200, r.text
    now = prog_rows(sysadm, g, "SY-ORGFORM", db)["01-12"]
    assert now["except_set"] and now["can_read"] and now["can_excel"] and not now["can_rw"]
    a = c.get("/api/v1/gw/og/01-12/def").json()["auth"]  # 묶음 권한이 없어도 화면 예외로 열린다
    assert a["can_read"] and a["can_excel"] and not a["can_rw"]
    assert save(sysadm, prog=[{**now, "_state": "U", "can_rw": True}]).status_code == 200
    assert c.get("/api/v1/gw/og/01-12/def").json()["auth"]["can_rw"]
    assert save(sysadm, prog=[{**now, "_state": "D"}]).status_code == 200
    assert prog_rows(sysadm, g, "SY-ORGFORM", db)["01-12"]["except_set"] is False
    assert c.get("/api/v1/gw/og/01-12/def").status_code == 403  # 묶음 값(부여 없음)으로 돌아간다
    assert [k for k, n, d, _ in logs(db, "그룹예외", group_seq=g)] == ["추가", "수정", "삭제"]
    assert logs(db, "그룹예외", group_seq=g)[0][3].program_seq == now["program_seq"]


def test_group_except_seed_only_and_unknown_program_5_9(sysadm, db):  # SYSADMIN 그룹의 예외도 seed로만(409), 설정 묶음 밖의 화면은 422
    p = prog_rows(sysadm, gseq(db, "SYSADMIN"), "SY-ORGFORM", db)["01-12"]
    assert save(sysadm, prog=[{**p, "_state": "U", "can_print": False}]).status_code == 409
    assert save(sysadm, prog=[{**p, "_state": "D"}]).status_code == 409
    with db() as s:
        login = s.scalars(select(SyProgram).where(SyProgram.program_id == "01-01")).one()
    r = save(sysadm, prog=[{"_state": "U", "group_seq": new_group(db), "program_seq": login.program_seq, "can_read": True}])
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "prog"


# ---------------------------------------------------------------- [사용자 예외] (5.9, 7.1 4번)


def _uex(db, user, prog_id="01-12"):
    with db() as s:
        e = s.get(SyUser, user.user_seq).emp_seq
        p = s.scalars(select(SyProgram).where(SyProgram.program_id == prog_id)).one()
        return e, p.program_seq


def test_user_except_add_update_delete_5_9_7_1(sysadm, db, make_user, login_as):  # 사용자 예외: 사번·화면·네 권한, 7.1 4번(사용자 예외가 우선), 기록 `사용자예외`
    u = make_user("t09u1")
    c = login_as("t09u1")
    emp, prog = _uex(db, u)
    assert c.get("/api/v1/gw/og/01-12/def").status_code == 403
    r = save(sysadm, uexcept=[{"_state": "A", "emp_seq": emp, "prog_seq": prog, "can_rw": True, "can_read": False}])
    assert r.status_code == 200, r.text
    rows = sysadm.post(URL + "/query", json={"cond": {"group_seq": gseq(db, "APPRADMIN")}}).json()["sheets"]["uexcept"]["rows"]
    mine = [x for x in rows if x["emp_no"] == "t09u1"]
    assert len(mine) == 1 and mine[0]["prog_cd"] == "01-12" and mine[0]["can_rw"] and mine[0]["can_read"]  # 읽고쓰기 → 읽기도
    assert c.get("/api/v1/gw/og/01-12/def").json()["auth"]["can_rw"]
    assert save(sysadm, uexcept=[{**mine[0], "_state": "U", "can_rw": False, "can_excel": True}]).status_code == 200
    a = c.get("/api/v1/gw/og/01-12/def").json()["auth"]
    assert a["can_read"] and a["can_excel"] and not a["can_rw"]
    rows = sysadm.post(URL + "/query", json={"cond": {"group_seq": gseq(db, "APPRADMIN")}}).json()["sheets"]["uexcept"]["rows"]
    cur = [x for x in rows if x["emp_no"] == "t09u1"][0]  # 고친 뒤의 최종작업일시로 다시 읽는다(낙관적 잠금)
    assert save(sysadm, uexcept=[{**cur, "_state": "D"}]).status_code == 200
    assert c.get("/api/v1/gw/og/01-12/def").status_code == 403
    ks = logs(db, "사용자예외", target_user_seq=u.user_seq)
    assert [k for k, *_ in ks] == ["추가", "수정", "삭제"] and ks[0][3].target_emp_seq == emp


def test_user_except_rules_8_5(sysadm, db, make_user, login_as):  # 8.5: 자기에게 못 줌(403), 외부직원·퇴직 422, 보안감사 구성원 읽고쓰기 422, 중복 422
    with db() as s:
        mine = s.scalars(select(SyUser).where(SyUser.user_id == "t09adm")).one().emp_seq
        prog = s.scalars(select(SyProgram).where(SyProgram.program_id == "01-12")).one().program_seq
    r = save(sysadm, uexcept=[{"_state": "A", "emp_seq": mine, "prog_seq": prog, "can_read": True}])
    assert r.status_code == 403 and "자기 자신" in r.json()["message"]
    ext = make_user("t09x1", ext=True)
    ret = make_user("t09x2", work_status="퇴직", status="영구중지")
    for who, part in ((ext, "외부직원"), (ret, "재직")):
        r = save(sysadm, uexcept=[{"_state": "A", "emp_seq": who.emp_seq, "prog_seq": prog, "can_read": True}])
        assert r.status_code == 422 and part in r.json()["errors"][0]["message"]
    aud = make_user("t09x3", ["AUDIT"])
    r = save(sysadm, uexcept=[{"_state": "A", "emp_seq": aud.emp_seq, "prog_seq": prog, "can_rw": True}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "can_rw"
    assert save(sysadm, uexcept=[{"_state": "A", "emp_seq": aud.emp_seq, "prog_seq": prog, "can_read": True}]).status_code == 200
    r = save(sysadm, uexcept=[{"_state": "A", "emp_seq": aud.emp_seq, "prog_seq": prog, "can_read": True}])
    assert r.status_code == 422 and "이미" in r.json()["errors"][0]["message"]
    r = save(sysadm, uexcept=[{"_state": "A", "emp_seq": aud.emp_seq, "prog_seq": None}])
    assert r.status_code == 422  # 화면 필수(★)


# ---------------------------------------------------------------- [기능 권한] (5.9, 8.2)


def test_func_tab_lists_functions_8_2(sysadm, db):  # 8.2: 기능코드·기능명·담당 문서·화면, 부여는 sy_group_func_auth
    rows = {r["func_cd"]: r for r in query(sysadm, gseq(db, "SYSADMIN"))["func"]["rows"]}
    assert {"SY.USER.RESET", "SY.AUTH.GRANT", "SY.GRADE.GRANT", "SY.POLICY.EDIT", "IF.KEY.MANAGE", "IF.RESEND"} <= set(rows)
    assert rows["SY.USER.RESET"]["granted"] and rows["SY.USER.RESET"]["program_id"] == "01-07" and rows["SY.USER.RESET"]["owner_doc"] == "01"
    assert not rows["SY.AUDIT.EXPORT"]["granted"]
    audit = {r["func_cd"]: r for r in query(sysadm, gseq(db, "AUDIT"))["func"]["rows"]}
    assert audit["SY.AUDIT.EXPORT"]["granted"] and not audit["SY.USER.RESET"]["granted"]


def test_func_grant_and_revoke_8_2(sysadm, db, make_user):  # 기능 권한 주기·거두기, has_func가 따른다, 기록 `기능권한`
    g = new_group(db, "T09J")
    with db() as s:
        from gw.modules.sy.models import SyUserGroupMember
        u = make_user("t09f1")
        s.add(SyUserGroupMember(group_seq=g, user_seq=u.user_seq, reason="시험"))
    with db() as s:
        assert not core.has_func(u.user_seq, "SY.JOB.RUN", session=s)
    row = next(r for r in query(sysadm, g)["func"]["rows"] if r["func_cd"] == "SY.JOB.RUN")
    assert save(sysadm, func=[{**row, "_state": "U", "granted": True}]).status_code == 200
    with db() as s:
        assert core.has_func(u.user_seq, "SY.JOB.RUN", session=s)
    assert save(sysadm, func=[{**row, "_state": "U", "granted": True}]).status_code == 200  # 그대로면 기록이 늘지 않는다
    assert save(sysadm, func=[{**row, "_state": "U", "granted": False}]).status_code == 200
    with db() as s:
        assert not core.has_func(u.user_seq, "SY.JOB.RUN", session=s)
    assert [k for k, *_ in logs(db, "기능권한", group_seq=g)] == ["추가", "삭제"]
    assert logs(db, "기능권한", group_seq=g)[0][3].func_seq == row["func_seq"]


def test_func_seed_only_groups_409_5_9(sysadm, db):  # SYSADMIN·AUDIT 그룹의 기능 권한도 seed로만
    row = next(r for r in query(sysadm, gseq(db, "SYSADMIN"))["func"]["rows"] if r["func_cd"] == "SY.USER.RESET")
    r = save(sysadm, func=[{**row, "_state": "U", "granted": False}])
    assert r.status_code == 409
    with db() as s:
        assert s.get(SyGroupFuncAuth, (row["group_seq"], row["func_seq"])) is not None
