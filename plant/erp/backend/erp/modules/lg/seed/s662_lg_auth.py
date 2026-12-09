"""물류 그룹별 권한(ERP 04 8.1절)과 세부 기능권한 Action(8.2절).

- 열 순서는 생산·품질·구매/수입·회계·프로젝트.
- `LGS-001`은 ERP 01 seed(`s130_groups.py`)가 이미 권한을 줬다(생산 읽고쓰기, 구매/수입 읽기). 8.1절 표는 자재(구매/수입)가
  읽고쓰기, 생산이 읽기이므로 `grant`가 덮어쓰는 성질을 써서 여기서 8.1절대로 고친다(01 파일은 고치지 않는다).
"""

from ...sy.seed.s130_groups import grant
from ...sy.seed.s160_actions import add_action

ORDER = 662

COLS = ["생산", "품질", "구매/수입", "회계", "프로젝트"]
MATRIX = {
    "LGS-001": ["R", "R", "RW", "R", "R"],
    "LGM-001": ["R", "R", "RW", "R", "R"],
    "LGC-001": ["R", "R", "RW", "R", "R"],
    "LGP-001": ["R", "R", "RW", "R", "R"],
}

# 프로젝트자재대체: 자재 + 대상 프로젝트 권한자. 프로젝트 권한(코드권한)은 사용자 단위라 그룹은 구매/수입만 준다.
ACTIONS = [("LG.PJT.TRANSFER", "프로젝트자재대체", "버튼", "FrmWLGTransfer", ["구매/수입"])]


def run(s):
    for menu_id, levels in MATRIX.items():
        for gname, lv in zip(COLS, levels):
            if lv:
                grant(s, gname, menu_id, lv)
    for cd, name, kind, pid, groups in ACTIONS:
        add_action(s, cd, name, kind, pid, "04", groups)
