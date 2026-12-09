"""특별권한등록 (ERP 01 5.22c절, 3.7절) — 왼쪽 목록(특별권한, 구분 `특별`만) + 오른쪽 시트(사용자별 부여).

- 특별권한은 그룹이 아니라 사용자에게만 준다. 만료일이 지나면 권한이 없다(`services.action_allowed`가 날짜를 본다).
- 부여·회수는 권한 변경 기록(`특별권한`)에 남는다.
- 이 화면은 Administrator만 연다(규칙). 그룹 예외 seed가 막지만 서버도 조회·저장 모두 Administrator가 아니면 거절한다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.screen import F, Head, Layout, Screen, ScreenContext, Sheet, screen

from ..auth_services import fill_user, require_admin
from ..models import SyAction, SySpecialAuth, SyUser
from ..services import auth_log

USER_HELP_MAP = {"user_seq": "user_seq", "user_id": "user_id", "user_nm": "user_nm"}
ACTION_COLS = [
    F("action_seq", "특별권한", "int", hidden=True),
    F("action_cd", "특별권한 코드", readonly=True, width=150),
    F("action_name", "이름", readonly=True, width=240),
]
GRANT_COLS = [
    F("user_seq", "사용자", "help", help="auth_user", required=True, key_edit=True, help_map=USER_HELP_MAP),
    F("user_id", "사용자ID", readonly=True, width=110),
    F("user_nm", "사원", readonly=True, hidden=True),
    F("grant_from", "부여일", "date"),
    F("grant_to", "만료일", "date"),
    F("remark", "비고", width=240),
]


@screen("FrmWSYSpecialAuth")
class SpecialAuthScreen(Screen):
    name = "특별권한등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    layout = Layout(left=["action"], left_width=360)
    head = Head(key=["action_seq"], fields=[
        F("action_seq", "특별권한", "int", hidden=True),
        F("action_cd", "특별권한 코드", readonly=True),
        F("action_name", "이름", readonly=True),
    ])
    sheets = [
        Sheet(id="action", label="특별권한", key=["action_seq"], columns=ACTION_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="grant", label="부여", key=["user_seq"], columns=GRANT_COLS),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        require_admin(ctx, "특별권한등록 화면")
        s = ctx.session
        if not key:
            q = (select(SyAction).where(SyAction.action_kind == code("1026", "특별", session=s)).order_by(SyAction.action_cd))
            rows = [{"action_seq": a.action_seq, "action_cd": a.action_cd, "action_name": a.action_name} for a in s.scalars(q)]
            return {"head": None, "sheets": {"action": {"rows": rows}}}
        a = s.get(SyAction, int(key.get("action_seq") or 0))
        if a is None:
            raise NotFound("특별권한이 없습니다.")
        rows = fill_user(s, [{"user_seq": g.user_seq, "grant_from": g.grant_from, "grant_to": g.grant_to, "remark": g.remark}
                             for g in s.scalars(select(SySpecialAuth).where(SySpecialAuth.action_seq == a.action_seq))])
        rows.sort(key=lambda r: r["user_id"] or "")
        head = {"action_seq": a.action_seq, "action_cd": a.action_cd, "action_name": a.action_name}
        return {"head": head, "sheets": {"grant": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        require_admin(ctx, "특별권한등록 화면")
        s = ctx.session
        a = s.get(SyAction, int((head or {}).get("action_seq") or 0))
        if a is None:
            raise NotFound("왼쪽에서 특별권한을 고르십시오.")
        if code_name(a.action_kind) != "특별":
            raise Conflict("구분이 특별인 권한만 이 화면에서 줍니다. 버튼 Action은 Action권한등록에서 줍니다.")
        errs = Errors()
        n = 0
        seen: set[int] = set()
        for i, r in enumerate(sheets.get("grant", [])):
            st = r.get("_state")
            if st not in ("A", "U", "D"):
                continue
            if st != "D" and r.get("grant_from") and r.get("grant_to") and r["grant_to"] < r["grant_from"]:
                errs.add("grant", i, "grant_to", "만료일은 부여일보다 빠를 수 없습니다.")
                continue
            if st == "A":
                u = s.get(SyUser, r.get("user_seq")) if r.get("user_seq") else None
                if u is None or u.is_deleted:
                    errs.add("grant", i, "user_seq", "없는 사용자입니다.")
                    continue
                if s.get(SySpecialAuth, (a.action_seq, u.user_seq)) is not None or u.user_seq in seen:
                    errs.add("grant", i, "user_seq", f"{u.user_id}에게는 이미 부여되어 있습니다.")
                    continue
                seen.add(u.user_seq)
                g = SySpecialAuth(action_seq=a.action_seq, user_seq=u.user_seq, grant_from=r.get("grant_from"),
                                  grant_to=r.get("grant_to"), remark=r.get("remark"))
                s.add(g)
                s.flush()
                self._log(s, "추가", a, g, u.user_id)
                n += 1
                continue
            g = s.get(SySpecialAuth, (a.action_seq, r.get("user_seq"))) if r.get("user_seq") else None
            if g is None:
                errs.add("grant", i, "user_seq", "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
                continue
            uid = s.get(SyUser, g.user_seq).user_id
            if st == "D":
                self._log(s, "삭제", a, g, uid)
                s.delete(g)
                n += 1
                continue
            new = (r.get("grant_from"), r.get("grant_to"), r.get("remark") or None)
            if new != (g.grant_from, g.grant_to, g.remark):
                before = {"grant_from": g.grant_from, "grant_to": g.grant_to, "remark": g.remark}
                g.grant_from, g.grant_to, g.remark = new
                self._log(s, "수정", a, g, uid, before)
                n += 1
        errs.raise_if_any()
        return {"key": {"action_seq": a.action_seq}, "message": f"저장했습니다({n}건)."}

    def _log(self, s, kind: str, a: SyAction, g: SySpecialAuth, user_id: str, before: dict | None = None) -> None:
        detail = {"action_cd": a.action_cd, "action_name": a.action_name, "user_id": user_id,
                  "grant_from": g.grant_from, "grant_to": g.grant_to, "remark": g.remark}
        if before is not None:
            detail["before"] = before
        auth_log(s, kind, "특별권한", target_user_seq=g.user_seq, detail=detail)
