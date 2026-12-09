"""프로세스메뉴등록 (ERP 01 5.38절, 6.4절) — 프로세스 메뉴(업무 메뉴의 폴더 = 권한 단위)와 그 그림 요소를 고친다.

- 개발자용 화면이라 [운영] 운영환경설정(개발자) 프로세스 메뉴에 있다(8.1절: Administrator만 연다). 코드관리(개발자)(5.37절)에서 Jump로 연다.
- 규칙(5.38절): 표시구분은 그림 요소 종류 11개(1013). 직접 입력·대상조회·점프 후 입력·현황 조회·일괄 입력·그래픽 조회·출력은 프로그램이 필수,
  동일 모듈·타 모듈은 연결 프로세스메뉴가 필수(프로그램 없음), 판단·수작업은 프로그램도 연결 메뉴도 없다.
  연결 프로세스메뉴는 동일 모듈·타 모듈에서만 쓴다(6.4절).
- 프로세스메뉴ID는 처음 저장할 때만 정한다(권한·다른 메뉴가 이 메뉴를 가리키므로). 중복 불가(6.4절).
- 프로세스 메뉴를 지울 때: 그룹에 권한이 부여됐거나 다른 메뉴가 연결해 둔 메뉴는 지울 수 없다(먼저 권한·연결을 정리한다).
- [복사저장]은 머리와 그림 요소(연결선 포함)를 새 ID·이름으로 복사한다. 그룹별 권한은 복사하지 않는다(권한은 권한 화면의 일).
- Editor(그림 편집)와 프로세스메뉴 진행대상 설정(비활성)은 2차라 만들지 않았다. 1차 그림은 시트 순서대로 놓는다(5.38절).
"""

from __future__ import annotations

import re

from sqlalchemy import delete, func, select

from plant_common.codes import code_name
from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.screen import (
    Action, F, Head, HelpRequest, Screen, ScreenContext, Sheet, apply, check_updated_at, codehelp, save_rows, screen,
)

from ..models import SyGroupMenuAuth, SyProcMenu, SyProcMenuItem, SyProcMenuLink, SyProgram, SyUser

NEEDS_PROGRAM = {"직접 입력", "대상조회", "점프 후 입력", "현황 조회", "일괄 입력", "그래픽 조회", "출력"}
NEEDS_TARGET = {"동일 모듈", "타 모듈"}
_ID = re.compile(r"^[A-Za-z0-9_\-]{1,20}$")

HEAD = [
    F("proc_menu_seq", "프로세스메뉴", "int", hidden=True, readonly=True),
    F("proc_menu_name", "프로세스메뉴명", required=True),
    F("proc_menu_id", "프로세스메뉴ID", required=True, key_edit=True),
    F("lang", "언어", required=True, default="ko"),
    F("spacing", "간격", "int", default=40),
    F("updated_by_name", "최종작업자", readonly=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
    F("purpose", "목적", "textarea", required=True),
    F("overview", "개요", "textarea", required=True),
    F("main_menu", "대메뉴", "code", major="1021", required=True),
    F("bundle", "묶음", "code", major="1012", required=True),
    F("sort_order", "순서", "int"),
    F("use_yn", "사용여부", "check", default=True),
]
ITEM_COLS = [
    F("serl", "순번", "int", hidden=True, readonly=True),
    F("disp_name", "표시명", required=True, width=140),
    F("elem_kind", "표시구분", "code", major="1013", required=True, width=100),
    F("program_seq", "프로그램", "help", help="sy_program", width=180),
    F("program_cd", "프로그램ID", readonly=True, width=140),
    F("tooltip", "풍선도움말", width=200),
    F("icon_name", "아이콘 추가", width=100),
    F("help_yn", "도움말 지원", "check", width=70),
    F("target_proc_menu_seq", "연결 프로세스메뉴", "help", help="sy_proc_menu", width=180),
    F("show_in_menu", "업무메뉴표시", "check", default=True, width=80),
    F("sort_order", "순서", "int", width=60),
]


@codehelp("sy_program", columns=[("sy_program_cd", "프로그램ID"), ("sy_program_nm", "프로그램명")], value="sy_program_seq")
def program_help(h: HelpRequest) -> list[dict]:
    q = select(SyProgram).where(SyProgram.use_yn == True).order_by(SyProgram.program_id)  # noqa: E712
    if h.q:
        q = q.where(SyProgram.program_id.contains(h.q) | SyProgram.program_name.contains(h.q))
    return [{"sy_program_seq": p.program_seq, "sy_program_cd": p.program_id, "sy_program_nm": p.site_name or p.program_name}
            for p in h.session.scalars(q.limit(h.limit))]


@codehelp("sy_proc_menu", columns=[("sy_proc_menu_cd", "프로세스메뉴ID"), ("sy_proc_menu_nm", "프로세스메뉴명")],
          value="sy_proc_menu_seq")
def proc_menu_help(h: HelpRequest) -> list[dict]:
    q = select(SyProcMenu).where(SyProcMenu.use_yn == True).order_by(SyProcMenu.sort_order, SyProcMenu.proc_menu_id)  # noqa: E712
    if h.q:
        q = q.where(SyProcMenu.proc_menu_id.contains(h.q) | SyProcMenu.proc_menu_name.contains(h.q))
    return [{"sy_proc_menu_seq": m.proc_menu_seq, "sy_proc_menu_cd": m.proc_menu_id, "sy_proc_menu_nm": m.proc_menu_name}
            for m in h.session.scalars(q.limit(h.limit))]


def _fill(s, rows: list[dict]) -> None:
    progs = {p.program_seq: p for p in s.scalars(select(SyProgram))}
    menus = {m.proc_menu_seq: m for m in s.scalars(select(SyProcMenu))}
    for r in rows:
        p = progs.get(r.get("program_seq"))
        r["program_cd"], r["program_nm"] = (p.program_id, p.site_name or p.program_name) if p else (None, None)
        m = menus.get(r.get("target_proc_menu_seq"))
        r["target_proc_menu_cd"], r["target_proc_menu_nm"] = (m.proc_menu_id, m.proc_menu_name) if m else (None, None)


def _worker(s, user_seq: int | None) -> str | None:
    u = s.get(SyUser, user_seq) if user_seq else None
    return u.user_id if u else None


@screen("FrmWSYProcMenu")
class ProcMenuScreen(Screen):
    name = "프로세스메뉴등록"
    kind = "입력"
    cond = [F("proc_menu_id", "프로세스메뉴ID"), F("proc_menu_name", "프로세스메뉴명")]
    head = Head(key=["proc_menu_seq"], fields=HEAD)
    sheets = [Sheet(id="items", label="그림 요소", key=["serl"], columns=ITEM_COLS)]
    actions = [Action(id="copy_save", label="복사저장", need="rw", scope="doc",
                      ask="이 프로세스 메뉴를 새 ID로 복사해 저장하시겠습니까?",
                      params=[F("proc_menu_id", "새 프로세스메뉴ID", required=True),
                              F("proc_menu_name", "새 프로세스메뉴명", required=True)])]

    # ---------- 조회 ----------
    def _doc(self, s, m: SyProcMenu | None) -> dict:
        if m is None:
            return {"head": None, "sheets": {"items": {"rows": []}}}
        head = {f.name: getattr(m, f.name, None) for f in HEAD}
        head["updated_by_name"] = _worker(s, m.updated_by)
        q = select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == m.proc_menu_seq) \
            .order_by(SyProcMenuItem.sort_order, SyProcMenuItem.serl)
        rows = [{c.name: getattr(it, c.name, None) for c in ITEM_COLS} for it in s.scalars(q)]
        _fill(s, rows)
        return {"head": head, "sheets": {"items": {"rows": rows}}}

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key:
            m = s.get(SyProcMenu, int(key.get("proc_menu_seq") or 0))
            if m is None:
                raise NotFound("없는 프로세스 메뉴입니다.")
            return self._doc(s, m)
        q = select(SyProcMenu).order_by(SyProcMenu.sort_order, SyProcMenu.proc_menu_id)
        if (cond.get("proc_menu_id") or "").strip():
            q = q.where(SyProcMenu.proc_menu_id.contains(cond["proc_menu_id"].strip()))
        if (cond.get("proc_menu_name") or "").strip():
            q = q.where(SyProcMenu.proc_menu_name.contains(cond["proc_menu_name"].strip()))
        return self._doc(s, s.scalars(q).first())

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = head or {}
        errs = Errors()
        if head.get("proc_menu_seq"):
            m = s.get(SyProcMenu, head["proc_menu_seq"])
            if m is None:
                raise NotFound("이미 지워진 프로세스 메뉴입니다. 다시 조회하십시오.")
            check_updated_at(m, head.get("updated_at"))
            if head.get("proc_menu_id") != m.proc_menu_id:
                errs.add("head", None, "proc_menu_id", "프로세스메뉴ID는 처음 저장한 뒤에는 바꿀 수 없습니다.")
            is_new = False
        else:
            m, is_new = SyProcMenu(), True
            pid = str(head.get("proc_menu_id") or "")
            if not _ID.match(pid):
                errs.add("head", None, "proc_menu_id", "프로세스메뉴ID는 영문·숫자·-·_ 20자까지입니다.")
            elif s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id == pid)).first() is not None:
                errs.add("head", None, "proc_menu_id", f"프로세스메뉴ID {pid}가 이미 있습니다.")
        if len(str(head.get("lang") or "")) > 5:
            errs.add("head", None, "lang", "언어는 5자까지입니다(예: ko).")
        errs.raise_if_any()
        apply(m, head, HEAD, is_new=is_new)
        s.add(m)
        s.flush()

        def validate(row: dict, i: int, e: Errors) -> None:
            kind = code_name(row.get("elem_kind"))
            prog, target = row.get("program_seq"), row.get("target_proc_menu_seq")
            if kind in NEEDS_PROGRAM and not prog:
                e.add("items", i, "program_seq", f"표시구분 '{kind}'은(는) 프로그램이 필수입니다.")
            if kind not in NEEDS_PROGRAM and prog:
                e.add("items", i, "program_seq", f"표시구분 '{kind}'은(는) 프로그램이 없습니다.")
            if kind in NEEDS_TARGET and not target:
                e.add("items", i, "target_proc_menu_seq", f"표시구분 '{kind}'은(는) 연결 프로세스메뉴가 필수입니다.")
            if kind not in NEEDS_TARGET and target:
                e.add("items", i, "target_proc_menu_seq", f"표시구분 '{kind}'은(는) 연결 프로세스메뉴를 쓰지 않습니다.")
            if prog and s.get(SyProgram, prog) is None:
                e.add("items", i, "program_seq", "없는 프로그램입니다.")
            if target:
                if target == m.proc_menu_seq:
                    e.add("items", i, "target_proc_menu_seq", "자기 자신으로 연결할 수 없습니다.")
                elif s.get(SyProcMenu, target) is None:
                    e.add("items", i, "target_proc_menu_seq", "없는 프로세스 메뉴입니다.")

        def before_delete(it: SyProcMenuItem, i: int) -> None:  # 그 요소를 잇던 연결선도 지운다
            s.execute(delete(SyProcMenuLink).where(SyProcMenuLink.proc_menu_seq == m.proc_menu_seq,
                                                   (SyProcMenuLink.from_serl == it.serl) | (SyProcMenuLink.to_serl == it.serl)))

        save_rows(s, SyProcMenuItem, sheets.get("items", []), parent={"proc_menu_seq": m.proc_menu_seq},
                  fields=ITEM_COLS, block="items", validate=validate, before_delete=before_delete)
        return {"key": {"proc_menu_seq": m.proc_menu_seq}, "message": "저장했습니다."}

    # ---------- 삭제 ----------
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        m = s.get(SyProcMenu, int(key.get("proc_menu_seq") or 0))
        if m is None:
            raise NotFound("이미 지워진 프로세스 메뉴입니다.")
        if s.scalar(select(func.count()).select_from(SyGroupMenuAuth).where(SyGroupMenuAuth.proc_menu_seq == m.proc_menu_seq)):
            raise Conflict(f"{m.proc_menu_name}에는 그룹별 권한이 부여되어 있어 지울 수 없습니다. 권한을 먼저 거두십시오.")
        if s.scalar(select(func.count()).select_from(SyProcMenuItem).where(
                SyProcMenuItem.target_proc_menu_seq == m.proc_menu_seq, SyProcMenuItem.proc_menu_seq != m.proc_menu_seq)):
            raise Conflict(f"{m.proc_menu_name}을(를) 다른 프로세스 메뉴가 연결하고 있어 지울 수 없습니다.")
        s.execute(delete(SyProcMenuLink).where(SyProcMenuLink.proc_menu_seq == m.proc_menu_seq))
        s.execute(delete(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == m.proc_menu_seq))
        s.delete(m)
        return {"message": "삭제했습니다."}

    # ---------- 복사저장 ----------
    def action_copy_save(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        src = s.get(SyProcMenu, int((key or {}).get("proc_menu_seq") or 0))
        if src is None:
            raise Invalid("복사할 프로세스 메뉴를 먼저 조회하십시오.")
        pid = str(params.get("proc_menu_id") or "")
        if not _ID.match(pid):
            raise Invalid("프로세스메뉴ID는 영문·숫자·-·_ 20자까지입니다.")
        if s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id == pid)).first() is not None:
            raise Invalid(f"프로세스메뉴ID {pid}가 이미 있습니다.")
        new = SyProcMenu(proc_menu_id=pid, proc_menu_name=params["proc_menu_name"], main_menu=src.main_menu,
                         bundle=src.bundle, lang=src.lang, spacing=src.spacing, purpose=src.purpose,
                         overview=src.overview, sort_order=src.sort_order, use_yn=src.use_yn)
        s.add(new)
        s.flush()
        for it in s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == src.proc_menu_seq)):
            s.add(SyProcMenuItem(proc_menu_seq=new.proc_menu_seq, serl=it.serl, disp_name=it.disp_name,
                                 elem_kind=it.elem_kind, program_seq=it.program_seq,
                                 target_proc_menu_seq=it.target_proc_menu_seq, tooltip=it.tooltip, icon_name=it.icon_name,
                                 help_yn=it.help_yn, show_in_menu=it.show_in_menu, sort_order=it.sort_order,
                                 pos_x=it.pos_x, pos_y=it.pos_y))
        for lk in s.scalars(select(SyProcMenuLink).where(SyProcMenuLink.proc_menu_seq == src.proc_menu_seq)):
            s.add(SyProcMenuLink(proc_menu_seq=new.proc_menu_seq, link_serl=lk.link_serl, from_serl=lk.from_serl,
                                 to_serl=lk.to_serl, label=lk.label, is_dashed=lk.is_dashed))
        s.flush()
        return {"message": f"{pid}(으)로 복사해 저장했습니다. 그룹별 권한은 복사하지 않았습니다.",
                "open": {"program_id": "FrmWSYProcMenu", "key": {"proc_menu_seq": new.proc_menu_seq}}}
