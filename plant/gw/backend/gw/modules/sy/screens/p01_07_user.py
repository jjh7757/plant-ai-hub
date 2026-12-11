"""01-07 사용자관리 (그룹웨어 01 5.7절, 4.3·4.5절, 8.4·8.5절) — 입력 화면(시트 하나) + 처리 버튼.

- 시트의 행은 사원 수신으로 자동 생성된 계정이다(7.4절). [미등록사원추가]는 자동 생성이 꺼졌거나 실패한 재직 내부사원을 시트에 새 행으로 붙이고,
  [저장]을 눌러야 계정이 생긴다(외부직원은 넣을 수 없다, 8.4절). 행삭제는 없다(작성자 기록이 사용자를 가리킨다).
- [저장]이 받는 것은 사용자상태(`영구사용`·`기간사용`·`영구중지`로만)와 사용기간뿐이다. 회색 칸은 요청 값을 믿지 않는다.
- 버튼 [설정 링크 보내기]·[임시 비밀번호 발급]·[로그인정보 초기화]·[세션 끊기]는 기능권한 `SY.USER.RESET`(8.2절)이 있어야 보이고 서버도 거절한다.
  [임시 비밀번호 발급]의 원문은 응답의 `show`로 발급자에게 한 번만 나간다. 메일로 보내지 않는다.
- ☐계정 없는 재직 사원만: 계정이 아직 없는 재직 내부사원을 읽기 전용 행(`user_seq` 없음)으로 보인다.
- 모든 처리는 계정 변경 기록(`sy_account_change_log`)에 남는다(7.16절). 규칙은 `admin_services.py`에 있다.
- 화면 권한: `SYSADMIN` 읽고쓰기, `AUDIT` 읽기(8.1절 `사용자·권한` 묶음).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Errors, Invalid
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, check_updated_at, screen

from ...og.models import OgDept, OgEmp
from .. import admin_services as adm
from ..login import mfa_required
from ..models import SyUser
from ..services import code, code_name, member_groups

RESET = dict(need="rw", scope="rows", action_cd="SY.USER.RESET")

COLS = [
    F("user_seq", "계정", "int", hidden=True),
    F("sel", "선택", "check", width=50),
    F("user_id", "사용자ID", readonly=True, width=90),
    F("emp_name", "이름", readonly=True, width=80),
    F("dept_nm", "부서", readonly=True, width=130),
    F("rank_duty", "직급·직책", readonly=True, width=110),
    F("work_status", "재직구분", "code", major="2003", readonly=True, width=70),
    F("employ_type", "고용형태", "code", major="2002", readonly=True, width=80),
    F("email_mask", "이메일", readonly=True, width=90),
    F("user_status", "사용자상태", "code", major="1501", width=90),
    F("pw_type", "비밀번호유형", "code", major="1502", readonly=True, width=90),
    F("use_from", "사용시작일", "date", width=100),
    F("use_to", "사용종료일", "date", width=100),
    F("mfa_yn", "2단계 인증", "check", readonly=True, width=80),
    F("last_login_at", "최종로그인일시", "datetime", readonly=True, width=140),
    F("fail_count", "실패 횟수", "int", readonly=True, width=70),
    F("group_names", "권한그룹", readonly=True, width=170),
    F("auth_review_yn", "권한검토", "check", readonly=True, width=70),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("01-07")
class UserAdminScreen(Screen):
    module = "sy"
    name = "사용자관리"
    kind = "입력"
    buttons = ["query", "save"]
    cond = [
        F("user_id", "사용자ID"),
        F("emp_name", "이름"),
        F("dept_seq", "부서", "help", help="sy_dept"),
        F("user_status", "사용자상태", "code", major="1501"),
        F("pw_type", "비밀번호유형", "code", major="1502"),
        F("review_only", "권한검토 대상만", "check"),
        F("no_account", "계정 없는 재직 사원만", "check"),
    ]
    sheets = [Sheet(id="sheet1", label="사용자", key=["user_seq"], columns=COLS, row_delete=False)]  # 새 행은 [누락 사원 추가]가 채운다(화면-정의-규격 2.7절: 가져온 행을 새 행으로 저장하는 시트는 row_add를 켠다)
    actions = [
        Action(id="add_missing", label="미등록사원추가", need="rw", scope="none",
               ask="계정이 없는 재직 내부사원을 시트에 새 행으로 붙입니다. [저장]을 눌러야 계정이 만들어집니다.",
               params=[F("emp_no", "사번(비우면 전체)")]),
        Action(id="send_link", label="설정 링크 보내기", ask="고른 사원의 이메일로 비밀번호 설정 링크(30분, 한 번)를 보냅니다.", **RESET),
        Action(id="temp_password", label="임시 비밀번호 발급",
               ask="임시 비밀번호를 만듭니다. 메일로 보내지 않고 지금 한 번만 보입니다. 사원은 첫 로그인 때 바꿔야 합니다.", **RESET),
        Action(id="reset_login", label="로그인정보 초기화",
               ask="실패 횟수를 0으로, 상태를 앞 상태로, 비밀번호를 미설정으로 돌리고 설정 링크를 다시 보냅니다. 계속하시겠습니까?", **RESET),
        Action(id="kill_sessions", label="세션 끊기", ask="고른 사원의 열린 세션을 모두 끝냅니다.", **RESET),
        Action(id="review_done", label="권한검토 완료", need="rw", scope="rows", ask="권한검토 표시를 끕니다."),
    ]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        depts = {d.dept_cd: d.dept_name for d in s.scalars(select(OgDept))}
        want_dept = None
        if cond.get("dept_seq"):
            d = s.get(OgDept, int(cond["dept_seq"]))
            want_dept = d.dept_cd if d else "(없음)"

        def emp_ok(e: OgEmp | None) -> bool:
            if cond.get("emp_name") and not (e and cond["emp_name"].strip() in e.emp_name):
                return False
            return want_dept is None or (e is not None and e.dept_cd == want_dept)

        if cond.get("no_account"):
            rows = [self._row(s, None, e, depts) for e in adm.accountless_employees(s, limit=adm.LIMIT)
                    if emp_ok(e) and (not cond.get("user_id") or cond["user_id"].strip() in e.emp_no)]
            return {"head": None, "sheets": {"sheet1": {"rows": rows}}}
        q = select(SyUser).where(SyUser.can_login == True).order_by(SyUser.user_id)  # noqa: E712
        if cond.get("user_id"):
            q = q.where(SyUser.user_id.contains(cond["user_id"].strip()))
        if cond.get("user_status"):
            q = q.where(SyUser.user_status == cond["user_status"])
        if cond.get("pw_type"):
            q = q.where(SyUser.pw_type == cond["pw_type"])
        if cond.get("review_only"):
            q = q.where(SyUser.auth_review_yn == True)  # noqa: E712
        rows = []
        for u in s.scalars(q.limit(adm.LIMIT * 5)):
            e = adm.emp_of(s, u)
            if (cond.get("emp_name") or want_dept) and not emp_ok(e):
                continue
            rows.append(self._row(s, u, e, depts))
            if len(rows) >= adm.LIMIT:
                break
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    @staticmethod
    def _row(s, u: SyUser | None, e: OgEmp | None, depts: dict) -> dict:
        """시트 한 행. 이메일은 앞 세 글자만(5.7절)."""
        rank = " / ".join(x for x in (code_name(e.grade_cd) if e and e.grade_cd else None,
                                      code_name(e.duty_cd) if e and e.duty_cd else None) if x)
        row = {"user_seq": u.user_seq if u else None, "sel": False,
               "user_id": u.user_id if u else e.emp_no, "emp_name": e.emp_name if e else adm.person_name(s, u),
               "dept_nm": (depts.get(e.dept_cd) or e.dept_cd) if e else None, "rank_duty": rank or None,
               "work_status": e.work_status if e else None, "employ_type": e.employ_type if e else None,
               "email_mask": adm.mask_front3(e.email) if e else None}
        if u is None:  # 계정 없는 재직 사원: 읽기 전용 행
            return {**row, "user_status": None, "pw_type": None, "use_from": None, "use_to": None, "mfa_yn": False,
                    "last_login_at": None, "fail_count": 0, "group_names": None, "auth_review_yn": False, "updated_at": None}
        return {**row, "user_status": u.user_status, "pw_type": u.pw_type, "use_from": u.use_from, "use_to": u.use_to,
                "mfa_yn": bool(mfa_required(s, u)), "last_login_at": u.last_login_at, "fail_count": u.fail_count,
                "group_names": ", ".join(g.group_name for g in member_groups(s, u)), "auth_review_yn": bool(u.auth_review_yn),
                "updated_at": u.updated_at}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        n = 0
        for i, r in enumerate(sheets.get("sheet1", [])):
            st = r.get("_state")
            try:
                if st == "A":  # [미등록사원추가]로 붙인 행: 계정을 만든다
                    adm.create_account(s, (r.get("user_id") or "").strip(), status=code_name(r.get("user_status")),
                                       use_from=r.get("use_from"), use_to=r.get("use_to"))
                    n += 1
                elif st == "U":
                    u = adm.get_user(s, r.get("user_seq"))
                    if not adm.account_scope_ok(u):
                        raise adm.bad("user_id", "시스템 계정은 고칠 수 없습니다.")
                    check_updated_at(u, r.get("updated_at"))
                    new = code_name(r.get("user_status")) or code_name(u.user_status)
                    n += int(adm.change_user_status(s, u, new, r.get("use_from"), r.get("use_to")))
                elif st == "D":
                    raise adm.bad("user_id", "사용자 행은 지울 수 없습니다(작성자 기록이 사용자를 가리킵니다).")
            except Invalid as e:
                errs.items.extend(adm.rowed(e, "sheet1", i))
        errs.raise_if_any()
        return {"key": None, "message": f"저장했습니다({n}건)."}

    # ------------------------------------------------------------ 버튼
    def _users(self, ctx: ScreenContext, rows: list[dict]) -> list[SyUser]:
        if not rows:
            raise Invalid("사용자 행을 고르십시오.")
        out = []
        for r in rows:
            if not r.get("user_seq"):
                raise Invalid(f"계정이 없는 사원입니다({r.get('user_id')}). [미등록사원추가] 뒤 저장해 계정을 먼저 만드십시오.")
            u = adm.get_user(ctx.session, r["user_seq"])
            if not adm.account_scope_ok(u):
                raise Invalid(f"시스템 계정입니다({u.user_id}).")
            out.append(u)
        return out

    def action_add_missing(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        emp_no = (params.get("emp_no") or "").strip()
        if emp_no:
            e = s.scalars(select(OgEmp).where(OgEmp.emp_no == emp_no)).first()
            why = adm.creatable_reason(s, e)
            if why:
                raise Invalid(why, [adm.FieldError("params", None, "emp_no", why)])
            cands = [e]
        else:
            cands = adm.accountless_employees(s)
        depts = {d.dept_cd: d.dept_name for d in s.scalars(select(OgDept))}
        new_rows = []
        for e in cands:
            status, to = adm.default_status(s, e)
            row = self._row(s, None, e, depts)
            row.update({"_state": "A", "user_status": code("1501", status, session=s), "pw_type": code("1502", "미설정", session=s),
                        "use_to": to})
            new_rows.append(row)
        return {"message": f"{len(new_rows)}명을 시트에 붙였습니다. [저장]을 눌러야 계정이 만들어집니다." if new_rows
                else "계정이 없는 재직 사원이 없습니다.", "rows": {"sheet1": new_rows}}

    def action_send_link(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        users = self._users(ctx, rows)
        sent = [(u.user_id, adm.send_setup_link_to(ctx.session, u)) for u in users]
        return {"message": f"설정 링크를 보냈습니다({len(sent)}건).", "result": {"sent": [{"user_id": a, "sent_to": b} for a, b in sent]}}

    def action_temp_password(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        users = self._users(ctx, rows)
        shown = [{"label": f"{u.user_id} 임시 비밀번호", "value": adm.issue_temp_password(ctx.session, u), "copy": True} for u in users]
        return {"message": "임시 비밀번호를 발급했습니다. 이 값은 지금 한 번만 보입니다. 사원은 첫 로그인 때 비밀번호를 바꿔야 합니다.",
                "show": shown, "result": {"count": len(shown)}}

    def action_reset_login(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        users = self._users(ctx, rows)
        res = [{"user_id": u.user_id, **adm.reset_login_info(ctx.session, u)} for u in users]
        nolink = [r["user_id"] for r in res if not r["link_sent"]]
        msg = f"로그인정보를 초기화했습니다({len(res)}건)."
        if nolink:
            msg += f" 이메일이 없어 설정 링크를 보내지 못한 사원: {', '.join(nolink)}. [임시 비밀번호 발급]을 쓰십시오."
        return {"message": msg, "result": {"rows": res}}

    def action_kill_sessions(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        users = self._users(ctx, rows)
        n = sum(adm.kill_sessions(ctx.session, u) for u in users)
        return {"message": f"열린 세션 {n}개를 끝냈습니다.", "result": {"ended": n}}

    def action_review_done(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        users = self._users(ctx, rows)
        for u in users:
            adm.complete_auth_review(ctx.session, u)
        return {"message": f"권한검토를 완료했습니다({len(users)}건).", "result": {"count": len(users)}}
