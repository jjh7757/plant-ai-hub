"""IF-MES-02 작업지시·IF-MES-08 재작업지시 받는 처리 — MES 02 7.1~7.4절, 4.3·4.4절, 9.2·9.3절.

주소(`interfaces/workorder.py`)가 `wo_receive(req)`·`wo_receive_rework(req)`를 부른다. 요청 하나는 작업지시 한 건의 **지금 값 전체**다.
본문 키는 ERP가 실제로 보내는 이름(`plant-erp` `pd/interfaces/workorder.py` `build_payload`)이다:
`wo_no, seq_no, biz_unit_cd, prod_dept_cd, item_no, proc_cd, routing_cd, routing_rev, step_no, is_last_proc, wc_cd, wo_qty, unit_cd,
wo_date, work_date, due_date, work_kind, status, is_stopped, plan_no, pjt_no, pjt_name, cust_name, unit_no, unit_name, unit_due_date,
wbs_key, wbs_no, wbs_name, drawing_no, sec_grade, data_origin`. IF-MES-08은 여기에 `orig_wo_no`(원작업지시번호, 필수)·`ncr_no`(원부적합번호)를
더한다(ERP 송신이 아직 없어 02 9.2절의 키로 정함). `work_kind`는 6011 코드값(이름도 받음), `status`는 이름(작성·완료·취소),
`sec_grade`·`data_origin`은 정수(1511·1512의 그 순번, `연동-요청.md` 2번. 코드값·이름도 받음), 수량은 소수 문자열이다.

## 순서 (7.1절)
① 형식(틀리면 422 `invalid_body`) → ② 기준정보(공장 → 품목 → 공정 → 공정흐름유형 → 워크센터, 없으면 `hold_inbound("기준정보 대기 …")`)
→ ③ 공정흐름 순서 대조(경고) → ④ 재작업 작업지시가 먼저 옴(보류 `작업지시 없음 …`) → ⑤ 통지 순번(`if_seq_ok`, 거짓이면 200 skipped)
→ ⑥ 수신구분(7.2절) → ⑦ 생산계획 수신본 → ⑧ 등급 → ⑨ 반영·이력·알림 → ⑩ `wo_recv_log` → ⑪ `release_hold("작업지시 없음 {번호}")`.

## 거부·보류의 수신 기록
409·422와 요청 전체 보류는 업무 트랜잭션을 되돌린다. 그 `wo_recv_log` 한 줄(과 취소 거부의 `WO-CANCEL-REJECTED`)은 **되돌린 뒤 따로 짧은
트랜잭션으로** 넣는다(6.5절). 세션에 `after_soft_rollback` 이벤트를 걸어, 되돌린 것이 요청의 바깥 트랜잭션이면 새 세션에서 커밋하고,
보류 재처리(01이 저장점 안에서 부른다)의 저장점이면 바깥 트랜잭션에 넣는다.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db.engine import bind_session
from plant_common.system import cfg

from ..ifm.services import IfReject, InboundRequest, InboundResult, hold_inbound, if_seq_ok, release_hold
from ..md.models import MdItem, MdProc, MdWorkcenter
from ..md.services import md_item, md_plant_of, md_proc, md_routing_by_cd, md_wc
from ..sy import services as _sy
from .models import WoAssign, WoPlan, WoRecvLog, WoWorkorder
from .services import add_hist, status_cd, status_nm, wo_notify, wo_params, wo_recipients

IF02, IF08 = "IF-MES-02", "IF-MES-08"
SRC = "수신"
# `WO-STOPPED` 줄 틀 `{wo_no} ERP {action}`의 동작 문구(02 7.12절)
STOP_ON = "중단 — 시작·실적 불가"
STOP_OFF = "중단취소 — 다시 시작할 수 있음"
ERP_STATUS = ("작성", "완료", "취소")


class _Bad(Exception):
    """본문 형식 오류(422 `invalid_body`)."""


@dataclass
class Body:
    wo_no: str
    seq_no: int
    biz_unit_cd: str
    prod_dept_cd: str
    item_no: str
    proc_cd: str
    routing_cd: str
    routing_rev: str
    step_no: int | None
    is_last_proc: bool
    wc_cd: str
    wo_qty: Decimal
    unit_cd: str
    wo_date: date
    work_date: date
    due_date: date | None
    work_kind: str  # 6011 코드값
    status: str  # 작성·완료·취소
    is_stopped: bool
    plan_no: str
    pjt_no: str | None
    pjt_name: str | None
    cust_name: str | None
    unit_no: str | None
    unit_name: str | None
    unit_due_date: date | None
    wbs_key: str | None
    wbs_no: str | None
    wbs_name: str | None
    drawing_no: str | None
    sec_grade: str  # 1511 코드값
    data_origin: str  # 1512 코드값
    orig_wo_no: str | None = None
    ncr_no: str | None = None
    is_rework: bool = False


@dataclass
class Log:
    """수신 기록 한 줄(6.5절)의 값을 모은다."""

    if_no: str
    request_id: str
    erp_wo_no: str
    seq_no: int
    plant_seq: int | None = None
    wo_seq: int | None = None
    kinds: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    res: InboundResult | None = None

    def warn(self, msg: str) -> None:
        """응답의 `warnings[]`와 수신 기록의 내용에 함께 남는 경고."""
        if self.res is not None:
            self.res.warn(msg)
        else:
            self.notes.append(msg)

    def row(self, result: str, http: int, *, err_code: str | None = None, message: str | None = None,
            session: Session | None = None) -> WoRecvLog:
        msg = "; ".join(x for x in [*self.notes, message or ""] if x) or None
        return WoRecvLog(if_no=self.if_no, request_id=(self.request_id or "-")[:36], plant_seq=self.plant_seq,
                         erp_wo_no=(self.erp_wo_no or "-")[:20], wo_seq=self.wo_seq, seq_no=int(self.seq_no or 0),
                         recv_kinds=",".join(dict.fromkeys(self.kinds))[:100],
                         result=_sy.code("2504", result, session=session), http_status=http,
                         err_code=err_code, message=msg[:1000] if msg else None,
                         changed_cols=", ".join(self.changed)[:500] or None, received_at=clock.now().replace(microsecond=0))


# ================================================================ 값 변환 (① 형식)


def _txt(v: Any) -> str | None:
    if v is None:
        return None
    t = str(v).strip()
    return t or None


def _need(body: dict, name: str, label: str) -> str:
    v = _txt(body.get(name))
    if v is None:
        raise _Bad(f"{label}({name})이(가) 없습니다.")
    return v


def _int(v: Any, name: str, label: str, *, required: bool) -> int | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise _Bad(f"{label}({name})이(가) 없습니다.")
        return None
    if isinstance(v, bool):
        raise _Bad(f"{label}({name})이(가) 정수가 아닙니다.")
    try:
        return int(str(v).strip())
    except ValueError:
        raise _Bad(f"{label}({name})이(가) 정수가 아닙니다.") from None


def _bool(v: Any, name: str, label: str) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, int) and v in (0, 1):
        return bool(v)
    if isinstance(v, str) and v.strip().lower() in ("0", "1", "true", "false", "y", "n"):
        return v.strip().lower() in ("1", "true", "y")
    raise _Bad(f"{label}({name})이(가) 참·거짓이 아닙니다.")


def _date(v: Any, name: str, label: str, *, required: bool) -> date | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise _Bad(f"{label}({name})이(가) 없습니다.")
        return None
    try:
        return date.fromisoformat(str(v).strip()[:10])
    except ValueError:
        raise _Bad(f"{label}({name})이(가) 날짜(YYYY-MM-DD)가 아닙니다.") from None


def _code(s: Session, v: Any, major: str, name: str, label: str) -> str:
    """코드값(7자리) 또는 이름 또는 `{code, name}` → 코드값."""
    if v is None or v == "":
        raise _Bad(f"{label}({name})이(가) 없습니다.")
    if isinstance(v, dict):
        v = v.get("code") or v.get("name")
    t = str(v).strip()
    if len(t) == 7 and t.isdigit():
        if t.startswith(major) and _sy.code_name(t, session=s) is not None:
            return t
        raise _Bad(f"{label}({name}) 값을 알 수 없습니다: {t}")
    try:
        return _sy.code(major, t, session=s)
    except LookupError:
        raise _Bad(f"{label}({name}) 값을 알 수 없습니다: {t}") from None


def _grade(s: Session, v: Any, major: str, name: str, label: str) -> str:
    """등급·출처: ERP는 정수(순번)로 보낸다(`연동-요청.md` 2번, md `_grade_cv`와 같다). 코드값·이름도 받는다."""
    if isinstance(v, bool) or v is None or v == "":
        raise _Bad(f"{label}({name})이(가) 없거나 틀립니다.")
    if isinstance(v, int) or (isinstance(v, str) and v.strip().isdigit() and len(v.strip()) < 3):
        cd = f"{major}{int(v):03d}"
        if _sy.code_name(cd, session=s) is None:
            raise _Bad(f"{label}({name}) 값을 알 수 없습니다: {v}")
        return cd
    return _code(s, v, major, name, label)


def parse_body(s: Session, body: Any, *, rework: bool) -> Body:
    """① 형식 검사(7.1절). 필수: 작업지시번호, 통지 순번, 사업단위코드, 품번, 공정코드, 공정흐름유형·차수, 순서(재작업은 없어도 됨),
    최종공정 여부, 워크센터코드, 지시수량·단위, 작업예정일, 작업구분, 진행상태, 중단 여부, 생산계획번호, 등급·출처.
    IF-MES-08은 원작업지시번호가 필수이고 작업구분이 `재작업`이어야 한다(7.4절). 틀리면 `_Bad`."""
    if not isinstance(body, dict):
        raise _Bad("본문이 JSON 객체가 아닙니다.")
    wo_no = _need(body, "wo_no", "작업지시번호")
    if len(wo_no) > 20:
        raise _Bad("작업지시번호(wo_no)는 20자까지입니다.")
    status = _need(body, "status", "진행상태")
    if status not in ERP_STATUS:
        raise _Bad(f"진행상태(status)는 작성·완료·취소 중 하나입니다: {status}")
    work_kind = _code(s, body.get("work_kind"), "6011", "work_kind", "작업구분")
    is_rw = _sy.code_name(work_kind, session=s) == "재작업"
    if rework and not is_rw:
        raise _Bad("재작업지시(IF-MES-08)의 작업구분(work_kind)은 재작업이어야 합니다.")
    try:
        qty = Decimal(str(body.get("wo_qty")).strip()) if body.get("wo_qty") not in (None, "") else None
    except InvalidOperation:
        raise _Bad("지시수량(wo_qty)이 수가 아닙니다.") from None
    if qty is None:
        raise _Bad("지시수량(wo_qty)이 없습니다.")
    if qty <= 0:
        raise _Bad("지시수량(wo_qty)은 0보다 커야 합니다.")
    work_date = _date(body.get("work_date"), "work_date", "작업예정일", required=True)
    b = Body(
        wo_no=wo_no, seq_no=_int(body.get("seq_no"), "seq_no", "통지 순번", required=True),  # type: ignore[arg-type]
        biz_unit_cd=_need(body, "biz_unit_cd", "사업단위코드"), prod_dept_cd=(_txt(body.get("prod_dept_cd")) or "")[:10],
        item_no=_need(body, "item_no", "품번"), proc_cd=_need(body, "proc_cd", "공정코드"),
        routing_cd=_need(body, "routing_cd", "공정흐름유형"), routing_rev=_need(body, "routing_rev", "공정흐름 차수"),
        step_no=_int(body.get("step_no"), "step_no", "순서", required=not is_rw),
        is_last_proc=_bool(body.get("is_last_proc"), "is_last_proc", "최종공정 여부"),
        wc_cd=_need(body, "wc_cd", "워크센터코드"), wo_qty=qty, unit_cd=_need(body, "unit_cd", "단위")[:10],
        wo_date=_date(body.get("wo_date"), "wo_date", "작업지시일", required=False) or work_date,  # type: ignore[arg-type]
        work_date=work_date,  # type: ignore[arg-type]
        due_date=_date(body.get("due_date"), "due_date", "납기일", required=False), work_kind=work_kind, status=status,
        is_stopped=_bool(body.get("is_stopped"), "is_stopped", "중단 여부"), plan_no=_need(body, "plan_no", "생산계획번호"),
        pjt_no=_txt(body.get("pjt_no")), pjt_name=_txt(body.get("pjt_name")), cust_name=_txt(body.get("cust_name")),
        unit_no=_txt(body.get("unit_no")), unit_name=_txt(body.get("unit_name")),
        unit_due_date=_date(body.get("unit_due_date"), "unit_due_date", "호기 납품예정일", required=False),
        wbs_key=_txt(body.get("wbs_key")), wbs_no=_txt(body.get("wbs_no")), wbs_name=_txt(body.get("wbs_name")),
        drawing_no=_txt(body.get("drawing_no")),
        sec_grade=_grade(s, body.get("sec_grade"), "1511", "sec_grade", "등급"),
        data_origin=_grade(s, body.get("data_origin"), "1512", "data_origin", "출처"),
        orig_wo_no=_txt(body.get("orig_wo_no")), ncr_no=_txt(body.get("ncr_no")), is_rework=is_rw,
    )
    if rework and not b.orig_wo_no:
        raise _Bad("원작업지시번호(orig_wo_no)가 없습니다.")
    return b


# ================================================================ 거부·보류의 따로 남기는 기록


def after_rollback(s: Session, write: Callable[[Session], None]) -> None:
    """지금 트랜잭션(보류 재처리면 저장점)이 되돌려진 뒤 `write(세션)`을 부른다. 바깥이 되돌려졌으면 새 세션에서 커밋한다."""
    s.connection()  # 트랜잭션을 연다(아직 열지 않았으면)
    trans = s.get_nested_transaction() or s.get_transaction()
    done = {"v": False}

    def handler(session, previous_transaction):
        if done["v"] or previous_transaction is not trans:
            return
        done["v"] = True
        if previous_transaction.nested and session.in_transaction():
            with bind_session(session):
                write(session)
                session.flush()
        else:
            with cfg().database.session() as s2:
                write(s2)

    event.listen(s, "after_soft_rollback", handler)


def _reject(s: Session, lg: Log, http: int, err: str, message: str, *, extra: Callable[[Session], None] | None = None):
    """수신 거부(409·422): 되돌린 뒤 수신 기록 `거부`(와 `extra`)를 남기고 `IfReject`를 던진다."""
    lg.kinds = lg.kinds or []

    def write(s2: Session) -> None:
        s2.add(lg.row("거부", http, err_code=err, message=message, session=s2))
        if extra is not None:
            extra(s2)

    after_rollback(s, write)
    raise IfReject(http, err, message, key=lg.erp_wo_no)


def _hold(s: Session, lg: Log, reason: str):
    """요청 전체 보류(200 `held`): 되돌린 뒤 수신 기록 `보류`를 남긴다."""
    after_rollback(s, lambda s2: s2.add(lg.row("보류", 200, message=reason, session=s2)))
    hold_inbound(reason)


# ================================================================ 다른 문서의 처리를 부르는 자리 (9.6절)


def _force_close(w: WoWorkorder, at: datetime, s: Session) -> int | None:
    """03 `pp_force_close(wo_seq, at, reason='중단 수신')` — 열린 작업을 강제 종료 실적으로 닫는다(7.3절). 03이 없으면 None."""
    from ..pp import services as pp_s

    try:
        return int(pp_s.pp_force_close(w.wo_seq, at, "중단 수신", session=s) or 0)
    except NotImplementedError:
        return None


def _result_exists(wo_seq: int, s: Session) -> dict:
    from ..pp import services as pp_s

    return pp_s.result_exists(wo_seq, session=s)


def _cancel_repair(w: WoWorkorder, s: Session) -> dict | None:
    """04 `joint_cancel_repair(rework_wo_seq=…, reason='재작업지시 취소')`(7.3절). 04가 없으면 None."""
    from ..wd import services as wd_s

    try:
        return wd_s.joint_cancel_repair(None, "재작업지시 취소", rework_wo_seq=w.wo_seq, session=s)
    except NotImplementedError:
        return None


def _link_ncr(ncr_no: str, w: WoWorkorder, s: Session) -> dict | None:
    """05 `ncr_rework_linked(ncr_no, wo_seq)` → `{ncr_seq, repair, warnings}`. 거절은 05의 `NcReject`(not_found·bad_state)."""
    from ..nc import services as nc_s

    return nc_s.ncr_rework_linked(ncr_no, w.wo_seq, session=s)


# ================================================================ 받는 처리


@dataclass
class Master:
    plant_seq: int
    item: MdItem
    proc: MdProc
    routing: dict
    wc: MdWorkcenter


def _masters(s: Session, b: Body, lg: Log) -> Master:
    """② 기준정보(7.1절): 공장 → 품목 → 공정 → 공정흐름유형 → 워크센터. 처음 없는 것에서 보류(사유는 01 `md_receive`의 풀림 키와 같다)."""
    plant = md_plant_of(b.biz_unit_cd, session=s)
    if plant is None:
        _hold(s, lg, f"기준정보 대기 사업단위 {b.biz_unit_cd}")
    lg.plant_seq = plant.plant_seq
    item = md_item(b.item_no, session=s)
    if item is None:
        _hold(s, lg, f"기준정보 대기 품목 {b.item_no}")
    proc = md_proc(b.proc_cd, session=s)
    if proc is None:
        _hold(s, lg, f"기준정보 대기 공정 {b.proc_cd}")
    routing = md_routing_by_cd(b.routing_cd, b.routing_rev, session=s)
    if routing is None:
        _hold(s, lg, f"기준정보 대기 공정흐름유형 {b.routing_cd} {b.routing_rev}")
    wc = md_wc(b.wc_cd, session=s)
    if wc is None:
        _hold(s, lg, f"기준정보 대기 워크센터 {b.wc_cd}")
    return Master(plant.plant_seq, item, proc, routing, wc)  # type: ignore[union-attr]


def wo_receive(req: InboundRequest) -> InboundResult:
    """IF-MES-02 받는 처리(7.1~7.3절). `@if_endpoint('IF-MES-02', '/if/v1/mes/work-orders')`가 부른다."""
    return _receive(req, IF02)


def wo_receive_rework(req: InboundRequest) -> InboundResult:
    """IF-MES-08 받는 처리(7.4절). `@if_endpoint('IF-MES-08', '/if/v1/mes/rework-orders')`가 부른다."""
    return _receive(req, IF08)


def _receive(req: InboundRequest, if_no: str) -> InboundResult:
    s = req.session
    res = req.result
    body = req.body if isinstance(req.body, dict) else {}
    raw_no = str(body.get("wo_no") or "")[:20]
    raw_seq = body.get("seq_no") if isinstance(body.get("seq_no"), int) and not isinstance(body.get("seq_no"), bool) else 0
    lg = Log(if_no, req.request_id or "", raw_no, raw_seq, res=res)
    try:
        b = parse_body(s, req.body, rework=(if_no == IF08))
    except _Bad as e:
        _reject(s, lg, 422, "invalid_body", str(e))
    lg.erp_wo_no, lg.seq_no = b.wo_no, b.seq_no
    res.if_key = b.wo_no
    res.sec_grade = b.sec_grade
    m = _masters(s, b, lg)
    existing = s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == b.wo_no)).first()
    orig: WoWorkorder | None = None
    if if_no == IF08:
        orig = s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == b.orig_wo_no)).first()
        if orig is None:
            _hold(s, lg, f"작업지시 없음 {b.orig_wo_no}")
        if status_nm(orig.status, session=s) == "취소":
            _reject(s, lg, 422, "canceled_wo", f"원작업지시 {b.orig_wo_no}이(가) 취소되었습니다.")
    elif b.is_rework and existing is None:  # ④ 재작업지시의 IF-MES-02가 IF-MES-08보다 먼저 옴
        _hold(s, lg, f"작업지시 없음 {b.wo_no}")
    if not b.is_rework and m.routing:  # ③ 공정흐름 순서 대조
        steps = {(st["step_no"], st["proc_cd"]): st["is_last"] for st in m.routing["steps"]}
        if (b.step_no, b.proc_cd) not in steps or steps[(b.step_no, b.proc_cd)] != b.is_last_proc:
            res.warn(f"공정흐름 순서 불일치 {b.routing_cd} {b.routing_rev} 순서 {b.step_no}")
    if not if_seq_ok(if_no, b.wo_no, b.seq_no, session=s):  # ⑤ 통지 순번
        lg.wo_seq = existing.wo_seq if existing else None
        last = existing.last_seq_no if existing else None
        s.add(lg.row("무시", 200, message=f"이미 처리한 통지 순번 {b.seq_no}" + (f"(반영된 {last})" if last else ""), session=s))
        res.skip(b.wo_no)
        return res
    if existing is not None and status_nm(existing.status, session=s) == "취소":
        lg.wo_seq = existing.wo_seq
        _reject(s, lg, 422, "canceled_wo", f"취소된 작업지시입니다: {b.wo_no}")
    if existing is None:
        if b.status == "취소":
            lg.kinds = ["취소"]
            msg = "없는 작업지시의 취소"
            res.warn(f"{b.wo_no} {msg}")
            s.add(lg.row("무시", 200, message=msg, session=s))
            res.ok(b.wo_no)
            return res
        w = _create(s, req, b, m, lg, orig)
    else:
        w = _update(s, req, b, m, lg, existing, orig)
    lg.wo_seq = w.wo_seq
    lg.notes += res.warnings
    s.add(lg.row("경고" if res.warnings else "반영", 200, session=s))
    s.flush()
    release_hold(f"작업지시 없음 {b.wo_no}", session=s)  # ⑪ 커밋과 함께 풀린다(먼저 와서 보류된 통지)
    res.ok(b.wo_no)
    return res


# ---------------------------------------------------------------- 생산계획 수신본 (⑦)

PLAN_COLS = [("pjt_name", "프로젝트명"), ("cust_name", "매출처명"), ("unit_name", "호기품명"), ("unit_due_date", "호기 납품예정일"),
             ("wbs_no", "WBS 번호"), ("wbs_name", "WBS 이름"), ("drawing_no", "도면번호")]
PLAN_KEYS = [("pjt_no", "프로젝트번호"), ("unit_no", "호기번호"), ("wbs_key", "작업 키")]


def _plan(s: Session, req: InboundRequest, b: Body, m: Master, lg: Log, *, new_wo: bool, orig: WoWorkorder | None,
          res: InboundResult) -> WoPlan:
    now = clock.now().replace(microsecond=0)
    rid = (req.request_id or "-")[:36]
    if orig is not None:  # 재작업지시: 원작업지시의 생산계획(7.4절)
        p = s.get(WoPlan, orig.plan_seq)
        if p.erp_plan_no != b.plan_no:
            res.warn(f"생산계획번호 다름: 받은 {b.plan_no}, 원작업지시의 {p.erp_plan_no}로 저장")
        p.last_recv_at, p.if_request_id = now, rid
        return p
    p = s.scalars(select(WoPlan).where(WoPlan.plant_seq == m.plant_seq, WoPlan.erp_plan_no == b.plan_no)).first()
    if p is None:
        p = WoPlan(plant_seq=m.plant_seq, erp_plan_no=b.plan_no, item_seq=m.item.item_seq,
                   routing_seq=m.routing["routing_seq"], plan_qty=b.wo_qty, sec_grade=b.sec_grade,
                   data_origin=b.data_origin, first_recv_at=now, last_recv_at=now, if_request_id=rid,
                   **{c: getattr(b, c) for c, _ in PLAN_COLS + PLAN_KEYS})
        s.add(p)
        s.flush()
        lg.notes.append(f"생산계획 {b.plan_no} 새로 만듦")
        return p
    for c, label in PLAN_COLS + PLAN_KEYS:
        new = getattr(b, c)
        if getattr(p, c) != new:
            if new_wo:  # 같은 계획의 다른 작업지시가 실어 온 값과 다름
                res.warn(f"생산계획 값 다름 {label}")
            setattr(p, c, new)
    p.plan_qty = b.wo_qty
    p.data_origin = b.data_origin
    p.last_recv_at, p.if_request_id = now, rid
    return p


def _plan_grade(s: Session, p: WoPlan, extra: str | None = None) -> None:
    """생산계획 등급 = 그 계획 작업지시들 중 가장 높은 등급(6.2절)."""
    g = extra
    for w in s.scalars(select(WoWorkorder).where(WoWorkorder.plan_seq == p.plan_seq)):
        g = _sy.grade_max(g, w.sec_grade, session=s)
    if g:
        p.sec_grade = g


# ---------------------------------------------------------------- 새 작업지시 (7.2절 첫 두 줄, 7.4절)


def _create(s: Session, req: InboundRequest, b: Body, m: Master, lg: Log, orig: WoWorkorder | None) -> WoWorkorder:
    res = req.result
    now = clock.now().replace(microsecond=0)
    rid = (req.request_id or "-")[:36]
    p = _plan(s, req, b, m, lg, new_wo=True, orig=orig, res=res)
    w = WoWorkorder(
        plant_seq=m.plant_seq, erp_wo_no=b.wo_no, plan_seq=p.plan_seq,
        step_no=None if b.is_rework else b.step_no, rework_step=b.step_no if b.is_rework else None,
        is_last_proc=b.is_last_proc, proc_seq=m.proc.proc_seq, routing_seq=m.routing["routing_seq"],
        item_seq=m.item.item_seq, erp_wc_seq=m.wc.wc_seq, prod_dept_cd=b.prod_dept_cd, work_kind=b.work_kind,
        wo_qty=b.wo_qty, unit_cd=b.unit_cd, wo_date=b.wo_date, erp_work_date=b.work_date, due_date=b.due_date,
        erp_status=_sy.code("6012", "작성", session=s), is_stopped=b.is_stopped, stopped_at=now if b.is_stopped else None,
        status=status_cd("접수", session=s), status_at=now, orig_wo_seq=orig.wo_seq if orig else None,
        ncr_no=b.ncr_no if orig else None, pjt_no=b.pjt_no, unit_no=b.unit_no, wbs_key=b.wbs_key,
        sec_grade=b.sec_grade, data_origin=b.data_origin, last_seq_no=b.seq_no, if_request_id=rid, first_recv_at=now)
    s.add(w)
    s.flush()
    _plan_grade(s, p)
    rework08 = orig is not None
    lg.kinds.append("재작업지시" if rework08 else "작성")
    add_hist(w, "재작업수신" if rework08 else "수신작성", None, w.status, src_kind=SRC, stop_before=False,
             stop_after=b.is_stopped, if_request_id=rid, at=now,
             reason=(f"원부적합 {b.ncr_no}" if b.ncr_no else "원부적합 없음") if rework08 else None, session=s)
    if b.is_stopped:
        lg.kinds.append("중단")
        wo_notify("WO-STOPPED", w, wo_recipients(w.plant_seq, groups=("PRODCTL",), session=s),
                  wo_params(w, session=s, action=STOP_ON), f"WO-STOPPED:{w.wo_seq}:{b.seq_no}", session=s)
    if rework08:
        _rework_link(s, b, w, orig, lg)
    else:
        wo_notify("WO-RECEIVED", w, wo_recipients(w.plant_seq, groups=("PRODCTL",), session=s), wo_params(w, session=s),
                  f"WO-RECEIVED:{w.erp_wo_no}", merge_key=f"PLAN:{p.erp_plan_no}", session=s)
    if b.status == "완료":  # 처음 받은 작업지시가 완료
        lg.kinds.append("완료")
        res.warn("처음 받은 작업지시가 완료")
        _complete(s, w, b, rid, now)
    return w


def _rework_link(s: Session, b: Body, w: WoWorkorder, orig: WoWorkorder, lg: Log) -> None:
    """7.4절: 원부적합 연결(05 `ncr_rework_linked`, 같은 트랜잭션)과 `WO-REWORK`."""
    from ..nc.services import NcReject

    if b.ncr_no:
        try:
            r = _link_ncr(b.ncr_no, w, s)
        except NcReject as e:
            lg.kinds = ["재작업지시"]
            if e.code == "not_found":
                _reject(s, lg, 422, "ncr_not_found", f"원부적합을 찾을 수 없습니다: {b.ncr_no}")
            _reject(s, lg, 422, "ncr_state", e.message or f"원부적합 {b.ncr_no}에 재작업지시를 연결할 수 없습니다({e.code}).")
        if r is None:
            lg.warn("부적합 연결 미구현(05)")
        else:
            w.ncr_seq = r.get("ncr_seq")
            for x in r.get("warnings") or []:  # 05가 알려 준 경고(보수 한도 초과·ITP 보수 활동 행 실패 등)를 수신 로그에 남긴다
                lg.warn(x)
    else:
        lg.warn("원부적합 없음")
    params = wo_params(w, session=s, ncr_no=b.ncr_no or "", orig_wo_no=orig.erp_wo_no)
    wo_notify("WO-REWORK", w, wo_recipients(w.plant_seq, groups=("PRODCTL", "QAMGR"), leaders=(orig.crew_seq,), session=s),
              params, f"WO-REWORK:{w.erp_wo_no}", merge_key=f"NCR:{b.ncr_no}" if b.ncr_no else None, session=s)


def _complete(s: Session, w: WoWorkorder, b: Body, rid: str, now: datetime) -> None:
    old = w.status
    w.status = status_cd("완료", session=s)
    w.status_at = now
    w.done_at = now
    w.erp_status = _sy.code("6012", "완료", session=s)
    add_hist(w, "수신완료", old, w.status, src_kind=SRC, if_request_id=rid, at=now, session=s)


# ---------------------------------------------------------------- 있는 작업지시 (7.2·7.3절)

VALUE_COLS = [("wo_qty", "지시수량"), ("unit_cd", "단위"), ("erp_work_date", "작업예정일"), ("due_date", "납기일"),
              ("erp_wc_seq", "워크센터(ERP)"), ("prod_dept_cd", "생산부서"), ("wo_date", "작업지시일"),
              ("is_last_proc", "최종공정"), ("sec_grade", "등급"), ("data_origin", "출처")]


def _fmt(s: Session, col: str, v: Any) -> str:
    if v is None:
        return "-"
    if col == "erp_wc_seq":
        wc = s.get(MdWorkcenter, v)
        return wc.wc_cd if wc else str(v)
    if col in ("sec_grade", "data_origin"):
        return _sy.code_name(v, session=s) or str(v)
    if isinstance(v, Decimal):
        return format(v.normalize(), "f")
    return str(v)


def _update(s: Session, req: InboundRequest, b: Body, m: Master, lg: Log, w: WoWorkorder,
            orig: WoWorkorder | None) -> WoWorkorder:
    res = req.result
    now = clock.now().replace(microsecond=0)
    rid = (req.request_id or "-")[:36]
    lg.wo_seq = w.wo_seq
    st = status_nm(w.status, session=s)
    if b.status == "취소":  # 7.3절
        lg.kinds = ["취소"]
        _cancel(s, b, w, lg, st, rid, now)
        w.last_seq_no, w.if_request_id = b.seq_no, rid
        return w
    # 7.2절 값 비교: 키 칸이 다르면 422 key_changed
    keys = []
    if w.item_seq != m.item.item_seq:
        keys.append("품번")
    if w.proc_seq != m.proc.proc_seq:
        keys.append("공정")
    if w.routing_seq != m.routing["routing_seq"]:
        keys.append("공정흐름유형·차수")
    if w.work_kind != b.work_kind:
        keys.append("작업구분")
    if b.is_rework:
        if b.orig_wo_no:
            o = s.get(WoWorkorder, w.orig_wo_seq) if w.orig_wo_seq else None
            if o is None or o.erp_wo_no != b.orig_wo_no:
                keys.append("원작업지시")
    else:
        if w.step_no != b.step_no:
            keys.append("순서")
        p0 = s.get(WoPlan, w.plan_seq)
        if p0 is None or p0.erp_plan_no != b.plan_no:
            keys.append("생산계획번호")
    if keys:
        _reject(s, lg, 422, "key_changed", f"같은 작업지시번호 {b.wo_no}로 다른 작업지시가 왔습니다(다른 칸: {', '.join(keys)}).")
    if orig is not None and b.ncr_no and w.ncr_no and b.ncr_no != w.ncr_no:
        res.warn(f"원부적합번호 다름: 받은 {b.ncr_no}, 저장된 {w.ncr_no}")
    new_vals = {"wo_qty": b.wo_qty, "unit_cd": b.unit_cd, "erp_work_date": b.work_date, "due_date": b.due_date,
                "erp_wc_seq": m.wc.wc_seq, "prod_dept_cd": b.prod_dept_cd, "wo_date": b.wo_date,
                "is_last_proc": b.is_last_proc, "sec_grade": b.sec_grade, "data_origin": b.data_origin}
    value_changed = []
    for col, label in VALUE_COLS:
        old, new = getattr(w, col), new_vals[col]
        if (old != new) if not isinstance(old, Decimal) else (Decimal(old) != Decimal(new)):
            value_changed.append(f"{label} {_fmt(s, col, old)} → {_fmt(s, col, new)}")
    if b.is_rework and w.rework_step != b.step_no:
        value_changed.append(f"재작업 순서 {w.rework_step or '-'} → {b.step_no or '-'}")
    if _sy.grade_level(b.sec_grade, session=s) < _sy.grade_level(w.sec_grade, session=s):
        res.warn(f"등급 낮아짐 {b.wo_no} {_fmt(s, 'sec_grade', w.sec_grade)} → {_fmt(s, 'sec_grade', b.sec_grade)}")
    if w.erp_wc_seq != m.wc.wc_seq and w.disp_wc_seq:
        dwc = s.get(MdWorkcenter, w.disp_wc_seq)
        if dwc is not None and dwc.wc_kind != m.wc.wc_kind:
            res.warn(f"ERP 워크센터 {m.wc.wc_cd}와 배분 워크센터 {dwc.wc_cd}의 워크센터구분이 다릅니다")
    p = s.get(WoPlan, w.plan_seq)
    plan_changed = []
    for c, label in PLAN_COLS:
        if getattr(p, c) != getattr(b, c):
            plan_changed.append(f"{label} {getattr(p, c) or '-'} → {getattr(b, c) or '-'}")
    for c, label in PLAN_KEYS:
        if getattr(w, c) != getattr(b, c):
            plan_changed.append(f"{label} {getattr(w, c) or '-'} → {getattr(b, c) or '-'}")
    if b.is_rework:  # 재작업지시의 계획은 원작업지시의 계획이다(7.4절) — 받은 C2 값만 덮어쓴다
        for c, _ in PLAN_COLS:
            setattr(p, c, getattr(b, c))
        p.last_recv_at, p.if_request_id = now, rid
    else:
        _plan(s, req, b, m, lg, new_wo=False, orig=None, res=res)
    for col in new_vals:
        setattr(w, col, new_vals[col])
    if b.is_rework:
        w.rework_step = b.step_no
    w.pjt_no, w.unit_no, w.wbs_key = b.pjt_no, b.unit_no, b.wbs_key
    _plan_grade(s, p)
    changed = value_changed + plan_changed
    if changed:
        lg.kinds.append("변경")
        lg.changed = changed
        add_hist(w, "수신변경", w.status, w.status, src_kind=SRC, if_request_id=rid, at=now,
                 reason=", ".join(changed)[:500], session=s)
        if value_changed and st in ("배분", "진행", "공정완료", "완료"):  # 7.2절: 상태가 `배분` 이상(완료 포함)
            wo_notify("WO-CHANGED", w, wo_recipients(w.plant_seq, groups=("PRODCTL",), leaders=(w.crew_seq,), session=s),
                      wo_params(w, session=s, changed_cols=", ".join(value_changed)[:300]),
                      f"WO-CHANGED:{w.wo_seq}:{b.seq_no}", session=s)
    # 중단 (7.3절)
    if b.is_stopped != bool(w.is_stopped):
        _stop(s, w, b, lg, st, rid, now)
    # 진행상태 (7.2절)
    erp_st = _sy.code_name(w.erp_status, session=s) if w.erp_status else None
    if erp_st == "작성" and b.status == "완료":
        lg.kinds.append("완료")
        if st != "공정완료":
            res.warn(f"공정완료 전 완료 수신({st})")
        _complete(s, w, b, rid, now)
    elif erp_st == "완료" and b.status == "작성":
        lg.kinds.append("완료되돌림")
        _uncomplete(s, w, b, rid, now)
    if not lg.kinds:
        lg.kinds.append("같음")
    w.last_seq_no, w.if_request_id = b.seq_no, rid
    s.flush()
    return w


def _stop(s: Session, w: WoWorkorder, b: Body, lg: Log, st: str | None, rid: str, now: datetime) -> None:
    """7.3절 중단 켜짐·꺼짐. 상태는 그대로 두고 표시만 바꾼다. 켜질 때 `진행`이면 같은 트랜잭션에서 03 `pp_force_close`."""
    on = b.is_stopped
    w.is_stopped = on
    w.stopped_at = now if on else None
    lg.kinds.append("중단" if on else "중단취소")
    reason = None
    if on and st == "진행":
        n = _force_close(w, now, s)
        if n is None:
            lg.warn("열린 작업 강제 종료 미구현(03)")
            reason = "열린 작업 강제 종료 미구현(03)"
        else:
            reason = f"열린 작업 {n}건 강제 종료"
    add_hist(w, "수신중단" if on else "수신중단취소", w.status, w.status, src_kind=SRC, stop_before=not on, stop_after=on,
             if_request_id=rid, at=now, reason=reason, session=s)
    wo_notify("WO-STOPPED", w,
              wo_recipients(w.plant_seq, groups=("PRODCTL",), crews=(w.crew_seq,), leaders=(w.crew_seq,), session=s),
              wo_params(w, session=s, action=STOP_ON if on else STOP_OFF), f"WO-STOPPED:{w.wo_seq}:{b.seq_no}", session=s)


def _uncomplete(s: Session, w: WoWorkorder, b: Body, rid: str, now: datetime) -> None:
    """완료되돌림(7.2절, 개요 4.2절): 실적이 있으면 진행, 없고 배분 칸이 있으면 배분, 둘 다 없으면 접수. 공정완료로는 가지 않는다."""
    if _result_exists(w.wo_seq, s).get("exists"):
        to = "진행"
    elif w.disp_wc_seq or w.crew_seq:
        to = "배분"
    else:
        to = "접수"
    old = w.status
    w.status = status_cd(to, session=s)
    w.status_at = now
    w.done_at = None
    w.erp_status = _sy.code("6012", "작성", session=s)
    add_hist(w, "수신완료되돌림", old, w.status, src_kind=SRC, if_request_id=rid, at=now, session=s)
    wo_notify("WO-CHANGED", w, wo_recipients(w.plant_seq, groups=("PRODCTL",), leaders=(w.crew_seq,), session=s),
              wo_params(w, session=s, changed_cols=f"완료 되돌림 → {to}"), f"WO-CHANGED:{w.wo_seq}:{b.seq_no}", session=s)


def _cancel(s: Session, b: Body, w: WoWorkorder, lg: Log, st: str | None, rid: str, now: datetime) -> None:
    """7.3절 취소: 그 생산계획의 작업지시에 취소되지 않은 실적이 있으면 409 `result_exists`(수신 기록 `거부` + `WO-CANCEL-REJECTED`)."""
    info = {"wo_seq": w.wo_seq, "wo_no": w.erp_wo_no}

    def rejected(msg: str, result_no: str | None):
        def extra(s2: Session) -> None:
            w2 = s2.get(WoWorkorder, info["wo_seq"])
            if w2 is not None:
                wo_notify("WO-CANCEL-REJECTED", w2, wo_recipients(w2.plant_seq, groups=("PRODCTL",), session=s2),
                          wo_params(w2, session=s2, result_no=result_no or ""), f"WO-CANCEL-REJECTED:{w2.wo_seq}:{b.seq_no}",
                          session=s2)

        _reject(s, lg, 409, "result_exists", msg, extra=extra)

    if st in ("진행", "공정완료", "완료"):
        r = _result_exists(w.wo_seq, s)
        rejected(f"실적 있음 {w.erp_wo_no} {r.get('last_result_no') or ''}".strip(), r.get("last_result_no"))
    canceled = status_cd("취소", session=s)
    for sib in s.scalars(select(WoWorkorder).where(WoWorkorder.plan_seq == w.plan_seq, WoWorkorder.status != canceled)
                         .order_by(WoWorkorder.wo_seq)):
        r = _result_exists(sib.wo_seq, s)
        if r.get("exists"):
            rejected(f"실적 있음 {sib.erp_wo_no} {r.get('last_result_no') or ''}".strip(), r.get("last_result_no"))
    if b.is_rework or _sy.code_name(w.work_kind, session=s) == "재작업":
        r = _cancel_repair(w, s)
        if r is None:
            lg.warn("보수 취소 미구현(04)")
        elif not r.get("ok", True):
            rejected("보수 기록 있음", None)
    w.status = canceled
    w.status_at = now
    w.erp_status = None
    w.canceled_at = now
    released = _sy.code("2508", "해제", session=s)
    try:
        by = _sy.system_user("SYSTEM-ERP", session=s)
    except LookupError:
        by = None
    for a in s.scalars(select(WoAssign).where(WoAssign.wo_seq == w.wo_seq, WoAssign.assign_status != released)):
        a.assign_status, a.released_by, a.released_at, a.release_reason = released, by, now, "작업지시 취소"
    s.flush()
    old = _sy.code("2501", st, session=s) if st else None
    add_hist(w, "수신취소", old, w.status, src_kind=SRC, if_request_id=rid, at=now, session=s)
    crews = (w.crew_seq,) if st == "배분" else ()
    wo_notify("WO-CANCELED", w, wo_recipients(w.plant_seq, groups=("PRODCTL",), crews=crews, leaders=crews, session=s),
              wo_params(w, session=s), f"WO-CANCELED:{w.wo_seq}", session=s)

