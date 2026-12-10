"""03-11 결재진행조회(공용 화면 틀 `@screen`)와 9.3절의 `admin/…` 주소, 03-12 결재선 변경([결재선 변경] 버튼)."""

from __future__ import annotations

import io
from datetime import timedelta

from openpyxl import load_workbook
from sqlalchemy import select

from plant_common import clock

from gw.modules.ap.models import ApLine, ApViewLog

from .api_helpers import *  # noqa: F401,F403

S11 = "/api/v1/gw/ap/03-11"


def cond(**kw) -> dict:
    today = clock.today().isoformat()
    return {"submitted_from": today, "submitted_to": today, **kw}


def q11(c, **kw):
    return c.post(f"{S11}/query", json={"cond": cond(**kw)})


def test_811_screen_permissions(login_as, make_user, admin):  # 8.1 03-11: 결재관리자 RW, 시스템관리자 —(제목도 보지 않는다), 보안감사 r(처리 안에서 결재관리자만 통과), 일반 사원 —
    lim = as_emp(login_as, LIM)
    d = ok(lim.get(f"{S11}/def"))
    assert d["def"]["name"] == "결재진행조회" and d["auth"]["can_rw"] is True
    assert [s["id"] for s in d["def"]["sheets"]] == ["docs", "lines"] and d["def"]["sheets"][0]["select_query"] is True
    assert [a["id"] for a in d["def"]["actions"]] == ["line_change"]
    assert [f["name"] for f in d["def"]["cond"]][:2] == ["submitted_from", "submitted_to"]
    assert as_emp(login_as, KIM).get(f"{S11}/def").status_code == 403
    make_user("t11sys", ("SYSADMIN",))
    make_user("t11aud", ("AUDIT",))
    assert login_as("t11sys").get(f"{S11}/def").status_code == 403
    assert q11(admin).status_code == 403  # 설치 계정은 화면 권한이 있어도 처리 안의 결재관리자 확인에서 막힌다
    aud = login_as("t11aud")
    assert aud.get(f"{S11}/def").status_code == 200 and aud.get(f"{S11}/def").json()["auth"]["can_rw"] is False
    assert q11(aud).status_code == 403  # 처리 안에서 결재관리자만(5.11 ⑤)
    assert as_emp(login_as, KIM).post(f"{S11}/query", json={"cond": cond()}).status_code == 403
    assert lim.get(f"{API}/admin/progress").status_code == 422  # 상신 기간 필수
    assert as_emp(login_as, KIM).get(f"{API}/admin/progress", params={"from": "2026-01-01", "to": "2099-01-01"}).status_code == 403
    assert login_as("t11sys").get(f"{API}/admin/progress", params={"from": "2026-01-01", "to": "2099-01-01"}).status_code == 403


def test_511_query_rows_have_no_body_and_period_required(login_as):  # 5.11 조회조건(상신 기간★), 시트(문서) 칸, 본문·첨부·의견·댓글 없음
    kim, lim = as_emp(login_as, KIM), as_emp(login_as, LIM)
    g = api_general(kim, title="진행 조회 시험")
    r = lim.post(f"{S11}/query", json={"cond": {"submitted_from": clock.today().isoformat()}})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "cond"
    rows = ok(q11(lim))["sheets"]["docs"]["rows"]
    row = next(x for x in rows if x["doc_id"] == g["doc_id"])
    assert row["title"] == "진행 조회 시험" and row["cur_kind"] == "결재" and row["cur_label"].startswith("정민아") and row["badge"] == "결재대기"
    assert row["row_ver"] == g["row_ver"]
    forbidden = {"body", "attachments", "comment", "comments", "opinions", "submit_comment"}
    assert not forbidden & set(row)
    # 조건: 문서상태·결재 문서 ID·멈춘 문서만
    assert [x["doc_id"] for x in ok(q11(lim, doc_id=g["doc_id"]))["sheets"]["docs"]["rows"]] == [g["doc_id"]]
    assert ok(q11(lim, status="완료"))["sheets"]["docs"]["rows"] == []
    assert ok(q11(lim, stuck_only=True))["sheets"]["docs"]["rows"] == []


def test_511_stuck_filter_and_reason(login_as, db):  # 5.11 멈춘 사유 `대기 n영업일`, ☐멈춘 문서만
    kim, lim = as_emp(login_as, KIM), as_emp(login_as, LIM)
    g = api_general(kim, title="멈춘 문서")
    with db() as s:
        ln = s.scalars(select(ApLine).where(ApLine.doc_seq == g["doc_seq"], ApLine.line_no == 1)).one()
        ln.arrived_at = clock.now() - timedelta(days=14)
    rows = ok(q11(lim, stuck_only=True))["sheets"]["docs"]["rows"]
    assert [x["doc_id"] for x in rows] == [g["doc_id"]] and rows[0]["stuck_reason"].startswith("대기 ") and rows[0]["cur_wait_days"] >= 3


def test_511_select_row_returns_lines_only_and_logs_view(login_as, db):  # 5.11 시트(결재선): 위 시트 행을 고르면 결재선만, 의견 없음. ③ 고른 문서마다 `ap_view_log`(결재진행조회·결재관리자·보기)
    kim, lim = as_emp(login_as, KIM), as_emp(login_as, LIM)
    g = api_general(kim, title="결재선 보기")
    api_act(as_emp(login_as, JUNG), g["doc_id"], "승인", "비밀 의견입니다")
    r = ok(lim.post(f"{S11}/query", json={"cond": cond(), "key": {"doc_id": g["doc_id"]}, "from": "docs"}))
    assert list(r["sheets"]) == ["lines"] and r["head"] is None
    ls = r["sheets"]["lines"]["rows"]
    assert [(x["line_no"], x["line_kind"], x["status"]) for x in ls] == [(0, "기안", "상신"), (1, "결재", "승인"), (2, "결재", "결재대기")]
    assert "비밀 의견" not in str(r) and "comment" not in str(r)
    with db() as s:
        from gw.core import code_name

        v = [(code_name(x.path, session=s), x.relation, code_name(x.result, session=s)) for x in s.scalars(select(ApViewLog).where(ApViewLog.req_key == g["doc_id"]))]
        assert [x for x in v if x[1] == "결재관리자"] == [("결재진행조회", "결재관리자", "보기")]  # (정민아가 승인하려고 연 줄은 따로)
    h = ok(kim.get(f"{API}/docs/{g['doc_id']}/view-log"))
    assert [(x["relation"], x["path"]) for x in h["views"] if x["relation"] == "결재관리자"] == [("결재관리자", "결재진행조회")]
    assert lim.get(f"{API}/docs/{g['doc_id']}").status_code == 404  # 이 화면에서 문서 보기로 가는 길이 없다
    # 9.3절 주소도 같은 처리를 잇는다
    a = ok(lim.get(f"{API}/admin/docs/{g['doc_id']}/lines"))
    assert [x["status"] for x in a["lines"]] == ["상신", "승인", "결재대기"] and a["title"] == "결재선 보기"
    assert lim.get(f"{API}/admin/docs/GW29990101-999999/lines").status_code == 404
    p = ok(lim.get(f"{API}/admin/progress", params={"from": clock.today().isoformat(), "to": clock.today().isoformat()}))
    assert p["show_title"] is True and p["rows"][0]["doc_id"] == g["doc_id"] and p["rows"][0]["current"]["line_kind"] == "결재"
    assert p["rows"][0]["title"] == "결재선 보기"


def test_511_title_masks(login_as, db, make_user):  # 5.11 ② 통제기술 제목은 자격이 없으면 `***`, 시스템관리자 권한이 겹친 사람에게는 제목 열이 비어 있다
    kim, lim = as_emp(login_as, KIM), as_emp(login_as, LIM)
    g = api_general(kim, title="통제 제목")
    with db() as s:
        set_grade(s, g["doc_id"], "통제기술")
    assert next(x for x in ok(q11(lim))["sheets"]["docs"]["rows"] if x["doc_id"] == g["doc_id"])["title"] == "***"
    make_user("t11both", ("APPRADMIN", "SYSADMIN"))
    both = login_as("t11both")
    rows = ok(q11(both))["sheets"]["docs"]["rows"]
    assert rows and all(x["title"] is None for x in rows)


def test_511_excel_needs_function_and_follows_masks(login_as, db, make_user):  # 5.11 ④ 엑셀은 시트(문서)만, 제목 가림을 따른다. 기능 `AP.PROGRESS.EXPORT`(결재관리자)
    kim, lim = as_emp(login_as, KIM), as_emp(login_as, LIM)
    g = api_general(kim, title="엑셀 제목")
    r = lim.get(f"{S11}/excel", params={k: v for k, v in cond().items()})
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
    ws = load_workbook(io.BytesIO(r.content)).active
    text = " ".join(str(c.value) for row in ws.iter_rows() for c in row if c.value is not None)
    assert g["doc_id"] in text and "엑셀 제목" in text and "정민아" in text
    with db() as s:
        set_grade(s, g["doc_id"], "통제기술")
    ws = load_workbook(io.BytesIO(lim.get(f"{S11}/excel", params=cond()).content)).active
    text = " ".join(str(c.value) for row in ws.iter_rows() for c in row if c.value is not None)
    assert "엑셀 제목" not in text and "***" in text
    make_user("t11aud2", ("AUDIT",))
    assert login_as("t11aud2").get(f"{S11}/excel", params=cond()).status_code == 403  # 보안감사는 엑셀 없음(8.1)
    assert kim.get(f"{S11}/excel", params=cond()).status_code == 403


def test_512_line_change_action_on_screen(login_as, db):  # 5.12 [결재선 변경] 버튼: 고른 문서(문서 판은 조회 때 받은 값), 칸·새 사람·사유 필수, 결재관리자 + 기능 `AP.LINE.CHANGE`
    kim, lim, jung = as_emp(login_as, KIM), as_emp(login_as, LIM), as_emp(login_as, JUNG)
    g = api_general(kim, title="결재선 바꾸기")
    row = next(x for x in ok(q11(lim))["sheets"]["docs"]["rows"] if x["doc_id"] == g["doc_id"])
    url = f"{S11}/actions/line_change"
    p = {"line_no": 1, "new_emp_no": NOH, "reason": "정민아 장기 휴가"}
    assert lim.post(url, json={"rows": [row], "params": {**p, "reason": ""}}).status_code == 422  # 사유 필수
    assert lim.post(url, json={"rows": [], "params": p}).status_code == 422
    assert lim.post(url, json={"rows": [{"doc_id": g["doc_id"]}], "params": p}).status_code == 409  # 판이 없다
    assert lim.post(url, json={"rows": [{**row, "row_ver": row["row_ver"] + 9}], "params": p}).status_code == 409
    assert lim.post(url, json={"rows": [row], "params": {**p, "new_emp_no": LIM}}).status_code == 422  # 자기 자신
    assert kim.post(url, json={"rows": [row], "params": p}).status_code == 403
    r = ok(lim.post(url, json={"rows": [row], "params": p}))
    assert "결재자를 바꿨습니다" in r["message"] and r["result"]["row_ver"] == row["row_ver"] + 1
    assert ok(as_emp(login_as, NOH).get(f"{API}/boxes/counts"))["counts"]["결재할문서"] == 1
    assert ok(jung.get(f"{API}/boxes/counts"))["counts"]["결재할문서"] == 0
    # 처리한 칸은 바꿀 수 없다
    api_act(as_emp(login_as, NOH), g["doc_id"], "승인")
    row2 = next(x for x in ok(q11(lim))["sheets"]["docs"]["rows"] if x["doc_id"] == g["doc_id"])
    assert lim.post(url, json={"rows": [row2], "params": {"line_no": 1, "new_emp_no": JUNG, "reason": "되돌림"}}).status_code == 409


def test_512_line_change_address_if_match_and_roles(login_as, make_user):  # 9.3 `POST /ap/admin/docs/{id}/line-change`: `If-Match`·CSRF·결재관리자만, 본문에 처리자 칸이 없다
    kim, lim = as_emp(login_as, KIM), as_emp(login_as, LIM)
    g = api_general(kim, title="주소 시험")
    url = f"{API}/admin/docs/{g['doc_id']}/line-change"
    body = {"line_no": 1, "new_emp_no": NOH, "reason": "휴직"}
    assert lim.post(url, json=body).status_code == 409
    assert lim.post(url, json=body, headers=hdr(g["row_ver"] + 3)).status_code == 409
    assert lim.post(url, json={**body, "line_no": "가"}, headers=hdr(g["row_ver"])).status_code == 422
    assert kim.post(url, json=body, headers=hdr(g["row_ver"])).status_code == 403
    make_user("t12sys", ("SYSADMIN",))
    assert login_as("t12sys").post(url, json=body, headers=hdr(g["row_ver"])).status_code == 403
    token = lim.headers.pop("X-CSRF-Token")
    assert lim.post(url, json=body, headers=hdr(g["row_ver"])).status_code == 403  # CSRF
    lim.headers["X-CSRF-Token"] = token
    r = lim.post(url, json={**body, "actor_emp_no": KIM}, headers=hdr(g["row_ver"]))
    assert r.status_code == 200 and r.json()["line_no"] == 1 and r.headers["ETag"] == f'"{g["row_ver"] + 1}"'


def test_812_line_change_is_outside_the_menu_but_only_appradmin_uses_it(login_as, make_user, db):  # 개요 2.1·03 2절: 03-12는 03-11의 창이라 `설정` 탭 메뉴에 싣지 않는다. 8.1: 권한은 APPRADMIN만 RW
    from gw.modules.sy.models import SyProgram

    with db() as s:
        p = s.scalars(select(SyProgram).where(SyProgram.program_id == "03-12")).one()
        assert p.proc_menu_seq is None and not p.all_staff
    make_user("t312adm", ["APPRADMIN"])
    make_user("t312sys", ["SYSADMIN"])
    make_user("t312aud", ["AUDIT"])
    for uid in ("t312adm", "t312sys", "t312aud"):
        ids = [n["program_id"] for g in login_as(uid).get("/api/v1/gw/sy/menu").json()["menu"] for n in g["children"]]
        assert "03-12" not in ids, uid
    assert "03-11" in [n["program_id"] for g in login_as("t312adm").get("/api/v1/gw/sy/menu").json()["menu"] for n in g["children"]]
    # 화면 권한은 묶음이 아니라 화면 예외로 유지된다: 결재관리자만 쓴다(시스템관리자·보안감사는 읽지도 못한다)
    from gw.modules.sy.services import screen_auth
    from plant_common.web import Principal

    def auth(uid):
        with db() as s:
            from gw.modules.sy.models import SyUser

            u = s.scalars(select(SyUser).where(SyUser.user_id == uid)).one()
            pr = Principal(user_seq=u.user_seq, user_id=uid, user_name=uid, extra={"mfa_done": True})
            return screen_auth(s, pr, "03-12")

    assert auth("t312adm").can_rw and auth("t312adm").can_read
    assert not auth("t312sys").can_read and not auth("t312aud").can_read
