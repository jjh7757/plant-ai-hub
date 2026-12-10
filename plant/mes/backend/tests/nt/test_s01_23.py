"""01-23 알림함 (MES 01 5.23절, 12절 메뉴 밖 화면의 권한)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from mes.modules.nt import services as nt
from mes.modules.nt.models import NtItem

P = "/api/v1/mes/nt/01-23"


@pytest.fixture()
def world(db, make_user, rule):
    a = make_user("n23a")  # 어느 그룹에도 안 든 사람
    b = make_user("n23b")
    rule("T23-H", rule_name="시험 높음", importance="높음", line_tpl="높은 {n}")
    rule("T23-L", rule_name="시험 보통", importance="보통", line_tpl="보통 {n}", link_tpl="")
    with clock.freeze(datetime(2027, 1, 18, 8, 0)):
        with db() as s:
            nt.nt_put("T23-H", [("U", a.user_seq), ("U", b.user_seq)], {}, {"n": 1, "who": "x"}, "1", session=s)
            nt.nt_put("T23-L", [("U", a.user_seq)], {}, {"n": 2, "who": "x"}, "2", session=s)
    return a, b


def _rows(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["items"]["rows"]


def test_everyone_can_open_but_must_log_in(client, login_as, world):  # 12 메뉴 밖 화면: 로그인한 누구나
    assert client.get(f"{P}/def").status_code == 401
    c = login_as("n23a")
    d = c.get(f"{P}/def")
    assert d.status_code == 200
    body = d.json()["def"]
    assert body["name"] == "알림함" and body["kind"] == "조회"
    assert [a["label"] for a in body["actions"]] == ["모두 읽음", "바로가기"]  # 5.23 버튼
    assert [f["label"] for f in body["cond"]] == ["안 읽은 것만", "중요도", "알림 이름"]  # 5.23 조건
    assert [f["label"] for f in body["sheets"][0]["columns"] if not f.get("hidden")] == [
        "받은 일시", "중요도", "알림 이름", "내용", "읽음"]  # 5.23 목록(바로가기는 버튼)


def test_query_shows_only_my_items_newest_first(login_as, world):  # 5.23 자기 알림만
    a, b = world
    rows = _rows(login_as("n23a"))
    assert [r["message"] for r in rows] == ["보통 2", "높은 1"] and not any(r["is_read"] for r in rows)
    assert [r["message"] for r in _rows(login_as("n23b"))] == ["높은 1"]


def test_query_filters(login_as, db, world):  # 5.23 ☐안 읽은 것만, 중요도, 알림 이름
    c = login_as("n23a")
    with db() as s:
        high = code("1523", "높음", session=s)
    assert [r["message"] for r in _rows(c, importance=high)] == ["높은 1"]
    assert [r["message"] for r in _rows(c, rule_name="보통")] == ["보통 2"]
    first = _rows(c)[0]
    c.post(f"{P}/actions/goto", json={"rows": [first]})
    assert [r["message"] for r in _rows(c, only_unread=True)] == ["높은 1"]
    assert len(_rows(c)) == 2  # 읽은 알림도 30일 동안 보인다


def test_read_all(login_as, db, world):  # 5.23 [모두 읽음]: 내 알림만
    a, b = world
    c = login_as("n23a")
    r = c.post(f"{P}/actions/read_all", json={})
    assert r.status_code == 200 and "2건" in r.json()["message"]
    assert all(x["is_read"] for x in _rows(c))
    with db() as s:
        assert nt.nt_unread_count(a.user_seq, session=s) == 0 and nt.nt_unread_count(b.user_seq, session=s) == 1
    assert "없습니다" in c.post(f"{P}/actions/read_all", json={}).json()["message"]


def test_goto_marks_read_and_opens_link(login_as, world):  # 5.23 [바로가기]: 읽음 처리 + 링크(그 화면이 권한을 다시 거친다)
    c = login_as("n23a")
    high, low = [r for r in _rows(c)][::-1]
    r = c.post(f"{P}/actions/goto", json={"rows": [high]})
    assert r.status_code == 200 and r.json()["open_url"] == "#/s/01-23?n=1"
    assert next(x for x in _rows(c) if x["item_seq"] == high["item_seq"])["is_read"]
    r2 = c.post(f"{P}/actions/goto", json={"rows": [low]})  # 링크가 없는 알림: 읽음만
    assert r2.status_code == 200 and "open_url" not in r2.json()
    assert c.post(f"{P}/actions/goto", json={"rows": []}).status_code == 422


def test_goto_cannot_touch_someone_elses_item(login_as, db, world):  # 5.23 자기 알림만: 남의 알림 번호를 넣어도 안 된다
    a, b = world
    mine_b = _rows(login_as("n23b"))[0]
    ca = login_as("n23a")
    r = ca.post(f"{P}/actions/goto", json={"rows": [{"item_seq": mine_b["item_seq"]}]})
    assert r.status_code == 422
    with db() as s:
        assert s.get(NtItem, mine_b["item_seq"]).read_at is None


def test_crew_items_and_hidden_old_reads_not_listed(login_as, db, world, rule):  # 5.23 작업반 알림은 POP 띠만, 읽은 지 30일 지난 것은 숨김
    from mes.modules.md.models import MdCrew

    a, _ = world
    rule("T23-C", pop_yn=True)
    with db() as s:
        crew = s.scalars(select(MdCrew).where(MdCrew.crew_cd == "WC150-A")).one().crew_seq
        nt.nt_put("T23-C", [("C", crew)], {}, {"n": 9, "who": "x"}, "c", session=s)
    c = login_as("n23a")
    assert all("9" not in r["message"] for r in _rows(c))
    c.post(f"{P}/actions/read_all", json={})
    with clock.freeze(clock.now() + timedelta(days=31)), db() as s:  # (세션이 끝나므로 처리 함수로 본다)
        assert nt.nt_user_list(a.user_seq, session=s) == []


def test_two_users_do_not_mix(login_as, world):  # 5.23 두 사람의 화면이 서로 섞이지 않는다
    ca, cb = login_as("n23a"), login_as("n23b")
    ca.post(f"{P}/actions/read_all", json={})
    assert [r["is_read"] for r in _rows(cb)] == [False]
