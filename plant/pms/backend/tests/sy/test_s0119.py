"""01-19 통합 검색 결과 (01 5.19절): 모든 로그인 사용자가 열고, 볼 수 없는 프로젝트의 행은 빠지고, 검색어는 기록하지 않는다."""

from __future__ import annotations

from sqlalchemy import select

from plant_common.screen import REGISTRY

from pms.modules.sy import search as search_mod
from pms.modules.sy.models import SyAuditLog, SyDownloadLog
from pms.modules.sy.search import search_provider

from .test_access import mk_project, mk_team

Q = "/api/v1/pms/sy/01-19"


def _query(c, **cond):
    return c.post(f"{Q}/query", json={"cond": cond})


def _register(mine: int, other: int, secret: int):
    @search_provider("시험작업")
    def _tasks(s, user_seq, q, limit):
        return [{"title": f"{q} 작업(내 프로젝트)", "pjt_seq": mine, "status": "진행", "link": {"program_id": "02-01", "cond": {"pjt_seq": mine}}},
                {"title": f"{q} 작업(남의 프로젝트)", "pjt_seq": other, "status": "진행"},
                {"title": f"{q} 작업(통제기술)", "pjt_seq": secret, "status": "진행"}]


def test_screen_is_open_to_every_logged_in_user_but_not_in_menu(db, make_user, login_as, client):  # 01 5.19 + 메뉴에 없는 화면
    for who, groups in (("se1", ["GENERAL"]), ("se2", ["PARTNER"]), ("se3", ["AUDIT"]), ("se4", [])):
        make_user(who, groups, kind="협력업체" if who == "se2" else "내부")
        c = login_as(who)
        d = c.get(f"{Q}/def")
        assert d.status_code == 200, who
        assert d.json()["auth"] == {"can_read": True, "can_rw": False, "can_excel": True, "can_print": True, "can_amount": True}
        assert _query(c, q="홍길").status_code == 200, who
        nodes = str(c.get("/api/v1/pms/sy/menu").json())
        assert "01-19" not in nodes  # 좌측 메뉴 트리에 없다
    assert client.get(f"{Q}/def").status_code == 401  # 로그인은 해야 한다


def test_definition_has_conditions_and_kind_tabs_from_registry(db, make_user, login_as):  # 01 5.19 위·표
    make_user("se5", ["GENERAL"])
    before = dict(search_mod.PROVIDERS)
    try:
        _register(0, 0, 0)
        d = login_as("se5").get(f"{Q}/def").json()["def"]
    finally:
        search_mod.PROVIDERS.clear()
        search_mod.PROVIDERS.update(before)
    assert d["name"] == "통합 검색 결과" and d["menu_cd"] == []
    assert [c["label"] for c in d["cond"]] == ["검색어", "결과 종류"]
    assert [c["label"] for c in d["sheets"][0]["columns"]] == ["종류", "제목", "프로젝트", "프로젝트 이름", "상태", "수정일", "바로가기"]
    labels = [b["label"] for b in d["badges"]]  # 다른 모듈(02 프로젝트·작업 등)이 등록한 종류가 사이에 낄 수 있다
    assert labels[0] == "전체" and {"사람", "시험작업"} <= set(labels)
    kind_field = next(c for c in d["cond"] if c["name"] == "result_kind")
    assert [o["label"] for o in kind_field["options"]] == labels
    assert REGISTRY["01-19"].open_to_all is True


def test_query_needs_two_characters(make_user, login_as):  # 01 5.19 "두 글자 이상"
    make_user("se6", ["GENERAL"])
    c = login_as("se6")
    for q in ("", "가", " 가 "):
        r = _query(c, q=q)
        assert r.status_code == 422, q
    assert _query(c, q="가나").status_code == 200


def test_query_drops_rows_of_invisible_projects_and_counts_kinds(db, make_user, login_as):  # 01 5.19 규칙
    u = make_user("se7", ["GENERAL"])
    with db() as s:
        mine, other, secret = mk_project(s, "SE-1"), mk_project(s, "SE-2"), mk_project(s, "SE-3", "통제기술")
        mk_team(s, mine, u, "팀원")
    before = dict(search_mod.PROVIDERS)
    try:
        _register(mine, other, secret)
        c = login_as("se7")
        body = _query(c, q="용접").json()
        rows = body["sheets"]["sheet1"]["rows"]
        titles = [r["title"] for r in rows if r["kind"] == "시험작업"]
        assert titles == ["용접 작업(내 프로젝트)"]  # 남의 프로젝트·통제기술 행은 빠졌다
        row = next(r for r in rows if r["kind"] == "시험작업")
        assert row["pjt_no"] == "SE-1" and row["status"] == "진행" and row["link_label"] == "열기"
        assert body["badges"]["시험작업"] == 1 and body["badges"]["all"] >= 1
        # 결과 종류를 고르면 그 종류만
        only = _query(c, q="용접", result_kind="시험작업").json()["sheets"]["sheet1"]["rows"]
        assert {r["kind"] for r in only} == {"시험작업"}
        assert _query(c, q="용접", result_kind="없는종류").status_code == 422
        # 바로가기: 제공 처리가 준 link의 화면과 조회조건으로 연다
        j = c.post(f"{Q}/jump/open", json={"rows": [row]})
        assert j.status_code == 200 and j.json() == {"program_id": "02-01", "cond": {"pjt_seq": mine}}
        assert c.post(f"{Q}/jump/open", json={"rows": [{"title": "링크 없음"}]}).status_code == 422
    finally:
        search_mod.PROVIDERS.clear()
        search_mod.PROVIDERS.update(before)


def test_people_search_through_screen(db, make_user, make_dept, login_as):  # 01 5.19 사람 검색은 01이 제공
    dept = make_dept("SED1", "검색결과부서")
    make_user("se8", ["GENERAL"], name="유용접", dept_seq=dept)
    c = login_as("se8")
    rows = _query(c, q="유용접").json()["sheets"]["sheet1"]["rows"]
    assert [r["kind"] for r in rows] == ["사람"] and rows[0]["status"] == "검색결과부서" and "se8" in rows[0]["title"]
    assert [r["title"] for r in _query(c, q="검색결과").json()["sheets"]["sheet1"]["rows"]] == [rows[0]["title"]]


def test_search_terms_are_never_recorded(db, make_user, login_as, caplog):  # 01 5.19 "검색어는 기록하지 않는다"
    make_user("se9", ["GENERAL"])
    c = login_as("se9")
    term = "절대기록되면안되는검색어"
    assert _query(c, q=term).status_code == 200
    assert c.get(f"{Q}/excel", params={"q": term}).status_code == 200
    with db() as s:
        for table, cols in ((SyAuditLog, ("target_label", "before_val", "after_val", "reason")), (SyDownloadLog, ("reason", "deny_reason"))):
            for row in s.scalars(select(table)):
                assert all(term not in str(getattr(row, col) or "") for col in cols)
    assert term not in caplog.text
