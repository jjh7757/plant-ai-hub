"""화면 API 라우터 (화면 정의 규격 2절).

등록된 화면마다 다음 주소를 만든다(앞부분 `/api/v1/{모듈 약칭}/{프로그램ID}`).

| 주소 | 하는 일 |
|---|---|
| `GET …/def` | 권한으로 거른 정의 + `auth` |
| `POST …/query` | 조회조건 변환 → `screen.query()` → 코드 이름 채우기, 금액 가리기 |
| `POST …/save` | 값 변환·필수 검사(422) → `screen.save()` → 커밋 |
| `POST …/delete` | `screen.delete()` |
| `POST …/actions/{id}` | 버튼의 `need`·Action권한 검사 → `screen.action_{id}()` |
| `POST …/jump/{id}` | 대상 화면 읽기 권한 검사 → `screen.jump_{id}()` |
| `GET …/excel` | 엑셀 권한 → xlsx |

모든 처리는 요청 하나에 트랜잭션 하나다. 화면 코드는 커밋하지 않는다.
"""

from __future__ import annotations

import io
import json
from typing import Any

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from .. import codes as codesmod
from .. import context as ctxmod
from ..errors import Errors, Forbidden, Invalid, NotFound
from ..web.principal import Principal
from ..web.session_auth import SessionAuth
from .auth import AuthProvider, ScreenAuth
from .base import REGISTRY, Screen, ScreenContext
from .codehelp import HelpRequest, search
from .model import RW_BUTTONS, Field
from .save import STATE_ADD, STATE_DELETE, amount_names, required_errors, strip_amount
from .values import ValueError_, parse_value, to_json_value


class ScreenApi:
    def __init__(self, *, database, session_auth: SessionAuth, provider: AuthProvider, prefix: str = "/api/v1"):
        self.database = database
        self.session_auth = session_auth
        self.provider = provider
        self.prefix = prefix

    # ---------- 공통 ----------
    def _auth(self, s: Session, user: Principal, scr: Screen) -> ScreenAuth:
        a = self.provider.screen_auth(s, user, scr.program_id)
        if not a.can_read:
            raise Forbidden(f"'{scr.name}' 화면의 권한이 없습니다.")
        return a

    def _run(self, user: Principal, scr: Screen, fn, *, event: str | None = None):
        with self.database.session() as s:
            prog_seq = self.provider.program_seq(s, scr.program_id) if hasattr(self.provider, "program_seq") else None
            with ctxmod.use(program_id=scr.program_id, program_seq=prog_seq, user_seq=user.user_seq,
                            company_seq=user.company_seq, actor_kind="user",
                            actor_label=user.user_name or user.user_id):
                auth = self._auth(s, user, scr)
                ctx = ScreenContext(session=s, user=user, auth=auth, screen=scr, program_seq=prog_seq)
                result = fn(ctx)
                if event and hasattr(self.provider, "on_screen_event"):
                    self.provider.on_screen_event(s, user, scr.program_id, event, _row_count(result))
                return result

    # ---------- 값 변환 ----------
    @staticmethod
    def _parse_block(fields: list[Field], data: dict | None, block: str, row: int | None, errs: Errors) -> dict:
        if data is not None and not isinstance(data, dict):
            raise Invalid(f"'{block}'의 값은 JSON 객체여야 합니다.")
        out = dict(data or {})
        for f in fields:
            if f.name not in out:
                continue
            try:
                out[f.name] = parse_value(f, out[f.name])
            except ValueError_ as e:
                errs.add(block, row, f.name, f"{f.label}: {e}")
        return out

    def parse_cond(self, scr: Screen, cond: dict | None) -> dict:
        errs = Errors()
        out = self._parse_block(list(scr.cond) + list(scr.cond_more), cond, "cond", None, errs)
        for f in list(scr.cond) + list(scr.cond_more):
            if f.required and _blank(out.get(f.name)):
                errs.add("cond", None, f.name, f"{f.label}은(는) 필수 조회조건입니다.")
        errs.raise_if_any()
        return out

    def parse_save(self, scr: Screen, head: dict | None, sheets: dict | None,
                   auth: ScreenAuth | None = None) -> tuple[dict | None, dict]:
        """`auth.can_amount`가 없으면 요청의 `amount=True` 칸을 버린다(`strip_amount`): 값 변환·필수 검사보다 먼저."""
        errs = Errors()
        if head is not None and not isinstance(head, dict):
            raise Invalid("'head'는 JSON 객체여야 합니다.")
        if sheets is not None and not isinstance(sheets, dict):
            raise Invalid("'sheets'는 JSON 객체여야 합니다.")
        for sid, rows in (sheets or {}).items():
            if rows is not None and (not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows)):
                raise Invalid(f"시트 '{sid}'의 값은 행(JSON 객체)의 목록이어야 합니다.")
        noamt = auth is not None and not auth.can_amount
        if noamt:
            head, sheets = strip_amount(scr, head, sheets)

        def checked(fields: list[Field]) -> list[Field]:
            # 금액 권한이 없으면 금액 칸은 비어 오는 것이 정상이다(새 행의 필수 금액은 strip_amount가 이미 403으로 막았다)
            return [f for f in fields if not (noamt and f.amount)]

        h = None
        if scr.head is not None and head is not None:
            h = self._parse_block(scr.head.fields, head, "head", None, errs)
            if h.get("_state") != STATE_DELETE:
                required_errors(checked(scr.head.fields), h, "head", None, errs)
        out_sheets: dict[str, list[dict]] = {}
        for sid, rows in (sheets or {}).items():
            try:
                sh = scr.sheet(sid)
            except KeyError:
                raise Invalid(f"이 화면에 시트 '{sid}'가 없습니다.") from None
            parsed = []
            for i, r in enumerate(rows or []):
                st = r.get("_state")
                if st == STATE_ADD and not sh.row_add:
                    errs.add(sid, i, None, f"'{sh.label}' 시트는 행을 추가할 수 없습니다.")
                if st == STATE_DELETE and not sh.row_delete:
                    errs.add(sid, i, None, f"'{sh.label}' 시트는 행을 지울 수 없습니다.")
                if st in ("A", "U", "D") and not sh.editable:
                    errs.add(sid, i, None, f"'{sh.label}' 시트는 고칠 수 없습니다.")
                pr = self._parse_block(sh.columns, r, sid, i, errs)
                if pr.get("_state") in ("A", "U"):
                    required_errors(checked(sh.columns), pr, sid, i, errs)
                parsed.append(pr)
            out_sheets[sid] = parsed
        errs.raise_if_any("입력값을 확인하십시오.")
        return h, out_sheets

    def parse_sent(self, scr: Screen, send: list[str], body: dict,
                   auth: ScreenAuth | None = None) -> tuple[dict | None, dict | None, dict | None]:
        """처리 버튼이 같이 보낸 화면의 값(`Action.send`, 규격 2.6절). 저장 때와 같은 값 변환만 하고 필수 검사는 하지 않는다.
        `send`에 없는 것과 요청에 오지 않은 것은 None. 값이 틀리면 저장 때와 같은 422."""
        errs = Errors()
        cond = head = sheets = None
        if auth is not None and not auth.can_amount:
            body = {**body}
            if isinstance(body.get("head"), dict) or isinstance(body.get("sheets"), dict):
                body["head"], body["sheets"] = strip_amount(scr, body.get("head"), body.get("sheets"))
        for name, want in (("cond", dict), ("head", dict), ("sheets", dict)):
            if name in send and body.get(name) is not None and not isinstance(body[name], want):
                raise Invalid(f"'{name}'은(는) JSON 객체여야 합니다.")
        if "cond" in send and isinstance(body.get("cond"), dict):
            cond = self._parse_block(list(scr.cond) + list(scr.cond_more), body["cond"], "cond", None, errs)
        if "head" in send and isinstance(body.get("head"), dict):
            head = self._parse_block(scr.head.fields if scr.head else [], body["head"], "head", None, errs)
        if "sheets" in send and isinstance(body.get("sheets"), dict):
            sheets = {}
            for sid, rows in body["sheets"].items():
                try:
                    sh = scr.sheet(sid)
                except KeyError:
                    raise Invalid(f"이 화면에 시트 '{sid}'가 없습니다.") from None
                if rows is not None and (not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows)):
                    raise Invalid(f"시트 '{sid}'의 값은 행(JSON 객체)의 목록이어야 합니다.")
                sheets[sid] = [self._parse_block(sh.columns, r, sid, i, errs) for i, r in enumerate(rows or [])]
        errs.raise_if_any("입력값을 확인하십시오.")
        return cond, head, sheets

    def finish_patch(self, scr: Screen, auth: ScreenAuth, patch: dict) -> dict:
        """처리 응답의 `patch`(규격 2.6절): 조회 응답과 같은 꾸밈(코드 이름). password 칸은 `_strip_password`가 뺀다.
        금액 권한이 없으면 금액 칸은 null 대신 **뺀다**. patch는 화면의 값을 덮어쓰므로 null을 보내면 화면이 가진 값을 지우게 된다."""
        mask = not auth.can_amount

        def deco(row: dict, fields: list[Field]) -> dict:
            out = _decorate(row, fields, False)
            if mask:
                for f in fields:
                    if f.amount:
                        out.pop(f.name, None)
            return out

        out: dict[str, Any] = {}
        if patch.get("head") is not None:
            out["head"] = deco(patch["head"], scr.head.fields if scr.head else [])
        if patch.get("sheets") is not None:
            out["sheets"] = {sid: [deco(r, _sheet_cols(scr, sid)) for r in rows or []] for sid, rows in patch["sheets"].items()}
        return out

    # ---------- 응답 다듬기 ----------
    def finish_query(self, scr: Screen, auth: ScreenAuth, result: dict) -> dict:
        head = result.get("head")
        sheets = result.get("sheets") or {}
        mask = not auth.can_amount
        if head is not None and scr.head is not None:
            head = _decorate(head, scr.head.fields, mask)
        out_sheets = {}
        for sid, block in sheets.items():
            cols = scr.sheet(sid).columns if any(s.id == sid for s in scr.sheets) else []
            entry: dict[str, Any] = {}
            if block.get("columns") is not None:
                # 이 응답에 한해 정의의 열을 대신한다(규격 2.5절: 고른 행에 따라 열이 달라지는 시트)
                cols = [c if isinstance(c, Field) else Field(**c) for c in block["columns"]]
                entry["columns"] = [c.model_dump(exclude_none=True) for c in cols]
            entry["rows"] = [_decorate(r, cols, mask) for r in block.get("rows", [])]
            if block.get("total") is not None:
                entry["total"] = _decorate(block["total"], cols, mask)
            out_sheets[sid] = entry
        return to_json_value({"head": head, "sheets": out_sheets})

    def filtered_def(self, s: Session, user: Principal, scr: Screen, auth: ScreenAuth) -> dict:
        d = scr.definition()
        if not auth.can_rw:
            d.buttons = [b for b in d.buttons if b not in RW_BUTTONS]
        acts = []
        for a in d.actions:
            if a.need == "rw" and not auth.can_rw:
                continue
            if a.action_cd and not self.provider.action_allowed(s, user, a.action_cd):
                continue
            acts.append(a)
        d.actions = acts
        jumps = []
        for j in d.jumps:
            target = REGISTRY.get(j.target)
            if target is None:
                ta = self.provider.screen_auth(s, user, j.target)
            else:
                ta = self.provider.screen_auth(s, user, target.program_id)
            if ta.can_read:
                jumps.append(j)
        d.jumps = jumps
        return d.to_json()

    # ---------- 라우터 ----------
    def router(self) -> APIRouter:
        r = APIRouter(prefix=self.prefix)
        user_dep = self.session_auth.dependency()
        for scr in sorted(REGISTRY.values(), key=lambda x: x.program_id):
            self._add_routes(r, scr, user_dep)
        return r

    def _add_routes(self, r: APIRouter, scr: Screen, user_dep) -> None:
        base = f"/{scr.url_module}/{scr.program_id}"
        tag = scr.url_module

        def get_def(user: Principal = Depends(user_dep)):
            def fn(ctx: ScreenContext):
                return {"def": self.filtered_def(ctx.session, user, scr, ctx.auth), "auth": ctx.auth.to_json()}

            return self._run(user, scr, fn, event="열기")

        def post_query(body: dict = Body(default={}), user: Principal = Depends(user_dep)):
            def fn(ctx: ScreenContext):
                cond = self.parse_cond(scr, body.get("cond"))
                ctx.query_from = body.get("from") or None
                key = _dict_or_none(body.get("key"), "key")
                res = scr.query(ctx, cond, key)
                if scr.layout is not None and not key:
                    res = {**res, "head": None}  # 왼쪽 목록 배치: key 없는 조회는 head null(규격 2.5절)
                return _strip_password(scr, self.finish_query(scr, ctx.auth, res))

            return self._run(user, scr, fn, event="조회")

        def post_save(body: dict = Body(default={}), user: Principal = Depends(user_dep)):
            def fn(ctx: ScreenContext):
                ctx.require_rw()
                head, sheets = self.parse_save(scr, body.get("head"), body.get("sheets"), ctx.auth)
                res = scr.save(ctx, head, sheets) or {}
                out = {"key": res.get("key"), "message": res.get("message", "저장했습니다.")}
                if res.get("show"):
                    out["show"] = res["show"]  # 한 번만 보여 줄 값(액션 응답의 show와 같은 모양, 규격 2.6절)
                return to_json_value(_strip_password(scr, out))

            return self._run(user, scr, fn, event="저장")

        def post_delete(body: dict = Body(default={}), user: Principal = Depends(user_dep)):
            def fn(ctx: ScreenContext):
                ctx.require_rw()
                key = _dict_or_none(body.get("key"), "key")
                if not key:
                    raise Invalid("삭제할 문서의 키가 없습니다.")
                res = scr.delete(ctx, key) or {}
                return {"message": res.get("message", "삭제했습니다.")}

            return self._run(user, scr, fn, event="삭제")

        def post_action(action_id: str, body: dict = Body(default={}), user: Principal = Depends(user_dep)):
            act = next((a for a in scr.actions if a.id == action_id), None)
            handler = scr.action(action_id)
            if act is None or handler is None:
                raise NotFound(f"'{action_id}' 버튼이 없습니다.")

            def fn(ctx: ScreenContext):
                if act.need == "rw":
                    ctx.require_rw()
                if act.action_cd and not self.provider.action_allowed(ctx.session, user, act.action_cd):
                    raise Forbidden(f"'{act.label}' 버튼의 권한이 없습니다.")
                params = _dict_or_none(body.get("params"), "params") or {}
                key = _dict_or_none(body.get("key"), "key")
                rows = _rows_or_empty(body.get("rows"))
                if not ctx.auth.can_amount:
                    names = amount_names(scr.all_fields())  # 고른 행(rows)에도 같은 가림
                    rows = [{k: v for k, v in r.items() if k not in names} for r in rows]
                if act.params:
                    errs = Errors()
                    params = self._parse_block(act.params, params, "params", None, errs)
                    required_errors(act.params, params, "params", None, errs)
                    errs.raise_if_any()
                if act.send:
                    ctx.cond, ctx.head, ctx.sheets = self.parse_sent(scr, act.send, body, ctx.auth)
                res = handler(ctx, key, rows, params) or {}
                res.setdefault("message", "처리했습니다.")
                if isinstance(res.get("rows"), dict):
                    # 규격 2.6절: 시트에 새 행으로 붙일 행. 코드 이름을 채우고 password 칸은 뺀다
                    res["rows"] = {sid: [_decorate(r, _sheet_cols(scr, sid), not ctx.auth.can_amount) for r in rows]
                                   for sid, rows in res["rows"].items()}
                if isinstance(res.get("patch"), dict):
                    # 규격 2.6절: 화면의 머리 값과 키가 같은 시트 행의 값을 바꾼다
                    res["patch"] = self.finish_patch(scr, ctx.auth, res["patch"])
                if not ctx.auth.can_amount:
                    # rows·patch 밖(result 등)에 실린 금액도 가린다: 이 화면의 amount 칸 이름과 같은 키의 값
                    res = _mask_amount_keys(scr, res)
                return to_json_value(_strip_password(scr, res))

            return self._run(user, scr, fn, event="처리")

        def post_jump(jump_id: str, body: dict = Body(default={}), user: Principal = Depends(user_dep)):
            jp = next((j for j in scr.jumps if j.id == jump_id), None)
            handler = scr.jump(jump_id)
            if jp is None or handler is None:
                raise NotFound(f"'{jump_id}' Jump가 없습니다.")

            def fn(ctx: ScreenContext):
                ta = self.provider.screen_auth(ctx.session, user, jp.target)
                if not ta.can_read:
                    raise Forbidden(f"'{jp.label}' 화면의 권한이 없습니다.")
                res = handler(ctx, _rows_or_empty(body.get("rows"))) or {}
                res.setdefault("program_id", jp.target)
                # 세 모양(규격 2·2.6절): {program_id, key} 있는 문서, {program_id, cond} 조건으로 조회,
                # {program_id, init} 새 문서 채우기. 응답의 program_id가 정의의 target보다 우선한다
                if "key" not in res and "cond" not in res:
                    res.setdefault("init", {"head": None, "sheets": {}})
                return to_json_value(_strip_password(scr, res))

            return self._run(user, scr, fn)

        def get_excel(request: Request, user: Principal = Depends(user_dep)):
            def fn(ctx: ScreenContext):
                if not ctx.auth.can_excel:
                    raise Forbidden("엑셀 권한이 없습니다.")
                raw = dict(request.query_params)
                if "cond" in raw:
                    try:
                        raw = json.loads(raw["cond"])
                    except json.JSONDecodeError:
                        raise Invalid("cond는 JSON 문자열이어야 합니다.") from None
                    if not isinstance(raw, dict):
                        raise Invalid("cond는 JSON 객체여야 합니다.")
                cond = self.parse_cond(scr, raw)
                res = self.finish_query(scr, ctx.auth, scr.excel_rows(ctx, cond))
                return _xlsx(scr, res)

            data = self._run(user, scr, fn, event="엑셀")
            fname = f"{scr.program_id}.xlsx"
            return StreamingResponse(
                io.BytesIO(data),
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f'attachment; filename="{fname}"'},
            )

        r.add_api_route(f"{base}/def", get_def, methods=["GET"], tags=[tag], summary=f"{scr.name} 정의")
        r.add_api_route(f"{base}/query", post_query, methods=["POST"], tags=[tag], summary=f"{scr.name} 조회")
        r.add_api_route(f"{base}/save", post_save, methods=["POST"], tags=[tag], summary=f"{scr.name} 저장")
        r.add_api_route(f"{base}/delete", post_delete, methods=["POST"], tags=[tag], summary=f"{scr.name} 삭제")
        r.add_api_route(f"{base}/actions/{{action_id}}", post_action, methods=["POST"], tags=[tag], summary=f"{scr.name} 처리")
        r.add_api_route(f"{base}/jump/{{jump_id}}", post_jump, methods=["POST"], tags=[tag], summary=f"{scr.name} Jump")
        r.add_api_route(f"{base}/excel", get_excel, methods=["GET"], tags=[tag], summary=f"{scr.name} 엑셀")

    # ---------- 코드·코드도움 ----------
    def common_router(self, prefix: str = "/api/v1/sy") -> APIRouter:
        r = APIRouter(prefix=prefix, tags=["sy"])
        user_dep = self.session_auth.dependency()

        @r.get("/codes/{major_cd}", summary="사용자정의코드 소분류 목록")
        def get_codes(major_cd: str, user: Principal = Depends(user_dep)):
            with self.database.session() as s:
                return [
                    {"code": c["code"], "name": c["name"], "sort_order": c["sort_order"], "use_yn": c["use_yn"]}
                    for c in codesmod.codes_of(major_cd, session=s)
                ]

        @r.get("/codehelp/{kind}", summary="코드도움 검색")
        def get_codehelp(kind: str, q: str = "", program_id: str | None = None, ctx: str | None = None,
                         user: Principal = Depends(user_dep)):
            try:
                values = json.loads(ctx) if ctx else {}
            except json.JSONDecodeError:
                raise Invalid("ctx는 JSON 문자열이어야 합니다.") from None
            if not isinstance(values, dict):
                raise Invalid("ctx는 JSON 객체여야 합니다.")
            with self.database.session() as s:
                if user.is_ext:
                    # 외부사원(ERP 01 8.3절): 화면을 밝히고 그 화면의 읽기 권한(외부접근 포함)이 있어야 쓴다.
                    # 사용중지·퇴직 항목은 내지 않는다.
                    if not program_id:
                        raise Forbidden("외부사원은 코드도움을 쓸 화면(program_id)을 밝혀야 합니다.")
                    if not self.provider.screen_auth(s, user, program_id).can_read:
                        raise Forbidden("이 화면의 코드도움을 쓸 권한이 없습니다.")
                    values.pop("include_unused", None)
                req = HelpRequest(session=s, user=user, q=q.strip(), program_id=program_id, ctx=values)
                return search(kind, req)

        return r


def _dict_or_none(v: Any, name: str) -> dict | None:
    if v is None or v == "" or v == {}:
        return None
    if not isinstance(v, dict):
        raise Invalid(f"'{name}'은(는) JSON 객체여야 합니다.")
    return v


def _rows_or_empty(v: Any) -> list[dict]:
    if v is None:
        return []
    if not isinstance(v, list) or any(not isinstance(r, dict) for r in v):
        raise Invalid("'rows'는 행(JSON 객체)의 목록이어야 합니다.")
    return v


def _mask_amount_keys(scr: Screen, value: Any) -> Any:
    """처리 응답의 어디에 있든 이 화면의 `amount=True` 칸 이름과 같은 키의 값을 null로 가린다."""
    names = amount_names(scr.all_fields())
    if not names:
        return value

    def walk(v: Any) -> Any:
        if isinstance(v, dict):
            return {k: (None if k in names else walk(x)) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x) for x in v]
        return v

    return walk(value)


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def _decorate(row: dict, fields: list[Field], mask_amount: bool) -> dict:
    out = dict(row)
    for f in fields:
        if f.type == "password":
            out.pop(f.name, None)  # 규격 2.6절: password 칸은 응답에 절대 오지 않는다
            continue
        if f.type == "code" and f"{f.name}_nm" not in out:
            out[f"{f.name}_nm"] = codesmod.code_name(out.get(f.name))
        if mask_amount and f.amount and f.name in out:
            out[f.name] = None
    return out


def _sheet_cols(scr: Screen, sid: str) -> list[Field]:
    return next((s.columns for s in scr.sheets if s.id == sid), [])


def _strip_password(scr: Screen, value: Any) -> Any:
    """응답 어디에도 password 칸의 값이 나가지 않게 이 화면의 password 칸 이름을 지운다(규격 2.6절)."""
    names = {f.name for f in scr.all_fields() if f.type == "password"}
    for a in scr.actions:
        names |= {f.name for f in (a.params or []) if f.type == "password"}
    if not names:
        return value

    def walk(v: Any) -> Any:
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items() if k not in names}
        if isinstance(v, list):
            return [walk(x) for x in v]
        return v

    return walk(value)


def _row_count(result: Any) -> int:
    if not isinstance(result, dict):
        return 0
    n = 0
    for b in (result.get("sheets") or {}).values():
        if isinstance(b, dict):
            n += len(b.get("rows") or [])
    return n


_NUMERIC_TYPES = ("int", "qty", "price", "amount", "rate")
_FORMULA_LEAD = ("=", "+", "-", "@", chr(9), chr(13))


def _as_number(v: str) -> Any:
    """숫자 칸의 문자열을 숫자로. 숫자가 아니면(예: 가린 값 `***`) 그대로 둔다."""
    from decimal import Decimal, InvalidOperation

    try:
        d = Decimal(v.strip())
    except InvalidOperation:
        return v
    if not d.is_finite():
        return v
    return int(d) if d == d.to_integral_value() else d


def _xlsx(scr: Screen, res: dict) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    blocks = []
    if scr.head is not None and res.get("head"):
        blocks.append(("머리", [f for f in scr.head.fields if not f.hidden], [res["head"]]))
    for sh in scr.sheets:
        b = (res.get("sheets") or {}).get(sh.id)
        if b is None:
            continue
        rows = list(b.get("rows") or [])
        if b.get("total"):
            rows = [b["total"]] + rows
        blocks.append((sh.label[:31] or sh.id, [c for c in sh.columns if not c.hidden], rows))
    if not blocks:
        wb.create_sheet(scr.name[:31] or "sheet")
    for title, cols, rows in blocks:
        ws = wb.create_sheet(title)
        ws.append([c.label for c in cols])
        for row in rows:
            vals = []
            for c in cols:
                v = row.get(f"{c.name}_nm") if c.type in ("code", "help") and row.get(f"{c.name}_nm") else row.get(c.name)
                if c.amount and v is None and c.name in row:
                    v = "***"
                elif c.type in _NUMERIC_TYPES and isinstance(v, str):
                    v = _as_number(v)  # 응답의 소수는 문자열이다. 숫자 칸은 숫자로 쓴다(음수 포함)
                vals.append(v)
            ws.append(vals)
            for cell in ws[ws.max_row]:
                if isinstance(cell.value, str) and cell.value[:1] in _FORMULA_LEAD:
                    cell.data_type = "s"  # 수식 주입 방지: =, +, -, @, 탭, CR로 시작하는 문자열은 수식이 아니라 글자로 쓴다
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
