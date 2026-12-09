"""04 5.4 04-04 연동문서이력조회, 5.5 04-05 연동작성건조회, 7.9 이력 조회, 8.1·8.3 권한(본문 없음·제목 열 없음·접속 IP 열 없음).
시연 사람: 임수빈(090011) 결재관리자, 서동민(120015) 시스템관리자, 윤가영(110008) 보안감사, 김도윤(150012) 일반."""

from __future__ import annotations

import io
import json
import uuid
from datetime import datetime

import httpx
from openpyxl import load_workbook
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from gw.modules.ap.models import ApDoc, ApViewLog
from gw.modules.ex.models import ExDraft
from gw.modules.sy.models import SyProgUseLog
from tests.ifhelp import signed_post

from . import samples as sm
from .conftest import token_of
from .flow import alerts, completed, make_submitted, peer, reply_body

P4, P5 = "/api/v1/gw/ex/04-04", "/api/v1/gw/ex/04-05"
ADM, SYS, AUD, GEN = "090011", "120015", "110008", sm.KIM


def ok(r, status=200):
    assert r.status_code == status, f"{r.status_code} {r.text[:700]}"
    return r.json()


def cond4(**kw):
    return {"submitted_from": "2026-01-01", "submitted_to": "2027-01-18", **kw}


def q4(c, **kw):
    return ok(c.post(f"{P4}/query", json={"cond": cond4(**kw)}))


def rows4(c, **kw):
    return q4(c, **kw)["sheets"]["links"]["rows"]


# ---------------------------------------------------------------- 8.1 권한과 정의


def test_811_permissions(demo_client):  # 8.1: 04-04·04-05는 결재관리자 RW, 보안감사 R, 시스템관리자 r, 일반 사원 —
    for pid in ("04-04", "04-05"):
        for emp, rw in ((ADM, True), (AUD, False), (SYS, False)):
            d = ok(demo_client(emp).get(f"/api/v1/gw/ex/{pid}/def"))
            assert d["auth"]["can_read"] is True and d["auth"]["can_rw"] is rw, (pid, emp)
        assert demo_client(GEN).get(f"/api/v1/gw/ex/{pid}/def").status_code == 403


def test_54_def_no_link_to_03_04_and_resend_buttons(demo_client):  # 5.4 규칙 ①⑤: 03-04로 가는 링크가 없고 재발송·취소 버튼이 없다. Jump는 01-21·01-22·04-05
    d = ok(demo_client(SYS).get(f"{P4}/def"))["def"]  # Jump는 도착 화면의 읽기 권한이 있는 사람에게만 보인다(시스템관리자는 01-21·01-22를 읽는다)
    assert [j["target"] for j in d["jumps"]] == ["01-21", "01-22", "04-05"] and d.get("actions", []) == []
    assert "04-05" in [j["target"] for j in ok(demo_client(ADM).get(f"{P4}/def"))["def"]["jumps"]]
    assert [t["label"] for t in d["tabs"]] == ["연동 문서", "이벤트", "회신", "회차"]
    names = {c["name"] for sh in d["sheets"] for c in sh["columns"]}
    assert not names & {"comment", "body", "view_url", "token", "attach"}
    assert [c["name"] for c in d["cond"]][:2] == ["submitted_from", "submitted_to"]
    assert next(c for c in d["cond"] if c["name"] == "submitted_from")["required"] is True


def test_54_period_required(demo_client):  # 5.4 조회조건 상신 기간★
    r = demo_client(ADM).post(f"{P4}/query", json={"cond": {"submitted_from": "2026-01-01"}})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "cond"


# ---------------------------------------------------------------- 5.4 조회


def test_54_rows_badges_and_columns(demo_client, two_rounds):  # 5.4 시트 [연동 문서]·건수 배지 + 7.13 (04-04 견본): 회차 2 완료 5/5 확정성공, 회차 1 반려 3/3, 문서번호 미부여
    c = demo_client(ADM)
    b1, b2 = two_rounds
    d = q4(c)
    assert d["head"] == {"n_all": 2, "n_run": 0, "n_done": 1, "n_closed": 1, "n_gap": 0, "n_gap1": 0, "n_gap2": 0, "n_gap3": 0, "n_gap4": 0, "n_gap5": 0}
    rows = {r["doc_id"]: r for r in d["sheets"]["links"]["rows"]}
    r2, r1 = rows[b2["doc_id"]], rows[b1["doc_id"]]
    assert [x["appr_round"] for x in d["sheets"]["links"]["rows"]] == [2, 1]  # 상신 일시 내림차순
    assert (r2["doc_kind_cd"], r2["erp_doc_no"], r2["link_state_nm"], r2["events"], r2["notify_state_nm"], r2["last_reply_kind_nm"], r2["confirmed_at"]) == (
        "ApprovalReqPMS", "PUApproReq202611160002", "완료", "5 / 5", "성공", "확정성공", "2026-11-19")
    assert r2["doc_no"].startswith("PPR-2026-") and r2["title"] == "구매품의_구매팀_PUApproReq202611160002" and r2["gaps"] is None
    assert r2["drafter"] == "이하늘 사원 / 구매팀" or r2["drafter"].startswith("이하늘") and r2["drafter"].endswith("/ 구매팀")
    assert r2["form_name_snap"] == "프로젝트 구매품의서(연동)" and r2["sec_grade_nm"] == "대외비" and r2["last_reply_at"] == "2026-11-19T10:02:41"
    assert (r1["link_state_nm"], r1["events"], r1["doc_no"], r1["last_reply_kind"], r1["badge"]) == ("반려", "3 / 3", "미부여", None, None)
    assert q4(c, submitted_from="2027-01-01")["head"]["n_all"] == 0


def test_54_filters(demo_client, two_rounds):  # 5.4 조회조건: 문서 종류·ERP 문서 번호·결재 문서 ID·문서번호·연동문서상태·ERP 처리 결과(회신 없음 포함)·통지상태
    c = demo_client(ADM)
    b1, b2 = two_rounds
    ids = lambda **kw: [r["doc_id"] for r in rows4(c, **kw)]  # noqa: E731
    assert ids(erp_doc_no="PUApproReq2026") == [b2["doc_id"], b1["doc_id"]] and ids(erp_doc_no="nope") == []
    assert ids(doc_id=b1["doc_id"]) == [b1["doc_id"]]
    assert ids(doc_no="PPR-2026") == [b2["doc_id"]]
    with_code = code
    assert ids(link_state=with_code("4508", "반려")) == [b1["doc_id"]]
    assert ids(reply_result="회신 없음") == [b1["doc_id"]] and ids(reply_result="확정성공") == [b2["doc_id"]] and ids(reply_result="확정취소") == []
    assert ids(notify_state=with_code("4507", "성공")) == [b2["doc_id"], b1["doc_id"]] and ids(notify_state=with_code("4507", "실패")) == []


def test_54_map_filter_by_doc_kind(demo_client, two_rounds, db):  # 5.4 조회조건 문서 종류(04-01의 행)
    from gw.modules.ex.models import ExDocMap

    with db() as s:
        pj = s.scalars(select(ExDocMap.map_seq).where(ExDocMap.doc_kind_cd == "PjtBudget")).one()
        pur = s.scalars(select(ExDocMap.map_seq).where(ExDocMap.doc_kind_cd == "ApprovalReqPMS")).one()
    c = demo_client(ADM)
    assert rows4(c, map_seq=pj) == [] and len(rows4(c, map_seq=pur)) == 2


# ---------------------------------------------------------------- 어긋남 판정 (5.4 표)


def reject_doc(post, db, app, demo_client):
    peer(app, lambda req: httpx.Response(409, json={"result": "error", "code": "conflict", "message": "만료"}))
    return make_submitted(post, db, demo_client)


def gaps_of(c, doc_id, **kw):
    return next(r for r in rows4(c, **kw) if r["doc_id"] == doc_id)["gaps"]


def test_54_gap_erp_rejected(demo_client, post, db, app):  # 5.4 어긋남 `ERP 거절로 닫힘`: 연동문서상태 ERP거절(안내: 기안자가 ERP에서 다시 [결재상신])
    d = reject_doc(post, db, app, demo_client)
    clock.set_frozen(datetime(2026, 11, 19, 9, 0))
    c = demo_client(ADM)  # 로그인은 시계를 옮긴 뒤에(세션 유효 시간이 시계를 따른다)
    assert gaps_of(c, d["doc_id"]) == "ERP 거절로 닫힘"
    assert q4(c)["head"]["n_gap3"] == 1 and q4(c)["head"]["n_gap"] == 1
    assert [r["doc_id"] for r in rows4(c, gap_only=True)] == [d["doc_id"]] and rows4(c, gap_kind="확정취소") == []
    assert [r["doc_id"] for r in rows4(c, gap_kind="ERP 거절로 닫힘")] == [d["doc_id"]]
    assert rows4(c, link_state=code("4508", "ERP거절"))[0]["link_state_nm"] == "ERP거절"


def test_54_gap_notify_unresolved(demo_client, post, db, app):  # 5.4 어긋남 `통지 미해결`: 실패가 있거나 대기가 ex.notify_warn_min(10분) 넘음
    peer(app, lambda req: httpx.Response(503, json={"result": "error"}))
    d = make_submitted(post, db, demo_client)
    c = demo_client(ADM)
    clock.set_frozen(datetime(2026, 11, 18, 9, 25))  # 대기 5분
    assert gaps_of(c, d["doc_id"]) is None
    clock.set_frozen(datetime(2026, 11, 18, 9, 31))  # 대기 11분
    assert gaps_of(c, d["doc_id"]) == "통지 미해결"


def test_54_gap_done_without_reply_and_fail_open_and_cancel(demo_client, post, db, app, client):  # 5.4 어긋남 `완료인데 회신 없음`(2시간)·`확정실패 미해결`(24시간)·`확정취소`
    d = completed(post, db, app, demo_client)
    clock.set_frozen(datetime(2026, 11, 19, 11, 0))
    c = demo_client(ADM)
    assert gaps_of(c, d["doc_id"]) is None  # 완료 1시간
    clock.set_frozen(datetime(2026, 11, 19, 12, 3))
    c = demo_client(ADM)
    assert gaps_of(c, d["doc_id"]) == "완료인데 회신 없음"
    f = dict(reply_kind="확정실패", reason="거래중지", erp_status="결재중", confirm_name=None, confirmed_at=None, confirmer_emp_no=None, confirmer_name=None, result=None)
    clock.set_frozen(datetime(2026, 11, 19, 12, 10))
    signed_post(client, "/gw/approval-results", reply_body(d["doc_id"], **f), request_id=str(uuid.uuid4()))
    assert gaps_of(c, d["doc_id"]) is None
    clock.set_frozen(datetime(2026, 11, 20, 12, 11))
    c = demo_client(ADM)
    assert gaps_of(c, d["doc_id"]) == "확정실패 미해결"
    signed_post(client, "/gw/approval-results", reply_body(d["doc_id"], reply_serl=2, reply_kind="확정취소", reason="철회", erp_status="상신전",
                confirm_name=None, confirmed_at=None, confirmer_emp_no=None, confirmer_name=None, result=None, canceled_at="2026-11-20T12:11:00",
                canceled_by_name="이하늘"), request_id=str(uuid.uuid4()))
    assert gaps_of(c, d["doc_id"]) == "확정취소"


# ---------------------------------------------------------------- 8.1·8.3 열 숨김


def test_83_sysadmin_sees_no_title_column(demo_client, two_rounds):  # 5.4 ②·8.1: 시스템관리자에게는 제목 열이 없다(API가 열을 싣지 않는다), 결재관리자·보안감사에게는 보인다
    b1, b2 = two_rounds
    s = q4(demo_client(SYS))["sheets"]["links"]
    assert "title" not in {c["name"] for c in s["columns"]} and all("title" not in r for r in s["rows"]) and len(s["rows"]) == 2
    for emp in (ADM, AUD):
        r = rows4(demo_client(emp))
        assert all(x["title"] == "구매품의_구매팀_PUApproReq202611160002" for x in r)


def test_83_controlled_grade_title_masked_without_clearance(demo_client, two_rounds, db):  # 5.4 ②: 통제기술이며 01 grade_cleared가 거짓이면 `***`
    b1, b2 = two_rounds
    with db() as s:
        s.scalars(select(ApDoc).where(ApDoc.doc_id == b2["doc_id"])).one().sec_grade = code("1508", "통제기술", session=s)
    r = {x["doc_id"]: x for x in rows4(demo_client(AUD))}
    assert r[b2["doc_id"]]["title"] == "***" and r[b1["doc_id"]]["title"] != "***"


def test_83_no_body_comment_or_attach_anywhere(demo_client, two_rounds):  # 5.4 ③·8.3: 의견·본문·첨부는 어느 탭에도 없다. 이벤트 탭은 "의견 실음"만
    c = demo_client(ADM)
    b1, b2 = two_rounds
    row = next(r for r in rows4(c) if r["doc_id"] == b2["doc_id"])
    d = ok(c.post(f"{P4}/query", json={"cond": cond4(), "from": "links", "key": {"link_seq": row["link_seq"]}}))
    assert set(d["sheets"]) == {"events", "replies", "rounds"} and d["head"] is None
    ev = d["sheets"]["events"]["rows"]
    assert [e["event_kind_nm"] for e in ev] == ["상신", "협조", "승인", "전결", "완료"] and [e["event_serl"] for e in ev] == [1, 2, 3, 4, 5]
    assert [e["comment_sent_yn"] for e in ev] == [True, True, True, True, False]
    text = json.dumps(d, ensure_ascii=False)
    assert "전결합니다." not in text and "승인합니다" not in text and "comment\"" not in text and "view_url" not in text


def test_54_events_replies_rounds_tabs(demo_client, two_rounds, client, db):  # 5.4 탭 [이벤트]·[회신](늦은 작은 순번 포함, 반영 ☐)·[회차](작성 건 회차 포함)
    b1, b2 = two_rounds
    clock.set_frozen(datetime(2026, 11, 19, 11, 0))
    c = demo_client(ADM)
    signed_post(client, "/gw/approval-results", reply_body(b2["doc_id"], reply_serl=3), request_id=str(uuid.uuid4()))
    f = dict(reply_kind="확정실패", reason="거래중지", erp_status="결재중", confirm_name=None, confirmed_at=None, confirmer_emp_no=None, confirmer_name=None, result=None)
    signed_post(client, "/gw/approval-results", reply_body(b2["doc_id"], reply_serl=2, **f), request_id=str(uuid.uuid4()))  # 늦게 온 작은 순번
    row = next(r for r in rows4(c) if r["doc_id"] == b2["doc_id"])
    d = ok(c.post(f"{P4}/query", json={"cond": cond4(), "from": "links", "key": {"link_seq": row["link_seq"]}}))
    rp = d["sheets"]["replies"]["rows"]
    assert [(x["reply_serl"], x["recv_no"], x["reply_kind_nm"], x["applied_yn"]) for x in rp] == [
        (1, 1, "확정성공", True), (2, 1, "확정실패", False), (3, 1, "확정성공", True)]
    assert "확정명 구매품의확정" in rp[0]["result_text"] and "확정자 배성훈" in rp[0]["result_text"] and rp[1]["reason"] == "거래중지"
    post_ = ok(c.post(f"{P4}/query", json={"cond": cond4(), "from": "links", "key": {"link_seq": row["link_seq"]}}))
    assert [(x["appr_round"], x["link_state_nm"], x["last_reply_kind_nm"]) for x in post_["sheets"]["rounds"]["rows"]] == [(1, "반려", None), (2, "완료", "확정성공")]


def test_54_rounds_tab_includes_draft_only_round(demo_client, two_rounds, post):  # 5.4 탭 [회차]: 결재 문서가 되지 못한 작성 건 회차도 작성 건 번호·상태로 보인다
    assert post({**sm.pur_pms(), "appr_round": 3}).status_code == 200
    c = demo_client(ADM)
    row = rows4(c)[0]
    d = ok(c.post(f"{P4}/query", json={"cond": cond4(), "from": "links", "key": {"link_seq": row["link_seq"]}}))
    last = d["sheets"]["rounds"]["rows"][-1]
    assert last["appr_round"] == 3 and last["doc_id"] is None and last["draft_status_nm"] == "작성중" and last["draft_no"]


def test_54_query_logs_program_use_not_view_log(demo_client, two_rounds, db):  # 5.4 규칙 ④·7.9: 조회는 01 프로그램 사용 기록에 남고, 03 열람 이력(ap_view_log)에는 남지 않는다
    c = demo_client(ADM)
    with db() as s:
        v0 = len(s.scalars(select(ApViewLog)).all())
        u0 = len(s.scalars(select(SyProgUseLog)).all())
    q4(c)
    with db() as s:
        assert len(s.scalars(select(ApViewLog)).all()) == v0
        logs = s.scalars(select(SyProgUseLog).order_by(SyProgUseLog.used_at.desc(), SyProgUseLog.log_seq.desc())).all()
        assert len(logs) > u0 and logs[0].row_count >= 2


def test_54_excel_function_and_links_sheet_only(demo_client, two_rounds):  # 5.4 버튼 엑셀(기능권한 EX.EXPORT: 결재관리자·보안감사). 시트 [연동 문서]만
    for emp in (ADM, AUD):
        r = demo_client(emp).get(f"{P4}/excel", params=cond4())
        assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
        wb = load_workbook(io.BytesIO(r.content))
        assert wb.sheetnames == ["연동 문서"] and wb.active.max_row == 3
        text = " ".join(str(c.value) for row in wb.active.iter_rows() for c in row if c.value is not None)
        assert "PUApproReq202611160002" in text and "확정성공" in text
    assert demo_client(SYS).get(f"{P4}/excel", params=cond4()).status_code == 403


def test_54_jumps(demo_client, two_rounds):  # 5.4 버튼: Jump [연동대기열조회](01-21, 고른 문서의 IF-GW-03 연동 키)·[연동내역조회](01-22, 같은 키)·[연동작성건조회](04-05, 같은 ERP 문서)
    c = demo_client(SYS)
    b1, b2 = two_rounds
    row = next(r for r in rows4(c) if r["doc_id"] == b2["doc_id"])
    q = ok(c.post(f"{P4}/jump/to_queue", json={"rows": [row]}))
    assert q["program_id"] == "01-21" and q["cond"]["if_no"] == "IF-GW-03" and q["cond"]["if_key"] == b2["doc_id"] and q["cond"]["direction"].startswith("1515")
    lg = ok(c.post(f"{P4}/jump/to_log", json={"rows": [row]}))
    assert lg["program_id"] == "01-22" and lg["cond"]["if_key"] == b2["doc_id"]
    dr = ok(c.post(f"{P4}/jump/to_drafts", json={"rows": [row]}))
    assert dr["program_id"] == "04-05" and dr["cond"]["erp_doc_no"] == "PUApproReq202611160002"
    assert c.post(f"{P4}/jump/to_queue", json={"rows": []}).status_code == 422


# ================================================================ 04-05


def cond5(**kw):
    return {"received_from": "2026-11-01", "received_to": "2026-12-31", **kw}


def q5(c, **kw):
    return ok(c.post(f"{P5}/query", json={"cond": cond5(**kw)}))["sheets"]


def test_55_def_and_period_required(demo_client):  # 5.5 구역: 버튼 [작성 건 취소](기능 EX.DRAFT.CANCEL), 조회조건 받은 기간★, 탭 [작성 건]·[주소 열기 기록]·[받기 거절]
    d = ok(demo_client(ADM).get(f"{P5}/def"))["def"]
    assert [a["id"] for a in d["actions"]] == ["cancel"] and d["actions"][0]["params"][0]["name"] == "reason"
    assert [t["label"] for t in d["tabs"]] == ["작성 건", "주소 열기 기록", "받기 거절"]
    assert [c["name"] for c in d["cond"]][:2] == ["received_from", "received_to"]
    names = {c["name"] for sh in d["sheets"] for c in sh["columns"]}
    assert not names & {"token", "token_hash", "body", "body_json", "attach_group_seq"}
    assert demo_client(ADM).post(f"{P5}/query", json={"cond": {"received_from": "2026-11-01"}}).status_code == 422
    assert [a["id"] for a in ok(demo_client(SYS).get(f"{P5}/def"))["def"].get("actions", [])] == []  # 읽기 전용은 버튼이 빠진다


def seed_drafts(post, demo_client):
    """7.13 시험 seed 사례 (2): 황지민이 남의 로그인에서 연 작성 건 + 이하늘의 작성 건 + 매핑 없는 거절."""
    clock.set_frozen(datetime(2026, 12, 8, 16, 2, 40))
    r = post(sm.slip()).json()
    no, tok = r["draft_no"], token_of(r)
    clock.set_frozen(datetime(2026, 12, 8, 16, 2, 42))
    o = demo_client(sm.JO).post(f"/api/v1/gw/ex/compose/{no}/open", json={"token": tok})
    assert o.status_code == 403  # 다른사람
    clock.set_frozen(datetime(2026, 12, 8, 16, 5))
    assert post(sm.pur_pms()).status_code == 200
    assert post({**sm.pur_pms(), "doc_kind_cd": "NoSuchKind"}).status_code == 422
    return no, tok


def test_55_query_rows_tabs_and_no_token(demo_client, post):  # 5.5 시트 [작성 건]·[주소 열기 기록]·[받기 거절] + 8.3: 토큰·토큰 해시는 어느 열에도 없다
    no, tok = seed_drafts(post, demo_client)
    c = demo_client(ADM)
    s = q5(c)
    by = {r["draft_no"]: r for r in s["drafts"]["rows"]}
    r = by[no]
    assert (r["doc_kind_cd"], r["erp_doc_no"], r["appr_round"], r["status_nm"], r["open_deny_cnt"], r["token_issue_cnt"]) == ("Slip", "20270115-0012", 1, "작성중", 1, 1)
    assert r["drafter"].startswith("황지민") and r["draft_dept_cd"] == "D120" and r["expires_at"] == "2026-12-08T16:32:40" and r["submitted_at"] is None
    assert len(by) == 2
    op = s["opens"]["rows"]
    assert [(x["result_nm"], x["who"], x["client_ip"]) for x in op] == [("다른사람", "조현우 / 140019", "testclient")] and len(op[0]["session_hash"]) == 12
    rj = s["rejects"]["rows"]
    assert len(rj) == 1 and rj[0]["reason_cd_nm"] == "문서종류없음" and rj[0]["doc_kind_cd"] == "NoSuchKind" and rj[0]["http_status"] == 422
    assert tok not in json.dumps(s, ensure_ascii=False) and "token_hash" not in json.dumps(s)


def test_55_filters(demo_client, post):  # 5.5 조회조건: 문서 종류·ERP 문서 번호·작성 건 번호·기안자·작성건상태·☐거부 기록이 있는 건만
    no, _ = seed_drafts(post, demo_client)
    c = demo_client(ADM)
    assert [r["draft_no"] for r in q5(c, draft_no=no)["drafts"]["rows"]] == [no]
    assert [r["erp_doc_no"] for r in q5(c, erp_doc_no="PUAppro")["drafts"]["rows"]] == ["PUApproReq202611160002"]
    assert [r["draft_no"] for r in q5(c, drafter_emp_no=sm.HWANG)["drafts"]["rows"]] == [no]
    assert [r["draft_no"] for r in q5(c, reject_only=True)["drafts"]["rows"]] == [no]
    assert len(q5(c, status=code("4501", "작성중"))["drafts"]["rows"]) == 2 and q5(c, status=code("4501", "취소"))["drafts"]["rows"] == []
    assert q5(c, received_from="2026-12-30", received_to="2026-12-30")["drafts"]["rows"] == []


def test_55_select_draft_returns_its_open_log_only(demo_client, post):  # 5.5: 작성 건을 고르면 그 작성 건의 주소 열기 기록만 다시 받는다
    no, _ = seed_drafts(post, demo_client)
    c = demo_client(ADM)
    row = next(r for r in q5(c)["drafts"]["rows"] if r["draft_no"] == no)
    d = ok(c.post(f"{P5}/query", json={"cond": cond5(), "from": "drafts", "key": {"draft_seq": row["draft_seq"]}}))
    assert set(d["sheets"]) == {"opens"} and len(d["sheets"]["opens"]["rows"]) == 1
    other = next(r for r in q5(c)["drafts"]["rows"] if r["draft_no"] != no)
    assert ok(c.post(f"{P5}/query", json={"cond": cond5(), "from": "drafts", "key": {"draft_seq": other["draft_seq"]}}))["sheets"]["opens"]["rows"] == []


def test_83_sysadmin_has_no_ip_column(demo_client, post):  # 5.5 규칙 ①·8.1: 시스템관리자에게는 [주소 열기 기록]의 접속 IP가 없다. 보안감사에게는 있다
    seed_drafts(post, demo_client)
    s = q5(demo_client(SYS))["opens"]
    assert "client_ip" not in {c["name"] for c in s["columns"]} and all("client_ip" not in r for r in s["rows"]) and len(s["rows"]) == 1
    assert q5(demo_client(AUD))["opens"]["rows"][0]["client_ip"] == "testclient"
    assert len(q5(demo_client(SYS))["drafts"]["rows"]) == 2  # 작성 건 자체는 보인다


def test_55_cancel_action(demo_client, post, db):  # 5.5 규칙 ②·4.2: [작성 건 취소] 결재관리자(2단계 인증 세션)·기능 EX.DRAFT.CANCEL·`작성중`만·사유 필수 → 토큰 지움·EX-DRAFT-CANCELED(기안자·보안감사)
    no, tok = seed_drafts(post, demo_client)
    c = demo_client(ADM)
    row = next(r for r in q5(c)["drafts"]["rows"] if r["draft_no"] == no)
    assert c.post(f"{P5}/actions/cancel", json={"rows": [row], "params": {}}).status_code == 422  # 사유 필수
    assert c.post(f"{P5}/actions/cancel", json={"rows": [], "params": {"reason": "x"}}).status_code == 422
    r = ok(c.post(f"{P5}/actions/cancel", json={"rows": [row], "params": {"reason": "주소가 새었다는 신고"}}))
    assert no in r["message"]
    with db() as s:
        d = s.scalars(select(ExDraft).where(ExDraft.draft_no == no)).one()
        assert code_name(d.status) == "취소" and d.token_hash is None and d.close_reason == "주소가 새었다는 신고"
    assert {u for u, _, _ in alerts(db, "EX-DRAFT-CANCELED")} == {sm.HWANG, AUD}
    again = c.post(f"{P5}/actions/cancel", json={"rows": [row], "params": {"reason": "또"}})
    assert again.status_code == 409  # 작성중만
    assert [r["status_nm"] for r in q5(c)["drafts"]["rows"] if r["draft_no"] == no] == ["취소"]


def test_55_cancel_forbidden_for_sys_and_audit_and_without_func(demo_client, post, db):  # 5.5 규칙 ②·8.2: 결재관리자가 아니면 거절(시스템관리자·보안감사는 읽기 권한), 기능 권한이 없어도 거절
    no, _ = seed_drafts(post, demo_client)
    row = next(r for r in q5(demo_client(ADM))["drafts"]["rows"] if r["draft_no"] == no)
    for emp in (SYS, AUD, GEN):
        assert demo_client(emp).post(f"{P5}/actions/cancel", json={"rows": [row], "params": {"reason": "x"}}).status_code == 403
    with db() as s:
        assert code_name(s.scalars(select(ExDraft).where(ExDraft.draft_no == no)).one().status) == "작성중"


def test_55_excel(demo_client, post):  # 5.5 버튼 엑셀(EX.EXPORT: 결재관리자·보안감사), 시트 [작성 건]만. 시스템관리자는 없음
    seed_drafts(post, demo_client)
    for emp in (ADM, AUD):
        r = demo_client(emp).get(f"{P5}/excel", params=cond5())
        assert r.status_code == 200
        wb = load_workbook(io.BytesIO(r.content))
        assert wb.sheetnames == ["작성 건"] and wb.active.max_row == 3
    assert demo_client(SYS).get(f"{P5}/excel", params=cond5()).status_code == 403
