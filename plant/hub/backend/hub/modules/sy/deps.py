"""화면 API의 그룹 검사. 규칙은 서버에서 지킨다(구현 공통 지시 4.4): 화면이 버튼을 숨겨도 API가 거절한다."""

from __future__ import annotations

from fastapi import Depends

from plant_common.errors import Forbidden
from plant_common.web import Principal, SessionAuth


def groups_of(p: Principal) -> set[str]:
    return set((p.extra or {}).get("groups") or [])


def require_groups(sa: SessionAuth, *groups: str, allow_admin: bool = True):
    """그 그룹 중 하나의 구성원만. `hubadmin`(관리자)은 `allow_admin`이면 통과한다."""
    base = sa.dependency()

    async def dep(p: Principal = Depends(base)) -> Principal:
        if (allow_admin and p.is_admin) or groups_of(p) & set(groups):
            return p
        raise Forbidden(f"{'·'.join(groups)} 그룹만 할 수 있습니다.")

    return dep
