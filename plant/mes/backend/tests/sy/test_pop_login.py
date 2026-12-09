"""POP 로그인·PIN·자동 로그아웃·반장 확인·반장 잠금 해제 (01 7.5절 순서 1~9와 표, 9.5절 반장 확인, 8.5절)."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from mes.modules.md.models import MdWorker
from mes.modules.sy.models import (
    SyAccountChangeLog, SyEnv, SyPopLoginLog, SyPopSession, SyUserGroup, SyUserGroupMember, SyWorkerPin,
)
from mes.modules.sy.pop_services import foreman_verify, pop_on_leave

from ..conftest import POP_PIN

A = "/api/v1/pop/auth"
T = "/api/v1/pop/terminal"
WRONG = "135792"


def _login(c, emp_no, pin=POP_PIN, confirm=False):
    return c.post(f"{A}/login", json={"emp_no": emp_no, "pin": pin, "confirm_other_crew": confirm})


def _logs(db, emp_no):
    with db() as s:
        return [code_name(r.result) for r in s.scalars(select(SyPopLoginLog).where(SyPopLoginLog.input_emp_no == emp_no)
                                                       .order_by(SyPopLoginLog.log_seq))]


def _wseq(db, emp_no):
    with db() as s:
        return s.scalars(select(MdWorker.worker_seq).where(MdWorker.emp_no == emp_no)).one()


def _pin(db, emp_no) -> SyWorkerPin:
    with db() as s:
        p = s.get(SyWorkerPin, _wseq(db, emp_no))
        s.expunge(p)
        return p


def _set_env(db, key, value):
    with db() as s:
        e = s.scalars(select(SyEnv).where(SyEnv.env_key == key)).one()
        e.env_value = value


def _open_sessions(db, worker_seq=None, term_seq=None):
    with db() as s:
        q = select(SyPopSession).where(SyPopSession.ended_at.is_(None))
        if worker_seq is not None:
            q = q.where(SyPopSession.worker_seq == worker_seq)
        if term_seq is not None:
            q = q.where(SyPopSession.term_seq == term_seq)
        return list(s.scalars(q))


def _ended_kind(db, worker_seq):
    with db() as s:
        rows = list(s.scalars(select(SyPopSession).where(SyPopSession.worker_seq == worker_seq)
                              .order_by(SyPopSession.login_at, SyPopSession.pop_session_hash)))
        return [code_name(r.end_kind) if r.end_kind else None for r in rows]


# ---------------------------------------------------------------- 순서 1~9


def test_login_success_sets_session_cookie_and_logs(pop_worker, pop_terminal, db):  # 01 7.5 9
    pop_worker("TP0001")
    c = pop_terminal()
    r = _login(c, "TP0001")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["next"] == "done" and body["worker"]["emp_no"] == "TP0001" and "POP.LOGIN" in body["worker"]["funcs"]
    sc = r.headers["set-cookie"]
    assert "pop_sess=" in sc and "HttpOnly" in sc and "Path=/api/v1/pop" in sc and "samesite=strict" in sc.lower()
    assert _logs(db, "TP0001") == ["성공"]
    with db() as s:
        log = s.scalars(select(SyPopLoginLog).where(SyPopLoginLog.input_emp_no == "TP0001")).one()
        sess = s.get(SyPopSession, log.pop_session_hash)
        assert sess is not None and sess.term_seq == c.term_seq and log.term_seq == c.term_seq
    # 원문 토큰은 저장하지 않는다(6.0절): 쿠키 값과 저장된 해시가 다르다
    raw = c.cookies.get("pop_sess")
    assert raw and raw != log.pop_session_hash and len(log.pop_session_hash) == 64
    t = c.get(T).json()
    assert t["worker"]["emp_no"] == "TP0001"


def test_login_terminal_unknown_and_stopped_logged(app, pop_terminal, pop_worker, db):  # 01 7.5 1
    from fastapi.testclient import TestClient

    pop_worker("TP0002")
    r = _login(TestClient(app), "TP0002")
    assert r.status_code == 401 and r.json()["code"] == "term_unknown"
    c = pop_terminal(status="정지")
    r = _login(c, "TP0002")
    assert r.status_code == 403 and r.json()["code"] == "term_stopped" and r.json()["crew_cd"] == "WC150-A"
    assert _logs(db, "TP0002") == ["단말미등록", "단말정지"]


def test_login_unknown_worker(pop_terminal, db):  # 01 7.5 2
    r = _login(pop_terminal(), "NOPE999")
    assert r.status_code == 401 and r.json()["result"] == "없는작업자"
    assert _logs(db, "NOPE999") == ["없는작업자"]


def test_login_no_pop_auth(pop_worker, pop_terminal, db):  # 01 7.5 3, 8.5 POP 권한이 없는 작업자
    pop_worker("TP0003", groups=("VIEWER",))  # POP 그룹이 아님
    pop_worker("TP0004")
    with db() as s:  # POP 사용 끔
        s.scalars(select(MdWorker).where(MdWorker.emp_no == "TP0004")).one().pop_yn = False
    c = pop_terminal()
    for no in ("TP0003", "TP0004"):
        r = _login(c, no)
        assert r.status_code == 403 and r.json()["result"] == "POP권한없음", r.text
    assert _logs(db, "TP0003") == ["POP권한없음"]


def test_login_not_employed_and_contract(pop_worker, pop_terminal, db):  # 01 7.5 4, 8.5
    pop_worker("TP0005", work_status="휴직")
    t = clock.today()
    pop_worker("TP0006", ext=True, contract_from=t - timedelta(days=100), contract_to=t - timedelta(days=1))
    c = pop_terminal()
    assert _login(c, "TP0005").json()["result"] == "재직아님"
    r = _login(c, "TP0006")
    assert r.status_code == 403 and r.json()["result"] == "계약기간밖"


def test_login_other_plant(pop_worker, pop_terminal, db):  # 01 7.5 5
    from mes.modules.sy.models import SyDataAuth

    w = pop_worker("TP0007")
    with db() as s:  # 작업자 행 데이터 권한: P2만 읽기 → 단말의 공장(P1)이 없다
        from mes.modules.md.models import MdPlant

        p2 = s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P2")).one()
        s.add(SyDataAuth(auth_kind=code("1527", "공장"), worker_seq=w, plant_seq=p2.plant_seq, can_read=True))
    r = _login(pop_terminal(), "TP0007")
    assert r.status_code == 403 and r.json()["result"] == "다른공장"


def test_pin_fail_count_remaining_and_lock(pop_worker, pop_terminal, db, app):  # 01 7.5 6·7, 7.12 SY-PIN-LOCKED
    from mes.modules.nt.models import NtItem, NtRule

    w = pop_worker("TP0008")
    c = pop_terminal()
    msgs = []
    for _ in range(4):
        r = _login(c, "TP0008", WRONG)
        assert r.status_code == 401 and r.json()["result"] == "PIN오류"
        msgs.append(r.json()["message"])
    assert "남은 횟수 4번" in msgs[0] and "남은 횟수 1번" in msgs[3]
    assert _pin(db, "TP0008").fail_count == 4
    r = _login(c, "TP0008", WRONG)  # 5번째: 잠김
    assert r.json()["code"] == "pin_locked" and "잠겼습니다" in r.json()["message"]
    assert _pin(db, "TP0008").locked_at is not None
    r = _login(c, "TP0008")  # 맞는 PIN이어도 6번: PIN잠김
    assert r.status_code == 403 and r.json()["result"] == "PIN잠김"
    assert _logs(db, "TP0008") == ["PIN오류"] * 5 + ["PIN잠김"]
    with db() as s:  # 작업반(POP 띠)에 SY-PIN-LOCKED
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "SY-PIN-LOCKED")).one()
        items = list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)))
        assert any(i.recipient_crew_seq == c.crew_seq for i in items)
        logs = [l for l in s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == w,
                                                                      SyAccountChangeLog.target_kind == "작업자"))]
        assert any(code_name(l.work_kind) == "상태변경" for l in logs) and all(POP_PIN not in l.detail for l in logs)


def test_pin_success_resets_fail_count(pop_worker, pop_terminal, db):  # 01 7.5 7
    pop_worker("TP0009")
    c = pop_terminal()
    _login(c, "TP0009", WRONG)
    assert _login(c, "TP0009").status_code == 200
    assert _pin(db, "TP0009").fail_count == 0


def test_no_pin(pop_worker, pop_terminal):  # 01 7.5 6 (PIN이 없는 작업자, 12절)
    pop_worker("TP0010", pin="")
    r = _login(pop_terminal(), "TP0010")
    assert r.status_code == 401 and r.json()["code"] == "no_pin"


def test_other_crew_confirm(pop_worker, pop_terminal, db):  # 01 7.5 8, 5.36 확인 창
    w = pop_worker("TP0011", crew="WC151-A")
    c = pop_terminal("WC150-A")
    r = _login(c, "TP0011")
    assert r.status_code == 200 and r.json() == {"next": "confirm_other_crew",
                                                 "message": "WC150-A 단말입니다. 지원 작업으로 로그인합니까?"}
    assert not _open_sessions(db, worker_seq=w)
    r = _login(c, "TP0011", confirm=True)
    assert r.status_code == 200 and r.json()["worker"]["other_crew"] is True
    with db() as s:
        assert s.scalars(select(SyPopLoginLog).where(SyPopLoginLog.input_emp_no == "TP0011")).one().other_crew
    assert _open_sessions(db, worker_seq=w)[0].other_crew


def test_other_crew_denied_by_setting(pop_worker, pop_terminal, db):  # 01 7.5 8 (`pop.allow_other_crew` 끔)
    pop_worker("TP0012", crew="WC151-A")
    _set_env(db, "pop.allow_other_crew", "0")
    r = _login(pop_terminal("WC150-A"), "TP0012", confirm=True)
    assert r.status_code == 403 and r.json()["code"] == "other_crew_denied"


def test_shift_change_ends_previous_sessions(pop_worker, pop_terminal, pop_login, db):  # 01 7.5 9, 4.4 교대
    a = pop_worker("TP0013")
    b = pop_worker("TP0014")
    c1 = pop_login("TP0013")
    c2 = pop_login("TP0013")  # 같은 작업자가 다른 단말에 → 앞 단말 세션 교대
    assert sorted(map(str, _ended_kind(db, a))) == ["None", "교대"]
    assert not _open_sessions(db, term_seq=c1.term_seq) and _open_sessions(db, term_seq=c2.term_seq)
    r = c1.get("/api/v1/pop/notices")
    assert r.status_code == 401 and r.json()["code"] == "session_ended"
    pop_login("TP0014", client=c2)  # 이 단말의 앞 작업자 → 교대
    assert _ended_kind(db, a) == ["교대", "교대"]
    assert _open_sessions(db, term_seq=c2.term_seq)[0].worker_seq == b
    with db() as s:  # 로그인 기록의 로그아웃 칸도 채운다
        logs = list(s.scalars(select(SyPopLoginLog).where(SyPopLoginLog.worker_seq == a)))
        assert all(code_name(l.logout_kind) == "교대" for l in logs)


def test_temp_pin_forces_change(pop_worker, pop_login):  # 01 7.5 9, 5.37
    pop_worker("TP0015", pin="902714", temp=True)
    c = pop_login("TP0015", "902714")
    assert c.login["next"] == "pin_change" and c.worker["must_change_pin"] is True
    r = c.get("/api/v1/pop/notices")  # 다른 POP API는 막힌다
    assert r.status_code == 403 and r.json()["code"] == "pin_change_required"
    assert c.get(T).status_code == 200  # 머리 띠·로그아웃·PIN 변경은 열린다
    r = c.post(f"{A}/pin", json={"current_pin": "902714", "new_pin": "550913"})
    assert r.status_code == 200, r.text
    assert c.get(T).json()["worker"]["must_change_pin"] is False
    assert c.get("/api/v1/pop/notices").status_code == 200


def test_pin_change_rules_and_fail_count(pop_worker, pop_login, db):  # 01 5.37, 7.5 PIN 모양
    w = pop_worker("TP0016")
    c = pop_login("TP0016")
    for bad in ("111123", "123456", "12345", POP_PIN):  # 같은 숫자 4연속, 연속 6자리, 자리수, 최근 PIN
        r = c.post(f"{A}/pin", json={"current_pin": POP_PIN, "new_pin": bad})
        assert r.status_code == 422, bad
    assert _pin(db, "TP0016").fail_count == 0
    r = c.post(f"{A}/pin", json={"current_pin": WRONG, "new_pin": "550913"})  # 현재 PIN 오류는 실패 횟수에 센다
    assert r.status_code == 422 and r.json()["code"] == "pin_wrong" and "남은 횟수 4번" in r.json()["message"]
    assert _pin(db, "TP0016").fail_count == 1
    assert c.post(f"{A}/pin", json={"current_pin": POP_PIN, "new_pin": "550913"}).status_code == 200
    with db() as s:
        p = s.get(SyWorkerPin, w)
        assert code_name(p.pin_type) == "인증" and POP_PIN not in p.pin_history
        kinds = [code_name(l.work_kind) for l in s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == w))]
        assert "PIN변경" in kinds


def test_logout_manual_and_idle(pop_worker, pop_login, db):  # 01 7.5 자동 로그아웃, 1504
    w = pop_worker("TP0017")
    c = pop_login("TP0017")
    r = c.post(f"{A}/logout", json={"reason": "manual"})
    assert r.status_code == 200
    assert _ended_kind(db, w) == ["사용자"]
    assert c.get(T).json()["worker"] is None
    pop_login("TP0017", client=c)
    c.post(f"{A}/logout", json={"reason": "idle"})
    assert sorted(_ended_kind(db, w)) == sorted(["사용자", "자동(무입력)"])  # 같은 초에 로그인하면 순서가 갈리지 않는다


def test_idle_timeout_on_request(pop_worker, pop_login, db):  # 01 7.5 자동 로그아웃(요청 때 판정)
    w = pop_worker("TP0018")
    t0 = clock.now()
    with clock.freeze(t0):
        c = pop_login("TP0018")
    with clock.freeze(t0 + timedelta(minutes=4)):  # 4분 뒤 입력 → 무입력 시각 갱신
        assert c.get("/api/v1/pop/notices").status_code == 200
    with clock.freeze(t0 + timedelta(minutes=8)):  # 마지막 입력 뒤 4분: 아직
        assert c.get("/api/v1/pop/notices").status_code == 200
    with clock.freeze(t0 + timedelta(minutes=13, seconds=1)):  # 마지막 입력 뒤 5분
        r = c.get("/api/v1/pop/notices")
        assert r.status_code == 401 and r.json()["code"] == "session_ended" and "자동" in r.json()["message"]
    assert _ended_kind(db, w) == ["자동(무입력)"]


def test_idle_job(pop_worker, pop_login, db):  # 01 7.5, 4.8 SY.POP.IDLE(1분)
    from mes.modules.sy.job_services import run_task_now
    from mes.modules.sy.models import SyJobRun

    w = pop_worker("TP0019")
    t0 = clock.now()
    with clock.freeze(t0):
        pop_login("TP0019")
    with clock.freeze(t0 + timedelta(minutes=4)):
        run_task_now("SY.POP.IDLE")
    assert _ended_kind(db, w) == [None]
    with clock.freeze(t0 + timedelta(minutes=5)):
        run_seq = run_task_now("SY.POP.IDLE")
    assert _ended_kind(db, w) == ["자동(무입력)"]
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert code_name(run.mes_result) == "성공" and run.processed_count == 1


def test_leave_locks_pin_and_ends_sessions(pop_worker, pop_login, db):  # 01 7.8 퇴직·휴직, 7.5 표
    w = pop_worker("TP0020")
    c = pop_login("TP0020")
    with db() as s:
        out = pop_on_leave(w, session=s)
    assert out == {"sessions": 1, "pin_locked": True}
    assert _ended_kind(db, w) == ["퇴직·휴직"]
    assert _pin(db, "TP0020").locked_at is not None
    assert c.get("/api/v1/pop/notices").status_code == 401


# ---------------------------------------------------------------- 반장 확인 (9.5절)


def _confirm(c, emp_no, pin, func_cd, **kw):
    return c.post(f"{A}/foreman-confirm", json={"emp_no": emp_no, "pin": pin, "func_cd": func_cd, **kw})


def test_foreman_confirm_ok_and_verify(pop_login, pop_worker, db):  # 01 9.5 반장 확인
    pop_worker("TP0021")
    c = pop_login("TP0021")
    r = _confirm(c, "190027", POP_PIN, "POP.DOC.EXTRACT", rev_seq=7)
    body = r.json()
    assert r.status_code == 200 and body["ok"] is True and body["worker_seq"] == _wseq(db, "190027") and body["confirm_token"]
    tok = body["confirm_token"]
    w = _wseq(db, "TP0021")
    with db() as s:
        kw = {"term_seq": c.term_seq, "worker_seq": w, "session": s}
        assert foreman_verify(tok, "POP.DOC.EXTRACT", ref="7", **kw) == body["worker_seq"]
        assert foreman_verify(tok, "POP.DOC.EXTRACT", ref="8", **kw) is None  # 다른 대상
        assert foreman_verify(tok, "POP.PIN.UNLOCK", ref="7", **kw) is None  # 다른 기능
        assert foreman_verify(tok, "POP.DOC.EXTRACT", ref="7", term_seq=c.term_seq + 999, worker_seq=w, session=s) is None
        assert foreman_verify(tok, "POP.DOC.EXTRACT", ref="7", term_seq=c.term_seq, worker_seq=w + 1, session=s) is None
        assert foreman_verify(tok[:-2] + "00", "POP.DOC.EXTRACT", ref="7", **kw) is None  # 서명 틀림
    with clock.freeze(clock.now() + timedelta(minutes=11)):  # 수명 10분
        with db() as s:
            assert foreman_verify(tok, "POP.DOC.EXTRACT", ref="7", term_seq=c.term_seq, worker_seq=w, session=s) is None


def test_foreman_confirm_rejects(pop_login, pop_worker, db):  # 01 9.5: 기능 없음·작업반 밖·PIN 오류(횟수에 셈)
    pop_worker("TP0022")
    pop_worker("TP0023", crew="WC151-A", groups=("FOREMAN",))  # 기능은 있지만 다른 작업반
    c = pop_login("TP0022")
    r = _confirm(c, "X250031", POP_PIN, "POP.DOC.EXTRACT")  # 송지호: 기능 없음
    assert r.json()["ok"] is False and "기능 권한" in r.json()["reason"]
    r = _confirm(c, "TP0023", POP_PIN, "POP.DOC.EXTRACT")
    assert r.json()["ok"] is False and "작업반" in r.json()["reason"]
    r = _confirm(c, "190027", POP_PIN, "POP.DOC.EXTRACT", crew_seq=c.crew_seq + 999)
    assert r.json()["ok"] is False
    r = _confirm(c, "190027", WRONG, "POP.DOC.EXTRACT")
    assert r.json()["ok"] is False and "남은 횟수 4번" in r.json()["reason"] and not r.json()["confirm_token"]
    assert _pin(db, "190027").fail_count == 1  # 로그인과 같은 횟수
    r = _confirm(c, "NOPE", POP_PIN, "POP.DOC.EXTRACT")
    assert r.json()["ok"] is False


def test_foreman_confirm_extract_needs_login(pop_terminal):  # 01 9.5: 발췌본 확인은 보는 작업자가 있어야 한다
    r = _confirm(pop_terminal(), "190027", POP_PIN, "POP.DOC.EXTRACT")
    assert r.status_code == 401 and r.json()["code"] == "login_required"


# ---------------------------------------------------------------- 반장의 PIN 잠금 해제 (7.5절 "잠금 해제")


def _lock(db, emp_no):
    with db() as s:
        p = s.get(SyWorkerPin, _wseq(db, emp_no))
        p.fail_count, p.locked_at = 5, clock.now()


def test_foreman_unlock_own_crew(pop_login, pop_worker, db):  # 01 7.5 잠금 해제, 8.2 POP.PIN.UNLOCK 자기 작업반 명단만
    pop_worker("TP0024")  # WC150-A
    pop_worker("TP0025", crew="WC151-A")
    _lock(db, "TP0024")
    _lock(db, "TP0025")
    c = pop_login("190027")  # 박서준(WC150-A 반장)
    assert "POP.PIN.UNLOCK" in c.worker["funcs"]
    lst = c.get(f"{A}/pin-locked").json()["workers"]
    assert [x["emp_no"] for x in lst] == ["TP0024"]
    r = c.post(f"{A}/pin-unlock", json={"emp_no": "TP0025", "pin": POP_PIN})
    assert r.status_code == 403
    r = c.post(f"{A}/pin-unlock", json={"emp_no": "TP0024", "pin": WRONG})  # 반장 자신의 PIN이 틀림 → 횟수에 셈
    assert r.status_code == 422 and r.json()["code"] == "pin_wrong"
    assert _pin(db, "190027").fail_count == 1
    r = c.post(f"{A}/pin-unlock", json={"emp_no": "TP0024", "pin": POP_PIN})
    assert r.status_code == 200, r.text
    p = _pin(db, "TP0024")
    assert p.locked_at is None and p.fail_count == 0 and p.unlock_at is not None
    with db() as s:
        log = [l for l in s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == p.worker_seq))
               if code_name(l.work_kind) == "PIN잠금해제"][-1]
        assert log.actor_worker_seq == _wseq(db, "190027")
    assert c.post(f"{A}/pin-unlock", json={"emp_no": "TP0024", "pin": POP_PIN}).status_code == 409  # 잠기지 않음


def test_unlock_needs_function(pop_login, pop_worker):  # 01 8.2: POP.PIN.UNLOCK이 없으면 403
    pop_worker("TP0026")
    c = pop_login("TP0026")
    assert c.get(f"{A}/pin-locked").status_code == 403
    r = c.post(f"{A}/pin-unlock", json={"emp_no": "TP0026", "pin": POP_PIN})
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
