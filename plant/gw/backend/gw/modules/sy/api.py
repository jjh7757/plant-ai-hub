"""메뉴 API와 변경내역 (그룹웨어 01 9.5절, 화면 정의 규격 2.0·2.5절, 백엔드-약속.md 2·4절).

| 주소 (`/api/v1/gw/sy`) | 응답 |
|---|---|
| `GET menu` | `{menu: [묶음 노드], proc_menus: []}` — 로그인한 사람의 화면 권한(7.1절)으로 걸러진 `설정` 탭의 왼쪽 메뉴 |
| `GET change-log?program_id=&table=&key=` | `{rows: [{changed_at, changed_by, action, table, row_key, field, before, after}]}` |

- 묶음 노드 `{id, name, children}`, 화면 노드 `{id, name, program_id, api_prefix, module, can_read, implemented}`.
  묶음은 `설정` 탭의 여덟(2.1절)이다. 상단 탭(`TOP`)과 메뉴 밖 화면은 싣지 않는다. 묶음은 읽을 수 있는 화면이 하나라도 있을 때만 보인다.
- 읽을 수 없는 화면은 메뉴에서 뺀다(7.1절 읽기 표: "읽기가 거짓이면 화면이 메뉴에서 빠진다"). 그래서 노드의 `can_read`는 늘 참이다.
- `implemented`는 그 화면이 `@screen`으로 등록되어 있는지다. 2차 화면은 싣지 않는다.
- 공용 부품의 `codes`·`codehelp`는 `ScreenApi.common_router`가 같은 주소 아래에 붙는다(`main.py`).
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from plant_common.errors import Forbidden
from plant_common.screen import REGISTRY
from plant_common.screen.values import to_json_value
from plant_common.web import Principal, SessionAuth

from ..og.models import OgEmp
from .models import SyDataChangeLog, SyProcMenu, SyProgram, SyUser
from .seed.s110_menus import MENU_SEQUENCE, TOP_MENU
from .services import screen_auth


def _order(program_id: str) -> tuple[int, str]:
    return (MENU_SEQUENCE.index(program_id), program_id) if program_id in MENU_SEQUENCE else (1000, program_id)


def build_sy_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(prefix="/api/v1/gw/sy", tags=["sy"])
    user_dep = sa.dependency()

    @r.get("/menu", summary="설정 탭의 왼쪽 메뉴(권한 판정 결과)")
    def menu(user: Principal = Depends(user_dep)):
        with database.session() as s:
            menus = list(s.scalars(select(SyProcMenu).where(SyProcMenu.use_yn == True)  # noqa: E712
                                   .order_by(SyProcMenu.sort_order, SyProcMenu.proc_menu_seq)))
            progs = list(s.scalars(select(SyProgram).where(SyProgram.use_yn == True)))  # noqa: E712
            groups = []
            for m in menus:
                if m.proc_menu_cd == TOP_MENU:
                    continue
                screens = []
                for p in sorted((p for p in progs if p.proc_menu_seq == m.proc_menu_seq and p.phase == 1
                                 and not p.all_staff), key=lambda p: _order(p.program_id)):
                    if not screen_auth(s, user, p.program_id).can_read:
                        continue
                    screens.append({"id": p.program_id, "name": p.program_name, "program_id": p.program_id,
                                    "api_prefix": p.api_prefix, "module": (p.api_prefix or "").split("/")[0] or None,
                                    "can_read": True, "implemented": p.program_id in REGISTRY})
                if screens:
                    groups.append({"id": m.proc_menu_cd, "name": m.proc_menu_name, "children": screens})
            return {"menu": groups, "proc_menus": []}

    @r.get("/change-log", summary="변경내역 팝업 (규격 2.5절)")
    def change_log(program_id: str = Query(...), table: str = Query(...), key: str = Query(...),
                   user: Principal = Depends(user_dep)):
        """그 화면의 읽기 권한이 있고, 요청한 테이블이 그 화면 정의의 `change_log.tables` 안에 있어야 한다."""
        tables = [t.strip() for t in table.split(",") if t.strip()]
        scr = REGISTRY.get(program_id)
        if scr is None or scr.change_log is None:
            raise Forbidden("이 화면에는 변경내역이 없습니다.")
        if not tables or not set(tables) <= set(scr.change_log.tables):
            raise Forbidden("이 화면에서 볼 수 없는 변경내역입니다.")
        with database.session() as s:
            if not screen_auth(s, user, program_id).can_read:
                raise Forbidden(f"'{scr.name}' 화면의 권한이 없습니다.")
            key_col = SyDataChangeLog.row_key
            match = (key_col.like(f"{key}%") if scr.change_log.match == "prefix"
                     else (key_col == key) | key_col.like(f"{key},%"))
            q = (select(SyDataChangeLog).where(SyDataChangeLog.table_name.in_(tables)).where(match)
                 .order_by(SyDataChangeLog.log_seq.desc()).limit(500))
            names: dict[int, str] = {}
            rows = []
            for lg in s.scalars(q):
                if lg.actor_user_seq and lg.actor_user_seq not in names:
                    u = s.get(SyUser, lg.actor_user_seq)
                    e = s.get(OgEmp, u.emp_seq) if u and u.emp_seq else None
                    names[lg.actor_user_seq] = e.emp_name if e else (u.user_id if u else str(lg.actor_user_seq))
                who = names.get(lg.actor_user_seq) if lg.actor_user_seq else (lg.actor_label or "시스템")
                changes = json.loads(lg.changes or "{}")
                fields = [(k, v) for k, v in changes.items() if isinstance(v, list) and len(v) == 2]
                if not fields:
                    rows.append({"changed_at": lg.created_at, "changed_by": who, "action": lg.work_kind,
                                 "table": lg.table_name, "row_key": lg.row_key, "field": None, "before": None,
                                 "after": json.dumps(changes, ensure_ascii=False) if changes else None})
                for f, (before, after) in fields:
                    rows.append({"changed_at": lg.created_at, "changed_by": who, "action": lg.work_kind,
                                 "table": lg.table_name, "row_key": lg.row_key, "field": f,
                                 "before": before, "after": after})
            return to_json_value({"rows": rows})

    return r
