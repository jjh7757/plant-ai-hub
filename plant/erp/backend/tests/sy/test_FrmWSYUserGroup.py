"""사용자그룹등록 (ERP 01 5.14절, 4.2절 권한검토, 8.1·8.3절)."""

from sqlalchemy import select

from plant_common.codes import code, code_name

from erp.modules.sy.models import (
    SyAccountChangeLog, SyAuthChangeLog, SyConfirmAuth, SyUser, SyUserGroup, SyUserGroupMember,
)

from erp.modules.sy.seed.s130_groups import GROUPS as ERP01_GROUPS

from .auth_bundle_helpers import action, group_seq, query, rows, save, user_seq

PG = "FrmWSYUserGroup"


def _groups(admin):
    return {r["group_name"]: r for r in rows(admin, PG, "group")}


def _open_group(admin, name, db):
    return query(admin, PG, key={"group_seq": group_seq(db, name)}, frm="group").json()


def _members(admin, name, db):
    return sorted(r["user_id"] for r in _open_group(admin, name, db)["sheets"]["member"]["rows"])


def _add_member(admin, db, group, uid):
    return save(admin, PG, {"group_seq": group_seq(db, group)},
                {"member": [{"_state": "A", "user_seq": user_seq(db, uid)}]})


def _auth_logs(db, kind=None):
    with db() as s:
        out = []
        for x in s.scalars(select(SyAuthChangeLog).order_by(SyAuthChangeLog.log_seq)):
            if kind is None or code_name(x.auth_set_kind) == kind:
                out.append((x.work_kind, code_name(x.auth_set_kind), x.target_group_seq, x.target_user_seq))
        return out


def test_def_two_tabs_and_layout(admin):
    d = admin.get(f"/api/v1/sy/{PG}/def").json()["def"]
    assert [t["label"] for t in d["tabs"]] == ["사용자그룹등록(그룹별)", "사용자그룹등록(사용자별)"]
    assert [t["left"] for t in d["tabs"]] == [["group"], ["user"]]
    assert d["layout"]["left"] == ["group"]
    assert [c["tab"] for c in d["cond"] if "tab" in c] == ["g", "u", "u", "u"]
    assert [a["id"] for a in d["actions"]] == ["review_done"]


def test_left_lists_and_open_group(admin, make_user, db):
    make_user("kim", ["구매/수입"])
    q = query(admin, PG).json()
    assert q["head"] is None and set(q["sheets"]) == {"group", "user"}
    names = [r["group_name"] for r in q["sheets"]["group"]["rows"]]
    own = [g[0] for g in ERP01_GROUPS]  # 다른 모듈(02·06)이 그룹을 더해도 ERP 01 seed의 그룹이 모두 있고 순서가 맞는지 본다
    assert names[0] == "Administrator" and names[:len(own)] == own and len(own) == 10
    assert [r["group_name"] for r in rows(admin, PG, "group", {"group_name": "구매"})] == ["구매/수입"]
    d = _open_group(admin, "구매/수입", db)
    assert d["head"]["group_name"] == "구매/수입" and list(d["sheets"]) == ["member"]
    r = next(x for x in d["sheets"]["member"]["rows"] if x["user_id"] == "kim")
    assert r["user_nm"] == "kim님"


def test_add_and_remove_member_logged(admin, make_user, db):
    # 5.14 규칙: 구성원 추가·삭제는 권한 변경 기록(그룹구성원)에 남는다
    make_user("kim", [])
    assert _add_member(admin, db, "구매/수입", "kim").status_code == 200
    assert "kim" in _members(admin, "구매/수입", db)
    r = _add_member(admin, db, "구매/수입", "kim")
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "member"  # 이미 구성원
    gs = group_seq(db, "구매/수입")
    assert save(admin, PG, {"group_seq": gs}, {"member": [{"_state": "D", "user_seq": user_seq(db, "kim")}]}).status_code == 200
    assert "kim" not in _members(admin, "구매/수입", db)
    logs = _auth_logs(db, "그룹구성원")
    assert [x[0] for x in logs] == ["추가", "삭제"] and logs[0][2:] == (gs, user_seq(db, "kim"))


def test_membership_takes_effect_on_screen_auth(admin, make_user, login_as, db):
    make_user("kim", [])
    assert login_as("kim").get("/api/v1/da/FrmWDACust/def").status_code == 403
    _add_member(admin, db, "구매/수입", "kim")
    assert login_as("kim").get("/api/v1/da/FrmWDACust/def").json()["auth"]["can_rw"] is True


def test_administrator_cannot_be_deleted_or_renamed(admin, db):
    # 5.14 규칙, 3.3: Administrator는 지우거나 이름을 바꿀 수 없다
    row = _groups(admin)["Administrator"]
    assert row["is_system"] is True
    r = save(admin, PG, None, {"group": [{**row, "_state": "D"}]})
    assert r.status_code == 409 and "Administrator" in r.json()["message"]
    r = save(admin, PG, None, {"group": [{**row, "_state": "U", "group_name": "Admins"}]})
    assert r.status_code == 409
    r = save(admin, PG, None, {"group": [{**row, "_state": "U", "allow_ext": True}]})
    assert r.status_code == 409  # 외부사원을 Administrator에 넣을 수 없다(구현에서 더한 규칙)
    with db() as s:
        assert s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == "Administrator")).one().is_system
    # 이름이 아닌 비고는 고칠 수 있다(비고는 제품 견본에도 설명이 있다)
    assert save(admin, PG, None, {"group": [{**row, "_state": "U", "remark": "전권"}]}).status_code == 200
    assert _groups(admin)["Administrator"]["remark"] == "전권"


def test_administrator_keeps_at_least_one_member(admin, make_user, db):
    # 5.14 규칙: 구성원이 한 명 이상 남아야 한다
    gs = group_seq(db, "Administrator")
    with db() as s:  # 시연 seed가 넣은 다른 관리자가 있어도 admin 하나만 남긴 상태에서 시작한다
        for m in s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.group_seq == gs,
                                                           SyUserGroupMember.user_seq != user_seq(db, "admin"))):
            s.delete(m)
    r = save(admin, PG, {"group_seq": gs}, {"member": [{"_state": "D", "user_seq": user_seq(db, "admin")}]})
    assert r.status_code == 409 and "한 명 이상" in r.json()["message"]
    assert _members(admin, "Administrator", db) == ["admin"]
    make_user("adm2", [])
    assert _add_member(admin, db, "Administrator", "adm2").status_code == 200
    # 둘 중 하나를 빼는 것은 된다. 마지막 하나는 안 된다
    assert save(admin, PG, {"group_seq": gs}, {"member": [{"_state": "D", "user_seq": user_seq(db, "adm2")}]}).status_code == 200
    # 두 명을 한꺼번에 빼도 마지막은 남는다
    _add_member(admin, db, "Administrator", "adm2")
    r = save(admin, PG, {"group_seq": gs}, {"member": [{"_state": "D", "user_seq": user_seq(db, "adm2")},
                                                     {"_state": "D", "user_seq": user_seq(db, "admin")}]})
    assert r.status_code == 409
    assert _members(admin, "Administrator", db) == ["adm2", "admin"]  # 롤백


def test_external_only_in_allow_ext_groups(admin, make_user, db):
    # 5.14 규칙, 8.3: 외부사원은 외부사원허용이 켜진 그룹에만 넣을 수 있다
    make_user("ext", [], ext=True)
    r = _add_member(admin, db, "인사", "ext")
    assert r.status_code == 422 and "외부사원허용" in r.json()["errors"][0]["message"]
    assert "ext" not in _members(admin, "인사", db)
    assert _add_member(admin, db, "협력사", "ext").status_code == 200
    assert "ext" in _members(admin, "협력사", db)
    # 사용자별 탭에서도 같다
    make_user("ext2", [], ext=True)
    d = query(admin, PG, key={"user_seq": user_seq(db, "ext2")}, frm="user").json()
    rows_ = [{**r, "sel": r["group_name"] == "생산", "_state": "U"} for r in d["sheets"]["ugroup"]["rows"] if r["group_name"] == "생산"]
    r = save(admin, PG, d["head"], {"ugroup": rows_})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "ugroup"


def test_allow_ext_cannot_be_turned_off_while_external_members(admin, make_user, db):
    make_user("ext", ["협력사"], ext=True)
    row = _groups(admin)["협력사"]
    r = save(admin, PG, None, {"group": [{**row, "_state": "U", "allow_ext": False}]})
    assert r.status_code == 409 and "외부사원(" in r.json()["message"]


def test_group_add_update_delete_and_logs(admin, db):
    r = save(admin, PG, None, {"group": [{"_state": "A", "group_name": "신설그룹", "remark": "시험", "allow_ext": False}]})
    assert r.status_code == 200, r.text
    row = _groups(admin)["신설그룹"]
    assert row["is_system"] is False
    # 같은 이름 금지
    r = save(admin, PG, None, {"group": [{"_state": "A", "group_name": "신설그룹"}]})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "group_name"
    r = save(admin, PG, None, {"group": [{**row, "_state": "U", "group_name": "인사"}]})
    assert r.status_code == 422
    assert save(admin, PG, None, {"group": [{**row, "_state": "U", "group_name": "새이름", "allow_ext": True}]}).status_code == 200
    assert "새이름" in _groups(admin)
    assert save(admin, PG, None, {"group": [{**_groups(admin)["새이름"], "_state": "D"}]}).status_code == 200
    assert "새이름" not in _groups(admin)
    assert [x[0] for x in _auth_logs(db, "그룹")] == ["추가", "수정", "삭제"]


def test_group_with_members_or_rights_cannot_be_deleted(admin, make_user, db):
    make_user("kim", ["구매/수입"])
    r = save(admin, PG, None, {"group": [{**_groups(admin)["구매/수입"], "_state": "D"}]})
    assert r.status_code == 409 and "구성원" in r.json()["message"]
    with db() as s:
        assert s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == "구매/수입")).first() is not None
    # 권한만 남은 그룹도 지울 수 없다(프로세스메뉴 권한)
    r = save(admin, PG, None, {"group": [{**_groups(admin)["영업/수출"], "_state": "D"}]})
    assert r.status_code == 409 and "남아 있어" in r.json()["message"]


def test_user_tab_toggle_groups_and_clear_review_flag(admin, make_user, db):
    # 5.14 사용자별 탭, 4.2: 저장하면 권한검토 표시가 꺼진다
    make_user("kim", ["구매/수입"])
    uid = user_seq(db, "kim")
    with db() as s:
        s.get(SyUser, uid).auth_review_needed = True
    left = rows(admin, PG, "user", {"review_only": True})
    assert "kim" in [r["user_id"] for r in left] and all(r["auth_review_needed"] is True for r in left)
    d = query(admin, PG, key={"user_seq": uid}, frm="user").json()
    assert d["head"]["user_id"] == "kim" and d["head"]["group_seq"] is None
    by = {r["group_name"]: r for r in d["sheets"]["ugroup"]["rows"]}
    assert by["구매/수입"]["sel"] is True and by["생산"]["sel"] is False
    chg = [{**by["구매/수입"], "sel": False, "_state": "U"}, {**by["생산"], "sel": True, "_state": "U"}]
    r = save(admin, PG, d["head"], {"ugroup": chg})
    assert r.status_code == 200, r.text
    assert r.json()["key"] == {"user_seq": uid}
    d2 = query(admin, PG, key={"user_seq": uid}, frm="user").json()
    assert {x["group_name"] for x in d2["sheets"]["ugroup"]["rows"] if x["sel"]} == {"생산"}
    assert "kim" not in [r["user_id"] for r in rows(admin, PG, "user", {"review_only": True})]
    with db() as s:
        assert s.get(SyUser, uid).auth_review_needed is False
        assert "auth_review_needed" in " ".join(x.detail for x in s.scalars(select(SyAccountChangeLog)))
    assert [x[0] for x in _auth_logs(db, "그룹구성원")] == ["삭제", "추가"]


def test_user_tab_save_without_changes_still_clears_flag(admin, make_user, db):
    make_user("kim", ["구매/수입"])
    uid = user_seq(db, "kim")
    with db() as s:
        s.get(SyUser, uid).auth_review_needed = True
    d = query(admin, PG, key={"user_seq": uid}, frm="user").json()
    assert save(admin, PG, d["head"], {}).status_code == 200
    with db() as s:
        assert s.get(SyUser, uid).auth_review_needed is False


def test_review_done_button(admin, make_user, db):
    make_user("kim", [])
    uid = user_seq(db, "kim")
    with db() as s:
        s.get(SyUser, uid).auth_review_needed = True
    r = action(admin, PG, "review_done", rows=[{"user_seq": uid}])
    assert r.status_code == 200, r.text
    with db() as s:
        assert s.get(SyUser, uid).auth_review_needed is False
    assert action(admin, PG, "review_done", rows=[]).status_code == 422


def test_user_tab_filters(admin, make_user, db):
    make_user("kim", [])
    make_user("lee", [])
    assert [r["user_id"] for r in rows(admin, PG, "user", {"user_seq": user_seq(db, "lee")})] == ["lee"]


def test_denied_without_authority(make_user, login_as, db):
    # 8.1: 사용자그룹등록은 Administrator만. 그룹 관리자도 열 수 없다(그룹 예외 seed)
    for who, grp in (("acc", "회계"), ("mgr", "관리자")):
        make_user(who, [grp])
        c = login_as(who)
        assert query(c, PG).status_code == 403
        assert save(c, PG, None, {"group": [{"_state": "A", "group_name": "해킹"}]}).status_code == 403
        assert action(c, PG, "review_done", rows=[{"user_seq": 1}]).status_code == 403
    # 예외 권한을 잘못 주어 열고 쓸 수 있게 되어도 서버가 Administrator가 아니면 거절한다(자기 권한을 스스로 올릴 수 없다)
    from erp.modules.sy.models import SyProgram, SyUserProgExcept

    with db() as s:
        p = s.scalars(select(SyProgram).where(SyProgram.program_id == PG)).one()
        s.add(SyUserProgExcept(user_seq=user_seq(db, "mgr"), program_seq=p.program_seq, can_rw=True, can_read=True))
    c = login_as("mgr")
    assert query(c, PG).status_code == 200
    mine = {"group_seq": group_seq(db, "Administrator")}
    r = save(c, PG, mine, {"member": [{"_state": "A", "user_seq": user_seq(db, "mgr")}]})
    assert r.status_code == 403 and "Administrator" in r.json()["message"]
    with db() as s:
        assert s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == "해킹")).first() is None
        assert s.get(SyUserGroupMember, (mine["group_seq"], user_seq(db, "mgr"))) is None
    _ = (code, SyConfirmAuth, SyUserGroupMember)
