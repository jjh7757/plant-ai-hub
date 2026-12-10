"""프로젝트 안 화면(02-03·02-04·02-05·02-12 …)이 같이 쓰는 도우미.

- `PJT_COND`: 조회조건 맨 앞의 필수 `프로젝트`(코드도움 `pjt`, 구현 안내 2절).
- `need_project(ctx, pjt_seq, action_cd, partner_ok=False)`: 처리 첫 줄. 01 7.2절·8.3절 판정(`require_project`)에 협력업체 제한을 더한다
  (8.3절 `PJ_VIEW` △: 협력업체는 요약정보·작업만 본다 — 그 밖의 프로젝트 안 화면은 `partner_ok=False`로 막는다).
"""

from __future__ import annotations

from plant_common.errors import Forbidden
from plant_common.screen import F, ScreenContext

from ...screenbase import require_project

PJT_COND = F("pjt_seq", "프로젝트", "help", help="pjt", required=True)


def need_project(ctx: ScreenContext, pjt_seq, action_cd: str | None = "PJ_VIEW", *, partner_ok: bool = False) -> dict:
    acc = require_project(ctx, pjt_seq, action_cd)
    roles = set(acc.get("roles") or [])
    if not partner_ok and "협력업체" in roles and not (roles - {"협력업체"}):
        raise Forbidden("협력업체 계정은 요약정보와 작업 화면만 볼 수 있습니다.")
    return acc


def project_or_404(s, pjt_seq):
    from .common import project_of

    return project_of(s, int(pjt_seq))
