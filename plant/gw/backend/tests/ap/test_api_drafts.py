"""03 9.3 화면용 API ② 작성: 양식·추천·임시저장·상신·첨부. 세션·CSRF·`If-Match`·남의 임시저장·본문에서 받지 않는 값(5.3절, 7.1절, 8.4절)."""

from __future__ import annotations

import io

from sqlalchemy import select

from gw.modules.ap.models import ApDoc

from .api_helpers import *  # noqa: F401,F403


def png_bytes() -> bytes:
    from PIL import Image

    b = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(b, "PNG")
    return b.getvalue()


def test_93_session_and_csrf(client, login_as):  # 9.3 세션 없으면 401, 상태를 바꾸는 요청은 CSRF 헤더가 있어야 한다(01 7.3절)
    assert client.get(f"{API}/forms").status_code == 401
    assert client.post(f"{API}/drafts", json={}).status_code == 401
    c = as_emp(login_as, KIM)
    token = c.headers.pop("X-CSRF-Token")
    r = c.post(f"{API}/drafts", json={})
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    assert c.get(f"{API}/forms").status_code == 200  # GET은 CSRF를 보지 않는다
    c.headers["X-CSRF-Token"] = "wrong-token"
    assert c.post(f"{API}/drafts", json={}).status_code == 403
    c.headers["X-CSRF-Token"] = token
    assert c.post(f"{API}/drafts", json={}).status_code in (404, 422)  # 이제 서비스까지 간다(양식이 없다)


def test_53_forms_form_one_and_suggest(login_as):  # 5.3 양식 선택·처음 제목·추천 결재선(기안자는 세션의 사원)
    c = as_emp(login_as, KIM)
    forms = ok(c.get(f"{API}/forms"))
    assert forms["forms"] and {"form_seq", "form_name", "guide_text"} <= set(forms["forms"][0])
    fs = form_seq_of(c)
    f = ok(c.get(f"{API}/forms/{fs}"))
    assert f["title_default"] and f["tpl"]["parts"] and "seal" not in f and "remark" not in f
    s = ok(c.get(f"{API}/forms/{fs}/suggest", params={"sec_grade": "사내"}))
    assert [x["emp_no"] for x in s["steps"]] == [JUNG, BAE]  # 김도윤의 추천: 정민아 → 배성훈
    # 사용 범위 밖·없는 양식은 같은 404
    assert c.get(f"{API}/forms/99999").status_code == 404 and c.get(f"{API}/forms/99999/suggest").status_code == 404
    assert c.get(f"{API}/forms/99999").json()["message"] == c.get(f"{API}/forms/99999/suggest").json()["message"]


def test_71_draft_save_if_match_and_only_owner(login_as):  # 7.1 임시저장: 판(`If-Match`)이 없거나 낡으면 409, 남의 임시저장은 없는 문서와 같은 404, 본문에서 기안자·첨부 묶음을 받지 않는다
    kim, jung = as_emp(login_as, KIM), as_emp(login_as, JUNG)
    d = api_draft(kim, title="처음 제목")
    assert ok(kim.get(f"{API}/drafts/{d['doc_seq']}"))["title"] == "처음 제목"
    r = kim.get(f"{API}/drafts/{d['doc_seq']}")
    assert r.headers["ETag"] == f'"{d["row_ver"]}"' and r.headers["Cache-Control"].startswith("no-store")
    body = {"title": "고친 제목"}
    assert kim.put(f"{API}/drafts/{d['doc_seq']}", json=body).status_code == 409  # If-Match 없음
    assert kim.put(f"{API}/drafts/{d['doc_seq']}", json=body, headers=hdr(d["row_ver"] + 7)).status_code == 409  # 낡은 판
    assert kim.put(f"{API}/drafts/{d['doc_seq']}", json=body, headers={"If-Match": "abc"}).status_code == 409
    d2 = ok(kim.put(f"{API}/drafts/{d['doc_seq']}", json={**body, "attach_group_seq": 1, "drafter_emp_no": JUNG}, headers=hdr(d["row_ver"])))
    assert d2["row_ver"] == d["row_ver"] + 1
    got = ok(kim.get(f"{API}/drafts/{d['doc_seq']}"))
    assert got["title"] == "고친 제목" and got["attach_group_seq"] is None  # 본문의 묶음 번호는 무시
    # 남의 임시저장: GET·PUT·DELETE·상신·첨부 모두 없는 문서와 같은 404
    miss = jung.get(f"{API}/drafts/99999")
    for r in (jung.get(f"{API}/drafts/{d['doc_seq']}"), jung.put(f"{API}/drafts/{d['doc_seq']}", json=body, headers=hdr(d2["row_ver"])),
              jung.delete(f"{API}/drafts/{d['doc_seq']}"), jung.post(f"{API}/drafts/{d['doc_seq']}/submit", json={}, headers=hdr(d2["row_ver"])),
              jung.post(f"{API}/drafts/{d['doc_seq']}/files", files={"files": ("a.txt", b"x")}),
              jung.get(f"{API}/drafts/99999")):
        assert r.status_code == 404 and r.json()["message"] == miss.json()["message"]
    assert kim.delete(f"{API}/drafts/{d['doc_seq']}").status_code == 200
    assert kim.get(f"{API}/drafts/{d['doc_seq']}").status_code == 404


def test_72_submit_needs_if_match_and_session_drafter(login_as, db):  # 7.2 상신: 판이 없거나 낡으면 409, 기안자는 세션의 사원, 상신한 문서는 다시 상신할 수 없다(409)
    kim = as_emp(login_as, KIM)
    d = api_draft(kim)
    assert kim.post(f"{API}/drafts/{d['doc_seq']}/submit", json={}).status_code == 409
    assert kim.post(f"{API}/drafts/{d['doc_seq']}/submit", json={}, headers=hdr(d["row_ver"] + 1)).status_code == 409
    r = api_submit(kim, d, "상신 의견")
    assert r["doc_id"] and r["status"] == "진행"
    assert kim.post(f"{API}/drafts/{d['doc_seq']}/submit", json={}, headers=hdr(r["row_ver"])).status_code == 409  # 이미 상신
    with db() as s:
        doc = s.get(ApDoc, d["doc_seq"])
        assert doc.drafter_emp_no == KIM and doc.submit_comment == "상신 의견"
    # 임시저장 키(숫자)로는 상신된 문서를 열 수 없다(4.8절)
    assert kim.get(f"{API}/docs/{d['doc_seq']}").status_code == 404
    assert kim.get(f"{API}/drafts/{d['doc_seq']}").status_code == 404


def test_71_files_upload_and_delete_only_by_drafter_and_before_submit(login_as, db):  # 7.1 첨부: 기안자가 더한 파일은 지울 수 있다. 상신된 문서의 첨부는 더하지도 지우지도 못한다(8.4)
    kim = as_emp(login_as, KIM)
    d = api_draft(kim)
    r = ok(kim.post(f"{API}/drafts/{d['doc_seq']}/files", files=[("files", ("a.txt", b"hello")), ("files", ("b.png", png_bytes()))]))
    assert [a["file_name"] for a in r["attachments"]] == ["a.txt", "b.png"] and r["attach_group_seq"]
    assert ok(kim.get(f"{API}/drafts/{d['doc_seq']}"))["attach"][0]["file_name"] == "a.txt"
    r2 = ok(kim.delete(f"{API}/drafts/{d['doc_seq']}/files/1"))
    assert [a["file_name"] for a in r2["attachments"]] == ["b.png"]
    assert kim.delete(f"{API}/drafts/{d['doc_seq']}/files/99").status_code == 404
    assert kim.post(f"{API}/drafts/{d['doc_seq']}/files", files={"files": ("bad.exe", b"MZ")}).status_code == 422  # 허용하지 않는 확장자
    # 올려도 화면이 쥔 판은 낡지 않는다
    s = ok(kim.post(f"{API}/drafts/{d['doc_seq']}/submit", json={}, headers=hdr(d["row_ver"])))
    assert kim.post(f"{API}/drafts/{d['doc_seq']}/files", files={"files": ("c.txt", b"x")}).status_code == 409
    assert kim.delete(f"{API}/drafts/{d['doc_seq']}/files/2").status_code == 409
    assert s["doc_id"]


def test_93_program_use_log(login_as, db):  # 9.3 모든 주소가 프로그램 사용 기록(01 7.16절)을 남긴다
    from gw.modules.sy.models import SyProgUseLog

    kim = as_emp(login_as, KIM)
    ok(kim.get(f"{API}/forms"))
    d = api_draft(kim)
    ok(kim.delete(f"{API}/drafts/{d['doc_seq']}"))
    with db() as s:
        from gw.modules.sy.services import code_name, program_by_id

        p = program_by_id(s, "03-03")
        acts = [code_name(x.action, session=s) for x in s.scalars(select(SyProgUseLog).where(SyProgUseLog.program_seq == p.program_seq)
                                                                  .order_by(SyProgUseLog.log_seq))]
        assert acts[-4:] == ["조회", "조회", "저장", "삭제"]  # 양식 목록, 추천, 저장, 삭제


def test_53_general_draft_has_no_erp_and_comment_defaults_follow_env(login_as, db):  # 일반 임시저장의 `erp`는 null, 의견 기본 문구는 환경설정 값(3.2절)을 `forms`·`drafts`·`docs`가 같이 준다
    from gw.modules.sy.services import env_set

    c = as_emp(login_as, KIM)
    base = {"submit": "상신합니다. 재가 바랍니다.", "approve": "해당 기안을 승인합니다.", "final": "전결합니다.", "coop": "검토하였습니다."}
    assert ok(c.get(f"{API}/forms"))["comment_defaults"] == base
    d = api_draft(c)
    g = ok(c.get(f"{API}/drafts/{d['doc_seq']}"))
    assert g["erp"] is None and g["ref_docs"] == [] and g["comment_defaults"] == base
    with db() as s:
        env_set("ap.approve_comment_default", "승인 시험 문구", session=s)
        env_set("ap.coop_comment_default", "", session=s)  # 비우면 처음 값
    assert ok(c.get(f"{API}/forms"))["comment_defaults"] == {**base, "approve": "승인 시험 문구"}
    assert ok(c.get(f"{API}/drafts/{d['doc_seq']}"))["comment_defaults"]["approve"] == "승인 시험 문구"
    r = api_submit(c, d)
    assert ok(c.get(f"{API}/docs/{r['doc_id']}"))["comment_defaults"]["approve"] == "승인 시험 문구"
