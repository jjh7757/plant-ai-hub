"""01-07 사용자등록 (01 5.7절, 4.3·4.5절, 8.6절)."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from mes.modules.md.models import MdWorker
from mes.modules.sy.models import SyAccountChangeLog, SyUser, SyUserGroupMember

from ..conftest import PASSWORD

P = "/api/v1/mes/sy/01-07"


def _query(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["user"]["rows"]


def _row(c, user_id):
    rows = [r for r in _query(c, user_id=user_id) if r["user_id"] == user_id]
    assert rows, f"{user_id} 행이 없다"
    return rows[0]


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"user": rows}})


def _logs(db, user_seq, kind):
    with db() as s:
        return [l for l in s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == user_seq,
                                                                      SyAccountChangeLog.target_kind == "사용자"))
                if code_name(l.work_kind) == kind]


def _sysadmin(make_user, login_as, uid="tsysadm"):
    make_user(uid, ["SYSADMIN"])
    return login_as(uid)


def test_def(make_user, login_as):  # 01 5.7: 버튼·조회조건·시트 열 (항목명 글자 그대로)
    c = _sysadmin(make_user, login_as)
    r = c.get(f"{P}/def")
    assert r.status_code == 200, r.text
    d = r.json()["def"]
    assert d["buttons"] == ["query", "save", "delete_row"]
    assert [a["label"] for a in d["actions"]] == ["미등록작업자추가", "로그인정보 초기화"]
    assert [f["label"] for f in d["cond"]] == ["사용자ID", "부서", "작업자", "내/외부사원유형", "사용자상태"]
    labels = [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")]
    assert labels[:15] == ["선택", "사용자ID", "작업자", "사번", "부서", "직무", "재직구분", "이메일", "사용자상태",
                           "비밀번호유형", "사용시작일", "사용종료일", "최종로그인일시", "권한그룹", "최종작업자"]


def test_query_filters(make_user, login_as, make_worker):
    c = _sysadmin(make_user, login_as)
    make_user("tq1", ["VIEWER"])
    make_user("tq2", ["WORKER"], status="잠김")
    ids = {r["user_id"] for r in _query(c, user_id="tq")}
    assert {"tq1", "tq2"} <= ids
    only = _query(c, user_id="tq", user_status=code("1501", "잠김"))
    assert [r["user_id"] for r in only] == ["tq2"]
    r1 = _row(c, "tq1")
    assert r1["group_names"] == "조회" and r1["emp_no"] == "Ttq1" and r1["user_status_nm"] == "영구사용"
    assert r1["worker_nm"] and r1["pw_type_nm"] == "인증"


def test_add_workers_lists_workers_without_account(make_user, login_as, make_worker):  # 01 5.7 [미등록작업자추가]
    c = _sysadmin(make_user, login_as)
    w1 = make_worker("TAW1", name="가입대기1")
    w2 = make_worker("TAW2", ext=True, contract_to=clock.today() + timedelta(days=30))
    make_worker("TAW3", work_status="퇴직")  # 퇴직은 넣지 않는다
    make_user("taw4", ["VIEWER"])  # 이미 계정이 있다
    r = c.post(f"{P}/actions/add_workers", json={"params": {"emp_kind": "all"}})
    assert r.status_code == 200, r.text
    rows = {x["emp_no"]: x for x in r.json()["rows"]["user"]}
    assert "TAW1" in rows and "TAW2" in rows and "TAW3" not in rows and "Ttaw4" not in rows
    assert rows["TAW1"]["user_id"] == "TAW1" and rows["TAW1"]["_state"] == "A"  # 사번이 사용자ID 기본값
    assert rows["TAW1"]["user_status_nm"] == "영구사용" and rows["TAW2"]["user_status_nm"] == "기간사용"
    assert rows["TAW2"]["use_to"] == (clock.today() + timedelta(days=30)).isoformat()
    ext = c.post(f"{P}/actions/add_workers", json={"params": {"emp_kind": "external"}}).json()["rows"]["user"]
    assert "TAW2" in {x["emp_no"] for x in ext} and "TAW1" not in {x["emp_no"] for x in ext}
    assert w1 and w2


def test_save_creates_account_with_temp_password(make_user, login_as, make_worker, db, client):  # 01 5.7 규칙, 4.5, 7.15
    c = _sysadmin(make_user, login_as)
    w = make_worker("TNEW1", email="tnew1@example.test")
    r = _save(c, [{"_state": "A", "user_id": "tnew1", "worker_seq": w}])
    assert r.status_code == 200, r.text
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "tnew1")).one()
        assert u.worker_seq == w and code_name(u.user_status) == "영구사용" and code_name(u.pw_type) == "임시"
        assert u.can_login and not u.is_deleted and not u.is_super and u.pw_hash.startswith("$argon2")
        seq = u.user_seq
    assert len(_logs(db, seq, "생성")) == 1 and len(_logs(db, seq, "비밀번호변경")) == 1
    # 기록에는 비밀번호가 없다
    with db() as s:
        for lg in s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == seq)):
            assert "argon2" not in lg.detail and "password" not in lg.detail.lower()
    # 저장 응답의 show로 임시 비밀번호가 한 번 보인다(5.7절). 그 값으로 로그인하면 비밀번호 변경이 강제된다
    shown = r.json()["show"]
    assert len(shown) == 1 and shown[0]["copy"] is True and "tnew1" in shown[0]["label"] and len(shown[0]["value"]) >= 12
    login = client.post("/api/v1/mes/auth/login", json={"user_id": "tnew1", "password": shown[0]["value"]})
    assert login.status_code == 200, login.text
    with db() as s:
        for lg in s.scalars(select(SyAccountChangeLog)):
            assert shown[0]["value"] not in (lg.detail or "")
    assert "메일로 보내지 않았습니다" not in r.json()["message"]  # 이메일이 있으면 SY-ACCOUNT-NEW 알림이 만들어진다
    _assert_account_new_notice(db, seq, "tnew1")


def _assert_account_new_notice(db, user_seq, user_id):  # 5.7·7.12 SY-ACCOUNT-NEW: 본인에게, 임시 비밀번호 원문은 저장하지 않는다
    from mes.modules.nt.models import NtItem, NtMail, NtRule

    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "SY-ACCOUNT-NEW")).one()
        items = list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq, NtItem.recipient_user_seq == user_seq)))
        assert len(items) == 1 and user_id in items[0].message and "임시 비밀번호는" in items[0].message
        assert "(가림)" in items[0].message
        mails = list(s.scalars(select(NtMail).where(NtMail.recipient_user_seq == user_seq)))
        assert "임시 비밀번호는 (가림)" in items[0].message  # 원문은 저장 문구에 없다
        for m in mails:
            assert "임시 비밀번호는 (가림)" in m.body_html or "임시 비밀번호" not in m.body_html


def test_save_notify_failure_still_creates_account(make_user, login_as, make_worker, db, monkeypatch):  # 알림이 실패해도 저장은 된다
    from mes.modules.sy import admin_services

    def boom(*a, **k):
        raise RuntimeError("알림 엔진 오류")

    monkeypatch.setattr(admin_services, "nt_put_fn", lambda: boom)
    c = _sysadmin(make_user, login_as)
    w = make_worker("TNEW4", email="tnew4@example.test")
    r = _save(c, [{"_state": "A", "user_id": "tnew4", "worker_seq": w}])
    assert r.status_code == 200 and "메일로 보내지 않았습니다" in r.json()["message"]
    with db() as s:
        assert s.scalars(select(SyUser).where(SyUser.user_id == "tnew4")).one().worker_seq == w


def test_save_mail_sent_when_notify_engine_exists(make_user, login_as, make_worker, db, monkeypatch):  # 01 5.7 SY-ACCOUNT-NEW
    from mes.modules.sy import admin_services

    sent = []
    monkeypatch.setattr(admin_services, "nt_put_fn", lambda: lambda *a, **k: sent.append(a))
    c = _sysadmin(make_user, login_as)
    w = make_worker("TNEW2", email="tnew2@example.test")
    r = _save(c, [{"_state": "A", "user_id": "tnew2", "worker_seq": w}])
    assert r.status_code == 200 and "메일로 보내지 않았습니다" not in r.json()["message"]
    assert sent and sent[0][0] == "SY-ACCOUNT-NEW"
    w2 = make_worker("TNEW3")  # 이메일 없음 → 메일 없음
    r = _save(c, [{"_state": "A", "user_id": "tnew3", "worker_seq": w2}])
    assert "메일로 보내지 않았습니다" in r.json()["message"] and len(sent) == 1


def test_user_id_unique_and_one_account_per_worker(make_user, login_as, make_worker):  # 01 5.7 사용자ID는 유일
    c = _sysadmin(make_user, login_as)
    make_user("tdup", ["VIEWER"])
    w = make_worker("TDUP2")
    r = _save(c, [{"_state": "A", "user_id": "tdup", "worker_seq": w}])
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert (e["block"], e["row"], e["field"]) == ("user", 0, "user_id")
    r = _save(c, [{"_state": "A", "user_id": "tdup3", "worker_seq": w}, {"_state": "A", "user_id": "tdup3", "worker_seq": w}])
    fields = {(e["row"], e["field"]) for e in r.json()["errors"]}
    assert (1, "user_id") in fields and (1, "worker_seq") in fields  # 같은 요청 안의 중복도 잡는다
    existing = [x for x in _query(c, user_id="tdup") if x["user_id"] == "tdup"][0]
    r = _save(c, [{"_state": "A", "user_id": "tdup4", "worker_seq": existing["worker_seq"]}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "worker_seq"  # 작업자 하나에 계정 하나


def test_new_account_needs_active_worker_and_worker(make_user, login_as, make_worker):  # 01 5.7: 재직 작업자
    c = _sysadmin(make_user, login_as)
    w = make_worker("TRET1", work_status="퇴직")
    r = _save(c, [{"_state": "A", "user_id": "tret1", "worker_seq": w}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "worker_seq"
    r = _save(c, [{"_state": "A", "user_id": "tnoworker"}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "worker_seq"


def test_external_account_warns_and_is_period_account(make_user, login_as, make_worker, db):  # 01 5.7 경고, 4.5 기간사용
    c = _sysadmin(make_user, login_as)
    end = clock.today() + timedelta(days=60)
    w = make_worker("TEXT1", ext=True, contract_to=end)
    r = _save(c, [{"_state": "A", "user_id": "text1", "worker_seq": w}])
    assert r.status_code == 200, r.text
    assert "외부직원 계정" in r.json()["message"] and "외부직원 허용" in r.json()["message"]
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "text1")).one()
        assert code_name(u.user_status) == "기간사용" and u.use_to == end and u.use_from == clock.today()


def test_use_to_limits(make_user, login_as, make_worker):  # 01 6.2 use_to는 계약종료일을 넘지 않는다
    c = _sysadmin(make_user, login_as)
    end = clock.today() + timedelta(days=10)
    w = make_worker("TLIM1", ext=True, contract_to=end)
    r = _save(c, [{"_state": "A", "user_id": "tlim1", "worker_seq": w, "use_to": (end + timedelta(days=1)).isoformat()}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "use_to"
    w2 = make_worker("TLIM2", ext=True)  # 계약종료일도 없으면 기간사용은 종료일이 필요하다
    r = _save(c, [{"_state": "A", "user_id": "tlim2", "worker_seq": w2}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "use_to"
    w3 = make_worker("TLIM3")
    r = _save(c, [{"_state": "A", "user_id": "tlim3", "worker_seq": w3, "use_from": "2027-02-01", "use_to": "2027-01-01"}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "use_to"


def test_update_status_and_log(make_user, login_as, db):  # 01 4.5, 5.7 모든 변경은 계정 변경 기록
    c = _sysadmin(make_user, login_as)
    u = make_user("tupd", ["VIEWER"])
    row = _row(c, "tupd")
    row.update(_state="U", user_status=code("1501", "영구중지"))
    assert _save(c, [row]).status_code == 200
    with db() as s:
        assert code_name(s.get(SyUser, u.user_seq).user_status) == "영구중지"
    log = _logs(db, u.user_seq, "상태변경")
    assert len(log) == 1 and "영구중지" in log[0].detail
    row = _row(c, "tupd")  # 영구중지 → 영구사용은 직접 못 바꾼다(초기화)
    row.update(_state="U", user_status=code("1501", "영구사용"))
    r = _save(c, [row])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "user_status"
    row = _row(c, "tupd")  # 잠김·휴면은 시스템이 정한다
    row.update(_state="U", user_status=code("1501", "잠김"))
    assert _save(c, [row]).status_code == 422
    u2 = make_user("tupd2", ["VIEWER"])
    row = _row(c, "tupd2")  # 사용종료일만 바꾸면 `수정`
    row.update(_state="U", use_to=(clock.today() + timedelta(days=5)).isoformat())
    assert _save(c, [row]).status_code == 200
    assert len(_logs(db, u2.user_seq, "수정")) == 1


def test_retired_worker_cannot_be_reactivated(make_user, login_as, db):  # 01 4.5 퇴직자
    c = _sysadmin(make_user, login_as)
    u = make_user("tretu", ["VIEWER"], status="기간사용", use_to=clock.today() + timedelta(days=3))
    with db() as s:
        s.get(MdWorker, u.worker_seq).work_status = code("2003", "퇴직")
        s.get(SyUser, u.user_seq).user_status = code("1501", "기간사용")
    row = _row(c, "tretu")
    row.update(_state="U", user_status=code("1501", "영구사용"))
    r = _save(c, [row])
    assert r.status_code == 422 and "퇴직" in r.json()["errors"][0]["message"]


def test_optimistic_lock(make_user, login_as, db):  # 화면 틀 2.2: 먼저 고친 사람이 있으면 409
    c = _sysadmin(make_user, login_as)
    make_user("tlock", ["VIEWER"])
    row = _row(c, "tlock")
    row.update(_state="U", use_to=(clock.today() + timedelta(days=5)).isoformat(), updated_at="2001-01-01T00:00:00")
    assert _save(c, [row]).status_code == 409


def test_system_accounts_are_locked(make_user, login_as):  # 01 3.5 시스템 계정
    c = _sysadmin(make_user, login_as)
    row = _row(c, "SYSTEM")
    row.update(_state="U", user_status=code("1501", "영구중지"))
    assert _save(c, [row]).status_code == 422
    row = _row(c, "SYSTEM")
    assert _save(c, [{**row, "_state": "D"}]).status_code == 422


def test_mesadmin_can_be_stopped_after_setup(admin, db):  # 01 3.5: 설치 관리자는 영구중지로 바꾼다
    row = _row(admin, "mesadmin")
    row.update(_state="U", user_status=code("1501", "영구중지"))
    r = _save(admin, [row])
    assert r.status_code == 200, r.text
    with db() as s:
        assert code_name(s.scalars(select(SyUser).where(SyUser.user_id == "mesadmin")).one().user_status) == "영구중지"


def test_row_delete_is_soft_delete(make_user, login_as, db):  # 01 5.7 행삭제는 삭제 표시와 영구중지
    c = _sysadmin(make_user, login_as)
    u = make_user("tdel", ["VIEWER"])
    row = _row(c, "tdel")
    assert _save(c, [{**row, "_state": "D"}]).status_code == 200
    with db() as s:
        x = s.get(SyUser, u.user_seq)
        assert x is not None and x.is_deleted and code_name(x.user_status) == "영구중지"
    assert "tdel" not in {r["user_id"] for r in _query(c, user_id="tdel")}
    assert len(_logs(db, u.user_seq, "삭제")) == 1


def test_reset_login_info(make_user, login_as, client, db):  # 01 5.7 [로그인정보 초기화], 4.5
    c = _sysadmin(make_user, login_as)
    u = make_user("trst", ["VIEWER"], status="잠김")
    with db() as s:
        s.get(SyUser, u.user_seq).fail_count = 5
    row = _row(c, "trst")
    r = c.post(f"{P}/actions/reset", json={"rows": [row]})
    assert r.status_code == 200, r.text
    shown = r.json()["show"]
    assert shown[0]["copy"] is True and len(shown[0]["value"]) >= 12 and "result" not in r.json()
    pw = shown[0]["value"]
    with db() as s:
        x = s.get(SyUser, u.user_seq)
        assert x.fail_count == 0 and code_name(x.user_status) == "영구사용" and code_name(x.pw_type) == "임시"
    assert len(_logs(db, u.user_seq, "초기화")) == 1
    lg = _logs(db, u.user_seq, "초기화")[0]
    assert pw not in lg.detail
    login = client.post("/api/v1/mes/auth/login", json={"user_id": "trst", "password": pw})  # 임시 비밀번호로 로그인 → 변경 강제
    assert login.status_code == 200 and login.json()["next"] == "password"


def test_reset_sends_pw_reset_notice(make_user, login_as, make_worker, db):  # 01 7.12 초기화는 SY-PW-RESET으로 보낸다(NEW 아님)
    from mes.modules.nt.models import NtItem, NtRule

    c = _sysadmin(make_user, login_as)
    w = make_worker("TRST9", email="trst9@example.test")
    assert _save(c, [{"_state": "A", "user_id": "trst9", "worker_seq": w}]).status_code == 200
    r = c.post(f"{P}/actions/reset", json={"rows": [_row(c, "trst9")]})
    assert r.status_code == 200, r.text
    pw = r.json()["show"][0]["value"]  # 화면에는 한 번 보인다
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "trst9")).one()

        def got(cd):
            seq = s.scalars(select(NtRule.rule_seq).where(NtRule.rule_cd == cd)).one()
            return list(s.scalars(select(NtItem).where(NtItem.rule_seq == seq, NtItem.recipient_user_seq == u.user_seq)))

        assert len(got("SY-ACCOUNT-NEW")) == 1  # 새 계정 때 한 건
        rst = got("SY-PW-RESET")
        assert len(rst) == 1 and "초기화" in rst[0].message and pw not in rst[0].message  # 저장 본문에 원문이 없다


def test_reset_with_use_to_makes_period_account(make_user, login_as, db):  # 01 5.7: 사용종료일이 있으면 기간사용
    c = _sysadmin(make_user, login_as)
    u = make_user("trst2", ["VIEWER"], status="휴면", use_to=clock.today() + timedelta(days=20))
    r = c.post(f"{P}/actions/reset", json={"rows": [_row(c, "trst2")]})
    assert r.status_code == 200, r.text
    with db() as s:
        assert code_name(s.get(SyUser, u.user_seq).user_status) == "기간사용"


def test_reset_rejects_retired_and_system(make_user, login_as, db):  # 01 5.7 퇴직자는 초기화할 수 없다
    c = _sysadmin(make_user, login_as)
    u = make_user("trst3", ["VIEWER"], status="영구중지")
    with db() as s:
        s.get(MdWorker, u.worker_seq).work_status = code("2003", "퇴직")
    r = c.post(f"{P}/actions/reset", json={"rows": [_row(c, "trst3")]})
    assert r.status_code == 409 and "퇴직" in r.json()["message"]
    r = c.post(f"{P}/actions/reset", json={"rows": [_row(c, "SYSTEM")]})
    assert r.status_code == 409
    assert c.post(f"{P}/actions/reset", json={"rows": []}).status_code == 422


def test_cannot_stop_self_or_last_sysadmin(make_user, login_as, admin, db):  # 01 5.8 자기 자신·마지막 사람
    c = _sysadmin(make_user, login_as, "tsa1")
    row = _row(c, "tsa1")  # 자기 계정 영구중지
    r = _save(c, [{**row, "_state": "U", "user_status": code("1501", "영구중지")}])
    assert r.status_code == 422 and "자기 자신" in r.json()["errors"][0]["message"]
    assert _save(c, [{**row, "_state": "D"}]).status_code == 422
    with db() as s:  # SYSADMIN을 이 한 사람만 남긴다
        g_seq = s.scalars(select(SyUserGroupMember.group_seq).where(
            SyUserGroupMember.worker_seq == row["worker_seq"])).first()
        for m in s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.group_seq == g_seq,
                                                           SyUserGroupMember.worker_seq != row["worker_seq"])):
            s.delete(m)
    r = _save(admin, [{**_row(admin, "tsa1"), "_state": "D"}])  # 다른 사람(설치 관리자)이 지워도 마지막 사람은 못 뺀다
    assert r.status_code == 422 and "마지막" in r.json()["errors"][0]["message"]


def test_permissions_403(make_user, login_as, db):  # 01 7.1, 8.6: 권한을 주는 화면은 SYSADMIN만
    make_user("tview1", ["VIEWER"])
    c = login_as("tview1")
    assert c.get(f"{P}/def").status_code == 403
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 403
    assert _save(c, []).status_code == 403
    # 화면 권한을 예외로 줘도 SYSADMIN이 아니면 서버가 거절한다(8.6)
    from mes.modules.sy.seed.s120_groups import grant_except

    u = make_user("tview2", ["PRODCTL"])
    with db() as s:
        grant_except(s, "01-07", "RW", worker_seq=u.worker_seq)
    c2 = login_as("tview2")
    assert c2.get(f"{P}/def").status_code == 200
    assert c2.post(f"{P}/query", json={"cond": {}}).status_code == 403
    assert _save(c2, [{"_state": "A", "user_id": "tx9"}]).status_code == 403
    assert c2.post(f"{P}/actions/reset", json={"rows": [{"user_seq": 1}]}).status_code == 403


def test_read_only_sysadmin_cannot_save(make_user, login_as, db):  # 01 7.1 읽고쓰기가 없으면 쓰기 403
    from mes.modules.sy.seed.s120_groups import grant_except

    u = make_user("tsysro", ["SYSADMIN"])
    with db() as s:
        grant_except(s, "01-07", "r", worker_seq=u.worker_seq)
    c = login_as("tsysro")
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 200
    assert _save(c, [{"_state": "A", "user_id": "tx8"}]).status_code == 403
    assert c.post(f"{P}/actions/reset", json={"rows": [{"user_seq": 1}]}).status_code == 403


_ = (PASSWORD, date)


def test_sysadmin_cannot_reset_installer_admin(make_user, login_as, admin, db):  # 01 8.6: SYSADMIN이 설치 관리자(mesadmin) 비밀번호를 받아 권한을 올리지 못한다
    c = _sysadmin(make_user, login_as)
    r = c.post(f"{P}/actions/reset", json={"rows": [_row(c, "mesadmin")]})
    assert r.status_code == 403 and "설치 관리자" in r.json()["message"]
    with db() as s:
        assert s.scalars(select(SyUser).where(SyUser.user_id == "mesadmin")).one().fail_count == 0
        assert not [l for l in s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_kind == "사용자")) if code_name(l.work_kind) == "초기화"]
    assert admin.post(f"{P}/actions/reset", json={"rows": [_row(admin, "mesadmin")]}).status_code == 200  # 설치 관리자 본인은 된다
