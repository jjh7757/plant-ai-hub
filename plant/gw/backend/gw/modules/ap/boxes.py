"""결재함 계산과 대시보드 (그룹웨어 03 7.9절, 2.1절, 5.1·5.2절).

`ap_counts`(01 대시보드·03-01 카드), `ap_box_counts`(왼쪽 메뉴 건수), `ap_box_list`(01 위젯·03-01·03-02), `ap_box_page`(03-02 쪽 나눔),
`ap_home`(03-01 읽기 모델). 건수는 캐시하지 않는다(7.9절). 대시보드와 결재함이 같은 계산을 쓰므로 숫자가 어긋나지 않는다.

함마다 보이는 문서(5.2절 표, 전부 [자체])는 `_entries`가 한 곳에서 정한다. 목록에는 본문·첨부·의견이 없고, 통제기술 문서의 제목은 보는 사람에게
등급 자격이 없으면 `***`다(5.1절 ④). 결재할 문서의 대결 계산은 02 `delegators_of(나, 오늘)`로 원 결재자를 먼저 추리고 문서마다 `delegate_of`로 다시
확인한다(7.4·7.9절, 02의 `al_absence`를 직접 읽지 않는다).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Invalid, NotFound

from gw.core import dept_get, emp_get, emp_of_user, env, env_int, grade_cleared, grade_level
from gw.modules.al.services import absence_of, delegate_of, delegators_of

from . import hooks
from .models import ApDoc, ApFolder, ApFolderDoc, ApLine, ApRecv, ApRecvMember
from .util import (
    C, KIND_VIEW, LS_COOP, LS_COOP_TURN, LS_FINAL, LS_HOLD, LS_OK, LS_REJECT, LS_TURN, N, S, ST_DONE, ST_DRAFT, ST_RECALL, ST_REJECT,
    ST_RUN, lines_of, today,
)

BOXES = ("결재할문서", "임시저장", "회수", "진행상신", "진행승인", "진행참조열람", "완료상신", "완료승인", "완료수신", "완료반려", "완료참조열람")
BOX_TITLES = {"결재할문서": "결재할 문서", "임시저장": "임시저장", "회수": "회수", "진행상신": "상신", "진행승인": "승인", "진행참조열람": "참조/열람",
              "완료상신": "상신", "완료승인": "승인", "완료수신": "수신", "완료반려": "반려", "완료참조열람": "참조/열람"}
FOLDER_BOXES = ("진행상신", "완료상신")  # 사용자 분류 묶음이 붙는 함(2.1절)
PERIODS = {"전체기간": None, "all": None, "1주": 7, "1w": 7, "1개월": 30, "1m": 30, "3개월": 90, "3m": 90}


@dataclass
class Entry:
    doc: ApDoc
    at: datetime | None
    extra: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------- 함마다 보이는 문서 (5.2절)


def _drafted(s: Session, emp: str, status: str, at_attr: str) -> list[Entry]:
    q = select(ApDoc).where(ApDoc.drafter_emp_no == emp, ApDoc.status == C("3501", status, s))
    return [Entry(d, getattr(d, at_attr)) for d in s.scalars(q)]


def _pending(s: Session, emp: str, day: date) -> list[Entry]:
    """결재할 문서: 진행 문서에서 차례인 칸이 내 칸이거나 대결 칸. 도착 일시 오래된 것 먼저."""
    turn = [C("3503", n, s) for n in (LS_TURN, LS_COOP_TURN, LS_HOLD)]
    base = (select(ApDoc, ApLine).join(ApLine, (ApLine.doc_seq == ApDoc.doc_seq) & (ApLine.line_no == ApDoc.current_line_no))
            .where(ApDoc.status == C("3501", ST_RUN, s), ApLine.line_no > 0, ApLine.status.in_(turn)))
    out = [Entry(d, ln.arrived_at, {"line": ln, "orig_emp_no": None}) for d, ln in s.execute(base.where(ApLine.emp_no == emp))]
    for dl in delegators_of(emp, day, session=s):
        for d, ln in s.execute(base.where(ApLine.emp_no == dl["emp_no"])):
            dd = delegate_of(ln.emp_no, day, d.sec_grade, d.drafter_emp_no, session=s)
            if not dd["none"] and dd["delegate_emp_no"] == emp:
                out.append(Entry(d, ln.arrived_at, {"line": ln, "orig_emp_no": ln.emp_no}))
    return out


def _processed(s: Session, emp: str, doc_statuses: tuple[str, ...], line_statuses: tuple[str, ...]) -> list[Entry]:
    """내가 처리한 칸이 있는 문서. 대결로 처리됐으면 대결자와 원 결재자 둘 다(7.6절 4·5번과 같은 쪽으로) 센다. `at` = 내 처리 일시 가운데 마지막."""
    q = (select(ApLine.doc_seq, ApLine.acted_at).join(ApDoc, ApDoc.doc_seq == ApLine.doc_seq)
         .where(ApDoc.status.in_([C("3501", n, s) for n in doc_statuses]), ApLine.line_no > 0, ApLine.acted_at.is_not(None),
                ApLine.status.in_([C("3503", n, s) for n in line_statuses]),
                (ApLine.actor_emp_no == emp) | ((ApLine.emp_no == emp) & ApLine.acting_yn.is_(True))))
    last: dict[int, datetime] = {}
    for seq, at in s.execute(q):
        last[seq] = max(at, last.get(seq, at))
    if not last:
        return []
    return [Entry(d, last[d.doc_seq]) for d in s.scalars(select(ApDoc).where(ApDoc.doc_seq.in_(list(last))))]


def _viewing(s: Session, emp: str, statuses: tuple[str, ...], at_attr: str) -> list[Entry]:
    q = (select(ApDoc).join(ApRecv, ApRecv.doc_seq == ApDoc.doc_seq)
         .where(ApDoc.status.in_([C("3501", n, s) for n in statuses]), ApRecv.recv_kind == C("2506", KIND_VIEW, s), ApRecv.emp_no == emp))
    return [Entry(d, getattr(d, at_attr)) for d in s.scalars(q)]


def _received(s: Session, emp: str) -> list[Entry]:
    q = (select(ApDoc, ApRecvMember).join(ApRecvMember, ApRecvMember.doc_seq == ApDoc.doc_seq)
         .where(ApDoc.status == C("3501", ST_DONE, s), ApRecvMember.emp_no == emp))
    un = C("3510", "미확인", s)
    return [Entry(d, m.delivered_at, {"unread": m.status == un}) for d, m in s.execute(q)]


def _epoch(d: datetime | None) -> float:
    return d.timestamp() if d else 0.0


def _entries(s: Session, emp: str, box: str, day: date) -> list[Entry]:
    """함의 문서와 기본 정렬(5.2절 표 "일시 열 · 기본 정렬")."""
    if box not in BOXES:
        raise Invalid(f"결재함 이름이 아닙니다: {box}")
    if box == "결재할문서":
        return sorted(_pending(s, emp, day), key=lambda e: (_epoch(e.at), e.doc.doc_seq))
    if box == "임시저장":
        es = _drafted(s, emp, ST_DRAFT, "saved_at")
    elif box == "회수":
        es = _drafted(s, emp, ST_RECALL, "ended_at")
    elif box == "진행상신":
        es = _drafted(s, emp, ST_RUN, "submitted_at")
    elif box == "진행승인":
        pend = {e.doc.doc_seq for e in _pending(s, emp, day)}
        es = [e for e in _processed(s, emp, (ST_RUN,), (LS_OK, LS_COOP)) if e.doc.doc_seq not in pend]
    elif box == "진행참조열람":
        es = _viewing(s, emp, (ST_RUN,), "submitted_at")
    elif box == "완료상신":
        es = _drafted(s, emp, ST_DONE, "ended_at")
    elif box == "완료승인":
        es = _processed(s, emp, (ST_DONE,), (LS_OK, LS_FINAL, LS_COOP))
    elif box == "완료수신":
        es = _received(s, emp)
        return sorted(es, key=lambda e: (e.extra["unread"] is False, -_epoch(e.at), e.doc.doc_seq))  # 미확인 먼저
    elif box == "완료반려":
        mine = _drafted(s, emp, ST_REJECT, "ended_at")
        seen = {e.doc.doc_seq for e in mine}
        es = mine + [e for e in _processed(s, emp, (ST_REJECT,), (LS_OK, LS_FINAL, LS_COOP, LS_REJECT)) if e.doc.doc_seq not in seen]
        es = [Entry(e.doc, e.doc.ended_at) for e in es]
    else:  # 완료참조열람
        es = _viewing(s, emp, (ST_DONE, ST_REJECT), "ended_at")
    return sorted(es, key=lambda e: (-_epoch(e.at), -e.doc.doc_seq))


# ---------------------------------------------------------------- 건수 (7.9절)


def _count(es: list[Entry], box: str) -> int:
    return sum(1 for e in es if e.extra.get("unread")) if box == "완료수신" else len(es)


def ap_counts(user_seq: int, *, session: Session | None = None) -> dict:
    """`{pending, progress_submitted, done_submitted, received_unread}`(01 9.6절의 네 값). 03-01 카드 네 장과 01 대시보드가 같은 값을 쓴다."""
    s = S(session)
    emp, day = emp_of_user(user_seq, session=s), today()
    if emp is None:
        return {"pending": 0, "progress_submitted": 0, "done_submitted": 0, "received_unread": 0}
    return {"pending": len(_entries(s, emp, "결재할문서", day)), "progress_submitted": len(_entries(s, emp, "진행상신", day)),
            "done_submitted": len(_entries(s, emp, "완료상신", day)),
            "received_unread": _count(_entries(s, emp, "완료수신", day), "완료수신")}


def ap_box_counts(user_seq: int, *, session: Session | None = None) -> dict:
    """왼쪽 메뉴 건수. `{counts: {함 코드(3505): 건수}, folders: [{folder_seq, name, box, count}]}`.
    `완료수신`은 미확인 건수. `folders`는 `진행 > 상신`·`완료 > 상신` 아래의 사용자 분류 묶음과 그 함 안의 건수."""
    s = S(session)
    emp, day = emp_of_user(user_seq, session=s), today()
    counts = {b: 0 for b in BOXES}
    folders: list[dict] = []
    if emp is None:
        return {"counts": counts, "folders": folders}
    cache: dict[str, list[Entry]] = {}
    for b in BOXES:
        cache[b] = _entries(s, emp, b, day)
        counts[b] = _count(cache[b], b)
    for f in s.scalars(select(ApFolder).where(ApFolder.owner_user_seq == user_seq).order_by(ApFolder.sort_order, ApFolder.folder_seq)):
        docs = {r for r in s.scalars(select(ApFolderDoc.doc_seq).where(ApFolderDoc.folder_seq == f.folder_seq))}
        for flag, box in ((f.show_progress_yn, "진행상신"), (f.show_done_yn, "완료상신")):
            if flag:
                folders.append({"folder_seq": f.folder_seq, "name": f.folder_name, "box": box,
                                "count": sum(1 for e in cache[box] if e.doc.doc_seq in docs)})
    return {"counts": counts, "folders": folders}


# ---------------------------------------------------------------- 목록 (5.2절, 9.2절 `ap_box_list`)


def _period_bounds(period: Any, day: date) -> tuple[date | None, date | None]:
    """`전체기간`·`1주`·`1개월`·`3개월`(또는 all·1w·1m·3m), `직접 입력` = `{"from", "to"}` · `(from, to)` · `"YYYY-MM-DD~YYYY-MM-DD"`."""
    if period is None or period == "":
        return None, None
    lo = hi = None
    if isinstance(period, str) and "~" in period:
        a, b = period.split("~", 1)
        lo, hi = (date.fromisoformat(a) if a.strip() else None), (date.fromisoformat(b) if b.strip() else None)
    elif isinstance(period, str):
        if period not in PERIODS:
            raise Invalid(f"기간 값이 올바르지 않습니다: {period}")
        days = PERIODS[period]
        return (None, None) if days is None else (day - timedelta(days=days), day)
    elif isinstance(period, dict):
        lo, hi = period.get("from"), period.get("to")
    else:
        lo, hi = period
    conv = lambda v: v.date() if isinstance(v, datetime) else (date.fromisoformat(v) if isinstance(v, str) else v)  # noqa: E731
    return (conv(lo) if lo else None), (conv(hi) if hi else None)


def _title_for(s: Session, doc: ApDoc, emp: str, cleared: dict[str, bool]) -> str:
    """통제기술 문서는 등급 자격이 없으면 `***`(5.1절 ④). 자격은 호출 안에서 한 번만 본다."""
    if grade_level(doc.sec_grade, session=s) < 4:
        return doc.title
    if doc.sec_grade not in cleared:
        cleared[doc.sec_grade] = bool(grade_cleared(emp, doc.sec_grade, today(), session=s)["ok"])
    return doc.title if cleared[doc.sec_grade] else "***"


def mask_title(s: Session, doc: ApDoc, emp: str | None) -> str:
    """다른 처리(감사 조회·결재진행조회)가 같은 규칙으로 제목을 가린다. 사원이 아니면 통제기술은 가린다."""
    if grade_level(doc.sec_grade, session=s) < 4:
        return doc.title
    if emp is None:
        return "***"
    return doc.title if grade_cleared(emp, doc.sec_grade, today(), session=s)["ok"] else "***"


def _matches(e: Entry, q: str) -> bool:
    d = e.doc
    hay = [d.title, d.doc_no or "", d.doc_id or "", d.drafter_label, d.form_name]
    return any(q in (h or "").lower() for h in hay)


def _filter(s: Session, es: list[Entry], user_seq: int, box: str, period: Any, q: str | None, folder_seq: int | None,
            form_seq: int | None, day: date) -> list[Entry]:
    if folder_seq is not None:
        f = s.get(ApFolder, folder_seq)
        if f is None or f.owner_user_seq != user_seq:  # 남의 묶음은 있는지도 알려 주지 않는다(5.10절 ④)
            raise NotFound("개인문서함 묶음을 찾을 수 없습니다.")
        if box not in FOLDER_BOXES:
            raise Invalid("개인문서함 묶음은 진행 > 상신·완료 > 상신에서만 쓸 수 있습니다.")
        docs = set(s.scalars(select(ApFolderDoc.doc_seq).where(ApFolderDoc.folder_seq == folder_seq)))
        es = [e for e in es if e.doc.doc_seq in docs]
    if form_seq is not None:
        es = [e for e in es if e.doc.form_seq == form_seq]
    lo, hi = _period_bounds(period, day)
    if lo or hi:
        es = [e for e in es if e.at is not None and (lo is None or e.at.date() >= lo) and (hi is None or e.at.date() <= hi)]
    if q is not None and q.strip():
        qq = q.strip().lower()
        if len(qq) < 2:
            raise Invalid("검색어는 두 글자 이상 입력하십시오.")
        es = [e for e in es if _matches(e, qq)]
    return es


def _drafter_dept_label(label: str) -> str:
    """상신 때 사본 `이름 직급 (부서)` → 목록의 `이름 직급 / 부서`."""
    return re.sub(r" \((.*)\)$", r" / \1", label or "")


def _approver_label(s: Session, doc: ApDoc, lines: list[ApLine], day: date) -> tuple[str, dict | None]:
    """결재자 열(5.2절): 진행 = 차례인 칸(대결이면 `임수빈 (대결 조현우)`), 완료 = 최종 결재자, 반려 = 반려한 사람, 회수·임시저장 = 비움."""
    st = N(doc.status, s)
    if st == ST_RUN:
        cur = next((ln for ln in lines if ln.line_no == doc.current_line_no), None)
        if cur is None:
            return "", None
        dd = delegate_of(cur.emp_no, day, doc.sec_grade, doc.drafter_emp_no, session=s) if cur.line_no > 0 else {"none": True}
        if not dd["none"]:
            dn = (emp_get(dd["delegate_emp_no"], session=s) or {}).get("name", dd["delegate_emp_no"])
            return f"{cur.name_snap} (대결 {dn})", dd
        return f"{cur.name_snap} {cur.grade_name_snap}".strip(), None
    if st == ST_DONE:
        ln = next((x for x in lines if x.line_no > 0 and x.emp_no == doc.final_approver_emp_no and N(x.status, s) in ("승인", "전결")), None)
        return (f"{ln.name_snap} {ln.grade_name_snap}".strip() if ln else ""), None
    if st == ST_REJECT:
        ln = next((x for x in lines if N(x.status, s) == "반려"), None)
        if ln is None:
            return "", None
        return f"{ln.actor_name_snap or ln.name_snap} {ln.actor_grade_name_snap or ln.grade_name_snap}".strip(), None
    return "", None


def _erp_mark(s: Session, doc: ApDoc) -> str | None:
    """연동 문서: 04 `ex_result_of`의 마지막 회신의 `list_mark`(`확정성공`·`확정실패`·`확정취소`), 완료인데 회신이 없으면 `회신 대기`."""
    if N(doc.origin_kind, s) != "연동":
        return None
    res = hooks.call_ex("ex_result_of", doc.doc_seq) or []
    if res:
        return res[-1].get("list_mark") or res[-1].get("kind")
    return "회신 대기" if doc.status == C("3501", ST_DONE, s) else None


def _draft_badge(s: Session, doc: ApDoc) -> str:
    """임시저장 문서의 배지: 유효 시각이 지났거나 취소된 연동 임시저장은 `만료`(4.4절). 04 훅이 없으면 건너뛴다."""
    if N(doc.origin_kind, s) == "연동" and doc.draft_seq and hooks.has_ex("ex_draft_check"):
        chk = hooks.call_ex("ex_draft_check", doc.draft_seq, user_seq=None)
        if chk and not chk.get("ok") and chk.get("reason") in ("만료", "취소"):
            return "만료"
    return "임시저장"


def _row(s: Session, e: Entry, emp: str, cleared: dict, depts: dict, day: date) -> dict:
    d = e.doc
    st = N(d.status, s)
    lines = lines_of(s, d.doc_seq) if st != ST_DRAFT else []
    approver, dd = _approver_label(s, d, lines, day) if st != ST_DRAFT else ("", None)
    orig = e.extra.get("orig_emp_no")
    via = orig is not None
    orig_label = (emp_get(orig, session=s) or {}).get("name") if via else None
    if d.draft_dept_cd not in depts:
        dep = dept_get(d.draft_dept_cd, session=s) if d.draft_dept_cd else None
        depts[d.draft_dept_cd] = dep["dept_name"] if dep else None
    if st == ST_DRAFT:
        badge = _draft_badge(s, d)
    elif st == ST_RUN:
        badge = N(d.badge, s)
    else:
        badge = st
    return {"doc_seq": d.doc_seq, "doc_id": d.doc_id if d.doc_id else d.doc_seq, "status": st, "status_badge": badge,
            "title": _title_for(s, d, emp, cleared), "form_name": d.form_name,
            "doc_no": d.doc_no or ("미부여" if st == ST_RUN else None), "approver_label": approver,
            "drafter_label": _drafter_dept_label(d.drafter_label), "dept_name": depts[d.draft_dept_cd], "at": e.at,
            "via_delegate": via, "orig_label": orig_label, "orig_emp_no": orig, "sec_grade": N(d.sec_grade, s),
            "erp_mark": _erp_mark(s, d), "origin_kind": N(d.origin_kind, s), "has_attach": bool(d.attach_group_seq),
            "is_draft": st == ST_DRAFT, "unread": e.extra.get("unread")}


def _page_sizes(s: Session) -> list[int]:
    raw = env("ap.list_page_sizes", "15,30,50", session=s) or "15,30,50"
    out = [int(x) for x in re.findall(r"\d+", raw)]
    return out or [15, 30, 50]


def ap_box_page(user_seq: int, box: str, page: int = 1, size: int | None = None, period: Any = None, q: str | None = None,
                folder_seq: int | None = None, form_seq: int | None = None, *, session: Session | None = None) -> dict:
    """03-02의 한 쪽. `{box, title, total, page, size, pages, sizes, folder, items}`. `title` = `상신 (12개의 글)`, 묶음이면 `상신 > 묶음 이름 (n개의 글)`.
    `total`은 거르기를 마친 건수. 거르기: `period`·`q`(두 글자 이상)·`folder_seq`(진행·완료 상신의 사용자 분류)·`form_seq`. 사원이 아닌 계정은 빈 목록."""
    s = S(session)
    emp, day = emp_of_user(user_seq, session=s), today()
    sizes = _page_sizes(s)
    size = max(1, min(int(size or sizes[0]), 200))
    page = max(1, int(page or 1))
    folder = None
    if emp is None:
        es: list[Entry] = []
    else:
        es = _entries(s, emp, box, day)
        es = _filter(s, es, user_seq, box, period, q, folder_seq, form_seq, day)
        if folder_seq is not None:
            fo = s.get(ApFolder, folder_seq)
            folder = {"folder_seq": fo.folder_seq, "name": fo.folder_name}
    total = len(es)
    chunk = es[(page - 1) * size: page * size]
    cleared: dict = {}
    depts: dict = {}
    items = [_row(s, e, emp, cleared, depts, day) for e in chunk] if emp else []
    name = BOX_TITLES[box] if box in BOX_TITLES else box
    title = f"{name} > {folder['name']} ({total}개의 글)" if folder else f"{name} ({total}개의 글)"
    return {"box": box, "title": title, "total": total, "page": page, "size": size, "pages": max(1, -(-total // size)), "sizes": sizes,
            "folder": folder, "items": items}


def ap_box_list(user_seq: int, box: str, limit: int | None = None, page: int = 1, size: int | None = None, period: Any = None,
                q: str | None = None, folder_seq: int | None = None, *, session: Session | None = None) -> list[dict]:
    """01이 대시보드에서 부르는 목록(`limit`줄)과 03-02의 목록. 줄 모양(9.2절): `{doc_id(임시저장은 doc_seq), status_badge, title, form_name, doc_no,
    approver_label, drafter_label, dept_name, at, via_delegate, orig_label, sec_grade, erp_mark}` + 더한 칸 `doc_seq`·`status`·`orig_emp_no`·`origin_kind`·
    `has_attach`·`is_draft`·`unread`. `title`은 통제기술이고 자격이 없으면 `***`. 쪽 나눔 총건수가 필요하면 `ap_box_page`."""
    return ap_box_page(user_seq, box, page, size if size is not None else limit, period, q, folder_seq, session=session)["items"]


# ---------------------------------------------------------------- 03-01 결재 진행 현황 (5.1절)


def ap_home(user_seq: int, *, session: Session | None = None) -> dict:
    """03-01 읽기 모델. `{cards, counts, pending, progress{전체,상신,승인,참조/열람}, quick_forms, absence}`.

    카드 네 장: `결재할 문서`·`진행 (상신)`·`완료 (상신)`·`수신`(미확인) — 누르면 그 함(`box`). 목록은 `ap.home_rows`(10)줄. `진행` 탭 `전체`는 세 함의 합
    (같은 문서는 한 줄, 최근 처리 순). 부재 중이면 `absence`에 배지 글(`부재 중 01-15 ~ 01-19 · 대결 조현우`)."""
    s = S(session)
    emp, day = emp_of_user(user_seq, session=s), today()
    rows = env_int("ap.home_rows", 10, session=s)
    counts = ap_counts(user_seq, session=s)
    out = {"counts": counts,
           "cards": [{"name": "결재할 문서", "box": "결재할문서", "count": counts["pending"]},
                     {"name": "진행 (상신)", "box": "진행상신", "count": counts["progress_submitted"]},
                     {"name": "완료 (상신)", "box": "완료상신", "count": counts["done_submitted"]},
                     {"name": "수신", "box": "완료수신", "count": counts["received_unread"]}],
           "pending": [], "progress": {"전체": [], "상신": [], "승인": [], "참조/열람": []}, "quick_forms": [], "absence": None}
    if emp is None:
        return out
    out["pending"] = ap_box_list(user_seq, "결재할문서", rows, session=s)
    tabs = {"상신": "진행상신", "승인": "진행승인", "참조/열람": "진행참조열람"}
    merged: dict[int, tuple[Entry, str]] = {}
    for tab, box in tabs.items():
        es = _entries(s, emp, box, day)
        cleared, depts = {}, {}
        out["progress"][tab] = [_row(s, e, emp, cleared, depts, day) for e in es[:rows]]
        for e in es:
            merged.setdefault(e.doc.doc_seq, (e, box))
    allx = sorted((e for e, _b in merged.values()), key=lambda e: (-_epoch(e.at), -e.doc.doc_seq))[:rows]
    cleared, depts = {}, {}
    out["progress"]["전체"] = [_row(s, e, emp, cleared, depts, day) for e in allx]
    try:
        from gw.modules.fm.services import form_quick_list

        out["quick_forms"] = form_quick_list(user_seq, session=s)
    except Exception:  # 02가 없을 때(시험)도 03-01은 열린다
        out["quick_forms"] = []
    ab = absence_of(emp, day, session=s)
    if ab is not None:
        dn = (emp_get(ab["delegate_emp_no"], session=s) or {}).get("name") if ab.get("delegate_emp_no") else None
        text = f"부재 중 {ab['from_date'].strftime('%m-%d')} ~ {ab['to_date'].strftime('%m-%d')}" + (f" · 대결 {dn}" if dn else "")
        out["absence"] = {**ab, "delegate_name": dn, "text": text}
    return out
