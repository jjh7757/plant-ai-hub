"""POP 단말 인증·현장 로그인·POP 세션·`@pop_api`·반장 확인 (MES 01 7.4·7.5·8.5절, 9.4·9.5절, 6.3절).

02~06은 `from mes.core import pop_api, pop_ctx, PopCtx, foreman_verify`로 가져온다. 세션 규약은 `mes/core.py` 머리말과 같다.

## POP API 라우터 하나의 완성된 견본 (03·04·05·06 모두 이 모양으로 쓴다)

```python
# mes/modules/pp/pop/results.py  — 폴더에 빈 __init__.py를 둔다. main.py가 모듈 수준 `router`를 모아 붙인다.
from __future__ import annotations

from fastapi import APIRouter, Body

from mes.core import PopCtx, foreman_verify, pop_api
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound   # POP 오류 본문은 모두 {code, message}

from ..models import PpResult

router = APIRouter(prefix="/api/v1/pop/pp", tags=["pop-pp"])


@router.get("/results")                        # ① 라우터 장식자가 바깥, @pop_api가 안쪽
@pop_api(program="P03-08")                     # 조회: 기능 권한 없이 로그인한 작업자면 된다
def list_results(ctx: PopCtx, wo: int | None = None):   # ② 첫 인자 이름은 반드시 `ctx`(주입). 나머지는 FastAPI 인자 그대로
    s = ctx.session                            # 열린 세션(= current_session()). 커밋하지 않는다(요청 하나 = 트랜잭션 하나)
    rows = s.query(PpResult).filter_by(crew_seq=ctx.crew_seq).all()
    return {"rows": [r.to_dict() for r in rows]}


@router.post("/results")
@pop_api("PP.WORK", program="P03-06", action="저장")    # 저장: 기능 권한이 없으면 403 {code: "forbidden"}
def save_result(ctx: PopCtx, body: dict = Body(...)):
    if not body.get("qty"):
        raise Invalid("수량을 넣으십시오.")    # 422 {code: "invalid", message, errors: []}
    r = PpResult(term_seq=ctx.term_seq, worker_seq=ctx.worker_seq, crew_seq=ctx.crew_seq, qty=body["qty"])
    ctx.session.add(r)                         # created_by = 작업자의 관리 화면 계정(없으면 SYSTEM)
    ctx.session.flush()
    return {"result_seq": r.result_seq}


@router.post("/results/{result_seq}/fix")
@pop_api("PP.EDIT.SELF", program="P03-08", action="저장")
def fix_by_foreman(result_seq: int, ctx: PopCtx, body: dict = Body(...)):
    # 반장 확인: 화면이 먼저 POST /api/v1/pop/auth/foreman-confirm {emp_no, pin, func_cd: "PP.EDIT.CREW", ref: "result:12"}
    # 을 불러 받은 confirm_token을 이 요청에 싣는다. 서버는 토큰을 다시 확인한다(단말·로그인한 작업자·기능·ref가 같고 10분 안).
    foreman = foreman_verify(body.get("confirm_token"), "PP.EDIT.CREW", ref=f"result:{result_seq}")
    if foreman is None:
        raise Forbidden("반장 확인이 필요합니다.")
    ...
    return {"message": "고쳤습니다."}


@router.get("/board")
@pop_api(need_session=False, program="P03-01")          # 단말 키만으로 여는 주소(로그인 전 화면). ctx.worker_seq는 None일 수 있다
def board(ctx: PopCtx):
    return {"crew_seq": ctx.crew_seq}
```

- `@pop_api(func_cd=None, *, program=None, action=None, need_session=True, allow_pin_change=False)`
  - 검사 순서(실패하면 함수를 부르지 않는다): ① 단말(7.4절 ①~⑤) — 401 `term_unknown` / 403 `term_stopped`
    ② (`need_session`) POP 세션 — 없으면 401 `login_required`, 끝났거나 무입력 시간이 지났으면 401 `session_ended`
    ③ 임시 PIN이면 403 `pin_change_required`(`allow_pin_change=True`인 주소만 연다) ④ `func_cd`가 있으면 기능 권한 — 403 `forbidden`.
    통과하면 단말의 `last_seen_at`·`last_ip`와 세션의 무입력 시각을 갱신한다(이 둘은 업무가 실패해도 남는다).
    **주기적 읽기**: GET에 요청 헤더 `X-Pop-Poll: 1`이 있으면 무입력 시각(`last_input_at`)을 갱신하지 않고 프로그램 사용 기록도
    남기지 않는다(단말의 `last_seen_at`·`last_ip`는 갱신). 화면 타이머만 도는 단말이 자동 로그아웃(`SY.POP.IDLE`)을 막지 못하게 한다.
    쓰기 요청(POST 등)은 이 헤더가 있어도 입력이다. 장식자 인자는 바뀌지 않는다.
  - 업무 함수는 새 DB 세션 하나에서 돈다: 정상이면 커밋, 예외면 되돌림. `current_session()`·`mes.core`의 처리가 그대로 돈다.
    오류를 내면서도 남겨야 하는 쓰기(PIN 실패 횟수, 거부 열람 기록)가 있으면 오류를 내기 전에 `ctx.keep_writes()`를 부른다.
  - 실행 문맥(`plant_common.context`): `user_seq` = 작업자의 관리 화면 계정, 없으면 `SYSTEM`(작성자·수정자 칸), 화면 = `program`.
    단말·작업자는 `ctx.term_seq`·`ctx.worker_seq`로 행에 직접 넣는다(개요 5.3절).
  - 프로그램 사용 기록(`sy_prog_use_log`, 경로 `POP`): 성공한 요청마다 한 줄. `program`이 없으면 기능의 화면 → `P03-01` → `P01-02`.
    `action`(1529 이름)이 없으면 GET은 `조회`, 그 밖은 `처리`.
  - 동기 함수(`def`)만 받는다. `ctx.response`로 응답 헤더·쿠키를 붙일 수 있고, `Response`를 그대로 돌려줘도 된다.
- `pop_ctx()`: 지금 POP 요청의 `PopCtx`(POP API 밖이면 None). 서비스 깊은 곳에서 단말·작업자 기본값을 읽을 때 쓴다.
- `PopCtx` 칸: `term_seq, term_no, plant_seq, crew_seq, crew_cd, worker_seq, emp_no, worker_name, pop_session(세션 해시),
  other_crew, user_seq, client_ip, now, session, request, response` (9.5절 `pop_ctx`의 칸 + 구현이 더한 칸).

## 반장 확인 (9.5절)

`POST /api/v1/pop/auth/foreman-confirm {emp_no, pin, func_cd, crew_seq?, rev_seq?, ref?}` → `{ok, worker_seq, reason, confirm_token, expires_at}`.
확인한 사람이 재직·계약기간 안이고, PIN이 맞고(틀리면 로그인과 같은 실패 횟수에 센다), 그 기능을 가졌고, 단말 작업반의 반장이거나 오늘 명단에
있어야 `ok`다. 토큰은 서버 비밀키로 서명한 짧은 수명(`FOREMAN_TOKEN_MIN`, 10분)의 표이고 (반장, 기능, 단말, 로그인한 작업자, ref)에 묶인다.
다른 POP API는 `foreman_verify(token, func_cd, *, ref=None)`로 확인한다(맞으면 반장의 worker_seq, 아니면 None).
ref는 부르는 쪽이 정하는 대상 표시다(발췌본은 개정 키 `str(rev_seq)`, 03 실적 정정은 `result:{실적}` 등). DB에 남기지 않으므로 수명 안에서는
같은 대상에 여러 번 쓸 수 있다(발췌본의 쪽 넘김). 한 번만 써야 하는 확인은 부르는 쪽이 자기 행에 반장 키를 남겨 막는다.

## 그 밖의 처리 (다른 에이전트가 부른다)

- `pop_end_sessions(*, worker_seq=None, term_seq=None, kind, by=None, session=None) -> int` — 열린 POP 세션 끝내기(1504 이름).
- `pop_on_leave(worker_seq, *, session=None) -> dict` — 7.8절 퇴직·휴직 수신: PIN 잠금 + POP 세션 종료(`퇴직·휴직`). 받는 처리의 트랜잭션에서 부른다.
- `pop_idle_sweep(now=None, *, session=None) -> int` — `SY.POP.IDLE`(1분)이 부른다.
- 01-06 화면: `term_issue_code`, `term_stop`, `term_resume`, `term_discard`, `term_change_crew`.

## 보안 경계

- 단말 키(쿠키 `pop_term`)·세션 토큰(`pop_sess`)은 HttpOnly·SameSite=Strict·경로 `/api/v1/pop` 쿠키이고 서버는 SHA-256만 둔다.
  등록 코드도 해시만 둔다. 원문은 어디에도 저장·기록하지 않는다(6.0절).
- 관리 화면 세션 쿠키(`mes_session`)는 POP 주소에서 읽지 않는다 → POP 주소는 단말 키가 없으면 401. POP 쿠키는 경로가
  `/api/v1/pop`이라 관리 화면 API에 실리지도 않고, 관리 화면 API는 `mes_session`만 읽는다 → 401(8.5절).
- CSRF: 쿠키가 SameSite=Strict라 다른 사이트에서 시작한 요청에는 실리지 않는다. 같은 사이트의 다른 출처(하위 도메인)에서 오는 요청은
  쿠키가 실리므로 GET이 아닌 요청은 `Origin`이 이 서버와 다르거나 `Sec-Fetch-Site`가 `cross-site`·`same-site`면 403으로 막는다.
"""

from __future__ import annotations

import base64
import functools
import inspect
import ipaddress
import json
import logging
import secrets
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from fastapi import Request, Response
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.db import current_session, has_current_session
from plant_common.errors import AppError, Conflict, Forbidden, Invalid, NotFound, Unauthenticated
from plant_common.security import new_token, sha256_hex
from plant_common.security.tokens import hmac_hex, same
from plant_common.system import cfg

from ..md import doc_services
from ..md.models import MdCrew, MdCrewMember, MdPlant, MdWorker, MdWorkcenter
from ..md.services import crew_members, shift_of
from . import pin_services as pins
from .models import SyFunc, SyGroupFuncAuth, SyPopLoginLog, SyPopSession, SyPopTerminal, SyWorkerPin
from .services import (
    account_log, code, code_name, data_scope, effective_groups, env, env_bool, env_int, group_members, has_func,
    program_by_id, prog_use_log, system_user, user_of_worker,
)

log = logging.getLogger("mes.pop")

COOKIE_TERM = "pop_term"
COOKIE_SESS = "pop_sess"
COOKIE_PATH = "/api/v1/pop"
ENROLL_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 헷갈리는 0·O·1·I를 뺀다(5.6절)
ENROLL_LEN = 8
ENROLL_MARK = "(등록코드)"  # 등록 코드 실패를 로그인 기록에 남길 때의 `input_emp_no`
ENROLL_BLOCKED_MARK = "(등록차단)"
ENROLL_FAIL_LIMIT = 5  # 한 IP에서 5번 틀리면
ENROLL_BLOCK_MIN = 10  # 10분 막는다(7.4절)
UNKNOWN_ALERT_COUNT = 10  # 같은 IP에서 10분에 10번을 넘으면 SY-TERM-UNKNOWN(7.4절)
UNKNOWN_WINDOW_MIN = 10
FOREMAN_TOKEN_MIN = 10  # 반장 확인 토큰의 수명(분)
KEY_WARN_DAYS = 30  # 단말 키 만료 30일 전부터 표시(5.6·5.35절)
FUNC_LOGIN = "POP.LOGIN"
FUNC_EXTRACT = "POP.DOC.EXTRACT"
FUNC_UNLOCK = "POP.PIN.UNLOCK"
NEED_VIEWER_FUNCS = {FUNC_EXTRACT}  # 로그인한 작업자(보는 사람)가 있어야 하는 반장 확인
WEEKDAYS = "월화수목금토일"

__all__ = [
    "PopCtx", "pop_api", "pop_ctx", "foreman_verify", "foreman_confirm", "pop_end_sessions", "pop_on_leave",
    "pop_idle_sweep", "term_issue_code", "term_stop", "term_resume", "term_discard", "term_change_crew",
    "COOKIE_TERM", "COOKIE_SESS", "COOKIE_PATH",
]


# ================================================================ 오류 (모두 {code, message})


class TooManyRequests(AppError):
    status = 429
    code = "too_many_requests"


def _company(s: Session) -> str:
    return env("sy.company_name", "", session=s) or ""


def _term_unknown(s: Session, message: str = "이 단말은 등록되지 않았습니다.") -> AppError:
    return Unauthenticated(message, code="term_unknown", company_name=_company(s))


def _term_stopped(s: Session, term: SyPopTerminal, message: str = "사용이 정지된 단말입니다.") -> AppError:
    crew = s.get(MdCrew, term.crew_seq)
    return Forbidden(message, code="term_stopped", company_name=_company(s), crew_cd=crew.crew_cd if crew else None)


def _login_required() -> AppError:
    return Unauthenticated("작업자 로그인이 필요합니다.", code="login_required")


END_MESSAGES = {
    "교대": "다른 작업자가 로그인했거나 다른 단말에서 로그인해 세션이 끝났습니다.",
    "자동(무입력)": "입력이 없어 자동으로 로그아웃했습니다.",
    "단말정지": "단말이 정지되어 세션이 끝났습니다.",
    "퇴직·휴직": "재직 상태가 바뀌어 세션이 끝났습니다.",
    "사용자": "로그아웃했습니다.",
}


def _session_ended(kind: str | None) -> AppError:
    return Unauthenticated(END_MESSAGES.get(kind or "", "세션이 끝났습니다. 다시 로그인하십시오."), code="session_ended",
                           end_kind=kind)


# ================================================================ 문맥


@dataclass
class PopCtx:
    """`@pop_api`가 주입하는 POP 요청 문맥(9.5절 `pop_ctx`)."""

    term_seq: int
    term_no: str
    plant_seq: int
    crew_seq: int
    worker_seq: int | None = None
    emp_no: str | None = None
    pop_session: str | None = None  # 세션 토큰의 SHA-256 (원문은 없다)
    crew_cd: str | None = None
    worker_name: str | None = None
    other_crew: bool = False
    must_change_pin: bool = False
    user_seq: int | None = None  # 작성자 칸에 들어가는 사용자(작업자의 계정, 없으면 SYSTEM)
    client_ip: str = ""
    now: datetime | None = None
    session: Session | None = field(default=None, repr=False)
    request: Request | None = field(default=None, repr=False)
    response: Response | None = field(default=None, repr=False)
    _keep: bool = field(default=False, repr=False)

    def keep_writes(self) -> None:
        """이 요청이 오류로 끝나도 지금까지의 쓰기를 커밋한다(PIN 실패 횟수, 거부 열람 기록 등)."""
        self._keep = True

    def require_worker(self) -> int:
        if self.worker_seq is None:
            raise _login_required()
        return self.worker_seq

    def as_dict(self) -> dict:
        return {"term_seq": self.term_seq, "term_no": self.term_no, "plant_seq": self.plant_seq, "crew_seq": self.crew_seq,
                "worker_seq": self.worker_seq, "emp_no": self.emp_no, "pop_session": self.pop_session}


_CTX: ContextVar[PopCtx | None] = ContextVar("mes_pop_ctx", default=None)


def pop_ctx() -> PopCtx | None:
    """지금 POP 요청의 문맥. POP API 밖이면 None."""
    return _CTX.get()


# ================================================================ 공통 도우미


def client_ip(request: Request) -> str:
    return (request.client.host if request.client else "") or ""


def _secure(request: Request) -> bool:
    st = getattr(request.app.state, "settings", None)
    return bool(getattr(st, "secure_cookie", False))


def _st(name: str, s: Session) -> str:
    return code("1505", name, session=s)


def _sql_now_update_term(s: Session, term_seq: int, now: datetime, ip: str) -> None:
    # Core UPDATE: 매 요청의 접속 갱신이 행의 updated_by/at(01-06 최종작업자·낙관적 잠금)을 건드리지 않게 한다
    s.execute(update(SyPopTerminal).where(SyPopTerminal.term_seq == term_seq).values(last_seen_at=now, last_ip=ip[:45])
              .execution_options(synchronize_session=False))


POLL_HEADER = "x-pop-poll"


def is_poll(request: Request) -> bool:
    """화면이 타이머로 자동으로 다시 읽는 GET인가(`X-Pop-Poll: 1`). 쓰기 요청은 헤더가 있어도 늘 입력이다."""
    return request.method == "GET" and (request.headers.get(POLL_HEADER) or "").strip() == "1"


def _check_origin(request: Request) -> None:
    """GET이 아닌 요청: 다른 출처·같은 사이트의 다른 출처에서 온 요청을 막는다(머리 주석 "보안 경계")."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    site = (request.headers.get("sec-fetch-site") or "").lower()
    if site in ("cross-site", "same-site"):
        raise Forbidden("다른 화면에서 온 요청은 받지 않습니다.", code="bad_origin")
    origin = request.headers.get("origin")
    if origin and origin != "null":
        host = request.headers.get("host") or ""
        if urlsplit(origin).netloc.lower() != host.lower():
            raise Forbidden("다른 화면에서 온 요청은 받지 않습니다.", code="bad_origin")


def work_date_of(s: Session, crew_seq: int, now: datetime) -> Any:
    try:
        return shift_of(crew_seq, now, session=s)["work_date"]
    except Exception:  # noqa: BLE001  조업 기준이 없어도 로그인은 된다
        return now.date()


def roster_seqs(s: Session, crew_seq: int, day) -> set[int]:
    return {m["worker_seq"] for m in crew_members(crew_seq, day, session=s)}


def _worker_ok(w: MdWorker | None, day) -> str | None:
    """POP을 쓸 수 있는 작업자인가(로그인 3번의 `POP 사용`, 4번). 안 되면 1503 결과 이름."""
    if w is None or w.erp_deleted:
        return "없는작업자"
    if not w.pop_yn:
        return "POP권한없음"
    if code_name(w.work_status) != "재직":
        return "재직아님"
    if (w.contract_from and day < w.contract_from) or (w.contract_to and day > w.contract_to):
        return "계약기간밖"
    return None


def funcs_of(s: Session, worker_seq: int) -> list[str]:
    """작업자가 가진 기능코드(화면의 버튼 보이기용. 막는 것은 서버의 `has_func`)."""
    gseqs = [g.group_seq for g in effective_groups(worker_seq, session=s)]
    out = set(s.scalars(select(SyFunc.func_cd).where(SyFunc.use_yn == False)))  # noqa: E712  끈 기능 = 화면 권한만
    if gseqs:
        out |= set(s.scalars(select(SyFunc.func_cd).join(SyGroupFuncAuth, SyGroupFuncAuth.func_seq == SyFunc.func_seq)
                             .where(SyGroupFuncAuth.group_seq.in_(gseqs), SyFunc.use_yn == True)))  # noqa: E712
    return sorted(out)


def _func_name(s: Session, func_cd: str) -> str:
    f = s.scalars(select(SyFunc).where(SyFunc.func_cd == func_cd)).first()
    return f.func_name if f else func_cd


# ================================================================ 기록 (7.15절)


def _login_log(s: Session, *, ip: str, result: str, term: SyPopTerminal | None = None, input_emp_no: str = "",
               worker_seq: int | None = None, other_crew: bool = False, session_hash: str | None = None) -> SyPopLoginLog:
    row = SyPopLoginLog(attempt_at=clock.now(), term_seq=term.term_seq if term else None,
                        crew_seq=term.crew_seq if term else None, input_emp_no=(input_emp_no or "")[:20],
                        worker_seq=worker_seq, result=code("1503", result, session=s), other_crew=other_crew,
                        client_ip=ip[:45], pop_session_hash=session_hash)
    s.add(row)
    s.flush()
    return row


def _unknown_device(s: Session, ip: str, *, term: SyPopTerminal | None = None, input_emp_no: str = "") -> None:
    """등록되지 않은 기기의 접근: 기록(단말미등록)하고 같은 IP에서 10분에 10번을 넘으면 `SY-TERM-UNKNOWN`(7.4절)."""
    _login_log(s, ip=ip, result="단말미등록", term=term, input_emp_no=input_emp_no)
    now = clock.now()
    n = s.scalar(select(func.count()).select_from(SyPopLoginLog).where(
        SyPopLoginLog.client_ip == ip[:45], SyPopLoginLog.result == code("1503", "단말미등록", session=s),
        SyPopLoginLog.attempt_at >= now - timedelta(minutes=UNKNOWN_WINDOW_MIN))) or 0
    if n > UNKNOWN_ALERT_COUNT:
        bucket = now.replace(minute=now.minute // UNKNOWN_WINDOW_MIN * UNKNOWN_WINDOW_MIN, second=0)
        _notify_term_unknown(s, ip, n, bucket)


def _notify_term_unknown(s: Session, ip: str, count: int, bucket: datetime) -> None:
    try:
        from ..nt.services import nt_put  # 지연 import(순환 방지)

        users = list(dict.fromkeys(group_members("SYSADMIN", session=s) + group_members("AUDIT", session=s)))
        if not users:
            return
        with s.begin_nested():
            nt_put("SY-TERM-UNKNOWN", [("U", u) for u in users], {"ref_table": "sy_pop_login_log"},
                   {"client_ip": ip, "count": count}, f"SY-TERM-UNKNOWN:{ip}:{bucket.isoformat()}", session=s)
    except Exception:  # noqa: BLE001  알림이 실패해도 기록은 남는다
        log.warning("SY-TERM-UNKNOWN 알림을 넣지 못했습니다(%s)", ip, exc_info=True)


# ================================================================ 단말 확인 (7.4절)


def _ip_in(ip: str, cidr: str) -> bool:
    try:
        return ipaddress.ip_address(ip) in ipaddress.ip_network(cidr.strip(), strict=False)
    except ValueError:
        return False


def check_terminal(s: Session, request: Request, *, now: datetime | None = None, input_emp_no: str = "",
                   log_stopped: bool = False) -> tuple[SyPopTerminal | None, AppError | None]:
    """요청마다 확인 ①~⑤. (단말, None) 또는 (None|단말, 오류). 등록되지 않은 기기는 여기서 기록한다(커밋은 부른 쪽).

    ① 쿠키 키의 해시 = 단말의 `term_key_hash` ② 상태 `사용` ③ 키 만료 전 ④ 공장의 `POP 사용` ⑤ (`pop.ip_check`) IP 대역.
    ①③⑤ 실패 → 401 `term_unknown`(기록 `단말미등록`), ②④ 실패 → 403 `term_stopped`(`log_stopped`면 기록 `단말정지`).
    """
    now = now or clock.now()
    ip = client_ip(request)
    raw = request.cookies.get(COOKIE_TERM)
    term = s.scalars(select(SyPopTerminal).where(SyPopTerminal.term_key_hash == sha256_hex(raw))).first() if raw else None
    if term is None or term.status == _st("폐기", s):  # ①
        _unknown_device(s, ip, input_emp_no=input_emp_no)
        return None, _term_unknown(s)
    if term.key_expires_at is not None and now >= term.key_expires_at:  # ③
        _unknown_device(s, ip, term=term, input_emp_no=input_emp_no)
        return None, _term_unknown(s, "단말 등록이 만료되었습니다. 관리자에게 등록 코드를 받으십시오.")
    if env_bool("pop.ip_check", False, session=s) and term.ip_cidr and not _ip_in(ip, term.ip_cidr):  # ⑤
        _unknown_device(s, ip, term=term, input_emp_no=input_emp_no)
        return None, _term_unknown(s, "등록된 위치가 아닌 곳에서 접속했습니다.")
    if term.status != _st("사용", s):  # ②
        if log_stopped:
            _login_log(s, ip=ip, result="단말정지", term=term, input_emp_no=input_emp_no)
        return term, _term_stopped(s, term)
    plant = s.get(MdPlant, term.plant_seq)
    if plant is None or not plant.use_yn or not plant.pop_use_yn:  # ④
        if log_stopped:
            _login_log(s, ip=ip, result="단말정지", term=term, input_emp_no=input_emp_no)
        return term, _term_stopped(s, term, "POP을 쓰지 않는 공장의 단말입니다.")
    _sql_now_update_term(s, term.term_seq, now, ip)
    return term, None


# ================================================================ 세션


def _end_rows(s: Session, rows, kind: str, by: int | None) -> int:
    now = clock.now()
    kc = code("1504", kind, session=s)
    n = 0
    hashes = []
    for r in rows:
        if r.ended_at is not None:
            continue
        r.ended_at, r.end_kind, r.ended_by = now, kc, by
        hashes.append(r.pop_session_hash)
        n += 1
    if hashes:
        s.execute(update(SyPopLoginLog).where(SyPopLoginLog.pop_session_hash.in_(hashes), SyPopLoginLog.logout_at.is_(None))
                  .values(logout_at=now, logout_kind=kc).execution_options(synchronize_session=False))
        s.flush()
    return n


def pop_end_sessions(*, worker_seq: int | None = None, term_seq: int | None = None, kind: str = "강제",
                     by: int | None = None, session: Session | None = None) -> int:
    """열린 POP 세션을 끝낸다. `kind`는 1504 이름(사용자·자동(무입력)·교대·강제·세션만료·단말정지·퇴직·휴직). `퇴직`·`휴직`도 받는다.
    작업자·단말 둘 다 주면 둘 중 하나에 걸리는 세션 모두(교대). 둘 다 없으면 아무것도 하지 않는다. 끝낸 수."""
    s = session if session is not None else current_session()
    if kind in ("퇴직", "휴직"):
        kind = "퇴직·휴직"
    if worker_seq is None and term_seq is None:
        return 0
    cond = []
    if worker_seq is not None:
        cond.append(SyPopSession.worker_seq == worker_seq)
    if term_seq is not None:
        cond.append(SyPopSession.term_seq == term_seq)
    rows = list(s.scalars(select(SyPopSession).where(SyPopSession.ended_at.is_(None), or_(*cond))))
    return _end_rows(s, rows, kind, by)


def pop_on_leave(worker_seq: int, *, session: Session | None = None) -> dict:
    """7.8절 사원의 재직구분이 퇴직·휴직으로 바뀔 때(받는 처리의 같은 트랜잭션): PIN 잠금 + 열린 POP 세션 종료(`퇴직·휴직`).
    `{"sessions": 끝낸 수, "pin_locked": 이번에 잠갔는가}`. 휴직 → 재직은 PIN 잠금을 그대로 둔다(반장·생산관리가 푼다)."""
    s = session if session is not None else current_session()
    locked = pins.lock_pin(worker_seq, reason="퇴직·휴직 수신", notify=False, session=s)
    n = pop_end_sessions(worker_seq=worker_seq, kind="퇴직·휴직", session=s)
    return {"sessions": n, "pin_locked": locked}


def pop_idle_sweep(now: datetime | None = None, *, session: Session | None = None) -> int:
    """마지막 입력 뒤 `pop.idle_logout_min`(5분)이 지난 세션을 `자동(무입력)`으로 끝낸다(7.5절, `SY.POP.IDLE`)."""
    s = session if session is not None else current_session()
    now = now or clock.now()
    idle = max(env_int("pop.idle_logout_min", 5, session=s), 1)
    rows = list(s.scalars(select(SyPopSession).where(SyPopSession.ended_at.is_(None),
                                                     SyPopSession.last_input_at <= now - timedelta(minutes=idle))))
    return _end_rows(s, rows, "자동(무입력)", None)


def _session_of(s: Session, request: Request, term: SyPopTerminal, now: datetime
                ) -> tuple[SyPopSession | None, MdWorker | None, AppError | None]:
    """쿠키 `pop_sess`의 세션. 없으면 (None, None, None). 끝났으면 (None, None, session_ended)."""
    raw = request.cookies.get(COOKIE_SESS)
    if not raw:
        return None, None, None
    row = s.get(SyPopSession, sha256_hex(raw))
    if row is None or row.term_seq != term.term_seq:  # 다른 단말의 세션 쿠키는 없는 것과 같다
        return None, None, None
    if row.ended_at is not None:
        return None, None, _session_ended(code_name(row.end_kind))
    idle = max(env_int("pop.idle_logout_min", 5, session=s), 1)
    if now - row.last_input_at >= timedelta(minutes=idle):
        _end_rows(s, [row], "자동(무입력)", None)
        return None, None, _session_ended("자동(무입력)")
    w = s.get(MdWorker, row.worker_seq)
    if _worker_ok(w, now.date()) is not None:
        _end_rows(s, [row], "강제", None)
        return None, None, _session_ended("강제")
    if not is_poll(request):  # 주기적 읽기는 "화면 입력"이 아니다(무입력 시각을 그대로 둔다)
        s.execute(update(SyPopSession).where(SyPopSession.pop_session_hash == row.pop_session_hash)
                  .values(last_input_at=now).execution_options(synchronize_session=False))
    return row, w, None


def _set_cookie(request: Request, response: Response, name: str, raw: str, *, expires_at: datetime | None = None) -> None:
    kw: dict[str, Any] = {}
    if expires_at is not None:
        secs = max(int((expires_at - clock.now()).total_seconds()), 0)
        kw["max_age"] = secs
        kw["expires"] = secs
    response.set_cookie(name, raw, httponly=True, samesite="strict", secure=_secure(request), path=COOKIE_PATH, **kw)


def _clear_cookie(request: Request, response: Response, name: str) -> None:
    response.delete_cookie(name, path=COOKIE_PATH, httponly=True, samesite="strict", secure=_secure(request))


# ================================================================ 인증 (@pop_api의 첫 단계)


@dataclass
class _Auth:
    term_seq: int
    term_no: str
    plant_seq: int
    crew_seq: int
    crew_cd: str | None
    session_hash: str | None = None
    worker_seq: int | None = None
    emp_no: str | None = None
    worker_name: str | None = None
    other_crew: bool = False
    must_change_pin: bool = False


def authenticate(s: Session, request: Request, *, need_session: bool = True, func_cd: str | None = None,
                 allow_pin_change: bool = False) -> tuple[_Auth | None, AppError | None]:
    """단말 → 세션 → 임시 PIN → 기능 권한. 오류는 던지지 않고 돌려준다(접속 기록·세션 종료를 커밋한 뒤 부른 쪽이 던진다)."""
    now = clock.now()
    term, err = check_terminal(s, request, now=now)
    if err is not None:
        return None, err
    crew = s.get(MdCrew, term.crew_seq)
    a = _Auth(term.term_seq, term.term_no, term.plant_seq, term.crew_seq, crew.crew_cd if crew else None)
    row, w, serr = _session_of(s, request, term, now)
    if row is not None:
        pin = s.get(SyWorkerPin, row.worker_seq)
        a.session_hash, a.worker_seq, a.emp_no, a.worker_name = row.pop_session_hash, w.worker_seq, w.emp_no, w.worker_name
        a.other_crew = bool(row.other_crew)
        a.must_change_pin = pin is not None and code_name(pin.pin_type) == "임시"
    if not need_session:
        return a, None
    if row is None:
        return None, serr or _login_required()
    if a.must_change_pin and not allow_pin_change:
        return None, Forbidden("임시 PIN입니다. PIN을 바꾼 뒤에 쓸 수 있습니다.", code="pin_change_required")
    if func_cd and not has_func(a.worker_seq, func_cd, session=s):
        return None, Forbidden(f"'{_func_name(s, func_cd)}' 기능 권한이 없습니다.", code="forbidden", func_cd=func_cd)
    return a, None


# ================================================================ @pop_api


def _actor_user(s: Session, worker_seq: int | None) -> int | None:
    u = user_of_worker(worker_seq, session=s) if worker_seq else None
    if u is not None:
        return u
    try:
        return system_user("SYSTEM", session=s)
    except LookupError:
        return None


def _program_seq(s: Session, program: str | None, func_cd: str | None) -> tuple[str | None, int | None]:
    if program:
        p = program_by_id(s, program)
        if p is not None:
            return p.program_id, p.program_seq
    if func_cd:
        f = s.scalars(select(SyFunc).where(SyFunc.func_cd == func_cd)).first()
        if f is not None and f.program_seq:
            from .models import SyProgram

            p = s.get(SyProgram, f.program_seq)
            if p is not None:
                return p.program_id, p.program_seq
    for pid in ("P03-01", "P01-02"):
        p = program_by_id(s, pid)
        if p is not None:
            return p.program_id, p.program_seq
    return None, None


SECRET_PARAMS = {"pin", "current_pin", "new_pin", "code", "confirm_token", "token"}


def _params_summary(request: Request) -> str:
    q = "&".join(f"{k}={v}" for k, v in request.query_params.items() if k.lower() not in SECRET_PARAMS)
    return f"{request.method} {request.url.path}" + (f"?{q}" if q else "")


def _row_count(result: Any) -> int:
    if isinstance(result, dict):
        for v in result.values():
            if isinstance(v, list):
                return len(v)
        return 1
    if isinstance(result, list):
        return len(result)
    return 1 if result is not None else 0


def run_pop(request: Request, response: Response, fn: Callable[[PopCtx], Any], *, func_cd: str | None = None,
            program: str | None = None, action: str | None = None, need_session: bool = True,
            allow_pin_change: bool = False) -> Any:
    """`@pop_api`의 본체. 라우터를 손으로 짤 때(로그인처럼 장식자를 쓸 수 없는 주소)도 이 함수를 쓴다."""
    _check_origin(request)
    db = cfg().database
    with db.session() as s:  # 1단계: 인증과 접속 기록(업무가 실패해도 남는다)
        a, err = authenticate(s, request, need_session=need_session, func_cd=func_cd, allow_pin_change=allow_pin_change)
    if err is not None:
        raise err
    ip = client_ip(request)
    with db.session() as s:  # 2단계: 업무(요청 하나 = 트랜잭션 하나)
        pid, pseq = _program_seq(s, program, func_cd)
        user_seq = _actor_user(s, a.worker_seq)
        ctx = PopCtx(term_seq=a.term_seq, term_no=a.term_no, plant_seq=a.plant_seq, crew_seq=a.crew_seq,
                     worker_seq=a.worker_seq, emp_no=a.emp_no, pop_session=a.session_hash, crew_cd=a.crew_cd,
                     worker_name=a.worker_name, other_crew=a.other_crew, must_change_pin=a.must_change_pin,
                     user_seq=user_seq, client_ip=ip, now=clock.now(), session=s, request=request, response=response)
        token = _CTX.set(ctx)
        try:
            with ctxmod.use(ctxmod.RunContext(user_seq=user_seq, program_id=pid, program_seq=pseq, client_ip=ip,
                                              actor_kind="user", actor_label=a.worker_name or a.term_no)):
                try:
                    result = fn(ctx)
                except AppError:
                    if ctx._keep:
                        s.commit()
                    raise
                if pseq is not None and not is_poll(request):  # 주기적 읽기는 사용 기록을 남기지 않는다(30초마다 쌓이지 않게)
                    prog_use_log(s, program_seq=pseq, action=action or ("조회" if request.method == "GET" else "처리"),
                                 user_seq=user_of_worker(a.worker_seq, session=s) if a.worker_seq else None,
                                 worker_seq=a.worker_seq, term_seq=a.term_seq, channel="POP",
                                 row_count=_row_count(result), params_summary=_params_summary(request))
                return result
        finally:
            _CTX.reset(token)


def pop_api(func_cd: str | None = None, *, program: str | None = None, action: str | None = None,
            need_session: bool = True, allow_pin_change: bool = False):
    """POP API 함수의 장식자(9.5절 `@pop_api(func_cd=None)`). 쓰는 법은 이 파일의 머리 주석."""

    def deco(fn):
        if inspect.iscoroutinefunction(fn):
            raise TypeError(f"@pop_api는 동기 함수(def)만 받습니다: {fn.__qualname__}")
        sig = inspect.signature(fn)
        if "ctx" not in sig.parameters:
            raise TypeError(f"@pop_api 함수는 `ctx: PopCtx` 인자를 받아야 합니다: {fn.__qualname__}")
        params = []
        for p in sig.parameters.values():
            if p.name == "ctx":
                continue
            ann = p.annotation
            if isinstance(ann, str):  # `from __future__ import annotations`: 정의한 모듈에서 풀어 둔다(FastAPI가 다른 모듈에서 풀지 않게)
                try:
                    ann = eval(ann, fn.__globals__)  # noqa: S307
                except Exception:  # noqa: BLE001
                    pass
            params.append(p.replace(annotation=ann))
        params.append(inspect.Parameter("_pop_request", inspect.Parameter.KEYWORD_ONLY, annotation=Request))
        params.append(inspect.Parameter("_pop_response", inspect.Parameter.KEYWORD_ONLY, annotation=Response))

        @functools.wraps(fn)
        def wrapper(*args, _pop_request: Request, _pop_response: Response, **kwargs):
            return run_pop(_pop_request, _pop_response, lambda ctx: fn(*args, ctx=ctx, **kwargs), func_cd=func_cd,
                           program=program, action=action, need_session=need_session, allow_pin_change=allow_pin_change)

        wrapper.__signature__ = sig.replace(parameters=params, return_annotation=inspect.Signature.empty)
        wrapper.__annotations__ = {}
        wrapper.pop_api = {"func_cd": func_cd, "program": program, "need_session": need_session}
        return wrapper

    return deco


# ================================================================ 단말 등록 (7.4절, 5.6·5.35절)


def _new_enroll_code() -> str:
    return "".join(secrets.choice(ENROLL_ALPHABET) for _ in range(ENROLL_LEN))


def _norm_code(v: str | None) -> str:
    return "".join((v or "").split()).upper()


def term_issue_code(s: Session, term: SyPopTerminal) -> tuple[str, datetime]:
    """[등록 코드 발급]: 8자 코드를 `pop.enroll_code_valid_min`(30분) 유효로 만든다. 원문은 반환값으로 한 번만 나온다.
    사용 중인 단말에 다시 발급하면 그 코드로 활성화할 때 앞 단말 키가 무효가 된다(키오스크 교체)."""
    st = code_name(term.status)
    if st in ("정지", "폐기"):
        raise Conflict(f"{term.term_no}은(는) {st} 상태라 등록 코드를 발급할 수 없습니다.")
    raw = _new_enroll_code()
    while s.scalars(select(SyPopTerminal.term_seq).where(SyPopTerminal.enroll_code_hash == sha256_hex(raw))).first():
        raw = _new_enroll_code()  # 겹칠 일은 사실상 없지만 해시로 찾으므로 피한다
    exp = clock.now() + timedelta(minutes=max(env_int("pop.enroll_code_valid_min", 30, session=s), 1))
    term.enroll_code_hash, term.enroll_expires_at = sha256_hex(raw), exp
    s.flush()
    account_log(s, "단말등록", "단말", term.term_seq, {"term_no": term.term_no, "kind": "등록 코드 발급",
                                                     "expires_at": exp.isoformat()})
    return raw, exp


def enroll(s: Session, request: Request, response: Response, code_in: str) -> tuple[SyPopTerminal | None, AppError | None]:
    """P01-01 [등록]: 등록 코드 → 단말 키 발급(쿠키 `pop_term`). 한 IP에서 5번 틀리면 10분 막는다."""
    now = clock.now()
    ip = client_ip(request)
    unknown = code("1503", "단말미등록", session=s)
    fails = s.scalar(select(func.count()).select_from(SyPopLoginLog).where(
        SyPopLoginLog.client_ip == ip[:45], SyPopLoginLog.input_emp_no == ENROLL_MARK, SyPopLoginLog.result == unknown,
        SyPopLoginLog.attempt_at >= now - timedelta(minutes=ENROLL_BLOCK_MIN))) or 0
    if fails >= ENROLL_FAIL_LIMIT:
        _unknown_device(s, ip, input_emp_no=ENROLL_BLOCKED_MARK)
        return None, TooManyRequests(f"등록 코드를 {ENROLL_FAIL_LIMIT}번 틀려 {ENROLL_BLOCK_MIN}분 동안 등록할 수 없습니다.",
                                     code="enroll_blocked")
    raw_code = _norm_code(code_in)
    term = None
    if len(raw_code) == ENROLL_LEN:
        term = s.scalars(select(SyPopTerminal).where(SyPopTerminal.enroll_code_hash == sha256_hex(raw_code))).first()
    ok = (term is not None and term.enroll_expires_at is not None and now < term.enroll_expires_at
          and code_name(term.status) in ("등록대기", "사용"))
    if not ok:
        _unknown_device(s, ip, input_emp_no=ENROLL_MARK)
        left = max(ENROLL_FAIL_LIMIT - fails - 1, 0)
        msg = "등록 코드가 맞지 않거나 유효 시간이 지났습니다."
        msg += f" (남은 횟수 {left}번)" if left else f" {ENROLL_BLOCK_MIN}분 뒤에 다시 하십시오."
        return None, Invalid(msg, code="enroll_code_wrong")
    raw_key = new_token(32)  # 32바이트 난수
    days = max(env_int("pop.term_key_valid_days", 365, session=s), 1)
    old_key = term.term_key_hash
    term.term_key_hash = sha256_hex(raw_key)
    term.key_issued_at, term.key_expires_at = now, now + timedelta(days=days)
    term.enroll_code_hash, term.enroll_expires_at = None, None  # 한 번 쓰면 무효
    was = code_name(term.status)
    term.status = _st("사용", s)
    term.last_seen_at, term.last_ip = now, ip[:45]
    s.flush()
    if old_key:  # 키오스크 교체: 앞 키의 세션을 끝낸다
        pop_end_sessions(term_seq=term.term_seq, kind="강제", session=s)
    account_log(s, "단말등록", "단말", term.term_seq, {"term_no": term.term_no, "kind": "활성화", "status": [was, "사용"],
                                                     "replaced_key": bool(old_key)})
    _set_cookie(request, response, COOKIE_TERM, raw_key, expires_at=term.key_expires_at)
    return term, None


def _stop_like(s: Session, term: SyPopTerminal, new_status: str, kind: str, by: int | None, detail: dict) -> None:
    old = code_name(term.status)
    term.status = _st(new_status, s)
    term.enroll_code_hash, term.enroll_expires_at = None, None
    s.flush()
    pop_end_sessions(term_seq=term.term_seq, kind="단말정지", by=by, session=s)
    account_log(s, "단말정지", "단말", term.term_seq, {"term_no": term.term_no, "kind": kind, "status": [old, new_status], **detail})


def term_stop(s: Session, term: SyPopTerminal, *, by: int | None) -> None:
    """[정지]: 세션을 끝내고 로그인을 막는다(4.5절 사용·등록대기 → 정지)."""
    st = code_name(term.status)
    if st not in ("사용", "등록대기"):
        raise Conflict(f"{term.term_no}은(는) {st} 상태라 정지할 수 없습니다.")
    _stop_like(s, term, "정지", "정지", by, {})


def term_resume(s: Session, term: SyPopTerminal, *, by: int | None) -> str:
    """[정지 해제]: 정지 → 사용(키가 살아 있으면) 또는 등록대기(키가 없거나 만료). 바뀐 상태 이름."""
    if code_name(term.status) != "정지":
        raise Conflict(f"{term.term_no}은(는) 정지 상태가 아닙니다.")
    alive = term.term_key_hash and (term.key_expires_at is None or clock.now() < term.key_expires_at)
    new = "사용" if alive else "등록대기"
    term.status = _st(new, s)
    s.flush()
    account_log(s, "단말정지", "단말", term.term_seq, {"term_no": term.term_no, "kind": "정지 해제", "status": ["정지", new]})
    return new


def term_discard(s: Session, term: SyPopTerminal, *, by: int | None) -> None:
    """[폐기]: 되돌릴 수 없다. 단말 키 무효."""
    if code_name(term.status) == "폐기":
        raise Conflict(f"{term.term_no}은(는) 이미 폐기되었습니다.")
    term.term_key_hash = None
    _stop_like(s, term, "폐기", "폐기", by, {})


def term_change_crew(s: Session, term: SyPopTerminal, crew_seq: int, *, by: int | None) -> int:
    """작업반을 바꾸면 그 단말의 POP 세션이 끝난다(5.6절). 끝낸 세션 수."""
    old = term.crew_seq
    term.crew_seq = crew_seq
    n = pop_end_sessions(term_seq=term.term_seq, kind="단말정지", by=by, session=s)
    account_log(s, "단말정지", "단말", term.term_seq, {"term_no": term.term_no, "kind": "작업반 변경", "crew_seq": [old, crew_seq],
                                                     "ended_sessions": n})
    return n


# ================================================================ 머리 띠 (GET /terminal)


def worker_json(s: Session, w: MdWorker, *, other_crew: bool = False) -> dict:
    pin = s.get(SyWorkerPin, w.worker_seq)
    return {"worker_seq": w.worker_seq, "emp_no": w.emp_no, "name": w.worker_name, "funcs": funcs_of(s, w.worker_seq),
            "must_change_pin": pin is not None and code_name(pin.pin_type) == "임시", "other_crew": bool(other_crew)}


def terminal_view(s: Session, term_seq: int, *, worker_seq: int | None = None, other_crew: bool = False) -> dict:
    """`GET /api/v1/pop/terminal`의 본문(`백엔드-약속.md` 2절)."""
    now = clock.now()
    term = s.get(SyPopTerminal, term_seq)
    plant = s.get(MdPlant, term.plant_seq)
    crew = s.get(MdCrew, term.crew_seq)
    wc = s.get(MdWorkcenter, crew.wc_seq) if crew else None
    leader = s.get(MdWorker, crew.leader_worker_seq) if crew and crew.leader_worker_seq else None
    sh = None
    try:
        sh = shift_of(term.crew_seq, now, session=s)
    except Exception:  # noqa: BLE001
        log.warning("조업 계산 실패(단말 %s)", term.term_no, exc_info=True)
    day = sh["work_date"] if sh else now.date()
    shift = None
    if sh and sh.get("start_at"):
        shift = {"kind": sh["shift_kind"], "start_time": sh["start_at"].strftime("%H:%M"),
                 "elapsed_min": int(sh["elapsed_min"]), "label": sh["shift_kind"]}
    notice = {"unread": 0, "latest": None}
    try:
        from ..nt.services import nt_crew_unread

        u = nt_crew_unread(term.crew_seq, session=s)
        notice = {"unread": int(u.get("unread_cnt") or 0), "latest": (u.get("latest") or {}).get("text")}
    except Exception:  # noqa: BLE001  알림 엔진이 없어도 머리 띠는 그린다
        log.warning("작업반 알림을 읽지 못했습니다", exc_info=True)
    members = [m["worker_seq"] for m in crew_members(term.crew_seq, day, session=s)]
    ws = {w.worker_seq: w for w in s.scalars(select(MdWorker).where(MdWorker.worker_seq.in_(members or [-1])))}
    roster = [{"emp_no": ws[x].emp_no, "name": ws[x].worker_name} for x in members
              if x in ws and ws[x].pop_yn and not ws[x].erp_deleted]
    recent: list[dict] = []
    ok = code("1503", "성공", session=s)
    seen: set[int] = set()
    for wseq in s.scalars(select(SyPopLoginLog.worker_seq).where(SyPopLoginLog.term_seq == term.term_seq,
                                                                 SyPopLoginLog.result == ok)
                          .order_by(SyPopLoginLog.log_seq.desc()).limit(50)):
        if wseq is None or wseq in seen:
            continue
        seen.add(wseq)
        w = s.get(MdWorker, wseq)
        if w is not None:
            recent.append({"emp_no": w.emp_no, "name": w.worker_name})
        if len(recent) >= 3:
            break
    expire_days = None
    if term.key_expires_at is not None:
        expire_days = (term.key_expires_at.date() - now.date()).days
    worker = None
    if worker_seq is not None:
        w = s.get(MdWorker, worker_seq)
        worker = worker_json(s, w, other_crew=other_crew) if w else None
    return {
        "company_name": _company(s),
        "plant": {"plant_seq": plant.plant_seq, "plant_cd": plant.biz_unit_cd, "name": plant.plant_name},
        "crew": {"crew_seq": crew.crew_seq, "crew_cd": crew.crew_cd, "name": crew.crew_name,
                 "wc_name": wc.wc_name if wc else None, "leader_name": leader.worker_name if leader else None},
        "term": {"term_seq": term.term_seq, "term_no": term.term_no, "status": code_name(term.status),
                 "key_expire_days": expire_days},
        "today": day.isoformat(), "weekday": WEEKDAYS[day.weekday()], "shift": shift, "notice": notice,
        # 서버의 오늘·지금(`today`는 근무일이라 야간조에는 하루 어긋날 수 있다). 화면의 "오늘"·"지금"이 브라우저가 아니라 이 값을 따른다
        "server_today": now.date().isoformat(), "server_now": now.isoformat(),
        "idle_logout_min": max(env_int("pop.idle_logout_min", 5, session=s), 1),
        "worker": worker, "roster": roster, "recent": recent,
    }


# ================================================================ 로그인 (7.5절 순서 1~9)

LOGIN_ERRORS = {  # 1503 결과 → (오류 종류, code)
    "없는작업자": (Unauthenticated, "no_worker"),
    "POP권한없음": (Forbidden, "no_pop_auth"),
    "재직아님": (Forbidden, "not_employed"),
    "계약기간밖": (Forbidden, "out_of_contract"),
    "다른공장": (Forbidden, "other_plant"),
    "PIN잠김": (Forbidden, "pin_locked"),
    "PIN오류": (Unauthenticated, "pin_wrong"),
}
LOGIN_MESSAGES = {
    "없는작업자": "등록되지 않은 사번입니다.",
    "POP권한없음": "POP을 쓸 수 있는 작업자가 아닙니다. 생산관리에 문의하십시오.",
    "재직아님": "재직 중인 작업자가 아닙니다.",
    "계약기간밖": "계약기간이 아닙니다.",
    "다른공장": "이 공장의 단말에는 로그인할 수 없습니다.",
    "PIN잠김": "PIN이 잠겼습니다. 반장이나 생산관리에게 해제를 요청하십시오.",
}


def _pin_fail_message(s: Session, locked: bool, remaining: int) -> str:
    if locked:
        return f"PIN을 {pins.pin_fail_limit(session=s)}번 틀려 잠겼습니다. 반장이나 생산관리에게 해제를 요청하십시오."
    return f"PIN이 맞지 않습니다. (남은 횟수 {remaining}번)"


def pop_login(s: Session, request: Request, response: Response, *, emp_no: str, pin: str,
              confirm_other_crew: bool = False) -> tuple[dict | None, AppError | None]:
    """7.5절 순서 1~9. 실패도 기록(`sy_pop_login_log`)하고 오류는 돌려준다(PIN 실패 횟수와 기록을 커밋한 뒤 부른 쪽이 던진다)."""
    now = clock.now()
    ip = client_ip(request)
    emp_no = (emp_no or "").strip()
    term, err = check_terminal(s, request, now=now, input_emp_no=emp_no, log_stopped=True)  # 1
    if err is not None:
        return None, err

    def fail(result: str, w: MdWorker | None = None, message: str | None = None, cd: str | None = None, **extra):
        _login_log(s, ip=ip, result=result, term=term, input_emp_no=emp_no, worker_seq=w.worker_seq if w else None)
        cls, default_cd = LOGIN_ERRORS[result]
        return None, cls(message or LOGIN_MESSAGES[result], code=cd or default_cd, result=result, **extra)

    w = s.scalars(select(MdWorker).where(MdWorker.emp_no == emp_no)).first() if emp_no else None
    if w is None or w.erp_deleted:  # 2
        return fail("없는작업자")
    if not w.pop_yn or not any(g.pop_group for g in effective_groups(w.worker_seq, session=s)) \
            or not has_func(w.worker_seq, FUNC_LOGIN, session=s):  # 3
        return fail("POP권한없음", w)
    bad = _worker_ok(w, now.date())  # 4
    if bad in ("재직아님", "계약기간밖"):
        return fail(bad, w)
    if term.plant_seq not in data_scope(w.worker_seq, "공장", session=s)["read"]:  # 5
        return fail("다른공장", w)
    row = s.get(SyWorkerPin, w.worker_seq)
    if row is None:
        return fail("PIN오류", w, "PIN이 발급되지 않았습니다. 반장이나 생산관리에게 발급을 요청하십시오.", "no_pin")
    if row.locked_at is not None:  # 6
        return fail("PIN잠김", w)
    if not pins.verify_pin(row.pin_hash, pin or ""):  # 7
        locked, remaining = pins.register_pin_fail(w.worker_seq, session=s)
        return fail("PIN오류", w, _pin_fail_message(s, locked, remaining), "pin_locked" if locked else "pin_wrong",
                    remaining=remaining)
    pins.reset_pin_fail(w.worker_seq, session=s)
    crew = s.get(MdCrew, term.crew_seq)
    other = w.worker_seq not in roster_seqs(s, term.crew_seq, work_date_of(s, term.crew_seq, now))  # 8
    if other:
        if not env_bool("pop.allow_other_crew", True, session=s):
            return fail("POP권한없음", w, f"{crew.crew_cd} 작업반 단말에는 다른 작업반 작업자가 로그인할 수 없습니다.",
                        "other_crew_denied")
        if not confirm_other_crew:
            return {"next": "confirm_other_crew",
                    "message": f"{crew.crew_cd} 단말입니다. 지원 작업으로 로그인합니까?"}, None
    # 9 교대: 같은 작업자의 다른 단말 세션과 이 단말의 앞 작업자 세션
    pop_end_sessions(worker_seq=w.worker_seq, term_seq=term.term_seq, kind="교대", session=s)
    raw = new_token(32)
    h = sha256_hex(raw)
    s.add(SyPopSession(pop_session_hash=h, term_seq=term.term_seq, worker_seq=w.worker_seq, login_at=now,
                       last_input_at=now, other_crew=other))
    s.flush()
    _login_log(s, ip=ip, result="성공", term=term, input_emp_no=emp_no, worker_seq=w.worker_seq, other_crew=other,
               session_hash=h)
    _set_cookie(request, response, COOKIE_SESS, raw)
    wj = worker_json(s, w, other_crew=other)
    return {"next": "pin_change" if wj["must_change_pin"] else "done", "worker": wj}, None


def pop_logout(ctx: PopCtx, reason: str | None) -> dict:
    """로그아웃: `manual` → `사용자`, `idle` → `자동(무입력)`. 세션이 없어도 쿠키를 지운다."""
    if ctx.pop_session:
        row = ctx.session.get(SyPopSession, ctx.pop_session)
        if row is not None:
            _end_rows(ctx.session, [row], "자동(무입력)" if reason == "idle" else "사용자", None)
    if ctx.request is not None and ctx.response is not None:
        _clear_cookie(ctx.request, ctx.response, COOKIE_SESS)
    return {"message": "로그아웃했습니다."}


def pop_change_pin(ctx: PopCtx, current_pin: str, new_pin: str) -> dict:
    """P01-03: 현재 PIN이 틀리면 로그인과 같은 실패 횟수에 센다. 바꾸면 `인증`."""
    s = ctx.session
    wseq = ctx.require_worker()
    try:
        pins.change_pin(wseq, current_pin or "", new_pin or "", session=s)
    except pins.PinMismatch:
        locked, remaining = pins.register_pin_fail(wseq, session=s)
        ctx.keep_writes()
        raise Invalid(_pin_fail_message(s, locked, remaining).replace("PIN이", "현재 PIN이", 1),
                      code="pin_locked" if locked else "pin_wrong", remaining=remaining) from None
    return {"message": "PIN을 바꿨습니다."}


# ================================================================ 반장 확인 (9.5절)


def _b64(d: bytes) -> str:
    return base64.urlsafe_b64encode(d).decode("ascii").rstrip("=")


def _unb64(t: str) -> bytes:
    return base64.urlsafe_b64decode(t + "=" * (-len(t) % 4))


def make_confirm_token(*, foreman: int, func_cd: str, term_seq: int, worker_seq: int | None, ref: str | None,
                       minutes: int = FOREMAN_TOKEN_MIN) -> tuple[str, datetime]:
    exp = clock.now() + timedelta(minutes=minutes)
    body = _b64(json.dumps({"f": foreman, "c": func_cd, "t": term_seq, "w": worker_seq or 0, "r": ref or "",
                            "e": exp.strftime("%Y-%m-%dT%H:%M:%S")}, separators=(",", ":")).encode())
    return f"{body}.{hmac_hex(cfg().secret_key, 'pop-foreman:' + body)}", exp


def foreman_verify(token: str | None, func_cd: str, *, ref: str | None = None, term_seq: int | None = None,
                   worker_seq: int | None = None, session: Session | None = None) -> int | None:
    """반장 확인 토큰을 검증한다. 맞으면 확인한 반장의 worker_seq, 아니면 None.

    서명·수명(10분)·기능코드가 맞아야 하고, 단말과 로그인한 작업자는 지금 POP 요청(`pop_ctx()`)과 같아야 한다(밖에서 부르면
    `term_seq`·`worker_seq`를 넘긴다). `ref`를 주면 토큰을 받을 때 넘긴 `ref`와 같아야 한다. 반장이 지금도 그 기능을 가졌는지 다시 본다.
    """
    if not token or "." not in token:
        return None
    body, _, sig = token.rpartition(".")
    if not same(sig, hmac_hex(cfg().secret_key, "pop-foreman:" + body)):
        return None
    try:
        d = json.loads(_unb64(body))
        exp = datetime.strptime(d["e"], "%Y-%m-%dT%H:%M:%S")
    except Exception:  # noqa: BLE001
        return None
    if clock.now() >= exp or d.get("c") != func_cd:
        return None
    pc = pop_ctx()
    if term_seq is None and pc is not None:
        term_seq = pc.term_seq
    if worker_seq is None and pc is not None:
        worker_seq = pc.worker_seq
    if term_seq is not None and d.get("t") != term_seq:
        return None
    if worker_seq is not None and int(d.get("w") or 0) != int(worker_seq or 0):
        return None
    if ref is not None and str(d.get("r") or "") != str(ref):
        return None
    s = session if session is not None else (current_session() if has_current_session() else None)
    if s is not None and not has_func(int(d["f"]), func_cd, session=s):
        return None
    return int(d["f"])


def foreman_confirm(ctx: PopCtx, *, emp_no: str, pin: str, func_cd: str, crew_seq: int | None = None,
                    ref: str | None = None) -> dict:
    """`POST /api/v1/pop/auth/foreman-confirm`의 처리. `{ok, worker_seq, reason, confirm_token, expires_at}`.
    업무상 거절은 200 `ok: false`이고 `reason`이 문구다. PIN 실패는 로그인과 같은 횟수에 센다."""
    s = ctx.session

    def no(reason: str, wseq: int | None = None) -> dict:
        return {"ok": False, "worker_seq": wseq, "reason": reason, "confirm_token": None}

    f = s.scalars(select(SyFunc).where(SyFunc.func_cd == func_cd)).first() if func_cd else None
    if f is None:
        return no("확인할 기능을 알 수 없습니다.")
    if func_cd in NEED_VIEWER_FUNCS and ctx.worker_seq is None:
        raise _login_required()
    if crew_seq not in (None, "", ctx.crew_seq):
        return no(f"단말 작업반({ctx.crew_cd}) 밖의 확인은 할 수 없습니다.")
    w = s.scalars(select(MdWorker).where(MdWorker.emp_no == (emp_no or "").strip())).first() if emp_no else None
    if w is None or w.erp_deleted:
        return no("등록되지 않은 사번입니다.")
    bad = _worker_ok(w, ctx.now.date() if ctx.now else clock.today())
    if bad in ("재직아님", "계약기간밖"):
        return no("재직 중이 아니거나 계약기간 밖의 사람입니다.", w.worker_seq)
    row = s.get(SyWorkerPin, w.worker_seq)
    if row is None:
        return no("PIN이 발급되지 않은 사람입니다.", w.worker_seq)
    if row.locked_at is not None:
        return no("PIN이 잠겼습니다.", w.worker_seq)
    if not pins.verify_pin(row.pin_hash, pin or ""):
        locked, remaining = pins.register_pin_fail(w.worker_seq, session=s)
        return no(_pin_fail_message(s, locked, remaining), w.worker_seq)
    pins.reset_pin_fail(w.worker_seq, session=s)
    if not has_func(w.worker_seq, func_cd, session=s):
        return no(f"'{f.func_name}' 기능 권한이 없는 사람입니다.", w.worker_seq)
    crew = s.get(MdCrew, ctx.crew_seq)
    in_crew = (crew is not None and crew.leader_worker_seq == w.worker_seq) or \
        w.worker_seq in roster_seqs(s, ctx.crew_seq, work_date_of(s, ctx.crew_seq, ctx.now or clock.now()))
    if not in_crew:
        return no(f"단말 작업반({ctx.crew_cd})의 반장이나 명단에 있는 사람이 아닙니다.", w.worker_seq)
    token, exp = make_confirm_token(foreman=w.worker_seq, func_cd=func_cd, term_seq=ctx.term_seq,
                                    worker_seq=ctx.worker_seq, ref=ref)
    return {"ok": True, "worker_seq": w.worker_seq, "emp_no": w.emp_no, "name": w.worker_name, "reason": None,
            "confirm_token": token, "expires_at": exp}


def _extract_verifier(token: str, rev_seq: int, worker_seq: int) -> int | None:
    """`doc_services.EXTRACT_TOKEN_VERIFIER`: 발췌본 반장 확인(7.10절). ref = 개정 키."""
    return foreman_verify(token, FUNC_EXTRACT, ref=str(rev_seq), worker_seq=worker_seq)


doc_services.EXTRACT_TOKEN_VERIFIER = _extract_verifier


# ================================================================ 반장의 PIN 잠금 해제 (7.5절 "잠금 해제")


def own_crews(s: Session, worker_seq: int, day) -> set[int]:
    """반장이 맡거나 명단에 있는 작업반(그날)."""
    out = set(s.scalars(select(MdCrew.crew_seq).where(MdCrew.leader_worker_seq == worker_seq, MdCrew.use_yn == True)))  # noqa: E712
    out |= set(s.scalars(select(MdCrewMember.crew_seq).where(
        MdCrewMember.worker_seq == worker_seq, MdCrewMember.from_date <= day,
        (MdCrewMember.to_date.is_(None)) | (MdCrewMember.to_date >= day))))
    return out


def own_roster(s: Session, worker_seq: int, day) -> set[int]:
    out: set[int] = set()
    for c in own_crews(s, worker_seq, day):
        out |= roster_seqs(s, c, day)
    out.discard(worker_seq)
    return out


def pin_locked_list(ctx: PopCtx) -> list[dict]:
    s = ctx.session
    day = work_date_of(s, ctx.crew_seq, ctx.now or clock.now())
    seqs = own_roster(s, ctx.require_worker(), day)
    out = []
    for p in s.scalars(select(SyWorkerPin).where(SyWorkerPin.worker_seq.in_(seqs or [-1]), SyWorkerPin.locked_at.is_not(None))
                       .order_by(SyWorkerPin.locked_at.desc())):
        w = s.get(MdWorker, p.worker_seq)
        if w is not None:
            out.append({"worker_seq": w.worker_seq, "emp_no": w.emp_no, "name": w.worker_name, "locked_at": p.locked_at,
                        "fail_count": int(p.fail_count or 0)})
    return out


def pin_unlock_by_foreman(ctx: PopCtx, *, emp_no: str, pin: str) -> dict:
    """POP [PIN 잠금 해제]: 로그인한 반장(`POP.PIN.UNLOCK`)이 대상 작업자를 고르고 자기 PIN을 넣는다. 자기 작업반 명단만.
    반장 PIN 실패는 로그인과 같은 횟수에 센다. 계정 변경 기록(`PIN잠금해제`)에 반장을 남긴다."""
    s = ctx.session
    me = ctx.require_worker()
    mine = s.get(SyWorkerPin, me)
    if mine is None or mine.locked_at is not None or not pins.verify_pin(mine.pin_hash, pin or ""):
        if mine is not None and mine.locked_at is None:
            locked, remaining = pins.register_pin_fail(me, session=s)
            ctx.keep_writes()
            raise Invalid(_pin_fail_message(s, locked, remaining), code="pin_locked" if locked else "pin_wrong",
                          remaining=remaining)
        raise Forbidden("반장의 PIN을 확인할 수 없습니다.", code="pin_locked")
    pins.reset_pin_fail(me, session=s)
    t = s.scalars(select(MdWorker).where(MdWorker.emp_no == (emp_no or "").strip())).first() if emp_no else None
    if t is None or t.erp_deleted:
        raise NotFound("등록되지 않은 사번입니다.")
    day = work_date_of(s, ctx.crew_seq, ctx.now or clock.now())
    if t.worker_seq not in own_roster(s, me, day):
        ctx.keep_writes()
        raise Forbidden(f"{t.worker_name}은(는) 자기 작업반 명단의 작업자가 아닙니다.")
    row = s.get(SyWorkerPin, t.worker_seq)
    if row is None:
        raise Conflict(f"{t.worker_name}은(는) PIN이 없습니다.")
    if row.locked_at is None and not row.fail_count:
        raise Conflict(f"{t.worker_name}의 PIN은 잠기지 않았습니다.")
    pins.unlock_pin(t.worker_seq, user_of_worker(me, session=s), by_worker_seq=me, session=s)
    return {"message": f"{t.worker_name}의 PIN 잠금을 풀었습니다.", "worker_seq": t.worker_seq}
