"""01-02 내 프로필 (설계서 01 5.2절, 7.5절). 상단 막대의 사용자 이름을 눌러 연다. 메뉴에 없는 화면 — 로그인한 모든 사람이 연다.

- 권한: `open_to_all = True`(메뉴 권한 없이 로그인했으면 읽는다) + `open_rw = True`(쓰기도 된다). 저장은 늘 로그인한 본인 것만 쓴다(12절).
- 머리(기본정보): 사번·이름·부서·사업부·직급·직책·고용형태·이메일·소속업체·권한그룹·최종접속일. 모두 회색이고 요청 값은 어디에도 저장하지 않는다.
  탭 `기본정보`에 놓는다. 항상 로그인한 본인 것이다(요청의 `key`를 읽지 않는다).
- 탭 `비밀번호 변경`: 처리 버튼 `변경`이 입력 창(현재 비밀번호·새 비밀번호·새 비밀번호 확인, 모두 password 칸)을 띄운다. 정책 검사와 감사 기록은
  `login.set_password`(7.5절)가 한다. 이 화면에서 따로 쓰지 않는다. 바꾸면 다른 세션은 그대로 둔다(7.5절에 끝낸다는 말이 없다).
- 탭 `알림 수신`: `수신자가 끌 수 있음`(`optout_yn`)이 켜진 규칙만. 메일·화면 체크를 고쳐 `저장`을 누른다(바뀐 행만 온다. 머리와 요청의 `user_seq`는 무시).
  조회·저장은 알림 엔진의 `list_user_prefs`·`save_user_prefs`를 `admin.list_prefs`·`save_prefs`가 늦게 import해 부른다.
- 탭 `접속 기록`: 본인 것 최근 20건(일시·결과·접속 IP·인증방식).
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.errors import Errors, FieldError, Invalid
from plant_common.screen import Action, F, Head, ScreenContext, Sheet, Tab, screen
from plant_common.security import verify_password

from ....screenbase import PmsScreen
from ..admin import doc_label, list_prefs, save_prefs
from ..login import set_password
from ..models import SyBizUnit, SyDept, SyLoginLog, SyRoleGroup, SyRoleGroupMember, SyUser
from ..services import config

NOTICE = "이름·부서·이메일은 인사 시스템에서 바뀝니다."

HEAD_FIELDS = [
    F("user_seq", "사용자", "int", hidden=True),
    F("emp_no", "사번", readonly=True),
    F("user_name", "이름", readonly=True),
    F("dept_name", "부서", readonly=True),
    F("biz_unit_name", "사업부", readonly=True),
    F("grade_cd", "직급", "code", major="1003", readonly=True),
    F("duty_cd", "직책", "code", major="1004", readonly=True),
    F("emp_type_cd", "고용형태", "code", major="1002", readonly=True),
    F("email", "이메일", readonly=True),
    F("partner_name", "소속업체", readonly=True),
    F("groups", "권한그룹", readonly=True, width=3),
    F("last_login_at", "최종접속일", "datetime", readonly=True),
    F("notice", "안내", readonly=True, width=3),
    F("pw_changed_at", "비밀번호 변경일", "datetime", readonly=True),
    F("pw_expire_on", "비밀번호 만료 예정일", "date", readonly=True),
    F("pw_notice", "비밀번호 안내", readonly=True, width=3),
]
BASIC_FIELDS = ["emp_no", "user_name", "dept_name", "biz_unit_name", "grade_cd", "duty_cd", "emp_type_cd", "email", "partner_name",
                "groups", "last_login_at", "notice"]
PW_FIELDS = ["pw_changed_at", "pw_expire_on", "pw_notice"]

PREF_COLS = [
    F("rule_seq", "알림", "int", hidden=True),
    F("rule_name", "알림 이름", readonly=True, width=240),
    F("owner_doc", "담당(문서)", readonly=True, width=140),
    F("timing_cd", "발송 시점", "code", major="1101", readonly=True, width=90),
    F("mail_yn", "메일", "check", width=60),
    F("screen_yn", "화면", "check", width=60),
]
LOGIN_COLS = [
    F("login_seq", "기록", "int", hidden=True),
    F("attempted_at", "일시", "datetime", readonly=True, width=150),
    F("result_cd", "결과", "code", major="1013", readonly=True, width=110),
    F("client_ip", "접속 IP", readonly=True, width=120),
    F("auth_method", "인증방식", readonly=True, width=80),
]

PW_PARAMS = [
    F("current_password", "현재 비밀번호", "password", required=True),
    F("new_password", "새 비밀번호", "password", required=True),
    F("new_password2", "새 비밀번호 확인", "password", required=True),
]


def _pw_policy_text() -> str:
    return (f"최소 {config('01.login.pw_min_len', 9)}자, 영문·숫자·특수문자를 모두 넣고 같은 문자를 3번 연속 쓰지 않습니다. "
            "사번·이름을 넣거나 직전 비밀번호와 같으면 안 됩니다.")


@screen("01-02")
class MyProfileScreen(PmsScreen):
    module = "sy"
    menu_cd = ""
    open_to_all = True
    open_rw = True
    in_menu = False
    name = "내 프로필"
    kind = "입력"
    buttons = ["query", "save"]
    head = Head(key=["user_seq"], fields=HEAD_FIELDS)
    tabs = [
        Tab(id="basic", label="기본정보", blocks=[], head_fields=BASIC_FIELDS),
        Tab(id="password", label="비밀번호 변경", blocks=[], head_fields=PW_FIELDS),
        Tab(id="prefs", label="알림 수신", blocks=["prefs"]),
        Tab(id="logins", label="접속 기록", blocks=["logins"]),
    ]
    sheets = [
        Sheet(id="prefs", label="알림 수신", key=["rule_seq"], columns=PREF_COLS, editable=True, row_add=False, row_delete=False),
        Sheet(id="logins", label="접속 기록", key=["login_seq"], columns=LOGIN_COLS, editable=False, row_add=False, row_delete=False),
    ]
    actions = [Action(id="change_pw", label="변경", need="read", scope="none", params=PW_PARAMS)]

    # ---------- 조회: 늘 로그인한 본인 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        u = s.get(SyUser, ctx.user.user_seq)
        dept = s.get(SyDept, u.dept_seq) if u.dept_seq else None
        bu = s.get(SyBizUnit, dept.biz_unit_seq) if dept else None
        groups = s.scalars(select(SyRoleGroup.group_name).join(SyRoleGroupMember, SyRoleGroupMember.group_seq == SyRoleGroup.group_seq)
                           .where(SyRoleGroupMember.user_seq == u.user_seq, SyRoleGroup.use_yn == True)  # noqa: E712
                           .order_by(SyRoleGroup.sort_no, SyRoleGroup.group_seq)).all()
        days = int(config("01.login.pw_valid_days", 90, session=s) or 0)
        expire = (u.pw_changed_at + timedelta(days=days)).date() if (days and u.pw_changed_at) else None
        head = {"user_seq": u.user_seq, "emp_no": u.emp_no, "user_name": u.user_name,
                "dept_name": dept.dept_name if dept else None, "biz_unit_name": bu.biz_unit_name if bu else None,
                "grade_cd": u.grade_cd, "duty_cd": u.duty_cd, "emp_type_cd": u.emp_type_cd, "email": u.email,
                "partner_name": u.partner_name if code_name(u.user_kind_cd) == "협력업체" else None,
                "groups": ", ".join(groups), "last_login_at": u.last_login_at, "notice": NOTICE,
                "pw_changed_at": u.pw_changed_at, "pw_expire_on": expire, "pw_notice": _pw_policy_text()}
        prefs = [{**r, "owner_doc": doc_label(r.get("owner_doc"))} for r in list_prefs(s, u.user_seq)]
        logins = [{c.name: getattr(r, c.name) for c in LOGIN_COLS} for r in s.scalars(
            select(SyLoginLog).where(SyLoginLog.user_seq == u.user_seq)
            .order_by(SyLoginLog.attempted_at.desc(), SyLoginLog.login_seq.desc()).limit(20))]
        return {"head": head, "sheets": {"prefs": {"rows": prefs}, "logins": {"rows": logins}}}

    # ---------- 비밀번호 변경 ----------
    def action_change_pw(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        u = s.get(SyUser, ctx.user.user_seq)
        cur, new, again = (str(params.get(n) or "") for n in ("current_password", "new_password", "new_password2"))
        if not verify_password(u.pw_hash, cur):
            raise Invalid("현재 비밀번호가 맞지 않습니다.", [FieldError("params", None, "current_password", "현재 비밀번호가 맞지 않습니다.")])
        if new != again:
            raise Invalid("새 비밀번호와 확인이 같지 않습니다.", [FieldError("params", None, "new_password2", "새 비밀번호와 같지 않습니다.")])
        errs = set_password(s, u, new, temp=False)  # 7.5절 정책 검사 + 감사 기록 `비밀번호변경`
        if errs:
            raise Invalid(errs[0], [FieldError("params", None, "new_password", e) for e in errs])
        return {"message": "비밀번호를 바꿨습니다."}

    # ---------- 저장: 알림 수신(바뀐 행만). 머리와 요청의 user_seq는 무시한다 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        rows = [r for r in sheets.get("prefs", []) if r.get("_state") in ("A", "U")]
        errs = Errors()
        for i, r in enumerate(sheets.get("prefs", [])):
            if r.get("_state") in ("A", "U") and r.get("rule_seq") is None:
                errs.add("prefs", i, "rule_seq", "알림을 알 수 없습니다.")
        errs.raise_if_any()
        if not rows:
            return {"key": {"user_seq": ctx.user.user_seq}, "message": "바뀐 내용이 없습니다."}
        n = save_prefs(ctx.session, ctx.user.user_seq, rows)  # 늘 로그인한 본인 것
        return {"key": {"user_seq": ctx.user.user_seq}, "message": f"알림 수신 설정 {n}건을 저장했습니다."}
