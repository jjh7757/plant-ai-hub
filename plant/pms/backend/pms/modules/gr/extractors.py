"""04 이슈·리스크의 일일 알림 대상 추출 처리 (설계서 7.12절). 01 `NT.DAILY`가 규칙의 `extractor` 이름으로 찾아 부른다.

- `is_overdue_targets` → `IS-03` 조치희망일 지남: 오픈·진행·홀드(7.8절의 지연 상태)이고 오늘 > 조치희망일인 이슈의 조치자에게. 한 사람에게 한 통으로
  묶는 일은 01 엔진이 한다. 중복 키 = `issue_seq`.
- `rk_overdue_targets` → `RK-02` 리스크 대응 기한 지남: 대응 기한이 지난 `관리` 리스크의 담당에게. 중복 키 = `risk_seq`.

출력은 `[(recipients, target, params, dedup_key, importance, merge_key)]`다. 게이트의 추출 처리(`gr_*_targets`)는 게이트 쪽 파일에 있다.
`screens/s0407.py`가 이 파일을 불러와 등록한다(autodiscover가 `screens/`만 훑기 때문이다).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common.codes import code
from plant_common.db.engine import current_session

from ..pj.models import PjProject
from ..sy.notify import nt_extractor
from . import qutil as q
from .models import IsIssue
from .risk import overdue_targets


@nt_extractor("is_overdue_targets")
def is_overdue_targets(base_date: date) -> list[tuple]:
    s = current_session()
    open_cds = [code("4011", n, session=s) for n in ("오픈", "진행", "홀드")]
    rows = s.scalars(select(IsIssue).where(IsIssue.status_cd.in_(open_cds), IsIssue.want_date.is_not(None), IsIssue.want_date < base_date,
                                           IsIssue.action_user_seq.is_not(None)).order_by(IsIssue.issue_seq)).all()
    projects = {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_({r.pjt_seq for r in rows})))} if rows else {}
    out = []
    for i in rows:
        p = projects.get(i.pjt_seq)
        if p is None:
            continue
        params = {**q.pjt_params(p), "issue_label": q.issue_label(i.issue_no), "title": i.title, "want_date": i.want_date.isoformat(),
                  "delay_days": (base_date - i.want_date).days, "issue_seq": i.issue_seq}
        out.append(([i.action_user_seq], {"pjt_seq": i.pjt_seq, "ref_table": "is_issue", "ref_seq": i.issue_seq}, params, str(i.issue_seq), None, None))
    return out


@nt_extractor("rk_overdue_targets")
def rk_overdue_targets(base_date: date) -> list[tuple]:
    s = current_session()
    risks = overdue_targets(s, base_date)
    projects = {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_({r.pjt_seq for r in risks})))} if risks else {}
    out = []
    for r in risks:
        p = projects.get(r.pjt_seq)
        if p is None:
            continue
        params = {**q.pjt_params(p), "risk_label": q.risk_label(r.risk_no), "title": r.title, "due_date": r.due_date.isoformat(), "risk_seq": r.risk_seq}
        out.append(([r.owner_user_seq], {"pjt_seq": r.pjt_seq, "ref_table": "rk_risk", "ref_seq": r.risk_seq}, params, str(r.risk_seq), None, None))
    return out
