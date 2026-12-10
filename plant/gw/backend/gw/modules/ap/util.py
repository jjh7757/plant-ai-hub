"""03 처리 공용 도우미: 세션·코드, 사람 사본, 문서·칸 읽기와 잠금, 배지 판정, 처리 이력 쓰기, 보존 기한.

세션 규약은 `gw/core.py` 머리 주석과 같다(키워드 `session=`, 없으면 `current_session()`, 커밋하지 않는다).
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.db.engine import current_session
from plant_common.errors import NotFound

from gw.core import code, code_name, emp_get, emp_label, env, env_int

from .models import ApActionLog, ApDoc, ApLine, ApRecv

# 문서 상태(3501)·배지(3502)·칸 상태(3503)·구분(2506)
ST_DRAFT, ST_RUN, ST_DONE, ST_REJECT, ST_RECALL = "임시저장", "진행", "완료", "반려", "회수"
BG_WAIT, BG_PROGRESS, BG_HOLD, BG_COOP = "결재대기", "결재진행", "결재보류", "협조진행중"
LS_DRAFTER, LS_WAIT, LS_TURN, LS_COOP_TURN = "상신", "대기", "결재대기", "협조대기"
LS_OK, LS_FINAL, LS_REJECT, LS_HOLD, LS_COOP, LS_SKIP, LS_END = "승인", "전결", "반려", "보류", "협조", "전결생략", "종료"
KIND_DRAFTER, KIND_APPR, KIND_COOP, KIND_RECV, KIND_VIEW = "기안", "결재", "협조", "수신", "열람"
SYSTEM = "SYSTEM"
# 차례를 기다리는 칸 상태(사람이 처리하기 전)
TURN_STATUSES = (LS_TURN, LS_COOP_TURN, LS_HOLD)


def S(session: Session | None) -> Session:
    return session if session is not None else current_session()


def C(major: str, name: str, s: Session) -> str:
    return code(major, name, session=s)


def N(cd: str | None, s: Session) -> str | None:
    return code_name(cd, session=s) if cd else None


def now() -> datetime:
    return clock.now()


def today() -> date:
    return clock.today()


def ctx_ip() -> str:
    return ctxmod.current().client_ip or ""


def add_years(d: date, years: int) -> date:
    """`d`에 `years`년을 더한다. 99년은 영구(`9999-12-31`, 02 `form_retain_years`)."""
    if years >= 99:
        return date(9999, 12, 31)
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 2월 29일
        return d.replace(year=d.year + years, day=28)


# ---------------------------------------------------------------- 사람 사본 (6.0절 "처리 당시의 값을 사본으로 둔다")


def snap_of(s: Session, emp_no: str | None) -> dict[str, Any]:
    """이름·부서·직급·직책. 사원이 없으면 사번을 이름으로 둔다."""
    e = emp_get(emp_no, session=s) if emp_no else None
    if e is None:
        return {"name": emp_no or "", "dept_cd": "", "dept_name": "", "grade": "", "duty": ""}
    return {"name": e["name"], "dept_cd": e["dept_cd"] or "", "dept_name": e["dept_name"] or "",
            "grade": (e["grade"] or {}).get("name") or "", "duty": (e["duty"] or {}).get("name") or ""}


def label_dept(s: Session, emp_no: str | None) -> str:
    """`이름 직급 / 부서`(처리 이력의 처리자 표시)."""
    return emp_label(emp_no, "dept", session=s) if emp_no and emp_no != SYSTEM else (SYSTEM if emp_no == SYSTEM else "")


def drafter_label(s: Session, emp_no: str, dept_cd: str | None = None) -> str:
    """`이름 직급 (부서)` — 연동은 IF-GW-02의 기안 부서, 일반은 소속 부서(6.2절 `drafter_label`)."""
    sn = snap_of(s, emp_no)
    dept_name = sn["dept_name"]
    if dept_cd:
        from gw.core import dept_get

        d = dept_get(dept_cd, session=s)
        dept_name = d["dept_name"] if d else dept_name
    base = emp_label(emp_no, "short", session=s)
    return f"{base} ({dept_name})" if dept_name else base


# ---------------------------------------------------------------- 문서·칸 읽기


def get_doc(s: Session, doc_seq: int, *, lock: bool = False) -> ApDoc:
    q = select(ApDoc).where(ApDoc.doc_seq == doc_seq)
    if lock:  # 갱신 잠금(`UPDLOCK`). SQLite는 문장 잠금이 없어 무시된다
        q = q.with_for_update().execution_options(populate_existing=True)
    d = s.scalars(q).first()
    if d is None:
        raise NotFound("문서를 찾을 수 없습니다.")
    return d


def get_doc_by_id(s: Session, doc_id: str, *, lock: bool = False) -> ApDoc:
    q = select(ApDoc).where(ApDoc.doc_id == doc_id)
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    d = s.scalars(q).first()
    if d is None:
        raise NotFound("문서를 찾을 수 없습니다.")
    return d


def lines_of(s: Session, doc_seq: int) -> list[ApLine]:
    return list(s.scalars(select(ApLine).where(ApLine.doc_seq == doc_seq).order_by(ApLine.line_no)))


def recv_of(s: Session, doc_seq: int) -> list[ApRecv]:
    return list(s.scalars(select(ApRecv).where(ApRecv.doc_seq == doc_seq).order_by(ApRecv.recv_kind, ApRecv.sort_no, ApRecv.recv_seq)))


def current_line(s: Session, doc: ApDoc, lines: list[ApLine] | None = None) -> ApLine | None:
    if doc.current_line_no is None:
        return None
    for ln in (lines if lines is not None else lines_of(s, doc.doc_seq)):
        if ln.line_no == doc.current_line_no:
            return ln
    return None


def req_key(doc: ApDoc, line_no: int) -> str:
    """결재요청·협조요청의 중복 키(7.10절): 칸마다."""
    return f"DOC:{doc.doc_id}:L{line_no}"


def doc_key(doc: ApDoc) -> str:
    """그 밖 알림의 중복 키와 합치기 키(7.10절)."""
    return f"DOC:{doc.doc_id}"


# ---------------------------------------------------------------- 배지 (4.4절)


def calc_badge(s: Session, doc: ApDoc, lines: list[ApLine]) -> str | None:
    """진행 문서의 배지. 위에서부터 처음 맞는 것: 결재보류 → 협조진행중 → 결재진행 → 결재대기. 진행이 아니면 None."""
    if doc.status != C("3501", ST_RUN, s):
        return None
    cur = current_line(s, doc, lines)
    if cur is None:
        return None
    if N(cur.status, s) == LS_HOLD:
        return C("3502", BG_HOLD, s)
    if N(cur.line_kind, s) == KIND_COOP:
        return C("3502", BG_COOP, s)
    done = {C("3503", LS_OK, s), C("3503", LS_COOP, s)}
    if any(ln.line_no > 0 and ln.status in done for ln in lines):
        return C("3502", BG_PROGRESS, s)
    return C("3502", BG_WAIT, s)


# ---------------------------------------------------------------- 처리 이력 (6.5절, 넣기만)


def log_action(s: Session, doc: ApDoc, action: str, *, actor_emp_no: str, line: ApLine | None = None, acting: bool = False,
               orig_emp_no: str | None = None, absence_seq: int | None = None, comment: str | None = None,
               reg_rev: int | None = None, reg_row_no: int | None = None, detail: dict | None = None,
               client_ip: str | None = None, session_hash: str | None = None, line_no: int | None = None) -> ApActionLog:
    row = ApActionLog(
        acted_at=clock.now_ms(), doc_seq=doc.doc_seq, doc_id=doc.doc_id, form_seq=doc.form_seq, form_name=doc.form_name,
        sec_grade=doc.sec_grade, title_snap=doc.title, action=C("3504", action, s),
        line_no=line.line_no if line is not None else line_no,
        line_kind=line.line_kind if (line is not None and line.line_no > 0) else None, actor_emp_no=actor_emp_no,
        actor_label=label_dept(s, actor_emp_no), acting_yn=acting, orig_emp_no=orig_emp_no, absence_seq=absence_seq,
        comment=comment, reg_rev=reg_rev, reg_row_no=reg_row_no, status_after=doc.status,
        detail_json=json.dumps(detail, ensure_ascii=False, default=str)[:2000] if detail else None,
        client_ip=(client_ip if client_ip is not None else ctx_ip())[:45], session_hash=(session_hash or "")[:12])
    s.add(row)
    s.flush()
    return row


def comment_max(s: Session) -> int:
    return env_int("ap.comment_max_len", 1000, session=s)


# 환경설정 `ap.*_comment_default`(3.2절)가 비었을 때의 값. seed 값과 같다.
_COMMENT_DEFAULTS = {"submit": "상신합니다. 재가 바랍니다.", "approve": "해당 기안을 승인합니다.", "final": "전결합니다.", "coop": "검토하였습니다."}


def comment_defaults(s: Session) -> dict:
    """03-05 의견 창의 처음 문구 `{submit, approve, final, coop}`(환경설정 `ap.submit_comment_default` 등, 3.2절). 화면이 그대로 쓴다."""
    return {k: env(f"ap.{k}_comment_default", d, session=s) or d for k, d in _COMMENT_DEFAULTS.items()}
