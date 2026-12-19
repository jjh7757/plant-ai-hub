"""시연 자료(2호기, 02~05 seed까지)의 데이터북(시연 seed `book/seed/s810_demo_book.py`가 만든 것)에 자동 모으기를 다시 돌리면 무엇이 차고 무엇이 미비인지(06 7.9·7.11·7.20절).

시연 DB는 읽기 전용으로 쓴다(세션 하나로 만든 DB를 시험이 함께 쓴다) — 데이터북은 시험 끝에 **되돌린다**(`rollback`). 이 시험은 seed 1단계의 모습을 고정한다:
검사·부적합(seed 2단계)이 들어오면 막음 항목의 대상이 달라지므로 그 항목은 "막음이다"까지만 본다. 확인할 수 없는 항목은 통과가 아니라 막음이다.

시연 2호기 점검의 기대(7.20절, 검사 전): 이동표확인·작업지시완료·이음판정·H포인트·필수목차·해당시목차는 막음이고(검사가 끝나지 않았다), 발행은 막힌다.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name

from mes.modules.book import book_services as bs
from mes.modules.book import issue_services as iss
from mes.modules.book.check_services import run_check
from mes.modules.book.collect import collect_book
from mes.modules.book.common import secs_of, used_items
from mes.modules.book.jobs.daily import step_books, step_watch
from mes.modules.book.models import DbBook, DbBookItem
from mes.modules.book.services import book_of_unit
from mes.modules.sy.attach_services import attach_list
from mes.modules.sy.job_services import JobContext
from mes.modules.wo.models import WoPlan

UNIT2, UNIT3, PLANT = "HRS-260202-001-02", "HRS-260202-001-03", 1


def _results(c):
    return {i["check_name"]: i for i in c["items"]}


def test_create_2ho_book(demo):  # 7.8 호기 하나에 데이터북 하나, 템플릿 DBT-HRSG-UNIT Rev.1(프로젝트번호 HRS-), 머리는 02 생산계획의 값
    with demo() as s:
        b = bs.live_book(s, PLANT, UNIT2)  # 시연 seed(810)가 05:30 RP.DAILY로 이미 만들었다
        p = s.scalars(select(WoPlan).where(WoPlan.unit_no == UNIT2).order_by(WoPlan.plan_seq.desc())).first()
        assert b.book_no == f"DB-{UNIT2}" and b.pjt_no == "HRS-260202-001" and b.pjt_name == "청솔복합 2단계 HRSG 제작" and b.created_kind == "자동"
        assert b.deliv_plan_date == p.unit_due_date and code_name(b.sec_grade, session=s) == "대외비" and code_name(b.status, session=s) == "조립중"
        assert len(secs_of(s, b.book_seq)) == 22 and book_of_unit(UNIT2, PLANT, session=s)["status_name"] == "조립중"
        s.rollback()


def test_collect_2ho_fills_and_gaps(demo):  # 7.9 자동 모으기: 도면·ITP·자재 목록·WPS/PQR·WPQ·weld map·공정검사가 차고, 성적서·서명본 같은 없는 것은 비어 있다
    with demo() as s:
        b = bs.live_book(s, PLANT, UNIT2)  # 시연 seed(810)가 05:30 RP.DAILY로 이미 만들었다
        r = collect_book(b, session=s)
        its = {i.collect_key: i for i in s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq))}
        by_sec: dict[str, list[str]] = {}
        for k, i in its.items():
            by_sec.setdefault(i.sec_no, []).append(k)
        assert len(by_sec["04"]) == 3 and all(k.startswith("01도면:D-HRS260202-") for k in by_sec["04"])  # 호기 생산계획 3건의 품목 도면
        assert {k.split(":")[0] for k in by_sec["06"]} == {"05ITP"} and len(by_sec["06"]) == 3  # ITP 서명본(이동표는 확인 전이라 출력본이 없다)
        assert by_sec["07"] == [f"03자재목록:{UNIT2}"] and its[f"03자재목록:{UNIT2}"].file_cnt == 0  # 조립 중에는 빈 묶음(발행 때 PDF)
        assert {k for k in by_sec["09"]} >= {"04WPS:WPS-GT-012R2", "04WPS:WPS-GS-021R1", "04PQR:PQR-GT-012A", "04PQR:PQR-GT-012B", "04PQR:PQR-GS-021"}
        assert by_sec["10"] == ["04WPQ:WQ-W07-GT-01"]  # 박서준 W-07
        assert {k.split(":")[0] for k in by_sec["11"]} == {"04weldmap"} and len(by_sec["11"]) >= 3
        for k in by_sec["11"]:
            f = attach_list(its[k].attach_group_seq, session=s)
            assert len(f) == 1 and f[0]["file_name"].endswith(".pdf")  # 이 문서가 만든 일람표 PDF
        assert all(i.attach_group_seq and i.sec_grade for i in its.values())
        fill = {x.sec_no: code_name(x.fill_status, session=s) for x in secs_of(s, b.book_seq)}
        assert fill["01"] == "수록" and fill["04"] == fill["06"] == fill["07"] == fill["09"] == fill["10"] == fill["11"] == "수록"
        assert fill["02"] == "누락" and fill["03"] == "누락" and fill["17"] == "누락"  # 사람이 올리는 것(수압 미도래)
        assert fill["15"] == "수록" and fill["16"] == "수록"  # 05 검사 기록(QI-2026-00087·00118, QI-2026-01568·QI-2026-00131)
        assert fill["05"] == "판단대기"
        assert fill["13"] == fill["18"] == "수록"  # 05 부적합 NCR-2026-0031과 04 보수 R1(HPEV-CW-017)
        assert fill["14"] == fill["20"] == "해당없음"  # PWHT·도장 공정 없음(자동 판정)
        assert fill["21"] == fill["22"] == "해당없음"  # 선택 항목 비어 있음
        # 03 성적서 묶음이 seed에 없다: 항목을 만들지 못하고 못 만든 자료로 오른다(조용히 통과시키지 않는다)
        assert {g["kind"] for g in r["gaps"]} == set()  # 03 출고 통지의 성적서 파일(ERP 사본)이 seed에 있어 모두 모인다
        s.rollback()


def test_check_2ho_blocks_and_issue_refused(demo):  # 7.11 점검: 막는 항목이 있고 발행은 막힌다(점검 기록은 남는다)
    with demo() as s:
        b = bs.live_book(s, PLANT, UNIT2)  # 시연 seed(810)가 05:30 RP.DAILY로 이미 만들었다
        collect_book(b, session=s)
        c = run_check(b, "자동", session=s)
        r = _results(c)
        assert [i["check_name"] for i in c["items"]][:3] == ["미결부적합", "이동표확인", "작업지시완료"] and len(c["items"]) == 18
        assert r["이동표확인"]["result_name"] == "막음" and r["이동표확인"]["target_cnt"] == 3  # 생산계획 3건 모두 진행
        assert r["작업지시완료"]["result_name"] == "막음" and r["이음판정"]["result_name"] == "막음" and "합격이 아닌 이음 41건" in r["이음판정"]["detail"]
        assert r["H포인트·입회서명본"]["result_name"] == "막음" and "수압시험 기록 없음" in r["H포인트·입회서명본"]["target_text"]
        assert r["필수목차"]["result_name"] == "막음" and r["해당시목차"]["result_name"] == "막음" and "05 " in r["해당시목차"]["target_text"]
        assert r["용해번호대조"]["result_name"] == "통과" and "식별표 2개 일치" in r["용해번호대조"]["detail"]  # MI202611180002·MI202611180003
        assert r["용접사WPQ"]["result_name"] == "통과"
        n = r["미결부적합"]  # 05 open_ncr: 이 단계에는 부적합이 없다. 05가 아직 구현 전이면 확인 불가 = 막음(통과시키지 않는다)
        assert n["result_name"] == "막음" and n["target_cnt"] == 1  # 미결 부적합 NCR-2026-0031(06 7.20절)
        assert r["교정유효"]["result_name"] == "통과" and r["PWHT기록"]["result_name"] == "해당없음"  # XR-HG-02 등 유효 교정, PWHT 요구 이음 없음
        assert c["result_name"] == "막음" and c["block_cnt"] >= 7 and c["warn_cnt"] == 0 and c["pass_cnt"] >= 2
        out = iss.book_issue(b, None, session=s)
        assert out["blocked"] and not out["issued"] and code_name(b.status, session=s) == "조립중" and b.cur_rev is None
        assert b.block_cnt == out["check"]["block_cnt"] and b.last_check_seq == out["check"]["check_seq"]
        s.rollback()


def test_daily_step_creates_books_for_demo_units(demo):  # 7.8·7.18 RP.DAILY 단계 30: 생산계획이 있는 호기(2호기·3호기)마다 데이터북을 만들고 모아 점검한다. ERP가 보낸 다른 프로젝트 호기(BLR)의 생산계획도 같다
    with demo() as s:
        ctx = JobContext(session=s, job_seq=0, job_name="RP.DAILY", task_name="RP.DAILY", run_seq=0, run_kind="수동", now=datetime(2026, 12, 18, 5, 30),
                         base_date=date(2026, 12, 18))
        with clock.freeze(datetime(2026, 12, 18, 5, 30)):
            r = step_books(ctx, date(2026, 12, 17))
        assert r["detail"] == "생성=1 수집=3 점검=3"  # 두 호기의 데이터북은 시연 seed가 이미 같은 단계로 만들었다. 새로 만든 한 권은 ERP 생산계획이 뒤늦게 들어온 BLR-260701-002-01(ERP 실제 송신 견본)
        books = {b.unit_no: b for b in s.scalars(select(DbBook))}
        assert set(books) == {"HRS-260202-001-01", UNIT2, UNIT3, "BLR-260701-002-01"} and all(b.created_kind == "자동" and b.last_check_seq for b in books.values())
        assert code_name(books[UNIT3].sec_grade, session=s) == "대외비" and books[UNIT3].block_cnt >= 5
        again = step_books(ctx, date(2026, 12, 17))  # 둘째 번: 만들지 않고 다시 모아 점검만
        assert again["detail"] == "생성=0 수집=3 점검=3"
        assert step_watch(ctx, date(2026, 12, 17))["detail"] == "감지=0"  # 발행된 데이터북이 없다
        assert len(used_items(s, books[UNIT2].book_seq)) >= 14
        s.rollback()


def test_unit1_issued_and_submitted(demo):  # 06 7.20: 1호기 `DB-HRS-260202-001-01` — 2026-11-11 10:05 강태민 발행 Rev.0, 2026-11-15 발주처 제출(종이)
    from mes.modules.book.models import DbIssue, DbSubmit

    with demo() as s:
        b = s.scalars(select(DbBook).where(DbBook.book_no == "DB-HRS-260202-001-01")).one()
        assert code_name(b.status, session=s) == "발행" and b.cur_rev == 0 and code_name(b.sec_grade, session=s) == "대외비"
        i = s.scalars(select(DbIssue).where(DbIssue.book_seq == b.book_seq)).one()
        assert i.rev_no == 0 and str(i.issued_at) == "2026-11-11 10:05:00" and i.file_cnt > 10 and i.toc_attach_group_seq and i.toc_snapshot
        sub = s.scalars(select(DbSubmit).where(DbSubmit.book_seq == b.book_seq)).one()
        assert str(sub.submit_date) == "2026-11-15" and sub.to_org == "청솔에너지(주)" and code_name(sub.method, session=s) == "종이" and sub.receipt_attach_group_seq
        assert book_of_unit("HRS-260202-001-01", PLANT, session=s)["status_name"] == "발행"
        # 06-09 현황: 1호기(이미 납품)는 ERP가 보낸 생산계획 하나(완료)만 MES에 있고 발행본이 한 줄로 보여야 한다
        from mes.modules.book.status_services import status_rows

        rows = {r["unit_no"]: r for r in status_rows(s, [PLANT])}
        r1 = rows["HRS-260202-001-01"]
        assert (r1["book_no"], r1["status_name"], r1["cur_rev"], r1["plan_text"]) == ("DB-HRS-260202-001-01", "발행", 0, "1/1")
        assert r1["last_submit_text"].startswith("2026-11-15") and {UNIT2} <= set(rows)
        # 보존 연장: 수록 묶음의 보존 기한이 발행일 + 10년
        assert str(attach_list_group(s, i.toc_attach_group_seq).retain_until) == "2036-11-11"


def attach_list_group(s, group_seq):
    from mes.modules.sy.models import SyAttachGroup

    return s.get(SyAttachGroup, group_seq)


def test_unit2_auto_check_matches_sample(demo):  # 06 7.20: 2호기 D 05:30 자동 점검 — 막음 7, 경고 0, 첫 막음은 미결부적합 NCR-2026-0031
    from mes.modules.book.models import DbCheckItem, DbCheckRun

    with demo() as s:
        b = s.scalars(select(DbBook).where(DbBook.book_no == f"DB-{UNIT2}")).one()
        run = s.scalars(select(DbCheckRun).where(DbCheckRun.book_seq == b.book_seq).order_by(DbCheckRun.check_seq)).first()  # seed가 남긴 첫 점검
        assert str(run.run_at) == "2026-12-18 05:30:00" and run.block_cnt == 7 and run.warn_cnt == 0
        items = {code_name(i.check_cd, session=s): (code_name(i.result, session=s), i.target_text or "") for i in s.scalars(select(DbCheckItem).where(DbCheckItem.check_seq == run.check_seq))}
        assert items["미결부적합"] == ("막음", "NCR-2026-0031")
        blocked = {k for k, v in items.items() if v[0] == "막음"}
        assert blocked == {"미결부적합", "이동표확인", "작업지시완료", "이음판정", "H포인트·입회서명본", "필수목차", "해당시목차"}
        assert "202612120001(배분)" in items["작업지시완료"][1] and "HPEV-CW-017(불합격)" in items["이음판정"][1]
        assert items["PWHT기록"][0] == "해당없음" and items["용해번호대조"][0] == "통과" and items["교정유효"][0] == "통과"
        assert book_of_unit(UNIT2, PLANT, session=s)["status_name"] == "조립중"
