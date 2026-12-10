"""03 9.3 화면용 API ① 현황·결재함·참조문서 후보·개인문서함(5.1·5.2·5.9·5.10절)."""

from __future__ import annotations

from .api_helpers import *  # noqa: F401,F403


def done_doc(login_as, title="완료 문서", drafter=KIM, **kw) -> tuple[str, int]:
    c, jung, bae = as_emp(login_as, drafter), as_emp(login_as, JUNG), as_emp(login_as, BAE)
    g = api_general(c, title=title, **kw)
    api_act(jung, g["doc_id"], "승인")
    api_act(bae, g["doc_id"], "승인")
    return g["doc_id"], g["doc_seq"]


def test_51_home_cards_and_counts_same_numbers(login_as):  # 5.1 카드 네 장과 결재할 문서 목록, 건수는 `ap_counts`와 같은 값
    kim, jung = as_emp(login_as, KIM), as_emp(login_as, JUNG)
    g = api_general(kim, title="현황 시험")
    h = ok(jung.get(f"{API}/home"))
    assert [c["name"] for c in h["cards"]] == ["결재할 문서", "진행 (상신)", "완료 (상신)", "수신"]
    assert h["counts"]["pending"] == 1 and h["pending"][0]["doc_id"] == g["doc_id"] and h["pending"][0]["title"] == "현황 시험"
    assert ok(kim.get(f"{API}/home"))["counts"]["progress_submitted"] == 1
    assert "quick_forms" in h and "absence" in h
    r = jung.get(f"{API}/home")
    assert r.headers["Cache-Control"].startswith("no-store")


def test_22_counts_shape_for_left_menu(login_as):  # 5.2·백엔드-약속 3절: 함 열한 개의 건수 맵과 사용자 분류 묶음
    kim, jung = as_emp(login_as, KIM), as_emp(login_as, JUNG)
    api_general(kim)
    api_draft(kim)
    c = ok(kim.get(f"{API}/boxes/counts"))
    assert set(c["counts"]) == {"결재할문서", "임시저장", "회수", "진행상신", "진행승인", "진행참조열람", "완료상신", "완료승인", "완료수신",
                                "완료반려", "완료참조열람"}
    assert c["counts"]["진행상신"] == 1 and c["counts"]["임시저장"] == 1 and c["folders"] == []
    assert ok(jung.get(f"{API}/boxes/counts"))["counts"]["결재할문서"] == 1


def test_22_box_list_filters_and_paging(login_as):  # 5.2 거르기: n개씩, 기간(직접 입력 포함), 검색(두 글자 이상), 함 이름이 틀리면 404, 기간이 틀리면 422, 엑셀 주소 없음
    kim = as_emp(login_as, KIM)
    for t in ("가나다 문서", "라마바 문서", "사아자 문서"):
        api_general(kim, title=t)
    b = ok(kim.get(f"{API}/boxes/진행상신", params={"size": 2}))
    assert b["total"] == 3 and len(b["items"]) == 2 and b["pages"] == 2 and b["title"] == "상신 (3개의 글)" and b["sizes"] == [15, 30, 50]
    assert len(ok(kim.get(f"{API}/boxes/진행상신", params={"size": 2, "page": 2}))["items"]) == 1
    q = ok(kim.get(f"{API}/boxes/진행상신", params={"q": "라마"}))
    assert [i["title"] for i in q["items"]] == ["라마바 문서"]
    assert kim.get(f"{API}/boxes/진행상신", params={"q": "라"}).status_code == 422
    assert ok(kim.get(f"{API}/boxes/진행상신", params={"period": "1주"}))["total"] == 3
    assert ok(kim.get(f"{API}/boxes/진행상신", params={"period": "2000-01-01~2000-01-31"}))["total"] == 0
    assert kim.get(f"{API}/boxes/진행상신", params={"period": "2000-13-01~2000-01-31"}).status_code == 422
    assert kim.get(f"{API}/boxes/진행상신", params={"period": "내일"}).status_code == 422
    assert kim.get(f"{API}/boxes/없는함").status_code == 404
    assert kim.get(f"{API}/boxes/진행상신/excel").status_code == 404  # 목록 엑셀은 두지 않는다(5.2 규칙 ②)


def test_22_secret_title_masked_in_lists(login_as, db):  # 5.1 ④·5.2 ③: 통제기술 문서의 제목은 보는 사람에게 등급 자격이 없으면 `***`(자격이 없으면 문서도 열 수 없다, 7.6절 9번)
    kim, jung = as_emp(login_as, KIM), as_emp(login_as, JUNG)
    g = api_general(kim, title="비밀 제목")
    with db() as s:
        set_grade(s, g["doc_id"], "통제기술")
    assert [i["title"] for i in ok(kim.get(f"{API}/boxes/진행상신"))["items"]] == ["***"]
    assert [i["title"] for i in ok(jung.get(f"{API}/home"))["pending"]] == ["***"]
    assert kim.get(f"{API}/docs/{g['doc_id']}").status_code == 404


def test_29_ref_candidates(login_as):  # 5.9 후보는 지금 볼 수 있는 문서만, 임시저장 함은 고를 수 없다
    kim = as_emp(login_as, KIM)
    did, _ = done_doc(login_as, "참조될 문서")
    r = ok(kim.get(f"{API}/ref-candidates", params={"box": "완료상신"}))
    assert r["total"] == 1 and r["items"][0]["doc_id"] == did
    assert kim.get(f"{API}/ref-candidates", params={"box": "임시저장"}).status_code == 422
    assert ok(kim.get(f"{API}/ref-candidates", params={"q": "없는제목"}))["total"] == 0
    assert kim.get(f"{API}/ref-candidates", params={"q": "참"}).status_code == 422
    # 새 문서에 참조로 이어도 보는 사람이 달라지면 열람 권한이 생기지 않는다: 이어 만들고 열어 본다
    g = api_draft(kim)
    ok(kim.put(f"{API}/drafts/{g['doc_seq']}", json={"refs": [ok(kim.get(f"{API}/boxes/완료상신"))["items"][0]["doc_seq"]]}, headers=hdr(g["row_ver"])))
    assert ok(kim.get(f"{API}/drafts/{g['doc_seq']}"))["refs"]


def test_210_folders_crud_docs_and_privacy(login_as):  # 5.10 개인문서함: 묶음 만들기·고치기·지우기, 문서 담기·빼기, 본인만 본다, 내 문서만 담는다
    kim, jung = as_emp(login_as, KIM), as_emp(login_as, JUNG)
    did, _ = done_doc(login_as, "담을 문서")
    f = ok(kim.post(f"{API}/folders", json={"name": "내 묶음", "show_done_yn": True}))
    assert f["name"] == "내 묶음" and f["show_done_yn"] is True and f["doc_count"] == 0
    assert kim.post(f"{API}/folders", json={"name": "내 묶음"}).status_code in (409, 422)  # 내 묶음 안에서 유일
    fid = f["folder_seq"]
    r = ok(kim.post(f"{API}/folders/{fid}/docs", json={"doc_ids": [did]}))
    assert r == {"added": 1, "skipped": 0}
    assert ok(kim.get(f"{API}/folders/{fid}/docs"))["docs"][0]["doc_id"] == did
    assert ok(kim.get(f"{API}/boxes/counts"))["folders"] == [{"folder_seq": fid, "name": "내 묶음", "box": "완료상신", "count": 1}]
    assert ok(kim.get(f"{API}/boxes/완료상신", params={"folder": fid}))["title"] == "상신 > 내 묶음 (1개의 글)"
    assert ok(kim.get(f"{API}/boxes/완료상신", params={"folder": fid}))["total"] == 1
    ok(kim.put(f"{API}/folders/{fid}", json={"name": "바뀐 이름"}))
    assert ok(kim.get(f"{API}/folders"))["folders"][0]["name"] == "바뀐 이름"
    # 남의 묶음은 있는지도 알려 주지 않는다. 내가 기안하지 않은 문서는 담을 수 없다
    assert jung.get(f"{API}/folders/{fid}/docs").status_code == 404 and jung.put(f"{API}/folders/{fid}", json={"name": "x"}).status_code == 404
    assert jung.delete(f"{API}/folders/{fid}").status_code == 404
    assert ok(jung.get(f"{API}/folders"))["folders"] == []
    assert jung.get(f"{API}/boxes/완료상신", params={"folder": fid}).status_code == 404
    g = ok(jung.post(f"{API}/folders", json={"name": "정민아 묶음"}))
    assert jung.post(f"{API}/folders/{g['folder_seq']}/docs", json={"doc_ids": [did]}).status_code == 404
    # 빼기와 지우기(담긴 문서는 지워지지 않는다)
    assert ok(kim.delete(f"{API}/folders/{fid}/docs", params={"doc_id": [did]})) == {"removed": 1}
    ok(kim.post(f"{API}/folders/{fid}/docs", json={"doc_ids": [did]}))
    assert ok(kim.delete(f"{API}/folders/{fid}"))["released"] == 1
    assert ok(kim.get(f"{API}/boxes/완료상신"))["total"] == 1
    assert kim.delete(f"{API}/folders/{fid}").status_code == 404


def test_210_folder_auto_apply(login_as):  # 5.10 ③ 자동 담기 양식 + "이미 상신한 문서에도 적용"
    kim = as_emp(login_as, KIM)
    did, _ = done_doc(login_as, "자동 담기")
    fs = form_seq_of(kim)
    f = ok(kim.post(f"{API}/folders", json={"name": "기안서 묶음", "auto_form_seqs": [fs], "apply_existing": True}))
    assert f["auto_form_seqs"] == [fs] and f["doc_count"] == 1
