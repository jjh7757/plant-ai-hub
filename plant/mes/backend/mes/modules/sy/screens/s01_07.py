"""01-07 사용자등록 (MES 01 5.7절, 4.3·4.5절).

- 버튼: 조회, 저장, 행삭제, [로그인정보 초기화]. [미등록작업자추가]는 처리 버튼(`add_workers`)이다: 관리 화면 계정이 없는
  재직 작업자를 저장하지 않은 새 행으로 돌려주고(사번이 사용자ID 기본값), 저장하면 계정이 만들어진다.
- 새 계정: 임시 비밀번호를 만들고 비밀번호유형은 `임시`다. 이메일이 있으면 `SY-ACCOUNT-NEW` 메일로 보낸다.
  임시 비밀번호는 저장 응답의 `show`로 화면에 한 번 보인다(5.7절). 원문은 저장·기록하지 않는다. [로그인정보 초기화]도 같은 식이다.
  외부직원 계정은 만들 때 경고한다(`외부직원 허용` 그룹에만 넣을 수 있다).
- 행삭제는 지우지 않고 삭제 표시 + `영구중지`다(작성자 기록이 사용자를 가리키므로).
- 모든 변경은 계정 변경 기록(1530)에 남는다. 비밀번호는 기록하지 않는다.
- 이 화면은 `SYSADMIN`만 연다(8.6절).

설계서와 다르게 한 곳: 작업자는 ★이지만 정의에서는 필수로 두지 않고 새 행에서 서버가 요구한다(작업자 없는 시스템 계정 `mesadmin`도
시트에 나오고, 그 행의 사용자상태를 고칠 때 필수 검사에 걸리지 않게 하려는 것이다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, Forbidden, Invalid
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, check_updated_at, screen
from plant_common.security import hash_password, new_token

from ....lookups import fill_help
from ...md.models import MdDept, MdWorker
from ..admin_services import (
    default_user_status, deliver_temp_password, ensure_sysadmin_remains, is_retired, issue_temp_password,
    require_sysadmin,
)
from ..models import SyUser, SyUserGroup, SyUserGroupMember
from ..services import account_log, is_super
from ._common import audit_cols, fill_audit

PID = "01-07"
USABLE = ("영구사용", "기간사용")
MANUAL = ("영구사용", "기간사용", "영구중지")  # 관리자가 직접 고를 수 있는 값(4.5절: 잠김·휴면은 시스템이 만든다)
EDIT_FIELDS = ("user_status", "use_from", "use_to")

COLS = [
    F("user_seq", "사용자", "int", hidden=True),
    F("sel", "선택", "check", width=50),
    F("user_id", "사용자ID", required=True, key_edit=True, width=110),
    F("worker_seq", "작업자", "help", help="worker", key_edit=True, width=100),
    F("emp_no", "사번", readonly=True, width=90),
    F("dept_cd", "부서코드", readonly=True, hidden=True),
    F("dept_nm", "부서", readonly=True, width=110),
    F("job", "직무", "code", major="2006", readonly=True, width=80),
    F("work_status", "재직구분", "code", major="2003", readonly=True, width=70),
    F("email", "이메일", readonly=True, width=160),
    F("user_status", "사용자상태", "code", major="1501", width=80),
    F("pw_type", "비밀번호유형", "code", major="1535", readonly=True, width=80),
    F("use_from", "사용시작일", "date", width=100),
    F("use_to", "사용종료일", "date", width=100),
    F("last_login_at", "최종로그인일시", "datetime", readonly=True, width=140),
    F("group_names", "권한그룹", readonly=True, width=200),
    *audit_cols(),
]


def _group_names(s, worker_seqs: set[int]) -> dict[int, str]:
    if not worker_seqs:
        return {}
    q = (select(SyUserGroupMember.worker_seq, SyUserGroup.group_name)
         .join(SyUserGroup, SyUserGroup.group_seq == SyUserGroupMember.group_seq)
         .where(SyUserGroupMember.worker_seq.in_(worker_seqs)).order_by(SyUserGroup.sort_order, SyUserGroup.group_cd))
    out: dict[int, list[str]] = {}
    for w, n in s.execute(q):
        out.setdefault(w, []).append(n)
    return {w: ", ".join(v) for w, v in out.items()}


def _dept_names(s, dept_cds: set[str]) -> dict[str, str]:
    if not dept_cds:
        return {}
    return {cd: nm for cd, nm in s.execute(select(MdDept.dept_cd, MdDept.dept_name).where(MdDept.dept_cd.in_(dept_cds)))}


def _rows(s, pairs: list[tuple[SyUser, MdWorker | None]]) -> list[dict]:
    groups = _group_names(s, {u.worker_seq for u, _ in pairs if u.worker_seq})
    depts = _dept_names(s, {w.dept_cd for _, w in pairs if w})
    rows = []
    for u, w in pairs:
        rows.append({
            "user_seq": u.user_seq, "sel": False, "user_id": u.user_id, "worker_seq": u.worker_seq,
            "emp_no": w.emp_no if w else None, "dept_cd": w.dept_cd if w else None,
            "dept_nm": depts.get(w.dept_cd) if w else None, "job": w.job if w else None,
            "work_status": w.work_status if w else None, "email": w.email if w else None,
            "user_status": u.user_status, "pw_type": u.pw_type, "use_from": u.use_from, "use_to": u.use_to,
            "last_login_at": u.last_login_at, "group_names": groups.get(u.worker_seq, ""),
        })
    fill_audit(s, rows, [u for u, _ in pairs])
    fill_help(s, rows, "worker_seq", "worker")
    return rows


@screen(PID)
class UserScreen(Screen):
    module = "sy"
    name = "사용자등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    actions = [
        Action(id="add_workers", label="미등록작업자추가", need="rw", scope="none", params=[
            F("emp_kind", "내/외부사원유형", "select", default="all",
              options=[{"value": "all", "label": "전체"}, {"value": "internal", "label": "내부사원"},
                       {"value": "external", "label": "외부사원"}]),
        ]),
        Action(id="reset", label="로그인정보 초기화", need="rw", scope="rows",
               ask="고른 사용자의 로그인 실패 횟수를 0으로 하고 임시 비밀번호를 만듭니다. 계속하시겠습니까?"),
    ]
    cond = [
        F("user_id", "사용자ID"),
        F("dept_seq", "부서", "help", help="dept"),
        F("worker_seq", "작업자", "help", help="worker"),
        F("emp_kind", "내/외부사원유형", "code", major="2001"),
        F("user_status", "사용자상태", "code", major="1501"),
    ]
    sheets = [Sheet(id="user", label="사용자", key=["user_seq"], columns=COLS)]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        require_sysadmin(ctx, "사용자등록")
        s = ctx.session
        q = (select(SyUser, MdWorker).join(MdWorker, MdWorker.worker_seq == SyUser.worker_seq, isouter=True)
             .where(SyUser.is_deleted == False).order_by(SyUser.user_id).limit(5000))  # noqa: E712
        if (cond.get("user_id") or "").strip():
            q = q.where(SyUser.user_id.contains(cond["user_id"].strip()))
        if cond.get("worker_seq"):
            q = q.where(SyUser.worker_seq == cond["worker_seq"])
        if cond.get("dept_seq"):
            d = s.get(MdDept, cond["dept_seq"])
            q = q.where(MdWorker.dept_cd == (d.dept_cd if d else ""))
        if cond.get("emp_kind"):
            q = q.where(MdWorker.emp_kind == cond["emp_kind"])
        if cond.get("user_status"):
            q = q.where(SyUser.user_status == cond["user_status"])
        return {"head": None, "sheets": {"user": {"rows": _rows(s, [(u, w) for u, w in s.execute(q)])}}}

    # ---------- [미등록작업자추가] ----------
    def action_add_workers(self, ctx: ScreenContext, key, rows, params) -> dict:
        require_sysadmin(ctx, "사용자등록")
        s = ctx.session
        want = params.get("emp_kind") or "all"
        has_user = select(SyUser.worker_seq).where(SyUser.worker_seq.is_not(None), SyUser.is_deleted == False)  # noqa: E712
        q = (select(MdWorker).where(MdWorker.worker_seq.not_in(has_user), MdWorker.erp_deleted == False,  # noqa: E712
                                    MdWorker.work_status == code("2003", "재직", session=s)).order_by(MdWorker.emp_no))
        if want == "internal":
            q = q.where(MdWorker.emp_kind == code("2001", "내부사원", session=s))
        elif want == "external":
            q = q.where(MdWorker.emp_kind == code("2001", "외부사원", session=s))
        depts = _dept_names(s, {w.dept_cd for w in s.scalars(q)})
        out = []
        for w in s.scalars(q):
            status = default_user_status(w)
            out.append({
                "_state": "A", "sel": True, "user_id": w.emp_no, "worker_seq": w.worker_seq, "emp_no": w.emp_no,
                "dept_cd": w.dept_cd, "dept_nm": depts.get(w.dept_cd), "job": w.job, "work_status": w.work_status,
                "email": w.email, "user_status": code("1501", status, session=s), "pw_type": code("1535", "임시", session=s),
                "use_from": clock.today() if status == "기간사용" else None,
                "use_to": w.contract_to if status == "기간사용" else None, "group_names": "",
            })
        fill_help(s, out, "worker_seq", "worker")
        return {"message": f"관리 화면 계정이 없는 재직 작업자 {len(out)}명을 시트에 넣었습니다. 저장하면 계정이 만들어집니다.",
                "rows": {"user": out}}

    # ---------- [로그인정보 초기화] ----------
    def action_reset(self, ctx: ScreenContext, key, rows, params) -> dict:
        require_sysadmin(ctx, "사용자등록")
        s = ctx.session
        seqs = [r.get("user_seq") for r in rows if r.get("user_seq")]
        if not seqs:
            raise Invalid("초기화할 사용자를 시트에서 고르십시오.")
        users = []
        for seq in seqs:
            u = s.get(SyUser, seq)
            if u is None or u.is_deleted:
                raise Conflict("이미 지워졌거나 없는 사용자입니다. 다시 조회하십시오.")
            if not u.can_login:
                raise Conflict(f"{u.user_id}은(는) 로그인할 수 없는 시스템 계정이라 초기화할 수 없습니다.")
            if u.is_super and not is_super(ctx.user):  # 설치 관리자 계정의 임시 비밀번호를 SYSADMIN이 받으면 권한이 한 단계 올라간다
                raise Forbidden("설치 관리자 계정은 설치 관리자만 초기화할 수 있습니다.")
            if is_retired(s.get(MdWorker, u.worker_seq) if u.worker_seq else None):
                raise Conflict(f"{u.user_id}의 작업자는 퇴직자라 초기화할 수 없습니다.")
            users.append(u)
        shown = []
        for u in users:
            before = code_name(u.user_status)
            u.fail_count = 0
            u.user_status = code("1501", "기간사용" if u.use_to else "영구사용", session=s)
            raw = issue_temp_password(s, u)  # `비밀번호변경` 기록(유형만)을 남긴다
            account_log(s, "초기화", "사용자", u.user_seq,
                        {"user_id": u.user_id, "user_status": [before, code_name(u.user_status)], "fail_count": 0})
            w = s.get(MdWorker, u.worker_seq) if u.worker_seq else None
            deliver_temp_password(s, u, raw, w.email if w else None, "SY-PW-RESET")  # 7.12: 초기화는 SY-PW-RESET
            shown.append({"label": f"{u.user_id} 임시 비밀번호", "value": raw, "copy": True})
        s.flush()
        return {"message": f"로그인정보를 초기화했습니다({len(users)}명). 임시 비밀번호를 전하십시오.", "show": shown}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        require_sysadmin(ctx, "사용자등록")
        s = ctx.session
        errs = Errors()
        seen_ids: set[str] = set()
        seen_workers: set[int] = set()
        plan: list[tuple] = []
        warnings: list[str] = []
        for i, r in enumerate(sheets.get("user", [])):
            st = r.get("_state")
            if st == "A":
                w = self._check_new(s, r, i, errs, seen_ids, seen_workers)
                plan.append(("A", i, r, w))
            elif st in ("U", "D"):
                u = s.get(SyUser, r.get("user_seq")) if r.get("user_seq") else None
                if u is None or u.is_deleted:
                    errs.add("user", i, "user_id", "이미 지워졌거나 없는 사용자입니다. 다시 조회하십시오.")
                    continue
                if st == "U":
                    check_updated_at(u, r.get("updated_at"))
                    self._check_update(ctx, s, u, r, i, errs)
                else:
                    self._check_delete(ctx, s, u, i, errs)
                plan.append((st, i, r, u))
        errs.raise_if_any()
        sent = 0
        shown: list[dict] = []
        for st, i, r, obj in plan:
            if st == "A":
                u, w, mailed, raw = self._create(s, r, obj)
                shown.append({"label": f"{u.user_id} 임시 비밀번호", "value": raw, "copy": True})
                if code_name(w.emp_kind) == "외부사원":
                    warnings.append(f"{u.user_id}은(는) 외부직원 계정입니다. 외부직원은 '외부직원 허용' 그룹에만 넣을 수 있습니다.")
                sent += 0 if mailed else 1
            elif st == "U":
                self._update(s, obj, r)
            else:
                self._soft_delete(s, obj)
        s.flush()
        msg = f"저장했습니다({len(plan)}건)."
        if sent:
            msg += f" 새 계정 {sent}건의 임시 비밀번호는 메일로 보내지 않았습니다. 화면에 보인 임시 비밀번호를 전하십시오."
        if warnings:
            msg += " " + " ".join(warnings)
        out: dict = {"key": None, "message": msg}
        if shown:
            out["show"] = shown
        return out

    # -- 검사 --
    def _check_dates(self, r: dict, i: int, errs: Errors, w: MdWorker | None) -> None:
        f, t = r.get("use_from"), r.get("use_to")
        if f and t and t < f:
            errs.add("user", i, "use_to", "사용종료일은 사용시작일보다 빠를 수 없습니다.")
        ct = w.contract_to if w is not None else None
        if t and ct and t > ct:
            errs.add("user", i, "use_to", f"사용종료일은 작업자의 계약종료일({ct.isoformat()})을 넘을 수 없습니다.")

    def _check_new(self, s, r: dict, i: int, errs: Errors, seen_ids: set, seen_workers: set) -> MdWorker | None:
        uid = (r.get("user_id") or "").strip()
        r["user_id"] = uid
        if uid:
            if len(uid) > 50 or any(ch.isspace() for ch in uid):
                errs.add("user", i, "user_id", "사용자ID는 공백 없이 50자 이하여야 합니다.")
            elif uid in seen_ids or s.scalars(select(SyUser.user_seq).where(SyUser.user_id == uid)).first() is not None:
                errs.add("user", i, "user_id", f"사용자ID {uid}이(가) 이미 있습니다.")
            seen_ids.add(uid)
        w = s.get(MdWorker, r.get("worker_seq")) if r.get("worker_seq") else None
        if w is None:
            errs.add("user", i, "worker_seq", "작업자는 필수 항목입니다." if not r.get("worker_seq") else "없는 작업자입니다.")
            return None
        if code_name(w.work_status, session=s) != "재직":
            errs.add("user", i, "worker_seq", "재직 중인 작업자만 계정을 만들 수 있습니다.")
        exists = s.scalars(select(SyUser.user_seq).where(SyUser.worker_seq == w.worker_seq,
                                                         SyUser.is_deleted == False)).first()  # noqa: E712
        if w.worker_seq in seen_workers or exists is not None:
            errs.add("user", i, "worker_seq", "이 작업자는 이미 계정이 있습니다(작업자 하나에 계정 하나).")
        seen_workers.add(w.worker_seq)
        status = code_name(r.get("user_status")) or default_user_status(w)
        if status not in USABLE:
            errs.add("user", i, "user_status", "새 계정의 사용자상태는 영구사용 또는 기간사용입니다.")
        r["user_status"] = code("1501", status, session=s)
        if status == "기간사용":
            if not r.get("use_to") and w.contract_to:
                r["use_to"] = w.contract_to
            if not r.get("use_to"):
                errs.add("user", i, "use_to", "기간사용 계정은 사용종료일(또는 작업자의 계약종료일)이 있어야 합니다.")
            if not r.get("use_from"):
                r["use_from"] = clock.today()
        self._check_dates(r, i, errs, w)
        return w

    def _check_update(self, ctx, s, u: SyUser, r: dict, i: int, errs: Errors) -> None:
        w = s.get(MdWorker, u.worker_seq) if u.worker_seq else None
        if u.is_system and not u.is_super:
            errs.add("user", i, "user_id", f"{u.user_id}은(는) 시스템 계정이라 고칠 수 없습니다.")
            return
        new_st = r.get("user_status") or u.user_status
        r["user_status"] = new_st
        if new_st != u.user_status:
            name, old = code_name(new_st), code_name(u.user_status)
            if name not in MANUAL:
                errs.add("user", i, "user_status", f"{name}은(는) 시스템이 정하는 상태라 직접 고를 수 없습니다.")
            elif name in USABLE and old not in USABLE:
                errs.add("user", i, "user_status", f"{old} 계정은 [로그인정보 초기화]로 되돌립니다.")
            elif name in USABLE and is_retired(w):
                errs.add("user", i, "user_status", "퇴직자의 계정은 로그인할 수 있는 상태로 바꿀 수 없습니다.")
            elif name == "영구중지" and w is not None:
                try:
                    ensure_sysadmin_remains(s, w.worker_seq, ctx.user)
                except Conflict as e:
                    errs.add("user", i, "user_status", e.message)
        if code_name(new_st) == "기간사용" and not r.get("use_to"):
            errs.add("user", i, "use_to", "기간사용 계정은 사용종료일이 있어야 합니다.")
        self._check_dates(r, i, errs, w)

    def _check_delete(self, ctx, s, u: SyUser, i: int, errs: Errors) -> None:
        if u.is_system:
            errs.add("user", i, "user_id", f"{u.user_id}은(는) 시스템 계정이라 지울 수 없습니다.")
            return
        if u.worker_seq is not None:
            try:
                ensure_sysadmin_remains(s, u.worker_seq, ctx.user)
            except Conflict as e:
                errs.add("user", i, "user_id", e.message)

    # -- 처리 --
    def _create(self, s, r: dict, w: MdWorker):
        u = SyUser(user_id=r["user_id"], worker_seq=w.worker_seq, user_status=r["user_status"],
                   pw_hash=hash_password(new_token()), pw_type=code("1535", "임시", session=s),
                   pw_changed_at=clock.now(), use_from=r.get("use_from"), use_to=r.get("use_to"), fail_count=0,
                   is_super=False, is_system=False, can_login=True, is_deleted=False)
        s.add(u)
        s.flush()
        account_log(s, "생성", "사용자", u.user_seq,
                    {"user_id": u.user_id, "emp_no": w.emp_no, "user_status": code_name(u.user_status),
                     "emp_kind": code_name(w.emp_kind)})
        raw = issue_temp_password(s, u)
        return u, w, deliver_temp_password(s, u, raw, w.email), raw

    def _update(self, s, u: SyUser, r: dict) -> None:
        before = {f: getattr(u, f) for f in EDIT_FIELDS}
        u.user_status = r["user_status"]
        u.use_from = r.get("use_from") or None
        u.use_to = r.get("use_to") or None
        shown = lambda f, x: code_name(x) if f == "user_status" else (x.isoformat() if hasattr(x, "isoformat") else x)  # noqa: E731
        changes = {f: [shown(f, before[f]), shown(f, getattr(u, f))] for f in EDIT_FIELDS if before[f] != getattr(u, f)}
        if "user_status" in changes:
            account_log(s, "상태변경", "사용자", u.user_seq, {"user_status": changes.pop("user_status"), "reason": "관리자 변경"})
        if changes:
            account_log(s, "수정", "사용자", u.user_seq, changes)

    def _soft_delete(self, s, u: SyUser) -> None:
        old = u.user_status
        u.prev_status = old
        u.user_status = code("1501", "영구중지", session=s)
        u.is_deleted = True
        account_log(s, "삭제", "사용자", u.user_seq, {"user_id": u.user_id, "user_status": [code_name(old), "영구중지"]})
