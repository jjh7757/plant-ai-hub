"""01-30 연동계정등록 (MES 01 5.30절) — 인증키 발급·재발급(겹침)·입력·폐기, 한 번만 보여 주기, 계정 변경 기록, 권한."""

from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.integration.signing import derive_sign_key, key_hash

from mes.modules.ifm.models import IfAccount, IfLog, IfOutbox
from mes.modules.sy.models import SyAccountChangeLog, SyDataChangeLog, SyEnv

P = "/api/v1/mes/if/01-30"
PING = "/mes/test-ping"

from mes.core import InboundRequest, if_endpoint  # noqa: E402


@if_endpoint("IF-MES-T3", PING)
def _ping(req: InboundRequest):
    req.result.ok()


def _seq(db, account_id: str) -> int:
    with db() as s:
        return s.scalars(select(IfAccount).where(IfAccount.account_id == account_id)).one().acct_seq


def _acct(db, account_id: str) -> IfAccount:
    with db() as s:
        return s.scalars(select(IfAccount).where(IfAccount.account_id == account_id)).one()


def _issue(admin, db, account_id="erp-to-mes", overlap=None):
    params = {} if overlap is None else {"overlap_min": overlap}
    return admin.post(f"{P}/actions/issue_key", json={"rows": [{"acct_seq": _seq(db, account_id)}], "params": params})


def _ping_status(erp_call, raw: str) -> int:
    return erp_call(PING, {"x": 1}, allow=["IF-MES-T3"], sign_key=derive_sign_key(raw)).status_code


def _all_log_text(db) -> str:
    out = []
    with db() as s:
        for m, cols in ((SyDataChangeLog, ("changes",)), (SyAccountChangeLog, ("detail",)),
                        (IfLog, ("body", "agent_detail", "mes_detail")), (IfOutbox, ("payload", "last_error"))):
            for r in s.scalars(select(m)):
                out.extend(str(getattr(r, c) or "") for c in cols)
    return "\n".join(out)


def test_def_columns_and_buttons(admin):  # 5.30 시트·버튼
    d = admin.get(f"{P}/def").json()["def"]
    assert [a["id"] for a in d["actions"]] == ["issue_key", "input_key", "revoke_key"]
    labels = [c["label"] for c in d["sheets"][0]["columns"]]
    for want in ("상대시스템", "연동방향", "계정ID", "인증키", "상대 주소", "허용 인터페이스", "유효시작일", "유효종료일",
                 "사용여부", "발급자", "발급일시", "최종사용일시"):
        assert want in labels
    names = {c["name"] for c in d["sheets"][0]["columns"]}
    assert not {"key_hash", "key_enc", "prev_key_enc"} & names


def test_seed_accounts(admin):  # 5.30 seed: 받음 erp-to-mes, 보냄 mes-to-erp. 키는 seed에 없다
    rows = admin.post(f"{P}/query", json={"cond": {}}).json()["sheets"]["sheet1"]["rows"]
    by = {r["account_id"]: r for r in rows}
    assert by["erp-to-mes"]["direction_nm"] == "받음" and by["mes-to-erp"]["direction_nm"] == "보냄"
    assert by["erp-to-mes"]["allowed_if"] == "IF-MES-01,IF-MES-02,IF-MES-08,IF-MES-09"
    assert "IF-MES-03" in by["mes-to-erp"]["allowed_if"] and by["mes-to-erp"]["base_url"]
    assert by["erp-to-mes"]["key_hint"] is None and by["mes-to-erp"]["key_hint"] is None


def test_issue_key_shown_once_and_never_leaked(admin, db, erp_call):  # 5.30 규칙: 원문은 발급 때 한 번만
    r = _issue(admin, db)
    assert r.status_code == 200, r.text
    raw = r.json()["show"][0]["value"]
    assert r.json()["result"]["key_hint"] == raw[-4:] and r.json()["show"][0]["copy"] is True
    a = _acct(db, "erp-to-mes")
    assert a.key_hash == key_hash(raw) and a.key_enc and raw.encode() not in a.key_enc
    rows = admin.post(f"{P}/query", json={"cond": {}}).text
    assert raw not in rows and a.key_hash not in rows
    assert _ping_status(erp_call, raw) == 200
    assert raw not in _all_log_text(db)
    with db() as s:
        lg = s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_kind == "연동계정")).one()
        assert code_name(lg.work_kind) == "연동키발급" and json.loads(lg.detail)["work"] == "발급"


def test_reissue_overlap_then_old_key_rejected(admin, db, erp_call):  # 5.30 재발급 겹침(기본 10분), 지나면 옛 키 안 됨
    old = _issue(admin, db).json()["show"][0]["value"]
    r = _issue(admin, db, overlap=10)
    new = r.json()["show"][0]["value"]
    assert r.json()["result"]["reissued"] is True and r.json()["result"]["overlap_min"] == 10
    assert _ping_status(erp_call, old) == 200 and _ping_status(erp_call, new) == 200
    with clock.freeze(clock.now() + timedelta(minutes=11)):
        assert _ping_status(erp_call, old) == 401
        assert _ping_status(erp_call, new) == 200


def test_reissue_overlap_zero_drops_old(admin, db, erp_call):  # 키가 새었다고 의심되면 겹침 0으로 바로 버린다
    old = _issue(admin, db).json()["show"][0]["value"]
    new = _issue(admin, db, overlap=0).json()["show"][0]["value"]
    assert _ping_status(erp_call, old) == 401 and _ping_status(erp_call, new) == 200


def test_overlap_range_422(admin, db):
    _issue(admin, db)
    r = _issue(admin, db, overlap=61)
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "params"


def test_issue_only_for_receive_and_input_only_for_send(admin, db):  # [인증키발급]은 받음, [인증키입력]은 보냄
    assert _issue(admin, db, "mes-to-erp").status_code == 409
    r = admin.post(f"{P}/actions/input_key", json={"rows": [{"acct_seq": _seq(db, "erp-to-mes")}],
                                                   "params": {"auth_key": "x" * 20}})
    assert r.status_code == 409
    key = "erp-issued-key-abcdefghijk1234"
    r = admin.post(f"{P}/actions/input_key", json={"rows": [{"acct_seq": _seq(db, "mes-to-erp")}],
                                                   "params": {"auth_key": key}})
    assert r.status_code == 200 and r.json()["result"]["changed"] is True and key not in r.text
    a = _acct(db, "mes-to-erp")
    assert a.key_hint == key[-4:] and a.key_hash == key_hash(key)
    r = admin.post(f"{P}/actions/input_key", json={"rows": [{"acct_seq": a.acct_seq}], "params": {"auth_key": key}})
    assert r.json()["result"]["changed"] is False  # 대조용 해시로 같은 키
    assert key not in _all_log_text(db)


def test_revoke_key(admin, db, erp_call):  # [키폐기] → 그 계정으로 더 연동할 수 없다, 기록 연동키폐기
    raw = _issue(admin, db).json()["show"][0]["value"]
    r = admin.post(f"{P}/actions/revoke_key", json={"rows": [{"acct_seq": _seq(db, "erp-to-mes")}]})
    assert r.status_code == 200
    a = _acct(db, "erp-to-mes")
    assert a.key_enc is None and a.key_hash is None and a.key_hint is None
    assert _ping_status(erp_call, raw) == 401
    with db() as s:
        kinds = [code_name(x.work_kind) for x in s.scalars(select(SyAccountChangeLog)
                                                            .where(SyAccountChangeLog.target_kind == "연동계정"))]
    assert "연동키폐기" in kinds
    assert admin.post(f"{P}/actions/revoke_key", json={"rows": [{"acct_seq": a.acct_seq}]}).status_code == 409


def test_save_rules(admin, db):  # 보냄은 상대 주소 필수(없으면 if.erp_base_url), 허용 인터페이스 필수, 계정 변경 기록
    with db():
        erp, send, recv = code("1518", "ERP"), code("1517", "보냄"), code("1517", "받음")
    row = {"_state": "A", "peer_system": erp, "direction": send, "account_id": "t-send", "allowed_if": "IF-MES-03"}
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [row]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "base_url"
    with db() as s:
        s.scalars(select(SyEnv).where(SyEnv.env_key == "if.erp_base_url")).one().env_value = "http://erp.local:8100"
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [row]}})
    assert r.status_code == 200, r.text
    assert _acct(db, "t-send").base_url == "http://erp.local:8100"
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [{**row, "account_id": "t-send"}]}})
    assert r.status_code == 422 and "이미" in r.json()["errors"][0]["message"]
    bad = {"_state": "A", "peer_system": erp, "direction": recv, "account_id": "t-recv", "allowed_if": "IF-GW-01"}
    assert admin.post(f"{P}/save", json={"sheets": {"sheet1": [bad]}}).status_code == 422  # 목록 밖 인터페이스
    seq = _seq(db, "t-send")
    upd = {**row, "_state": "U", "acct_seq": seq, "use_yn": False, "allowed_if": "IF-MES-03,IF-MES-04",
           "base_url": "http://erp.local:8100"}
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [upd]}})
    assert r.status_code == 200, r.text
    with db() as s:
        logs = list(s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == seq,
                                                               SyAccountChangeLog.target_kind == "연동계정")))
        assert [code_name(x.work_kind) for x in logs] == ["생성", "수정"]
        assert json.loads(logs[1].detail)["use_yn"] == [True, False]


def test_only_sysadmin(make_user, login_as):  # 8.1 01-30은 SYSADMIN만
    make_user("tifs", ["SYSADMIN"])
    make_user("tifp", ["PRODCTL"])
    assert login_as("tifs").get(f"{P}/def").status_code == 200
    assert login_as("tifp").get(f"{P}/def").status_code == 403
