"""화면용 읽기 API: 내 정보·메뉴, 알림함, 대시보드(H02). 화면 앱(`plant/hub/frontend`)이 쓴다.

기존 API(`/api/v1/auth/…`, `/api/v1/ag/…`, `/api/v1/ap/…`, `/api/v1/lg/…`)의 동작은 바꾸지 않고 읽기만 더했다.
권한은 서버에서 지킨다(구현 공통 지시 4.4): 메뉴는 그룹(01 2.2절)으로 서버가 정하고, 화면이 숨긴 메뉴의 API도 403이다.

| 주소 | 누가 | 하는 일 |
|---|---|---|
| `GET /api/v1/sy/me` | 로그인한 사람 | 사용자·그룹·메뉴(그룹별)·승인할 수 있는지 |
| `GET /api/v1/sy/notices?unread=` | 로그인한 사람 | 나에게 온 것 + 내 그룹에 온 화면 알림(`sy_notice`), 최근 100 |
| `POST /api/v1/sy/notices/{seq}/read` | 그 알림을 볼 수 있는 사람 | 읽음 표시(그룹 알림은 누가 읽든 한 번) |
| `GET /api/v1/sy/dashboard` | IT-OPS | 오늘 아침 점검, 승인 대기, 게이트웨이 요약, 차단 스위치, 마지막 복구 시험, 감사 무결성·앵커 수거 (01 7절 H02) |
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import NotFound
from plant_common.web import Principal, SessionAuth

from .deps import groups_of, require_groups
from .login import undo_access, user_json
from .models import SyNotice, SyUser
from .services import AUDIT, EMP, EXT, IT_OPS

# 메뉴(01 7절 화면 ID). (키, 화면 주소, 이름, 화면 ID, 볼 수 있는 그룹, 사원 계정만)
# 헬프데스크는 본인 계정만 다루므로 사번이 있는 사람만(관리자 `hubadmin` 제외, 01 2.2절).
MENU: list[tuple[str, str, str, str | None, frozenset[str] | None, bool]] = [
    ("dashboard", "/dashboard", "대시보드", "H02", frozenset({IT_OPS}), False),
    ("monitor", "/monitor", "모니터링", "H14", frozenset({IT_OPS}), False),
    ("investigations", "/investigations", "경보 조사", "H15", frozenset({IT_OPS}), False),
    ("briefings", "/briefings", "아침 점검", "H03", frozenset({IT_OPS}), False),
    ("approvals", "/approvals", "승인함", "H07", frozenset({IT_OPS}), False),
    ("agents", "/agents", "에이전트", "H04", frozenset({IT_OPS}), False),
    ("gateway", "/gateway", "게이트웨이", "H06", frozenset({IT_OPS}), False),
    ("models", "/models", "사내 모델", "H13", frozenset({IT_OPS}), False),  # 04 6.4절 반입 기록
    ("audit", "/audit", "감사 기록", "H08", frozenset({IT_OPS, AUDIT}), False),
    ("ops", "/ops", "운영 자료", "H09", frozenset({IT_OPS}), False),
    ("works", "/works", "승인된 작업", "H16", frozenset({IT_OPS}), False),  # AI 17 6절
    ("helpdesk", "/helpdesk", "헬프데스크", "H10", frozenset({EMP, EXT, IT_OPS}), True),
    ("notices", "/notices", "알림", None, None, False),
]


def menu_for(groups: set[str], *, emp_no: str | None) -> list[dict]:
    out = []
    for key, path, label, sid, need, emp_only in MENU:
        if need is not None and not (groups & need):
            continue
        if emp_only and not emp_no:
            continue
        out.append({"key": key, "path": path, "label": label, "screen_id": sid})
    return out


def _visible(p: Principal):
    """그 사람이 볼 수 있는 알림: 나에게 온 것과 내 그룹에 온 것."""
    groups = list(groups_of(p))
    cond = [SyNotice.to_user_seq == p.user_seq]
    if groups:
        cond.append(SyNotice.to_group_cd.in_(groups))
    return or_(*cond)


def _body(raw: str | None) -> Any:
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def _iso(v) -> str | None:
    return v.isoformat(timespec="seconds") if v else None


def notice_json(n: SyNotice) -> dict:
    return {"notice_seq": n.notice_seq, "kind": n.kind, "title": n.title, "body": _body(n.body),
            "to_group": n.to_group_cd, "conversation_id": n.conversation_seq, "agent_cd": n.agent_cd,
            "from_emp_no": n.from_emp_no, "created_at": _iso(n.created_at), "read_at": _iso(n.read_at)}


def dashboard_data(s) -> dict:
    """H02. 다른 모듈의 표는 읽기만 한다(구현 공통 지시 2절)."""
    from ..ap import services as ap
    from ..ap.models import ApRequest
    from ..bf.models import BfBriefing
    from ..bf.services import reveal_sections, scope_of
    from ..op.models import OpAlert, OpBackupRun
    from ..tl.tools import backup_row, hub_status_data

    today = clock.today()
    b = s.scalars(select(BfBriefing).order_by(BfBriefing.brief_date.desc(), BfBriefing.briefing_seq.desc()).limit(1)).first()
    briefing = None
    if b is not None:
        try:
            sections = json.loads(b.body)
        except ValueError:
            sections = []
        head = sections[0] if sections and isinstance(sections[0], dict) else {}
        shown, _ = reveal_sections(s, scope_of(b), head)
        # 아침 점검의 날짜·시각은 실제 날짜로 보인다(bf/screen_api.py와 같은 규칙). "오늘" 판단은 저장된 옮긴 날짜끼리 비교한다
        briefing = {"briefing_seq": b.briefing_seq, "brief_date": clock.to_real(b.brief_date).isoformat(),
                    "is_today": b.brief_date == today,
                    "title": shown.get("title") if isinstance(shown, dict) else None,
                    "lines": (shown.get("lines") or [])[:3] if isinstance(shown, dict) else [],
                    "model_used": bool(b.model_used), "send_result": b.send_result,
                    "created_at": _iso(clock.to_real(b.created_at))}
    pending = [ap.request_json(s, r, full=True) for r in s.scalars(
        select(ApRequest).where(ApRequest.state == ap.st(ap.ST_REQUESTED, s)).order_by(ApRequest.ap_seq).limit(5))]
    restore = code("1042", "복구시험", session=s)
    last_rt = s.scalars(select(OpBackupRun).where(OpBackupRun.kind == restore)
                        .order_by(OpBackupRun.ended_at.desc(), OpBackupRun.run_seq.desc()).limit(1)).first()
    since = clock.now() - timedelta(hours=24)
    alert_rows = s.execute(select(OpAlert.severity, func.count()).where(or_(OpAlert.occurred_at >= since,
                                                                            OpAlert.received_at >= since))
                           .group_by(OpAlert.severity)).all()
    alerts = {code_name(sev): int(n) for sev, n in alert_rows}
    return {"as_of": _iso(clock.now()), "briefing": briefing,
            "approvals": {"pending": ap.open_count(s), "items": pending},
            "hub": hub_status_data(s),
            "last_restore_test": backup_row(last_rt) if last_rt is not None else None,
            "alerts_24h": alerts}


def build_sy_screen_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(tags=["sy-screen"])
    any_user = sa.dependency()
    itops = require_groups(sa, IT_OPS)

    @r.get("/api/v1/sy/me", summary="내 정보와 메뉴(그룹별)")
    def me(auto: bool = Query(default=False), p: Principal = Depends(any_user)):
        groups = groups_of(p)
        with database.session() as s:
            if auto:  # 알림 수를 1분마다 다시 받는 요청
                undo_access(s, p)
            u = s.get(SyUser, p.user_seq)
            user = user_json(s, u)
            unread = int(s.scalar(select(func.count()).select_from(SyNotice).where(_visible(p), SyNotice.read_at.is_(None)))
                         or 0)
        menu = menu_for(groups, emp_no=p.emp_no)
        return {"user": user, "groups": sorted(groups), "menu": menu, "home": menu[0]["path"] if menu else "/notices",
                # 승인은 사번이 있는 IT-OPS만(관리자 `hubadmin`은 승인하지 않는다, ap/api.py)
                "can_approve": IT_OPS in groups and bool(p.emp_no) and not p.is_admin,
                "unread_notices": unread}

    @r.get("/api/v1/sy/notices", summary="알림함")
    def notices(unread: bool = Query(default=False), p: Principal = Depends(any_user)):
        with database.session() as s:
            q = select(SyNotice).where(_visible(p))
            if unread:
                q = q.where(SyNotice.read_at.is_(None))
            rows = list(s.scalars(q.order_by(SyNotice.notice_seq.desc()).limit(100)))
            n_unread = int(s.scalar(select(func.count()).select_from(SyNotice).where(_visible(p), SyNotice.read_at.is_(None)))
                           or 0)
            return {"notices": [notice_json(n) for n in rows], "unread": n_unread}

    @r.post("/api/v1/sy/notices/{notice_seq}/read", summary="알림 읽음 표시")
    def read(notice_seq: int, p: Principal = Depends(any_user)):
        with database.session() as s:
            n = s.scalars(select(SyNotice).where(SyNotice.notice_seq == notice_seq, _visible(p))).first()
            if n is None:
                raise NotFound("알림이 없습니다.")
            if n.read_at is None:
                n.read_at, n.read_by = clock.now(), p.user_seq
            return notice_json(n)

    @r.get("/api/v1/sy/dashboard", summary="대시보드 (H02)")
    def dashboard(p: Principal = Depends(itops)):
        with database.session() as s:
            return dashboard_data(s)

    return r
