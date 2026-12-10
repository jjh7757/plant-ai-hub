"""03 9.3 화면용 API ③ 문서: 문서 보기(열람 판정·거부 기록·커밋 뒤 404), 첨부, 처리(`If-Match`), 회수, 복사, 댓글, 열람이력, 연동맵(5.4~5.7절, 7.3·7.7절, 8.4절)."""

from __future__ import annotations

import io

from sqlalchemy import select

from gw.core import attach_view_list
from gw.modules.ap.models import ApDoc, ApViewLog
from gw.modules.ap.view import DENY_MESSAGE

from .api_helpers import *  # noqa: F401,F403


def png_bytes() -> bytes:
    from PIL import Image

    b = io.BytesIO()
    Image.new("RGB", (60, 40), "white").save(b, "PNG")
    return b.getvalue()


def vlogs(db, req_key):
    from gw.core import code_name

    with db() as s:
        return [(code_name(r.path), code_name(r.result), code_name(r.deny_reason) if r.deny_reason else None, r.doc_seq, r.relation)
                for r in s.scalars(select(ApViewLog).where(ApViewLog.req_key == req_key).order_by(ApViewLog.view_seq))]


def test_74_open_ok_headers_and_etag(login_as, db):  # 5.4 ⑤ 응답은 `Cache-Control: no-store`, 처리 요청에 실을 판(`row_ver`)은 본문과 `ETag`로
    kim = as_emp(login_as, KIM)
    g = api_general(kim, title="열람 시험")
    r = kim.get(f"{API}/docs/{g['doc_id']}", params={"from": "dash"})
    assert r.status_code == 200 and r.headers["Cache-Control"].startswith("no-store")
    m = r.json()
    assert r.headers["ETag"] == f'"{m["row_ver"]}"' and m["head"]["title"] == "열람 시험" and m["relation"] == "기안자"
    assert m["print"] == {"allowed": True, "blocked_message": None, "seal_available": False}
    assert [v[:2] for v in vlogs(db, g["doc_id"])] == [("대시보드", "보기")]


def test_84_deny_is_committed_then_404_and_same_message_as_missing(login_as, db):  # 8.4·7.7: 볼 수 없는 문서와 없는 문서는 같은 404. 거부 열람 기록은 커밋되어 남는다
    kim, lee = as_emp(login_as, KIM), as_emp(login_as, LEE)
    g = api_general(kim)
    denied = lee.get(f"{API}/docs/{g['doc_id']}")
    missing = lee.get(f"{API}/docs/GW29990101-999999")
    assert denied.status_code == missing.status_code == 404
    assert denied.json() == missing.json() == {"code": "not_found", "message": DENY_MESSAGE}
    assert vlogs(db, g["doc_id"]) == [("주소직접", "거부", "관계 없음", g["doc_seq"], "없음")]  # 요청 안에서 예외가 났는데도 기록은 남았다
    assert vlogs(db, "GW29990101-999999") == [("주소직접", "거부", "없는 문서", None, "없음")]
    # 남의 임시저장 문서도 같은 문장
    d = api_draft(kim)
    r = lee.get(f"{API}/docs/{d['doc_seq']}")
    assert r.status_code == 404 and r.json()["message"] == DENY_MESSAGE
    assert vlogs(db, str(d["doc_seq"]))[0][2] == "임시저장 문서"


def test_84_admin_has_no_path_to_open(login_as, make_user, admin):  # 8.4 관리 권한으로 문서 열기: 결재관리자·시스템관리자·보안감사에게 길이 없다
    kim = as_emp(login_as, KIM)
    g = api_general(kim)
    make_user("t03adm", ("APPRADMIN",))
    make_user("t03aud", ("AUDIT",))
    for who in (login_as("t03adm"), login_as("t03aud")):
        r = who.get(f"{API}/docs/{g['doc_id']}")
        assert r.status_code == 404 and r.json()["message"] == DENY_MESSAGE
    assert admin.get(f"{API}/docs/{g['doc_id']}").status_code == 403  # 설치 계정(gwadmin)은 사원이 아니라 사원 화면 자체가 막힌다


def test_84_acting_on_unviewable_doc_is_404_not_403(login_as):  # 8.4: 처리·회수·복사·댓글·열람이력·연동맵·인쇄도 문서가 있는지 알려 주지 않는다
    kim, lee = as_emp(login_as, KIM), as_emp(login_as, LEE)
    g = api_general(kim)
    ghost = "GW29990101-999999"
    calls = [("post", "actions", {"action": "승인"}), ("post", "recall", {"reason": "x"}), ("post", "copy", None), ("get", "comments", None),
             ("post", "comments", {"body": "x"}), ("get", "view-log", None), ("get", "map", None), ("post", "print", {})]
    for verb, tail, body in calls:
        res = []
        for did in (g["doc_id"], ghost):
            kw = {"headers": hdr(g["row_ver"])}
            if body is not None:
                kw["json"] = body
            res.append(getattr(lee, verb)(f"{API}/docs/{did}/{tail}", **kw))
        assert res[0].status_code == res[1].status_code == 404, (tail, res[0].text)
        assert res[0].json() == res[1].json(), tail
    assert lee.get(f"{API}/docs/{g['doc_id']}/files/1").status_code == 404


def test_54_attachment_only_by_document_address(login_as, db):  # 5.4 ④·8.4: 첨부는 문서 주소로만(관계 판정 → 01 `attach_get`), 묶음 번호로 꺼내는 주소가 없다
    kim, jung, lee = as_emp(login_as, KIM), as_emp(login_as, JUNG), as_emp(login_as, LEE)
    d = api_draft(kim)
    up = ok(kim.post(f"{API}/drafts/{d['doc_seq']}/files", files={"files": ("메모.txt", b"hello")}))
    did = api_submit(kim, d)["doc_id"]
    r = jung.get(f"{API}/docs/{did}/files/1")
    assert r.status_code == 200 and r.content == b"hello" and r.headers["Cache-Control"].startswith("no-store")
    assert "attachment" in r.headers["Content-Disposition"]
    assert lee.get(f"{API}/docs/{did}/files/1").status_code == 404  # 관계 없는 사람
    other = api_general(kim, title="다른 문서")
    assert jung.get(f"{API}/docs/{other['doc_id']}/files/1").status_code == 404  # 다른 문서에는 그 파일이 없다
    assert jung.get(f"{API}/docs/{did}/files/1", params={"group": up["attach_group_seq"] + 100}).status_code == 404  # 남의 묶음 번호를 섞어도
    assert jung.get(f"{API}/attach/{up['attach_group_seq']}/1").status_code in (404, 405)  # 묶음 번호로 꺼내는 주소가 없다
    m = ok(jung.get(f"{API}/docs/{did}"))
    assert [a["file_name"] for a in m["attachments"]] == ["메모.txt"]
    with db() as s:
        assert [x["result"] for x in attach_view_list(up["attach_group_seq"], session=s)] == ["내려받기"]


def test_811_secret_grade_view_only_and_denied_is_logged(login_as, db):  # 8.3 대외비 이상: 첨부는 화면 보기만(워터마크 PNG), 내려받을 수 없는 형식은 거부 — 거부 기록은 남고 403
    kim, jung = as_emp(login_as, KIM), as_emp(login_as, JUNG)
    d = api_draft(kim, grade="대외비")
    ok(kim.post(f"{API}/drafts/{d['doc_seq']}/files", files=[("files", ("a.png", png_bytes())), ("files", ("b.txt", b"txt"))]))
    did = api_submit(kim, d)["doc_id"]
    r = jung.get(f"{API}/docs/{did}/files/1")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.headers["Content-Disposition"] == "inline"
    assert r.headers["Cache-Control"].startswith("no-store")
    r = jung.get(f"{API}/docs/{did}/files/2")
    assert r.status_code == 403
    with db() as s:
        gseq = s.get(ApDoc, d["doc_seq"]).attach_group_seq
        assert [x["result"] for x in attach_view_list(gseq, session=s)] == ["화면보기", "거부"]  # 요청이 403이어도 거부 기록은 남았다


def test_73_actions_if_match_and_rules(login_as):  # 7.3 처리: `If-Match`가 없거나 낡으면 409, 처리 이름이 틀리면 422, 차례가 아닌 사람은 403, 기안자는 승인하지 못한다
    kim, jung, bae = as_emp(login_as, KIM), as_emp(login_as, JUNG), as_emp(login_as, BAE)
    g = api_general(kim)
    did = g["doc_id"]
    ver = ok(jung.get(f"{API}/docs/{did}"))["row_ver"]
    act = f"{API}/docs/{did}/actions"
    assert jung.post(act, json={"action": "승인"}).status_code == 409  # If-Match 없음
    assert jung.post(act, json={"action": "승인"}, headers=hdr(ver + 5)).status_code == 409  # 낡은 판
    assert jung.post(act, json={"action": "철회"}, headers=hdr(ver)).status_code == 422
    assert jung.post(act, json={"action": "회수"}, headers=hdr(ver)).status_code == 422  # 회수는 자기 주소
    assert bae.post(act, json={"action": "승인"}, headers=hdr(ver)).status_code == 403  # 차례가 아닌 결재자(열람은 된다)
    assert kim.post(act, json={"action": "승인"}, headers=hdr(ver)).status_code == 403  # 기안자 본인
    assert jung.post(act, json={"action": "반려"}, headers=hdr(ver)).status_code == 422  # 반려는 사유 필수
    r = ok(jung.post(act, json={"action": "승인", "comment": "좋습니다", "drafter_emp_no": BAE}, headers=hdr(ver)))
    assert r["row_ver"] == ver + 1 and r["status"] == "진행"
    # 판이 바뀌었으니 같은 요청은 409(두 번 처리 막기)
    assert jung.post(act, json={"action": "승인"}, headers=hdr(ver)).status_code == 409
    # 처리자는 세션의 사원이다: 의견 줄의 처리자가 정민아
    m = ok(kim.get(f"{API}/docs/{did}"))
    assert [(o["actor_emp_no"], o["action"]) for o in m["opinions"]] == [(KIM, "상신"), (JUNG, "승인")]
    # csrf
    jung.headers.pop("X-CSRF-Token")
    assert jung.post(act, json={"action": "승인"}, headers=hdr(r["row_ver"])).status_code == 403


def test_73_hold_reject_and_final_flow_buttons(login_as):  # 7.3·5.5 보류·반려는 사유 필수, 보류한 문서는 같은 결재자가 다시 처리한다
    kim, jung = as_emp(login_as, KIM), as_emp(login_as, JUNG)
    g = api_general(kim)
    did = g["doc_id"]
    assert api_act(jung, did, "보류", "계획서를 붙여 주십시오")["status"] == "진행"
    m = ok(jung.get(f"{API}/docs/{did}"))
    assert "보류" not in m["buttons"] and "승인" in m["buttons"]
    r = api_act(jung, did, "반려", "사유")
    assert r["status"] == "반려"


def test_73_recall_by_drafter_only_with_reason_and_version(login_as):  # 7.3 회수: 기안자, 사유 필수, `If-Match`
    kim, jung = as_emp(login_as, KIM), as_emp(login_as, JUNG)
    g = api_general(kim)
    did = g["doc_id"]
    ver = ok(kim.get(f"{API}/docs/{did}"))["row_ver"]
    url = f"{API}/docs/{did}/recall"
    assert kim.post(url, json={"reason": "x"}).status_code == 409
    assert kim.post(url, json={"reason": "x"}, headers=hdr(ver + 1)).status_code == 409
    assert kim.post(url, json={}, headers=hdr(ver)).status_code == 422
    assert jung.post(url, json={"reason": "x"}, headers=hdr(ver)).status_code == 403
    r = ok(kim.post(url, json={"reason": "내용을 고쳐 다시 올립니다"}, headers=hdr(ver)))
    assert r["status"] == "회수" and ok(kim.get(f"{API}/boxes/회수"))["total"] == 1


def test_71_copy_endpoint(login_as):  # 7.1 복사하여 작성: 기안자, 끝난 문서만. 새 임시저장 문서 `{doc_seq, row_ver}`
    kim, jung = as_emp(login_as, KIM), as_emp(login_as, JUNG)
    g = api_general(kim, title="원본")
    assert kim.post(f"{API}/docs/{g['doc_id']}/copy").status_code == 409  # 진행 중
    ok(kim.post(f"{API}/docs/{g['doc_id']}/recall", json={"reason": "회수"}, headers=hdr(ok(kim.get(f"{API}/docs/{g['doc_id']}"))["row_ver"])))
    assert jung.post(f"{API}/docs/{g['doc_id']}/copy").status_code == 404  # 열람 권한이 없는 사람(회수 문서)
    c = ok(kim.post(f"{API}/docs/{g['doc_id']}/copy"))
    assert ok(kim.get(f"{API}/drafts/{c['doc_seq']}"))["title"] == "(복사) 원본"


def test_74_comments_add_list_delete(login_as):  # 5.4 결재 댓글: 본인 댓글만 지운다. 볼 수 없는 문서에는 달 수 없다. 의견은 글로만
    kim, jung, lee = as_emp(login_as, KIM), as_emp(login_as, JUNG), as_emp(login_as, LEE)
    g = api_general(kim)
    base = f"{API}/docs/{g['doc_id']}/comments"
    c1 = ok(jung.post(base, json={"body": "<b>검토</b> 중입니다"}))
    c2 = ok(kim.post(base, data={"body": "첨부 댓글"}, files={"files": ("c.txt", b"hi")}))
    rows = ok(kim.get(base))["comments"]
    assert [r["body"] for r in rows] == ["<b>검토</b> 중입니다", "첨부 댓글"] and rows[1]["attachments"][0]["file_name"] == "c.txt"
    assert lee.get(base).status_code == 404 and lee.post(base, json={"body": "x"}).status_code == 404
    assert kim.delete(f"{base}/{c1['cmt_seq']}").status_code == 403  # 남의 댓글
    assert jung.delete(f"{base}?cmt_seq={c1['cmt_seq']}").status_code == 200
    rows = ok(kim.get(base))["comments"]
    assert rows[0]["deleted_yn"] is True and rows[0]["body"] is None
    assert ok(kim.get(f"{API}/docs/{g['doc_id']}/files/1", params={"group": rows[1]["attachments"][0]["attach_group_seq"]})).content == b"hi"
    assert c2["cmt_seq"] > c1["cmt_seq"]


def test_76_view_log_window_and_map(login_as):  # 5.6 열람이력은 기안자·결재자만(수신자·열람자는 403), 5.7 연동맵은 볼 수 있는 사람이 연다
    kim, jung, noh, hwang = as_emp(login_as, KIM), as_emp(login_as, JUNG), as_emp(login_as, NOH), as_emp(login_as, HWANG)
    g = api_general(kim, receivers=[{"kind": "사원", "emp_no": NOH}], viewers=[{"emp_no": HWANG}])
    did = g["doc_id"]
    ok(jung.get(f"{API}/docs/{did}", params={"from": "noti"}))
    h = ok(kim.get(f"{API}/docs/{did}/view-log"))
    assert [(v["relation"], v["path"], v["result"]) for v in h["views"]] == [("결재", "알림", "보기")] and "client_ip" not in h["views"][0]
    assert ok(jung.get(f"{API}/docs/{did}/view-log"))["doc_id"] == did
    assert hwang.get(f"{API}/docs/{did}/view-log").status_code == 403  # 열람자
    mp = ok(hwang.get(f"{API}/docs/{did}/map"))
    assert mp["doc_id"] == did and mp["nodes"][0]["is_self"] is True
    assert noh.get(f"{API}/docs/{did}/map").status_code == 404  # 완료 전 수신자는 아직 볼 수 없다(7.6절 7-1번)


def test_54_doc_page_shell_has_csp(client):  # 5.4 ⑤ 문서 화면 껍데기: 스크립트를 막는 콘텐츠 보안 정책과 no-store (화면 앱을 빌드하지 않았으면 404도 같은 머리)
    r = client.get("/approval/docs/GW20261118-000007")
    assert r.status_code in (200, 404)
    assert "script-src 'self'" in r.headers["Content-Security-Policy"] and "no-store" in r.headers["Cache-Control"]
    assert r.headers["Referrer-Policy"] == "no-referrer"
