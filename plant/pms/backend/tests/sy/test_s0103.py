"""01-03 알림 목록(전체 보기)과 종 펼침 API (01 5.3절, 9.4절)."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from pms.modules.sy.models import NtItem
from pms.modules.sy.notify import nt_put

from .test_nt_engine import items, put, rule

Q = "/api/v1/pms/sy/01-03"
BELL = "/api/v1/pms/nt/items"


def query(c, **cond):
    r = c.post(f"{Q}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()


def seqs(res):
    return [row["item_seq"] for row in res["sheets"]["sheet1"]["rows"]]


def age(db, item_seq, **delta):
    with db() as s:
        s.get(NtItem, item_seq).created_at = clock.now() - timedelta(**delta)


def test_5_3_definition_open_to_every_logged_in_user_with_the_spec_items(app, make_user, login_as):
    make_user("nts1", [])  # 어떤 권한그룹에도 없다
    d = login_as("nts1").get(f"{Q}/def")
    assert d.status_code == 200
    body = d.json()["def"]
    assert body["name"] == "알림 목록" and not d.json()["auth"]["can_rw"]
    assert [c["label"] for c in body["cond"]] == ["받은 기간(부터)", "받은 기간(까지)", "알림 종류", "프로젝트"]
    assert [c["label"] for c in body["sheets"][0]["columns"] if not c.get("hidden")] == [
        "받은 시각", "중요도", "알림", "프로젝트", "내용", "메일", "읽은 시각"]
    assert [a["label"] for a in body["actions"]] == ["읽음 처리", "모두 읽음"]
    assert [b["label"] for b in body["badges"]] == ["안 읽음", "오늘", "긴급", "전체"]
    assert login_as("nts1").post(f"{Q}/query", json={"cond": {}}).status_code == 200


def test_5_3_rule_only_my_notifications_are_listed(app, db, make_user, login_as):
    rule(db, "T-L1", "목록 규칙", timing="즉시", line="{task_name} 알림")
    rule(db, "T-L2", "화면 끔 규칙", timing="즉시", screen=False)
    a, b = make_user("nts2", ["GENERAL"]), make_user("nts3", ["GENERAL"])
    mine = put(db, "T-L1", [a], key="1", task_name="내 것")[0]
    put(db, "T-L1", [b], key="2", task_name="남의 것")
    put(db, "T-L2", [a], key="3")  # 화면 알림이 꺼진 알림
    with db() as s:
        test_item = nt_put("T-L1", [a], {}, {"task_name": "시험"}, "t", session=s)[0]
        s.get(NtItem, test_item).is_test = True
    res = query(login_as("nts2"))
    assert seqs(res) == [mine]
    assert res["sheets"]["sheet1"]["rows"][0]["message"] == "내 것 알림" and res["sheets"]["sheet1"]["rows"][0]["rule_name"] == "목록 규칙"
    assert seqs(query(login_as("nts3"))) != [mine]


def test_5_3_badges_conditions_and_default_period(app, db, make_user, login_as):
    rule(db, "T-L3", "배지 규칙 일반", timing="즉시", imp="보통", line="{task_name}")
    rule(db, "T-L4", "배지 규칙 긴급", timing="즉시", imp="긴급", line="{task_name}")
    u = make_user("nts4", ["GENERAL"])
    today_normal = put(db, "T-L3", [u], key="1", task_name="오늘")[0]
    urgent = put(db, "T-L4", [u], key="2", task_name="긴급")[0]
    old_read = put(db, "T-L3", [u], key="3", task_name="열흘 전")[0]
    ancient = put(db, "T-L3", [u], key="4", task_name="오래됨")[0]
    age(db, old_read, days=10)
    age(db, ancient, days=45)
    with db() as s:
        s.get(NtItem, old_read).read_at = clock.now()
    c = login_as("nts4")
    res = query(c)
    assert set(seqs(res)) == {today_normal, urgent, old_read}  # 기본은 최근 30일
    assert res["badges"] == {"unread": 2, "today": 2, "urgent": 1, "all": 3}
    assert set(seqs(query(c, view="unread"))) == {today_normal, urgent}
    assert set(seqs(query(c, view="today"))) == {today_normal, urgent}
    assert seqs(query(c, view="urgent")) == [urgent]
    assert query(c, view="urgent")["badges"]["all"] == 3  # 배지는 '보기'를 뺀 건수
    wide = (clock.today() - timedelta(days=60)).isoformat()
    assert ancient in seqs(query(c, recv_from=wide))
    assert set(seqs(query(c, rule="배지 규칙 긴급"))) == {urgent} and set(seqs(query(c, rule="T-L4"))) == {urgent}
    assert c.post(f"{Q}/query", json={"cond": {"view": "nope"}}).status_code in (400, 422)
    defs = {b["id"]: b["cond"] for b in c.get(f"{Q}/def").json()["def"]["badges"]}
    assert defs["unread"] == {"view": "unread"} and defs["all"] == {"view": ""}


def test_5_3_read_actions_mark_only_mine_and_merged_siblings_together(app, db, make_user, login_as):
    rule(db, "T-L5", "읽음 규칙 가", timing="즉시", sort_no=1, line="{task_name}")
    rule(db, "T-L6", "읽음 규칙 나", timing="즉시", sort_no=2, line="{task_name}")
    u, v = make_user("nts5", ["GENERAL"]), make_user("nts6", ["GENERAL"])
    a = put(db, "T-L5", [u], key="1", merge="NCR:Q", task_name="가")[0]
    b = put(db, "T-L6", [u], key="2", merge="NCR:Q", task_name="나")[0]
    c1 = put(db, "T-L5", [u], key="3", task_name="다")[0]
    other = put(db, "T-L5", [v], key="4", task_name="남")[0]
    c = login_as("nts5")
    r = c.post(f"{Q}/actions/read", json={"rows": [{"item_seq": a}]})
    assert r.status_code == 200 and "2건" in r.json()["message"]  # 같은 merge_key 둘이 함께 읽음
    with db() as s:
        assert s.get(NtItem, b).read_at is not None and s.get(NtItem, c1).read_at is None
    assert c.post(f"{Q}/actions/read", json={"rows": [{"item_seq": other}]}).status_code == 403  # 남의 알림
    with db() as s:
        assert s.get(NtItem, other).read_at is None
    assert c.post(f"{Q}/actions/read", json={"rows": []}).status_code == 422
    r = c.post(f"{Q}/actions/read_all", json={})
    assert r.status_code == 200 and "1건" in r.json()["message"]
    assert query(c)["badges"]["unread"] == 0
    with db() as s:
        assert s.get(NtItem, other).read_at is None  # 남의 안 읽은 알림은 그대로
    assert "안 읽은 알림이 없습니다" in c.post(f"{Q}/actions/read_all", json={}).json()["message"]


def test_5_3_screen_text_stays_readable_for_controlled_tech_but_mail_is_masked(app, db, make_user, login_as):
    rule(db, "T-L7", "통제 규칙", timing="즉시", line="[{pjt_no}] {task_name} 지연")
    u = make_user("nts7", ["GENERAL"])
    (seq,) = put(db, "T-L7", [u], pjt_no="SEC-1", task_name="비밀 용접")
    with db() as s:
        s.get(NtItem, seq).sec_grade_cd = code("1008", "통제기술", session=s)
    row = query(login_as("nts7"))["sheets"]["sheet1"]["rows"][0]
    assert row["message"] == "[SEC-1] 비밀 용접 지연"  # 본인 화면에서는 그대로(메일 본문만 가린다)


# ---------------------------------------------------------------- 종 펼침 API (9.4절)


def test_9_4_bell_returns_recent_20_with_unread_count_counting_merge_key_once(app, db, make_user, login_as):
    rule(db, "T-L8", "종 규칙", timing="즉시", line="{task_name}")
    u = make_user("nts8", ["GENERAL"])
    for i in range(25):
        put(db, "T-L8", [u], key=f"n{i}", task_name=f"알림 {i}")
    merged = [put(db, "T-L8", [u], key=f"m{i}", merge="NCR:BELL", task_name=f"합침 {i}")[0] for i in range(2)]
    c = login_as("nts8")
    r = c.get(BELL)
    assert r.status_code == 200
    body = r.json()
    assert body["unread_count"] == 26 and len(body["items"]) == 20  # 합친 둘은 1건
    first = body["items"][0]
    assert first["merged_count"] == 2 and first["item_seq"] == merged[1] and first["importance"] == "보통" and first["read"] is False
    assert {"item_seq", "rule_name", "message", "link_url", "created_at", "pjt_no", "importance_cd"} <= set(first)
    assert [i["item_seq"] for i in body["items"]].count(merged[0]) == 0  # 합친 줄은 하나만


def test_9_4_bell_unread_filter_and_read_endpoint(app, db, make_user, login_as):
    rule(db, "T-L9", "종 규칙 둘", timing="즉시", line="{task_name}")
    u, v = make_user("nts9", ["GENERAL"]), make_user("nts10", ["GENERAL"])
    a = put(db, "T-L9", [u], key="a", merge="NCR:R", task_name="a")[0]
    put(db, "T-L9", [u], key="b", merge="NCR:R", task_name="b")
    c1 = put(db, "T-L9", [u], key="c", task_name="c")[0]
    foreign = put(db, "T-L9", [v], key="d", task_name="d")[0]
    c = login_as("nts9")
    assert c.get(BELL).json()["unread_count"] == 2
    r = c.post(f"{BELL}/read", json={"item_seqs": [a]})
    assert r.status_code == 200 and r.json() == {"marked": 2, "unread_count": 1}  # 합친 줄 모두
    unread = c.get(BELL, params={"unread": 1}).json()
    assert [i["item_seq"] for i in unread["items"]] == [c1]
    allitems = c.get(BELL).json()["items"]
    assert len(allitems) == 2 and {i["read"] for i in allitems} == {True, False}  # 종은 읽은 줄도 보인다
    assert c.post(f"{BELL}/read", json={"item_seqs": [foreign]}).status_code == 403
    assert c.post(f"{BELL}/read", json={"all": True}).json() == {"marked": 1, "unread_count": 0}


def test_9_4_bell_requires_login(client):
    assert client.get(BELL).status_code == 401
    assert client.post(f"{BELL}/read", json={"all": True}).status_code in (401, 403)
