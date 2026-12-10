"""06 7.12~7.14절 발행·잠금·보존, 개정 시작·취소·발행, 제출 기록과 반출.

| 처리 | 하는 일 | 기능(8.2절) |
|---|---|---|
| `book_issue` | 7.12절 순서: 자동 모으기 → 점검(발행전) → 막음이 있으면 거절 → 경고 확인 → 한 트랜잭션(발행 이력·수록 파일 고정·목차 PDF·보존 연장·상태) → 알림 | `DB.ISSUE` |
| `revise_start`·`revise_cancel` | `발행` → `개정중`(사유★) / `개정중` → `발행`(개정 중에 바꾼 수록은 남는다) | `DB.ISSUE` |
| `submit_add` | 제출 기록(발행된 Rev만) | `DB.SUBMIT` |
| `book_export` | 제출용 반출: 파일마다 01 `attach_export`(워터마크 사본). 통제기술은 "반출 제한" | `DB.SUBMIT` |

**발행은 막음·경고 확인을 결과로 돌려준다**(예외로 내면 방금 돈 점검 기록이 롤백된다): `{issued, blocked, need_ack, warnings, check, rev, issue_seq}`.
발행은 늘 새로 점검한다(7.12절 4의 "다시 한다"를 항상 한다). **경고 확인은 사용자가 본 경고에 묶는다**(2026-12-10): `ack_warnings`는 "직전에 보여 준 점검 실행(`ack_check_seq`,
없으면 이 데이터북의 가장 최근 `발행전` 점검, `db.check_valid_min`분 안)의 경고를 모두 확인했다"는 뜻이다. 새로 돈 점검에 그때 보이지 않던 경고가 있으면
(`ack_stale=True`) 확인은 무효이고 새 경고를 돌려준다. 확인 체크를 처음부터 해 둬도 첫 호출은 경고를 보여 주기만 한다.
"""

from __future__ import annotations

import json
import logging
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db import current_session
from plant_common.errors import Conflict, Forbidden, Invalid

from ..md.screens._doc_common import user_labels
from ..sy import services as _sy
from ..sy.attach_services import attach_export, attach_list, attach_new_group, attach_put, attach_retain
from ..sy.models import SyAttachFile, SyAttachGroup
from ..sy.services import Who
from . import render
from .check_services import run_check
from .collect import collect_book, recompute_sections
from .common import (ISSUE_FUNC, SUBMIT_FUNC, can_write_plant, get_book, heat_verdict, hist, need_func, need_open, secs_of, state, uid, used_items, user_seq_of,
                     years_after)
from .models import DbBook, DbBookItem, DbBookSec, DbCheckItem, DbCheckRun, DbIssue, DbIssueFile, DbSubmit
from .print_services import toc_data
from .scope import Scope

log = logging.getLogger("mes.book")

__all__ = ["book_issue", "revise_start", "revise_cancel", "submit_add", "book_export", "retain_group"]


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def retain_group(s: Session, group_seq: int, until: date, reason: str) -> bool:
    """수록한 묶음의 보존 기한을 `until`까지 늘린다(이미 더 길면 그대로 — 01 `attach_retain`은 줄이는 것을 거절한다). 늘렸으면 참."""
    g = s.get(SyAttachGroup, group_seq)
    if g is None:
        return False
    if g.retain_until is not None and g.retain_until > until:
        return False  # 더 길게 잡혀 있다: 그대로(사유도 덮지 않는다). 같으면 사유만 남긴다
    attach_retain(group_seq, until, reason, session=s)
    return True


# ================================================================ 발행 (7.12절)


def _material_pdf(s: Session, b: DbBook, sc: Scope) -> bytes:
    """순번 07 자재 목록 PDF(7.9절 `03자재목록`): 부품(품목) ↔ 피스 ↔ 식별표 ↔ 용해번호 ↔ 성적서번호 ↔ 대조 결과."""
    rows = []
    for r in sc.material_inputs:
        tn = r.get("tag_no_resolved")
        t = sc.tag(tn) if tn else None
        res = heat_verdict(t)
        rows.append([r.get("item_no"), r.get("piece_no") or "", tn or "", r.get("heat_no"), r.get("mill_cert_no"), r.get("lot_no"), res])
    return render.render_simple(f"자재 목록 {b.book_no}", f"데이터북 {b.book_no} · 등급 {_sy.code_name(b.sec_grade, session=s)}", [f"호기 {b.unit_no} {b.unit_name}"],
                                ["품번", "피스", "식별표", "용해번호", "성적서번호", "LotNo", "대조 결과"], rows, [80, 90, 80, 60, 80, 70, 50])


def _fill_material_list(s: Session, b: DbBook, sc: Scope) -> None:
    it = s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq, DbBookItem.collect_key == f"03자재목록:{b.unit_no}")).first()
    if it is None or it.item_status != _sy.code("6521", "사용", session=s):
        return
    g, _ = attach_put(None, [(f"자재목록_{b.unit_no}.pdf", _material_pdf(s, b, sc), "application/pdf")], b.sec_grade, "자사", "06", "db_book_item", None, "시스템생성", session=s)
    it.attach_group_seq, it.file_cnt, it.sec_grade = g, 1, b.sec_grade
    s.flush()


def _notify(s: Session, b: DbBook, rule: str, params: dict, recipients: list[tuple[str, int]], dedup: str) -> None:
    from ..nt.services import nt_put

    if not recipients:
        return
    try:
        nt_put(rule, list(dict.fromkeys(recipients)), {"plant_seq": b.plant_seq, "ref_table": "db_book", "ref_seq": b.book_seq, "sec_grade": b.sec_grade},
               {k: ("" if v is None else v) for k, v in params.items()}, dedup[:100], None, f"BOOK:{b.book_no}"[:100], session=s)
    except LookupError:
        log.warning("알림 규칙 %s이 없습니다(06 알림 seed 확인)", rule)


def _warn_set(s: Session, check_seq: int) -> set[tuple[str, str | None]]:
    return {(i.check_cd, i.target_text) for i in s.scalars(select(DbCheckItem).where(DbCheckItem.check_seq == check_seq, DbCheckItem.result == _sy.code("6515", "경고", session=s)))}


def _shown_run(s: Session, b: DbBook, ack_check_seq: int | None) -> DbCheckRun | None:
    """사용자가 경고를 본 점검 실행: 지정한 실행, 없으면 가장 최근 `발행전` 실행. `db.check_valid_min`분이 지났으면 없는 것으로 본다."""
    if ack_check_seq is not None:
        run = s.get(DbCheckRun, int(ack_check_seq))
        if run is None or run.book_seq != b.book_seq or run.run_kind != _sy.code("6516", "발행전", session=s):
            return None
    else:
        run = s.scalars(select(DbCheckRun).where(DbCheckRun.book_seq == b.book_seq, DbCheckRun.run_kind == _sy.code("6516", "발행전", session=s))
                        .order_by(DbCheckRun.check_seq.desc())).first()
    if run is None:
        return None
    minutes = _sy.env_int("db.check_valid_min", 60, session=s)
    if (clock.now() - run.run_at).total_seconds() > minutes * 60:
        return None
    return run


def book_issue(book: int | str | DbBook, who: Who = None, *, rev_reason: str | None = None, ack_warnings: bool = False, ack_check_seq: int | None = None,
               by: int | None = None, session: Session | None = None) -> dict:
    """[발행]·[개정 발행](7.12절). 품질책임자(`DB.ISSUE`)만. 상태 `조립중`·`개정중`.

    반환 `{issued, blocked, need_ack, ack_stale, rev, rev_kind, check, warnings, issue_seq}`:
    - 점검에 막음이 있으면 `issued=False, blocked=True`(점검 기록은 남는다). 경고가 있는데 `ack_warnings`가 아니거나 확인한 경고에 없던 경고가 있으면 `need_ack=True`
      (뒤의 경우 `ack_stale=True`). 돌려준 `check.check_seq`가 "본 점검 실행"이다(다음 호출에 `ack_check_seq`로 넘길 수 있다).
    - 발행되면 `issued=True`, `issue_seq`.
    `rev_reason`은 Rev.1부터(개정 발행) 필수다.
    """
    s = _s(session)
    need_func(who, ISSUE_FUNC, s, "데이터북을 발행할")
    b = get_book(s, book)
    need_open(s, b, "발행할")
    first = b.cur_rev is None
    rev = 0 if first else b.cur_rev + 1
    if not first and not (rev_reason or "").strip():
        raise Invalid("개정 사유를 넣으십시오(Rev.1부터 필수).")
    me = by if by is not None else user_seq_of(who)
    b.base_date = clock.today()  # 2: 기준일을 먼저 오늘로 두고(도면은 오늘 유효한 개정 = as-built) 그 기준일로 자동 모은다
    s.flush()
    collect_book(b, by=me, refresh_generated=True, session=s)
    shown = _shown_run(s, b, ack_check_seq) if ack_warnings else None  # 새 점검을 돌리기 전에 "본 경고"를 잡아 둔다
    shown_warns = _warn_set(s, shown.check_seq) if shown is not None else None
    check = run_check(b, "발행전", by=me, target_rev=rev, session=s)  # 3
    out = {"issued": False, "blocked": False, "need_ack": False, "ack_stale": False, "rev": rev, "rev_kind": "최초발행" if first else "개정발행", "check": check,
           "warnings": [i for i in check["items"] if i["result_name"] == "경고"], "issue_seq": None}
    if check["block_cnt"]:
        out["blocked"] = True
        return out
    if out["warnings"]:  # 4: 경고 확인 — 사용자가 본 경고를 모두 확인했을 때만
        now_warns = {(i["check_cd"], i["target_text"]) for i in out["warnings"]}
        if shown_warns is None or not now_warns <= shown_warns:
            out["need_ack"] = True
            out["ack_stale"] = bool(ack_warnings and shown_warns is not None)
            return out
    # 5: 한 트랜잭션
    sc = Scope(s, b)
    _fill_material_list(s, b, sc)
    today = clock.today()
    retain_until = years_after(today, _sy.env_int("db.retain_years", 10, session=s))
    toc_group = attach_new_group("06", "db_issue", None, b.sec_grade, "자사", session=s)
    iss = DbIssue(book_seq=b.book_seq, rev_no=rev, issue_kind=_sy.code("6517", out["rev_kind"], session=s), issued_at=clock.now(), issued_by=uid(s, me),
                  check_seq=check["check_seq"], base_date=today, pjt_name=b.pjt_name, cust_name=b.cust_name, unit_name=b.unit_name, file_cnt=0,
                  retain_until=retain_until, toc_attach_group_seq=toc_group, rev_reason=(rev_reason or "").strip()[:500] or None, sec_grade=b.sec_grade)
    s.add(iss)
    s.flush()
    s.get(SyAttachGroup, toc_group).src_seq = iss.issue_seq
    lines = 0
    groups: list[int] = []
    for it in used_items(s, b.book_seq):
        if it.collect_key.startswith("SYS:"):
            continue
        for f in attach_list(it.attach_group_seq, session=s):
            lines += 1
            s.add(DbIssueFile(issue_seq=iss.issue_seq, line_no=lines, sec_no=it.sec_no, bitem_seq=it.bitem_seq, title=it.title, src_no=it.src_no,
                              attach_group_seq=it.attach_group_seq, serl=f["serl"], file_name=f["file_name"], file_hash=f["file_hash"], page_count=f.get("page_count"),
                              sec_grade=f["sec_grade"]))
        groups.append(it.attach_group_seq)
    s.flush()
    iss.file_cnt = lines
    td = toc_data(s, b, rev, printer=None)
    iss.toc_snapshot = json.dumps(td["secs"], ensure_ascii=False)  # 발행 Rev 목차 출력이 쓸 목차 줄을 굳힌다(5.10절 규칙 ①)
    pdf = render.render_toc(td)
    _, serls = attach_put(toc_group, [(f"{b.book_no}_Rev{rev}_목차.pdf", pdf, "application/pdf")], b.sec_grade, "자사", "06", "db_issue", iss.issue_seq, "시스템생성", session=s)
    toc_sec = next((x for x in secs_of(s, b.book_seq) if _sy.code_name(x.src_kind, session=s) == "시스템생성"), None)
    if toc_sec is not None:
        out_cd = _sy.code("6521", "제외", session=s)
        for old in s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq, DbBookItem.collect_key.like("SYS:TOC:%"))):
            old.item_status, old.exclude_reason, old.excluded_at, old.excluded_by = out_cd, "앞 Rev 목차", clock.now(), uid(s, me)
        toc_item = DbBookItem(book_seq=b.book_seq, sec_no=toc_sec.sec_no, line_no=1, title=f"{b.book_no} Rev.{rev} 목차 PDF", src_kind=_sy.code("6513", "시스템생성", session=s),
                              src_table="db_issue", src_seq=iss.issue_seq, src_no=b.book_no, collect_key=f"SYS:TOC:{rev}", attach_group_seq=toc_group, file_cnt=1,
                              sec_grade=b.sec_grade, item_status=_sy.code("6521", "사용", session=s), add_kind="자동", added_by=uid(s, me), added_at=clock.now(),
                              last_seen_at=clock.now())
        s.add(toc_item)
        s.flush()
        tf = attach_list(toc_group, session=s)[-1]
        lines += 1
        s.add(DbIssueFile(issue_seq=iss.issue_seq, line_no=lines, sec_no=toc_sec.sec_no, bitem_seq=toc_item.bitem_seq, title=toc_item.title, src_no=b.book_no,
                          attach_group_seq=toc_group, serl=tf["serl"], file_name=tf["file_name"], file_hash=tf["file_hash"], page_count=tf.get("page_count"),
                          sec_grade=tf["sec_grade"]))
        iss.file_cnt = lines
    groups.append(toc_group)
    reason = f"데이터북 {b.book_no} Rev.{rev} 수록"
    for g in dict.fromkeys(groups):
        retain_group(s, g, retain_until, reason)
    b.status, b.cur_rev, b.changed_after_issue, b.change_note = _sy.code("6510", "발행", session=s), rev, False, None
    s.flush()
    recompute_sections(s, b, sc)
    hist(s, b, "발행" if first else "개정발행", f"Rev.{rev} 발행: 수록 파일 {iss.file_cnt}개, 보존 {retain_until}" + (f", 사유 {(rev_reason or '').strip()}" if not first else ""),
         rev_no=rev, by=me)
    names = user_labels(s, {iss.issued_by})
    plant = b.plant_seq
    ppl = [("U", u) for u in _sy.group_members("PRODCTL", plant, session=s) + _sy.group_members("QAMGR", plant, session=s)]
    _notify(s, b, "DB-ISSUED", {"book_no": b.book_no, "rev": rev, "issued_by": names.get(iss.issued_by, "")}, ppl, f"{b.book_no}:R{rev}")
    if not first:
        prev = s.scalars(select(DbIssue).where(DbIssue.book_seq == b.book_seq, DbIssue.rev_no == rev - 1)).first()
        n = len({x.to_org for x in s.scalars(select(DbSubmit).where(DbSubmit.issue_seq == prev.issue_seq))}) if prev else 0
        if n:
            _notify(s, b, "DB-RESUBMIT", {"book_no": b.book_no, "rev": rev, "n": n}, [("U", u) for u in _sy.group_members("QAMGR", plant, session=s)],
                    f"{b.book_no}:R{rev}")
    out.update(issued=True, issue_seq=iss.issue_seq)
    return out


# ================================================================ 개정 (7.13절)


def revise_start(book: int | str | DbBook, reason: str, *, who: Who = None, by: int | None = None, session: Session | None = None) -> DbBook:
    """[개정 시작](사유★): `발행` → `개정중`. 수록 항목을 다시 바꿀 수 있다. 앞 Rev의 발행본(`db_issue`·`db_issue_file`)은 그대로 남아 출력·열람된다."""
    s = _s(session)
    need_func(who, ISSUE_FUNC, s, "개정을 시작할")
    b = get_book(s, book)
    if state(s, b) != "발행":
        raise Conflict(f"상태가 '{state(s, b)}'인 데이터북은 개정을 시작할 수 없습니다. 발행한 데이터북만 됩니다.")
    if not (reason or "").strip():
        raise Invalid("개정 사유를 넣으십시오.")
    b.status = _sy.code("6510", "개정중", session=s)
    s.flush()
    hist(s, b, "개정시작", f"Rev.{b.cur_rev} → Rev.{(b.cur_rev or 0) + 1}: {reason.strip()}", rev_no=b.cur_rev, by=by if by is not None else user_seq_of(who))
    return b


def revise_cancel(book: int | str | DbBook, *, who: Who = None, by: int | None = None, session: Session | None = None) -> DbBook:
    """[개정 취소]: 상태를 `발행`으로 되돌린다. 개정 중에 바꾼 수록 항목은 남아 다음 개정에 이어지고, 발행본 출력은 앞 Rev 그대로다."""
    s = _s(session)
    need_func(who, ISSUE_FUNC, s, "개정을 취소할")
    b = get_book(s, book)
    if state(s, b) != "개정중" or b.cur_rev is None:
        raise Conflict("개정 중인 데이터북만 개정을 취소할 수 있습니다.")
    b.status = _sy.code("6510", "발행", session=s)
    s.flush()
    hist(s, b, "개정시작", f"[개정 취소] Rev.{b.cur_rev} 발행 상태로 돌아감", rev_no=b.cur_rev, by=by if by is not None else user_seq_of(who))
    return b


# ================================================================ 제출과 반출 (7.14절)


def _code_of(s: Session, major: str, v, label: str) -> str:
    if v is None or v == "":
        raise Invalid(f"{label}을(를) 고르십시오.")
    v = str(v)
    if len(v) == 7 and v.isdigit():
        if not v.startswith(major) or _sy.code_name(v, session=s) is None:
            raise Invalid(f"{label}이(가) 올바르지 않습니다.")
        return v
    try:
        return _sy.code(major, v, session=s)
    except Exception as e:  # noqa: BLE001
        raise Invalid(f"{label}이(가) 올바르지 않습니다.") from e


def submit_add(book: int | str | DbBook, rev: int, *, submit_date: date, to_kind, to_org: str, method, to_name: str | None = None,
               receipt_attach_group_seq: int | None = None, remark: str | None = None, who: Who = None, by: int | None = None,
               session: Session | None = None) -> DbSubmit:
    """제출 기록: **발행된 Rev만** 고를 수 있다. 제출일·제출처구분·제출처·방법★, 수령 확인 첨부(선택). 같은 Rev를 여러 곳에 낼 수 있다. 상태는 바뀌지 않는다(4.3절)."""
    s = _s(session)
    need_func(who, SUBMIT_FUNC, s, "제출을 기록할")
    b = get_book(s, book)
    if state(s, b) == "무효":
        raise Conflict("무효 데이터북은 제출을 기록할 수 없습니다.")
    iss = s.scalars(select(DbIssue).where(DbIssue.book_seq == b.book_seq, DbIssue.rev_no == rev)).first() if rev is not None else None
    if iss is None:
        raise Invalid(f"Rev.{rev}은(는) 발행한 적이 없습니다. 발행된 Rev만 제출할 수 있습니다.")
    if submit_date is None:
        raise Invalid("제출일을 넣으십시오.")
    if not (to_org or "").strip():
        raise Invalid("제출처를 넣으십시오.")
    if receipt_attach_group_seq:
        g = s.get(SyAttachGroup, int(receipt_attach_group_seq))
        if g is None or g.src_table not in ("db_submit", "db_book_item"):  # 06-08의 첨부 탭이 올린 묶음(`db_book_item` 소유) 또는 제출 기록 소유 묶음
            raise Invalid("이 화면에서 올린 수령 확인 파일이 아닙니다.")
        if s.scalar(select(func.count()).select_from(DbSubmit).where(DbSubmit.receipt_attach_group_seq == g.attach_group_seq)):
            raise Conflict("이미 다른 제출 기록에 쓴 파일입니다.")
        if g.src_table == "db_book_item":
            if s.scalar(select(func.count()).select_from(DbBookItem).where(DbBookItem.attach_group_seq == g.attach_group_seq)):
                raise Conflict("이미 수록 항목에 쓴 파일 묶음입니다.")
            if not attach_list(g.attach_group_seq, session=s):
                raise Invalid("수령 확인 파일을 먼저 올리십시오.")
        uid_ = user_seq_of(who)
        if uid_ is not None and g.created_by != uid_ and not _sy.is_super(who):
            raise Forbidden("다른 사람이 올린 파일은 쓸 수 없습니다.")
    sub = DbSubmit(book_seq=b.book_seq, issue_seq=iss.issue_seq, submit_date=submit_date, to_kind=_code_of(s, "6518", to_kind, "제출처구분"), to_org=to_org.strip()[:100],
                   to_name=(to_name or "").strip()[:50] or None, method=_code_of(s, "6519", method, "제출방법"),
                   receipt_attach_group_seq=int(receipt_attach_group_seq) if receipt_attach_group_seq else None, export_cnt=0, remark=(remark or "").strip()[:200] or None)
    s.add(sub)
    s.flush()
    if sub.receipt_attach_group_seq:  # 수령 확인 묶음은 제출 기록 소유가 된다(5.8절 제출 탭의 첨부). 이후 첨부 가드는 `DB.SUBMIT`으로 판정한다
        rg = s.get(SyAttachGroup, sub.receipt_attach_group_seq)
        rg.src_table, rg.src_seq = "db_submit", sub.submit_seq
        s.flush()
    hist(s, b, "제출", f"Rev.{rev} → {sub.to_org} ({_sy.code_name(sub.to_kind, session=s)}, {_sy.code_name(sub.method, session=s)}) {submit_date}", rev_no=rev,
         by=by if by is not None else user_seq_of(who))
    return sub


def book_export(book: int | str | DbBook, submit_seq: int, who: Who, reason: str | None = None, *, session: Session | None = None) -> dict:
    """[반출](7.14절): 고른 제출 기록의 Rev의 `db_issue_file`을 제출용으로 내보낸다. 파일마다 01 `attach_export`(워터마크 사본, 열람 기록 `내려받기`).

    `통제기술` 파일은 반출 대상에서 빠지고 목록에 "반출 제한"으로 보인다. 삭제 표시된 파일·원본이 바뀐 파일(해시 불일치, "발행본과 다름")은 내보내지 않고 사유와 함께 목록에 보인다.
    반환 `{submit_seq, rev, files: [{line_no, sec_no, title, file_name, out_name, mode, reason, warning, data}], exported, denied}`; 반출한 수·일시·사람을 제출 기록에 남긴다.
    제출 기록의 데이터북이 이 데이터북인지 대조한다(아니면 404 취급)."""
    s = _s(session)
    if who is None:
        raise Forbidden("반출은 사람 계정으로만 합니다.")
    need_func(who, SUBMIT_FUNC, s, "반출할")
    b = get_book(s, book)
    if not can_write_plant(who, b.plant_seq, s):
        raise Forbidden("이 공장의 반출 데이터 권한이 없습니다.")
    sub = s.get(DbSubmit, int(submit_seq)) if submit_seq not in (None, "") else None
    if sub is None or sub.book_seq != b.book_seq:
        from plant_common.errors import NotFound

        raise NotFound("제출 기록이 없습니다. 다시 조회하십시오.")
    iss = s.get(DbIssue, sub.issue_seq)
    ctl = _sy.code("1511", "통제기술", session=s)
    ref = {"제출처": sub.to_org, "참조": f"{b.book_no} Rev.{iss.rev_no}", "기능코드": SUBMIT_FUNC}
    files, ok, denied = [], 0, 0
    for r in s.scalars(select(DbIssueFile).where(DbIssueFile.issue_seq == iss.issue_seq).order_by(DbIssueFile.line_no)):
        row = {"line_no": r.line_no, "sec_no": r.sec_no, "title": r.title, "file_name": r.file_name, "out_name": None, "mode": "거부", "reason": None, "warning": None, "data": None}
        cur = s.get(SyAttachFile, (r.attach_group_seq, r.serl))
        if r.sec_grade == ctl:
            row["reason"] = "반출 제한(통제기술)"
        elif cur is None or cur.is_deleted:
            row["reason"] = "원본 파일에 삭제 표시가 있어 반출하지 않습니다."
        elif cur.file_hash != r.file_hash:  # 발주처로 나가는 것은 발행본이어야 한다(7.14절): 원본이 바뀐 파일은 내보내지 않고 목록에 드러낸다
            row["reason"] = "발행본과 다름: 발행 때와 해시가 달라 반출하지 않습니다(원본이 바뀜)."
            row["warning"] = row["reason"]
        else:
            res = attach_export(r.attach_group_seq, r.serl, who, (reason or "").strip() or f"제출 {sub.to_org}", ref, session=s)
            row["mode"], row["reason"], row["data"], row["out_name"] = res["mode"], res.get("reason"), res.get("data"), res.get("file_name")
        if row["mode"] == "내려받기":
            ok += 1
        else:
            denied += 1
        files.append(row)
    sub.export_cnt, sub.export_at, sub.export_by = ok, clock.now(), uid(s, user_seq_of(who))
    s.flush()
    hist(s, b, "반출", f"Rev.{iss.rev_no} → {sub.to_org}: 반출 {ok}개, 제외 {denied}개", rev_no=iss.rev_no, by=user_seq_of(who))
    return {"submit_seq": sub.submit_seq, "rev": iss.rev_no, "files": files, "exported": ok, "denied": denied}


EXPORT_TICKET_MIN = 5  # 내려받기 표의 수명(분)


def export_prepare(book: int | str | DbBook, submit_seq: int, who: Who, reason: str | None = None, *, session: Session | None = None) -> dict:
    """[반출](POST, 화면 틀의 CSRF 검사를 지난다): `book_export`로 권한·등급·해시를 검사하고 반출 기록을 남긴 뒤 zip을 만들어 제출 기록 행에 두고
    한 번만 쓰는 내려받기 표를 돌려준다(`{ticket, submit_seq, rev, exported, denied, name}`). 바이트는 `GET …/export.zip?ticket=`이 내주고 아무것도 더하지 않는다."""
    import io
    import secrets
    import zipfile
    from datetime import timedelta

    s = _s(session)
    res = book_export(book, submit_seq, who, reason, session=s)
    b = get_book(s, book)
    buf = io.BytesIO()
    lines = [f"데이터북 {b.book_no} Rev.{res['rev']} 반출 {res['exported']}개, 제외 {res['denied']}개", ""]
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in res["files"]:
            if f["mode"] == "내려받기" and f["data"] is not None:
                z.writestr(f"{f['line_no']:03d}_{f['out_name'] or f['file_name']}", f["data"])
                lines.append(f"{f['line_no']:03d} {f['sec_no']} {f['title']} — 반출")
            else:
                lines.append(f"{f['line_no']:03d} {f['sec_no']} {f['title']} — 제외: {f['reason']}")
        z.writestr("반출목록.txt", "\n".join(lines))
    sub = s.get(DbSubmit, int(submit_seq))
    sub.export_ticket = secrets.token_urlsafe(24)
    sub.export_ticket_user = user_seq_of(who)
    sub.export_ticket_until = clock.now() + timedelta(minutes=EXPORT_TICKET_MIN)
    sub.export_zip = buf.getvalue()
    sub.export_zip_name = f"{b.book_no}-Rev{res['rev']}-반출.zip"
    s.flush()
    return {"ticket": sub.export_ticket, "submit_seq": sub.submit_seq, "rev": res["rev"], "exported": res["exported"], "denied": res["denied"], "name": sub.export_zip_name}


def export_take(book: int | str | DbBook, submit_seq: int, ticket: str | None, who: Who, *, session: Session | None = None) -> tuple[bytes, str]:
    """GET export.zip: 표가 유효하고 요청한 사용자의 것일 때만 zip을 내주고 표와 zip을 지운다(한 번만). 반출 기록·열람 기록은 만들지 않는다.
    표가 없거나 틀리거나 남의 것이거나 만료·사용됨이면 403."""
    import secrets

    s = _s(session)
    b = get_book(s, book)
    sub = s.get(DbSubmit, int(submit_seq))
    if sub is None or sub.book_seq != b.book_seq:
        from plant_common.errors import NotFound

        raise NotFound("제출 기록이 없습니다. 다시 조회하십시오.")
    ok = (ticket and sub.export_ticket and secrets.compare_digest(str(ticket), sub.export_ticket) and sub.export_zip is not None
          and sub.export_ticket_user == user_seq_of(who) and sub.export_ticket_until is not None and clock.now() <= sub.export_ticket_until)
    if not ok:
        raise Forbidden("내려받기 표가 없거나 만료·사용되었거나 다른 사람의 것입니다. 06-08에서 [반출]을 다시 누르십시오.")
    data, name = bytes(sub.export_zip), sub.export_zip_name or "반출.zip"
    sub.export_ticket = sub.export_ticket_user = sub.export_ticket_until = sub.export_zip = sub.export_zip_name = None
    s.flush()
    return data, name
