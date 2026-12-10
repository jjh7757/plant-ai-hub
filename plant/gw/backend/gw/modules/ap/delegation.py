"""대결 (그룹웨어 03 7.4절). 02가 부재가 시작·끝날 때 부르는 `ap_on_absence_change`.
대결자의 결재할 문서는 저장하지 않고 매번 `delegate_of`로 계산한다(결재함은 다음 에이전트의 몫)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from gw.core import nt_close
from gw.modules.al.services import delegate_of, delegate_problem

from .models import ApDoc, ApLine
from .notify import base_params, put, request_rule, notify_request, uid
from .util import C, LS_COOP_TURN, LS_HOLD, LS_TURN, N, S, SYSTEM, lines_of, log_action, req_key, snap_of, today, ST_RUN


def _waiting(s: Session, emp_no: str) -> list[tuple[ApDoc, ApLine]]:
    run = C("3501", ST_RUN, s)
    st = [C("3503", n, s) for n in (LS_TURN, LS_COOP_TURN, LS_HOLD)]
    q = (select(ApDoc, ApLine).join(ApLine, (ApLine.doc_seq == ApDoc.doc_seq) & (ApLine.line_no == ApDoc.current_line_no))
         .where(ApDoc.status == run, ApLine.emp_no == emp_no, ApLine.status.in_(st)).order_by(ApDoc.doc_seq))
    return [(d, ln) for d, ln in s.execute(q)]


def ap_on_absence_change(emp_no: str, kind: str, absence: dict[str, Any], *, session: Session | None = None) -> dict:
    """`시작`: 그 사람이 차례인 진행 문서마다 대결자에게 결재요청을 넣는다(원 결재자 것은 닫지 않는다). `끝남`: 그 부재로 대결자에게 넣은
    결재요청을 닫고 원 결재자에게 다시 넣고 처리 이력 `대결되돌림`(`SYSTEM`)을 남긴다(대결자가 보류한 칸은 보류 그대로). 돌려주는 값 `{moved, notified}`."""
    s = S(session)
    moved = notified = 0
    for doc, line in _waiting(s, emp_no):
        if kind == "시작":
            d = delegate_of(emp_no, today(), doc.sec_grade, doc.drafter_emp_no, session=s)
            if d["none"]:
                if d["why"] != "부재 아님" and d.get("absence_seq"):
                    delegate_problem(d["absence_seq"], doc.doc_id, d["why"], session=s)
                continue
            sn = snap_of(s, emp_no)
            orig = f"{sn['name']} {sn['grade']} (부재 {d['from_date']:%Y-%m-%d} ~ {d['to_date']:%m-%d})"
            rule = request_rule(s, line)
            n = put(s, rule, [(uid(s, d["delegate_emp_no"]), "대결자")], doc, {**base_params(s, doc), "orig_line": orig},
                    req_key(doc, line.line_no))
            moved += 1
            notified += n
        elif kind == "끝남":
            dg = absence.get("delegate_emp_no")
            if dg:
                nt_close(request_rule(s, line), req_key(doc, line.line_no), uid(s, dg), session=s)
            lines = lines_of(s, doc.doc_seq)
            notified += notify_request(s, doc, line, lines)["notified"]
            log_action(s, doc, "대결되돌림", actor_emp_no=SYSTEM, line=line, orig_emp_no=emp_no,
                       absence_seq=absence.get("absence_seq"))
            moved += 1
    return {"moved": moved, "notified": notified}
