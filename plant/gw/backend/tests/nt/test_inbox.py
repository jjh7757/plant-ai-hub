"""01 5.5 알림함(01-05) API — `GET nt/inbox`, `POST nt/inbox/{알림}/read`, `/read-all`, `GET nt/inbox/unread` (9.5절, 백엔드-약속.md)."""

from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import select

from plant_common import clock

from gw.modules.nt.models import NtItem

BASE = "/api/v1/gw/nt/inbox"


def _csrf(c):
    return c.headers  # login_as가 CSRF 헤더를 이미 붙였다


def test_inbox_shows_only_own_cards_5_5(make_user, rule, put, login_as):  # 5.5: 자기 알림만 보인다. 카드는 제목·머리·항목 줄·버튼
    a, b = make_user("a1"), make_user("a2")
    rule()
    put("AP-TST", [(a.user_seq, "결재자")], dedup="x1")
    put("AP-TST", [(b.user_seq, "결재자")], dedup="x2")
    c = login_as("a1")
    r = c.get(BASE)
    assert r.status_code == 200
    body = r.json()
    assert body["unread"] == 1 and body["total"] == 1 and len(body["items"]) == 1
    it = body["items"][0]
    assert it["rule_cd"] == "AP-TST" and it["importance"] == "보통" and it["read_at"] is None
    assert it["card"]["title"] == "(전자결재) 결재요청" and it["card"]["button"] == "자세히 보기"
    assert it["card"]["lines"][0] == {"label": "문서 제목", "value": "일반전표 0012"}
    assert it["link_url"].startswith("/approval/docs/") and "token" not in it["link_url"]
    assert "screen" not in it["card"]


def test_inbox_requires_login(client):  # 로그인하지 않으면 401
    assert client.get(BASE).status_code == 401 and client.get(f"{BASE}/unread").status_code == 401


def test_unread_count_endpoint_5_5(make_user, rule, put, login_as):  # 백엔드-약속.md 3절: GET nt/inbox/unread → {unread: n}
    a = make_user("a1")
    rule()
    for k in ("1", "2", "3"):
        put("AP-TST", [(a.user_seq, "결재자")], dedup=k)
    c = login_as("a1")
    assert c.get(f"{BASE}/unread").json() == {"unread": 3}


def test_read_one_marks_and_refuses_others_5_5(make_user, rule, put, login_as, items):  # 5.5: 읽음 표시. 남의 알림은 404
    a, b = make_user("a1"), make_user("a2")
    rule()
    put("AP-TST", [(a.user_seq, "결재자")], dedup="x1")
    put("AP-TST", [(b.user_seq, "결재자")], dedup="x2")
    mine, other = items()
    c = login_as("a1")
    assert c.post(f"{BASE}/{other.item_seq}/read").status_code == 404
    r = c.post(f"{BASE}/{mine.item_seq}/read")
    assert r.status_code == 200 and r.json()["unread"] == 0 and r.json()["read_at"]
    assert c.get(f"{BASE}/unread").json() == {"unread": 0}
    assert c.post(f"{BASE}/99999/read").status_code == 404
    login_as("a2")  # 남의 읽음 표시는 그대로 안 읽음
    assert items()[1].read_at is None


def test_read_all_marks_only_my_unread_5_5(make_user, rule, put, login_as, items):  # 5.5: [모두 읽음]은 내 것만
    a, b = make_user("a1"), make_user("a2")
    rule()
    for k in ("1", "2"):
        put("AP-TST", [(a.user_seq, "결재자"), (b.user_seq, "결재자")], dedup=k)
    c = login_as("a1")
    assert c.post(f"{BASE}/read-all").json() == {"updated": 2, "unread": 0}
    assert c.post(f"{BASE}/read-all").json()["updated"] == 0
    got = items()
    assert [i.read_at is not None for i in got if i.recipient_user_seq == a.user_seq] == [True, True]
    assert [i.read_at for i in got if i.recipient_user_seq == b.user_seq] == [None, None]


def test_unread_only_rule_and_period_filters_5_5(make_user, rule, put, login_as, items):  # 5.5: ☐안 읽은 것만, 알림 이름, 기간
    a = make_user("a1")
    rule()
    rule("AP-TS2", name="다른 알림", title="(전자결재) 다른", head="h", lines=[], link="/x", subject="s", params={})
    put("AP-TST", [(a.user_seq, "결재자")], dedup="1")
    put("AP-TS2", [(a.user_seq, "결재자")], dedup="2", params={})
    c = login_as("a1")
    first = c.get(BASE).json()["items"][0]["item_seq"]
    c.post(f"{BASE}/{first}/read")
    assert len(c.get(BASE, params={"unread_only": True}).json()["items"]) == 1
    assert [i["rule_cd"] for i in c.get(BASE, params={"rule_cd": "AP-TS2"}).json()["items"]] == ["AP-TS2"]
    today = clock.today().isoformat()
    assert len(c.get(BASE, params={"from": today, "to": today}).json()["items"]) == 2
    assert c.get(BASE, params={"from": "2030-01-01"}).json()["items"] == []


def test_mail_only_items_are_not_in_inbox_7_12(make_user, rule, put, login_as, items):  # 7.12: 화면 알림이 꺼진(메일만 받는) 건은 알림함에 보이지 않고 안 읽은 수에도 세지 않는다
    a = make_user("a1")
    rule(roles=[("결재자", False, True)], allowed_roles=["결재자"])
    assert len(put("AP-TST", [(a.user_seq, "결재자")])) == 1
    c = login_as("a1")
    assert c.get(BASE).json()["items"] == [] and c.get(f"{BASE}/unread").json() == {"unread": 0}
    assert c.post(f"{BASE}/{items()[0].item_seq}/read").status_code == 404


def test_read_items_hidden_after_hide_days_5_5(make_user, rule, put, login_as, db):  # 5.5: 읽은 지 nt.inbox_hide_read_days(30일)가 지난 알림은 숨긴다(기록은 남는다)
    a = make_user("a1")
    rule()
    put("AP-TST", [(a.user_seq, "결재자")], dedup="old")
    put("AP-TST", [(a.user_seq, "결재자")], dedup="recent")
    put("AP-TST", [(a.user_seq, "결재자")], dedup="unread-old")
    with db() as s:
        rows = list(s.scalars(select(NtItem).order_by(NtItem.item_seq)))
        rows[0].read_at = clock.now() - timedelta(days=31)
        rows[1].read_at = clock.now() - timedelta(days=29)
    c = login_as("a1")
    seqs = [i["item_seq"] for i in c.get(BASE).json()["items"]]
    assert len(seqs) == 2 and rows[0].item_seq not in seqs
    with db() as s:
        assert s.get(NtItem, rows[0].item_seq) is not None  # 기록은 남는다


def test_inbox_card_is_not_masked_7_12(make_user, rule, put, login_as):  # 7.12: 가림은 메일만. 알림함 카드는 통제기술이어도 그대로
    a = make_user("a1")
    rule()
    put("AP-TST", [(a.user_seq, "결재자")], target={"sec_grade": "통제기술"})
    c = login_as("a1")
    card = c.get(BASE).json()["items"][0]["card"]
    assert "일반전표 0012" in json.dumps(card, ensure_ascii=False) and card["lines"][2]["value"] == "금액 확인 바람"


def test_reminder_card_arrives_as_new_row_5_5(make_user, rule, put, login_as, db, monday):  # 5.5: 리마인더는 같은 카드에 "다시 알림 n회째" 줄을 붙여 새 줄로 온다
    from datetime import date

    from gw.modules.nt import services as nt

    a = make_user("a1")
    rule(remind=True, remind_checker="chk")

    @nt.nt_remind_check("AP-TST")
    def chk(item):
        return {"open": True, "days_waiting": 2}

    put("AP-TST", [(a.user_seq, "결재자")])
    with db() as s:
        nt.run_remind(s, date(2027, 1, 13))
    c = login_as("a1")
    its = c.get(BASE).json()["items"]
    assert [i["remind_round"] for i in its] == [1, 0]  # 새 줄이 위
    assert its[0]["card"]["lines"][-1]["label"] == "다시 알림" and its[0]["card"]["title"] == its[1]["card"]["title"]
