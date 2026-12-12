"""승인 게이트 API (AI 01 5절). 화면 H10(헬프데스크)·H07(승인함)이 쓴다.

직원(EMP·EXT·IT-OPS 본인, 관리자 제외). 확인 버튼은 대화 턴의 `button`(`GET /api/v1/hd/conversations/{id}`)에 그려진다.

| 주소 | 하는 일 | 감사 사건 |
|---|---|---|
| `POST /api/v1/hd/turns/{turn_id}/request` | 확인 버튼. 같은 대상·종류의 열린 건이 있으면 `{existing: true, approval_no}`, 없으면 메일 인증번호를 보낸다 | — |
| `POST /api/v1/hd/turns/{turn_id}/confirm` | `{code}` 인증번호 → ERP 재직·계정 상태 재확인 → 승인 건 | `승인요청`(거절이면 결과에 코드) |
| `GET /api/v1/hd/requests` | 내 승인 건 진행 상황 | — |
| `POST /api/v1/hd/requests/{no}/cancel` | 요청자 취소(`요청됨`일 때만) | `취소` |

IT-OPS(사번이 있는 사람만. `hubadmin`은 승인하지 않는다):

| 주소 | 하는 일 | 감사 사건 |
|---|---|---|
| `GET /api/v1/ap/requests?state=` | 대기·처리 목록(기본 전부, 최근 200) | — |
| `GET /api/v1/ap/requests/{no}` | 상세: 근거(요청 시점 계정 상태·재직), 에이전트 의견(따로), 처리·실행 결과 | — |
| `GET /api/v1/ap/requests/{no}/conversation` | 직원이 대화에 쓴 글을 승인자가 직접 연다 | `본문열람` |
| `POST /api/v1/ap/requests/{no}/mfa` | 승인용 인증번호를 승인자 메일로(승인마다 다시) | — |
| `POST /api/v1/ap/requests/{no}/approve` | `{code, note?}` → 상태 재조회 → `승인`(실행기가 실행) 또는 `취소`(이미 해결, 409 `already_resolved`) | `승인`·`취소` |
| `POST /api/v1/ap/requests/{no}/reject` | `{note?}` 반려 | `반려` |
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy import select

from plant_common import clock
from plant_common.errors import AppError, Conflict
from plant_common.web import Principal, SessionAuth

from ..au import services as au
from ..sy.deps import require_groups
from ..sy.models import SyUser
from ..sy.services import EMP, EXT, IT_OPS
from . import services as ap
from .models import ApRequest


def _user(s, p: Principal) -> SyUser:
    return s.get(SyUser, p.user_seq)


def build_ap_router(database, sa: SessionAuth, secret: str) -> APIRouter:
    r = APIRouter(tags=["ap"])
    staff = require_groups(sa, EMP, EXT, IT_OPS, allow_admin=False)
    itops = require_groups(sa, IT_OPS, allow_admin=False)

    def _audit(ev: str, p: Principal, req: dict | None, *, result: str = "성공", target: str | None = None,
               detail: dict | None = None, on_behalf: str | None = None, agent_cd: str | None = None) -> None:
        au.record(ev, actor_kind=au.PERSON, actor_id=p.user_id, on_behalf=on_behalf or (req or {}).get("target_emp_no"),
                  agent_cd=agent_cd or (req or {}).get("agent_cd"), target=target or (req or {}).get("approval_no"),
                  result=result, detail=detail)

    # ---------------------------------------------------------------- 직원 (H10)

    @r.post("/api/v1/hd/turns/{turn_id}/request", summary="확인 버튼: 메일 인증번호 보내기 (5.2절 1)")
    def request_start(turn_id: int, p: Principal = Depends(staff)):
        with database.session() as s:
            return ap.start_request(s, _user(s, p), turn_id, secret=secret)

    @r.post("/api/v1/hd/turns/{turn_id}/confirm", summary="인증번호 확인 → 승인 건 (5.2절 1~3)")
    def request_confirm(turn_id: int, body: dict = Body(...), p: Principal = Depends(staff)):
        digits = str(body.get("code") or "")
        err: AppError | None = None
        mfa_at = None
        with database.session() as s:  # 틀린 횟수가 남도록 커밋한 뒤에 거절한다
            try:
                u = _user(s, p)
                prop = ap.proposal_of_turn(s, turn_id, p.user_seq)
                ap.verify_request_code(s, u, turn_id, digits, secret=secret)
                mfa_at = clock.now()
            except AppError as e:
                err = e
        if err is not None:
            raise err
        meta = {"kind": prop.kind, "system": prop.system, "turn_id": turn_id, "conversation_id": prop.conversation_seq}
        try:
            with database.session() as s:
                req, created = ap.create_request(s, _user(s, p), turn_id, mfa_at=mfa_at)
                out = ap.request_json(s, req)
                full = ap.request_json(s, req, full=True)
        except AppError as e:
            _audit("승인요청", p, None, result=e.code[:30], target=f"턴 {turn_id}", on_behalf=p.emp_no,
                   agent_cd=prop.agent_cd, detail={**meta, "refused": e.code, "message": e.message[:200]})
            raise
        if created:
            _audit("승인요청", p, full, detail={**meta, "evidence": full["evidence"], "employment": full["employment"]})
        return {**out, "existing": not created}

    @r.get("/api/v1/hd/requests", summary="내 승인 건")
    def my_requests(p: Principal = Depends(staff)):
        with database.session() as s:
            rows = s.scalars(select(ApRequest).where(ApRequest.requester_user_seq == p.user_seq)
                             .order_by(ApRequest.ap_seq.desc()).limit(100))
            return {"requests": [ap.request_json(s, x) for x in rows]}

    @r.post("/api/v1/hd/requests/{approval_no}/cancel", summary="요청자 취소")
    def my_cancel(approval_no: str, p: Principal = Depends(staff)):
        with database.session() as s:
            req = ap.get_request(s, approval_no)
            ap.cancel(s, req, _user(s, p))
            full = ap.request_json(s, req, full=True)
            out = ap.request_json(s, req)
        _audit("취소", p, full, detail={"reason": "요청자 취소"})
        return out

    # ---------------------------------------------------------------- IT-OPS 승인함 (H07)

    @r.get("/api/v1/ap/requests", summary="승인함 목록")
    def list_requests(state: str | None = Query(default=None), p: Principal = Depends(itops)):
        with database.session() as s:
            q = select(ApRequest).order_by(ApRequest.ap_seq.desc()).limit(200)
            if state:
                if state not in (*ap.OPEN_STATES, *ap.FINAL_STATES):
                    raise Conflict("모르는 상태입니다.", code="invalid_state")
                q = q.where(ApRequest.state == ap.st(state, s))
            return {"requests": [ap.request_json(s, x, full=True) for x in s.scalars(q)], "pending": ap.open_count(s)}

    @r.get("/api/v1/ap/requests/{approval_no}", summary="승인 건 상세")
    def show_request(approval_no: str, p: Principal = Depends(itops)):
        with database.session() as s:
            return ap.request_json(s, ap.get_request(s, approval_no), full=True)

    @r.get("/api/v1/ap/requests/{approval_no}/conversation", summary="요청 대화 열기(본문열람)")
    def show_conversation(approval_no: str, p: Principal = Depends(itops)):
        from ..ag import services as ag
        from ..ag.models import AgTurn

        with database.session() as s:
            req = ap.get_request(s, approval_no)
            turns = [{"turn_id": t.turn_seq, "speaker": t.speaker, "text": ag.turn_text(t), "masked": t.masked,
                      "template_id": t.template_id, "created_at": ap.iso(t.created_at)}
                     for t in s.scalars(select(AgTurn).where(AgTurn.conversation_seq == req.conversation_seq)
                                        .order_by(AgTurn.turn_seq))]
            full = ap.request_json(s, req, full=True)
        _audit("본문열람", p, full, target=f"대화 {full['conversation_id']}",
               detail={"approval_no": approval_no, "turns": len(turns)})
        return {"approval_no": approval_no, "conversation_id": full["conversation_id"], "turns": turns}

    @r.post("/api/v1/ap/requests/{approval_no}/mfa", summary="승인용 인증번호 보내기 (5.2절 5)")
    def approve_mfa(approval_no: str, p: Principal = Depends(itops)):
        err: AppError | None = None
        out = None
        with database.session() as s:  # 만료 처리가 남도록 커밋한 뒤 거절한다
            try:
                out = ap.start_approval(s, ap.get_request(s, approval_no), _user(s, p), secret=secret)
            except AppError as e:
                err = e
        if err is not None:
            raise err
        return out

    @r.post("/api/v1/ap/requests/{approval_no}/approve", summary="승인 (5.2절 4~6)")
    def approve(approval_no: str, body: dict = Body(...), p: Principal = Depends(itops)):
        digits = str(body.get("code") or "")
        note = body.get("note") if isinstance(body.get("note"), str) else None
        err: AppError | None = None
        with database.session() as s:  # 틀린 인증번호 횟수·만료가 남도록 커밋한 뒤 거절한다
            try:
                mfa_at = ap.verify_approval_code(s, ap.get_request(s, approval_no), _user(s, p), digits, secret=secret)
            except AppError as e:
                err = e
        if err is not None:
            raise err
        with database.session() as s:
            req = ap.get_request(s, approval_no)
            new_state = ap.approve(s, req, _user(s, p), mfa_at=mfa_at, note=note)
            full = ap.request_json(s, req, full=True)
        detail = {"approve_check": full["approve_check"], "mfa_at": full["approver_mfa_at"], "kind": full["kind"],
                  "system": full["system"]}
        if new_state == ap.ST_CANCELED:
            _audit("취소", p, full, result="이미 해결", detail={**detail, "reason": full["cancel_reason"]})
            raise Conflict(f"승인 직전에 다시 보니 이미 해결되어 취소했습니다({full['cancel_reason']}).",
                           code="already_resolved", state=ap.ST_CANCELED)
        _audit("승인", p, full, detail=detail)
        return full

    @r.post("/api/v1/ap/requests/{approval_no}/reject", summary="반려")
    def reject(approval_no: str, body: dict = Body(default={}), p: Principal = Depends(itops)):
        note = body.get("note") if isinstance(body.get("note"), str) else None
        err: AppError | None = None
        with database.session() as s:
            try:
                req = ap.get_request(s, approval_no)
                ap.reject(s, req, _user(s, p), note)
                full = ap.request_json(s, req, full=True)
            except AppError as e:
                err = e
        if err is not None:
            raise err
        _audit("반려", p, full, detail={"note": bool(note)})
        return full

    return r
