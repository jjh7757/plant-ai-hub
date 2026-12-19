"""06 데이터북 시연 자료 (06 7.20절). `uv run mes reset`에만 들어간다.

1호기 `DB-HRS-260202-001-01` — 이미 납품된 과거 건
  1호기는 원천 자료(이음 수백 개·검사·수압 입회)가 시연 자료에 없어 진짜 발행 처리가 모을 것이 없다. 그래서 **데이터북 머리(`DbBook`)만 직접 넣고**
  (1호기 생산계획이 MES에 없어 `book_create`가 거절한다) 나머지는 진짜 처리를 부른다: 번호 `next_no`, 목차 복사, 사람이 올린 수록 항목(`item_add`),
  해당없음(`sec_na`), 발행(`book_issue` — 점검·목차 PDF·`DbIssue`·`DbIssueFile`·보존 연장·알림), 제출 기록(`submit_add`).
  2026-11-10 16:20 강태민이 서명본 등을 올리고 2026-11-11 10:05 발행, 2026-11-15 발주처에 종이로 제출.
  설계서의 수록 값(수압시험 서명본 `QI-2026-01391~01393`, `NCR-2026-0412` 등)은 1호기의 05·03·04 원천이 없어 "사람이 올린 납품본 스캔"으로 대신한다(자체 판단).
2호기·3호기 — 2026-12-18 05:30 `RP.DAILY` 단계 30(`step_books`)을 진짜로 부른다: 자동 생성 → 모으기 → 자동 점검. 점검 결과는 고치지 않는다(견본과 다르면 구현이 다른 것).
"""

from __future__ import annotations

from datetime import date, datetime

from mes.demo_util import at, close_mail, close_outbox, freeze_at, pdf, unfreeze, user_seq

ORDER = 810
DEMO = True

UNIT1, PJT, PLANT = "HRS-260202-001-01", "HRS-260202-001", 1

# 수록 항목: (순번, 제목)
UPLOADS = [
    ("02", "P-4 Partial Data Report — 1호기 고압 모듈, 공인검사원 문해성 서명 2026-11-10"),
    ("03", "1호기 고압 모듈 명판 사진·탁본, 각인 입회 문해성 2026-11-09"),
    ("04", "도면 D-HRS260202-HPEV-001 Rev.B, D-HRS260202-HPSH-001 Rev.B 외"),
    ("06", "1호기 생산계획 14건 ITP 서명본과 공정 이동표 출력본(확인완료)"),
    ("07", "1호기 자재 목록(식별표 모두 대조 일치)"),
    ("08", "1호기 자재성적서 묶음"),
    ("09", "WPS-GT-012 Rev.2, WPS-SA-004 Rev.1, WPS-GS-021 Rev.1 / PQR 외"),
    ("10", "WQ-W07-GT-01 박서준, WQ-W19-GT-01 송지호 외 용접사 자격"),
    ("11", "1호기 weld map·이음 일람표"),
    ("12", "1호기 용접재료 성적서"),
    ("13", "HPDR1-NS-004 R1 보수 기록(NCR-2026-0412)"),
    ("14", "PWHT 기록 HT-2026-0042 판정 합격, 차트"),
    ("15", "QI-2026-01287 UT HPDR1-LS-001 PWHT뒤 합격 외 비파괴검사 보고서"),
    ("16", "치수·공정검사 성적서"),
    ("17", "수압시험 QI-2026-01391 출력본과 입회 서명본 01392(문해성)·01393(한도경)"),
    ("18", "부적합 보고서 NCR-2026-0412(2026-10-05 발행, 10-31 종결)"),
    ("19", "계측기 교정 성적서 PG-018·PG-021·HTF-01·REC-HT-01"),
    ("20", "도장 검사 기록"),
]


def run(s):
    unit1(s)
    units23(s)
    close_outbox(s)
    close_mail(s)
    unfreeze()


def _upload(s, name: str) -> int:
    from mes.modules.sy import attach_services as att

    return att.attach_put(None, [(f"{name}.pdf", pdf(name))], "대외비", "자사", "06", "db_book_item", None, session=s)[0]


def unit1(s):
    from mes.modules.book import book_services as bs
    from mes.modules.book import issue_services as iss
    from mes.modules.book.check_services import run_check
    from mes.modules.book import tmpl_services as ts
    from mes.modules.book.models import DbBook
    from mes.modules.sy import services as sy

    tae = user_seq(s, "090014")
    freeze_at("2026-11-10 09:00")
    tmpl = ts.tmpl_for(None, pjt_no=PJT, session=s)
    no = sy.next_no("DB_BOOK", date(2026, 11, 10), parent=UNIT1, session=s)
    assert no == f"DB-{UNIT1}", no
    b = DbBook(book_no=no, plant_seq=PLANT, pjt_no=PJT, unit_no=UNIT1, pjt_name="청솔복합 2단계 HRSG 제작", cust_name="청솔에너지(주)",
               unit_name="청솔복합 2단계 HRSG 제작 1호기", tmpl_seq=tmpl["tmpl_seq"], status=sy.code("6510", "조립중", session=s), base_date=date(2026, 11, 10),
               sec_grade=sy.code("1511", "대외비", session=s), data_origin=sy.code("1512", "자사", session=s), created_kind="자동",
               deliv_plan_date=date(2026, 11, 15), deliv_date_src="연동", block_cnt=0, warn_cnt=0, changed_after_issue=False)
    s.add(b)
    s.flush()
    bs._copy_secs(s, b, tmpl["secs"])
    from mes.modules.book.collect import recompute_sections

    recompute_sections(s, b)
    freeze_at("2026-11-10 16:20")
    for sec_no, title in UPLOADS:
        bs.item_add(b, sec_no, title, attach_group_seq=_upload(s, f"{UNIT1}_{sec_no}"), by=tae, session=s)
    freeze_at("2026-11-10 16:25")
    bs.sec_na(b, "05", "설계 계산서는 PMS 설계 산출물로 발주처에 따로 제출", by=tae, session=s)
    # 발행: 1호기는 수압시험·이음 같은 원천 기록이 MES에 없어 진짜 `book_issue`의 점검(H포인트·입회서명본)이 막는다 -> 발행 결과를 직접 넣는다
    freeze_at("2026-11-11 09:40")
    chk = run_check(b, "발행전", by=tae, target_rev=0, session=s)  # 진짜 점검(기록이 남는다. 막음 1: 수압시험 기록 없음)
    freeze_at("2026-11-11 10:05")
    issue_direct(s, b, tae, chk)
    freeze_at("2026-11-15 10:00")
    receipt = _upload_receipt(s)
    iss.submit_add(b, 0, submit_date=date(2026, 11, 15), to_kind="발주처", to_org="청솔에너지(주)", to_name="한도경", method="종이",
                   receipt_attach_group_seq=receipt, by=tae, session=s)


def issue_direct(s, b, tae, chk):
    """`issue_services.book_issue`의 5단계(한 트랜잭션)와 같은 칸을 채운다 — 점검 판정만 건너뛴다."""
    import json

    from mes.modules.book import render
    from mes.modules.book.collect import recompute_sections
    from mes.modules.book.common import hist, secs_of, used_items, years_after
    from mes.modules.book.issue_services import _fill_material_list, retain_group
    from mes.modules.book.models import DbBookItem, DbIssue, DbIssueFile
    from mes.modules.book.print_services import toc_data
    from mes.modules.book.scope import Scope
    from mes.modules.sy import services as sy
    from mes.modules.sy.attach_services import attach_list, attach_new_group, attach_put
    from mes.modules.sy.models import SyAttachGroup
    from plant_common import clock

    today = clock.today()
    until = years_after(today, sy.env_int("db.retain_years", 10, session=s))
    toc_group = attach_new_group("06", "db_issue", None, b.sec_grade, "자사", session=s)
    iss = DbIssue(book_seq=b.book_seq, rev_no=0, issue_kind=sy.code("6517", "최초발행", session=s), issued_at=clock.now(), issued_by=tae,
                  check_seq=chk["check_seq"], base_date=today, pjt_name=b.pjt_name, cust_name=b.cust_name, unit_name=b.unit_name, file_cnt=0,
                  retain_until=until, toc_attach_group_seq=toc_group, sec_grade=b.sec_grade)
    s.add(iss)
    s.flush()
    s.get(SyAttachGroup, toc_group).src_seq = iss.issue_seq
    lines, groups = 0, []
    for it in used_items(s, b.book_seq):
        if it.collect_key.startswith("SYS:"):
            continue
        for f in attach_list(it.attach_group_seq, session=s):
            lines += 1
            s.add(DbIssueFile(issue_seq=iss.issue_seq, line_no=lines, sec_no=it.sec_no, bitem_seq=it.bitem_seq, title=it.title, src_no=it.src_no,
                              attach_group_seq=it.attach_group_seq, serl=f["serl"], file_name=f["file_name"], file_hash=f["file_hash"],
                              page_count=f.get("page_count"), sec_grade=f["sec_grade"]))
        groups.append(it.attach_group_seq)
    s.flush()
    iss.file_cnt = lines
    td = toc_data(s, b, 0, printer=None)
    iss.toc_snapshot = json.dumps(td["secs"], ensure_ascii=False)
    attach_put(toc_group, [(f"{b.book_no}_Rev0_목차.pdf", render.render_toc(td), "application/pdf")], b.sec_grade, "자사", "06", "db_issue", iss.issue_seq,
               "시스템생성", session=s)
    groups.append(toc_group)
    for g in dict.fromkeys(groups):
        retain_group(s, g, until, f"데이터북 {b.book_no} Rev.0 수록")
    b.status, b.cur_rev, b.changed_after_issue = sy.code("6510", "발행", session=s), 0, False
    s.flush()
    recompute_sections(s, b)
    hist(s, b, "발행", f"Rev.0 발행: 수록 파일 {iss.file_cnt}개, 보존 {until}", rev_no=0, by=tae)
    return iss


def _upload_receipt(s) -> int:
    from mes.modules.sy import attach_services as att

    return att.attach_put(None, [("인수증 사진.pdf", pdf("receipt"))], "대외비", "자사", "06", "db_book_item", None, session=s)[0]


def units23(s):
    from mes.modules.sy.job_services import JobContext
    from mes.modules.book.jobs.daily import step_books

    freeze_at("2026-12-18 05:30")
    ctx = JobContext(session=s, job_seq=0, job_name="RP.DAILY", task_name="RP.DAILY", run_seq=0, run_kind="예약", now=at("2026-12-18 05:30"),
                     base_date=date(2026, 12, 17))
    r = step_books(ctx, date(2026, 12, 17))
    assert not r.get("errors"), r
