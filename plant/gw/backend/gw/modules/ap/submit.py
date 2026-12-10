"""상신 트랜잭션 `ap_submit` (그룹웨어 03 7.2절). 아래 열세 단계가 한 트랜잭션이다. 막히면 아무것도 저장하지 않고(예외로 되돌린다)
이유 목록을 돌려준다(`Invalid.extra["items"]`: 결재선이면 `line_validate`의 막음 항목, 본문이면 `form_body_check`의 오류)."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, FieldError, Forbidden, Invalid

from gw.core import attach_raise_grade, emp_can_draft, emp_get, emp_of_user, grade_level, grade_max, next_no
from gw.modules.al.services import line_suggest, line_validate
from gw.modules.fm.services import form_body_check, form_get, form_list_for_draft

from . import hooks
from .drafts import _erp_reason_text, body_hash, body_text, lines_dict, refs_of, store_lines
from .models import ApDoc, ApDocBody, ApDocRel, ApFolder, ApFolderDoc, ApLine
from .notify import notify_ref, notify_request
from .util import (
    C, KIND_APPR, KIND_COOP, LS_COOP_TURN, LS_DRAFTER, LS_TURN, N, S, ST_DRAFT, ST_RUN, calc_badge, comment_max, drafter_label,
    get_doc, lines_of, log_action, now, recv_of, snap_of, today,
)


def _invalid(msg: str, items: list[dict] | None = None, field: str = "head") -> Invalid:
    errs = [FieldError(field, None, None, i.get("message", msg)) for i in (items or [])]
    return Invalid(msg, errs, items=items or [])


def ap_submit(doc_seq: int, user_seq: int, comment: str | None, row_ver: int, *, session: Session | None = None) -> dict:
    """`ap_submit(doc_seq, user_seq, comment, row_ver)` → `{doc_seq, doc_id, status, badge, row_ver, diff, warnings}`.

    오류: 상태·판이 맞지 않으면 `Conflict`(409), 기안자 아님 `Forbidden`, 그 밖의 막음(양식·본문·등급·결재선·연동 작성 건)은 `Invalid`."""
    s = S(session)
    # 1. 갱신 잠금으로 읽고 판을 견준다
    doc = get_doc(s, doc_seq, lock=True)
    if doc.status != C("3501", ST_DRAFT, s):
        raise Conflict("임시저장 문서만 상신할 수 있습니다. 이미 상신되었거나 끝난 문서입니다.")
    if row_ver is None or row_ver != doc.row_ver:
        raise Conflict("다른 창에서 이미 저장하거나 상신한 문서입니다. 문서를 다시 엽니다.")
    emp = emp_of_user(user_seq, session=s)
    if emp is None or emp != doc.drafter_emp_no:
        raise Forbidden("기안자 본인만 상신할 수 있습니다.")
    comment = (comment or "").strip() or None
    if comment and len(comment) > comment_max(s):
        raise Invalid(f"의견은 {comment_max(s)}자까지입니다.")
    # 2. 기안자 판정
    r = emp_can_draft(emp, today(), session=s)
    if not r["ok"]:
        raise Invalid(f"기안할 수 없습니다({r['reason']}).")
    t = now()
    erp = doc.origin_kind == C("3511", "연동", s)
    f = form_get(doc.form_seq, session=s)
    # 3. 양식
    d: dict[str, Any] | None = None
    if erp:
        c = hooks.call_ex("ex_draft_check", doc.draft_seq, user_seq)
        if not c.get("ok"):
            raise Invalid(_erp_reason_text(c.get("reason")))
        d = hooks.call_ex("ex_draft_get", doc.draft_seq)
    elif f is None or not f["use_yn"] or doc.form_seq not in {x["form_seq"] for x in form_list_for_draft(user_seq, session=s)}:
        raise Invalid("이 양식은 더 쓸 수 없습니다. 복사해 다른 양식으로 옮기거나 지우십시오.")
    # 4. 본문(연동은 ERP 조각의 해시도)
    body = json.loads(s.get(ApDocBody, doc.doc_seq).body_json)
    chk = form_body_check(doc.form_seq, body, "상신", session=s)
    if not chk["ok"]:
        raise _invalid("본문에 문제가 있습니다: " + chk["errors"][0]["message"], chk["errors"], "body")
    if erp:
        if d is None or chk["erp_hash"] != d.get("body_hash"):
            raise Invalid("ERP 본문이 작성 건과 다릅니다. ERP에서 다시 [결재상신]하십시오.")
        amount = Decimal(str(d["amount"])) if d.get("amount") is not None else doc.amount
    else:
        amount = chk["amount"]
    # 5. 등급(첨부 묶음도 맞춘다), 참조문서
    if erp:
        doc.sec_grade = grade_max(d.get("sec_grade"), f["default_grade"], session=s)
    elif grade_level(doc.sec_grade, session=s) < grade_level(f["default_grade"], session=s):
        raise Invalid(f"등급이 양식 기본 등급({f['default_grade_name']})보다 낮습니다.")
    if doc.attach_group_seq:
        attach_raise_grade(doc.attach_group_seq, doc.sec_grade, session=s)
    warnings: list[dict] = []
    kept = refs_of(s, doc.doc_seq)
    gone = [x for x in kept if not hooks.view_ok(x, emp)]
    if gone:
        s.query(ApDocRel).filter(ApDocRel.from_doc_seq == doc.doc_seq, ApDocRel.to_doc_seq.in_(gone),
                                 ApDocRel.rel_kind == C("3509", "참조문서", s)).delete(synchronize_session=False)
        warnings.append({"level": "안내", "code": "참조문서 뺌", "message": f"볼 수 없게 된 참조문서 {len(gone)}건을 뺐습니다."})
    # 6. 결재선 검증(화면의 검증을 믿지 않는다, 02 4.2절)
    if not erp:
        doc.draft_dept_cd = (emp_get(emp, session=s) or {}).get("dept_cd") or doc.draft_dept_cd
    lines = lines_dict(s, doc.doc_seq)
    ctx = {"pjt_pm_emp_no": doc.pjt_pm_emp_no}
    sug = line_suggest(doc.form_seq, emp, doc.draft_dept_cd, amount, doc.pjt_no, {**ctx, "sec_grade": doc.sec_grade}, today(),
                       session=s)
    lv = line_validate(doc.form_seq, emp, doc.draft_dept_cd, amount, doc.sec_grade, doc.pjt_no, ctx, lines, sug, today(), "작성",
                       session=s)
    if not lv["ok"]:
        blocks = [i for i in lv["items"] if i["level"] == "막음"]
        raise _invalid("결재선에 문제가 있습니다: " + blocks[0]["message"], blocks, "lines")
    # 7. 결재 문서 ID
    doc.doc_id = next_no("AP_DOC_ID", today(), session=s)
    # 8. 결재선 저장(기안 칸과 칸마다 사본·추천 표시), 수신·열람, 문서의 상신 때 값
    by_emp = {x["emp_no"]: x for x in sug["steps"] if x["emp_no"]}
    appr = []
    for a in lv["normalized"]["approvals"]:
        st = by_emp.get(a["emp_no"])
        appr.append({"order": a["order"], "line_kind": a["line_kind"], "emp_no": a["emp_no"],
                     "rule_step_no": st["rule_step_no"] if st else None, "fixed_yn": bool(st and st["fixed_yn"]),
                     "final_auth_yn": bool(st and st["final_auth_yn"]), "added_yn": st is None})
    store_lines(s, doc, {"approvals": appr, "receivers": lv["normalized"]["receivers"], "viewers": lv["normalized"]["viewers"]})
    sn = snap_of(s, emp)
    s.add(ApLine(doc_seq=doc.doc_seq, line_no=0, line_kind=C("2506", "기안", s), emp_no=emp, name_snap=sn["name"],
                 dept_cd_snap=sn["dept_cd"], dept_name_snap=sn["dept_name"], grade_name_snap=sn["grade"],
                 duty_name_snap=sn["duty"], status=C("3503", LS_DRAFTER, s), arrived_at=t, acted_at=t, actor_emp_no=emp,
                 comment=comment, acting_yn=False, fixed_yn=False, final_auth_yn=False, added_yn=False,
                 action=C("3504", "상신", s)))
    s.flush()
    cur = s.get(ApDocBody, doc.doc_seq)
    cur.body_json, cur.body_hash, cur.erp_body_hash = body_text(chk["body"]), body_hash(chk["body"]), chk["erp_hash"] if erp else None
    doc.rule_seq, doc.reg_rev, doc.reg_row_no = lv["rule_seq"], lv["reg_rev"], lv["reg_row_no"]
    doc.amount = amount
    doc.line_diff_cnt = len(lv["diff"])
    doc.line_diff_json = json.dumps([{"change": x["change"], "order": x["order"], "emp_no": x["emp_no"]} for x in lv["diff"]],
                                    ensure_ascii=False)[:2000] if lv["diff"] else None
    doc.drafter_label = drafter_label(s, emp, doc.draft_dept_cd if erp else None)
    # 9. 진행: 첫 칸이 차례
    doc.status = C("3501", ST_RUN, s)
    doc.submitted_at, doc.saved_at, doc.submit_comment = t, t, comment
    all_lines = lines_of(s, doc.doc_seq)
    first = next(ln for ln in all_lines if ln.line_no == 1)
    first.status = C("3503", LS_COOP_TURN if N(first.line_kind, s) == KIND_COOP else LS_TURN, s)
    first.arrived_at = t
    doc.current_line_no = 1
    doc.badge = calc_badge(s, doc, all_lines)
    doc.row_ver += 1
    s.flush()
    # 10. 처리 이력 상신
    log_action(s, doc, "상신", actor_emp_no=emp, line=all_lines[0], comment=comment,
               detail={"lines": [{"no": ln.line_no, "kind": N(ln.line_kind, s), "emp_no": ln.emp_no} for ln in all_lines if ln.line_no],
                       "diff": len(lv["diff"]), "reg_rev": lv["reg_rev"]})
    # 11. 개인문서함 자동 담기
    for fo in s.scalars(select(ApFolder).where(ApFolder.owner_user_seq == user_seq)):
        if fo.auto_form_seqs and str(doc.form_seq) in [x.strip() for x in fo.auto_form_seqs.split(",")]:
            s.add(ApFolderDoc(folder_seq=fo.folder_seq, doc_seq=doc.doc_seq, added_kind=C("3514", "양식 자동", s), added_at=t))
    s.flush()
    # 12. 알림
    notify_request(s, doc, first, all_lines)
    notify_ref(s, doc, [r.emp_no for r in recv_of(s, doc.doc_seq) if r.recv_kind == C("2506", "열람", s) and r.emp_no])
    # 13. 04에 알린다(연동이면 04가 IF-GW-03을 쌓고 작성 건을 닫는다. 실패하면 예외로 전체를 되돌린다)
    hooks.call_ex("ex_emit", doc.doc_seq, "상신", emp, comment,
                  {"line_no": 0, "line_kind": KIND_DRAFTER_NAME, "acting_yn": False, "orig_emp_no": None, "acted_at": t,
                   "doc_id": doc.doc_id, "drafter_emp_no": emp, "draft_dept_cd": doc.draft_dept_cd, "submitted_at": t})
    return {"doc_seq": doc.doc_seq, "doc_id": doc.doc_id, "status": ST_RUN, "badge": N(doc.badge, s), "row_ver": doc.row_ver,
            "diff": lv["diff"], "warnings": warnings + [i for i in lv["items"] if i["level"] != "막음"]}


KIND_DRAFTER_NAME = "기안"
