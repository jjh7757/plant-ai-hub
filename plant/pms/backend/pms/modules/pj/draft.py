"""계획 변경안 열기 (PMS 02 7.18절, 7.13절). 03 Catch-Up Plan의 [계획 변경안 열기]가 부른다.

저장하지 않는다. 잠금을 잡고 `pj_project.pending_catchup_seq`를 적은 뒤 02-06 주소와 편집 내용에 넣을 행(`draft_rows`)을 돌려준다.
출력은 `services.open_plan_draft` 독스트링에 `draft_rows`(`[{"task_key", "plan_from", "plan_to"}]`, 화면이 노란 칸으로 넣을 값)를 더했다.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from .common import is_done, is_work_leaf, children_map, load_tasks, name_of, project_of, type_cds
from .lock import acquire_lock


def _fail(error: str, **kw) -> dict:
    return {"ok": False, "url": None, "error": error, "locked_by": kw.get("locked_by"), "locked_since": kw.get("locked_since"), "warnings": [],
            "draft_rows": []}


def open_plan_draft(s: Session, *, pjt_seq: int, catchup_seq: int, rows: list[dict], requester_user_seq: int) -> dict:
    p = project_of(s, pjt_seq)
    try:
        from pms.modules.sy.access import can

        allowed = bool(can(s, requester_user_seq, pjt_seq, "WB_EDIT"))
    except ImportError:
        allowed = False
    if not allowed or name_of(s, p.mgmt_status_cd) in ("홀드", "종료"):
        return _fail("forbidden")
    if p.pending_catchup_seq is not None and p.pending_catchup_seq != catchup_seq:
        return _fail("pending_other")
    lk = acquire_lock(s, pjt_seq=pjt_seq, user_seq=requester_user_seq, take_over=True)
    if not lk["ok"]:
        return _fail("locked", locked_by=lk.get("locked_by"), locked_since=lk.get("locked_since"))
    tasks = load_tasks(s, pjt_seq)
    ch = children_map(tasks)
    types = type_cds(s)
    by_key = {t.task_key: t for t in tasks}
    warnings, draft = [], []
    for r in rows:
        t = by_key.get(r.get("task_key"))
        if t is None:
            warnings.append({"task_key": r.get("task_key"), "reason": "작업이 지워졌거나 이 프로젝트에 없습니다."})
        elif not is_work_leaf(t, ch, types):
            warnings.append({"task_key": t.task_key, "reason": "말단 작업이 아닙니다."})
        elif is_done(t):
            warnings.append({"task_key": t.task_key, "reason": "이미 완료된 작업입니다."})
        else:
            draft.append({"task_key": t.task_key, "plan_from": r.get("plan_from"), "plan_to": r.get("plan_to")})
    p.pending_catchup_seq = catchup_seq
    s.flush()
    return {"ok": True, "url": f"/projects/{pjt_seq}/tasks?catchup={catchup_seq}", "error": None, "locked_by": None, "locked_since": None,
            "warnings": warnings, "draft_rows": draft}


def cancel_plan_draft(s: Session, *, pjt_seq: int) -> bool:
    """저장하지 않고 [종료]·[초기화]하면 Catch-Up 연결을 비운다(7.18절). 비웠으면 True."""
    p = project_of(s, pjt_seq)
    had = p.pending_catchup_seq is not None
    p.pending_catchup_seq = None
    s.flush()
    return had
