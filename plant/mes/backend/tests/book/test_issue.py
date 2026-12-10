"""06 7.12~7.14절 발행·잠금·보존, 개정 시작·취소·개정 발행, 제출 기록과 반출, 4.3절 상태 전이(허용·금지), 8.2절 기능 권한(DB.ISSUE·DB.SUBMIT).

원천은 `book_helpers.issuable`이 막히지 않게 흉내 낸다(이동표 확인완료·미결 부적합 0건·수압 입회 서명본). 진짜 원천으로 모으는 것은 `test_collect_real.py`.
"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound
from plant_common.web.principal import Principal

from mes.modules.book import book_services as bs
from mes.modules.book import issue_services as iss
from mes.modules.book.check_services import run_check
from mes.modules.book.common import secs_of, used_items
from mes.modules.book.scope import Scope
from mes.modules.book.models import DbBook, DbBookHist, DbBookItem, DbCheckRun, DbIssue, DbIssueFile, DbSubmit
from mes.modules.book.services import book_of_unit
from mes.modules.nt.models import NtItem, NtRule
from mes.modules.sy.attach_services import attach_delete, attach_list
from mes.modules.sy.models import SyAttachGroup, SyDocViewLog

from .book_helpers import check_result, issuable, issue_acked, make_book, upload



def _setup(s, monkeypatch, tag="I", plant=None, **kw):
    return issuable(s, monkeypatch, tag, plant_seq=plant, **kw)


def _hist(s, b):
    return [code_name(h.event, session=s) for h in s.scalars(select(DbBookHist).where(DbBookHist.book_seq == b.book_seq).order_by(DbBookHist.hist_seq))]


def test_issue_blocked_by_open_book(db, d0118, people):  # 7.12 3: 막음이 있으면 거절(점검 기록은 남는다), 상태는 그대로, 발행 이력 없음
    with db() as s:
        u, b = make_book(s, "S1")
        qa = people.qa
        r = iss.book_issue(b, qa, session=s)
        assert r["blocked"] and not r["issued"] and r["check"]["block_cnt"] > 0 and r["rev"] == 0
        assert code_name(b.status, session=s) == "조립중" and b.cur_rev is None and b.last_check_seq == r["check"]["check_seq"]
        assert s.scalar(select(DbIssue).where(DbIssue.book_seq == b.book_seq)) is None
        assert "점검" in _hist(s, b) and "발행" not in _hist(s, b)


def test_issue_requires_qamgr(db, monkeypatch, d0118, people):  # 8.2 DB.ISSUE = 품질책임자만(검사원은 발행 전까지의 일을 다 하고 발행만 하지 않는다)
    with db() as s:
        u, b = _setup(s, monkeypatch, "S2", plant=people.plant)
        insp = people.insp
        with pytest.raises(Forbidden):
            iss.book_issue(b, insp, session=s)
        with pytest.raises(Forbidden):
            iss.revise_start(b, "x", who=insp, session=s)
        with pytest.raises(Forbidden):
            iss.submit_add(b, 0, submit_date=date(2027, 1, 18), to_kind="발주처", to_org="x", method="종이", who=insp, session=s)
        assert code_name(b.status, session=s) == "조립중"


def test_issue_rev0(db, monkeypatch, d0118, people):  # 7.12 5: 발행 이력·수록 파일 고정·목차 PDF·보존 연장·상태·이력·알림
    with db() as s:
        u, b = _setup(s, monkeypatch, "S3", plant=people.plant)
        qa = people.qa
        r = iss.book_issue(b, qa, session=s)
        assert r["issued"] and r["rev"] == 0 and r["rev_kind"] == "최초발행" and not r["blocked"] and not r["need_ack"]
        i = s.scalars(select(DbIssue).where(DbIssue.book_seq == b.book_seq)).one()
        assert i.rev_no == 0 and code_name(i.issue_kind, session=s) == "최초발행" and i.issued_by == qa.user_seq and i.check_seq == r["check"]["check_seq"]
        assert i.retain_until == date(2037, 1, 18) and i.base_date == date(2027, 1, 18) and i.pjt_name == "시험 프로젝트" and i.rev_reason is None
        assert (code_name(b.status, session=s), b.cur_rev, b.changed_after_issue, b.base_date) == ("발행", 0, False, date(2027, 1, 18))
        # 수록 파일 고정: 사용 항목의 파일마다 한 줄 + 목차 PDF
        lines = list(s.scalars(select(DbIssueFile).where(DbIssueFile.issue_seq == i.issue_seq).order_by(DbIssueFile.line_no)))
        assert i.file_cnt == len(lines) > 0
        used = used_items(s, b.book_seq)
        assert {ln.bitem_seq for ln in lines} == {it.bitem_seq for it in used}
        toc = [ln for ln in lines if ln.bitem_seq in {it.bitem_seq for it in used if it.collect_key.startswith("SYS:TOC:")}]
        assert len(toc) == 1 and toc[0].file_name.endswith("_목차.pdf") and toc[0].attach_group_seq == i.toc_attach_group_seq
        assert toc[0].sec_no == "01" and secs_of(s, b.book_seq)[0].item_cnt == 1
        f = attach_list(i.toc_attach_group_seq, session=s)[0]
        assert toc[0].file_hash == f["file_hash"] and f["file_name"] == f"{b.book_no}_Rev0_목차.pdf"
        g = s.get(SyAttachGroup, i.toc_attach_group_seq)
        assert g.src_table == "db_issue" and g.src_seq == i.issue_seq
        # 보존: 수록한 묶음마다 발행일 + db.retain_years
        for gseq in {ln.attach_group_seq for ln in lines}:
            assert s.get(SyAttachGroup, gseq).retain_until >= date(2037, 1, 18)
        assert s.get(SyAttachGroup, used[0].attach_group_seq).retain_reason == f"데이터북 {b.book_no} Rev.0 수록"
        assert _hist(s, b)[-1] == "발행" and "점검" in _hist(s, b)
        bk = book_of_unit(u.unit_no, session=s)  # 7.15: ERP 납품이 읽는 값
        assert bk["status_name"] == "발행" and bk["cur_rev"] == 0 and bk["issued_at"] == i.issued_at and bk["block_cnt"] == 0 and bk["changed_after_issue"] is False
        assert bk["last_check_at"] == s.get(DbCheckRun, i.check_seq).run_at
        # 알림 DB-ISSUED(생산관리·품질책임자)
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "DB-ISSUED")).one()
        items = list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq)))
        assert {it.recipient_user_seq for it in items} >= {qa.user_seq} and all(f"{b.book_no} Rev.0" in it.message for it in items)
        assert all(it.merge_key == f"BOOK:{b.book_no}" for it in items)


def test_issue_lock(db, monkeypatch, d0118, people):  # 4.3 발행: 수록 항목을 바꾸지 못한다(409). 점검·열람·제출은 된다
    with db() as s:
        u, b = _setup(s, monkeypatch, "S4", plant=people.plant)
        qa = people.qa
        iss.book_issue(b, qa, session=s)
        it = used_items(s, b.book_seq)[0]
        from mes.modules.book.collect import collect_book

        for call in (lambda: collect_book(b, session=s), lambda: bs.item_add(b, "02", "x", attach_group_seq=upload(s, grade=code_name(b.sec_grade, session=s)), session=s),
                     lambda: bs.item_exclude(b, it.bitem_seq, "x", session=s), lambda: bs.sec_na(b, "05", "x", session=s), lambda: bs.book_void(b, "x", session=s),
                     lambda: bs.book_change_template(b, "DBT-PV-UNIT", session=s), lambda: iss.book_issue(b, qa, session=s), lambda: iss.revise_cancel(b, session=s)):
            with pytest.raises(Conflict):
                call()
        c = run_check(b, "수동", session=s)  # 점검은 된다
        assert code_name(b.status, session=s) == "발행" and c["block_cnt"] >= 0


def test_issue_warning_needs_ack(db, monkeypatch, d0118, people):  # 7.12 4: 경고가 있으면 확인(체크)을 받는다
    with db() as s:
        u, b = _setup(s, monkeypatch, "S5", plant=people.plant)
        qa = people.qa
        extra = bs.item_add(b, "05", "원천이 사라질 항목", attach_group_seq=upload(s, grade=code_name(b.sec_grade, session=s), text="gone"), session=s)
        extra.item_status = code("6521", "원천없음", session=s)
        s.flush()
        r = iss.book_issue(b, qa, session=s)
        assert r["need_ack"] and not r["issued"] and [w["check_name"] for w in r["warnings"]] == ["수록원천없음"]
        assert code_name(b.status, session=s) == "조립중"
        r = iss.book_issue(b, qa, ack_warnings=True, session=s)
        assert r["issued"] and r["check"]["warn_cnt"] == 1


def test_revise_cycle(db, monkeypatch, d0118, people):  # 4.3 발행 → [개정 시작] 개정중 → [개정 취소] 발행 / [개정 발행] Rev.1 (사유★), 앞 Rev 발행본은 그대로, 7.13
    with db() as s:
        u, b = _setup(s, monkeypatch, "S6", plant=people.plant)
        qa = people.qa
        with pytest.raises(Conflict):  # 조립중은 개정을 시작할 수 없다
            iss.revise_start(b, "x", who=qa, session=s)
        iss.book_issue(b, qa, session=s)
        rev0 = s.scalars(select(DbIssue).where(DbIssue.book_seq == b.book_seq, DbIssue.rev_no == 0)).one()
        lines0 = [(ln.line_no, ln.file_hash) for ln in s.scalars(select(DbIssueFile).where(DbIssueFile.issue_seq == rev0.issue_seq).order_by(DbIssueFile.line_no))]
        with pytest.raises(Invalid):
            iss.revise_start(b, " ", who=qa, session=s)
        iss.revise_start(b, "수압시험 서명본 교체", who=qa, session=s)
        assert code_name(b.status, session=s) == "개정중" and b.cur_rev == 0
        iss.revise_cancel(b, who=qa, session=s)  # 개정 취소: 발행 상태로
        assert code_name(b.status, session=s) == "발행"
        with pytest.raises(Conflict):
            iss.revise_cancel(b, who=qa, session=s)
        iss.revise_start(b, "서명본 교체", who=qa, session=s)
        it = bs.item_add(b, "21", "Transfer form", attach_group_seq=upload(s, grade=code_name(b.sec_grade, session=s), text="tf"), session=s)  # 개정 중에는 바꿀 수 있다
        assert it.sec_no == "21" and code_name(s.get(DbBook, b.book_seq).status, session=s) == "개정중"
        with pytest.raises(Invalid):  # Rev.1부터 개정 사유 필수
            iss.book_issue(b, qa, session=s)
        r = iss.book_issue(b, qa, rev_reason="Transfer form 추가", session=s)
        assert r["issued"] and r["rev"] == 1 and r["rev_kind"] == "개정발행"
        i1 = s.scalars(select(DbIssue).where(DbIssue.book_seq == b.book_seq, DbIssue.rev_no == 1)).one()
        assert i1.rev_reason == "Transfer form 추가" and code_name(i1.issue_kind, session=s) == "개정발행" and (code_name(b.status, session=s), b.cur_rev) == ("발행", 1)
        assert [(ln.line_no, ln.file_hash) for ln in s.scalars(select(DbIssueFile).where(DbIssueFile.issue_seq == rev0.issue_seq).order_by(DbIssueFile.line_no))] == lines0
        toc = {i.collect_key: code_name(i.item_status, session=s) for i in s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq, DbBookItem.collect_key.like("SYS:TOC:%")))}
        assert toc == {"SYS:TOC:0": "제외", "SYS:TOC:1": "사용"}
        assert i1.file_cnt == i1.file_cnt and i1.file_cnt > rev0.file_cnt
        assert {"개정시작", "개정발행"} <= set(_hist(s, b))


def test_resubmit_notice_when_prev_rev_submitted(db, monkeypatch, d0118, people):  # 7.12 6: 개정 발행이고 앞 Rev의 제출 기록이 있으면 DB-RESUBMIT(앞 Rev 제출처 n곳)
    with db() as s:
        u, b = _setup(s, monkeypatch, "S7", plant=people.plant)
        qa = people.qa
        iss.book_issue(b, qa, session=s)
        iss.submit_add(b, 0, submit_date=date(2027, 1, 18), to_kind="발주처", to_org="청솔에너지(주)", method="종이", who=qa, session=s)
        iss.submit_add(b, 0, submit_date=date(2027, 1, 18), to_kind="공인검사원", to_org="시험검사원", method="메일", who=qa, session=s)
        iss.revise_start(b, "재발행", who=qa, session=s)
        iss.book_issue(b, qa, rev_reason="재발행", session=s)
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "DB-RESUBMIT")).one()
        msgs = [it.message for it in s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq))]
        assert msgs and all("앞 Rev 제출처 2곳" in m and "Rev.1" in m for m in msgs)


def test_submit_rules(db, monkeypatch, d0118, people):  # 7.14 제출 기록: 발행된 Rev만, 같은 Rev를 여러 곳에, 상태는 안 바뀐다, 코드 검증
    with db() as s:
        u, b = _setup(s, monkeypatch, "S8", plant=people.plant)
        qa = people.qa
        with pytest.raises(Invalid):  # 발행 전에는 제출할 Rev가 없다
            iss.submit_add(b, 0, submit_date=date(2027, 1, 18), to_kind="발주처", to_org="x", method="종이", who=qa, session=s)
        iss.book_issue(b, qa, session=s)
        base = dict(submit_date=date(2027, 1, 19), to_kind="발주처", to_org="청솔에너지(주)", method="종이", to_name="한도경", who=qa, session=s)
        a = iss.submit_add(b, 0, **base)
        c = iss.submit_add(b, 0, **{**base, "to_kind": "공인검사원", "to_org": "시험검사기관", "method": code("6519", "메일", session=s)})
        assert (a.book_seq, a.export_cnt, code_name(a.to_kind, session=s), code_name(c.method, session=s)) == (b.book_seq, 0, "발주처", "메일")
        for bad in ({"to_org": " "}, {"submit_date": None}, {"to_kind": "없는구분"}, {"method": None}):
            with pytest.raises(Invalid):
                iss.submit_add(b, 0, **{**base, **bad})
        with pytest.raises(Invalid):
            iss.submit_add(b, 7, **base)  # 없는 Rev
        assert code_name(b.status, session=s) == "발행" and "제출" in _hist(s, b)
        # 수령 확인 파일: 이 화면에서 올린 묶음(db_submit)만, 한 번만
        with ctxmod.use(user_seq=qa.user_seq, actor_kind="user"):
            g = upload(s, table="db_submit", text="receipt")
        iss.submit_add(b, 0, receipt_attach_group_seq=g, **base)
        with pytest.raises(Conflict):
            iss.submit_add(b, 0, receipt_attach_group_seq=g, **base)
        with pytest.raises(Invalid):
            iss.submit_add(b, 0, receipt_attach_group_seq=upload(s, table="qi_insp", owner="05"), **base)  # 다른 모듈 묶음
        # 중-8: 06-08 첨부 탭이 올린 묶음(`db_book_item` 소유, 만든 사람 본인)도 받고, 제출 기록 소유(`db_submit`)로 바꾼다
        with ctxmod.use(user_seq=qa.user_seq, actor_kind="user"):
            g2 = upload(s, table="db_book_item", text="receipt2")
        sub2 = iss.submit_add(b, 0, receipt_attach_group_seq=g2, **base)
        grp = s.get(SyAttachGroup, g2)
        assert (grp.src_table, grp.src_seq) == ("db_submit", sub2.submit_seq)
        with pytest.raises(Forbidden):  # 남이 올린 묶음은 못 쓴다
            iss.submit_add(b, 0, receipt_attach_group_seq=upload(s, table="db_book_item", text="r3"), **base)


def test_export_watermark_and_control(db, monkeypatch, d0118, people):  # 7.14 반출: 파일마다 01 attach_export(워터마크 사본, 열람 기록 `내려받기`), 통제기술은 "반출 제한", 삭제 표시는 사유와 함께 목록에
    with db() as s:
        plant = people.plant
        u, b = make_book(s, "S9", plant_seq=plant, no_drawing=True)
        from .book_helpers import fake_origin, make_witness_insp

        make_witness_insp(s, u.wos[0], upload(s, table="qi_insp", owner="05"))
        fake_origin(monkeypatch, ncr=[])
        from .book_helpers import fill_required

        fill_required(s, b)
        gone = bs.item_add(b, "22", "삭제될 자료", attach_group_seq=upload(s, grade=code_name(b.sec_grade, session=s), text="del"), session=s)
        bs.item_add(b, "21", "통제기술 자료", attach_group_seq=upload(s, grade="통제기술", text="ctl"), session=s)  # 데이터북 등급이 통제기술로 오른다
        qa = people.qa
        r = issue_acked(b, qa, session=s)
        assert r["issued"], r["check"]["items"]
        sub = iss.submit_add(b, 0, submit_date=date(2027, 1, 19), to_kind="발주처", to_org="청솔에너지(주)", method="전자매체", who=qa, session=s)
        attach_delete(gone.attach_group_seq, 1, "시험 삭제", session=s)
        s.commit()  # 첨부 파일은 커밋 때 저장소에 쓰인다
        res = iss.book_export(b, sub.submit_seq, qa, "계약 제출", session=s)
        by_title = {f["title"]: f for f in res["files"]}
        assert by_title["통제기술 자료"]["mode"] == "거부" and "반출 제한" in by_title["통제기술 자료"]["reason"]
        assert by_title["삭제될 자료"]["mode"] == "거부" and "삭제 표시" in by_title["삭제될 자료"]["reason"]
        ok = [f for f in res["files"] if f["mode"] == "내려받기"]
        assert ok and all(f["data"][:4] == b"%PDF" for f in ok) and res["exported"] == len(ok) and res["denied"] == len(res["files"]) - len(ok)
        assert sub.export_cnt == len(ok) and sub.export_at is not None and sub.export_by == qa.user_seq and "반출" in _hist(s, b)
        log = list(s.scalars(select(SyDocViewLog).where(SyDocViewLog.result == code("1513", "내려받기", session=s))))
        assert log and any("청솔에너지(주)" in (lg.watermark_text or "") and f"{b.book_no} Rev.0" in (lg.watermark_text or "") for lg in log)  # 제출본 {번호} Rev.{n} {제출처} {일시}
        # 중-5: 발행 때와 해시가 달라진 파일은 반출하지 않고 "발행본과 다름"으로 드러낸다
        from mes.modules.sy.models import SyAttachFile

        okfile = next(f for f in res["files"] if f["mode"] == "내려받기")
        line = s.scalars(select(DbIssueFile).where(DbIssueFile.issue_seq == sub.issue_seq, DbIssueFile.line_no == okfile["line_no"])).one()
        s.get(SyAttachFile, (line.attach_group_seq, line.serl)).file_hash = "0" * 64
        s.flush()
        res2 = iss.book_export(b, sub.submit_seq, qa, "다시", session=s)
        row2 = next(f for f in res2["files"] if f["line_no"] == okfile["line_no"])
        assert row2["mode"] == "거부" and row2["data"] is None and "발행본과 다름" in row2["reason"] and res2["exported"] == len(ok) - 1
        # 반출 기능은 품질책임자만
        insp = people.insp
        with pytest.raises(Forbidden):
            iss.book_export(b, sub.submit_seq, insp, None, session=s)
        # 제출 기록이 다른 데이터북의 것이면 404
        u2, b2 = make_book(s, "S9B", plant_seq=plant)
        with pytest.raises(NotFound):
            iss.book_export(b2, sub.submit_seq, qa, None, session=s)


def test_issue_rev_does_not_move_when_source_files_change(db, monkeypatch, d0118, people):  # 7.12 잠금: 원본 묶음에 파일이 더해져도 발행본 목록은 바뀌지 않는다(출력·열람은 db_issue_file로)
    with db() as s:
        u, b = _setup(s, monkeypatch, "SA", plant=people.plant)
        qa = people.qa
        iss.book_issue(b, qa, session=s)
        i = s.scalars(select(DbIssue).where(DbIssue.book_seq == b.book_seq)).one()
        before = [(ln.attach_group_seq, ln.serl, ln.file_hash) for ln in s.scalars(select(DbIssueFile).where(DbIssueFile.issue_seq == i.issue_seq).order_by(DbIssueFile.line_no))]
        it = next(x for x in used_items(s, b.book_seq) if x.add_kind == "사람")
        upload_into = it.attach_group_seq
        from mes.modules.sy.attach_services import attach_put

        attach_put(upload_into, [("later.pdf", b"%PDF-1.4 later")], code_name(b.sec_grade, session=s), "자사", "06", "db_book_item", None, session=s)
        after = [(ln.attach_group_seq, ln.serl, ln.file_hash) for ln in s.scalars(select(DbIssueFile).where(DbIssueFile.issue_seq == i.issue_seq).order_by(DbIssueFile.line_no))]
        assert before == after and len(attach_list(upload_into, session=s)) == 2


def test_ack_is_bound_to_shown_warnings(db, monkeypatch, d0118, people):  # 중-7: 확인은 본 경고에만 — 처음부터 체크해도 첫 호출은 보이기만, 확인 뒤 새 경고가 생기면 무효
    with db() as s:
        u, b = _setup(s, monkeypatch, "S5B", plant=people.plant)
        qa = people.qa
        g1 = upload(s, grade=code_name(b.sec_grade, session=s), text="gone1")
        e1 = bs.item_add(b, "05", "사라질 항목 1", attach_group_seq=g1, session=s)
        e1.item_status = code("6521", "원천없음", session=s)
        s.flush()
        r = iss.book_issue(b, qa, ack_warnings=True, session=s)  # 체크를 미리 해 둬도 본 경고가 없다
        assert r["need_ack"] and not r["issued"] and not r["ack_stale"]
        e2 = bs.item_add(b, "05", "사라질 항목 2", attach_group_seq=upload(s, grade=code_name(b.sec_grade, session=s), text="gone2"), session=s)
        e2.item_status = code("6521", "원천없음", session=s)  # 확인 뒤에 새 경고가 생긴다
        s.flush()
        r = iss.book_issue(b, qa, ack_warnings=True, session=s)
        assert r["need_ack"] and r["ack_stale"] and not r["issued"] and "사라질 항목 2" in r["warnings"][0]["target_text"]
        assert code_name(b.status, session=s) == "조립중"
        r = iss.book_issue(b, qa, ack_warnings=True, session=s)  # 새로 본 경고를 확인하면 발행된다
        assert r["issued"]


def test_issue_collects_with_today_as_base_date(db, monkeypatch, d0118, people):  # 중-2: 기준일을 오늘로 둔 뒤에 모은다 — 발행 직전에 개정된 도면(as-built)이 그 발행에 수록된다
    from mes.modules.book import collect as col
    from mes.modules.book import check_services as cks_

    with db() as s:
        u, b = _setup(s, monkeypatch, "S5C", plant=people.plant)
        b.base_date = date(2027, 1, 10)
        g_old, g_new = upload(s, owner="01", table="md_drawing_rev", text="old"), upload(s, owner="01", table="md_drawing_rev", text="new")

        def doc_list(kind, item_seq, at=None, session=None):  # 1월 15일에 Rev.B가 시행된다
            return [{"doc_no": "D-T-9", "rev_no": "B", "rev_seq": 2, "attach_group_seq": g_new}] if at >= date(2027, 1, 15) else                    [{"doc_no": "D-T-9", "rev_no": "A", "rev_seq": 1, "attach_group_seq": g_old}]

        monkeypatch.setattr(col, "doc_list", doc_list)
        monkeypatch.setattr(cks_, "doc_list", doc_list)
        monkeypatch.setattr(Scope, "item_seqs", lambda self: [1])
        r = iss.book_issue(b, people.qa, session=s)
        assert r["issued"] and not any(w["check_name"] == "도면개정" for w in r["warnings"]), r["warnings"]
        it = s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq, DbBookItem.collect_key == "01도면:D-T-9")).one()
        assert it.attach_group_seq == g_new and b.base_date == date(2027, 1, 18)


def test_issued_toc_uses_issue_time_snapshot(db, monkeypatch, d0118, people):  # 중-4: 발행 Rev의 목차 출력은 발행 때 굳힌 목차 줄로 — 개정 중에 수록을 바꿔도 같은 출력
    from mes.modules.book.print_services import toc_data

    with db() as s:
        u, b = _setup(s, monkeypatch, "S7", plant=people.plant)
        qa = people.qa
        assert issue_acked(b, qa, session=s)["issued"]
        before = toc_data(s, b, 0)["secs"]
        assert before and any(x["fill_name"] == "수록" and x["req_name"] == "필수" for x in before)
        iss.revise_start(b, "서명본 교체", who=qa, session=s)
        mine = next(i for i in used_items(s, b.book_seq) if i.collect_key.startswith("MAN:"))
        bs.item_exclude(b, mine.bitem_seq, "교체", who=qa, session=s)  # 필수 목차가 누락으로 바뀐다
        s.flush()
        now = toc_data(s, b, None)["secs"]
        assert now != before and any(x["fill_name"] == "누락" for x in now)  # 지금(초안)은 달라졌다
        assert toc_data(s, b, 0)["secs"] == before  # 발행 Rev 0 출력은 그대로
