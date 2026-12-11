"""03 7.12 IF-PMS-06 제작 실적 수신(서명한 요청으로 `POST /if/v1/pms/actuals`).

본문은 ERP가 보내는 모양이다: `{erp_pjt_no, sec_grade, data_origin, rows: [{task_key, notice_no, act_from, act_to, rate_raw(0~1 문자열), wo_done, wo_total,
wo_rework, last_result_at}]}`. 작업 A = `wkkit`의 4.5.3(담당 mem, 승인자 PM).
"""

import json
import uuid
from datetime import date

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.integration import accounts
from plant_common.integration.outbox import held_count
from plant_common.integration.signing import derive_sign_key, sign_headers

from pms.modules.sy.models import IfAccount, IfLog, NtItem, NtRule
from pms.modules.wk import actual
from pms.modules.wk import erp_actual
from pms.modules.wk import services as wk
from pms.modules.wk.models import WkActualLog, WkActualReq, WkErpActual

from .wkkit import NOW, build, fakes

URL = "/if/v1/pms/actuals"


@pytest.fixture()
def key(db):
    with db() as s:
        return accounts.issue_key(s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-pms")).one())


def post(client, raw, payload, *, rid=None):
    body = json.dumps(payload, ensure_ascii=False).encode()
    return client.post(URL, content=body, headers=sign_headers("erp-to-pms", derive_sign_key(raw), body, method="POST", url=URL, request_id=rid))


def row(task_key, notice=1, rate_raw="0.4", done=2, total=5, rework=0, af="2026-12-21", at=None):
    return {"task_key": task_key, "notice_no": notice, "act_from": af, "act_to": at, "rate_raw": rate_raw, "wo_done": done, "wo_total": total,
            "wo_rework": rework, "last_result_at": "2027-01-08T09:30:00"}


def body(no, *rows):
    return {"erp_pjt_no": no, "sec_grade": 3, "data_origin": 1, "rows": list(rows)}


@pytest.fixture()
def world(db, make_user, monkeypatch):
    u = dict(pm=make_user("wkef_pm", ["PM"]), mem=make_user("wkef_mem", ["GENERAL"]))
    fx = fakes(monkeypatch)
    with db() as s:
        w = build(s, "WKEF-001", pm=u["pm"], member=u["mem"])
        ids = dict(pjt=w.pjt, a=w.t3.task_seq, b=w.t2.task_seq, akey=w.t3.task_key, bkey=w.t2.task_key, modkey=w.mod.task_key, donekey=w.t1.task_key)
    return type("W", (), {**u, **ids, "fx": fx})


def reqs(db, task_seq):
    with db() as s:
        return [(code_name(r.req_status_cd), code_name(r.source_cd), r) for r in s.scalars(select(WkActualReq).where(WkActualReq.task_seq == task_seq).order_by(WkActualReq.req_seq))]


def notes(db, user_seq):
    with db() as s:
        return list(s.scalars(select(NtItem).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(NtRule.rule_cd == "WK-APPROVE-REQ", NtItem.recipient_seq == user_seq)))


@pytest.mark.parametrize("raw, done, total, want", [
    ("0.75", 3, 4, 75), ("0.4", 2, 5, 40), ("0.999", 4, 5, 99), ("1", 5, 5, 100), ("1.0", 4, 5, 99),  # 100은 모든 작업지시가 끝났을 때만
    ("0.6666", 2, 3, 66), ("0", 0, 4, 0), ("75", 3, 4, 75),  # 0~1이 아니면 이미 %
])
def test_7_12_rate_suggestion_is_scaled_and_floored(raw, done, total, want):
    """# 03 7.12 5: 완료율 제안값이 0~1이면 ×100 한 뒤 내림. 100은 모든 작업지시가 완료일 때만 나온다."""
    from decimal import Decimal

    assert erp_actual.to_rate(Decimal(raw), done, total) == want


def test_7_12_creates_doing_request_from_erp(client, key, db, world):
    """# 03 7.12 6 / 4.2: 진행중 요청이 없으면 새 진행중 요청(출처 ERP, 요청자 `SYSTEM-ERP`, 승인자 PM). `wk_erp_actual`에 요청ID·근거·결과가 남고, 승인자에게 `WK-APPROVE-REQ`."""
    rid = str(uuid.uuid4())
    with clock.freeze(NOW):
        r = post(client, key, body("WKEF-001", row(world.akey, rework=1)), rid=rid)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["result"] == "ok" and j["processed"] == 1 and j["errors"] == [] and j["warnings"] == []
    (st, src, req), = reqs(db, world.a)
    assert (st, src) == ("진행중", "ERP 제작 실적") and req.rate == 40 and req.erp_rate == 40 and req.before_rate == 0
    assert req.act_from == date(2026, 12, 21) and req.act_to is None and req.approver_seq == world.pm
    assert req.erp_basis == "작업지시 5건 중 2건 완료 (재작업지시 1건 제외)"
    assert req.after_text == "ERP 제작 실적 (통지 1): 작업지시 5건 중 2건 완료"
    with db() as s:
        from pms.modules.sy.models import SyUser

        assert s.get(SyUser, req.requester_seq).login_id == "SYSTEM-ERP" and req.act_dept_seq is None
        e = s.scalars(select(WkErpActual).where(WkErpActual.task_key == world.akey)).one()
        assert e.if_request_id == rid and e.result_cd == "요청 생성" and e.req_seq == req.req_seq and e.rate == 40 and str(e.rate_raw) == "0.4000"
        assert (e.wo_done, e.wo_total, e.wo_rework, e.notice_no, e.erp_pjt_no) == (2, 5, 1, 1, "WKEF-001")
        assert [g.action for g in s.scalars(select(WkActualLog).where(WkActualLog.task_seq == world.a))] == ["ERP 수신"]
    assert len(notes(db, world.pm)) == 1


def test_7_12_notice_order_is_enforced(client, key, db, world):
    """# 03 7.12 2: (프로젝트번호, 작업 키)의 처리한 최대 통지 순번 이하는 무시(200). 더 큰 순번이면 진행중 ERP 요청을 갱신한다(`요청 갱신`, 이력 `ERP 갱신`)."""
    with clock.freeze(NOW):
        post(client, key, body("WKEF-001", row(world.akey, notice=3, rate_raw="0.4")))
        r = post(client, key, body("WKEF-001", row(world.akey, notice=2, rate_raw="0.9", done=4)))
        assert r.status_code == 200 and r.json()["processed"] == 0 and r.json()["skipped"] == 1
        post(client, key, body("WKEF-001", row(world.akey, notice=4, rate_raw="0.6", done=3)))
    (st, src, req), = reqs(db, world.a)  # 같은 요청이 갱신됐다
    assert req.rate == 60 and req.erp_rate == 60 and "통지 4" in req.after_text
    with db() as s:
        assert [e.result_cd for e in s.scalars(select(WkErpActual).where(WkErpActual.task_key == world.akey).order_by(WkErpActual.notice_no))] == ["요청 생성", "요청 갱신"]
        assert [g.action for g in s.scalars(select(WkActualLog).where(WkActualLog.task_seq == world.a))] == ["ERP 수신", "ERP 갱신"]
    assert len(notes(db, world.pm)) == 1  # 같은 날 같은 작업은 한 번(중복 키 task_key)


def test_7_12_attaches_erp_values_to_assignee_request(client, key, db, world):
    """# 03 7.12 8: 진행중 요청이 담당자 출처이면 요청 값은 그대로 두고 `erp_*` 칸에 ERP 값을 적는다(`담당자 요청에 붙임`)."""
    with clock.freeze(NOW):
        with db() as s:
            actual.save_draft(s, task_seq=world.a, user_seq=world.mem, act_from=date(2026, 12, 21), act_to=None, rate=30)
            actual.request_approval(s, task_seqs=[world.a], user_seq=world.mem)
        post(client, key, body("WKEF-001", row(world.akey, rate_raw="0.6", done=3)))
    (st, src, req), = reqs(db, world.a)
    assert src == "담당자" and req.rate == 30 and req.erp_rate == 60 and req.erp_basis.startswith("작업지시 5건 중 3건")
    with db() as s:
        assert s.scalars(select(WkErpActual).where(WkErpActual.task_key == world.akey)).one().result_cd == "담당자 요청에 붙임"


def test_7_12_keeps_existing_draft_and_flags_rate_down(client, key, db, world):
    """# 03 7.12 6·끝: 작성 행이 있어도 그대로 두고 새 진행중 요청을 만든다. 완료율이 낮아지는 수신도 들어오며 `rate_down_yn`이 켜진다."""
    from pms.modules.pj.models import WbTask

    with clock.freeze(NOW):
        with db() as s:
            actual.save_draft(s, task_seq=world.a, user_seq=world.mem, act_from=date(2026, 12, 21), act_to=None, rate=10)
            t = s.get(WbTask, world.a)
            t.done_rate, t.act_from = 75, date(2026, 12, 21)
        post(client, key, body("WKEF-001", row(world.akey, rate_raw="0.5", done=2, total=4)))
    got = reqs(db, world.a)
    assert [(a, b) for a, b, _ in got] == [("작성", "담당자"), ("진행중", "ERP 제작 실적")]
    assert got[1][2].rate_down_yn is True and got[1][2].before_rate == 75


def test_7_12_ignores_done_and_gate_tasks_with_warnings(client, key, db, world):
    """# 03 7.12 3·4: 완료(100% 승인) 작업은 무시(200, 경고), 게이트 작업도 무시(경고). 기록은 남는다."""
    world.fx.gates.add(world.a)
    with clock.freeze(NOW):
        r = post(client, key, body("WKEF-001", row(world.donekey, rate_raw="1", done=5), row(world.akey)))
    j = r.json()
    assert r.status_code == 200 and j["errors"] == [] and j["warnings"] == [
        f"{world.donekey}: 무시(완료 작업)", f"{world.akey}: 무시(게이트 작업)"]
    assert reqs(db, world.a) == []
    with db() as s:
        assert sorted(e.result_cd for e in s.scalars(select(WkErpActual).where(WkErpActual.erp_pjt_no == "WKEF-001"))) == ["무시(게이트 작업)", "무시(완료 작업)"]


def test_7_12_errors_per_row_keep_other_rows(client, key, db, world):
    """# 03 7.12 1: 없는 작업 키는 `작업 키 없음`, 요약 행은 `말단 작업 아님`. 한 줄의 오류가 나머지 줄을 막지 않는다."""
    with clock.freeze(NOW):
        r = post(client, key, body("WKEF-001", row("0" * 36), row(world.modkey), row(world.akey)))
    j = r.json()
    assert r.status_code == 200 and j["processed"] == 1
    assert [(e["code"], e["message"]) for e in j["errors"]] == [("task_not_found", "작업 키 없음"), ("not_leaf", "말단 작업 아님")]
    assert len(reqs(db, world.a)) == 1


def test_7_12_unknown_project_is_held_until_project_exists(client, key, db, world):
    """# 03 7.12 끝: 프로젝트가 아직 PMS에 없으면 01 `hold_inbound("프로젝트 없음 번호")`(200, held 1). 02가 만든 뒤 `release_hold`로 다시 처리된다."""
    with clock.freeze(NOW):
        r = post(client, key, body("WKEF-NOPE", row(world.akey)))
    assert r.status_code == 200 and r.json()["held"] == 1 and r.json()["processed"] == 0
    with db() as s:
        assert held_count("프로젝트 없음 WKEF-NOPE", session=s) == 1


def test_7_12_bad_body_is_422_and_duplicate_request_id_409(client, key, db, world):
    """# 03 7.12 / 연동 계약 6절: 프로젝트번호가 없으면 422, 같은 요청 ID는 공용 수신이 409로 거절."""
    r = post(client, key, {"rows": []})
    assert r.status_code == 422
    rid = str(uuid.uuid4())
    with clock.freeze(NOW):
        assert post(client, key, body("WKEF-001", row(world.akey)), rid=rid).status_code == 200
        assert post(client, key, body("WKEF-001", row(world.akey, notice=2)), rid=rid).status_code == 409


def test_7_12_erp_request_normalizes_100_percent_and_dates(db, world):
    """# 03 7.12·7.1: ERP 100%는 완료일이 필요하므로 마지막 실적 일시의 날짜로 채우고, 100 미만이면 완료일을 비운다. 승인 때 7.2절 3·4를 다시 본다."""
    with clock.freeze(NOW), db() as s:
        out = wk.wk_receive_actuals(s, body=body("WKEF-001", row(world.akey, rate_raw="1", done=5, total=5, at="2027-01-01"),
                                                 row(world.bkey, rate_raw="0.5", done=1, total=2, af=None, at="2027-01-05")), if_request_id="r1")
        assert out["processed"] == 2 and out["errors"] == []
        a = reqs_s(s, world.a)
        assert (a.rate, a.act_to) == (100, date(2027, 1, 1))
        b = reqs_s(s, world.b)
        assert (b.rate, b.act_to, b.act_from) == (50, None, date(2027, 1, 8))  # 시작일이 없으면 마지막 실적 일자


def reqs_s(s, task_seq):
    return s.scalars(select(WkActualReq).where(WkActualReq.task_seq == task_seq)).one()
