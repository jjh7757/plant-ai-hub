"""작성·임시저장·복사·연동 작성 (그룹웨어 03 7.1절).

처리 함수는 "누가"(`user_seq`)를 반드시 받고 권한 판정을 함수 안에서 한다. 커밋하지 않는다.

## 임시저장의 결재선이 저장되는 모양 (7.1절 "임시저장")
결재선은 검증하지 않고 그대로 둔다. 상신 전이라 `ap_line`·`ap_recv`를 그대로 쓴다.
- `ap_line`: 순번 1부터 결재·협조 칸(`line_kind` 2506, `emp_no`, 칸 상태 `대기`). 기안 칸(0번)은 상신 때 만든다.
  비어 있는 칸(`기안자가 고름`)은 `emp_no` = `""`로 둔다. 상신 때 `line_validate`가 `결재자 고르기`로 막는다.
- `ap_recv`: 수신(`recv_kind` 수신)·열람 줄. 사원이면 `emp_no`, 부서면 `dept_cd`(수신만).
- 참조문서는 `ap_doc_rel`(`from_doc_seq` = 이 임시저장, 관계 `참조문서`).
"""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from gw.core import (
    attach_copy, attach_delete, attach_list, attach_raise_grade, code_name, dept_get, emp_can_draft, emp_get, emp_label,
    emp_of_user, grade_level, grade_max,
)
from gw.modules.al.services import line_suggest
from gw.modules.fm.body import erp_hash
from gw.modules.fm.models import FmBodyTpl
from gw.modules.fm.services import form_body_check, form_get, form_list_for_draft, form_title_default

from . import hooks
from .models import ApDoc, ApDocBody, ApDocRel, ApFolderDoc, ApLine, ApRecv
from .util import (
    C, KIND_APPR, KIND_COOP, KIND_RECV, KIND_VIEW, LS_WAIT, N, S, ST_DONE, ST_DRAFT, ST_RECALL, ST_REJECT, drafter_label, comment_defaults, get_doc,
    get_doc_by_id, lines_of, now, recv_of, snap_of, today,
)

MAX_REFS = 10


def body_text(body: dict) -> str:
    return json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def body_hash(body: dict) -> str:
    return sha256(body_text(body).encode("utf-8")).hexdigest()


def _kname(v: Any, s: Session) -> str | None:
    if v is None:
        return None
    v = str(v)
    return code_name(v, session=s) if len(v) == 7 and v.isdigit() else v


def _drafter(s: Session, user_seq: int, *, check_draft: bool = True) -> str:
    emp = emp_of_user(user_seq, session=s)
    if emp is None:
        raise Forbidden("사원 계정이 아닙니다.")
    if check_draft:
        r = emp_can_draft(emp, today(), session=s)
        if not r["ok"]:
            raise Forbidden(f"기안할 수 없습니다({r['reason']}).")
    return emp


def _must_form(s: Session, form: int | str) -> dict:
    f = form_get(form, session=s)
    if f is None:
        raise NotFound("양식을 찾을 수 없습니다.")
    return f


def _tpl_seq_for(s: Session, f: dict, body: dict) -> tuple[int, int]:
    """본문이 가리키는 틀 판의 (tpl_seq, tpl_rev). 판이 오른 뒤에는 옛 판으로 그린다(02 `form_body_check` 1번)."""
    tpl = f["tpl"]
    rev = body.get("tpl_rev") if isinstance(body, dict) else None
    if rev in (None, tpl["tpl_rev"]):
        return tpl["tpl_seq"], tpl["tpl_rev"]
    from sqlalchemy import select as _sel

    old = s.scalars(_sel(FmBodyTpl).where(FmBodyTpl.tpl_cd == tpl["tpl_cd"], FmBodyTpl.tpl_rev == rev)).first()
    return (old.tpl_seq, old.tpl_rev) if old is not None else (tpl["tpl_seq"], tpl["tpl_rev"])


def _grade(s: Session, v: Any, default: Any) -> str:
    from gw.modules.sy.services import _grade_code

    g = _grade_code(v, s) if v not in (None, "") else None
    return g or _grade_code(default, s)


# ---------------------------------------------------------------- 결재선 저장·읽기 (임시저장 모양)


def store_lines(s: Session, doc: ApDoc, lines: dict | None) -> None:
    """임시저장의 결재선·수신·열람을 통째로 바꾼다. 검증하지 않는다(7.1절)."""
    lines = lines or {}
    for ln in lines_of(s, doc.doc_seq):
        s.delete(ln)
    for r in recv_of(s, doc.doc_seq):
        s.delete(r)
    s.flush()
    approvals = sorted(lines.get("approvals") or [], key=lambda a: a.get("order") or 0)
    wait = C("3503", LS_WAIT, s)
    for i, a in enumerate(approvals, start=1):
        kn = _kname(a.get("line_kind"), s)
        if kn not in (KIND_APPR, KIND_COOP):
            raise Invalid(f"결재·협조 칸의 구분이 아닙니다: {kn}")
        emp = a.get("emp_no") or ""
        sn = snap_of(s, emp) if emp else {"name": "", "dept_cd": "", "dept_name": "", "grade": "", "duty": ""}
        s.add(ApLine(doc_seq=doc.doc_seq, line_no=i, line_kind=C("2506", kn, s), emp_no=emp, name_snap=sn["name"],
                     dept_cd_snap=sn["dept_cd"], dept_name_snap=sn["dept_name"], grade_name_snap=sn["grade"],
                     duty_name_snap=sn["duty"], status=wait, rule_step_no=a.get("rule_step_no"),
                     fixed_yn=bool(a.get("fixed_yn")), final_auth_yn=bool(a.get("final_auth_yn")),
                     added_yn=bool(a.get("added_yn")), acting_yn=False))
    for kind_name, key in ((KIND_RECV, "receivers"), (KIND_VIEW, "viewers")):
        for j, r in enumerate(lines.get(key) or [], start=1):
            dept = r.get("dept_cd") or None
            emp = r.get("emp_no") or None
            if kind_name == KIND_VIEW and dept and not emp:
                raise Invalid("열람에는 부서를 넣을 수 없습니다(사람만).")
            if not emp and not dept:
                raise Invalid("수신·열람의 사람 또는 부서가 비어 있습니다.")
            if emp:
                label = emp_label(emp, "dept", session=s)
            else:
                d = dept_get(dept, session=s)
                label = d["dept_name"] if d else dept
            s.add(ApRecv(doc_seq=doc.doc_seq, recv_kind=C("2506", kind_name, s),
                         target_kind=C("2516", "사원" if emp else "부서", s), emp_no=emp, dept_cd=None if emp else dept,
                         label_snap=label[:100], sort_no=j))
    s.flush()


def lines_dict(s: Session, doc_seq: int) -> dict:
    """저장된 결재선을 `line_validate`가 받는 모양으로 돌려준다."""
    approvals = []
    for ln in lines_of(s, doc_seq):
        if ln.line_no == 0:
            continue
        approvals.append({"order": ln.line_no, "line_kind": N(ln.line_kind, s), "emp_no": ln.emp_no or None,
                          "rule_step_no": ln.rule_step_no, "fixed_yn": bool(ln.fixed_yn),
                          "final_auth_yn": bool(ln.final_auth_yn), "added_yn": bool(ln.added_yn)})
    receivers, viewers = [], []
    recv_kind, view_kind = C("2506", KIND_RECV, s), C("2506", KIND_VIEW, s)
    for r in recv_of(s, doc_seq):
        if r.recv_kind == recv_kind:
            receivers.append({"kind": N(r.target_kind, s), "emp_no": r.emp_no, "dept_cd": r.dept_cd})
        elif r.recv_kind == view_kind:
            viewers.append({"emp_no": r.emp_no})
    return {"approvals": approvals, "receivers": receivers, "viewers": viewers}


def _store_refs(s: Session, doc: ApDoc, refs: list[int] | None, emp_no: str) -> None:
    from . import hooks as _h

    if refs is None:
        return
    seen: list[int] = []
    for r in refs:
        if r not in seen:
            seen.append(r)
    if len(seen) > MAX_REFS:
        raise Invalid(f"참조문서는 최대 {MAX_REFS}건입니다.")
    kind = C("3509", "참조문서", s)
    for to in seen:
        t = s.get(ApDoc, to)
        if t is None or t.doc_id is None or to == doc.doc_seq:
            raise Invalid("참조할 수 없는 문서입니다.")
        if not _h.view_ok(to, emp_no):
            raise Invalid("볼 수 없는 문서는 참조할 수 없습니다.")
    s.execute(delete(ApDocRel).where(ApDocRel.from_doc_seq == doc.doc_seq, ApDocRel.rel_kind == kind))
    s.flush()
    for to in seen:
        s.add(ApDocRel(from_doc_seq=doc.doc_seq, to_doc_seq=to, rel_kind=kind))
    s.flush()


def refs_of(s: Session, doc_seq: int) -> list[int]:
    kind = C("3509", "참조문서", s)
    return [r.to_doc_seq for r in s.scalars(select(ApDocRel).where(ApDocRel.from_doc_seq == doc_seq, ApDocRel.rel_kind == kind)
                                            .order_by(ApDocRel.rel_seq))]


# ---------------------------------------------------------------- 새 임시저장·저장 (7.1절 "일반 양식의 작성")


def _attach_ok(s: Session, gseq: Any, doc: ApDoc | None, user_seq: int) -> int:
    """본문이 준 `attach_group_seq`를 문서에 붙여도 되는지(7.1절 "첨부", 소유 확인). 되면 그 번호, 아니면 `Forbidden`.

    받는 묶음은 둘뿐이다: ① 그 문서의 것(문서가 이미 가진 묶음, 또는 `src_table` `ap_doc`이고 `src_seq`가 그 문서) ② 새 문서를 위해 이 기안자가
    방금 올린 것(담당 문서 `03`, `src_table` `ap_doc`, 아직 문서를 가리키지 않고(`src_seq` 없음) 만든 사람이 이 기안자이고 다른 문서가 쓰고 있지 않다).
    그 밖(남의 묶음, 다른 문서의 묶음, ERP 사본 묶음, 만든 사람을 알 수 없는 묶음)은 거절한다 — 더 막는 쪽. 묶음이 없는 번호도 같다(번호를 알려 주지 않는다)."""
    from gw.modules.sy.models import SyAttachGroup

    deny = Forbidden("이 첨부 묶음은 이 문서에 붙일 수 없습니다.")
    if isinstance(gseq, bool) or not isinstance(gseq, int):
        raise deny
    if doc is not None and doc.attach_group_seq == gseq:
        return gseq
    g = s.get(SyAttachGroup, gseq)
    if g is None or g.owner_doc != "03" or g.src_table != "ap_doc":
        raise deny
    other = s.scalar(select(ApDoc.doc_seq).where(ApDoc.attach_group_seq == gseq, ApDoc.doc_seq != (doc.doc_seq if doc is not None else 0)))
    if other is not None:
        raise deny
    if doc is not None and g.src_seq == doc.doc_seq:
        return gseq
    if not g.src_seq and g.created_by is not None and g.created_by == user_seq:
        return gseq
    raise deny


def draft_save(user_seq: int, data: dict, doc_seq: int | None = None, row_ver: int | None = None, *,
               session: Session | None = None) -> dict:
    """새 임시저장(`doc_seq` 없음) 또는 저장. `data`: `{form_seq, title, body, sec_grade, data_origin, pjt_no, pjt_pm_emp_no,
    lines{approvals, receivers, viewers}, refs[doc_seq], attach_group_seq}`(없는 키는 그대로 둔다).

    본문은 02 `form_body_check(…, '임시저장')`(필수 검사 생략)을 거친 것을 저장한다. 결재선은 검증하지 않고 둔다. 연동 임시저장(작성구분 `연동`)은
    양식·제목·본문·등급·출처를 바꿀 수 없다(결재선·수신·열람·참조문서·첨부만). 저장마다 `row_ver`가 오른다(상신과의 동시 처리 막기, 7.2절 1번).
    돌려주는 값: `{doc_seq, row_ver, saved_at}`."""
    s = S(session)
    emp = _drafter(s, user_seq)
    t = now()
    erp = False
    if doc_seq is None:
        f = _must_form(s, data.get("form_seq"))
        if f["form_kind"] != "일반":
            raise Invalid("연동 양식은 ERP에서 [결재상신]으로만 작성합니다.")
        if f["form_seq"] not in {x["form_seq"] for x in form_list_for_draft(user_seq, session=s)}:
            raise Invalid("이 양식은 쓸 수 없습니다.")
        e = emp_get(emp, session=s)
        body = data.get("body") or {"parts": []}
        chk = form_body_check(f["form_seq"], body, "임시저장", session=s)
        if not chk["ok"]:
            raise Invalid(chk["errors"][0]["message"], errors=None, items=chk["errors"])
        tpl_seq, tpl_rev = _tpl_seq_for(s, f, chk["body"])
        attach_seq = _attach_ok(s, data["attach_group_seq"], None, user_seq) if data.get("attach_group_seq") is not None else None
        title = data.get("title") or form_title_default(f["form_seq"], {"dept_name": e["dept_name"], "d": today()}, session=s)
        doc = ApDoc(status=C("3501", ST_DRAFT, s), origin_kind=C("3511", "일반", s), form_seq=f["form_seq"], form_name=f["form_name"],
                    doc_type=C("2502", "BASIC", s), tpl_seq=tpl_seq, tpl_rev=tpl_rev, title=title[:200], drafter_emp_no=emp,
                    drafter_user_seq=user_seq, draft_dept_cd=e["dept_cd"] or "", drafter_label=drafter_label(s, emp),
                    sec_grade=_grade(s, data.get("sec_grade"), f["default_grade"]),
                    data_origin=_grade_origin(s, data.get("data_origin")), pjt_no=data.get("pjt_no") or None,
                    pjt_pm_emp_no=data.get("pjt_pm_emp_no") or None, amount=chk["amount"],
                    attach_group_seq=attach_seq, line_diff_cnt=0, saved_at=t, row_ver=1)
        s.add(doc)
        s.flush()
        s.add(ApDocBody(doc_seq=doc.doc_seq, body_json=body_text(chk["body"]), body_hash=body_hash(chk["body"]),
                        erp_body_hash=None))
        s.flush()
        if "lines" in data:
            store_lines(s, doc, data.get("lines"))
        _store_refs(s, doc, data.get("refs"), emp)
        s.flush()
        return {"doc_seq": doc.doc_seq, "row_ver": doc.row_ver, "saved_at": doc.saved_at}
    doc = get_doc(s, doc_seq, lock=True)
    if doc.drafter_emp_no != emp:
        raise Forbidden("기안자 본인만 고칠 수 있습니다.")
    if doc.status != C("3501", ST_DRAFT, s):
        raise Conflict("임시저장 문서만 고칠 수 있습니다.")
    if row_ver is not None and row_ver != doc.row_ver:
        raise Conflict("다른 창에서 이미 저장하거나 상신한 문서입니다. 문서를 다시 엽니다.")
    erp = doc.origin_kind == C("3511", "연동", s)
    if erp:
        chk_erp = hooks.call_ex("ex_draft_check", doc.draft_seq, user_seq)
        if not chk_erp.get("ok"):
            raise Invalid(_erp_reason_text(chk_erp.get("reason")))
        for k in ("form_seq", "title", "sec_grade", "data_origin"):
            if k in data and data[k] not in (None, getattr(doc, k)):
                raise Invalid("연동 작성은 양식·제목·등급·출처를 바꿀 수 없습니다.")
        if data.get("body") is not None and body_text(data["body"]) != s.get(ApDocBody, doc.doc_seq).body_json:
            raise Invalid("연동 작성은 본문을 바꿀 수 없습니다.")
    else:
        f = _must_form(s, data.get("form_seq", doc.form_seq))
        if f["form_kind"] != "일반":
            raise Invalid("연동 양식으로 바꿀 수 없습니다.")
        if f["form_seq"] != doc.form_seq and f["form_seq"] not in {x["form_seq"] for x in form_list_for_draft(user_seq, session=s)}:
            raise Invalid("이 양식은 쓸 수 없습니다.")
        body = data["body"] if data.get("body") is not None else json.loads(s.get(ApDocBody, doc.doc_seq).body_json)
        chk = form_body_check(f["form_seq"], body, "임시저장", session=s)
        if not chk["ok"]:
            raise Invalid(chk["errors"][0]["message"], errors=None, items=chk["errors"])
        tpl_seq, tpl_rev = _tpl_seq_for(s, f, chk["body"])
        doc.form_seq, doc.form_name, doc.tpl_seq, doc.tpl_rev = f["form_seq"], f["form_name"], tpl_seq, tpl_rev
        if data.get("title"):
            doc.title = data["title"][:200]
        if data.get("sec_grade") not in (None, ""):
            new = _grade(s, data["sec_grade"], f["default_grade"])
            if grade_level(new, session=s) < grade_level(doc.sec_grade, session=s) and doc.attach_group_seq:
                raise Invalid("등급은 낮출 수 없습니다(첨부가 있는 문서).")
            doc.sec_grade = new
        if data.get("data_origin") not in (None, ""):
            doc.data_origin = _grade_origin(s, data["data_origin"])
        if "pjt_no" in data:
            doc.pjt_no = data["pjt_no"] or None
        if "pjt_pm_emp_no" in data:
            doc.pjt_pm_emp_no = data["pjt_pm_emp_no"] or None
        doc.amount = chk["amount"]
        cur = s.get(ApDocBody, doc.doc_seq)
        cur.body_json, cur.body_hash = body_text(chk["body"]), body_hash(chk["body"])
    if data.get("attach_group_seq") is not None:
        doc.attach_group_seq = _attach_ok(s, data["attach_group_seq"], doc, user_seq)
    if doc.attach_group_seq:
        attach_raise_grade(doc.attach_group_seq, doc.sec_grade, session=s)  # 문서 등급을 올리면 묶음도 올린다(내리지 못한다)
    if "lines" in data:
        store_lines(s, doc, data.get("lines"))
    _store_refs(s, doc, data.get("refs"), emp)
    doc.saved_at = t
    doc.row_ver += 1
    s.flush()
    return {"doc_seq": doc.doc_seq, "row_ver": doc.row_ver, "saved_at": doc.saved_at}


def _grade_origin(s: Session, v: Any) -> str:
    if v in (None, ""):
        return C("1509", "자사", s)
    v = str(v)
    return v if (len(v) == 7 and v.isdigit()) else C("1509", v, s)


def _erp_reason_text(reason: str | None) -> str:
    return {"만료": "작성 유효 시각이 지났습니다. ERP에서 다시 [결재상신]하십시오.",
            "취소": "이 작성 건은 취소되었습니다. ERP에서 다시 [결재상신]하십시오.",
            "이미 상신": "이미 상신된 작성 건입니다.", "다른 기안자": "작성 건의 기안자가 아닙니다.",
            "매핑 사용 안 함": "이 연동 문서는 지금 쓸 수 없습니다.", "첨부 받는 중": "첨부를 받는 중입니다. 잠시 뒤 다시 상신하십시오.",
            "첨부 실패": "첨부를 받지 못했습니다. ERP에서 다시 [결재상신]하십시오."}.get(reason or "", f"작성 건을 쓸 수 없습니다({reason}).")


def ref_docs_of(s: Session, doc: ApDoc, emp: str | None) -> list[dict]:
    """작성 화면의 참조문서 목록(03 5.3절 `참조문서`, 5.9절 ②). `refs`와 같은 순서. 지금 `emp`가 볼 수 있는 문서(7.6절 `ap_can_view`)만 제목·문서 ID를 싣고,
    볼 수 없는 문서는 `참조문서 (열람 권한 없음)`과 양식 이름표만 싣는다(제목·문서 ID·상태는 `None`). 없어진 문서는 건너뛴다.
    `{doc_seq, viewable, doc_id, doc_no, form_name, title, status, drafter_label, label}`."""
    from .relations import REF_LOCK_TEXT
    from .view import ap_can_view

    out = []
    for seq in refs_of(s, doc.doc_seq):
        t = s.get(ApDoc, seq)
        if t is None:
            continue
        if emp is not None and ap_can_view(t, emp, session=s)["ok"]:
            out.append({"doc_seq": seq, "viewable": True, "doc_id": t.doc_id, "doc_no": t.doc_no, "form_name": t.form_name,
                        "title": t.title, "status": N(t.status, s), "drafter_label": t.drafter_label, "label": t.title})
        else:
            out.append({"doc_seq": seq, "viewable": False, "doc_id": None, "doc_no": None, "form_name": t.form_name, "title": None,
                        "status": None, "drafter_label": None, "label": REF_LOCK_TEXT})
    return out


def _erp_strip(d: dict | None, deadline: Any) -> dict | None:
    """작성 화면 연동 띠가 보일 ERP 정보(03 5.3절·9.4절 `ex_draft_get`의 출력 중 본문·토큰을 뺀 것). 작성 건이 없으면 None."""
    if d is None:
        return None
    return {"draft_no": d.get("draft_no"), "status": d.get("status"), "doc_kind_cd": d.get("doc_kind_cd"),
            "doc_kind_name": d.get("doc_kind_name"), "erp_doc_no": d.get("erp_doc_no"), "appr_round": d.get("appr_round"),
            "amount": d.get("amount"), "expires_at": d.get("expires_at"), "submit_deadline": deadline or d.get("submit_deadline")}


def draft_get(doc_seq: int, user_seq: int, *, session: Session | None = None) -> dict:
    """임시저장 문서 한 건(이어 쓰기). 기안자 본인만(7.6절 2번과 같은 막음). 없는 문서와 남의 문서에 같은 NotFound."""
    s = S(session)
    doc = s.get(ApDoc, doc_seq)
    emp = emp_of_user(user_seq, session=s)
    if doc is None or doc.status != C("3501", ST_DRAFT, s) or doc.drafter_emp_no != emp:
        raise NotFound("문서를 찾을 수 없습니다.")
    b = s.get(ApDocBody, doc_seq)
    out = {"doc_seq": doc.doc_seq, "row_ver": doc.row_ver, "origin_kind": N(doc.origin_kind, s), "draft_seq": doc.draft_seq,
           "form_seq": doc.form_seq, "form_name": doc.form_name, "title": doc.title, "sec_grade": doc.sec_grade,
           "data_origin": doc.data_origin, "pjt_no": doc.pjt_no, "pjt_pm_emp_no": doc.pjt_pm_emp_no, "amount": doc.amount,
           "attach_group_seq": doc.attach_group_seq, "saved_at": doc.saved_at, "body": json.loads(b.body_json),
           "lines": lines_dict(s, doc_seq), "refs": refs_of(s, doc_seq), "attach": attach_list(doc.attach_group_seq, session=s),
           "usable": True, "unusable_reason": None, "erp": None, "comment_defaults": comment_defaults(s)}
    out["ref_docs"] = ref_docs_of(s, doc, emp)
    if out["origin_kind"] == "연동":
        c = hooks.call_ex("ex_draft_check", doc.draft_seq, user_seq)
        out["usable"], out["unusable_reason"] = bool(c.get("ok")), c.get("reason")
        out["submit_deadline"] = c.get("submit_deadline")
        out["erp"] = _erp_strip(hooks.call_ex("ex_draft_get", doc.draft_seq), c.get("submit_deadline"))
    else:
        f = form_get(doc.form_seq, session=s)
        ok = f is not None and f["use_yn"] and doc.form_seq in {x["form_seq"] for x in form_list_for_draft(user_seq, session=s)}
        out["usable"] = ok
        out["unusable_reason"] = None if ok else ("이 양식은 더 쓸 수 없습니다. 복사해 다른 양식으로 옮기거나 지우십시오")
    return out


def draft_delete(doc_seq: int, user_seq: int, *, session: Session | None = None) -> None:
    """임시저장 문서만, 기안자 본인만. 행을 지우고 기안자가 올린 파일은 01 `attach_delete`(삭제 표시)로 둔다(ERP 사본은 건드리지 않는다)."""
    s = S(session)
    doc = get_doc(s, doc_seq, lock=True)
    if doc.drafter_emp_no != emp_of_user(user_seq, session=s):
        raise Forbidden("기안자 본인만 지울 수 있습니다.")
    if doc.status != C("3501", ST_DRAFT, s) or doc.doc_id is not None:
        raise Conflict("임시저장 문서만 지울 수 있습니다.")
    delete_draft_rows(s, doc)


def delete_draft_rows(s: Session, doc: ApDoc) -> None:
    """행과 딸린 행을 지운다(`AP.DAILY`의 만료된 연동 임시저장 정리도 이 함수를 쓴다)."""
    if doc.attach_group_seq:
        for f in attach_list(doc.attach_group_seq, session=s):
            if f.get("src_kind_name") != "ERP사본":
                attach_delete(doc.attach_group_seq, f["serl"], "임시저장 삭제", session=s)
    seq = doc.doc_seq
    for model in (ApLine, ApRecv):
        s.execute(delete(model).where(model.doc_seq == seq))
    s.execute(delete(ApDocBody).where(ApDocBody.doc_seq == seq))
    s.execute(delete(ApDocRel).where((ApDocRel.from_doc_seq == seq) | (ApDocRel.to_doc_seq == seq)))
    s.execute(delete(ApFolderDoc).where(ApFolderDoc.doc_seq == seq))
    s.delete(doc)
    s.flush()


# ---------------------------------------------------------------- 복사하여 작성 (7.1절)


def draft_copy(doc_id: str, user_seq: int, *, session: Session | None = None) -> dict:
    """`복사하여 작성`: 기안자 본인, 02 `allow_copy` 양식(일반), 원본이 끝난 문서(완료·반려·회수)일 때. 새 임시저장 문서를 만든다.

    양식·제목("(복사) " 앞에 붙임)·본문·등급(원본 이상)·출처·프로젝트·수신·열람·참조문서를 옮기고, 첨부는 01 `attach_copy`, 결재선은 지금 날짜로
    `line_suggest`를 다시 부른다(원본 결재선은 옛 조직일 수 있다). `ap_doc_rel`(복사원본)과 `copy_from_doc_seq`를 남긴다.
    돌려주는 값 `{doc_seq, row_ver}`."""
    s = S(session)
    emp = _drafter(s, user_seq)
    src = get_doc_by_id(s, doc_id)
    if src.drafter_emp_no != emp:
        raise NotFound("문서를 찾을 수 없습니다.")  # 남의 문서는 있는지도 알려 주지 않는다
    ended = {C("3501", n, s) for n in (ST_DONE, ST_REJECT, ST_RECALL)}
    if src.status not in ended:
        raise Conflict("끝난 문서(완료·반려·회수)만 복사하여 작성할 수 있습니다.")
    f = _must_form(s, src.form_seq)
    if src.origin_kind == C("3511", "연동", s) or f["form_kind"] != "일반":
        raise Invalid("연동 양식은 복사하여 작성할 수 없습니다. ERP에서 고쳐 다시 [결재상신]하십시오.")
    if not f["allow_copy"]:
        raise Invalid("이 양식은 복사하여 작성할 수 없습니다.")
    if f["form_seq"] not in {x["form_seq"] for x in form_list_for_draft(user_seq, session=s)}:
        raise Invalid("이 양식은 더 쓸 수 없습니다.")
    e = emp_get(emp, session=s)
    body = json.loads(s.get(ApDocBody, src.doc_seq).body_json)
    chk = form_body_check(f["form_seq"], body, "임시저장", session=s)
    tpl_seq, tpl_rev = _tpl_seq_for(s, f, chk["body"] or body)
    doc = ApDoc(status=C("3501", ST_DRAFT, s), origin_kind=C("3511", "일반", s), form_seq=f["form_seq"], form_name=f["form_name"],
                doc_type=src.doc_type, tpl_seq=tpl_seq, tpl_rev=tpl_rev, title=f"(복사) {src.title}"[:200], drafter_emp_no=emp,
                drafter_user_seq=user_seq, draft_dept_cd=e["dept_cd"] or "", drafter_label=drafter_label(s, emp),
                sec_grade=grade_max(src.sec_grade, f["default_grade"], session=s), data_origin=src.data_origin,
                pjt_no=src.pjt_no, pjt_pm_emp_no=src.pjt_pm_emp_no, amount=chk["amount"] if chk["ok"] else src.amount,
                copy_from_doc_seq=src.doc_seq, line_diff_cnt=0, saved_at=now(), row_ver=1)
    s.add(doc)
    s.flush()
    out_body = chk["body"] if chk["ok"] else body
    s.add(ApDocBody(doc_seq=doc.doc_seq, body_json=body_text(out_body), body_hash=body_hash(out_body)))
    if src.attach_group_seq:
        doc.attach_group_seq = attach_copy(src.attach_group_seq, "03", "ap_doc", doc.doc_seq, session=s)
    sug = line_suggest(f["form_seq"], emp, doc.draft_dept_cd, doc.amount, doc.pjt_no,
                       {"pjt_pm_emp_no": doc.pjt_pm_emp_no, "sec_grade": doc.sec_grade}, today(), session=s)
    old = lines_dict(s, src.doc_seq)
    store_lines(s, doc, {"approvals": [{"order": x["order"], "line_kind": x["line_kind"], "emp_no": x["emp_no"],
                                        "rule_step_no": x["rule_step_no"], "fixed_yn": x["fixed_yn"],
                                        "final_auth_yn": x["final_auth_yn"]} for x in sug["steps"]],
                         "receivers": old["receivers"], "viewers": old["viewers"]})
    refs = [r for r in refs_of(s, src.doc_seq) if hooks.view_ok(r, emp)]
    _store_refs(s, doc, refs, emp)
    s.add(ApDocRel(from_doc_seq=doc.doc_seq, to_doc_seq=src.doc_seq, rel_kind=C("3509", "복사원본", s)))
    s.flush()
    return {"doc_seq": doc.doc_seq, "row_ver": doc.row_ver}


# ---------------------------------------------------------------- 연동 작성 (7.1절 "ERP 연동 작성 건으로 여는 경우", 9.2절)


def doc_create_from_draft(draft_seq: int, user_seq: int, *, session: Session | None = None) -> dict:
    """04가 작성 화면 주소를 열 때(기안자 본인임을 확인한 뒤) 부른다. 04 `ex_draft_get(draft_seq)`로 읽은 작성 건을 담은 `임시저장`(연동) 문서를
    만든다(양식·제목·본문·금액·프로젝트번호·PM·등급 = `grade_max(ERP 등급, 양식 기본 등급)`·출처·기안 부서·첨부 묶음·추천 결재선).
    같은 `draft_seq`로 다시 부르면 새로 만들지 않고 있는 문서를 돌려준다. `user_seq` ≠ 작성 건의 기안자이면 `Forbidden`.
    돌려주는 값 `{doc_seq, compose_url, created}`."""
    s = S(session)
    emp = emp_of_user(user_seq, session=s)
    exist = s.scalars(select(ApDoc).where(ApDoc.draft_seq == draft_seq)).first()
    d = hooks.call_ex("ex_draft_get", draft_seq)
    if d is None:
        raise NotFound("작성 건을 찾을 수 없습니다.")
    if emp is None or emp != d["drafter_emp_no"]:
        raise Forbidden("작성 건의 기안자 본인만 열 수 있습니다.")
    if exist is not None:
        return {"doc_seq": exist.doc_seq, "compose_url": f"/approval/compose/{exist.doc_seq}", "created": False}
    if d.get("status") in ("만료", "취소", "상신됨"):
        raise Conflict(_erp_reason_text("이미 상신" if d.get("status") == "상신됨" else d.get("status")))
    f = _must_form(s, d["form_cd"])
    if f["form_kind"] != "연동":
        raise Invalid("연동 양식이 아닙니다.")
    body = d["body"]
    tpl_seq, tpl_rev = _tpl_seq_for(s, f, body)
    dept = d.get("draft_dept_cd") or (emp_get(emp, session=s) or {}).get("dept_cd") or ""
    doc = ApDoc(status=C("3501", ST_DRAFT, s), origin_kind=C("3511", "연동", s), draft_seq=draft_seq, form_seq=f["form_seq"],
                form_name=f["form_name"], doc_type=C("2502", "BASIC", s), tpl_seq=tpl_seq, tpl_rev=tpl_rev,
                title=str(d["title"])[:200], drafter_emp_no=emp, drafter_user_seq=user_seq, draft_dept_cd=dept,
                drafter_label=drafter_label(s, emp, dept), sec_grade=grade_max(d.get("sec_grade"), f["default_grade"], session=s),
                data_origin=_grade_origin(s, d.get("data_origin")), pjt_no=d.get("pjt_no") or None,
                pjt_pm_emp_no=d.get("pjt_pm_emp_no") or None,
                amount=Decimal(str(d["amount"])) if d.get("amount") is not None else None,
                attach_group_seq=d.get("attach_group_seq"), line_diff_cnt=0, saved_at=now(), row_ver=1)
    s.add(doc)
    s.flush()
    s.add(ApDocBody(doc_seq=doc.doc_seq, body_json=body_text(body), body_hash=body_hash(body), erp_body_hash=erp_hash(body)))
    sug = d.get("suggested") or {}
    store_lines(s, doc, {"approvals": [{"order": x["order"], "line_kind": x["line_kind"], "emp_no": x["emp_no"],
                                        "rule_step_no": x.get("rule_step_no"), "fixed_yn": x.get("fixed_yn"),
                                        "final_auth_yn": x.get("final_auth_yn")} for x in sug.get("steps", [])],
                         "receivers": [{"kind": r.get("kind"), "emp_no": r.get("emp_no"), "dept_cd": r.get("dept_cd")}
                                       for r in sug.get("receivers", [])],
                         "viewers": [{"emp_no": v.get("emp_no")} for v in sug.get("viewers", [])]})
    s.flush()
    return {"doc_seq": doc.doc_seq, "compose_url": f"/approval/compose/{doc.doc_seq}", "created": True}
