"""01-10 등급자격등록 (그룹웨어 01 5.10절, 7.2절, 8.5절) — 입력 화면(시트 하나) + [회수].

- 자격이 필요한 등급은 `통제기술`뿐이다. 유효종료일은 시작일 + 1년 이하, 자기 자신·외부직원·퇴직·휴직 사원에게는 줄 수 없다.
- 행은 지우지 않는다(행삭제 버튼 없음). [회수]가 회수자·일시·사유를 채운다. 이미 준 행은 유효종료일·사유만 고칠 수 있다(설계서가 비운 세부).
- 부여·회수(와 연장)는 `SY-AUTH-ADMIN`을 보안감사에 보내고 권한 변경 기록(`등급자격`)에 남는다. 기능권한 `SY.GRADE.GRANT`가 있어야 저장·회수한다(8.2절).
- 화면 권한: `SYSADMIN` 읽고쓰기, `AUDIT` 읽기(8.1절). 규칙은 `admin_services.py`.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Errors, Forbidden, Invalid
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, check_updated_at, screen

from ...og.models import OgDept, OgEmp
from .. import admin_services as adm
from ..models import SyGradeClearance, SyUser
from ..services import code, code_name, has_func

LIMIT = 2000
GRADE_DEFAULT = "1508004"  # 1508(등급)의 넷째 소분류 `통제기술`(소분류코드 = 대분류 + 순서 3자리, seed s100_codes)

COLS = [
    F("clr_seq", "자격", "int", hidden=True),
    F("emp_seq", "사번", "help", help="sy_emp", required=True, key_edit=True, width=100),
    F("emp_name", "이름", readonly=True, width=80),
    F("dept_nm", "부서", readonly=True, width=130),
    F("duty_nm", "직책", readonly=True, width=70),
    F("sec_grade", "등급", "code", major="1508", required=True, key_edit=True, default=GRADE_DEFAULT, width=80),
    F("valid_from", "유효시작일", "date", required=True, key_edit=True, width=100),
    F("valid_to", "유효종료일", "date", required=True, width=100),
    F("reason", "사유", required=True, width=220),
    F("granted_by_nm", "부여자", readonly=True, width=90),
    F("granted_at", "부여일시", "datetime", readonly=True, width=140),
    F("status_txt", "상태", readonly=True, width=60),
    F("revoked_by_nm", "회수자", readonly=True, width=90),
    F("revoked_at", "회수일시", "datetime", readonly=True, width=140),
    F("revoke_reason", "회수 사유", readonly=True, width=200),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("01-10")
class ClearanceScreen(Screen):
    module = "sy"
    name = "등급자격등록"
    kind = "입력"
    buttons = ["new", "query", "save"]
    cond = [
        F("sec_grade", "등급", "code", major="1508", default=GRADE_DEFAULT),
        F("emp_seq", "사원", "help", help="sy_emp"),
        F("dept_seq", "부서", "help", help="sy_dept"),
        F("with_closed", "회수·만료 포함", "check"),
    ]
    sheets = [Sheet(id="sheet1", label="등급 자격", key=["clr_seq"], columns=COLS, row_delete=False)]
    actions = [Action(id="revoke", label="회수", need="rw", scope="rows", action_cd="SY.GRADE.GRANT",
                      ask="고른 자격을 회수합니다(행은 남습니다). 계속하시겠습니까?",
                      params=[F("revoke_reason", "회수 사유", required=True)])]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        depts = {d.dept_cd: d.dept_name for d in s.scalars(select(OgDept))}
        q = select(SyGradeClearance).order_by(SyGradeClearance.clr_seq.desc())
        if cond.get("sec_grade"):
            q = q.where(SyGradeClearance.sec_grade == cond["sec_grade"])
        if cond.get("emp_seq"):
            q = q.where(SyGradeClearance.emp_seq == int(cond["emp_seq"]))
        want = None
        if cond.get("dept_seq"):
            d = s.get(OgDept, int(cond["dept_seq"]))
            want = d.dept_cd if d else "(없음)"
        names: dict[int, str] = {}

        def who(seq):
            if seq is None:
                return None
            if seq not in names:
                u = s.get(SyUser, seq)
                names[seq] = adm.person_name(s, u) if u else None
            return names[seq]

        rows = []
        for c in s.scalars(q.limit(LIMIT * 3)):
            st = adm.clearance_status(c)
            if st != "유효" and not cond.get("with_closed"):
                continue
            e = s.get(OgEmp, c.emp_seq)
            if want is not None and (e is None or e.dept_cd != want):
                continue
            rows.append({"clr_seq": c.clr_seq, "emp_seq": c.emp_seq, "emp_no": e.emp_no if e else None, "emp_nm": e.emp_name if e else None,
                         "emp_name": e.emp_name if e else None, "dept_nm": (depts.get(e.dept_cd) or e.dept_cd) if e else None,
                         "duty_nm": code_name(e.duty_cd) if e and e.duty_cd else None, "sec_grade": c.sec_grade,
                         "valid_from": c.valid_from, "valid_to": c.valid_to, "reason": c.reason, "granted_by_nm": who(c.granted_by),
                         "granted_at": c.granted_at, "status_txt": st, "revoked_by_nm": who(c.revoked_by), "revoked_at": c.revoked_at,
                         "revoke_reason": c.revoke_reason, "updated_at": c.updated_at})
            if len(rows) >= LIMIT:
                break
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        if not has_func(ctx.user, "SY.GRADE.GRANT", session=s):
            raise Forbidden("등급 자격을 바꿀 권한(SY.GRADE.GRANT)이 없습니다.")
        errs = Errors()
        n = 0
        for i, r in enumerate(sheets.get("sheet1", [])):
            st = r.get("_state")
            try:
                if st == "A":
                    emp = s.get(OgEmp, int(r["emp_seq"])) if r.get("emp_seq") else None
                    adm.grant_clearance(s, emp, r.get("sec_grade"), r.get("valid_from"), r.get("valid_to"), r.get("reason"))
                    n += 1
                elif st == "U":
                    c = s.get(SyGradeClearance, int(r.get("clr_seq") or 0))
                    if c is None:
                        raise adm.bad("emp_seq", "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
                    check_updated_at(c, r.get("updated_at"))
                    n += int(adm.update_clearance(s, c, r.get("valid_to"), r.get("reason")))
                elif st == "D":
                    raise adm.bad("emp_seq", "행은 지우지 않습니다. [회수]를 쓰십시오.")
            except Invalid as e:
                errs.items.extend(adm.rowed(e, "sheet1", i))
        errs.raise_if_any()
        return {"key": None, "message": f"저장했습니다({n}건)."}

    def action_revoke(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        if not rows:
            raise Invalid("회수할 행을 고르십시오.")
        n = 0
        for r in rows:
            c = ctx.session.get(SyGradeClearance, int(r.get("clr_seq") or 0))
            if c is None:
                raise Invalid("저장하지 않은 행이거나 없는 행입니다. 저장한 뒤 회수하십시오.")
            adm.revoke_clearance(ctx.session, c, params.get("revoke_reason"))
            n += 1
        return {"message": f"회수했습니다({n}건).", "result": {"count": n}}
