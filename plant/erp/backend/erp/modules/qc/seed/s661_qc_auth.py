"""품질 그룹별 권한(ERP 04 8.1절)과 세부 기능권한 Action(8.2절). 열 순서는 생산·품질·구매/수입·회계·프로젝트."""

from ...sy.seed.s130_groups import grant
from ...sy.seed.s160_actions import add_action

ORDER = 661

COLS = ["생산", "품질", "구매/수입", "회계", "프로젝트"]
MATRIX = {
    "QCI-001": ["R", "RW", "R", "", ""],
    "QCF-001": ["R", "RW", "R", "", ""],
    "QCP-001": ["R", "RW", "", "", "R"],
}

# 최종검사 합격 판정은 검사원 자격이 있는 사원이므로 품질 그룹에 준다(자격 구분은 사용자 단위 예외로 좁힌다).
ACTIONS = [("QC.FINAL.PASS", "최종검사 합격 판정", "버튼", "FrmWQCFinalInsp", ["품질"])]


def run(s):
    for menu_id, levels in MATRIX.items():
        for gname, lv in zip(COLS, levels):
            if lv:
                grant(s, gname, menu_id, lv)
    for cd, name, kind, pid, groups in ACTIONS:
        add_action(s, cd, name, kind, pid, "04", groups)
