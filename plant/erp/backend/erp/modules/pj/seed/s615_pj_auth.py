"""프로젝트 프로세스 메뉴의 그룹별 권한 (ERP 02 8.1절).

8.1절의 열은 프로젝트관리(PMO)·영업·구매·자재·회계·원가·PM인데 01의 기본 사용자그룹(3.3절)은 아홉 개라 이렇게 읽었다. [자체]

| 8.1절 열 | 01의 그룹 |
|---|---|
| 프로젝트관리(PMO), PM | `프로젝트`(PM팀, 설계). 두 열 중 높은 쪽을 준다 |
| 영업 | `영업/수출` |
| 구매·자재 | `구매/수입` |
| 회계 | `회계` |
| 원가 | `원가` — 01에 없는 그룹이라 여기서 더한다(06도 같은 이름을 더한다. 둘 다 있으면 쓴다) |

- 원가 열의 `읽고쓰기(예산구조)`는 기본정보 메뉴 전체가 아니라 프로젝트예산과목등록·프로젝트예산구조 두 화면이라, 메뉴는 읽기로 주고
  그 두 화면에만 읽고쓰기 예외를 둔다.
- S13 프로젝트슈퍼권한등록은 등록·삭제를 Administrator 그룹만 한다(3.8절·S13). `프로젝트` 그룹이 기본정보 메뉴에 읽고쓰기를 받으므로
  이 화면은 읽기만 하는 예외를 둔다.
- S14 프로젝트마감은 `[PJT] 기본정보`와 `[PJT] 프로젝트마감` 두 메뉴에 있어 권한이 합쳐져 `프로젝트` 그룹이 쓰기까지 받는다.
  8.1절은 프로젝트마감 메뉴를 PMO·PM에게 읽기만 주므로(원가만 읽고쓰기) 이 화면에도 읽기만 하는 예외를 둔다.
- 06 seed(ORDER 620)가 `[PJT] 실행예산/ISSUE`에 이미 준 권한을 낮추지 않으려고 06보다 앞(ORDER 615)에서 돈다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from erp.modules.sy.models import SyUserGroup
from erp.modules.sy.seed.s130_groups import group_except, grant

ORDER = 615

NEW_GROUPS = [("원가", "원가 담당. 원가 설정·결산·마감")]

GROUPS = ["프로젝트", "영업/수출", "구매/수입", "회계", "원가"]
# 프로세스 메뉴ID → 위 그룹 순서의 수준. RW = 읽고쓰기, R = 읽기, "" = 부여 안 함
MATRIX = {
    "PJT-001": ["RW", "R", "R", "R", "R"],   # [PJT] 기본정보 (원가는 예외로 예산과목·예산구조만 쓰기)
    "PJT-002": ["RW", "RW", "R", "R", "R"],  # [PJT] 프로젝트관리
    "PJT-003": ["RW", "", "", "", "R"],      # [PJT] 인적자원/WBS
    "PJT-004": ["RW", "R", "R", "R", "R"],   # [PJT] 실행예산/ISSUE
    "PJT-005": ["RW", "", "", "R", "R"],     # [PJT] 비용관리
    "PJT-006": ["RW", "", "RW", "", "R"],    # [PJT] 재료자원
    "PJT-007": ["R", "", "RW", "", "R"],     # [PJT] 자재출고
    "PJT-008": ["R", "RW", "", "RW", "R"],   # [PJT영업] 매출청구(내수)
    "PJT-009": ["R", "RW", "", "RW", "R"],   # [PJT영업] 입금
    "PJT-010": ["R", "", "", "", "RW"],      # [PJT] 프로젝트마감
}
COST_WRITE_PROGRAMS = ["FrmWPJBudgetAcct", "FrmWPJBudgetStruct"]
SUPER_AUTH_PROGRAM = "FrmWPJSuperAuth"
CLOSE_PROGRAM = "FrmWPJClose"


def ensure_group(s, name: str, remark: str) -> SyUserGroup:
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == name)).first()
    if g is None:
        order = int(s.scalar(select(func.max(SyUserGroup.sort_order))) or 0) + 1
        g = SyUserGroup(group_name=name, remark=remark, allow_ext=False, is_system=False, sort_order=order)
        s.add(g)
        s.flush()
    return g


def run(s) -> None:
    for name, remark in NEW_GROUPS:
        ensure_group(s, name, remark)
    for menu_id, levels in MATRIX.items():
        for gname, lv in zip(GROUPS, levels):
            if lv:
                grant(s, gname, menu_id, lv)
    for pid in COST_WRITE_PROGRAMS:
        group_except(s, "원가", pid, True, True, True, True)
    group_except(s, "프로젝트", SUPER_AUTH_PROGRAM, False, True, True, True)
    group_except(s, "프로젝트", CLOSE_PROGRAM, False, True, True, True)
