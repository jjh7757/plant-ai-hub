"""프로젝트 접근 판정과 엑셀 다운로드 검사 (설계서 01 7.1절 3, 7.2·7.3·7.4절, 8.2~8.5절, 9.5절).

| 처리 | 설명 |
|---|---|
| `user_scope(s, user_seq)` | 조회범위 코드(1011): 권한그룹들의 조회범위와 직책에서 오는 `부서` 중 가장 넓은 것 |
| `project_access(s, user_seq, pjt_seq)` | `{visible, roles, reason}` — 7.2절 표의 1~6을 그 순서대로 판정한다. `roles`는 1010의 코드 **이름**(`"PM"`, `"PL"`, `"팀원"`, `"PMO"`, `"조회"`, `"협력업체"`) |
| `visible_projects(s, user_seq)` | `select(PjProject.pjt_seq)` — 목록은 `Xxx.pjt_seq.in_(visible_projects(s, user_seq))`로 건다. 한 행씩 판정하지 않는다 |
| `can(s, user_seq, pjt_seq, action_cd)` | 8.3절 역할 × 기능 기본표(`ROLE_ACTIONS`). △(조건부)는 참이다 — 행 단위 조건은 부른 쪽이 덧붙인다 |
| `in_group(s, user_seq, group_cd)` | 사용 중인 권한그룹에 들었는가(화면 버튼의 그룹 제한, 8.6절) |
| `check_excel_download(...)`, `finish_excel_download(...)` | 7.4절 |

`project_access`(파이썬으로 한 프로젝트)와 `visible_projects`(SQL로 모든 프로젝트)는 **같은 답**을 내야 한다. 둘 중 하나를 고치면 다른 쪽도 고치고
`tests/sy/test_access.py`의 일치 시험을 돌린다. 02(`pj`) 모델은 순환 import를 피하려고 함수 안에서 불러온다.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from sqlalchemy import and_, false, or_, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.codes import code, code_name

from .models import SyCode, SyDownloadLog, SyMenu, SyUser
from .org import dept_tree
from .services import config, config_list, dept_of, grade_level, group_members, groups_of, nt_put

# ---------------------------------------------------------------- 상수

SCOPE_PROJECT, SCOPE_DEPT, SCOPE_ALL = "참여 프로젝트", "부서", "전사"
_SCOPE_RANK = {SCOPE_PROJECT: 1, SCOPE_DEPT: 2, SCOPE_ALL: 3}

ROLE_PM, ROLE_PL, ROLE_MEMBER, ROLE_PMO, ROLE_VIEW, ROLE_PARTNER = "PM", "PL", "팀원", "PMO", "조회", "협력업체"
SCOPE_READER = "범위조회"  # 8.3절 "범위 조회" 열: 역할 없이 조회범위로 들어온 사람

_ALL = {ROLE_PM, ROLE_PL, ROLE_MEMBER, ROLE_PMO, ROLE_VIEW, ROLE_PARTNER, SCOPE_READER}
_READERS = {ROLE_PM, ROLE_PL, ROLE_MEMBER, ROLE_PMO, ROLE_VIEW, SCOPE_READER}

# 8.3절 표. 동작 코드는 표의 글자 그대로. ○와 △는 모두 포함한다(△의 행 단위 조건은 그 문서가 덧붙인다).
ROLE_ACTIONS: dict[str, set[str]] = {
    "PJ_VIEW": set(_ALL),  # 협력업체는 요약정보·작업만(△): 어느 탭인지는 그 화면이 본다
    "PJ_EDIT": {ROLE_PM, ROLE_PMO},
    "PJ_TEAM": {ROLE_PM, ROLE_PMO},
    "WB_EDIT": {ROLE_PM, ROLE_PL},  # PL은 맡긴 범위(pj_pl_scope)만 — 02가 덧붙인다
    "WB_BASELINE": {ROLE_PM},
    "WK_ACTUAL": {ROLE_PM, ROLE_PL, ROLE_MEMBER, ROLE_PMO, ROLE_PARTNER},
    "WK_APPROVE": {ROLE_PM, ROLE_PL, ROLE_MEMBER, ROLE_PMO},
    "WK_OVERRUN": {ROLE_PM, ROLE_PL, ROLE_MEMBER, ROLE_PARTNER},
    "WK_OVERRUN_OK": {ROLE_PM},
    "WK_CATCHUP": {ROLE_PM},
    "WK_CATCHUP_OK": {ROLE_PMO},
    "WK_DELAY_VIEW": set(_READERS),
    "GR_REQUEST": {ROLE_PM},
    "GR_CHECK": {ROLE_PM, ROLE_PL, ROLE_MEMBER, ROLE_PMO},
    "GR_APPROVE": {ROLE_PMO},
    "IS_CREATE": {ROLE_PM, ROLE_PL, ROLE_MEMBER, ROLE_PMO, ROLE_PARTNER},
    "IS_ACT": {ROLE_PM, ROLE_PL, ROLE_MEMBER, ROLE_PMO, ROLE_PARTNER},
    "RK_EDIT": {ROLE_PM, ROLE_PL, ROLE_MEMBER, ROLE_PMO},
    "DV_UPLOAD": {ROLE_PM, ROLE_PL, ROLE_MEMBER, ROLE_PARTNER},
    "DV_OPEN": {ROLE_PM, ROLE_PL, ROLE_MEMBER, ROLE_PMO, ROLE_VIEW, ROLE_PARTNER},  # 범위 조회는 파일을 못 연다(7.2절)
    "IS_VIEW": set(_READERS),
    "MF_VIEW": set(_READERS),
    "MF_EDIT": {ROLE_PM, ROLE_PL},
    "MF_LINK": {ROLE_PM, ROLE_PL, ROLE_MEMBER},
    "CT_VIEW": {ROLE_PM, ROLE_PMO, SCOPE_READER},  # 범위 조회는 전사 범위만(△)
    "XL_DOWN": set(_ALL),  # 실제 허용은 7.4절(check_excel_download)이 정한다
}
# 범위 조회 열이 "전사 범위만"인 동작
SCOPE_READER_FULL_ONLY = {"CT_VIEW"}

CONTROLLED_LEVEL = 4  # 통제기술
SECRET_LEVEL = 3  # 대외비 이상

# ---------------------------------------------------------------- 사용자 범위


def in_group(s: Session, user_seq: int, group_cd: str) -> bool:
    """사용 중인 권한그룹 `group_cd`에 든 사람인가."""
    return any(g.group_cd == group_cd for g in groups_of(s, user_seq))


def user_scope(s: Session, user_seq: int) -> str:
    """조회범위 코드값(1011). 그룹들의 조회범위와 직책(`01.org.scope_duties`)에서 오는 `부서` 중 가장 넓은 것(7.1절 3)."""
    best = 1
    for g in groups_of(s, user_seq):
        best = max(best, _SCOPE_RANK.get(code_name(g.scope_cd), 1))
    if best < _SCOPE_RANK[SCOPE_DEPT]:
        u = s.get(SyUser, user_seq)
        if u is not None and u.duty_cd and code_name(u.duty_cd) in config_list("01.org.scope_duties", [], session=s):
            best = _SCOPE_RANK[SCOPE_DEPT]
    name = next(n for n, r in _SCOPE_RANK.items() if r == best)
    return code("1011", name, session=s)


def _scope_name(s: Session, user_seq: int) -> str:
    return code_name(user_scope(s, user_seq))


def _is_partner(u: SyUser) -> bool:
    return u.user_kind_cd == code("1005", "협력업체")


def _controlled_grades(s: Session) -> list[str]:
    return [c.code_cd for c in s.scalars(select(SyCode).where(SyCode.major_cd == "1008"))
            if int(c.num_val or 0) >= CONTROLLED_LEVEL]


def _tree_of_user(s: Session, u: SyUser) -> set[int]:
    # 부서 트리는 `org.dept_tree`(7.3절): 자기 부서 + 하위 + 후속 부서 규칙
    return dept_tree(s, u.dept_seq) if u.dept_seq is not None else set()


# ---------------------------------------------------------------- 7.2절 프로젝트 접근 판정


def _deny(reason: str) -> dict:
    return {"visible": False, "roles": [], "reason": reason}


def project_access(s: Session, user_seq: int, pjt_seq: int) -> dict:
    """7.2절 표의 1~6을 순서대로. `{"visible": bool, "roles": [역할 이름…], "reason": "참여"|"전사 범위"|"부서 범위"|거부 사유}`."""
    from ..pj.models import PjProject, PjTeam, PjTeamRole

    u = s.get(SyUser, user_seq)
    pj = s.get(PjProject, pjt_seq)
    if u is None:
        return _deny("없는 사용자")
    if pj is None:
        return _deny("없는 프로젝트")
    # 1 참여
    team = s.scalars(select(PjTeam).where(PjTeam.pjt_seq == pjt_seq, PjTeam.user_seq == user_seq,
                                          PjTeam.is_active == True)).first()  # noqa: E712
    if team is not None:
        roles = [code_name(r) for r in s.scalars(select(PjTeamRole.role_cd).where(PjTeamRole.team_seq == team.team_seq)
                                                  .order_by(PjTeamRole.role_cd))]
        return {"visible": True, "roles": roles, "reason": "참여"}
    reason, deny = _scope_access(s, u, pj)
    if reason is not None:
        return {"visible": True, "roles": [], "reason": reason}
    return _deny(deny)


def _scope_access(s: Session, u: SyUser, pj) -> tuple[str | None, str]:
    """7.2절 표의 2~6: 팀 구성과 상관없이 조회범위만으로 볼 수 있는가. (`"전사 범위"`|`"부서 범위"`|None, 거부 사유)."""
    from ..pj.models import PjTeam

    # 2 통제기술은 팀 구성원만
    if grade_level(pj.sec_grade_cd, session=s) >= CONTROLLED_LEVEL:
        return None, "통제기술 프로젝트는 팀 구성원만 볼 수 있습니다."
    # 3 협력업체는 참여만
    if _is_partner(u):
        return None, "협력업체 계정은 참여한 프로젝트만 볼 수 있습니다."
    scope = _scope_name(s, u.user_seq)
    # 4 전사
    if scope == SCOPE_ALL:
        return "전사 범위", ""
    # 5 부서
    if scope == SCOPE_DEPT and u.dept_seq is not None:
        depts = _tree_of_user(s, u)
        if pj.resp_dept_seq in depts:
            return "부서 범위", ""
        member_in = s.scalars(
            select(PjTeam.team_seq).join(SyUser, SyUser.user_seq == PjTeam.user_seq)
            .where(PjTeam.pjt_seq == pj.pjt_seq, PjTeam.is_active == True, SyUser.dept_seq.in_(depts))  # noqa: E712
            .limit(1)).first()
        if member_in is not None:
            return "부서 범위", ""
    # 6
    return None, "조회 범위 밖의 프로젝트입니다."


def visible_projects(s: Session, user_seq: int):
    """`pjt_seq`를 돌려주는 SELECT. 목록·대시보드는 `Xxx.pjt_seq.in_(visible_projects(s, user_seq))`로 건다(7.2절 끝).

    `project_access`와 같은 답이어야 한다(같은 규칙을 SQL로 쓴 것).
    """
    from ..pj.models import PjProject, PjTeam

    u = s.get(SyUser, user_seq)
    if u is None:
        return select(PjProject.pjt_seq).where(false())
    member = select(PjTeam.pjt_seq).where(PjTeam.user_seq == user_seq, PjTeam.is_active == True)  # noqa: E712
    parts: list[Any] = [PjProject.pjt_seq.in_(member)]  # 1 (통제기술도 팀 구성원이면 보인다)
    if not _is_partner(u):  # 3
        not_controlled = PjProject.sec_grade_cd.not_in(_controlled_grades(s) or [""])  # 2
        scope = _scope_name(s, user_seq)
        if scope == SCOPE_ALL:  # 4
            parts.append(not_controlled)
        elif scope == SCOPE_DEPT and u.dept_seq is not None:  # 5
            depts = _tree_of_user(s, u)
            member_dept = (select(PjTeam.pjt_seq).join(SyUser, SyUser.user_seq == PjTeam.user_seq)
                           .where(PjTeam.is_active == True, SyUser.dept_seq.in_(depts)))  # noqa: E712
            parts.append(and_(not_controlled, or_(PjProject.resp_dept_seq.in_(depts), PjProject.pjt_seq.in_(member_dept))))
    return select(PjProject.pjt_seq).where(or_(*parts))


# ---------------------------------------------------------------- 8.3절 역할 × 기능


def can(s: Session, user_seq: int, pjt_seq: int, action_cd: str) -> bool:
    """그 프로젝트에서 사용자가 `action_cd`(8.3절의 동작 코드)를 할 수 있는가.

    볼 수 없는 프로젝트면 거짓. △(조건부) 칸은 참이고, 행 단위 조건("자기 담당만", "지정 승인자만", "맡긴 범위만")은 부른 쪽이 덧붙인다.
    역할이 없는 사람(범위로 들어온 사람, 역할 행이 없는 참여자)은 "범위 조회" 열을 따른다.
    """
    if action_cd not in ROLE_ACTIONS:
        raise ValueError(f"8.3절에 없는 동작 코드입니다: {action_cd}")
    acc = project_access(s, user_seq, pjt_seq)
    if not acc["visible"]:
        return False
    allowed = ROLE_ACTIONS[action_cd]
    if any(r in allowed for r in acc["roles"]):
        return True
    if SCOPE_READER not in allowed:
        return False
    # 판정은 합집합이다(8.2절): 역할로는 안 되어도 조회범위로 들어올 수 있는 사람이면 "범위 조회" 열을 함께 본다.
    # 예: 전사 범위 임원이 어느 프로젝트의 `조회` 역할이어도 `CT_VIEW`를 잃지 않는다.
    if acc["roles"] or acc["reason"] == "참여":
        from ..pj.models import PjProject

        reason, _ = _scope_access(s, s.get(SyUser, user_seq), s.get(PjProject, pjt_seq))
        if acc["roles"] and reason is None:
            return False
        if not acc["roles"] and reason is None:
            reason = "참여"  # 역할 행이 없는 참여자는 범위 조회 열을 따른다
    else:
        reason = acc["reason"]
    if action_cd in SCOPE_READER_FULL_ONLY:
        return reason == "전사 범위"
    return True


# ---------------------------------------------------------------- 7.4절 엑셀 다운로드 검사


def _grade_name(code_cd: str | None) -> str:
    return code_name(code_cd) or ""


def _min_grade_code(s: Session) -> str:
    return code("1008", "공개", session=s)


def check_excel_download(s: Session, user_seq: int, menu_cd: str, pjt_seqs, reason: str | None = None, *,
                         row_count: int = 0, always_log: bool = False) -> dict:
    """엑셀 다운로드를 7.4절대로 검사하고 필요하면 `sy_download_log`에 남긴다.

    - `pjt_seqs`: 내보낼 **행마다** 그 행의 프로젝트(`None` = 프로젝트에 속하지 않는 행 → 등급 공개로 본다). 행 수는 `max(len, row_count)`.
    - 프로젝트마다 판정한다. 공개·사내는 볼 수 있으면 허용, 대외비는 협력업체가 아니고 (PM·PMO·PL 역할 또는 그룹의 `대외비 엑셀 허용`),
      통제기술은 그 프로젝트의 PM 역할만. 대외비 이상 행이 나가려면 사유(`01.excel.secret_reason_min`자 이상)가 필요하다.
    - 결과 `허용`·`일부허용`(허용된 프로젝트의 행만 나감)·`거부`(나갈 행이 없음)·`사유필요`(사유가 없거나 짧음 — 기록하지 않는다).
    - 기록: 대외비 이상 행이 있었으면(거부도) 또는 `always_log`면 `sy_download_log` 한 줄. 통제기술이 실제로 나가면 알림 `SY-SECRET-DOWNLOAD`.
    - 반환: `{result, allowed_pjt_seqs, excluded(빠진 pjt_seq), excluded_rows, row_count(나가는 행 수), dl_seq, header_line,
      secret_projects, message, min_reason}`.
    """
    from ..pj.models import PjProject

    rows = list(pjt_seqs or [])
    total = max(len(rows), int(row_count or 0))
    per_project = Counter(p for p in rows if p is not None)
    no_project_rows = total - sum(per_project.values())
    u = s.get(SyUser, user_seq)
    partner = u is not None and _is_partner(u)
    group_ok = any(g.secret_excel_yn for g in groups_of(s, user_seq))

    allowed: list[int] = []
    excluded: list[int] = []
    secret_projects: list[dict] = []  # 대외비 이상 행이 있는 프로젝트 전부(허용 여부 표시)
    excluded_detail: list[dict] = []
    for pjt in sorted(per_project):
        pj = s.get(PjProject, pjt)
        level = grade_level(pj.sec_grade_cd, session=s) if pj is not None else 0
        acc = project_access(s, user_seq, pjt)
        ok, why = False, None
        if pj is None:
            why = "없는 프로젝트"
        elif not acc["visible"]:
            why = acc["reason"]
        elif level >= CONTROLLED_LEVEL:
            ok = ROLE_PM in acc["roles"]
            why = None if ok else "통제기술 프로젝트는 PM만 내려받을 수 있습니다."
        elif level >= SECRET_LEVEL:
            ok = (not partner) and (bool({ROLE_PM, ROLE_PMO, ROLE_PL} & set(acc["roles"])) or group_ok)
            why = None if ok else ("협력업체 계정은 대외비 자료를 내려받을 수 없습니다." if partner
                                   else "대외비 프로젝트는 PM·PMO·PL이거나 대외비 엑셀 허용 그룹이어야 합니다.")
        else:
            ok = True
        (allowed if ok else excluded).append(pjt)
        if not ok:
            excluded_detail.append({"pjt_seq": pjt, "pjt_no": pj.erp_pjt_no if pj else None,
                                    "pjt_name": pj.pjt_name if pj else None, "rows": per_project[pjt], "reason": why})
        if level >= SECRET_LEVEL:
            secret_projects.append({"pjt_seq": pjt, "pjt_no": pj.erp_pjt_no, "pjt_name": pj.pjt_name,
                                    "grade_cd": pj.sec_grade_cd, "grade": _grade_name(pj.sec_grade_cd), "level": level,
                                    "allowed": ok, "rows": per_project[pjt]})

    excluded_rows = sum(per_project[p] for p in excluded)
    out_rows = no_project_rows + sum(per_project[p] for p in allowed)
    allowed_secret = [p for p in secret_projects if p["allowed"]]
    need_log = bool(secret_projects) or always_log
    min_len = int(config("01.excel.secret_reason_min", 10, session=s) or 10)
    reason_text = (reason or "").strip()

    result = {"result": "허용", "allowed_pjt_seqs": allowed, "excluded": excluded, "excluded_detail": excluded_detail,
              "excluded_rows": excluded_rows, "row_count": out_rows, "dl_seq": None, "header_line": None,
              "secret_projects": secret_projects, "message": "", "min_reason": min_len}

    if allowed_secret and len(reason_text) < min_len:
        result["result"] = "사유필요"
        result["message"] = f"대외비 이상 자료를 내려받으려면 사유를 {min_len}자 이상 적어야 합니다."
        return result
    if out_rows == 0 and total > 0:
        result["result"] = "거부"
        result["message"] = "내려받을 수 있는 행이 없습니다: " + (
            "; ".join(sorted({d["reason"] for d in excluded_detail if d["reason"]})) or "권한이 없습니다.")
    elif excluded:
        result["result"] = "일부허용"
        result["message"] = f"권한이 없는 프로젝트의 {excluded_rows}행은 빠집니다."

    if need_log:
        max_level_row = max((p["level"] for p in secret_projects), default=0)
        max_cd = (max(secret_projects, key=lambda p: p["level"])["grade_cd"] if max_level_row else _min_grade_code(s))
        ctx = ctxmod.current()
        log = SyDownloadLog(
            downloaded_at=clock.now(), user_seq=user_seq, act_dept_seq=dept_of(user_seq, session=s), menu_cd=(menu_cd or "")[:10],
            row_count=0 if result["result"] == "거부" else out_rows, excluded_rows=excluded_rows,
            pjt_list=",".join(str(p["pjt_seq"]) for p in secret_projects)[:2000], max_grade_cd=max_cd,
            result_cd=code("1015", result["result"], session=s),
            reason=reason_text[:500] or None,
            deny_reason=(result["message"][:200] if result["result"] != "허용" else None),
            file_hash=None, client_ip=(ctx.client_ip or "")[:45])
        s.add(log)
        s.flush()
        result["dl_seq"] = log.dl_seq
    if result["result"] == "거부":
        return result

    # 첫 줄 문구: 실제로 나가는 행의 최고 등급
    out_secret = [p for p in allowed_secret]
    if out_secret and u is not None:
        top = max(out_secret, key=lambda p: p["level"])
        result["header_line"] = (f"[{top['grade']}] {u.emp_no or u.login_id} {u.user_name} "
                                 f"{clock.now().strftime('%Y-%m-%d %H:%M:%S')}")
    # 통제기술 알림(보안감사 그룹)
    for p in out_secret:
        if p["level"] >= CONTROLLED_LEVEL and u is not None:
            menu = s.scalars(select(SyMenu).where(SyMenu.menu_cd == menu_cd)).first()
            nt_put("SY-SECRET-DOWNLOAD", group_members("AUDIT", session=s), {"pjt_seq": p["pjt_seq"], "ref_table": "sy_download_log",
                                                                              "ref_seq": result["dl_seq"]},
                   {"user_name": u.user_name, "pjt_no": p["pjt_no"], "menu_name": menu.menu_name if menu else menu_cd},
                   dedup_key=f"dl{result['dl_seq']}:{p['pjt_seq']}", session=s)
    return result


def finish_excel_download(s: Session, dl_seq: int | None, file_hash: str, row_count: int) -> None:
    """만든 파일의 SHA-256과 내보낸 행 수를 기록에 채운다(7.4절)."""
    if dl_seq is None:
        return
    row = s.get(SyDownloadLog, dl_seq)
    if row is None:
        return
    row.file_hash = file_hash
    row.row_count = int(row_count)
    s.flush()
