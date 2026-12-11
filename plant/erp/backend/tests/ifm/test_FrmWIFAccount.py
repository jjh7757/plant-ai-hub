"""연동계정등록 (ERP 01 5.56절) — 인증키 저장·재발급·폐기와 계정 입력 규칙."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.integration import accounts
from plant_common.integration.signing import derive_sign_key, key_hash, sign_headers

from erp.modules.ifm.models import IfAccount, IfLog, IfOutbox
from erp.modules.sy.models import SyAccountChangeLog, SyDataChangeLog

P = "/api/v1/if/FrmWIFAccount"
EVENT_BODY = json.dumps({"appr_doc_id": "X", "doc_kind_cd": "Slip", "erp_doc_no": "none", "appr_round": 1,
                         "event_serl": 1, "event_kind": "상신"}).encode()


def _seq(db, account_id: str) -> int:
    with db() as s:
        return s.scalars(select(IfAccount).where(IfAccount.account_id == account_id)).one().acct_seq


def _issue(admin, db, account_id="gw-to-erp", overlap=None):
    params = {} if overlap is None else {"overlap_min": overlap}
    r = admin.post(f"{P}/actions/issue_key", json={"rows": [{"acct_seq": _seq(db, account_id)}], "params": params})
    return r


def _event_status(client, raw: str) -> int:
    """gw-to-erp 계정으로 IF-GW-03을 부른다. 서명이 맞으면 연동 건이 없어 404, 틀리면 401."""
    h = sign_headers("gw-to-erp", derive_sign_key(raw), EVENT_BODY, method="POST", url="/if/v1/gw/approval-events")
    return client.post("/if/v1/gw/approval-events", content=EVENT_BODY, headers=h).status_code


def _all_text(db) -> str:
    """키가 새어 나갈 수 있는 모든 기록 테이블의 내용을 한 문자열로 모은다."""
    out = []
    with db() as s:
        for m, cols in ((SyDataChangeLog, ("changes", "row_key")), (SyAccountChangeLog, ("detail",)),
                        (IfLog, ("body", "agent_detail", "erp_detail")), (IfOutbox, ("payload", "last_error"))):
            for r in s.scalars(select(m)):
                out.extend(str(getattr(r, c) or "") for c in cols)
    return "\n".join(out)


def _secrets_of(db, account_id: str) -> list[str]:
    """DB에 있는 해시와 암호문의 문자열 꼴(어디에도 나가면 안 되는 값)."""
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == account_id)).one()
        out = [a.key_hash, a.key_enc.hex(), a.key_enc.decode("latin-1")]
        if a.prev_key_enc:
            out += [a.prev_key_enc.hex(), a.prev_key_enc.decode("latin-1")]
    return [x for x in out if x]


# 5.56 화면 정의
def test_def_columns_and_buttons(admin):
    r = admin.get(f"{P}/def").json()
    d = r["def"]
    assert d["kind"] == "입력" and [a["id"] for a in d["actions"]] == ["issue_key", "input_key", "revoke_key"]
    cols = [c["name"] for c in d["sheets"][0]["columns"]]
    assert "key_hint" in cols and not {"key_hash", "key_enc", "prev_key_enc"} & set(cols)
    labels = [c["label"] for c in d["sheets"][0]["columns"]]
    for want in ("상대시스템", "연동방향", "계정ID", "인증키(끝 4자리)", "상대주소", "허용인터페이스", "유효시작일",
                 "유효종료일", "사용여부", "발급자", "발급일시", "최종사용일시"):
        assert want in labels
    assert d["change_log"]["tables"] == ["if_account"]


# 5.56 규칙: 인증키 저장 — 원문은 발급 응답에서 한 번만
def test_issue_key_shown_once_and_never_leaked(admin, db, client):
    r = _issue(admin, db)
    assert r.status_code == 200, r.text
    raw = r.json()["show"][0]["value"]
    assert len(raw) >= 32 and r.json()["result"]["key_hint"] == raw[-4:] and r.json()["result"]["reissued"] is False
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "gw-to-erp")).one()
        assert accounts.same_key(a, raw) and a.key_hash == key_hash(raw) and a.key_hint == raw[-4:]
        assert a.issued_by is not None and a.issued_at is not None
        assert raw.encode() not in a.key_enc  # 암호화한 서명 키일 뿐 원문이 아니다
    hashes = _secrets_of(db, "gw-to-erp")
    # 조회 응답: 끝 4자리만
    q = admin.post(f"{P}/query", json={"cond": {}})
    assert q.status_code == 200
    text = q.text
    row = next(x for x in q.json()["sheets"]["sheet1"]["rows"] if x["account_id"] == "gw-to-erp")
    assert row["key_hint"] == raw[-4:] and row["issued_by_nm"] == "admin"
    for secret in [raw, *hashes]:
        assert secret not in text
    assert not {"key_hash", "key_enc", "prev_key_enc"} & set(row)
    # 변경 이력 API·변경 기록·연동 기록·대기열 어디에도 원문·해시·암호문이 없다
    seq = _seq(db, "gw-to-erp")
    cl = admin.get("/api/v1/sy/change-log", params={"program_id": "FrmWIFAccount", "table": "if_account", "key": str(seq)})
    assert cl.status_code == 200 and cl.json()["rows"]
    blob = cl.text + _all_text(db)
    for secret in [raw, *hashes]:
        assert secret not in blob
    # 그 키로 실제 연동이 된다
    assert _event_status(client, raw) == 404
    # 다시 조회해도 원문은 다시 나오지 않는다
    again = admin.post(f"{P}/query", json={"cond": {}}).text
    assert raw not in again


# 5.56 규칙: 재발급 겹침 시간 (0~60분, 기본 10분)
def test_reissue_overlap_default_ten_minutes(admin, db, client):
    old = _issue(admin, db).json()["show"][0]["value"]
    r = _issue(admin, db)  # 겹침을 주지 않으면 기본 10분
    res = r.json()["result"]
    new = r.json()["show"][0]["value"]
    assert "auth_key" not in res  # 원문은 show로만(규격 2.6절)
    assert res["reissued"] is True and res["overlap_min"] == 10 and new != old
    assert _event_status(client, old) == 404 and _event_status(client, new) == 404  # 겹침 동안은 둘 다 받는다
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "gw-to-erp")).one()
        assert a.prev_valid_until == clock.now().replace(microsecond=0) + timedelta(minutes=10) or \
            abs((a.prev_valid_until - clock.now()).total_seconds() - 600) < 5
    # 겹침이 끝나면 옛 키는 더 쓰이지 않는다
    with clock.freeze(clock.now() + timedelta(minutes=11)):
        assert _event_status(client, old) == 401 and _event_status(client, new) == 404


def test_reissue_overlap_zero_drops_old_key_at_once(admin, db, client):
    old = _issue(admin, db).json()["show"][0]["value"]
    r = _issue(admin, db, overlap=0)  # 키가 새었다고 의심되면 겹침 0
    new = r.json()["show"][0]["value"]
    assert r.json()["result"]["overlap_min"] == 0 and "바로 버렸" in r.json()["message"]
    assert _event_status(client, old) == 401 and _event_status(client, new) == 404
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "gw-to-erp")).one()
        assert a.prev_key_enc is None and a.prev_valid_until is None


def test_overlap_range_0_to_60(admin, db, client):
    old = _issue(admin, db).json()["show"][0]["value"]
    for bad in (61, -1):
        r = _issue(admin, db, overlap=bad)
        assert r.status_code == 422 and r.json()["errors"][0]["field"] == "overlap_min", r.text
    assert _event_status(client, old) == 404  # 실패한 재발급은 키를 바꾸지 않았다
    r = _issue(admin, db, overlap=60)
    assert r.status_code == 200 and r.json()["result"]["overlap_min"] == 60


def test_issue_only_for_receive_accounts(admin, db):
    r = _issue(admin, db, "erp-to-gw")
    assert r.status_code == 409 and "받음" in r.json()["message"]
    r = admin.post(f"{P}/actions/issue_key", json={"rows": [], "params": {}})
    assert r.status_code == 422


# 5.56 규칙: 보냄 계정은 상대가 발급한 키를 넣는다
def test_input_key_for_send_account(admin, db):
    seq = _seq(db, "erp-to-gw")
    raw = "gw-issued-key-0123456789abcdef"
    r = admin.post(f"{P}/actions/input_key", json={"rows": [{"acct_seq": seq}], "params": {"auth_key": raw}})
    assert r.status_code == 200, r.text
    assert raw not in r.text and r.json()["result"]["key_hint"] == raw[-4:]
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-gw")).one()
        assert a.key_hint == raw[-4:] and a.key_hash == key_hash(raw)
        assert accounts.sign_key_for_send(a) == derive_sign_key(raw)  # 보낼 때 쓸 서명 키로 복호화된다
        first_hint_at = a.issued_at
    # 같은 키를 다시 넣으면 대조용 해시로 같은 키임을 알아보고 바꾸지 않는다
    r2 = admin.post(f"{P}/actions/input_key", json={"rows": [{"acct_seq": seq}], "params": {"auth_key": raw}})
    assert r2.status_code == 200 and r2.json()["result"]["changed"] is False and raw not in r2.text
    with db() as s:
        assert s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-gw")).one().issued_at == first_hint_at
    blob = admin.post(f"{P}/query", json={"cond": {}}).text + _all_text(db)
    assert raw not in blob and key_hash(raw) not in blob
    # 받음 계정에는 넣을 수 없고, 너무 짧은 키는 거절한다
    r3 = admin.post(f"{P}/actions/input_key", json={"rows": [{"acct_seq": _seq(db, "gw-to-erp")}],
                                                     "params": {"auth_key": raw}})
    assert r3.status_code == 409
    r4 = admin.post(f"{P}/actions/input_key", json={"rows": [{"acct_seq": seq}], "params": {"auth_key": "short"}})
    assert r4.status_code == 422 and "short" not in r4.text
    r5 = admin.post(f"{P}/actions/input_key", json={"rows": [{"acct_seq": seq}], "params": {}})
    assert r5.status_code == 422 and r5.json()["errors"][0]["block"] == "params"


def test_revoke_key(admin, db, client):
    raw = _issue(admin, db).json()["show"][0]["value"]
    assert _event_status(client, raw) == 404
    seq = _seq(db, "gw-to-erp")
    r = admin.post(f"{P}/actions/revoke_key", json={"rows": [{"acct_seq": seq}]})
    assert r.status_code == 200, r.text
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "gw-to-erp")).one()
        assert a.key_hash is None and a.key_enc is None and a.key_hint is None and a.prev_key_enc is None
    assert _event_status(client, raw) == 401  # 폐기한 키로는 더 연동할 수 없다
    assert admin.post(f"{P}/actions/revoke_key", json={"rows": [{"acct_seq": seq}]}).status_code == 409


# 7.8 / 5.56: 키 발급·재발급·입력·폐기는 계정 변경 기록에 남는다 (키는 넣지 않는다)
def test_key_operations_logged_in_account_change_log(admin, db):
    raw = _issue(admin, db).json()["show"][0]["value"]
    _issue(admin, db, overlap=0)
    admin.post(f"{P}/actions/input_key", json={"rows": [{"acct_seq": _seq(db, "erp-to-gw")}],
                                                "params": {"auth_key": "gw-issued-key-0123456789abcdef"}})
    admin.post(f"{P}/actions/revoke_key", json={"rows": [{"acct_seq": _seq(db, "gw-to-erp")}]})
    with db() as s:
        works = [json.loads(r.detail)["work"] for r in s.scalars(select(SyAccountChangeLog).order_by(SyAccountChangeLog.log_seq))
                 if r.detail and "work" in r.detail]
        assert works == ["인증키발급", "인증키재발급", "인증키입력", "인증키폐기"]
        for r in s.scalars(select(SyAccountChangeLog)):
            assert r.worker_user_seq is not None and raw not in (r.detail or "")


# 5.56: 시트 입력 규칙
def _new_row(**kw):
    # seed에 pms-to-erp·erp-to-pms가 있으므로 시험 계정은 다른 ID를 쓴다
    return {"_state": "A", "peer_system": None, "direction": None, "account_id": "pms-test-in",
            "allowed_if": "IF-PMS-05", "use_yn": True, **kw}


def _codes(admin):
    peer = {c["name"]: c["code"] for c in admin.get("/api/v1/sy/codes/1024").json()}
    dirs = {c["name"]: c["code"] for c in admin.get("/api/v1/sy/codes/1025").json()}
    return peer, dirs


def test_save_new_account_rules(admin, db):
    peer, dirs = _codes(admin)
    # 허용인터페이스는 multi(규격 2.6절): 목록이나 쉼표 문자열로 오고 같은 값은 한 번만 남는다
    ok = _new_row(peer_system=peer["PMS"], direction=dirs["받음"], allowed_if=["IF-PMS-05", "IF-PMS-06", "IF-PMS-05"])
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [ok]}})
    assert r.status_code == 200, r.text
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "pms-test-in")).one()
        assert a.allowed_if == "IF-PMS-05,IF-PMS-06" and a.key_hash is None and a.use_yn is True  # 정리한 값, 키는 아직 없음
    # 보냄 계정은 상대주소가 필수
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [_new_row(
        account_id="pms-test-out", peer_system=peer["PMS"], direction=dirs["보냄"])]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "base_url"
    # 계정ID 중복
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [_new_row(
        peer_system=peer["PMS"], direction=dirs["받음"])]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "account_id"
    # 상대 시스템에 맞지 않는 인터페이스
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [_new_row(
        account_id="pms-2", peer_system=peer["PMS"], direction=dirs["받음"], allowed_if="IF-MES-03")]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "allowed_if"
    # 허용인터페이스 형식, 유효기간 순서
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [_new_row(
        account_id="pms-3", peer_system=peer["PMS"], direction=dirs["받음"], allowed_if="IF-PMS-5")]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "allowed_if"  # 목록에 없는 값
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [_new_row(
        account_id="pms-4", peer_system=peer["PMS"], direction=dirs["받음"], valid_from="2026-12-10",
        valid_to="2026-12-01")]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "valid_to"
    # 필수 항목
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [_new_row(account_id="pms-5")]}})
    assert r.status_code == 422 and {e["field"] for e in r.json()["errors"]} >= {"peer_system", "direction"}


def test_save_cannot_touch_key_columns(admin, db):
    """저장 요청으로 키 칸을 밀어 넣을 수 없다. 방향·상대시스템·계정ID도 새 행에서만 정한다."""
    q = admin.post(f"{P}/query", json={"cond": {}}).json()["sheets"]["sheet1"]["rows"]
    row = next(r for r in q if r["account_id"] == "gw-to-erp")
    with db() as s:
        before = s.scalars(select(IfAccount).where(IfAccount.account_id == "gw-to-erp")).one().direction
    _, dirs = _codes(admin)
    evil = {**row, "_state": "U", "key_hash": "x" * 64, "key_enc": "AAAA", "prev_key_enc": "BBBB", "key_hint": "ZZZZ",
            "direction": dirs["보냄"], "account_id": "hacked", "use_yn": False}
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [evil]}})
    assert r.status_code == 200, r.text
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.acct_seq == row["acct_seq"])).one()
        assert a.key_hash is None and a.key_enc is None and a.key_hint is None
        assert a.account_id == "gw-to-erp" and a.direction == before and a.use_yn is False


# 5.56 규칙: 허용인터페이스에 없는 /if/v1 주소는 거절, 연동 계정은 로그인 화면으로 못 들어온다
def test_allowed_interfaces_enforced_and_no_login(admin, db, client):
    raw = _issue(admin, db).json()["show"][0]["value"]
    assert _event_status(client, raw) == 404
    rows = admin.post(f"{P}/query", json={"cond": {}}).json()["sheets"]["sheet1"]["rows"]
    row = next(r for r in rows if r["account_id"] == "gw-to-erp")
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [{**row, "_state": "U", "allowed_if": "IF-GW-02"}]}})
    assert r.status_code == 200, r.text
    h = sign_headers("gw-to-erp", derive_sign_key(raw), EVENT_BODY, method="POST", url="/if/v1/gw/approval-events")
    assert client.post("/if/v1/gw/approval-events", content=EVENT_BODY, headers=h).status_code == 403
    login = client.post("/api/v1/auth/login", json={"user_id": "gw-to-erp", "password": raw})
    assert login.status_code in (401, 403)


# 5.56: 사용 안 함이면 쓸 수 없다
def test_disabled_account_cannot_be_used(admin, db, client):
    raw = _issue(admin, db).json()["show"][0]["value"]
    rows = admin.post(f"{P}/query", json={"cond": {}}).json()["sheets"]["sheet1"]["rows"]
    row = next(r for r in rows if r["account_id"] == "gw-to-erp")
    assert admin.post(f"{P}/save", json={"sheets": {"sheet1": [{**row, "_state": "U", "use_yn": False}]}}).status_code == 200
    assert _event_status(client, raw) == 401


def test_query_condition_peer(admin):
    peer, _ = _codes(admin)
    rows = admin.post(f"{P}/query", json={"cond": {"peer_system": peer["MES"]}}).json()["sheets"]["sheet1"]["rows"]
    assert {r["account_id"] for r in rows} == {"mes-to-erp", "erp-to-mes"}
    assert {r["direction_nm"] for r in rows} == {"받음", "보냄"}


# 7.1 권한: 읽기만 있는 사람은 저장·키 버튼이 거절된다. 권한이 없는 사람은 열 수 없다
def test_permissions(admin, db, make_user, login_as):
    make_user("acct_viewer", ["회계"])  # [운영] 연동관리 R
    make_user("acct_none", ["인사"])  # 권한 없음
    seq = _seq(db, "gw-to-erp")
    v = login_as("acct_viewer")
    d = v.get(f"{P}/def")
    assert d.status_code == 200 and d.json()["def"]["actions"] == [] and not d.json()["auth"]["can_rw"]
    assert v.post(f"{P}/query", json={"cond": {}}).status_code == 200
    assert v.post(f"{P}/save", json={"sheets": {"sheet1": []}}).status_code == 403
    for a, params in (("issue_key", {}), ("revoke_key", {}), ("input_key", {"auth_key": "x" * 20})):
        assert v.post(f"{P}/actions/{a}", json={"rows": [{"acct_seq": seq}], "params": params}).status_code == 403
    n = login_as("acct_none")
    assert n.get(f"{P}/def").status_code == 403 and n.post(f"{P}/query", json={"cond": {}}).status_code == 403
    # 거절된 호출은 키를 바꾸지 않았다
    with db() as s:
        assert s.scalars(select(IfAccount).where(IfAccount.acct_seq == seq)).one().key_hash is None
    _ = pytest
