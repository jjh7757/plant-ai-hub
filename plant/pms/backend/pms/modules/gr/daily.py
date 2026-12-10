"""04 매일 배치(`gr.daily`, 설계서 7.14절) 가운데 이슈의 몫. `@job("gr.daily")` 등록은 게이트 쪽이 하고 이 함수를 부른다.

순서(7.14절 3): ① 원천이 작업 지연이고 원천이 열린 이슈마다 03 `wk_task_state.delay_days`를 `delay_days`에 적고 심각도 올림을 적용한다(`DELAY_UPD`).
② 그 밖의 미결 이슈의 지연일수(7.8절): 상태가 오픈·진행·홀드이고 오늘 > 조치희망일이면 오늘 − 조치희망일, 아니면 0.
게이트 지연 이슈(원천 `게이트 지연`)는 게이트 쪽이 매일 이슈 생성 처리를 불러 갱신하므로 여기서 건드리지 않는다. 종료·취소된 이슈는 마지막 값으로 멈춘다.
리스크의 매일 일(RK-02)은 알림 추출 처리(`extractors.py`)가 한다. 커밋하지 않는다(부른 쪽이 프로젝트마다 트랜잭션을 연다).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code

from . import issue as iss
from . import qutil as q
from .models import IsIssue


def run_issue_daily(s: Session, base_date: date | None = None, *, pjt_seq: int | None = None) -> dict:
    """이슈 지연일수·심각도 갱신. `pjt_seq`를 주면 그 프로젝트만(프로젝트 단위 재실행). 출력 `{"issues": 훑은 수, "work_delay_synced": 작업 지연 사본을
    고친 수, "delay_updated": 그 밖의 이슈 지연일수를 고친 수}`."""
    today = base_date or clock.today()
    qy = select(IsIssue).order_by(IsIssue.issue_seq)
    if pjt_seq is not None:
        qy = qy.where(IsIssue.pjt_seq == pjt_seq)
    issues = list(s.scalars(qy))
    open_cds = {code("4011", n, session=s) for n in ("오픈", "진행", "홀드")}
    closed_cds = {code("4011", n, session=s) for n in ("종료", "취소")}
    wk_live = [i for i in issues if q.ext_of(s, i.src_cd) == "WK_DELAY" and i.is_src_open and i.src_key and str(i.src_key).isdigit()]
    wk = iss.wk_delay_days(s, [int(i.src_key) for i in wk_live])
    stats = {"issues": len(issues), "work_delay_synced": 0, "delay_updated": 0}
    live_ids = {i.issue_seq for i in wk_live}
    for i in issues:
        if i.issue_seq in live_ids:
            seq = int(i.src_key)
            if seq in wk and iss._refresh_open(s, i, delay_days=wk[seq], severity_cd=None, by=None, touch_content=False):
                stats["work_delay_synced"] += 1
            continue
        ext = q.ext_of(s, i.src_cd)
        if i.status_cd in closed_cds or ext == "GR_DELAY" or ext == "WK_DELAY":
            continue  # 닫힌 이슈·원천이 풀린 작업 지연 이슈는 마지막 값으로 멈춘다. 게이트 지연은 게이트 쪽이 갱신한다
        new = iss.other_delay(i, today, open_cds)
        if (i.delay_days or 0) != new:
            i.delay_days = new
            stats["delay_updated"] += 1
    s.flush()
    return stats
