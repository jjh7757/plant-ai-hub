"""매일 배치 `MF.DAILY` (05 7.10절, 01 4.9절 아침 순서, 7.8절 알림, 7.9절 시연 2027-01-13·01-15 흐름)."""

from datetime import date, datetime

from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.jobs import JOBS, JobContext

import pms.modules.mf.jobs.daily as daily_job
from pms.modules.mf import due, mat as mat_mod
from pms.modules.mf.models import MfMat, MfMatAlert, MfUnit
from pms.modules.pj.models import PjProject
from pms.modules.sy.models import SyJob
from pms.modules.sy.nt_mail import run_daily

from .mfkit import add_procure, add_ship_milestone, items
from .test_mat_alert import mkmat

D = date


def run(s, day: date, params=None, hour=6):
    return JOBS["MF.DAILY"](JobContext(s, 0, "제조 일일 점검", "MF.DAILY", 0, "예약", datetime(day.year, day.month, day.day, hour, 0), params or {}))


def set_fc(s, mfw, at):
    """시험 프로젝트의 예상 일정 계산 시각을 `at`으로, 시연 seed의 다른 프로젝트(ERP가 보낸 네 개)는 그날 아침 값으로 둔다(그 프로젝트들은 이 시험의 대상이 아니다)."""
    for p in s.scalars(select(PjProject)):
        p.forecast_at = at if p.pjt_seq == mfw["pjt"] else datetime(2027, 1, 20, 6, 0)  # 그날 아침보다 늦은 값 = 최신


def test_7_10_job_registered_after_forecast(db):
    """# 05 7.10·01 4.9: `MF.DAILY`는 `@job`으로 등록되어 있고 seed의 선행 작업은 `PJ.FORECAST`다(앞 배치가 끝나면 성공 여부와 관계없이 시작)."""
    assert JOBS["MF.DAILY"] is daily_job.run
    with db() as s:
        job = s.scalars(select(SyJob).where(SyJob.task_name == "MF.DAILY")).one()
        assert job.owner_doc == "05" and job.prereq_tasks == "PJ.FORECAST"


def test_7_10_daily_computes_alerts_and_judges_units(db, mfw):
    """# 05 7.10 3~5 + 7.9 흐름: 진행 프로젝트마다 조달 경고를 계산하고 미납품 호기를 판정한다. 2027-01-13 아침 2호기 `예정 → 위험`(MF-03 PM·PMO), 01-15 `위험 → 주의`(MF-03 없음)."""
    with db() as s:
        pr = add_procure(s, mfw)
        m = mkmat(s, mfw)
        mat_mod.link_mat(s, mat_seq=m.mat_seq, proc_task_key=pr["proc_key"], use_task_key=pr["use_key"], user_seq=mfw["pm"])
        ms = add_ship_milestone(s, mfw, "u2", fc_to=D(2027, 3, 15))
        s.get(MfUnit, mfw["u2"]).deliv_plan_date = D(2027, 3, 31)
        s.get(MfUnit, mfw["u1"]).deliv_plan_date = D(2027, 6, 30)
        set_fc(s, mfw, datetime(2027, 1, 12, 6, 0))
        r = run(s, D(2027, 1, 12))
        assert r.processed >= 1 and r.errors == 0  # 시연 프로젝트도 진행 중이라 함께 돈다
        assert s.get(MfMat, m.mat_seq).alert_level == 2 and code_name(s.get(MfUnit, mfw["u2"]).due_judge_cd) == "예정"
        ms.fc_to = D(2027, 4, 5)
        set_fc(s, mfw, datetime(2027, 1, 13, 6, 0))
        r = run(s, D(2027, 1, 13))
        assert "바뀜 1" in r.detail and "MFW-1" not in r.detail  # 일정이 아직 없는 시연 프로젝트(ERP가 보낸 셋)의 "계산 시각 없음" 경고는 이 시험의 대상이 아니다
        assert code_name(s.get(MfUnit, mfw["u2"]).due_judge_cd) == "위험"
        assert {x.recipient_seq for x in items(s, "MF-03", mfw["pjt"])} == {mfw["pm"], mfw["pmo"]}
        ms.fc_to = D(2027, 3, 22)
        set_fc(s, mfw, datetime(2027, 1, 15, 6, 0))
        run(s, D(2027, 1, 15))
        assert code_name(s.get(MfUnit, mfw["u2"]).due_judge_cd) == "주의" and len(items(s, "MF-03", mfw["pjt"])) == 2


def test_7_10_daily_then_nt_daily_mf02_once(db, mfw):
    """# 05 7.10 5·7.8: MF-02·MF-04는 배치가 넣지 않고 09:00 `NT.DAILY`가 추출기로 뽑는다. 배치를 두 번 돌려도 알림은 한 번(알린 값을 남긴다)."""
    with db() as s:
        pr = add_procure(s, mfw)
        m = mkmat(s, mfw)
        mat_mod.link_mat(s, mat_seq=m.mat_seq, proc_task_key=pr["proc_key"], use_task_key=pr["use_key"], user_seq=mfw["pm"])
        run(s, D(2027, 1, 8))
        assert items(s, "MF-02", mfw["pjt"]) == []
        run_daily(s, D(2027, 1, 8))
        n = len(items(s, "MF-02", mfw["pjt"]))
        assert n == 4
        run(s, D(2027, 1, 9))
        run_daily(s, D(2027, 1, 9))
        assert len(items(s, "MF-02", mfw["pjt"])) == n          # 같은 값이라 다시 알리지 않는다


def test_7_10_only_running_projects_and_param(db, mfw):
    """# 05 7.10: 진행 프로젝트만 돈다. 홀드 프로젝트는 건너뛴다. 매개변수 `pjt_seq`로 한 프로젝트만 다시 돌릴 수 있다."""
    with db() as s:
        m = mkmat(s, mfw, erp_delay_days=3)
        assert run(s, D(2027, 1, 8), {"pjt_seq": mfw["pjt"]}).processed == 1
        assert s.get(MfMat, m.mat_seq).alert_level == 2
        s.get(MfMat, m.mat_seq).alert_level = 0
        s.scalars(select(MfMatAlert)).first().closed_at = D(2027, 1, 8)
        s.get(PjProject, mfw["pjt"]).mgmt_status_cd = code("2002", "홀드")
        assert run(s, D(2027, 1, 9), {"pjt_seq": mfw["pjt"]}).processed == 0
        assert s.get(MfMat, m.mat_seq).alert_level == 0


def test_7_10_6_failure_in_one_project_does_not_stop_others(db, mfw, make_user, monkeypatch):
    """# 05 7.10 6: 한 프로젝트가 실패해도 나머지를 계속하고 실패는 실행 결과의 `errors`에 센다(그 프로젝트의 부분 변경은 되돌린다)."""
    from ..gr.grkit import mkproj

    with db() as s:
        p2 = mkproj(s, "MFW-2", pm=mfw["pm2"], name="둘째")
        s.flush()
        bad = mfw["pjt"]
        s.add(MfMat(pjt_seq=p2.pjt_seq, erp_bom_serl=1, erp_unit_no="", item_name="튜브", erp_delay_days=2, alert_level=0, is_gone=False, sec_grade=code("1008", "사내"),
                    stage_cd=code("5005", "발주")))
        s.flush()
        real = due.judge_project

        def boom(s_, *, pjt_seq, **kw):
            if pjt_seq == bad:
                raise RuntimeError("테스트용 실패")
            return real(s_, pjt_seq=pjt_seq, **kw)

        monkeypatch.setattr(due, "judge_project", boom)
        r = run(s, D(2027, 1, 8))
        assert r.errors == 1 and r.processed >= 2
        assert s.scalars(select(MfMat).where(MfMat.pjt_seq == p2.pjt_seq)).one().alert_level == 2


def test_7_10_stale_forecast_is_reported(db, mfw):
    """# 05 7.10: 앞 `PJ.FORECAST`가 실패해 02의 예상 일정이 어제 값이면 판정은 하되 그 계산 시각을 실행 기록(detail·warnings)에 남긴다."""
    with db() as s:
        add_ship_milestone(s, mfw, "u2", fc_to=D(2027, 3, 15))
        set_fc(s, mfw, datetime(2027, 1, 10, 6, 0))
        r = run(s, D(2027, 1, 12))
        assert "2027-01-10 06:00:00" in r.detail and "MFW-1" in r.detail
        assert s.get(MfUnit, mfw["u2"]).judged_at is not None
        set_fc(s, mfw, datetime(2027, 1, 12, 5, 50))
        assert "MFW-1" not in run(s, D(2027, 1, 12)).detail
