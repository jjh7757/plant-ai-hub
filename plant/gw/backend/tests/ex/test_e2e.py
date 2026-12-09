"""04 뒤 절반의 끝에서 끝까지 한 바퀴를 ERP 견본 그대로 (7.13 문서 B-2, 4.1절 흐름도).

IF-GW-02 받기(ERP 견본 `samples.pur_pms`) → 기안자가 열기 → 03 상신 → 가짜 ERP가 IF-GW-03 `상신`을 받음(ERP `receive_event`처럼 순번을 보고 무시·기록) →
협조·승인·전결 → `전결` 다음 `완료`가 순서대로 감 → ERP가 보내는 모양의 IF-GW-04 확정성공 → 문서의 ERP 처리 결과 → IF-GW-05 응답.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime

import httpx
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name

from gw.modules.ap import hooks
from gw.modules.ap.models import ApActionLog, ApDoc
from gw.modules.ap.view import _erp
from gw.modules.ifm.outbound import dispatch_due
from tests.ifhelp import signed_get, signed_post

from . import samples as sm
from .flow import act, alerts, events, link_of, make_submitted, peer, reply_body

KINDS = {"상신", "승인", "전결", "협조", "보류", "반려", "회수", "완료"}


class FakeErp:
    """ERP `sy/appr.py`의 `receive_event`가 하는 일을 흉내: 이미 받은 순번 이하는 무시(skipped), 키는 ERP가 읽는 이름으로만 읽는다."""

    def __init__(self):
        self.last = 0
        self.log: list[dict] = []
        self.seen_keys: set[str] = set()

    def __call__(self, req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/if/v1/gw/approval-events" and req.method == "POST"
        p = json.loads(req.content)
        self.seen_keys |= set(p)
        assert p["event_kind"] in KINDS and p["appr_doc_id"] and p["doc_kind_cd"] and p["erp_doc_no"] and p["appr_round"]
        if p["event_serl"] <= self.last:
            return httpx.Response(200, json={"result": "ok", "processed": 0, "skipped": 1, "held": 0, "errors": [], "warnings": []})
        self.last = p["event_serl"]
        self.log.append(p)
        return httpx.Response(200, json={"result": "ok", "processed": 1, "skipped": 0, "held": 0, "errors": [], "warnings": []})


def test_full_round_with_erp_samples(post, db, app, demo_client, client):  # 4.1절 흐름: 02 받기 → 03-03 → 상신 → IF-GW-03 → IF-GW-04 → 03 문서의 ERP 결과 → IF-GW-05
    erp = FakeErp()
    peer(app, erp)
    d = make_submitted(post, db, demo_client)  # IF-GW-02 받기 → 열기 → 03 상신(=ex_emit 상신, 커밋 뒤 바로 한 번 보냄)
    assert [x["event_kind"] for x in erp.log] == ["상신"] and erp.log[0]["event_serl"] == 1
    assert erp.log[0]["drafter_emp_no"] == sm.LEE and erp.log[0]["line_no"] == 0 and erp.log[0]["line_kind"] == "기안"
    act(db, d["doc_id"], sm.KIM, "협조", "동의. 견적 비교표 확인했습니다.", at=datetime(2026, 11, 18, 11, 5, 40))
    act(db, d["doc_id"], sm.NOH, "승인", "해당 기안을 승인합니다.", at=datetime(2026, 11, 18, 15, 40, 2))
    act(db, d["doc_id"], "070002", "전결", "전결합니다.", at=datetime(2026, 11, 19, 10, 2, 15))
    assert len(erp.log) == 1  # 나머지는 01의 1분 간격 송신이 보낸다
    clock.set_frozen(datetime(2026, 11, 19, 10, 2, 17))
    dispatch_due()
    assert [(x["event_serl"], x["event_kind"]) for x in erp.log] == [(1, "상신"), (2, "협조"), (3, "승인"), (4, "전결"), (5, "완료")]
    assert erp.log[3]["comment"] == "전결합니다." and erp.log[3]["actor_name"] == "배성훈" and erp.log[3]["line_no"] == 3
    done = erp.log[4]
    assert (done["appr_doc_no"].startswith("PPR-2026-"), done["final_approver_emp_no"], done["final_actor_emp_no"]) == (True, "070002", "070002")
    assert erp.seen_keys <= {"appr_doc_id", "appr_doc_no", "doc_kind_cd", "erp_doc_no", "appr_round", "event_kind", "event_serl", "actor_emp_no",
                             "actor_name", "event_at", "comment", "comment_withheld", "line_no", "line_kind", "acting_yn", "orig_emp_no", "orig_name",
                             "drafter_emp_no", "draft_dept_cd", "final_approver_emp_no", "final_actor_emp_no"}
    assert events(db, d["doc_id"]) == [(i, k, "성공") for i, k in enumerate(["상신", "협조", "승인", "전결", "완료"], start=1)]
    link = link_of(db, d["doc_id"])
    assert link["done_acked_yn"] is True and link["last_ack_serl"] == 5 and code_name(link["notify_state"]) == "성공"

    # ERP가 완료 이벤트를 받아 확정 처리 → IF-GW-04 확정성공(ERP `_run_confirm`의 모양)
    clock.set_frozen(datetime(2026, 11, 19, 10, 2, 41))
    r = signed_post(client, "/gw/approval-results", reply_body(d["doc_id"]), request_id=str(uuid.uuid4()))
    assert r.status_code == 200 and r.json() == {"result": "ok", "processed": 1, "skipped": 0, "held": 0, "errors": [], "warnings": []}
    with db() as s:
        doc = s.scalars(select(ApDoc).where(ApDoc.doc_id == d["doc_id"])).one()
        assert code_name(doc.status) == "완료"
        erp_box = _erp(s, doc, "완료")  # 03-04 "ERP 처리 결과" 구역(03이 04의 출력으로 그린다)
        assert erp_box["last"]["kind"] == "확정성공" and erp_box["waiting_text"] is None and erp_box["notify_text"] is None
        assert [(x["label"], x["value"]) for x in erp_box["last"]["display"]] == [("확정명", "구매품의확정"), ("확정일", "2026-11-19"),
                                                                                 ("확정자", "배성훈"), ("ERP 문서 상태", "결재완료")]
        acts = [code_name(a.action) for a in s.scalars(select(ApActionLog).where(ApActionLog.doc_seq == doc.doc_seq).order_by(ApActionLog.act_seq))]
        assert acts[-1] == "ERP회신"
    assert {u for u, _, _ in alerts(db, "AP-ERP-RESULT")} == {sm.LEE, "070002"}

    # ERP [결재상태] → IF-GW-05
    g = signed_get(client, "/gw/approval-status", {"doc_kind_cd": "ApprovalReqPMS", "erp_doc_no": "PUApproReq202611160002", "req_emp_no": sm.LEE},
                   request_id=str(uuid.uuid4()))
    assert g.status_code == 200
    b = g.json()
    assert b["header"]["doc_status"] == "완료" and b["header"]["appr_doc_id"] == d["doc_id"] and b["erp_results"][0]["reply_kind"] == "확정성공"
    assert [x["kind"] for x in b["lines"]] == ["기안", "협조", "결재", "결재"] and b["lines"][3]["status"] == "전결"
    assert b["view_url"].endswith(f"/approval/docs/{d['doc_id']}?from=erp")
    with db() as s:
        assert hooks.call_ex("ex_notify_state", d["doc_seq"])["done_acked"] is True


def test_general_doc_leaves_no_trace_in_04(db, app):  # 7.6 1단계 끝에서 끝까지: 일반 양식 문서의 상신·결재 전체가 ex_link·ex_event·대기열(IF-GW-03)에 아무것도 남기지 않는다
    from gw.modules.ifm.models import IfOutbox
    from gw.modules.ex.models import ExEvent, ExLink
    from tests.ap.helpers import gen_draft, submit

    peer(app)
    clock.set_frozen(datetime(2026, 11, 18, 9, 0))
    with db() as s:
        r = gen_draft(s, sm.LEE)
        out = submit(s, r["doc_seq"], sm.LEE)
        first = s.scalars(select(ApDoc).where(ApDoc.doc_id == out["doc_id"])).one()
        assert first.draft_seq is None
    with db() as s:
        assert s.scalars(select(ExLink)).all() == [] and s.scalars(select(ExEvent)).all() == []
        assert s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-03")).all() == []
        assert hooks.call_ex("ex_notify_state", first.doc_seq) is None and hooks.call_ex("ex_result_of", first.doc_seq) == []
        assert hooks.call_ex("ex_source_of", first.doc_seq) is None
