"""네 시스템의 시연 자료를 한 점으로 모으며(`plant/docs/시연-자료-대조.md` 4.4절) 고친 ERP 쪽 값 (2026-12-11).

- 공정약명(= 공정명)·공정품명·공정품번(= 품목의 품명·품번): ERP가 원천인데 비어 있어 MES 화면이 비었다.
- IF-GW-02 작성 건 번호: 같은 날 상신한 문서는 문서 종류와 상관없이 그 날의 순번을 이어 세는 그룹웨어 채번과 같다.
- ERP가 그룹웨어의 실제 결재 이벤트(견본 `fixture/gw_outbox.json`)를 순번대로 전부 받는다(프로젝트 전표의 PM 협조까지).
"""

from __future__ import annotations

from collections import Counter

from sqlalchemy import select

from plant_common.codes import code_name

from erp.demo import peer
from erp.modules.da.models import DaItem
from erp.modules.pd.models import PdItemProcWc, PdProc
from erp.modules.sy.models import SyApprLink, SyApprLinkEvent


def test_process_abbr_and_process_item_columns_are_filled(demo_db):
    with demo_db() as s:
        procs = list(s.scalars(select(PdProc)))
        assert len(procs) == 9 and all(p.proc_abbr == p.proc_name for p in procs)
        rows = list(s.scalars(select(PdItemProcWc)))
        assert rows
        for r in rows:
            it = s.get(DaItem, r.item_seq)
            assert (r.proc_item_name, r.proc_item_no) == (it.item_name, it.item_no), it.item_no


def test_draft_numbers_continue_the_days_count_across_document_kinds(demo_db):
    with demo_db() as s:
        links = list(s.scalars(select(SyApprLink).where(SyApprLink.gw_draft_no.is_not(None))))
        by_day: dict[str, list[str]] = {}
        for k in links:
            by_day.setdefault(k.gw_draft_no.split("-")[0], []).append(k.gw_draft_no)
        for day, nos in by_day.items():
            assert sorted(nos) == [f"{day}-{n:04d}" for n in range(1, len(nos) + 1)], (day, nos)  # 번호가 겹치지 않고 1부터 이어진다
        nos = {k.erp_doc_no: k.gw_draft_no for k in links}
        assert nos["20261130-0001"] == "EX20261130-0001" and nos["20261130-0002"] == "EX20261130-0002"


def test_every_gw_event_of_the_peer_is_received_in_order(demo_db):
    """그룹웨어 견본의 이벤트를 결재 문서마다 순번대로 전부 받는다(프로젝트 전표 셋은 김도윤의 협조가 순번 2). 완료 이벤트의 시각도 견본 그대로."""
    fx: dict[str, list[dict]] = {}
    for r in peer.rows("IF-GW-03"):
        fx.setdefault(r["payload"]["appr_doc_id"], []).append(r["payload"])
    with demo_db() as s:
        got: dict[str, list[SyApprLinkEvent]] = {}
        ids = {k.link_seq: k.appr_doc_id for k in s.scalars(select(SyApprLink))}
        for e in s.scalars(select(SyApprLinkEvent).order_by(SyApprLinkEvent.link_seq, SyApprLinkEvent.event_serl)):
            got.setdefault(ids[e.link_seq], []).append(e)
        for doc_id, bodies in fx.items():
            bodies = sorted(bodies, key=lambda b: b["event_serl"])
            ev = got.get(doc_id) or []
            assert [(e.event_serl, e.event_kind, e.actor_emp_no) for e in ev] == [(b["event_serl"], b["event_kind"], b["actor_emp_no"]) for b in bodies], doc_id
            for e, b in zip(ev, bodies):
                assert e.event_at.isoformat()[:19] == b["event_at"][:19], (doc_id, e.event_serl)
        for doc_id in ("GW20261118-000001", "GW20261122-000001", "GW20261126-000001"):
            second = got[doc_id][1]
            assert (second.event_serl, second.event_kind, second.actor_emp_no, second.line_kind) == (2, "협조", "150012", "협조"), doc_id
        assert Counter(len(v) for v in got.values()) and sum(len(v) for v in got.values()) == 96


def test_confirmed_state_of_all_link_documents(demo_db):
    with demo_db() as s:
        states = Counter(code_name(k.link_status) for k in s.scalars(select(SyApprLink)))
        assert states == {"결재완료": 23, "반려": 1, "결재중": 1}
