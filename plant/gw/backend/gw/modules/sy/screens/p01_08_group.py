"""01-08 권한그룹관리 (그룹웨어 01 5.8절, 3.5절, 8.5절, 개요 8절) — 탭 둘(그룹별·사용자별), 탭마다 왼쪽 목록이 다르다(규격 2.5절).

- [그룹별]: 왼쪽 시트 `group`(권한그룹, 고칠 수 있다). 행을 고르면 `key={group_seq}`, `from="group"`으로 다시 조회해 오른쪽 시트 `member`(구성원)를 준다.
  `GENERAL`은 자동 구성원이라 행을 두지 않고 계정이 있는 재직 내부사원 모두를 읽기로 보이며 고칠 수 없다(409).
- [사용자별]: 왼쪽 시트 `user`(계정이 있는 사원, 읽기 전용), 오른쪽 시트 `ugroup`(모든 그룹, 선택 칸 = 구성원 여부). 행을 고르면 `key={user_seq}`, `from="user"`.
  그룹을 새로 켤 때는 추가 사유가 필요해 이 탭 시트에 `추가 사유` 칸을 더했다(설계서 5.8절은 이 탭의 칸을 적지 않았다).
- 머리는 두 탭이 같이 쓴다(그룹별이면 `group_seq`, 사용자별이면 `user_seq`). 저장 요청은 머리와 시트 이름으로 어느 탭인지 안다.
- 규칙은 `admin_services.py`: 시스템 그룹 넷은 지우거나 이름을 바꿀 수 없다, 함께 들 수 없는 그룹(`AUDIT` ↔ `SYSADMIN`·`APPRADMIN`), 자기 자신을 넣거나 뺄 수 없다,
  `SYSADMIN`의 마지막 사람을 뺄 수 없다, 퇴직·휴직 사원과 외부직원은 넣을 수 없다. 관리 그룹 셋의 구성원 변경은 `SY-AUTH-ADMIN`을 보안감사에 보낸다.
  모든 변경은 권한 변경 기록(`그룹`·`그룹구성원`)에 남는다. 결재관리자와 시스템관리자의 겸직은 저장 응답 메시지에 경고로 보인다.
- 기능권한 `SY.AUTH.GRANT`가 있어야 저장한다(8.2절). 화면 권한: `SYSADMIN`만 연다(5.8절. 8.1절 `사용자·권한` 묶음의 `AUDIT`은 읽기).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Errors, Forbidden, Invalid
from plant_common.screen import F, Head, Layout, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ...og.models import OgDept, OgEmp
from .. import admin_services as adm
from ..models import SyUser, SyUserGroup, SyUserGroupMember
from ..services import code_name, group_members, has_func, member_groups

GROUP_COLS = [
    F("group_seq", "그룹", "int", hidden=True),
    F("group_cd", "그룹코드", required=True, key_edit=True, width=110),
    F("group_name", "그룹명", required=True, width=140),
    F("mfa_required", "2단계 인증 필수", "check", width=100),
    F("exclusive_with", "함께 들 수 없는 그룹", readonly=True, width=150),
    F("is_system", "시스템", "check", readonly=True, width=60),
    F("is_auto", "자동 구성원", "check", readonly=True, width=80),
    F("sort_order", "순서", "int", width=60),
    F("remark", "비고", width=200),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
MEMBER_COLS = [
    F("user_seq", "계정", "int", hidden=True),
    F("emp_seq", "사번", "help", help="sy_emp", required=True, key_edit=True, width=100),
    F("emp_name", "이름", readonly=True, width=90),
    F("dept_nm", "부서", readonly=True, width=130),
    F("duty_nm", "직책", readonly=True, width=70),
    F("reason", "추가 사유", required=True, width=220),
    F("added_by_nm", "추가한 사람", readonly=True, width=100),
    F("added_at", "추가일시", "datetime", readonly=True, width=140),
]
USER_COLS = [
    F("user_seq", "계정", "int", hidden=True),
    F("emp_no", "사번", readonly=True, width=90),
    F("emp_name", "이름", readonly=True, width=90),
    F("dept_nm", "부서", readonly=True, width=130),
    F("duty_nm", "직책", readonly=True, width=70),
]
UGROUP_COLS = [
    F("group_seq", "그룹", "int", hidden=True),
    F("sel", "선택", "check", width=50),
    F("group_cd", "그룹코드", readonly=True, width=110),
    F("group_name", "그룹명", readonly=True, width=140),
    F("reason", "추가 사유", width=220),
]
LIMIT = 2000


@screen("01-08")
class GroupScreen(Screen):
    module = "sy"
    name = "권한그룹관리"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    layout = Layout(left=["group"], left_width=420)
    cond = [
        F("group_name", "그룹명", tab="g"),
        F("emp_name", "이름", tab="u"),
        F("emp_no", "사번", tab="u"),
    ]
    head = Head(key=["group_seq"], fields=[
        F("group_seq", "그룹", "int", hidden=True),
        F("group_cd", "그룹코드", readonly=True),
        F("user_seq", "계정", "int", hidden=True),
        F("user_id", "사용자ID", readonly=True),
    ])
    tabs = [
        Tab(id="g", label="그룹별", blocks=["member"], left=["group"]),
        Tab(id="u", label="사용자별", blocks=["ugroup"], left=["user"]),
    ]
    sheets = [
        Sheet(id="group", label="권한그룹", key=["group_seq"], columns=GROUP_COLS, select_query=True),
        Sheet(id="member", label="구성원", key=["user_seq"], columns=MEMBER_COLS),
        Sheet(id="user", label="사원", key=["user_seq"], columns=USER_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="ugroup", label="그룹", key=["group_seq"], columns=UGROUP_COLS, row_add=False, row_delete=False),
    ]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and (ctx.query_from == "user" or "user_seq" in key):
            return self._open_user(s, adm.get_user(s, key["user_seq"]))
        if key:
            g = s.get(SyUserGroup, int(key["group_seq"]))
            if g is None:
                raise adm.NotFound("권한그룹이 없습니다. 다시 조회하십시오.")
            return self._open_group(s, g)
        gq = select(SyUserGroup).order_by(SyUserGroup.sort_order, SyUserGroup.group_seq)
        if cond.get("group_name"):
            gq = gq.where(SyUserGroup.group_name.contains(cond["group_name"].strip()))
        groups = [{**{c.name: getattr(g, c.name, None) for c in GROUP_COLS}, "mfa_required": bool(g.mfa_required),
                   "exclusive_with": g.exclusive_with} for g in s.scalars(gq)]
        depts = {d.dept_cd: d.dept_name for d in s.scalars(select(OgDept))}
        uq = (select(SyUser, OgEmp).join(OgEmp, OgEmp.emp_seq == SyUser.emp_seq).where(SyUser.can_login == True)  # noqa: E712
              .order_by(OgEmp.emp_no))
        if cond.get("emp_name"):
            uq = uq.where(OgEmp.emp_name.contains(cond["emp_name"].strip()))
        if cond.get("emp_no"):
            uq = uq.where(OgEmp.emp_no.contains(cond["emp_no"].strip()))
        users = [{"user_seq": u.user_seq, "emp_no": e.emp_no, "emp_name": e.emp_name, "dept_nm": depts.get(e.dept_cd) or e.dept_cd,
                  "duty_nm": code_name(e.duty_cd) if e.duty_cd else None} for u, e in s.execute(uq.limit(LIMIT))]
        return {"head": None, "sheets": {"group": {"rows": groups}, "user": {"rows": users}, "member": {"rows": []},
                                         "ugroup": {"rows": []}}}

    def _open_group(self, s, g: SyUserGroup) -> dict:
        depts = {d.dept_cd: d.dept_name for d in s.scalars(select(OgDept))}
        rows = []
        if g.is_auto:  # 자동 구성원: 행이 없고 판정 때 넣는다. 읽기로만 보인다
            for useq in group_members(g.group_cd, session=s):
                u = s.get(SyUser, useq)
                rows.append(self._member_row(s, u, None, depts))
        else:
            for m in s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.group_seq == g.group_seq)
                               .order_by(SyUserGroupMember.created_at, SyUserGroupMember.user_seq)):
                rows.append(self._member_row(s, s.get(SyUser, m.user_seq), m, depts))
        return {"head": {"group_seq": g.group_seq, "group_cd": g.group_cd, "user_seq": None, "user_id": None},
                "sheets": {"member": {"rows": rows}}}

    @staticmethod
    def _member_row(s, u: SyUser, m: SyUserGroupMember | None, depts: dict) -> dict:
        e = adm.emp_of(s, u)
        by = s.get(SyUser, m.created_by) if m is not None and m.created_by else None
        return {"user_seq": u.user_seq, "emp_seq": e.emp_seq if e else None, "emp_no": e.emp_no if e else u.user_id,
                "emp_nm": e.emp_name if e else adm.person_name(s, u), "emp_name": e.emp_name if e else adm.person_name(s, u),
                "dept_nm": (depts.get(e.dept_cd) or e.dept_cd) if e else None,
                "duty_nm": code_name(e.duty_cd) if e and e.duty_cd else None,
                "reason": m.reason if m is not None else "(자동 구성원)",
                "added_by_nm": adm.person_name(s, by) if by else None, "added_at": m.created_at if m is not None else None}

    def _open_user(self, s, u: SyUser) -> dict:
        have = {g.group_seq for g in member_groups(s, u)}
        reasons = {m.group_seq: m for m in s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.user_seq == u.user_seq))}
        rows = [{"group_seq": g.group_seq, "sel": g.group_seq in have, "group_cd": g.group_cd, "group_name": g.group_name,
                 "reason": reasons[g.group_seq].reason if g.group_seq in reasons else ("(자동 구성원)" if g.is_auto else None)}
                for g in s.scalars(select(SyUserGroup).order_by(SyUserGroup.sort_order, SyUserGroup.group_seq))]
        return {"head": {"group_seq": None, "group_cd": None, "user_seq": u.user_seq, "user_id": u.user_id},
                "sheets": {"ugroup": {"rows": rows}}}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        if not has_func(ctx.user, "SY.AUTH.GRANT", session=s):
            raise Forbidden("권한그룹을 바꿀 권한(SY.AUTH.GRANT)이 없습니다.")
        head = head or {}
        errs = Errors()
        warns: list[str] = []
        n = 0
        for i, r in enumerate(sheets.get("group", [])):
            st = r.get("_state")
            try:
                if st == "A":
                    adm.create_group(s, r)
                    n += 1
                elif st in ("U", "D"):
                    g = s.get(SyUserGroup, r.get("group_seq"))
                    if g is None:
                        raise adm.bad("group_cd", "이미 지워졌거나 없는 그룹입니다. 다시 조회하십시오.")
                    if st == "D":
                        adm.delete_group(s, g)
                        n += 1
                    else:
                        check_updated_at(g, r.get("updated_at"))
                        n += int(adm.update_group(s, g, r))
            except Invalid as e:
                errs.items.extend(adm.rowed(e, "group", i))
        members = [r for r in sheets.get("member", []) if r.get("_state") in ("A", "U", "D")]
        if members:
            g = s.get(SyUserGroup, int(head["group_seq"])) if head.get("group_seq") else None
            if g is None:
                raise Invalid("구성원을 저장할 그룹을 고르십시오.")
            for i, r in enumerate(sheets.get("member", [])):
                st = r.get("_state")
                if st not in ("A", "U", "D"):
                    continue
                try:
                    if st == "A":
                        emp = s.get(OgEmp, int(r["emp_seq"])) if r.get("emp_seq") else None
                        warns += adm.add_member(s, g, emp, r.get("reason"))
                        n += 1
                    elif st == "D":
                        adm.remove_member(s, g, int(r.get("user_seq") or 0))
                        n += 1
                    else:
                        n += int(adm.update_member_reason(s, g, int(r.get("user_seq") or 0), r.get("reason")))
                except Invalid as e:
                    errs.items.extend(adm.rowed(e, "member", i))
        ug = [r for r in sheets.get("ugroup", []) if r.get("_state") == "U"]
        if ug:
            u = adm.get_user(s, head.get("user_seq"))
            emp = adm.emp_of(s, u)
            for i, r in enumerate(sheets.get("ugroup", [])):
                if r.get("_state") != "U":
                    continue
                try:
                    g = s.get(SyUserGroup, int(r["group_seq"]))
                    if g is None:
                        raise adm.bad("group_name", "없는 그룹입니다. 다시 조회하십시오.")
                    held = s.get(SyUserGroupMember, (g.group_seq, u.user_seq)) is not None
                    want = bool(r.get("sel"))
                    if g.is_auto:
                        if not want:
                            raise adm.Conflict(f"{g.group_name}은(는) 자동 구성원 그룹이라 구성원을 고칠 수 없습니다.")
                    elif want and not held:
                        warns += adm.add_member(s, g, emp, r.get("reason"))
                        n += 1
                    elif not want and held:
                        adm.remove_member(s, g, u.user_seq)
                        n += 1
                except Invalid as e:
                    errs.items.extend(adm.rowed(e, "ugroup", i))
        errs.raise_if_any()
        msg = f"저장했습니다({n}건)."
        if warns:
            msg += " 경고: " + " ".join(dict.fromkeys(warns))
        return {"key": None, "message": msg}
