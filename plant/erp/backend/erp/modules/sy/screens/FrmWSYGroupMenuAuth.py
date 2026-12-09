"""그룹별권한등록 (ERP 01 5.15절, 7.1절) — 프로세스 메뉴 × 그룹 체크표. 왼쪽 목록(트리) + 오른쪽 시트(규격 2.5절).

- 왼쪽 시트 `tree`: 대메뉴 > 프로세스 메뉴(`select_query`). 행을 고르면 `key={proc_menu_seq}`, `from="tree"`로 다시 조회해
  오른쪽 시트 `menu`를 그 프로세스 메뉴 한 줄로 좁힌다. 키 없는 조회는 `tree`와 `menu`(조건에 맞는 전부)를 함께 준다.
- 시트 `menu`의 그룹 열은 사용자그룹 순서대로 동적이다. 조회 응답의 `sheets.menu.columns`로 열을 정하고 열 이름은 `g{group_seq}`다.
  저장 요청은 바뀐 행(`_state=U`)에 그 열 값을 싣는다.
- 규칙: 체크하면 프로세스 메뉴 권한이 생기고 세부권한 다섯 개가 모두 켜진 채 함께 만들어진다. 해제하면 세부권한도 지운다.
  Administrator 열은 보이되 항상 체크(전체 권한)이고 고칠 수 없다. 변경은 권한 변경 기록(`그룹`)에 남는다.
  Administrator만 저장한다(8.1절).
- 버튼: Tree조회(`tree`, 트리 구조를 돌려준다), 조회, 저장, Jump [그룹별세부권한등록].
  [그룹별예외권한등록]·[사용자별예외권한등록] Jump는 그 화면이 2차라 만들지 않았다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code_name, codes_of
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.screen import Action, F, Jump, Layout, Screen, ScreenContext, Sheet, screen

from ..auth_services import admin_group, require_admin
from ..models import SyGroupDetailAuth, SyGroupMenuAuth, SyProcMenu, SyUserGroup
from ..services import auth_log

TREE_COLS = [
    F("proc_menu_seq", "프로세스메뉴", "int", hidden=True),
    F("main_menu_nm", "대메뉴", readonly=True, width=90),
    F("proc_menu_id", "프로세스메뉴ID", readonly=True, width=90),
    F("proc_menu_name", "프로세스메뉴명", readonly=True, width=200),
]
MENU_COLS = [
    F("proc_menu_seq", "프로세스메뉴", "int", hidden=True),
    F("proc_menu_id", "프로세스메뉴ID", readonly=True, width=90),
    F("proc_menu_name", "프로세스메뉴명", readonly=True, width=220),
]


def _truth(v) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "y", "yes")


def _gcol(group_seq: int) -> str:
    return f"g{group_seq}"


@screen("FrmWSYGroupMenuAuth")
class GroupMenuAuthScreen(Screen):
    name = "그룹별권한등록"
    kind = "입력"
    buttons = ["query", "save"]
    actions = [Action(id="tree", label="Tree조회", need="read", scope="none")]
    jumps = [Jump(id="to_detail", label="그룹별세부권한등록", target="FrmWSYGroupDetailAuth", from_="menu")]
    layout = Layout(left=["tree"], left_width=300)
    cond = [F("proc_menu_name", "프로세스메뉴명"), F("group_name", "그룹명")]
    sheets = [
        Sheet(id="tree", label="프로세스 메뉴", key=["proc_menu_seq"], columns=TREE_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="menu", label="그룹별권한", key=["proc_menu_seq"], columns=MENU_COLS, row_add=False, row_delete=False),
    ]

    # ---------- 조회 ----------
    def _menus(self, s, cond: dict, only: int | None = None) -> list[SyProcMenu]:
        q = select(SyProcMenu).where(SyProcMenu.use_yn == True).order_by(SyProcMenu.sort_order, SyProcMenu.proc_menu_id)  # noqa: E712
        if only is not None:
            q = q.where(SyProcMenu.proc_menu_seq == only)
        if cond.get("proc_menu_name"):
            q = q.where(SyProcMenu.proc_menu_name.contains(cond["proc_menu_name"].strip()))
        return list(s.scalars(q))

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        groups = list(s.scalars(select(SyUserGroup).order_by(SyUserGroup.sort_order, SyUserGroup.group_name)))
        if cond.get("group_name"):
            groups = [g for g in groups if cond["group_name"].strip() in g.group_name]
        granted = {(m.group_seq, m.proc_menu_seq) for m in s.scalars(select(SyGroupMenuAuth))}
        ag = admin_group(s).group_seq
        cols = MENU_COLS + [F(_gcol(g.group_seq), g.group_name, "check", readonly=g.group_seq == ag, width=70) for g in groups]
        only = int(key["proc_menu_seq"]) if key and key.get("proc_menu_seq") else None
        rows = []
        for m in self._menus(s, cond, only):
            r = {"proc_menu_seq": m.proc_menu_seq, "proc_menu_id": m.proc_menu_id, "proc_menu_name": m.proc_menu_name}
            for g in groups:
                r[_gcol(g.group_seq)] = True if g.group_seq == ag else (g.group_seq, m.proc_menu_seq) in granted
            rows.append(r)
        out = {"head": None, "sheets": {"menu": {"columns": cols, "rows": rows}}}
        if not key:
            out["sheets"]["tree"] = {"rows": self._tree_rows(s)}
        return out

    def _tree_rows(self, s) -> list[dict]:
        order = [c["name"] for c in codes_of("1021", session=s)]
        menus = list(s.scalars(select(SyProcMenu).where(SyProcMenu.use_yn == True)))  # noqa: E712
        menus.sort(key=lambda m: (order.index(code_name(m.main_menu)) if code_name(m.main_menu) in order else 99,
                                  m.sort_order or 0, m.proc_menu_id))
        return [{"proc_menu_seq": m.proc_menu_seq, "main_menu_nm": code_name(m.main_menu), "proc_menu_id": m.proc_menu_id,
                 "proc_menu_name": m.proc_menu_name} for m in menus]

    def action_tree(self, ctx: ScreenContext, key, rows, params) -> dict:
        tree: dict[str, dict] = {}
        for r in self._tree_rows(ctx.session):
            node = tree.setdefault(r["main_menu_nm"] or "기타", {"name": r["main_menu_nm"] or "기타", "children": []})
            node["children"].append({"id": r["proc_menu_id"], "name": r["proc_menu_name"], "proc_menu_seq": r["proc_menu_seq"]})
        return {"message": "프로세스 메뉴 트리를 조회했습니다.", "result": {"tree": list(tree.values())}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        require_admin(ctx)
        s = ctx.session
        ag = admin_group(s).group_seq
        errs = Errors()
        n = 0
        for i, r in enumerate(sheets.get("menu", [])):
            if r.get("_state") not in ("U", "A"):
                continue
            m = s.get(SyProcMenu, r.get("proc_menu_seq")) if r.get("proc_menu_seq") else None
            if m is None:
                errs.add("menu", i, "proc_menu_seq", "없는 프로세스 메뉴입니다. 다시 조회하십시오.")
                continue
            for k, v in r.items():
                if not (k.startswith("g") and k[1:].isdigit()):
                    continue
                gseq = int(k[1:])
                g = s.get(SyUserGroup, gseq)
                if g is None:
                    errs.add("menu", i, k, "없는 그룹입니다. 다시 조회하십시오.")
                    continue
                want = _truth(v)
                if gseq == ag:
                    if not want:
                        errs.add("menu", i, k, "Administrator 그룹의 권한은 고칠 수 없습니다(항상 전체 권한).")
                    continue
                has = s.get(SyGroupMenuAuth, (gseq, m.proc_menu_seq)) is not None
                if want and not has:
                    s.add(SyGroupMenuAuth(group_seq=gseq, proc_menu_seq=m.proc_menu_seq))
                    s.flush()
                    s.add(SyGroupDetailAuth(group_seq=gseq, proc_menu_seq=m.proc_menu_seq, can_rw=True, can_read=True,
                                            can_excel=True, can_print=True, can_amount=True))
                    s.flush()
                    auth_log(s, "추가", "그룹", proc_menu_seq=m.proc_menu_seq, target_group_seq=gseq,
                             values=(True, True, True, True, True),
                             detail={"group_name": g.group_name, "proc_menu_id": m.proc_menu_id})
                    n += 1
                elif has and not want:
                    d = s.get(SyGroupDetailAuth, (gseq, m.proc_menu_seq))
                    before = None
                    if d is not None:
                        before = {"can_rw": d.can_rw, "can_read": d.can_read, "can_excel": d.can_excel,
                                  "can_print": d.can_print, "can_amount": d.can_amount}
                        s.delete(d)
                        s.flush()
                    s.delete(s.get(SyGroupMenuAuth, (gseq, m.proc_menu_seq)))
                    s.flush()
                    auth_log(s, "삭제", "그룹", proc_menu_seq=m.proc_menu_seq, target_group_seq=gseq,
                             detail={"group_name": g.group_name, "proc_menu_id": m.proc_menu_id, "before": before})
                    n += 1
        errs.raise_if_any()
        return {"key": None, "message": f"저장했습니다({n}건). 그룹 구성원은 다음 로그인부터 메뉴가 바뀝니다."}

    # ---------- Jump ----------
    def jump_to_detail(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        s = ctx.session
        if not rows or not rows[0].get("proc_menu_seq"):
            raise NotFound("프로세스 메뉴 행을 고르십시오.")
        seq = int(rows[0]["proc_menu_seq"])
        ag = admin_group(s).group_seq
        g = s.scalars(select(SyGroupMenuAuth.group_seq).join(SyUserGroup, SyUserGroup.group_seq == SyGroupMenuAuth.group_seq)
                      .where(SyGroupMenuAuth.proc_menu_seq == seq, SyGroupMenuAuth.group_seq != ag)
                      .order_by(SyUserGroup.sort_order)).first()
        # 그룹별세부권한등록은 머리 없는 화면이라 응답 ③(조건으로 조회, 규격 2.6절)으로 연다
        return {"cond": {"proc_menu_seq": seq, **({"group_seq": g} if g else {})}}


_ = Conflict
