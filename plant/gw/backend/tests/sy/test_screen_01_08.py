"""01-08 권한그룹관리 (01 5.8절, 3.5절, 8.1·8.2·8.5절, 개요 8절): 그룹별·사용자별 탭, 구성원 규칙, 관리 그룹의 분리. 시연 seed가 있다는 전제다."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from gw.modules.nt.models import NtItem, NtRule
from gw.modules.sy.models import (
    SyAuthChangeLog, SyFunc, SyGroupFuncAuth, SyGroupMenuAuth, SyUser, SyUserGroup, SyUserGroupMember,
)

URL = "/api/v1/gw/sy/01-08"


@pytest.fixture()
def sysadm(make_user, login_as):
    make_user("t08adm", ["SYSADMIN"])
    return login_as("t08adm")


@pytest.fixture()
def auditor(make_user, login_as):
    make_user("t08aud", ["AUDIT"])
    return login_as("t08aud")


def groups(c, cond=None):
    r = c.post(URL + "/query", json={"cond": cond or {}})
    assert r.status_code == 200, r.text
    return {g["group_cd"]: g for g in r.json()["sheets"]["group"]["rows"]}


def seq_of(c, group_cd):
    return groups(c)[group_cd]["group_seq"]


def members(c, group_cd):
    r = c.post(URL + "/query", json={"cond": {}, "key": {"group_seq": seq_of(c, group_cd)}, "from": "group"})
    assert r.status_code == 200, r.text
    return r.json()


def save(c, *, head=None, group=None, member=None, ugroup=None):
    sheets = {k: v for k, v in (("group", group), ("member", member), ("ugroup", ugroup)) if v is not None}
    return c.post(URL + "/save", json={"head": head, "sheets": sheets})


def add(c, group_cd, emp_seq, reason="시험 추가"):
    return save(c, head={"group_seq": seq_of(c, group_cd)}, member=[{"_state": "A", "emp_seq": emp_seq, "reason": reason}])


def auth_logs(db, **kw):
    with db() as s:
        q = select(SyAuthChangeLog).order_by(SyAuthChangeLog.log_seq)
        return [(a.work_kind, code_name(a.auth_set_kind), a.detail) for a in s.scalars(q)
                if all(getattr(a, k) == v for k, v in kw.items())]


def audit_items(db, rule_cd):
    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == rule_cd)).one()
        return [(i.recipient_user_seq, i.card_json) for i in s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq))]


# ---------------------------------------------------------------- 정의·권한 (5.8, 8.1, 8.2)


def test_definition_matches_5_8(sysadm):  # 5.8: 버튼, 탭 [그룹별]·[사용자별], 시트 칸
    d = sysadm.get(URL + "/def").json()
    assert d["def"]["buttons"] == ["new", "query", "save", "delete_row"] and d["auth"]["can_rw"]
    assert [(t["label"], t["left"]) for t in d["def"]["tabs"]] == [("그룹별", ["group"]), ("사용자별", ["user"])]
    sh = {s["id"]: [c["label"] for c in s["columns"] if not c.get("hidden")] for s in d["def"]["sheets"]}
    assert sh["group"] == ["그룹코드", "그룹명", "2단계 인증 필수", "함께 들 수 없는 그룹", "시스템", "자동 구성원", "순서", "비고"]
    assert sh["member"] == ["사번", "이름", "부서", "직책", "추가 사유", "추가한 사람", "추가일시"]
    assert sh["user"] == ["사번", "이름", "부서", "직책"] and sh["ugroup"][:3] == ["선택", "그룹코드", "그룹명"]
    gcols = {c["name"]: c for c in d["def"]["sheets"][0]["columns"]}
    assert {n for n in ("exclusive_with", "is_system", "is_auto") if gcols[n]["readonly"]} == {"exclusive_with", "is_system", "is_auto"}
    req = {c["label"] for c in d["def"]["sheets"][1]["columns"] if c.get("required")}
    assert req == {"사번", "추가 사유"}  # ★
    assert [f["label"] for f in d["def"]["cond"]] == ["그룹명", "이름", "사번"]


def test_permissions_8_1(sysadm, auditor, make_user, login_as, client):  # 8.1: SYSADMIN 읽고쓰기, AUDIT 읽기(저장 403), 일반·결재관리자 403
    assert sysadm.post(URL + "/query", json={"cond": {}}).status_code == 200
    assert auditor.post(URL + "/query", json={"cond": {}}).status_code == 200
    assert not auditor.get(URL + "/def").json()["auth"]["can_rw"]
    assert save(auditor, group=[]).status_code == 403
    make_user("t08gen")
    make_user("t08appr", ["APPRADMIN"])
    assert login_as("t08gen").post(URL + "/query", json={"cond": {}}).status_code == 403
    assert login_as("t08appr").post(URL + "/query", json={"cond": {}}).status_code == 403
    assert client.post(URL + "/query", json={"cond": {}}).status_code == 401


def test_save_needs_func_right_8_2(sysadm, db):  # 8.2: SY.AUTH.GRANT이 없으면 저장은 403
    with db() as s:
        f = s.scalars(select(SyFunc).where(SyFunc.func_cd == "SY.AUTH.GRANT")).one()
        for a in s.scalars(select(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq)):
            s.delete(a)
    r = save(sysadm, group=[{"_state": "A", "group_cd": "T08X", "group_name": "시험"}])
    assert r.status_code == 403 and "SY.AUTH.GRANT" in r.json()["message"]


# ---------------------------------------------------------------- 조회 (5.8)


def test_query_group_list_and_members_5_8(sysadm):  # 3.5·5.8: 시스템 그룹 넷의 칸, 오른쪽 구성원
    g = groups(sysadm)
    for cd in ("GENERAL", "APPRADMIN", "SYSADMIN", "AUDIT"):
        assert g[cd]["is_system"] is True
    assert g["GENERAL"]["is_auto"] is True and g["GENERAL"]["mfa_required"] is False
    assert all(g[c]["mfa_required"] for c in ("APPRADMIN", "SYSADMIN", "AUDIT"))
    assert g["AUDIT"]["exclusive_with"] == "SYSADMIN,APPRADMIN"
    body = members(sysadm, "AUDIT")
    assert body["head"]["group_cd"] == "AUDIT" and [m["emp_name"] for m in body["sheets"]["member"]["rows"]] == ["윤가영"]
    m = body["sheets"]["member"]["rows"][0]
    assert m["emp_no"] == "110008" and m["dept_nm"] and m["duty_nm"] == "팀장" and m["reason"]
    assert [m["emp_name"] for m in members(sysadm, "APPRADMIN")["sheets"]["member"]["rows"]] == ["임수빈"]


def test_query_general_is_automatic_readonly_5_8(sysadm, make_user):  # 5.8: GENERAL의 구성원은 자동이라 읽기로 보인다
    make_user("t08g1")
    names = [m["emp_no"] for m in members(sysadm, "GENERAL")["sheets"]["member"]["rows"]]
    assert "t08g1" in names and "090011" in names and "X250031" not in names  # 계정이 있는 재직 내부사원


def test_query_group_name_condition_and_user_tab_5_8(sysadm):  # 조회조건과 [사용자별] 탭(계정이 있는 사원 목록, 그룹 체크 목록)
    assert list(groups(sysadm, {"group_name": "감사"})) == ["AUDIT"]
    r = sysadm.post(URL + "/query", json={"cond": {"emp_name": "서동민"}}).json()
    users = r["sheets"]["user"]["rows"]
    assert [u["emp_no"] for u in users] == ["120015"]
    opened = sysadm.post(URL + "/query", json={"cond": {}, "key": {"user_seq": users[0]["user_seq"]}, "from": "user"}).json()
    rows = {x["group_cd"]: x for x in opened["sheets"]["ugroup"]["rows"]}
    assert opened["head"]["user_id"] == "120015"
    assert rows["SYSADMIN"]["sel"] and rows["GENERAL"]["sel"] and not rows["AUDIT"]["sel"] and not rows["APPRADMIN"]["sel"]
    ids = {u["emp_no"] for u in sysadm.post(URL + "/query", json={"cond": {}}).json()["sheets"]["user"]["rows"]}
    assert "X250031" not in ids and "SYSTEM" not in ids  # 계정이 있는 사원만


# ---------------------------------------------------------------- 그룹 정의 (5.8, 3.5)


def test_create_edit_delete_custom_group_5_8(sysadm, db):  # 신규·저장·행삭제, 권한 변경 기록 `그룹`
    r = save(sysadm, group=[{"_state": "A", "group_cd": "T08A", "group_name": "시험그룹", "mfa_required": False, "sort_order": 90,
                            "remark": "시험"}])
    assert r.status_code == 200, r.text
    g = groups(sysadm)["T08A"]
    assert g["is_system"] is False and g["is_auto"] is False and g["exclusive_with"] is None and g["sort_order"] == 90
    r = save(sysadm, group=[{**g, "_state": "U", "group_name": "시험그룹2", "mfa_required": True, "remark": "바꿈"}])
    assert r.status_code == 200, r.text
    assert groups(sysadm)["T08A"]["group_name"] == "시험그룹2" and groups(sysadm)["T08A"]["mfa_required"] is True
    assert save(sysadm, group=[{**groups(sysadm)["T08A"], "_state": "D"}]).status_code == 200
    assert "T08A" not in groups(sysadm)
    kinds = [(k, n) for k, n, _ in auth_logs(db) if n == "그룹"]
    assert [k for k, _ in kinds[-3:]] == ["추가", "수정", "삭제"]  # 7.16


def test_group_code_rules_5_8(sysadm):  # 그룹코드: 겹치지 않고 형식을 지킨다, 그룹명 필수
    for cd, part in (("AUDIT", "이미"), ("bad code", "대문자"), ("X" * 21, "20자")):
        r = save(sysadm, group=[{"_state": "A", "group_cd": cd, "group_name": "시험"}])
        assert r.status_code == 422, cd
        e = r.json()["errors"][0]
        assert (e["block"], e["row"], e["field"]) == ("group", 0, "group_cd") and part in e["message"]
    r = save(sysadm, group=[{"_state": "A", "group_cd": "T08B", "group_name": ""}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "group_name"


def test_system_groups_cannot_be_renamed_or_deleted_5_8(sysadm):  # 5.8: 시스템 그룹 넷은 지우거나 이름을 바꿀 수 없다
    for cd in ("GENERAL", "APPRADMIN", "SYSADMIN", "AUDIT"):
        g = groups(sysadm)[cd]
        r = save(sysadm, group=[{**g, "_state": "U", "group_name": "바꾼이름"}])
        assert r.status_code == 422 and r.json()["errors"][0]["field"] == "group_name", cd
        r = save(sysadm, group=[{**g, "_state": "D"}])
        assert r.status_code == 409 and "시스템 그룹" in r.json()["message"], cd
    g = groups(sysadm)["AUDIT"]  # 순서·비고는 고칠 수 있다
    assert save(sysadm, group=[{**g, "_state": "U", "remark": "비고만"}]).status_code == 200
    assert groups(sysadm)["AUDIT"]["remark"] == "비고만"


def test_admin_group_two_factor_cannot_be_turned_off_8_5(sysadm):  # 개요 8·8.5: 관리 그룹은 2단계 인증 필수
    g = groups(sysadm)["SYSADMIN"]
    r = save(sysadm, group=[{**g, "_state": "U", "mfa_required": False}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "mfa_required"
    assert groups(sysadm)["SYSADMIN"]["mfa_required"] is True


def test_cannot_delete_group_with_members_or_rights_5_8(sysadm, make_user, db):  # 남은 행이 그룹을 가리키면 지울 수 없다
    make_user("t08m0")
    save(sysadm, group=[{"_state": "A", "group_cd": "T08C", "group_name": "시험"}])
    assert add(sysadm, "T08C", make_user("t08m1").emp_seq).status_code == 200
    r = save(sysadm, group=[{**groups(sysadm)["T08C"], "_state": "D"}])
    assert r.status_code == 409 and "구성원" in r.json()["message"]


# ---------------------------------------------------------------- 구성원 (5.8)


def test_add_and_remove_member_logged_5_8_7_16(sysadm, make_user, db):  # 구성원 넣기·빼기, 권한 변경 기록 `그룹구성원`
    save(sysadm, group=[{"_state": "A", "group_cd": "T08D", "group_name": "시험"}])
    u = make_user("t08m2", name="김시험")
    r = add(sysadm, "T08D", u.emp_seq, "프로젝트 투입")
    assert r.status_code == 200, r.text
    rows = members(sysadm, "T08D")["sheets"]["member"]["rows"]
    assert len(rows) == 1 and rows[0]["emp_no"] == "t08m2" and rows[0]["reason"] == "프로젝트 투입"
    assert rows[0]["added_by_nm"] == "시험t08adm" and rows[0]["added_at"]
    r = save(sysadm, head={"group_seq": seq_of(sysadm, "T08D")}, member=[{"_state": "D", "user_seq": u.user_seq}])
    assert r.status_code == 200 and members(sysadm, "T08D")["sheets"]["member"]["rows"] == []
    kinds = [k for k, n, _ in auth_logs(db, target_user_seq=u.user_seq) if n == "그룹구성원"]
    assert kinds == ["추가", "삭제"]
    assert any("프로젝트 투입" in d for _, _, d in auth_logs(db, target_user_seq=u.user_seq))
    assert audit_items(db, "SY-AUTH-ADMIN") == []  # 관리 그룹이 아니면 보안감사 알림이 없다


def test_member_required_fields_and_duplicates_5_8(sysadm, make_user):  # 추가 사유★·사번★, 이미 구성원이면 거절
    save(sysadm, group=[{"_state": "A", "group_cd": "T08E", "group_name": "시험"}])
    u = make_user("t08m3")
    head = {"group_seq": seq_of(sysadm, "T08E")}
    r = save(sysadm, head=head, member=[{"_state": "A", "emp_seq": u.emp_seq, "reason": ""}])
    assert r.status_code == 422 and (r.json()["errors"][0]["block"], r.json()["errors"][0]["field"]) == ("member", "reason")
    assert save(sysadm, head=head, member=[{"_state": "A", "reason": "x"}]).status_code == 422
    assert add(sysadm, "T08E", u.emp_seq).status_code == 200
    r = add(sysadm, "T08E", u.emp_seq)
    assert r.status_code == 422 and "이미" in r.json()["errors"][0]["message"] and r.json()["errors"][0]["field"] == "emp_seq"
    assert save(sysadm, member=[{"_state": "A", "emp_seq": u.emp_seq, "reason": "x"}]).status_code == 422  # 그룹을 고르지 않음


@pytest.mark.parametrize("kind,kw,part", [
    ("ext", dict(ext=True), "외부직원"),
    ("retired", dict(work_status="퇴직", status="영구중지"), "재직"),
    ("leave", dict(work_status="휴직", status="영구중지"), "재직"),
    ("locked", dict(status="잠김"), "로그인할 수 없는"),
])
def test_cannot_add_external_retired_or_blocked_8_4(sysadm, make_user, kind, kw, part):  # 5.8·8.4: 퇴직·휴직 사원, 외부직원은 넣을 수 없다
    u = make_user(f"t08n_{kind}", **kw)
    r = add(sysadm, "APPRADMIN", u.emp_seq)
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert (e["block"], e["row"], e["field"]) == ("member", 0, "emp_seq") and part in e["message"]


def test_cannot_add_person_without_account_5_8(sysadm, db):  # 계정이 없는 사원
    from gw.modules.og.models import OgEmp
    with db() as s:
        e = OgEmp(emp_no="T08NA", emp_name="계정없음", email="a@example.local", dept_cd="D120", work_dept_cd="D120",
                  work_status=code("2003", "재직"), employ_type=code("2002", "정규직"), emp_kind=code("2001", "내부사원"))
        s.add(e)
        s.flush()
        seq = e.emp_seq
    r = add(sysadm, "APPRADMIN", seq)
    assert r.status_code == 422 and "계정" in r.json()["errors"][0]["message"]


def test_general_members_cannot_be_edited_5_8(sysadm, make_user):  # 5.8: GENERAL의 구성원은 자동이라 고칠 수 없다
    u = make_user("t08g2")
    assert add(sysadm, "GENERAL", u.emp_seq).status_code == 409
    r = save(sysadm, head={"group_seq": seq_of(sysadm, "GENERAL")}, member=[{"_state": "D", "user_seq": u.user_seq}])
    assert r.status_code == 409
    opened = sysadm.post(URL + "/query", json={"cond": {}, "key": {"user_seq": u.user_seq}, "from": "user"}).json()
    row = next(x for x in opened["sheets"]["ugroup"]["rows"] if x["group_cd"] == "GENERAL")
    r = save(sysadm, head={"user_seq": u.user_seq}, ugroup=[{**row, "_state": "U", "sel": False}])
    assert r.status_code == 409


def test_exclusive_audit_vs_admin_groups_3_5_8_5(sysadm, make_user):  # 3.5·8.5: 보안감사는 다른 관리 그룹과 겸할 수 없다(양방향)
    a = make_user("t08x1")
    assert add(sysadm, "AUDIT", a.emp_seq).status_code == 200
    for g in ("SYSADMIN", "APPRADMIN"):
        r = add(sysadm, g, a.emp_seq)
        assert r.status_code == 422
        e = r.json()["errors"][0]
        assert e["field"] == "emp_seq" and "함께 들 수 없습니다" in e["message"]
    b = make_user("t08x2")
    assert add(sysadm, "SYSADMIN", b.emp_seq).status_code == 200
    assert add(sysadm, "APPRADMIN", b.emp_seq).status_code == 200  # 둘은 겸할 수 있다(아래 경고)
    r = add(sysadm, "AUDIT", b.emp_seq)
    assert r.status_code == 422 and "함께 들 수 없습니다" in r.json()["errors"][0]["message"]
    # 시연 인물: 윤가영(보안감사)을 시스템관리자에 넣을 수 없다
    yoon = next(m for m in members(sysadm, "AUDIT")["sheets"]["member"]["rows"] if m["emp_no"] == "110008")
    assert add(sysadm, "SYSADMIN", yoon["emp_seq"]).status_code == 422


def test_exclusive_via_user_tab_8_5(sysadm, make_user):  # 같은 규칙이 [사용자별] 탭 저장에도 걸린다
    a = make_user("t08x3")
    assert add(sysadm, "AUDIT", a.emp_seq).status_code == 200
    opened = sysadm.post(URL + "/query", json={"cond": {}, "key": {"user_seq": a.user_seq}, "from": "user"}).json()
    row = next(x for x in opened["sheets"]["ugroup"]["rows"] if x["group_cd"] == "SYSADMIN")
    r = save(sysadm, head={"user_seq": a.user_seq}, ugroup=[{**row, "_state": "U", "sel": True, "reason": "겸직"}])
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert (e["block"], e["field"]) == ("ugroup", "emp_seq") and "함께 들 수 없습니다" in e["message"]


def test_appradmin_sysadmin_dual_role_warns_3_5(sysadm, make_user, db):  # 3.5: 결재관리자와 시스템관리자의 겸직은 허용하고 경고한다
    u = make_user("t08w1", name="이중직")
    assert add(sysadm, "APPRADMIN", u.emp_seq).status_code == 200
    r = add(sysadm, "SYSADMIN", u.emp_seq)
    assert r.status_code == 200
    assert "경고" in r.json()["message"] and "겸하" in r.json()["message"]
    assert any("겸" in d for _, _, d in auth_logs(db, target_user_seq=u.user_seq))  # 기록에도 남는다
    plain = add(sysadm, "APPRADMIN", make_user("t08w2").emp_seq)
    assert plain.status_code == 200 and "경고" not in plain.json()["message"]


def test_cannot_add_or_remove_self_8_5(sysadm, make_user):  # 8.5: 자기 자신을 넣거나 빼지 못한다(403)
    me = make_user("t08me", ["SYSADMIN"])
    own = make_user("t08own", ["SYSADMIN"])
    r = add(sysadm, "APPRADMIN", next(m for m in members(sysadm, "SYSADMIN")["sheets"]["member"]["rows"] if m["emp_no"] == "t08adm")["emp_seq"])
    assert r.status_code == 403 and "자기 자신" in r.json()["message"]
    mine = next(m for m in members(sysadm, "SYSADMIN")["sheets"]["member"]["rows"] if m["emp_no"] == "t08adm")
    r = save(sysadm, head={"group_seq": seq_of(sysadm, "SYSADMIN")}, member=[{"_state": "D", "user_seq": mine["user_seq"]}])
    assert r.status_code == 403
    opened = sysadm.post(URL + "/query", json={"cond": {}, "key": {"user_seq": mine["user_seq"]}, "from": "user"}).json()
    row = next(x for x in opened["sheets"]["ugroup"]["rows"] if x["group_cd"] == "SYSADMIN")
    assert save(sysadm, head={"user_seq": mine["user_seq"]}, ugroup=[{**row, "_state": "U", "sel": False}]).status_code == 403
    assert me.user_seq and own.user_seq  # 다른 사람은 뺄 수 있다
    assert save(sysadm, head={"group_seq": seq_of(sysadm, "SYSADMIN")}, member=[{"_state": "D", "user_seq": me.user_seq}]).status_code == 200


def test_last_sysadmin_cannot_be_removed_5_8(admin, make_user, db):  # 5.8: SYSADMIN의 마지막 사람을 뺄 수 없다(409)
    gseq = seq_of(admin, "SYSADMIN")
    cur = members(admin, "SYSADMIN")["sheets"]["member"]["rows"]
    assert [m["emp_no"] for m in cur] == ["120015"]
    r = save(admin, head={"group_seq": gseq}, member=[{"_state": "D", "user_seq": cur[0]["user_seq"]}])
    assert r.status_code == 409 and "마지막" in r.json()["message"]
    other = make_user("t08l1")
    assert add(admin, "SYSADMIN", other.emp_seq).status_code == 200
    assert save(admin, head={"group_seq": gseq}, member=[{"_state": "D", "user_seq": cur[0]["user_seq"]}]).status_code == 200
    r = save(admin, head={"group_seq": gseq}, member=[{"_state": "D", "user_seq": other.user_seq}])
    assert r.status_code == 409  # 이제 이 사람이 마지막이다
    with db() as s:
        assert s.get(SyUserGroupMember, (gseq, other.user_seq)) is not None


def test_two_factor_group_needs_email_3_5(sysadm, make_user):  # 개요 8: 관리 그룹은 2단계 인증 필수 — 인증번호를 받을 이메일이 없으면 넣지 않는다
    u = make_user("t08e1", email="")
    r = add(sysadm, "APPRADMIN", u.emp_seq)
    assert r.status_code == 422 and "이메일" in r.json()["errors"][0]["message"]


def test_admin_group_member_change_notifies_audit_5_8_7_12(sysadm, make_user, db):  # 5.8: 관리 그룹 구성원 변경은 SY-AUTH-ADMIN을 보안감사에
    u = make_user("t08n1", name="신규관리")
    assert add(sysadm, "APPRADMIN", u.emp_seq, "정보보안팀 겸무").status_code == 200
    with db() as s:
        audit = {x.user_seq for x in s.scalars(select(SyUser).where(SyUser.user_id == "110008"))}
    items = audit_items(db, "SY-AUTH-ADMIN")
    assert len(items) == 1 and items[0][0] in audit  # 윤가영
    assert "신규관리" in items[0][1] and "결재관리자" in items[0][1] and "정보보안팀 겸무" in items[0][1]
    assert "시험t08adm" in items[0][1]  # 한 사람
    assert save(sysadm, head={"group_seq": seq_of(sysadm, "APPRADMIN")}, member=[{"_state": "D", "user_seq": u.user_seq}]).status_code == 200
    items = audit_items(db, "SY-AUTH-ADMIN")
    assert len(items) == 2 and any("삭제" in c for _, c in items)


def test_user_tab_add_and_remove_5_8(sysadm, make_user, db):  # [사용자별] 탭: 그룹 체크로 넣고 빼기(추가 사유 필요)
    save(sysadm, group=[{"_state": "A", "group_cd": "T08F", "group_name": "시험"}])
    u = make_user("t08u1")
    opened = sysadm.post(URL + "/query", json={"cond": {}, "key": {"user_seq": u.user_seq}, "from": "user"}).json()
    row = next(x for x in opened["sheets"]["ugroup"]["rows"] if x["group_cd"] == "T08F")
    head = {"user_seq": u.user_seq}
    r = save(sysadm, head=head, ugroup=[{**row, "_state": "U", "sel": True, "reason": ""}])
    assert r.status_code == 422 and (r.json()["errors"][0]["block"], r.json()["errors"][0]["field"]) == ("ugroup", "reason")
    assert save(sysadm, head=head, ugroup=[{**row, "_state": "U", "sel": True, "reason": "사용자별 탭"}]).status_code == 200
    with db() as s:
        gs = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == "T08F")).one()
        assert s.get(SyUserGroupMember, (gs.group_seq, u.user_seq)).reason == "사용자별 탭"
    assert save(sysadm, head=head, ugroup=[{**row, "_state": "U", "sel": False}]).status_code == 200
    with db() as s:
        assert s.get(SyUserGroupMember, (gs.group_seq, u.user_seq)) is None
    assert [k for k, n, _ in auth_logs(db, target_user_seq=u.user_seq) if n == "그룹구성원"] == ["추가", "삭제"]
