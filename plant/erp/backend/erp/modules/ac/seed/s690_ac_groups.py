"""회계 화면의 그룹별 권한 (ERP 05 8절).

| 프로세스 메뉴 | 회계 | 원가 | 구매/수입 | 영업/수출 |
|---|---|---|---|---|
| [회계] 기본정보 | 읽고쓰기 | 읽기 | | |
| [회계] 전표 | 읽고쓰기 | 읽기 | 읽기 | 읽기 |
| [결산] 회계결산 | 읽고쓰기 | 읽기 (업무마감만 읽고쓰기) | | |
| [회계] 채권채무결제 | 읽기 | | 읽기 | 읽기 |

- 설계서는 그룹 이름을 `영업`·`구매`로 줄여 적었다. 01이 만든 그룹은 `영업/수출`·`구매/수입`이다.
- `원가` 그룹은 01이 만들지 않았다(06이 쓴다). 없으면 여기서 만든다. 06 seed가 이 파일보다 늦게 같은 이름의 그룹을
  또 만들면 그룹 이름 유일 제약에 걸리므로 06은 있는지 보고 만들어야 한다.
- 업무마감의 `원가` 읽고쓰기는 화면 예외 권한(`sy_group_prog_except`)으로 준다. 업무마감의 [마감]·[마감취소]는 Action 권한
  `AC.BIZCLOSE`가 따로 거는데 01 seed가 `회계`에만 준다. 설계서는 원가 그룹의 Action을 말하지 않아 건드리지 않았다.
- 회계SuperUser 특별 권한과 Action 부여는 01 seed(`AC.SUPERUSER` 등)가 한다.
"""

from sqlalchemy import select

from erp.modules.sy.models import SyUserGroup
from erp.modules.sy.seed.s130_groups import grant, group_except

ORDER = 690

GROUP_COST = "원가"

# (프로세스 메뉴, {그룹: 수준})
GRANTS = [
    ("ACB-001", {"회계": "RW", GROUP_COST: "R"}),
    ("ACS-001", {"회계": "RW", GROUP_COST: "R", "구매/수입": "R", "영업/수출": "R"}),
    ("ACC-001", {"회계": "RW", GROUP_COST: "R"}),
    ("ACR-001", {"회계": "R", "구매/수입": "R", "영업/수출": "R"}),
]


def ensure_group(s, name: str) -> None:
    if s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == name)).first() is None:
        n = len(s.scalars(select(SyUserGroup)).all())
        s.add(SyUserGroup(group_name=name, remark="업무 그룹", allow_ext=False, is_system=False, sort_order=n + 1))
        s.flush()


def run(s):
    ensure_group(s, GROUP_COST)
    for menu_id, groups in GRANTS:
        for gname, level in groups.items():
            grant(s, gname, menu_id, level)
    group_except(s, GROUP_COST, "FrmWACBizClose", True, True, True, True)
