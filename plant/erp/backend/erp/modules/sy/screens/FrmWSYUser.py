"""사용자등록 (ERP 01 5.12절, 4.1·4.3절, 7.6절 사용자 중복).

- 버튼: 조회, 저장, 행삭제. [미등록사원추가]는 처리 버튼(`add_emps`)이다: 사용자가 없는 재직 사원을 저장하지 않은 새 행으로
  돌려주고, 저장하면 사용자가 만들어진다.
- 새 사용자: 임시 비밀번호를 만들어 사원 이메일로 보내고 비밀번호유형을 `임시암호`로 둔다(비밀번호는 응답·기록에 없다).
  외부사원·기간제의 로그인상태 기본은 `기간사용`, 사용종료일은 계약종료일을 넘을 수 없다. 퇴직자는 추가할 수 없다.
- 행삭제는 사용자를 지우지 않고 삭제 표시 + `영구중지`로 바꾼다.
- 모든 변경은 계정 변경 기록(`account_log`)에 남는다. 사용자·그룹·권한을 바꾸는 일은 Administrator만 한다(8.1절).

설계서와 다르게 한 곳: 비밀번호유형 칸은 5.12 표에서 회색이 아니지만 읽기 전용으로 둔다. 손으로 `인증암호`로 바꾸면
첫 로그인 비밀번호 변경 강제(4.4절 6단계)를 건너뛸 수 있기 때문이다. 비밀번호유형은 비밀번호를 바꾸는 처리만 바꾼다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, check_updated_at, screen

from ....lookups import fill_help
from ...da.models import DaDept
from ...hr.models import HrEmp
from ..auth_services import (
    delivery_address, ensure_admin_remains, issue_temp_password, require_admin, send_temp_password,
)
from ..login import status_blocks_login
from ..models import SyUser
from ..services import account_log, login_policy

COLS = [
    F("user_seq", "사용자", "int", hidden=True),
    F("sel", "선택", "check"),
    F("user_id", "사용자ID", required=True, key_edit=True, width=110),
    F("dept_seq", "부서", "help", help="dept", readonly=True),
    # 사원은 필수(★)지만 사원이 없는 시스템 계정(admin)의 행도 저장 요청에 오므로, 정의에서는 필수로 두지 않고 새 행에서 서버가 요구한다
    F("emp_seq", "사원", "help", help="emp", key_edit=True),
    F("emp_no", "사원번호", readonly=True, width=90),
    F("duty", "직책", "code", major="2005", readonly=True, width=70),
    F("job", "직무", "code", major="2006", readonly=True, width=70),
    F("is_active", "재직자여부", "check", readonly=True, width=70),
    F("join_date", "입사일자", "date", readonly=True),
    F("retire_date", "퇴사일자", "date", readonly=True),
    F("email", "이메일", width=160),
    F("pw_type", "비밀번호유형", "code", major="1002", readonly=True, width=80),
    F("login_status", "로그인상태", "code", major="1001", width=80),
    F("login_type", "로그인유형", "code", major="1003", width=80),
    F("use_from", "사용시작일", "date"),
    F("use_to", "사용종료일", "date"),
    F("mfa_method", "2단계인증수단", "code", major="1004", width=90),
    F("last_login_at", "최종로그인일시", "datetime", readonly=True),
    F("auth_review_needed", "발령후권한검토", "check", readonly=True, width=80),
    F("user_kind", "내/외부사원유형", "code", major="2001", readonly=True, hidden=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
EDIT_FIELDS = ("email", "login_status", "login_type", "use_from", "use_to", "mfa_method")
USABLE = ("영구사용", "기간사용")


def _emp_row(s, u: SyUser, emp: HrEmp | None) -> dict:
    d = {c.name: getattr(u, c.name, None) for c in COLS if c.name not in ("sel", "dept_seq", "emp_no", "duty", "job",
                                                                         "is_active", "join_date", "retire_date")}
    d["sel"] = False
    if emp is not None:
        d.update(dept_seq=emp.dept_seq, duty=emp.duty, job=emp.job, join_date=emp.join_date, retire_date=emp.retire_date,
                 is_active=code_name(emp.work_status) == "재직")
    else:  # 사원이 없는 시스템 계정(admin)
        d.update(dept_seq=None, duty=None, job=None, join_date=None, retire_date=None, is_active=True)
    return d


def _is_retired(emp: HrEmp | None) -> bool:
    return emp is not None and code_name(emp.work_status) == "퇴직"


def _default_status(emp: HrEmp) -> str:
    """4.3절·8.3절: 외부사원과 기간제는 기간사용, 나머지는 영구사용."""
    if code_name(emp.emp_kind) == "외부사원" or code_name(emp.employ_type) == "기간제":
        return "기간사용"
    return "영구사용"


@screen("FrmWSYUser")
class UserScreen(Screen):
    name = "사용자등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    actions = [
        Action(id="add_emps", label="미등록사원추가", need="rw", scope="none", params=[
            F("emp_kind", "내/외부사원유형", "select", default="all",
              options=[{"value": "all", "label": "전체"}, {"value": "internal", "label": "내부사원"},
                       {"value": "external", "label": "외부사원"}]),
            F("id_basis", "사용자ID생성기준", "code", major="1005"),
        ]),
    ]
    cond = [
        F("user_id", "사용자ID"),
        F("dept_seq", "부서", "help", help="dept"),
        F("emp_seq", "사원", "help", help="emp"),
        F("user_kind", "내/외부사원유형", "code", major="2001"),
        F("duty", "직책", "code", major="2005"),
        F("job", "직무", "code", major="2006"),
    ]
    sheets = [Sheet(id="sheet1", label="사용자", key=["user_seq"], columns=COLS)]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = (select(SyUser, HrEmp).join(HrEmp, HrEmp.emp_seq == SyUser.emp_seq, isouter=True)
             .where(SyUser.is_deleted == False).order_by(SyUser.user_id).limit(5000))  # noqa: E712
        if cond.get("user_id"):
            q = q.where(SyUser.user_id.contains(cond["user_id"].strip()))
        if cond.get("emp_seq"):
            q = q.where(SyUser.emp_seq == cond["emp_seq"])
        if cond.get("dept_seq"):
            q = q.where(HrEmp.dept_seq == cond["dept_seq"])
        if cond.get("user_kind"):
            q = q.where(SyUser.user_kind == cond["user_kind"])
        if cond.get("duty"):
            q = q.where(HrEmp.duty == cond["duty"])
        if cond.get("job"):
            q = q.where(HrEmp.job == cond["job"])
        rows = [_emp_row(s, u, e) for u, e in s.execute(q)]
        fill_help(s, rows, "dept_seq", "dept")
        fill_help(s, rows, "emp_seq", "emp")
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    # ---------- [미등록사원추가] ----------
    def action_add_emps(self, ctx: ScreenContext, key, rows, params) -> dict:
        require_admin(ctx)
        s = ctx.session
        want = params.get("emp_kind") or "all"
        basis = code_name(params.get("id_basis")) or "사원번호"
        has_user = select(SyUser.emp_seq).where(SyUser.emp_seq.is_not(None))
        q = (select(HrEmp).where(HrEmp.emp_seq.not_in(has_user), HrEmp.work_status == code("2003", "재직", session=s))
             .order_by(HrEmp.emp_no))
        if want == "internal":
            q = q.where(HrEmp.emp_kind == code("2001", "내부사원", session=s))
        elif want == "external":
            q = q.where(HrEmp.emp_kind == code("2001", "외부사원", session=s))
        out = []
        for e in s.scalars(q):
            uid = e.emp_no if basis == "사원번호" else ((e.email or "").split("@")[0] or e.emp_no)
            status = _default_status(e)
            out.append({
                "_state": "A", "sel": True, "user_id": uid, "emp_seq": e.emp_seq, "emp_no": e.emp_no, "emp_nm": e.emp_name,
                "dept_seq": e.dept_seq, "duty": e.duty, "job": e.job, "is_active": True, "join_date": e.join_date,
                "retire_date": e.retire_date, "email": e.email, "pw_type": code("1002", "임시암호", session=s),
                "login_status": code("1001", status, session=s), "login_type": code("1003", "비밀번호", session=s),
                "use_from": clock.today() if status == "기간사용" else None,
                "use_to": e.contract_to if status == "기간사용" else None, "user_kind": e.emp_kind,
                "auth_review_needed": False,
            })
        fill_help(s, out, "dept_seq", "dept")
        return {"message": f"사용자가 없는 재직 사원 {len(out)}명을 시트에 넣었습니다. 저장하면 사용자가 만들어집니다.",
                "rows": {"sheet1": out}}  # 규격 2.6절: 화면 틀이 새 행(A)으로 붙인다. 저장은 사용자가 한다

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        require_admin(ctx)
        s = ctx.session
        rows = sheets.get("sheet1", [])
        errs = Errors()
        seen_ids: set[str] = set()
        seen_emps: set[int] = set()
        plan: list[tuple] = []  # (state, row index, row, user/emp)
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st == "A":
                emp = self._check_new(s, r, i, errs, seen_ids, seen_emps)
                plan.append(("A", i, r, emp))
            elif st in ("U", "D"):
                u = s.get(SyUser, r.get("user_seq")) if r.get("user_seq") else None
                if u is None or u.is_deleted:
                    errs.add("sheet1", i, "user_id", "이미 지워졌거나 없는 사용자입니다. 다시 조회하십시오.")
                    continue
                if st == "U":
                    check_updated_at(u, r.get("updated_at"))
                    self._check_update(s, u, r, i, errs)
                plan.append((st, i, r, u))
        errs.raise_if_any()

        mails: list[tuple[SyUser, str]] = []
        for st, i, r, obj in plan:
            if st == "A":
                mails.append(self._create(s, r, obj))
            elif st == "U":
                self._update(s, obj, r)
            else:
                self._soft_delete(s, obj)
        s.flush()
        for u, raw in mails:  # 같은 트랜잭션이 끝나기 전에 보낸다. 메일은 기록 메일러가 남긴다(1차는 메일 서버가 없다)
            send_temp_password(s, u, raw, delivery_address(s, u))
        n = len(plan)
        return {"key": None, "message": f"저장했습니다({n}건)."}

    # -- 검사 --
    def _check_dates(self, r: dict, i: int, errs: Errors, emp: HrEmp | None) -> None:
        f, t = r.get("use_from"), r.get("use_to")
        if f and t and t < f:
            errs.add("sheet1", i, "use_to", "사용종료일은 사용시작일보다 빠를 수 없습니다.")
        ct = emp.contract_to if emp is not None else None
        if t and ct and t > ct:
            errs.add("sheet1", i, "use_to", f"사용종료일은 계약종료일({ct.isoformat()})을 넘을 수 없습니다.")

    def _check_mfa(self, r: dict, i: int, errs: Errors) -> None:
        m = r.get("mfa_method")
        if m and code_name(m) != "E-mail":
            errs.add("sheet1", i, "mfa_method", "2단계 인증은 1차에 E-mail만 쓸 수 있습니다.")

    def _check_new(self, s, r, i, errs, seen_ids, seen_emps) -> HrEmp | None:
        uid = (r.get("user_id") or "").strip()
        r["user_id"] = uid
        if uid:
            if len(uid) > 50 or any(ch.isspace() for ch in uid):
                errs.add("sheet1", i, "user_id", "사용자ID는 공백 없이 50자 이하여야 합니다.")
            elif uid in seen_ids or s.scalars(select(SyUser.user_seq).where(SyUser.user_id == uid)).first() is not None:
                errs.add("sheet1", i, "user_id", f"사용자ID {uid}가 이미 있습니다.")  # 7.6 사용자ID 유일
            seen_ids.add(uid)
        emp = s.get(HrEmp, r.get("emp_seq")) if r.get("emp_seq") else None
        if emp is None:
            errs.add("sheet1", i, "emp_seq", "사원은 필수 항목입니다." if not r.get("emp_seq") else "없는 사원입니다.")
            return None
        if _is_retired(emp):
            errs.add("sheet1", i, "emp_seq", "퇴직자는 사용자로 추가할 수 없습니다.")
        if emp.emp_seq in seen_emps or s.scalars(select(SyUser.user_seq).where(SyUser.emp_seq == emp.emp_seq)).first() is not None:
            errs.add("sheet1", i, "emp_seq", "이 사원은 이미 사용자가 있습니다(사원 하나에 사용자 하나).")  # 7.6
        seen_emps.add(emp.emp_seq)
        st = code_name(r.get("login_status")) or _default_status(emp)
        if st not in USABLE:
            errs.add("sheet1", i, "login_status", "새 사용자의 로그인상태는 영구사용 또는 기간사용입니다.")
        if not (r.get("email") or delivery_address(s, SyUser(emp_seq=emp.emp_seq, email=None))):
            errs.add("sheet1", i, "email", "임시 비밀번호를 보낼 이메일이 없습니다.")
        if st == "기간사용" and not (r.get("use_to") or emp.contract_to):
            errs.add("sheet1", i, "use_to", "기간사용 계정은 사용종료일(또는 사원의 계약종료일)이 있어야 합니다.")
        if not r.get("use_to") and st == "기간사용":
            r["use_to"] = emp.contract_to
        self._check_dates(r, i, errs, emp)
        self._check_mfa(r, i, errs)
        return emp

    def _check_update(self, s, u: SyUser, r: dict, i: int, errs: Errors) -> None:
        emp = s.get(HrEmp, u.emp_seq) if u.emp_seq else None
        st = code_name(r.get("login_status")) if r.get("login_status") else code_name(u.login_status)
        if not r.get("login_status"):
            r["login_status"] = u.login_status
        if r.get("login_status") != u.login_status:
            if st in USABLE and _is_retired(emp):
                errs.add("sheet1", i, "login_status", "퇴직자의 계정은 로그인할 수 있는 상태로 바꿀 수 없습니다.")
            if st not in USABLE:
                try:
                    ensure_admin_remains(s, u.user_seq, f"{u.user_id}의 로그인상태를 {st}(으)로 바꾸면")
                except Conflict as e:
                    errs.add("sheet1", i, "login_status", e.message)
        if not (r.get("email") or delivery_address(s, SyUser(emp_seq=u.emp_seq, email=None))):
            errs.add("sheet1", i, "email", "이메일이 없으면 임시 비밀번호를 보낼 수 없습니다.")
        self._check_dates(r, i, errs, emp)
        if r.get("mfa_method") != u.mfa_method:
            self._check_mfa(r, i, errs)

    # -- 처리 --
    def _create(self, s, r: dict, emp: HrEmp) -> tuple[SyUser, str]:
        status = r.get("login_status") or code("1001", _default_status(emp), session=s)
        u = SyUser(user_id=r["user_id"], emp_seq=emp.emp_seq, user_kind=emp.emp_kind or code("2001", "내부사원", session=s),
                   pw_type=code("1002", "임시암호", session=s), login_status=status,
                   login_type=r.get("login_type") or code("1003", "비밀번호", session=s), mfa_method=r.get("mfa_method"),
                   email=r.get("email") or emp.email, use_from=r.get("use_from"), use_to=r.get("use_to"),
                   fail_count=0, auth_review_needed=False, is_deleted=False)
        if code_name(status) == "기간사용" and u.use_from is None:
            u.use_from = clock.today()
        s.add(u)
        s.flush()
        account_log(s, "생성", u.user_seq, {"user_id": u.user_id, "emp_no": emp.emp_no, "user_kind": code_name(u.user_kind),
                                          "login_status": code_name(u.login_status)})
        raw = issue_temp_password(s, u)  # set_password가 `패스워드변경` 기록을 남긴다
        return u, raw

    def _update(self, s, u: SyUser, r: dict) -> None:
        before = {f: getattr(u, f) for f in EDIT_FIELDS}
        for f in EDIT_FIELDS:
            if f in r:
                setattr(u, f, r[f] or None)
        changes = {}
        for f in EDIT_FIELDS:
            old, new = before[f], getattr(u, f)
            if old != new:
                shown = (lambda x: code_name(x) if f in ("login_status", "login_type", "mfa_method") else
                         (x.isoformat() if hasattr(x, "isoformat") else x))
                changes[f] = [shown(old), shown(new)]
        if "login_status" in changes:
            account_log(s, "로그인상태변경", u.user_seq, {"login_status": changes.pop("login_status"), "reason": "관리자 변경"})
        if changes:
            account_log(s, "수정", u.user_seq, changes)

    def _soft_delete(self, s, u: SyUser) -> None:
        ensure_admin_remains(s, u.user_seq, f"{u.user_id}을(를) 지우면")
        old = u.login_status
        u.prev_login_status = old
        u.login_status = code("1001", "영구중지", session=s)
        u.is_deleted = True
        account_log(s, "삭제", u.user_seq, {"user_id": u.user_id, "login_status": [code_name(old), "영구중지"]})


_ = (func, NotFound, DaDept, login_policy, status_blocks_login)
