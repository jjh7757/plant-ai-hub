"""IF-GW-02 결재상신 받기: `POST /if/v1/gw/drafts` (그룹웨어 04 7.2절, 9.2절, 연동 계약 4.1절). ERP `sy/appr.py`의 `submit`이 부른다.

동기 호출이고 `secret_response=True`다: 응답의 작성 화면 주소(`compose_url`)가 일회용 토큰을 담은 비밀이라 01은 `if_log`에 주소의 SHA-256 앞 12자와
유효 시각만 남기고, 같은 요청 ID가 다시 오면 409 `duplicate_request`(주소 없음)로 답한다. ERP는 새 요청 ID로 한 번 다시 부르고 그것은 7.2절 ⑦의 재발급이다.

응답: 200 `{result: "ok", draft_no, compose_url, expires_at, reissued, suggest: {blocks, warnings}, warnings}`.
422 `{result: "error", code, message}`: 문서종류없음·양식코드다름·양식사용안함·기안자불가·기안부서없음·본문형식·금액불일치·PM없음·첨부형식.
409: 회차종료·회차지남·회차만료. 거절 기록(`ex_draft_reject`)은 요청 트랜잭션이 되돌려져도 남도록 따로 연 세션에서 커밋한다(7.2절 첫머리).
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import func, select, update

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import AppError
from plant_common.system import cfg

from gw.core import InboundRequest, SyncResult, if_endpoint

from ...ifm.models import IfLog  # noqa: F401  (기록은 01이 남긴다)
from ..models import ExDocMap, ExDraftReject
from ..notify import admin_users, notify
from ..receive import REJECT_CODES, _keys, receive_draft

log = logging.getLogger("gw.ex.if02")


def _if_key(p: Any) -> str | None:
    if not isinstance(p, dict):
        return None
    return f"{p.get('doc_kind_cd')}|{p.get('erp_doc_no')}|{p.get('appr_round')}"


@if_endpoint("IF-GW-02", "/gw/drafts", sync=True, secret_response=True, key_of=_if_key)
def ex_receive_draft(req: InboundRequest) -> SyncResult:
    try:
        body = receive_draft(req.session, req.payload, req.request_id)
    except AppError as e:
        if e.status in (409, 422) and e.code in REJECT_CODES:
            # 요청 트랜잭션은 이 예외로 어차피 되돌려진다. 거절 기록을 따로 연 세션에서 커밋하기 전에 먼저 되돌린다:
            # 받는 처리가 이미 쓴 것(⑦ 뒤의 매핑 `erp_seen_*` UPDATE 등)이 있으면 SQLite 파일 DB에서는 그 쓰기 잠금 때문에
            # 기록 세션이 5초 기다린 뒤 `database is locked`로 실패해 거절 기록이 남지 않았다.
            req.session.rollback()
            _record_reject(req.payload if isinstance(req.payload, dict) else {}, req.request_id, e)
        raise
    return SyncResult(body=body, status=200, if_key=_if_key(req.payload),
                      log_detail=f"작성 건 {body['draft_no']}" + (" 재발급" if body["reissued"] else ""))


def _record_reject(p: dict, request_id: str, e: AppError) -> None:
    """`ex_draft_reject` 한 줄(7.2절). 별도 세션에서 커밋한다. 양식코드다름이면 `EX-MAP-MISMATCH`(하루 한 번)와 매핑의 `erp_seen_*`도 남긴다.
    본문 값(금액·품명)은 `message`에 넣지 않는다 — 받는 처리의 문구에는 값이 없다."""
    db = cfg().database
    s = db.new_session()
    try:
        k = _keys(p)
        now = clock.now().replace(microsecond=0)
        s.add(ExDraftReject(received_at=now, if_request_id=(request_id or "")[:36], doc_kind_cd=k["doc_kind_cd"] or "-",
                            erp_doc_no=k["erp_doc_no"], appr_round=k["appr_round"], drafter_emp_no=k["drafter_emp_no"],
                            erp_form_cd=k["erp_form_cd"], http_status=e.status, reason_cd=code("4509", e.code, session=s),
                            message=e.message[:500]))
        s.flush()
        if e.code == "양식코드다름":
            m = s.scalars(select(ExDocMap).where(ExDocMap.doc_kind_cd == k["doc_kind_cd"])).first()
            if m is not None:
                s.execute(update(ExDocMap).where(ExDocMap.map_seq == m.map_seq).values(
                    erp_seen_form_cd=k["erp_form_cd"], erp_seen_kind_name=p.get("doc_kind_name") or None,
                    erp_seen_confirm_name=p.get("confirm_name") or None, erp_seen_at=now))
                rej = code("4509", "양식코드다름", session=s)
                n, first = s.execute(select(func.count(), func.min(ExDraftReject.received_at)).where(
                    ExDraftReject.doc_kind_cd == m.doc_kind_cd, ExDraftReject.reason_cd == rej)).one()
                rcpt = [(u, "결재관리자") for u in admin_users(s, "APPRADMIN")] + [(u, "시스템관리자") for u in admin_users(s, "SYSADMIN")]
                from ...fm.services import form_get

                form = form_get(m.form_seq, session=s) or {}
                notify(s, "EX-MAP-MISMATCH", rcpt, {"ref_table": "ex_doc_map", "ref_seq": m.map_seq},
                       {"doc_kind_cd": m.doc_kind_cd, "gw_form_cd": form.get("form_cd") or "", "erp_form_cd": k["erp_form_cd"] or "",
                        "first_at": first.strftime("%Y-%m-%d %H:%M") if first else "", "reject_count": n},
                       f"MAP:{m.doc_kind_cd}")
        s.commit()
    except Exception:  # 거절 기록의 실패가 거절 응답을 막지 않는다
        s.rollback()
        log.exception("IF-GW-02 거절 기록 실패")
    finally:
        s.close()
