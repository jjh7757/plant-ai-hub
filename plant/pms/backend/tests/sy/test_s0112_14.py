"""01-12 연동 대기열 · 01-13 연동 기록 · 01-14 연동 계정 (01 5.12~5.14절). 대기열 행·기록 행은 시험이 직접 넣는다."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.integration.outbox import enqueue
from plant_common.integration.signing import derive_sign_key

from pms.modules.sy.models import IfAccount, IfLog, IfOutbox, SyAuditLog
from pms.modules.sy.seed.s120_menus import grant_menu

Q12 = "/api/v1/pms/sy/01-12"
Q13 = "/api/v1/pms/sy/01-13"
Q14 = "/api/v1/pms/sy/01-14"


def _queue(db, key: str, state: str, *, direction: str = "보냄", grade: str = "사내", payload=None, hold_reason=None,
           last_error=None, try_count=0) -> int:
    with db() as s:
        row = enqueue("IF-PMS-98", key, payload if payload is not None else {"k": key}, src=("pj_project", 7),
                      sec_grade=code("1008", grade, session=s), direction=direction, state=state, hold_reason=hold_reason)
        row.last_error, row.try_count = last_error, try_count
        s.flush()
        return row.outbox_seq


def _audits(db, event: str) -> list[SyAuditLog]:
    with db() as s:
        return list(s.scalars(select(SyAuditLog).where(SyAuditLog.event_cd == code("1014", event)).order_by(SyAuditLog.audit_seq)))


def _state(db, seq: int) -> IfOutbox:
    with db() as s:
        return s.get(IfOutbox, seq)


def _act(c, base, action, rows=None, params=None):
    return c.post(f"{base}/actions/{action}", json={"rows": rows or [], "params": params or {}})


# ---------------------------------------------------------------- 01-12 연동 대기열


def test_s0112_definition_matches_design(admin):  # 01 5.12 조회조건·배지·열·버튼
    d = admin.get(f"{Q12}/def").json()["def"]
    assert d["name"] == "연동 대기열" and d["program_id"] == "01-12"
    assert [c["label"] for c in d["cond"]] == ["생성일자(부터)", "생성일자(까지)", "방향", "인터페이스", "상태", "연동키"]
    assert [b["label"] for b in d["badges"]] == ["대기", "처리중", "실패", "보류", "성공", "취소"]
    assert d["badges"][2]["cond"] == {"state_cd": code("1203", "실패")}
    labels = [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert labels == ["방향", "인터페이스", "연동키", "원천(테이블·번호)", "상태", "보류사유", "시도횟수", "다음 시도", "마지막 오류",
                      "생성일시", "완료일시", "등급"]
    assert [a["label"] for a in d["actions"]] == ["재전송", "보류", "취소", "본문 보기"]
    assert d["menu_cd"] == "SET11"


def test_s0112_query_filters_and_badges(admin, db):  # 01 5.12 건수 배지
    _queue(db, "q-wait", "대기")
    _queue(db, "q-fail", "실패", last_error=None)
    f2 = _queue(db, "q-fail2", "실패")
    _queue(db, "q-hold", "보류", direction="받음", hold_reason="프로젝트 없음 HRS-9")
    r = admin.post(f"{Q12}/query", json={"cond": {"if_key": "q-"}}).json()
    rows = r["sheets"]["sheet1"]["rows"]
    assert len(rows) == 4 and r["badges"]["대기"] == 1 and r["badges"]["실패"] == 2 and r["badges"]["보류"] == 1
    # 상태를 고르면 표는 줄지만 배지 건수는 상태 조건을 뺀 값이다
    r = admin.post(f"{Q12}/query", json={"cond": {"if_key": "q-", "state_cd": code("1203", "실패")}}).json()
    assert len(r["sheets"]["sheet1"]["rows"]) == 2 and r["badges"]["대기"] == 1
    row = next(x for x in r["sheets"]["sheet1"]["rows"] if x["outbox_seq"] == f2)
    assert row["state_cd_nm"] == "실패" and row["src"] == "pj_project:7" and row["direction_cd_nm"] == "보냄"
    r = admin.post(f"{Q12}/query", json={"cond": {"if_key": "q-", "direction_cd": code("1202", "받음")}}).json()
    assert [x["hold_reason"] for x in r["sheets"]["sheet1"]["rows"]] == ["프로젝트 없음 HRS-9"]


def test_s0112_resend_resets_tries_and_is_audited(admin, db):  # 01 5.12 재전송 + 감사 기록 연동재처리
    seq = _queue(db, "rs-1", "실패", last_error="HTTP 503", try_count=6)
    r = _act(admin, Q12, "resend", [{"outbox_seq": seq}])
    assert r.status_code == 200, r.text
    row = _state(db, seq)
    assert code_name(row.state_cd) == "대기" and row.try_count == 0
    log = next(a for a in _audits(db, "연동재처리") if a.target_seq == seq)
    assert log.target_table == "if_outbox" and "rs-1" in log.target_label
    assert json.loads(log.before_val)["state"] == "실패" and json.loads(log.after_val)["state"] == "대기"
    assert log.actor_label  # 처리자가 남는다


def test_s0112_resend_held_inbound_puts_it_back_in_queue(admin, db):  # 01 5.12 받음 행: 받는 처리를 다시 부른다(대기로)
    seq = _queue(db, "rs-2", "보류", direction="받음", hold_reason="프로젝트 없음 HRS-1")
    assert _act(admin, Q12, "resend", [{"outbox_seq": seq}]).status_code == 200
    row = _state(db, seq)
    assert code_name(row.state_cd) == "대기" and code_name(row.direction_cd) == "받음"


def test_s0112_resend_wrong_state_is_409_and_nothing_changes(admin, db):
    ok, bad = _queue(db, "rs-3", "실패"), _queue(db, "rs-4", "성공")
    r = _act(admin, Q12, "resend", [{"outbox_seq": ok}, {"outbox_seq": bad}])
    assert r.status_code == 409
    assert code_name(_state(db, ok).state_cd) == "실패"  # 한 건이라도 안 되면 모두 되돌린다
    assert [a for a in _audits(db, "연동재처리") if a.target_seq == ok] == []


def test_s0112_hold_and_cancel(admin, db):  # 01 5.12 보류(대기 → 보류, 사유 수동)·취소
    seq = _queue(db, "hc-1", "대기")
    assert _act(admin, Q12, "hold", [{"outbox_seq": seq}]).status_code == 200
    row = _state(db, seq)
    assert code_name(row.state_cd) == "보류" and row.hold_reason == "수동"
    assert _act(admin, Q12, "hold", [{"outbox_seq": seq}]).status_code == 409  # 대기 건만 보류한다
    assert _act(admin, Q12, "cancel", [{"outbox_seq": seq}]).status_code == 200
    assert code_name(_state(db, seq).state_cd) == "취소"
    assert _act(admin, Q12, "cancel", [{"outbox_seq": seq}]).status_code == 409
    assert len([a for a in _audits(db, "연동재처리") if a.target_seq == seq]) == 2


def test_s0112_action_needs_rows_and_existing_row(admin):
    assert _act(admin, Q12, "resend", []).status_code == 422
    assert _act(admin, Q12, "resend", [{"outbox_seq": 99999999}]).status_code == 404


def test_s0112_body_shows_summary_for_secret_grade(admin, db):  # 01 5.12 등급 대외비 이상이면 본문은 요약만
    open_seq = _queue(db, "bd-1", "대기", payload={"items": [1, 2], "mobile": "010-1234-5678"})
    secret_seq = _queue(db, "bd-2", "대기", grade="대외비", payload={"items": [1, 2, 3], "secret_field": "절대 보이면 안 되는 값"})
    r = _act(admin, Q12, "body", [{"outbox_seq": open_seq}]).json()["result"]
    assert r["summary"] is False and r["body"]["items"] == [1, 2] and r["body"]["mobile"] == "(가림)"
    raw = _act(admin, Q12, "body", [{"outbox_seq": secret_seq}])
    res = raw.json()["result"]
    assert res["summary"] is True and res["body"]["items"] == 2 and len(res["body"]["sha256"]) == 64
    assert "절대 보이면" not in raw.text


def test_s0112_buttons_are_sysadmin_only_on_server_too(db, make_user, login_as, admin):  # 01 5.12 규칙 + 서버 강제
    with db() as s:
        grant_menu(s, "PMO", "SET11")  # 메뉴는 열려 있지만 버튼은 시스템 관리자만
    make_user("ifp1", ["PMO"])
    seq = _queue(db, "gd-1", "실패")
    c = login_as("ifp1")
    d = c.get(f"{Q12}/def").json()["def"]
    assert d["actions"] == [] or all(a["id"] != "resend" for a in d["actions"])
    assert c.post(f"{Q12}/query", json={"cond": {}}).status_code == 200  # 조회는 된다
    for a in ("resend", "hold", "cancel", "body"):
        assert _act(c, Q12, a, [{"outbox_seq": seq}]).status_code == 403
    assert code_name(_state(db, seq).state_cd) == "실패"
    ds = admin.get(f"{Q12}/def").json()["def"]
    assert {a["id"] for a in ds["actions"]} == {"resend", "hold", "cancel", "body"}


def test_s0112_other_roles_cannot_open_screen(db, make_user, login_as):
    make_user("ifp2", ["GENERAL"])
    assert login_as("ifp2").post(f"{Q12}/query", json={"cond": {}}).status_code == 403


# ---------------------------------------------------------------- 01-13 연동 기록


def _log(db, key: str, **kw) -> int:
    with db() as s:
        base = dict(direction_cd=code("1202", "받음", session=s), if_no="IF-PMS-98", if_key=key, request_id="r" * 36, account_id="erp-to-pms",
                    started_at=clock.now(), ended_at=clock.now(), elapsed_ms=12, http_status=200, peer_result_cd=code("1205", "성공", session=s),
                    pms_result_cd=code("1205", "성공", session=s), body=json.dumps({"mobile": "010", "n": 1}), body_is_summary=False)
        base.update(kw)
        row = IfLog(**base)
        s.add(row)
        s.flush()
        return row.log_seq


def _q13(c, **cond):
    base = {"log_from": date.today().isoformat(), "log_to": date.today().isoformat()}
    return c.post(f"{Q13}/query", json={"cond": {**base, **cond}})


def test_s0113_definition_and_required_dates(admin):  # 01 5.13
    d = admin.get(f"{Q13}/def").json()["def"]
    assert [c["label"] for c in d["cond"]] == ["일자(부터)", "일자(까지)", "방향", "인터페이스", "연동키", "결과", "업무경고만"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "일시", "방향", "인터페이스", "연동키", "요청ID", "연동 계정", "소요(ms)", "HTTP 상태", "상대 결과", "PMS 결과", "오류 내용", "업무경고",
        "본문 요약 여부"]
    assert [a["label"] for a in d["actions"]] == ["본문 보기"]
    assert admin.post(f"{Q13}/query", json={"cond": {}}).status_code == 422  # 일자(기간)는 필수


def test_s0113_query_filters_errors_and_warnings(admin, db):  # 01 5.13 규칙: 업무경고는 연동 오류와 따로
    _log(db, "lg-ok")
    _log(db, "lg-warn", warn_detail="부서코드 D310 없음 — 사원 2명 부서 미확인", pms_result_cd=None)
    _log(db, "lg-fail", http_status=503, pms_result_cd=code("1205", "실패"), pms_detail="처리 중 오류", direction_cd=code("1202", "보냄"))
    rows = {r["if_key"]: r for r in _q13(admin, if_no="IF-PMS-98").json()["sheets"]["sheet1"]["rows"]}
    assert {"lg-ok", "lg-warn", "lg-fail"} <= set(rows)
    assert rows["lg-fail"]["error_text"] == "PMS: 처리 중 오류" and rows["lg-ok"]["error_text"] is None
    warn_rows = _q13(admin, if_no="IF-PMS-98", warn_only=True).json()["sheets"]["sheet1"]["rows"]
    assert [r["if_key"] for r in warn_rows] == ["lg-warn"] and "D310" in warn_rows[0]["warn_detail"]
    failed = _q13(admin, if_no="IF-PMS-98", result_cd=code("1205", "실패")).json()["sheets"]["sheet1"]["rows"]
    assert [r["if_key"] for r in failed] == ["lg-fail"]
    out_rows = _q13(admin, if_no="IF-PMS-98", direction_cd=code("1202", "보냄")).json()["sheets"]["sheet1"]["rows"]
    assert [r["if_key"] for r in out_rows] == ["lg-fail"]
    assert [r["if_key"] for r in _q13(admin, if_key="lg-o").json()["sheets"]["sheet1"]["rows"]] == ["lg-ok"]


def test_s0113_date_range_excludes_other_days(admin, db):
    _log(db, "lg-old", started_at=clock.now() - timedelta(days=3))
    assert _q13(admin, if_key="lg-old").json()["sheets"]["sheet1"]["rows"] == []
    old = (date.today() - timedelta(days=3)).isoformat()
    r = admin.post(f"{Q13}/query", json={"cond": {"log_from": old, "log_to": old, "if_key": "lg-old"}}).json()
    assert len(r["sheets"]["sheet1"]["rows"]) == 1


def test_s0113_body_button_summary_rules(admin, db):  # 01 5.13 [본문 보기] + 7.10
    plain = _log(db, "bd-plain")
    summary = _log(db, "bd-sum", body=json.dumps({"if_no": "IF-PMS-98", "items": 3, "sha256": "f" * 64}), body_is_summary=True)
    out_seq = _queue(db, "bd-secret", "성공", grade="대외비")
    later_secret = _log(db, "bd-secret", outbox_seq=out_seq, body=json.dumps({"secret_field": "새어 나가면 안 된다"}))
    r = _act(admin, Q13, "body", [{"log_seq": plain}]).json()["result"]
    assert r["summary"] is False and r["body"] == {"mobile": "(가림)", "n": 1}
    r = _act(admin, Q13, "body", [{"log_seq": summary}]).json()["result"]
    assert r["summary"] is True and r["body"]["items"] == 3
    raw = _act(admin, Q13, "body", [{"log_seq": later_secret}])
    assert raw.json()["result"]["summary"] is True and "새어 나가면" not in raw.text  # 원천 건 등급이 올랐으면 여기서도 요약
    assert _act(admin, Q13, "body", []).status_code == 422
    assert _act(admin, Q13, "body", [{"log_seq": 99999999}]).status_code == 404


def test_s0113_is_write_only_no_save_or_delete(admin, db):  # 01 5.13 "기록은 쓰기만 하고 고치거나 지우는 화면이 없다"
    seq = _log(db, "ro-1")
    assert admin.post(f"{Q13}/save", json={"head": None, "sheets": {"sheet1": [{"_state": "U", "log_seq": seq, "if_key": "x"}]}}).status_code == 422  # 화면 틀이 editable=False를 막는다
    assert admin.post(f"{Q13}/delete", json={"key": {"log_seq": seq}}).status_code == 403
    with db() as s:
        assert s.get(IfLog, seq).if_key == "ro-1"
    d = admin.get(f"{Q13}/def").json()["def"]
    assert all(b not in d["buttons"] for b in ("save", "new", "delete", "delete_row"))


# ---------------------------------------------------------------- 01-14 연동 계정


def _acct_rows(c):
    return {r["account_id"]: r for r in c.post(f"{Q14}/query", json={"cond": {}}).json()["sheets"]["sheet1"]["rows"]}


def _acct(db, account_id: str) -> IfAccount:
    with db() as s:
        return s.scalars(select(IfAccount).where(IfAccount.account_id == account_id)).one()


def test_s0114_definition_and_query_never_leaks_key_material(admin, db):  # 01 5.14 열 + "원문은 저장하지 않고"
    d = admin.get(f"{Q14}/def").json()["def"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "상대시스템", "연동방향", "계정ID", "인증키(끝 4자리)", "상대 주소", "허용 인터페이스", "유효시작일", "유효종료일", "사용", "발급자", "발급일시",
        "최종사용일시"]
    assert [a["label"] for a in d["actions"]] == ["인증키 발급", "인증키 입력", "키 폐기"]
    assert next(a for a in d["actions"] if a["id"] == "input_key")["params"][0]["type"] == "password"
    raw = admin.post(f"{Q14}/query", json={"cond": {}})
    rows = raw.json()["sheets"]["sheet1"]["rows"]
    assert {"erp-to-pms", "pms-to-erp"} <= {r["account_id"] for r in rows}
    for banned in ("key_hash", "key_enc", "prev_key_enc"):
        assert banned not in raw.text
    recv = next(r for r in rows if r["account_id"] == "erp-to-pms")
    assert recv["direction_cd_nm"] == "받음" and "IF-PMS-01" in recv["allowed_if"]


def test_s0114_issue_key_shown_once_with_hint_and_audit(admin, db):  # 01 5.14 인증키 발급: 한 번만 보여 준다
    acct = _acct(db, "erp-to-pms")
    r = _act(admin, Q14, "issue_key", [{"acct_seq": acct.acct_seq}], {"overlap_min": 10})
    assert r.status_code == 200, r.text
    body = r.json()
    raw_key = body["show"][0]["value"]
    assert body["show"][0]["copy"] is True and len(raw_key) >= 20 and "한 번만" in body["message"]
    assert raw_key not in json.dumps(body["result"])  # 원문은 show에만 있다
    stored = _acct(db, "erp-to-pms")
    assert stored.key_hint == raw_key[-4:] and stored.prev_key_enc is None  # 처음 발급은 겹침이 없다
    assert stored.issued_by is not None and stored.issued_at is not None
    assert raw_key not in admin.post(f"{Q14}/query", json={"cond": {}}).text
    assert _acct_rows(admin)["erp-to-pms"]["key_hint"] == raw_key[-4:]
    audit = [a for a in _audits(db, "연동키발급") if a.target_label == "erp-to-pms"][-1]
    assert raw_key not in (audit.before_val or "") + (audit.after_val or "") and json.loads(audit.after_val)["work"] == "발급"
    # 저장된 서명 키가 이 인증키에서 나온 것이다(HMAC 서명 키 유도, 7.9절)
    assert accounts_sign_key(stored) == derive_sign_key(raw_key)


def accounts_sign_key(acct):
    from plant_common.integration import accounts

    return accounts.sign_keys_for_verify(acct)[0]


def test_s0114_reissue_overlap_window_and_zero_overlap(admin, db):  # 01 5.14 겹침 시간 0~60분, 기본 10분
    acct = _acct(db, "erp-to-pms")
    first = _act(admin, Q14, "issue_key", [{"acct_seq": acct.acct_seq}], {}).json()["show"][0]["value"]
    before = clock.now()
    r = _act(admin, Q14, "issue_key", [{"acct_seq": acct.acct_seq}], {})  # 겹침을 안 주면 기본 10분
    second = r.json()["show"][0]["value"]
    assert second != first and r.json()["result"]["overlap_min"] == 10
    stored = _acct(db, "erp-to-pms")
    assert stored.prev_key_enc is not None
    assert timedelta(minutes=9) < stored.prev_valid_until - before < timedelta(minutes=11)
    from plant_common.integration import accounts

    with db() as s:
        keys = accounts.sign_keys_for_verify(s.get(IfAccount, acct.acct_seq))
    assert derive_sign_key(second) in keys and derive_sign_key(first) in keys  # 겹침 동안 옛 키도 받는다
    r = _act(admin, Q14, "issue_key", [{"acct_seq": acct.acct_seq}], {"overlap_min": 0})  # 새었다고 의심: 바로 버린다
    third = r.json()["show"][0]["value"]
    stored = _acct(db, "erp-to-pms")
    assert stored.prev_key_enc is None and stored.prev_valid_until is None
    with db() as s:
        keys = accounts.sign_keys_for_verify(s.get(IfAccount, acct.acct_seq))
    assert keys == [derive_sign_key(third)]
    assert json.loads([a for a in _audits(db, "연동키발급") if a.target_label == "erp-to-pms"][-1].after_val)["work"] == "재발급"


def test_s0114_overlap_range_is_validated(admin, db):
    acct = _acct(db, "erp-to-pms")
    _act(admin, Q14, "issue_key", [{"acct_seq": acct.acct_seq}], {})
    for bad in (-1, 61):
        r = _act(admin, Q14, "issue_key", [{"acct_seq": acct.acct_seq}], {"overlap_min": bad})
        assert r.status_code == 422, bad
    assert _act(admin, Q14, "issue_key", [{"acct_seq": acct.acct_seq}], {"overlap_min": 60}).status_code == 200


def test_s0114_issue_only_for_receiving_and_input_only_for_sending(admin, db):  # 5.14: 받음 발급, 보냄 입력
    recv, send = _acct(db, "erp-to-pms"), _acct(db, "pms-to-erp")
    assert _act(admin, Q14, "issue_key", [{"acct_seq": send.acct_seq}], {}).status_code == 409
    assert _act(admin, Q14, "input_key", [{"acct_seq": recv.acct_seq}], {"auth_key": "erp-issued-key-0123456789abcdef"}).status_code == 409
    assert _act(admin, Q14, "issue_key", [], {}).status_code == 422  # 한 행을 골라야 한다


def test_s0114_input_key_password_never_echoed_and_audited_without_it(admin, db):  # 01 5.14 인증키 입력
    send = _acct(db, "pms-to-erp")
    secret = "erp-issued-key-0123456789abcdef"
    r = _act(admin, Q14, "input_key", [{"acct_seq": send.acct_seq}], {"auth_key": secret})
    assert r.status_code == 200 and secret not in r.text
    stored = _acct(db, "pms-to-erp")
    assert stored.key_hint == secret[-4:] and stored.key_enc is not None and stored.key_hash != secret
    audit = [a for a in _audits(db, "연동키발급") if a.target_label == "pms-to-erp"][-1]
    assert secret not in (audit.before_val or "") + (audit.after_val or "") + (audit.reason or "")
    again = _act(admin, Q14, "input_key", [{"acct_seq": send.acct_seq}], {"auth_key": secret})  # 같은 키는 바꾸지 않는다
    assert again.json()["result"]["changed"] is False
    assert _act(admin, Q14, "input_key", [{"acct_seq": send.acct_seq}], {"auth_key": "짧다"}).status_code == 422
    assert _act(admin, Q14, "input_key", [{"acct_seq": send.acct_seq}], {}).status_code == 422  # 필수


def test_s0114_revoke_key(admin, db):  # 01 5.14 키 폐기 + 감사 기록 연동키폐기
    recv = _acct(db, "erp-to-pms")
    assert _act(admin, Q14, "revoke_key", [{"acct_seq": recv.acct_seq}], {}).status_code == 409  # 폐기할 키가 없다
    _act(admin, Q14, "issue_key", [{"acct_seq": recv.acct_seq}], {})
    r = _act(admin, Q14, "revoke_key", [{"acct_seq": recv.acct_seq}], {})
    assert r.status_code == 200
    stored = _acct(db, "erp-to-pms")
    assert stored.key_enc is None and stored.key_hash is None and stored.key_hint is None
    assert [a for a in _audits(db, "연동키폐기") if a.target_label == "erp-to-pms"]
    assert _acct_rows(admin)["erp-to-pms"]["key_hint"] is None


def test_s0114_buttons_are_sysadmin_only(db, make_user, login_as):
    with db() as s:
        grant_menu(s, "PMO", "SET11")
    make_user("ifp3", ["PMO"])
    c = login_as("ifp3")
    acct = _acct(db, "erp-to-pms")
    assert all(a["id"] not in ("issue_key", "input_key", "revoke_key") for a in c.get(f"{Q14}/def").json()["def"]["actions"])
    assert _act(c, Q14, "issue_key", [{"acct_seq": acct.acct_seq}], {}).status_code == 403
    assert _acct(db, "erp-to-pms").key_hint is None


def test_s0114_accounts_cannot_use_screen_api_and_sheet_is_read_only(admin):  # 5.14 읽기 전용 표(저장 없음)
    assert admin.post(f"{Q14}/save", json={"head": None, "sheets": {"sheet1": []}}).status_code == 403
    assert admin.post(f"{Q14}/delete", json={"key": {"acct_seq": 1}}).status_code == 403

