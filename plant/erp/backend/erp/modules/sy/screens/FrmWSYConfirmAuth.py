"""확정권한등록 (ERP 01 5.21절, 3.8·4.5·7.3절) — 왼쪽 목록(확정대상업무) + 오른쪽 탭 [그룹]/[사용자].

- 왼쪽 시트 `target`: 대분류 1020의 소분류마다 한 줄(확정기능사용여부·담당 문서는 `sy_confirm_use`에서 읽는다, 회색).
  행을 고르면 `key={confirm_target}`, `from="target"`으로 머리와 오른쪽 시트(`grp`, `usr`)를 준다.
- 확정기능사용여부가 꺼진 업무도 권한을 미리 등록할 수 있다(규칙). 판정은 `sy/services.check_confirm`(7.3절)이 한다.
- 변경은 권한 변경 기록(`확정권한`)에 남는다. 변경내용에 확정대상업무·확정·확정취소 전후가 있다. Administrator만 저장한다(8.1절).
- 같은 업무에 같은 그룹(사용자)을 두 번 넣을 수 없다. 설계서에 없지만, 행 둘이 서로 다른 값을 가지면 화면에 보이는 값과
  실제 판정(어느 한 행이라도 허용이면 허용)이 어긋나기 때문이다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code_name, codes_of
from plant_common.errors import Errors, NotFound
from plant_common.screen import F, Head, Layout, Screen, ScreenContext, Sheet, Tab, screen

from ..auth_services import fill_user, group_name_map, require_admin
from ..models import SyConfirmAuth, SyConfirmUse, SyUser, SyUserGroup
from ..services import auth_log

GROUP_HELP_MAP = {"group_seq": "group_seq", "group_name": "group_nm"}
USER_HELP_MAP = {"user_seq": "user_seq", "user_id": "user_id", "user_nm": "user_nm"}
TARGET_COLS = [
    F("confirm_target", "확정대상업무", "code", major="1020", readonly=True, width=140),
    F("use_yn", "확정기능사용여부", "check", readonly=True, width=90),
    F("owner_doc", "담당 문서", readonly=True, width=70),
]
GRP_COLS = [
    F("confirm_auth_seq", "확정권한", "int", hidden=True),
    F("group_seq", "그룹명", "help", help="auth_group", required=True, key_edit=True, help_map=GROUP_HELP_MAP),
    F("group_nm", "그룹명", readonly=True, hidden=True),
    F("can_confirm", "확정", "check", width=60),
    F("can_cancel", "확정취소", "check", width=60),
]
USR_COLS = [
    F("confirm_auth_seq", "확정권한", "int", hidden=True),
    F("user_seq", "사용자", "help", help="auth_user", required=True, key_edit=True, help_map=USER_HELP_MAP),
    F("user_id", "사용자ID", readonly=True, width=110),
    F("user_nm", "사원", readonly=True, hidden=True),
    F("can_confirm", "확정", "check", width=60),
    F("can_cancel", "확정취소", "check", width=60),
]


@screen("FrmWSYConfirmAuth")
class ConfirmAuthScreen(Screen):
    name = "확정권한등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    layout = Layout(left=["target"], left_width=320)
    cond = [F("confirm_target", "확정대상업무", "code", major="1020")]
    head = Head(key=["confirm_target"], fields=[F("confirm_target", "확정대상업무", "code", major="1020", readonly=True)])
    tabs = [Tab(id="grp", label="그룹", blocks=["grp"]), Tab(id="usr", label="사용자", blocks=["usr"])]
    sheets = [
        Sheet(id="target", label="확정대상업무", key=["confirm_target"], columns=TARGET_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="grp", label="그룹", key=["confirm_auth_seq"], columns=GRP_COLS),
        Sheet(id="usr", label="사용자", key=["confirm_auth_seq"], columns=USR_COLS),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            uses = {u.confirm_target: u for u in s.scalars(select(SyConfirmUse))}
            rows = []
            for c in codes_of("1020", session=s):
                if cond.get("confirm_target") and c["code"] != cond["confirm_target"]:
                    continue
                u = uses.get(c["code"])
                rows.append({"confirm_target": c["code"], "use_yn": bool(u and u.use_yn), "owner_doc": u.owner_doc if u else None})
            return {"head": None, "sheets": {"target": {"rows": rows}}}
        target = str(key.get("confirm_target") or "")
        if not code_name(target) or not target.startswith("1020"):
            raise NotFound("확정대상업무가 없습니다.")
        auths = list(s.scalars(select(SyConfirmAuth).where(SyConfirmAuth.confirm_target == target)
                               .order_by(SyConfirmAuth.confirm_auth_seq)))
        names = group_name_map(s)
        grp = [{"confirm_auth_seq": a.confirm_auth_seq, "group_seq": a.group_seq, "group_nm": names.get(a.group_seq),
                "can_confirm": bool(a.can_confirm), "can_cancel": bool(a.can_cancel)} for a in auths if a.group_seq]
        usr = fill_user(s, [{"confirm_auth_seq": a.confirm_auth_seq, "user_seq": a.user_seq, "can_confirm": bool(a.can_confirm),
                             "can_cancel": bool(a.can_cancel)} for a in auths if a.user_seq])
        return {"head": {"confirm_target": target}, "sheets": {"grp": {"rows": grp}, "usr": {"rows": usr}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        require_admin(ctx)
        s = ctx.session
        target = str((head or {}).get("confirm_target") or "")
        if not target.startswith("1020") or not code_name(target):
            raise NotFound("왼쪽에서 확정대상업무를 고르십시오.")
        errs = Errors()
        n = 0
        for block, who in (("grp", "group_seq"), ("usr", "user_seq")):
            rows = sheets.get(block, [])
            existing = {getattr(a, who): a for a in s.scalars(
                select(SyConfirmAuth).where(SyConfirmAuth.confirm_target == target, getattr(SyConfirmAuth, who).is_not(None)))}
            seen: set[int] = set()
            for i, r in enumerate(rows):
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
                    if who_seq in existing or who_seq in seen:
                        errs.add(block, i, who, "이 업무에 이미 등록된 대상입니다.")
                        continue
                    seen.add(who_seq)
                    a = SyConfirmAuth(confirm_target=target, can_confirm=bool(r.get("can_confirm")),
                                      can_cancel=bool(r.get("can_cancel")), **{who: who_seq})
                    s.add(a)
                    s.flush()
                    self._log(s, "추가", a, target)
                    n += 1
                    continue
                a = s.get(SyConfirmAuth, r.get("confirm_auth_seq")) if r.get("confirm_auth_seq") else None
                if a is None or a.confirm_target != target or getattr(a, who) is None:
                    errs.add(block, i, who, "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
                    continue
                if st == "D":
                    self._log(s, "삭제", a, target)
                    s.delete(a)
                    n += 1
                    continue
                new = (bool(r.get("can_confirm")), bool(r.get("can_cancel")))
                if new != (bool(a.can_confirm), bool(a.can_cancel)):
                    before = (a.can_confirm, a.can_cancel)
                    a.can_confirm, a.can_cancel = new
                    self._log(s, "수정", a, target, before)
                    n += 1
        errs.raise_if_any()
        return {"key": {"confirm_target": target}, "message": f"저장했습니다({n}건)."}

    def _log(self, s, kind: str, a: SyConfirmAuth, target: str, before=None) -> None:
        detail = {"confirm_target": code_name(target), "can_confirm": bool(a.can_confirm), "can_cancel": bool(a.can_cancel)}
        if before is not None:
            detail["before"] = {"can_confirm": bool(before[0]), "can_cancel": bool(before[1])}
        auth_log(s, kind, "확정권한", target_group_seq=a.group_seq, target_user_seq=a.user_seq, detail=detail)
