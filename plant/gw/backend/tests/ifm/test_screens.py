"""01-19 연동계정등록, 01-20 작업처리결과모니터링, 01-21 연동대기열조회, 01-22 연동내역조회 (01 5.19~5.22절, 8.1·8.2절)."""

from __future__ import annotations

import json
import re
from datetime import timedelta

from sqlalchemy import delete, select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Invalid
from plant_common.jobs import run_task_now

from gw.modules.ifm.models import IfAccount, IfKeyHistory, IfOutbox
from gw.modules.ifm.services import (
    InboundResult, SyncResult, dispatch_due, hold_inbound, if_dispatch_soon, if_enqueue, if_endpoint, if_result_listener,
)
from gw.modules.sy.models import SyDataChangeLog, SyFunc, SyGroupFuncAuth, SyProgram

from tests.ifhelp import ERP_KEY, peer_erp, signed_get, signed_post

A = "/api/v1/gw/if/01-19"
J = "/api/v1/gw/if/01-20"
Q = "/api/v1/gw/if/01-21"
L = "/api/v1/gw/if/01-22"


@if_endpoint("IF-GW-04", "/gw/test/screen-ok")
def _ok(req):
    if req.payload.get("warn"):
        return InboundResult(processed=1, warnings=["부서 D310 미수신"])
    if req.payload.get("hold"):
        return hold_inbound("시험 보류", rows=2)
    if req.payload.get("fail"):
        raise Invalid("형식이 틀립니다.")
    return InboundResult(processed=1)


@if_endpoint("IF-GW-05", "/gw/test/screen-sync", method="GET", sync=True)
def _sync(req):
    return SyncResult({"ok": True}, if_key="S1")


def _sysadm(make_user, login_as, uid="sysadm"):
    make_user(uid, ["SYSADMIN"])
    return login_as(uid)


def _rows(c, path, cond=None, sheet="sheet1"):
    cond = dict(cond or {})
    day = clock.today().isoformat()  # 일자 조건은 필수다(화면 틀이 기본값 today를 채운다)
    if path == J:
        cond.setdefault("run_date_from", day), cond.setdefault("run_date_to", day)
    if path == L:
        cond.setdefault("log_date_from", day), cond.setdefault("log_date_to", day)
    r = c.post(path + "/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"][sheet]["rows"], r.json().get("head")


def _acct_row(c, account_id="erp-to-gw"):
    rows, _ = _rows(c, A)
    return next(r for r in rows if r["account_id"] == account_id)


def _code(c, mfa_code, to):
    assert c.post(A + "/actions/send_code", json={}).status_code == 200
    return mfa_code(to)


def _act(c, mfa_code, name, row, to="sysadm@example.local", **params):
    return c.post(f"{A}/actions/{name}", json={"rows": [row], "params": {"reason": "시험", "mfa_code": _code(c, mfa_code, to),
                                                                      **params}})


# ================================================================ 01-19


def test_19_def_and_permissions(make_user, login_as):  # 8.1 SY-IF: SYSADMIN RW, AUDIT R. [인증키발급]… 은 IF.KEY.MANAGE
    c = _sysadm(make_user, login_as)
    d = c.get(A + "/def").json()
    assert d["def"]["name"] == "연동계정등록" and d["def"]["buttons"] == ["query", "save"]
    assert [a["id"] for a in d["def"]["actions"]] == ["send_code", "issue_key", "reissue_key", "input_key", "revoke_key"]
    assert [t["label"] for t in d["def"]["tabs"]] == ["연동 계정", "키 이력"]
    names = [f["name"] for f in d["def"]["sheets"][0]["columns"]]
    assert "key_hash" not in names and "sig_key_enc" not in names and "key_hint" in names
    make_user("auditor", ["AUDIT"])
    a = login_as("auditor")
    ad = a.get(A + "/def").json()
    assert ad["auth"]["can_read"] and not ad["auth"]["can_rw"] and ad["def"]["actions"] == [] and ad["def"]["buttons"] == ["query"]
    assert a.post(A + "/save", json={"sheets": {"sheet1": []}}).status_code == 403
    make_user("apprmgr", ["APPRADMIN"])
    assert login_as("apprmgr").get(A + "/def").status_code == 403  # 연동 관리는 결재관리자에게 없다


def test_19_query_lists_seed_accounts_without_secrets(make_user, login_as):  # 5.19: 인증키는 끝 4자리만, 키 상태 회색
    c = _sysadm(make_user, login_as)
    rows, _ = _rows(c, A)
    assert {r["account_id"] for r in rows} == {"erp-to-gw", "gw-to-erp", "hub-to-gw", "hubx-to-gw"}
    r = next(x for x in rows if x["account_id"] == "erp-to-gw")
    assert r["key_status"] == "없음" and r["direction_nm"] == "받음" and r["peer_system_nm"] == "ERP" and r["key_hint"] is None
    assert r["allowed_if"] == "IF-GW-01,IF-GW-02,IF-GW-04,IF-GW-05"
    only, _ = _rows(c, A, {"direction": code("1515", "보냄")})
    assert [x["account_id"] for x in only] == ["gw-to-erp"]


def test_19_issue_shows_key_once(make_user, login_as, mfa_code, client):  # 5.19 키 보이기 창·7.14: 원문은 응답의 show로 한 번, 그 뒤 조회에는 끝 4자리뿐
    c = _sysadm(make_user, login_as)
    row = _acct_row(c)
    r = _act(c, mfa_code, "issue_key", row)
    assert r.status_code == 200, r.text
    body = r.json()
    raw = body["show"][0]["value"]
    assert re.fullmatch(r"[0-9a-f]{64}", raw) and body["show"][0]["copy"] is True and "한 번만" in body["message"]
    assert raw not in json.dumps(body["result"]) and body["result"]["key_hint"] == raw[-4:]
    after = c.post(A + "/query", json={"cond": {}})
    assert raw not in after.text and "key_hash" not in after.text and "sig_key_enc" not in after.text
    row2 = next(x for x in after.json()["sheets"]["sheet1"]["rows"] if x["account_id"] == "erp-to-gw")
    assert (row2["key_hint"], row2["key_status"], row2["issued_by_nm"]) == (raw[-4:], "유효", "sysadm")
    # 발급한 키로 ERP가 서명해 부르면 받는다
    assert signed_post(client, "/gw/test/screen-ok", {}, key=raw).status_code == 200
    # 키 이력 탭: 계정 행을 고르면 그 이력만
    h = c.post(A + "/query", json={"cond": {}, "key": {"acct_seq": row["acct_seq"]}, "from": "sheet1"}).json()
    hist = h["sheets"]["history"]["rows"]
    assert len(hist) == 1 and (hist[0]["op_kind_nm"], hist[0]["key_hint"], hist[0]["op_by_nm"], hist[0]["reason"]) == \
           ("발급", raw[-4:], "sysadm", "시험") and "sheet1" not in h["sheets"]
    # 이미 키가 있으면 [인증키발급]은 409
    assert _act(c, mfa_code, "issue_key", row).status_code == 409


def test_19_reissue_overlap_and_revoke_via_screen(make_user, login_as, mfa_code, client, db):  # 5.19·7.14 [재발급]·[키폐기]
    c = _sysadm(make_user, login_as)
    row = _acct_row(c)
    assert _act(c, mfa_code, "reissue_key", row).status_code == 409  # 키가 없다
    old = _act(c, mfa_code, "issue_key", row).json()["show"][0]["value"]
    bad = _act(c, mfa_code, "reissue_key", row, overlap_min=61)
    assert bad.status_code == 422
    r = _act(c, mfa_code, "reissue_key", row, overlap_min=30)
    assert r.status_code == 200, r.text
    new = r.json()["show"][0]["value"]
    assert new != old and r.json()["result"]["key_status"] == "겹침" and "30분" in r.json()["message"]
    assert signed_post(client, "/gw/test/screen-ok", {}, key=old).status_code == 200  # 겹침 안: 옛 키도
    assert signed_post(client, "/gw/test/screen-ok", {}, key=new).status_code == 200
    rv = _act(c, mfa_code, "revoke_key", row)
    assert rv.status_code == 200 and rv.json()["result"]["key_status"] == "폐기"
    assert signed_post(client, "/gw/test/screen-ok", {}, key=new).status_code == 401
    assert [x["account_id"] for x in _rows(c, A)[0]] == ["gw-to-erp", "hub-to-gw", "hubx-to-gw"]  # ☐폐기 포함이 꺼져 있으면 폐기 계정을 숨긴다
    shown, _ = _rows(c, A, {"with_revoked": True})
    assert {x["account_id"] for x in shown} == {"erp-to-gw", "gw-to-erp", "hub-to-gw", "hubx-to-gw"}
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-gw")).one()
        assert [code_name(h.op_kind) for h in s.scalars(select(IfKeyHistory).where(IfKeyHistory.acct_seq == a.acct_seq)
                                                        .order_by(IfKeyHistory.hist_seq))] == ["발급", "재발급", "폐기"]


def test_19_input_key_for_sending_account(make_user, login_as, mfa_code, db):  # 5.19 [인증키입력](보냄 행): 키는 가림 입력, 응답에 없다
    c = _sysadm(make_user, login_as)
    row = _acct_row(c, "gw-to-erp")
    assert _act(c, mfa_code, "issue_key", row).status_code == 409  # 보냄 계정은 발급하지 않는다
    r = _act(c, mfa_code, "input_key", row, auth_key=ERP_KEY)
    assert r.status_code == 200 and ERP_KEY not in r.text and r.json()["result"] == {"key_hint": ERP_KEY[-4:], "changed": True}
    r2 = _act(c, mfa_code, "input_key", row, auth_key=ERP_KEY)
    assert r2.json()["result"]["changed"] is False
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "gw-to-erp")).one()
        assert a.key_enc and a.key_status == "유효"
    assert _act(c, mfa_code, "input_key", _acct_row(c), auth_key=ERP_KEY).status_code == 409  # 받음 계정에는 입력하지 않는다


def test_19_reconfirm_is_required(make_user, login_as, mfa_code):  # 7.14 조작 통제: 재확인 인증번호와 사유가 없으면 조작하지 않는다
    c = _sysadm(make_user, login_as)
    row = _acct_row(c)
    r = c.post(f"{A}/actions/issue_key", json={"rows": [row], "params": {"reason": "x"}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "mfa_code"
    r = c.post(f"{A}/actions/issue_key", json={"rows": [row], "params": {"reason": "x", "mfa_code": "123456"}})
    assert r.status_code == 403 and r.json()["code"] == "reconfirm_required"  # 받은 적이 없다
    code_ = _code(c, mfa_code, "sysadm@example.local")
    r = c.post(f"{A}/actions/issue_key", json={"rows": [row], "params": {"reason": "", "mfa_code": code_}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "reason"
    wrong = "000000" if code_ != "000000" else "111111"
    r = c.post(f"{A}/actions/issue_key", json={"rows": [row], "params": {"reason": "x", "mfa_code": wrong}})
    assert r.status_code == 403 and r.json()["code"] == "reconfirm_failed"
    assert _acct_row(c)["key_status"] == "없음"  # 아무것도 바뀌지 않았다
    ok = c.post(f"{A}/actions/issue_key", json={"rows": [row], "params": {"reason": "x", "mfa_code": code_}})
    assert ok.status_code == 200


def test_19_key_buttons_need_func_IF_KEY_MANAGE(make_user, login_as, db):  # 8.2: 기능 권한이 없으면 버튼이 숨고 API가 403
    c = _sysadm(make_user, login_as)
    row = _acct_row(c)
    with db() as s:
        f = s.scalars(select(SyFunc).where(SyFunc.func_cd == "IF.KEY.MANAGE")).one()
        s.execute(delete(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq))
    assert c.get(A + "/def").json()["def"]["actions"] == []
    for name in ("send_code", "issue_key", "reissue_key", "input_key", "revoke_key"):
        assert c.post(f"{A}/actions/{name}", json={"rows": [row], "params": {"reason": "x", "mfa_code": "1"}}).status_code == 403
    assert c.post(A + "/query", json={"cond": {}}).status_code == 200  # 화면 권한은 그대로


def test_19_installer_without_mail_cannot_reconfirm(admin):  # 설치 관리자(gwadmin)는 메일 주소가 없어 인증번호를 받을 수 없다
    row = _acct_row(admin)
    r = admin.post(A + "/actions/send_code", json={})
    assert r.status_code == 409 and "메일 주소" in r.json()["message"]
    assert admin.post(f"{A}/actions/issue_key", json={"rows": [row], "params": {"reason": "x", "mfa_code": "123456"}}).status_code == 403


def test_19_save_rules(make_user, login_as, db):  # 5.19 시트 저장: 필수·중복·상대주소·허용 인터페이스, 키 칸은 저장으로 바뀌지 않는다
    c = _sysadm(make_user, login_as)
    new = {"_state": "A", "peer_system": code("1516", "ERP"), "direction": code("1515", "보냄"), "account_id": "gw-to-erp2",
           "allowed_if": "IF-GW-03"}
    r = c.post(A + "/save", json={"sheets": {"sheet1": [new]}})
    assert r.status_code == 422 and any(e["field"] == "base_url" for e in r.json()["errors"])  # 보냄은 상대주소 필수
    r = c.post(A + "/save", json={"sheets": {"sheet1": [{**new, "base_url": "ftp://x"}]}})
    assert r.status_code == 422
    r = c.post(A + "/save", json={"sheets": {"sheet1": [{**new, "base_url": "http://erp2.test", "account_id": "erp-to-gw"}]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "account_id"
    r = c.post(A + "/save", json={"sheets": {"sheet1": [{**new, "base_url": "http://erp2.test", "allowed_if": "IF-MES-01"}]}})
    assert r.status_code == 422  # 허용 목록에 없는 값
    ok = c.post(A + "/save", json={"sheets": {"sheet1": [{**new, "base_url": "http://erp2.test"}]}})
    assert ok.status_code == 200, ok.text
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "gw-to-erp2")).one()
        assert (a.key_status, a.valid_from, a.use_yn, a.key_hash) == ("없음", clock.today(), True, None)
        assert a.valid_to == clock.today() + timedelta(days=365)  # if.key_valid_days
    rows, _ = _rows(c, A)
    row = next(x for x in rows if x["account_id"] == "gw-to-erp2")
    upd = {**row, "_state": "U", "use_yn": False, "key_hint": "ZZZZ", "key_status": "유효", "account_id": "changed"}
    assert c.post(A + "/save", json={"sheets": {"sheet1": [upd]}}).status_code == 200
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.acct_seq == row["acct_seq"])).one()
        assert (a.use_yn, a.key_hint, a.key_status, a.account_id) == (False, None, "없음", "gw-to-erp2")  # 키 칸·계정ID는 그대로
    vf = {**row, "_state": "U", "valid_from": "2026-12-10", "valid_to": "2026-12-01"}
    assert c.post(A + "/save", json={"sheets": {"sheet1": [vf]}}).status_code == 422


# ================================================================ 01-21


def _enqueue_many(db):
    with db():
        a = if_enqueue("IF-GW-03", "DOC1", {"event_kind": "상신"}, "ap_doc", 1)
        b = if_enqueue("IF-GW-03", "DOC1", {"event_kind": "승인"}, "ap_doc", 1)
        c = if_enqueue("IF-GW-03", "DOC1", {"event_kind": "완료"}, "ap_doc", 1)
        d = if_enqueue("IF-GW-03", "DOC2", {"event_kind": "상신", "title": "비밀"}, "ap_doc", 2, sec_grade=code("1508", "대외비"))
    return a, b, c, d


def test_21_query_badges_and_columns(make_user, login_as, db):  # 5.21 조회조건·건수 배지·시트 칸
    c = _sysadm(make_user, login_as)
    a, b, cc, d = _enqueue_many(db)
    with db() as s:
        s.get(IfOutbox, d).state = code("1514", "실패")
        s.get(IfOutbox, d).last_error = "HTTP 409"
    day = clock.today().isoformat()
    rows, head = _rows(c, Q, {"created_from": day, "created_to": day})
    assert len(rows) == 4 and head == {"n_0": 3, "n_1": 0, "n_2": 1, "n_3": 0, "n_4": 0, "n_5": 0}
    r = next(x for x in rows if x["outbox_seq"] == b)
    assert (r["if_no"], r["if_key"], r["seq_no"], r["src"], r["state_nm"], r["wait_prev_yn"], r["direction_nm"]) == \
           ("IF-GW-03", "DOC1", 2, "ap_doc 1", "대기", True, "보냄")
    assert next(x for x in rows if x["outbox_seq"] == a)["wait_prev_yn"] is False
    assert next(x for x in rows if x["outbox_seq"] == d)["sec_grade_nm"] == "대외비"
    only, head2 = _rows(c, Q, {"state": code("1514", "실패"), "if_key": "DOC"})
    assert [x["outbox_seq"] for x in only] == [d] and head2["n_0"] == 3  # 배지는 상태 조건을 뺀 건수
    assert _rows(c, Q, {"if_key": "DOC2"})[0][0]["outbox_seq"] == d
    assert _rows(c, Q, {"created_from": "2020-01-01", "created_to": "2020-01-02"})[0] == []
    assert _rows(c, Q, {"if_no": "IF-GW-04"})[0] == []


def test_21_resend_hold_cancel_with_change_log(make_user, login_as, db):  # 5.21 규칙: 재발송 = 실패·보류 → 대기·시도 0, 보류 = 대기 → 보류(수동), 변경 기록 `연동재처리`
    c = _sysadm(make_user, login_as)
    a, b, _, _ = _enqueue_many(db)
    with db() as s:
        s.get(IfOutbox, a).state, s.get(IfOutbox, a).try_count = code("1514", "실패"), 3
    r = c.post(Q + "/actions/resend", json={"rows": [{"outbox_seq": a}]})
    assert r.status_code == 200
    with db() as s:
        row = s.get(IfOutbox, a)
        assert code_name(row.state) == "대기" and row.try_count == 0
    assert c.post(Q + "/actions/resend", json={"rows": [{"outbox_seq": a}]}).status_code == 409  # 대기 건은 재발송하지 않는다
    assert c.post(Q + "/actions/hold", json={"rows": [{"outbox_seq": a}]}).status_code == 200
    with db() as s:
        row = s.get(IfOutbox, a)
        assert (code_name(row.state), row.hold_reason) == ("보류", "수동")
    assert c.post(Q + "/actions/hold", json={"rows": [{"outbox_seq": a}]}).status_code == 409
    assert c.post(Q + "/actions/resend", json={"rows": [{"outbox_seq": a}]}).status_code == 200  # 보류도 재발송
    assert c.post(Q + "/actions/resend", json={"rows": []}).status_code == 422
    assert c.post(Q + "/actions/resend", json={"rows": [{"outbox_seq": 99999}]}).status_code == 404
    with db() as s:
        kinds = [(lg.work_kind, json.loads(lg.changes)["action"]) for lg in s.scalars(
            select(SyDataChangeLog).where(SyDataChangeLog.table_name == "if_outbox", SyDataChangeLog.row_key == str(a))
            .order_by(SyDataChangeLog.log_seq))]
        assert kinds == [("연동재처리", "재발송"), ("연동재처리", "보류"), ("연동재처리", "재발송")]
    assert c.get(Q + "/def").json()["def"]["change_log"]["tables"] == ["if_outbox"]


def test_21_cancel_cascades_rest_and_notifies(make_user, login_as, db, notified):  # 5.21: IF-GW-03 건 취소는 뒤 순번도 함께, IF-FAILED를 결재관리자에게도, 리스너는 취소로
    c = _sysadm(make_user, login_as)
    got = []

    @if_result_listener("IF-GW-03")
    def on_sent(outbox_seq, if_key, seq_no, outcome, http_status, resp_summary):
        got.append((outbox_seq, outcome, http_status))

    a, b, cc, d = _enqueue_many(db)
    r = c.post(Q + "/actions/cancel", json={"rows": [{"outbox_seq": a}]})
    assert r.status_code == 200 and r.json()["result"] == {"cancelled": 1, "cancelled_rest": 2} and "뒤 순번 2건" in r.json()["message"]
    with db() as s:
        assert [code_name(s.get(IfOutbox, x).state) for x in (a, b, cc, d)] == ["취소", "취소", "취소", "대기"]
    assert got == [(a, "취소", None)]  # 커밋 뒤, 그 건만 리스너로
    ev = [x for rule, x in notified if rule == "IF-FAILED"]
    assert ev and ev[0]["waiting_later"] == 2 and "APPRADMIN" in ev[0]["receivers"]
    assert c.post(Q + "/actions/cancel", json={"rows": [{"outbox_seq": a}]}).status_code == 409  # 이미 취소


def test_21_buttons_need_IF_RESEND(make_user, login_as, db):  # 8.2: IF.RESEND가 없으면 버튼이 숨고 서버가 403. 보기는 된다
    make_user("auditor", ["AUDIT"])
    a, *_ = _enqueue_many(db)
    c = login_as("auditor")
    d = c.get(Q + "/def").json()
    assert [x["id"] for x in d["def"]["actions"]] == ["body"]  # 읽기 전용 그룹은 처리 버튼이 없다
    for name in ("resend", "hold", "cancel"):
        assert c.post(f"{Q}/actions/{name}", json={"rows": [{"outbox_seq": a}]}).status_code == 403
    assert c.post(Q + "/actions/body", json={"rows": [{"outbox_seq": a}]}).status_code == 200
    # 읽고쓰기 권한이 있어도 기능 권한이 없으면 403
    s_ = _sysadm(make_user, login_as)
    with db() as s:
        f = s.scalars(select(SyFunc).where(SyFunc.func_cd == "IF.RESEND")).one()
        s.execute(delete(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq))
    assert [x["id"] for x in s_.get(Q + "/def").json()["def"]["actions"]] == ["body"]
    assert s_.post(Q + "/actions/resend", json={"rows": [{"outbox_seq": a}]}).status_code == 403


def test_21_body_view_summarizes_secret_grade(make_user, login_as, db):  # 5.21 [본문보기]: 대외비 이상이면 요약만
    c = _sysadm(make_user, login_as)
    a, _, _, d = _enqueue_many(db)
    r = c.post(Q + "/actions/body", json={"rows": [{"outbox_seq": a}]}).json()
    assert r["result"]["summary"] is False and r["result"]["body"]["event_kind"] == "상신" and r["result"]["body"]["event_serl"] == 1
    r = c.post(Q + "/actions/body", json={"rows": [{"outbox_seq": d}]}).json()
    assert r["result"]["summary"] is True and "sha256" in r["result"]["body"] and "비밀" not in json.dumps(r, ensure_ascii=False)


def test_21_held_inbound_rows_shown_and_resent(make_user, login_as, db, client):  # 받음 행: 보류 사유·행 수, [재발송] 뒤 송신 작업이 받는 처리를 다시 부른다
    c = _sysadm(make_user, login_as)
    assert signed_post(client, "/gw/test/screen-ok", {"hold": 1}).status_code == 200
    rows, head = _rows(c, Q, {"direction": code("1515", "받음")})
    assert len(rows) == 1 and head["n_3"] == 1
    r0 = rows[0]
    assert (r0["state_nm"], r0["hold_reason"], r0["held_rows"], r0["direction_nm"]) == ("보류", "시험 보류", 2, "받음")
    assert _rows(c, Q, {"hold_reason": "시험"})[0][0]["outbox_seq"] == r0["outbox_seq"]
    assert c.post(Q + "/actions/resend", json={"rows": [r0]}).status_code == 200
    with db() as s:
        row = s.get(IfOutbox, r0["outbox_seq"])
        row.payload = json.dumps({"ok": 1})
    assert dispatch_due().success == 1
    assert _rows(c, Q, {"direction": code("1515", "받음")})[1]["n_4"] == 1


# ================================================================ 01-22


def test_22_query_filters_and_columns(make_user, login_as, client):  # 5.22 조회조건·시트 칸, 업무경고만
    c = _sysadm(make_user, login_as)
    signed_post(client, "/gw/test/screen-ok", {})
    signed_post(client, "/gw/test/screen-ok", {"warn": 1})
    signed_post(client, "/gw/test/screen-ok", {"fail": 1})
    signed_get(client, "/gw/test/screen-sync", {"a": "1"})
    signed_post(client, "/gw/test/screen-ok", {}, headers={"X-IF-Signature": "0" * 64})
    rows, _ = _rows(c, L)
    assert len(rows) == 5
    by = {(r["call_kind_nm"], r["agent_result_nm"], r["gw_result_nm"]) for r in rows}
    assert by == {("대기열", "성공", "성공"), ("대기열", "성공", "경고"), ("대기열", "성공", "실패"), ("동기", "성공", "성공"),
                  ("대기열", "실패", None)}
    ok = next(r for r in rows if r["gw_result_nm"] == "성공" and r["call_kind_nm"] == "대기열")
    assert (ok["direction_nm"], ok["if_no"], ok["account_id"], ok["http_status"], ok["body_is_summary"]) == \
           ("받음", "IF-GW-04", "erp-to-gw", 200, False) and ok["request_id"] and ok["processed_count"] == 1
    fail = next(r for r in rows if r["gw_result_nm"] == "실패")
    assert "형식이 틀립니다" in fail["error_text"] and fail["error_count"] == 1
    bad = next(r for r in rows if r["agent_result_nm"] == "실패")
    assert "서명" in bad["error_text"] and bad["http_status"] == 401
    warn = _rows(c, L, {"warn_only": True})[0]
    assert len(warn) == 1 and warn[0]["warn_detail"] == "부서 D310 미수신"
    assert len(_rows(c, L, {"call_kind": code("1518", "동기")})[0]) == 1
    assert len(_rows(c, L, {"result": code("1517", "실패")})[0]) == 2  # Agent 또는 GW 결과
    assert len(_rows(c, L, {"if_no": "IF-GW-05"})[0]) == 1 and _rows(c, L, {"if_key": "S1"})[0][0]["if_no"] == "IF-GW-05"
    assert _rows(c, L, {"log_date_from": "2020-01-01", "log_date_to": "2020-01-02"})[0] == []
    assert len(_rows(c, L, {"direction": code("1515", "보냄")})[0]) == 0


def test_22_audit_can_read_and_body_view_summary(make_user, login_as, client):  # 5.22: SYSADMIN·AUDIT가 본다. [본문보기]는 대외비 이상 요약
    @if_endpoint("IF-GW-04", "/gw/test/screen-secret")
    def f(req):
        return InboundResult(processed=1, sec_grade=code("1508", "대외비"))

    signed_post(client, "/gw/test/screen-secret", {"title": "비밀 제목"})
    signed_post(client, "/gw/test/screen-ok", {"title": "공개 제목", "password": "pw1"})
    make_user("auditor", ["AUDIT"])
    c = login_as("auditor")
    rows, _ = _rows(c, L)
    sec = next(r for r in rows if r["body_is_summary"])
    pub = next(r for r in rows if not r["body_is_summary"])
    b1 = c.post(L + "/actions/body", json={"rows": [sec]}).json()
    assert b1["result"]["summary"] is True and "sha256" in b1["result"]["body"] and "비밀 제목" not in json.dumps(b1, ensure_ascii=False)
    b2 = c.post(L + "/actions/body", json={"rows": [pub]}).json()
    assert b2["result"]["summary"] is False and b2["result"]["body"]["title"] == "공개 제목" and b2["result"]["body"]["password"] == "(가림)"
    assert c.post(L + "/actions/body", json={"rows": []}).status_code == 422
    assert c.post(L + "/save", json={}).status_code == 403  # 기록은 고치지 않는다
    make_user("apprmgr", ["APPRADMIN"])
    assert login_as("apprmgr").post(L + "/query", json={"cond": {}}).status_code == 403


def test_22_sent_logs_show_agent_and_gw(make_user, login_as, db):  # 5.22: 보낸 호출은 Agent = ERP 결과, GW = 대기열 처리
    c = _sysadm(make_user, login_as)
    peer_erp(c.app, status=503, body={"message": "busy"})
    with db():
        if_enqueue("IF-GW-03", "DOC1", {"event_kind": "상신"})
    dispatch_due()
    rows, _ = _rows(c, L, {"direction": code("1515", "보냄")})
    assert len(rows) == 1 and (rows[0]["agent_result_nm"], rows[0]["gw_result_nm"], rows[0]["http_status"]) == ("실패", "경고", 503)
    assert "503" in rows[0]["error_text"] or rows[0]["error_text"] is None
    assert rows[0]["call_kind_nm"] == "대기열"


# ================================================================ 01-20


def test_20_rows_from_runs_and_logs_with_badges(make_user, login_as, db, client):  # 5.20 행의 출처·Agent/GW·건수 배지
    c = _sysadm(make_user, login_as)
    sent = peer_erp(c.app)
    run_task_now("IF.KEY.CHECK")
    signed_post(client, "/gw/test/screen-ok", {})
    signed_post(client, "/gw/test/screen-ok", {"warn": 1})
    signed_post(client, "/gw/test/screen-ok", {"hold": 1})
    signed_post(client, "/gw/test/screen-ok", {"fail": 1})
    signed_get(client, "/gw/test/screen-sync", {"x": "1"})
    with db():
        oid = if_enqueue("IF-GW-03", "DOC1", {"event_kind": "상신"})
        if_dispatch_soon(oid)  # 바로 보내기: 예약 실행에 속하지 않는 즉시 송신
    assert len(sent) == 1
    with db():
        if_enqueue("IF-GW-03", "DOC2", {"event_kind": "상신"})
    dispatch_run = run_task_now("IF.OUTBOX.DISPATCH")  # 예약 실행이 보낸 건은 그 실행의 행에 속한다
    rows, head = _rows(c, J)
    kinds = [(r["row_kind"], r["job_kind_nm"], r["task_name"]) for r in rows]
    assert ("run", "간격", "IF.OUTBOX.DISPATCH") in kinds and ("run", "매일", "IF.KEY.CHECK") in kinds
    recv = [r for r in rows if r["job_kind_nm"] == "수신"]
    assert len(recv) == 5 and {r["task_name"] for r in recv} == {"IF-GW-04", "IF-GW-05"}
    assert {r["job_name"] for r in recv} == {"처리 결과 회신", "결재상태 조회"}  # 예약명 자리에 인터페이스 이름
    now_rows = [r for r in rows if r["job_kind_nm"] == "즉시"]
    assert len(now_rows) == 1 and now_rows[0]["task_name"] == "IF-GW-03" and now_rows[0]["agent_result_nm"] == "성공"
    sync = next(r for r in recv if r["task_name"] == "IF-GW-05")
    assert "응답 200" in sync["gw_detail"]  # 동기 호출은 GW 결과에 응답 코드
    run = next(r for r in rows if r["run_seq"] == dispatch_run)
    assert (run["agent_result_nm"], run["gw_result_nm"], run["processed_count"]) == ("성공", "성공", 1) and run["elapsed_sec"] is not None
    assert head["n_total"] == len(rows) and head["n_fail"] == 1 and head["n_hold"] == 1 and head["n_warn"] == 1
    assert head["n_success"] == len(rows) - 3
    err, h2 = _rows(c, J, {"only_error": True})
    assert len(err) == 1 and err[0]["gw_result_nm"] == "실패" and h2["n_total"] == 1
    assert {r["job_kind_nm"] for r in _rows(c, J, {"job_kind": code("1519", "수신")})[0]} == {"수신"}
    assert [r["task_name"] for r in _rows(c, J, {"task_name": "KEY.CHECK"})[0]] == ["IF.KEY.CHECK"]
    assert _rows(c, J, {"job_name": "조직"})[0] == []
    assert _rows(c, J, {"run_date_from": "2020-01-01", "run_date_to": "2020-01-02"})[0] == []


def test_20_jumps_to_log_outbox_and_org(make_user, login_as, client):  # 5.20 Jump [연동내역조회]·[연동대기열조회]·[조직수신현황]
    c = _sysadm(make_user, login_as)
    run_seq = run_task_now("IF.KEY.CHECK")
    signed_post(client, "/gw/test/screen-ok", {})
    rows, _ = _rows(c, J)
    run = next(r for r in rows if r["row_kind"] == "run")
    j = c.post(J + "/jump/to_log", json={"rows": [run]})
    assert j.status_code == 200 and j.json()["program_id"] == "01-22"
    cond = j.json()["cond"]
    assert cond["job_run_seq"] == run_seq
    assert c.post(L + "/query", json={"cond": cond}).status_code == 200
    log = next(r for r in rows if r["row_kind"] == "log")
    jl = c.post(J + "/jump/to_log", json={"rows": [log]}).json()
    found, _ = _rows(c, L, jl["cond"])
    assert [x["log_seq"] for x in found] == [log["log_seq"]]  # 그 기록 한 건
    jo = c.post(J + "/jump/to_outbox", json={"rows": [log]}).json()
    assert jo["program_id"] == "01-21" and jo["cond"]["if_no"] == "IF-GW-04"
    assert c.post(Q + "/query", json={"cond": jo["cond"]}).status_code == 200
    assert c.post(J + "/jump/to_org", json={"rows": []}).json() == {"program_id": "01-12", "cond": {}}
    assert c.post(J + "/jump/to_log", json={"rows": []}).status_code == 422
    d = c.get(J + "/def").json()["def"]
    assert [x["id"] for x in d["jumps"]] == ["to_log", "to_outbox", "to_org"]


def test_20_auditor_reads_monitor_and_others_denied(make_user, login_as):  # 8.1: 연동 관리 화면은 SYSADMIN RW, AUDIT R, 결재관리자·일반 없음
    make_user("auditor", ["AUDIT"])
    day = clock.today().isoformat()
    assert login_as("auditor").post(J + "/query", json={"cond": {"run_date_from": day, "run_date_to": day}}).status_code == 200
    make_user("apprmgr", ["APPRADMIN"])
    ap = login_as("apprmgr")
    assert ap.post(J + "/query", json={"cond": {}}).status_code == 403
    assert ap.post(Q + "/query", json={"cond": {}}).status_code == 403
    make_user("worker", ["GENERAL"])
    assert login_as("worker").post(L + "/query", json={"cond": {}}).status_code == 403


def test_all_four_screens_registered_with_menu_programs(app, db):  # 2.1·8.1: 화면 넷이 프로그램으로 등록돼 있고 정의가 서 있다
    from plant_common.screen import REGISTRY

    with db() as s:
        for pid, name in (("01-19", "연동계정등록"), ("01-20", "작업처리결과모니터링"), ("01-21", "연동대기열조회"),
                          ("01-22", "연동내역조회")):
            p = s.scalars(select(SyProgram).where(SyProgram.program_id == pid)).one()
            assert p.program_name == name and p.api_prefix == f"if/{pid}"
            assert REGISTRY[pid].name == name and REGISTRY[pid].url_module == "if"
