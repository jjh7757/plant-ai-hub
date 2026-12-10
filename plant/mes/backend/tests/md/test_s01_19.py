"""01-19 표준류등록 화면 (MES 01 5.19절): 화면 정의, 저장·조회, 개정 처리 버튼, 권한."""

from __future__ import annotations

import pytest

from mes import core

from tests.md.docs_util import mk_item, mk_proc, pdf

BASE = "/api/v1/mes/md/01-19"
WI = "작업표준서"


@pytest.fixture()
def users(make_user):
    return {"author": make_user("s19_author", groups=["PRODCTL"]), "boss": make_user("s19_boss", groups=["WELDENG"]),
            "qa": make_user("s19_qa", groups=["QAMGR"]), "viewer": make_user("s19_view", groups=["VIEWER"]),
            "nobody": make_user("s19_none")}


@pytest.fixture()
def ids(db):
    with db() as s:
        return {"proc": mk_proc(s, "TS50"), "wi": core.code("1509", WI), "is": core.code("1509", "검사기준서"),
                "g_inner": core.code("1511", "사내"), "g_secret": core.code("1511", "대외비"),
                "origin": core.code("1512", "자사"), "st_draft": core.code("1510", "작성"),
                "st_valid": core.code("1510", "유효")}


def _upload(c, name="spec.pdf", data=None, *, group=None, grade="3"):
    form = {"sec_grade": grade, "data_origin": "1"}
    if group:
        form["group_seq"] = str(group)
    r = c.post("/api/v1/mes/sy/attach?program_id=01-19", data=form, files={"file": (name, data or pdf())})
    assert r.status_code == 200, r.text
    return r.json()


def _head(ids, **over):
    h = {"_state": "A", "doc_kind": ids["wi"], "title": "튜브 맞대기 원주 용접 작업표준서", "main_proc_seq": ids["proc"],
         "change_summary": "최초 작성", "effective_from": "2026-12-01", "sec_grade": ids["g_secret"],
         "data_origin": ids["origin"]}
    h.update(over)
    return h


def _create(c, ids, **over):
    g = _upload(c)["group_seq"]
    r = c.post(f"{BASE}/save", json={"head": _head(ids, attach_group_seq=g, **over),
                                      "sheets": {"scope": [{"_state": "A", "proc_seq": ids["proc"]}]}})
    assert r.status_code == 200, r.text
    return r.json()["key"]["doc_seq"], g


def _docs(c, ids, kind="wi", **cond):
    """목록에서 이 시험의 문서(공정 TS50)만. 시연 seed 문서는 걸러 낸다."""
    rows = c.post(f"{BASE}/query", json={"cond": {"doc_kind": ids[kind], **cond}}).json()["sheets"]["docs"]["rows"]
    return [x for x in rows if "-TS50-" in x["doc_no"]]


def _open(c, doc_seq, ids):
    r = c.post(f"{BASE}/query", json={"cond": {"doc_kind": ids["wi"]}, "key": {"doc_seq": doc_seq}})
    assert r.status_code == 200, r.text
    return r.json()


def _act(c, name, key, **kw):
    return c.post(f"{BASE}/actions/{name}", json={"key": key, **kw})


def test_definition_and_screen_permission(login_as, users):  # 01 7.1 화면 권한: 없으면 403, 읽기만 하면 쓰기 버튼이 빠진다
    d = login_as("s19_author").get(f"{BASE}/def")
    assert d.status_code == 200
    body = d.json()["def"]
    assert body["attach"] is True and body["layout"]["left"] == ["docs"]
    assert {a["id"] for a in body["actions"]} == {"new_rev", "submit", "reject", "approve", "obsolete", "view", "set_extract"}
    assert [t["id"] for t in body["tabs"]] == ["rev", "scope", "views"]
    assert "save" in body["buttons"] and "delete" in body["buttons"] and "new_rev" in {a["id"] for a in body["actions"]}
    v = login_as("s19_view").get(f"{BASE}/def").json()
    assert "save" not in v["def"]["buttons"] and {a["id"] for a in v["def"]["actions"]} == {"view"}
    assert login_as("s19_none").get(f"{BASE}/def").status_code == 403


def test_viewer_cannot_save_or_act(login_as, users, ids):  # 01 7.1 쓰기 요청은 403
    v = login_as("s19_view")
    assert v.post(f"{BASE}/save", json={"head": _head(ids), "sheets": {}}).status_code == 403
    assert _act(v, "submit", {"doc_seq": 1}).status_code == 403
    assert login_as("s19_none").post(f"{BASE}/query", json={"cond": {"doc_kind": ids["wi"]}}).status_code == 403


def test_create_numbering_and_query(login_as, users, ids):  # 01 5.19·7.7 저장 때 채번, 왼쪽 목록·머리·탭 조회
    c = login_as("s19_author")
    doc_seq, g = _create(c, ids, ref_doc_text="WPS-GT-012 Rev.2")
    r = _open(c, doc_seq, ids)
    h = r["head"]
    assert h["doc_no"] == "WI-TS50-001" and h["rev_no"] == "0" and h["rev_status"] == ids["st_draft"]
    assert h["rev_status_nm"] == "작성" and h["doc_kind_nm"] == WI and h["attach_group_seq"] == g
    assert h["main_proc_cd"] == "TS50" and h["ref_doc_text"] == "WPS-GT-012 Rev.2" and h["drafted_by_nm"]
    assert [x["rev_no"] for x in r["sheets"]["revs"]["rows"]] == ["0"] and len(r["sheets"]["scope"]["rows"]) == 1
    lst = c.post(f"{BASE}/query", json={"cond": {"doc_kind": ids["wi"]}}).json()
    assert lst["head"] is None and "WI-TS50-001" in [x["doc_no"] for x in lst["sheets"]["docs"]["rows"]]
    # 문서종류는 필수, 도면은 이 화면의 종류가 아니다
    assert c.post(f"{BASE}/query", json={"cond": {}}).status_code == 422
    assert c.post(f"{BASE}/query", json={"cond": {"doc_kind": core.code("1509", "도면")}}).status_code == 422
    # 검사기준서 목록에는 없다
    assert _docs(c, ids, "is") == []
    # 조회조건: 공정·문서번호·제목·개정상태·폐지 포함
    def n(**cond):
        return len(_docs(c, ids, **cond))
    assert n(proc_seq=ids["proc"]) == 1 and n(doc_no="TS50-001") == 1 and n(title="없는제목") == 0
    assert n(rev_status=ids["st_draft"]) == 1 and n(rev_status=ids["st_valid"]) == 0


def test_new_doc_requires_valid_grade_and_scope_proc(login_as, users, ids):  # 01 7.10 등급 하한, 적용 범위의 공정은 있어야
    c = login_as("s19_author")
    g = _upload(c, grade="1")["group_seq"]
    low = c.post(f"{BASE}/save", json={"head": _head(ids, attach_group_seq=g, sec_grade=core.code("1511", "공개")), "sheets": {}})
    assert low.status_code == 422 and "사내" in low.json()["message"]  # 품목이 없으면 하한은 사내
    bad = c.post(f"{BASE}/save", json={"head": _head(ids), "sheets": {"scope": [{"_state": "A", "proc_seq": 999999}]}})
    assert bad.status_code == 422 and bad.json()["errors"][0]["block"] == "scope"
    miss = c.post(f"{BASE}/save", json={"head": {"_state": "A", "doc_kind": ids["wi"]}, "sheets": {}})
    assert miss.status_code == 422  # 제목·주 공정·바뀐 점 등 필수


def test_revision_flow_via_buttons(login_as, users, ids):  # 01 4.6·7.10 작성 → 검토 → 승인 → 유효, 네 눈, 새 개정, 폐지
    a, boss = login_as("s19_author"), login_as("s19_boss")
    doc_seq, g = _create(a, ids)
    key = {"doc_seq": doc_seq}
    r = _act(a, "approve", key)  # 작성 상태에서는 승인 불가
    assert r.status_code == 409 and "검토" in r.json()["message"]
    assert _act(a, "submit", key).status_code == 200
    assert _open(a, doc_seq, ids)["head"]["rev_status_nm"] == "검토"
    r = _act(a, "approve", key)  # 기능권한은 있어도 작성자 본인
    assert r.status_code == 403 and "작성자와 승인자" in r.json()["message"]
    r = _act(boss, "approve", key)
    assert r.status_code == 200 and r.json()["open"] == {"program_id": "01-19", "key": key}
    h = _open(a, doc_seq, ids)["head"]
    assert h["rev_status_nm"] == "유효" and h["approved_by_nm"] and h["approved_at"]
    # 유효한 개정은 고칠 수 없고(409), 새 개정을 만든다. 진행 중인 개정이 있으면 또 만들 수 없다
    h["change_summary"] = "몰래 고침"
    h["updated_at"] = h["updated_at"]
    r = a.post(f"{BASE}/save", json={"head": {**h, "_state": "U"}, "sheets": {}})
    assert r.status_code == 409 and "작성 상태의 개정만" in r.json()["message"]
    assert _act(a, "new_rev", key).status_code == 200
    r = _act(a, "new_rev", key)
    assert r.status_code == 409 and "진행 중" in r.json()["message"]
    h2 = _open(a, doc_seq, ids)["head"]
    assert h2["rev_no"] == "1" and h2["rev_status_nm"] == "작성" and h2["attach_group_seq"] != g
    # 개정 이력에서 앞 개정을 고르면 그 개정이 머리에 온다(읽기만)
    revs = _open(a, doc_seq, ids)["sheets"]["revs"]["rows"]
    assert [x["rev_no"] for x in revs] == ["1", "0"]
    old = a.post(f"{BASE}/query", json={"cond": {"doc_kind": ids["wi"]}, "key": {"doc_rev_seq": revs[1]["doc_rev_seq"]},
                                         "from": "revs"}).json()
    assert old["head"]["rev_no"] == "0" and old["head"]["rev_status_nm"] == "유효"
    # 삭제는 승인된 적이 있는 문서에 못 한다. 폐지는 승인 권한이 있는 사람이 한다
    r = a.post(f"{BASE}/delete", json={"key": key})
    assert r.status_code == 409 and "폐지" in r.json()["message"]
    assert _act(login_as("s19_qa"), "obsolete", key).status_code == 403
    assert _act(boss, "obsolete", key).status_code == 200
    assert _open(a, doc_seq, ids)["head"]["rev_status_nm"] == "폐지"
    assert _docs(a, ids) == []  # 폐지 포함을 켜지 않으면 보이지 않는다
    assert len(_docs(a, ids, incl_obsolete=True)) == 1


def test_inspection_standard_approver_is_qamgr(login_as, users, ids):  # 01 8.2 검사기준서는 MD.DOC.APPROVE.IS(QAMGR)
    a, boss, qa = login_as("s19_author"), login_as("s19_boss"), login_as("s19_qa")
    g = _upload(a)["group_seq"]
    r = a.post(f"{BASE}/save", json={"head": _head(ids, doc_kind=ids["is"], attach_group_seq=g), "sheets": {}})
    doc_seq = r.json()["key"]["doc_seq"]
    key = {"doc_seq": doc_seq}
    assert _act(a, "submit", key).status_code == 200
    assert _act(boss, "approve", key).status_code == 403  # 작업표준서 승인 기능만 있다
    assert _act(qa, "approve", key).status_code == 200
    assert _docs(a, ids, "is")[0]["doc_no"] == "IS-TS50-001"


def test_reject_and_edit_in_draft(login_as, users, ids):  # 01 5.19 [반려] 뒤 `작성` 개정은 고칠 수 있다
    a, boss = login_as("s19_author"), login_as("s19_boss")
    doc_seq, _ = _create(a, ids)
    key = {"doc_seq": doc_seq}
    _act(a, "submit", key)
    assert _act(login_as("s19_qa"), "reject", key).status_code == 403  # 작업표준서 승인 권한이 있는 사람만 반려
    assert _act(boss, "reject", key).status_code == 200
    h = _open(a, doc_seq, ids)["head"]
    assert h["rev_status_nm"] == "작성"
    h.update(_state="U", change_summary="바뀐 점 수정", title="제목 수정")
    r = a.post(f"{BASE}/save", json={"head": h, "sheets": {}})
    assert r.status_code == 200, r.text
    h2 = _open(a, doc_seq, ids)["head"]
    assert h2["title"] == "제목 수정" and h2["change_summary"] == "바뀐 점 수정" and h2["doc_no"] == "WI-TS50-001"
    # 낙관적 잠금: 오래된 updated_at은 409
    h2["updated_at"] = "2020-01-01T00:00:00"
    r = a.post(f"{BASE}/save", json={"head": {**h2, "_state": "U"}, "sheets": {}})
    assert r.status_code == 409


def test_scope_sheet_and_grade_floor_by_items(login_as, users, ids, db):  # 01 7.10 적용 범위의 품목 등급이 하한
    with db() as s:
        item = mk_item(s, "TS-ITEM-1", "대외비")
    a = login_as("s19_author")
    g = _upload(a, grade="2")["group_seq"]
    r = a.post(f"{BASE}/save", json={"head": _head(ids, attach_group_seq=g, sec_grade=ids["g_inner"]),
                                      "sheets": {"scope": [{"_state": "A", "proc_seq": ids["proc"], "item_seq": item}]}})
    assert r.status_code == 422 and "대외비" in r.json()["message"]  # 사내 문서에 대외비 품목을 걸 수 없다
    doc_seq, _ = _create(a, ids)
    h = _open(a, doc_seq, ids)
    r = a.post(f"{BASE}/save", json={"head": {**h["head"], "_state": "U"},
                                      "sheets": {"scope": [{"_state": "A", "proc_seq": ids["proc"], "item_seq": item,
                                                            "remark": "1호기"}]}})
    assert r.status_code == 200, r.text
    rows = _open(a, doc_seq, ids)["sheets"]["scope"]["rows"]
    assert len(rows) == 2 and any(x["item_no"] == "TS-ITEM-1" and x["remark"] == "1호기" for x in rows)
    gone = next(x for x in rows if x["item_seq"] == item)
    r = a.post(f"{BASE}/save", json={"head": {**_open(a, doc_seq, ids)["head"], "_state": "U"},
                                      "sheets": {"scope": [{**gone, "_state": "D"}]}})
    assert r.status_code == 200 and len(_open(a, doc_seq, ids)["sheets"]["scope"]["rows"]) == 1


def test_view_button_and_view_tab(login_as, users, ids):  # 01 5.19 [보기] → 열람 기록 → 탭 [열람]
    a = login_as("s19_author")
    doc_seq, g = _create(a, ids)
    r = _act(a, "view", {"doc_seq": doc_seq})
    assert r.status_code == 200 and r.json()["open_url"].startswith(f"/api/v1/mes/sy/attach/{g}/1?program_id=01-19")
    img = a.get(r.json()["open_url"])  # 대외비 PDF: 쪽 이미지(워터마크), 내려받기 없음
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"
    views = _open(a, doc_seq, ids)["sheets"]["views"]["rows"]
    assert len(views) == 1 and views[0]["rev_no"] == "0" and views[0]["channel_nm"] == "관리화면" and views[0]["result_nm"] == "보기"
    # 파일 없는 개정은 볼 수 없다
    assert _act(a, "view", {"doc_seq": 999999}).status_code == 404


def test_set_extract_moves_file(login_as, users, ids):  # 01 5.19 발췌본 파일: 본문 묶음에 올린 파일을 발췌본 묶음으로
    a = login_as("s19_author")
    doc_seq, g = _create(a, ids)
    up = _upload(a, "extract.pdf", pdf("발췌본"), group=g)
    r = _act(a, "set_extract", {"doc_seq": doc_seq}, params={"serl": up["serl"], "extract_grade": ids["g_inner"]})
    assert r.status_code == 200, r.text
    h = _open(a, doc_seq, ids)["head"]
    assert h["extract_attach_group_seq"] and h["extract_grade_nm"] == "사내"
    files = a.get(f"/api/v1/mes/sy/attach/{g}?program_id=01-19").json()["rows"]
    assert [f["name"] for f in files] == ["spec.pdf"]  # 본문에는 남지 않는다
    ex = a.get(f"/api/v1/mes/sy/attach/{h['extract_attach_group_seq']}?program_id=01-19").json()["rows"]
    assert ex[0]["name"] == "extract.pdf" and ex[0]["grade"] == "사내"
    # 본문 등급보다 높은 발췌본 등급은 거절
    up2 = _upload(a, "e2.pdf", group=g)
    bad = _act(a, "set_extract", {"doc_seq": doc_seq}, params={"serl": up2["serl"], "extract_grade": "1511004"})
    assert bad.status_code == 422


def test_jump_to_view_log_screen(login_as, users, ids):  # 01 5.19 Jump [문서열람기록조회]: 그 화면의 읽기 권한이 있는 사람에게만
    qa = login_as("s19_qa")
    assert any(j["id"] == "to_views" for j in qa.get(f"{BASE}/def").json()["def"]["jumps"])
    assert not login_as("s19_author").get(f"{BASE}/def").json()["def"]["jumps"]  # PRODCTL은 01-21을 못 연다
    r = qa.post(f"{BASE}/jump/to_views", json={"rows": [{"doc_no": "WI-TS50-001"}]})
    assert r.status_code == 200 and r.json()["program_id"] == "01-21" and r.json()["cond"]["doc_no"] == "WI-TS50-001"


def test_attach_part_only_for_draft_revision(login_as, users, ids):  # 첨부 부품: 작성 개정만 추가·삭제(7.11, ERP 01 5.0절과 같은 뜻)
    a, boss = login_as("s19_author"), login_as("s19_boss")
    doc_seq, g = _create(a, ids)
    _act(a, "submit", {"doc_seq": doc_seq})
    r = a.post("/api/v1/mes/sy/attach?program_id=01-19", data={"sec_grade": "3", "data_origin": "1", "group_seq": str(g)},
               files={"file": ("late.pdf", pdf())})
    assert r.status_code == 409  # 검토 중인 개정의 파일은 바꿀 수 없다
    assert a.delete(f"/api/v1/mes/sy/attach/{g}/1?program_id=01-19").status_code == 409
