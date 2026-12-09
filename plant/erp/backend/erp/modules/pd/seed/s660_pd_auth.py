"""생산 그룹별 권한(ERP 04 8.1절)과 세부 기능권한 Action(8.2절).

열 순서: 생산(=생산관리), 품질(=품질관리), 구매/수입(=자재·물류), 회계(=원가), 프로젝트(=프로젝트 PM). `—`은 권한 없음.
`생산관리 팀장`만 갖는 기능(작업실적 수동입력, 작업지시취소)은 그룹이 아니라 사용자 단위 부여라
그룹을 비워 두고, 사용자 부여는 시연 seed가 한다.
"""

from ...sy.seed.s130_groups import grant
from ...sy.seed.s160_actions import add_action

ORDER = 660

COLS = ["생산", "품질", "구매/수입", "회계", "프로젝트"]
MATRIX = {
    "PDB-001": ["RW", "R", "R", "R", ""],
    "PDP-001": ["RW", "R", "R", "", "R"],
    "PDP-002": ["RW", "R", "R", "", "R"],
    "PDM-001": ["RW", "", "RW", "", ""],
    "PDR-001": ["RW", "R", "R", "R", "R"],
    "PDR-002": ["RW", "R", "R", "R", "R"],
}

# (코드, 이름, 구분, 프로그램ID, 그룹)
ACTIONS = [
    ("PD.RESULT.MANUAL", "작업실적 수동입력", "버튼", "FrmWPDWorkResult", []),
    ("PD.PLAN.CONFIRM", "생산계획 일괄확정처리·확정취소", "버튼", "FrmWPDPlan", ["생산"]),
    ("PD.WO.CANCEL", "작업지시취소", "버튼", "FrmWPDPlan", []),
]


def run(s):
    for menu_id, levels in MATRIX.items():
        for gname, lv in zip(COLS, levels):
            if lv:
                grant(s, gname, menu_id, lv)
    for cd, name, kind, pid, groups in ACTIONS:
        add_action(s, cd, name, kind, pid, "04", groups)
