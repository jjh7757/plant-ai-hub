"""결재 상태 통지 `ex_emit`과 ERP 응답 처리 `ex_on_send_result` (그룹웨어 04 7.6절, 4.5절, 개요 G1·G9·G11, 연동 계약 4.1·6절).

| 처리 | 부르는 곳 | 하는 일 |
|---|---|---|
| `ex_emit(doc_seq, event, actor_emp_no, comment, ctx)` | 03 상신·처리·회수 트랜잭션 | 연동 문서면 `ex_event`를 만들고 01 `if_enqueue('IF-GW-03', …)`. 일반 문서면 아무것도 안 한다 |
| `ex_on_send_result(outbox_seq, if_key, seq_no, outcome, http_status, resp)` | 01 `@if_result_listener('IF-GW-03')` | 시도마다 `ex_event`·`ex_link`에 반영. 상신 409는 문서를 닫는다 |
| `ex_notify_state(doc_seq)` | 03-04 구역 머리, 03 `AP.DAILY` | 통지 상태(9.3절) |

IF-GW-03 본문의 키는 ERP `sy/appr.py`의 `receive_event`가 읽는 이름 그대로다(7.6절 표와 같다). 시각은 초 단위 한국 표준시(`+09:00`).
`ex_emit`·`ex_on_send_result`는 커밋하지 않는다(리스너는 01이 연 별도 트랜잭션).
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid

from gw.core import if_cancel_rest, if_dispatch_soon, if_enqueue, if_next_seq

from ..ap.services import ap_close_by_erp, doc_get, doc_line_get
from ..og.services import emp_get, user_of_emp
from ..sy.services import env_int
from .drafts import draft_mark_submitted, ex_draft_check
from .mapping import map_by_seq
from .models import ExDraft, ExEvent, ExLink
from .notify import admin_users, notify
from .util import S, iso_kst

IF_NO = "IF-GW-03"
EVENTS = ("상신", "승인", "전결", "반려", "보류", "협조", "회수", "완료")
GRADE_CONTROLLED = "통제기술"
# 통지상태 4507 중 "가장 나쁜 상태"의 순서(7.6절 ex_link: 거절 > 실패 > 대기 > 성공). `취소`(01-21에서 사람이 취소)는 실패와 거절 사이로 둔다
# (문서가 "ERP 통지 취소됨 — ERP 상태가 그룹웨어와 다릅니다"로 보이려면 notify_state에 취소가 있어야 한다. 보고).
WORST = ("거절", "취소", "실패", "대기", "성공")


def _ss(s: Session, name: str) -> str:
    return code("4507", name, session=s)


def _link_by_doc(s: Session, doc_seq: int) -> ExLink | None:
    return s.scalars(select(ExLink).where(ExLink.doc_seq == doc_seq)).first()


def link_by_doc_id(s: Session, doc_id: str) -> ExLink | None:
    return s.scalars(select(ExLink).where(ExLink.doc_id == doc_id)).first()


def _name_of(s: Session, emp_no: str | None) -> str | None:
    return ((emp_get(emp_no, session=s) or {}).get("name") or emp_no) if emp_no else None


# ---------------------------------------------------------------- ex_emit


def _body(s: Session, link: ExLink, doc: dict, m: dict, event: str, actor: str, comment: str | None, ctx: dict, at: datetime) -> tuple[dict, bool, bool]:
    """IF-GW-03 본문(7.6절 표)과 (의견을 실었나, 의견을 가렸나)."""
    p: dict[str, Any] = {"appr_doc_id": link.doc_id, "appr_doc_no": ctx.get("doc_no") if event == "완료" else None,
                         "doc_kind_cd": link.doc_kind_cd, "erp_doc_no": link.erp_doc_no, "appr_round": link.appr_round,
                         "event_kind": event, "event_serl": None, "actor_emp_no": actor, "actor_name": _name_of(s, actor),
                         "event_at": iso_kst(at)}
    sent = withheld = False
    if event == "완료":  # 완료는 의견이 없고 칸·대결 정보도 없다(7.13 견본). 최종 결재자(G11)
        p.update(comment=None, comment_withheld=False, final_approver_emp_no=ctx.get("final_approver_emp_no"),
                 final_actor_emp_no=ctx.get("final_actor_emp_no") or actor)
        return p, False, False
    # 의견: 통제기술 문서이거나 매핑의 의견이 `보내지 않음`이면 비우고 comment_withheld 참(7.6절 5단계)
    text = (comment or "").strip() or None
    if event == "회수":
        text = (ctx.get("recall_reason") or text or "").strip() or None
    if doc.get("sec_grade") == GRADE_CONTROLLED or m.get("comment_mode") == "보내지 않음":
        text, withheld = None, True
    sent = text is not None
    p.update(comment=text, comment_withheld=withheld, line_no=ctx.get("line_no"), line_kind=ctx.get("line_kind"))
    if event == "상신":
        p.update(drafter_emp_no=ctx.get("drafter_emp_no") or link.drafter_emp_no,
                 draft_dept_cd=ctx.get("draft_dept_cd") or doc.get("draft_dept_cd"))
    else:
        acting = bool(ctx.get("acting_yn"))  # 대결(G1): 대결이면 원 결재자
        p.update(acting_yn=acting, orig_emp_no=ctx.get("orig_emp_no") if acting else None,
                 orig_name=(ctx.get("orig_name") or _name_of(s, ctx.get("orig_emp_no"))) if acting else None)
    return p, sent, withheld


def ex_emit(doc_seq: int, event: str, actor_emp_no: str, comment: str | None, ctx: dict | None = None, *,
            session: Session | None = None) -> None:
    """7.6절 표 1~8단계. 연동 문서가 아니면 아무것도 하지 않는다. 이벤트 값이 틀리면 예외(03의 잘못), 막히면 예외로 03 트랜잭션을 되돌린다."""
    s = S(session)
    ctx = ctx or {}
    doc = doc_get(doc_seq, session=s)
    if doc is None:
        return
    link: ExLink | None
    d: ExDraft | None = None
    if event == "상신":  # 1: 03 문서에 작성 건이 있어야 연동
        if not doc.get("draft_seq"):
            return
        link = _link_by_doc(s, doc_seq)
        if link is not None:
            raise Conflict("이미 상신된 연동 문서입니다.")
        d = s.get(ExDraft, doc["draft_seq"])
        if d is None:
            raise Conflict("연동 작성 건을 찾을 수 없습니다.")
    else:
        link = _link_by_doc(s, doc_seq)
        if link is None:
            return
    if event not in EVENTS:  # 2
        raise Invalid(f"ERP로 알리는 이벤트가 아닙니다: {event}")
    at = ctx.get("acted_at") or clock.now()
    if event == "상신":  # 3: 시간이 흘렀을 수 있으니 다시 본다
        assert d is not None
        chk = ex_draft_check(d.draft_seq, user_of_emp(d.drafter_emp_no, session=s), at, session=s)
        if not chk["ok"]:
            raise Conflict(f"ERP 연동 작성 건을 상신할 수 없습니다({chk['reason']}).")
        draft_mark_submitted(d.draft_seq, doc_seq, ctx.get("submitted_at") or at, session=s)
        link = ExLink(doc_seq=doc_seq, doc_id=ctx.get("doc_id") or doc["doc_id"], draft_seq=d.draft_seq, map_seq=d.map_seq,
                      doc_kind_cd=d.doc_kind_cd, erp_doc_no=d.erp_doc_no, appr_round=d.appr_round,
                      form_name_snap=(doc.get("form_name") or "")[:50], drafter_emp_no=d.drafter_emp_no,
                      sec_grade=code("1508", doc["sec_grade"], session=s), link_state=code("4508", "진행", session=s),
                      submitted_at=ctx.get("submitted_at") or at, last_event_serl=0, last_ack_serl=0,
                      notify_state=_ss(s, "성공"), done_acked_yn=False, reply_cnt=0)
        s.add(link)
        s.flush()
    assert link is not None
    m = map_by_seq(link.map_seq, session=s) or {}
    if event == "협조" and not m.get("send_coop"):  # 4: 순번도 행도 없다
        return
    actor = actor_emp_no or doc.get("drafter_emp_no")
    payload, sent, _ = _body(s, link, doc, m, event, actor, comment, ctx, at)
    serl = if_next_seq(IF_NO, link.doc_id, session=s)  # 6: 순번을 먼저 받아 본문에 싣는다(01이 그 순번을 쓴다)
    payload["event_serl"] = serl
    outbox = if_enqueue(IF_NO, link.doc_id, payload, "ap_doc", doc_seq, link.sec_grade, session=s)
    line_kind = ctx.get("line_kind")
    done = event == "완료"
    s.add(ExEvent(link_seq=link.link_seq, event_serl=serl, event_kind=code("4505", event, session=s), actor_emp_no=actor,
                  actor_name=payload["actor_name"] or actor, line_no=None if done else ctx.get("line_no"),
                  line_kind=code("2506", line_kind, session=s) if (line_kind and not done) else None,
                  acting_yn=bool(ctx.get("acting_yn")) and not done and event != "상신",
                  orig_emp_no=payload.get("orig_emp_no"), comment_sent_yn=sent, event_at=at, outbox_seq=outbox,
                  send_state=_ss(s, "대기"), erp_skipped_yn=False))
    link.last_event_serl = serl  # 7
    if link.notify_wait_since is None:
        link.notify_wait_since = clock.now()
    if event == "반려":
        link.link_state, link.ended_at = code("4508", "반려", session=s), at
    elif event == "회수":
        link.link_state, link.ended_at = code("4508", "회수", session=s), at
    elif done:
        link.link_state, link.ended_at, link.doc_no = code("4508", "완료", session=s), at, ctx.get("doc_no") or doc.get("doc_no")
    s.flush()
    recompute_notify(s, link)
    if event == "상신":  # 8: 커밋 뒤 바로 한 번 보내 본다
        if_dispatch_soon(outbox, session=s)


# ---------------------------------------------------------------- 통지 상태 계산


def recompute_notify(s: Session, link: ExLink) -> str:
    """`ex_link.notify_state`(보낸 이벤트 중 가장 나쁜 상태)와 `notify_wait_since`(가장 오래 기다리는 `대기`를 쌓은 때)를 다시 계산한다."""
    evs = s.scalars(select(ExEvent).where(ExEvent.link_seq == link.link_seq)).all()
    names = [code_name(e.send_state, session=s) for e in evs]
    state = next((n for n in WORST if n in names), "성공")
    link.notify_state = _ss(s, state)
    waits = [e.created_at for e, n in zip(evs, names) if n == "대기" and e.created_at]
    link.notify_wait_since = min(waits) if waits else None
    if state == "대기" and link.notify_wait_since is None:
        link.notify_wait_since = clock.now()
    s.flush()
    return state


def _cancel_later(s: Session, link: ExLink, from_serl: int, reason: str) -> int:
    n = 0
    wait, cancel = _ss(s, "대기"), _ss(s, "취소")
    for e in s.scalars(select(ExEvent).where(ExEvent.link_seq == link.link_seq, ExEvent.event_serl >= from_serl,
                                             ExEvent.send_state == wait)):
        e.send_state, e.last_error = cancel, reason[:500]
        n += 1
    s.flush()
    return n


# ---------------------------------------------------------------- ex_on_send_result


def _parse_summary(resp: str | None) -> dict:
    try:
        v = json.loads(resp or "")
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}


def _err(http_status: int | None, resp: str | None) -> str | None:
    """마지막 오류 요약: `HTTP 503 {…}`(연결 오류면 문구만)."""
    text = ((f"HTTP {http_status} " if http_status else "") + (resp or "")).strip()
    return text[:500] or None


def ex_on_send_result(outbox_seq: int, if_key: str, seq_no: int | None, outcome: str, http_status: int | None, resp: str | None,
                      *, session: Session | None = None) -> None:
    """7.6절 표. `outcome`은 성공·재시도·실패·취소. 01이 결과 리스너를 부르는 별도 트랜잭션 안에서 돈다."""
    s = S(session)
    link = link_by_doc_id(s, if_key)
    if link is None or seq_no is None:
        return
    ev = s.get(ExEvent, (link.link_seq, seq_no))
    if ev is None:
        return
    ev.http_status = http_status
    kind = code_name(ev.event_kind, session=s)
    now = clock.now()
    if outcome == "성공":
        info = _parse_summary(resp)
        ev.send_state, ev.acked_at, ev.last_error = _ss(s, "성공"), now, None
        ev.erp_skipped_yn = info.get("processed") == 0  # ERP가 "이미 처리한 순번"으로 무시했다(skipped 1)
        link.last_ack_serl = max(link.last_ack_serl or 0, seq_no)
        link.last_notified_at = now
        if kind == "완료":
            link.done_acked_yn = True
    elif outcome == "재시도":  # 5xx·시간 초과: 대기 그대로
        ev.send_state, ev.last_error = _ss(s, "대기"), _err(http_status, resp)
    elif outcome == "취소":  # 01-21에서 사람이 취소: 뒤 순번도 보내지 않는다
        ev.send_state, ev.last_error = _ss(s, "취소"), (resp or "사람이 취소했습니다.")[:500]
        _cancel_later(s, link, seq_no + 1, "앞 순번을 사람이 취소했습니다.")
    elif http_status == 409 and kind == "상신":
        _reject_submit(s, link, ev, resp)
    else:  # 그 밖의 4xx, 재시도를 다 쓴 5xx
        ev.send_state, ev.last_error = _ss(s, "실패"), _err(http_status, resp)
    s.flush()
    recompute_notify(s, link)


def _reject_submit(s: Session, link: ExLink, ev: ExEvent, resp: str | None) -> None:
    """409 상신 거절의 처리(7.6절 1~5, 개요 G9)."""
    message = ((_parse_summary(resp).get("message")) or resp or "ERP가 상신을 받지 않았습니다.")[:500]
    now = clock.now()
    ev.send_state, ev.last_error = _ss(s, "거절"), f"ERP 409: {message}"[:500]
    link.link_state, link.reject_reason, link.ended_at = code("4508", "ERP거절", session=s), message, now  # 1
    acted = [ln for ln in doc_line_get(link.doc_seq, True, session=s) if ln.get("acted_at") and ln["line_kind"] in ("결재", "협조")]
    closed = ap_close_by_erp(link.doc_seq, message, ev.event_serl, session=s)  # 2: 03이 문서를 회수로 닫는다(ex_emit을 부르지 않는다)
    if_cancel_rest(IF_NO, link.doc_id, ev.event_serl + 1, "ERP 상신 거절", session=s)  # 3
    _cancel_later(s, link, ev.event_serl + 1, "ERP 상신 거절")
    # 4: 작성 건은 `상신됨` 그대로 둔다. 5: EX-SUBMIT-REJECTED
    doc = doc_get(link.doc_seq, session=s) or {}
    m = map_by_seq(link.map_seq, session=s) or {}
    rcpt: list[tuple[int, str]] = []
    u = user_of_emp(link.drafter_emp_no, session=s)
    if u:
        rcpt.append((u, "기안자"))
    for ln in acted:
        role = "협조자" if ln["line_kind"] == "협조" else "결재자"
        for emp in {ln["emp_no"], (ln.get("acting") or {}).get("emp_no")} - {None}:
            uu = user_of_emp(emp, session=s)
            if uu:
                rcpt.append((uu, role))
    rcpt += [(a, "결재관리자") for a in admin_users(s, "APPRADMIN")]
    notify(s, "EX-SUBMIT-REJECTED", rcpt, {"ref_table": "ap_doc", "ref_seq": link.doc_seq},
           {"doc_title": doc.get("title") or "", "doc_kind_name": m.get("doc_kind_name") or link.doc_kind_cd,
            "erp_doc_no": link.erp_doc_no, "appr_round": link.appr_round, "doc_id": link.doc_id, "reason": message},
           f"DOC:{link.doc_id}", sec_grade=link.sec_grade)
    _ = closed


# ---------------------------------------------------------------- ex_notify_state


def ex_notify_state(doc_seq: int, *, session: Session | None = None) -> dict | None:
    """9.3절: `{state: 정상·대기·실패·거절·취소, pending_count, oldest_wait_at, last_error, done_acked, reject_reason}` 또는 None(일반 문서).
    `state`는 `ex_link.notify_state`를 옮기되 `성공`만 `정상`이다. 더한 칸: `warn`(대기가 `ex.notify_warn_min`을 넘음 — 03-04는 이때만 "ERP 통지 대기"를
    보이면 7.6절 표와 같다), `failed_count`."""
    s = S(session)
    link = _link_by_doc(s, doc_seq)
    if link is None:
        return None
    evs = s.scalars(select(ExEvent).where(ExEvent.link_seq == link.link_seq).order_by(ExEvent.event_serl)).all()
    st = code_name(link.notify_state, session=s)
    waits = [e for e in evs if code_name(e.send_state, session=s) == "대기"]
    oldest = min((e.created_at for e in waits if e.created_at), default=None)
    errs = [e.last_error for e in evs if e.last_error]
    warn_min = env_int("ex.notify_warn_min", 10, session=s)
    warn = bool(oldest and (clock.now() - oldest).total_seconds() >= warn_min * 60)
    return {"state": "정상" if st == "성공" else st, "pending_count": len(waits), "oldest_wait_at": oldest,
            "last_error": errs[-1] if errs else None, "done_acked": bool(link.done_acked_yn), "reject_reason": link.reject_reason,
            "warn": warn, "failed_count": sum(1 for e in evs if code_name(e.send_state, session=s) in ("실패", "거절", "취소"))}
