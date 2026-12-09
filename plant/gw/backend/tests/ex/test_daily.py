"""04 7.10 `EX.DAILY`(번호마다), 7.11 `EX-DAILY-CHECK`, 4.9절 `AP.DAILY`와의 경계. `run_task_now("EX.DAILY")`로 예약 작업을 그대로 돈다."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta

import httpx
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.jobs import JOBS, run_task_now

from gw.modules.ap.daily import erp_noreply_docs
from gw.modules.ex.daily import ex_daily_check_targets, run_daily
from gw.modules.ex.drafts import draft_cancel
from gw.modules.ex.models import ExDocMap, ExDraft
from gw.modules.nt.services import EXTRACTORS
from gw.modules.sy.models import SyAttachFile, SyJobRun
from tests.ifhelp import signed_post

from . import samples as sm
from .flow import alerts, completed, link_of, make_submitted, peer, reply_body

MON = datetime(2026, 11, 23, 7, 20)  # 월요일
UNREACHED = httpx.Response  # (이름만: 아래 핸들러)


def failing(req):
    return httpx.Response(422, json={"result": "error", "message": "x"})


def card(db, rule="EX-DAILY-CHECK"):
    import json

    from gw.modules.nt.models import NtItem, NtRule

    with db() as s:
        rule_seq = s.scalars(select(NtRule.rule_seq).where(NtRule.rule_cd == rule)).one()
        return [json.loads(c) for (c,) in s.execute(select(NtItem.card_json).where(NtItem.rule_seq == rule_seq).order_by(NtItem.item_seq))]


def lines_of(card_) -> dict:
    return {x["label"]: x["value"] for x in card_["lines"]}


def test_job_registered_and_extractor_registered(app):  # 4.9절·9.3절: `EX.DAILY` 작업 처리, `EX-DAILY-CHECK`의 @nt_extractor
    assert JOBS["EX.DAILY"] is not None and "EX-DAILY-CHECK" in EXTRACTORS


def test_7101_notify_unresolved_counts_failed_cancelled_and_aged_wait(post, db, app, demo_client):  # 7.10 1단계: notify_state 실패·취소, 또는 대기가 ex.notify_warn_min(10분) 넘음. 대기 10분 안은 세지 않는다
    peer(app, failing)
    d = make_submitted(post, db, demo_client)  # 상신 실패
    clock.set_frozen(MON)
    with db() as s:
        assert run_daily(s, MON.date(), since=MON - timedelta(days=1), at=MON, put=False)["notify"] == 1
    peer(app, lambda req: httpx.Response(503, json={"result": "error"}))  # 5xx: 대기
    d2 = make_submitted(post, db, demo_client, lambda: {**sm.pur_pms(), "appr_round": 3, "erp_doc_no": "PUApproReq202611160009"},
                        received=datetime(2026, 11, 23, 8, 0), at=datetime(2026, 11, 23, 8, 5))
    with db() as s:
        clock.set_frozen(datetime(2026, 11, 23, 8, 12))
        assert run_daily(s, date(2026, 11, 23), since=datetime(2026, 11, 22), at=datetime(2026, 11, 23, 8, 12), put=False)["notify"] == 1  # 대기 7분
        assert run_daily(s, date(2026, 11, 23), since=datetime(2026, 11, 22), at=datetime(2026, 11, 23, 8, 16), put=False)["notify"] == 2  # 대기 11분
    _ = d, d2


def test_7102_fail_unresolved_after_24_hours(post, db, app, demo_client, client):  # 7.10 2단계: 마지막 회신이 확정실패이고 ex.fail_open_hours(24시간) 지남. 문서마다 EX-CONFIRM-FAIL을 다시 보내지 않는다
    d = completed(post, db, app, demo_client)
    clock.set_frozen(datetime(2026, 11, 19, 10, 2, 41))
    signed_post(client, "/gw/approval-results", reply_body(d["doc_id"], reply_kind="확정실패", reason="거래중지", erp_status="결재중", confirm_name=None,
                                                          confirmed_at=None, confirmer_emp_no=None, confirmer_name=None, result=None),
                request_id=str(uuid.uuid4()))
    n_fail_alerts = len(alerts(db, "EX-CONFIRM-FAIL"))
    with db() as s:
        assert run_daily(s, date(2026, 11, 20), since=datetime(2026, 11, 19), at=datetime(2026, 11, 20, 9, 0), put=False)["fail"] == 0  # 23시간
        assert run_daily(s, date(2026, 11, 20), since=datetime(2026, 11, 19), at=datetime(2026, 11, 20, 10, 3), put=False)["fail"] == 1
    assert len(alerts(db, "EX-CONFIRM-FAIL")) == n_fail_alerts  # 문서 알림을 다시 만들지 않는다


def test_7102_resolved_fail_not_counted(post, db, app, demo_client, client):  # 7.13 (3): 마지막 회신이 성공이면 확정실패 미해결로 세지 않는다
    d = completed(post, db, app, demo_client)
    clock.set_frozen(datetime(2026, 11, 19, 10, 2, 41))
    f = dict(reply_kind="확정실패", reason="거래중지", erp_status="결재중", confirm_name=None, confirmed_at=None, confirmer_emp_no=None, confirmer_name=None, result=None)
    signed_post(client, "/gw/approval-results", reply_body(d["doc_id"], reply_serl=1, **f), request_id=str(uuid.uuid4()))
    signed_post(client, "/gw/approval-results", reply_body(d["doc_id"], reply_serl=2), request_id=str(uuid.uuid4()))
    with db() as s:
        assert run_daily(s, date(2026, 11, 23), since=datetime(2026, 11, 22), at=datetime(2026, 11, 23, 7, 20), put=False)["fail"] == 0


def reject_a_doc(post, db, app, demo_client):
    def erp(req):
        return httpx.Response(409, json={"result": "error", "code": "conflict", "message": "만료"})

    peer(app, erp)
    return make_submitted(post, db, demo_client)


def test_7103_erp_rejected_docs_since_last_run(post, db, app, demo_client):  # 7.10 3단계: 지난 실행 뒤 ERP거절이 된 문서만(사건 때 EX-SUBMIT-REJECTED가 이미 갔다)
    d = reject_a_doc(post, db, app, demo_client)
    assert code_name(link_of(db, d["doc_id"])["link_state"]) == "ERP거절"
    ended = link_of(db, d["doc_id"])["ended_at"]
    with db() as s:
        assert run_daily(s, ended.date(), since=ended - timedelta(hours=1), at=ended + timedelta(hours=1), put=False)["reject"] == 1
        assert run_daily(s, ended.date(), since=ended + timedelta(minutes=5), at=ended + timedelta(hours=1), put=False)["reject"] == 0


def test_7104_pair_mismatch_from_rejects_and_seen_values(post, db, app, put_env):  # 7.10 4단계: 지난 실행 뒤 문서종류없음·양식코드다름 거절, erp_seen_*가 기대값과 다른 매핑. 문서 종류 수로 센다
    clock.set_frozen(datetime(2026, 11, 22, 10, 0))
    assert post({**sm.pur_pms(), "doc_kind_cd": "NoSuchKind"}).status_code == 422  # 문서종류없음
    assert post({**sm.pur_pms(), "gw_form_cd": "ERP_SLIP"}).status_code == 422  # 양식코드다름(ApprovalReqPMS)
    assert post({**sm.pur_pms(), "gw_form_cd": "ERP_SLIP"}).status_code == 422  # 같은 종류 또 → 종류 수는 둘
    with db() as s:
        assert run_daily(s, date(2026, 11, 23), since=datetime(2026, 11, 22), at=MON, put=False)["mismatch"] == 2
        assert run_daily(s, date(2026, 11, 23), since=datetime(2026, 11, 23), at=MON, put=False)["mismatch"] == 0  # 지난 실행 앞의 것은 이미 세었다
    with db() as s:  # ERP가 보낸 확정명이 기대값과 다름(받아들이되 경고로 남은 값)
        m = s.scalars(select(ExDocMap).where(ExDocMap.doc_kind_cd == "PjtBudget")).one()
        m.erp_seen_at, m.erp_seen_confirm_name = datetime(2026, 11, 23, 1, 0), "다른확정"
    with db() as s:
        assert run_daily(s, date(2026, 11, 23), since=datetime(2026, 11, 23), at=MON, put=False)["mismatch"] == 1


def test_7105_purge_closed_drafts_after_keep_days(post, db, put_env):  # 7.10 5단계: 만료·취소 + ex.expired_body_keep_days(7일) 지남, purged_at 없음 → 본문·추천 결재선 비움, ERP 첨부 사본 삭제 표시. 행·해시·번호는 남긴다
    put_env("if.erp_base_url", "http://erp.test")
    clock.set_frozen(datetime(2026, 11, 18, 9, 12, 4))
    p = sm.pur_pms()
    p["attachments"] = [sm.attachment()]
    a = post(p).json()["draft_no"]
    b = post({**sm.slip()}).json()["draft_no"]
    c = post({**sm.budget()}).json()["draft_no"]  # 작성중인 채: 정리 대상 아님
    with db() as s:
        da, dbb = (s.scalars(select(ExDraft).where(ExDraft.draft_no == x)).one() for x in (a, b))
        draft_cancel(dbb.draft_seq, "주소 유출 신고", None, session=s)
    clock.set_frozen(datetime(2026, 11, 18, 9, 43))
    run_task_now("EX.DRAFT.EXPIRE")  # a·c는 유효 시각 지남 → 만료(c도). b는 이미 취소
    with db() as s:
        for x in (a, b):
            d = s.scalars(select(ExDraft).where(ExDraft.draft_no == x)).one()
            assert d.body_json is not None and d.purged_at is None
        assert run_daily(s, date(2026, 11, 25), since=datetime(2026, 11, 24), at=datetime(2026, 11, 25, 9, 10), put=False)["purged"] == 0  # 7일이 안 됨
    with db() as s:
        out = run_daily(s, date(2026, 11, 25), since=datetime(2026, 11, 24), at=datetime(2026, 11, 25, 9, 44), put=False)
        assert out["purged"] == 3
        for x in (a, b, c):
            d = s.scalars(select(ExDraft).where(ExDraft.draft_no == x)).one()
            assert d.body_json is None and d.suggested_json is None and d.purged_at == datetime(2026, 11, 25, 9, 44)
            assert d.body_hash and d.draft_no and d.erp_body_hash  # 행·해시·번호는 남긴다
        da = s.scalars(select(ExDraft).where(ExDraft.draft_no == a)).one()
        f = s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == da.attach_group_seq)).one()
        assert f.is_deleted and f.delete_reason == "상신되지 않은 연동 작성 건"
        assert run_daily(s, date(2026, 11, 25), since=datetime(2026, 11, 24), at=datetime(2026, 11, 25, 9, 50), put=False)["purged"] == 0  # 한 번만


def test_7105_not_purged_when_still_doing_or_submitted(post, db, app, demo_client):  # 7.10 5단계: 작성중·상신됨은 정리하지 않는다
    peer(app)
    make_submitted(post, db, demo_client)
    with db() as s:
        assert run_daily(s, date(2026, 12, 30), since=datetime(2026, 12, 29), at=datetime(2026, 12, 30, 7, 20), put=False)["purged"] == 0
        assert s.scalars(select(ExDraft)).one().body_json is not None


def test_7106_sends_card_only_when_1_to_4_nonzero_and_records_counts(post, db, app, demo_client):  # 7.10 6단계 + 7.11 EX-DAILY-CHECK: 단계 1~4가 모두 0이면 알림을 보내지 않는다. 실행 기록에 단계마다 건수
    clock.set_frozen(datetime(2026, 11, 17, 7, 20))  # 화요일
    run = run_task_now("EX.DAILY")
    assert card(db) == []
    with db() as s:
        r = s.get(SyJobRun, run)
        assert "1 통지 미해결 0건" in r.gw_detail and "6 EX-DAILY-CHECK 0건" in r.gw_detail
    d = reject_a_doc(post, db, app, demo_client)
    ended = link_of(db, d["doc_id"])["ended_at"]
    clock.set_frozen(datetime(2026, 11, 19, 7, 20))  # 지난 실행(11-17) 뒤에 닫힌 문서(11-18)
    run = run_task_now("EX.DAILY")
    cards = card(db)
    assert len(cards) == 2  # 결재관리자·시스템관리자(수신자마다 한 장)
    ln = lines_of(cards[0])
    assert ln["통지 미해결"] == "0건" and ln["ERP 거절"] == "1건"  # 거절로 닫힌 건은 3단계 몫이라 통지 미해결로 세지 않는다 and ln["확정실패 미해결"] == "0건" and ln["짝 불일치"] == "0건"
    assert cards[0]["title"] == "(ERP 연동) 매일 점검"
    with db() as s:
        r = s.get(SyJobRun, run)
        assert "3 ERP 거절 1건" in r.gw_detail and r.processed_count == 2
    users = {u for u, _, _ in alerts(db, "EX-DAILY-CHECK")}
    assert users and all(k == "EX-DAILY:2026-11-19" for _, k, _ in alerts(db, "EX-DAILY-CHECK"))
    run_task_now("EX.DAILY")  # 같은 날 다시 돌려도 카드는 겹치지 않는다(중복 키)
    assert len(card(db)) == 2


def test_710_job_skips_weekend(db):  # 4.9절: 매일 07:20, 주말 건너뜀
    clock.set_frozen(datetime(2026, 11, 22, 7, 20))  # 일요일
    run = run_task_now("EX.DAILY")
    with db() as s:
        assert "주말" in s.get(SyJobRun, run).gw_detail


def test_extractor_gives_row_unless_ex_daily_already_put(post, db, app, demo_client):  # 9.3절 @nt_extractor: NT.DAILY가 부른다. EX.DAILY가 이미 넣었으면(같은 중복 키) 겹치지 않는다
    d = reject_a_doc(post, db, app, demo_client)
    ended = link_of(db, d["doc_id"])["ended_at"]
    day = ended.date() + timedelta(days=1)
    clock.set_frozen(datetime.combine(day, datetime.min.time()).replace(hour=8, minute=10))
    with db() as s:
        rows = ex_daily_check_targets(day)
        assert len(rows) == 1
        rec, target, params, dedup = rows[0][:4]
        assert {r for _, r in rec} == {"결재관리자", "시스템관리자"} and dedup == f"EX-DAILY:{day.isoformat()}"
        assert params["notify_n"] == 0 and params["reject_n"] == 1 and params["date"] == day.isoformat()
        assert "EX-DAILY-CHECK" in EXTRACTORS
    run_task_now("EX.DAILY")  # 평일에 EX.DAILY가 먼저 넣고
    with db() as s:
        assert ex_daily_check_targets(day) == [] or day.weekday() >= 5  # 추출기는 겹치지 않는다(주말이면 EX.DAILY가 건너뛴다)


def test_49_boundary_with_ap_daily_noreply(post, db, app, demo_client, client):  # 4.9절 경계: 완료 이벤트가 ERP에 닿지 못한 문서는 EX.DAILY가(통지 미해결), 닿았는데 회신이 없는 문서는 03 AP.DAILY가 센다. 같은 문서가 두 알림에 함께 나오지 않는다
    from gw.modules.ifm.outbound import dispatch_due

    unacked = {"on": True}

    def erp(req):
        if unacked["on"]:
            return httpx.Response(503, json={"result": "error"})
        return httpx.Response(200, json={"result": "ok", "processed": 1})

    peer(app, erp)
    d = make_submitted(post, db, demo_client)
    from .flow import act

    act(db, d["doc_id"], sm.KIM, "협조", "동의", at=datetime(2026, 11, 18, 11, 5))
    act(db, d["doc_id"], sm.NOH, "승인", "승인", at=datetime(2026, 11, 18, 15, 40))
    act(db, d["doc_id"], "070002", "전결", "전결", at=datetime(2026, 11, 19, 10, 2, 15))
    after = datetime(2026, 11, 20, 10, 0)
    clock.set_frozen(after)
    with db() as s:
        assert erp_noreply_docs(s, after) == []  # 완료 이벤트가 닿지 않았다 → 03은 세지 않는다
        assert run_daily(s, after.date(), since=after - timedelta(days=1), at=after, put=False)["notify"] == 1  # EX.DAILY가 센다
    unacked["on"] = False  # ERP가 돌아와 앞 순번부터 차례로 받는다
    for _ in range(5):
        clock.set_frozen(clock.now() + timedelta(minutes=40))
        dispatch_due()
    assert link_of(db, d["doc_id"])["done_acked_yn"] is True
    later = clock.now() + timedelta(hours=3)
    with db() as s:
        assert [x.doc_id for x in erp_noreply_docs(s, later)] == [d["doc_id"]]  # 닿았는데 회신이 없다 → 03이 센다
        assert run_daily(s, later.date(), since=later - timedelta(days=1), at=later, put=False)["notify"] == 0
