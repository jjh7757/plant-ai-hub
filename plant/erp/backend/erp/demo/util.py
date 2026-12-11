"""시연 seed 공용 도우미 (시연 1이 만들고 2·3이 쓴다).

시연 seed의 원칙은 "표에 직접 INSERT하지 않고 화면이 부르는 처리를 그 사람의 문맥으로 부른다"이다. 이 파일은 그 처리를 부르는 틀이다.

| 도우미 | 하는 일 |
|---|---|
| `dt("2026-03-09 09:52")` | 글을 시각으로 |
| `as_user(s, "150012", at)` | 시계를 `at`으로 얼리고 그 사람의 문맥(작성자·변경 이력의 작업자)으로 연다. `Principal`을 돌려준다 |
| `screen_save`·`screen_action`·`screen_query` | 화면 라우터가 하는 일(권한·값 변환·필수 검사)을 지나 화면 클래스의 `save`·`action_*`·`query`를 부른다. 커밋하지 않는다 |
| `receive(s, "IF-PMS-04", 본문, at=…)` | 다른 시스템이 보낸 통지를 수신 처리 함수(`@if_endpoint`)로 받는다. 연동 기록(`if_log`)도 남긴다. 상대가 실제로 보낸 같은 통지가 견본(`peer.py`)에 있으면 그 본문으로 받는다 |
| `set_next_no(s, 규칙, 날짜, 다음순번)` | 채번 현재값을 맞춘다(번호를 문서에 직접 쓰지 않고 다음 번호가 그 값이 되게) |
| `mark_outbox_sent(s)` | 그때까지 쌓인 송신 대기 건을 과거에 이미 나간 것(`성공`)으로 닫는다 |
| `wbs_key(프로젝트번호, WBS번호)` | 시연 프로젝트의 WBS 작업 키(대조 문서 3.3절 규칙) |
| `emp_by_no`·`user_by_no`·`cust_by`·`item_by_no`·`dept_by_cd` | 사번·코드로 찾기 |
| `fake_peer(s, "PMS", handler)` | 상대 시스템이 응답하는 것처럼 보냄 계정과 전송을 임시로 바꾼다(동기 호출이 있는 처리용). 나올 때 원래대로 |
"""

from __future__ import annotations

import json
import uuid
from contextlib import ExitStack, contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.codes import code, code_name
from plant_common.db.engine import bind_session
from plant_common.errors import Forbidden, NotFound
from plant_common.integration import accounts, inbound
from plant_common.integration import outbox as ifoutbox
from plant_common.integration.iflog import body_for_log, payload_grade, result_value, write_if_log
from plant_common.numbering import render
from plant_common.screen import REGISTRY, ScreenApi, ScreenContext
from plant_common.system import cfg
from plant_common.web.principal import Principal

from ..modules.da.models import DaCust, DaDept, DaItem
from ..modules.hr.models import HrEmp
from ..modules.ifm.models import IfAccount, IfOutbox
from ..modules.sy.models import SyUser
from ..modules.sy.services import ErpAuthProvider, is_admin_user, user_group_seqs
from . import peer

_PROVIDER = ErpAuthProvider()
_API = ScreenApi(database=None, session_auth=None, provider=_PROVIDER)  # 값 변환·필수 검사만 쓴다(DB·세션은 쓰지 않는다)


# ---------------------------------------------------------------- 시각

def dt(text: str) -> datetime:
    """`2026-03-09 09:52`·`2026-03-09 09:52:31`·`2026-03-09`(0시)를 시각으로."""
    t = text.strip().replace("T", " ")
    if len(t) == 10:
        t += " 00:00:00"
    elif len(t) == 16:
        t += ":00"
    return datetime.fromisoformat(t)


def d(text: str) -> date:
    return date.fromisoformat(text)


# ---------------------------------------------------------------- 찾기

def user_by_no(s: Session, who: str) -> SyUser:
    """사번(= 사용자ID) 또는 `admin`으로 사용자를 찾는다."""
    u = s.scalars(select(SyUser).where(SyUser.user_id == who, SyUser.is_deleted == False)).first()  # noqa: E712
    if u is None:
        raise LookupError(f"시연 사용자 '{who}'가 없습니다.")
    return u


def emp_by_no(s: Session, emp_no: str) -> HrEmp:
    e = s.scalars(select(HrEmp).where(HrEmp.emp_no == emp_no)).first()
    if e is None:
        raise LookupError(f"시연 사원 '{emp_no}'가 없습니다.")
    return e


def dept_by_cd(s: Session, dept_cd: str) -> DaDept:
    r = s.scalars(select(DaDept).where(DaDept.dept_cd == dept_cd)).first()
    if r is None:
        raise LookupError(f"부서 '{dept_cd}'가 없습니다.")
    return r


def cust_by(s: Session, key: str) -> DaCust:
    """거래처 코드(`C00001`) 또는 이름으로 찾는다."""
    r = s.scalars(select(DaCust).where((DaCust.cust_cd == key) | (DaCust.cust_name == key))).first()
    if r is None:
        raise LookupError(f"거래처 '{key}'가 없습니다.")
    return r


def item_by_no(s: Session, item_no: str) -> DaItem:
    r = s.scalars(select(DaItem).where(DaItem.item_no == item_no)).first()
    if r is None:
        raise LookupError(f"품목 '{item_no}'가 없습니다.")
    return r


def wbs_key(pjt_no: str, wbs_no: str) -> str:
    """시연 프로젝트의 WBS 작업 키(대조 문서 3.3절). PMS가 IF-PMS-04로 보내는 키와 같다."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"plant-demo/{pjt_no}/{wbs_no}"))


# ---------------------------------------------------------------- 사람의 문맥

def principal_of(s: Session, u: SyUser) -> Principal:
    """로그인했을 때 `load_principal`이 만드는 것과 같은 `Principal`(세션 없이)."""
    emp = s.get(HrEmp, u.emp_seq) if u.emp_seq else None
    return Principal(user_seq=u.user_seq, user_id=u.user_id, user_name=emp.emp_name if emp else u.user_id,
                     company_seq=u.company_seq, emp_seq=u.emp_seq, emp_no=emp.emp_no if emp else None,
                     biz_unit_seq=emp.biz_unit_seq if emp else None, dept_seq=emp.dept_seq if emp else None,
                     is_admin=is_admin_user(s, u.user_seq), is_ext=code_name(u.user_kind) == "외부사원",
                     group_seqs=tuple(user_group_seqs(s, u.user_seq)))


@contextmanager
def as_user(s: Session, who: str, at: datetime | str | None = None):
    """그 사람이 `at`에 한 일로 만든다: 시계를 얼리고, 작성자·변경 이력의 작업자를 그 사람으로 하고, 세션을 묶는다."""
    u = user_by_no(s, who)
    p = principal_of(s, u)
    with ExitStack() as st:
        if at is not None:
            st.enter_context(clock.freeze(dt(at) if isinstance(at, str) else at))
        st.enter_context(ctxmod.use(user_seq=u.user_seq, company_seq=u.company_seq, actor_kind="user",
                                    actor_label=p.user_name or p.user_id))
        st.enter_context(bind_session(s))
        yield p


@contextmanager
def at_time(at: datetime | str):
    """사람이 아니라 시스템이 한 일(연동 처리 등)의 시각만 얼린다."""
    with clock.freeze(dt(at) if isinstance(at, str) else at):
        yield


# ---------------------------------------------------------------- 화면을 부르기 (라우터와 같은 검사)

def _scr(program_id: str):
    scr = REGISTRY.get(program_id)
    if scr is None:
        raise NotFound(f"화면 {program_id}가 등록되지 않았습니다.")
    return scr


def _run(s: Session, p: Principal, program_id: str, fn):
    scr = _scr(program_id)
    prog_seq = _PROVIDER.program_seq(s, program_id)
    # 낙관적 잠금(`check_updated_at`)은 "이 트랜잭션이 처음 본 값"을 세션에 담아 둔다. 시연 seed는 요청 여럿이 한 세션이므로
    # 요청마다 비운다(실제는 요청마다 트랜잭션이 따로다).
    s.info.pop("_plant_orig_updated_at", None)
    with ctxmod.use(program_id=program_id, program_seq=prog_seq, user_seq=p.user_seq, company_seq=p.company_seq,
                    actor_kind="user", actor_label=p.user_name or p.user_id):
        auth = _PROVIDER.screen_auth(s, p, program_id)
        if not auth.can_read:
            raise Forbidden(f"'{scr.name}' 화면의 권한이 없습니다. (사용자 {p.user_id})")
        ctx = ScreenContext(session=s, user=p, auth=auth, screen=scr, program_seq=prog_seq)
        return fn(scr, ctx)


def screen_query(s: Session, p: Principal, program_id: str, cond: dict | None = None, key: dict | None = None) -> dict:
    """조회(화면 응답 그대로. 코드 이름 채우기·금액 가림은 하지 않는다)."""
    def fn(scr, ctx):
        c = _API.parse_cond(scr, cond)
        return scr.query(ctx, c, key or None)

    return _run(s, p, program_id, fn)


def screen_save(s: Session, p: Principal, program_id: str, head: dict | None = None, sheets: dict | None = None) -> dict:
    """저장 버튼. 값 변환·필수 검사는 라우터와 같다. `{"key":…, "message":…}`."""
    def fn(scr, ctx):
        ctx.require_rw()
        h, sh = _API.parse_save(scr, head, sheets, ctx.auth)
        return scr.save(ctx, h, sh) or {}

    return _run(s, p, program_id, fn)


def screen_action(s: Session, p: Principal, program_id: str, action_id: str, *, key: dict | None = None,
                  rows: list[dict] | None = None, params: dict | None = None, head: dict | None = None,
                  sheets: dict | None = None, cond: dict | None = None) -> dict:
    """처리 버튼. `send`가 있는 버튼은 `cond`·`head`·`sheets`를 같이 보낸다(라우터와 같은 값 변환)."""
    def fn(scr, ctx):
        act = next((a for a in scr.actions if a.id == action_id), None)
        handler = scr.action(action_id)
        if act is None or handler is None:
            raise NotFound(f"'{action_id}' 버튼이 없습니다.")
        if act.need == "rw":
            ctx.require_rw()
        if act.action_cd and not _PROVIDER.action_allowed(s, p, act.action_cd):
            raise Forbidden(f"'{act.label}' 버튼의 권한이 없습니다.")
        from plant_common.errors import Errors
        from plant_common.screen import required_errors

        prm = dict(params or {})
        if act.params:
            errs = Errors()
            prm = _API._parse_block(act.params, prm, "params", None, errs)
            required_errors(act.params, prm, "params", None, errs)
            errs.raise_if_any()
        if act.send:
            body = {"cond": cond, "head": head, "sheets": sheets}
            ctx.cond, ctx.head, ctx.sheets = _API.parse_sent(scr, act.send, body, ctx.auth)
        return handler(ctx, key or None, list(rows or []), prm) or {}

    return _run(s, p, program_id, fn)


# ---------------------------------------------------------------- 연동 수신

RECEIVED: list[dict] = []
"""이번 시연 seed가 받은 통지의 기록(`run_all`이 시작할 때 비운다): `{if_no, at, key, payload(받은 본문), own(단계 파일이 지은 본문), from_fixture}`.
`tests/demo/test_peer_fixture.py`가 견본의 통지가 모두 받아졌는지 보는 데 쓴다."""


def _at_of(at) -> datetime | None:
    return dt(at) if isinstance(at, str) else at


def receive(s: Session, if_no: str, payload: Any, *, account_id: str, at: datetime | str | None = None,
            path_params: dict | None = None, path: str | None = None) -> inbound.InboundResult:
    """다른 시스템이 보낸 통지를 수신 처리 함수로 받는다. 서명·계정 확인은 건너뛰고(상대 시스템이 이미 보냈다고 본다)
    받는 처리와 연동 기록(`if_log`)은 실제 수신과 같다. 업무 거절(`AppError`)은 그대로 올린다.

    상대 시스템이 **실제로 보낸** 같은 통지(연동 키·순번이 같은 것)가 견본(`peer.py`)에 있으면 `payload`(단계 파일이 지은 본문)는 키와 받는 시각을
    정하는 데만 쓰이고 견본의 본문을 받는다. 견본에 없는 통지(상대가 만들지 않은 것)는 `payload` 그대로 받는다."""
    own = payload
    fx = peer.find(if_no, payload)
    if fx is not None:
        payload = peer.pick(if_no, payload)
    RECEIVED.append({"if_no": if_no, "at": _at_of(at), "key": peer.key_of(if_no, payload), "payload": payload, "own": own,
                     "from_fixture": fx is not None})
    # 주소가 둘인 인터페이스(IF-MES-05 `material-ids`·`prod-in-targets`, IF-MES-07 `inspections`·`ncrs`)는 `path`(`/erp/...`)로 가린다
    ep = inbound.ENDPOINTS.get(("POST", path)) if path else inbound.BY_IF.get(if_no)
    if ep is None:
        raise NotFound(f"{if_no}의 수신 처리가 등록되지 않았습니다.")
    started = clock.now_ms() if at is None else dt(at) if isinstance(at, str) else at
    with ExitStack() as st:
        if at is not None:
            st.enter_context(clock.freeze(started))
        st.enter_context(ctxmod.use(user_seq=None, actor_kind="if", actor_label=f"연동:{account_id}"))
        st.enter_context(bind_session(s))
        req = inbound.InboundRequest(session=s, if_no=if_no, account_id=account_id, request_id=str(uuid.uuid4()),
                                     payload=payload, path_params=dict(path_params or {}))
        try:
            out = ep.fn(req)
        except inbound.HoldInbound as h:
            out = h
        if isinstance(out, inbound.HoldInbound):
            # 보류(받는 처리가 지금은 처리할 수 없다고 한 것). 실제 수신은 송신 대기열에 `보류` 행을 남기지만 시연 seed는 남기지 않는다(보류가 필요한 시연은 없다).
            # 이유는 결과의 `extra["hold_reason"]`로 알린다.
            res = inbound.InboundResult(held=1, if_key=out.if_key, extra={"hold_reason": out.reason})
        else:
            res = out if isinstance(out, inbound.InboundResult) else inbound.InboundResult(processed=1)
        key = res.if_key or (ep.key_of(payload) if ep.key_of else None)
        grade = max(payload_grade(payload), res.sec_grade) if isinstance(res.sec_grade, int) else payload_grade(payload)
        text, summarized = body_for_log(if_no, key, payload, grade)
        acct = accounts.find_account(s, account_id, "받음")
        write_if_log(session=s, direction=accounts.direction_code("받음"), if_no=if_no,
                     peer_system=cfg().b("if_account").get(acct, "peer_system") if acct is not None else None,
                     if_key=key, request_id=req.request_id, account_id=account_id, started_at=started,
                     http_status=200, agent_result=result_value("성공"), agent_detail="서명 확인(시연 seed)",
                     erp_result=result_value("경고" if res.warnings else "성공"),
                     erp_detail=f"보류: {res.extra['hold_reason']}" if res.held else None,
                     warn_detail="; ".join(res.warnings) or None, body=text, body_is_summary=summarized)
        s.flush()
    return res


# ---------------------------------------------------------------- 채번·대기열

def set_next_no(s: Session, rule_cd: str, base_date: date, next_serial: int, *, c: int | None = None,
                d: int | None = None, e: int | None = None) -> None:
    """채번 현재값을 맞춘다: 그 규칙·기준일·단위의 **다음 번호의 일련번호**가 `next_serial`이 되게 한다.
    줄일 수는 없다(이미 낸 번호와 겹치므로). 번호는 문서에 직접 쓰지 않고 이 값을 맞춘 뒤 문서를 만든다."""
    rb, sb = cfg().b("ext_key_rule"), cfg().b("ext_key_seq")
    rule = s.scalars(select(rb.model).where(rb.col("rule_cd") == rule_cd)).first()
    if rule is None:
        raise LookupError(f"채번 규칙 '{rule_cd}'이 없습니다.")
    stem, unit_key, _ = render(rule, base_date, {"C": c, "D": d, "E": e}, s)
    rule_seq = rb.get(rule, "rule_seq")
    cur = s.scalars(select(sb.model).where(sb.col("rule_seq") == rule_seq).where(sb.col("stem") == stem)
                    .where(sb.col("unit_key") == unit_key).with_for_update()).first()
    want = next_serial - 1
    if cur is None:
        s.add(sb.new(rule_seq=rule_seq, stem=stem, unit_key=unit_key, last_serial=want, updated_at=clock.now()))
    else:
        if sb.get(cur, "last_serial") > want:
            raise ValueError(f"{rule_cd} {stem}의 채번이 이미 {sb.get(cur, 'last_serial')}까지 갔습니다(요청 다음 순번 {next_serial}).")
        sb.set(cur, "last_serial", want)
        sb.set(cur, "updated_at", clock.now())
    s.flush()


class _SentOk:
    """`mark_outbox_sent`가 응답 처리(`on_response`)에 넘기는 "상대가 200으로 받았다"는 응답."""

    ok, status, retryable, body, request_id, elapsed_ms = True, 200, False, {"result": "ok"}, None, 0


def mark_outbox_sent(s: Session, *, delay: timedelta | None = None, only: tuple[str, ...] | None = None) -> int:
    """그때까지 쌓인 송신 대기 건(`대기`)을 과거에 이미 나간 것(`성공`)으로 닫는다. 보낸 시각 = 만든 시각(+`delay`).
    본문(payload)은 그대로 둔다. `only`가 있으면 그 연동 번호만. 닫은 건수를 돌려준다.

    송신 대기열 모델에는 비고 칸이 없어 "시연 seed"라는 표시는 남기지 않는다. 시연 seed가 닫은 건은 `last_error`가 비어 있고
    `try_count`가 1인 `성공` 건이다."""
    wait = code("1010", "대기", session=s)
    ok = code("1010", "성공", session=s)
    q = select(IfOutbox).where(IfOutbox.state == wait, IfOutbox.direction == accounts.direction_code("보냄"))
    if only:
        q = q.where(IfOutbox.if_no.in_(only))
    n = 0
    for row in s.scalars(q):
        sent = (row.created_at or clock.now()) + (delay or timedelta(0))
        row.state, row.try_count, row.last_try_at, row.done_at, row.last_error = ok, 1, sent, sent, None
        # 상대가 200으로 받았을 때 송신 작업이 하는 뒤처리도 그대로 한다(예: 작업지시의 MES전송상태 `미전송` → `수신확인`).
        # 이것을 빼면 대기열은 `성공`인데 원천 문서는 보내기 전 상태로 남는다.
        route = ifoutbox.ROUTES.get(row.if_no)
        if route is not None and route.on_response:
            with clock.freeze(sent):
                route.on_response(s, row, _SentOk())
        n += 1
    s.flush()
    return n


@contextmanager
def fake_peer(s: Session, peer: str, handler=None):
    """동기 호출(예: 프로젝트 완료처리의 IF-PMS-03)이 있는 처리를 위해 상대 시스템이 응답하는 것처럼 만든다.

    보냄 계정(`erp-to-…`)에 임시 주소·인증키를 넣고 전송 계층을 가짜(`httpx.MockTransport`)로 바꾼다. 블록을 나오면
    계정의 모든 칸과 전송 계층을 원래대로 되돌린다(시연 DB에 가짜 키가 남지 않는다). 응답은 `handler(request)`, 없으면 200 `ok`.
    """
    import httpx

    from plant_common.integration import client as ifclient

    rows = s.scalars(select(IfAccount).where(IfAccount.peer_system == code("1024", peer),
                                             IfAccount.direction == accounts.direction_code("보냄"))).all()
    if not rows:
        raise LookupError(f"{peer}로 보내는 연동 계정이 없습니다.")
    acct = rows[0]
    cols = [c.key for c in sa_inspect(IfAccount).column_attrs]
    saved = {k: getattr(acct, k) for k in cols}
    acct.base_url = f"http://{peer.lower()}.demo.invalid"
    accounts.input_key(acct, "demo-peer-key-0123456789abcdef")
    s.flush()

    def _default(req):
        return httpx.Response(200, json={"result": "ok", "processed": 1, "errors": [], "warnings": []})

    ifclient.set_transport(httpx.MockTransport(handler or _default))
    try:
        yield acct
    finally:
        ifclient.set_transport(None)
        for k, v in saved.items():
            setattr(acct, k, v)
        s.flush()


def dec(v) -> Decimal:
    return Decimal(str(v))


@contextmanager
def if_log_in_session():
    """결재상신(`sy/appr.py`)의 IF-GW-02 기록은 별도 세션으로 바로 커밋한다. 시연 seed는 한 세션이 쓰기 잠금을 쥐고 있어
    파일 DB(SQLite)에서는 그 기록이 잠겨 실패하므로, 이 블록 안에서는 같은 세션에 쓰게 한다(기록 내용은 같다)."""
    from ..modules.sy import appr as appr_mod

    orig = appr_mod.write_if_log

    def _w(**fields):
        fields.pop("own_session", None)
        from plant_common.db.engine import current_session

        return orig(session=current_session(), **fields)

    appr_mod.write_if_log = _w
    try:
        yield
    finally:
        appr_mod.write_if_log = orig


def pdf(note: str = "") -> bytes:
    """내용 없는 최소 PDF(시연 첨부 파일 자리를 채우는 용도). `note`를 주면 파일마다 내용이 달라진다(해시가 다름).

    **MES `demo_util.pdf`와 바이트가 같아야 한다.** MES 시연 seed는 ERP가 IF-MES-09에 실은 파일 참조(이름·크기·해시)만 견본으로 받고
    파일 내용은 이 함수와 같은 식으로 다시 만들어 해시가 맞는지 확인한다(`mes/demo_util.py`의 `register_fixture_files`)."""
    tail = (b"%" + note.encode("utf-8") + b"\n") if note else b""
    return (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
            b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n" + tail + b"%%EOF\n")
