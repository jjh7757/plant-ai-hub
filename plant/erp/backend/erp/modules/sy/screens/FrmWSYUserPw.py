"""사용자비밀번호수정 (ERP 01 5.13절, 4.3절 초기화, 7.4절 비밀번호 정책).

- 저장: 비밀번호 칸(`new_password`)을 넣은 행만 `set_password(temp=True)`로 바꾼다. 정책 검사(7.4절)는 그 함수가 한다.
  바꾼 비밀번호유형은 `임시암호`다(첫 로그인에서 다시 바꾼다). 비밀번호 칸은 조회 응답에 나가지 않는다.
- [로그인정보 초기화](`reset`): 선택 행의 실패 횟수를 0으로 하고 상태를 영구사용(사용종료일이 있으면 기간사용)으로 돌리고
  임시 비밀번호를 만들어 사원 이메일로 보낸다. 퇴직자는 초기화할 수 없다. 계정 변경 기록 `초기화`를 남긴다.
- 8.1절: 그룹 `관리자`는 이 화면에만 읽고쓰기 예외가 있다. 그래서 이 화면은 Administrator 전용이 아니다.
  설계서에 없는 빈틈을 막으려고, Administrator 그룹 구성원의 비밀번호는 Administrator만 바꿀 수 있게 했다
  (아니면 관리자 그룹 사람이 admin 비밀번호를 바꿔 권한을 올릴 수 있다).
- 비밀번호가 바뀌면(저장·초기화) 그 사용자의 살아 있는 세션을 모두 끝낸다(본인 것을 바꾸면 지금 세션만 남긴다).
- 5.13 표의 `비고`는 저장하는 값이 아니라 그 행의 상태 안내(잠김·퇴직자 등)다. 저장 칸이 없다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, FieldError, Forbidden, Invalid
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...hr.models import HrEmp
from ..auth_services import (
    delivery_address, is_admin_member, issue_temp_password, require_admin, send_temp_password,
)
from ..login import set_password
from ..models import SyCompany, SyUser
from ..services import account_log

COLS = [
    F("user_seq", "사용자", "int", hidden=True),
    F("sel", "선택", "check"),
    F("company_nm", "법인", readonly=True, width=120),
    F("dept_seq", "부서", "help", help="dept", readonly=True),
    F("user_id", "사용자ID", readonly=True, width=110),
    F("emp_seq", "사원", "help", help="emp", readonly=True),
    F("new_password", "비밀번호", "password", width=120),  # 규격 2.6절: 응답에 오지 않는다
    F("email", "이메일", readonly=True, width=160),
    F("remark", "비고", readonly=True, width=200),
]


def _guard_target(ctx: ScreenContext, u: SyUser) -> None:
    if not ctx.user.is_admin and is_admin_member(ctx.session, u.user_seq):
        raise Forbidden("Administrator 그룹 구성원의 비밀번호는 Administrator만 바꿀 수 있습니다.")


@screen("FrmWSYUserPw")
class UserPwScreen(Screen):
    name = "사용자비밀번호수정"
    kind = "처리"
    buttons = ["query", "save"]
    actions = [Action(id="reset", label="로그인정보 초기화", need="rw", scope="rows",
                      ask="선택한 사용자의 로그인정보를 초기화하고 임시 비밀번호를 보내시겠습니까?")]
    cond = [
        F("company_seq", "법인", "int"),
        F("dept_seq", "부서", "help", help="dept"),
        F("login_status", "로그인상태", "code", major="1001"),
        F("user_id", "사용자ID"),
        F("emp_seq", "사원", "help", help="emp"),
        F("user_kind", "내/외부사원유형", "code", major="2001"),
    ]
    sheets = [Sheet(id="sheet1", label="사용자", key=["user_seq"], columns=COLS, row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = (select(SyUser, HrEmp).join(HrEmp, HrEmp.emp_seq == SyUser.emp_seq, isouter=True)
             .where(SyUser.is_deleted == False).order_by(SyUser.user_id).limit(5000))  # noqa: E712
        if cond.get("company_seq"):
            q = q.where(SyUser.company_seq == cond["company_seq"])
        if cond.get("dept_seq"):
            q = q.where(HrEmp.dept_seq == cond["dept_seq"])
        if cond.get("login_status"):
            q = q.where(SyUser.login_status == cond["login_status"])
        if cond.get("user_id"):
            q = q.where(SyUser.user_id.contains(cond["user_id"].strip()))
        if cond.get("emp_seq"):
            q = q.where(SyUser.emp_seq == cond["emp_seq"])
        if cond.get("user_kind"):
            q = q.where(SyUser.user_kind == cond["user_kind"])
        companies = {c.company_seq: c.company_name for c in s.scalars(select(SyCompany))}
        rows = []
        for u, e in s.execute(q):
            notes = []
            if code_name(u.login_status) not in ("영구사용", "기간사용"):
                notes.append(code_name(u.login_status))
            if e is not None and code_name(e.work_status) == "퇴직":
                notes.append("퇴직자(초기화 불가)")
            rows.append({"user_seq": u.user_seq, "sel": False, "company_nm": companies.get(u.company_seq),
                         "dept_seq": e.dept_seq if e else None, "user_id": u.user_id, "emp_seq": u.emp_seq,
                         "new_password": None, "email": u.email or (e.email if e else None), "remark": ", ".join(notes) or None})
        fill_help(s, rows, "dept_seq", "dept")
        fill_help(s, rows, "emp_seq", "emp")
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs: list[FieldError] = []
        targets: list[tuple[SyUser, str]] = []
        for i, r in enumerate(sheets.get("sheet1", [])):
            pw = r.get("new_password")
            if r.get("_state") not in ("U", "A") or pw in (None, ""):
                continue
            u = s.get(SyUser, r.get("user_seq")) if r.get("user_seq") else None
            if u is None or u.is_deleted:
                errs.append(FieldError("sheet1", i, "user_id", "이미 지워졌거나 없는 사용자입니다. 다시 조회하십시오."))
                continue
            _guard_target(ctx, u)
            targets.append((u, pw))
        for u, pw in targets:
            i = next(k for k, r in enumerate(sheets["sheet1"]) if r.get("user_seq") == u.user_seq)
            # 7.4절 정책 검사. 어긋나면 바꾸지 않는다. 바뀌면 그 사용자의 세션을 모두 끝낸다(자기 것이면 지금 세션만 남긴다)
            problems = set_password(s, u, pw, temp=True,
                                    keep_session_id=ctx.user.session_id if u.user_seq == ctx.user.user_seq else None)
            for p in problems:
                errs.append(FieldError("sheet1", i, "new_password", p))
        if errs:
            raise Invalid(errs[0].message, errs)
        return {"key": None, "message": f"비밀번호를 바꾸었습니다({len(targets)}건). 해당 사용자는 다음 로그인에서 다시 바꿔야 합니다."}

    def action_reset(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        if not rows:
            raise Invalid("초기화할 행을 고르십시오.")
        mails = []
        for r in rows:
            u = s.get(SyUser, r.get("user_seq")) if r.get("user_seq") else None
            if u is None or u.is_deleted:
                raise Conflict("이미 지워졌거나 없는 사용자입니다. 다시 조회하십시오.")
            _guard_target(ctx, u)
            emp = s.get(HrEmp, u.emp_seq) if u.emp_seq else None
            if emp is not None and code_name(emp.work_status) == "퇴직":
                raise Conflict(f"{u.user_id}은(는) 퇴직자라 초기화할 수 없습니다.")  # 4.3절
            if not delivery_address(s, u):
                raise Conflict(f"{u.user_id}에게 임시 비밀번호를 보낼 이메일이 없습니다.")
            old = u.login_status
            u.fail_count = 0
            u.login_status = code("1001", "기간사용" if u.use_to else "영구사용", session=s)
            raw = issue_temp_password(s, u)
            account_log(s, "초기화", u.user_seq, {"login_status": [code_name(old), code_name(u.login_status)],
                                                "fail_count": 0})
            mails.append((u, raw))
        s.flush()
        for u, raw in mails:
            send_temp_password(s, u, raw, delivery_address(s, u))
        return {"message": f"로그인정보를 초기화하고 임시 비밀번호를 보냈습니다({len(mails)}건).",
                "result": {"count": len(mails)}}


_ = (Errors, require_admin)
