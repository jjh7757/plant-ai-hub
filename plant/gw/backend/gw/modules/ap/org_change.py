"""결재 중 조직 변동과 결재관리자의 결재선 변경 (그룹웨어 03 7.5절): `ap_on_org_change`, `ap_open_lines_of`, `ap_line_change`(03-12)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, Forbidden, Invalid
from gw.core import emp_get, emp_of_user, has_func, in_group
from gw.modules.al.services import line_validate

from .models import ApDoc, ApLine, ApRecv
from .drafts import lines_dict
from .notify import close_request, notify_line_change, notify_request
from .util import (
    C, KIND_RECV, KIND_VIEW, LS_COOP_TURN, LS_HOLD, LS_TURN, LS_WAIT, N, S, ST_RUN, calc_badge, get_doc_by_id, lines_of, log_action,
    now, snap_of, today,
)

PENDING = (LS_WAIT, LS_TURN, LS_COOP_TURN, LS_HOLD)
QUALIFY = {"외부직원", "재직 아님", "계정 없음", "계정 중지", "등급 자격 없음", "사원 아님"}


def ap_on_org_change(emp_no: str, before: dict | None, after: dict | None, *, session: Session | None = None) -> int:
    """`@og_listener(['퇴직','휴직','복직'])`. 퇴직·휴직이면 그 사람이 든 진행 문서의 처리 전 칸(차례인 칸과 뒤 `대기` 칸)에 `blocked_reason`
    (`결재자 퇴직`·`결재자 휴직`), 복직이면 `결재자 휴직` 표시를 지운다. 기안자·수신자·열람자는 그대로 둔다. 같은 결과면 아무것도 바꾸지 않는다
    (`AP.DAILY`가 다시 불러도 된다). 바꾼 칸 수를 돌려준다."""
    from gw.db import Base  # noqa: F401

    s = S(session)
    kind = (after or {}).get("kind")
    if kind is None:
        kind = {"퇴직": "퇴직", "휴직": "휴직", "재직": "복직"}.get((after or {}).get("work_status"))
    run = C("3501", ST_RUN, s)
    pend = [C("3503", n, s) for n in PENDING]
    rows = list(s.scalars(select(ApLine).join(ApDoc, ApDoc.doc_seq == ApLine.doc_seq)
                          .where(ApDoc.status == run, ApLine.emp_no == emp_no, ApLine.status.in_(pend))))
    n = 0
    for ln in rows:
        want = {"퇴직": "결재자 퇴직", "휴직": "결재자 휴직"}.get(kind)
        if kind == "복직":
            want = None if ln.blocked_reason == "결재자 휴직" else ln.blocked_reason
        if want != ln.blocked_reason:
            ln.blocked_reason = want
            n += 1
    s.flush()
    return n


def ap_open_lines_of(emp_no: str, *, session: Session | None = None) -> list[dict]:
    """진행 문서 중 그 사람이 결재·협조 칸·수신·열람에 든 것(01 `SY-LEAVER-LINES`)."""
    s = S(session)
    run = C("3501", ST_RUN, s)
    out: list[dict] = []
    pend = [C("3503", n, s) for n in PENDING]
    q = (select(ApLine, ApDoc).join(ApDoc, ApDoc.doc_seq == ApLine.doc_seq)
         .where(ApDoc.status == run, ApLine.emp_no == emp_no, ApLine.line_no > 0, ApLine.status.in_(pend)).order_by(ApDoc.doc_seq))
    for ln, d in s.execute(q):
        out.append({"doc_seq": d.doc_seq, "doc_id": d.doc_id, "title": d.title, "form_name": d.form_name,
                    "drafter_emp_no": d.drafter_emp_no, "line_kind": N(ln.line_kind, s), "line_status": N(ln.status, s),
                    "is_current": d.current_line_no == ln.line_no})
    q = select(ApRecv, ApDoc).join(ApDoc, ApDoc.doc_seq == ApRecv.doc_seq).where(ApDoc.status == run, ApRecv.emp_no == emp_no)
    for r, d in s.execute(q):
        out.append({"doc_seq": d.doc_seq, "doc_id": d.doc_id, "title": d.title, "form_name": d.form_name,
                    "drafter_emp_no": d.drafter_emp_no, "line_kind": N(r.recv_kind, s), "line_status": None, "is_current": False})
    return out


def ap_line_change(doc_id: str, user_seq: int, line_no: int, new_emp_no: str, reason: str, row_ver: int | None, *,
                   session: Session | None = None) -> dict:
    """03-12 결재선 변경. 결재관리자(`APPRADMIN` + 기능권한 `AP.LINE.CHANGE`)가 진행 문서의 처리 전 칸 하나의 사람만 바꾼다. 사유 필수,
    자기 자신을 넣을 수 없다, `line_validate(mode='관리자변경')`의 막음에 걸리면 거절한다. 처리 이력 `결재선변경`과 `AP-LINE-CHANGE`. `ex_emit`은 부르지 않는다.
    본문·의견은 읽지도 돌려주지도 않는다."""
    s = S(session)
    if not (in_group(user_seq, "APPRADMIN", session=s) and has_func(user_seq, "AP.LINE.CHANGE", session=s)):
        raise Forbidden("결재관리자만 결재선을 바꿀 수 있습니다.")
    reason = (reason or "").strip()
    if not reason:
        raise Invalid("사유를 입력하십시오.")
    if len(reason) > 200:
        raise Invalid("사유는 200자까지입니다.")
    me = emp_of_user(user_seq, session=s)
    if new_emp_no == me:
        raise Invalid("자기 자신을 결재자로 넣을 수 없습니다.")
    doc = get_doc_by_id(s, doc_id, lock=True)
    if row_ver is None or row_ver != doc.row_ver:
        raise Conflict("다른 사람이 먼저 처리했습니다. 문서를 다시 엽니다.")
    if doc.status != C("3501", ST_RUN, s):
        raise Conflict("진행 중인 문서만 결재선을 바꿀 수 있습니다.")
    lines = lines_of(s, doc.doc_seq)
    line = next((ln for ln in lines if ln.line_no == line_no and ln.line_no > 0), None)
    if line is None:
        raise Invalid("바꿀 칸이 없습니다.")
    if N(line.status, s) not in (LS_WAIT, LS_TURN, LS_COOP_TURN):
        raise Conflict("처리 전 칸만 바꿀 수 있습니다(처리했거나 보류한 칸은 바꿀 수 없습니다).")
    old = line.emp_no
    if new_emp_no == old:
        raise Invalid("같은 사람입니다.")
    ld = lines_dict(s, doc.doc_seq)
    for a in ld["approvals"]:
        if a["order"] == line_no:
            a["emp_no"] = new_emp_no
    lv = line_validate(doc.form_seq, doc.drafter_emp_no, doc.draft_dept_cd, doc.amount, doc.sec_grade, doc.pjt_no,
                       {"pjt_pm_emp_no": doc.pjt_pm_emp_no}, ld, None, today(), "관리자변경", session=s)
    # 이미 처리한 칸 사람의 자격(그 뒤 퇴직 등)은 막지 않는다. 바뀐 칸과 남은 칸만 본다
    done_emps = {ln.emp_no for ln in lines if ln.line_no > 0 and N(ln.status, s) not in (LS_WAIT, LS_TURN, LS_COOP_TURN)}
    blocks = [i for i in lv["items"] if i["level"] == "막음"
              and not ((i.get("target") or {}).get("emp_no") in done_emps and i["code"] in QUALIFY)]
    if blocks:
        raise Invalid("결재선에 문제가 있습니다: " + blocks[0]["message"], items=blocks)
    t = now()
    was_turn = doc.current_line_no == line.line_no
    if was_turn:
        close_request(s, doc, line)
    sn = snap_of(s, new_emp_no)
    line.replaced_from_emp_no, line.emp_no = old, new_emp_no
    line.name_snap, line.dept_cd_snap, line.dept_name_snap = sn["name"], sn["dept_cd"], sn["dept_name"]
    line.grade_name_snap, line.duty_name_snap, line.blocked_reason = sn["grade"], sn["duty"], None
    if was_turn:
        line.arrived_at = t
    doc.badge = calc_badge(s, doc, lines)
    doc.row_ver += 1
    s.flush()
    log_action(s, doc, "결재선변경", actor_emp_no=me, line=line, comment=reason,
               detail={"line_no": line_no, "old": old, "new": new_emp_no, "reason": reason,
                       "items": [i["code"] for i in lv["items"]]})
    if was_turn:
        notify_request(s, doc, line, lines)
    notify_line_change(s, doc, line, old, new_emp_no, me, reason)
    return {"doc_id": doc.doc_id, "line_no": line_no, "row_ver": doc.row_ver, "warnings": [i for i in lv["items"] if i["level"] != "막음"]}
