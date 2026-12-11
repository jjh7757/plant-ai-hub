"""화면 클래스와 등록.

화면 하나 = `modules/{약칭}/screens/{프로그램ID}.py` 한 파일 = `Screen`을 상속한 클래스 하나.

```python
@screen("FrmWDAWh")
class WhScreen(Screen):
    name = "창고등록"
    kind = "입력"
    cond = [F("biz_unit_seq", "사업단위", "help", help="biz_unit")]
    sheets = [Sheet(id="sheet1", label="창고", key=["wh_seq"], columns=[...])]

    def query(self, ctx, cond, key): ...
    def save(self, ctx, head, sheets): ...
    def action_resend(self, ctx, key, rows, params): ...   # actions[].id = "resend"
    def jump_to_po(self, ctx, rows): ...                   # jumps[].id = "to_po"
```

`@screen`이 프로그램ID로 등록하고, `autodiscover("erp.modules")`가 폴더를 훑어 모든 화면 파일을 불러온다.
그래서 화면을 더할 때 등록 목록 파일을 고치지 않는다.
"""

from __future__ import annotations

import importlib
import pkgutil
import re
from dataclasses import dataclass
from typing import Any, ClassVar

from sqlalchemy.orm import Session

from ..errors import Errors, Forbidden
from ..web.principal import Principal
from .auth import ScreenAuth
from .model import DEFAULT_BUTTONS, Action, Appr, ChangeLog, Field, Head, Jump, Layout, RowAttach, ScreenDef, Sheet, Tab

REGISTRY: dict[str, "Screen"] = {}
_MODULE_RE = re.compile(r"^FrmW([A-Z]{2})")


@dataclass
class ScreenContext:
    session: Session
    user: Principal
    auth: ScreenAuth
    screen: "Screen"
    program_seq: int | None = None
    # 조회 요청의 `from`: 왼쪽 목록(select_query 시트)에서 행을 골라 부른 조회면 그 시트 id(규격 2.5절)
    query_from: str | None = None
    # 처리 버튼(`Action.send`)이 같이 보낸 화면의 값(규격 2.6절). 저장 때와 같은 값 변환을 거친 값이고 필수 검사는 하지 않는다.
    # `send`에 없거나 요청에 오지 않은 것은 None. sheets는 저장 요청과 같은 모양({시트id: [바뀐 행(_state 포함)]})
    cond: dict | None = None
    head: dict | None = None
    sheets: dict[str, list[dict]] | None = None

    def require_rw(self) -> None:
        if not self.auth.can_rw:
            raise Forbidden("이 화면의 읽고쓰기 권한이 없습니다.")

    def errors(self) -> Errors:
        return Errors()


class Screen:
    program_id: ClassVar[str] = ""
    module: ClassVar[str] = ""  # 주소의 모듈 약칭. 비우면 프로그램ID에서 읽는다(FrmWDA… → da)
    name: ClassVar[str] = ""
    kind: ClassVar[str] = "입력"
    component: ClassVar[str | None] = None
    buttons: ClassVar[list[str] | None] = None
    actions: ClassVar[list[Action]] = []
    jumps: ClassVar[list[Jump]] = []
    cond: ClassVar[list[Field]] = []
    cond_more: ClassVar[list[Field]] = []
    head: ClassVar[Head | None] = None
    tabs: ClassVar[list[Tab]] = []
    sheets: ClassVar[list[Sheet]] = []
    attach: ClassVar[bool] = False
    row_attach: ClassVar[RowAttach | None] = None  # 시트 행마다 첨부 묶음이 있는 화면(`model.RowAttach`)
    layout: ClassVar[Layout | None] = None
    change_log: ClassVar[ChangeLog | None] = None
    appr: ClassVar[Appr | None] = None
    # 서버만 쓰는 값: 메뉴 항목의 표시명 끝 괄호 안 낱말(예 "사용자정의코드등록(전사)"의 "전사")을 이 조회조건의
    # 고정 값으로 메뉴 노드에 싣는다(규격 2.6절 메뉴의 고정 조건). "(전체)"는 고정 조건 없음
    menu_variant_cond: ClassVar[str | None] = None
    # 서버만 쓰는 값: 첨부 묶음을 가진 머리 테이블과 그 키 칸. attach=True면 반드시 준다.
    # 첨부 API가 "이 묶음이 이 화면의 문서 것인가", 문서 등급·확정·결재 상태를 이 테이블에서 확인한다.
    attach_source: ClassVar[tuple[str, str] | None] = None

    # ---- 정의 ----
    def definition(self) -> ScreenDef:
        buttons = list(self.buttons) if self.buttons is not None else list(DEFAULT_BUTTONS[self.kind])
        return ScreenDef(
            program_id=self.program_id,
            name=self.name,
            kind=self.kind,  # type: ignore[arg-type]
            component=self.component,
            buttons=buttons,
            actions=list(self.actions),
            jumps=list(self.jumps),
            cond=list(self.cond),
            cond_more=list(self.cond_more),
            head=self.head,
            tabs=list(self.tabs),
            sheets=list(self.sheets),
            attach=self.attach,
            row_attach=self.row_attach,
            layout=self.layout,
            change_log=self.change_log,
            appr=self.appr,
        )

    @property
    def url_module(self) -> str:
        if self.module:
            return self.module
        m = _MODULE_RE.match(self.program_id)
        if not m:
            raise ValueError(f"{self.program_id}: 모듈 약칭을 알 수 없습니다. 클래스에 module을 적으십시오.")
        return m.group(1).lower()

    def sheet(self, sheet_id: str) -> Sheet:
        for s in self.sheets:
            if s.id == sheet_id:
                return s
        raise KeyError(sheet_id)

    def all_fields(self) -> list[Field]:
        out = list(self.cond) + list(self.cond_more)
        if self.head:
            out += self.head.fields
        for s in self.sheets:
            out += s.columns
        return out

    # ---- 처리 (화면이 덮어쓴다) ----
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        raise Forbidden("이 화면은 조회를 지원하지 않습니다.")

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict[str, list[dict]]) -> dict:
        raise Forbidden("이 화면은 저장을 지원하지 않습니다.")

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        raise Forbidden("이 화면은 삭제를 지원하지 않습니다.")

    def excel_rows(self, ctx: ScreenContext, cond: dict) -> dict:
        """엑셀로 내보낼 결과. 기본은 조회와 같다."""
        return self.query(ctx, cond, None)

    def action(self, action_id: str):
        return getattr(self, f"action_{action_id}", None)

    def jump(self, jump_id: str):
        return getattr(self, f"jump_{jump_id}", None)


def screen(program_id: str):
    """화면 클래스 장식자: 프로그램ID로 등록한다. 같은 ID를 두 번 등록하면 오류."""

    def deco(cls: type[Screen]) -> type[Screen]:
        cls.program_id = program_id
        _check_definition(cls)
        if program_id in REGISTRY and type(REGISTRY[program_id]) is not cls:
            existing = type(REGISTRY[program_id])
            if existing.__module__ != cls.__module__ or existing.__qualname__ != cls.__qualname__:
                raise ValueError(f"화면 {program_id}가 이미 등록되어 있습니다({existing.__module__}).")
        REGISTRY[program_id] = cls()
        return cls

    return deco


def _check_definition(cls: type[Screen]) -> None:
    """정의의 서로 가리키는 이름이 맞는지 등록할 때 확인한다(틀리면 서버가 뜨지 않는다)."""
    pid = cls.program_id
    sheet_ids = {s.id for s in cls.sheets}
    jump_ids = {j.id for j in cls.jumps}
    for sid in (cls.layout.left if cls.layout else []):
        if sid not in sheet_ids:
            raise ValueError(f"{pid}: layout.left의 시트 '{sid}'가 없습니다.")
    for t in cls.tabs:
        for sid in list(t.blocks) + list(t.left or []):
            if sid not in sheet_ids:
                raise ValueError(f"{pid}: 탭 '{t.id}'의 시트 '{sid}'가 없습니다.")
    head_names = {f.name for f in cls.head.fields} if cls.head else set()
    for t in cls.tabs:
        for name in t.head_fields or []:
            if name not in head_names:
                raise ValueError(f"{pid}: 탭 '{t.id}'의 head_fields '{name}'가 머리에 없습니다.")
    cond_names = {f.name for f in list(cls.cond) + list(cls.cond_more)}
    for f in _fields_of(cls):
        d = f.default
        if isinstance(d, str) and d.startswith("@cond.") and d[6:] not in cond_names:
            raise ValueError(f"{pid}: '{f.name}'의 기본값 {d}의 조회조건이 없습니다.")
        if isinstance(d, str) and d.startswith("@head.") and d[6:] not in head_names:
            raise ValueError(f"{pid}: '{f.name}'의 기본값 {d}의 머리 항목이 없습니다.")
    for sh in cls.sheets:
        for c in sh.columns:
            for ref in (c.type_from, c.options_from):
                if ref and ref not in {x.name for x in sh.columns}:
                    raise ValueError(f"{pid}: 시트 '{sh.id}' 열 '{c.name}'이 가리키는 '{ref}' 열이 없습니다.")
    for sh in cls.sheets:
        if sh.dblclick_jump and sh.dblclick_jump not in jump_ids:
            raise ValueError(f"{pid}: 시트 '{sh.id}'의 dblclick_jump '{sh.dblclick_jump}'가 jumps에 없습니다.")
    if cls.row_attach is not None:
        ra = cls.row_attach
        if ra.sheet not in sheet_ids:
            raise ValueError(f"{pid}: row_attach의 시트 '{ra.sheet}'가 없습니다.")
        cols = {c.name for sh in cls.sheets if sh.id == ra.sheet for c in sh.columns}
        for need in (ra.key, "attach_group_seq"):
            if need not in cols:
                raise ValueError(f"{pid}: row_attach 시트 '{ra.sheet}'에 '{need}' 칸이 있어야 합니다.")
        if not ra.table or not ra.key_col:
            raise ValueError(f"{pid}: row_attach에는 table·key_col(묶음을 가진 테이블과 키 칸)을 적어야 합니다.")
    if cls.attach:
        if cls.attach_source is None:
            raise ValueError(f"{pid}: attach=True면 attach_source=(머리 테이블, 키 칸)을 적어야 합니다.")
        if cls.head is None or not any(f.name == "attach_group_seq" for f in cls.head.fields):
            raise ValueError(f"{pid}: attach=True면 머리에 attach_group_seq 항목이 있어야 합니다.")


def _fields_of(cls: type[Screen]) -> list[Field]:
    out = list(cls.cond) + list(cls.cond_more)
    if cls.head:
        out += cls.head.fields
    for s in cls.sheets:
        out += s.columns
    return out


def password_fields(fields: list[Field]) -> set[str]:
    return {f.name for f in fields if f.type == "password"}


def get_screen(program_id: str) -> Screen | None:
    return REGISTRY.get(program_id)


DISCOVER_SUBPACKAGES = ("screens", "codehelps", "jobs", "interfaces", "approvals")


def autodiscover(root_package: str, subpackages: tuple[str, ...] = DISCOVER_SUBPACKAGES) -> list[str]:
    """`{root}.{모듈}.{screens|codehelps|jobs|interfaces|approvals}.*`를 모두 불러온다.

    불러오는 것만으로 `@screen`, `@codehelp`, `@job`, `@if_endpoint`, `@appr_*` 등록이 된다.
    """
    loaded: list[str] = []
    root = importlib.import_module(root_package)
    for mod in pkgutil.iter_modules(root.__path__):
        if not mod.ispkg:
            continue
        for sub in subpackages:
            name = f"{root_package}.{mod.name}.{sub}"
            try:
                pkg = importlib.import_module(name)
            except ModuleNotFoundError as e:
                if e.name == name:
                    continue
                raise
            loaded.append(name)
            if hasattr(pkg, "__path__"):
                for leaf in sorted(pkgutil.iter_modules(pkg.__path__), key=lambda m: m.name):
                    importlib.import_module(f"{name}.{leaf.name}")
                    loaded.append(f"{name}.{leaf.name}")
    return loaded


def jsonable_def(scr: Screen) -> dict[str, Any]:
    return scr.definition().to_json()
