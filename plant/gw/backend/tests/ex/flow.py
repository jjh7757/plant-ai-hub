"""04 뒤 절반 시험 도우미: ERP 견본 → IF-GW-02 → 열기 → 03 상신 → 처리(03 `ap_act`)까지 가는 짧은 길.

```python
doc = make_submitted(post, db, demo_client)              # B-2 구매품의(이하늘). dict(draft_no, draft_seq, doc_seq, doc_id, drafter)
act(db, doc["doc_id"], "150012", "협조")                    # 김도윤 협조 확인
events(db, doc["doc_id"])                                  # [(순번, 이벤트, 통지상태)]
```
"""

from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name

from gw.modules.ap.actions import ap_act
from gw.modules.ap.models import ApDoc
from gw.modules.ap.submit import ap_submit
from gw.modules.ex.models import ExDraft, ExEvent, ExLink
from gw.modules.ifm.models import IfOutbox
from gw.modules.sy.models import SyUser

from . import samples as sm
from .conftest import token_of

T0 = datetime(2026, 11, 18, 9, 12, 4)  # 7.13 B-2 받은 시각


def peer(app, handler=None, **kw):
    """가짜 ERP. 시계를 시연 날짜 앞으로 옮긴 채 키를 넣어(키 유효 시작이 그때) 시험의 고정 시각(2026-11~2027-01)에도 키가 유효하게 한다."""
    from tests.ifhelp import peer_erp

    clock.set_frozen(datetime(2026, 10, 1))
    try:
        return peer_erp(app, handler, **kw)
    finally:
        clock.set_frozen(None)


def uid(s, emp_no: str) -> int:
    from gw.modules.og.services import user_of_emp

    return user_of_emp(emp_no, session=s)


def make_submitted(post, db, demo_client, sample=sm.pur_pms, *, at: datetime | None = None, received: datetime | None = None,
                   comment: str = "상신합니다. 재가 바랍니다.", sec_grade: int | None = None) -> dict:
    """IF-GW-02 받기 → 기안자가 열기 → 03 상신. 시각을 `at`(기본 7.13 B-2의 09:20:11)에 고정한다."""
    clock.set_frozen(received or T0)
    p = sample()
    if sec_grade is not None:
        p["sec_grade"] = sec_grade
    r = post(p)
    assert r.status_code == 200, r.text
    no, tok = r.json()["draft_no"], token_of(r.json())
    drafter = p["drafter_emp_no"]
    o = demo_client(drafter).post(f"/api/v1/gw/ex/compose/{no}/open", json={"token": tok})
    assert o.status_code == 200, o.text
    clock.set_frozen(at or datetime(2026, 11, 18, 9, 20, 11))
    with db() as s:
        d = s.scalars(select(ExDraft).where(ExDraft.draft_no == no)).one()
        doc = s.get(ApDoc, d.doc_seq)
        res = ap_submit(doc.doc_seq, uid(s, drafter), comment, doc.row_ver, session=s)
        return {"draft_no": no, "draft_seq": d.draft_seq, "doc_seq": doc.doc_seq, "doc_id": res["doc_id"], "drafter": drafter}


def act(db, doc_id: str, emp_no: str, action: str, comment: str | None = None, opinion: str | None = None, at: datetime | None = None) -> dict:
    if at is not None:
        clock.set_frozen(at)
    with db() as s:
        doc = s.scalars(select(ApDoc).where(ApDoc.doc_id == doc_id)).one()
        return ap_act(doc_id, action, uid(s, emp_no), comment, opinion, doc.row_ver, session=s)


def events(db, doc_id: str) -> list[tuple]:
    """[(순번, 이벤트, 통지상태)]"""
    with db() as s:
        link = s.scalars(select(ExLink).where(ExLink.doc_id == doc_id)).one()
        return [(e.event_serl, code_name(e.event_kind), code_name(e.send_state))
                for e in s.scalars(select(ExEvent).where(ExEvent.link_seq == link.link_seq).order_by(ExEvent.event_serl))]


def outbox(db, doc_id: str) -> list[dict]:
    """대기열(IF-GW-03)의 건: [{seq, state, payload, outbox_seq}]"""
    with db() as s:
        return [{"seq": r.seq_no, "state": code_name(r.state), "payload": json.loads(r.payload), "outbox_seq": r.outbox_seq}
                for r in s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-03", IfOutbox.if_key == doc_id).order_by(IfOutbox.seq_no))]


def link_of(db, doc_id: str) -> dict:
    with db() as s:
        l = s.scalars(select(ExLink).where(ExLink.doc_id == doc_id)).one()
        return {c.key: getattr(l, c.key) for c in ExLink.__table__.columns}


def reply_body(doc_id: str, **kw) -> dict:
    """ERP가 확정성공 때 보내는 IF-GW-04 본문(ERP `_run_confirm`의 모양: `confirmed_at`은 ISO 일시, 구매품의)."""
    base = {"appr_doc_id": doc_id, "doc_kind_cd": "ApprovalReqPMS", "erp_doc_no": "PUApproReq202611160002", "appr_round": 2,
            "reply_serl": 1, "reply_kind": "확정성공", "reason": None, "erp_status": "결재완료", "erp_user_name": None,
            "confirm_name": "구매품의확정", "confirmed_at": "2026-11-19T10:02:41", "confirmer_emp_no": "070002",
            "confirmer_name": "배성훈", "result": {"confirm_name": "구매품의확정", "confirmed_at": "2026-11-19", "confirmer": "배성훈",
                                                    "erp_status": "결재완료"}, "slip_no": None, "acct_slip_no": None}
    base.update(kw)
    return base


def alerts(db, rule_cd: str) -> list[tuple]:
    """[(수신자 사용자ID, 중복 키, 닫혔나)]"""
    from gw.modules.nt.models import NtItem, NtRule

    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == rule_cd)).one()
        return [(u, k, c is not None) for u, k, c in s.execute(
            select(SyUser.user_id, NtItem.dedup_key, NtItem.closed_at).join(SyUser, SyUser.user_seq == NtItem.recipient_user_seq)
            .where(NtItem.rule_seq == rule.rule_seq).order_by(NtItem.item_seq)).all()]


def completed(post, db, app, demo_client) -> dict:
    """B-2를 상신해 전결·완료까지(이벤트 5건. 가짜 ERP가 다 받았다). 반환은 `make_submitted`의 dict."""
    from gw.modules.ifm.outbound import dispatch_due

    peer(app, lambda req: __import__("httpx").Response(200, json={"result": "ok", "processed": 1, "skipped": 0, "held": 0, "errors": [], "warnings": []}))
    d = make_submitted(post, db, demo_client)
    act(db, d["doc_id"], sm.KIM, "협조", "동의. 견적 비교표 확인했습니다.", at=datetime(2026, 11, 18, 11, 5, 40))
    act(db, d["doc_id"], sm.NOH, "승인", "해당 기안을 승인합니다.", at=datetime(2026, 11, 18, 15, 40, 2))
    act(db, d["doc_id"], "070002", "전결", "전결합니다.", at=datetime(2026, 11, 19, 10, 2, 15))
    clock.set_frozen(datetime(2026, 11, 19, 10, 2, 20))
    dispatch_due()
    return d


def replies(db, doc_id: str) -> list[tuple]:
    """[(회신 순번, recv_no, 구분, 반영)]"""
    from gw.modules.ex.models import ExReply

    with db() as s:
        link = s.scalars(select(ExLink).where(ExLink.doc_id == doc_id)).one()
        return [(r.reply_serl, r.recv_no, code_name(r.reply_kind), bool(r.applied_yn))
                for r in s.scalars(select(ExReply).where(ExReply.link_seq == link.link_seq).order_by(ExReply.reply_serl, ExReply.recv_no))]
