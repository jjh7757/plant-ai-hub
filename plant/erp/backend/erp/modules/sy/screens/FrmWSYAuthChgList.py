"""권한변경내역조회(프로세스메뉴) (ERP 01 5.25절, 7.8절) — `sy_auth_change_log`를 보인다. 기록은 고치지 않는다.

- 일자(기간)는 필수 조회조건이다. 처리유형은 `추가`·`수정`·`삭제`.
- 그룹 구성원·코드권한·확정권한·Action·특별권한 변경은 프로세스메뉴명이 비어 있는 행으로 나온다(규칙).
- 권한대상은 그룹이면 그룹명, 사용자면 사용자ID다. 읽고쓰기~금액은 변경 후 값이다(기록이 없으면 빈칸).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.screen import F, Screen, ScreenContext, Sheet, screen

from ..auth_services import group_name_map, scrub_detail, user_label_map
from ..models import SyAuthChangeLog, SyProcMenu, SyProgram
from .FrmWSYAccountChgList import period

COLS = [
    F("log_seq", "번호", "int", hidden=True),
    F("proc_menu_name", "프로세스메뉴명", readonly=True, width=180),
    F("work_at", "작업일시", "datetime", readonly=True, width=140),
    F("worker_nm", "작업자", readonly=True, width=90),
    F("worker_id", "작업자ID", readonly=True, width=100),
    F("work_kind", "처리유형", readonly=True, width=70),
    F("program_nm", "작업프로그램", readonly=True, width=140),
    F("auth_set_kind", "권한설정유형", "code", major="1007", readonly=True, width=90),
    F("target", "권한대상", readonly=True, width=120),
    F("can_rw", "읽고쓰기", "check", readonly=True, width=60),
    F("can_read", "읽기", "check", readonly=True, width=50),
    F("can_excel", "엑셀", "check", readonly=True, width=50),
    F("can_print", "출력", "check", readonly=True, width=50),
    F("can_amount", "금액", "check", readonly=True, width=50),
    F("target_program_nm", "대상화면", readonly=True, width=140),
    F("detail", "변경내용", readonly=True, width=320),
]


@screen("FrmWSYAuthChgList")
class AuthChgListScreen(Screen):
    name = "권한변경내역조회(프로세스메뉴)"
    kind = "조회"
    cond = [
        F("work_from", "일자(부터)", "date", required=True, default="this_month"),
        F("work_to", "일자(까지)", "date", required=True, default="this_month"),
        F("group_seq", "그룹", "help", help="auth_group", help_map={"group_seq": "group_seq", "group_name": "group_nm"}),
        F("work_kind", "처리유형", "select", options=[{"value": v, "label": v} for v in ("추가", "수정", "삭제")]),
        F("proc_menu_name", "프로세스메뉴명"),
    ]
    sheets = [Sheet(id="sheet1", label="권한 변경 내역", key=["log_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(SyAuthChangeLog).order_by(SyAuthChangeLog.work_at.desc(), SyAuthChangeLog.log_seq.desc()).limit(5000)
        lo, hi = period(cond)
        if lo:
            q = q.where(SyAuthChangeLog.work_at >= lo)
        if hi:
            q = q.where(SyAuthChangeLog.work_at < hi)
        if cond.get("group_seq"):
            q = q.where(SyAuthChangeLog.target_group_seq == cond["group_seq"])
        if cond.get("work_kind"):
            q = q.where(SyAuthChangeLog.work_kind == cond["work_kind"])
        menus = {m.proc_menu_seq: m.proc_menu_name for m in s.scalars(select(SyProcMenu))}
        if cond.get("proc_menu_name"):
            t = cond["proc_menu_name"].strip()
            q = q.where(SyAuthChangeLog.proc_menu_seq.in_([k for k, v in menus.items() if t in v] or [-1]))
        logs = list(s.scalars(q))
        users = user_label_map(s, {x for lg in logs for x in (lg.worker_user_seq, lg.target_user_seq) if x})
        groups = group_name_map(s)
        progs = {p.program_seq: p.program_name for p in s.scalars(select(SyProgram))}
        rows = []
        for lg in logs:
            wid, wnm = users.get(lg.worker_user_seq, (None, None))
            target = groups.get(lg.target_group_seq) if lg.target_group_seq else (users.get(lg.target_user_seq, (None,))[0]
                                                                                   if lg.target_user_seq else None)
            rows.append({
                "log_seq": lg.log_seq, "proc_menu_name": menus.get(lg.proc_menu_seq), "work_at": lg.work_at,
                "worker_nm": wnm or ("시스템" if lg.worker_user_seq is None else None), "worker_id": wid,
                "work_kind": lg.work_kind, "program_nm": progs.get(lg.program_seq), "auth_set_kind": lg.auth_set_kind,
                "target": target, "can_rw": lg.can_rw, "can_read": lg.can_read, "can_excel": lg.can_excel,
                "can_print": lg.can_print, "can_amount": lg.can_amount,
                "target_program_nm": progs.get(lg.target_program_seq), "detail": scrub_detail(lg.detail),
            })
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}
