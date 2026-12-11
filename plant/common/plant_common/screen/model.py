"""화면 정의 모델 (화면 정의 규격 1절). JSON으로 바꾸면 규격의 모양 그대로다.

필드 하나를 짧게 쓰는 도우미:

```python
F("cust_name", "거래처명", required=True)
F("trade_status", "거래상태", "code", major="1104", required=True)
F("charge_dept_seq", "담당부서", "help", help="dept")
F("amt", "금액", "amount", amount=True)
```
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field as PField, model_serializer

FieldType = Literal[
    "text", "textarea", "int", "qty", "price", "amount", "rate", "date", "yyyymm", "datetime",
    "check", "code", "help", "select", "password", "multi",
]
ScreenKind = Literal["입력", "조회", "처리", "설정", "custom"]


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Option(_M):
    value: Any
    label: str


class Field(_M):
    name: str
    label: str
    type: FieldType = "text"
    required: bool = False
    readonly: bool = False
    key_edit: bool = False
    width: int | None = None
    major: str | None = None
    help: str | None = None
    help_map: dict[str, str] | None = None
    help_ctx: list[str] | None = None
    # 코드도움에 늘 같이 넘길 고정 인자(규격 2.6절). 예: {"wh_type": "현장창고"}. `help_ctx`의 칸 값이 같은 이름이면 그 값이 우선
    help_params: dict[str, Any] | None = None
    amount: bool = False
    default: Any = None
    options: list[Option] | None = None
    hidden: bool = False
    # 조회조건 전용: 이 탭이 열려 있을 때만 보이는 조회조건(규격 2.5절). 값은 탭 id
    tab: str | None = None
    # 시트 열 전용(규격 2.6절): 그 행의 이 칸 값이 셀의 종류(check·int·text·select·multi). 값은 문자열로 오간다
    type_from: str | None = None
    # type_from이 select·multi일 때 선택지 [{value, label}]가 든 그 행의 칸
    options_from: str | None = None


def F(name: str, label: str, type: FieldType = "text", **kw: Any) -> Field:
    if "options" in kw and kw["options"] is not None:
        kw["options"] = [o if isinstance(o, Option) else Option(**o) for o in kw["options"]]
    return Field(name=name, label=label, type=type, **kw)


class Action(_M):
    id: str
    label: str
    need: Literal["read", "rw"] = "rw"
    scope: Literal["doc", "rows", "none"] = "doc"
    ask: str | None = None
    params: list[Field] | None = None
    # 서버만 쓰는 값(정의 JSON에 나가지 않는다): 이 버튼에 필요한 Action권한 코드(ERP 01 3.7절)
    action_cd: str | None = PField(default=None, exclude=True)
    # 이 버튼을 누를 때 화면 틀이 요청 본문에 같이 싣는 화면의 값(규격 2.6절): 조회조건·머리 전체·시트의 바뀐 행.
    # 라우터가 저장 때와 같은 값 변환을 해 `ctx.cond`·`ctx.head`·`ctx.sheets`에 넣는다. 비었으면 정의 JSON에 나가지 않는다
    send: list[Literal["cond", "head", "sheets"]] = []

    @model_serializer(mode="wrap")
    def _drop_empty_send(self, handler):
        out = handler(self)
        if isinstance(out, dict) and not out.get("send"):
            out.pop("send", None)  # 기존 버튼의 정의 JSON을 한 글자도 바꾸지 않는다
        return out


class Jump(_M):
    id: str
    label: str
    target: str
    # 고른 행을 가져오는 시트 id. 머리에서 넘기면 "head"
    from_: str = PField(alias="from", serialization_alias="from")

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Head(_M):
    key: list[str]
    fields: list[Field]


class Tab(_M):
    id: str
    label: str
    blocks: list[str]
    # 이 탭이 열려 있을 때 왼쪽 칸에 놓을 시트(규격 2.5절). 없으면 화면의 layout을 따른다
    left: list[str] | None = None
    # 이 탭 안에 놓을 머리 항목 이름(규격 2.6절). 값은 여전히 머리의 값이다
    head_fields: list[str] | None = None


class Sheet(_M):
    id: str
    label: str
    key: list[str]
    columns: list[Field]
    editable: bool = True
    row_add: bool = True
    row_delete: bool = True
    total_row: bool = False
    # 왼쪽 목록: 행을 고르면 그 행의 키로 query를 다시 부른다(요청에 from=이 시트 id). 규격 2.5절
    select_query: bool = False
    # 행을 두 번 누르면 그 행 하나로 이 Jump를 실행한다(규격 2절)
    dblclick_jump: str | None = None


class Layout(_M):
    """왼쪽 목록과 오른쪽 상세(규격 2.5절)."""

    left: list[str]
    left_width: int | None = None


class ChangeLog(_M):
    """변경내역 버튼(규격 2.5절 공통 부품)."""

    tables: list[str]
    key: str
    # 서버만 쓰는 값: "exact"면 row_key가 키와 같거나 `키,`로 시작하는 기록, "prefix"면 키로 시작하는 기록
    # (예: 대분류 1101의 소분류 1101001…). 정의 JSON에 나가지 않는다
    match: Literal["exact", "prefix"] = PField(default="exact", exclude=True)


class Appr(_M):
    """결재상신·결재상태 버튼(규격 2.5절 공통 부품)."""

    doc_kind_cd: str
    key: str


class RowAttach(_M):
    """행 첨부(규격 2.5절): 시트의 한 행이 가리키는 문서(예: 수입검사의 Lot)가 가진 첨부 묶음을 그 행에서 올리고 본다.

    머리의 `attach_group_seq`를 쓰는 첨부파일관리 탭(`attach`)과 달리 문서가 행마다 다르다. 화면 틀은 시트에서 **고른 행**의
    `key` 칸 값을 `row_key`로 첨부 API에 보내고, 묶음 키는 그 행의 `attach_group_seq` 칸에서 읽는다(시트에 숨김 칸으로 둔다).
    """

    sheet: str  # 행을 고르는 시트 id
    key: str  # 그 시트에서 문서(행 첨부 대상)의 키를 가진 칸
    label: str = "행 첨부"  # 탭 이름
    # 서버만 쓰는 값: 묶음을 가진 테이블과 그 키 칸. 첨부 API가 `row_key`로 이 테이블의 행을 찾는다. 정의 JSON에 나가지 않는다
    table: str = PField(default="", exclude=True)
    key_col: str = PField(default="", exclude=True)


class ScreenDef(_M):
    program_id: str
    name: str
    kind: ScreenKind
    component: str | None = None
    buttons: list[str]
    actions: list[Action] = []
    jumps: list[Jump] = []
    cond: list[Field] = []
    cond_more: list[Field] = []
    head: Head | None = None
    tabs: list[Tab] = []
    sheets: list[Sheet] = []
    attach: bool = False
    row_attach: RowAttach | None = None
    layout: Layout | None = None
    change_log: ChangeLog | None = None
    appr: Appr | None = None

    def to_json(self) -> dict:
        out = self.model_dump(by_alias=True, exclude_none=True)
        out.setdefault("component", None)  # 규격 1절: 없으면 null
        out.setdefault("head", None)
        return out


DEFAULT_BUTTONS: dict[str, list[str]] = {
    "입력": ["new", "query", "save", "delete_row", "delete"],
    "조회": ["query"],
    "처리": ["query"],
    "설정": ["query", "save"],
    "custom": [],
}

RW_BUTTONS = {"new", "save", "delete_row", "delete"}
