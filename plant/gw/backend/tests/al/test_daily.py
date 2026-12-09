"""02 7.11 매일 배치 `AL.DAILY` 1~7번, 4.3 부재 상태 전이, 4.4 판 대체, 7.13 D 뒤(2027-01-15·01-20 05:10)."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.codes import code_name as cn
from plant_common.jobs import JOBS, run_job

from gw.modules.al.daily import run_daily
from gw.modules.al.models import AlAbsence, AlCheckItem, AlDutyRank, AlFinalReg, AlLineRule
from gw.modules.al.services import absence_save, delegate_of, reg_confirm, reg_new_draft, reg_save
from gw.modules.fm.models import FmSeal
from gw.modules.og.models import OgDept, OgEmp
from gw.modules.sy.models import SyDataChangeLog, SyJob, SyJobRun

from tests.al.helpers import BAE, HWANG, JO, JUNG, KANG, KIM, LIM, NOH, absence, form_seq_of, mk_form, mk_rule, reg_row, set_dept, step, uid

D = date


def daily(s, today, hour=5, minute=10, since=None):
    """그날 05:10에 AL.DAILY의 일곱 가지를 돈다. 지난 실행 시각 기본값은 하루 전 05:10."""
    now = datetime(today.year, today.month, today.day, hour, minute)
    with clock.freeze(now):
        return run_daily(s, since=since or now - timedelta(days=1), today=today)


def code_name(cd, s):
    return cn(cd, session=s)


def st(s, a):
    s.refresh(a)
    return code_name(a.status, s)


def n_of(notices, rule_cd):
    return [x for x in notices if x["rule_cd"] == rule_cd]


def work(s, emp_no, status):
    s.scalars(select(OgEmp).where(OgEmp.emp_no == emp_no)).one().work_status = code("2003", status, session=s)
    s.flush()


# ---------------------------------------------------------------- 7.11 1번 부재 상태

def test_711_1_scheduled_becomes_in_progress(db, ap):  # 7.11 1번 / 4.3: 예정 중 시작일 ≤ 오늘 → 진행, 03 ap_on_absence_change(…, '시작')
    with db() as s:
        a = absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), JO, status="예정")
        later = absence(s, JUNG, D(2027, 1, 16), D(2027, 1, 19), BAE, status="예정")
        assert daily(s, D(2027, 1, 14))["absences"] == 0 and ap.absence_calls == []
        r = daily(s, D(2027, 1, 15))
        assert r["absences"] == 1 and st(s, a) == "진행" and a.started_at == datetime(2027, 1, 15, 5, 10) and st(s, later) == "예정"
        assert [(e, k, c["delegate_emp_no"], c["from_date"]) for e, k, c in ap.absence_calls] == [(LIM, "시작", JO, D(2027, 1, 15))]
        assert daily(s, D(2027, 1, 15))["absences"] == 0  # 두 번 돌려도 다시 알리지 않는다


def test_711_1_in_progress_ends_next_day_with_notice(db, ap, notices):  # 7.11 1번: 진행 중 종료일 < 오늘 → 끝남, 03에 끝남, AL-ABSENCE-END(원 결재자)
    ap.moved = 1
    with db() as s:
        a = absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), JO)
        ap.actions[a.absence_seq] = []
        assert daily(s, D(2027, 1, 19))["absences"] == 0 and st(s, a) == "진행"  # 종료일 당일은 아직 진행
        r = daily(s, D(2027, 1, 20))
        assert r["absences"] == 1 and st(s, a) == "끝남" and a.ended_at == datetime(2027, 1, 20, 5, 10)
        assert [k for _, k, _ in ap.absence_calls] == ["끝남"]
        [n] = n_of(notices, "AL-ABSENCE-END")
        assert n["recipients"] == [(uid(s, LIM), "원결재자")]
        assert (n["params"]["delegated_count"], n["params"]["returned"]) == (0, 1)
        assert (n["params"]["from_date"], n["params"]["to_date"], n["params"]["delegate_emp_no"]) == ("2027-01-15", "2027-01-19", JO)
        assert delegate_of(LIM, D(2027, 1, 20), session=s)["why"] == "부재 아님"


def test_711_1_missed_whole_period(db, ap, notices):  # 배치가 며칠 못 돈 사이에 기간이 끝났으면 03에 시작을 알리지 않고 바로 끝남(AL-ABSENCE-END는 보낸다)
    with db() as s:
        a = absence(s, LIM, D(2027, 1, 15), D(2027, 1, 16), JO, status="예정")
        daily(s, D(2027, 1, 20))
        assert st(s, a) == "끝남" and ap.absence_calls == [] and len(n_of(notices, "AL-ABSENCE-END")) == 1


def test_713_after_d_end_of_absence(db, ap, notices):  # 7.13 D 뒤 01-20 05:10: 부재 끝남, 03 끝남, 임수빈에게 AL-ABSENCE-END(대결 처리 0건 · 되돌아온 문서 1건)
    ap.moved = 1
    with clock.freeze(datetime(2027, 1, 8, 10, 12)):
        with db() as s:
            seq = absence_save({"from_date": D(2027, 1, 15), "to_date": D(2027, 1, 19), "reason": "휴가", "delegate_emp_no": JO},
                               user=uid(s, LIM), session=s)["absence_seq"]
    with db() as s:
        a = s.get(AlAbsence, seq)
        r = daily(s, D(2027, 1, 15))  # 01-15 05:10 예정 → 진행
        assert (r["absences"], st(s, a)) == (1, "진행")
        assert delegate_of(LIM, D(2027, 1, 18), "사내", HWANG, session=s)["delegate_emp_no"] == JO  # 7.13 D(01-18)의 부재관리 줄
        r = daily(s, D(2027, 1, 20))
        assert (r["absences"], st(s, a)) == (1, "끝남")
        end = n_of(notices, "AL-ABSENCE-END")[-1]
        assert (end["params"]["delegated_count"], end["params"]["returned"]) == (0, 1)
        assert [k for _, k, _ in ap.absence_calls] == ["시작", "끝남"]


# ---------------------------------------------------------------- 7.11 2번 전결 규정 판

def _confirmed_rev2(s, ap, start):
    ap.briefs["DOC-1"] = {"doc_id": "DOC-1", "form_seq": form_seq_of(s, "GEN_DRAFT"), "status": "완료"}
    with clock.freeze(datetime(2027, 1, 20, 9, 0)):
        reg_new_draft(session=s)
        reg_save(2, {"change_reason": "시험", "basis_doc_id": "DOC-1", "effective_from": start}, session=s)
        reg_confirm(2, user=uid(s, LIM), session=s)


def test_711_2_supersede_previous_rev(db, ap, notices):  # 7.11 2번 / 4.4: 적용 시작일 = 오늘인 확정 판이 있으면 앞 판을 대체됨(superseded_on = 오늘), AL-REG-CHANGE("오늘부터 {판} 적용")
    with db() as s:
        _confirmed_rev2(s, ap, D(2027, 2, 1))
        notices.clear()
        assert daily(s, D(2027, 1, 31))["regs"] == 0
        r1 = s.scalars(select(AlFinalReg).where(AlFinalReg.reg_rev == 1)).one()
        assert code_name(r1.status, s) == "확정"
        assert daily(s, D(2027, 2, 1))["regs"] == 1
        s.refresh(r1)
        assert (code_name(r1.status, s), r1.superseded_on) == ("대체됨", D(2027, 2, 1))
        [n] = n_of(notices, "AL-REG-CHANGE")
        assert n["params"]["text"] == "오늘부터 2판 적용" and n["params"]["what"] == "적용 시작"
        assert {r for _, r in n["recipients"]} == {"결재관리자", "보안감사"}
        assert daily(s, D(2027, 2, 2))["regs"] == 0 and len(n_of(notices, "AL-REG-CHANGE")) == 1  # 다시 돌려도 그대로


# ---------------------------------------------------------------- 7.11 3번 부재 점검

def test_711_3_absence_check_delegate_condition(db, ap, notices):  # 7.11 3번: 예정·진행 부재마다 대결자 조건(7.6 막음 줄)을 다시 보고 어긋나면 점검 항목과 AL-DELEGATE-INVALID
    with db() as s:
        a = absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), JO, status="예정")
        assert daily(s, D(2027, 1, 14))["checks"] == 0 and n_of(notices, "AL-DELEGATE-INVALID") == []
        work(s, JO, "퇴직")
        r = daily(s, D(2027, 1, 14))
        [it] = s.scalars(select(AlCheckItem)).all()
        assert r["checks"] == 1 and it.check_kind == code("2513", "대결자 퇴직·휴직", session=s) and it.source == "매일점검"
        s.refresh(a)
        assert a.check_yn is True and len(n_of(notices, "AL-DELEGATE-INVALID")) == 1
        assert daily(s, D(2027, 1, 14))["checks"] == 0 and len(s.scalars(select(AlCheckItem)).all()) == 1  # 열린 항목은 하나


def test_711_3_admin_set_soft_conditions_are_not_flagged(db, ap):  # 7.6: 결재관리자 설정의 부서·최소 직책은 경고라 매일 점검의 막음이 아니다. 본인 설정이면 점검 항목
    with db() as s:
        absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), NOH, status="예정", set_kind="결재관리자")  # 다른 부서 대결자
        assert daily(s, D(2027, 1, 14))["checks"] == 0
        absence(s, JUNG, D(2027, 1, 15), D(2027, 1, 19), NOH, status="예정")  # 본인 설정 + 다른 부서 → 막음 줄
        r = daily(s, D(2027, 1, 14))
        [it] = s.scalars(select(AlCheckItem)).all()
        assert r["checks"] == 1 and it.check_kind == code("2513", "대결자 부서이동", session=s)


def test_711_3_pass_clears_flag(db, ap):  # 고쳐지면 점검 표시를 끈다(대결 거절이 아닌 경우)
    with db() as s:
        a = absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), JO, status="예정")
        a.check_yn, a.check_reason = True, "수동"
        daily(s, D(2027, 1, 14))
        s.refresh(a)
        assert a.check_yn is False


# ---------------------------------------------------------------- 7.11 4번 규칙 점검

def test_711_4_rules_unresolved_step(db, notices):  # 7.11 4번: 사용 중 규칙의 지정부서장 단계가 비면 점검 항목·규칙 점검 필요·AL-RULE-CHECK
    with db() as s:
        assert daily(s, D(2027, 1, 14))["checks"] == 0
        set_dept(s, "D500", up=None, head=None)  # 구매팀장 자리가 빔 → R1 ②
        r = daily(s, D(2027, 1, 14))
        rule = s.scalars(select(AlLineRule).where(AlLineRule.rule_cd == "R1")).one()
        items = s.scalars(select(AlCheckItem).order_by(AlCheckItem.check_seq)).all()
        assert r["checks"] == 3  # R1과 2차 양식 R6·R7도 구매팀장 단계를 쓴다(사용 중 규칙)
        assert {i.check_kind for i in items} == {code("2513", "규칙 부서장 없음", session=s)} and f"{rule.rule_seq}:2" in {i.ref_key for i in items}
        assert rule.check_yn is True and "구매팀장" in rule.check_reason
        assert len(n_of(notices, "AL-RULE-CHECK")) == 3 and {r for _, r in notices[0]["recipients"]} == {"결재관리자"}
        assert notices[0]["params"]["rule_cd"] == "R1"
        assert daily(s, D(2027, 1, 14))["checks"] == 0 and len(n_of(notices, "AL-RULE-CHECK")) == 3
        set_dept(s, "D500", up=None, head="100009")  # 고쳐지면 점검 표시가 꺼진다(항목은 02-08에서 닫는다)
        for i in items:
            i.status = code("2514", "처리됨", session=s)
        daily(s, D(2027, 1, 15))
        s.refresh(rule)
        assert rule.check_yn is False


def test_711_4_ended_dept_and_missing_duty(db):  # 7.11 4번: 부서 종료·직책자 없음도 같다
    with db() as s:
        set_dept(s, "D300", up=None, head="070002", end=D(2025, 12, 31))
        s.query(OgEmp).filter_by(emp_no=KANG).update({"work_status": code("2003", "퇴직", session=s)})
        daily(s, D(2027, 1, 14))
        kinds = sorted(code_name(i.check_kind, s) for i in s.scalars(select(AlCheckItem)))
        assert "규칙 부서 종료" in kinds and "규칙 부서장 없음" in kinds


# ---------------------------------------------------------------- 7.11 5번 직책 서열

def test_711_5_duty_without_rank(db, notices):  # 7.11 5번: 재직 사원이 쓰는 ERP 직책 중 오늘 판의 서열 표에 없는 것 → 점검 항목(대상 al_duty_rank)과 AL-RULE-CHECK
    with db() as s:
        assert daily(s, D(2027, 1, 14))["checks"] == 0
        reg = s.scalars(select(AlFinalReg).where(AlFinalReg.reg_rev == 1)).one()
        duty = code("2005", "파트장", session=s)
        s.query(AlDutyRank).filter_by(reg_seq=reg.reg_seq, duty_cd=duty).delete()
        r = daily(s, D(2027, 1, 14))
        [it] = s.scalars(select(AlCheckItem)).all()
        assert r["checks"] == 1 and (it.ref_table, it.ref_key) == ("al_duty_rank", duty) and "사용 1명" in it.summary
        [n] = n_of(notices, "AL-RULE-CHECK")
        assert n["params"]["what"] == "직책 서열 없음" and n["params"]["duty"] == "파트장"
        assert daily(s, D(2027, 1, 14))["checks"] == 0


# ---------------------------------------------------------------- 7.11 6번 놓친 조직 변동

def test_711_6_missed_org_change(db, notices):  # 7.11 6번: 01 og_status_changes(지난 실행 시각)로 7.9 처리를 다시 부른다(지금도 그 상태인 사람만)
    with db() as s:
        absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), JO, status="예정")
        absence(s, JUNG, D(2027, 1, 15), D(2027, 1, 19), BAE, status="예정")
        for emp, frm, to in ((JO, "재직", "퇴직"), (BAE, "재직", "휴직")):
            s.add(SyDataChangeLog(table_name="og_emp", row_key=emp, work_kind="재직구분변경", changes=json.dumps({"work_status": [frm, to]}),
                                  actor_kind="연동", created_at=datetime(2027, 1, 13, 22, 0)))
        s.flush()
        work(s, JO, "퇴직")
        work(s, BAE, "재직")  # 휴직했다가 복직: 지금은 재직이라 다시 처리하지 않는다
        r = daily(s, D(2027, 1, 14), since=datetime(2027, 1, 13, 5, 10))
        assert r["checks"] == 1
        [it] = s.scalars(select(AlCheckItem)).all()
        assert it.emp_no == JO and it.source == "매일점검" and it.check_kind == code("2513", "대결자 퇴직·휴직", session=s)
        # 이미 조직 변동 처리가 열어 둔 항목이 있으면 새로 만들지 않는다
        r = daily(s, D(2027, 1, 14), since=datetime(2027, 1, 13, 5, 10))
        assert r["checks"] == 0 and len(s.scalars(select(AlCheckItem)).all()) == 1


def test_711_6_since_excludes_old_changes(db):  # 지난 실행 이전의 변동은 읽지 않는다
    with db() as s:
        absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), JO, status="예정")
        s.add(SyDataChangeLog(table_name="og_emp", row_key=JO, work_kind="재직구분변경", changes=json.dumps({"work_status": ["재직", "퇴직"]}),
                              actor_kind="연동", created_at=datetime(2027, 1, 10, 22, 0)))
        s.flush()
        work(s, JO, "퇴직")
        r = daily(s, D(2027, 1, 14), since=datetime(2027, 1, 13, 5, 10))
        assert r["checks"] == 1  # 대결자 퇴직은 ③ 부재 점검이 어차피 찾는다
        assert [i.source for i in s.scalars(select(AlCheckItem))] == ["매일점검"]


# ---------------------------------------------------------------- 7.11 7번 직인

def test_711_7_seal_custodian(db, notices):  # 7.11 7번: 직인 관리 담당이 쓸 수 없는 사람이면 점검 항목
    with db() as s:
        seal = FmSeal(seal_cd="TSEAL2", seal_name="시험 직인", attach_group_seq=1, image_serl=1, image_hash="b" * 64, width_mm=24, height_mm=24,
                      position="문서끝", custodian_emp_no=HWANG, valid_from=D(2026, 3, 2), use_yn=True)
        s.add(seal)
        s.flush()
        assert daily(s, D(2027, 1, 14))["checks"] == 0
        work(s, HWANG, "퇴직")
        r = daily(s, D(2027, 1, 14))
        [it] = s.scalars(select(AlCheckItem)).all()
        assert r["checks"] == 1 and it.ref_key == f"seal:{seal.seal_seq}" and "직인 관리 담당" in it.summary and it.emp_no == HWANG
        assert len(n_of(notices, "AL-RULE-CHECK")) == 1


# ---------------------------------------------------------------- 작업 등록과 실행

def test_711_job_registered_and_runs_as_job(db, ap):  # 7.11/4.6: @job('AL.DAILY'), 작업명은 sy_job 행과 같다. 한 실행이 sy_job_run 한 줄, 결과 건수를 남긴다
    assert "AL.DAILY" in JOBS
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "AL.DAILY")).one()
        assert j.prereq_tasks == "SY.ORG.CHECK" and j.skip_weekend is False  # 05:10, 주말에도, 선행 SY.ORG.CHECK
        absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), JO, status="예정")
        seq = j.job_seq
    with clock.freeze(datetime(2027, 1, 15, 5, 10)):
        run_job(seq, now=datetime(2027, 1, 15, 5, 10))
    with db() as s:
        run = s.scalars(select(SyJobRun).where(SyJobRun.job_seq == seq)).one()
        assert (run.processed_count, run.warn_count, run.error_count) == (1, 0, 0)
        assert "상태 바꾼 부재 1" in (run.gw_detail or "")
        a = s.scalars(select(AlAbsence)).one()
        assert code_name(a.status, s) == "진행"
