"""06 7.13절 발행 뒤 원본 변경 감지. `RP.DAILY` 4단계(`jobs/daily.py`)가 `db.issued_watch`가 켜져 있으면 발행된 데이터북마다 부른다.

| 감지 | 조건 | 변경 내용 글 |
|---|---|---|
| 부적합 재개·새 부적합 | 05 `open_ncr({unit_no})` > 0 | 미결 부적합 {번호} (구현 전이면 감지하지 못한다 — 점검과 달리 막는 일이 아니라 표시라서 건너뛰고 경고로 센다) |
| 검사 정정·취소 | 발행 수록 파일의 검사 기록 중 `updated_at` > 발행일시이고 `확정`이 아니거나 정정 차수가 있는 것 | 검사 {번호} 정정 |
| 수록 파일 변경 | `db_issue_file`의 파일이 삭제 표시가 되었거나 해시가 다른 것 | 파일 변경 {파일명} |
| 도면 새 개정 | 01 `doc_list('도면', 품목, 오늘)`의 묶음이 발행 때 수록한 것과 다름 | 도면 {번호} Rev.{x} 시행 |
| 추적조사 | 06-04 조사 행의 호기가 이 호기이고 발행 뒤에 만든, 종결이 아닌 조사 | 추적조사 {조사번호} |

감지는 표시(`changed_after_issue`, `change_note`)와 알림(`DB-ISSUED-CHANGED`)만 한다. 발행본을 고칠지는 품질책임자가 정한다(개정 시작).
표시는 [개정 발행]이 끈다. 새로 켜지거나 새 사유가 더해진 날만 이력 `원본변경감지`를 남긴다(알림 추출이 그 이력으로 "그날 새로 켠 데이터북"을 찾는다).
사유를 더하고 이력을 남기는 처리는 `flag_changed` 하나이고, 다른 문서는 `services.book_flag_changed`로 부른다(추적조사가 켠 표시도 같은 알림을 받는다).
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock

from ..md.doc_services import doc_list
from ..qi.models import QiInsp
from ..sy import services as _sy
from ..sy.models import SyAttachFile
from ..tr.models import TrCase, TrCaseItem
from .common import hist, state
from .models import DbBook, DbBookItem, DbIssue, DbIssueFile
from .scope import Scope

MAX_NOTE = 500


def detect(s: Session, b: DbBook) -> tuple[list[str], list[str]]:
    """`(변경 내용 글들, 확인하지 못한 것)`. 발행된 Rev(`cur_rev`)가 있어야 한다."""
    iss = s.scalars(select(DbIssue).where(DbIssue.book_seq == b.book_seq, DbIssue.rev_no == b.cur_rev)).first() if b.cur_rev is not None else None
    if iss is None:
        return [], []
    notes: list[str] = []
    unknown: list[str] = []
    sc = Scope(s, b)
    rows, why = sc.open_ncrs()
    if rows is None:
        unknown.append(why or "open_ncr")
    elif rows:
        notes.append("미결 부적합 " + ", ".join(r["ncr_no"] for r in rows[:5]) + (f" 외 {len(rows) - 5}건" if len(rows) > 5 else ""))
    lines = list(s.scalars(select(DbIssueFile).where(DbIssueFile.issue_seq == iss.issue_seq).order_by(DbIssueFile.line_no)))
    insp_nos = {r.src_no for r in lines if r.src_no}
    confirmed = _sy.code("5509", "확정", session=s)
    if insp_nos:
        for i in s.scalars(select(QiInsp).where(QiInsp.insp_no.in_(insp_nos), QiInsp.updated_at > iss.issued_at).order_by(QiInsp.insp_no)):
            if i.status != confirmed or (i.correct_cnt or 0) > 0:
                notes.append(f"검사 {i.insp_no} 정정")
    for r in lines:
        cur = s.get(SyAttachFile, (r.attach_group_seq, r.serl))
        if cur is None or cur.is_deleted or cur.file_hash != r.file_hash:
            notes.append(f"파일 변경 {r.file_name}")
    issued_dwg = {}
    for r in lines:
        it = s.get(DbBookItem, r.bitem_seq)
        if it is not None and it.collect_key.startswith("01도면:"):
            issued_dwg[r.src_no] = r.attach_group_seq
    if issued_dwg:
        for item_seq in sc.item_seqs():
            for d in doc_list("도면", item_seq, at=clock.today(), session=s):
                if d["doc_no"] in issued_dwg and d.get("attach_group_seq") != issued_dwg[d["doc_no"]]:
                    notes.append(f"도면 {d['doc_no']} Rev.{d['rev_no']} 시행")
    open_cases = s.execute(select(TrCase.case_no).join(TrCaseItem, TrCaseItem.case_seq == TrCase.case_seq)
                           .where(TrCaseItem.unit_no == b.unit_no, TrCase.status != _sy.code("6508", "종결", session=s), TrCase.created_at > iss.issued_at)
                           .distinct().order_by(TrCase.case_no)).all()
    for (no,) in open_cases:
        notes.append(f"추적조사 {no}")
    return list(dict.fromkeys(notes)), unknown


def flag_changed(s: Session, b: DbBook, notes: list[str], *, source: str) -> bool:
    """발행된 데이터북에 "발행 뒤 변경"을 표시하고 이력 `원본변경감지`를 남긴다. 같은 사유는 한 번만(이미 켜져 있고 그 글이 `change_note`에 있으면 새로 치지 않는다).

    감시(`watch_book`)와 `book_flag_changed`(추적조사 등 다른 문서)가 같은 규칙을 쓴다. 이력이 알림 `DB-ISSUED-CHANGED`의 추출 대상이다(`jobs/alerts.py`).
    `source`는 이력 글에 붙는 출처(감시·추적조사 …). 새로 켜지거나 새 사유가 더해졌으면 참.
    """
    cur = b.change_note or ""
    fresh = [n for n in dict.fromkeys(notes) if n and n not in cur]
    if b.changed_after_issue and not fresh:
        return False
    if fresh:
        b.change_note = ((cur + "; " if cur else "") + "; ".join(fresh))[:MAX_NOTE]
    b.changed_after_issue = True
    s.flush()
    hist(s, b, "원본변경감지", f"[{source}] " + "; ".join(fresh or notes), rev_no=b.cur_rev)
    return True


def watch_book(s: Session, b: DbBook) -> dict:
    """한 데이터북을 감시한다. `{new: 새로 켜지거나 새 사유가 더해졌는가, notes, unknown}`. 상태가 `발행`이 아니면 건드리지 않는다.
    다른 문서(추적조사)가 적어 둔 사유는 지우지 않는다(`flag_changed`가 더하기만 한다)."""
    if state(s, b) != "발행":
        return {"new": False, "notes": [], "unknown": []}
    notes, unknown = detect(s, b)
    if not notes:
        return {"new": False, "notes": [], "unknown": unknown}
    return {"new": flag_changed(s, b, notes, source="감시"), "notes": notes, "unknown": unknown}
