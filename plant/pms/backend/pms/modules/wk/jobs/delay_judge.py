"""예약 작업 `WK.DELAY.JUDGE` (PMS 03 7.9절): 매일 06:00, 관리 상태가 진행인 프로젝트마다(프로젝트 단위 한 트랜잭션) 작업 상태·작업상태·프로젝트 지연을 판정하고
지연 말단의 지연 이슈를 04 `issue_create`로 만들거나 갱신한다.

- 매개변수 `pjt_seq`(선택): 01-15 `지금 실행`에서 프로젝트 하나만 다시 돌린다(`declare_job_params`).
- 지연 이슈는 상태가 지연인 말단 중 게이트 작업·마일스톤이 아닌 것만. 착수지연은 지연일수가 `wk.start_delay_issue_days` 이상일 때만. 심각도는 지연일수가
  `wk.delay_issue_high_days` 이상이면 `긴급`, 아니면 `중요`. 제기자는 `시스템`, 원천은 `작업 지연` + `task_seq`.
- 자동 종료는 승인 처리(100%)에서만 한다. 계획이 바뀌어 지연에서 풀린 작업은 더 부르지 않으므로 이슈는 마지막 지연일수로 남는다.
- 알림 대상 추출(일일 알림)은 이 배치가 아니라 09:00 `NT.DAILY`가 이 판정 결과 테이블을 읽는다(다음 묶음).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.jobs import JobContext, JobResult, job
from plant_common.screen import F

from ...pj.models import PjProject
from ...sy.runner import declare_job_params
from ...sy.services import system_user
from .. import catchup, extractors, judge  # noqa: F401  extractors는 알림 대상 추출 처리(`@nt_extractor`) 등록만 한다(autodiscover가 jobs/ 를 불러온다)
from ..common import cd, cfg_int, main_assignee, nm, title_of

declare_job_params("WK.DELAY.JUDGE", [F("pjt_seq", "프로젝트", "int")])


def create_delay_issues(s, p: PjProject, result: dict) -> int:
    """지연 이슈를 만들거나 갱신한다. 반환: 04 `issue_create`를 부른 건수."""
    try:
        from pms.modules.gr import services as gr
    except ImportError:
        return 0
    start_min = cfg_int(s, "wk.start_delay_issue_days", 1)
    high = cfg_int(s, "wk.delay_issue_high_days", 14)
    sysu = system_user("시스템", session=s)
    n = 0
    for t, r in result["leaves"]:
        st = result["states"][t.task_seq]
        if r["status"] != "지연" or st.is_gate or t.is_milestone or t.plan_days == 0:
            continue
        days, start = r["delay_days"], r["delay_type"] == "착수지연"
        if start and days < start_min:
            continue
        name = title_of(s, t)
        ov = st.overrun_seq and st.overrun_effective_yn
        content = (f"계획 {t.plan_from} ~ {t.plan_to}, 실적 시작 {t.act_from or '-'}, 완료율 {int(t.done_rate or 0)}%, 지연 구분 {r['delay_type']}"
                   + (f", Over-run +{st.overrun_days}일(예상 완료 {st.overrun_finish})" if ov else ""))
        res = gr.issue_create(
            s, pjt_seq=p.pjt_seq, title=f"[일정 지연] {name} — " + (f"착수 {days}일 지연" if start else f"계획 대비 {days}일 지연"),
            type_cd="일정 지연", severity_cd="긴급" if days >= high else "중요", content=content, task_seq=t.task_seq, unit_seq=t.unit_seq,
            raised_by=sysu, action_user_seq=main_assignee(s, t.task_seq), want_date=st.overrun_finish if ov else None, src_cd="작업 지연",
            src_key=str(t.task_seq), delay_days=days, is_gr_blocker=False)
        n += 1
        if res.get("issue_seq"):
            st.delay_issue_seq = res["issue_seq"]
    s.flush()
    return n


@job("WK.DELAY.JUDGE")
def run(ctx: JobContext) -> JobResult:
    s = ctx.session
    one = (ctx.params or {}).get("pjt_seq")
    q = select(PjProject).where(PjProject.mgmt_status_cd == cd(s, "2002", "진행")).order_by(PjProject.pjt_seq)
    if one:
        q = q.where(PjProject.pjt_seq == int(one))
    projects = list(s.scalars(q))
    errors = issues = 0
    for p in projects:
        try:
            with s.begin_nested():
                res = judge.rejudge_project(s, p.pjt_seq, ctx.now.date())
                issues += create_delay_issues(s, p, res)
                catchup.auto_complete(s, p.pjt_seq)  # 7.9절 6: Catch-Up 자동 완료 점검
        except Exception:  # noqa: BLE001  한 프로젝트의 실패가 나머지를 막지 않는다
            errors += 1
    return JobResult(processed=len(projects), errors=errors, detail=f"프로젝트 {len(projects)}건 판정, 지연 이슈 {issues}건")
