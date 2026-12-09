"""사용자그룹등록 (ERP 01 5.14절, 4.2절 권한검토 표시, 8.1·8.3절) — 탭 둘, 탭마다 왼쪽 목록이 다르다(규격 2.5절).

- `사용자그룹등록(그룹별)`: 왼쪽 시트 `group`(그룹 목록, 고칠 수 있다). 행을 고르면 `key={group_seq}`, `from="group"`으로
  다시 조회해 머리와 오른쪽 시트 `member`(구성원)를 준다.
- `사용자그룹등록(사용자별)`: 왼쪽 시트 `user`(읽기 전용), 오른쪽 시트 `ugroup`(모든 그룹, 선택 칸 = 구성원 여부).
  행을 고르면 `key={user_seq}`, `from="user"`. 저장하거나 [검토완료]를 누르면 그 사용자의 `발령후권한검토`가 꺼진다.
- 머리는 두 탭이 같이 쓴다: 그룹별 탭이면 `group_seq`, 사용자별 탭이면 `user_seq`만 채운다. 저장 요청은 머리를 보고 어느 탭인지 안다.
- 키 없는 조회는 두 왼쪽 시트를 모두 채운다(조회조건은 `tab`으로 탭을 나눈다).
- 규칙(5.14절): `Administrator`는 지우거나 이름을 바꿀 수 없고 구성원이 한 명 이상 남아야 한다. 외부사원은 `외부사원허용`이 켜진
  그룹에만 넣을 수 있다. 구성원 추가·삭제는 권한 변경 기록(`그룹구성원`)에 남는다.
- 설계서에 없어 더한 것(같은 규칙을 지키려는 것): Administrator에는 외부사원허용을 켤 수 없다. 외부사원 구성원이 있는 그룹의
  외부사원허용은 끌 수 없다. 구성원·권한이 남은 그룹은 지울 수 없다(남아 있는 행이 그룹을 가리키므로). 그룹 자체의 추가·수정·삭제도
  권한 변경 기록(`그룹`, 변경내용에 `그룹 정의`)에 남긴다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.codes import code_name
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.screen import (
    Action, F, Head, Layout, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen,
)

from ....lookups import fill_help
from ...da.models import DaDept
from ...hr.models import HrEmp
from ..auth_services import ensure_admin_remains, fill_user, require_admin
from ..models import (
    SyActionAuth, SyCodeAuthGrant, SyConfirmAuth, SyGroupMenuAuth, SyGroupProgExcept, SyUser, SyUserGroup,
    SyUserGroupMember,
)
from ..services import ADMIN_GROUP, account_log, auth_log

GROUP_COLS = [
    F("group_seq", "그룹", "int", hidden=True),
    F("group_name", "그룹명", required=True, width=150),
    F("email", "이메일", width=160),
    F("remark", "비고", width=220),
    F("allow_ext", "외부사원허용", "check", width=80),
    F("is_system", "시스템그룹", "check", readonly=True, width=70),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
USER_HELP_MAP = {"user_seq": "user_seq", "user_id": "user_id", "user_nm": "user_nm", "dept_nm": "dept_nm"}
MEMBER_COLS = [
    F("dept_nm", "부서", readonly=True, width=120),
    F("user_id", "사용자ID", readonly=True, width=110),
    F("user_seq", "사용자", "help", help="auth_user", required=True, help_map=USER_HELP_MAP),
    F("user_nm", "사원", readonly=True, width=90),
]
USER_COLS = [
    F("user_seq", "사용자", "int", hidden=True),
    F("user_id", "사용자ID", readonly=True, width=110),
    F("emp_nm", "사원", readonly=True, width=90),
    F("dept_nm", "부서", readonly=True, width=120),
    F("auth_review_needed", "발령후권한검토", "check", readonly=True, width=80),
]
UGROUP_COLS = [
    F("group_seq", "그룹", "int", hidden=True),
    F("sel", "선택", "check", width=50),
    F("group_name", "그룹명", readonly=True, width=150),
    F("remark", "비고", readonly=True, width=240),
]


def _is_admin_group(g: SyUserGroup) -> bool:
    return g.is_system or g.group_name == ADMIN_GROUP


def _refs(s, group_seq: int) -> str | None:
    """그룹을 가리키는 행이 있으면 그 이름. 지우기 전에 본다."""
    for label, model in (("구성원", SyUserGroupMember), ("프로세스메뉴 권한", SyGroupMenuAuth), ("예외권한", SyGroupProgExcept),
                         ("확정권한", SyConfirmAuth), ("Action권한", SyActionAuth), ("코드권한", SyCodeAuthGrant)):
        if s.scalar(select(func.count()).select_from(model).where(model.group_seq == group_seq)):
            return label
    return None


@screen("FrmWSYUserGroup")
class UserGroupScreen(Screen):
    name = "사용자그룹등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    actions = [Action(id="review_done", label="검토완료", need="rw", scope="rows")]
    layout = Layout(left=["group"], left_width=340)
    cond = [
        F("group_name", "그룹명", tab="g"),
        F("user_seq", "사용자", "help", help="auth_user", tab="u"),
        F("dept_seq", "부서", "help", help="dept", tab="u"),
        F("review_only", "권한검토대상만", "check", tab="u"),
    ]
    head = Head(key=["group_seq"], fields=[
        F("group_seq", "그룹", "int", hidden=True),
        F("group_name", "그룹명", readonly=True),
        F("user_seq", "사용자", "int", hidden=True),
        F("user_id", "사용자ID", readonly=True),
    ])
    tabs = [
        Tab(id="g", label="사용자그룹등록(그룹별)", blocks=["member"], left=["group"]),
        Tab(id="u", label="사용자그룹등록(사용자별)", blocks=["ugroup"], left=["user"]),
    ]
    sheets = [
        Sheet(id="group", label="그룹", key=["group_seq"], columns=GROUP_COLS, select_query=True),
        Sheet(id="member", label="구성원", key=["user_seq"], columns=MEMBER_COLS),
        Sheet(id="user", label="사용자", key=["user_seq"], columns=USER_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="ugroup", label="그룹", key=["group_seq"], columns=UGROUP_COLS, row_add=False, row_delete=False),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and (ctx.query_from == "user" or "user_seq" in key):
            return self._open_user(s, int(key["user_seq"]))
        if key:
            return self._open_group(s, int(key["group_seq"]))
        gq = select(SyUserGroup).order_by(SyUserGroup.sort_order, SyUserGroup.group_name)
        if cond.get("group_name"):
            gq = gq.where(SyUserGroup.group_name.contains(cond["group_name"].strip()))
        groups = [{c.name: getattr(g, c.name) for c in GROUP_COLS} for g in s.scalars(gq)]
        uq = (select(SyUser, HrEmp, DaDept).join(HrEmp, HrEmp.emp_seq == SyUser.emp_seq, isouter=True)
              .join(DaDept, DaDept.dept_seq == HrEmp.dept_seq, isouter=True)
              .where(SyUser.is_deleted == False).order_by(SyUser.user_id).limit(5000))  # noqa: E712
        if cond.get("user_seq"):
            uq = uq.where(SyUser.user_seq == cond["user_seq"])
        if cond.get("dept_seq"):
            uq = uq.where(HrEmp.dept_seq == cond["dept_seq"])
        if cond.get("review_only"):
            uq = uq.where(SyUser.auth_review_needed == True)  # noqa: E712
        users = [{"user_seq": u.user_seq, "user_id": u.user_id, "emp_nm": e.emp_name if e else None,
                  "dept_nm": d.dept_name if d else None, "auth_review_needed": bool(u.auth_review_needed)}
                 for u, e, d in s.execute(uq)]
        return {"head": None, "sheets": {"group": {"rows": groups}, "user": {"rows": users}}}

    def _open_group(self, s, group_seq: int) -> dict:
        g = s.get(SyUserGroup, group_seq)
        if g is None:
            raise NotFound("그룹이 없습니다.")
        members = [{"user_seq": m.user_seq} for m in s.scalars(
            select(SyUserGroupMember).where(SyUserGroupMember.group_seq == group_seq))]
        fill_user(s, members)
        members.sort(key=lambda r: ((r["dept_nm"] or ""), r["user_id"] or ""))
        head = {"group_seq": g.group_seq, "group_name": g.group_name, "user_seq": None, "user_id": None}
        return {"head": head, "sheets": {"member": {"rows": members}}}

    def _open_user(self, s, user_seq: int) -> dict:
        u = s.get(SyUser, user_seq)
        if u is None or u.is_deleted:
            raise NotFound("사용자가 없습니다.")
        mine = set(s.scalars(select(SyUserGroupMember.group_seq).where(SyUserGroupMember.user_seq == user_seq)))
        rows = [{"group_seq": g.group_seq, "sel": g.group_seq in mine, "group_name": g.group_name, "remark": g.remark}
                for g in s.scalars(select(SyUserGroup).order_by(SyUserGroup.sort_order, SyUserGroup.group_name))]
        head = {"group_seq": None, "group_name": None, "user_seq": u.user_seq, "user_id": u.user_id}
        return {"head": head, "sheets": {"ugroup": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        require_admin(ctx)
        s = ctx.session
        changed = 0
        changed += self._save_groups(s, sheets.get("group", []))
        head = head or {}
        if sheets.get("member"):
            changed += self._save_members(s, head, sheets["member"])
        user_tab = bool(head.get("user_seq")) and not head.get("group_seq")
        if user_tab:
            u = s.get(SyUser, head["user_seq"])
            if u is None or u.is_deleted:
                raise NotFound("사용자가 없습니다.")
            changed += self._save_ugroup(s, u, sheets.get("ugroup", []))
            self._clear_review(s, u, "그룹 저장")
        return {"key": ({"user_seq": head["user_seq"]} if user_tab else
                        ({"group_seq": head["group_seq"]} if head.get("group_seq") else None)),
                "message": "저장했습니다." if changed or user_tab else "바뀐 내용이 없습니다."}

    # -- 그룹 정의 --
    def _save_groups(self, s, rows: list[dict]) -> int:
        errs = Errors()
        names = {g.group_name: g.group_seq for g in s.scalars(select(SyUserGroup))}
        new_names: set[str] = set()
        todo = [(i, r) for i, r in enumerate(rows) if r.get("_state") in ("A", "U", "D")]
        for i, r in todo:
            if r["_state"] == "D":
                continue
            nm = (r.get("group_name") or "").strip()
            r["group_name"] = nm
            other = names.get(nm)
            if r["_state"] == "A" and (other is not None or nm in new_names):
                errs.add("group", i, "group_name", f"같은 이름의 그룹이 있습니다({nm}).")
            if r["_state"] == "U" and other is not None and other != r.get("group_seq"):
                errs.add("group", i, "group_name", f"같은 이름의 그룹이 있습니다({nm}).")
            new_names.add(nm)
        errs.raise_if_any()
        for i, r in todo:
            st = r["_state"]
            if st == "A":
                nxt = int(s.scalar(select(func.max(SyUserGroup.sort_order))) or 0) + 1
                g = SyUserGroup(group_name=r["group_name"], email=r.get("email"), remark=r.get("remark"),
                                allow_ext=bool(r.get("allow_ext")), is_system=False, sort_order=nxt)
                s.add(g)
                s.flush()
                auth_log(s, "추가", "그룹", target_group_seq=g.group_seq,
                         detail={"대상": "그룹 정의", "group_name": g.group_name, "allow_ext": g.allow_ext})
                continue
            g = s.get(SyUserGroup, r.get("group_seq")) if r.get("group_seq") else None
            if g is None:
                raise NotFound("이미 지워졌거나 없는 그룹입니다. 다시 조회하십시오.")
            if st == "D":
                if _is_admin_group(g):
                    raise Conflict("Administrator 그룹은 지울 수 없습니다.")  # 5.14절
                used = _refs(s, g.group_seq)
                if used:
                    raise Conflict(f"{g.group_name} 그룹에 {used}이(가) 남아 있어 지울 수 없습니다. 먼저 비우십시오.")
                auth_log(s, "삭제", "그룹", target_group_seq=g.group_seq,
                         detail={"대상": "그룹 정의", "group_name": g.group_name})
                s.delete(g)
                continue
            check_updated_at(g, r.get("updated_at"))
            if _is_admin_group(g) and r["group_name"] != g.group_name:
                raise Conflict("Administrator 그룹은 이름을 바꿀 수 없습니다.")  # 5.14절
            want_ext = bool(r.get("allow_ext"))
            if _is_admin_group(g) and want_ext:
                raise Conflict("Administrator 그룹에는 외부사원허용을 켤 수 없습니다.")
            if g.allow_ext and not want_ext:
                ext = self._external_members(s, g.group_seq)
                if ext:
                    raise Conflict(f"외부사원({ext})이 구성원이라 외부사원허용을 끌 수 없습니다.")
            changes = {}
            for f in ("group_name", "email", "remark", "allow_ext"):
                new = want_ext if f == "allow_ext" else (r.get(f) if f != "group_name" else r["group_name"])
                if new == "":
                    new = None
                if getattr(g, f) != new:
                    changes[f] = [getattr(g, f), new]
                    setattr(g, f, new)
            if changes:
                auth_log(s, "수정", "그룹", target_group_seq=g.group_seq, detail={"대상": "그룹 정의", **changes})
        s.flush()
        return len(todo)

    def _external_members(self, s, group_seq: int) -> str | None:
        from plant_common.codes import code

        q = (select(SyUser.user_id).join(SyUserGroupMember, SyUserGroupMember.user_seq == SyUser.user_seq)
             .where(SyUserGroupMember.group_seq == group_seq, SyUser.user_kind == code("2001", "외부사원", session=s)))
        return s.scalars(q).first()

    # -- 구성원 --
    def _add_member(self, s, g: SyUserGroup, u: SyUser, block: str, i: int, errs: Errors) -> bool:
        from plant_common.codes import code

        field = "user_seq" if block == "member" else "sel"
        if u.is_deleted:
            errs.add(block, i, field, "삭제된 사용자는 그룹에 넣을 수 없습니다.")
            return False
        if u.user_kind == code("2001", "외부사원", session=s) and not g.allow_ext:
            errs.add(block, i, field, f"외부사원은 외부사원허용이 켜진 그룹에만 넣을 수 있습니다({g.group_name}).")  # 5.14절
            return False
        if s.get(SyUserGroupMember, (g.group_seq, u.user_seq)) is not None:
            errs.add(block, i, field, f"{u.user_id}은(는) 이미 {g.group_name} 구성원입니다.")
            return False
        s.add(SyUserGroupMember(group_seq=g.group_seq, user_seq=u.user_seq))
        auth_log(s, "추가", "그룹구성원", target_group_seq=g.group_seq, target_user_seq=u.user_seq,
                 detail={"group_name": g.group_name, "user_id": u.user_id})
        return True

    def _remove_member(self, s, g: SyUserGroup, u: SyUser) -> None:
        m = s.get(SyUserGroupMember, (g.group_seq, u.user_seq))
        if m is None:
            return
        if _is_admin_group(g):
            ensure_admin_remains(s, u.user_seq, f"{u.user_id}을(를) 빼면")  # 5.14절
        auth_log(s, "삭제", "그룹구성원", target_group_seq=g.group_seq, target_user_seq=u.user_seq,
                 detail={"group_name": g.group_name, "user_id": u.user_id})
        s.delete(m)
        s.flush()

    def _save_members(self, s, head: dict, rows: list[dict]) -> int:
        g = s.get(SyUserGroup, head.get("group_seq")) if head.get("group_seq") else None
        if g is None:
            raise NotFound("왼쪽에서 그룹을 고르십시오.")
        errs = Errors()
        n = 0
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st not in ("A", "D"):
                continue  # 구성원 행은 추가·삭제만 있다(고치는 행이 없다)
            u = s.get(SyUser, r.get("user_seq")) if r.get("user_seq") else None
            if u is None:
                errs.add("member", i, "user_seq", "없는 사용자입니다.")
                continue
            if st == "A":
                n += self._add_member(s, g, u, "member", i, errs)
            else:
                self._remove_member(s, g, u)
                n += 1
        errs.raise_if_any()
        s.flush()
        return n

    def _save_ugroup(self, s, u: SyUser, rows: list[dict]) -> int:
        errs = Errors()
        n = 0
        for i, r in enumerate(rows):
            if r.get("_state") not in ("U", "A"):
                continue
            g = s.get(SyUserGroup, r.get("group_seq")) if r.get("group_seq") else None
            if g is None:
                errs.add("ugroup", i, "group_name", "없는 그룹입니다.")
                continue
            is_member = s.get(SyUserGroupMember, (g.group_seq, u.user_seq)) is not None
            want = bool(r.get("sel"))
            if want and not is_member:
                n += self._add_member(s, g, u, "ugroup", i, errs)
            elif is_member and not want:
                self._remove_member(s, g, u)
                n += 1
        errs.raise_if_any()
        s.flush()
        return n

    def _clear_review(self, s, u: SyUser, reason: str) -> None:
        if u.auth_review_needed:
            u.auth_review_needed = False
            account_log(s, "수정", u.user_seq, {"auth_review_needed": [True, False], "reason": reason})

    # ---------- [검토완료] ----------
    def action_review_done(self, ctx: ScreenContext, key, rows, params) -> dict:
        require_admin(ctx)
        s = ctx.session
        seqs = [r.get("user_seq") for r in rows if r.get("user_seq")] or ([key["user_seq"]] if key and key.get("user_seq") else [])
        if not seqs:
            from plant_common.errors import Invalid

            raise Invalid("검토를 마칠 사용자를 고르십시오.")
        for seq in seqs:
            u = s.get(SyUser, seq)
            if u is None or u.is_deleted:
                raise NotFound("이미 지워졌거나 없는 사용자입니다. 다시 조회하십시오.")
            self._clear_review(s, u, "검토완료")
        return {"message": f"권한검토를 마쳤습니다({len(seqs)}명)."}


_ = (code_name, fill_help)
