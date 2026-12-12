"""화면용 읽기 API: 게이트웨이 경로 규칙 보기(H06). IT-OPS(그리고 관리자 `hubadmin`)만.

| 주소 | 하는 일 |
|---|---|
| `GET /api/v1/lg/rules` | 지금 쓰는 경로 규칙(`tl.route.active_rules`)과 어디서 왔는지(코드 기본값·`hub.toml`) |

상태·스위치는 기존 `GET /api/v1/lg/status`·`POST /api/v1/lg/switch`(lg/api.py)를 그대로 쓴다.
규칙을 바꾸는 화면(강화)은 만들지 않았다: 지금 규칙은 `hub.toml [lg.route_rules]`로만 바뀐다(시작 때 감사 기록 `설정변경`).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from plant_common.web import Principal, SessionAuth

from ..sy.deps import require_groups
from ..sy.services import IT_OPS

GRADE_NAME = {1: "공개", 2: "사내", 3: "대외비", 4: "통제기술"}
ORIGIN_NAME = {1: "자사", 2: "발주처 제공", 3: "라이선서 제공"}


def rules_view() -> dict:
    from ..tl.route import ROUTE_RULES, active_rules

    rules = dict(active_rules())
    ex_origins = [int(x) for x in rules.get("exclude_origins") or ()]
    lines = [
        f"출처 {', '.join(ORIGIN_NAME.get(o, str(o)) for o in ex_origins) or '없음'}: 등급과 상관없이 제외(건수만)",
        f"등급 {GRADE_NAME.get(int(rules['exclude_grade_min']), rules['exclude_grade_min'])} 이상: 제외(건수만)",
        f"등급 {GRADE_NAME.get(int(rules['meta_only_grade_min']), rules['meta_only_grade_min'])} 이상: 메타데이터만(자유글 생략)",
        "그 밖(자사, 사내·공개): 보냄. 식별자는 가명 토큰, 자유글은 가림",
        f"등급을 읽지 못하면 {GRADE_NAME.get(int(rules['unknown_grade_as']), rules['unknown_grade_as'])}로 본다",
        f"출처를 읽지 못하면 {ORIGIN_NAME.get(int(rules['unknown_origin_as']), rules['unknown_origin_as'])}으로 본다",
    ]
    return {"rules": {k: (list(v) if isinstance(v, (tuple, list)) else v) for k, v in rules.items()},
            "source": "코드 기본값" if rules == dict(ROUTE_RULES) else "hub.toml [lg.route_rules]", "lines": lines}


def build_lg_screen_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(tags=["lg-screen"])
    itops = require_groups(sa, IT_OPS)

    @r.get("/api/v1/lg/rules", summary="경로 규칙 보기 (H06)")
    def rules(p: Principal = Depends(itops)):
        return rules_view()

    return r
