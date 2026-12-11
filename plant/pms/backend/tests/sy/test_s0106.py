"""01-06 권한그룹 관리 (5.6절 규칙 1~6, 8.5·8.6절, 7.1절 2)."""

from sqlalchemy import select

from plant_common.codes import code, code_name

from pms.modules.sy.models import (
    NtItem, NtRule, SyAuditLog, SyMenu, SyMenuAuth, SyRoleGroup, SyRoleGroupMember, SyUser,
)
from pms.modules.sy.seed.s110_groups import add_group
from pms.modules.sy.seed.s120_menus import grant_menu

from ..testscreens import add_test_menus
from .test_org_sync import base_org, emp, sync

P = "/api/v1/pms/sy/01-06"
T9 = "/api/v1/pms/sy/T9-01"


def groups(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["groups"]["rows"]


def grow(c, cd):
    return next(r for r in groups(c) if r["group_cd"] == cd)


def right(c, group_seq):
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"group_seq": group_seq}, "from": "groups"})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def save(c, **sheets):
    return c.post(f"{P}/save", json={"head": None, "sheets": sheets})


def put(c, cd, **chg):
    return save(c, groups=[{**grow(c, cd), **chg, "_state": "U"}])


def add(c, cd, name=None, **kw):
    row = {"_state": "A", "group_cd": cd, "group_name": name or f"{cd}그룹", "scope_cd": code("1011", "참여 프로젝트"),
           "secret_excel_yn": False, "partner_allowed_yn": False, "use_yn": True, **kw}
    return save(c, groups=[row])


def seq_of(db, cd):
    with db() as s:
        return s.scalars(select(SyRoleGroup.group_seq).where(SyRoleGroup.group_cd == cd)).one()


def uid(db, login_id):
    with db() as s:
        return s.scalars(select(SyUser.user_seq).where(SyUser.login_id == login_id)).one()


def audits(db, event, label=None):
    with db() as s:
        rows = s.scalars(select(SyAuditLog).order_by(SyAuditLog.audit_seq)).all()
        return [r for r in rows if code_name(r.event_cd) == event and (label is None or r.target_label == label)]


def admin_changes(db, text):
    """`SY-ADMIN-CHANGE`로 간 알림 중 문구에 `text`가 든 것의 수신자 목록."""
    with db() as s:
        rule = s.scalars(select(NtRule.rule_seq).where(NtRule.rule_cd == "SY-ADMIN-CHANGE")).one()
        return [i.recipient_seq for i in s.scalars(select(NtItem).where(NtItem.rule_seq == rule)) if text in i.message]


def add_member(c, gseq, login_seq):
    return c.post(f"{P}/actions/add_member", json={"key": {"group_seq": gseq}, "params": {"user_seq": login_seq}})


def remove_member(c, gseq, *user_seqs):
    return c.post(f"{P}/actions/remove_member", json={"rows": [{"group_seq": gseq, "user_seq": u} for u in user_seqs]})


# ---------------------------------------------------------------- 정의와 권한

def test_5_6_definition_matches_the_design(admin):
    df = admin.get(f"{P}/def").json()["def"]
    assert (df["name"], df["menu_cd"]) == ("권한그룹 관리", "SET03")
    assert df["layout"]["left"] == ["groups"] and [t["label"] for t in df["tabs"]] == ["구성원", "메뉴 권한"]
    cols = {s["id"]: [c["label"] for c in s["columns"] if not c.get("hidden")] for s in df["sheets"]}
    assert cols["groups"][:11] == ["그룹코드", "그룹명", "조회범위", "대외비 엑셀 허용", "협력업체 허용", "구성원 수", "시스템", "사용", "순서", "비고", "변경 사유"]
    assert cols["members"] == ["사번", "이름", "부서", "직급", "사용자구분", "들어온 방식", "등록일", "등록자"]
    assert df["sheets"][0]["select_query"] is True
    assert [a["label"] for a in df["actions"]] == ["추가", "빼기"]
    assert next(a for a in df["actions"] if a["id"] == "add_member")["params"][0]["help"] == "user"
    menu = admin.get("/api/v1/pms/sy/menu").json()["menu"]
    assert "SET03:01-06" in str(menu)


def test_7_1_only_menu_holders_open_it(make_user, login_as):
    make_user("g601", ["GENERAL"])
    c = login_as("g601")
    assert c.get(f"{P}/def").status_code == 403
    assert c.post(f"{P}/query", json={}).status_code == 403
    assert save(c, groups=[]).status_code == 403
    assert c.post(f"{P}/actions/add_member", json={"key": {"group_seq": 1}, "params": {"user_seq": 1}}).status_code == 403


def test_5_6_query_left_list_and_right_tabs(admin, db, make_user):
    rows = groups(admin)
    assert [r["group_cd"] for r in rows][:7] == ["SYSADMIN", "EXEC", "PMO", "PM", "GENERAL", "PARTNER", "AUDIT"]
    assert all(r["is_system"] for r in rows[:7]) and rows[0]["scope_cd_nm"] == "참여 프로젝트"
    assert grow(admin, "EXEC")["secret_excel_yn"] is True and grow(admin, "PARTNER")["partner_allowed_yn"] is True
    make_user("g602", ["PM"], name="구성원시험")
    assert grow(admin, "PM")["member_cnt"] >= 1
    sh = right(admin, seq_of(db, "PM"))
    assert set(sh) == {"members", "menus"}  # 왼쪽 목록은 다시 주지 않는다
    mine = next(r for r in sh["members"]["rows"] if r["emp_no"] == "g602")
    assert mine["user_name"] == "구성원시험" and mine["how"] == "수동" and mine["user_kind_cd_nm"] == "내부"
    assert mine["created_at"] is not None
    tree = sh["menus"]["rows"]
    top = next(r for r in tree if r["menu_cd"] == "SET")
    assert top["level"] == 1 and top["granted"] is None  # 1단계 행에는 체크가 없다
    leaf = next(r for r in tree if r["menu_cd"] == "PRJ05")
    assert leaf["level"] == 2 and leaf["tree_name"].endswith("비용 관리") and leaf["tree_name"].startswith("　")
    assert leaf["granted"] is True  # PM은 비용 관리를 쓴다(8.1절)
    assert next(r for r in sh["menus"]["rows"] if r["menu_cd"] == "DSH04")["granted"] is True
    assert right(admin, seq_of(db, "GENERAL"))["menus"]["rows"] and next(
        r for r in right(admin, seq_of(db, "GENERAL"))["menus"]["rows"] if r["menu_cd"] == "PRJ05")["granted"] is False
    assert admin.post(f"{P}/query", json={"cond": {}, "key": {"group_seq": 99999}}).status_code == 404


def test_5_6_auto_members_show_how_it_came_in(admin, db):
    base_org(db)
    sync(db, emps=[emp("G6E001")])
    sh = right(admin, seq_of(db, "GENERAL"))["members"]["rows"]
    assert next(r for r in sh if r["emp_no"] == "G6E001")["how"] == "자동"


# ---------------------------------------------------------------- 규칙 1 시스템 그룹 보호

def test_5_6_1_system_group_cannot_be_deleted_or_recoded(admin):
    r = save(admin, groups=[{**grow(admin, "AUDIT"), "_state": "D"}])
    assert r.status_code == 409 and "시스템 그룹" in r.json()["message"]
    assert put(admin, "AUDIT", group_cd="AUDIT2").status_code == 409
    assert grow(admin, "AUDIT")["group_cd"] == "AUDIT"


def test_5_6_1_system_group_only_name_remark_sort_change(admin, db):
    assert put(admin, "GENERAL", group_name="전 직원", remark="바꾼 비고", sort_no=50).status_code == 200
    g = grow(admin, "GENERAL")
    assert (g["group_name"], g["remark"], g["sort_no"]) == ("전 직원", "바꾼 비고", 50)
    assert [a.target_label for a in audits(db, "권한그룹변경")][-1] == "GENERAL"
    for chg in ({"scope_cd": code("1011", "전사"), "reason": "x"}, {"secret_excel_yn": True, "reason": "x"},
                {"partner_allowed_yn": True}, {"use_yn": False}):
        r = put(admin, "GENERAL", **chg)
        assert r.status_code == 409, chg
    g = grow(admin, "GENERAL")
    assert g["use_yn"] is True and g["scope_cd_nm"] == "참여 프로젝트" and g["secret_excel_yn"] is False


# ---------------------------------------------------------------- 추가·수정·삭제와 감사 기록 (규칙 6)

def test_5_6_6_add_group_audits_and_appears(admin, db):
    r = add(admin, "TSTG1", "시험그룹", remark="시험")
    assert r.status_code == 200, r.text
    g = grow(admin, "TSTG1")
    assert g["group_name"] == "시험그룹" and g["is_system"] is False and g["use_yn"] is True and g["member_cnt"] == 0
    (a,) = audits(db, "권한그룹변경", "TSTG1")
    assert '"추가"' in a.after_val


def test_5_6_add_group_validation(admin):
    assert add(admin, "x").status_code == 422  # 2자 미만
    assert add(admin, "한글코드").status_code == 422
    assert add(admin, "GENERAL").status_code == 422  # 이미 있는 코드
    assert add(admin, "general").status_code == 422  # 대소문자만 다른 것도 같은 코드
    r = add(admin, "TSTG2", scope_cd=None)
    assert r.status_code == 422  # 조회범위 필수


def test_5_6_6_update_group_records_before_and_after(admin, db):
    add(admin, "TSTG3")
    assert put(admin, "TSTG3", group_name="바뀐 이름", sort_no=77, use_yn=False).status_code == 200
    g = grow(admin, "TSTG3")
    assert g["group_name"] == "바뀐 이름" and g["sort_no"] == 77 and g["use_yn"] is False
    a = audits(db, "권한그룹변경", "TSTG3")[-1]
    assert "TSTG3그룹" in a.before_val and "바뀐 이름" in a.after_val
    # 바뀐 것이 없으면 기록하지 않는다
    n = len(audits(db, "권한그룹변경", "TSTG3"))
    assert put(admin, "TSTG3").status_code == 200 and len(audits(db, "권한그룹변경", "TSTG3")) == n


def test_5_6_update_group_optimistic_lock(admin):
    add(admin, "TSTG4")
    stale = {**grow(admin, "TSTG4"), "group_name": "옛 화면", "_state": "U", "updated_at": "2000-01-01T00:00:00"}
    assert save(admin, groups=[stale]).status_code == 409


def test_5_6_delete_group_removes_menu_grants_but_not_with_members(admin, db, make_user):
    add(admin, "TSTG5")
    gseq = seq_of(db, "TSTG5")
    with db() as s:
        grant_menu(s, "TSTG5", "PRJ01")
    make_user("g603", [])
    assert add_member(admin, gseq, uid(db, "g603")).status_code == 200
    r = save(admin, groups=[{**grow(admin, "TSTG5"), "_state": "D"}])
    assert r.status_code == 409 and "구성원" in r.json()["message"]
    assert remove_member(admin, gseq, uid(db, "g603")).status_code == 200
    assert save(admin, groups=[{**grow(admin, "TSTG5"), "_state": "D"}]).status_code == 200
    with db() as s:
        assert s.get(SyRoleGroup, gseq) is None and s.scalars(select(SyMenuAuth).where(SyMenuAuth.group_seq == gseq)).first() is None
    assert any('"삭제"' in a.after_val for a in audits(db, "권한그룹변경", "TSTG5"))


# ---------------------------------------------------------------- 규칙 3·4 사유와 SY-ADMIN-CHANGE

def test_5_6_3_secret_excel_needs_reason_and_notifies_audit_group(admin, db, make_user):
    make_user("aud1", ["AUDIT"], name="감사자일")
    add(admin, "TSTG6")
    r = put(admin, "TSTG6", secret_excel_yn=True)
    assert r.status_code == 422 and any(e["block"] == "groups" and e["field"] == "reason" for e in r.json()["errors"])
    assert grow(admin, "TSTG6")["secret_excel_yn"] is False and admin_changes(db, "TSTG6") == []
    r = put(admin, "TSTG6", secret_excel_yn=True, reason="PMO 파견 인력 때문에 필요")
    assert r.status_code == 200, r.text
    assert grow(admin, "TSTG6")["secret_excel_yn"] is True
    a = audits(db, "권한그룹변경", "TSTG6")[-1]
    assert a.reason == "PMO 파견 인력 때문에 필요" and "secret_excel_yn" in a.after_val
    assert uid(db, "aud1") in admin_changes(db, "TSTG6") and "대외비 엑셀 허용" in _msg(db, "TSTG6")
    # 이미 켜진 그룹을 다른 것만 고칠 때는 사유가 필요 없다
    assert put(admin, "TSTG6", remark="바뀜", reason="").status_code == 200
    # 끄는 것도 사유가 필요 없다
    assert put(admin, "TSTG6", secret_excel_yn=False).status_code == 200


def _msg(db, text):
    with db() as s:
        rule = s.scalars(select(NtRule.rule_seq).where(NtRule.rule_cd == "SY-ADMIN-CHANGE")).one()
        return " | ".join(i.message for i in s.scalars(select(NtItem).where(NtItem.rule_seq == rule)) if text in i.message)


def test_5_6_3_new_group_with_secret_excel_needs_reason_too(admin, db, make_user):
    make_user("aud2", ["AUDIT"])
    assert add(admin, "TSTG7", secret_excel_yn=True).status_code == 422
    assert add(admin, "TSTG7", secret_excel_yn=True, reason="분기 보고용").status_code == 200
    assert uid(db, "aud2") in admin_changes(db, "TSTG7")


def test_5_6_4_all_scope_needs_reason_and_notifies(admin, db, make_user):
    make_user("aud3", ["AUDIT"])
    all_ = code("1011", "전사")
    assert add(admin, "TSTG8", scope_cd=all_).status_code == 422  # 새로 만들 때
    assert add(admin, "TSTG8", scope_cd=all_, reason="임원실 전용").status_code == 200
    assert uid(db, "aud3") in admin_changes(db, "TSTG8") and "조회범위 전사" in _msg(db, "TSTG8")
    add(admin, "TSTG9")
    assert put(admin, "TSTG9", scope_cd=all_).status_code == 422  # 바꿀 때
    assert grow(admin, "TSTG9")["scope_cd_nm"] == "참여 프로젝트"
    assert put(admin, "TSTG9", scope_cd=all_, reason="임시 전사 조회").status_code == 200
    assert audits(db, "권한그룹변경", "TSTG9")[-1].after_val.count("전사") == 1
    # 부서 범위로 바꾸는 것은 사유가 필요 없다
    assert put(admin, "TSTG9", scope_cd=code("1011", "부서")).status_code == 200


# ---------------------------------------------------------------- 규칙 2 협력업체 허용

def test_5_6_2_partner_only_into_partner_allowed_groups(admin, db, make_user):
    make_user("g604", [], kind="협력업체")
    make_user("g605", [])
    add(admin, "TSTGA")  # 협력업체 허용 꺼짐
    r = add_member(admin, seq_of(db, "TSTGA"), uid(db, "g604"))
    assert r.status_code == 409 and "협력업체" in r.json()["message"]
    # PARTNER 그룹에는 협력업체만
    r = add_member(admin, seq_of(db, "PARTNER"), uid(db, "g605"))
    assert r.status_code == 409
    assert add_member(admin, seq_of(db, "PARTNER"), uid(db, "g604")).status_code == 200
    # 협력업체 허용 그룹에는 들어갈 수 있다
    add(admin, "TSTGB", partner_allowed_yn=True)
    assert add_member(admin, seq_of(db, "TSTGB"), uid(db, "g604")).status_code == 200
    # 협력업체 구성원이 있으면 협력업체 허용을 끌 수 없다
    r = put(admin, "TSTGB", partner_allowed_yn=False)
    assert r.status_code == 409 and "협력업체 구성원" in r.json()["message"]
    assert remove_member(admin, seq_of(db, "TSTGB"), uid(db, "g604")).status_code == 200
    assert put(admin, "TSTGB", partner_allowed_yn=False).status_code == 200


# ---------------------------------------------------------------- 구성원 추가·빼기, 규칙 5·6

def test_5_6_6_add_and_remove_member_audits_and_applies_at_once(admin, db, make_user, login_as):
    make_user("g606", ["GENERAL"], name="권한받는이")
    make_user("g607", [])
    c = login_as("g606")
    assert c.post("/api/v1/pms/sy/01-14/query", json={}).status_code == 403
    gseq = seq_of(db, "GENERAL")
    with db() as s:
        add_group(s, "TSTGC", "열람그룹", "참여 프로젝트")
        grant_menu(s, "TSTGC", "SET11")
    add_group_seq = seq_of(db, "TSTGC")
    assert add_member(admin, add_group_seq, uid(db, "g606")).status_code == 200
    assert c.post("/api/v1/pms/sy/01-14/query", json={}).status_code == 200  # 권한은 다음 요청부터 바로 적용된다
    (a,) = audits(db, "권한그룹구성원변경", "g606 / TSTGC")
    assert '"추가"' in a.after_val
    assert admin_changes(db, "TSTGC") == []  # 관리자·감사 그룹이 아니면 알림이 없다
    # 이미 구성원이면 409
    assert add_member(admin, add_group_seq, uid(db, "g606")).status_code == 409
    assert remove_member(admin, add_group_seq, uid(db, "g606")).status_code == 200
    assert c.post("/api/v1/pms/sy/01-14/query", json={}).status_code == 403
    assert '"해제"' in audits(db, "권한그룹구성원변경", "g606 / TSTGC")[-1].after_val
    sh = right(admin, gseq)["members"]["rows"]
    assert any(r["emp_no"] == "g606" for r in sh)
    # 그룹을 안 고르고 추가하면 422, 없는 사용자는 404
    assert admin.post(f"{P}/actions/add_member", json={"params": {"user_seq": uid(db, "g607")}}).status_code == 422
    assert add_member(admin, add_group_seq, 999999).status_code == 404
    assert admin.post(f"{P}/actions/remove_member", json={"rows": []}).status_code == 422


def test_5_6_6_sysadmin_and_audit_membership_changes_notify_audit_group(admin, db, make_user):
    make_user("aud4", ["AUDIT"], name="감사자사")
    make_user("g608", ["GENERAL"], name="새관리자")
    assert add_member(admin, seq_of(db, "SYSADMIN"), uid(db, "g608")).status_code == 200
    assert uid(db, "aud4") in admin_changes(db, "새관리자(g608) 추가")
    assert add_member(admin, seq_of(db, "AUDIT"), uid(db, "g608")).status_code == 200
    assert uid(db, "aud4") in admin_changes(db, "AUDIT 그룹 구성원")
    assert remove_member(admin, seq_of(db, "SYSADMIN"), uid(db, "g608")).status_code == 200
    assert uid(db, "aud4") in admin_changes(db, "새관리자(g608) 해제")
    assert len(audits(db, "권한그룹구성원변경", "g608 / SYSADMIN")) == 2


def test_5_6_6_cannot_remove_myself_from_sysadmin(admin, db):
    r = remove_member(admin, seq_of(db, "SYSADMIN"), uid(db, "pmsadmin"))
    assert r.status_code == 409 and "자기 자신" in r.json()["message"]


def test_5_6_6_cannot_remove_the_last_active_sysadmin(admin, db, make_user, login_as):
    # 관리자 그룹이 아닌 사람이 이 화면을 쓰게 한 뒤, 활동 중인 SYSADMIN을 한 명만 남긴다
    with db() as s:
        add_group(s, "TSTGD", "그룹관리자", "참여 프로젝트")
        grant_menu(s, "TSTGD", "SET03")
    make_user("g609", ["TSTGD"], name="그룹관리자")
    make_user("g610", ["SYSADMIN"], name="마지막관리자")
    with db() as s:
        keep = s.scalars(select(SyUser.user_seq).where(SyUser.login_id == "g610")).one()
        for u in s.scalars(select(SyUser).join(SyRoleGroupMember).join(SyRoleGroup).where(SyRoleGroup.group_cd == "SYSADMIN")):
            if u.user_seq != keep:
                u.acct_status_cd = code("1006", "중지")
    c = login_as("g609")
    r = remove_member(c, seq_of(db, "SYSADMIN"), keep)
    assert r.status_code == 409 and "마지막" in r.json()["message"]
    with db() as s:
        assert s.get(SyRoleGroupMember, (seq_of(db, "SYSADMIN"), keep)) is not None


def test_5_6_5_removed_auto_member_is_not_added_again_by_sync(admin, db):
    base_org(db)
    sync(db, emps=[emp("G6E002")])
    gseq = seq_of(db, "GENERAL")
    seq = uid(db, "G6E002")
    assert remove_member(admin, gseq, seq).status_code == 200
    sync(db, emps=[emp("G6E002", name="이름 바뀜")])  # 다음 동기화는 처음 만들 때만 기본 그룹을 넣는다
    with db() as s:
        assert s.get(SyRoleGroupMember, (gseq, seq)) is None


# ---------------------------------------------------------------- 메뉴 권한 탭 (5.7절과 같은 데이터·같은 규칙)

def menu_row(c, gseq, cd):
    return next(r for r in right(c, gseq)["menus"]["rows"] if r["menu_cd"] == cd)


def set_grant(c, gseq, cd, granted):
    row = {**menu_row(c, gseq, cd), "granted": granted, "_state": "U"}
    return save(c, menus=[row])


def test_7_1_2_menu_grant_from_group_tab_opens_and_closes_the_screen_api(admin, db, make_user, login_as):
    with db() as s:
        add_test_menus(s, tst01=())
        add_group(s, "TSTGE", "메뉴시험", "참여 프로젝트")
    gseq = seq_of(db, "TSTGE")
    make_user("g611", ["TSTGE"])
    c = login_as("g611")
    assert c.get(f"{T9}/def").status_code == 403
    assert menu_row(admin, gseq, "TST01")["granted"] is False
    assert set_grant(admin, gseq, "TST01", True).status_code == 200
    assert menu_row(admin, gseq, "TST01")["granted"] is True
    assert c.get(f"{T9}/def").status_code == 200 and c.post(f"{T9}/query", json={"cond": {}}).status_code == 200  # 바로 적용
    (a,) = audits(db, "메뉴권한변경", "TST01 / TSTGE")
    assert '"granted": true' in a.after_val
    assert set_grant(admin, gseq, "TST01", False).status_code == 200
    assert c.get(f"{T9}/def").status_code == 403 and c.post(f"{T9}/query", json={"cond": {}}).status_code == 403
    assert len(audits(db, "메뉴권한변경", "TST01 / TSTGE")) == 2
    # 같은 값이면 바뀌지 않는다
    assert set_grant(admin, gseq, "TST01", False).status_code == 200 and len(audits(db, "메뉴권한변경", "TST01 / TSTGE")) == 2


def test_5_7_2_sysadmin_keeps_settings_menus(admin, db):
    sa = seq_of(db, "SYSADMIN")
    assert menu_row(admin, sa, "SET11")["granted"] is True
    r = set_grant(admin, sa, "SET11", False)
    assert r.status_code == 409 and "풀 수 없습니다" in r.json()["message"]
    with db() as s:
        m = s.scalars(select(SyMenu).where(SyMenu.menu_cd == "SET11")).one()
        assert s.get(SyMenuAuth, (m.menu_seq, sa)) is not None
    # 설정 밖의 메뉴는 풀 수 있다
    assert set_grant(admin, sa, "DSH05", False).status_code == 200 and menu_row(admin, sa, "DSH05")["granted"] is False


def test_5_7_3_partner_group_only_gets_partner_ok_menus(admin, db):
    pt = seq_of(db, "PARTNER")
    assert menu_row(admin, pt, "PRJ05")["granted"] is False
    r = set_grant(admin, pt, "PRJ05", True)
    assert r.status_code == 409 and "협력업체" in r.json()["message"]
    assert menu_row(admin, pt, "PIN01")["granted"] is True  # 줄 수 있는 메뉴는 이미 있다
    assert set_grant(admin, pt, "PIN01", False).status_code == 200
    assert set_grant(admin, pt, "PIN01", True).status_code == 200


def test_5_7_4_level_one_rows_have_no_check(admin, db):
    gs = seq_of(db, "GENERAL")
    r = save(admin, menus=[{**menu_row(admin, gs, "PRJ"), "granted": True, "_state": "U"}])
    assert r.status_code == 409 and "1단계" in r.json()["message"]
    # 체크 없는 행(null → false)을 그대로 보내는 것은 바뀐 것이 없다
    assert save(admin, menus=[{**menu_row(admin, gs, "PRJ"), "granted": False, "_state": "U"}]).status_code == 200
    assert save(admin, menus=[{**menu_row(admin, gs, "PRJ05"), "_state": "D"}]).status_code == 422  # 메뉴를 지울 수 없다(화면 틀이 row_delete=False를 강제)
