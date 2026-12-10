"""02-05 팀 구성 (설계서 02 5.2절, 8.2절, 01 8.2·8.3절) — 프로젝트 안 화면. 메뉴 `PIN03`(협력업체는 못 연다).

왼쪽 `전체 사용자`(01 사용자 선택 창)는 틀의 코드도움 `user`로, 가운데 `추가`·`삭제`·`변경`은 시트의 행 추가·삭제·수정으로, 오른쪽 `프로젝트 멤버` 표는 시트 `members`로 얹는다.
역할은 코드 1010을 쉼표로 이은 값(`multi`)이고, PL의 맡긴 범위는 STAGE·모듈 행의 `task_seq`를 쉼표로 이은 글(`pl_scope`)이다 — 고를 수 있는 행은 참고용 시트 `scopes`에 있다.

규칙(5.2절 팀 구성 1~7 + 01 8.2절):
1. PM 행은 ERP가 넣고 지울 수 없다. PM 역할은 이 화면에서 더하거나 뺄 수 없다(ERP 차수등록에서만).
2. 협력업체 사용자는 역할 `협력업체`만 받고, 다른 사람은 `협력업체`를 받을 수 없다.
3. `PMO` 역할은 고를 수 없다(기본정보 02-04가 정한다). PMO 행도 여기서 지울 수 없다.
4. 끝나지 않은 작업에 배정된 사람은 삭제할 수 없다. 참여 종료일을 넣어도 배정이 남아 있으면 경고만 한다. 새 멤버는 재직 중인 사람만.
5. 저장은 `can(…, PJ_TEAM)`(PM, PMO). 종료된 프로젝트는 고칠 수 없다.
6. 역할을 바꿀 때마다 감사 `프로젝트역할변경`, 히스토리 `팀 구성`, 새 멤버에게 `PJ-TEAM-ADD`.
PL의 맡긴 범위는 역할 PL이 있을 때만 두고, 역할 PL이 빠지면 지운다.
"""

from __future__ import annotations

from collections import defaultdict
from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Conflict, Errors
from plant_common.screen import F, Head, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ....screenbase import PmsScreen
from ...sy.models import SyDept, SyUser
from ...sy.services import audit, nt_put
from .. import team as tm
from ..common import children_map, is_done, type_cds
from ..history import History
from ..inner import PJT_COND, need_project, project_or_404
from ..models import PjPlScope, PjProject, PjTeam, PjTeamRole, WbTask, WbTaskAssign

MEMBER_COLS = [
    F("team_seq", "팀 구성", "int", hidden=True),
    F("user_seq", "이름", "help", help="user", help_ctx=["include_partner"], key_edit=True, required=True, width=140),
    F("emp_mark", "재직", readonly=True, width=50),
    F("dept_name", "부서", readonly=True, width=110),
    F("grade_name", "직급", readonly=True, width=70),
    F("roles", "역할", "multi", major="1010", width=200),
    F("roles_text", "역할(이름)", readonly=True, width=120),
    F("pl_scope", "맡긴 범위", width=120),
    F("pl_scope_text", "맡긴 범위(이름)", readonly=True, width=160),
    F("join_from", "참여 시작일", "date", width=100),
    F("join_to", "참여 종료일", "date", width=100),
    F("todo_cnt", "시작전", "int", readonly=True, width=60),
    F("doing_cnt", "진행중", "int", readonly=True, width=60),
    F("delay_cnt", "지연", "int", readonly=True, width=60),
    F("done_cnt", "완료", "int", readonly=True, width=60),
    F("mm", "M/M", "rate", readonly=True, width=70),
    F("source_cd", "원천", readonly=True, hidden=True),
]
SCOPE_COLS = [
    F("task_seq", "작업", "int", hidden=True),
    F("disp_id", "ID", "int", readonly=True, width=60),
    F("task_name", "STAGE·모듈", readonly=True, width=200),
    F("task_type", "유형", readonly=True, width=70),
]


def _ids(text) -> list[int]:
    return [int(x) for x in str(text or "").replace(" ", "").split(",") if x.strip().isdigit()]


@screen("02-05")
class TeamScreen(PmsScreen):
    module = "pj"
    menu_cd = "PIN03"
    in_menu = True
    name = "팀 구성"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    cond = [PJT_COND, F("include_partner", "협력업체 포함", "check")]
    head = Head(key=["pjt_seq"], fields=[F("pjt_seq", "프로젝트", "int", hidden=True), F("pjt_name", "프로젝트 명", readonly=True)])
    sheets = [Sheet(id="members", label="프로젝트 멤버", key=["team_seq"], columns=MEMBER_COLS, editable=True, row_add=True, row_delete=True),
              Sheet(id="scopes", label="맡길 수 있는 범위(STAGE·모듈)", key=["task_seq"], columns=SCOPE_COLS, editable=False, row_add=False,
                    row_delete=False)]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        pjt_seq = int((key or {}).get("pjt_seq") or cond["pjt_seq"])
        need_project(ctx, pjt_seq, "PJ_VIEW")
        p = project_or_404(s, pjt_seq)
        return {"head": {"pjt_seq": pjt_seq, "pjt_name": p.pjt_name}, "sheets": {"members": {"rows": self.member_rows(s, pjt_seq)},
                                                                              "scopes": {"rows": self.scope_rows(s, pjt_seq)}}}

    def scope_rows(self, s: Session, pjt_seq: int) -> list[dict]:
        types = type_cds(s)
        from ..common import stage_names

        names = stage_names(s)
        return [{"task_seq": t.task_seq, "disp_id": t.disp_id, "task_name": t.task_name or names.get(t.stage_seq),
                 "task_type": code_name(t.task_type_cd, session=s)}
                for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == pjt_seq, WbTask.task_type_cd.in_([types["STAGE"], types["모듈"]]))
                                   .order_by(WbTask.disp_id, WbTask.task_seq))]

    def member_rows(self, s: Session, pjt_seq: int) -> list[dict]:
        members = list(s.scalars(select(PjTeam).where(PjTeam.pjt_seq == pjt_seq).order_by(PjTeam.team_seq)))
        if not members:
            return []
        users = {u.user_seq: u for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_([m.user_seq for m in members])))}
        depts = {d.dept_seq: d.dept_name for d in s.scalars(select(SyDept))}
        scope: dict[int, list[int]] = defaultdict(list)
        for sc in s.scalars(select(PjPlScope).where(PjPlScope.team_seq.in_([m.team_seq for m in members]))):
            scope[sc.team_seq].append(sc.task_seq)
        task_names = {r["task_seq"]: r["task_name"] for r in self.scope_rows(s, pjt_seq)}
        # 배정된 말단 작업의 상태 건수(03이 판정한 `wb_task.status_cd`)와 M/M
        cnt: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        mm: dict[int, float] = defaultdict(float)
        tasks = {t.task_seq: t for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == pjt_seq))}
        ch, types = children_map(list(tasks.values())), type_cds(s)
        for a in s.scalars(select(WbTaskAssign).where(WbTaskAssign.task_seq.in_(list(tasks) or [0]))):
            t = tasks[a.task_seq]
            if t.task_type_cd != types["TASK"] or ch.get(t.task_seq):
                continue
            name = code_name(t.status_cd, session=s) or ("완료" if is_done(t) else "시작전")
            cnt[a.user_seq][name] += 1
            mm[a.user_seq] += (a.unit_pct or 0) * (t.plan_days or 0) / 30 / 100
        rows = []
        for m in members:
            u = users.get(m.user_seq)
            roles = tm.roles_of(s, m.team_seq)
            c = cnt.get(m.user_seq, {})
            rows.append({
                "team_seq": m.team_seq, "user_seq": m.user_seq, "emp_mark": {"퇴직": "퇴사", "휴직": "휴직"}.get(code_name(u.emp_status_cd, session=s), "") if u else "",
                "dept_name": depts.get(u.dept_seq) if u else None, "grade_name": code_name(u.grade_cd, session=s) if u and u.grade_cd else None,
                "roles": ",".join(tm.role_cd(s, r) for r in roles), "roles_text": ", ".join(roles),
                "pl_scope": ",".join(str(x) for x in sorted(scope.get(m.team_seq, []))),
                "pl_scope_text": ", ".join(task_names.get(x) or str(x) for x in sorted(scope.get(m.team_seq, []))), "join_from": m.join_from,
                "join_to": m.join_to, "todo_cnt": c.get("시작전", 0), "doing_cnt": c.get("진행중", 0), "delay_cnt": c.get("지연", 0),
                "done_cnt": c.get("완료", 0), "mm": round(mm.get(m.user_seq, 0.0), 1), "source_cd": m.source_cd})
        fill_help(s, rows, "user_seq", "user")
        return rows

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        pjt_seq = int((head or {}).get("pjt_seq") or 0)
        need_project(ctx, pjt_seq, "PJ_TEAM")  # 규칙 5: PM, PMO
        p = project_or_404(s, pjt_seq)
        if code_name(p.mgmt_status_cd, session=s) == "종료":
            raise Conflict("종료된 프로젝트는 고칠 수 없습니다.")
        rows = [r for r in sheets.get("members", []) if r.get("_state") in ("A", "U", "D")]
        scope_ok = {r["task_seq"] for r in self.scope_rows(s, pjt_seq)}
        errs = Errors()
        plan: list[tuple[str, int, dict, PjTeam | None]] = []
        for i, r in enumerate(rows):
            state = r["_state"]
            m = None
            if state in ("U", "D"):
                m = s.get(PjTeam, int(r["team_seq"])) if r.get("team_seq") is not None else None
                if m is None or m.pjt_seq != pjt_seq:
                    errs.add("members", i, "team_seq", "이 프로젝트의 멤버가 아닙니다. 다시 조회하십시오.")
                    continue
            if state != "D":
                self._validate(s, p, state, r, m, i, scope_ok, errs)
            plan.append((state, i, r, m))
        errs.raise_if_any("팀 구성을 확인하십시오.")
        h = History(s, pjt_seq, ctx.user.user_seq, "화면")
        actor = ctx.user.user_name or ctx.user.user_id
        done, warns = [], []
        for state, i, r, m in plan:  # 삭제 → 수정 → 추가 순으로 하면 한 저장 안에서 같은 사람을 지우고 다시 넣는 일도 된다
            if state == "D":
                done.append(self._delete(s, p, m, h))
        for state, i, r, m in plan:
            if state == "U":
                msg = self._update(s, p, m, r, h)
                if msg:
                    warns.append(msg)
                done.append(f"{self._label(s, m.user_seq)} 변경")
        for state, i, r, m in plan:
            if state == "A":
                done.append(self._add(s, p, r, h, actor))
        s.flush()
        return {"key": {"pjt_seq": pjt_seq}, "message": ("저장했습니다. " + ", ".join(x for x in done if x)).strip() + ("".join(f" [경고] {w}" for w in warns))}

    def _label(self, s: Session, user_seq: int) -> str:
        u = s.get(SyUser, user_seq)
        return f"{u.user_name}({u.emp_no or u.login_id})" if u else str(user_seq)

    def _role_names(self, s: Session, text) -> list[str]:
        out = []
        for c in str(text or "").replace(" ", "").split(","):
            if c:
                out.append(code_name(c, session=s) or c)
        return sorted(dict.fromkeys(out), key=lambda n: tm.ROLE_ORDER.index(n) if n in tm.ROLE_ORDER else 99)

    def _wanted(self, s: Session, r: dict, m: PjTeam | None) -> list[str]:
        """저장하려는 역할. 수정 행에 `roles`가 없으면 지금 역할 그대로."""
        if m is not None and "roles" not in r:
            return tm.roles_of(s, m.team_seq)
        return self._role_names(s, r.get("roles"))

    def _validate(self, s: Session, p: PjProject, state: str, r: dict, m: PjTeam | None, i: int, scope_ok: set[int], errs: Errors) -> None:
        roles = self._wanted(s, r, m)
        is_new = state == "A"
        user_seq = int(r["user_seq"]) if is_new and r.get("user_seq") not in (None, "") else (m.user_seq if m else None)
        u = s.get(SyUser, user_seq) if user_seq else None
        if is_new:
            if u is None or u.is_deleted:
                errs.add("members", i, "user_seq", "없는 사용자입니다.")
                return
            if u.emp_status_cd != tm_code(s, "1001", "재직"):
                errs.add("members", i, "user_seq", "퇴직·휴직한 사람은 팀원으로 추가할 수 없습니다.")
            if tm.member_of(s, p.pjt_seq, user_seq) is not None:
                errs.add("members", i, "user_seq", "이미 프로젝트 멤버입니다.")
        if not roles:
            errs.add("members", i, "roles", "역할을 하나 이상 고르십시오.")
        partner = u is not None and code_name(u.user_kind_cd, session=s) == "협력업체"
        if partner and roles != ["협력업체"]:  # 규칙 2 (01 8.2·8.5절)
            errs.add("members", i, "roles", "협력업체 사용자는 역할 '협력업체'만 받을 수 있습니다.")
        if not partner and "협력업체" in roles:
            errs.add("members", i, "roles", "역할 '협력업체'는 협력업체 사용자만 받을 수 있습니다.")
        cur = set(tm.roles_of(s, m.team_seq)) if m is not None else set()
        for fixed, why in (("PM", "PM 역할은 ERP 차수등록에서만 바뀝니다."), ("PMO", "PMO는 기본정보(02-04)에서 지정합니다.")):
            if (fixed in roles) != (fixed in cur):
                errs.add("members", i, "roles", why)
        scope = _ids(r.get("pl_scope"))
        if scope and "PL" not in roles and "PL" not in cur:  # 지금 PL인 사람이 PL을 빼는 저장이면 남은 범위는 함께 지운다
            errs.add("members", i, "pl_scope", "맡긴 범위는 역할 PL에게만 둘 수 있습니다.")
        for x in scope:
            if x not in scope_ok:
                errs.add("members", i, "pl_scope", f"맡길 수 없는 행입니다(STAGE·모듈 행만): {x}")
        jf = r.get("join_from") if "join_from" in r else (m.join_from if m else None)
        jt = r.get("join_to") if "join_to" in r else (m.join_to if m else None)
        if jf and jt and jt < jf:
            errs.add("members", i, "join_to", "참여 종료일은 참여 시작일보다 빠를 수 없습니다.")

    def _set_scope(self, s: Session, m: PjTeam, scope_text, roles: list[str]) -> None:
        for sc in s.scalars(select(PjPlScope).where(PjPlScope.team_seq == m.team_seq)):
            s.delete(sc)
        s.flush()
        if "PL" in roles:
            for x in dict.fromkeys(_ids(scope_text)):
                s.add(PjPlScope(team_seq=m.team_seq, task_seq=x))
        s.flush()

    def _add(self, s: Session, p: PjProject, r: dict, h: History, actor: str) -> str:
        user_seq = int(r["user_seq"])
        roles = self._role_names(s, r.get("roles"))
        m = PjTeam(pjt_seq=p.pjt_seq, user_seq=user_seq, join_from=r.get("join_from") or clock.today(), join_to=r.get("join_to"), source_cd="화면",
                   is_active=tm.is_active_on(r.get("join_to")))
        s.add(m)
        s.flush()
        for name in roles:
            tm.add_role(s, m, name)
        self._set_scope(s, m, r.get("pl_scope"), roles)
        label = self._label(s, user_seq)
        h.add("팀 구성", "멤버 추가", after=f"{label}: {', '.join(roles)}")
        audit("프로젝트역할변경", "pj_team", m.team_seq, f"{p.erp_pjt_no} {label}", None, {"roles": roles}, pjt_seq=p.pjt_seq, session=s)
        nt_put("PJ-TEAM-ADD", [user_seq], {"pjt_seq": p.pjt_seq, "ref_table": "pj_team", "ref_seq": m.team_seq},
               {"pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "actor_name": actor, "roles": ", ".join(roles), "pjt_seq": p.pjt_seq},
               dedup_key=f"{p.pjt_seq}:{user_seq}:{m.team_seq}", session=s)
        return f"{label} 추가"

    def _update(self, s: Session, p: PjProject, m: PjTeam, r: dict, h: History) -> str | None:
        label = self._label(s, m.user_seq)
        want = self._wanted(s, r, m)
        before = tm.roles_of(s, m.team_seq)
        if before != want:
            for name in before:
                if name not in want:
                    tm.drop_role(s, m, name)
            for name in want:
                tm.add_role(s, m, name)
            h.add("팀 구성", "역할", before=f"{label}: {', '.join(before)}", after=f"{label}: {', '.join(want)}")
            audit("프로젝트역할변경", "pj_team", m.team_seq, f"{p.erp_pjt_no} {label}", {"roles": before}, {"roles": want}, pjt_seq=p.pjt_seq, session=s)
        if "pl_scope" in r or before != want:
            old_scope = sorted(x.task_seq for x in s.scalars(select(PjPlScope).where(PjPlScope.team_seq == m.team_seq)))
            self._set_scope(s, m, r.get("pl_scope") if "pl_scope" in r else ",".join(map(str, old_scope)), want)
            new_scope = sorted(x.task_seq for x in s.scalars(select(PjPlScope).where(PjPlScope.team_seq == m.team_seq)))
            if old_scope != new_scope:
                h.add("팀 구성", "맡긴 범위", before=f"{label}: {old_scope}", after=f"{label}: {new_scope}")
        warn = None
        for field, item in (("join_from", "참여 시작일"), ("join_to", "참여 종료일")):
            if field in r and r[field] != getattr(m, field):
                h.add("팀 구성", item, before=f"{label}: {getattr(m, field) or ''}", after=f"{label}: {r[field] or ''}")
                setattr(m, field, r[field])
        m.is_active = tm.is_active_on(m.join_to)
        if m.join_to is not None:
            n = tm.unfinished_assignments(s, p.pjt_seq, m.user_seq)
            if n:
                warn = f"{label}: 참여 종료일 뒤에도 끝나지 않은 배정 작업이 {n}건 남아 있습니다."
        return warn

    def _delete(self, s: Session, p: PjProject, m: PjTeam, h: History) -> str:
        label = self._label(s, m.user_seq)
        if m.user_seq == p.pm_user_seq:  # 규칙 1
            raise Conflict(f"{label}은(는) 프로젝트 PM이라 지울 수 없습니다. PM은 ERP 차수등록에서 바뀝니다.")
        if m.user_seq == p.pmo_user_seq:
            raise Conflict(f"{label}은(는) PMO입니다. PMO는 기본정보(02-04)에서 바꿉니다.")
        n = tm.unfinished_assignments(s, p.pjt_seq, m.user_seq)  # 규칙 4
        if n:
            raise Conflict(f"{label}은(는) 끝나지 않은 작업 {n}건에 배정되어 있어 삭제할 수 없습니다. 작업의 담당자를 바꾼 뒤 삭제하십시오.")
        roles = tm.roles_of(s, m.team_seq)
        for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.approver_user_seq == m.user_seq)):
            h.add("작업", "승인자", before=label, after=None, task=t, label=f"{t.disp_id or ''} {t.task_name or ''}".strip())
            t.approver_user_seq = None  # 팀원이 아닌 사람이 승인자로 남지 않게(기본 승인자는 PM)
        for sc in list(s.scalars(select(PjPlScope).where(PjPlScope.team_seq == m.team_seq))):
            s.delete(sc)
        for role in list(s.scalars(select(PjTeamRole).where(PjTeamRole.team_seq == m.team_seq))):
            s.delete(role)
        s.flush()  # 딸린 행을 먼저 지운다(모델에 relationship이 없어 지우는 순서를 정해 주지 않으면 외래 키에 걸린다)
        s.delete(m)
        s.flush()
        h.add("팀 구성", "멤버 삭제", before=f"{label}: {', '.join(roles)}")
        audit("프로젝트역할변경", "pj_team", m.team_seq, f"{p.erp_pjt_no} {label}", {"roles": roles}, None, pjt_seq=p.pjt_seq, session=s)
        return f"{label} 삭제"


def tm_code(s: Session, major: str, name: str) -> str:
    from plant_common.codes import code

    return code(major, name, session=s)
