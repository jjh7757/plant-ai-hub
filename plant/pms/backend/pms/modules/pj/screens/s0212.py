"""02-12 히스토리 (설계서 02 5.4절, 7.15절) — 프로젝트 안 화면. 메뉴 `PIN15`(협력업체는 못 연다). 읽기 전용이고 기록은 지우거나 고칠 수 없다.

- 조회조건: 기간(기본 최근 30일 — 기간을 비우고 묶음 번호도 없으면 서버가 최근 30일로 본다), 구분(코드 2010, 여럿), 처리자, 작업(이름 검색: 대상 `ID 작업명` 일부), 경로(화면·연동·배치·처리).
- 표: 일시 · 구분 · 대상 · 항목 · 변경 전 · 변경 후 · 처리자 · 경로 · 묶음. 최신이 먼저.
- 묶음: 행을 두 번 누르면(Jump `by_batch`) 같은 저장·수신에서 생긴 줄만 걸러 다시 조회한다(`batch_no` 조건). 그 묶음에 스냅샷이 있으면 [변경비교로 보기](Jump `compare`, 02-11)가
  `{pjt_seq, base_snap_seq(그 스냅샷), compare_snap_seq(바로 앞 스냅샷)}` 조건으로 연다(02-11 화면이 이 조건 이름을 읽는다).
- 엑셀 다운로드는 `PmsScreenApi`가 01 검사를 거친다(행의 `pjt_seq`).
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, Invalid
from plant_common.screen import F, Jump, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from ...sy.models import SyUser
from ..inner import PJT_COND, need_project
from ..models import PjHistory, WbSnapshot

LIMIT = 5000
DEFAULT_DAYS = 30
PATHS = [{"value": v, "label": v} for v in ("화면", "연동", "배치", "처리")]

COLS = [
    F("hist_seq", "기록", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("snap_seq", "스냅샷", "int", hidden=True),
    F("task_key", "작업 키", hidden=True),
    F("hist_at", "일시", "datetime", readonly=True, width=140),
    F("kind_cd", "구분", "code", major="2010", readonly=True, width=80),
    F("task_label", "대상", readonly=True, width=200),
    F("item_name", "항목", readonly=True, width=140),
    F("before_val", "변경 전", readonly=True, width=200),
    F("after_val", "변경 후", readonly=True, width=200),
    F("by_name", "처리자", readonly=True, width=100),
    F("path_cd", "경로", readonly=True, width=60),
    F("batch_no", "묶음", "int", readonly=True, width=60),
]


@screen("02-12")
class HistoryScreen(PmsScreen):
    module = "pj"
    menu_cd = "PIN15"
    in_menu = True
    name = "히스토리"
    kind = "조회"
    buttons = ["query"]
    cond = [PJT_COND, F("hist_from", "기간", "date"), F("hist_to", "기간", "date"), F("kind_cd", "구분", "multi", major="2010"),
            F("by_user_seq", "처리자", "help", help="user"), F("task_q", "작업"), F("path_cd", "경로", "select", options=PATHS)]
    cond_more = [F("batch_no", "묶음", "int")]
    jumps = [Jump(id="by_batch", label="묶음", target="02-12", from_="sheet1"),
             Jump(id="compare", label="변경비교로 보기", target="02-11", from_="sheet1")]
    sheets = [Sheet(id="sheet1", label="히스토리", key=["hist_seq"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    dblclick_jump="by_batch")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        pjt_seq = int(cond["pjt_seq"])
        need_project(ctx, pjt_seq, "PJ_VIEW")
        q = select(PjHistory).where(PjHistory.pjt_seq == pjt_seq)
        batch = cond.get("batch_no")
        if batch:
            q = q.where(PjHistory.batch_no == int(batch))
        else:
            frm, to = cond.get("hist_from"), cond.get("hist_to")
            if frm is None and to is None:
                frm = clock.today() - timedelta(days=DEFAULT_DAYS)
            if frm is not None:
                q = q.where(PjHistory.hist_at >= datetime.combine(frm, time.min))
            if to is not None:
                q = q.where(PjHistory.hist_at < datetime.combine(to, time.min) + timedelta(days=1))
        kinds = [k for k in str(cond.get("kind_cd") or "").split(",") if k]
        if kinds:
            q = q.where(PjHistory.kind_cd.in_(kinds))
        if cond.get("by_user_seq"):
            q = q.where(PjHistory.by_user_seq == int(cond["by_user_seq"]))
        if cond.get("task_q"):
            q = q.where(PjHistory.task_label.contains(str(cond["task_q"]).strip()))
        if cond.get("path_cd"):
            q = q.where(PjHistory.path_cd == cond["path_cd"])
        found = list(s.scalars(q.order_by(PjHistory.hist_at.desc(), PjHistory.hist_seq.desc()).limit(LIMIT)))
        names = {u.user_seq: u.user_name for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_({h.by_user_seq for h in found} or {0})))}
        snap_of_batch = {b: sn for b, sn in s.execute(select(PjHistory.batch_no, func.max(PjHistory.snap_seq)).where(
            PjHistory.pjt_seq == pjt_seq, PjHistory.snap_seq.is_not(None)).group_by(PjHistory.batch_no))}
        rows = [{"hist_seq": h.hist_seq, "pjt_seq": h.pjt_seq, "snap_seq": h.snap_seq or snap_of_batch.get(h.batch_no), "task_key": h.task_key,
                 "hist_at": h.hist_at, "kind_cd": h.kind_cd, "task_label": h.task_label, "item_name": h.item_name, "before_val": h.before_val,
                 "after_val": h.after_val, "by_name": names.get(h.by_user_seq), "path_cd": h.path_cd, "batch_no": h.batch_no} for h in found]
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def _row(self, rows: list[dict]) -> dict:
        if not rows or rows[0].get("pjt_seq") is None:
            raise Invalid("행을 고르십시오.")
        return rows[0]

    def jump_by_batch(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._row(rows)
        need_project(ctx, int(r["pjt_seq"]), "PJ_VIEW")
        if r.get("batch_no") is None:
            raise Invalid("묶음 번호가 없는 줄입니다.")
        return {"cond": {"pjt_seq": int(r["pjt_seq"]), "batch_no": int(r["batch_no"])}}

    def jump_compare(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """그 줄의 묶음에 스냅샷이 있으면 바로 앞 스냅샷과 비교하는 02-11을 연다."""
        s = ctx.session
        r = self._row(rows)
        pjt_seq = int(r["pjt_seq"])
        need_project(ctx, pjt_seq, "PJ_VIEW")
        snap = r.get("snap_seq")
        if snap is None and r.get("batch_no") is not None:
            snap = s.scalar(select(func.max(PjHistory.snap_seq)).where(PjHistory.pjt_seq == pjt_seq, PjHistory.batch_no == int(r["batch_no"])))
        if snap is None:
            raise Conflict("이 묶음에는 스냅샷이 없어 변경비교를 열 수 없습니다.")
        prev = prev_snapshot(s, pjt_seq, int(snap))
        if prev is None:
            raise Conflict("바로 앞 스냅샷이 없어 비교할 수 없습니다.")
        return {"program_id": "02-11", "cond": {"pjt_seq": pjt_seq, "base_snap_seq": int(snap), "compare_snap_seq": prev}}


def prev_snapshot(s: Session, pjt_seq: int, snap_seq: int) -> int | None:
    """바로 앞 스냅샷(같은 프로젝트에서 `snap_seq`가 이보다 작은 것 중 가장 큰 것)."""
    return s.scalar(select(func.max(WbSnapshot.snap_seq)).where(WbSnapshot.pjt_seq == pjt_seq, WbSnapshot.snap_seq < snap_seq))
