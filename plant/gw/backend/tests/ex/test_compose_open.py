"""04 7.3 작성 화면 주소와 일회용 토큰, 7.4 화면 넘김의 판정(표의 줄마다), 5.3 응답 머리, 7.13 시험 seed 사례 (2) 남이 연 작성 주소.

`POST /api/v1/gw/ex/compose/{작성 건 번호}/open {token}`을 그룹웨어 로그인 세션(시연 사람)으로 부른다. 로그인하지 않은 호출은 `client`(쿠키 없음)다.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Invalid

from gw.modules.ap.models import ApDoc
from gw.modules.ap.submit import ap_submit
from gw.modules.ex import compose
from gw.modules.ex.drafts import draft_cancel, draft_mark_submitted
from gw.modules.ex.models import ExDraft, ExOpenLog
from gw.modules.nt.models import NtItem, NtRule
from gw.modules.og.models import OgEmp
from gw.modules.sy.models import SyUser

from . import samples as sm
from .conftest import token_of

NOW = datetime(2026, 11, 18, 9, 12, 4)
SEC = {"Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}


def opn(c, draft_no, token, **kw):
    return c.post(f"/api/v1/gw/ex/compose/{draft_no}/open", json={"token": token}, **kw)


def make_draft(post, sample=sm.pur_pms):
    r = post(sample()).json()
    return r["draft_no"], token_of(r)


def logs(db):
    with db() as s:
        return [(code_name(x.result), x.emp_no, x.draft_seq, x.client_ip, x.session_hash, x.ua_family, x.req_draft_no)
                for x in s.scalars(select(ExOpenLog).order_by(ExOpenLog.open_seq))]


def draft(db, draft_no):
    with db() as s:
        d = s.scalars(select(ExDraft).where(ExDraft.draft_no == draft_no)).one()
        return {c.key: getattr(d, c.key) for c in ExDraft.__table__.columns}


def alerts(db, rule_cd):
    """(수신자 사번, 카드 글)"""
    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == rule_cd)).one()
        rows = s.execute(select(SyUser.user_id, NtItem.card_json, NtItem.dedup_key).join(SyUser, SyUser.user_seq == NtItem.recipient_user_seq)
                         .where(NtItem.rule_seq == rule.rule_seq).order_by(NtItem.item_seq)).all()
        return [(u, c, k) for u, c, k in rows]


# ---------------------------------------------------------------- 7.4 #7 성공 → 03 임시저장(연동) → 03 상신


def test_74_7_success_creates_03_draft_and_uses_token(post, db, demo_client):  # 7.4 #7: 토큰 사용 → 03 doc_create_from_draft → doc_seq 저장 → 200 {redirect}
    clock.set_frozen(NOW)
    no, tok = make_draft(post)
    c = demo_client(sm.LEE)
    r = opn(c, no, tok)
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["result"] == "성공" and b["created"] is True
    d = draft(db, no)
    assert b["redirect"] == b["compose_url"] == f"/approval/compose/{d['doc_seq']}" and b["doc_seq"] == d["doc_seq"]
    assert d["token_hash"] is None and d["token_void_reason"] == "사용" and d["token_used_at"] == NOW  # 해시를 지운다
    assert code_name(d["status"]) == "작성중"  # 문서가 만들어져도 작성 건은 상신될 때까지 작성중
    with db() as s:
        doc = s.get(ApDoc, d["doc_seq"])
        assert code_name(doc.origin_kind) == "연동" and doc.draft_seq == d["draft_seq"] and doc.drafter_emp_no == sm.LEE
        assert code_name(doc.status) == "임시저장" and doc.doc_id is None and doc.amount == 168300000
        assert doc.title == "구매품의_구매팀_PUApproReq202611160002" and code_name(doc.sec_grade) == "대외비"
    assert [x[0] for x in logs(db)] == ["성공"]
    res, emp, seq, ip, shash, ua, req_no = logs(db)[0]
    assert emp == sm.LEE and seq == d["draft_seq"] and ip == "testclient" and len(shash) == 12 and req_no == no


def test_53_draft_get_has_erp_strip_and_comment_defaults(post, db, demo_client, put_env):  # 03 5.3 연동 띠: 연 작성 화면의 `GET ap/drafts/{doc_seq}`에 `erp`(ERP 문서 정보, 본문·토큰 없음)와 `comment_defaults`
    clock.set_frozen(NOW)
    no, tok = make_draft(post)
    c = demo_client(sm.LEE)
    doc_seq = opn(c, no, tok).json()["doc_seq"]
    put_env("ap.submit_comment_default", "상신 문구 시험")
    r = c.get(f"/api/v1/gw/ap/drafts/{doc_seq}")
    assert r.status_code == 200, r.text
    b = r.json()
    d = draft(db, no)
    assert b["origin_kind"] == "연동" and b["usable"] is True and b["submit_deadline"]
    e = b["erp"]
    assert set(e) == {"draft_no", "status", "doc_kind_cd", "doc_kind_name", "erp_doc_no", "appr_round", "amount", "expires_at", "submit_deadline"}
    assert e["draft_no"] == no and e["status"] == "작성중" and e["erp_doc_no"] == "PUApproReq202611160002" and e["appr_round"] == 2
    assert e["doc_kind_name"] and e["doc_kind_cd"] == d["doc_kind_cd"] and float(e["amount"]) == 168300000
    assert e["submit_deadline"] == b["submit_deadline"] and e["expires_at"]
    assert "body" not in e and "token" not in str(e) and "title" not in e  # 띠에 필요한 것만
    assert b["ref_docs"] == [] and b["refs"] == []
    assert b["comment_defaults"] == {"submit": "상신 문구 시험", "approve": "해당 기안을 승인합니다.", "final": "전결합니다.", "coop": "검토하였습니다."}


def test_74_7_then_03_submit_passes_with_real_ex_hooks(post, db, demo_client):  # 7.4 #7 뒤 7.5 상신 직전 검사: 가짜 없이 실제 ex_draft_get·ex_draft_check로 03 ap_submit까지 통과(뒤 묶음 이후에는 ex_emit도 실제로 불려 작성 건이 닫힌다)
    clock.set_frozen(NOW)
    no, tok = make_draft(post)
    assert opn(demo_client(sm.LEE), no, tok).status_code == 200
    clock.set_frozen(datetime(2026, 11, 18, 9, 20, 11))  # 7.13 ⑥ 상신 시각
    d = draft(db, no)
    with db() as s:
        doc = s.get(ApDoc, d["doc_seq"])
        uid = s.scalars(select(SyUser.user_seq).where(SyUser.user_id == sm.LEE)).one()
        r = ap_submit(doc.doc_seq, uid, "상신합니다. 재가 바랍니다.", doc.row_ver, session=s)
        assert r["doc_id"].startswith("GW20261118-")
        assert code_name(s.get(ApDoc, d["doc_seq"]).status) == "진행"
        assert code_name(s.get(ExDraft, d["draft_seq"]).status) == "상신됨"  # 뒤 묶음이 `ex_emit('상신')`을 등록해 03 상신 트랜잭션이 작성 건을 닫는다(4.2절)
    d = draft(db, no)
    assert code_name(d["status"]) == "상신됨" and d["submitted_at"] == datetime(2026, 11, 18, 9, 20, 11) and d["token_hash"] is None


def test_74_7_reopen_is_used_with_resume_for_drafter_only(post, db, demo_client):  # 7.3 한 번만·7.4 2번: 같은 주소를 다시 열면 사용됨(410). 기안자 본인이면 임시저장 함으로 이어 쓸 길을 준다
    no, tok = make_draft(post)
    c = demo_client(sm.LEE)
    first = opn(c, no, tok).json()
    r = opn(c, no, tok)
    assert r.status_code == 410 and r.json()["code"] == "사용됨" and r.json()["message"] == "이미 연 주소입니다."
    assert r.json()["resume_url"] == "/approval/box/임시저장" and r.json()["compose_url"] == first["compose_url"]
    other = opn(demo_client(sm.JO), no, tok)  # 남에게는 문서 정보 없이 문구만
    assert other.status_code == 410 and other.json()["code"] == "사용됨" and "resume_url" not in other.json() and "doc_seq" not in other.json()
    assert [x[0] for x in logs(db)] == ["성공", "사용됨", "사용됨"]


def test_73_reissue_after_use_reopens_same_draft_doc(post, db, demo_client):  # 7.3 재발급: 탭을 닫았거나 다른 PC로 옮긴 기안자는 ERP에서 다시 누른다 → 새 토큰으로 같은 임시저장 문서가 열린다
    no, tok = make_draft(post)
    c = demo_client(sm.LEE)
    first = opn(c, no, tok).json()
    again = post(sm.pur_pms())
    assert again.json()["reissued"] is True and again.json()["draft_no"] == no
    r = opn(c, no, token_of(again.json()))
    assert r.status_code == 200 and r.json()["doc_seq"] == first["doc_seq"] and r.json()["created"] is False
    with db() as s:
        assert len(s.scalars(select(ApDoc)).all()) == 1  # 문서가 둘 생기지 않는다


def test_73_old_token_dead_after_reissue(post, db, demo_client):  # 7.3 재발급: 앞 토큰은 바로 무효(토큰불일치)
    no, tok = make_draft(post)
    new = token_of(post(sm.pur_pms()).json())
    r = opn(demo_client(sm.LEE), no, tok)
    assert r.status_code == 404 and r.json()["code"] == "주소오류"
    assert logs(db)[-1][0] == "토큰불일치"
    assert opn(demo_client(sm.LEE), no, new).status_code == 200


# ---------------------------------------------------------------- 7.4 #4 로그인


def test_74_4_login_required_keeps_token_unused(post, db, client, demo_client):  # 7.4 #4: 세션이 없으면 401 {login_url}(next에는 경로만, 토큰 없음), 토큰은 쓰지 않는다 → 로그인 뒤 같은 토큰으로 이어진다
    no, tok = make_draft(post)
    r = opn(client, no, tok)
    assert r.status_code == 401 and r.json()["code"] == "로그인필요"
    assert r.json()["login_url"] == f"/login?next=%2Fapproval%2Fcompose%2Ferp%2F{no}" and tok not in r.text
    assert draft(db, no)["token_hash"] is not None and logs(db)[0][0] == "로그인필요" and logs(db)[0][1] is None
    assert opn(demo_client(sm.LEE), no, tok).status_code == 200  # 로그인한 같은 탭의 sessionStorage 토큰으로 다시


def test_74_4_wrong_token_is_checked_before_login(post, db, client):  # 7.4 #3이 #4보다 앞: 맞지 않는 토큰으로는 로그인 화면까지 가지 않는다
    no, _ = make_draft(post)
    r = opn(client, no, "x" * 43)
    assert r.status_code == 404 and "login_url" not in r.json()


# ---------------------------------------------------------------- 7.4 #5 다른 사람 (7.13 시험 seed 사례 2)


def test_74_5_other_person_denied_logged_alerted_then_drafter_ok(post, db, demo_client):  # 7.13 (2): 황지민 전표 → 공용 PC에 조현우가 로그인 → 다른사람 403, 기록, EX-OPEN-DENIED(기안자·보안감사), 황지민이 로그인하면 같은 토큰으로 성공
    clock.set_frozen(datetime(2026, 12, 8, 16, 2, 40))
    no, tok = make_draft(post, sm.slip)
    clock.set_frozen(datetime(2026, 12, 8, 16, 2, 42))
    r = opn(demo_client(sm.JO), no, tok)
    assert r.status_code == 403 and r.json()["code"] == "다른사람" and r.json()["message"] == "지금 로그인한 사람은 이 문서의 기안자가 아닙니다."
    for secret in ("전표", "황지민", "20270115", "4620000", no, tok):  # 문서 종류·번호·기안자·금액이 보이지 않는다
        assert str(secret) not in r.text
    d = draft(db, no)
    assert d["open_deny_cnt"] == 1 and d["token_hash"] is not None and d["doc_seq"] is None
    assert logs(db)[0][:3] == ("다른사람", sm.JO, d["draft_seq"])
    mine, audit = alerts(db, "EX-OPEN-DENIED")[:1], alerts(db, "EX-OPEN-DENIED")[1:]
    assert [a[0] for a in alerts(db, "EX-OPEN-DENIED")] == [sm.HWANG, sm.YUN]  # 기안자와 보안감사(윤가영)
    assert "testclient" not in mine[0][1] and "testclient" in audit[0][1]  # 접속 IP는 보안감사 카드에만
    assert "2번" in mine[0][1] and "140019" in mine[0][1]  # 남은 허용 횟수, 연 사람(이름 / 사번)
    assert tok not in mine[0][1] + audit[0][1]  # 알림에 토큰이 없다
    clock.set_frozen(datetime(2026, 12, 8, 16, 3, 10))
    ok = opn(demo_client(sm.HWANG), no, tok)  # [로그아웃하고 다시 로그인] 뒤 같은 토큰
    assert ok.status_code == 200
    assert [x[0] for x in logs(db)] == ["다른사람", "성공"] and logs(db)[1][1] == sm.HWANG


def test_74_5_limit_voids_token(post, db, demo_client, put_env):  # 7.4 #5·7.3 기안자에게 묶임: 다른 사람이 ex.open_deny_max(3)번 열면 토큰을 폐기한다 → 기안자도 폐기됨(410)
    no, tok = make_draft(post)
    c = demo_client(sm.JO)
    for i in range(3):
        assert opn(c, no, tok).status_code == 403
    d = draft(db, no)
    assert d["open_deny_cnt"] == 3 and d["token_hash"] is None and d["token_void_reason"] == "폐기"
    last = alerts(db, "EX-OPEN-DENIED")[-1][1]
    assert "주소를 폐기했습니다" in last  # 세 번째 알림은 폐기를 알린다
    assert len(alerts(db, "EX-OPEN-DENIED")) == 6  # 열 때마다 기안자·보안감사 한 장씩(중복 키에 횟수를 붙였다)
    r = opn(demo_client(sm.LEE), no, tok)
    assert r.status_code == 410 and r.json()["code"] == "폐기됨" and r.json()["message"] == "보안을 위해 이 주소를 쓸 수 없게 했습니다."
    assert logs(db)[-1][0] == "폐기됨"
    post(sm.pur_pms())  # ERP에서 다시 [결재상신]하면 새 토큰(재발급)
    assert draft(db, no)["token_hash"] is not None


# ---------------------------------------------------------------- 7.4 #1~#3 주소·토큰, 끝난 작성 건


def test_74_1_unknown_number_and_3_wrong_token_look_the_same(post, db, client):  # 7.4 #1·#3, 5.3절: 주소오류와 토큰불일치를 같은 문장·같은 상태로(번호 유무를 알리지 않는다). 기록에는 실제 사유
    no, tok = make_draft(post)
    a = opn(client, "EX20990101-0001", tok)
    b = opn(client, no, "틀린토큰")
    c = opn(client, no, None)
    assert a.status_code == b.status_code == c.status_code == 404 and a.json() == b.json() == c.json()
    assert a.json()["message"] == "주소가 올바르지 않습니다."
    assert [x[0] for x in logs(db)] == ["주소오류", "토큰불일치", "토큰불일치"]
    assert logs(db)[0][2] is None and logs(db)[0][6] == "EX20990101-0001"  # 없는 번호도 요청한 값 그대로 남는다


def test_74_2_expired_by_time_and_status(post, db, demo_client):  # 7.4 #2: 유효 시각이 지났거나 상태가 만료 → 만료(410). 배치가 아직 안 돌아도 시각으로 판정한다
    clock.set_frozen(NOW)
    no, tok = make_draft(post)
    clock.set_frozen(NOW + timedelta(minutes=30))
    r = opn(demo_client(sm.LEE), no, tok)
    assert r.status_code == 410 and r.json()["code"] == "만료" and r.json()["message"] == "작성 유효 시각이 지났습니다."
    assert draft(db, no)["status"] == code("4501", "작성중")  # 판정은 상태를 바꾸지 않는다
    with db() as s:
        s.scalars(select(ExDraft)).one().status = code("4501", "만료")
    clock.set_frozen(NOW + timedelta(minutes=1))
    assert opn(demo_client(sm.LEE), no, tok).json()["code"] == "만료"
    assert [x[0] for x in logs(db)] == ["만료", "만료"]


def test_74_2_canceled_and_submitted(post, db, demo_client):  # 7.4 #2: 취소 → 폐기됨, 상신됨 → 사용됨
    no, tok = make_draft(post)
    no2, tok2 = make_draft(post, sm.slip)
    with db() as s:
        a = s.scalars(select(ExDraft).where(ExDraft.draft_no == no)).one()
        draft_cancel(a.draft_seq, "신고", None, session=s)
        b = s.scalars(select(ExDraft).where(ExDraft.draft_no == no2)).one()
        draft_mark_submitted(b.draft_seq, 99, session=s)
    r1, r2 = opn(demo_client(sm.LEE), no, tok), opn(demo_client(sm.HWANG), no2, tok2)
    assert (r1.status_code, r1.json()["code"]) == (410, "폐기됨") and (r2.status_code, r2.json()["code"]) == (410, "사용됨")


# ---------------------------------------------------------------- 7.4 #6 기안 가능, #0 한도, T5 넘겨짚기


def test_74_6_drafter_cannot_draft(post, db, demo_client, monkeypatch):  # 7.4 #6: 로그인한 기안자라도 `emp_can_draft`가 거짓이면 기안불가(403), 토큰은 쓰지 않는다. (로그인 조건이 기안 조건을 덮어 실제 세션으로는 거의 닿지 않아 판정을 직접 바꿔 시험한다)
    no, tok = make_draft(post, sm.slip)
    c = demo_client(sm.HWANG)
    monkeypatch.setattr(compose, "emp_can_draft", lambda emp, at=None, **k: {"ok": False, "reason": "계정 중지"})
    r = opn(c, no, tok)
    assert r.status_code == 403 and r.json()["code"] == "기안불가" and r.json()["message"] == "그룹웨어에서 기안할 수 없는 계정입니다."
    assert draft(db, no)["token_hash"] is not None and logs(db)[-1][0] == "기안불가"


def test_74_0_rate_limit_per_ip(post, db, client, put_env):  # 7.4 #0: 같은 접속 IP의 분당 요청 ≤ ex.open_rate_per_min, 넘으면 횟수초과(429). 기록에 남는다
    put_env("ex.open_rate_per_min", 3)
    no, tok = make_draft(post)
    codes = [opn(client, no, "x").status_code for _ in range(4)]
    assert codes == [404, 404, 404, 429]
    r = opn(client, no, tok)
    assert r.status_code == 429 and r.json()["code"] == "횟수초과" and "너무 많습니다" in r.json()["message"]
    clock.set_frozen(clock.now() + timedelta(seconds=61))  # 1분이 지나면 다시 받는다
    assert opn(client, no, "x").status_code == 404
    assert [x[0] for x in logs(db)].count("횟수초과") == 2


def test_74_T5_burst_alert_to_audit_once_per_10_min(post, db, client, put_env):  # 7.11 EX-OPEN-BURST·T5: 같은 IP의 주소오류·토큰불일치가 10분에 ex.open_burst_count번이면 보안감사에게 한 번
    put_env("ex.open_burst_count", 3)
    put_env("ex.open_rate_per_min", 100)
    no, _ = make_draft(post)
    for i in range(5):
        opn(client, f"EX20990101-000{i}", "x")
    a = alerts(db, "EX-OPEN-BURST")
    assert [x[0] for x in a] == [sm.YUN] and a[0][2].startswith("IP:testclient:")  # 3번째에 한 번, 같은 10분에는 더 보내지 않는다
    assert "testclient" in a[0][1] and "5건" not in a[0][1] and "3건" in a[0][1]
    clock.set_frozen(clock.now() + timedelta(minutes=11))
    for i in range(3):
        opn(client, f"EX20990101-001{i}", "x")
    assert len(alerts(db, "EX-OPEN-BURST")) == 2


# ---------------------------------------------------------------- 7.3·5.3 응답 머리, CSRF, 되돌림


def test_73_response_headers_on_open_and_shell(post, demo_client, client):  # 7.3 응답 머리·5.3 규칙 ①: open API와 화면 껍데기 모두 Referrer-Policy·Cache-Control·CSP(frame-ancestors 'none'; script-src 'self')
    no, tok = make_draft(post)
    for r in (opn(client, no, tok), opn(demo_client(sm.LEE), no, tok), opn(client, "EX20990101-0001", "x"), client.get(f"/approval/compose/erp/{no}")):
        for k, v in SEC.items():
            assert r.headers[k] == v
        assert r.headers["Content-Security-Policy"] == "frame-ancestors 'none'; script-src 'self'"


def test_74_csrf_header_required_with_session(post, db, demo_client):  # 9.2절·7.4: 세션이 있으면 CSRF 헤더가 맞아야 한다(T8). 없거나 틀리면 403, 판정하지 않고 토큰도 쓰지 않는다
    no, tok = make_draft(post)
    c = demo_client(sm.LEE)
    good = c.headers.pop("X-CSRF-Token")
    r = opn(c, no, tok)
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    assert opn(c, no, tok, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert logs(db) == [] and draft(db, no)["token_hash"] is not None
    assert opn(c, no, tok, headers={"X-CSRF-Token": good}).status_code == 200


def test_74_7_03_error_rolls_back_token_use(post, db, demo_client, monkeypatch):  # 7.4 #7: 03이 오류를 내면 토큰 사용도 되돌린다(한 트랜잭션). 토큰은 그대로 쓸 수 있다
    no, tok = make_draft(post)

    def boom(*a, **k):
        raise Invalid("문서를 만들 수 없습니다(시험).")

    monkeypatch.setattr(compose, "doc_create_from_draft", boom)
    r = opn(demo_client(sm.LEE), no, tok)
    assert r.status_code == 422 and "만들 수 없습니다" in r.json()["message"] and r.headers["Referrer-Policy"] == "no-referrer"
    d = draft(db, no)
    assert d["token_hash"] is not None and d["token_used_at"] is None and d["doc_seq"] is None
    monkeypatch.undo()
    assert opn(demo_client(sm.LEE), no, tok).status_code == 200


def test_83_open_log_never_holds_token_or_url(post, db, demo_client):  # 6.3·8.3: ex_open_log의 어느 칸에도 토큰·주소가 없다(User-Agent 전체도 남기지 않는다)
    no, tok = make_draft(post)
    opn(demo_client(sm.JO), no, tok, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/120 Safari/537.36 SECRETUA"})
    with db() as s:
        for x in s.scalars(select(ExOpenLog)):
            text = " ".join(str(getattr(x, c.key)) for c in ExOpenLog.__table__.columns)
            assert tok not in text and "SECRETUA" not in text and "#" not in text
        assert s.scalars(select(ExOpenLog.ua_family)).one() == "Chrome"
