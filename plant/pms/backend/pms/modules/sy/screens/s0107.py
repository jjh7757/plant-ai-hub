"""01-07 메뉴 관리 (설계서 01 5.7절, 8.1·8.5절, 7.1절).

- 표(트리): 메뉴명(들여쓴 이름 + `level`), 메뉴코드·메뉴구분·주소·화면 ID·담당 문서·차수(회색), 순서, 사용, 그다음 권한그룹마다 체크 열 하나(그룹 순서대로).
  그룹은 사용자 정의로 늘 수 있어서 열은 정의에 박지 않고 **조회 응답의 `columns`**로 준다(화면 정의 규격 2.5절). 열 이름은 `g{group_seq}`다.
- 조회조건: 메뉴구분, 담당 문서, 차수. 조건에 맞는 2단계 메뉴와 그 위의 1단계 메뉴를 보인다(1단계 메뉴 자체는 조건에 걸리지 않는다).
- 규칙: 1 순서·사용·권한 체크만 고친다(새 메뉴·주소·화면 ID는 못 바꾼다, 행 추가·삭제 없음) / 2 `SYSADMIN` 열은 `설정` 아래 메뉴에서 늘 체크이고 풀 수 없다 /
  3 `PARTNER` 열은 `partner_ok_yn` 메뉴만 체크할 수 있다 / 4 1단계 행에는 체크 칸이 없다 / 5 프로젝트 안 메뉴도 이 표에 있다 /
  6 사용을 끄면 메뉴와 그 화면 API가 모두 막힌다(`PmsAuthProvider`가 메뉴 `use_yn`을 본다). 바뀐 것마다 감사 기록(`메뉴권한변경`).
- 권한그룹 관리(01-06)의 `메뉴 권한` 탭과 같은 자료·같은 규칙이다(`admin.set_menu_auth`).
- 잠금 방지: `권한그룹 관리`(`SET03`)·`메뉴 관리`(`SET04`)는 사용을 끌 수 없다(끄면 이 화면에서 되돌릴 길이 없다). 설계서에 없어 12절에 적었다.
- 버튼 `펼치기/접기`는 화면 틀이 트리를 접는 일이라 서버에 만들지 않았다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Errors, NotFound
from plant_common.screen import F, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from ..admin import INDENT, check_cell_state, doc_options, granted_pairs, menu_tree, set_menu_auth
from ..models import SyMenu, SyRoleGroup
from ..services import audit

NO_OFF = ("SET03", "SET04")  # 사용을 끌 수 없는 메뉴

FIXED_COLS = [
    F("menu_seq", "메뉴", "int", hidden=True),
    F("level", "단계", "int", hidden=True),
    F("tree_name", "메뉴명", readonly=True, width=240),
    F("menu_cd", "메뉴코드", readonly=True, width=80),
    F("menu_kind_cd", "메뉴구분", "code", major="1012", readonly=True, width=100),
    F("url", "주소", readonly=True, width=170),
    F("screen_id", "화면 ID", readonly=True, width=70),
    F("owner_doc", "담당 문서", readonly=True, width=70),
    F("phase", "차수", "int", readonly=True, width=50),
    F("sort_no", "순서", "int", width=50),
    F("use_yn", "사용", "check", width=50),
]


def group_col(g: SyRoleGroup) -> str:
    return f"g{g.group_seq}"


@screen("01-07")
class MenuScreen(PmsScreen):
    module = "sy"
    menu_cd = "SET04"
    in_menu = True
    name = "메뉴 관리"
    kind = "설정"
    buttons = ["query", "save"]
    cond = [
        F("menu_kind_cd", "메뉴구분", "code", major="1012"),
        F("owner_doc", "담당 문서", "select", options=doc_options()),
        F("phase", "차수", "select", options=[{"value": "1", "label": "1차"}, {"value": "2", "label": "2차"}]),
    ]
    sheets = [Sheet(id="menus", label="메뉴", key=["menu_seq"], columns=FIXED_COLS, editable=True, row_add=False, row_delete=False)]

    def _groups(self, s) -> list[SyRoleGroup]:
        return list(s.scalars(select(SyRoleGroup).order_by(SyRoleGroup.sort_no, SyRoleGroup.group_seq)))

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        groups = self._groups(s)
        have = granted_pairs(s)
        tree = menu_tree(s)
        phase = int(cond["phase"]) if cond.get("phase") not in (None, "") else None

        def match(m: SyMenu) -> bool:
            return ((not cond.get("menu_kind_cd") or m.menu_kind_cd == cond["menu_kind_cd"])
                    and (not cond.get("owner_doc") or m.owner_doc == cond["owner_doc"])
                    and (phase is None or m.phase == phase))

        shown_tops = {m.menu_seq for m, level in tree if level > 1 and match(m) and m.up_menu_seq is not None}
        top_with_child = {m.up_menu_seq for m, level in tree if level > 1 and m.menu_seq in shown_tops}
        no_cond = not (cond.get("menu_kind_cd") or cond.get("owner_doc") or phase is not None)
        rows = []
        for m, level in tree:
            if level == 1:
                if not (no_cond or m.menu_seq in top_with_child):
                    continue
            elif m.menu_seq not in shown_tops and not no_cond:
                continue
            r = {"menu_seq": m.menu_seq, "level": level, "tree_name": INDENT * (level - 1) + m.menu_name, "menu_cd": m.menu_cd,
                 "menu_kind_cd": m.menu_kind_cd, "url": m.url, "screen_id": m.screen_id, "owner_doc": m.owner_doc, "phase": m.phase,
                 "sort_no": m.sort_no, "use_yn": bool(m.use_yn)}
            for g in groups:
                if level == 1:
                    r[group_col(g)] = None  # 규칙 4
                else:
                    fixed = check_cell_state(s, g, m)
                    r[group_col(g)] = fixed if fixed is not None else (m.menu_seq, g.group_seq) in have
            rows.append(r)
        cols = FIXED_COLS + [F(group_col(g), g.group_name, "check", width=70) for g in groups]
        return {"head": None, "sheets": {"menus": {"columns": cols, "rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        groups = {group_col(g): g for g in self._groups(s)}
        errs = Errors()
        done = 0
        for i, r in enumerate(sheets.get("menus", [])):
            st = r.get("_state")
            if st in ("A", "D"):
                raise Conflict("메뉴를 새로 만들거나 지울 수 없습니다. 순서·사용·권한 체크만 바꿀 수 있습니다.")
            if st != "U":
                continue
            m = s.get(SyMenu, int(r.get("menu_seq") or 0))
            if m is None:
                raise NotFound("이미 없는 메뉴가 있습니다. 다시 조회하십시오.")
            # 순서·사용
            if "sort_no" in r and r["sort_no"] is not None and not isinstance(r["sort_no"], bool):
                try:
                    new_sort = int(r["sort_no"])
                except (TypeError, ValueError):
                    errs.add("menus", i, "sort_no", "순서는 정수입니다.")
                    continue
                if new_sort != m.sort_no:
                    old, m.sort_no = m.sort_no, new_sort
                    s.flush()
                    audit("메뉴권한변경", "sy_menu", m.menu_seq, m.menu_cd, {"sort_no": old}, {"sort_no": new_sort}, session=s)
                    done += 1
            if "use_yn" in r and bool(r["use_yn"]) != bool(m.use_yn):
                if not r["use_yn"] and m.menu_cd in NO_OFF:
                    raise Conflict(f"'{m.menu_name}' 메뉴는 사용을 끌 수 없습니다(끄면 되돌릴 화면이 막힙니다).")
                m.use_yn = bool(r["use_yn"])
                s.flush()
                audit("메뉴권한변경", "sy_menu", m.menu_seq, m.menu_cd, {"use_yn": not m.use_yn}, {"use_yn": m.use_yn}, session=s)
                done += 1
            # 권한 체크: 그룹 열마다
            for col, g in groups.items():
                if col not in r:
                    continue
                if m.up_menu_seq is None:
                    if r[col]:
                        raise Conflict(f"'{m.menu_name}'은(는) 1단계 메뉴라 권한을 줄 수 없습니다. 하위 메뉴에 주십시오.")
                    continue
                if set_menu_auth(s, g, m, bool(r[col])):
                    done += 1
        errs.raise_if_any()
        return {"key": None, "message": f"저장했습니다. {done}건 바꿨습니다." if done else "바뀐 내용이 없습니다."}
