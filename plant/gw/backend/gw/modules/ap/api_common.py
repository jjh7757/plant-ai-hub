"""03 화면용 API의 공통 도우미 (그룹웨어 03 9.3절 "화면용 API").

모든 주소는 같은 틀로 돈다(공용 `@screen` 라우터가 하는 일과 같다):

1. 세션(`SessionAuth` 의존성): 로그인 안 했으면 401, **GET이 아닌 요청은 CSRF 헤더**(`X-CSRF-Token`)가 없거나 틀리면 403.
2. 화면 권한: 그 주소가 속한 03-0x의 읽기(상태를 바꾸는 요청은 읽고쓰기). 사원 화면(03-01~03-10)은 `all_staff`, 03-11·03-12는 결재관리자.
3. 프로그램 사용 기록(01 7.16절): 조회·저장·삭제·처리·출력.
4. 요청 하나 = 트랜잭션 하나(`database.session()`). 예외면 되돌린다. **예외는 거부 열람 기록과 거부 인쇄 기록뿐**이다 —
   `commit_then_raise`가 커밋한 뒤 예외를 던져 그 기록을 남긴다(7.7절).
5. 기안자·처리자는 늘 세션의 사원이다. 요청 본문에서 사번을 받지 않는다.
6. 문서·첨부·인쇄 응답 머리는 `Cache-Control: no-store`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import Request, Response

from plant_common import context as ctxmod
from plant_common.errors import AppError, Conflict, Forbidden
from plant_common.web import Principal

from ..sy.services import program_by_id, prog_use_log, screen_auth

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
ACTIONS = ("조회", "저장", "삭제", "처리", "출력", "엑셀")


def no_store(response: Response) -> None:
    for k, v in NO_STORE.items():
        response.headers[k] = v


def etag(response: Response, row_ver: Any) -> None:
    """문서 판(`row_ver`)을 `ETag`로도 준다. 처리 요청은 이 값을 `If-Match`로 되돌려 보낸다(7.3절)."""
    if row_ver is not None:
        response.headers["ETag"] = f'"{row_ver}"'


def if_match(request: Request) -> int | None:
    """`If-Match` 머리의 문서 판. `5`·`"5"`·`W/"5"` 모두 받는다. 없거나 숫자가 아니면 None → 서비스가 409로 거절한다(7.3절)."""
    raw = (request.headers.get("If-Match") or "").strip()
    if raw.startswith(("W/", "w/")):
        raw = raw[2:]
    raw = raw.strip().strip('"').strip()
    return int(raw) if raw.isdigit() else None


def need_if_match(request: Request) -> int:
    v = if_match(request)
    if v is None:
        raise Conflict("문서 판(If-Match 머리)이 없습니다. 문서를 다시 엽니다.")
    return v


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def session_hash(user: Principal) -> str | None:
    """01 세션 토큰 해시의 앞 12자(처리 이력 `session_hash`)."""
    return (user.session_id or "")[:12] or None


def commit_then_raise(s, err: AppError):
    """거부 기록(열람·인쇄)을 남기려고 먼저 커밋한 뒤 오류를 던진다. 던진 뒤의 되돌림은 빈 트랜잭션이다."""
    s.commit()
    raise err


def whitelist(data: dict | None, keys: tuple[str, ...]) -> dict:
    """요청 본문에서 허용한 키만 꺼낸다. 기안자·처리자·첨부 묶음 번호처럼 서버가 정하는 값은 받지 않는다."""
    d = data if isinstance(data, dict) else {}
    return {k: d[k] for k in keys if k in d}


class Api:
    """`with database.session()` + 화면 권한 + 프로그램 사용 기록."""

    def __init__(self, database):
        self.database = database

    def run(self, user: Principal, program_id: str, fn: Callable[[Any], Any], *, action: str = "조회", rw: bool = False,
            summary: str = "", count: Callable[[Any], int] | None = None):
        with self.database.session() as s:
            prog = program_by_id(s, program_id)
            with ctxmod.use(program_id=program_id, program_seq=prog.program_seq if prog else None, user_seq=user.user_seq,
                            company_seq=user.company_seq, actor_kind="user", actor_label=user.user_name or user.user_id):
                auth = screen_auth(s, user, program_id)
                if not (auth.can_rw if rw else auth.can_read):
                    raise Forbidden("이 화면을 쓸 수 있는 권한이 없습니다.")
                out = fn(s)
                n = count(out) if count else (len(out) if isinstance(out, list) else 1)
                self.log(s, user, program_id, action, n, summary)
                return out

    @staticmethod
    def log(s, user: Principal, program_id: str, action: str, n: int = 1, summary: str = "") -> None:
        """프로그램 사용 기록. 거부 때처럼 `run`이 끝나기 전에 커밋하는 길은 커밋 전에 직접 부른다."""
        prog = program_by_id(s, program_id)
        if prog is not None:
            prog_use_log(s, program_seq=prog.program_seq, action=action, user_seq=user.user_seq, row_count=n, params_summary=summary)
