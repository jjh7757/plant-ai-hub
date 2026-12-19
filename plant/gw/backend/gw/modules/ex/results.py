"""처리 결과 회신 받기 `receive_result`(IF-GW-04)와 문서에 보이는 읽기 `ex_result_of` (그룹웨어 04 7.7절, 4.6절, 개요 G4·G5, 9.3절).

ERP가 보내는 모양(`erp/modules/sy/appr.py`의 `_reply`·`_run_confirm`·`cancel_confirmed`)을 그대로 받는다. 설계서와 다른 점(보고):
- `confirmed_at`이 날짜 문자열이 아니라 ISO 일시(`2026-10-19T10:02:41`)로 온다 → 날짜만 읽는다(날짜 문자열도 받는다). `canceled_at`은 ISO 일시.
- 확정성공의 `confirmer_name`은 ERP가 사원을 못 찾으면 빈 값이다 → `confirmer_emp_no`만 필수로 본다.
- 문서를 찾는 열쇠: `appr_doc_id`가 있으면 그것, 없으면(ERP는 결재 문서 ID가 없을 때 `문서종류|ERP번호|회차`를 연동 키로 쓴다) 문서 종류·ERP 문서 번호·회차.

처리 순서는 7.7절 표 그대로다(1 형식 → 2 문서 → 3 키 → 4 완료 → 5·6 순서 → 7 앞뒤 → 8 저장 → 9 03 → 10 운영자 알림). 보류하지 않는다. 커밋하지 않는다.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid

from gw.core import InboundResult, if_seq_ok

from ..ap.services import ap_on_erp_result, doc_get
from ..nt.services import nt_close
from .mapping import map_by_seq, map_fields, shown_value
from .models import ExLink, ExReply
from .notify import admin_users, audit_users, notify
from .util import S

KINDS = ("확정성공", "확정실패", "확정취소")
FMT = "%Y-%m-%d %H:%M"


def _bad(message: str) -> Invalid:
    return Invalid(message, code="본문형식")


def _txt(v: Any) -> str | None:
    if v is None:
        return None
    t = str(v).strip()
    return t or None


def parse_date(v: Any) -> date | None:
    """날짜(`2026-10-19`)나 ISO 일시(`2026-10-19T10:02:41`·시간대 포함)의 날짜."""
    if not v:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v).strip()[:10])
    except ValueError:
        return None


def parse_dt(v: Any) -> datetime | None:
    """ISO 일시 → 한국 표준시의 초 단위 naive(ERP `_parse_dt`와 같다)."""
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).strip())
    except ValueError:
        return None
    if d.tzinfo is not None:
        d = d.astimezone(clock.KST).replace(tzinfo=None)
    return d.replace(microsecond=0)


def _check_format(p: Any) -> dict:
    """7.7절 1: 필수 항목, `reply_serl` ≥ 1, 구분 값, 구분별 필수."""
    if not isinstance(p, dict):
        raise _bad("본문이 JSON 객체가 아닙니다.")
    for k in ("doc_kind_cd", "erp_doc_no", "appr_round", "reply_serl", "reply_kind", "erp_status"):
        if p.get(k) in (None, ""):
            raise _bad(f"필수 항목 {k}이(가) 없습니다.")
    for k in ("appr_round", "reply_serl"):
        if isinstance(p[k], bool) or not str(p[k]).lstrip("-").isdigit():
            raise _bad(f"{k}은(는) 정수여야 합니다.")
    if int(p["reply_serl"]) < 1:
        raise _bad("회신 순번(reply_serl)은 1 이상이어야 합니다.")
    kind = p["reply_kind"]
    if kind not in KINDS:
        raise _bad(f"회신 구분(reply_kind)이 틀렸습니다: {kind}")
    if kind in ("확정실패", "확정취소") and not _txt(p.get("reason")):
        raise _bad(f"{kind}에는 사유(reason)가 있어야 합니다.")
    if kind == "확정성공":
        for k in ("confirm_name", "confirmed_at", "confirmer_emp_no"):
            if not _txt(p.get(k)):
                raise _bad(f"확정성공에는 {k}이(가) 있어야 합니다.")
        if parse_date(p["confirmed_at"]) is None:
            raise _bad("확정일(confirmed_at)을 읽을 수 없습니다.")
        if p["doc_kind_cd"] == "Slip":
            for k in ("slip_no", "acct_slip_no"):
                if not _txt(p.get(k)):
                    raise _bad(f"Slip 확정성공에는 {k}이(가) 있어야 합니다.")
    if kind == "확정취소":
        if parse_dt(p.get("canceled_at")) is None or not _txt(p.get("canceled_by_name")):
            raise _bad("확정취소에는 canceled_at·canceled_by_name이 있어야 합니다.")
    if p.get("result") is not None and not isinstance(p["result"], dict):
        raise _bad("처리결과 필드(result)는 객체여야 합니다.")
    return p


def _find_link(s: Session, p: dict) -> ExLink | None:
    if _txt(p.get("appr_doc_id")):
        return s.scalars(select(ExLink).where(ExLink.doc_id == str(p["appr_doc_id"]).strip())).first()
    return s.scalars(select(ExLink).where(ExLink.doc_kind_cd == p["doc_kind_cd"], ExLink.erp_doc_no == str(p["erp_doc_no"]),
                                          ExLink.appr_round == int(p["appr_round"]))).first()


def _role_value(defs: list[dict], result: dict, role: str) -> Any:
    for f in defs:
        if f["role"] == role and result.get(f["key"]) not in (None, ""):
            return result[f["key"]]
    return None


def receive_result(s: Session, request_id: str, p: Any) -> InboundResult:
    p = _check_format(p)  # 1
    link = _find_link(s, p)  # 2
    if link is None:
        raise Invalid("이 결재 문서(ID·문서 종류·ERP 문서 번호·회차)를 찾을 수 없습니다.", code="없는문서")
    if (link.doc_kind_cd, link.erp_doc_no, link.appr_round) != (p["doc_kind_cd"], str(p["erp_doc_no"]), int(p["appr_round"])):  # 3
        raise Invalid("결재 문서 ID와 문서 종류·ERP 문서 번호·회차가 맞지 않습니다.", code="키다름")
    doc = doc_get(link.doc_seq, session=s) or {}
    if doc.get("status") != "완료":  # 4
        raise Conflict("완료된 결재 문서에만 회신을 받을 수 있습니다.", code="완료아님")
    serl, kind = int(p["reply_serl"]), p["reply_kind"]
    now = clock.now()
    prev = s.scalars(select(ExReply).where(ExReply.link_seq == link.link_seq, ExReply.reply_serl == serl)
                     .order_by(ExReply.recv_no.desc())).first()
    recv_no = (prev.recv_no + 1) if prev else 1
    already = prev is not None and any(r.applied_yn for r in s.scalars(select(ExReply).where(
        ExReply.link_seq == link.link_seq, ExReply.reply_serl == serl)))
    applied = (not already) and if_seq_ok("IF-GW-04", link.doc_id, serl, session=s)  # 5·6
    m = map_by_seq(link.map_seq, session=s) or {}
    defs = map_fields(link.map_seq, "처리결과", session=s)
    result = p.get("result") if isinstance(p.get("result"), dict) else {}
    slip_no = _txt(p.get("slip_no")) or _txt(_role_value(defs, result, "전표번호"))
    acct_no = _txt(p.get("acct_slip_no")) or _txt(_role_value(defs, result, "회계전표번호"))
    confirmed = parse_date(p.get("confirmed_at"))
    canceled_at = parse_dt(p.get("canceled_at"))
    row = ExReply(link_seq=link.link_seq, reply_serl=serl, recv_no=recv_no, received_at=now,
                  if_request_id=(request_id or str(uuid.uuid4()))[:36], reply_kind=code("4506", kind, session=s),
                  applied_yn=applied, reason=(_txt(p.get("reason")) or None) and _txt(p.get("reason"))[:500],
                  erp_status=(_txt(p.get("erp_status")) or "")[:20] or None, confirm_name=(_txt(p.get("confirm_name")) or "")[:50] or None,
                  confirmed_at=confirmed, confirmer_emp_no=_txt(p.get("confirmer_emp_no")),
                  confirmer_name=(_txt(p.get("confirmer_name")) or "")[:50] or None, slip_no=slip_no, acct_slip_no=acct_no,
                  erp_user_name=(_txt(p.get("erp_user_name")) or "")[:50] or None, canceled_at=canceled_at,
                  canceled_by_name=(_txt(p.get("canceled_by_name")) or "")[:50] or None,
                  result_json=json.dumps(result, ensure_ascii=False, default=str)[:4000] if result else None)
    s.add(row)
    s.flush()
    if not applied:  # 늦게 온 작은 순번·같은 순번의 재전송: 기록만 하고 상태에는 반영하지 않는다
        return InboundResult(skipped=1, if_key=link.doc_id, sec_grade=link.sec_grade)
    warnings: list[str] = []
    if kind == "확정취소" and not s.scalar(select(func.count()).select_from(ExReply).where(
            ExReply.link_seq == link.link_seq, ExReply.applied_yn.is_(True), ExReply.reply_kind == code("4506", "확정성공", session=s),
            ExReply.reply_serl < serl)):
        warnings.append("확정성공 없이 확정취소")  # 7
    had_fail = bool(s.scalar(select(func.count()).select_from(ExReply).where(
        ExReply.link_seq == link.link_seq, ExReply.applied_yn.is_(True), ExReply.reply_kind == code("4506", "확정실패", session=s),
        ExReply.reply_serl < serl)))
    link.reply_cnt = (link.reply_cnt or 0) + 1  # 8
    link.last_reply_serl, link.last_reply_kind, link.last_reply_at = serl, row.reply_kind, now
    if slip_no:
        link.slip_no = slip_no
    if acct_no:
        link.acct_slip_no = acct_no
    if kind == "확정성공":
        link.confirmed_at = confirmed
        link.confirmer_name = row.confirmer_name or _txt(_role_value(defs, result, "확정자"))
    if kind == "확정취소":
        link.canceled_at, link.canceled_by_name = canceled_at, row.canceled_by_name
    s.flush()
    ap_on_erp_result(link.doc_seq, {"reply_serl": serl, "kind": kind, "slip_no": slip_no or acct_no, "acct_slip_no": acct_no,
                                    "erp_status": row.erp_status, "reason": row.reason, "replied_at": now.strftime(FMT)},
                     session=s)  # 9
    _operators(s, link, m, kind, row, had_fail)  # 10
    return InboundResult(processed=1, warnings=warnings, if_key=link.doc_id, sec_grade=link.sec_grade)


def _operators(s: Session, link: ExLink, m: dict, kind: str, row: ExReply, had_fail: bool) -> None:
    """7.7절 10번 운영자 알림. 기안자·최종 결재자는 03의 `AP-ERP-RESULT` 한 장만 받는다."""
    tgt = {"ref_table": "ap_doc", "ref_seq": link.doc_seq}
    name = m.get("doc_kind_name") or link.doc_kind_cd
    key = f"DOC:{link.doc_id}"
    if kind == "확정실패":
        rcpt = [(u, "결재관리자") for u in admin_users(s, "APPRADMIN")] + [(u, "시스템관리자") for u in admin_users(s, "SYSADMIN")]
        notify(s, "EX-CONFIRM-FAIL", rcpt, tgt, {"doc_id": link.doc_id, "doc_kind_name": name, "erp_doc_no": link.erp_doc_no,
                                                  "reply_serl": row.reply_serl, "reason": row.reason or ""}, key, sec_grade=link.sec_grade)
    elif kind == "확정성공" and had_fail:
        nt_close("EX-CONFIRM-FAIL", key, session=s)
    elif kind == "확정취소":
        rcpt = [(u, "결재관리자") for u in admin_users(s, "APPRADMIN")] + [(u, "보안감사") for u in audit_users(s)]
        notify(s, "EX-CONFIRM-CANCEL", rcpt, tgt,
               {"doc_id": link.doc_id, "doc_kind_name": name, "erp_doc_no": link.erp_doc_no,
                "canceled_at": row.canceled_at.strftime(FMT) if row.canceled_at else "", "canceled_by": row.canceled_by_name or "",
                "reason": row.reason or ""}, key, sec_grade=link.sec_grade)


# ---------------------------------------------------------------- ex_result_of


def _display(defs: list[dict], row: ExReply, result: dict) -> tuple[list[dict], str | None]:
    """04-02 [처리 결과]에서 `03-04에 보임`인 필드를 그 이름으로(9.3절 `display`), `03-02 목록에 씀`인 필드의 값(`list_mark`).
    ERP가 `result`에 키를 싣지 않았으면 역할로 회신의 최상위 값에서 채운다."""
    fallback = {"확정명": row.confirm_name, "확정일": row.confirmed_at.isoformat() if row.confirmed_at else None, "확정자": row.confirmer_name,
                "ERP상태": row.erp_status, "전표번호": row.slip_no, "회계전표번호": row.acct_slip_no}
    out, mark = [], None
    for f in defs:
        v = result.get(f["key"])
        if v in (None, ""):
            v = fallback.get(f["role"])
        v = shown_value(f, v) if v is not None else ""
        if f["show_doc"]:
            out.append({"label": f["label"], "value": v})
        if f["show_list"]:
            mark = str(v) if v != "" else None
    return out, mark


def ex_result_of(doc_seq: int, *, session: Session | None = None) -> list[dict]:
    """9.3절: 회신 순번 순, **반영된 것만**. `{reply_serl, kind, slip_no, acct_slip_no, erp_status, reason, replied_at, erp_user_name, applied, confirm_name,
    confirmed_at, confirmer_name, canceled_at, canceled_by_name, display[{label, value}], list_mark}`."""
    s = S(session)
    link = s.scalars(select(ExLink).where(ExLink.doc_seq == doc_seq)).first()
    if link is None:
        return []
    defs = map_fields(link.map_seq, "처리결과", session=s)
    rows = s.scalars(select(ExReply).where(ExReply.link_seq == link.link_seq, ExReply.applied_yn.is_(True))
                     .order_by(ExReply.reply_serl, ExReply.recv_no)).all()
    out = []
    for r in rows:
        try:
            result = json.loads(r.result_json) if r.result_json else {}
        except ValueError:
            result = {}
        display, mark = _display(defs, r, result)
        out.append({"reply_serl": r.reply_serl, "kind": code_name(r.reply_kind, session=s), "slip_no": r.slip_no,
                    "acct_slip_no": r.acct_slip_no, "erp_status": r.erp_status, "reason": r.reason, "replied_at": r.received_at,
                    "erp_user_name": r.erp_user_name, "applied": bool(r.applied_yn), "confirm_name": r.confirm_name,
                    "confirmed_at": r.confirmed_at, "confirmer_name": r.confirmer_name, "canceled_at": r.canceled_at,
                    "canceled_by_name": r.canceled_by_name, "display": display, "list_mark": mark})
    return out
