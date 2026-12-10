"""작성 건을 읽고 닫는 처리와 03·02가 부르는 처리 (그룹웨어 04 4.2절, 7.5절, 7.10절, 9.3절).

| 처리 | 부르는 곳 | 하는 일 |
|---|---|---|
| `ex_draft_get(draft_seq)` | 03 `doc_create_from_draft`·상신 | 작성 건 한 건(9.3절 출력) |
| `ex_draft_check(draft_seq, user_seq=None, at=None)` | 03 상신·`AP.DAILY` | 상신 직전 검사 `{ok, reason, submit_deadline}`(7.5절) |
| `ex_form_open_drafts(form_seq)` | 02 양식 `사용 안 함` 잠금 | `작성중` 작성 건 수 |
| `ex_is_erp_form(form_seq)` | 03·02-01 | 연동 양식인지 |
| `draft_mark_submitted(draft_seq, doc_seq)` | 뒤 묶음의 `ex_emit('상신')` | 작성 건을 `상신됨`으로 닫는다 |
| `draft_cancel(draft_seq, reason, user)` | 뒤 묶음의 04-05 [작성 건 취소] | 작성 건을 `취소`로 닫고 `EX-DRAFT-CANCELED` |
| `draft_expire_due(now)` | `EX.DRAFT.EXPIRE` | 유효 시각이 지난 `작성중`을 `만료`로 |

모두 커밋하지 않는다. 시각은 한국 표준시이고 `plant_common.clock`을 쓴다.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid, NotFound

from ..fm.services import form_get
from ..og.services import emp_get, emp_of_user
from ..sy.attach_services import attach_import_status
from ..sy.services import env_int
from .mapping import map_by_form, map_by_seq
from .models import ExDraft
from .notify import audit_users, notify
from .util import ST_CANCELED, ST_DOING, ST_EXPIRED, ST_SUBMITTED, S

_FMT = "%Y-%m-%d %H:%M"


def _st(s: Session, name: str) -> str:
    return code("4501", name, session=s)


def draft_by_no(draft_no: str, *, session: Session | None = None) -> ExDraft | None:
    s = S(session)
    return s.scalars(select(ExDraft).where(ExDraft.draft_no == draft_no)).first()


def _margin(s: Session) -> timedelta:
    return timedelta(minutes=env_int("ex.submit_margin_min", 2, session=s))


def ex_draft_get(draft_seq: int, *, session: Session | None = None) -> dict | None:
    """9.3절 출력. 작성 건이 없으면 None. `status`는 4501의 이름(작성중·상신됨·만료·취소), `sec_grade`·`data_origin`은 이름(03이 코드·이름 둘 다 받는다),
    `body`는 02 7.2절 모양의 본문(`src: "ERP"` 조각), `body_hash`는 03이 상신 때 02 `form_body_check`의 `erp_hash`와 견주는 값,
    `suggested`는 02 `line_suggest`의 출력(JSON을 푼 것). 만료·취소 뒤 7일이 지나 본문을 비웠으면 `body`·`suggested`가 None."""
    s = S(session)
    d = s.get(ExDraft, draft_seq)
    if d is None:
        return None
    m = map_by_seq(d.map_seq, session=s) or {}
    form = form_get(d.form_seq, session=s) or {}
    return {
        "draft_seq": d.draft_seq, "draft_no": d.draft_no, "status": code_name(d.status, session=s),
        "drafter_emp_no": d.drafter_emp_no, "draft_dept_cd": d.draft_dept_cd, "form_cd": form.get("form_cd"),
        "doc_kind_cd": d.doc_kind_cd, "doc_kind_name": m.get("doc_kind_name"), "erp_doc_no": d.erp_doc_no,
        "appr_round": d.appr_round, "title": d.title, "body": json.loads(d.body_json) if d.body_json else None,
        "body_hash": d.body_hash, "amount": d.amount, "pjt_no": d.pjt_no, "pjt_pm_emp_no": d.pjt_pm_emp_no,
        "sec_grade": code_name(d.sec_grade, session=s), "data_origin": code_name(d.data_origin, session=s),
        "attach_group_seq": d.attach_group_seq, "suggested": json.loads(d.suggested_json) if d.suggested_json else None,
        "expires_at": d.expires_at, "submit_deadline": d.expires_at - _margin(s),
    }


def ex_draft_check(draft_seq: int, user_seq: int | None = None, at: datetime | None = None, *,
                   session: Session | None = None) -> dict:
    """7.5절 `{ok, reason, submit_deadline}`. 위에서부터 처음 걸리는 것: `취소`·`이미 상신`·`만료`(상태 `만료` 또는 `at` ≥ 유효 시각 − 여유)·
    `다른 기안자`(`user_seq`가 있을 때)·`매핑 사용 안 함`(매핑 `사용` 꺼짐 또는 양식 `사용 안 함`)·`첨부 받는 중`·`첨부 실패`.
    `user_seq`가 None이면 기안자 검사를 건너뛴다(03 `AP.DAILY`가 사람 없이 부른다). 작성 건이 없으면 `작성 건 없음`."""
    s = S(session)
    d = s.get(ExDraft, draft_seq)
    if d is None:
        return {"ok": False, "reason": "작성 건 없음", "submit_deadline": None}
    deadline = d.expires_at - _margin(s)
    at = at or clock.now()

    def no(reason: str) -> dict:
        return {"ok": False, "reason": reason, "submit_deadline": deadline}

    st = code_name(d.status, session=s)
    if st == ST_CANCELED:
        return no("취소")
    if st == ST_SUBMITTED:
        return no("이미 상신")
    if st == ST_EXPIRED or at >= deadline:
        return no("만료")
    if user_seq is not None and emp_of_user(user_seq, session=s) != d.drafter_emp_no:
        return no("다른 기안자")
    m = map_by_seq(d.map_seq, session=s)
    form = form_get(d.form_seq, session=s)
    if m is None or not m["use"] or form is None or not form["use_yn"]:
        return no("매핑 사용 안 함")
    if d.attach_group_seq:
        st_att = attach_import_status(d.attach_group_seq, session=s)
        if st_att["pending"] > 0:
            return no("첨부 받는 중")
        if st_att["failed"] > 0:
            return no("첨부 실패")
    return {"ok": True, "reason": None, "submit_deadline": deadline}


def ex_form_open_drafts(form_seq: int, *, session: Session | None = None) -> dict:
    """02가 연동 양식을 `사용 안 함`으로 바꾸기 전에 부른다(7.1절): `{drafts: 작성중 작성 건 수, doc_kind_cd}`."""
    s = S(session)
    n = s.scalar(select(func.count()).select_from(ExDraft).where(ExDraft.form_seq == form_seq, ExDraft.status == _st(s, ST_DOING))) or 0
    m = map_by_form(form_seq, session=s)
    return {"drafts": int(n), "doc_kind_cd": m["doc_kind_cd"] if m else None}


def ex_is_erp_form(form_seq: int, *, session: Session | None = None) -> dict:
    """연동 양식 여부: `{is_erp: 매핑이 그 양식을 가리킴, doc_kind_cd, map_use}`."""
    s = S(session)
    m = map_by_form(form_seq, session=s)
    return {"is_erp": m is not None, "doc_kind_cd": m["doc_kind_cd"] if m else None, "map_use": m["use"] if m else None}


# ---------------------------------------------------------------- 작성 건을 닫는 처리 (4.2절)


def draft_mark_submitted(draft_seq: int, doc_seq: int | None = None, at: datetime | None = None, *,
                         session: Session | None = None) -> ExDraft:
    """상신 때 작성 건을 `상신됨`으로 닫는다(4.2절). 뒤 묶음의 `ex_emit('상신')`이 같은 트랜잭션에서 부른다.
    토큰이 남아 있으면 지운다(`token_void_reason` `사용`). `작성중`이 아니면 `Conflict`."""
    s = S(session)
    d = s.get(ExDraft, draft_seq)
    if d is None:
        raise NotFound("작성 건을 찾을 수 없습니다.")
    if code_name(d.status, session=s) != ST_DOING:
        raise Conflict(f"작성중인 작성 건만 상신됨으로 닫을 수 있습니다(지금 {code_name(d.status, session=s)}).")
    d.status = _st(s, ST_SUBMITTED)
    d.submitted_at = at or clock.now()
    if doc_seq is not None:
        d.doc_seq = doc_seq
    if d.token_hash is not None or d.token_void_reason != "사용":
        d.token_hash, d.token_void_reason = None, "사용"
    s.flush()
    return d


def _label(s: Session, user: Any) -> str:
    """알림에 보일 사람 이름. `user`는 user_seq(int)나 `Principal`(`user_name`)."""
    seq = getattr(user, "user_seq", user)
    name = getattr(user, "user_name", None)
    if not name and isinstance(seq, int):
        emp = emp_of_user(seq, session=s)
        name = (emp_get(emp, session=s) or {}).get("name") if emp else None
    return name or "시스템"


def draft_cancel(draft_seq: int, reason: str, user: Any = None, *, session: Session | None = None) -> ExDraft:
    """작성 건 취소(4.2절, 5.5절 [작성 건 취소]). `작성중`만, 사유 필수(200자). 토큰을 지우고(`취소`) `EX-DRAFT-CANCELED`(기안자, 보안감사)를 보낸다.
    권한(기능 `EX.DRAFT.CANCEL` + 결재관리자 2단계 인증 세션)은 부르는 화면이 본다. `user`는 user_seq나 `Principal`."""
    s = S(session)
    reason = (reason or "").strip()
    if not reason:
        raise Invalid("취소 사유를 적으십시오.")
    if len(reason) > 200:
        raise Invalid("취소 사유는 200자까지입니다.")
    d = s.get(ExDraft, draft_seq)
    if d is None:
        raise NotFound("작성 건을 찾을 수 없습니다.")
    if code_name(d.status, session=s) != ST_DOING:
        raise Conflict("작성중인 작성 건만 취소할 수 있습니다.")
    now = clock.now()
    d.status = _st(s, ST_CANCELED)
    d.token_hash, d.token_void_reason = None, "취소"
    d.closed_at, d.close_reason = now, reason
    s.flush()
    m = map_by_seq(d.map_seq, session=s) or {}
    rcpt = [(d.drafter_user_seq, "기안자")] + [(u, "보안감사") for u in audit_users(s)]
    notify(s, "EX-DRAFT-CANCELED", rcpt, {"ref_table": "ex_draft", "ref_seq": d.draft_seq},
           {"draft_no": d.draft_no, "doc_kind_name": m.get("doc_kind_name") or d.doc_kind_cd, "erp_doc_no": d.erp_doc_no,
            "canceled_by": _label(s, user), "reason": reason}, f"DRAFT:{d.draft_no}", sec_grade=d.sec_grade)
    return d


def draft_expire_due(now: datetime | None = None, *, session: Session | None = None) -> int:
    """`EX.DRAFT.EXPIRE`의 본체(7.10절): 상태 `작성중`이고 유효 시각 ≤ 지금인 작성 건을 `만료`로(토큰 지움, `closed_at`).
    그 작성 건으로 03 문서가 만들어졌으면(`doc_seq`) 기안자에게 `EX-DRAFT-EXPIRED`. 만료로 바꾼 건수를 돌려준다."""
    s = S(session)
    now = now or clock.now()
    rows = s.scalars(select(ExDraft).where(ExDraft.status == _st(s, ST_DOING), ExDraft.expires_at <= now)
                     .order_by(ExDraft.draft_seq)).all()
    for d in rows:
        d.status = _st(s, ST_EXPIRED)
        d.token_hash, d.token_void_reason = None, "만료"
        d.closed_at = now
        s.flush()
        if d.doc_seq:
            m = map_by_seq(d.map_seq, session=s) or {}
            notify(s, "EX-DRAFT-EXPIRED", [(d.drafter_user_seq, "기안자")], {"ref_table": "ex_draft", "ref_seq": d.draft_seq},
                   {"doc_kind_name": m.get("doc_kind_name") or d.doc_kind_cd, "erp_doc_no": d.erp_doc_no,
                    "appr_round": d.appr_round, "received_at": d.received_at.strftime(_FMT),
                    "expires_at": d.expires_at.strftime(_FMT)}, f"DRAFT:{d.draft_no}", sec_grade=d.sec_grade)
    return len(rows)
