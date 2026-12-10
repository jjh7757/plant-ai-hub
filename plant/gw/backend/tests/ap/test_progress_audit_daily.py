"""03 결재진행조회 03-11(5.11), 감사 조회 `ap_*_log_search`(7.7·9.2, 01 5.24), 매일 점검 `AP.DAILY`(7.11)와 `AP-HOLD-AGED`·`AP-ERP-NOREPLY` 추출."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.jobs import run_task_now

from gw.core import code_name
from gw.modules.ap import daily, hooks
from gw.modules.ap.audit_search import ap_action_log_search, ap_print_log_search, ap_view_log_search
from gw.modules.ap.daily import erp_noreply_docs, hold_aged_rows, run_daily, step_stuck
from gw.modules.ap.history import ap_view_history
from gw.modules.ap.models import ApDoc, ApLine, ApPrintLog
from gw.modules.ap.progress import ap_progress_lines, ap_progress_search
from gw.modules.ap.reads import ap_retain_overdue_count
from gw.modules.ap.view import doc_open
from gw.modules.nt.models import NtItem
from gw.modules.nt.services import EXTRACTORS
from gw.modules.og.models import OgEmp
from gw.modules.sy.models import SyJobRun
from tests.al.helpers import absence

from .view_helpers import *  # noqa: F401,F403


@pytest.fixture()
def demo(db, ex):
    return build_demo(db, ex)


def items_of(s, emp, needle):
    return [i for i in s.scalars(select(NtItem)) if i.recipient_user_seq == uid(s, emp) and needle in i.card_json]


def search(s, who, **kw):
    kw.setdefault("from_date", date(2026, 1, 1))
    kw.setdefault("to_date", date(2027, 12, 31))
    return ap_progress_search(uid(s, who), kw.pop("from_date"), kw.pop("to_date"), session=s, **kw)


# ---------------------------------------------------------------- 03-11 결재진행조회


def test_511_progress_rows_without_body_or_opinions(db, demo):  # 5.11: 시트(문서) — 차례인 칸·대결자·멈춘 사유, 본문·첨부·의견·댓글 칸이 없다
    with clock.freeze(D_DAY), db() as s:
        r = search(s, LIM)
        assert r["show_title"] is True and [x["doc_id"] for x in r["rows"]] == [demo["C"], demo["D"]]  # 상신 최근 먼저, 기본 `진행`
        c, d = r["rows"]
        assert (c["current"]["label"], c["current"]["line_kind"], c["delegate"]) == ("임수빈 부장", "결재", {"emp_no": JO, "name": "조현우"})
        assert (d["badge"], d["current"]["label"], d["delegate"], d["stuck_reason"]) == ("결재보류", "배성훈 상무", None, None)
        assert d["current"]["arrived_at"] == datetime(2027, 1, 14, 17, 5) and d["current"]["wait_days"] == 1  # 보류 2027-01-15 → 1영업일
        assert d["drafter_label"].startswith("김도윤 대리") and d["submitted_at"] == datetime(2027, 1, 14, 13, 30)
        forbidden = {"body", "attachments", "comment", "comments", "opinions", "submit_comment", "body_json", "lines"}
        assert not (forbidden & set(d)) and not (forbidden & set(d["current"]))


def test_511_progress_conditions(db, demo):  # 5.11 조회조건: 상신 기간★, 양식, 문서상태(기본 진행), 기안 부서(☐아래 부서 포함), 결재 문서 ID, ☐멈춘 문서만
    with clock.freeze(D_DAY), db() as s:
        assert len(search(s, LIM, status="전체")["rows"]) == 5
        assert [x["doc_id"] for x in search(s, LIM, status="완료")["rows"]] == [demo["B2"], demo["A"]]
        assert [x["doc_id"] for x in search(s, LIM, status="반려")["rows"]] == [demo["B1"]]
        assert [x["doc_id"] for x in search(s, LIM, status="전체", from_date=date(2026, 11, 1), to_date=date(2026, 11, 30))["rows"]] == [demo["B2"], demo["B1"]]
        assert [x["doc_id"] for x in search(s, LIM, doc_id=demo["D"])["rows"]] == [demo["D"]]
        assert [x["doc_id"] for x in search(s, LIM, status="전체", dept_cd="D500")["rows"]] == [demo["B2"], demo["B1"]]  # 구매팀
        assert [x["doc_id"] for x in search(s, LIM, dept_cd="D300", include_sub=True)["rows"]] == [demo["D"]]  # 사업관리본부 아래 PM팀
        assert search(s, LIM, dept_cd="D300", include_sub=False)["rows"] == []
        form = doc_of(s, demo["D"]).form_seq
        assert [x["doc_id"] for x in search(s, LIM, form_seq=form)["rows"]] == [demo["D"]]
        with pytest.raises(Invalid, match="기간"):
            ap_progress_search(uid(s, LIM), None, date(2027, 1, 31), session=s)
        assert search(s, LIM, stuck_only=True)["rows"] == []  # D에는 아무도 멈추지 않았다


def test_511_stuck_reasons_hold_wait_and_blocked(db, demo):  # 5.11 멈춘 사유: `보류 n영업일`·`대기 n영업일`(기준 `ap.hold_aged_biz_days`)·`결재자 퇴직` …
    with clock.freeze(T(2027, 1, 20, 9, 0)), db() as s:
        rows = {x["doc_id"]: x for x in search(s, LIM, stuck_only=True)["rows"]}
        assert rows[demo["D"]]["stuck_reason"] == "보류 3영업일" and rows[demo["C"]]["stuck_reason"] == "대기 3영업일"
    with clock.freeze(D_DAY), db() as s:
        s.scalars(select(OgEmp).where(OgEmp.emp_no == BAE)).one().work_status = code("2003", "퇴직", session=s)
        s.flush()
        step_stuck(s, date(2027, 1, 18))  # AP.DAILY 4단계가 칸에 사유를 맞춘다
        r = search(s, LIM, stuck_only=True)["rows"]
        assert [(x["doc_id"], x["stuck_reason"]) for x in r] == [(demo["D"], "결재자 퇴직")]


def test_511_title_rules_and_roles(db, demo, make_user):  # 5.11 ②·⑤·개요 8: 통제기술 제목은 자격 없으면 `***`, 시스템관리자 권한이 있으면 제목 열 없음, 결재관리자만(처리 안에서 다시 확인)
    with clock.freeze(D_DAY), db() as s:
        set_grade(s, demo["D"], "통제기술")
        rows = {x["doc_id"]: x for x in search(s, LIM)["rows"]}
        assert rows[demo["D"]]["title"] == "***" and rows[demo["D"]]["sec_grade"] == "통제기술" and rows[demo["C"]]["title"].startswith("회계전표")
        for who in (KIM, YUN, SEO, LEE):
            with pytest.raises(Forbidden):
                search(s, who)
        with pytest.raises(Forbidden):
            ap_progress_search(gwadmin_seq(s), date(2026, 1, 1), date(2027, 12, 31), session=s)
    both = make_user("both01", ("APPRADMIN", "SYSADMIN"))
    with clock.freeze(D_DAY), db() as s:
        r = ap_progress_search(both.user_seq, date(2026, 1, 1), date(2027, 12, 31), session=s)
        assert r["show_title"] is False and all(x["title"] is None for x in r["rows"]) and r["rows"]
        assert ap_progress_lines(demo["C"], both.user_seq, session=s)["title"] is None


def test_511_lines_and_view_log_for_chosen_document(db, demo):  # 5.11 시트(결재선)·③: 의견은 없다. 고른 문서마다 `ap_view_log`(경로 결재진행조회·관계 결재관리자·결과 보기), 03-06에 "결재관리자 진행 조회"
    with clock.freeze(D_DAY), db() as s:
        out = ap_progress_lines(demo["D"], uid(s, LIM), client_ip="10.1.1.1", session=s)
        assert [(x["line_no"], x["line_kind"], x["status"], x["name"], x["dept_name"], x["duty_name"]) for x in out["lines"]] == [
            (0, "기안", "상신", "김도윤 대리", "PM팀", "팀원"), (1, "결재", "승인", "정민아 부장", "PM팀", "팀장"),
            (2, "결재", "보류", "배성훈 상무", "사업관리본부", "본부장")]
        assert all("comment" not in x for x in out["lines"]) and "야간 안전관리" not in str(out)
        rows = ap_view_log_search(date(2027, 1, 1), date(2027, 12, 31), session=s)
        assert [(r["doc_id"], r["path"], r["result"], r["relation"], r["client_ip"]) for r in rows] == [
            (demo["D"], "결재진행조회", "보기", "결재관리자", "10.1.1.1")]
        h = ap_view_history(demo["D"], uid(s, KIM), session=s)
        assert [(v["relation"], v["path"], v["result"], v["viewer_label"]) for v in h["views"]] == [
            ("결재관리자", "결재진행조회", "보기", "임수빈 부장 / 재무팀")]
        with pytest.raises(Forbidden):
            ap_progress_lines(demo["D"], uid(s, KIM), session=s)
        with pytest.raises(NotFound):
            ap_progress_lines("GW20990101-999999", uid(s, LIM), session=s)
        # 결재관리자는 이 길로 문서를 열 수 없다: 관계가 없으면 03-04는 거부(8.4)
        assert doc_open(demo["D"], uid(s, LIM), "결재진행조회", session=s)["ok"] is False


def test_511_erp_reply_and_blocked_only_filter(db, demo):  # 5.11 ERP 회신(연동): 완료된 문서에 회신이 없으면 `회신 없음 n시간`
    with clock.freeze(D_DAY), db() as s:
        r = {x["doc_id"]: x for x in search(s, LIM, status="완료")["rows"]}
        assert r[demo["A"]]["erp_reply"].startswith("회신 없음 ")
        hooks.register_ex_hook("ex_result_of", lambda q: [{"kind": "확정성공"}])
        assert all(x["erp_reply"] is None for x in search(s, LIM, status="완료")["rows"])


# ---------------------------------------------------------------- 감사 조회 (01-24)


def test_924_action_log_search_rows_and_filters(db, demo):  # 9.2 `ap_action_log_search`: 문서 B-2의 처리 이력(7.13), 기간·처리자·결재 문서 ID·처리 거르기
    with clock.freeze(D_DAY), db() as s:
        rows = ap_action_log_search(date(2026, 11, 1), date(2026, 11, 30), doc_id=demo["B2"], viewer_user_seq=uid(s, YUN), session=s)
        assert [(r["action"], r["actor_label"]) for r in rows] == [
            ("상신", "이하늘 사원 / 구매팀"), ("협조", "김도윤 대리 / PM팀"), ("승인", "노은정 차장 / 구매팀"), ("전결", "배성훈 상무 / 사업관리본부"),
            ("완료", "배성훈 상무 / 사업관리본부"), ("ERP회신", "SYSTEM")]
        assert rows[3]["acted_at"] == datetime(2026, 11, 19, 10, 2) and rows[0]["form_name"] == "프로젝트 구매품의서(연동)"
        assert set(rows[0]) >= {"acted_at", "doc_id", "form_name", "sec_grade", "title", "action", "actor_label", "acting_yn", "orig_emp_no", "orig_name",
                                "client_ip"} and "comment" not in rows[0]
        assert [r["action"] for r in ap_action_log_search(date(2026, 1, 1), date(2027, 12, 31), actor_emp_no=BAE, session=s)] == [
            "승인", "전결", "완료", "보류"]
        assert [r["action"] for r in ap_action_log_search(date(2026, 1, 1), date(2027, 12, 31), action="반려", session=s)] == ["반려"]
        assert ap_action_log_search(date(2026, 11, 19), date(2026, 11, 19), session=s)[0]["acted_at"].date() == date(2026, 11, 19)  # 양 끝 날짜 포함
        assert ap_action_log_search(date(2026, 12, 1), date(2026, 12, 31), session=s) == []


def test_924_action_log_delegate_columns_and_control_title_mask(db, demo):  # 7.13 대결 열(대결 여부·원 결재자)과 통제기술 제목 가림(보는 사람에게 자격이 없으면 `***`)
    with clock.freeze(T(2027, 1, 18, 10, 0)), db() as s:
        act(s, demo["C"], "승인", JO, "대결 승인")
        set_grade(s, demo["D"], "통제기술")
        rows = ap_action_log_search(date(2027, 1, 18), date(2027, 1, 18), actor_emp_no=JO, session=s)
        assert [(r["action"], r["acting_yn"], r["orig_emp_no"], r["orig_name"]) for r in rows] == [("승인", True, LIM, "임수빈"), ("완료", True, LIM, "임수빈")]
        # 로그의 등급은 처리 때의 값: 통제기술로 올린 D가 아니라 처리 때 등급이 가린다 — 통제기술 처리 이력을 직접 만든다
        from gw.modules.ap.util import log_action
        d = doc_of(s, demo["D"])
        log_action(s, d, "승인", actor_emp_no=JUNG, line_no=1)
        for viewer, shown in ((YUN, "***"), (SEO, "***"), (BAE, d.title)):
            rr = [r for r in ap_action_log_search(date(2027, 1, 18), date(2027, 1, 18), doc_id=demo["D"], viewer_user_seq=uid(s, viewer), session=s)]
            assert rr[-1]["title"] == shown and rr[-1]["sec_grade"] == "통제기술"
        assert ap_action_log_search(date(2027, 1, 18), date(2027, 1, 18), doc_id=demo["D"], session=s)[-1]["title"] == "***"  # 보는 사람을 모르면 가린다


def test_924_view_log_search_includes_denials_and_unknown_ids(db, demo):  # 9.2 `ap_view_log_search`: 거부·없는 문서(요청한 값만)·결과 거르기, 제목 가림
    with clock.freeze(D_DAY), db() as s:
        doc_open(demo["B2"], uid(s, LEE), "box", "10.0.0.5", session=s)
        doc_open(demo["B2"], uid(s, YUN), None, "10.0.0.9", session=s)  # 7.13: 윤가영 — 관계 없음, 주소직접
        doc_open("GW20990101-999999", uid(s, YUN), None, "10.0.0.9", session=s)
        rows = ap_view_log_search(date(2027, 1, 18), date(2027, 1, 18), viewer_user_seq=uid(s, YUN), session=s)
        assert [(r["doc_id"], r["viewer_label"], r["path"], r["result"], r["deny_reason"], r["client_ip"]) for r in rows] == [
            (demo["B2"], "이하늘 사원 / 구매팀", "결재함", "보기", None, "10.0.0.5"),
            (demo["B2"], "윤가영 차장 / 정보보안팀", "주소직접", "거부", "관계 없음", "10.0.0.9"),
            ("GW20990101-999999", "윤가영 차장 / 정보보안팀", "주소직접", "거부", "없는 문서", "10.0.0.9")]
        assert rows[2]["form_name"] is None and rows[2]["title"] is None and rows[2]["sec_grade"] is None  # 요청한 값만
        assert rows[1]["form_name"] == "프로젝트 구매품의서(연동)" and rows[1]["sec_grade"] == "대외비" and rows[1]["title"].startswith("구매품의_")
        assert [r["viewer_emp_no"] for r in ap_view_log_search(date(2027, 1, 18), date(2027, 1, 18), result="거부", session=s)] == [YUN, YUN]
        assert len(ap_view_log_search(date(2027, 1, 18), date(2027, 1, 18), viewer_emp_no=LEE, session=s)) == 1
        assert len(ap_view_log_search(date(2027, 1, 18), date(2027, 1, 18), doc_id="GW20990101-999999", session=s)) == 1  # 요청한 값으로도 찾는다
        set_grade(s, demo["B2"], "통제기술")
        masked = ap_view_log_search(date(2027, 1, 18), date(2027, 1, 18), doc_id=demo["B2"], viewer_user_seq=uid(s, YUN), session=s)
        assert {r["title"] for r in masked} == {"***"}


def test_924_print_log_search_has_no_title(db, demo):  # 9.2 `ap_print_log_search`: 7.13 인쇄 기록(결재의견 포함, 워터마크, 직인 없음, 3쪽, 출력). 제목 열이 없다
    with clock.freeze(T(2026, 11, 19, 10, 30)), db() as s:
        d = doc_of(s, demo["B2"])
        s.add(ApPrintLog(printed_at=clock.now_ms(), doc_seq=d.doc_seq, doc_id=d.doc_id, emp_no=LEE, sec_grade=d.sec_grade, options="의견", watermark_yn=True,
                         seal_use_no=None, pages=3, pdf_hash=None, result=code("3513", "출력", session=s), deny_reason=None, client_ip="10.0.0.5"))
        s.add(ApPrintLog(printed_at=clock.now_ms(), doc_seq=d.doc_seq, doc_id=d.doc_id, emp_no=KIM, sec_grade=d.sec_grade, options="", watermark_yn=False,
                         result=code("3513", "거부", session=s), deny_reason="통제기술 인쇄 불가", client_ip="10.0.0.6"))
        s.flush()
        rows = ap_print_log_search(date(2026, 11, 19), date(2026, 11, 19), session=s)
        assert [(r["doc_id"], r["emp_label"], r["watermark_yn"], r["pages"], r["result"], r["deny_reason"], r["client_ip"]) for r in rows] == [
            (demo["B2"], "이하늘 사원 / 구매팀", True, 3, "출력", None, "10.0.0.5"),
            (demo["B2"], "김도윤 대리 / PM팀", False, None, "거부", "통제기술 인쇄 불가", "10.0.0.6")]
        assert "title" not in rows[0] and rows[0]["form_name"] == "프로젝트 구매품의서(연동)" and rows[0]["sec_grade"] == "대외비"
        assert len(ap_print_log_search(date(2026, 11, 19), date(2026, 11, 19), emp_no=KIM, session=s)) == 1
        assert ap_print_log_search(date(2026, 11, 20), date(2026, 11, 30), session=s) == []
        assert ap_print_log_search(date(2026, 11, 19), date(2026, 11, 19), doc_id=demo["A"], session=s) == []


# ---------------------------------------------------------------- 7.11 AP.DAILY


def count(s, needle):
    return len([i for i in s.scalars(select(NtItem)) if needle in i.card_json])


def test_711_step1_hold_aged_every_n_business_days(db, demo):  # 7.11 1단계 + 7.13: D(월)는 1영업일이라 알리지 않고, 01-20(수) 3영업일째에 배성훈·김도윤에게. 3영업일마다 한 번
    with clock.freeze(D_DAY), db() as s:
        assert run_daily(s, date(2027, 1, 18), at=D_DAY)["hold"] == 0
        assert hold_aged_rows(s, date(2027, 1, 18)) == []
    with clock.freeze(T(2027, 1, 20, 7, 30)), db() as s:
        rows = hold_aged_rows(s, date(2027, 1, 20))
        assert len(rows) == 1 and rows[0][3] == f"DOC:{demo['D']}:HOLD1" and len(rows[0][0]) == 2
        r = run_daily(s, date(2027, 1, 20), at=T(2027, 1, 20, 7, 30))
        assert r["hold"] == 2
        assert len(items_of(s, BAE, "(전자결재) 보류 3영업일")) == 1 and len(items_of(s, KIM, "(전자결재) 보류 3영업일")) == 1
        assert run_daily(s, date(2027, 1, 20), at=T(2027, 1, 20, 7, 31))["hold"] == 0  # 같은 날 다시 돌려도 겹치지 않는다
    with clock.freeze(T(2027, 1, 21, 7, 30)), db() as s:
        assert run_daily(s, date(2027, 1, 21), at=T(2027, 1, 21, 7, 30))["hold"] == 0  # 4영업일: 아직 같은 회차
    with clock.freeze(T(2027, 1, 25, 7, 30)), db() as s:
        assert run_daily(s, date(2027, 1, 25), at=T(2027, 1, 25, 7, 30))["hold"] == 2  # 6영업일: 다음 회차
        assert len(items_of(s, BAE, "(전자결재) 보류 6영업일")) == 1
    with clock.freeze(T(2027, 1, 26, 8, 0)), db() as s:
        act(s, demo["D"], "승인", BAE)  # 처리하면 더 알리지 않는다
    with clock.freeze(T(2027, 2, 15, 7, 30)), db() as s:
        assert run_daily(s, date(2027, 2, 15), at=T(2027, 2, 15, 7, 30))["hold"] == 0


def test_711_extractor_registered_and_idempotent_with_ap_daily(db, demo):  # 7.10 일일 규칙의 추출기 `ap_hold_aged_targets`(NT.DAILY가 부른다)와 AP.DAILY 1단계가 같은 알림을 겹쳐 넣지 않는다
    assert EXTRACTORS["AP-HOLD-AGED"] is EXTRACTORS["ap_hold_aged_targets"] is daily.ap_hold_aged_targets
    with clock.freeze(T(2027, 1, 20, 7, 30)), db() as s:
        rows = daily.ap_hold_aged_targets(date(2027, 1, 20))  # `@nt_extractor`의 출력 모양
        assert len(rows) == 1 and rows[0][2]["hold_days"] == 3 and rows[0][2]["comment"] == "야간 안전관리 계획을 붙여 주십시오"
        assert {r for _, r in rows[0][0]} == {"결재자", "기안자"} and rows[0][5] == f"DOC:{demo['D']}"
    clock.set_frozen(T(2027, 1, 20, 8, 10))
    run_task_now("NT.DAILY")  # 추출기 먼저
    with db() as s:
        assert count(s, "보류 3영업일") == 2
    clock.set_frozen(T(2027, 1, 20, 7, 30))
    run_task_now("AP.DAILY")
    with db() as s:
        assert count(s, "보류 3영업일") == 2  # 겹치지 않는다


def test_711_step2_erp_noreply_only_acked_documents(db, demo):  # 7.11 2단계: 완료된 지 `ap.erp_reply_wait_hours`(2시간)가 지난 연동 문서 중 `done_acked`이고 `ex_result_of`가 빈 것만. 한 장(문서 목록), 결재관리자·시스템관리자
    with clock.freeze(D_DAY), db() as s:
        assert erp_noreply_docs(s, D_DAY) == []  # 04가 상태를 주지 않으면(등록 없음) 세지 않는다
        hooks.register_ex_hook("ex_notify_state", lambda q: {"state": "정상", "done_acked": False})
        assert erp_noreply_docs(s, D_DAY) == []  # 통지가 실패·대기인 문서는 EX.DAILY의 몫
        hooks.register_ex_hook("ex_notify_state", lambda q: {"state": "정상", "done_acked": True})
        assert [d.doc_id for d in erp_noreply_docs(s, D_DAY)] == [demo["A"], demo["B2"]]  # B-1은 반려, C·D는 진행 중, D는 일반
        hooks.register_ex_hook("ex_result_of", lambda q: [{"kind": "확정성공"}] if q == demo["seq"]["A"] else [])
        assert [d.doc_id for d in erp_noreply_docs(s, D_DAY)] == [demo["B2"]]  # 회신이 있는 문서는 뺀다
        r = run_daily(s, date(2027, 1, 18), at=D_DAY)
        assert r["erp"] == 1
        for who in (LIM, SEO):  # 결재관리자·시스템관리자
            got = items_of(s, who, "(전자결재) ERP 회신 없음")
            assert len(got) == 1 and demo["B2"] in got[0].card_json and "구매품의_구매팀" not in got[0].card_json  # 제목 없음
        assert items_of(s, KIM, "ERP 회신 없음") == [] and items_of(s, YUN, "ERP 회신 없음") == []


def test_711_step2_waiting_hours_boundary(db, ex):  # 7.11 2단계: 완료 2시간 안에는 세지 않는다
    with clock.freeze(T(2027, 1, 18, 9, 0)), db() as s:
        absence(s, LIM, date(2027, 1, 15), date(2027, 1, 19), JO)
        r = erp_draft(ex, s, 4, HWANG, "ERP_SLIP", amount="4620000", title="전표", grade="사내")
        did = submit(s, r["doc_seq"], HWANG)["doc_id"]
        act(s, did, "승인", JO)
    hooks.register_ex_hook("ex_notify_state", lambda q: {"state": "정상", "done_acked": True})
    with clock.freeze(T(2027, 1, 18, 10, 59)), db() as s:
        assert erp_noreply_docs(s, T(2027, 1, 18, 10, 59)) == []
    with clock.freeze(T(2027, 1, 18, 11, 0)), db() as s:
        assert [d.doc_id for d in erp_noreply_docs(s, T(2027, 1, 18, 11, 0))] == [did]


def test_711_step3_missed_org_changes_replayed(db, demo, monkeypatch):  # 7.11 3단계: 01 `og_status_changes(지난 실행 시각)`로 놓친 퇴직·휴직을 `ap_on_org_change`로 다시 맞춘다(같은 결과면 아무것도 안 한다)
    seen = []
    changes = [{"emp_no": BAE, "from_status": "재직", "to_status": "퇴직", "changed_at": D_DAY}]
    monkeypatch.setattr(daily, "og_status_changes", lambda since, session=None: seen.append(since) or changes)
    with clock.freeze(D_DAY), db() as s:
        eseq, _eid = general_doc(s, KIM, title="E")  # 배성훈은 뒤 칸(`대기`)
        s.scalars(select(OgEmp).where(OgEmp.emp_no == BAE)).one().work_status = code("2003", "퇴직", session=s)
        s.flush()
        since = T(2027, 1, 17, 7, 30)
        r = run_daily(s, date(2027, 1, 18), since=since, at=D_DAY)
        assert r["org"] == 2 and seen == [since]  # 문서 D의 차례인 칸과 E의 뒤 칸
        assert s.get(ApLine, (eseq, 2)).blocked_reason == "결재자 퇴직" and s.get(ApLine, (demo["seq"]["D"], 2)).blocked_reason == "결재자 퇴직"
        assert run_daily(s, date(2027, 1, 18), since=since, at=D_DAY)["org"] == 0  # 같은 결과면 바꾸지 않는다


def test_711_step4_stuck_documents_blocked_reason_and_clear(db, demo):  # 7.11 4단계: 차례인 칸의 원 결재자가 퇴직·휴직·계정 중지, 또는 부재인데 대결자가 없는 문서 → `blocked_reason`, 해소되면 지운다
    with clock.freeze(D_DAY), db() as s:
        emp = s.scalars(select(OgEmp).where(OgEmp.emp_no == BAE)).one()
        line = s.get(ApLine, (demo["seq"]["D"], 2))
        emp.work_status = code("2003", "휴직", session=s)
        s.flush()
        assert step_stuck(s, date(2027, 1, 18)) == {"stuck": 1, "changed": 1} and line.blocked_reason == "결재자 휴직"
        assert step_stuck(s, date(2027, 1, 18)) == {"stuck": 1, "changed": 0}  # 같은 결과면 그대로
        emp.work_status = code("2003", "재직", session=s)  # 복직
        s.flush()
        assert step_stuck(s, date(2027, 1, 18)) == {"stuck": 0, "changed": 1} and line.blocked_reason is None
        # 대결자 없는 부재: E의 첫 칸(정민아)
        seq, did = general_doc(s, KIM, title="E")
        absence(s, JUNG, date(2027, 1, 18), date(2027, 1, 20), None)
        step_stuck(s, date(2027, 1, 18))
        assert s.scalars(select(ApLine).where(ApLine.doc_seq == seq, ApLine.line_no == 1)).one().blocked_reason == "대결자 없음"
        assert [x["doc_id"] for x in search(s, LIM, stuck_only=True)["rows"]] == [did]  # 03-11 `멈춘 문서만`이 이 결과를 본다
        # 대결자가 기안자 본인이면 대결하지 않는다 — 사유가 같이 보인다
        absence(s, BAE, date(2027, 1, 18), date(2027, 1, 20), KIM)
        step_stuck(s, date(2027, 1, 18))
        assert s.scalars(select(ApLine).where(ApLine.emp_no == BAE, ApLine.line_no == 2, ApLine.doc_seq == demo["seq"]["D"])).one().blocked_reason \
            == "대결자 없음 (기안자 본인)"
        # 부재가 끝나면 지운다
        assert step_stuck(s, date(2027, 1, 22))["stuck"] == 0
        assert s.scalars(select(ApLine).where(ApLine.doc_seq == seq, ApLine.line_no == 1)).one().blocked_reason is None


def test_711_step5_expired_linked_drafts_removed_after_keep_days(db, ex):  # 7.11 5단계: 만료·취소된 연동 임시저장은 그 뒤 `ap.expired_draft_keep_days`(7)일이 지나면 지운다(결재 문서 ID가 없어 처리 이력은 없다)
    with clock.freeze(T(2027, 1, 10, 9, 0)), db() as s:
        a = erp_draft(ex, s, 9, KIM, "ERP_PJT_BGT", amount="3280000000", title="만료 초안", pjt=PJT, pm=KIM)["doc_seq"]
        b = erp_draft(ex, s, 10, KIM, "ERP_PJT_BGT", amount="3280000000", title="유효 초안", pjt=PJT, pm=KIM)["doc_seq"]
        c = gen_draft(s, KIM, title="일반 초안")["doc_seq"]
        ex.states[9] = "만료"
        ex.drafts[9]["expires_at"] = T(2027, 1, 10, 9, 0)
        assert daily.step_expired_drafts(s, date(2027, 1, 16)) == 0  # 6일째
        assert s.get(ApDoc, a) is not None
        assert daily.step_expired_drafts(s, date(2027, 1, 17)) == 1  # 7일째
        assert s.get(ApDoc, a) is None and s.get(ApDoc, b) is not None and s.get(ApDoc, c) is not None
        ex.states[10] = "취소"  # 취소도 같다(작성 건의 만료 시각 기준)
        ex.drafts[10]["expires_at"] = T(2027, 1, 12, 9, 0)
        assert daily.step_expired_drafts(s, date(2027, 1, 18)) == 0 and daily.step_expired_drafts(s, date(2027, 1, 19)) == 1
        assert s.get(ApDoc, b) is None and s.get(ApDoc, c) is not None


def test_711_step5_without_04_does_nothing(db):  # 04 훅이 없으면 5단계는 아무것도 하지 않는다(보고)
    with clock.freeze(D_DAY), db() as s:
        assert daily.step_expired_drafts(s, date(2027, 1, 18)) == 0


def test_711_step6_retain_overdue_count(db, demo):  # 7.11 6단계: `retain_until` < 오늘인 문서 수 = `ap_retain_overdue_count`
    with clock.freeze(D_DAY), db() as s:
        assert run_daily(s, date(2027, 1, 18), at=D_DAY)["overdue"] == 0
        doc_of(s, demo["A"]).retain_until = date(2027, 1, 17)
        doc_of(s, demo["B1"]).retain_until = date(2027, 1, 18)  # 오늘은 아직
        s.flush()
        assert run_daily(s, date(2027, 1, 18), at=D_DAY)["overdue"] == 1 == ap_retain_overdue_count(session=s)["docs"]


def test_711_job_registered_runs_on_weekday_and_skips_weekend(db, demo):  # 7.11·4.7: `AP.DAILY` 07:30, 주말 건너뜀, 단계마다 건수를 실행 기록에 남긴다(7.13: D 07:30 처리 0·경고 0)
    clock.set_frozen(T(2027, 1, 16, 7, 30))  # 토요일
    run_seq = run_task_now("AP.DAILY")
    with db() as s:
        r = s.get(SyJobRun, run_seq)
        assert "주말" in r.gw_detail and r.processed_count == 0
    clock.set_frozen(T(2027, 1, 20, 7, 30))
    run_seq = run_task_now("AP.DAILY")
    with db() as s:
        r = s.get(SyJobRun, run_seq)
        assert r.processed_count == 2 and "오래된 보류 알림 2건" in r.gw_detail and "ERP 회신 없음 0건" in r.gw_detail
        assert "6 보존 기한 지난 문서 0건" in r.gw_detail
