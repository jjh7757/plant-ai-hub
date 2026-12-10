"""01-05 작업자등록 (01 5.5절, 4.3·7.5·8.2절, 7.2절)."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from mes.modules.md.models import MdCrewMember, MdPlant, MdWorker
from mes.modules.sy import pin_services as ps
from mes.modules.sy.models import SyAccountChangeLog, SyPopLoginLog, SyWorkerPin

from .helpers import (
    err_fields, grant_plants, make_crew, make_term, make_wc, open_session, prodctl, session_row,
)

P = "/api/v1/mes/md/01-05"


def _q(c, plant, **cond):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": plant, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["worker"]["rows"]


def _row(c, plant, emp_no, **cond):
    rows = [r for r in _q(c, plant, **cond) if r["emp_no"] == emp_no]
    assert rows, emp_no
    return rows[0]


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"worker": rows}})


def _act(c, action, rows):
    return c.post(f"{P}/actions/{action}", json={"rows": rows})


def _p1(db):
    with db() as s:
        return s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P1")).one().plant_seq


def _logs(db, worker_seq, kind):
    with db() as s:
        return [l for l in s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_kind == "작업자",
                                                                    SyAccountChangeLog.target_seq == worker_seq))
                if code_name(l.work_kind) == kind]


def test_def(admin):  # 01 5.5: 버튼·조회조건·시트 열(항목명 글자 그대로)
    d = admin.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query", "save"]
    assert [a["label"] for a in d["actions"]] == ["PIN 발급", "PIN 초기화", "PIN 잠금 해제"]
    assert [j["label"] for j in d["jumps"]] == ["사용자등록", "작업반등록"]
    assert [f["label"] for f in d["cond"]] == ["공장", "부서", "작업반", "내/외부사원유형", "고용형태", "재직구분", "POP 사용만", "작업자"]
    assert d["cond"][0]["required"] is True
    sh = d["sheets"][0]
    assert sh["row_add"] is False and sh["row_delete"] is False
    labels = [f["label"] for f in sh["columns"] if not f.get("hidden")]
    assert labels[:20] == ["사번", "성명", "부서", "근무부서", "직무", "고용형태", "내/외부사원유형", "소속업체", "재직구분",
                           "계약종료일", "POP 사용", "주 작업반", "권한그룹", "PIN 상태", "PIN 발급일시", "마지막 POP 로그인",
                           "관리 화면 계정", "비고", "최종작업자", "최종작업일시"]
    ro = {f["label"]: f.get("readonly", False) for f in sh["columns"]}
    assert not ro["POP 사용"] and not ro["비고"] and ro["사번"] and ro["PIN 상태"] and ro["관리 화면 계정"]


def test_query_seed_rows(admin, db):  # 시연 자료(7.16절): 박서준 = 용접 1작업장 A반, PIN 인증, 계정 190027
    p1 = _p1(db)
    rows = _q(admin, p1)
    by = {r["emp_no"]: r for r in rows}
    assert len(rows) == 12
    park = by["190027"]
    assert park["worker_name"] == "박서준" and park["dept_nm"] == "용접팀" and park["crew_nm"] == "용접 1작업장 A반"
    assert park["pin_state"] == "인증" and park["user_id"] == "190027" and park["pop_yn"] is True and park["ext_row"] is False
    assert "현장반장" in park["group_names"] and "작업자" in park["group_names"] and park["pin_issued_at"] == "2026-12-01T09:30:00"
    assert park["job_nm"] == "용접" and park["employ_type_nm"] == "정규직" and park["work_status_nm"] == "재직"
    song = by["X250031"]
    assert song["ext_row"] is True and song["cust_nm"] == "한울산업(주)" and song["contract_to"] == "2027-02-28" and song["user_id"] is None
    assert by["170031"]["pin_state"] == "없음" and by["170031"]["pop_yn"] is False  # 생산관리 오세훈은 POP를 쓰지 않는다


def test_query_filters(admin, db):  # 01 5.5 조회조건
    p1 = _p1(db)
    ids = lambda **c: sorted(r["emp_no"] for r in _q(admin, p1, **c))  # noqa: E731
    assert ids(worker="박서") == ["190027"] and ids(worker="X2500") == ["X250031"]
    assert ids(pop_only=True) == ["160022", "180041", "190027", "210044", "X250031", "X260001"]
    assert ids(emp_kind=code("2001", "외부사원")) == ["X250031", "X260001"]
    assert ids(employ_type=code("2002", "소속외근로자")) == ["X250031", "X260001"]
    assert ids(work_status=code("2003", "퇴직")) == []
    from mes.modules.md.models import MdCrew, MdDept

    with db() as s:
        dept = s.scalars(select(MdDept).where(MdDept.dept_cd == "D720")).one().dept_seq
        crew = s.scalars(select(MdCrew).where(MdCrew.crew_cd == "WC150-A")).one().crew_seq
    assert ids(dept_seq=dept) == ["210044", "X260001"]
    assert ids(crew_seq=crew) == ["190027", "X250031"]


def test_72_query_scope(make_user, login_as, db, make_plant, make_worker):  # 01 7.2: 읽기 공장의 작업자만
    tp1, tp2 = make_plant("TP1"), make_plant("TP2")
    make_worker("TW0501", plant="TP1")
    make_worker("TW0502", plant="TP2")
    u = make_user("tq05", ["PRODCTL"], plant="TP1")
    grant_plants(db, u.worker_seq, r=[tp1])
    c = login_as("tq05")
    assert {r["emp_no"] for r in _q(c, tp1)} >= {"TW0501", "Ttq05"} and "TW0502" not in {r["emp_no"] for r in _q(c, tp1)}
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": tp2}}).status_code == 403
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": _p1(db)}}).status_code == 403


def test_save_pop_and_remark_only(make_user, login_as, db, make_plant, make_worker):  # 01 5.5: 이 화면에서 고치는 것은 POP 사용과 비고
    c, _ = prodctl(make_user, login_as, db, make_plant)
    tp1 = make_plant("TP1")
    make_worker("TW0503", plant="TP1", name="원래이름")
    r = _row(c, tp1, "TW0503")
    resp = _save(c, [{**r, "_state": "U", "pop_yn": True, "remark": "현장 투입", "worker_name": "해킹", "emp_no": "HACK",
                      "work_status": code("2003", "퇴직"), "plant_seq": 999}])
    assert resp.status_code == 200, resp.text
    r2 = _row(c, tp1, "TW0503")
    assert r2["pop_yn"] is True and r2["remark"] == "현장 투입" and r2["worker_name"] == "원래이름"
    assert r2["work_status_nm"] == "재직" and r2["updated_by_nm"] is not None
    with db() as s:
        assert s.get(MdWorker, r["worker_seq"]).plant_seq == tp1  # 공장도 요청 값을 믿지 않는다


def test_save_no_add_no_delete(make_user, login_as, db, make_plant, make_worker):  # 01 5.5: 행은 수신으로만 생긴다
    c, _ = prodctl(make_user, login_as, db, make_plant)
    tp1 = make_plant("TP1")
    make_worker("TW0504")
    r = _row(c, tp1, "TW0504")
    resp = _save(c, [{"_state": "A", "emp_no": "NEW", "worker_name": "새 작업자"}])
    assert resp.status_code == 422 and ("worker", 0, None) in err_fields(resp)
    resp = _save(c, [{**r, "_state": "D"}])
    assert resp.status_code == 422 and ("worker", 0, None) in err_fields(resp)


def test_pop_off_ends_worker_sessions(make_user, login_as, db, make_plant, make_worker):  # POP 사용을 끄면 열린 세션을 끝낸다
    c, u = prodctl(make_user, login_as, db, make_plant)
    tp1 = make_plant("TP1")
    k = make_crew(db, tp1, make_wc(db, tp1, "TWC05"), "TC-05A")
    t = make_term(db, tp1, k, "POP-TP1-951")
    w = make_worker("TW0505", plant="TP1", pop=True)
    tok = open_session(db, t, w)
    r = _row(c, tp1, "TW0505")
    assert _save(c, [{**r, "_state": "U", "remark": "비고만"}]).status_code == 200
    assert session_row(db, tok).ended_at is None
    resp = _save(c, [{**_row(c, tp1, "TW0505"), "_state": "U", "pop_yn": False}])
    assert resp.status_code == 200 and "POP 세션 1개" in resp.json()["message"]
    row = session_row(db, tok)
    assert row.ended_at is not None and code_name(row.end_kind) == "강제" and row.ended_by == u.user_seq


def test_72_save_needs_write_plant(make_user, login_as, db, make_plant, make_worker):  # 01 7.2: 쓰기 공장이 아니면 저장·PIN 처리 거절(403)
    tp1 = make_plant("TP1")
    u = make_user("tq05w", ["PRODCTL"], plant="TP1")
    grant_plants(db, u.worker_seq, r=[tp1])
    c = login_as("tq05w")
    w = make_worker("TW0506", plant="TP1", pop=True)
    r = _row(c, tp1, "TW0506")
    assert _save(c, [{**r, "_state": "U", "remark": "x"}]).status_code == 403
    assert _act(c, "pin_issue", [r]).status_code == 403
    with db() as s:
        assert s.get(SyWorkerPin, w) is None and s.get(MdWorker, w).remark is None


def test_optimistic_lock(make_user, login_as, db, make_plant, make_worker):
    c, _ = prodctl(make_user, login_as, db, make_plant)
    tp1 = make_plant("TP1")
    make_worker("TW0507")
    assert _save(c, [{**_row(c, tp1, "TW0507"), "_state": "U", "remark": "첫째"}]).status_code == 200
    stale = _row(c, tp1, "TW0507")
    with clock.freeze(clock.now() + timedelta(seconds=10)):
        assert _save(c, [{**stale, "_state": "U", "remark": "다른 사람"}]).status_code == 200
    assert _save(c, [{**stale, "_state": "U", "remark": "내 것"}]).status_code == 409


# ---------------------------------------------------------------- PIN 처리


def test_pin_issue_shows_once_and_logs(make_user, login_as, db, make_plant, make_worker):  # 01 5.5: 임시 PIN은 한 번만 보이고 PIN발급 기록
    c, u = prodctl(make_user, login_as, db, make_plant)
    tp1 = make_plant("TP1")
    w = make_worker("TW0508", plant="TP1", pop=True, name="발급대상")
    r = _row(c, tp1, "TW0508")
    assert r["pin_state"] == "없음"
    resp = _act(c, "pin_issue", [r])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    pin = body["show"][0]["value"]
    assert len(pin) == 6 and pin.isdigit() and body["show"][0]["copy"] is True and "TW0508" in body["show"][0]["label"]
    assert "result" not in body and pin not in body["message"]  # result·message에 원문을 넣지 않는다
    r2 = _row(c, tp1, "TW0508")
    assert r2["pin_state"] == "임시" and r2["pin_issued_at"] and pin not in str(r2)  # 다시 조회해도 보이지 않는다
    with db() as s:
        row = s.get(SyWorkerPin, w)
        assert ps.verify_pin(row.pin_hash, pin) and row.issued_by == u.user_seq and pin not in row.pin_hash
    logs = _logs(db, w, "PIN발급")
    assert len(logs) == 1 and pin not in logs[0].detail and logs[0].actor_user_seq == u.user_seq and logs[0].program_seq
    again = _act(c, "pin_issue", [r2])  # 이미 PIN이 있다
    assert again.status_code == 409 and "PIN 초기화" in again.json()["message"]


def test_pin_issue_requires_active_pop_worker(make_user, login_as, db, make_plant, make_worker):  # 01 5.5: 재직이 아니거나 POP 사용이 꺼진 작업자에게는 발급하지 않는다
    c, _ = prodctl(make_user, login_as, db, make_plant)
    tp1 = make_plant("TP1")
    make_worker("TW0509", plant="TP1", pop=False)
    make_worker("TW0510", plant="TP1", pop=True, work_status="퇴직")
    for emp in ("TW0509", "TW0510"):
        r = _row(c, tp1, emp)
        for act in ("pin_issue", "pin_reset"):
            resp = _act(c, act, [r])
            assert resp.status_code == 409, (emp, act, resp.text)
        assert _row(c, tp1, emp)["pin_state"] == "없음"
    assert _act(c, "pin_issue", []).status_code == 422  # 행을 고르지 않음


def test_pin_reset_and_unlock(make_user, login_as, db, make_plant, make_worker):  # 01 5.5·4.5: [PIN 초기화] 새 임시, [PIN 잠금 해제] 실패 횟수 0
    c, u = prodctl(make_user, login_as, db, make_plant)
    tp1 = make_plant("TP1")
    w = make_worker("TW0511", plant="TP1", pop=True)
    r = _row(c, tp1, "TW0511")
    assert _act(c, "pin_reset", [r]).status_code == 409  # PIN이 없으면 초기화할 수 없다
    assert _act(c, "pin_unlock", [r]).status_code == 409
    first = _act(c, "pin_issue", [r]).json()["show"][0]["value"]
    with db() as s:  # POP 로그인이 5번 틀려 잠긴 상태
        row = s.get(SyWorkerPin, w)
        row.fail_count, row.locked_at = 5, clock.now()
    assert _row(c, tp1, "TW0511")["pin_state"] == "잠김"
    resp = _act(c, "pin_unlock", [r])
    assert resp.status_code == 200 and "show" not in resp.json()
    with db() as s:
        row = s.get(SyWorkerPin, w)
        assert row.fail_count == 0 and row.locked_at is None and row.unlock_by == u.user_seq
    assert _row(c, tp1, "TW0511")["pin_state"] == "임시"
    assert len(_logs(db, w, "PIN잠금해제")) == 1
    second = _act(c, "pin_reset", [r]).json()["show"][0]["value"]
    assert second != first
    with db() as s:
        row = s.get(SyWorkerPin, w)
        assert ps.verify_pin(row.pin_hash, second) and not ps.verify_pin(row.pin_hash, first)
    assert len(_logs(db, w, "PIN발급")) == 2  # 발급 + 초기화


def test_pin_multiple_rows(make_user, login_as, db, make_plant, make_worker):
    c, _ = prodctl(make_user, login_as, db, make_plant)
    tp1 = make_plant("TP1")
    make_worker("TW0512", plant="TP1", pop=True)
    make_worker("TW0513", plant="TP1", pop=True)
    rows = [_row(c, tp1, "TW0512"), _row(c, tp1, "TW0513")]
    shown = _act(c, "pin_issue", rows).json()["show"]
    assert [s["label"].split()[0] for s in shown] == ["TW0512", "TW0513"]
    # 한 명이 안 되면 모두 취소된다(트랜잭션 하나)
    make_worker("TW0514", plant="TP1", pop=False)
    bad = _act(c, "pin_reset", [_row(c, tp1, "TW0512"), _row(c, tp1, "TW0514")])
    assert bad.status_code == 409
    with db() as s:
        row = s.get(SyWorkerPin, rows[0]["worker_seq"])
        assert ps.verify_pin(row.pin_hash, shown[0]["value"])  # 앞 사람의 초기화도 취소됐다


def test_pin_func_permission(make_user, login_as, db, make_plant, make_worker):  # 01 8.2: SY.PIN.ISSUE가 없으면 버튼이 없고 API는 403
    tp1 = make_plant("TP1")
    w = make_worker("TW0515", plant="TP1", pop=True)
    for uid, grp in (("tv05", "VIEWER"), ("tq05b", "QAMGR")):
        u = make_user(uid, [grp], plant="TP1")
        grant_plants(db, u.worker_seq, rw=[tp1])
        c = login_as(uid)
        assert [a["id"] for a in c.get(f"{P}/def").json()["def"]["actions"]] == []
        r = _row(c, tp1, "TW0515")
        for act in ("pin_issue", "pin_reset", "pin_unlock"):
            assert _act(c, act, [r]).status_code == 403, (uid, act)
    with db() as s:
        assert s.get(SyWorkerPin, w) is None


def test_foreman_only_own_crew(make_user, login_as, db, make_plant, make_worker):  # 01 8.2: FOREMAN은 자기 작업반 명단의 작업자만
    tp1 = make_plant("TP1")
    boss = make_user("tf05", ["FOREMAN"], plant="TP1")
    grant_plants(db, boss.worker_seq, rw=[tp1])
    wc = make_wc(db, tp1, "TWC05B")
    mine, other = make_crew(db, tp1, wc, "TC-05M"), make_crew(db, tp1, wc, "TC-05O")
    in_mine = make_worker("TW0516", plant="TP1", pop=True)
    in_other = make_worker("TW0517", plant="TP1", pop=True)
    nobody = make_worker("TW0518", plant="TP1", pop=True)
    with db() as s:
        from mes.modules.md.models import MdCrew

        s.get(MdCrew, mine).leader_worker_seq = boss.worker_seq
        s.add(MdCrewMember(crew_seq=mine, worker_seq=boss.worker_seq, from_date=date(2020, 1, 1), is_primary=True))
        s.add(MdCrewMember(crew_seq=mine, worker_seq=in_mine, from_date=date(2020, 1, 1), is_primary=True))
        s.add(MdCrewMember(crew_seq=other, worker_seq=in_other, from_date=date(2020, 1, 1), is_primary=True))
        # 종료된 명단 행은 자기 작업반이 아니다
        s.add(MdCrewMember(crew_seq=mine, worker_seq=nobody, from_date=date(2020, 1, 1), to_date=date(2020, 12, 31),
                           is_primary=False))
    c = login_as("tf05")
    d = c.get(f"{P}/def").json()
    assert [a["id"] for a in d["def"]["actions"]] == ["pin_issue", "pin_reset", "pin_unlock"]  # 기능권한이 있으니 보인다
    assert d["auth"]["can_rw"] is False  # 화면 권한은 읽기만이다(그래도 PIN 처리는 된다)
    assert _act(c, "pin_issue", [_row(c, tp1, "TW0516")]).status_code == 200
    for emp in ("TW0517", "TW0518"):
        resp = _act(c, "pin_issue", [_row(c, tp1, emp)])
        assert resp.status_code == 403 and "명단" in resp.json()["message"], emp
    # 한 명이라도 범위 밖이면 모두 거절
    resp = _act(c, "pin_unlock", [_row(c, tp1, "TW0516"), _row(c, tp1, "TW0517")])
    assert resp.status_code == 403
    with db() as s:
        assert s.get(SyWorkerPin, in_other) is None and s.get(SyWorkerPin, nobody) is None
    # 저장(POP 사용·비고)은 FOREMAN에게 막힌다(읽고쓰기 권한이 없다)
    assert _save(c, [{**_row(c, tp1, "TW0516"), "_state": "U", "remark": "x"}]).status_code == 403


def test_prodctl_and_admin_not_limited_to_crew(make_user, login_as, db, make_plant, make_worker, admin):  # 01 8.2: 생산관리·설치 관리자는 작업반 제한이 없다
    c, _ = prodctl(make_user, login_as, db, make_plant)
    tp1 = make_plant("TP1")
    make_worker("TW0519", plant="TP1", pop=True)
    assert _act(c, "pin_issue", [_row(c, tp1, "TW0519")]).status_code == 200
    make_worker("TW0520", plant="TP1", pop=True)
    row = _row(admin, tp1, "TW0520")
    assert _act(admin, "pin_issue", [row]).status_code == 200


def test_jumps(make_user, login_as, db, make_plant, make_worker):  # 01 5.5 Jump [사용자등록], [작업반등록]
    c, _ = prodctl(make_user, login_as, db, make_plant)
    tp1 = make_plant("TP1")
    w = make_worker("TW0521", plant="TP1")
    r = _row(c, tp1, "TW0521")
    assert c.post(f"{P}/jump/to_crew", json={"rows": [r]}).json() == {"program_id": "01-03", "cond": {"plant_seq": tp1}}
    # 01-07은 SYSADMIN만 읽으므로 생산관리에게는 정의에서 빠지고 Jump도 거절된다(권한)
    assert c.post(f"{P}/jump/to_user", json={"rows": [r]}).status_code == 403
    sysadm = make_user("tsa05", ["SYSADMIN"], plant="TP1")
    grant_plants(db, sysadm.worker_seq, r=[tp1])
    assert [j["id"] for j in login_as("tsa05").get(f"{P}/def").json()["def"]["jumps"]] == ["to_user", "to_crew"]
    assert [j["id"] for j in c.get(f"{P}/def").json()["def"]["jumps"]] == ["to_crew"]  # 권한 없는 화면으로 가는 Jump는 빠진다
    r2 = login_as("tsa05").post(f"{P}/jump/to_user", json={"rows": [r]})
    assert r2.status_code == 200 and r2.json() == {"program_id": "01-07", "cond": {"worker_seq": w}}


def test_last_pop_login_shown(make_user, login_as, db, make_plant, make_worker):  # 01 5.5 마지막 POP 로그인
    c, _ = prodctl(make_user, login_as, db, make_plant)
    tp1 = make_plant("TP1")
    w = make_worker("TW0522", plant="TP1", pop=True)
    with db() as s:
        now = clock.now()
        for at, res in ((now - timedelta(days=2), "성공"), (now - timedelta(days=1), "성공"), (now, "PIN오류")):
            s.add(SyPopLoginLog(attempt_at=at, input_emp_no="TW0522", worker_seq=w, result=code("1503", res, session=s),
                                client_ip="127.0.0.1"))
    r = _row(c, tp1, "TW0522")
    assert r["last_pop_login"] == (now - timedelta(days=1)).isoformat()  # 성공한 것 중 마지막(위에서 넣은 시각 그대로 비교 — 초가 넘어가도 흔들리지 않게)


def test_71_permissions(make_user, login_as, db, make_plant):
    tp1 = make_plant("TP1")
    make_user("tw05", ["WORKER"])
    assert login_as("tw05").post(f"{P}/query", json={"cond": {"plant_seq": tp1}}).status_code == 403
