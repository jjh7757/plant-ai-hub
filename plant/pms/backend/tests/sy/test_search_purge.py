"""통합 검색(01 5.19절)·보관 정리(7.10절)·예약 작업 `SY.LOG.PURGE`·`SY.SESSION.PURGE`·`SY.SYNC.CHECK`(7.6절 끝)·`IF-HOLD-AGED` 추출."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Invalid
from plant_common.integration.outbox import enqueue
from plant_common.jobs import run_task_now

from pms.modules.sy import search as search_mod
from pms.modules.sy.jobs.sync_check import hold_aged_targets, notify_if_failed
from pms.modules.sy.models import (
    IfLog, IfOutbox, NtItem, NtMail, SyAuditLog, SyDownloadLog, SyJobRun, SyLoginLog, SySession, SyUser,
)
from pms.modules.sy.notify import EXTRACTORS, nt_put
from pms.modules.sy.purge import PURGES, purge, purge_all
from pms.modules.sy.search import PER_KIND_LIMIT, kinds, run_search, search_provider

from .test_access import mk_project, mk_team


@pytest.fixture()
def providers():
    """시험용 검색 종류를 등록하고 시험이 끝나면 지운다."""
    before = dict(search_mod.PROVIDERS)
    yield
    search_mod.PROVIDERS.clear()
    search_mod.PROVIDERS.update(before)


# ---------------------------------------------------------------- 통합 검색 (5.19절)


def test_run_search_drops_rows_of_projects_the_user_cannot_see(db, make_user, providers):  # 01 5.19 규칙
    u = make_user("sr1", ["GENERAL"])
    with db() as s:
        mine, other, secret = mk_project(s, "SR-1"), mk_project(s, "SR-2"), mk_project(s, "SR-3", "통제기술")
        mk_team(s, mine, u, "팀원")

    @search_provider("시험작업")
    def _provider(s, user_seq, q, limit):  # 제공 처리가 거르지 못한 경우: 볼 수 없는 프로젝트 행도 그대로 돌려준다
        return [{"title": f"{q} 작업 {p}", "pjt_seq": p, "status": "진행"} for p in (mine, other, secret)] + [
            {"title": f"{q} 프로젝트 없는 행"}]

    with db() as s:
        out = run_search(s, u, "용접")
    rows = out["시험작업"]
    assert [r["pjt_seq"] for r in rows if r.get("pjt_seq")] == [mine]
    assert any(r["title"].endswith("프로젝트 없는 행") for r in rows)  # 프로젝트에 속하지 않는 행은 남는다
    assert rows[0]["pjt_no"] == "SR-1" and rows[0]["kind"] == "시험작업"


def test_run_search_caps_each_kind_at_20_and_filters_by_kind(db, make_user, providers):  # 01 5.19 "종류마다 최대 20건"
    u = make_user("sr2", ["GENERAL"])

    @search_provider("시험많음")
    def _many(s, user_seq, q, limit):
        return [{"title": f"결과 {i}"} for i in range(60)]

    with db() as s:
        out = run_search(s, u, "결과")
        assert len(out["시험많음"]) == PER_KIND_LIMIT == 20
        only = run_search(s, u, "결과", kind="시험많음")
        assert list(only) == ["시험많음"]


def test_run_search_rejects_short_query_and_registry_is_unique(db, make_user, providers):
    u = make_user("sr3", ["GENERAL"])
    with db() as s, pytest.raises(Invalid):
        run_search(s, u, " 가 ")  # 두 글자 이상
    with pytest.raises(ValueError):
        @search_provider("사람")  # 01이 이미 등록한 종류를 다른 모듈이 다시 등록할 수 없다
        def _dup(s, user_seq, q, limit):  # pragma: no cover
            return []

    assert "사람" in kinds()


def test_people_search_by_name_emp_no_and_dept_active_only(db, make_user, make_dept, providers):  # 01 5.19 사람 검색
    dept = make_dept("SRD1", "검색전용부서")
    a = make_user("sp1", ["GENERAL"], name="강용접", dept_seq=dept)
    b = make_user("sp2", ["GENERAL"], name="나조립", dept_seq=dept)
    gone = make_user("sp3", ["GENERAL"], name="다퇴직", dept_seq=dept)
    with db() as s:
        s.get(SyUser, gone).emp_status_cd = code("1001", "퇴직", session=s)
        s.get(SyUser, a).dept_seq = dept
    with db() as s:
        by_name = run_search(s, a, "강용접", kind="사람")["사람"]
        assert [r["user_seq"] for r in by_name] == [a] and "sp1" in by_name[0]["title"]
        by_no = run_search(s, a, "sp2", kind="사람")["사람"]
        assert [r["user_seq"] for r in by_no] == [b]
        by_dept = {r["user_seq"] for r in run_search(s, a, "검색전용", kind="사람")["사람"]}
        assert by_dept == {a, b}  # 퇴직자(gone)는 안 나온다
        system = run_search(s, a, "시스템", kind="사람")["사람"]
        assert all("SYSTEM" not in r["title"] for r in system)  # 시스템 계정은 사람이 아니다


# ---------------------------------------------------------------- 보관 정리 (7.10절)


def _old(days: int) -> datetime:
    return clock.now() - timedelta(days=days)


def test_purge_registry_has_01_log_tables_and_accepts_others(db):  # 01 7.10 / 9.5 @purge
    names = {p.table for p in PURGES}
    assert {"sy_login_log", "sy_audit_log", "sy_download_log", "nt_item", "nt_mail", "if_log"} <= names
    saved = list(PURGES)
    try:
        purge("sy_ui_text", "updated_at", "01.keep.nt_days")  # 다른 문서가 한 줄로 더한다
        assert any(p.table == "sy_ui_text" for p in PURGES)

        @purge("sy_ui_text", "updated_at", "01.keep.nt_days")  # 장식자로도 쓸 수 있다
        class _Marker:
            pass

        assert sum(p.table == "sy_ui_text" for p in PURGES) == 1  # 같은 테이블은 하나로
    finally:
        PURGES[:] = saved


def test_purge_all_deletes_only_rows_past_retention(db, make_user):  # 01 7.10: 로그인 2년, 감사·다운로드 5년, 알림 1년, 연동 기록 1년
    u = make_user("pg1", ["GENERAL"])
    ok = code("1013", "성공")
    with db() as s:
        def login(days):
            s.add(SyLoginLog(attempted_at=_old(days), login_id=f"old{days}", user_seq=u, result_cd=ok, auth_method="자체"))

        def audit(days):
            s.add(SyAuditLog(occurred_at=_old(days), actor_kind="시스템", actor_label="시스템", event_cd=code("1014", "계정생성"),
                             target_table="sy_user", target_label=f"a{days}"))

        def dl(days):
            s.add(SyDownloadLog(downloaded_at=_old(days), user_seq=u, menu_cd="T", max_grade_cd=code("1008", "공개"),
                                result_cd=code("1015", "허용"), pjt_list=str(days)))

        for d in (729, 731):
            login(d)
        for d in (1824, 1826):
            audit(d)
            dl(d)
        s.add(IfLog(direction_cd=code("1202", "받음"), if_no="IF-PMS-98", if_key="k364", created_at=_old(364)))
        s.add(IfLog(direction_cd=code("1202", "받음"), if_no="IF-PMS-98", if_key="k366", created_at=_old(366)))
        s.flush()
        gone = purge_all(s)
        assert gone["sy_login_log"] >= 1 and gone["sy_audit_log"] >= 1 and gone["sy_download_log"] >= 1 and gone["if_log"] >= 1
        left_login = {x for x in s.scalars(select(SyLoginLog.login_id)) if x.startswith("old")}
        assert left_login == {"old729"}
        assert {x for x in s.scalars(select(SyAuditLog.target_label)) if x.startswith("a1")} == {"a1824"}
        assert {x for x in s.scalars(select(SyDownloadLog.pjt_list)) if x.startswith("18")} == {"1824"}
        assert {x for x in s.scalars(select(IfLog.if_key)) if x.startswith("k3")} == {"k364"}


def test_purge_keeps_mail_that_a_live_item_points_to(db, make_user):  # nt_item → nt_mail 외래 키
    u = make_user("pg2", ["GENERAL"])
    with db() as s:
        def mail(subject):
            m = NtMail(recipient_seq=u, to_addr="a@example.invalid", mail_group_cd=code("1103", "단독"), base_date=date(2020, 1, 1),
                       subject=subject, body_html="x", item_count=1, status_cd=code("1104", "발송"), queued_at=_old(400),
                       created_at=_old(400))
            s.add(m)
            s.flush()
            return m

        kept = mail("지금도 가리키는 메일")
        mail("아무도 안 가리키는 메일")
        made = nt_put("IF-FAILED", [u], {}, {"if_no": "IF-PMS-98", "if_key": "k", "try_count": 6, "error": "x"}, dedup_key="pg2")
        s.get(NtItem, made[0]).mail_seq = kept.mail_seq
        s.flush()
        purge_all(s)
        subjects = set(s.scalars(select(NtMail.subject)))
        assert "지금도 가리키는 메일" in subjects and "아무도 안 가리키는 메일" not in subjects


def test_log_purge_job_reports_counts_and_empties_old_success_payloads(db, make_user):  # 01 7.10, SY.LOG.PURGE
    u = make_user("pg3", ["GENERAL"])
    with db() as s:
        s.add(SyLoginLog(attempted_at=_old(800), login_id="oldjob", user_seq=u, result_cd=code("1013", "성공"), auth_method="자체"))
        old = enqueue("IF-PMS-98", "old-payload", {"a": 1}, src=("x", 1), sec_grade=code("1008", "사내"))
        new = enqueue("IF-PMS-98", "new-payload", {"a": 1}, src=("x", 2), sec_grade=code("1008", "사내"))
        pending = enqueue("IF-PMS-98", "pending-payload", {"a": 1}, src=("x", 3), sec_grade=code("1008", "사내"))
        for row, done in ((old, _old(40)), (new, _old(5))):
            row.state_cd, row.done_at = code("1203", "성공"), done
        s.flush()
        seqs = (old.outbox_seq, new.outbox_seq, pending.outbox_seq)
    run_seq = run_task_now("SY.LOG.PURGE")
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert run.processed_count >= 2 and "sy_login_log 1건" in run.pms_detail and "payload " in run.pms_detail  # 시연 seed의 오래된 성공 건도 비워져 건수는 2 이상이다
        assert code("1205", "성공") == run.pms_result_cd
        assert s.scalars(select(SyLoginLog).where(SyLoginLog.login_id == "oldjob")).first() is None
        old_row, new_row, pending_row = (s.get(IfOutbox, x) for x in seqs)
        assert old_row.payload is None and new_row.payload and pending_row.payload  # 행은 남기고 오래된 성공 건의 본문만 비운다


# ---------------------------------------------------------------- 세션 정리


def test_session_purge_removes_ended_and_expired_sessions_only(db, make_user):  # SY.SESSION.PURGE
    u = make_user("ss1", ["GENERAL"])
    now = clock.now()
    with db() as s:
        def sess(h, **kw):
            s.add(SySession(session_hash=h * 64, user_seq=u, issued_at=now, last_seen_at=now, expires_at=kw.pop("expires", now + timedelta(hours=1)),
                            **kw))

        sess("a", ended_at=now, end_reason="로그아웃")
        sess("b", expires=now - timedelta(minutes=1))
        sess("c")
    run_seq = run_task_now("SY.SESSION.PURGE")
    with db() as s:
        left = set(s.scalars(select(SySession.session_hash).where(SySession.user_seq == u)))
        assert left == {"c" * 64}
        assert s.get(SyJobRun, run_seq).processed_count >= 2


# ---------------------------------------------------------------- 동기화 미수신 점검 (7.6절 끝)


def _clear_sync_logs(s) -> None:
    """시연 seed가 ERP의 실제 IF-PMS-01 수신 기록(시나리오 날짜)을 남긴다. 미수신 점검 시험은 자기가 만든 기록만 보게 지운다."""
    s.execute(IfLog.__table__.delete().where(IfLog.if_no == "IF-PMS-01"))


def _sync_log(s, hours_ago: float, result: str = "성공") -> None:
    s.add(IfLog(direction_cd=code("1202", "받음"), if_no="IF-PMS-01", if_key="sync", started_at=clock.now() - timedelta(hours=hours_ago),
                ended_at=clock.now() - timedelta(hours=hours_ago), pms_result_cd=code("1205", result),
                created_at=clock.now() - timedelta(hours=hours_ago)))


def _alerts(db, user: int) -> list[NtItem]:
    with db() as s:
        return list(s.scalars(select(NtItem).where(NtItem.recipient_seq == user, NtItem.message.contains("IF-PMS-01"))))


def test_sync_check_alerts_after_missing_hours(db, make_user):  # 01 7.6 끝: 26시간
    admin = make_user("sy1", ["SYSADMIN"])
    with db() as s:
        _clear_sync_logs(s)
        _sync_log(s, 30)
    run_seq = run_task_now("SY.SYNC.CHECK")
    items = _alerts(db, admin)
    assert len(items) == 1 and "26시간" in items[0].message
    with db() as s:
        assert s.get(SyJobRun, run_seq).warn_count == 1
    run_task_now("SY.SYNC.CHECK")  # 같은 날 다시 돌려도 같은 알림이 두 번 생기지 않는다
    assert len(_alerts(db, admin)) == 1


def test_sync_check_quiet_when_recent_and_failure_does_not_count(db, make_user):
    admin = make_user("sy2", ["SYSADMIN"])
    with db() as s:
        _clear_sync_logs(s)
        _sync_log(s, 3)
        _sync_log(s, 0.5, "실패")  # 실패한 수신은 "성공 수신"이 아니다
    run_task_now("SY.SYNC.CHECK")
    assert _alerts(db, admin) == []
    with db() as s:
        s.execute(IfLog.__table__.delete())  # 한 번도 받지 못했으면 미수신으로 본다
    run_task_now("SY.SYNC.CHECK")
    assert len(_alerts(db, admin)) == 1


def test_sync_missing_hours_follows_config(db, make_user):
    from pms.modules.sy.services import set_config

    admin = make_user("sy3", ["SYSADMIN"])
    with db() as s:
        _clear_sync_logs(s)
        _sync_log(s, 10)
        set_config("01.sync.missing_hours", 8, session=s)
    run_task_now("SY.SYNC.CHECK")
    assert len(_alerts(db, admin)) == 1


# ---------------------------------------------------------------- IF-HOLD-AGED, IF-FAILED


def test_hold_aged_extractor_groups_old_held_inbound_by_interface_and_reason(db, make_user):  # 01 4.8, IF-HOLD-AGED
    admin = make_user("ha1", ["SYSADMIN"])
    with db() as s:
        def held(key, reason, days):
            row = enqueue("IF-PMS-98", key, {"k": key}, src=("x", 1), sec_grade=code("1008", "사내"), direction="받음", state="보류",
                          hold_reason=reason)
            row.created_at = _old(days)

        held("h1", "프로젝트 없음 HRS-1", 2)
        held("h2", "프로젝트 없음 HRS-1", 3)
        held("h3", "프로젝트 없음 HRS-2", 2)
        held("h4", "프로젝트 없음 HRS-1", 0)  # 아직 하루가 안 됐다
        s.flush()
        out = hold_aged_targets(date.today())
    got = {(p["if_no"], p["hold_reason"]): p["count"] for _, _, p, _, _, _ in out if p["if_no"] == "IF-PMS-98"}
    assert got == {("IF-PMS-98", "프로젝트 없음 HRS-1"): 2, ("IF-PMS-98", "프로젝트 없음 HRS-2"): 1}
    assert admin in out[0][0]  # 수신자는 시스템 관리자 그룹
    # 시드의 extractor 이름과 규칙 코드 양쪽으로 등록되어 있다
    assert EXTRACTORS["IF-HOLD-AGED"] is EXTRACTORS["if_hold_aged_targets"] is hold_aged_targets


def test_notify_if_failed_only_when_state_failed(db, make_user):  # 01 4.8 `IF-FAILED`
    admin = make_user("if1", ["SYSADMIN"])
    with db() as s:
        row = enqueue("IF-PMS-98", "fail-key", {"a": 1}, src=("x", 1), sec_grade=code("1008", "사내"))
        assert notify_if_failed(s, row) == []  # 대기 상태에서는 알리지 않는다
        row.state_cd, row.try_count, row.last_error = code("1203", "실패"), 6, "HTTP 503"
        made = notify_if_failed(s, row)
        assert len(made) >= 1
        assert notify_if_failed(s, row) == []  # 같은 건은 한 번만
        item = s.scalars(select(NtItem).where(NtItem.recipient_seq == admin, NtItem.message.contains("fail-key"))).one()
        assert "6회" in item.message and "HTTP 503" in item.message
        assert s.scalar(select(func.count()).select_from(NtItem).where(NtItem.recipient_seq == admin)) == 1


def test_perm_3_people_search_is_empty_for_partner_accounts(db, make_user, make_dept, providers):  # 권한 점검 3 (8.5절)
    dept = make_dept("SRP3", "협력검색부서")
    internal = make_user("sp31", ["GENERAL"], name="내부검색인", dept_seq=dept)
    partner = make_user("sp32", ["PARTNER"], kind="협력업체", name="외부검색인")
    with db() as s:
        assert run_search(s, partner, "내부검색인", kind="사람")["사람"] == []
        assert run_search(s, partner, "협력검색", kind="사람")["사람"] == []
        assert [r["user_seq"] for r in run_search(s, internal, "내부검색인", kind="사람")["사람"]] == [internal]
