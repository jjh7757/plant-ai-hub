"""06 7.13절 발행 뒤 원본 변경 감지, 7.18절 `RP.DAILY` 단계 30(데이터북)·40(발행본 감시), 7.19절 알림 대상 추출(`DB-CHECK-BLOCK`·`DB-DUE-UNISSUED`·`DB-ISSUED-CHANGED`).

발행 뒤 검사 정정은 **진짜 원천**(`test_collect_real`의 장면: 04 이음·05 확정 검사 기록)으로 만든 수록 항목에서 잡는다. 발행 조건(점검)은 시험이 통과로 둔다(점검 자체는 `test_check`).
"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.db.engine import bind_session

from mes.modules.book import check_services as cks
from mes.modules.book import issue_services as iss
from mes.modules.book import watch_services as ws
from mes.modules.book.check_services import CHECK_ORDER, R, run_check
from mes.modules.book.jobs.alerts import db_ext_check_block, db_ext_due_unissued, db_ext_issued_changed
from mes.modules.book.models import DbBook, DbBookHist, DbBookItem, DbIssue, DbIssueFile
from mes.modules.book.scope import Scope
from mes.modules.qi.models import QiInsp
from mes.modules.rp.screens.s06_15 import parse_detail
from mes.modules.sy.attach_services import attach_delete
from mes.modules.sy.job_services import JOBS, run_task_now
from mes.modules.sy.models import SyJobRun, SyUser
from mes.modules.tr.models import TrCase, TrCaseItem

from .book_helpers import check_result, issuable, make_book, make_unit
from .test_collect_real import UNIT, real  # noqa: F401  (진짜 원천 장면 픽스처)


@pytest.fixture()
def pass_all(monkeypatch):
    """모든 점검항목을 통과로 둔다(발행 조건). 수록·감시는 진짜 원천의 것이다."""
    monkeypatch.setattr(cks, "FUNCS", {n: (lambda c: R("통과", [], None, "stub")) for n in CHECK_ORDER})
    monkeypatch.setattr(Scope, "open_ncrs", lambda self: ([], None))


def _hist(s, b):
    return [code_name(h.event, session=s) for h in s.scalars(select(DbBookHist).where(DbBookHist.book_seq == b.book_seq).order_by(DbBookHist.hist_seq))]


def _issued(s, real, qa):
    b = s.get(DbBook, real["book"])
    r = iss.book_issue(b, qa, session=s)
    assert r["issued"]
    return b


def test_real_inspection_correction_detected(db, real, pass_all, people):  # 7.13 검사 정정·취소: 발행 뒤 `updated_at` > 발행일시이고 확정이 아닌(정정중·취소) 기록
    with db() as s:
        b = _issued(s, real, people.qa)
        i = s.scalars(select(DbIssue).where(DbIssue.book_seq == b.book_seq)).one()
        assert real["nde"] in {ln.src_no for ln in s.scalars(select(DbIssueFile).where(DbIssueFile.issue_seq == i.issue_seq))}  # 진짜 원천에서 모은 NDE 보고서가 발행본에 들어 있다
        r = ws.watch_book(s, b)
        assert r["new"] is False and r["notes"] == [] and not b.changed_after_issue  # 바뀐 것이 없다
        with clock.freeze(datetime(2027, 1, 19, 5, 30)):
            q = s.scalars(select(QiInsp).where(QiInsp.insp_no == real["nde"])).one()
            q.status = code("5509", "정정중", session=s)
            s.flush()
            r = ws.watch_book(s, b)
        assert r["new"] and f"검사 {real['nde']} 정정" in r["notes"]
        assert b.changed_after_issue and f"검사 {real['nde']} 정정" in b.change_note
        assert code_name(b.status, session=s) == "발행" and b.cur_rev == 0  # 감지는 표시와 알림만, 상태·발행본은 그대로
        assert _hist(s, b).count("원본변경감지") == 1
        again = ws.watch_book(s, b)  # 같은 내용이면 새로 켜지 않는다(이력·알림이 또 나가지 않는다)
        assert again["new"] is False and _hist(s, b).count("원본변경감지") == 1
        assert s.scalars(select(DbBook).where(DbBook.book_seq == b.book_seq)).one().changed_after_issue


def test_correction_cleared_by_reissue(db, real, pass_all, people):  # 7.13 [개정 시작] → [개정 발행]이 changed_after_issue를 끈다
    with db() as s:
        b = _issued(s, real, people.qa)
        b.changed_after_issue, b.change_note = True, "검사 정정"
        s.flush()
        iss.revise_start(b, "정정 반영", who=people.qa, session=s)
        assert b.changed_after_issue  # 개정 중에도 표시는 남는다
        r = iss.book_issue(b, people.qa, rev_reason="정정 반영", session=s)
        assert r["issued"] and not b.changed_after_issue and b.change_note is None and b.cur_rev == 1


def test_file_change_and_ncr_and_case(db, real, pass_all, people, monkeypatch):  # 7.13 수록 파일 변경·부적합 재개·추적조사
    with db() as s:
        b = _issued(s, real, people.qa)
        line = s.scalars(select(DbIssueFile).where(DbIssueFile.src_no == real["nde"])).one()
        attach_delete(line.attach_group_seq, line.serl, "시험 삭제", session=s)
        monkeypatch.setattr(Scope, "open_ncrs", lambda self: ([{"ncr_no": "NCR-2027-0031"}], None))
        with clock.freeze(datetime(2027, 1, 19, 6, 0)):
            c = TrCase(case_no="TC-2027-9901", plant_seq=b.plant_seq, trigger=code("6507", "기타", session=s), recv_date=date(2027, 1, 19), notice_text="시험",
                       start_kind=code("6501", "호기", session=s), start_key=UNIT, owner_worker_seq=1, status=code("6508", "조사중", session=s),
                       sec_grade=b.sec_grade)
            s.add(c)
            s.flush()
            s.add(TrCaseItem(case_seq=c.case_seq, line_no=1, node_kind=code("6501", "호기", session=s), node_key=UNIT, unit_no=UNIT, action=code("6509", "미정", session=s)))
            s.flush()
            r = ws.watch_book(s, b)
        notes = " | ".join(r["notes"])
        assert "미결 부적합 NCR-2027-0031" in notes and f"파일 변경 {line.file_name}" in notes and "추적조사 TC-2027-9901" in notes
        # 05가 구현 전이면(부적합 재개를 알 수 없다) 감지하지 못한 것을 알려 준다 — 점검과 달리 표시 단계라 막지는 않는다
        monkeypatch.setattr(Scope, "open_ncrs", lambda self: (None, "05 open_ncr 미구현"))
        assert "05 open_ncr 미구현" in ws.watch_book(s, b)["unknown"]


def test_drawing_new_revision_detected(db, real, pass_all, people, monkeypatch):  # 7.13 도면 새 개정: 발행 때 수록한 묶음과 다른 개정이 시행
    with db() as s:
        b = _issued(s, real, people.qa)
        dw = next(i for i in s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq)) if i.collect_key.startswith("01도면:"))
        monkeypatch.setattr(ws, "doc_list", lambda *a, **k: [{"doc_no": dw.src_no, "rev_no": "C", "attach_group_seq": dw.attach_group_seq + 9999}])
        r = ws.watch_book(s, b)
        assert f"도면 {dw.src_no} Rev.C 시행" in r["notes"] and r["new"]


def test_watch_ignores_non_issued(db, d0118):  # 4.3 상태가 발행이 아니면(조립중) 감시하지 않는다
    with db() as s:
        u, b = make_book(s, "W1")
        assert ws.watch_book(s, b) == {"new": False, "notes": [], "unknown": []}


# ================================================================ RP.DAILY 단계 30·40 (7.18절)


def _run(at=datetime(2027, 1, 19, 5, 30), **params):
    with clock.freeze(at):
        return run_task_now("RP.DAILY", params=params or None)


def test_steps_registered():  # 7.18 단계 30 데이터북 · 40 발행본 감시가 같은 작업에 등록된다
    from mes.modules.rp.jobs.daily import STEPS

    assert STEPS[30][0] == "데이터북" and STEPS[40][0] == "발행본 감시" and "RP.DAILY" in JOBS


def test_daily_creates_collects_checks(db, d0118):  # 7.8 자동 생성(작성 SYSTEM·만든 방식 자동), 7.18 3 ② 자동 수집과 book_check(자동)
    with db() as s:
        u = make_unit(s, "D1")
        uname, plant = u.unit_no, u.plant_seq
    run_seq = _run()
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        info = parse_detail(run.mes_detail)
        kv = info["steps"][30][1]
        assert 30 in info["steps"] and int(kv["생성"]) >= 1 and int(kv["수집"]) >= 1 and int(kv["점검"]) >= 1 and run.error_count == 0
        b = s.scalars(select(DbBook).where(DbBook.unit_no == uname)).one()
        assert b.created_kind == "자동" and code_name(b.status, session=s) == "조립중" and b.plant_seq == plant
        sysu = s.scalars(select(SyUser.user_seq).where(SyUser.user_id == "SYSTEM")).one()
        assert b.created_by == sysu and b.last_check_seq is not None and b.block_cnt > 0
        from mes.modules.book.models import DbCheckRun

        ck = s.get(DbCheckRun, b.last_check_seq)
        assert code_name(ck.run_kind, session=s) == "자동" and ck.run_by == sysu and ck.job_run_seq == run_seq
        assert 40 in info["steps"] and "감지" in info["steps"][40][1]
    n_before = _books(db)
    _run(datetime(2027, 1, 20, 5, 30))  # 둘째 날: 이미 있으니 만들지 않는다
    assert _books(db) == n_before


def _books(db) -> int:
    with db() as s:
        return len(list(s.scalars(select(DbBook))))


def test_daily_flags_respect_env(db, d0118):  # 3.2 db.auto_create·db.auto_collect를 끄면 만들지도 모으지도 않는다
    from mes.modules.sy.models import SyEnv

    with db() as s:
        u = make_unit(s, "D2")
        for k in ("db.auto_create", "db.auto_collect"):
            e = s.scalars(select(SyEnv).where(SyEnv.env_key == k)).one()
            e.env_value = "0"
        s.flush()
    run_seq = _run()
    with db() as s:
        kv = parse_detail(s.get(SyJobRun, run_seq).mes_detail)["steps"][30][1]
        assert kv["생성"] == "0" and kv["수집"] == "0" and kv["점검"] == "0"
        assert s.scalars(select(DbBook).where(DbBook.unit_no == u.unit_no)).first() is None


def test_daily_watch_step_flags_issued(db, monkeypatch, d0118, people):  # 7.18 4 발행본 감시: db.issued_watch, 새로 켠 데이터북 수가 `감지=n`
    with db() as s:
        u, b = issuable(s, monkeypatch, "D3", plant_seq=people.plant)
        r = iss.book_issue(b, people.qa, session=s)
        assert r["issued"]
        monkeypatch.setattr(Scope, "open_ncrs", lambda self: ([{"ncr_no": "NCR-T-D3"}], None))
        seq = b.book_seq
    run_seq = _run(datetime(2027, 1, 19, 5, 30))
    with db() as s:
        assert parse_detail(s.get(SyJobRun, run_seq).mes_detail)["steps"][40][1]["감지"] == "1"
        b = s.get(DbBook, seq)
        assert b.changed_after_issue and "NCR-T-D3" in b.change_note


# ================================================================ 알림 대상 추출 (7.19절)


def test_ext_check_block(db, d0118, people):  # DB-CHECK-BLOCK: 조립중·개정중, 막음 > 0, 납품예정일 − 오늘 ≤ db.due_warn_days(30). 14일 안이면 높음
    with db() as s:
        near, far, none_due = (make_book(s, t, plant_seq=people.plant, due=d)[1] for t, d in (("X1", date(2027, 2, 10)), ("X2", date(2027, 6, 30)), ("X3", None)))
        urgent = make_book(s, "X4", plant_seq=people.plant, due=date(2027, 1, 30))[1]
        for b in (near, far, none_due, urgent):
            run_check(b, "자동", session=s)
        with bind_session(s):
            rows = {r[3]: r for r in db_ext_check_block(date(2027, 1, 18))}
        assert set(rows) == {near.book_no, urgent.book_no}  # 먼 납품일·납품예정일 없음은 대상이 아니다
        rec, target, params, dedup, imp, merge = rows[urgent.book_no]
        assert imp == "높음" and rows[near.book_no][4] is None and merge == f"BOOK:{urgent.book_no}" and dedup == urgent.book_no
        assert ("U", people.qa.user_seq) in rec and target["ref_table"] == "db_book" and params["block_cnt"] == urgent.block_cnt and params["block_summary"]
        assert str(params["deliv_plan_date"]) == "2027-01-30"


def test_ext_due_unissued(db, monkeypatch, d0118, people):  # DB-DUE-UNISSUED: 납품예정일 임박 + 발행이 아님(데이터북 없는 호기 포함), 발행됐으면 빠진다
    with db() as s:
        nobook = make_unit(s, "Y1", plant_seq=people.plant, due=date(2027, 2, 1))
        inprog = make_book(s, "Y2", plant_seq=people.plant, due=date(2027, 2, 5))[1]
        issued_u, issued_b = issuable(s, monkeypatch, "Y3", plant_seq=people.plant, due=date(2027, 2, 6))
        assert iss.book_issue(issued_b, people.qa, session=s)["issued"]
        far = make_unit(s, "Y4", plant_seq=people.plant, due=date(2027, 12, 1))
        with bind_session(s):
            rows = {r[3]: r for r in db_ext_due_unissued(date(2027, 1, 18))}
        assert set(rows) == {nobook.unit_no, inprog.unit_no}  # dedup_key = 호기번호
        rec, target, params, dedup, imp, merge = rows[nobook.unit_no]
        assert params["book_no"] == "(없음)" and params["status"] == "없음" and params["days"] == 14 and merge is None
        assert rows[inprog.unit_no][2]["status"] == "조립중" and rows[inprog.unit_no][5] == f"BOOK:{inprog.book_no}"
        users = {u for _, u in rec}
        assert people.qa.user_seq in users and people.pc.user_seq in users  # 품질책임자·생산관리
        assert far.unit_no not in rows


def test_ext_issued_changed(db, real, pass_all, people):  # DB-ISSUED-CHANGED: 그날 RP.DAILY가 changed_after_issue를 새로 켠 데이터북(원본변경감지 이력이 그날 있음)
    with db() as s:
        b = _issued(s, real, people.qa)
        b.plant_seq = people.plant  # 품질책임자가 읽는 공장으로
        with clock.freeze(datetime(2027, 1, 19, 5, 30)):
            q = s.scalars(select(QiInsp).where(QiInsp.insp_no == real["nde"])).one()
            q.status = code("5509", "취소", session=s)
            s.flush()
            assert ws.watch_book(s, b)["new"]
        with bind_session(s):
            rows = db_ext_issued_changed(date(2027, 1, 19))
            assert [r[3] for r in rows] == [f"{b.book_no}:2027-01-19"] and rows[0][2]["rev"] == 0 and "정정" in rows[0][2]["change_note"]
            assert ("U", people.qa.user_seq) in rows[0][0] and rows[0][5] == f"BOOK:{b.book_no}"
            assert db_ext_issued_changed(date(2027, 1, 20)) == []  # 다른 날에는 새로 켠 것이 없다


def test_book_flag_changed_from_other_documents(db, real, pass_all, people):  # 중-6: 추적조사 등이 부르는 "발행 뒤 변경" 표시 — 이력·알림 대상·같은 사유 중복 방지, 감시가 그 사유를 지우지 않는다
    from mes.modules.book.services import book_flag_changed

    with db() as s:
        b = _issued(s, real, people.qa)
        b.plant_seq = people.plant
        with clock.freeze(datetime(2027, 1, 19, 5, 30)):
            assert book_flag_changed(UNIT, "추적조사 TC-2027-0001", source="추적조사", plant_seq=b.plant_seq) == {"flagged": [b.book_seq], "new": [b.book_seq]}
            assert b.changed_after_issue and b.change_note == "추적조사 TC-2027-0001" and _hist(s, b).count("원본변경감지") == 1
            assert book_flag_changed(b.book_seq, "추적조사 TC-2027-0001", source="추적조사")["new"] == []  # 같은 사유는 한 번만
            assert _hist(s, b).count("원본변경감지") == 1
            assert book_flag_changed(b.book_seq, "추적조사 TC-2027-0002", source="추적조사")["new"] == [b.book_seq]
            assert b.change_note == "추적조사 TC-2027-0001; 추적조사 TC-2027-0002"
            assert ws.watch_book(s, b)["new"] in (True, False) and "TC-2027-0001" in b.change_note  # 감시가 남이 적은 사유를 지우지 않는다
        with bind_session(s):
            rows = db_ext_issued_changed(date(2027, 1, 19))  # 알림 대상: 그날 새로 켠 데이터북
            assert [r[3] for r in rows] == [f"{b.book_no}:2027-01-19"] and "TC-2027-0001" in rows[0][2]["change_note"]
        assert book_flag_changed("없는호기", "x", source="추적조사") == {"flagged": [], "new": []}
        b.status = code("6510", "개정중", session=s)
        assert book_flag_changed(b.book_seq, "또", source="추적조사") == {"flagged": [], "new": []}  # 발행 상태만
