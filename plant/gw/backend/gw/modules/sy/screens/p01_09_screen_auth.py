"""01-09 화면권한등록 (그룹웨어 01 5.9절, 7.1절, 8.1·8.2·8.5절) — 설정 화면, 탭 넷.

- 조회조건 `권한그룹`★ 한 그룹의 권한을 본다. 저장 요청에는 조회조건이 실리지 않으므로 행마다 숨은 칸 `group_seq`를 둔다.
- [메뉴 묶음]: `설정` 탭의 여덟 묶음(2.1절)마다 부여·읽고쓰기·읽기·엑셀·출력(`sy_group_menu_auth`). 부여를 끄면 행을 지운다.
- [예외]: 왼쪽 묶음 목록(`select_query`)에서 고르면 오른쪽에 그 묶음의 화면들. 예외가 없는 화면은 묶음 값을 보이고, 값을 바꿔 저장하면 그 그룹의 화면 예외가 생긴다
  (`예외설정여부`는 회색). 예외를 없애는 길은 행삭제다(설계서 버튼 줄은 `조회·저장`뿐이나 예외를 거둘 길이 없어 `행삭제`를 더했다).
- [사용자 예외]: 5.9절의 [예외] 아래 하위 탭. 공용 화면 틀이 하위 탭을 두지 않아 탭 하나로 둔다. 사번(`sy_emp` 코드도움)·화면(`sy_prog`)·네 권한.
- [기능 권한]: 기능코드·기능명·담당 문서·화면은 회색, 부여만 고친다(8.2절 `sy_func`·`sy_group_func_auth`).
- 규칙(`admin_services.py`): 읽고쓰기를 켜면 읽기도 켜진다. `SYSADMIN`·`AUDIT` 그룹의 권한은 seed로만 바뀐다(409). `AUDIT`에는 읽고쓰기를 줄 수 없다(422).
  자기 자신에게 사용자 예외를 줄 수 없다(403). 변경은 권한 변경 기록(`그룹`·`그룹예외`·`사용자예외`·`기능권한`)에 변경 전·후로 남는다.
- 기능권한 `SY.AUTH.GRANT`가 있어야 저장한다(8.2절). 화면 권한: `SYSADMIN` 읽고쓰기, `AUDIT` 읽기(8.1절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Errors, Forbidden, Invalid, NotFound
from plant_common.screen import F, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ...og.models import OgEmp
from .. import admin_services as adm
from ..models import SyFunc, SyGroupFuncAuth, SyGroupMenuAuth, SyProcMenu, SyProgExcept, SyProgram, SyUser, SyUserGroup
from ..services import has_func

BITS = [
    F("can_rw", "읽고쓰기", "check", width=70),
    F("can_read", "읽기", "check", width=60),
    F("can_excel", "엑셀", "check", width=60),
    F("can_print", "출력", "check", width=60),
]
MENU_COLS = [
    F("group_seq", "그룹", "int", hidden=True),
    F("proc_menu_seq", "묶음", "int", hidden=True),
    F("proc_menu_cd", "묶음ID", readonly=True, width=110),
    F("proc_menu_name", "묶음명", readonly=True, width=220),
    F("granted", "부여", "check", width=60),
    *BITS,
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
TREE_COLS = [
    F("proc_menu_seq", "묶음", "int", hidden=True),
    F("proc_menu_cd", "묶음ID", readonly=True, width=100),
    F("proc_menu_name", "묶음명", readonly=True, width=200),
]
PROG_COLS = [
    F("group_seq", "그룹", "int", hidden=True),
    F("program_seq", "화면", "int", hidden=True),
    F("program_id", "화면ID", readonly=True, width=80),
    F("program_name", "화면명", readonly=True, width=200),
    F("except_set", "예외설정여부", "check", readonly=True, width=90),
    *BITS,
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
UEX_COLS = [
    F("except_seq", "예외", "int", hidden=True),
    F("emp_seq", "사번", "help", help="sy_emp", required=True, key_edit=True, width=110),
    F("prog_seq", "화면", "help", help="sy_prog", required=True, key_edit=True, width=140),
    *BITS,
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
FUNC_COLS = [
    F("group_seq", "그룹", "int", hidden=True),
    F("func_seq", "기능", "int", hidden=True),
    F("func_cd", "기능코드", readonly=True, width=140),
    F("func_name", "기능명", readonly=True, width=300),
    F("owner_doc", "담당 문서", readonly=True, width=70),
    F("program_id", "화면", readonly=True, width=70),
    F("granted", "부여", "check", width=60),
]


def _bits(row: dict) -> dict:
    return {k: bool(row.get(k)) for k in adm.RIGHTS}


@screen("01-09")
class ScreenAuthScreen(Screen):
    module = "sy"
    name = "화면권한등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    cond = [F("group_seq", "권한그룹", "help", help="sy_group", required=True)]
    tabs = [
        Tab(id="menu", label="메뉴 묶음", blocks=["menu"]),
        Tab(id="except", label="예외", blocks=["prog"], left=["tree"]),
        Tab(id="uexcept", label="사용자 예외", blocks=["uexcept"]),
        Tab(id="func", label="기능 권한", blocks=["func"]),
    ]
    sheets = [
        Sheet(id="menu", label="메뉴 묶음", key=["proc_menu_seq"], columns=MENU_COLS, row_add=False, row_delete=False),
        Sheet(id="tree", label="묶음", key=["proc_menu_seq"], columns=TREE_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="prog", label="화면", key=["program_seq"], columns=PROG_COLS, row_add=False),
        Sheet(id="uexcept", label="사용자 예외", key=["except_seq"], columns=UEX_COLS),
        Sheet(id="func", label="기능 권한", key=["func_seq"], columns=FUNC_COLS, row_add=False, row_delete=False),
    ]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        g = s.get(SyUserGroup, int(cond["group_seq"])) if cond.get("group_seq") else None
        if g is None:
            raise NotFound("권한그룹이 없습니다.")
        if key:  # 왼쪽 묶음을 골랐다: 오른쪽 화면 목록만 다시 준다
            return {"head": None, "sheets": {"prog": {"rows": self._prog_rows(s, g, int(key["proc_menu_seq"]))}}}
        menus = adm.settings_menus(s)
        menu_rows = []
        for m in menus:
            a = s.get(SyGroupMenuAuth, (g.group_seq, m.proc_menu_seq))
            menu_rows.append({"group_seq": g.group_seq, "proc_menu_seq": m.proc_menu_seq, "proc_menu_cd": m.proc_menu_cd,
                              "proc_menu_name": m.proc_menu_name, "granted": a is not None, **adm.rights_of(a),
                              "updated_at": a.updated_at if a else None})
        tree = [{"proc_menu_seq": m.proc_menu_seq, "proc_menu_cd": m.proc_menu_cd, "proc_menu_name": m.proc_menu_name} for m in menus]
        progs = {p.program_seq: p for p in adm.settings_programs(s)}
        uex = []
        for x in s.scalars(select(SyProgExcept).where(SyProgExcept.user_seq.is_not(None),
                                                      SyProgExcept.program_seq.in_(progs)).order_by(SyProgExcept.except_seq)):
            u = s.get(SyUser, x.user_seq)
            e = adm.emp_of(s, u)
            p = progs[x.program_seq]
            uex.append({"except_seq": x.except_seq, "emp_seq": e.emp_seq if e else None, "emp_no": e.emp_no if e else u.user_id,
                        "emp_nm": e.emp_name if e else adm.person_name(s, u), "prog_seq": p.program_seq, "prog_cd": p.program_id,
                        "prog_nm": p.program_name, **adm.rights_of(x), "updated_at": x.updated_at})
        granted = {a.func_seq for a in s.scalars(select(SyGroupFuncAuth).where(SyGroupFuncAuth.group_seq == g.group_seq))}
        funcs = []
        for f in s.scalars(select(SyFunc).order_by(SyFunc.func_cd)):
            p = s.get(SyProgram, f.program_seq) if f.program_seq else None
            funcs.append({"group_seq": g.group_seq, "func_seq": f.func_seq, "func_cd": f.func_cd, "func_name": f.func_name,
                          "owner_doc": f.owner_doc, "program_id": p.program_id if p else None, "granted": f.func_seq in granted})
        return {"head": None, "sheets": {"menu": {"rows": menu_rows}, "tree": {"rows": tree}, "prog": {"rows": []},
                                         "uexcept": {"rows": uex}, "func": {"rows": funcs}}}

    @staticmethod
    def _prog_rows(s, g: SyUserGroup, proc_menu_seq: int) -> list[dict]:
        rows = []
        for p in adm.settings_programs(s, proc_menu_seq):
            ex = adm.get_group_except(s, g, p)
            vals = adm.rights_of(ex) if ex is not None else adm.inherited_rights(s, g, p)  # 예외가 없으면 묶음 값
            rows.append({"group_seq": g.group_seq, "program_seq": p.program_seq, "program_id": p.program_id, "program_name": p.program_name,
                         "except_set": ex is not None, **vals, "updated_at": ex.updated_at if ex else None})
        return rows

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        if not has_func(ctx.user, "SY.AUTH.GRANT", session=s):
            raise Forbidden("화면 권한·기능 권한을 바꿀 권한(SY.AUTH.GRANT)이 없습니다.")
        errs = Errors()
        n = 0

        def group_of(r: dict) -> SyUserGroup:
            g = s.get(SyUserGroup, int(r["group_seq"])) if r.get("group_seq") else None
            if g is None:
                raise Invalid("권한그룹을 고른 뒤 조회하고 저장하십시오.")
            return g

        for i, r in enumerate(sheets.get("menu", [])):
            if r.get("_state") != "U":
                continue
            try:
                g = group_of(r)
                m = s.get(SyProcMenu, int(r["proc_menu_seq"]))
                if m is None or m.proc_menu_cd == "TOP":
                    raise adm.bad("proc_menu_name", "권한을 줄 수 없는 묶음입니다.")
                cur = s.get(SyGroupMenuAuth, (g.group_seq, m.proc_menu_seq))
                if cur is not None:
                    check_updated_at(cur, r.get("updated_at"))
                n += int(adm.save_menu_auth(s, g, m, bool(r.get("granted")), _bits(r)))
            except Invalid as e:
                errs.items.extend(adm.rowed(e, "menu", i))
        for i, r in enumerate(sheets.get("prog", [])):
            st = r.get("_state")
            if st not in ("U", "D"):
                continue
            try:
                g = group_of(r)
                p = s.get(SyProgram, int(r["program_seq"]))
                if p is None or p.program_seq not in {x.program_seq for x in adm.settings_programs(s)}:
                    raise adm.bad("program_id", "권한을 줄 수 없는 화면입니다.")
                if st == "D":
                    n += int(adm.delete_group_except(s, g, p))
                else:
                    ex = adm.get_group_except(s, g, p)
                    if ex is not None:
                        check_updated_at(ex, r.get("updated_at"))
                    n += int(adm.save_group_except(s, g, p, _bits(r)))
            except Invalid as e:
                errs.items.extend(adm.rowed(e, "prog", i))
        for i, r in enumerate(sheets.get("uexcept", [])):
            st = r.get("_state")
            if st not in ("A", "U", "D"):
                continue
            try:
                if st == "A":
                    emp = s.get(OgEmp, int(r["emp_seq"])) if r.get("emp_seq") else None
                    prog = s.get(SyProgram, int(r["prog_seq"])) if r.get("prog_seq") else None
                    if prog is not None and prog.program_seq not in {x.program_seq for x in adm.settings_programs(s)}:
                        raise adm.bad("prog_seq", "권한을 줄 수 없는 화면입니다.")
                    adm.save_user_except(s, None, emp, prog, _bits(r))
                    n += 1
                    continue
                ex = s.get(SyProgExcept, int(r.get("except_seq") or 0))
                if ex is None or ex.user_seq is None:
                    raise adm.bad("emp_seq", "이미 지워졌거나 없는 예외입니다. 다시 조회하십시오.")
                check_updated_at(ex, r.get("updated_at"))
                if st == "D":
                    adm.delete_user_except(s, ex)
                    n += 1
                else:
                    before = adm.rights_of(ex)
                    adm.save_user_except(s, ex, None, s.get(SyProgram, ex.program_seq), _bits(r))
                    n += int(before != adm.rights_of(ex))
            except Invalid as e:
                errs.items.extend(adm.rowed(e, "uexcept", i))
        for i, r in enumerate(sheets.get("func", [])):
            if r.get("_state") != "U":
                continue
            try:
                g = group_of(r)
                f = s.get(SyFunc, int(r["func_seq"]))
                if f is None:
                    raise adm.bad("func_cd", "없는 기능입니다. 다시 조회하십시오.")
                n += int(adm.set_func_grant(s, g, f, bool(r.get("granted"))))
            except Invalid as e:
                errs.items.extend(adm.rowed(e, "func", i))
        errs.raise_if_any()
        return {"key": None, "message": f"저장했습니다({n}건)."}
