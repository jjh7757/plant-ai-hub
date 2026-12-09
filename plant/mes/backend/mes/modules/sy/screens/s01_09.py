"""01-09 그룹별권한등록 (MES 01 5.9절, 7.1·8.1·8.2·8.6절).

조회조건의 권한그룹을 고르면 그 그룹의 권한을 네 탭으로 본다.
- [프로세스 메뉴]: 프로세스 메뉴마다 부여·읽고쓰기·읽기·엑셀·출력(`sy_group_menu_auth`). 부여를 끄면 행을 지운다.
- [예외]: 왼쪽 프로세스 메뉴를 고르면 오른쪽에 그 메뉴의 화면이 나온다(`select_query`). 화면마다 그룹 예외(`sy_prog_except`의 그룹 행).
  예외를 지우려면 행삭제(폴더 권한으로 돌아간다).
- [사용자 예외]: 그 그룹 구성원의 화면 예외(`sy_prog_except`의 작업자 행). 설계서는 [예외]의 하위 탭으로 적었으나 화면 틀에 하위 탭이
  없어 같은 줄의 탭으로 놓았다.
- [기능 권한]: 기능마다 부여(`sy_group_func_auth`, 8.2절).
규칙: 읽고쓰기를 켜면 읽기도 켜진다. `SYSADMIN`·`AUDIT` 그룹의 권한은 seed로만 바뀐다(서버가 409로 막고, 응답의 `columns`로 열을 회색으로 만든다).
이 화면은 `SYSADMIN`만 연다(8.6절). 변경은 권한 변경 기록(1531: 그룹·그룹예외·사용자예외·기능권한)에 변경 전·후로 남는다.
머리는 어느 그룹인지 싣는 숨김 칸 하나다(저장 요청은 조회조건을 싣지 않으므로).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.errors import Conflict, Errors, Invalid
from plant_common.screen import F, Head, Screen, ScreenContext, Sheet, Tab, screen

from ....lookups import fill_help
from ..admin_services import require_sysadmin
from ..models import (
    SyFunc, SyGroupFuncAuth, SyGroupMenuAuth, SyProcMenu, SyProgExcept, SyProgram, SyUserGroup, SyUserGroupMember,
)
from ..services import auth_log
from ._common import truth

PID = "01-09"
SYSTEM_MSG = "시스템 그룹({cd})의 권한은 seed로만 바뀝니다."
KIND_LABEL = {"SCR": "관리화면", "POP": "POP"}


def _bits(v) -> tuple[bool, bool, bool, bool]:
    """읽고쓰기를 켜면 읽기도 켜진다(5.9절)."""
    rw, rd, xl, pr = (truth(v.get(k)) for k in ("can_rw", "can_read", "can_excel", "can_print"))
    return rw, rd or rw, xl, pr


def _perm_cols() -> list:
    return [F("can_rw", "읽고쓰기", "check", width=70), F("can_read", "읽기", "check", width=60),
            F("can_excel", "엑셀", "check", width=60), F("can_print", "출력", "check", width=60)]


MENU_COLS = [
    F("proc_menu_seq", "프로세스메뉴", "int", hidden=True),
    F("proc_menu_cd", "프로세스메뉴ID", readonly=True, width=110),
    F("proc_menu_name", "프로세스메뉴명", readonly=True, width=200),
    F("granted", "부여", "check", width=60),
    *_perm_cols(),
]
TREE_COLS = [
    F("proc_menu_seq", "프로세스메뉴", "int", hidden=True),
    F("proc_menu_cd", "프로세스메뉴ID", readonly=True, width=100),
    F("proc_menu_name", "프로세스메뉴명", readonly=True, width=180),
]
EXCEPT_COLS = [
    F("program_seq", "화면", "int", hidden=True),
    F("program_id", "화면ID", readonly=True, width=80),
    F("program_name", "화면명", readonly=True, width=180),
    F("has_except", "예외설정여부", "check", readonly=True, width=80),
    *_perm_cols(),
]
USER_EXCEPT_COLS = [
    F("except_seq", "예외", "int", hidden=True),
    F("worker_seq", "작업자", "help", help="worker", required=True, key_edit=True, width=110),
    F("program_seq", "화면", "help", help="auth_program", required=True, key_edit=True, width=130),
    *_perm_cols(),
]
FUNC_COLS = [
    F("func_seq", "기능", "int", hidden=True),
    F("func_cd", "기능코드", readonly=True, width=150),
    F("func_name", "기능명", readonly=True, width=260),
    F("func_kind_nm", "구분", readonly=True, width=70),
    F("owner_doc", "담당 문서", readonly=True, width=70),
    F("program_id", "화면", readonly=True, width=70),
    F("granted", "부여", "check", width=60),
]
EDITABLE = {"granted", "can_rw", "can_read", "can_excel", "can_print", "worker_seq", "program_seq"}


def _locked(cols: list) -> list:
    return [c.model_copy(update={"readonly": True}) if c.name in EDITABLE else c for c in cols]


@screen(PID)
class GroupAuthScreen(Screen):
    module = "sy"
    name = "그룹별권한등록"
    kind = "입력"
    buttons = ["query", "save"]
    cond = [F("group_seq", "권한그룹", "help", help="auth_group", required=True)]
    head = Head(key=["group_seq"], fields=[F("group_seq", "권한그룹", "int", hidden=True)])
    tabs = [
        Tab(id="menu", label="프로세스 메뉴", blocks=["menu"]),
        Tab(id="except", label="예외", blocks=["prog_except"], left=["tree"]),
        Tab(id="uexcept", label="사용자 예외", blocks=["user_except"]),
        Tab(id="func", label="기능 권한", blocks=["func"]),
    ]
    sheets = [
        Sheet(id="menu", label="프로세스 메뉴", key=["proc_menu_seq"], columns=MENU_COLS, row_add=False, row_delete=False),
        Sheet(id="tree", label="프로세스 메뉴 트리", key=["proc_menu_seq"], columns=TREE_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="prog_except", label="화면 예외", key=["program_seq"], columns=EXCEPT_COLS, row_add=False),
        Sheet(id="user_except", label="사용자 예외", key=["except_seq"], columns=USER_EXCEPT_COLS),
        Sheet(id="func", label="기능 권한", key=["func_seq"], columns=FUNC_COLS, row_add=False, row_delete=False),
    ]

    # ---------- 조회 ----------
    def _group(self, s, group_seq) -> SyUserGroup:
        g = s.get(SyUserGroup, group_seq) if group_seq else None
        if g is None:
            raise Invalid("권한그룹을 고르십시오.")
        return g

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        require_sysadmin(ctx, "그룹별권한등록")
        s = ctx.session
        g = self._group(s, cond.get("group_seq"))
        head = {"group_seq": g.group_seq}
        if key and key.get("proc_menu_seq"):
            return {"head": head, "sheets": {"prog_except": self._except_block(s, g, int(key["proc_menu_seq"]))}}
        menus = list(s.scalars(select(SyProcMenu).where(SyProcMenu.use_yn == True)  # noqa: E712
                               .order_by(SyProcMenu.sort_order, SyProcMenu.proc_menu_cd)))
        granted = {m.proc_menu_seq: m for m in s.scalars(select(SyGroupMenuAuth).where(SyGroupMenuAuth.group_seq == g.group_seq))}
        mrows = []
        for m in menus:
            a = granted.get(m.proc_menu_seq)
            mrows.append({"proc_menu_seq": m.proc_menu_seq, "proc_menu_cd": m.proc_menu_cd, "proc_menu_name": m.proc_menu_name,
                          "granted": a is not None, "can_rw": bool(a and a.can_rw), "can_read": bool(a and a.can_read),
                          "can_excel": bool(a and a.can_excel), "can_print": bool(a and a.can_print)})
        trows = [{"proc_menu_seq": m.proc_menu_seq, "proc_menu_cd": m.proc_menu_cd, "proc_menu_name": m.proc_menu_name}
                 for m in menus]
        return {"head": head, "sheets": {
            "menu": self._block(g, MENU_COLS, mrows),
            "tree": {"rows": trows},
            "prog_except": self._block(g, EXCEPT_COLS, []),
            "user_except": self._block(g, USER_EXCEPT_COLS, self._user_except_rows(s, g)),
            "func": self._block(g, FUNC_COLS, self._func_rows(s, g)),
        }}

    def _block(self, g: SyUserGroup, cols: list, rows: list[dict]) -> dict:
        out: dict = {"rows": rows}
        if g.is_system:  # 시스템 그룹의 권한은 seed로만 바뀐다 → 열을 회색으로
            out["columns"] = _locked(cols)
        return out

    def _except_block(self, s, g: SyUserGroup, proc_menu_seq: int) -> dict:
        menu = s.get(SyGroupMenuAuth, (g.group_seq, proc_menu_seq))
        base = ((bool(menu.can_rw), bool(menu.can_read), bool(menu.can_excel), bool(menu.can_print)) if menu
                else (False, False, False, False))
        exc = {e.program_seq: e for e in s.scalars(select(SyProgExcept).where(
            SyProgExcept.group_seq == g.group_seq, SyProgExcept.worker_seq.is_(None)))}
        rows = []
        for p in s.scalars(select(SyProgram).where(SyProgram.proc_menu_seq == proc_menu_seq, SyProgram.use_yn == True)  # noqa: E712
                           .order_by(SyProgram.program_id)):
            e = exc.get(p.program_seq)
            rw, rd, xl, pr = ((bool(e.can_rw), bool(e.can_read), bool(e.can_excel), bool(e.can_print)) if e else base)
            rows.append({"program_seq": p.program_seq, "program_id": p.program_id, "program_name": p.program_name,
                         "has_except": e is not None, "can_rw": rw, "can_read": rd, "can_excel": xl, "can_print": pr})
        return self._block(g, EXCEPT_COLS, rows)

    def _user_except_rows(self, s, g: SyUserGroup) -> list[dict]:
        q = (select(SyProgExcept).join(SyUserGroupMember, SyUserGroupMember.worker_seq == SyProgExcept.worker_seq)
             .where(SyUserGroupMember.group_seq == g.group_seq).order_by(SyProgExcept.except_seq))
        rows = [{"except_seq": e.except_seq, "worker_seq": e.worker_seq, "program_seq": e.program_seq, "can_rw": bool(e.can_rw),
                 "can_read": bool(e.can_read), "can_excel": bool(e.can_excel), "can_print": bool(e.can_print)}
                for e in s.scalars(q)]
        fill_help(s, rows, "worker_seq", "worker")
        progs = {p.program_seq: p for p in s.scalars(select(SyProgram).where(SyProgram.program_seq.in_(
            {r["program_seq"] for r in rows} or {-1})))}
        for r in rows:
            p = progs.get(r["program_seq"])
            r["program_cd"], r["program_nm"] = (p.program_id, p.program_name) if p else (None, None)
        return rows

    def _func_rows(self, s, g: SyUserGroup) -> list[dict]:
        have = set(s.scalars(select(SyGroupFuncAuth.func_seq).where(SyGroupFuncAuth.group_seq == g.group_seq)))
        progs = {p.program_seq: p.program_id for p in s.scalars(select(SyProgram))}
        return [{"func_seq": f.func_seq, "func_cd": f.func_cd, "func_name": f.func_name,
                 "func_kind_nm": KIND_LABEL.get(f.func_kind, f.func_kind), "owner_doc": f.owner_doc,
                 "program_id": progs.get(f.program_seq), "granted": f.func_seq in have}
                for f in s.scalars(select(SyFunc).order_by(SyFunc.func_cd))]

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        require_sysadmin(ctx, "그룹별권한등록")
        s = ctx.session
        g = self._group(s, (head or {}).get("group_seq"))
        if g.is_system and any(r.get("_state") in ("A", "U", "D") for rows in sheets.values() for r in rows):
            raise Conflict(SYSTEM_MSG.format(cd=g.group_cd))
        errs = Errors()
        n = 0
        n += self._save_menu(s, g, sheets.get("menu", []), errs)
        n += self._save_except(s, g, sheets.get("prog_except", []), errs)
        n += self._save_user_except(s, g, sheets.get("user_except", []), errs)
        n += self._save_func(s, g, sheets.get("func", []), errs)
        errs.raise_if_any()
        s.flush()
        return {"key": {"group_seq": g.group_seq},
                "message": (f"저장했습니다({n}건). 권한은 그 그룹 구성원의 다음 요청부터 바뀝니다." if n else "바뀐 내용이 없습니다.")}

    def _no_add(self, block: str, rows: list[dict], what: str) -> None:
        if any(r.get("_state") == "A" for r in rows):
            raise Conflict(f"{what}은(는) 행을 더하거나 지울 수 없습니다.")

    def _save_menu(self, s, g, rows: list[dict], errs: Errors) -> int:
        self._no_add("menu", rows, "프로세스 메뉴 권한")
        n = 0
        for i, r in enumerate(rows):
            if r.get("_state") == "D":
                raise Conflict("프로세스 메뉴 권한은 행을 지울 수 없습니다. '부여'를 끄십시오.")
            if r.get("_state") != "U":
                continue
            m = s.get(SyProcMenu, r.get("proc_menu_seq")) if r.get("proc_menu_seq") else None
            if m is None:
                errs.add("menu", i, "proc_menu_seq", "없는 프로세스 메뉴입니다. 다시 조회하십시오.")
                continue
            cur = s.get(SyGroupMenuAuth, (g.group_seq, m.proc_menu_seq))
            before = ({"can_rw": cur.can_rw, "can_read": cur.can_read, "can_excel": cur.can_excel, "can_print": cur.can_print}
                      if cur else None)
            if not truth(r.get("granted")):
                if cur is not None:
                    auth_log(s, "삭제", "그룹", group_seq=g.group_seq, proc_menu_seq=m.proc_menu_seq,
                             detail={"group_cd": g.group_cd, "proc_menu_cd": m.proc_menu_cd, "before": before})
                    s.delete(cur)
                    n += 1
                continue
            bits = _bits(r)
            if cur is None:
                if not any(bits):  # 체크만 하면 네 권한이 모두 켜진 채 만들어진다(ERP와 같다)
                    bits = (True, True, True, True)
                s.add(SyGroupMenuAuth(group_seq=g.group_seq, proc_menu_seq=m.proc_menu_seq, can_rw=bits[0], can_read=bits[1],
                                      can_excel=bits[2], can_print=bits[3]))
                auth_log(s, "추가", "그룹", group_seq=g.group_seq, proc_menu_seq=m.proc_menu_seq, values=bits,
                         detail={"group_cd": g.group_cd, "proc_menu_cd": m.proc_menu_cd, "after": _named(bits)})
                n += 1
            elif before != _named(bits):
                cur.can_rw, cur.can_read, cur.can_excel, cur.can_print = bits
                auth_log(s, "수정", "그룹", group_seq=g.group_seq, proc_menu_seq=m.proc_menu_seq, values=bits,
                         detail={"group_cd": g.group_cd, "proc_menu_cd": m.proc_menu_cd, "before": before,
                                 "after": _named(bits)})
                n += 1
        return n

    def _save_except(self, s, g, rows: list[dict], errs: Errors) -> int:
        self._no_add("prog_except", rows, "화면 예외")
        n = 0
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st not in ("U", "D"):
                continue
            p = s.get(SyProgram, r.get("program_seq")) if r.get("program_seq") else None
            if p is None:
                errs.add("prog_except", i, "program_seq", "없는 화면입니다. 다시 조회하십시오.")
                continue
            cur = s.scalars(select(SyProgExcept).where(SyProgExcept.program_seq == p.program_seq,
                                                       SyProgExcept.group_seq == g.group_seq,
                                                       SyProgExcept.worker_seq.is_(None))).first()
            before = _row_named(cur)
            if st == "D":
                if cur is not None:
                    auth_log(s, "삭제", "그룹예외", group_seq=g.group_seq, program_seq=p.program_seq,
                             detail={"group_cd": g.group_cd, "program_id": p.program_id, "before": before})
                    s.delete(cur)
                    n += 1
                continue
            bits = _bits(r)
            if cur is None:
                s.add(SyProgExcept(program_seq=p.program_seq, group_seq=g.group_seq, worker_seq=None, can_rw=bits[0],
                                   can_read=bits[1], can_excel=bits[2], can_print=bits[3]))
                auth_log(s, "추가", "그룹예외", group_seq=g.group_seq, program_seq=p.program_seq, values=bits,
                         detail={"group_cd": g.group_cd, "program_id": p.program_id, "after": _named(bits)})
                n += 1
            elif before != _named(bits):
                cur.can_rw, cur.can_read, cur.can_excel, cur.can_print = bits
                auth_log(s, "수정", "그룹예외", group_seq=g.group_seq, program_seq=p.program_seq, values=bits,
                         detail={"group_cd": g.group_cd, "program_id": p.program_id, "before": before, "after": _named(bits)})
                n += 1
        return n

    def _save_user_except(self, s, g, rows: list[dict], errs: Errors) -> int:
        n = 0
        seen: set[tuple] = set()
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st not in ("A", "U", "D"):
                continue
            if st == "A":
                w, p = r.get("worker_seq"), s.get(SyProgram, r.get("program_seq")) if r.get("program_seq") else None
                if p is None:
                    errs.add("user_except", i, "program_seq", "없는 화면입니다.")
                    continue
                if code_name(p.screen_kind, session=s) == "POP":
                    errs.add("user_except", i, "program_seq", "관리 화면만 고를 수 있습니다.")
                    continue
                if not w or s.get(SyUserGroupMember, (g.group_seq, w)) is None:
                    errs.add("user_except", i, "worker_seq", f"{g.group_cd} 그룹의 구성원만 고를 수 있습니다.")
                    continue
                if (w, p.program_seq) in seen or s.scalars(select(SyProgExcept).where(
                        SyProgExcept.program_seq == p.program_seq, SyProgExcept.worker_seq == w)).first() is not None:
                    errs.add("user_except", i, "program_seq", "이 작업자는 그 화면에 이미 사용자 예외가 있습니다.")
                    continue
                seen.add((w, p.program_seq))
                bits = _bits(r)
                s.add(SyProgExcept(program_seq=p.program_seq, group_seq=None, worker_seq=w, can_rw=bits[0], can_read=bits[1],
                                   can_excel=bits[2], can_print=bits[3]))
                auth_log(s, "추가", "사용자예외", group_seq=g.group_seq, target_worker_seq=w, program_seq=p.program_seq,
                         values=bits, detail={"group_cd": g.group_cd, "program_id": p.program_id, "after": _named(bits)})
                n += 1
                continue
            e = s.get(SyProgExcept, r.get("except_seq")) if r.get("except_seq") else None
            if e is None or e.worker_seq is None or s.get(SyUserGroupMember, (g.group_seq, e.worker_seq)) is None:
                errs.add("user_except", i, "except_seq", "이미 지워졌거나 이 그룹의 사용자 예외가 아닙니다. 다시 조회하십시오.")
                continue
            p = s.get(SyProgram, e.program_seq)
            before = _row_named(e)
            if st == "D":
                auth_log(s, "삭제", "사용자예외", group_seq=g.group_seq, target_worker_seq=e.worker_seq,
                         program_seq=e.program_seq,
                         detail={"group_cd": g.group_cd, "program_id": p.program_id if p else None, "before": before})
                s.delete(e)
                n += 1
                continue
            bits = _bits(r)
            if before != _named(bits):
                e.can_rw, e.can_read, e.can_excel, e.can_print = bits
                auth_log(s, "수정", "사용자예외", group_seq=g.group_seq, target_worker_seq=e.worker_seq,
                         program_seq=e.program_seq, values=bits,
                         detail={"group_cd": g.group_cd, "program_id": p.program_id if p else None, "before": before,
                                 "after": _named(bits)})
                n += 1
        return n

    def _save_func(self, s, g, rows: list[dict], errs: Errors) -> int:
        self._no_add("func", rows, "기능 권한")
        n = 0
        for i, r in enumerate(rows):
            if r.get("_state") == "D":
                raise Conflict("기능 권한은 행을 지울 수 없습니다. '부여'를 끄십시오.")
            if r.get("_state") != "U":
                continue
            f = s.get(SyFunc, r.get("func_seq")) if r.get("func_seq") else None
            if f is None:
                errs.add("func", i, "func_seq", "없는 기능입니다. 다시 조회하십시오.")
                continue
            cur = s.get(SyGroupFuncAuth, (g.group_seq, f.func_seq))
            want = truth(r.get("granted"))
            if want and cur is None:
                s.add(SyGroupFuncAuth(group_seq=g.group_seq, func_seq=f.func_seq))
                auth_log(s, "추가", "기능권한", group_seq=g.group_seq, func_seq=f.func_seq,
                         detail={"group_cd": g.group_cd, "func_cd": f.func_cd, "granted": [False, True]})
                n += 1
            elif cur is not None and not want:
                s.delete(cur)
                auth_log(s, "삭제", "기능권한", group_seq=g.group_seq, func_seq=f.func_seq,
                         detail={"group_cd": g.group_cd, "func_cd": f.func_cd, "granted": [True, False]})
                n += 1
        return n


def _named(bits) -> dict:
    return dict(zip(("can_rw", "can_read", "can_excel", "can_print"), bits))


def _row_named(e: SyProgExcept | None) -> dict | None:
    return _named((bool(e.can_rw), bool(e.can_read), bool(e.can_excel), bool(e.can_print))) if e else None
