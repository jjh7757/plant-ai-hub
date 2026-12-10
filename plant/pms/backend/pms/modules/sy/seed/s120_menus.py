"""메뉴와 메뉴 권한 (PMS 개요 2.1·2.2절 메뉴 체계 + 01 8.1절 메뉴 권한 seed) + `add_menu`·`grant_menu`.

- 1단계 메뉴 행도 넣는다(메뉴 관리 화면이 1단계 > 2단계 트리로 보인다). 1단계 행에는 메뉴 권한이 없고, 하위 메뉴 중 하나라도 볼 수 있으면 보인다.
- 2차 메뉴도 행은 넣되 `use_yn` 0, `phase` 2다.
- `프로젝트 안 메뉴`(PIN01~PIN15)는 개요 2.2절 순서. 1단계 행 `PIN`(프로젝트 안)을 `프로젝트` 바로 뒤에 둔다.
- `screen_id`·`owner_doc`은 각 문서(02~06, 01)의 2절 메뉴 표를 따른다.
- 메뉴코드 `1단계`(`DSH`·`PRJ`·`PIN`·`MFG`·`MYW`·`USR`·`RPT`·`SET`)와 주소(`url`)는 설계서가 정하지 않아 이 파일이 정했다(01 12절).

다른 문서가 메뉴를 더할 일은 없지만(8.1절 표가 전부), 메뉴 권한을 바꿔야 하면 `grant_menu(s, "PM", "PRJ05")`를 부른다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ..models import SyMenu, SyMenuAuth, SyRoleGroup

ORDER = 120

# 8.1절 표의 권한그룹 열 순서
GROUP_ORDER = ["SYSADMIN", "EXEC", "PMO", "PM", "GENERAL", "PARTNER", "AUDIT"]

# 1단계: (메뉴코드, 메뉴명, 메뉴구분)
TOP = [
    ("DSH", "대시보드", "좌측 메뉴"),
    ("PRJ", "프로젝트", "좌측 메뉴"),
    ("PIN", "프로젝트 안", "프로젝트 안 메뉴"),
    ("MFG", "제조", "좌측 메뉴"),
    ("MYW", "내작업", "좌측 메뉴"),
    ("USR", "사용자현황", "좌측 메뉴"),
    ("RPT", "리포트", "좌측 메뉴"),
    ("SET", "설정", "설정"),
]

A, N = "●", "—"
ALL = A * 7
NOT_PARTNER_AUDIT = A * 5 + N + N  # SYSADMIN EXEC PMO PM GENERAL

# 2단계: (메뉴코드, 메뉴명, 화면 ID, 담당 문서, 차수, 주소, 협력업체 허용, 권한그룹별 ●/— (GROUP_ORDER 순서))
# 권한 열은 8.1절 표 그대로다. 프로젝트 안 메뉴는 문단의 규칙(PARTNER를 뺀 모든 그룹, PARTNER는 PIN01·PIN04·PIN11만)이다.
MENUS: dict[str, list[tuple]] = {
    "DSH": [
        ("DSH01", "종합 대시보드", "06-01", "06", 1, "/dashboard/total", False, "●●●●●——"),
        ("DSH02", "프로젝트 대시보드", "06-02", "06", 1, "/dashboard/project", False, "●●●●●——"),
        ("DSH03", "개인 대시보드", "06-03", "06", 1, "/dashboard/personal", True, ALL),
        ("DSH04", "부서별 대시보드", "06-04", "06", 2, "/dashboard/dept", False, "●●●●———"),
        ("DSH05", "프로그램 대시보드", "06-05", "06", 2, "/dashboard/program", False, "●●●●———"),
    ],
    "PRJ": [
        ("PRJ01", "프로젝트 센터", "02-01", "02", 1, "/project-center", True, "●●●●●●—"),
        ("PRJ02", "프로그램 뷰", "02-17", "02", 2, "/program-view", False, "●●●●●——"),
        ("PRJ03", "프로젝트 산출물", "04-13", "04", 1, "/deliverables", False, "●●●●●——"),
        ("PRJ04", "프로젝트 작업 승인", "03-04", "03", 1, "/task-approval", False, "●—●●●——"),
        ("PRJ05", "비용 관리", "06-06", "06", 1, "/cost", False, "—●●●———"),
        ("PRJ06", "이슈 관리", "04-07", "04", 1, "/issues", False, "●●●●●——"),
        ("PRJ07", "프로그램 간트", "02-18", "02", 2, "/program-gantt", False, "●●●●●——"),
    ],
    "PIN": [
        ("PIN01", "요약정보", "02-03", "02", 1, "/summary", True, None),
        ("PIN02", "기본정보", "02-04", "02", 1, "/basic-info", False, None),
        ("PIN03", "팀 구성", "02-05", "02", 1, "/team", False, None),
        ("PIN04", "작업", "02-06", "02", 1, "/tasks", True, None),
        ("PIN05", "게이트 리뷰", "04-01", "04", 1, "/gate-review", False, None),
        ("PIN06", "배정현황", "06-08", "06", 1, "/assignment", False, None),
        ("PIN07", "비용현황", "06-07", "06", 1, "/cost-status", False, None),
        ("PIN08", "변경비교", "02-11", "02", 1, "/baseline-compare", False, None),
        ("PIN09", "이슈", "04-08", "04", 1, "/issues", False, None),
        ("PIN10", "리스크", "04-10", "04", 1, "/risks", False, None),
        ("PIN11", "산출물", "04-14", "04", 1, "/deliverables", True, None),
        ("PIN12", "모듈·설비", "05-01", "05", 1, "/modules", False, None),
        ("PIN13", "조달·납기", "05-11", "05", 1, "/procurement-delivery", False, None),
        ("PIN14", "지연 관리", "03-08", "03", 1, "/delay-management", False, None),
        ("PIN15", "히스토리", "02-12", "02", 1, "/history", False, None),
    ],
    "MFG": [
        ("MFG01", "Gate 점검 현황", "04-04", "04", 1, "/gate-status", False, "●●●●●——"),
        ("MFG02", "모듈·설비 관리", "05-01", "05", 1, "/modules", False, "●●●●●——"),
        ("MFG03", "공정 부적합(NCR)", "05-04", "05", 1, "/ncr", False, "●●●●●——"),
        ("MFG04", "조달 현황", "05-07", "05", 1, "/procurement", False, "●●●●●——"),
        ("MFG05", "납기·출하 일정", "05-09", "05", 1, "/delivery-schedule", False, "●●●●●——"),
        ("MFG06", "납기·출하 관리", "05-10", "05", 1, "/delivery-control", False, "●●●●●——"),
    ],
    "MYW": [
        ("MYW01", "내 작업", "03-01", "03", 1, "/my-tasks", True, ALL),
        ("MYW02", "일정 관리", "03-11", "03", 2, "/calendar", False, "●●●●●—●"),
        ("MYW03", "일반 작업", "03-10", "03", 2, "/general-tasks", False, "●●●●●—●"),
    ],
    "USR": [
        ("USR01", "사용자 리스트", "06-09", "06", 1, "/users", False, "●●●●●——"),
        ("USR02", "사용자 배정현황", "06-10", "06", 1, "/user-assignment", False, "●●●●●——"),
        ("USR03", "부하율 현황", "06-11", "06", 2, "/load-rate", False, "●●●●———"),
    ],
    "RPT": [
        ("RPT01", "지연 프로젝트", "06-12", "06", 1, "/report/delayed-projects", False, "●●●●———"),
        ("RPT02", "지연 작업", "06-13", "06", 1, "/report/delayed-tasks", False, "●●●●●——"),
        ("RPT03", "사용자 작업 리포트", "06-14", "06", 2, "/report/user-tasks", False, "—●●●———"),
        ("RPT04", "팀 주간보고", "06-15", "06", 2, "/report/team-weekly", False, "—●●●———"),
        ("RPT05", "월간보고서", "06-16", "06", 2, "/report/monthly", False, "—●●●———"),
        ("RPT06", "내 주간보고", "06-17", "06", 2, "/report/my-weekly", False, "—●●●●——"),
        ("RPT07", "프로젝트 비교", "06-18", "06", 2, "/report/compare", False, "●●●●———"),
        ("RPT08", "전사 리스크 현황", "04-12", "04", 2, "/report/risks", False, "●●●●●——"),
    ],
    "SET": [
        ("SET01", "사용자 관리", "01-04", "01", 1, "/settings/users", False, "●——————"),
        ("SET02", "조직 관리", "01-05", "01", 1, "/settings/orgs", False, "●——————"),
        ("SET03", "권한그룹 관리", "01-06", "01", 1, "/settings/groups", False, "●——————"),
        ("SET04", "메뉴 관리", "01-07", "01", 1, "/settings/menus", False, "●——————"),
        ("SET05", "코드 관리", "01-08", "01", 1, "/settings/codes", False, "●——————"),
        ("SET06", "표준 STAGE 관리", "02-13", "02", 1, "/settings/stages", False, "●—●————"),
        ("SET07", "WBS 템플릿 관리", "02-14", "02", 1, "/settings/wbs-templates", False, "●—●●———"),
        ("SET08", "게이트 점검 기준 관리", "04-06", "04", 1, "/settings/gate-criteria", False, "●—●————"),
        ("SET09", "산출물 종류 관리", "04-17", "04", 1, "/settings/deliverable-types", False, "●—●————"),
        ("SET10", "알림 설정", "01-09", "01", 1, "/settings/notifications", False, "●——————"),
        ("SET11", "연동 관리", "01-11", "01", 1, "/settings/integration", False, "●——————"),
        ("SET12", "감사 기록", "01-17", "01", 1, "/settings/audit", False, "●—————●"),
        ("SET13", "시스템 설정", "01-16", "01", 1, "/settings/system", False, "●——————"),
    ],
}
PARTNER_PIN = {"PIN01", "PIN04", "PIN11"}


def _perm_string(menu_cd: str, perm: str | None) -> str:
    if perm is not None:
        return perm
    # 프로젝트 안 메뉴: PARTNER를 뺀 모든 그룹, PARTNER에는 요약정보·작업·산출물만(8.1절 문단)
    return A * 5 + (A if menu_cd in PARTNER_PIN else N) + A


def _menu(s, menu_cd: str) -> SyMenu:
    return s.scalars(select(SyMenu).where(SyMenu.menu_cd == menu_cd)).one()


def add_menu(s, menu_cd: str, name: str, kind: str, *, parent: str | None = None, url: str = "",
             screen_id: str | None = None, owner_doc: str = "01", phase: int = 1, partner_ok: bool = False,
             sort_no: int = 0, use_yn: bool | None = None) -> SyMenu:
    """메뉴 행 하나를 넣는다(멱등: 같은 메뉴코드가 있으면 그것을 돌려준다). 2차 메뉴(`phase` 2)는 `use_yn`이 꺼진다."""
    row = s.scalars(select(SyMenu).where(SyMenu.menu_cd == menu_cd)).first()
    if row is not None:
        return row
    row = SyMenu(menu_cd=menu_cd, menu_name=name, up_menu_seq=_menu(s, parent).menu_seq if parent else None,
                 menu_kind_cd=code("1012", kind, session=s), url=url, screen_id=screen_id, owner_doc=owner_doc,
                 phase=phase, partner_ok_yn=partner_ok, sort_no=sort_no, use_yn=(phase == 1) if use_yn is None else use_yn)
    s.add(row)
    s.flush()
    return row


def grant_menu(s, group_cd: str, menu_cd: str) -> None:
    """권한그룹에 메뉴를 준다(멱등). 1단계 메뉴에는 권한 행이 없다."""
    m = _menu(s, menu_cd)
    g = s.scalars(select(SyRoleGroup).where(SyRoleGroup.group_cd == group_cd)).one()
    if s.get(SyMenuAuth, (m.menu_seq, g.group_seq)) is None:
        s.add(SyMenuAuth(menu_seq=m.menu_seq, group_seq=g.group_seq))
        s.flush()


def run(s):
    kind_of = {}
    for i, (cd, name, kind) in enumerate(TOP, start=1):
        add_menu(s, cd, name, kind, sort_no=i * 10)
        kind_of[cd] = kind
    for top, rows in MENUS.items():
        for i, (cd, name, screen_id, owner, phase, url, partner_ok, perm) in enumerate(rows, start=1):
            add_menu(s, cd, name, kind_of[top], parent=top, url=url, screen_id=screen_id, owner_doc=owner, phase=phase,
                     partner_ok=partner_ok, sort_no=i)
            for flag, group_cd in zip(_perm_string(cd, perm), GROUP_ORDER):
                if flag == A:
                    grant_menu(s, group_cd, cd)
