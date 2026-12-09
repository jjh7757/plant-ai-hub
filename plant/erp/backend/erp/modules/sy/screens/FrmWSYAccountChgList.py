"""사용자계정변경내역조회 (ERP 01 5.24절, 7.8절) — `sy_account_change_log`를 보인다. 기록은 화면과 API 어디서도 고치지 않는다.

- 일자(기간)는 필수 조회조건이다. 사용자 조건은 변경 대상 사용자다.
- 변경내용은 기록의 JSON을 그대로 보이되, 비밀번호·해시·키로 보이는 항목은 가려서 낸다(`scrub_detail`).
- 작업자가 비어 있으면 시스템 작업이다(예약 작업, 로그인 실패 자동 잠금).
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import select

from plant_common.screen import F, Screen, ScreenContext, Sheet, screen

from ..auth_services import scrub_detail, user_label_map
from ..models import SyAccountChangeLog, SyProgram

COLS = [
    F("log_seq", "번호", "int", hidden=True),
    F("work_at", "작업일시", "datetime", readonly=True, width=140),
    F("worker_nm", "작업자", readonly=True, width=90),
    F("worker_id", "작업자ID", readonly=True, width=100),
    F("work_kind", "처리유형", "code", major="1006", readonly=True, width=90),
    F("target_nm", "사용자", readonly=True, width=90),
    F("target_id", "사용자ID", readonly=True, width=100),
    F("program_nm", "작업프로그램", readonly=True, width=140),
    F("client_ip", "접속IP", readonly=True, width=100),
    F("detail", "변경내용", readonly=True, width=320),
]


def period(cond: dict):
    f, t = cond.get("work_from"), cond.get("work_to")
    lo = datetime.combine(f, time(0)) if f else None
    hi = datetime.combine(t, time(0)) + timedelta(days=1) if t else None
    return lo, hi


@screen("FrmWSYAccountChgList")
class AccountChgListScreen(Screen):
    name = "사용자계정변경내역조회"
    kind = "조회"
    cond = [
        F("work_from", "일자(부터)", "date", required=True, default="this_month"),
        F("work_to", "일자(까지)", "date", required=True, default="this_month"),
        F("target_user_seq", "사용자", "help", help="auth_user", help_map={"user_seq": "target_user_seq"}),
        F("work_kind", "처리유형", "code", major="1006"),
    ]
    sheets = [Sheet(id="sheet1", label="계정 변경 내역", key=["log_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(SyAccountChangeLog).order_by(SyAccountChangeLog.work_at.desc(), SyAccountChangeLog.log_seq.desc()).limit(5000)
        lo, hi = period(cond)
        if lo:
            q = q.where(SyAccountChangeLog.work_at >= lo)
        if hi:
            q = q.where(SyAccountChangeLog.work_at < hi)
        if cond.get("target_user_seq"):
            q = q.where(SyAccountChangeLog.target_user_seq == cond["target_user_seq"])
        if cond.get("work_kind"):
            q = q.where(SyAccountChangeLog.work_kind == cond["work_kind"])
        logs = list(s.scalars(q))
        users = user_label_map(s, {x for lg in logs for x in (lg.worker_user_seq, lg.target_user_seq) if x})
        progs = {p.program_seq: p.program_name for p in s.scalars(select(SyProgram))}
        rows = []
        for lg in logs:
            wid, wnm = users.get(lg.worker_user_seq, (None, None))
            tid, tnm = users.get(lg.target_user_seq, (None, None))
            rows.append({"log_seq": lg.log_seq, "work_at": lg.work_at, "worker_nm": wnm or ("시스템" if lg.worker_user_seq is None else None),
                         "worker_id": wid, "work_kind": lg.work_kind, "target_nm": tnm, "target_id": tid,
                         "program_nm": progs.get(lg.program_seq), "client_ip": lg.client_ip, "detail": scrub_detail(lg.detail)})
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}
