"""화면 API의 오류 본문 (화면 정의 규격 2.1절).

| 상태 | code |
|---|---|
| 401 | unauthenticated |
| 403 | forbidden |
| 404 | not_found |
| 409 | conflict (연동의 중복 요청은 duplicate_request) |
| 422 | invalid — `errors: [{block, row, field, message}]` |

업무 코드는 예외를 던지기만 하고, `install_error_handlers(app)`가 본문을 만든다.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


class AppError(Exception):
    status: int = 400
    code: str = "error"

    def __init__(self, message: str, *, code: str | None = None, details: list[dict] | None = None, **extra: Any):
        super().__init__(message)
        self.message = message
        # 연동 수신이 응답 `errors`에 그대로 싣는 사유 목록(예 `[{"code": "...", "count": 2, "message": "..."}]`).
        # 없으면 `[message]`. 화면 API의 `body()`에는 들어가지 않는다.
        self.details = details
        if code:
            self.code = code
        self.extra = extra

    def body(self) -> dict:
        return {"code": self.code, "message": self.message, **self.extra}


class Unauthenticated(AppError):
    status = 401
    code = "unauthenticated"


class Forbidden(AppError):
    status = 403
    code = "forbidden"


class NotFound(AppError):
    status = 404
    code = "not_found"


class Conflict(AppError):
    status = 409
    code = "conflict"


@dataclass
class FieldError:
    block: str | None  # "head" 또는 시트 id. 조회조건이면 "cond"
    row: int | None  # 요청의 행 순서(0부터). 머리면 None
    field: str | None
    message: str


class Invalid(AppError):
    status = 422
    code = "invalid"

    def __init__(self, message: str, errors: list[FieldError] | None = None, **extra: Any):
        super().__init__(message, **extra)
        self.errors = errors or []

    def body(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "errors": [asdict(e) for e in self.errors],
            **self.extra,
        }


class Errors:
    """입력 검사에서 오류를 모았다가 한 번에 422로 던진다.

    ```python
    errs = Errors()
    if not head.get("cust_name"):
        errs.add("head", None, "cust_name", "거래처명은 필수입니다.")
    errs.raise_if_any()
    ```
    """

    def __init__(self) -> None:
        self.items: list[FieldError] = []

    def add(self, block: str | None, row: int | None, field: str | None, message: str) -> None:
        self.items.append(FieldError(block, row, field, message))

    def __bool__(self) -> bool:
        return bool(self.items)

    def raise_if_any(self, message: str | None = None) -> None:
        if self.items:
            raise Invalid(message or self.items[0].message, self.items)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError):
        return JSONResponse(status_code=exc.status, content=exc.body())

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        errors = []
        for e in exc.errors():
            loc = [str(x) for x in e.get("loc", [])]
            errors.append(
                {"block": loc[1] if len(loc) > 1 else None, "row": None,
                 "field": loc[-1] if loc else None, "message": "요청 형식이 맞지 않습니다."}
            )
        return JSONResponse(
            status_code=422,
            content={"code": "invalid", "message": "요청 형식이 맞지 않습니다.", "errors": errors},
        )
