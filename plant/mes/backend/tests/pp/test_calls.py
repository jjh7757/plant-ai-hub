"""03 7.11절 관리자호출: 호출(같은 단말·구분이면 기존), 받는 사람, 접수·조치완료·취소 권한, 무응답 상향, 작업이력."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from mes.modules.md.models import MdPlant
from mes.modules.pp import call_services as cs

from ..wo.helpers import nt_items
from .helpers import FOREMAN, at, crew_seq, events, freeze, setup_wo, start, worker_seq

pytestmark = pytest.mark.usefixtures("no_hold")


def _ctx(db, term, worker, crew="WC150-A"):
    with db() as s:
        p = s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P1")).one().plant_seq
    return {"plant_seq": p, "crew_seq": crew_seq(db, crew), "term_seq": term, "worker_seq": worker, "src_kind": "POP"}


def _do(db, fn, *a, **kw):
    with db() as s:
        return fn(*a, session=s, **kw)


def _rej(db, fn, *a, **kw):
    try:
        _do(db, fn, *a, **kw)
    except cs.PpReject as e:
        return e
    raise AssertionError("거절되지 않았습니다")


def test_call_create_and_dedupe(db, pop_worker, pop_terminal):  # 03 7.11 호출, 같은 단말·같은 구분의 열린 호출이면 그 호출
    freeze(at(9))
    w = pop_worker("TPK0001")
    t = pop_terminal("WC150-A")
    wo, _ = setup_wo(db, "TPK00001")
    r = start(db, wo, w, term=t.term_seq)["result_seq"]
    c = _do(db, cs.call_create, _ctx(db, t.term_seq, w), {"call_kind": "작업", "call_reason": "인원 지원", "memo": "용접 보조", "wo_seq": wo})
    assert c["existing"] is False and c["status_name"] == "호출" and c["result_seq"] == r and c["call_reason_name"] == "인원 지원"
    again = _do(db, cs.call_create, _ctx(db, t.term_seq, w), {"call_kind": "작업", "call_reason": "작업지시 확인"})
    assert again["existing"] is True and again["call_seq"] == c["call_seq"]
    assert _rej(db, cs.call_create, _ctx(db, t.term_seq, w), {"call_kind": "작업", "call_reason": "불량 발견"}).code == "bad_value"
    with db() as s:
        items = nt_items(s, "PP-CALL")
        assert any(i.recipient_crew_seq == crew_seq(db) for i in items)  # 작업반 POP 띠
        assert items[0].merge_key == f"CALL:{c['call_seq']}"
    assert ("호출", "작업: 인원 지원 용접 보조") in events(db)


def test_receive_rules(db, pop_worker, pop_terminal):  # 03 7.11 접수: 반장은 자기 작업반 작업 호출, 검사원은 품질 호출만
    freeze(at(9))
    w = pop_worker("TPK0011")
    ins = pop_worker("TPK0012", crew="WC170-A", groups=("INSPECTOR",))
    t = pop_terminal("WC150-A")
    work = _do(db, cs.call_create, _ctx(db, t.term_seq, w), {"call_kind": "작업", "call_reason": "인원 지원"})
    qual = _do(db, cs.call_create, _ctx(db, t.term_seq, w), {"call_kind": "품질", "call_reason": "불량 발견"})
    assert _rej(db, cs.call_receive, work["call_seq"], ins).code == "forbidden"
    assert _rej(db, cs.call_receive, work["call_seq"], w).code == "forbidden"  # WORKER에는 PP.CALL.RESPOND가 없다
    fm = worker_seq(db, FOREMAN)
    freeze(at(9, 4))
    got = _do(db, cs.call_receive, work["call_seq"], fm)
    assert got["status_name"] == "접수" and got["recv_min"] == 4
    assert _do(db, cs.call_receive, qual["call_seq"], ins)["status_name"] == "접수"
    assert _rej(db, cs.call_done, qual["call_seq"], ins, "").code == "need_reason"
    done = _do(db, cs.call_done, qual["call_seq"], ins, "판독 불합격 — 부적합 발행")
    assert done["status_name"] == "완료" and done["action_note"].startswith("판독")
    with db() as s:
        answer = cs.calls_to_answer(ins, s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P1")).one().plant_seq, session=s)
    assert all(x["call_kind_name"] == "품질" for x in answer)


def test_cancel_rules(db, pop_worker, pop_terminal):  # 03 7.11 취소: 호출한 사람 또는 그 반장, `호출`일 때만
    freeze(at(9))
    w, x = pop_worker("TPK0021"), pop_worker("TPK0022")
    t = pop_terminal("WC150-A")
    c = _do(db, cs.call_create, _ctx(db, t.term_seq, w), {"call_kind": "기타", "call_reason": "기타"})
    assert _rej(db, cs.call_cancel, c["call_seq"], x).code == "forbidden"
    assert _do(db, cs.call_cancel, c["call_seq"], w)["status_name"] == "취소"
    assert _rej(db, cs.call_cancel, c["call_seq"], w).code == "bad_status"


def test_escalate(db, pop_worker, pop_terminal):  # 03 7.11 상향: 15분 무응답 → PP-CALL-ESC, 상향된 호출은 생산관리도 접수
    freeze(at(9))
    w = pop_worker("TPK0031")
    pc = pop_worker("TPK0032", groups=("PRODCTL",))
    t = pop_terminal("WC150-A")
    c = _do(db, cs.call_create, _ctx(db, t.term_seq, w), {"call_kind": "작업", "call_reason": "인원 지원"})
    assert _do(db, cs.call_escalate, at(9, 14)) == 0
    assert _rej(db, cs.call_receive, c["call_seq"], pc).code == "forbidden"
    assert _do(db, cs.call_escalate, at(9, 15)) == 1
    assert _do(db, cs.call_escalate, at(9, 20)) == 0  # 한 번만
    with db() as s:
        assert nt_items(s, "PP-CALL-ESC")
    assert _do(db, cs.call_receive, c["call_seq"], pc)["status_name"] == "접수"


def test_pop_calls_api(db, pop_login, pop_worker):  # 03 5.6 P03-05: 호출·내 단말의 호출·받는 사람의 응답 목록·접수·조치완료
    freeze(at(9))
    from .helpers import long_idle

    long_idle(db)
    pop_worker("TPK0041")
    w = pop_login("TPK0041")
    d = w.get("/api/v1/pop/pp/calls").json()
    assert {k["name"] for k in d["kinds"]} == {"작업", "품질", "기타"} and d["answer"] == []
    assert any(x["name"] == "검사 요청" and x["call_kind_name"] == "품질" for x in d["reasons"])
    c = w.post("/api/v1/pop/pp/calls", json={"call_kind": "작업", "call_reason": "작업지시 확인", "memo": "도면 개정?"}).json()
    assert w.get("/api/v1/pop/pp/calls").json()["mine"][0]["call_seq"] == c["call_seq"]
    assert w.get("/api/v1/pop/pp/main").json()["head"]["call_blink"] is True
    assert w.post(f"/api/v1/pop/pp/calls/{c['call_seq']}/receive").status_code == 403  # WORKER에는 PP.CALL.RESPOND가 없다
    fm = pop_login(FOREMAN)
    assert [x["call_seq"] for x in fm.get("/api/v1/pop/pp/calls").json()["answer"]] == [c["call_seq"]]
    assert fm.post(f"/api/v1/pop/pp/calls/{c['call_seq']}/receive").json()["status_name"] == "접수"
    r = fm.post(f"/api/v1/pop/pp/calls/{c['call_seq']}/done", json={"action_note": "개정 Rev.3 확인"})
    assert r.status_code == 200 and r.json()["status_name"] == "완료"
