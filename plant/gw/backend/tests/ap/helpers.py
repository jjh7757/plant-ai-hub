"""ap 시험 공용: 사람 사번(개요 10.1절), 문서 만들기 도우미."""

from __future__ import annotations

from decimal import Decimal

from gw.core import user_of_emp
from gw.modules.al.services import line_suggest
from gw.modules.ap.drafts import draft_save, doc_create_from_draft
from gw.modules.ap.submit import ap_submit
from gw.modules.fm.body import erp_hash
from gw.modules.ap.models import ApDoc, ApLine
from sqlalchemy import select

KANG, BAE, JUNG, LIM, NOH, JO, KIM, LEE, HWANG, YUN, SEO = (
    "050001", "070002", "080003", "090011", "100009", "140019", "150012", "200031", "220018", "110008", "120015")
PJT = "HRS-260302-001"


def uid(s, emp: str) -> int:
    return user_of_emp(emp, session=s)


def free_body(text="본문") -> dict:
    return {"tpl_cd": "TPL_DRAFT", "tpl_rev": 1, "parts": [{"part_no": 2, "kind": "자유 본문", "html": f"<p>{text}</p>"}]}


def erp_body(title="ERP") -> dict:
    return {"tpl_cd": None, "parts": [
        {"part_no": 1, "kind": "머리표", "src": "ERP", "items": [{"key": "no", "label": "번호", "value": title}]},
        {"part_no": 2, "kind": "명세표", "src": "ERP", "cols": [{"key": "a", "label": "항목", "type": "글"}], "rows": []}]}


def steps_lines(sug: dict) -> dict:
    return {"approvals": [{"order": x["order"], "line_kind": x["line_kind"], "emp_no": x["emp_no"]} for x in sug["steps"]],
            "receivers": [], "viewers": []}


def gen_draft(s, emp: str, *, title="기안서 시험", lines=None, form="GEN_DRAFT") -> dict:
    """일반 양식(기안서) 임시저장. 결재선은 추천 그대로."""
    sug = line_suggest(form, emp, None, None, None, {"sec_grade": "사내"}, None, session=s)
    r = draft_save(uid(s, emp), {"form_seq": _form(s, form), "title": title, "body": free_body(),
                                 "lines": lines or steps_lines(sug)}, session=s)
    return r


def _form(s, cd):
    from gw.modules.fm.services import form_get
    return form_get(cd, session=s)["form_seq"]


def erp_draft(ex, s, seq: int, emp: str, form_cd: str, *, amount, title, pjt=None, pm=None, grade="대외비", dept=None):
    from gw.modules.fm.services import form_get
    f = form_get(form_cd, session=s)
    body = erp_body(title)
    sug = line_suggest(form_cd, emp, dept, Decimal(amount), pjt, {"pjt_pm_emp_no": pm, "sec_grade": grade}, None, session=s)
    ex.drafts[seq] = {"draft_seq": seq, "status": "작성중", "drafter_emp_no": emp, "form_cd": form_cd, "title": title, "body": body,
                      "body_hash": erp_hash(body), "amount": Decimal(amount), "pjt_no": pjt, "pjt_pm_emp_no": pm,
                      "sec_grade": grade, "data_origin": "자사", "draft_dept_cd": dept, "attach_group_seq": None, "suggested": sug}
    return doc_create_from_draft(seq, uid(s, emp), session=s)


def submit(s, doc_seq: int, emp: str, comment="상신합니다. 재가 바랍니다.") -> dict:
    d = s.get(ApDoc, doc_seq)
    return ap_submit(doc_seq, uid(s, emp), comment, d.row_ver, session=s)


def rv(s, doc_id: str) -> int:
    return s.scalars(select(ApDoc).where(ApDoc.doc_id == doc_id)).one().row_ver


def doc_of(s, doc_id: str) -> ApDoc:
    return s.scalars(select(ApDoc).where(ApDoc.doc_id == doc_id)).one()


def lines(s, doc_seq: int) -> list[ApLine]:
    return list(s.scalars(select(ApLine).where(ApLine.doc_seq == doc_seq).order_by(ApLine.line_no)))


def act(s, doc_id: str, action: str, emp: str, comment=None, opinion=None, row_ver=None):
    from gw.modules.ap.actions import ap_act
    return ap_act(doc_id, action, uid(s, emp), comment, opinion, row_ver if row_ver is not None else rv(s, doc_id), session=s)


def line_states(s, doc_seq: int) -> list[tuple[int, str]]:
    from gw.core import code_name
    return [(l.line_no, code_name(l.status, session=s)) for l in lines(s, doc_seq)]


def status(s, doc_id: str):
    from gw.core import code_name
    d = doc_of(s, doc_id)
    return code_name(d.status, session=s), (code_name(d.badge, session=s) if d.badge else None)


def logs(s, doc_seq: int):
    from gw.core import code_name
    from gw.modules.ap.models import ApActionLog
    return [(code_name(r.action, session=s), r.actor_emp_no, r.line_no, r.reg_rev, r.reg_row_no)
            for r in s.scalars(select(ApActionLog).where(ApActionLog.doc_seq == doc_seq).order_by(ApActionLog.act_seq))]


def events(ex):
    return [e[1] for e in ex.emitted]
