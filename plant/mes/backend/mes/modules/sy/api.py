"""메뉴 API (MES 01 9.4절 `GET /api/v1/mes/sy/menu`, 화면 정의 규격 2.0·2.5절, 백엔드 약속 1절).

응답 `{menu: [대메뉴 → 프로세스 메뉴(폴더) → 화면], proc_menus: [그림]}`.

- 대메뉴는 하나(`MES`)다. MES에는 ERP의 대메뉴 코드가 없고 폴더 일곱 개가 한 층이다(개요 2.2절, 01 12절).
- 폴더 안의 화면: 그 폴더의 1차 관리 화면(`sy_program.proc_menu_seq`) 가운데 **그 폴더의 프로세스 메뉴 그림 요소(`sy_proc_menu_item`)에
  놓인 화면만**. 폴더에 속하지만 그림에 없는 화면(02-08 작업지시목록처럼 다른 화면의 버튼으로 여는 출력 화면)은 권한만 폴더에서
  받고 메뉴에는 나오지 않는다(권한 판정·화면 API는 그대로). 2차 화면(01-27~01-29 등), 메뉴 밖 화면(01-01 로그인,
  01-23 알림함 — 머리 띠의 종), POP 화면(단말 주소 `/pop`)은 넣지 않는다(01 2절).
- 화면 노드 `{id, name, program_id, api_prefix, module, can_read, implemented}`. `api_prefix` = `{약칭}/{화면 ID}`,
  `@screen`으로 아직 등록되지 않은 화면은 `implemented: false`. 읽기 권한이 없는 화면은 `can_read: false`(메뉴에 자물쇠).
- 폴더는 그 안에 읽을 수 있는 화면이 하나라도 있을 때만 보인다.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select

from plant_common.screen import REGISTRY
from plant_common.web import Principal, SessionAuth

from .models import SyProcMenu, SyProcMenuItem, SyProgram
from .seed.s110_menus import link_serls
from .services import code_name, screen_auth

MAIN_MENU = {"id": "MES", "name": "MES"}


def build_sy_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(prefix="/api/v1/mes/sy", tags=["sy"])
    user_dep = sa.dependency()

    @r.get("/menu", summary="업무 메뉴와 프로세스 메뉴 그림")
    def menu(user: Principal = Depends(user_dep)):
        with database.session() as s:
            menus = list(s.scalars(select(SyProcMenu).where(SyProcMenu.use_yn == True)  # noqa: E712
                                   .order_by(SyProcMenu.sort_order, SyProcMenu.proc_menu_seq)))
            progs = list(s.scalars(select(SyProgram).where(SyProgram.use_yn == True)  # noqa: E712
                                   .order_by(SyProgram.program_id)))
            by_seq = {p.program_seq: p for p in progs}
            menu_cd = {m.proc_menu_seq: m.proc_menu_cd for m in menus}
            folders, proc_menus = [], []
            for m in menus:
                items = list(s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == m.proc_menu_seq)
                                       .order_by(SyProcMenuItem.sort_order, SyProcMenuItem.serl)))
                placed = {it.program_seq for it in items if it.program_seq}  # 그림 요소로 놓인 화면
                screens = []
                for p in progs:
                    if (p.proc_menu_seq != m.proc_menu_seq or p.phase != 1 or code_name(p.screen_kind) == "POP"
                            or p.program_seq not in placed):
                        continue
                    screens.append({"id": p.program_id, "name": p.program_name, "program_id": p.program_id,
                                    "api_prefix": p.api_prefix, "module": (p.api_prefix or "").split("/")[0] or None,
                                    "can_read": screen_auth(s, user, p.program_id).can_read,
                                    "implemented": p.program_id in REGISTRY})
                if not any(x["can_read"] for x in screens):
                    continue
                folders.append({"id": m.proc_menu_cd, "name": m.proc_menu_name, "children": screens})
                proc_menus.append({
                    "id": m.proc_menu_cd, "name": m.proc_menu_name, "bundle": None, "main_menu": MAIN_MENU["name"],
                    "purpose": None, "overview": None,
                    "items": [{"serl": it.serl, "name": it.disp_name, "kind": it.elem_kind,
                               "program_id": by_seq[it.program_seq].program_id if it.program_seq in by_seq else None,
                               "target_menu_id": menu_cd.get(it.target_proc_menu_seq), "tooltip": None, "icon": None,
                               "x": it.pos_x, "y": it.pos_y} for it in items],
                    "links": [{"from": it.serl, "to": to, "label": None, "dashed": False}
                              for it in items for to in link_serls(it.link_to_serl)],
                })
            tree = [{**MAIN_MENU, "children": folders}] if folders else []
            return {"menu": tree, "proc_menus": proc_menus}

    return r
