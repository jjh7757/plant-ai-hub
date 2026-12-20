"""AI 허브 인터페이스 IF-AI-01·02·03·11·12 (AI 02 2절, 연동 계약 4.4·6절)."""

import json
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.integration import accounts
from plant_common.integration.outbox import enqueue
from plant_common.integration.signing import derive_sign_key, sign_headers
from plant_common.mail import mailer

from erp.modules.hr.models import HrEmp
from erp.modules.ifm.models import IfAccount, IfLog, IfOutbox
from erp.modules.sy.models import SyAccountChangeLog, SyDataChangeLog, SyUser

READ, EXEC = "hub-to-erp", "hubx-to-erp"


@pytest.fixture()
def hub(db, client):
    """허브 계정 둘에 키를 발급하고, 서명해서 부르는 함수를 돌려준다."""
    keys = {}
    with db() as s:
        for acc in (READ, EXEC):
            a = s.scalars(select(IfAccount).where(IfAccount.account_id == acc)).one()
            assert code_name(a.peer_system) == "허브" and code_name(a.direction) == "받음"
            keys[acc] = derive_sign_key(accounts.issue_key(a))

    def call(url: str, *, account: str = READ, body: dict | None = None, rid: str | None = None, key=None):
        raw = json.dumps(body, ensure_ascii=False).encode() if body is not None else b""
        method = "POST" if body is not None else "GET"
        h = sign_headers(account, key or keys[account], raw, method=method, url=url, request_id=rid)
        if method == "GET":
            return client.get(url, headers=h)
        return client.post(url, content=raw, headers=h)

    return call


def _action(emp_no, approval="AP-2026-001"):
    return {"approval_no": approval, "approver_emp_no": "EIT01", "requester_emp_no": emp_no, "reason": "비밀번호를 잊었습니다"}


def _lock(db, user_id, fail=5):
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).one()
        u.login_status = code("1001", "잠김")
        u.fail_count = fail


# ---------------- 계정·서명·허용 인터페이스 ----------------

def test_hub_accounts_seeded_and_peer_mapping(db):
    from erp.system import peer_of_if

    assert peer_of_if("IF-AI-01") == "허브"
    with db() as s:
        rows = {a.account_id: a.allowed_if for a in s.scalars(select(IfAccount))}
    assert rows[READ] == "IF-AI-01,IF-AI-02,IF-AI-03,IF-AI-04,IF-AI-09" and rows[EXEC] == "IF-AI-11,IF-AI-12"
    # 기존 시스템 사이 계정에는 IF-AI가 없다
    assert not any("IF-AI" in (v or "") for k, v in rows.items() if not k.startswith("hub"))


def test_signature_and_allowed_interfaces(hub, make_user):
    make_user("kim")
    assert hub("/if/v1/erp/ai/ops-summary").status_code == 200
    # 서명이 틀리면 401(같은 문구)
    r = hub("/if/v1/erp/ai/ops-summary", key=derive_sign_key("wrong-key-0000000000000000"))
    assert r.status_code == 401 and r.json()["message"] == "인증에 실패했습니다."
    # 실행 계정으로 읽기, 읽기 계정으로 실행을 부르면 403
    assert hub("/if/v1/erp/ai/ops-summary", account=EXEC).status_code == 403
    assert hub("/if/v1/erp/ai/accounts/Ekim/unlock", body=_action("Ekim")).status_code == 403
    # 같은 요청 ID는 409
    rid = str(uuid.uuid4())
    assert hub("/if/v1/erp/ai/accounts/Ekim?req_emp_no=Ekim", rid=rid).status_code == 200
    r = hub("/if/v1/erp/ai/accounts/Ekim?req_emp_no=Ekim", rid=rid)
    assert r.status_code == 409 and r.json()["code"] == "duplicate_request"


# ---------------- IF-AI-01 ----------------

def test_ops_summary_shape_and_window(hub, admin):
    r = hub("/if/v1/erp/ai/ops-summary")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["system"] == "erp" and set(d) == {"system", "as_of", "window", "sections", "field_kinds"}
    secs = d["sections"]
    assert set(secs) == {"if_queue", "if_log", "jobs", "logins", "access", "mail", "keys"}
    assert secs["access"]["not_recorded"] is True and secs["mail"]["not_recorded"] is True
    assert secs["logins"]["mfa_supported"] is True
    # admin 픽스처의 로그인(2단계 인증 거침)이 관리자 로그인으로 잡힌다
    adm = [i for i in secs["logins"]["items"] if i["kind"] == "관리자로그인"]
    assert adm and adm[0]["user_id"] == "admin" and adm[0]["mfa"] is True and adm[0]["grade"] == 2 and adm[0]["origin"] == 1
    assert d["field_kinds"]["logins"]["user_id"] == "식별자" and d["field_kinds"]["if_queue"]["last_error"] == "자유글"
    # 비밀번호 해시·세션·인증번호·키가 없다
    text = r.text
    for bad in ("argon2", "pw_hash", "session_id", "key_enc", "code_hash"):
        assert bad not in text
    # 기간: 48시간 초과·역순은 422 기간초과
    r = hub("/if/v1/erp/ai/ops-summary?since=2026-12-01T00:00:00&until=2026-12-04T00:00:00")
    assert r.status_code == 422 and r.json()["code"] == "기간초과"
    r = hub("/if/v1/erp/ai/ops-summary?since=2026-12-04T00:00:00&until=2026-12-03T00:00:00")
    assert r.status_code == 422 and r.json()["code"] == "기간초과"


def test_ops_summary_grade4_counted_and_secret_free_text_withheld(hub, db):
    with db() as s:
        for key, grade in (("CT-777", 4), ("SECRET-1", 3), ("PLAIN-1", 2)):
            row = enqueue("IF-MES-01", f"items:{key}", {"bundle": "items", "rows": []}, sec_grade=grade, session=s)
            row.state = code("1010", "실패")
            row.last_error = f"오류 본문 {key}"
    d = hub("/if/v1/erp/ai/ops-summary").json()
    q = d["sections"]["if_queue"]
    assert q["grade4_count"] == 1 and q["by_state"]["실패"] == 3
    keys = {i["if_key"]: i for i in q["items"]}
    assert "items:CT-777" not in keys and "CT-777" not in json.dumps(d, ensure_ascii=False)
    assert keys["items:SECRET-1"]["last_error"] is None and keys["items:SECRET-1"]["withheld"] is True
    assert keys["items:PLAIN-1"]["last_error"] == "오류 본문 PLAIN-1" and keys["items:PLAIN-1"]["withheld"] is False
    assert keys["items:PLAIN-1"]["origin"] is None  # 원천 표를 모르면 출처를 비운다(허브가 닫힌 쪽으로 본다)


def test_ops_summary_logins_failures_locked_and_keys(hub, db, client, make_user):
    make_user("lee")
    for _ in range(5):
        client.post("/api/v1/auth/login", json={"user_id": "lee", "password": "Wrong!pass9"})
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "gw-to-erp")).one()
        a.valid_to = clock.today() + timedelta(days=10)
    lg = hub("/if/v1/erp/ai/ops-summary").json()["sections"]
    logins = lg["logins"]
    assert logins["failed_logins"] >= 5 and logins["fail_top"][0]["user_id"] == "lee" and logins["fail_top"][0]["count"] >= 5
    assert logins["locked_accounts"] == 1 and logins["locked"][0]["user_id"] == "lee" and logins["locked"][0]["locked_at"]
    k = lg["keys"]["items"]
    assert [(i["account_id"], i["days_left"]) for i in k] == [("gw-to-erp", 10)]


# ---------------- IF-AI-02 ----------------

def test_account_status(hub, make_user, db):
    make_user("park", ext=True)
    _lock(db, "park", 5)
    r = hub("/if/v1/erp/ai/accounts/Epark?req_emp_no=Epark")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["exists"] is True and d["user_id"] == "park" and d["status"] == "잠김" and d["status_raw"] == "잠김"
    assert d["fail_count"] == 5 and d["external"] is True and d["employment"] == "재직" and d["grade"] == 2
    assert d["pw_expires_at"] and d["mfa_target"] in (True, False) and isinstance(d["groups"], list)
    assert d["field_kinds"]["user_id"] == "식별자"
    with db() as s:
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-02").order_by(IfLog.log_seq.desc())).first()
        assert log.if_key == "Epark:Epark" and log.http_status == 200
    # 요청자와 대상이 다르면 422 대상불일치
    r = hub("/if/v1/erp/ai/accounts/Epark?req_emp_no=Eother")
    assert r.status_code == 422 and r.json()["code"] == "대상불일치"
    # 사원은 있으나 사용자 계정이 없으면 exists false, 없음
    with db() as s:
        s.add(HrEmp(emp_no="ENOUSER", emp_name="계정없음", work_status=code("2003", "재직")))
    d = hub("/if/v1/erp/ai/accounts/ENOUSER?req_emp_no=ENOUSER").json()
    assert d["exists"] is False and d["status"] == "없음" and d["employee_exists"] is True and d["employment"] == "재직"


# ---------------- IF-AI-03 ----------------

def test_employees_page_and_changed_since(hub, db, make_user):
    make_user("choi")
    with db() as s:
        s.scalars(select(HrEmp).where(HrEmp.emp_no == "Echoi")).one().mobile = "010-1234-5678"
    r = hub("/if/v1/erp/ai/employees")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["page"] == 1 and d["page_size"] == 500 and d["total"] >= 1
    row = next(i for i in d["items"] if i["emp_no"] == "Echoi")
    assert set(row) >= {"emp_no", "emp_name", "dept_cd", "dept_name", "employ_type", "emp_kind", "work_status", "email",
                        "changed_at", "grade", "origin"}
    assert "010-1234-5678" not in r.text and "mobile" not in r.text
    future = (clock.now() + timedelta(days=1)).isoformat()
    assert hub(f"/if/v1/erp/ai/employees?changed_since={future}").json()["total"] == 0
    with db() as s:
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-03").order_by(IfLog.log_seq.desc())).first()
        assert "Echoi" not in (log.body or "")  # 응답 본문(개인정보)은 기록에 남지 않는다


# ---------------- IF-AI-04 ----------------

RETIRED_URL = "/if/v1/erp/ai/accounts/retired"


def test_retired_accounts_status_values_and_order(hub, make_user, db):
    make_user("a1")
    make_user("a2")
    make_user("a3")
    _lock(db, "a2", 5)
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.user_id == "a3")).one().login_status = code("1001", "영구중지")
    r = hub(RETIRED_URL, body={"emp_nos": ["Ea3", "NOPE", "Ea1", "Ea2", "Ea3"]})
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert [i["emp_no"] for i in items] == ["Ea3", "NOPE", "Ea1", "Ea2"]  # 요청 순서, 중복 제거
    by = {i["emp_no"]: i for i in items}
    assert (by["Ea1"]["exists"], by["Ea1"]["status"]) == (True, "사용")
    assert (by["Ea2"]["exists"], by["Ea2"]["status"]) == (True, "잠김")
    assert (by["Ea3"]["exists"], by["Ea3"]["status"]) == (True, "중지")
    assert by["NOPE"] == {"emp_no": "NOPE", "exists": False, "status": None, "last_login_at": None}
    assert set(by["Ea1"]) == {"emp_no", "exists", "status", "last_login_at"}  # 이름·그룹 등은 없다
    assert "emp_name" not in r.text and "groups" not in r.text


def test_retired_accounts_last_login_and_log(hub, make_user, db):
    make_user("b1")
    t = clock.now().replace(microsecond=0)
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.user_id == "b1")).one().last_login_at = t
    d = hub(RETIRED_URL, body={"emp_nos": ["Eb1"]}).json()
    assert d["items"][0]["last_login_at"] == t.isoformat()
    with db() as s:
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-04").order_by(IfLog.log_seq.desc())).first()
        assert log is not None and log.http_status == 200 and log.account_id == READ


def test_retired_accounts_limits_and_account(hub):
    assert hub(RETIRED_URL, body={"emp_nos": [f"E{i}" for i in range(200)]}).status_code == 200
    for bad in ({"emp_nos": [f"E{i}" for i in range(201)]}, {"emp_nos": []}, {"emp_nos": "Ea1"}, {"emp_nos": [None]},
                {"emp_nos": [""]}, {}):
        r = hub(RETIRED_URL, body=bad)
        assert r.status_code == 422, (bad, r.text)
    # 허용 목록에 IF-AI-04가 없는 계정(실행 계정)은 403
    assert hub(RETIRED_URL, account=EXEC, body={"emp_nos": ["Ea1"]}).status_code == 403


# ---------------- IF-AI-09 문서 목록 ----------------

DOCS_URL = "/if/v1/erp/ai/docs"
T0 = datetime(2031, 3, 10, 9, 0, 0)


def _mk_wo(s, no, seq, status="작성", created=T0):
    from sqlalchemy import update

    from erp.modules.pd.models import PdWorkorder

    s.add(PdWorkorder(wo_no=no, item_seq=1, wo_qty=3, status=code("6012", status, session=s), mes_notice_seq=seq))
    s.flush()
    s.execute(update(PdWorkorder).where(PdWorkorder.wo_no == no).values(created_at=created))  # 만든 시각은 감사 칸이 정하므로 직접 맞춘다


def _mk_result(s, no, seq, *, source="MES", recv=T0, canceled=False):
    from erp.modules.pd.models import PdWorkResult

    s.add(PdWorkResult(result_no=no, source=code("6013", source, session=s), work_date=T0.date(), wo_seq=1, item_seq=1,
                       prod_qty=99, good_qty=98, bad_qty=1, mes_seq_no=seq, mes_recv_at=recv, is_canceled=canceled))


def _window(since=T0 - timedelta(hours=1), until=T0 + timedelta(days=1)):
    return {"since": since.isoformat(), "until": until.isoformat()}


def test_docs_workorder_rows_only_those_notified_to_mes(hub, db):
    with db() as s:
        _mk_wo(s, "TWO-A", 1, "작성", T0 + timedelta(hours=2))
        _mk_wo(s, "TWO-B", 3, "완료", T0)
        _mk_wo(s, "TWO-C", 0, "작성", T0 + timedelta(hours=1))  # MES로 통지한 적 없다(순번 0)
        _mk_wo(s, "TWO-D", 2, "취소", T0 + timedelta(hours=3))
    r = hub(DOCS_URL, body={"kind": "workorder", **_window()})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["truncated"] is False
    assert d["items"] == [  # 만든 시각 오름차순, 통지하지 않은 TWO-C는 없다
        {"key": "TWO-B", "status": "완료", "seq": 3, "at": T0.isoformat()},
        {"key": "TWO-A", "status": "작성", "seq": 1, "at": (T0 + timedelta(hours=2)).isoformat()},
        {"key": "TWO-D", "status": "취소", "seq": 2, "at": (T0 + timedelta(hours=3)).isoformat()}]
    assert all(set(i) == {"key", "status", "seq", "at"} for i in d["items"])
    assert "wo_qty" not in r.text and "item_" not in r.text  # 품목·수량은 싣지 않는다


def test_docs_result_rows_only_mes_source(hub, db):
    with db() as s:
        _mk_result(s, "TWR-A", 1, recv=T0 + timedelta(hours=1))
        _mk_result(s, "TWR-B", 2, recv=T0, canceled=True)
        _mk_result(s, "TWR-C", None, source="ERP", recv=None)  # ERP에서 직접 낸 실적은 대사 대상이 아니다
    r = hub(DOCS_URL, body={"kind": "result", **_window()})
    assert r.status_code == 200, r.text
    assert r.json()["items"] == [{"key": "TWR-B", "status": "취소", "seq": 2, "at": T0.isoformat()},
                                 {"key": "TWR-A", "status": "정상", "seq": 1, "at": (T0 + timedelta(hours=1)).isoformat()}]
    assert "prod_qty" not in r.text and "98" not in r.text


def test_docs_keys_query_missing_keys_dropped_and_order(hub, db):
    with db() as s:
        _mk_wo(s, "TWO-K1", 1)
        _mk_wo(s, "TWO-K2", 2, created=T0 - timedelta(days=90))  # 키 조회는 기간과 상관없다
    d = hub(DOCS_URL, body={"kind": "workorder", "keys": ["TWO-K2", "NOPE", "TWO-K1", "TWO-K2"]}).json()
    assert [i["key"] for i in d["items"]] == ["TWO-K2", "TWO-K1"] and d["truncated"] is False  # 없는 키는 빠지고 요청 순서
    assert hub(DOCS_URL, body={"kind": "result", "keys": ["NOPE"]}).json() == {"items": [], "truncated": False}


def test_docs_window_and_key_limits_and_kind(hub):
    ok = {"kind": "workorder", **_window(T0, T0 + timedelta(days=31))}
    assert hub(DOCS_URL, body=ok).status_code == 200
    bad = [
        {"kind": "workorder", **_window(T0, T0 + timedelta(days=31, seconds=1))},  # 31일 초과
        {"kind": "workorder", **_window(T0, T0)},  # until이 since보다 늦지 않다
        {"kind": "workorder", "since": T0.isoformat()},  # until 없음
        {"kind": "workorder"},  # 기간도 키도 없다
        {"kind": "workorder", **_window(), "keys": ["A"]},  # 둘 다 왔다
        {"kind": "workorder", "keys": []},
        {"kind": "workorder", "keys": [f"K{i}" for i in range(201)]},  # 200개 초과
        {"kind": "workorder", "keys": [None]},
        {"kind": "item", **_window()},  # 그 시스템에 없는 kind
        {"kind": None, **_window()},
        {},
    ]
    for b in bad:
        r = hub(DOCS_URL, body=b)
        assert r.status_code == 422, (b, r.text)
    # 200개는 되고, 중복은 세기 전에 한 번만 센다(200 초과 판정은 받은 수 기준)
    assert hub(DOCS_URL, body={"kind": "workorder", "keys": [f"K{i}" for i in range(200)]}).status_code == 200


def test_docs_truncated_over_2000(hub, db):
    from erp.modules.pd.models import PdWorkResult
    from sqlalchemy import insert

    mes = None
    with db() as s:
        mes = code("6013", "MES", session=s)
        s.execute(insert(PdWorkResult), [dict(result_no=f"TWR-{i:05d}", source=mes, work_date=T0.date(), wo_seq=1, item_seq=1,
                                              mes_seq_no=1, mes_recv_at=T0 + timedelta(seconds=i), is_canceled=False)
                                         for i in range(2001)])
    d = hub(DOCS_URL, body={"kind": "result", **_window()}).json()
    assert len(d["items"]) == 2000 and d["truncated"] is True
    assert d["items"][0]["key"] == "TWR-00000" and d["items"][-1]["key"] == "TWR-01999"  # 오래된 것부터 2000건
    with db() as s:
        s.execute(PdWorkResult.__table__.delete().where(PdWorkResult.result_no == "TWR-02000"))
    d = hub(DOCS_URL, body={"kind": "result", **_window()}).json()
    assert len(d["items"]) == 2000 and d["truncated"] is False  # 딱 2000건이면 넘치지 않은 것


def test_docs_account_and_log(hub, db):
    # 허용 목록에 IF-AI-09가 없는 계정(실행 계정)은 403
    assert hub(DOCS_URL, account=EXEC, body={"kind": "workorder", **_window()}).status_code == 403
    assert hub(DOCS_URL, body={"kind": "workorder", **_window()}).status_code == 200
    with db() as s:
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-09", IfLog.http_status == 200)
                        .order_by(IfLog.log_seq.desc())).first()
        assert log is not None and log.account_id == READ and log.if_key.startswith("workorder:")


def test_ops_summary_biz_total_excludes_if_ai(hub, db):
    now = clock.now()
    with db() as s:
        s.add(IfLog(direction=code("1025", "받음", session=s), if_no="IF-MES-03", if_key="R-1", http_status=200, started_at=now))
        s.add(IfLog(direction=code("1025", "받음", session=s), if_no="IF-AI-04", if_key="x", http_status=200, started_at=now))
    until = (now + timedelta(minutes=5)).isoformat()
    lg = hub(f"/if/v1/erp/ai/ops-summary?until={until}").json()["sections"]["if_log"]
    assert lg["biz_total"] == 1  # 업무 연동만 센다
    assert lg["total"] == 2  # total은 그대로: IF-AI 행도 센다


# ---------------- IF-AI-11 ----------------

def test_unlock(hub, db, make_user):
    make_user("jung")
    _lock(db, "jung", 5)
    r = hub("/if/v1/erp/ai/accounts/Ejung/unlock", account=EXEC, body=_action("Ejung"))
    assert r.status_code == 200, r.text
    assert r.json() == {"result": "ok", "status_before": "잠김", "status_after": "사용",
                        "status_before_raw": "잠김", "status_after_raw": "영구사용"}
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "jung")).one()
        assert code_name(u.login_status) == "영구사용" and u.fail_count == 0
        lg = s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_user_seq == u.user_seq,
                                                        SyAccountChangeLog.work_kind == code("1006", "로그인상태변경"))
                       .order_by(SyAccountChangeLog.log_seq.desc())).first()
        detail = json.loads(lg.detail)
        assert detail["by"] == "연동:hubx-to-erp(승인 AP-2026-001)" and detail["approver_emp_no"] == "EIT01"
        ch = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_user",
                                                     SyDataChangeLog.row_key == str(u.user_seq))
                       .order_by(SyDataChangeLog.log_seq.desc())).first()
        assert ch.actor_label == "연동:hubx-to-erp"
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-11")).one()
        assert log.if_key == "AP-2026-001"
    # 다시 부르면 잠김이 아니라 409 not_locked
    r = hub("/if/v1/erp/ai/accounts/Ejung/unlock", account=EXEC, body=_action("Ejung", "AP-2026-002"))
    assert r.status_code == 409 and r.json()["code"] == "not_locked"
    # 대상불일치
    r = hub("/if/v1/erp/ai/accounts/Ejung/unlock", account=EXEC, body=_action("Eother", "AP-2026-003"))
    assert r.status_code == 422 and r.json()["code"] == "대상불일치"


def test_unlock_period_user_and_admin_refused(hub, db, make_user):
    make_user("han")
    make_user("boss", groups=["Administrator"])
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.user_id == "han")).one().use_to = clock.today() + timedelta(days=90)
    _lock(db, "han")
    _lock(db, "boss")
    r = hub("/if/v1/erp/ai/accounts/Ehan/unlock", account=EXEC, body=_action("Ehan"))
    assert r.status_code == 200 and r.json()["status_after_raw"] == "기간사용"
    r = hub("/if/v1/erp/ai/accounts/Eboss/unlock", account=EXEC, body=_action("Eboss", "AP-9"))
    assert r.status_code == 409 and r.json()["code"] == "not_allowed"
    with db() as s:
        assert code_name(s.scalars(select(SyUser).where(SyUser.user_id == "boss")).one().login_status) == "잠김"


# ---------------- IF-AI-12 ----------------

def test_password_reset_mails_temp_password_not_in_response(hub, db, make_user):
    make_user("yoon", email="yoonsj@example.com")
    _lock(db, "yoon")
    before = len(mailer().sent)
    r = hub("/if/v1/erp/ai/accounts/Eyoon/password-reset", account=EXEC, body=_action("Eyoon"))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d == {"result": "ok", "method": "임시비밀번호", "mailed_to": "yo***@example.com",
                 "status_before": "잠김", "status_after": "사용"}
    sent = mailer().sent[before:]
    assert len(sent) == 1 and sent[0].to == "yoonsj@example.com"
    pw = sent[0].body.split("임시 비밀번호: ")[1].splitlines()[0]
    assert pw and pw not in r.text
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "yoon")).one()
        assert code_name(u.login_status) == "영구사용" and code_name(u.pw_type) == "임시암호" and u.fail_count == 0
        logs = s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_user_seq == u.user_seq)).all()
        assert any(code_name(lg.work_kind) == "초기화" and "AP-2026-001" in lg.detail for lg in logs)
        assert all(pw not in (lg.detail or "") for lg in logs)
        for lg in s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-12")):
            assert pw not in (lg.body or "") and pw not in (lg.erp_detail or "")


def test_password_reset_refusals(hub, db, make_user):
    make_user("nomail")
    make_user("stop")
    make_user("root", groups=["Administrator"])
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "nomail")).one()
        u.email = None
        s.get(HrEmp, u.emp_seq).email = None
        s.scalars(select(SyUser).where(SyUser.user_id == "stop")).one().login_status = code("1001", "영구중지")
    r = hub("/if/v1/erp/ai/accounts/Enomail/password-reset", account=EXEC, body=_action("Enomail", "AP-1"))
    assert r.status_code == 422 and r.json()["code"] == "메일없음"
    r = hub("/if/v1/erp/ai/accounts/Estop/password-reset", account=EXEC, body=_action("Estop", "AP-2"))
    assert r.status_code == 409 and r.json()["code"] == "not_allowed"
    r = hub("/if/v1/erp/ai/accounts/Eroot/password-reset", account=EXEC, body=_action("Eroot", "AP-3"))
    assert r.status_code == 409 and r.json()["code"] == "not_allowed"
    r = hub("/if/v1/erp/ai/accounts/ENOBODY/password-reset", account=EXEC, body=_action("ENOBODY", "AP-4"))
    assert r.status_code == 409 and r.json()["code"] == "not_allowed"
    r = hub("/if/v1/erp/ai/accounts/Estop/password-reset", account=EXEC, body=_action("Eroot", "AP-5"))
    assert r.status_code == 422 and r.json()["code"] == "대상불일치"
