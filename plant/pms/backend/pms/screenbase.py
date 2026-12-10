"""PMS 화면의 기반: `PmsScreen`(공용 `Screen` + 메뉴 권한·메뉴 위치·건수 배지)과 `PmsScreenApi`(주소 앞부분 `/api/v1/pms`).

## 화면 클래스

```python
@screen("03-01")
class MyTaskList(PmsScreen):
    module = "wk"                       # 주소의 모듈 약칭. 꼭 적는다(화면 ID에서 읽을 수 없다)
    menu_cd = "MYW01"                   # 01 8.1절 메뉴코드. 설계서의 @screen(menu_cd). 하나라도 권한이 있으면 통과
                                        # 좌측과 프로젝트 안 양쪽에서 열리면 ("PRJ06", "PIN09")처럼 튜플
    in_menu = True                      # 좌측 메뉴에 잎으로 보일 화면이면 True(팝업·상세 창은 기본값 False)
    menu_label = "내 작업"               # 잎 이름. 기본은 화면 이름(name)
    name = "내 작업"; kind = "조회"
    badges = [Badge("open", "오픈", {"status_cd": "@code:4003:오픈"}), ...]   # 건수 배지

    def query(self, ctx, cond, key):
        ...
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}, "badges": {"open": 3, "all": 10}}
```

## 건수 배지

- 정의: `Badge(id, label, cond)`. `cond`는 배지를 누르면 조회조건에 덮어 쓸 값이다. 값이 `"@code:대분류:이름"`이면
  정의를 내줄 때 그 코드값(예 `"4003002"`)으로 풀어서 내려보낸다. 화면 틀은 풀린 값을 그대로 쓰면 된다.
- 응답: `GET …/def`의 정의에 `badges: [{id, label, cond}]`와 `menu_cd`가 더해진다. `POST …/query`의 응답에는
  화면이 돌려준 `badges`(`{id: 건수}`)가 그대로 실린다. 배지를 누르면 그 `cond`가 덮인 조회조건으로 다시 `query`가 불린다.

## 권한

공용 라우터가 읽기 권한을 `PmsAuthProvider`(`pms.modules.sy.services`)에 묻는다: 그 화면의 `menu_cd` 중 하나라도
사용자의 권한그룹에 있고 메뉴 `use_yn`이 켜져 있으면 읽기·쓰기·엑셀 모두 참이다(01 7.1절).

- `open_to_all = True`인 화면(01-19 통합 검색 결과)은 `menu_cd` 없이 로그인한 모든 사람이 읽는다(쓰기는 `open_rw = True`인 화면만: 01-02). 메뉴 트리에는 넣지 않는다.
- 버튼 제한: `Action(..., action_cd="group:SYSADMIN")`처럼 `group:`으로 시작하는 값은 그 권한그룹(쉼표로 여럿)에 든 사람만 버튼을 보고 부를 수 있다
  (`PmsProvider`가 `def`와 `actions/{id}` 양쪽에서 검사한다). 다른 값의 `action_cd`는 지금처럼 제한하지 않는다.

## 프로젝트 접근과 동작 권한 (01 7.2·8.3절)

```python
def query(self, ctx, cond, key):
    acc = self.require_project(ctx, cond["pjt_seq"], "WK_ACTUAL")   # 못 보면 Forbidden, 동작이 안 되면 Forbidden. 판정 결과 {visible, roles, reason}
    rows = s.scalars(select(Task).where(Task.pjt_seq.in_(visible_projects(s, ctx.user.user_seq))))   # 목록은 한 줄 조건으로
```

## 엑셀 다운로드 검사 (01 7.4절)

`GET …/excel`은 PMS가 자기 것으로 다시 등록한다(공용 라우터의 주소를 대신한다). 조회 결과 행의 `pjt_seq`(시트 행에 그 칸이 있으면.
칸 이름은 클래스 속성 `excel_pjt_field`, 기본 `"pjt_seq"`, 프로젝트 칸이 아니면 `None`)로 `check_excel_download`를 부른다.
행에 그 칸이 없거나 비어 있으면 머리(`head`)의 값, 그것도 없으면 조회조건의 값으로 판정한다(프로젝트 화면·상세 창은 프로젝트가 머리나 조건에만 있다).
머리만 나가는 화면도 그 프로젝트의 한 행으로 센다. 허용되지 않은 프로젝트의 머리는 비운다.

| 결과 | 응답 |
|---|---|
| 허용 | 파일. 대외비 이상이면 모든 시트 첫 줄에 `[대외비] 사번 이름 일시`, 파일의 SHA-256·행 수가 `sy_download_log`에 채워진다 |
| 일부허용 | 허용된 프로젝트의 행만 담은 파일 |
| 사유필요 | `409 {code: "reason_required", message, row_count, excluded_rows, min_reason, secret_projects: [{pjt_seq, pjt_no, pjt_name, grade, allowed, rows}], excluded: […]}` |
| 거부 | `403 {code: "forbidden", message, …}` (대외비 이상 행이 있었으면 거부도 기록된다) |

사유는 엑셀 요청의 조회조건에 `_reason`으로 싣는다(`?_reason=…` 또는 `cond` JSON 안의 `_reason`). 화면은 409를 받으면 확인 창(5.0절)을 띄우고
사유를 넣어 다시 부른다. `excel_always_log = True`인 화면(01-17 감사 기록, 01-04 사용자 관리)은 등급과 상관없이 내려받을 때마다 기록한다.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from typing import Any, ClassVar

from fastapi import Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden
from plant_common.screen import REGISTRY, Screen, ScreenApi, ScreenAuth, ScreenContext
from plant_common.screen.router import _xlsx
from plant_common.web import Principal

_CODE_REF = re.compile(r"^@code:(\d{4}):(.+)$")


@dataclass
class Badge:
    id: str
    label: str
    cond: dict[str, Any] = field(default_factory=dict)


def resolve_cond(cond: dict[str, Any]) -> dict[str, Any]:
    """`"@code:대분류:이름"` 값을 코드값으로 푼다."""
    out = {}
    for k, v in cond.items():
        m = _CODE_REF.match(v) if isinstance(v, str) else None
        out[k] = code(m.group(1), m.group(2)) if m else v
    return out


class PmsScreen(Screen):
    menu_cd: ClassVar[str | tuple[str, ...]] = ""
    in_menu: ClassVar[bool] = False
    menu_label: ClassVar[str | None] = None
    badges: ClassVar[list[Badge]] = []
    # 메뉴 권한 없이 로그인한 모든 사람이 읽는 화면(01-19 통합 검색 결과). 쓰기 권한은 없다.
    open_to_all: ClassVar[bool] = False
    # open_to_all 화면이 로그인한 사람 자신의 데이터를 저장해야 하면 True(01-02 내 프로필). 화면이 "본인 것만"을 지킨다
    open_rw: ClassVar[bool] = False
    # 엑셀 다운로드 검사(01 7.4절): 등급과 상관없이 내려받을 때마다 기록한다(01-17 감사 기록, 01-04 사용자 관리)
    excel_always_log: ClassVar[bool] = False
    # 엑셀 검사가 행의 프로젝트를 읽는 칸 이름. 프로젝트에 속하지 않는 목록이거나 그 칸이 다른 뜻이면 None
    excel_pjt_field: ClassVar[str | None] = "pjt_seq"

    def __init__(self) -> None:
        if not self.menu_cds() and not self.open_to_all:
            raise ValueError(f"{type(self).__name__}: menu_cd(01 8.1절 메뉴코드)를 적어야 합니다.")
        if not self.module:
            raise ValueError(f"{type(self).__name__}: module(주소의 모듈 약칭)을 적어야 합니다.")

    def menu_cds(self) -> tuple[str, ...]:
        m = self.menu_cd
        return (m,) if isinstance(m, str) and m else tuple(m or ())

    def badge_defs(self) -> list[dict[str, Any]]:
        return [{"id": b.id, "label": b.label, "cond": resolve_cond(b.cond)} for b in self.badges]

    def require_project(self, ctx: ScreenContext, pjt_seq: int, action_cd: str | None = None) -> dict:
        """`require_project(ctx, pjt_seq, action_cd)`와 같다(아래)."""
        return require_project(ctx, pjt_seq, action_cd)


def require_project(ctx: ScreenContext, pjt_seq: int | None, action_cd: str | None = None) -> dict:
    """프로젝트 화면의 처리 첫 줄(구현 안내 2절). 못 보는 프로젝트면 `Forbidden`, `action_cd`(01 8.3절 동작 코드)가 있으면 그 동작을
    할 수 없을 때도 `Forbidden`. 판정 결과 `{visible, roles, reason}`를 돌려준다. 행 단위 조건(담당·지정 승인자)은 부른 쪽이 덧붙인다."""
    from .modules.sy.access import can, project_access

    if pjt_seq is None:
        raise Forbidden("프로젝트를 정해야 합니다.")
    acc = project_access(ctx.session, ctx.user.user_seq, int(pjt_seq))
    if not acc["visible"]:
        raise Forbidden(f"이 프로젝트를 볼 수 없습니다. {acc['reason']}")
    if action_cd and not can(ctx.session, ctx.user.user_seq, int(pjt_seq), action_cd):
        raise Forbidden(f"이 프로젝트에서 할 수 없는 일입니다({action_cd}).")
    return acc


class PmsProvider:
    """`PmsAuthProvider`에 PMS 화면 규칙 둘을 더한다(`services.py`를 고치지 않고 감싼다).

    - `open_to_all` 화면: 메뉴 권한이 없어도 로그인했으면 읽는다(쓰기는 화면이 `open_rw = True`일 때만, 엑셀·인쇄 있음).
    - `Action.action_cd`가 `group:G1,G2` 모양이면 그 권한그룹(사용 중)에 든 사람만 버튼을 보고 부를 수 있다.
    """

    def __init__(self, inner) -> None:
        self.inner = inner

    def screen_auth(self, s: Session, user: Principal, program_id: str) -> ScreenAuth:
        scr = REGISTRY.get(program_id)
        if scr is not None and getattr(scr, "open_to_all", False):
            return ScreenAuth(can_read=True, can_rw=bool(getattr(scr, "open_rw", False)), can_excel=True, can_print=True,
                              can_amount=True, source="전 직원")
        return self.inner.screen_auth(s, user, program_id)

    def action_allowed(self, s: Session, user: Principal, action_cd: str) -> bool:
        if action_cd and action_cd.startswith("group:"):
            from .modules.sy.services import groups_of

            wanted = {g.strip() for g in action_cd[6:].split(",") if g.strip()}
            return any(g.group_cd in wanted for g in groups_of(s, user.user_seq))
        return self.inner.action_allowed(s, user, action_cd)

    def __getattr__(self, name: str):
        return getattr(self.inner, name)


class PmsScreenApi(ScreenApi):
    """공용 `ScreenApi`에 PMS 규칙을 더한다: 주소 앞부분 `/api/v1/pms`, 정의 응답의 `badges`·`menu_cd`, 조회 응답의 `badges`."""

    PREFIX = "/api/v1/pms"

    def __init__(self, *, database, session_auth, provider=None, prefix: str | None = None):
        if provider is None:
            from .modules.sy.services import PmsAuthProvider

            provider = PmsAuthProvider()
        provider = PmsProvider(provider)
        super().__init__(database=database, session_auth=session_auth, provider=provider, prefix=prefix or self.PREFIX)

    def common_router(self, prefix: str | None = None):
        """코드 목록·코드도움: `/api/v1/pms/sy/codes/{대분류}`, `/api/v1/pms/sy/codehelp/{종류}`."""
        return super().common_router(prefix or f"{self.prefix}/sy")

    def filtered_def(self, s: Session, user: Principal, scr: Screen, auth: ScreenAuth) -> dict:
        d = super().filtered_def(s, user, scr, auth)
        cds = scr.menu_cds() if hasattr(scr, "menu_cds") else ()
        d["menu_cd"] = cds[0] if len(cds) == 1 else list(cds)
        d["badges"] = scr.badge_defs() if hasattr(scr, "badge_defs") else []
        return d

    def finish_query(self, scr: Screen, auth: ScreenAuth, result: dict) -> dict:
        out = super().finish_query(scr, auth, result)
        if "badges" in result or getattr(scr, "badges", None):
            out["badges"] = {k: int(v) for k, v in (result.get("badges") or {}).items()}
        return out

    # ---------- 엑셀 다운로드 (01 7.4절) ----------
    def _add_routes(self, r, scr: Screen, user_dep) -> None:
        super()._add_routes(r, scr, user_dep)
        path = f"{self.prefix}/{scr.url_module}/{scr.program_id}/excel"
        r.routes[:] = [x for x in r.routes if getattr(x, "path", None) != path]  # 공용의 엑셀 주소를 PMS 것으로 바꾼다

        def get_excel(request: Request, user: Principal = Depends(user_dep)):
            blocked: dict = {}

            def fn(ctx: ScreenContext):
                if not ctx.auth.can_excel:
                    raise Forbidden("엑셀 권한이 없습니다.")
                raw = dict(request.query_params)
                if "cond" in raw:
                    raw = json.loads(raw["cond"])
                reason = raw.pop("_reason", None)
                cond = self.parse_cond(scr, raw)
                res = self.finish_query(scr, ctx.auth, scr.excel_rows(ctx, cond))
                return self._excel_file(ctx, scr, res, reason, blocked, cond)

            data = self._run(user, scr, fn, event="엑셀")  # 기록(거부 포함)을 먼저 커밋한 뒤에 오류를 낸다
            if blocked:
                exc = Conflict if blocked["status"] == 409 else Forbidden
                raise exc(blocked["message"], code=blocked["code"], **blocked["extra"])
            return StreamingResponse(
                io.BytesIO(data), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f'attachment; filename="{scr.program_id}.xlsx"'})

        r.add_api_route(path[len(self.prefix):], get_excel, methods=["GET"], tags=[scr.url_module], summary=f"{scr.name} 엑셀")

    def _excel_file(self, ctx: ScreenContext, scr: Screen, res: dict, reason: str | None, blocked: dict,
                    cond: dict | None = None) -> bytes:
        from .modules.sy.access import check_excel_download, finish_excel_download

        key = getattr(scr, "excel_pjt_field", "pjt_seq")
        rows_by_sheet: dict[str, list[dict]] = {sid: list(b.get("rows") or []) for sid, b in (res.get("sheets") or {}).items()}
        # 프로젝트 화면·상세 창은 시트 행에 프로젝트 칸이 없는 것이 많다(머리나 조회조건에만 있다). 그런 행을 "프로젝트 없는 행"으로
        # 보면 대외비 프로젝트도 사유·기록 없이 나간다. 행에 값이 없으면 머리 → 조회조건의 프로젝트로 판정한다.
        base = _excel_base_pjt(key, res, cond)

        def pjt_of(r: dict):
            v = r.get(key)
            return v if v is not None else base

        pjts: list[int | None] = []
        if key:
            for rows in rows_by_sheet.values():
                pjts += [pjt_of(r) for r in rows]
            if base is not None and base not in pjts:
                pjts.append(base)  # 머리만 나가는 화면도 그 프로젝트의 한 행으로 센다
        count = sum(len(v) for v in rows_by_sheet.values())
        menus = scr.menu_cds() if hasattr(scr, "menu_cds") else ()
        chk = check_excel_download(ctx.session, ctx.user.user_seq, menus[0] if menus else "", pjts, reason, row_count=count,
                                   always_log=bool(getattr(scr, "excel_always_log", False)))
        result = chk["result"]
        if result in ("사유필요", "거부"):
            extra = {"row_count": count, "excluded_rows": chk["excluded_rows"], "min_reason": chk["min_reason"],
                     "secret_projects": chk["secret_projects"], "excluded": chk["excluded_detail"], "result": result}
            blocked.update(status=409 if result == "사유필요" else 403, message=chk["message"],
                           code="reason_required" if result == "사유필요" else "forbidden", extra=extra)
            return b""
        if result == "일부허용" and key:
            ok = set(chk["allowed_pjt_seqs"])
            res = {**res, "sheets": {sid: {**b, "rows": [r for r in b.get("rows", []) if pjt_of(r) is None or pjt_of(r) in ok]}
                                     for sid, b in (res.get("sheets") or {}).items()}}
            if base is not None and base not in ok:
                res["head"] = {}  # 머리도 허용되지 않은 프로젝트의 것이다
        data = _xlsx(scr, res)
        if chk["header_line"]:
            data = _put_header_line(data, chk["header_line"])
        out_rows = sum(len(b.get("rows") or []) for b in (res.get("sheets") or {}).values())
        finish_excel_download(ctx.session, chk["dl_seq"], hashlib.sha256(data).hexdigest(), out_rows)
        return data


def _excel_base_pjt(key: str | None, res: dict, cond: dict | None) -> int | None:
    """시트 행에 프로젝트 칸이 없을 때 쓸 프로젝트: 머리의 값, 없으면 조회조건의 값."""
    if not key:
        return None
    head = res.get("head") if isinstance(res.get("head"), dict) else {}
    for v in (head.get(key), (cond or {}).get(key)):
        if v in (None, ""):
            continue
        try:
            return int(v)
        except (TypeError, ValueError):
            continue
    return None


def _put_header_line(data: bytes, line: str) -> bytes:
    """모든 시트의 맨 위에 한 줄을 끼운다(7.4절: 첫 줄 = 등급·내려받은 사람·일시)."""
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data))
    for ws in wb.worksheets:
        ws.insert_rows(1)
        ws.cell(row=1, column=1, value=line)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
