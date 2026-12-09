"""PMS 화면의 기반: `PmsScreen`(공용 `Screen` + 메뉴 권한·메뉴 위치·건수 배지)과 `PmsScreenApi`(주소 앞부분 `/api/v1/pms`).

## 화면 클래스

```python
@screen("03-01")
class MyTaskList(PmsScreen):
    module = "wk"                       # 주소의 모듈 약칭. 꼭 적는다(화면 ID에서 읽을 수 없다)
    menu_cd = "MYW01"                   # 01 8.1절 메뉴코드. 설계서의 @screen(menu_cd). 하나라도 권한이 있으면 통과
                                        # 좌측과 프로젝트 안 양쪽에서 열리면 ("PRJ06", "PIN09")처럼 튜플
    in_menu = True                      # 좌측 메뉴에 잎으로 보일 화면이면 True(팝업·상세 창은 기본값 False)
    menu_label = "내 작업"               # 잎 이름. 기본은 화면 이름(name)
    name = "내 작업"; kind = "조회"
    badges = [Badge("open", "오픈", {"status_cd": "@code:4003:오픈"}), ...]   # 건수 배지

    def query(self, ctx, cond, key):
        ...
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}, "badges": {"open": 3, "all": 10}}
```

## 건수 배지

- 정의: `Badge(id, label, cond)`. `cond`는 배지를 누르면 조회조건에 덮어 쓸 값이다. 값이 `"@code:대분류:이름"`이면
  정의를 내줄 때 그 코드값(예 `"4003002"`)으로 풀어서 내려보낸다. 화면 틀은 풀린 값을 그대로 쓰면 된다.
- 응답: `GET …/def`의 정의에 `badges: [{id, label, cond}]`와 `menu_cd`가 더해진다. `POST …/query`의 응답에는
  화면이 돌려준 `badges`(`{id: 건수}`)가 그대로 실린다. 배지를 누르면 그 `cond`가 덮인 조회조건으로 다시 `query`가 불린다.

## 권한

공용 라우터가 읽기 권한을 `PmsAuthProvider`(`pms.modules.sy.services`)에 묻는다: 그 화면의 `menu_cd` 중 하나라도
사용자의 권한그룹에 있고 메뉴 `use_yn`이 켜져 있으면 읽기·쓰기·엑셀 모두 참이다(01 7.1절). 프로젝트 안의 동작은
`can()`(01 8.3절, 다음 일)로 화면이 따로 본다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, ClassVar

from sqlalchemy.orm import Session

from plant_common.codes import code
from plant_common.screen import Screen, ScreenApi, ScreenAuth
from plant_common.web import Principal

_CODE_REF = re.compile(r"^@code:(\d{4}):(.+)$")


@dataclass
class Badge:
    id: str
    label: str
    cond: dict[str, Any] = field(default_factory=dict)


def resolve_cond(cond: dict[str, Any]) -> dict[str, Any]:
    """`"@code:대분류:이름"` 값을 코드값으로 푼다."""
    out = {}
    for k, v in cond.items():
        m = _CODE_REF.match(v) if isinstance(v, str) else None
        out[k] = code(m.group(1), m.group(2)) if m else v
    return out


class PmsScreen(Screen):
    menu_cd: ClassVar[str | tuple[str, ...]] = ""
    in_menu: ClassVar[bool] = False
    menu_label: ClassVar[str | None] = None
    badges: ClassVar[list[Badge]] = []

    def __init__(self) -> None:
        if not self.menu_cds():
            raise ValueError(f"{type(self).__name__}: menu_cd(01 8.1절 메뉴코드)를 적어야 합니다.")
        if not self.module:
            raise ValueError(f"{type(self).__name__}: module(주소의 모듈 약칭)을 적어야 합니다.")

    def menu_cds(self) -> tuple[str, ...]:
        m = self.menu_cd
        return (m,) if isinstance(m, str) and m else tuple(m or ())

    def badge_defs(self) -> list[dict[str, Any]]:
        return [{"id": b.id, "label": b.label, "cond": resolve_cond(b.cond)} for b in self.badges]


class PmsScreenApi(ScreenApi):
    """공용 `ScreenApi`에 PMS 규칙을 더한다: 주소 앞부분 `/api/v1/pms`, 정의 응답의 `badges`·`menu_cd`, 조회 응답의 `badges`."""

    PREFIX = "/api/v1/pms"

    def __init__(self, *, database, session_auth, provider=None, prefix: str | None = None):
        if provider is None:
            from .modules.sy.services import PmsAuthProvider

            provider = PmsAuthProvider()
        super().__init__(database=database, session_auth=session_auth, provider=provider, prefix=prefix or self.PREFIX)

    def common_router(self, prefix: str | None = None):
        """코드 목록·코드도움: `/api/v1/pms/sy/codes/{대분류}`, `/api/v1/pms/sy/codehelp/{종류}`."""
        return super().common_router(prefix or f"{self.prefix}/sy")

    def filtered_def(self, s: Session, user: Principal, scr: Screen, auth: ScreenAuth) -> dict:
        d = super().filtered_def(s, user, scr, auth)
        cds = scr.menu_cds() if hasattr(scr, "menu_cds") else ()
        d["menu_cd"] = cds[0] if len(cds) == 1 else list(cds)
        d["badges"] = scr.badge_defs() if hasattr(scr, "badge_defs") else []
        return d

    def finish_query(self, scr: Screen, auth: ScreenAuth, result: dict) -> dict:
        out = super().finish_query(scr, auth, result)
        if "badges" in result or getattr(scr, "badges", None):
            out["badges"] = {k: int(v) for k, v in (result.get("badges") or {}).items()}
        return out
