"""06-10 데이터북 목차 출력의 내용 만들기(MES 06 5.10절). PDF 그리기는 `render.render_toc`, 주소는 `print_api`.

- **발행된 Rev**(`rev` 지정 또는 상태 `발행`): 발행 때 고정한 수록 목록(`db_issue_file`)과 그 Rev의 근거 점검(`db_issue.check_seq`)으로 만든다. 그 뒤 원본이 바뀌어도 같은 출력이 나온다(규칙 ①).
  목차 줄(요구·수록 상태·수록 수·해당없음 사유)은 발행 때 `db_issue.toc_snapshot`에 굳혀 둔 값으로 그린다(스냅샷이 없는 옛 발행만 지금 값, 12절).
- **조립중·개정중**(`rev`가 없고 아직 발행 전, 또는 개정 중의 지금 모습): 지금의 `사용` 수록 항목으로 만들고 "초안" 워터마크를 덮는다(규칙 ②).
- 등급은 출력에 든 것 중 가장 높은 등급이다(7.16절): 데이터북 등급과 수록 파일 등급.
- 제출 기록의 받는 사람 이름은 출력에 쓰지 않는다(8.3절). 이 파일은 제출 기록을 읽지 않는다.
"""

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import NotFound

from ..md.screens._doc_common import user_labels
from ..sy import services as _sy
from ..sy.attach_services import attach_list
from .common import get_book, secs_of, state, used_items
from .models import DbBook, DbBookItem, DbCheckItem, DbCheckRun, DbIssue, DbIssueFile


def issue_of(s: Session, b: DbBook, rev: int | None) -> DbIssue | None:
    q = select(DbIssue).where(DbIssue.book_seq == b.book_seq)
    if rev is not None:
        return s.scalars(q.where(DbIssue.rev_no == rev)).first()
    return s.scalars(q.order_by(DbIssue.rev_no.desc())).first()


def check_view(s: Session, check_seq: int | None) -> dict | None:
    run = s.get(DbCheckRun, check_seq) if check_seq else None
    if run is None:
        return None
    items = []
    for i in s.scalars(select(DbCheckItem).where(DbCheckItem.check_seq == run.check_seq).order_by(DbCheckItem.line_no)):
        items.append({"check_cd": i.check_cd, "check_name": _sy.code_name(i.check_cd, session=s), "result": i.result, "result_name": _sy.code_name(i.result, session=s),
                      "target_text": i.target_text, "target_cnt": i.target_cnt, "detail": i.detail, "src_call": i.src_call, "link_program": i.link_program})
    return {"check_seq": run.check_seq, "run_at": run.run_at, "run_kind": run.run_kind, "kind_name": _sy.code_name(run.run_kind, session=s), "run_by": run.run_by,
            "block_cnt": run.block_cnt, "warn_cnt": run.warn_cnt, "pass_cnt": run.pass_cnt, "result": run.result, "result_name": _sy.code_name(run.result, session=s),
            "target_rev": run.target_rev, "items": items}


def _snapshot(iss: DbIssue | None) -> list[dict] | None:
    """발행 때 굳힌 목차 줄. 스냅샷이 없는 옛 발행(이 칸이 생기기 전)은 None → 지금 값으로 그린다."""
    if iss is None or not iss.toc_snapshot:
        return None
    return json.loads(iss.toc_snapshot)


def toc_data(s: Session, book: int | str | DbBook, rev: int | None = None, *, printer: str | None = None) -> dict:
    """목차 출력 내용. `rev`가 있으면 그 발행 Rev(없으면 404), 없으면 마지막 발행 Rev가 있고 상태가 `발행`이면 그것, 아니면 초안."""
    b = get_book(s, book)
    st = state(s, b)
    iss = issue_of(s, b, rev)
    if rev is not None and iss is None:
        raise NotFound(f"Rev.{rev}은(는) 발행한 적이 없습니다.")
    draft = rev is None and (iss is None or st != "발행")
    if draft:
        iss = None
    secs = secs_of(s, b.book_seq)
    files: list[dict] = []
    if iss is not None:
        rows = list(s.scalars(select(DbIssueFile).where(DbIssueFile.issue_seq == iss.issue_seq).order_by(DbIssueFile.line_no)))
        sys_items = {i.bitem_seq for i in s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq, DbBookItem.collect_key.like("SYS:%")))}
        for r in rows:
            if r.bitem_seq in sys_items:
                continue  # 목차 PDF 자신은 목록에 쓰지 않는다
            files.append({"sec_no": r.sec_no, "title": r.title, "src_no": r.src_no, "file_name": r.file_name, "page_count": r.page_count, "file_hash": r.file_hash,
                          "sec_grade": r.sec_grade, "grade_name": _sy.code_name(r.sec_grade, session=s), "bitem_seq": r.bitem_seq})
        grade = iss.sec_grade
        check = check_view(s, iss.check_seq)
        head_src = {"rev": iss.rev_no, "issued_at": iss.issued_at, "issued_by": iss.issued_by, "pjt_name": iss.pjt_name, "cust_name": iss.cust_name,
                    "unit_name": iss.unit_name}
    else:
        for it in used_items(s, b.book_seq):
            if it.collect_key.startswith("SYS:"):
                continue
            for f in attach_list(it.attach_group_seq, session=s):
                files.append({"sec_no": it.sec_no, "title": it.title, "src_no": it.src_no, "file_name": f["file_name"], "page_count": f.get("page_count"),
                              "file_hash": f["file_hash"], "sec_grade": f["sec_grade"], "grade_name": _sy.code_name(f["sec_grade"], session=s), "bitem_seq": it.bitem_seq})
        grade = b.sec_grade
        check = check_view(s, b.last_check_seq)
        head_src = {"rev": None, "issued_at": None, "issued_by": None, "pjt_name": b.pjt_name, "cust_name": b.cust_name, "unit_name": b.unit_name}
    for f in files:
        grade = _sy.grade_max(grade, f["sec_grade"], session=s)
    by_sec: dict[str, int] = {}
    for f in files:
        by_sec[f["sec_no"]] = by_sec.get(f["sec_no"], 0) + 1
    rows = []
    snap = _snapshot(iss)
    for x in secs if snap is None else []:
        n = by_sec.get(x.sec_no) if iss is not None else x.item_cnt
        fill = _sy.code_name(x.fill_status, session=s)
        if iss is not None and by_sec.get(x.sec_no):
            fill = "수록"
        rows.append({"sec_no": x.sec_no, "sec_name": x.sec_name, "guide_text": x.guide_text, "req_name": _sy.code_name(x.req_kind, session=s), "fill_name": fill,
                     "item_cnt": n or 0, "na_reason": x.na_reason if fill == "해당없음" else None})
    if snap is not None:  # 발행 때 굳힌 목차 줄: 그 뒤 해당없음·제외가 바뀌어도 같은 출력(규칙 ①)
        rows = snap
    names = user_labels(s, {head_src["issued_by"]}) if head_src["issued_by"] else {}
    head = {"company": _sy.env("sy.company_name", "", session=s), "book_no": b.book_no, "rev": head_src["rev"], "pjt_no": b.pjt_no, "pjt_name": head_src["pjt_name"],
            "cust_name": head_src["cust_name"], "unit_no": b.unit_no, "unit_name": head_src["unit_name"], "issued_at": head_src["issued_at"],
            "issued_by_name": names.get(head_src["issued_by"]), "grade": grade, "grade_name": _sy.code_name(grade, session=s), "printer": printer,
            "printed_at": clock.now().strftime("%Y-%m-%d %H:%M"), "plant_seq": b.plant_seq}
    return {"draft": draft, "head": head, "secs": rows, "files": files, "check": check, "grade": grade}
