"""01-10 데이터권한등록 (01 5.10절, 7.2·8.3·8.6절)."""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code, code_name

from mes import core
from mes.modules.sy.models import SyAuthChangeLog, SyDataAuth, SyUserGroup
from mes.modules.sy.seed.s120_groups import add_group

P = "/api/v1/mes/sy/01-10"


def _sysadmin(make_user, login_as, uid="tdaadm"):
    make_user(uid, ["SYSADMIN"])
    return login_as(uid)


def _group(db, cd="TG10A"):
    with db() as s:
        g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == cd)).first() or add_group(s, cd, "시험10")
        return g.group_seq


def _query(c, kind="공장", **cond):
    r = c.post(f"{P}/query", json={"cond": {"auth_kind": code("1527", kind), **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _save(c, **sheets):
    return c.post(f"{P}/save", json={"head": None, "sheets": sheets})


def _plant_row(kind, seq, plant=None, rd=True, wr=False, **kw):
    return {"_state": "A", "target_kind": kind, "target_seq": seq, "plant_seq": plant, "can_read": rd, "can_write": wr, **kw}


def _grade_row(kind, seq, grade, **kw):
    return {"_state": "A", "target_kind": kind, "target_seq": seq, "max_grade": code("1511", grade), **kw}


def _logs(db, **where):
    with db() as s:
        q = select(SyAuthChangeLog).where(SyAuthChangeLog.auth_set_kind == code("1531", "데이터권한"))
        for k, v in where.items():
            q = q.where(getattr(SyAuthChangeLog, k) == v)
        return list(s.scalars(q.order_by(SyAuthChangeLog.log_seq)))


def test_def(make_user, login_as):  # 01 5.10: 조회조건·시트 열
    c = _sysadmin(make_user, login_as)
    d = c.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query", "save", "delete_row"]
    assert [f["label"] for f in d["cond"]] == ["데이터권한종류", "권한그룹", "작업자"] and d["cond"][0]["required"] is True
    cols = {s["id"]: [f["label"] for f in s["columns"] if not f.get("hidden")] for s in d["sheets"]}
    assert cols["plant_auth"][:6] == ["대상구분", "대상", "공장", "읽기", "쓰기", "비고"]
    assert cols["grade_auth"][:4] == ["대상구분", "대상", "열람 상한 등급", "비고"]
    target = [f for f in d["sheets"][0]["columns"] if f["name"] == "target_seq"][0]
    assert target["help"] == "auth_target" and target["help_ctx"] == ["target_kind"] and target["required"] is True


def test_kind_is_required(make_user, login_as):
    c = _sysadmin(make_user, login_as)
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "cond"


def test_query_seed_rows(make_user, login_as, db):  # 8.3절 seed: 공장 P1 읽기·쓰기 / 전체 읽기, 등급 통제기술
    c = _sysadmin(make_user, login_as)
    with db() as s:
        qa = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == "QAMGR")).one().group_seq
    g = _query(c, "등급", group_seq=qa)
    assert [(r["target_cd"], r["max_grade_nm"]) for r in g["grade_auth"]["rows"]] == [("QAMGR", "통제기술")]
    assert g["plant_auth"]["rows"] == []  # 조회한 종류의 시트만 채운다
    with db() as s:
        sa = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == "SYSADMIN")).one().group_seq
    p = _query(c, "공장", group_seq=sa)["plant_auth"]["rows"]
    assert p and p[0]["target_kind"] == "group" and p[0]["plant_seq"] is None and p[0]["can_read"] and not p[0]["can_write"]


def test_plant_row_add_effect_update_delete_log(make_user, login_as, make_plant, db):  # 7.2 공장 판정, 권한 변경 기록
    c = _sysadmin(make_user, login_as)
    gseq = _group(db)
    u = make_user("tdau", ["TG10A"])  # 작업자 공장 TP1
    p1, p2 = make_plant("TP1"), make_plant("TP2")
    with db():  # 행이 없으면 자기 공장 읽기만(7.2 3)
        assert core.data_scope(u.worker_seq, "공장") == {"read": [p1], "write": []}
    r = _save(c, plant_auth=[_plant_row("group", gseq, p2, rd=False, wr=True)])  # 쓰기를 켜면 읽기도 켜진다
    assert r.status_code == 200, r.text
    with db():
        assert core.data_scope(u.worker_seq, "공장") == {"read": [p2], "write": [p2]}
    rows = _query(c, "공장", group_seq=gseq)["plant_auth"]["rows"]
    assert len(rows) == 1 and rows[0]["can_read"] and rows[0]["can_write"] and rows[0]["plant_cd"] == "TP2"
    assert rows[0]["target_cd"] == "TG10A" and rows[0]["updated_by_nm"] and rows[0]["updated_at"]
    lg = _logs(db, group_seq=gseq)
    assert len(lg) == 1 and lg[0].work_kind == "추가" and "TG10A" in lg[0].detail
    # 수정
    r = _save(c, plant_auth=[{**rows[0], "_state": "U", "can_write": False}])
    assert r.status_code == 200, r.text
    with db():
        assert core.data_scope(u.worker_seq, "공장") == {"read": [p2], "write": []}
    lg = _logs(db, group_seq=gseq)
    assert lg[-1].work_kind == "수정" and '"can_write": true' in lg[-1].detail and '"can_write": false' in lg[-1].detail
    # 삭제 → 다시 자기 공장 읽기만
    rows = _query(c, "공장", group_seq=gseq)["plant_auth"]["rows"]
    assert _save(c, plant_auth=[{**rows[0], "_state": "D"}]).status_code == 200
    with db():
        assert core.data_scope(u.worker_seq, "공장")["write"] == []
    assert [l.work_kind for l in _logs(db, group_seq=gseq)] == ["추가", "수정", "삭제"]


def test_empty_plant_means_all_and_worker_row_comes_first(make_user, login_as, make_plant, db):  # 7.2 1·2
    c = _sysadmin(make_user, login_as)
    gseq = _group(db)
    u = make_user("tdaw", ["TG10A"])
    p1, p2 = make_plant("TP1"), make_plant("TP2")
    assert _save(c, plant_auth=[_plant_row("group", gseq, None, rd=True)]).status_code == 200  # 공장 비움 = 전체
    with db():
        assert {p1, p2} <= set(core.data_scope(u.worker_seq, "공장")["read"])
    r = _save(c, plant_auth=[_plant_row("worker", u.worker_seq, p2, rd=True)])  # 작업자 행이 그룹 행보다 앞선다
    assert r.status_code == 200, r.text
    with db():
        assert core.data_scope(u.worker_seq, "공장") == {"read": [p2], "write": []}
    assert len(_logs(db, target_worker_seq=u.worker_seq)) == 1
    rows = _query(c, "공장", worker_seq=u.worker_seq)["plant_auth"]["rows"]
    assert len(rows) == 1 and rows[0]["target_kind"] == "worker" and rows[0]["target_cd"] == "Ttdaw"


def test_plant_row_validation(make_user, login_as, make_plant, db):  # 필수·중복·없는 대상
    c = _sysadmin(make_user, login_as)
    gseq = _group(db)
    p1 = make_plant("TP1")
    assert _save(c, plant_auth=[_plant_row("group", gseq, p1)]).status_code == 200
    r = _save(c, plant_auth=[_plant_row("group", gseq, p1)])  # 같은 대상·같은 공장
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert (e["block"], e["row"], e["field"]) == ("plant_auth", 0, "plant_seq")
    r = _save(c, plant_auth=[_plant_row("group", None)])  # 대상은 필수(화면 틀)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "target_seq"
    r = _save(c, plant_auth=[_plant_row("group", 999999)])
    assert r.status_code == 422 and "없는" in r.json()["errors"][0]["message"]
    r = _save(c, plant_auth=[_plant_row("group", gseq, 999999)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "plant_seq"
    r = _save(c, plant_auth=[_plant_row("other", gseq, p1)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "target_kind"
    r = _save(c, plant_auth=[_plant_row("group", gseq, None), _plant_row("group", gseq, None)])  # 요청 안의 중복
    assert r.status_code == 422 and r.json()["errors"][0]["row"] == 1


def test_optimistic_lock(make_user, login_as, make_plant, db):
    c = _sysadmin(make_user, login_as)
    gseq = _group(db)
    assert _save(c, plant_auth=[_plant_row("group", gseq, make_plant("TP1"))]).status_code == 200
    row = _query(c, "공장", group_seq=gseq)["plant_auth"]["rows"][0]
    r = _save(c, plant_auth=[{**row, "_state": "U", "can_write": True, "updated_at": "2001-01-01T00:00:00"}])
    assert r.status_code == 409


def test_grade_add_effect_and_notify(make_user, login_as, db, monkeypatch):  # 5.10 통제기술 → SY-AUTH-ADMIN, 7.2 등급
    from mes.modules.sy import admin_services

    c = _sysadmin(make_user, login_as)
    make_user("tdaaud", ["AUDIT"])
    gseq = _group(db)
    u = make_user("tdag", ["TG10A"])
    sent = []
    monkeypatch.setattr(admin_services, "nt_put_fn", lambda: lambda *a, **k: sent.append(a))
    with db():
        assert code_name(core.grade_ceiling(u.worker_seq)) == "대외비"  # 행이 없으면 내부 직원 기본
    r = _save(c, grade_auth=[_grade_row("group", gseq, "통제기술")])
    assert r.status_code == 200 and "보내지 못했습니다" not in r.json()["message"], r.text
    with db():
        assert code_name(core.grade_ceiling(u.worker_seq)) == "통제기술"
    assert len(sent) == 1 and sent[0][0] == "SY-AUTH-ADMIN" and sent[0][3]["work"] == "부여"
    row = _query(c, "등급", group_seq=gseq)["grade_auth"]["rows"][0]
    assert row["max_grade_nm"] == "통제기술"
    r = _save(c, grade_auth=[{**row, "_state": "U", "max_grade": code("1511", "대외비")}])  # 빼면 다시 알린다
    assert r.status_code == 200
    assert len(sent) == 2 and sent[1][3]["work"] == "해제"
    row = _query(c, "등급", group_seq=gseq)["grade_auth"]["rows"][0]
    r = _save(c, grade_auth=[{**row, "_state": "U", "remark": "비고만"}])  # 통제기술이 아닌 변경은 알리지 않는다
    assert r.status_code == 200 and len(sent) == 2
    assert [l.work_kind for l in _logs(db, group_seq=gseq)] == ["추가", "수정", "수정"]


def test_grade_notify_failure_is_reported(make_user, login_as, db, monkeypatch):  # 알림이 실패해도 저장·기록은 된다
    from mes.modules.sy import admin_services

    def boom(*a, **k):
        raise RuntimeError("알림 엔진 오류")

    monkeypatch.setattr(admin_services, "nt_put_fn", lambda: boom)
    c = _sysadmin(make_user, login_as)
    make_user("tdaaud2", ["AUDIT"])
    gseq = _group(db)
    r = _save(c, grade_auth=[_grade_row("group", gseq, "통제기술")])
    assert r.status_code == 200 and "보내지 못했습니다" in r.json()["message"]
    row = _query(c, "등급", group_seq=gseq)["grade_auth"]["rows"][0]
    assert _save(c, grade_auth=[{**row, "_state": "D"}]).status_code == 200  # 삭제도 기록
    assert [l.work_kind for l in _logs(db, group_seq=gseq)] == ["추가", "삭제"]


def test_grade_one_row_per_target(make_user, login_as, db):
    c = _sysadmin(make_user, login_as)
    gseq = _group(db)
    assert _save(c, grade_auth=[_grade_row("group", gseq, "사내")]).status_code == 200
    r = _save(c, grade_auth=[_grade_row("group", gseq, "대외비")])
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "grade_auth"
    r = _save(c, grade_auth=[{"_state": "A", "target_kind": "group", "target_seq": gseq}])  # 상한 등급은 필수
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "max_grade"


def test_external_worker_cannot_exceed_ext_max(make_user, login_as, make_worker, db):  # 5.10 외부직원 상한
    c = _sysadmin(make_user, login_as)
    ext = make_worker("TDAX1", ext=True)
    r = _save(c, grade_auth=[_grade_row("worker", ext, "대외비")])
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert (e["block"], e["field"]) == ("grade_auth", "max_grade") and "사내" in e["message"]
    assert _save(c, grade_auth=[_grade_row("worker", ext, "사내")]).status_code == 200  # 사내까지는 된다
    r = _save(c, grade_auth=[_grade_row("worker", make_worker("TDAX2"), "통제기술")])  # 내부 직원은 된다
    assert r.status_code == 200, r.text


def test_group_with_external_member_cannot_exceed_ext_max(make_user, login_as, make_worker, db):  # 구성원에 외부직원이 있는 그룹
    c = _sysadmin(make_user, login_as)
    make_worker("TDAX3", ext=True, groups=["WORKER"])
    with db() as s:
        wk = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == "WORKER")).one().group_seq
    r = _save(c, grade_auth=[_grade_row("group", wk, "대외비")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "max_grade"


def test_system_group_rows_are_seed_only(make_user, login_as, db):  # 8.6
    c = _sysadmin(make_user, login_as)
    with db() as s:
        sa = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == "SYSADMIN")).one().group_seq
    assert _save(c, plant_auth=[_plant_row("group", sa, None, rd=True, wr=True)]).status_code == 409
    assert _save(c, grade_auth=[_grade_row("group", sa, "통제기술")]).status_code == 409
    row = _query(c, "공장", group_seq=sa)["plant_auth"]["rows"][0]
    assert _save(c, plant_auth=[{**row, "_state": "D"}]).status_code == 409
    assert _save(c, plant_auth=[{**row, "_state": "U", "can_write": True}]).status_code == 409


def test_permissions_403(make_user, login_as, db):  # 7.1, 8.6
    make_user("tdav", ["VIEWER"])
    c = login_as("tdav")
    assert c.get(f"{P}/def").status_code == 403
    assert c.post(f"{P}/query", json={"cond": {"auth_kind": code("1527", "공장")}}).status_code == 403
    assert _save(c, plant_auth=[]).status_code == 403
    from mes.modules.sy.seed.s120_groups import grant_except

    u = make_user("tdav2", ["PRODCTL"])
    with db() as s:
        grant_except(s, "01-10", "RW", worker_seq=u.worker_seq)
    c2 = login_as("tdav2")
    assert c2.post(f"{P}/query", json={"cond": {"auth_kind": code("1527", "공장")}}).status_code == 403
    assert _save(c2, plant_auth=[]).status_code == 403
    with db() as s:
        assert s.scalars(select(SyDataAuth).where(SyDataAuth.remark == "x")).first() is None
