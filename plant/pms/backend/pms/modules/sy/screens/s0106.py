"""01-06 권한그룹 관리 (설계서 01 5.6절, 8.1·8.5·8.6절) — 왼쪽 그룹 표 + 오른쪽 탭 `구성원` / `메뉴 권한`.

- 왼쪽 시트 `groups`(`select_query`): 그룹코드·그룹명·조회범위·대외비 엑셀 허용·협력업체 허용·구성원 수·시스템(회색)·사용·순서·비고. `key` 없는 조회는 이 시트만,
  행을 고르면 `key={group_seq}`로 오른쪽 `members`·`menus`만 준다. 새 그룹은 이 시트에 행을 더해 저장한다(`그룹 추가`). 삭제는 행 삭제 뒤 저장한다.
- 탭 `구성원`: 사번·이름·부서·직급·사용자구분·들어온 방식(자동·수동)·등록일·등록자. 버튼 `추가`(사용자 선택 창 = 코드도움 `user`로 한 명)·`빼기`(고른 행).
  넣고 빼는 규칙과 감사 기록(`권한그룹구성원변경`), `SYSADMIN`·`AUDIT` 구성원 변경 알림, 자기 자신·마지막 한 명 보호는 `s0104.change_groups`가 한다(01-04D와 같은 함수).
- 탭 `메뉴 권한`: 메뉴 트리(1단계 > 2단계)와 체크. 01-07과 같은 자료(`sy_menu_auth`)이고 같은 규칙(`admin.set_menu_auth`)을 지킨다.
- 규칙: 1 시스템 그룹은 지우거나 그룹코드를 바꿀 수 없고 이름·비고·순서만 고친다 / 2 `협력업체 허용`이 꺼진 그룹에 협력업체를 넣을 수 없다, `PARTNER`에는 협력업체만 /
  3·4 대외비 엑셀 허용을 켜거나 조회범위를 `전사`로 만들 때는 사유(열 `변경 사유`)가 필요하고 `SY-ADMIN-CHANGE`가 보안감사 그룹에 간다 /
  5 `자동`으로 들어온 구성원을 빼면 동기화가 다시 넣지 않는다(동기화는 계정을 처음 만들 때만 넣는다) / 6 감사 기록 `권한그룹변경`·`권한그룹구성원변경`.
  권한은 요청마다 DB에서 읽으므로 다음 요청부터 바로 적용된다.
- 구성원이 있는 그룹은 지울 수 없다(구성원 행이 그룹을 가리킨다). 설계서에 없어 12절에 적었다.
"""

from __future__ import annotations

import re

from sqlalchemy import func, select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.screen import Action, F, Layout, ScreenContext, Sheet, Tab, check_updated_at, screen

from ....screenbase import PmsScreen
from ..admin import INDENT, check_cell_state, granted_pairs, menu_tree, notify_admin_change_text, set_menu_auth
from ..models import SyDept, SyMenu, SyMenuAuth, SyRoleGroup, SyRoleGroupMember, SyUser
from ..services import audit
from .s0104 import change_groups

GROUP_COLS = [
    F("group_seq", "권한그룹", "int", hidden=True),
    F("group_cd", "그룹코드", required=True, key_edit=True, width=100),
    F("group_name", "그룹명", required=True, width=130),
    F("scope_cd", "조회범위", "code", major="1011", required=True, width=100),
    F("secret_excel_yn", "대외비 엑셀 허용", "check", width=100),
    F("partner_allowed_yn", "협력업체 허용", "check", width=90),
    F("member_cnt", "구성원 수", "int", readonly=True, width=70),
    F("is_system", "시스템", "check", readonly=True, width=60),
    F("use_yn", "사용", "check", default=True, width=50),
    F("sort_no", "순서", "int", width=50),
    F("remark", "비고", width=180),
    F("reason", "변경 사유", width=200),  # 대외비 엑셀 허용·전사 범위를 켤 때 입력한다. 저장하지 않고 감사 기록의 사유로만 간다
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
MEMBER_COLS = [
    F("group_seq", "권한그룹", "int", hidden=True),
    F("user_seq", "사용자", "int", hidden=True),
    F("emp_no", "사번", readonly=True, width=80),
    F("user_name", "이름", readonly=True, width=90),
    F("dept_name", "부서", readonly=True, width=120),
    F("grade_cd", "직급", "code", major="1003", readonly=True, width=70),
    F("user_kind_cd", "사용자구분", "code", major="1005", readonly=True, width=80),
    F("how", "들어온 방식", readonly=True, width=80),
    F("created_at", "등록일", "datetime", readonly=True, width=140),
    F("created_by_nm", "등록자", readonly=True, width=90),
]
MENU_COLS = [
    F("group_seq", "권한그룹", "int", hidden=True),
    F("menu_seq", "메뉴", "int", hidden=True),
    F("level", "단계", "int", hidden=True),
    F("tree_name", "메뉴", readonly=True, width=240),
    F("menu_cd", "메뉴코드", readonly=True, width=80),
    F("granted", "사용", "check", width=60),
]
CODE_RE = re.compile(r"^[A-Za-z0-9_-]{2,20}$")
SYSTEM_LOCKED = ("scope_cd", "secret_excel_yn", "partner_allowed_yn", "use_yn")  # 규칙 1: 시스템 그룹은 이름·비고·순서만


def _actor(ctx: ScreenContext) -> str:
    return ctx.user.user_name or ctx.user.user_id


def _same(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    return (a or None) == (b or None)


def _scope_all(cd: str | None) -> bool:
    return code_name(cd) == "전사"


@screen("01-06")
class GroupScreen(PmsScreen):
    module = "sy"
    menu_cd = "SET03"
    in_menu = True
    name = "권한그룹 관리"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    layout = Layout(left=["groups"], left_width=620)
    tabs = [Tab(id="members", label="구성원", blocks=["members"]), Tab(id="menus", label="메뉴 권한", blocks=["menus"])]
    sheets = [
        Sheet(id="groups", label="권한그룹", key=["group_seq"], columns=GROUP_COLS, select_query=True),
        Sheet(id="members", label="구성원", key=["group_seq", "user_seq"], columns=MEMBER_COLS, editable=False, row_add=False,
              row_delete=False),
        Sheet(id="menus", label="메뉴 권한", key=["group_seq", "menu_seq"], columns=MENU_COLS, editable=True, row_add=False,
              row_delete=False),
    ]
    actions = [
        Action(id="add_member", label="추가", need="rw", scope="doc",
               params=[F("user_seq", "사용자", "help", help="user", required=True)]),
        Action(id="remove_member", label="빼기", need="rw", scope="rows", ask="고른 구성원을 이 그룹에서 뺍니다. 계속하시겠습니까?"),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            counts = dict(s.execute(
                select(SyRoleGroupMember.group_seq, func.count()).join(SyUser, SyUser.user_seq == SyRoleGroupMember.user_seq)
                .where(SyUser.is_deleted == False).group_by(SyRoleGroupMember.group_seq)).all())  # noqa: E712
            rows = []
            for g in s.scalars(select(SyRoleGroup).order_by(SyRoleGroup.sort_no, SyRoleGroup.group_seq)):
                r = {c.name: getattr(g, c.name, None) for c in GROUP_COLS if c.name not in ("member_cnt", "reason")}
                r.update(member_cnt=counts.get(g.group_seq, 0), reason=None)
                rows.append(r)
            return {"head": None, "sheets": {"groups": {"rows": rows}}}
        g = s.get(SyRoleGroup, int(key.get("group_seq") or 0))
        if g is None:
            raise NotFound("권한그룹이 없습니다.")
        return {"head": None, "sheets": {"members": {"rows": self._members(s, g)}, "menus": {"rows": self._menus(s, g)}}}

    def _members(self, s, g: SyRoleGroup) -> list[dict]:
        names = {u.user_seq: u.user_name for u in s.scalars(select(SyUser))}
        out = []
        for m, u, d in s.execute(
                select(SyRoleGroupMember, SyUser, SyDept.dept_name).join(SyUser, SyUser.user_seq == SyRoleGroupMember.user_seq)
                .outerjoin(SyDept, SyDept.dept_seq == SyUser.dept_seq)
                .where(SyRoleGroupMember.group_seq == g.group_seq, SyUser.is_deleted == False)  # noqa: E712
                .order_by(SyUser.emp_no, SyUser.login_id)).all():
            out.append({"group_seq": g.group_seq, "user_seq": u.user_seq, "emp_no": u.emp_no, "user_name": u.user_name,
                        "dept_name": d, "grade_cd": u.grade_cd, "user_kind_cd": u.user_kind_cd,
                        "how": "자동" if m.auto_yn else "수동", "created_at": m.created_at,
                        "created_by_nm": names.get(m.created_by) if m.created_by else None})
        return out

    def _menus(self, s, g: SyRoleGroup) -> list[dict]:
        have = granted_pairs(s)
        out = []
        for m, level in menu_tree(s):
            if level == 1:
                granted = None  # 1단계 행에는 체크가 없다(5.7절 규칙 4)
            else:
                fixed = check_cell_state(s, g, m)
                granted = fixed if fixed is not None else (m.menu_seq, g.group_seq) in have
            out.append({"group_seq": g.group_seq, "menu_seq": m.menu_seq, "level": level, "tree_name": INDENT * (level - 1) + m.menu_name,
                        "menu_cd": m.menu_cd, "granted": granted})
        return out

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        actor = _actor(ctx)
        notes: list[str] = []
        errs = Errors()
        rows = [(i, r) for i, r in enumerate(sheets.get("groups", [])) if r.get("_state") in ("A", "U", "D")]
        for i, r in rows:  # 추가·수정을 먼저, 삭제는 마지막(같은 요청의 구성원 계산이 흐트러지지 않게)
            if r["_state"] == "A":
                notes.append(self._add(s, r, i, errs, actor))
            elif r["_state"] == "U":
                note = self._update(s, r, i, errs, actor)
                if note:
                    notes.append(note)
        errs.raise_if_any()
        for _, r in rows:
            if r["_state"] == "D":
                notes.append(self._delete(s, r))
        key = None
        for r in sheets.get("menus", []):
            if r.get("_state") not in ("U",):
                if r.get("_state") in ("A", "D"):
                    raise Conflict("메뉴를 새로 만들거나 지울 수 없습니다.")
                continue
            g = s.get(SyRoleGroup, int(r.get("group_seq") or 0))
            m = s.get(SyMenu, int(r.get("menu_seq") or 0))
            if g is None or m is None:
                raise NotFound("권한그룹이나 메뉴가 없습니다. 다시 조회하십시오.")
            if m.up_menu_seq is None:
                if r.get("granted"):
                    raise Conflict(f"'{m.menu_name}'은(는) 1단계 메뉴라 권한을 줄 수 없습니다. 하위 메뉴에 주십시오.")
                continue
            if set_menu_auth(s, g, m, bool(r.get("granted"))):
                notes.append(f"{g.group_cd} / {m.menu_cd} 메뉴 권한")
            key = {"group_seq": g.group_seq}
        return {"key": key, "message": ("저장했습니다. " + ", ".join(notes)) if notes else "바뀐 내용이 없습니다."}

    def _flags(self, r: dict) -> dict:
        return {"secret_excel_yn": bool(r.get("secret_excel_yn")), "partner_allowed_yn": bool(r.get("partner_allowed_yn"))}

    def _add(self, s, r: dict, i: int, errs: Errors, actor: str) -> str:
        cd = (r.get("group_cd") or "").strip()
        if not CODE_RE.match(cd):
            errs.add("groups", i, "group_cd", "그룹코드는 영문·숫자·`_`·`-` 2~20자입니다.")
        elif s.scalars(select(SyRoleGroup.group_seq).where(func.upper(SyRoleGroup.group_cd) == cd.upper())).first() is not None:
            errs.add("groups", i, "group_cd", f"이미 있는 그룹코드입니다({cd}).")
        reason = (r.get("reason") or "").strip()
        sensitive = self._sensitive(None, r)
        if sensitive and not reason:
            errs.add("groups", i, "reason", f"{', '.join(sensitive)}은(는) 사유를 입력해야 켤 수 있습니다.")
        if errs:
            return ""
        nxt = s.scalar(select(func.max(SyRoleGroup.sort_no))) or 0
        g = SyRoleGroup(group_cd=cd, group_name=(r.get("group_name") or "").strip(), scope_cd=r["scope_cd"], is_system=False,
                        use_yn=bool(r.get("use_yn", True)), sort_no=r.get("sort_no") if r.get("sort_no") is not None else nxt + 1,
                        remark=(r.get("remark") or None), **self._flags(r))
        s.add(g)
        s.flush()
        audit("권한그룹변경", "sy_role_group", g.group_seq, g.group_cd, None,
              {"action": "추가", "group_name": g.group_name, "scope": code_name(g.scope_cd), **self._flags(r)}, reason or None, session=s)
        for what in sensitive:
            notify_admin_change_text(s, what, f"새 그룹 {g.group_cd}({g.group_name})", actor)
        return f"{g.group_cd} 추가"

    def _sensitive(self, g: SyRoleGroup | None, r: dict) -> list[str]:
        """사유와 알림이 필요한 변경(5.6절 규칙 3·4): 대외비 엑셀 허용을 켜는 것, 조회범위를 `전사`로 만드는 것."""
        out = []
        if r.get("secret_excel_yn") and not (g and g.secret_excel_yn):
            out.append("대외비 엑셀 허용")
        if _scope_all(r.get("scope_cd")) and not (g and _scope_all(g.scope_cd)):
            out.append("조회범위 전사")
        return out

    def _update(self, s, r: dict, i: int, errs: Errors, actor: str) -> str | None:
        g = s.get(SyRoleGroup, int(r.get("group_seq") or 0))
        if g is None:
            raise NotFound("이미 지워진 권한그룹입니다. 다시 조회하십시오.")
        check_updated_at(g, r.get("updated_at"))
        if (r.get("group_cd") or g.group_cd).strip() != g.group_cd:
            raise Conflict("그룹코드는 바꿀 수 없습니다." + (" 시스템 그룹입니다." if g.is_system else ""))
        want = {"group_name": (r.get("group_name") or "").strip() or g.group_name, "scope_cd": r.get("scope_cd") or g.scope_cd,
                "secret_excel_yn": bool(r.get("secret_excel_yn")), "partner_allowed_yn": bool(r.get("partner_allowed_yn")),
                "use_yn": bool(r.get("use_yn")), "sort_no": r["sort_no"] if r.get("sort_no") is not None else g.sort_no,
                "remark": r.get("remark") or None}
        diff = {k: (getattr(g, k), v) for k, v in want.items() if not _same(getattr(g, k), v)}
        if not diff:
            return None
        if g.is_system:
            locked = [k for k in diff if k in SYSTEM_LOCKED]
            if locked:
                raise Conflict(f"시스템 그룹({g.group_cd})은 이름·비고·순서만 고칠 수 있습니다.")
        if "partner_allowed_yn" in diff and not want["partner_allowed_yn"]:
            partners = s.scalar(select(func.count()).select_from(SyRoleGroupMember).join(SyUser, SyUser.user_seq == SyRoleGroupMember.user_seq)
                                .where(SyRoleGroupMember.group_seq == g.group_seq, SyUser.user_kind_cd == code("1005", "협력업체", session=s)))
            if partners:
                raise Conflict(f"협력업체 구성원이 {partners}명 있어 협력업체 허용을 끌 수 없습니다. 먼저 빼십시오.")
        reason = (r.get("reason") or "").strip()
        sensitive = self._sensitive(g, {**want})
        if sensitive and not reason:
            errs.add("groups", i, "reason", f"{', '.join(sensitive)}은(는) 사유를 입력해야 켤 수 있습니다.")
            return None
        before = {k: (code_name(v[0]) if k == "scope_cd" else v[0]) for k, v in diff.items()}
        after = {k: (code_name(v[1]) if k == "scope_cd" else v[1]) for k, v in diff.items()}
        for k, (_, new) in diff.items():
            setattr(g, k, new)
        s.flush()
        audit("권한그룹변경", "sy_role_group", g.group_seq, g.group_cd, before, after, reason or None, session=s)
        for what in sensitive:
            notify_admin_change_text(s, what, f"{g.group_cd}({g.group_name})", actor)
        return f"{g.group_cd} 수정"

    def _delete(self, s, r: dict) -> str:
        g = s.get(SyRoleGroup, int(r.get("group_seq") or 0))
        if g is None:
            raise NotFound("이미 지워진 권한그룹입니다. 다시 조회하십시오.")
        if g.is_system:
            raise Conflict(f"시스템 그룹({g.group_cd})은 지울 수 없습니다.")
        members = s.scalar(select(func.count()).select_from(SyRoleGroupMember).where(SyRoleGroupMember.group_seq == g.group_seq))
        if members:
            raise Conflict(f"구성원이 {members}명 있는 그룹은 지울 수 없습니다. 먼저 구성원을 빼거나 사용을 끄십시오.")
        for a in s.scalars(select(SyMenuAuth).where(SyMenuAuth.group_seq == g.group_seq)):
            s.delete(a)
        s.delete(g)
        s.flush()
        audit("권한그룹변경", "sy_role_group", g.group_seq, g.group_cd, {"group_name": g.group_name}, {"action": "삭제"}, session=s)
        return f"{g.group_cd} 삭제"

    # ---------- 구성원 ----------
    def action_add_member(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        g = s.get(SyRoleGroup, int((key or {}).get("group_seq") or 0))
        if g is None:
            raise Invalid("왼쪽에서 권한그룹을 먼저 고르십시오.")
        u = s.get(SyUser, int(params.get("user_seq") or 0))
        if u is None or u.is_deleted:
            raise NotFound("없는 사용자입니다.")
        if s.get(SyRoleGroupMember, (g.group_seq, u.user_seq)) is not None:
            raise Conflict(f"{u.user_name}님은 이미 '{g.group_name}' 그룹의 구성원입니다.")
        change_groups(s, u, {g.group_seq: True}, actor_seq=ctx.user.user_seq, actor_name=_actor(ctx))
        return {"message": f"{u.user_name}님을 '{g.group_name}' 그룹에 넣었습니다. 다음 요청부터 권한이 적용됩니다."}

    def action_remove_member(self, ctx: ScreenContext, key, rows: list[dict], params) -> dict:
        s = ctx.session
        if not rows:
            raise Invalid("뺄 구성원을 고르십시오.")
        pairs = []
        for r in rows:
            g = s.get(SyRoleGroup, int(r.get("group_seq") or 0))
            u = s.get(SyUser, int(r.get("user_seq") or 0))
            if g is None or u is None:
                raise NotFound("이미 없는 구성원이 있습니다. 다시 조회하십시오.")
            pairs.append((g, u))
        for g, u in pairs:  # 하나라도 어기면 `Conflict`로 트랜잭션 전체가 되돌려진다
            change_groups(s, u, {g.group_seq: False}, actor_seq=ctx.user.user_seq, actor_name=_actor(ctx))
        return {"message": f"{len(pairs)}명을 뺐습니다. 다음 요청부터 권한이 적용됩니다."}
