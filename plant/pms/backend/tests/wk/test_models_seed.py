"""03 실적과 지연: 테이블 16개(6절)와 기준 seed 대조(3.1·3.2절, 7.15절, 01 4.9절)."""

import json
from datetime import date, datetime, time

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from plant_common.codes import code, code_name

from pms.modules.sy.models import NtRule, SyCode, SyCodeMajor, SyConfig, SyJob
from pms.modules.wk.models import (
    WkActualReq, WkCatchup, WkErpActual, WkOverrun, WkProgressReport,
)

WK_TABLES = {
    "wk_task_state", "wk_actual_req", "wk_actual_log", "wk_erp_actual", "wk_project_delay", "wk_progress_report",
    "wk_progress_report_row", "wk_overrun", "wk_overrun_ref", "wk_catchup", "wk_catchup_task", "wk_catchup_action",
    "wk_catchup_log", "wk_general_task", "wk_schedule", "wk_schedule_attendee",
}


def test_16_tables(app):
    from pms.db import Base

    assert {t for t in Base.metadata.tables if t.startswith("wk_")} == WK_TABLES  # 03 6절: 1차 13 + 2차 3


# ---------------------------------------------------------------- 3.1 코드


def test_3_1_majors_and_values(db):
    with db() as s:
        majors = {m.major_cd: m for m in s.scalars(select(SyCodeMajor).where(SyCodeMajor.major_cd.like("3%")))}
        assert sorted(majors) == ["3010", "3020", "3030", "3040", "3050", "3060", "3070", "3080", "3090", "3100", "3110", "3120", "3130", "3140"]
        assert all(m.owner_doc == "03" for m in majors.values())
        assert majors["3030"].fixed_yn and majors["3030"].system_yn
        assert not majors["3060"].fixed_yn and not majors["3080"].fixed_yn  # `999 기타`가 있는 묶음은 늘릴 수 있다

        def names(major):
            return [c.code_name for c in s.scalars(select(SyCode).where(SyCode.major_cd == major).order_by(SyCode.code_cd))]

        assert names("3010") == ["시작전", "진행중", "지연", "완료"]
        assert names("3030") == ["작성", "진행중", "회수", "반려", "승인완료"]
        assert names("3070") == ["등록", "확인", "만회계획", "계획반영", "종료", "취소"]
        assert names("3120") == ["선행", "정상", "지연", "판정 불가"]
        assert len(names("3060")) == 7 and len(names("3080")) == 8 and len(names("3130")) == 7
        assert code("3030", "작성") == "3030001" and code("3030", "진행중") == "3030002"  # models.py 부분 유일 색인이 쓰는 값
        assert code("3060", "기타") == "3060999" and code("3080", "기타") == "3080999" and code("3130", "기타") == "3130999"
        assert code_name("3040004") == "게이트"
        assert code("3080", "납품 조건 조정(분할 납품 등)") == "3080007"


# ---------------------------------------------------------------- 3.2 설정


def test_3_2_config_keys(db):
    with db() as s:
        rows = {r.config_key: r for r in s.scalars(select(SyConfig).where(SyConfig.config_key.like("wk.%")))}
        assert set(rows) == {
            "wk.project_delay_gap", "wk.project_delay_baseline", "wk.overrun_alert_days", "wk.overrun_unconfirmed_days",
            "wk.start_delay_issue_days", "wk.delay_issue_high_days", "wk.report_week_start", "wk.milestone_alert_days",
            "wk.task_start_button", "wk.pm_can_approve_all",
        }
        assert all(r.owner_doc == "03" for r in rows.values())
        from pms.modules.sy import services as sy

        assert sy.config("wk.project_delay_gap", session=s) == 10
        assert sy.config("wk.project_delay_baseline", session=s) == "초기계획"
        assert sy.config("wk.overrun_alert_days", session=s) == 14
        assert sy.config("wk.overrun_unconfirmed_days", session=s) == 3
        assert sy.config("wk.report_week_start", session=s) == "2025-12-29"
        assert sy.config("wk.task_start_button", session=s) is True and sy.config("wk.pm_can_approve_all", session=s) is True
        assert sy.config_list("wk.milestone_alert_days", session=s) == ["7", "3", "0"]


# ---------------------------------------------------------------- 7.15 알림 규칙, 01 7.8절 대조


def test_7_15_rules(db):
    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(NtRule).where(NtRule.owner_doc == "03"))}
        assert set(rules) == {
            "WK-DELAY-DAILY", "WK-PLAN-WEEK", "WK-WEEKLY-REPORT", "WK-MILESTONE", "WK-PJT-DELAY", "WK-OVERRUN-2W",
            "WK-OVERRUN-UNCONF", "WK-APPROVE-REQ", "WK-APPROVE-RESULT", "WK-CATCHUP-REQ", "WK-CATCHUP-ACTION",
        }
        assert {cd for cd, r in rules.items() if r.mandatory_yn} == {"WK-OVERRUN-2W", "WK-PJT-DELAY", "WK-APPROVE-REQ"}  # 필수 셋
        assert not any(r.optout_yn for r in rules.values() if r.mandatory_yn)
        assert {cd for cd, r in rules.items() if r.phase == 2} == {"WK-WEEKLY-REPORT", "WK-MILESTONE"}
        assert {cd for cd, r in rules.items() if not r.use_yn} == {"WK-WEEKLY-REPORT", "WK-MILESTONE"}

        def row(cd):
            r = rules[cd]
            return (code_name(r.timing_cd), code_name(r.importance_cd), code_name(r.mail_group_cd), r.mail_yn, r.screen_yn, r.extractor)

        assert row("WK-DELAY-DAILY") == ("일일", "높음", "일일 알림 메일", True, True, "wk_delay_targets")
        assert row("WK-PLAN-WEEK") == ("일일", "보통", "일일 알림 메일", True, False, "wk_plan_targets")
        assert row("WK-WEEKLY-REPORT") == ("주간", "보통", "주간 업무 보고 메일", True, False, "wk_weekly_targets")
        assert row("WK-PJT-DELAY") == ("일일", "높음", "일일 알림 메일", True, True, "wk_pjt_delay_targets")
        assert row("WK-OVERRUN-2W") == ("즉시", "긴급", "단독", True, True, None)
        assert row("WK-OVERRUN-UNCONF")[5] == "wk_overrun_unconf_targets"
        assert row("WK-APPROVE-REQ") == ("즉시", "보통", "일일 알림 메일", False, True, None)  # 화면만(01 4.7절: 묶음이 안 적힌 즉시 규칙)
        assert row("WK-APPROVE-RESULT") == ("즉시", "보통", "단독", True, True, None)
        assert row("WK-CATCHUP-REQ")[:3] == ("즉시", "높음", "단독")
        assert row("WK-CATCHUP-ACTION")[5] == "wk_catchup_action_targets"
        # 일일·주간 규칙은 추출 처리 이름이 있고 즉시 규칙은 없다
        assert all((r.extractor is not None) == (code_name(r.timing_cd) != "즉시") for r in rules.values())
        # 5.10절 양식: M1 표 블록, M2 금주·차주 두 블록, M3 세 블록, M4 제목
        assert "지연 일수" not in rules["WK-DELAY-DAILY"].block_tpl and "지연일수" in rules["WK-DELAY-DAILY"].block_tpl
        assert rules["WK-DELAY-DAILY"].line_tpl == "[{pjt_no}] {pjt_name} · {task_name}이 {delay_text} 중"
        assert "금주 작업" in rules["WK-PLAN-WEEK"].block_tpl and "차주 작업" in rules["WK-PLAN-WEEK"].block_tpl
        assert [b["rows"] for b in json.loads(rules["WK-WEEKLY-REPORT"].block_tpl)["blocks"]] == ["summary", "risk_rows", "pjt_cards"]
        assert rules["WK-OVERRUN-2W"].title_tpl == "[{site_name}] Over-run 2주 이상: {task_name} +{days}일"
        assert rules["WK-APPROVE-RESULT"].title_tpl == "[{site_name}] 작업 {result}: {task_name}"


def test_other_docs_rules_do_not_collide(db):
    with db() as s:
        dup = s.execute(select(NtRule.rule_cd, func.count()).group_by(NtRule.rule_cd).having(func.count() > 1)).all()
        assert dup == []


# ---------------------------------------------------------------- 01 4.9절 예약 작업


def test_jobs(db):
    with db() as s:
        close = s.scalars(select(SyJob).where(SyJob.task_name == "WK.PERIOD.CLOSE")).one()
        assert code_name(close.job_kind_cd) == "매주" and close.run_weekday == 1 and close.run_time == time(6, 30) and close.owner_doc == "03"
        judge = s.scalars(select(SyJob).where(SyJob.task_name == "WK.DELAY.JUDGE")).all()
        assert len(judge) == 1 and judge[0].owner_doc == "03" and judge[0].run_time == time(6, 0)  # 01 seed가 넣은 것 하나뿐


# ---------------------------------------------------------------- 유일 색인


def _req(task_seq, status, **kw):
    return WkActualReq(pjt_seq=1, task_seq=task_seq, task_key=f"k{task_seq}", source_cd=code("3040", "담당자"),
                       req_status_cd=code("3030", status), requester_seq=1, **kw)


def test_6_3_one_draft_and_one_pending_request_per_task(db):
    with db() as s:
        s.add(_req(9001, "작성"))
        s.add(_req(9001, "진행중"))
        s.add(_req(9001, "승인완료"))
        s.add(_req(9001, "승인완료"))  # 처리가 끝난 요청은 여럿 있어도 된다
        s.flush()
        s.add(_req(9001, "작성"))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
    with db() as s:
        s.add(_req(9002, "진행중"))
        s.add(_req(9002, "진행중"))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()


def test_6_3_erp_actual_key_is_unique(db):
    with db() as s:
        def mk(n):
            return WkErpActual(erp_pjt_no="TST-1", task_key="t-1", notice_no=n, result_cd="요청 생성", recv_at=datetime(2027, 1, 1))

        s.add(mk(1))
        s.add(mk(2))
        s.flush()
        s.add(mk(2))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()


def test_6_4_6_6_unique_keys(db):
    with db() as s:
        s.add(WkProgressReport(pjt_seq=5, period_no="2027-01W", period_from=date(2027, 1, 4), period_to=date(2027, 1, 10)))
        s.add(WkCatchup(pjt_seq=5, catchup_no="CU-001", title="가", status_cd=code("3090", "작성중")))
        s.flush()
        s.add(WkProgressReport(pjt_seq=5, period_no="2027-01W", period_from=date(2027, 1, 4), period_to=date(2027, 1, 10)))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
    with db() as s:
        s.add(WkCatchup(pjt_seq=5, catchup_no="CU-001", title="가", status_cd=code("3090", "작성중")))
        s.add(WkCatchup(pjt_seq=5, catchup_no="CU-001", title="나", status_cd=code("3090", "작성중")))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()


def test_code_columns_are_foreign_keys(db):
    with db() as s:
        s.add(WkOverrun(pjt_seq=1, task_seq=1, task_key="k", reg_by=1, reg_at=datetime(2027, 1, 1),
                        plan_finish=date(2027, 1, 1), overrun_days=3, expect_finish=date(2027, 1, 4),
                        cause_cd="9999999", status_cd=code("3070", "등록")))
        with pytest.raises(IntegrityError):
            s.flush()
        s.rollback()
