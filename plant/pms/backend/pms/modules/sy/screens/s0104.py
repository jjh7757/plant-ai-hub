"""01-04 사용자 관리 (설계서 01 5.4절, 4.2·4.3절, 7.5절, 8.6절) — 목록 + 처리 버튼 넷.

- 조회조건: 사업부, 부서(하위 포함), 사용자구분, 계정상태, 재직구분, 권한그룹(그룹코드·이름 일부). 건수 배지는 계정상태·권한 검토·부서 미확인·전체로
  (배지를 누르면 `acct_status_cd`·`role_review`·`no_dept` 조건이 덮여 다시 조회된다. 뒤의 둘은 접는 추가조회조건이다).
  배지의 건수는 계정상태·플래그 조건을 뺀 나머지 조건에 맞는 사람 전체를 센 것이다.
- 열은 모두 읽기 전용이다(사번·이름·부서·직급·직책·고용형태·재직구분·이메일은 ERP가 원천이라 이 화면은 고치지 않는다. 규칙 1).
  바꿀 수 있는 것은 아래 버튼이 하는 계정상태와 상세 창(01-04D)의 권한그룹뿐이다.
- 규칙(5.4절): 2 비밀번호 초기화, 3 계정 중지·사용, 4 권한 검토 완료, 5 부서 미확인, 6·7 감사 기록과 `SY-ADMIN-CHANGE`는 서버가 지킨다.
  여러 명을 고르면 모두 지킬 수 있을 때만 처리한다(하나라도 안 되면 아무도 바꾸지 않고 이유를 알린다).
- 권한그룹 구성원을 바꾸는 `change_groups`는 상세 창(`s0104d.py`)도 쓴다.
"""

from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.screen import Action, F, Jump, ScreenContext, Sheet, screen

from ....screenbase import Badge, PmsScreen
from ..login import is_login_account
from ..models import SyBizUnit, SyDept, SyRoleGroup, SyRoleGroupMember, SyUser
from ..org import dept_tree_down
from ..org_sync import notify_admin_change, send_temp_password
from ..services import audit, end_sessions

COLS = [
    F("user_seq", "사용자", "int", hidden=True),
    F("sel", "선택", "check"),
    F("emp_no", "사번", readonly=True, width=80),
    F("user_name", "이름", readonly=True, width=80),
    F("dept_name", "부서", readonly=True, width=110),
    F("biz_unit_name", "사업부", readonly=True, width=90),
    F("grade_cd", "직급", "code", major="1003", readonly=True, width=70),
    F("duty_cd", "직책", "code", major="1004", readonly=True, width=70),
    F("emp_type_cd", "고용형태", "code", major="1002", readonly=True, width=80),
    F("user_kind_cd", "사용자구분", "code", major="1005", readonly=True, width=80),
    F("partner_name", "소속업체", readonly=True, width=120),
    F("emp_status_cd", "재직구분", "code", major="1001", readonly=True, width=70),
    F("acct_status_cd", "계정상태", "code", major="1006", readonly=True, width=70),
    F("stop_reason_cd", "중지사유", "code", major="1016", readonly=True, width=70),
    F("groups", "권한그룹", readonly=True, width=160),
    F("email", "이메일", readonly=True, width=170),
    F("last_login_at", "최종접속일", "datetime", readonly=True, width=140),
    F("sync_changed_at", "동기화일시", "datetime", readonly=True, width=140),
    F("role_review_yn", "권한 검토", "check", readonly=True, width=70),
]


# ---------------------------------------------------------------- 공통 처리 (상세 창도 쓴다)


def acct(name: str) -> str:
    return code("1006", name)


def active_sysadmins_except(s: Session, user_seq: int) -> int:
    """계정이 `사용`인 `SYSADMIN` 구성원 수(그 사람 빼고)."""
    return len(s.scalars(
        select(SyUser.user_seq).join(SyRoleGroupMember, SyRoleGroupMember.user_seq == SyUser.user_seq)
        .join(SyRoleGroup, SyRoleGroup.group_seq == SyRoleGroupMember.group_seq)
        .where(SyRoleGroup.group_cd == "SYSADMIN", SyUser.user_seq != user_seq, SyUser.is_deleted == False,  # noqa: E712
               SyUser.acct_status_cd == acct("사용"))).all())


def is_sysadmin(s: Session, user_seq: int) -> bool:
    return s.scalars(select(SyRoleGroupMember.user_seq).join(SyRoleGroup, SyRoleGroup.group_seq == SyRoleGroupMember.group_seq)
                     .where(SyRoleGroup.group_cd == "SYSADMIN", SyRoleGroupMember.user_seq == user_seq)).first() is not None


def change_groups(s: Session, user: SyUser, wanted: dict[int, bool], *, actor_seq: int | None, actor_name: str) -> list[str]:
    """권한그룹 구성원을 `{group_seq: 소속 여부}`대로 바꾼다. 바뀐 내용(문장)을 돌려준다.

    규칙(5.4절 6·7, 5.6절 2): 협력업체 사용자는 `협력업체 허용`이 켜진 그룹에만 들 수 있고 `PARTNER`에는 협력업체만 든다.
    자기 자신을 `SYSADMIN`에서 뺄 수 없고 마지막 한 명(계정이 `사용`인 `SYSADMIN`)도 뺄 수 없다. 바뀔 때마다 감사 기록(`권한그룹구성원변경`),
    `SYSADMIN`·`AUDIT`이면 `SY-ADMIN-CHANGE`를 보안감사 그룹에 보낸다. 하나라도 어기면 `Conflict`(아무것도 바뀌지 않는다).
    """
    changes: list[str] = []
    partner = code_name(user.user_kind_cd) == "협력업체"
    label = f"{user.user_name}({user.login_id})"
    for gseq, want in wanted.items():
        g = s.get(SyRoleGroup, gseq)
        if g is None:
            raise NotFound(f"권한그룹({gseq})이 없습니다.")
        cur = s.get(SyRoleGroupMember, (gseq, user.user_seq))
        if want and cur is None:
            if partner and not g.partner_allowed_yn:
                raise Conflict(f"'{g.group_name}' 그룹에는 협력업체 사용자를 넣을 수 없습니다.")
            if g.group_cd == "PARTNER" and not partner:
                raise Conflict("'협력업체' 그룹에는 협력업체 사용자만 넣을 수 있습니다.")
            if not is_login_account(user):
                raise Conflict("시스템 계정은 권한그룹에 넣을 수 없습니다.")
            s.add(SyRoleGroupMember(group_seq=gseq, user_seq=user.user_seq, auto_yn=False))
            s.flush()
            audit("권한그룹구성원변경", "sy_role_group_member", user.user_seq, f"{user.login_id} / {g.group_cd}", None,
                  {"group": g.group_cd, "action": "추가"}, session=s)
            notify_admin_change(s, g.group_cd, f"{g.group_cd} 그룹 구성원", f"{label} 추가", actor_name)
            changes.append(f"{g.group_name} 추가")
        elif not want and cur is not None:
            if g.group_cd == "SYSADMIN":
                if actor_seq is not None and user.user_seq == actor_seq:
                    raise Conflict("자기 자신을 시스템 관리자 그룹에서 뺄 수 없습니다.")
                if user.acct_status_cd == acct("사용") and active_sysadmins_except(s, user.user_seq) == 0:
                    raise Conflict("마지막 시스템 관리자는 그룹에서 뺄 수 없습니다.")
            s.delete(cur)
            s.flush()
            audit("권한그룹구성원변경", "sy_role_group_member", user.user_seq, f"{user.login_id} / {g.group_cd}",
                  {"group": g.group_cd}, {"group": g.group_cd, "action": "해제"}, session=s)
            notify_admin_change(s, g.group_cd, f"{g.group_cd} 그룹 구성원", f"{label} 해제", actor_name)
            changes.append(f"{g.group_name} 해제")
    return changes


def load_users(s: Session, rows: list[dict]) -> list[SyUser]:
    ids = []
    for r in rows or []:
        try:
            ids.append(int(r.get("user_seq")))
        except (TypeError, ValueError):
            continue
    if not ids:
        raise Invalid("대상 사용자를 고르십시오.")
    users = list(s.scalars(select(SyUser).where(SyUser.user_seq.in_(set(ids)), SyUser.is_deleted == False)  # noqa: E712
                           .order_by(SyUser.user_seq)))
    if len(users) != len(set(ids)):
        raise NotFound("없는 사용자가 있습니다. 다시 조회하십시오.")
    return users


def _refuse(problems: list[str]) -> None:
    if problems:
        raise Conflict(" / ".join(problems[:5]) + (f" 외 {len(problems) - 5}건" if len(problems) > 5 else ""))


# ---------------------------------------------------------------- 화면


@screen("01-04")
class UserAdminScreen(PmsScreen):
    module = "sy"
    menu_cd = "SET01"
    in_menu = True
    name = "사용자 관리"
    kind = "처리"
    buttons = ["query"]
    badges = [
        Badge("active", "사용", {"acct_status_cd": "@code:1006:사용", "role_review": False, "no_dept": False}),
        Badge("locked", "잠김", {"acct_status_cd": "@code:1006:잠김", "role_review": False, "no_dept": False}),
        Badge("stopped", "중지", {"acct_status_cd": "@code:1006:중지", "role_review": False, "no_dept": False}),
        Badge("review", "권한 검토", {"acct_status_cd": None, "role_review": True, "no_dept": False}),
        Badge("no_dept", "부서 미확인", {"acct_status_cd": None, "role_review": False, "no_dept": True}),
        Badge("all", "전체", {"acct_status_cd": None, "role_review": False, "no_dept": False}),
    ]
    actions = [
        Action(id="reset_pw", label="비밀번호 초기화", need="rw", scope="rows",
               ask="선택한 사용자의 비밀번호를 초기화하고 임시 비밀번호를 이메일로 보냅니다. 계속하시겠습니까?"),
        Action(id="stop", label="계정 중지", need="rw", scope="rows", params=[F("reason", "사유", "textarea", required=True)]),
        Action(id="enable", label="계정 사용", need="rw", scope="rows", ask="선택한 계정을 사용 상태로 되돌립니다. 계속하시겠습니까?"),
        Action(id="review_done", label="권한 검토 완료", need="rw", scope="rows"),
    ]
    jumps = [Jump(id="open", label="상세", target="01-04D", from_="sheet1")]
    cond = [
        F("biz_unit_seq", "사업부", "help", help="biz_unit"),
        F("dept_seq", "부서", "help", help="dept"),
        F("include_sub", "하위 포함", "check", default=True),
        F("user_kind_cd", "사용자구분", "code", major="1005"),
        F("acct_status_cd", "계정상태", "code", major="1006"),
        F("emp_status_cd", "재직구분", "code", major="1001"),
        F("group_cd", "권한그룹"),
    ]
    cond_more = [F("role_review", "권한 검토", "check"), F("no_dept", "부서 미확인", "check")]
    sheets = [Sheet(id="sheet1", label="사용자", key=["user_seq"], columns=COLS, editable=True, row_add=False,
                    row_delete=False, dblclick_jump="open")]

    # ---------- 조회 ----------
    def _rows(self, s: Session, cond: dict) -> tuple[list[dict], dict[str, int]]:
        q = (select(SyUser, SyDept, SyBizUnit).outerjoin(SyDept, SyDept.dept_seq == SyUser.dept_seq)
             .outerjoin(SyBizUnit, SyBizUnit.biz_unit_seq == SyDept.biz_unit_seq)
             .where(SyUser.is_deleted == False).order_by(SyUser.login_id).limit(5000))  # noqa: E712
        if cond.get("biz_unit_seq"):
            q = q.where(SyDept.biz_unit_seq == cond["biz_unit_seq"])
        if cond.get("dept_seq"):
            depts = dept_tree_down(s, cond["dept_seq"]) if cond.get("include_sub") else {cond["dept_seq"]}
            q = q.where(SyUser.dept_seq.in_(depts))
        for f in ("user_kind_cd", "emp_status_cd"):
            if cond.get(f):
                q = q.where(getattr(SyUser, f) == cond[f])
        g = (cond.get("group_cd") or "").strip()
        if g:
            q = q.where(SyUser.user_seq.in_(
                select(SyRoleGroupMember.user_seq).join(SyRoleGroup, SyRoleGroup.group_seq == SyRoleGroupMember.group_seq)
                .where(or_(SyRoleGroup.group_cd.contains(g), SyRoleGroup.group_name.contains(g)))))
        found = s.execute(q).all()
        names: dict[int, list[str]] = {}
        ids = [u.user_seq for u, _, _ in found]
        if ids:
            for uid, gname in s.execute(
                    select(SyRoleGroupMember.user_seq, SyRoleGroup.group_name)
                    .join(SyRoleGroup, SyRoleGroup.group_seq == SyRoleGroupMember.group_seq)
                    .where(SyRoleGroupMember.user_seq.in_(ids)).order_by(SyRoleGroup.sort_no, SyRoleGroup.group_seq)):
                names.setdefault(uid, []).append(gname)
        counts = {"active": 0, "locked": 0, "stopped": 0, "review": 0, "no_dept": 0, "all": 0}
        rows = []
        for u, d, bu in found:
            st = code_name(u.acct_status_cd)
            counts["all"] += 1
            counts["active"] += st == "사용"
            counts["locked"] += st == "잠김"
            counts["stopped"] += st == "중지"
            counts["review"] += bool(u.role_review_yn)
            counts["no_dept"] += u.dept_seq is None
            if cond.get("acct_status_cd") and u.acct_status_cd != cond["acct_status_cd"]:
                continue
            if cond.get("role_review") and not u.role_review_yn:
                continue
            if cond.get("no_dept") and u.dept_seq is not None:
                continue
            row = {c.name: getattr(u, c.name, None) for c in COLS if c.name not in ("sel", "dept_name", "biz_unit_name", "groups")}
            row.update(sel=False, dept_name=d.dept_name if d else None, biz_unit_name=bu.biz_unit_name if bu else None,
                       groups=", ".join(names.get(u.user_seq, [])))
            rows.append(row)
        return rows, counts

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        rows, counts = self._rows(ctx.session, cond)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}, "badges": counts}

    def jump_open(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("user_seq") is None:
            raise Invalid("열 사용자를 고르십시오.")
        return {"key": {"user_seq": int(rows[0]["user_seq"])}}

    # ---------- 처리 ----------
    def action_reset_pw(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        users = load_users(s, rows)
        problems = []
        for u in users:
            if not is_login_account(u):
                problems.append(f"{u.user_name}: 시스템 계정은 바꿀 수 없습니다.")
            elif acct("중지") == u.acct_status_cd and code_name(u.stop_reason_cd) in ("퇴직", "휴직"):
                problems.append(f"{u.user_name}: 중지 사유가 {code_name(u.stop_reason_cd)}인 계정은 초기화할 수 없습니다.")
            elif not (u.email or "").strip():
                problems.append(f"{u.user_name}: 이메일이 없어 임시 비밀번호를 보낼 수 없습니다.")
        _refuse(problems)
        for u in users:
            before = code_name(u.acct_status_cd)
            if u.acct_status_cd != acct("사용"):
                u.acct_status_cd, u.stop_reason_cd, u.stop_note = acct("사용"), None, None
                s.flush()
                audit("계정상태변경", "sy_user", u.user_seq, u.login_id, {"acct_status": before}, {"acct_status": "사용"},
                      "비밀번호 초기화", session=s)
            u.fail_count = 0
            if not send_temp_password(s, u, "SY-PW-RESET"):
                raise Conflict(f"{u.user_name}: 임시 비밀번호 메일을 보내지 못했습니다. 아무것도 바뀌지 않았습니다.")
            end_sessions(u.user_seq, "관리자", session=s)
            audit("비밀번호초기화", "sy_user", u.user_seq, u.login_id, None, {"pw_type": "임시"}, session=s)  # 비밀번호 값은 넣지 않는다
        return {"message": f"{len(users)}명의 비밀번호를 초기화하고 임시 비밀번호를 이메일로 보냈습니다."}

    def action_stop(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        users = load_users(s, rows)
        reason = (params.get("reason") or "").strip()
        if not reason:
            raise Invalid("사유를 입력하십시오.")
        problems = []
        for u in users:
            if not is_login_account(u):
                problems.append(f"{u.user_name}: 시스템 계정은 바꿀 수 없습니다.")
            elif u.acct_status_cd == acct("중지"):
                problems.append(f"{u.user_name}: 이미 중지된 계정입니다.")
            elif u.user_seq == ctx.user.user_seq:
                problems.append(f"{u.user_name}: 자기 계정은 중지할 수 없습니다.")
            elif is_sysadmin(s, u.user_seq) and active_sysadmins_except(s, u.user_seq) == 0:
                problems.append(f"{u.user_name}: 마지막 시스템 관리자의 계정은 중지할 수 없습니다.")
        _refuse(problems)
        for u in users:
            before = {"acct_status": code_name(u.acct_status_cd)}
            u.acct_status_cd, u.stop_reason_cd, u.stop_note = acct("중지"), code("1016", "관리자"), reason[:200]
            s.flush()
            end_sessions(u.user_seq, "계정중지", session=s)
            audit("계정상태변경", "sy_user", u.user_seq, u.login_id, before, {"acct_status": "중지", "stop_reason": "관리자"},
                  reason, session=s)
        return {"message": f"{len(users)}명의 계정을 중지했습니다."}

    def action_enable(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        users = load_users(s, rows)
        problems = []
        for u in users:
            if not is_login_account(u):
                problems.append(f"{u.user_name}: 시스템 계정은 바꿀 수 없습니다.")
            elif not (u.acct_status_cd == acct("중지") and code_name(u.stop_reason_cd) == "관리자"):
                why = code_name(u.stop_reason_cd) if u.acct_status_cd == acct("중지") else code_name(u.acct_status_cd)
                problems.append(f"{u.user_name}: 사유가 '관리자'로 중지된 계정만 사용으로 바꿀 수 있습니다(지금: {why}).")
        _refuse(problems)
        for u in users:
            u.acct_status_cd, u.stop_reason_cd, u.stop_note, u.fail_count = acct("사용"), None, None, 0
            s.flush()
            audit("계정상태변경", "sy_user", u.user_seq, u.login_id, {"acct_status": "중지", "stop_reason": "관리자"},
                  {"acct_status": "사용"}, session=s)
        return {"message": f"{len(users)}명의 계정을 사용으로 바꿨습니다."}

    def action_review_done(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        users = [u for u in load_users(s, rows) if u.role_review_yn]
        for u in users:
            u.role_review_yn = False
            s.flush()
            audit("계정상태변경", "sy_user", u.user_seq, u.login_id, {"role_review": True}, {"role_review": False},
                  "권한 검토 완료", session=s)
        return {"message": f"{len(users)}명의 권한 검토를 마쳤습니다." if users else "권한 검토 표시가 켜진 사용자가 없습니다."}

