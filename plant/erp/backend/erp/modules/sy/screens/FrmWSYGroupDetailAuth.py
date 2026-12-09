"""그룹별세부권한등록 (ERP 01 5.16절, 7.1절).

- 그룹별권한등록(5.15)에서 체크된 프로세스 메뉴만 나온다. 그룹명은 필수 조회조건이다(★).
  Jump로 열 때는 키(`proc_menu_seq`, `group_seq`)가 오므로 조회조건이 없어도 된다. 그래서 정의에서는 필수로 두지 않고
  키가 없을 때 서버가 그룹명을 요구한다.
- 규칙: 읽고쓰기를 켜면 읽기도 켜지고, 읽기를 끄면 읽고쓰기도 꺼진다. 행을 더하거나 지우지 않는다(그것은 5.15).
  Administrator 그룹은 이 표에 행이 없고 고칠 수 없다. 변경은 권한 변경 기록(`그룹세부`)에 남는다. Administrator만 저장한다(8.1절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Errors, FieldError, Invalid, NotFound
from plant_common.screen import F, Screen, ScreenContext, Sheet, check_updated_at, screen

from ..auth_services import require_admin
from ..models import SyGroupDetailAuth, SyProcMenu, SyUserGroup
from ..services import auth_log

BITS = ("can_rw", "can_read", "can_excel", "can_print", "can_amount")
COLS = [
    F("group_seq", "그룹", "int", hidden=True),
    F("proc_menu_seq", "프로세스메뉴", "int", hidden=True),
    F("main_menu", "처리구분", "code", major="1021", readonly=True, width=80),
    F("proc_menu_id", "프로세스메뉴ID", readonly=True, width=90),
    F("proc_menu_name", "프로세스메뉴명", readonly=True, width=220),
    F("group_name", "그룹명", readonly=True, width=120),
    F("can_rw", "읽고쓰기", "check", width=60),
    F("can_read", "읽기", "check", width=60),
    F("can_excel", "엑셀", "check", width=60),
    F("can_print", "출력", "check", width=60),
    F("can_amount", "금액", "check", width=60),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWSYGroupDetailAuth")
class GroupDetailAuthScreen(Screen):
    name = "그룹별세부권한등록"
    kind = "입력"
    buttons = ["query", "save"]
    cond = [
        F("main_menu", "처리구분", "code", major="1021"),
        F("proc_menu_name", "프로세스메뉴명"),
        F("group_seq", "그룹명", "help", help="auth_group", help_map={"group_seq": "group_seq", "group_name": "group_name"}),
        # 그룹별권한등록의 Jump(응답 ③)가 채우는 숨은 조건: 그 프로세스 메뉴 한 줄
        F("proc_menu_seq", "프로세스메뉴", "int", hidden=True),
    ]
    sheets = [Sheet(id="sheet1", label="세부권한", key=["group_seq", "proc_menu_seq"], columns=COLS, row_add=False,
                    row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        group_seq = cond.get("group_seq")
        if not group_seq:
            raise Invalid("그룹명은 필수 조회조건입니다.", [FieldError("cond", None, "group_seq", "그룹명은 필수 조회조건입니다.")])
        g = s.get(SyUserGroup, int(group_seq))
        if g is None:
            raise NotFound("그룹이 없습니다.")
        q = (select(SyGroupDetailAuth, SyProcMenu)
             .join(SyProcMenu, SyProcMenu.proc_menu_seq == SyGroupDetailAuth.proc_menu_seq)
             .where(SyGroupDetailAuth.group_seq == g.group_seq).order_by(SyProcMenu.sort_order, SyProcMenu.proc_menu_id))
        if cond.get("proc_menu_seq"):
            q = q.where(SyProcMenu.proc_menu_seq == int(cond["proc_menu_seq"]))
        if cond.get("main_menu"):
            q = q.where(SyProcMenu.main_menu == cond["main_menu"])
        if cond.get("proc_menu_name"):
            q = q.where(SyProcMenu.proc_menu_name.contains(cond["proc_menu_name"].strip()))
        rows = [{"group_seq": d.group_seq, "proc_menu_seq": m.proc_menu_seq, "main_menu": m.main_menu,
                 "proc_menu_id": m.proc_menu_id, "proc_menu_name": m.proc_menu_name, "group_name": g.group_name,
                 **{b: bool(getattr(d, b)) for b in BITS}, "updated_at": d.updated_at}
                for d, m in s.execute(q)]
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        require_admin(ctx)
        s = ctx.session
        errs = Errors()
        n = 0
        for i, r in enumerate(sheets.get("sheet1", [])):
            if r.get("_state") != "U":
                continue
            g = s.get(SyUserGroup, r.get("group_seq")) if r.get("group_seq") else None
            if g is not None and (g.is_system):
                raise Conflict("Administrator 그룹의 권한은 고칠 수 없습니다(항상 전체 권한).")
            d = s.get(SyGroupDetailAuth, (r.get("group_seq"), r.get("proc_menu_seq")))
            if d is None:
                errs.add("sheet1", i, "proc_menu_name", "그룹별권한등록에서 체크되지 않았거나 이미 지워진 행입니다. 다시 조회하십시오.")
                continue
            check_updated_at(d, r.get("updated_at"))
            new = {b: bool(r.get(b, getattr(d, b))) for b in BITS}
            if new["can_rw"] and not new["can_read"]:
                if d.can_rw:  # 읽고쓰기가 이미 켜져 있었으면 사용자가 읽기를 끈 것 → 읽고쓰기도 끈다
                    new["can_rw"] = False
                else:  # 읽고쓰기를 새로 켠 것 → 읽기도 켠다
                    new["can_read"] = True
            before = {b: bool(getattr(d, b)) for b in BITS}
            if new == before:
                continue
            for b in BITS:
                setattr(d, b, new[b])
            auth_log(s, "수정", "그룹세부", proc_menu_seq=d.proc_menu_seq, target_group_seq=d.group_seq,
                     values=tuple(new[b] for b in BITS), detail={"group_name": g.group_name if g else None, "before": before,
                                                                  "after": new})
            n += 1
        errs.raise_if_any()
        return {"key": None, "message": f"저장했습니다({n}건)."}
