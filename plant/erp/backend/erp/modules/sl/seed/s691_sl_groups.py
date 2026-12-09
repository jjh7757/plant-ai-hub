"""영업 화면의 그룹별 권한 (ERP 05 8절).

| 프로세스 메뉴 | 영업/수출 | 품질 | 생산 |
|---|---|---|---|
| [영업] 견적 | 읽고쓰기 | | |
| [영업] 서비스관리(B2B) | 읽고쓰기 | 읽기 | 읽기 |

설계서의 그룹 이름 `영업`은 01이 만든 그룹 `영업/수출`이고 `품질·생산`은 그대로다.
"""

from erp.modules.sy.seed.s130_groups import grant

ORDER = 691

GRANTS = [
    ("SLE-001", {"영업/수출": "RW"}),
    ("SLS-001", {"영업/수출": "RW", "품질": "R", "생산": "R"}),
]


def run(s):
    for menu_id, groups in GRANTS:
        for gname, level in groups.items():
            grant(s, gname, menu_id, level)
