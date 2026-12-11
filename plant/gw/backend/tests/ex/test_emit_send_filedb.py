"""상신 직후 바로 보내기(`if_dispatch_soon`, 커밋 뒤 처리)를 파일 기반 SQLite에서 (04 7.6절 8단계, 연동 계약 5절).

메모리 DB 시험은 연결 하나를 같이 써서 보이지 않는다. 파일 DB에서는 커밋 뒤 처리가 새 세션으로 대기열 건을 읽다가
`database is locked`로 실패했고(오류는 삼켜져 "커밋 뒤 처리 오류" 로그만 남는다), 통지가 바로 나가지 않고 1분 뒤 예약 작업 때 나갔다.
"""

from __future__ import annotations

import logging

from sqlalchemy import select

from plant_common import clock

from gw.modules.ap.models import ApDoc
from gw.modules.ap.submit import ap_submit
from gw.modules.ex.models import ExDraft, ExEvent
from gw.modules.ifm.models import IfOutbox

from ..filedb import file_app
from . import samples as sm
from .flow import T0, peer as peer_erp, uid
from .test_emit_send import erp_ok
from .conftest import token_of


def test_submit_sends_first_event_at_once_on_file_db(post, db, app, demo_client, tmp_path, caplog):
    sent = peer_erp(app, erp_ok)
    clock.set_frozen(T0)
    p = sm.pur_pms()
    r = post(p)
    assert r.status_code == 200, r.text
    no, tok = r.json()["draft_no"], token_of(r.json())
    o = demo_client(p["drafter_emp_no"]).post(f"/api/v1/gw/ex/compose/{no}/open", json={"token": tok})
    assert o.status_code == 200, o.text
    fapp = file_app(app, tmp_path)  # 여기서부터는 파일 DB 앱만 쓴다
    clock.set_frozen(T0.replace(hour=9, minute=20, second=11))
    with caplog.at_level(logging.ERROR, logger="gw.ifm.outbound"):
        with fapp.state.system.database.session() as s:
            d = s.scalars(select(ExDraft).where(ExDraft.draft_no == no)).one()
            doc = s.get(ApDoc, d.doc_seq)
            ap_submit(doc.doc_seq, uid(s, p["drafter_emp_no"]), "상신합니다.", doc.row_ver, session=s)
    assert not [r_ for r_ in caplog.records if "커밋 뒤 처리 오류" in r_.getMessage()], "바로 보내기가 실패했습니다"
    assert len(sent) == 1 and sent[0].url.path == "/if/v1/gw/approval-events"
    with fapp.state.system.database.session() as s:
        assert [(e.event_serl, e.acked_at is not None) for e in s.scalars(select(ExEvent))] == [(1, True)]
        assert [o_.state is not None for o_ in s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-03"))] == [True]


def test_savepoint_release_does_not_fire_after_commit_early_on_file_db(post, db, app, demo_client, tmp_path, caplog):
    """SQLAlchemy는 SAVEPOINT를 풀 때도 `after_commit`을 부른다. 상신 뒤 같은 트랜잭션에서 `begin_nested()`를 쓰면(알림 넣기·시연 seed 등)
    커밋 뒤 처리가 아직 커밋되지 않은 트랜잭션 안에서 먼저 돌아 잠기거나 건을 못 찾고, 한 번만 부르는 처리가 소모돼 진짜 커밋 뒤에는 돌지 않았다."""
    sent = peer_erp(app, erp_ok)
    clock.set_frozen(T0)
    p = sm.pur_pms()
    r = post(p)
    no, tok = r.json()["draft_no"], token_of(r.json())
    assert demo_client(p["drafter_emp_no"]).post(f"/api/v1/gw/ex/compose/{no}/open", json={"token": tok}).status_code == 200
    fapp = file_app(app, tmp_path)
    clock.set_frozen(T0.replace(hour=9, minute=20, second=11))
    with caplog.at_level(logging.ERROR, logger="gw.ifm.outbound"):
        with fapp.state.system.database.session() as s:
            d = s.scalars(select(ExDraft).where(ExDraft.draft_no == no)).one()
            doc = s.get(ApDoc, d.doc_seq)
            ap_submit(doc.doc_seq, uid(s, p["drafter_emp_no"]), "상신합니다.", doc.row_ver, session=s)
            with s.begin_nested():  # 상신 뒤 같은 트랜잭션의 SAVEPOINT 하나
                s.flush()
            assert sent == []  # 아직 커밋 전이다: 보내지 않는다
        assert not [r_ for r_ in caplog.records if "커밋 뒤 처리 오류" in r_.getMessage()]
    assert len(sent) == 1  # 진짜 커밋 뒤에 한 번 보낸다


def test_after_commit_helpers_skip_savepoint_and_rollback(app, tmp_path):
    """두 `_after_commit`(송신·조직 수신)은 SAVEPOINT 해제에서는 부르지 않고, 맨 바깥 커밋 때 한 번, 롤백이면 부르지 않는다."""
    from gw.modules.ifm.outbound import _after_commit as out_after
    from gw.modules.og.interfaces.org_receive import _after_commit as org_after

    fapp = file_app(app, tmp_path)
    for after in (out_after, org_after):
        calls: list[int] = []
        with fapp.state.system.database.session() as s:
            after(s, lambda: calls.append(1))
            with s.begin_nested():
                s.flush()
            assert calls == []
        assert calls == [1]
        calls.clear()
        try:
            with fapp.state.system.database.session() as s:
                after(s, lambda: calls.append(1))
                with s.begin_nested():
                    s.flush()
                raise RuntimeError("되돌림")
        except RuntimeError:
            pass
        assert calls == []
