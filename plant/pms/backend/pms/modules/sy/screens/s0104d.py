"""01-04D 사용자 상세 (설계서 01 5.4절의 "상세 창") — 화면 ID `01-04D`는 설계서에 없는 구현용 ID다(12절).

공용 화면 틀에는 팝업 창이 없어 사용자 목록(01-04)에서 행을 두 번 누르면 이 화면이 탭으로 열린다(구현 안내 2절).

탭: `기본정보`(머리. ERP에서 온 칸은 모두 회색) / `권한그룹`(체크 목록, 저장) / `참여 프로젝트`(02 팀 구성 읽기. 조회자가 볼 수 없는 프로젝트는
번호·역할만 보이고 이름은 "볼 수 없는 프로젝트"로 가린다, 01 8.6절) / `소속 이력` /
`접속 기록`(최근 50건) / `변경 기록`(감사 기록).

저장은 권한그룹 탭의 체크만 반영한다(`s0104.change_groups`: 규칙 4·6·7). 저장하면 권한 검토 표시(`role_review_yn`)가 꺼진다(규칙 4).
머리의 값은 서버가 읽기 전용으로 취급한다(요청 값을 믿지 않는다).
"""

from __future__ import annotations

from sqlalchemy import and_, or_, select

from plant_common.codes import code_name
from plant_common.errors import Invalid, NotFound
from plant_common.screen import F, Head, ScreenContext, Sheet, Tab, screen

from ....screenbase import PmsScreen
from ..models import SyAuditLog, SyBizUnit, SyDept, SyLoginLog, SyRoleGroup, SyRoleGroupMember, SyUser, SyUserHist
from ..access import visible_projects
from ..org import dept_name_at
from ..services import audit
from .s0104 import change_groups

HEAD_FIELDS = [
    F("user_seq", "사용자", "int", hidden=True),
    F("login_id", "사용자ID", readonly=True),
    F("emp_no", "사번", readonly=True),
    F("user_name", "이름", readonly=True),
    F("email", "이메일", readonly=True),
    F("dept_name", "부서", readonly=True),
    F("biz_unit_name", "사업부", readonly=True),
    F("grade_cd", "직급", "code", major="1003", readonly=True),
    F("duty_cd", "직책", "code", major="1004", readonly=True),
    F("emp_status_cd", "재직구분", "code", major="1001", readonly=True),
    F("emp_type_cd", "고용형태", "code", major="1002", readonly=True),
    F("user_kind_cd", "사용자구분", "code", major="1005", readonly=True),
    F("partner_name", "소속업체", readonly=True),
    F("acct_status_cd", "계정상태", "code", major="1006", readonly=True),
    F("stop_reason_cd", "중지사유", "code", major="1016", readonly=True),
    F("stop_note", "중지 사유 내용", readonly=True),
    F("last_login_at", "최종접속일", "datetime", readonly=True),
    F("sync_changed_at", "동기화일시", "datetime", readonly=True),
    F("role_review_yn", "권한 검토", "check", readonly=True),
]
GROUP_COLS = [
    F("group_seq", "권한그룹", "int", hidden=True),
    F("group_cd", "그룹코드", readonly=True, width=100),
    F("group_name", "그룹명", readonly=True, width=140),
    F("scope_cd", "조회범위", "code", major="1011", readonly=True, width=90),
    F("member", "소속", "check", width=60),
    F("how", "들어온 방식", readonly=True, width=80),
]
PROJECT_COLS = [
    F("team_seq", "팀 구성", "int", hidden=True),
    F("pjt_no", "프로젝트번호", readonly=True, width=140),
    F("pjt_name", "프로젝트명", readonly=True, width=220),
    F("roles", "역할", readonly=True, width=140),
    F("status", "상태", readonly=True, width=80),
    F("join_from", "참여 시작일", "date", readonly=True, width=100),
]
HIST_COLS = [
    F("user_hist_seq", "이력", "int", hidden=True),
    F("valid_from", "유효시작일", "date", readonly=True, width=100),
    F("valid_to", "유효종료일", "date", readonly=True, width=100),
    F("dept_name", "부서", readonly=True, width=140),
    F("grade_cd", "직급", "code", major="1003", readonly=True, width=70),
    F("duty_cd", "직책", "code", major="1004", readonly=True, width=70),
    F("emp_status_cd", "재직구분", "code", major="1001", readonly=True, width=70),
    F("cause", "원인", readonly=True, width=70),
]
LOGIN_COLS = [
    F("login_seq", "기록", "int", hidden=True),
    F("attempted_at", "일시", "datetime", readonly=True, width=140),
    F("result_cd", "결과", "code", major="1013", readonly=True, width=100),
    F("client_ip", "접속 IP", readonly=True, width=110),
    F("auth_method", "인증방식", readonly=True, width=70),
    F("user_agent", "브라우저", readonly=True, width=260),
]
AUDIT_COLS = [
    F("audit_seq", "기록", "int", hidden=True),
    F("occurred_at", "일시", "datetime", readonly=True, width=140),
    F("actor_label", "처리자", readonly=True, width=110),
    F("event_cd", "이벤트", "code", major="1014", readonly=True, width=110),
    F("target_label", "대상", readonly=True, width=140),
    F("before_val", "변경 전", readonly=True, width=180),
    F("after_val", "변경 후", readonly=True, width=180),
    F("reason", "사유", readonly=True, width=160),
]


def _sheet(sid: str, label: str, key: str, cols: list, **kw) -> Sheet:
    return Sheet(id=sid, label=label, key=[key], columns=cols, editable=kw.pop("editable", False), row_add=False,
                 row_delete=False, **kw)


@screen("01-04D")
class UserDetailScreen(PmsScreen):
    module = "sy"
    menu_cd = "SET01"  # 01-04가 여는 상세 화면. 메뉴에 잎으로 보이지 않는다
    in_menu = False
    name = "사용자 상세"
    kind = "입력"
    buttons = ["query", "save"]
    cond = [F("user_seq", "사용자", "int")]
    head = Head(key=["user_seq"], fields=HEAD_FIELDS)
    tabs = [
        Tab(id="basic", label="기본정보", blocks=[], head_fields=[f.name for f in HEAD_FIELDS if not f.hidden]),
        Tab(id="groups", label="권한그룹", blocks=["groups"]),
        Tab(id="projects", label="참여 프로젝트", blocks=["projects"]),
        Tab(id="hist", label="소속 이력", blocks=["hist"]),
        Tab(id="logins", label="접속 기록", blocks=["logins"]),
        Tab(id="audits", label="변경 기록", blocks=["audits"]),
    ]
    sheets = [
        _sheet("groups", "권한그룹", "group_seq", GROUP_COLS, editable=True),
        _sheet("projects", "참여 프로젝트", "team_seq", PROJECT_COLS),
        _sheet("hist", "소속 이력", "user_hist_seq", HIST_COLS),
        _sheet("logins", "접속 기록", "login_seq", LOGIN_COLS),
        _sheet("audits", "변경 기록", "audit_seq", AUDIT_COLS),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        seq = (key or {}).get("user_seq") or cond.get("user_seq")
        if not seq:
            return {"head": None, "sheets": {}}
        u = s.get(SyUser, int(seq))
        if u is None or u.is_deleted:
            raise NotFound("사용자가 없습니다.")
        dept = s.get(SyDept, u.dept_seq) if u.dept_seq else None
        bu = s.get(SyBizUnit, dept.biz_unit_seq) if dept else None
        head = {f.name: getattr(u, f.name, None) for f in HEAD_FIELDS if f.name not in ("dept_name", "biz_unit_name")}
        head.update(dept_name=dept.dept_name if dept else None, biz_unit_name=bu.biz_unit_name if bu else None)
        return {"head": head, "sheets": {
            "groups": {"rows": self._groups(s, u)},
            "projects": {"rows": self._projects(s, u, ctx.user.user_seq)},
            "hist": {"rows": self._hist(s, u)},
            "logins": {"rows": self._logins(s, u)},
            "audits": {"rows": self._audits(s, u)},
        }}

    def _groups(self, s, u: SyUser) -> list[dict]:
        mem = {m.group_seq: m for m in s.scalars(select(SyRoleGroupMember).where(SyRoleGroupMember.user_seq == u.user_seq))}
        rows = []
        for g in s.scalars(select(SyRoleGroup).where(SyRoleGroup.use_yn == True)  # noqa: E712
                           .order_by(SyRoleGroup.sort_no, SyRoleGroup.group_seq)):
            m = mem.get(g.group_seq)
            rows.append({"group_seq": g.group_seq, "group_cd": g.group_cd, "group_name": g.group_name, "scope_cd": g.scope_cd,
                         "member": m is not None, "how": ("자동" if m.auto_yn else "수동") if m else None})
        return rows

    def _projects(self, s, u: SyUser, viewer_seq: int) -> list[dict]:
        """02의 팀 구성(읽기). 02 모델이 없으면 빈 목록. 조회자(`viewer_seq`)가 볼 수 없는 프로젝트는 이름을 가린다(번호·역할은 남긴다)."""
        try:
            from pms.modules.pj.models import PjProject, PjTeam, PjTeamRole
        except ModuleNotFoundError:
            return []
        roles: dict[int, list[str]] = {}
        teams = s.execute(select(PjTeam, PjProject).join(PjProject, PjProject.pjt_seq == PjTeam.pjt_seq)
                          .where(PjTeam.user_seq == u.user_seq).order_by(PjTeam.join_from.desc(), PjTeam.team_seq)).all()
        if teams:
            for tseq, rcd in s.execute(select(PjTeamRole.team_seq, PjTeamRole.role_cd).where(
                    PjTeamRole.team_seq.in_([t.team_seq for t, _ in teams])).order_by(PjTeamRole.role_cd)):
                roles.setdefault(tseq, []).append(code_name(rcd))
        visible = set(s.scalars(select(PjProject.pjt_seq).where(PjProject.pjt_seq.in_({p.pjt_seq for _, p in teams} or {-1}),
                                                                PjProject.pjt_seq.in_(visible_projects(s, viewer_seq)))))
        return [{"team_seq": t.team_seq, "pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name if p.pjt_seq in visible else "볼 수 없는 프로젝트", "roles": ", ".join(roles.get(t.team_seq, [])),
                 "status": code_name(p.mgmt_status_cd), "join_from": t.join_from} for t, p in teams]

    def _hist(self, s, u: SyUser) -> list[dict]:
        rows = []
        for h in s.scalars(select(SyUserHist).where(SyUserHist.user_seq == u.user_seq).order_by(SyUserHist.valid_from.desc())):
            rows.append({"user_hist_seq": h.user_hist_seq, "valid_from": h.valid_from, "valid_to": h.valid_to,
                         "dept_name": dept_name_at(s, h.dept_seq, h.valid_from) if h.dept_seq else None, "grade_cd": h.grade_cd,
                         "duty_cd": h.duty_cd, "emp_status_cd": h.emp_status_cd, "cause": h.cause})
        return rows

    def _logins(self, s, u: SyUser) -> list[dict]:
        return [{c.name: getattr(r, c.name) for c in LOGIN_COLS} for r in s.scalars(
            select(SyLoginLog).where(SyLoginLog.user_seq == u.user_seq).order_by(SyLoginLog.attempted_at.desc(),
                                                                                  SyLoginLog.login_seq.desc()).limit(50))]

    def _audits(self, s, u: SyUser) -> list[dict]:
        q = (select(SyAuditLog).where(or_(and_(SyAuditLog.target_table == "sy_user", SyAuditLog.target_seq == u.user_seq),
                                          and_(SyAuditLog.target_table == "sy_role_group_member",
                                               SyAuditLog.target_seq == u.user_seq)))
             .order_by(SyAuditLog.audit_seq.desc()).limit(200))
        return [{c.name: getattr(r, c.name) for c in AUDIT_COLS} for r in s.scalars(q)]

    # ---------- 저장: 권한그룹 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        seq = (head or {}).get("user_seq")
        if not seq:
            raise Invalid("저장할 사용자가 없습니다.")
        u = s.get(SyUser, int(seq))
        if u is None or u.is_deleted:
            raise NotFound("사용자가 없습니다.")
        wanted: dict[int, bool] = {}
        for r in sheets.get("groups", []):
            if r.get("_state") in ("A", "U") and r.get("group_seq") is not None:
                wanted[int(r["group_seq"])] = bool(r.get("member"))
        changes = change_groups(s, u, wanted, actor_seq=ctx.user.user_seq, actor_name=ctx.user.user_name or ctx.user.user_id)
        cleared = bool(u.role_review_yn)
        if cleared:  # 규칙 4: 권한그룹 탭에서 저장해도 권한 검토 표시가 꺼진다
            u.role_review_yn = False
            s.flush()
            audit("계정상태변경", "sy_user", u.user_seq, u.login_id, {"role_review": True}, {"role_review": False},
                  "권한그룹 저장으로 권한 검토 완료", session=s)
        msg = ", ".join(changes) if changes else "바뀐 권한그룹이 없습니다."
        return {"key": {"user_seq": u.user_seq}, "message": f"저장했습니다. {msg}" + (" 권한 검토 표시를 껐습니다." if cleared else "")}
