"""기본관리 공통 API (설계서 01 9.4절): 좌측 메뉴.

| 주소 | 응답 |
|---|---|
| `GET /api/v1/pms/sy/menu` | `{menu: [노드], proc_menus: []}` |

노드는 `{id, name, children?}`이고 화면(잎) 노드만 `{program_id, api_prefix, module, can_read, implemented}`를 더 가진다
(화면 정의 규격 2.0절). 화면 틀의 apiBase가 `/api/v1/pms`이므로 `api_prefix`는 **서버 루트 기준 전체 주소**
`/api/v1/pms/{모듈 약칭}/{화면 ID}`다(화면 틀은 `/`로 시작하는 주소를 그대로 쓴다). `proc_menus`는 PMS에 없어 늘 빈 목록이다.

트리를 만드는 규칙(7.1절 4: 같은 권한 판정으로 보이는 것만):
- 1단계 메뉴(`up_menu_seq` 없음, 메뉴구분 `좌측 메뉴`·`설정`·`프로젝트 안 메뉴`)를 `sort_no` 순으로, 그 아래 2단계 메뉴를 `sort_no` 순으로 놓는다.
  `프로젝트 안 메뉴`(PIN)의 1단계 `프로젝트 안`은 `프로젝트` 바로 뒤에 놓이는 폴더 하나다.
- 2단계 메뉴 하나에 `in_menu=True`인 등록 화면이 하나면 그 화면이 잎(이름 = 화면의 `menu_label`, 없으면 메뉴명),
  여럿이면 그 메뉴가 폴더가 되고 화면들이 화면 ID 순서로 잎(이름 = `menu_label`, 없으면 화면 이름),
  하나도 없으면 `implemented: false`인 잎(`program_id` = 메뉴의 `screen_id` 또는 메뉴코드).
- 사용자의 권한그룹(사용 중인 것)이 메뉴 권한(`sy_menu_auth`)을 가졌고 메뉴 `use_yn`이 켜진 것만 넣는다.
  볼 수 있는 하위가 없는 1단계는 넣지 않는다. `use_yn` 0인 메뉴(2차)는 넣지 않는다.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.screen import REGISTRY
from plant_common.web import Principal, SessionAuth

from ...screenbase import PmsScreen
from .models import SyMenu, SyMenuAuth
from .services import groups_of


def _screens_by_menu() -> dict[str, list[PmsScreen]]:
    out: dict[str, list[PmsScreen]] = {}
    for scr in REGISTRY.values():
        if isinstance(scr, PmsScreen) and scr.in_menu:
            for cd in scr.menu_cds():
                out.setdefault(cd, []).append(scr)
    for lst in out.values():
        lst.sort(key=lambda x: x.program_id)
    return out


def _leaf(menu_cd: str, scr: PmsScreen, name: str) -> dict:
    return {"id": f"{menu_cd}:{scr.program_id}", "name": name, "program_id": scr.program_id,
            "api_prefix": f"/api/v1/pms/{scr.url_module}/{scr.program_id}", "module": scr.url_module,
            "can_read": True, "implemented": True}


def build_menu(s: Session, user_seq: int) -> dict:
    group_seqs = [g.group_seq for g in groups_of(s, user_seq)]
    granted = set(s.scalars(select(SyMenuAuth.menu_seq).where(SyMenuAuth.group_seq.in_(group_seqs or [-1]))))
    menus = list(s.scalars(select(SyMenu).order_by(SyMenu.sort_no, SyMenu.menu_seq)))
    children: dict[int, list[SyMenu]] = {}
    for m in menus:
        if m.up_menu_seq is not None:
            children.setdefault(m.up_menu_seq, []).append(m)
    screens = _screens_by_menu()
    tree: list[dict] = []
    for top in (m for m in menus if m.up_menu_seq is None and m.use_yn):
        kids: list[dict] = []
        for m in children.get(top.menu_seq, []):
            if not m.use_yn or m.menu_seq not in granted:
                continue
            scrs = screens.get(m.menu_cd, [])
            if len(scrs) == 1:
                kids.append(_leaf(m.menu_cd, scrs[0], scrs[0].menu_label or m.menu_name))
            elif scrs:
                kids.append({"id": m.menu_cd, "name": m.menu_name,
                             "children": [_leaf(m.menu_cd, x, x.menu_label or x.name) for x in scrs]})
            else:
                kids.append({"id": m.menu_cd, "name": m.menu_name, "program_id": m.screen_id or m.menu_cd,
                             "can_read": True, "implemented": False})
        if kids:
            tree.append({"id": top.menu_cd, "name": top.menu_name, "children": kids})
    return {"menu": tree, "proc_menus": []}


def build_sy_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(prefix="/api/v1/pms/sy", tags=["sy"])
    user_dep = sa.dependency()

    @r.get("/menu", summary="좌측 메뉴 (01 7.1절 4)")
    def menu(user: Principal = Depends(user_dep)):
        with database.session() as s:
            return build_menu(s, user.user_seq)

    return r
