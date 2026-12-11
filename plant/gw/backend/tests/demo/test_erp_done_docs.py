"""ERP가 그룹웨어 결재를 거쳐 확정했다고 가진 완료 문서 21건(`ap/seed/s950_demo_docs.py`의 "ERP 완료 문서")과 ERP 실제 송신의 재수신.

두 가지를 본다.

1. 그 21건이 ERP가 가진 값(결재 문서 ID·문서번호·금액·기안자·본문·처리자·시각·확정 회신)대로 완료 문서로 들어가 있고, 그룹웨어가 보낸 IF-GW-03이
   ERP가 이미 가진 이벤트(`sy_appr_link_event`)와 같다(어긋나는 곳은 아래 `KNOWN`에 이유와 함께 적었다. 모두 ERP 시연 seed 쪽 일이다).
2. ERP 시연 DB의 실제 송신(견본 `gw/demo_fixture/erp_outbox.json`: IF-GW-01 조직 전체 동기화 49건 + IF-GW-04 처리 결과 회신 23건)을 **그룹웨어의
   실제 수신 주소로 한 번 더** 넣어도 422가 없고, 값이 바뀌거나 행이 느는 곳이 없다(같은 회신 순번을 다시 받아 `applied_yn` 0으로 남기는 기록 행,
   요청 ID·수신 시각은 제외).

견본은 ERP 시연 seed를 고쳤을 때 `python plant/tools/export_if_fixture.py --db <ERP DB> --if IF-GW --out plant/gw/backend/gw/demo_fixture/erp_outbox.json`으로
다시 뽑는다(`erp_appr_docs.json`은 ERP DB의 `sy_appr_link`·`sy_appr_link_event`와 본문 만들기에서 뽑은 것이다).
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name

from gw.modules.ap.models import ApDoc, ApLine
from gw.modules.ap.seed.s950_demo_docs import GW_ONLY_COOP, erp_done_docs
from gw.modules.ex.models import ExEvent, ExLink, ExReply
from gw.modules.ifm.models import IfOutbox
from tests.conftest import _raw
from tests.ifhelp import signed_post

from .conftest import D_DAY

FIXTURE = Path(__file__).resolve().parents[2] / "gw" / "demo_fixture" / "erp_outbox.json"
KIM = "150012"


def _t(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("T", " ")[:19])


def _nm(v, s):
    return code_name(v, session=s) if v else None


# ---------------------------------------------------------------- 1. 21건


def test_there_are_21_erp_docs():
    docs = erp_done_docs()
    assert len(docs) == 21 and len({d["appr_doc_id"] for d in docs}) == 21
    assert {d["draft"]["doc_kind_cd"] for d in docs} == {"ApprovalReqPMS", "Slip"}
    assert sorted(d["erp_link_seq"] for d in docs) == [*range(2, 10), *range(12, 18), *range(19, 26)]  # A(1)·B-1(10)·B-2(11)·C(18)는 손으로 쓴 견본


def test_docs_are_done_with_erp_values(demo_db):  # ERP가 가진 문서 번호·금액·기안자·제목·확정 결과 그대로의 완료 문서
    with clock.freeze(D_DAY), demo_db() as s:
        for d in erp_done_docs():
            p = d["draft"]
            doc = s.scalars(select(ApDoc).where(ApDoc.doc_id == d["appr_doc_id"])).one()
            assert _nm(doc.status, s) == "완료" and doc.doc_no == d["appr_doc_no"], d["appr_doc_id"]
            assert (doc.title, int(doc.amount), doc.drafter_emp_no, doc.draft_dept_cd) == (
                p["title"], p["amount"], p["drafter_emp_no"], p["draft_dept_cd"]), d["appr_doc_id"]
            assert (doc.pjt_no or "", doc.pjt_pm_emp_no or "") == (p["pjt_no"], p["pjt_pm_emp_no"]), d["appr_doc_id"]
            assert doc.submitted_at == _t(d["events"][0]["event_at"])
            link = s.scalars(select(ExLink).where(ExLink.doc_id == d["appr_doc_id"])).one()
            assert (link.doc_kind_cd, link.erp_doc_no, link.appr_round) == (p["doc_kind_cd"], p["erp_doc_no"], p["appr_round"])
            assert (_nm(link.link_state, s), link.doc_no, link.done_acked_yn, link.reply_cnt) == ("완료", d["appr_doc_no"], True, 1)
            # ERP가 보낸 확정 회신 그대로(ERP 확정자·확정명·ERP 문서 상태)
            r = s.scalars(select(ExReply).where(ExReply.link_seq == link.link_seq)).one()
            rep = d["reply"]
            assert (r.reply_serl, _nm(r.reply_kind, s), r.erp_status, r.confirm_name, r.confirmer_emp_no, r.confirmer_name, r.applied_yn) == (
                rep["reply_serl"], rep["reply_kind"], rep["erp_status"], rep["confirm_name"], rep["confirmer_emp_no"], rep["confirmer_name"], True)
            assert r.confirmed_at == _t(rep["confirmed_at"]).date() and r.received_at == _t(d["reply_at"])
            assert (r.slip_no or None) == rep["slip_no"]


def test_line_actors_are_erp_actors(demo_db):  # 처리자는 ERP가 가진 사람 그대로. 결재선은 그룹웨어 규칙이 낸 선(프로젝트 전표는 PM 협조가 고정 칸)
    with clock.freeze(D_DAY), demo_db() as s:
        for d in erp_done_docs():
            doc = s.scalars(select(ApDoc).where(ApDoc.doc_id == d["appr_doc_id"])).one()
            lines = list(s.scalars(select(ApLine).where(ApLine.doc_seq == doc.doc_seq, ApLine.line_no > 0).order_by(ApLine.line_no)))
            erp = [e["actor_emp_no"] for e in d["events"] if e["event_kind"] not in ("상신", "완료")]
            got = [ln.actor_emp_no for ln in lines]
            assert all(ln.acted_at for ln in lines)
            if d["appr_doc_id"] in GW_ONLY_COOP:
                assert got == [KIM, *erp], d["appr_doc_id"]
            else:
                assert got == erp, d["appr_doc_id"]
            assert not any(ln.acting_yn for ln in lines)  # 임수빈의 부재(2027-01-15~)보다 앞서 끝난 일이라 대결이 없다


# ---------------------------------------------------------------- IF-GW-03: ERP가 이미 가진 이벤트와 같은가


def test_if_gw_03_bodies_equal_the_events_erp_already_has(demo_db):
    """그룹웨어가 보낸 IF-GW-03 본문(결재 문서 ID + 이벤트 순번)이 ERP가 가진 이벤트와 처리자·종류·의견·줄·시각이 같다.

    같지 않은 것은 둘이다(둘 다 ERP 시연 seed가 고칠 일이다).
    - `완료` 이벤트의 시각: 그룹웨어는 마지막 결재 처리와 같은 순간에 완료를 내는데 ERP 시연 seed는 그 25초 뒤로 적었다.
    - 프로젝트 전표 셋(`GW_ONLY_COOP`): 그룹웨어 결재선은 프로젝트 PM(김도윤)의 협조가 먼저인데 ERP 시연 seed에는 그 협조 이벤트가 없다.
      그 문서들은 그룹웨어 쪽 이벤트가 하나 더 있어 순번이 한 칸씩 밀린다.
    """
    with clock.freeze(D_DAY), demo_db() as s:
        sent = {}
        for (payload,) in s.execute(select(IfOutbox.payload).where(IfOutbox.if_no == "IF-GW-03")):
            b = json.loads(payload)
            sent[(b["appr_doc_id"], b["event_serl"])] = b
        compared = 0
        for d in erp_done_docs():
            doc_id = d["appr_doc_id"]
            shift = 1 if doc_id in GW_ONLY_COOP else 0
            if shift:  # 그룹웨어에만 있는 PM 협조(순번 2)
                g = sent[(doc_id, 2)]
                assert (g["event_kind"], g["actor_emp_no"], g["line_no"], g["line_kind"]) == ("협조", KIM, 1, "협조")
            for e in d["events"]:
                serl = e["event_serl"] + (shift if e["event_serl"] > 1 else 0)
                b = sent[(doc_id, serl)]
                assert (b["event_kind"], b["actor_emp_no"], b["erp_doc_no"], b["appr_round"]) == (
                    e["event_kind"], e["actor_emp_no"], d["draft"]["erp_doc_no"], d["draft"]["appr_round"]), (doc_id, serl)
                if e["event_kind"] == "완료":
                    prev = sent[(doc_id, serl - 1)]
                    assert _t(b["event_at"]) == _t(prev["event_at"])  # 마지막 처리와 같은 순간
                    assert _t(e["event_at"]) - _t(b["event_at"]) == timedelta(seconds=25)  # ERP 시연 seed는 25초 뒤
                    assert b["appr_doc_no"] == d["appr_doc_no"] and b["final_actor_emp_no"] == e["actor_emp_no"]
                else:
                    assert _t(b["event_at"]) == _t(e["event_at"]), (doc_id, serl)
                    if e["event_kind"] != "상신":
                        assert (b["comment"], b["line_kind"], b["line_no"]) == (e["comment"], e["line_kind"], e["line_no"] + shift), (doc_id, serl)
                compared += 1
        assert compared == 78 and len(sent) == 15 + 78 + 3  # ERP가 가진 이벤트 78건은 모두 대응이 있고, 그룹웨어에만 있는 협조가 3건이다


def test_event_table_matches_sent_bodies(demo_db):  # ex_event(이벤트 표)도 보낸 그대로: 모두 ERP가 받은 것으로 `성공`
    with clock.freeze(D_DAY), demo_db() as s:
        rows = list(s.scalars(select(ExEvent)))
        assert len(rows) == 96 and {_nm(e.send_state, s) for e in rows} == {"성공"}


# ---------------------------------------------------------------- 2. ERP 실제 송신을 한 번 더 넣는다


def _snapshot(raw) -> dict[str, dict[tuple, dict]]:
    """표마다 기본 키 → 행. 로그성 표(연동 기록·감사·변경·접속)와 알림은 뺀다(이 시험이 보는 것은 업무 값이다)."""
    skip = ("if_log", "sy_audit", "sy_change_log", "sy_job", "sy_data_change", "sy_api_log", "sy_login_log", "sy_access_log", "nt_", "sy_account_change_log",
            "if_key_history", "if_outbox", "if_account")  # 마지막은 시험이 서명 키를 발급하는 자리
    out: dict[str, dict[tuple, dict]] = {}
    for (name,) in raw.execute("select name from sqlite_master where type='table' order by 1").fetchall():
        if name.startswith(skip):
            continue
        info = raw.execute(f"pragma table_info({name})").fetchall()
        cols = [r[1] for r in info]
        pk = [r[1] for r in sorted(info, key=lambda r: r[5]) if r[5] > 0] or cols[:1]
        out[name] = {tuple(row[cols.index(k)] for k in pk): dict(zip(cols, row)) for row in raw.execute(f"select {','.join(cols)} from {name}")}
    return out


# 값이 달라져도 뜻이 없는 칸(수신한 시각·요청 ID·갱신 시각)
NOISE = {"updated_at", "updated_by", "created_at", "created_by", "if_request_id", "erp_changed_at", "last_recv_changed_at", "received_at", "recv_no"}


def test_replaying_erp_real_sends_changes_nothing_meaningful(demo_app):
    """ERP 시연 DB의 실제 송신(IF-GW-01 49건 + IF-GW-04 23건)을 그룹웨어 수신 주소로 한 번 더 보낸다. 서명·주소·본문 형식이 모두 통과해 422가 없고,
    뜻 있는 차이(행 추가·값 변경)가 없다."""
    rows = json.loads(FIXTURE.read_text(encoding="utf-8"))
    org = [r for r in rows if r["if_no"] == "IF-GW-01"]
    replies = [r for r in rows if r["if_no"] == "IF-GW-04"]
    assert (len(org), len(replies)) == (49, 23)
    raw = _raw(demo_app.state.system.database)
    before = _snapshot(raw)
    statuses = []
    with clock.freeze(D_DAY):
        anon = TestClient(demo_app)
        for r in org:  # ERP 대기열 순서대로(seq 순)
            res = signed_post(anon, f"/gw/org/{r['payload']['bundle']}", r["payload"], request_id=str(uuid.uuid4()))
            statuses.append((r["if_no"], r["if_key"], res.status_code, res.json()))
        for r in replies:
            res = signed_post(anon, "/gw/approval-results", r["payload"], request_id=str(uuid.uuid4()))
            statuses.append((r["if_no"], r["if_key"], res.status_code, res.json()))
    bad = [x for x in statuses if x[2] != 200 or x[3].get("errors")]
    assert bad == [], bad  # 422 없음, 행 오류 없음
    after = _snapshot(raw)

    # 사내전화: ERP 시연 DB가 아직 값을 갖지 않은 사람(ERP 쪽에서 채우기로 함)은 ERP의 빈 값이 그대로 들어온다. ERP가 값을 채워 견본을 다시 뽑으면 이 예외는 비게 된다.
    erp_tel = {r["payload"]["rows"][0]["emp_no"]: r["payload"]["rows"][0]["office_tel"] for r in org if r["payload"]["bundle"] == "employees"}
    tel_lost = {v["emp_no"] for v in before["og_emp"].values() if v["office_tel"] and not erp_tel.get(v["emp_no"])}

    added, changed, removed = [], [], []
    for t, rows_after in after.items():
        rows_before = before.get(t, {})
        for k, v in rows_after.items():
            if k not in rows_before:
                added.append((t, k, v))
            else:
                diff = {c: (rows_before[k][c], x) for c, x in v.items() if c not in NOISE and rows_before[k][c] != x}
                if diff:
                    changed.append((t, k, diff))
        removed += [(t, k) for k in rows_before if k not in rows_after]
    assert removed == []
    # 행 추가: 같은 회신 순번을 다시 받은 기록(`applied_yn` 0, 두 번째 수신)과 `매일`·`전체` 수신 시각 기록(if_key_state)뿐
    assert {t for t, _, _ in added} == {"ex_reply", "if_key_state"}
    new_replies = [v for t, _, v in added if t == "ex_reply"]
    assert len(new_replies) == 23 and all((v["applied_yn"], v["recv_no"], v["reply_serl"]) == (0, 2, 1) for v in new_replies)
    for v in new_replies:  # 먼저 반영한 회신과 내용이 같다
        first = before["ex_reply"][(v["link_seq"], v["reply_serl"], 1)]
        assert all(first[c] == v[c] for c in ("reply_kind", "erp_status", "confirm_name", "confirmed_at", "confirmer_emp_no", "confirmer_name",
                                              "slip_no", "acct_slip_no")), v["link_seq"]
    assert sorted(k[1] for t, k, _ in added if t == "if_key_state") == ["biz-units:매일", "depts:매일", "employees:매일"]
    # 값 변경: 위 사내전화 예외 밖에는 없다
    meaningful = [(t, k, d) for t, k, d in changed if not (t == "og_emp" and set(d) == {"office_tel"} and before["og_emp"][k]["emp_no"] in tel_lost)]
    assert meaningful == [], meaningful
    assert {before["og_emp"][k]["emp_no"] for t, k, _ in changed if t == "og_emp"} == tel_lost
