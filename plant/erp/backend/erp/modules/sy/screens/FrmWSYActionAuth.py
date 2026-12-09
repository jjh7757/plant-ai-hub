"""Action권한등록 (ERP 01 5.22b절, 3.7절) — 왼쪽 목록(Action, 구분 `버튼`만) + 오른쪽 탭 [그룹]/[사용자].

- 행이 있으면 허용이다. 화면 권한(읽고쓰기)이 있어도 Action권한이 없으면 그 버튼은 숨고 API는 거절한다(`services.action_allowed`).
- 구분이 `특별`인 Action은 이 화면에서 다루지 않는다(특별권한등록이 한다). 서버도 거절한다.
- 변경은 권한 변경 기록(`Action`)에 남는다. Administrator만 저장한다(8.1절).
- 같은 Action에 같은 그룹(사용자)을 두 번 넣을 수 없다(화면과 판정이 어긋나지 않게 하려는 것, 설계서에는 없다).
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.screen import F, Head, Layout, Screen, ScreenContext, Sheet, Tab, screen

from ..auth_services import fill_user, group_name_map, require_admin
from ..models import SyAction, SyActionAuth, SyProgram, SyUser, SyUserGroup
from ..services import auth_log

GROUP_HELP_MAP = {"group_seq": "group_seq", "group_name": "group_nm"}
USER_HELP_MAP = {"user_seq": "user_seq", "user_id": "user_id", "user_nm": "user_nm"}
ACTION_COLS = [
    F("action_seq", "Action", "int", hidden=True),
    F("action_cd", "Action 코드", readonly=True, width=150),
    F("action_name", "이름", readonly=True, width=200),
    F("program_name", "화면명", readonly=True, width=140),
]
GRP_COLS = [
    F("auth_serl", "순번", "int", hidden=True),
    F("group_seq", "그룹명", "help", help="auth_group", required=True, key_edit=True, help_map=GROUP_HELP_MAP),
    F("group_nm", "그룹명", readonly=True, hidden=True),
    F("remark", "비고", width=240),
]
USR_COLS = [
    F("auth_serl", "순번", "int", hidden=True),
    F("user_seq", "사용자", "help", help="auth_user", required=True, key_edit=True, help_map=USER_HELP_MAP),
    F("user_id", "사용자ID", readonly=True, width=110),
    F("user_nm", "사원", readonly=True, hidden=True),
    F("remark", "비고", width=240),
]


@screen("FrmWSYActionAuth")
class ActionAuthScreen(Screen):
    name = "Action권한등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    layout = Layout(left=["action"], left_width=360)
    cond = [F("main_menu", "업무기능", "code", major="1021"), F("action_cd", "Action")]
    head = Head(key=["action_seq"], fields=[
        F("action_seq", "Action", "int", hidden=True),
        F("action_cd", "Action 코드", readonly=True),
        F("action_name", "이름", readonly=True),
    ])
    tabs = [Tab(id="grp", label="그룹", blocks=["grp"]), Tab(id="usr", label="사용자", blocks=["usr"])]
    sheets = [
        Sheet(id="action", label="Action", key=["action_seq"], columns=ACTION_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="grp", label="그룹", key=["auth_serl"], columns=GRP_COLS),
        Sheet(id="usr", label="사용자", key=["auth_serl"], columns=USR_COLS),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            q = (select(SyAction, SyProgram).join(SyProgram, SyProgram.program_seq == SyAction.program_seq, isouter=True)
                 .where(SyAction.action_kind == code("1026", "버튼", session=s)).order_by(SyAction.action_cd))
            if cond.get("main_menu"):
                q = q.where(SyProgram.main_menu == cond["main_menu"])
            if cond.get("action_cd"):
                t = cond["action_cd"].strip()
                q = q.where(SyAction.action_cd.contains(t) | SyAction.action_name.contains(t))
            rows = [{"action_seq": a.action_seq, "action_cd": a.action_cd, "action_name": a.action_name,
                     "program_name": p.program_name if p else None} for a, p in s.execute(q)]
            return {"head": None, "sheets": {"action": {"rows": rows}}}
        a = s.get(SyAction, int(key.get("action_seq") or 0))
        if a is None:
            raise NotFound("Action이 없습니다.")
        auths = list(s.scalars(select(SyActionAuth).where(SyActionAuth.action_seq == a.action_seq)
                               .order_by(SyActionAuth.auth_serl)))
        names = group_name_map(s)
        grp = [{"auth_serl": x.auth_serl, "group_seq": x.group_seq, "group_nm": names.get(x.group_seq), "remark": x.remark}
               for x in auths if x.group_seq]
        usr = fill_user(s, [{"auth_serl": x.auth_serl, "user_seq": x.user_seq, "remark": x.remark} for x in auths if x.user_seq])
        head = {"action_seq": a.action_seq, "action_cd": a.action_cd, "action_name": a.action_name}
        return {"head": head, "sheets": {"grp": {"rows": grp}, "usr": {"rows": usr}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        require_admin(ctx)
        s = ctx.session
        a = s.get(SyAction, int((head or {}).get("action_seq") or 0))
        if a is None:
            raise NotFound("왼쪽에서 Action을 고르십시오.")
        if code_name(a.action_kind) != "버튼":
            raise Conflict("특별권한은 특별권한등록 화면에서 줍니다. 이 화면은 구분이 버튼인 Action만 다룹니다.")
        errs = Errors()
        n = 0
        for block, who in (("grp", "group_seq"), ("usr", "user_seq")):
            seen: set[int] = set()
            for i, r in enumerate(sheets.get(block, [])):
                st = r.get("_state")
                if st not in ("A", "U", "D"):
                    continue
                if st == "A":
                    who_seq = r.get(who)
                    if block == "grp" and s.get(SyUserGroup, who_seq) is None:
                        errs.add(block, i, who, "없는 그룹입니다.")
                        continue
                    if block == "usr":
                        u = s.get(SyUser, who_seq)
                        if u is None or u.is_deleted:
                            errs.add(block, i, who, "없는 사용자입니다.")
                            continue
                    dup = s.scalars(select(SyActionAuth).where(SyActionAuth.action_seq == a.action_seq,
                                                               getattr(SyActionAuth, who) == who_seq)).first()
                    if dup is not None or who_seq in seen:
                        errs.add(block, i, who, "이 Action에 이미 등록된 대상입니다.")
                        continue
                    seen.add(who_seq)
                    serl = int(s.scalar(select(func.max(SyActionAuth.auth_serl)).where(SyActionAuth.action_seq == a.action_seq)) or 0) + 1
                    x = SyActionAuth(action_seq=a.action_seq, auth_serl=serl, remark=r.get("remark"), **{who: who_seq})
                    s.add(x)
                    s.flush()
                    self._log(s, "추가", a, x)
                    n += 1
                    continue
                x = s.get(SyActionAuth, (a.action_seq, r.get("auth_serl"))) if r.get("auth_serl") else None
                if x is None or getattr(x, who) is None:
                    errs.add(block, i, who, "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
                    continue
                if st == "D":
                    self._log(s, "삭제", a, x)
                    s.delete(x)
                    n += 1
                elif (r.get("remark") or None) != x.remark:
                    before = x.remark
                    x.remark = r.get("remark") or None
                    self._log(s, "수정", a, x, before)
                    n += 1
        errs.raise_if_any()
        return {"key": {"action_seq": a.action_seq}, "message": f"저장했습니다({n}건)."}

    def _log(self, s, kind: str, a: SyAction, x: SyActionAuth, before_remark=None) -> None:
        detail = {"action_cd": a.action_cd, "action_name": a.action_name, "remark": x.remark}
        if kind == "수정":
            detail["before_remark"] = before_remark
        auth_log(s, kind, "Action", target_program_seq=a.program_seq, target_group_seq=x.group_seq,
                 target_user_seq=x.user_seq, detail=detail)
