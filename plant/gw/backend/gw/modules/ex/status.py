"""결재상태 조회 응답 `answer_status`(IF-GW-05)와 03이 읽는 `ex_source_of`·`ex_rounds_of` (그룹웨어 04 7.8절, 4.7절, 9.3절).

ERP `sy/appr.py`의 `status`가 응답에서 읽는 이름(`header.appr_doc_no`, `lines[].step·kind·name·acting_name·dept·status·handled_at·comment`, `view_url`)과
설계서 7.8절의 이름(`dept_name`, `acted_at`, `acting{emp_no, name}`)이 다르다. 계약은 지우지 않고 더하는 것만 허용되므로 **둘 다 싣는다**(보고).
시각은 초 단위 한국 표준시 ISO 문자열(`+09:00`). 본문·첨부는 보내지 않는다. 통제기술 문서의 의견은 03 `doc_line_get(for_erp=True)`가 비운다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code_name
from plant_common.errors import Invalid, NotFound

from gw.core import SyncResult

from ..ap.services import doc_get, doc_line_get, doc_view_url
from .mapping import map_by_kind
from .models import ExDraft, ExLink
from .results import ex_result_of
from .util import ST_DOING, iso_kst, S


# ---------------------------------------------------------------- 03이 읽는 처리


def ex_source_of(doc_seq: int, *, session: Session | None = None) -> dict | None:
    """9.3절: `{doc_kind_cd, doc_kind_name, erp_doc_no, appr_round, draft_seq, erp_title}` 또는 None. 임시저장(연동) 문서도 작성 건으로 돌려준다."""
    s = S(session)
    link = s.scalars(select(ExLink).where(ExLink.doc_seq == doc_seq)).first()
    d = s.get(ExDraft, link.draft_seq) if link else s.scalars(select(ExDraft).where(ExDraft.doc_seq == doc_seq)).first()
    if link is None and d is None:
        return None
    kind = link.doc_kind_cd if link else d.doc_kind_cd
    m = map_by_kind(kind, session=s) or {}
    return {"doc_kind_cd": kind, "doc_kind_name": m.get("doc_kind_name") or kind, "erp_doc_no": link.erp_doc_no if link else d.erp_doc_no,
            "appr_round": link.appr_round if link else d.appr_round, "draft_seq": d.draft_seq if d else link.draft_seq,
            "erp_title": d.title if d else None}


def _rounds(s: Session, kind: str, erp_doc_no: str) -> list[ExLink]:
    return list(s.scalars(select(ExLink).where(ExLink.doc_kind_cd == kind, ExLink.erp_doc_no == erp_doc_no)
                          .order_by(ExLink.appr_round)))


def ex_rounds_of(doc_seq: int, *, session: Session | None = None) -> list[dict]:
    """9.3절: `[{appr_round, doc_seq, doc_id, status}]` — 같은 문서 종류 + ERP 문서 번호의 결재 문서가 있는 회차 전부(회차 순). 결재 문서가 되지 못한
    작성 건 회차는 넣지 않는다. 더한 칸 `last_reply_kind`·`link_state`."""
    s = S(session)
    link = s.scalars(select(ExLink).where(ExLink.doc_seq == doc_seq)).first()
    if link is None:
        return []
    return [_round_row(s, r) for r in _rounds(s, link.doc_kind_cd, link.erp_doc_no)]


def _round_row(s: Session, r: ExLink) -> dict:
    d = doc_get(r.doc_seq, session=s) or {}
    return {"appr_round": r.appr_round, "doc_seq": r.doc_seq, "doc_id": r.doc_id, "status": d.get("status"),
            "last_reply_kind": code_name(r.last_reply_kind, session=s), "link_state": code_name(r.link_state, session=s)}


# ---------------------------------------------------------------- IF-GW-05


def _line(ln: dict) -> dict:
    acting = ln.get("acting")
    acted = iso_kst(ln.get("acted_at"))
    return {"step": ln.get("line_no"), "kind": ln.get("line_kind"), "emp_no": ln.get("emp_no"), "name": ln.get("name"),
            "dept_name": ln.get("dept_name"), "duty_name": ln.get("duty_name"), "status": ln.get("status"), "acted_at": acted,
            "comment": ln.get("comment"), "acting": {"emp_no": acting["emp_no"], "name": acting["name"]} if acting else None,
            # ERP `status`가 읽는 이름(설계서 7.8절과 다르다, 보고)
            "dept": ln.get("dept_name"), "handled_at": acted, "acting_name": acting["name"] if acting else None}


def answer_status(s: Session, q: dict) -> SyncResult:
    """7.8절 1~6. 오류: 422 `본문형식`·`문서종류없음`, 404 `없음`."""
    kind, no = (q.get("doc_kind_cd") or "").strip(), (q.get("erp_doc_no") or "").strip()
    if not kind or not no:
        raise Invalid("doc_kind_cd와 erp_doc_no가 있어야 합니다.", code="본문형식")
    rnd = q.get("appr_round")
    if rnd not in (None, ""):
        if not str(rnd).isdigit() or int(rnd) < 1:
            raise Invalid("appr_round는 1 이상의 정수여야 합니다.", code="본문형식")
        rnd = int(rnd)
    else:
        rnd = None
    m = map_by_kind(kind, session=s)  # 2: 사용 여부는 보지 않는다
    if m is None:
        raise Invalid("매핑에 없는 문서 종류입니다.", code="문서종류없음")
    emp = (q.get("req_emp_no") or "").strip() or None
    links = _rounds(s, kind, no)
    link = next((r for r in links if r.appr_round == rnd), None) if rnd else (links[-1] if links else None)  # 3
    draft = None
    if link is None:
        q_ = select(ExDraft).where(ExDraft.doc_kind_cd == kind, ExDraft.erp_doc_no == no,
                                   ExDraft.status == _doing(s))
        if rnd:
            q_ = q_.where(ExDraft.appr_round == rnd)
        draft = s.scalars(q_.order_by(ExDraft.appr_round.desc())).first()
        if draft is None:
            raise NotFound("그룹웨어에 이 결재 문서가 없습니다.", code="없음")
    rounds = [{"appr_round": r.appr_round, "appr_doc_id": r.doc_id, "doc_status": (doc_get(r.doc_seq, session=s) or {}).get("status"),
               "last_reply_kind": code_name(r.last_reply_kind, session=s)} for r in links]
    key = f"{kind} {no}" + (f" by {emp}" if emp else "")
    detail = f"조회자 {emp}" if emp else None
    if link is None:  # 문서가 없고 작성중 작성 건만
        assert draft is not None
        from ..og.services import emp_get

        body = {"header": {"doc_kind_cd": kind, "doc_kind_name": m["doc_kind_name"], "erp_doc_no": no, "appr_round": draft.appr_round,
                           "stage": "작성중", "appr_doc_id": None, "appr_doc_no": None, "doc_status": None, "badge": None,
                           "form_name": None, "drafter_emp_no": draft.drafter_emp_no,
                           "drafter_name": (emp_get(draft.drafter_emp_no, session=s) or {}).get("name"), "submitted_at": None,
                           "ended_at": None, "final_approver_emp_no": None, "final_actor_emp_no": None,
                           "draft_expires_at": iso_kst(draft.expires_at)},
                "lines": [], "view_url": None, "rounds": rounds, "erp_results": []}
        return SyncResult(body=body, if_key=key, log_detail=detail)
    doc = doc_get(link.doc_seq, session=s) or {}  # 4
    from ..og.services import emp_get

    header = {"doc_kind_cd": kind, "doc_kind_name": m["doc_kind_name"], "erp_doc_no": no, "appr_round": link.appr_round, "stage": "결재",
              "appr_doc_id": link.doc_id, "appr_doc_no": doc.get("doc_no") or link.doc_no, "doc_status": doc.get("status"),
              "badge": doc.get("badge"), "form_name": doc.get("form_name") or link.form_name_snap,
              "drafter_emp_no": link.drafter_emp_no, "drafter_name": (emp_get(link.drafter_emp_no, session=s) or {}).get("name"),
              "submitted_at": iso_kst(doc.get("submitted_at") or link.submitted_at), "ended_at": iso_kst(doc.get("ended_at")),
              "final_approver_emp_no": doc.get("final_approver_emp_no"), "final_actor_emp_no": doc.get("final_actor_emp_no")}
    lines = [_line(ln) for ln in doc_line_get(link.doc_seq, True, session=s)]
    results = [{"reply_serl": r["reply_serl"], "reply_kind": r["kind"], "replied_at": iso_kst(r["replied_at"])}
               for r in ex_result_of(link.doc_seq, session=s)]  # 5
    body = {"header": header, "lines": lines, "view_url": doc_view_url(link.doc_id, session=s), "rounds": rounds, "erp_results": results}
    return SyncResult(body=body, sec_grade=link.sec_grade, if_key=key, log_detail=detail)  # 6


def _doing(s: Session) -> str:
    from plant_common.codes import code

    return code("4501", ST_DOING, session=s)

