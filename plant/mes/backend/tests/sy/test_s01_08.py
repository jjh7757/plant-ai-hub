"""01-08 사용자그룹등록 (01 5.8절, 3.5·8.6절)."""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.sy.models import SyAuthChangeLog, SyUserGroup, SyUserGroupMember

P = "/api/v1/mes/sy/01-08"


def _sysadmin(make_user, login_as, uid="tgadm"):
    make_user(uid, ["SYSADMIN"])
    return login_as(uid)


def _groups(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return {g["group_cd"]: g for g in r.json()["sheets"]["group"]["rows"]}


def _members(c, group_seq):
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"group_seq": group_seq}, "from": "group"})
    assert r.status_code == 200, r.text
    return r.json()


def _save(c, head=None, **sheets):
    return c.post(f"{P}/save", json={"head": head, "sheets": sheets})


def _new_group(c, cd, name="시험그룹", **kw):
    r = _save(c, group=[{"_state": "A", "group_cd": cd, "group_name": name, **kw}])
    assert r.status_code == 200, r.text
    return _groups(c)[cd]


def _alogs(db, kind, **where):
    with db() as s:
        q = select(SyAuthChangeLog).where(SyAuthChangeLog.auth_set_kind == code("1531", kind))
        for k, v in where.items():
            q = q.where(getattr(SyAuthChangeLog, k) == v)
        return list(s.scalars(q))


def test_def(make_user, login_as):  # 01 5.8: 버튼·탭·시트 열
    c = _sysadmin(make_user, login_as)
    d = c.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save", "delete_row"]
    assert [t["label"] for t in d["tabs"]] == ["그룹별", "작업자별"]
    sheets = {s["id"]: [f["label"] for f in s["columns"] if not f.get("hidden")] for s in d["sheets"]}
    assert sheets["group"][:7] == ["그룹코드", "그룹명", "외부직원 허용", "POP 그룹", "시스템", "순서", "비고"]
    assert sheets["member"] == ["작업자", "사번", "부서", "주 작업반", "내/외부사원유형", "추가일시"]
    assert d["layout"]["left"] == ["group"]


def test_query_seed_groups_and_members(make_user, login_as, db):  # 01 3.5
    c = _sysadmin(make_user, login_as)
    g = _groups(c)
    assert {"SYSADMIN", "AUDIT", "WORKER"} <= set(g)
    assert g["SYSADMIN"]["is_system"] is True and g["WORKER"]["allow_ext"] is True
    mem = _members(c, g["SYSADMIN"]["group_seq"])
    assert mem["head"] == {"group_seq": g["SYSADMIN"]["group_seq"], "worker_seq": None}
    assert "tgadm" in {m["worker_no"] and f"T{x}" for x in ["gadm"] for m in mem["sheets"]["member"]["rows"] if m["emp_no"] == "Ttgadm"} \
        or any(m["emp_no"] == "Ttgadm" for m in mem["sheets"]["member"]["rows"])


def test_group_add_update_delete_and_log(make_user, login_as, db):  # 01 5.8, 모든 변경은 권한 변경 기록
    c = _sysadmin(make_user, login_as)
    g = _new_group(c, "TG_A", "시험A", pop_group=True, remark="처음")
    assert g["pop_group"] is True and g["is_system"] is False and g["updated_by_nm"]
    assert len(_alogs(db, "그룹", group_seq=g["group_seq"])) == 1
    r = _save(c, group=[{**g, "_state": "U", "group_name": "시험A2", "remark": "바뀜"}])
    assert r.status_code == 200, r.text
    with db() as s:
        x = s.get(SyUserGroup, g["group_seq"])
        assert x.group_name == "시험A2" and x.remark == "바뀜" and x.group_cd == "TG_A"
    lg = _alogs(db, "그룹", group_seq=g["group_seq"])
    assert len(lg) == 2 and "group_name" in lg[-1].detail and lg[-1].work_kind == "수정"
    g2 = _groups(c)["TG_A"]
    assert _save(c, group=[{**g2, "_state": "D"}]).status_code == 200
    assert "TG_A" not in _groups(c) and _alogs(db, "그룹", group_seq=g["group_seq"])[-1].work_kind == "삭제"


def test_group_cd_rules(make_user, login_as):  # 그룹코드 유일, 모양
    c = _sysadmin(make_user, login_as)
    _new_group(c, "TG_B")
    r = _save(c, group=[{"_state": "A", "group_cd": "TG_B", "group_name": "또"}])
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert (e["block"], e["row"], e["field"]) == ("group", 0, "group_cd")
    r = _save(c, group=[{"_state": "A", "group_cd": "있으면 안 되는 공백", "group_name": "x"}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "group_cd"
    r = _save(c, group=[{"_state": "A", "group_cd": "TG_C"}])  # 그룹명 필수(화면 틀)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "group_name"


def test_system_group_cannot_be_deleted_or_renamed(make_user, login_as):  # 01 5.8
    c = _sysadmin(make_user, login_as)
    g = _groups(c)
    for cd in ("SYSADMIN", "AUDIT"):
        assert _save(c, group=[{**g[cd], "_state": "D"}]).status_code == 409
        assert _save(c, group=[{**g[cd], "_state": "U", "group_name": "바꿈"}]).status_code == 409
    r = _save(c, group=[{**g["SYSADMIN"], "_state": "U", "allow_ext": True}])  # 구현이 더한 것(12절)
    assert r.status_code == 409
    r = _save(c, group=[{**g["AUDIT"], "_state": "U", "remark": "비고만 바꿈"}])
    assert r.status_code == 200, r.text


def test_group_with_members_cannot_be_deleted(make_user, login_as, make_worker):  # 남은 행이 그룹을 가리킨다
    c = _sysadmin(make_user, login_as)
    g = _new_group(c, "TG_D")
    w = make_worker("TGM1")
    assert _save(c, {"group_seq": g["group_seq"], "worker_seq": None}, member=[{"_state": "A", "worker_seq": w}]).status_code == 200
    r = _save(c, group=[{**_groups(c)["TG_D"], "_state": "D"}])
    assert r.status_code == 409 and "구성원" in r.json()["message"]


def test_group_optimistic_lock(make_user, login_as):  # 화면 틀 2.2
    c = _sysadmin(make_user, login_as)
    g = _new_group(c, "TG_L")
    r = _save(c, group=[{**g, "_state": "U", "remark": "x", "updated_at": "2001-01-01T00:00:00"}])
    assert r.status_code == 409


def test_member_add_remove_and_log(make_user, login_as, make_worker, db):  # 01 5.8 권한 변경 기록(그룹구성원)
    c = _sysadmin(make_user, login_as)
    g = _new_group(c, "TG_M")
    w = make_worker("TGM2")
    head = {"group_seq": g["group_seq"], "worker_seq": None}
    r = _save(c, head, member=[{"_state": "A", "worker_seq": w}])
    assert r.status_code == 200 and r.json()["key"] == {"group_seq": g["group_seq"]}
    rows = _members(c, g["group_seq"])["sheets"]["member"]["rows"]
    assert [m["emp_no"] for m in rows] == ["TGM2"] and rows[0]["emp_kind_nm"] == "내부사원" and rows[0]["created_at"]
    lg = _alogs(db, "그룹구성원", group_seq=g["group_seq"], target_worker_seq=w)
    assert len(lg) == 1 and lg[0].work_kind == "추가"
    r = _save(c, head, member=[{"_state": "A", "worker_seq": w}])  # 이미 구성원
    assert r.status_code == 422 and r.json()["errors"][0] == {"block": "member", "row": 0, "field": "worker_seq",
                                                              "message": r.json()["errors"][0]["message"]}
    assert _save(c, head, member=[{"_state": "D", "worker_seq": w}]).status_code == 200
    assert _members(c, g["group_seq"])["sheets"]["member"]["rows"] == []
    assert [l.work_kind for l in _alogs(db, "그룹구성원", group_seq=g["group_seq"])] == ["추가", "삭제"]


def test_member_needs_group_selected(make_user, login_as, make_worker):
    c = _sysadmin(make_user, login_as)
    w = make_worker("TGM3")
    assert _save(c, None, member=[{"_state": "A", "worker_seq": w}]).status_code == 404


def test_external_worker_only_in_allow_ext_group(make_user, login_as, make_worker):  # 01 5.8
    c = _sysadmin(make_user, login_as)
    ext = make_worker("TGX1", ext=True)
    g = _groups(c)
    r = _save(c, {"group_seq": g["FOREMAN"]["group_seq"], "worker_seq": None}, member=[{"_state": "A", "worker_seq": ext}])
    assert r.status_code == 422 and "외부직원" in r.json()["errors"][0]["message"]
    r = _save(c, {"group_seq": g["WORKER"]["group_seq"], "worker_seq": None}, member=[{"_state": "A", "worker_seq": ext}])
    assert r.status_code == 200, r.text
    # 작업자별 탭도 같은 규칙
    r = _save(c, {"group_seq": None, "worker_seq": ext},
              wgroup=[{"_state": "U", "group_seq": g["FOREMAN"]["group_seq"], "sel": True}])
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "wgroup"


def test_allow_ext_cannot_be_turned_off_with_external_members(make_user, login_as, make_worker):  # 구현이 더한 것
    c = _sysadmin(make_user, login_as)
    g = _new_group(c, "TG_E", allow_ext=True)
    ext = make_worker("TGX2", ext=True)
    assert _save(c, {"group_seq": g["group_seq"], "worker_seq": None}, member=[{"_state": "A", "worker_seq": ext}]).status_code == 200
    r = _save(c, group=[{**_groups(c)["TG_E"], "_state": "U", "allow_ext": False}])
    assert r.status_code == 409 and "외부직원" in r.json()["message"]


def test_retired_worker_cannot_join(make_user, login_as, make_worker):  # 01 4.3
    c = _sysadmin(make_user, login_as)
    g = _new_group(c, "TG_R")
    w = make_worker("TGR1", work_status="퇴직")
    r = _save(c, {"group_seq": g["group_seq"], "worker_seq": None}, member=[{"_state": "A", "worker_seq": w}])
    assert r.status_code == 422 and "퇴직" in r.json()["errors"][0]["message"]


def test_worker_tab_toggle(make_user, login_as, make_worker, db):  # 01 5.8 탭 [작업자별]
    c = _sysadmin(make_user, login_as)
    w = make_worker("TGW1")
    g = _groups(c)
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"worker_seq": w}, "from": "worker"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["head"] == {"group_seq": None, "worker_seq": w}
    rows = {x["group_cd"]: x for x in body["sheets"]["wgroup"]["rows"]}
    assert rows["VIEWER"]["sel"] is False
    head = {"group_seq": None, "worker_seq": w}
    r = _save(c, head, wgroup=[{"_state": "U", "group_seq": g["VIEWER"]["group_seq"], "sel": True},
                               {"_state": "U", "group_seq": g["WORKER"]["group_seq"], "sel": True}])
    assert r.status_code == 200 and r.json()["key"] == {"worker_seq": w}
    with db() as s:
        assert s.get(SyUserGroupMember, (g["VIEWER"]["group_seq"], w)) is not None
    r = _save(c, head, wgroup=[{"_state": "U", "group_seq": g["VIEWER"]["group_seq"], "sel": False}])
    assert r.status_code == 200
    with db() as s:
        assert s.get(SyUserGroupMember, (g["VIEWER"]["group_seq"], w)) is None
    assert len(_alogs(db, "그룹구성원", target_worker_seq=w)) == 3


def test_sysadmin_audit_member_change_notifies_audit(make_user, login_as, make_worker, monkeypatch):  # 01 5.8 SY-AUTH-ADMIN
    from mes.modules.sy import admin_services

    c = _sysadmin(make_user, login_as)
    make_user("taud1", ["AUDIT"])
    sent = []
    monkeypatch.setattr(admin_services, "nt_put_fn", lambda: lambda *a, **k: sent.append(a))
    g = _groups(c)
    w = make_worker("TGN1")
    r = _save(c, {"group_seq": g["AUDIT"]["group_seq"], "worker_seq": None}, member=[{"_state": "A", "worker_seq": w}])
    assert r.status_code == 200 and "보내지 못했습니다" not in r.json()["message"]
    assert len(sent) == 1 and sent[0][0] == "SY-AUTH-ADMIN" and sent[0][3]["group_cd"] == "AUDIT" and sent[0][1]
    gg = _new_group(c, "TG_N")  # 시스템 그룹이 아니면 알리지 않는다
    assert _save(c, {"group_seq": gg["group_seq"], "worker_seq": None}, member=[{"_state": "A", "worker_seq": w}]).status_code == 200
    assert len(sent) == 1


def test_notify_creates_item_for_audit(make_user, login_as, make_worker, db):  # 실제 알림: AUDIT 구성원에게 SY-AUTH-ADMIN
    from mes.modules.nt.models import NtItem, NtRule

    c = _sysadmin(make_user, login_as)
    aud = make_user("taud2", ["AUDIT"])
    g = _groups(c)
    w = make_worker("TGN3")
    r = _save(c, {"group_seq": g["AUDIT"]["group_seq"], "worker_seq": None}, member=[{"_state": "A", "worker_seq": w}])
    assert r.status_code == 200 and "보내지 못했습니다" not in r.json()["message"]
    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "SY-AUTH-ADMIN")).one()
        items = list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)))
        assert items and all("AUDIT" in i.message and "추가" in i.message for i in items)
        assert aud.user_seq in {i.recipient_user_seq for i in items}


def test_notify_failure_is_reported(make_user, login_as, make_worker, monkeypatch):  # 알림이 실패해도 저장은 되고 메시지로 알린다
    from mes.modules.sy import admin_services

    def boom(*a, **k):
        raise RuntimeError("알림 엔진 오류")

    monkeypatch.setattr(admin_services, "nt_put_fn", lambda: boom)
    c = _sysadmin(make_user, login_as)
    make_user("taud3", ["AUDIT"])
    g = _groups(c)
    w = make_worker("TGN2")
    r = _save(c, {"group_seq": g["AUDIT"]["group_seq"], "worker_seq": None}, member=[{"_state": "A", "worker_seq": w}])
    assert r.status_code == 200 and "저장했습니다" in r.json()["message"] and "보내지 못했습니다" in r.json()["message"]


def test_cannot_remove_self_or_last_from_sysadmin(make_user, login_as, db):  # 01 5.8
    c = _sysadmin(make_user, login_as, "tgself")
    g = _groups(c)["SYSADMIN"]
    me = [m for m in _members(c, g["group_seq"])["sheets"]["member"]["rows"] if m["emp_no"] == "Ttgself"][0]
    head = {"group_seq": g["group_seq"], "worker_seq": None}
    r = _save(c, head, member=[{"_state": "D", "worker_seq": me["worker_seq"]}])
    assert r.status_code == 422 and "자기 자신" in r.json()["errors"][0]["message"]
    r = _save(c, {"group_seq": None, "worker_seq": me["worker_seq"]},
              wgroup=[{"_state": "U", "group_seq": g["group_seq"], "sel": False}])
    assert r.status_code == 422 and "자기 자신" in r.json()["errors"][0]["message"]
    with db() as s:  # 이 사람만 남기고, 다른 사람(여기서는 설치 관리자)이 빼려 해도 마지막이라 못 뺀다
        for m in s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.group_seq == g["group_seq"],
                                                           SyUserGroupMember.worker_seq != me["worker_seq"])):
            s.delete(m)


def test_last_sysadmin_member_by_other_admin(make_user, login_as, admin, db):  # 01 5.8 마지막 사람
    make_user("tglast", ["SYSADMIN"])
    g = _groups(admin)["SYSADMIN"]
    rows = _members(admin, g["group_seq"])["sheets"]["member"]["rows"]
    me = [m for m in rows if m["emp_no"] == "Ttglast"][0]
    with db() as s:
        for m in s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.group_seq == g["group_seq"],
                                                           SyUserGroupMember.worker_seq != me["worker_seq"])):
            s.delete(m)
    r = _save(admin, {"group_seq": g["group_seq"], "worker_seq": None}, member=[{"_state": "D", "worker_seq": me["worker_seq"]}])
    assert r.status_code == 422 and "마지막" in r.json()["errors"][0]["message"]


def test_permissions_403(make_user, login_as):  # 01 7.1, 8.6
    make_user("tgv", ["VIEWER"])
    c = login_as("tgv")
    assert c.get(f"{P}/def").status_code == 403
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 403
    assert _save(c, group=[]).status_code == 403
    make_user("tgp", ["PRODCTL"])  # 예외가 없는 그룹: 01-08은 SYSADMIN만 (8.1)
    assert login_as("tgp").get(f"{P}/def").status_code == 403


_ = code_name
