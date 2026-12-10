"""03 자재 수령·식별표·용해번호 대조 처리 (MES 03 7.13·7.14절, 9.5절 자재 식별 확인 송신).

POP(`mt/pop/idtag.py`)·관리 화면(03-06·03-07)·수신(`receive.py`)이 같이 부르는 처리다. 모두 키워드 인자 `session=`을 받고(없으면
`current_session()`), 커밋하지 않는다(`mes/core.py` 머리말). 거절은 `MtReject`의 하위 클래스로 낸다. 화면·POP 쪽은 `to_http(e)`로
HTTP 오류(422·403·404·409)로 바꾼다.

| 처리 | 설계서 |
|---|---|
| `mt_issue_receive` 수령 확인 | 7.13 수령 확인 |
| `mt_tag_issue` 식별표 발행(나누어 발행) | 7.13 식별표 발행 |
| `mt_tag_verify` 용해번호 대조 + IF-MES-05 쌓기 | 7.14 |
| `mt_tag_release_mismatch` 불일치 해제 | 7.14 불일치 처리 ① |
| `mt_tag_void` 무효 | 7.13 무효 |
| `mt_tag_set_ncr` 불일치로 발행한 부적합번호 남기기 | 7.14 불일치 처리 ③ |
| `mt_set_location` 위치 | 7.13 위치 |
| `refresh_issue` 출고 통지의 식별표 수량·수령상태 다시 계산 | 7.13 사용완료·식별완료 |
| `hold_pieces`·`release_pieces` 식별표 밑 피스 보류·풀기 | 7.14·7.15 |

IF-MES-05 자재 식별 확인 본문(키는 03 9.5절 + 6절 컬럼 이름, ERP에 받는 쪽이 아직 없어 이 파일이 정했다): `tag_no`, `seq_no`(대기열이 매김),
`item_no`, `qty`(식별표 수량), `unit_cd`, `lot_no`, `heat_no`(실물 각인 값), `verify_result`(`일치`·`불일치` 이름), `cert_heat_no`, `verified_emp_no`,
`verified_at`(초 단위 ISO), `out_no`, `out_serl`. 주소 `material-ids`, 연동 키 = 식별표 번호.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db import current_session
from plant_common.errors import AppError, Conflict, Forbidden, Invalid, NotFound

from ..ifm.services import if_enqueue, if_next_seq
from ..md.models import MdItem, MdWorker
from ..md.services import crew_leader
from ..nt.services import nt_put
from ..sy import services as _sy
from ..sy.attach_services import attach_list
from ..wd.models import WdConsIssue, WdConsumable
from ..wo.models import WoWorkorder
from .models import MtIdtag, MtInput, MtIssue, MtPiece, MtProdLot
from .services import MtReject

IF_NO = "IF-MES-05"
IF_PATH_TAG = "material-ids"


# ================================================================ 거절의 종류 (to_http가 HTTP 상태로 바꾼다)


class MtBad(MtReject):
    """입력이 틀림(422)."""


class MtForbidden(MtReject):
    """할 수 없는 사람(403). 예: 자기가 이기한 피스를 자기가 확인."""


class MtNotFound(MtReject):
    """대상이 없음(404)."""


def to_http(e: MtReject) -> AppError:
    """`MtReject` → 화면·POP이 던질 `AppError`. 거절 코드는 응답의 `code`로 남긴다."""
    if isinstance(e, MtBad):
        return Invalid(e.message or e.code, code=e.code)
    if isinstance(e, MtForbidden):
        return Forbidden(e.message or e.code, code=e.code)
    if isinstance(e, MtNotFound):
        return NotFound(e.message or e.code, code=e.code)
    return Conflict(e.message or e.code, code=e.code)


# ================================================================ 도우미


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _c(major: str, name: str, s: Session) -> str:
    return _sy.code(major, name, session=s)


def _n(code_cd: str | None, s: Session) -> str | None:
    return _sy.code_name(code_cd, session=s) if code_cd else None


def norm_heat(v: Any) -> str:
    """대조 비교용: 대소문자·공백·`-`를 뺀다(7.14절 "견주는 법")."""
    return re.sub(r"[\s\-‐‑–—]", "", str(v or "")).upper()


def dec(v: Any, what: str = "수량") -> Decimal:
    try:
        d = Decimal(str(v).strip().replace(",", ""))
    except (InvalidOperation, AttributeError):
        raise MtBad("bad_qty", f"{what}이(가) 숫자가 아닙니다.") from None
    return d


def is_consumable(s: Session, item_seq: int | None) -> bool:
    """04 용접재료 기준(`wd_consumable`)에 있는 품목인가(7.13절 용접재료, 7.16절)."""
    if item_seq is None:
        return False
    return s.scalar(select(WdConsumable.cons_seq).where(WdConsumable.item_seq == item_seq, WdConsumable.use_yn == True)) is not None  # noqa: E712


def live_tags(s: Session, issue_seq: int) -> list[MtIdtag]:
    """무효가 아닌 식별표."""
    void = _c("3511", "무효", s)
    return list(s.scalars(select(MtIdtag).where(MtIdtag.issue_seq == issue_seq, MtIdtag.status != void).order_by(MtIdtag.tag_seq)))


def refresh_issue(s: Session, iss: MtIssue) -> MtIssue:
    """출고 통지의 식별표 발행 수량(`tagged_qty`)과 수령상태를 다시 계산한다(7.13절 "식별완료").
    수령상태는 `수령`·`식별완료` 사이에서만 오간다. `수령대기`·`출고취소`는 건드리지 않는다. 사내제작품은 수령 확인 때 식별완료가 되므로 그대로 둔다."""
    tags = live_tags(s, iss.issue_seq)
    iss.tagged_qty = sum((t.qty for t in tags), Decimal("0"))
    if iss.recv_status in (_c("3509", "수령대기", s), _c("3509", "출고취소", s)):
        return iss
    if iss.recv_kind == _c("3518", "사내제작품", s):
        return iss
    verified = {_c("3511", "대조완료", s), _c("3511", "사용완료", s)}
    all_ok = bool(tags) and all(t.status in verified for t in tags)
    iss.recv_status = _c("3509", "식별완료" if (all_ok and iss.tagged_qty >= iss.qty) else "수령", s)
    return iss


def hold_pieces(s: Session, tag_seq: int, reason: str) -> int:
    """식별표 밑의 쓸 수 있는 피스(이기대기·사용가능)를 보류한다(7.14·7.12절). 보류한 수."""
    ok = (_c("3514", "이기대기", s), _c("3514", "사용가능", s))
    n = 0
    for p in s.scalars(select(MtPiece).where(MtPiece.tag_seq == tag_seq, MtPiece.status.in_(ok))):
        p.status = _c("3514", "보류", s)
        p.hold_reason = reason[:200]
        n += 1
    return n


def release_pieces(s: Session, tag_seq: int, reason_like: str | None = None) -> int:
    """보류한 피스를 풀어 이기 확인 여부에 따라 `사용가능`·`이기대기`로 되돌린다. 보류 사유가 `reason_like`로 시작하는 것만(없으면 모두)."""
    n = 0
    for p in s.scalars(select(MtPiece).where(MtPiece.tag_seq == tag_seq, MtPiece.status == _c("3514", "보류", s))):
        if reason_like and not (p.hold_reason or "").startswith(reason_like):
            continue
        p.status = _c("3514", "사용가능" if p.verified_at is not None else "이기대기", s)
        p.hold_reason = None
        n += 1
    return n


def tag_block_reason(s: Session, tag: MtIdtag, iss: MtIssue | None = None) -> tuple[str, str] | None:
    """식별표를 자르거나 쓰지 못하는 이유 `(코드, 문장)`. 쓸 수 있으면 None (7.14·7.15·8.4절)."""
    iss = iss or s.get(MtIssue, tag.issue_seq)
    if iss is not None and iss.recv_status == _c("3509", "출고취소", s):
        return "issue_canceled", "ERP에서 출고취소된 자재입니다."
    name = _n(tag.status, s)
    if name == "대조완료":
        return None
    return {"발행": ("not_verified", "용해번호 대조 전 자재입니다."), "불일치": ("mismatch", "용해번호 불일치 자재입니다."),
            "사용완료": ("used_up", "남은 수량이 없는 식별표입니다."), "무효": ("void", "무효 처리된 식별표입니다.")}.get(
        name or "", ("not_verified", "쓸 수 없는 식별표입니다."))


# ================================================================ 알림 수신자


def _users(*groups: list[int]) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    for g in groups:
        for u in g:
            if ("U", u) not in out:
                out.append(("U", u))
    return out


def recipients_leader_and(s: Session, wo_seq: int | None, plant_seq: int, *groups: str) -> list[tuple[str, int]]:
    """작업지시 배분 작업반의 반장 + 그룹(공장별) 구성원."""
    out: list[tuple[str, int]] = []
    wo = s.get(WoWorkorder, wo_seq) if wo_seq else None
    if wo is not None and wo.crew_seq:
        ld = crew_leader(wo.crew_seq, session=s)
        if ld and ld.get("user_seq"):
            out.append(("U", ld["user_seq"]))
    for g in groups:
        for u in _sy.group_members(g, plant_seq, session=s):
            if ("U", u) not in out:
                out.append(("U", u))
    return out


# ================================================================ 수령 확인 (7.13절)


def mt_issue_receive(issue_seq: int, *, worker_seq: int | None, term_seq: int | None = None, session: Session | None = None) -> dict:
    """수령 확인: `수령대기` → `수령`. 사내제작품은 바로 `식별완료`(그 생산 Lot이 `완성`이 아니면 경고).

    출력 `{issue_seq, recv_status, recv_status_name, warnings: [문장]}`. 거절: `not_found`, `issue_canceled`, `already_received`.
    """
    s = _s(session)
    iss = s.get(MtIssue, issue_seq)
    if iss is None:
        raise MtNotFound("not_found", "없는 출고 통지입니다.")
    if iss.recv_status == _c("3509", "출고취소", s):
        raise MtReject("issue_canceled", "ERP에서 출고취소된 자재는 수령할 수 없습니다.")
    if iss.recv_status != _c("3509", "수령대기", s):
        raise MtReject("already_received", "이미 수령 확인한 자재입니다.")
    warnings: list[str] = []
    iss.recv_status = _c("3509", "수령", s)
    iss.received_by, iss.received_at = worker_seq, clock.now()
    if iss.recv_kind == _c("3518", "사내제작품", s):
        lot = s.get(MtProdLot, iss.prod_lot_seq) if iss.prod_lot_seq else None
        if lot is not None and _n(lot.status, s) != "완성":
            warnings.append(f"생산 Lot {lot.lot_no}이(가) 아직 완성 상태가 아닙니다({_n(lot.status, s)}).")
        iss.recv_status = _c("3509", "식별완료", s)
    s.flush()
    return {"issue_seq": iss.issue_seq, "recv_status": iss.recv_status, "recv_status_name": _n(iss.recv_status, s), "warnings": warnings}


# ================================================================ 식별표 발행 (7.13절)


def issue_remaining(s: Session, iss: MtIssue) -> Decimal:
    """미식별 수량 = 출고 수량 − 무효가 아닌 식별표 수량 합."""
    tagged = sum((t.qty for t in live_tags(s, iss.issue_seq)), Decimal("0"))
    return iss.qty - tagged


def mt_tag_issue(issue_seq: int, qtys: list[Any], *, worker_seq: int | None, term_seq: int | None = None, location: str | None = None,
                 session: Session | None = None) -> list[dict]:
    """식별표 발행. `qtys`의 수량마다 한 장(여러 개면 [나누어 발행]). 합이 미식별 수량 이하여야 한다.

    출력: `[{tag_seq, tag_no, qty, unit_cd, status_name}]`. 거절: `not_found`, `issue_canceled`, `not_received`(수령 확인 먼저), `own_made`(사내제작품은
    식별표 없이 생산 Lot으로), `fully_tagged`, `bad_qty`(0 이하·숫자 아님), `over_qty`(미식별 수량 초과).
    """
    s = _s(session)
    iss = s.get(MtIssue, issue_seq)
    if iss is None:
        raise MtNotFound("not_found", "없는 출고 통지입니다.")
    st = _n(iss.recv_status, s)
    if st == "출고취소":
        raise MtReject("issue_canceled", "ERP에서 출고취소된 자재는 식별표를 발행할 수 없습니다.")
    if st == "수령대기":
        raise MtReject("not_received", "수령 확인 먼저 하십시오.")
    if iss.recv_kind == _c("3518", "사내제작품", s):
        raise MtReject("own_made", "사내제작품은 식별표 없이 생산 Lot으로 식별합니다.")
    vals = [dec(q) for q in (qtys or [])]
    if not vals:
        raise MtBad("bad_qty", "발행할 수량을 넣으십시오.")
    if any(v <= 0 for v in vals):
        raise MtBad("bad_qty", "수량은 0보다 커야 합니다.")
    remain = issue_remaining(s, iss)
    if remain <= 0:
        raise MtReject("fully_tagged", "출고 수량이 모두 식별표로 나갔습니다.")
    if sum(vals, Decimal("0")) > remain:
        raise MtBad("over_qty", f"발행 수량 합이 미식별 수량({remain.normalize():f}{iss.unit_cd})을 넘습니다.")
    now = clock.now()
    out: list[dict] = []
    for q in vals:
        tag_no = _sy.next_no("MT_IDTAG", now.date(), session=s)
        t = MtIdtag(tag_no=tag_no, plant_seq=iss.plant_seq, issue_seq=iss.issue_seq, item_seq=iss.item_seq, lot_no=iss.lot_no,
                    heat_no=iss.heat_no or "", mill_cert_no=iss.mill_cert_no, qty=q, unit_cd=iss.unit_cd, used_qty=Decimal("0"),
                    remain_qty=q, status=_c("3511", "발행", s), wo_seq=iss.wo_seq, pjt_no=iss.pjt_no, unit_no=iss.unit_no,
                    location=(location or None), issued_by=worker_seq or 0, issued_at=now, issue_term_seq=term_seq, print_count=0,
                    sec_grade=iss.sec_grade, data_origin=iss.data_origin)
        s.add(t)
        s.flush()
        out.append({"tag_seq": t.tag_seq, "tag_no": t.tag_no, "qty": t.qty, "unit_cd": t.unit_cd, "status_name": "발행"})
    refresh_issue(s, iss)
    s.flush()
    return out


# ================================================================ 용해번호 대조 (7.14절)


def cert_ready(s: Session, iss: MtIssue) -> bool:
    """성적서 사본을 화면으로 볼 수 있나: 파일이 있고 가져오기가 모두 `완료`(ERP 사본이 아닌 파일은 완료로 본다)."""
    if not iss.attach_group_seq:
        return False
    files = attach_list(iss.attach_group_seq, session=s)
    return bool(files) and all(f.get("fetch_status") in (None, "완료") for f in files)


def _worker(s: Session, worker_seq: int | None) -> MdWorker | None:
    return s.get(MdWorker, worker_seq) if worker_seq else None


def idcheck_payload(s: Session, tag: MtIdtag, iss: MtIssue) -> dict:
    """IF-MES-05 자재 식별 확인 본문(`seq_no`는 대기열이 더한다). 수량은 문자열(뒤 0 뗌) — 다른 송신 본문(`pp/outbound.py`)과 같은 모양."""
    from ..pp.outbound import num

    item = s.get(MdItem, tag.item_seq)
    w = _worker(s, tag.verified_by)
    return {"tag_no": tag.tag_no, "item_no": item.item_no if item else None, "qty": num(tag.qty), "unit_cd": tag.unit_cd, "lot_no": tag.lot_no,
            "heat_no": tag.stamp_heat_no, "verify_result": _n(tag.verify_result, s), "cert_heat_no": tag.cert_heat_no,
            "verified_emp_no": w.emp_no if w else None, "verified_at": tag.verified_at.replace(microsecond=0).isoformat() if tag.verified_at else None,
            "out_no": iss.erp_out_no, "out_serl": iss.erp_out_serl}


def enqueue_idcheck(s: Session, tag: MtIdtag, iss: MtIssue) -> int:
    """자재 식별 확인을 대기열에 쌓는다. 같은 식별표를 다시 대조하면 같은 키로 순번을 올려 다시 쌓는다(7.14절 "다시 대조"). 통지 순번을 돌려준다."""
    seq = if_next_seq(IF_NO, tag.tag_no, session=s)
    if_enqueue(IF_NO, tag.tag_no, idcheck_payload(s, tag, iss), "mt_idtag", tag.tag_seq, tag.sec_grade, path=IF_PATH_TAG, seq_no=seq, session=s)
    tag.id_seq_no = seq
    return seq


def mt_tag_verify(tag_seq: int, stamp_heat_no: str, cert_heat_no: str, *, worker_seq: int | None, term_seq: int | None = None,
                  photo_group_seq: int | None = None, note: str | None = None, session: Session | None = None) -> dict:
    """용해번호 대조(7.14절): ERP 값(식별표의 `heat_no`)·실물 각인·성적서 세 값을 견준다. 사람이 ②·③을 직접 넣는다.

    - 대조할 수 있는 식별표: `발행`·`대조완료`(다시 대조). 그 밖은 거절(`불일치`는 품질책임자 [불일치 해제] 먼저).
    - 성적서 사본이 아직 가져오는 중이거나 실패면 종이 성적서 사진(`photo_group_seq`)이 있어야 저장한다(`cert_missing`).
    - 일치 → `대조완료` + IF-MES-05(결과 일치). 불일치 → `불일치`, 밑 피스 보류, `MT-HEAT-MISMATCH`, IF-MES-05(결과 불일치).
    - 출력 `{tag_seq, tag_no, matched, status_name, verify_result_name, seq_no}`.
    """
    s = _s(session)
    tag = s.get(MtIdtag, tag_seq)
    if tag is None:
        raise MtNotFound("not_found", "없는 식별표입니다.")
    iss = s.get(MtIssue, tag.issue_seq)
    if worker_seq is None:
        raise MtForbidden("no_worker", "대조하는 사람(작업자)을 알 수 없습니다. 작업자가 없는 설치 관리자는 대조할 수 없습니다.")
    stamp, cert = (stamp_heat_no or "").strip(), (cert_heat_no or "").strip()
    if not stamp or not cert:
        raise MtBad("need_values", "실물 각인·표시 값과 성적서의 용해번호를 모두 넣으십시오.")
    if iss is not None and iss.recv_status == _c("3509", "출고취소", s):
        raise MtReject("issue_canceled", "ERP에서 출고취소된 자재입니다.")
    st = _n(tag.status, s)
    if st not in ("발행", "대조완료"):
        msg = {"불일치": "불일치 식별표는 품질책임자가 [불일치 해제]를 한 뒤 다시 대조합니다.", "사용완료": "사용완료된 식별표입니다.",
               "무효": "무효 식별표입니다."}.get(st or "", "대조할 수 없는 상태입니다.")
        raise MtReject("bad_status", msg)
    if iss is not None and not cert_ready(s, iss) and not (photo_group_seq or tag.verify_attach_group_seq):
        raise MtReject("cert_missing", "성적서 사본을 아직 가져오지 못했습니다. 종이 성적서를 촬영해 첨부하십시오.")
    matched = bool(norm_heat(tag.heat_no)) and norm_heat(tag.heat_no) == norm_heat(stamp) == norm_heat(cert)
    now = clock.now()
    tag.stamp_heat_no, tag.cert_heat_no = stamp[:40], cert[:40]
    tag.verify_result = _c("3512", "일치" if matched else "불일치", s)
    tag.verified_by, tag.verified_at = worker_seq, now
    if photo_group_seq:
        tag.verify_attach_group_seq = photo_group_seq
    tag.mismatch_note = None if matched else ((note or "").strip()[:500] or None)
    if matched:
        tag.status = _c("3511", "대조완료", s)
        release_pieces(s, tag.tag_seq, "원 식별표 불일치")
    else:
        tag.status = _c("3511", "불일치", s)
        hold_pieces(s, tag.tag_seq, "원 식별표 불일치")
    s.flush()
    if iss is not None:
        refresh_issue(s, iss)
        seq = enqueue_idcheck(s, tag, iss)
    else:
        seq = None
    if not matched and iss is not None:
        item = s.get(MdItem, tag.item_seq)
        nt_put("MT-HEAT-MISMATCH", recipients_leader_and(s, tag.wo_seq, tag.plant_seq, "QAMGR", "PRODCTL"),
               {"plant_seq": tag.plant_seq, "ref_table": "mt_idtag", "ref_seq": tag.tag_seq, "sec_grade": tag.sec_grade},
               {"tag_no": tag.tag_no, "erp": tag.heat_no, "stamp": stamp, "cert": cert, "item_name": item.item_name if item else ""},
               f"{tag.tag_no}:{seq}", session=s)
    s.flush()
    return {"tag_seq": tag.tag_seq, "tag_no": tag.tag_no, "matched": matched, "status_name": _n(tag.status, s),
            "verify_result_name": _n(tag.verify_result, s), "seq_no": seq}


def mt_tag_release_mismatch(tag_seq: int, reason: str, *, worker_seq: int | None, session: Session | None = None) -> dict:
    """불일치 해제(품질책임자, 7.14절 ①): `불일치` → `발행`으로 되돌려 다시 대조하게 한다. 사유 필수. 밑 피스의 보류는 다시 대조가 일치할 때 풀린다."""
    s = _s(session)
    tag = s.get(MtIdtag, tag_seq)
    if tag is None:
        raise MtNotFound("not_found", "없는 식별표입니다.")
    if _n(tag.status, s) != "불일치":
        raise MtReject("bad_status", "불일치 상태의 식별표만 해제할 수 있습니다.")
    if not (reason or "").strip():
        raise MtBad("need_reason", "해제 사유를 넣으십시오.")
    tag.status = _c("3511", "발행", s)
    tag.released_by, tag.released_at, tag.release_reason = worker_seq, clock.now(), reason.strip()[:500]
    tag.verify_result = None
    tag.stamp_heat_no = tag.cert_heat_no = None
    tag.verified_by = tag.verified_at = None
    s.flush()
    return {"tag_seq": tag.tag_seq, "tag_no": tag.tag_no, "status_name": "발행"}


def mt_tag_void(tag_seq: int, reason: str, *, worker_seq: int | None, session: Session | None = None) -> dict:
    """식별표 무효(7.13절). 피스·투입이 있거나 04 불출이 있는 식별표는 무효로 할 수 없다. 사유 필수. 출력에 라벨을 떼라는 안내를 싣는다."""
    s = _s(session)
    tag = s.get(MtIdtag, tag_seq)
    if tag is None:
        raise MtNotFound("not_found", "없는 식별표입니다.")
    if _n(tag.status, s) == "무효":
        raise MtReject("bad_status", "이미 무효인 식별표입니다.")
    if not (reason or "").strip():
        raise MtBad("need_reason", "무효 사유를 넣으십시오.")
    if s.scalar(select(func.count()).select_from(MtPiece).where(MtPiece.tag_seq == tag.tag_seq)):
        raise MtReject("has_pieces", "피스가 있는 식별표는 무효로 할 수 없습니다.")
    if s.scalar(select(func.count()).select_from(MtInput).where(MtInput.tag_seq == tag.tag_seq, MtInput.status == _c("3516", "투입", s))):
        raise MtReject("has_input", "투입된 식별표는 무효로 할 수 없습니다. 투입을 먼저 취소하십시오.")
    if s.scalar(select(func.count()).select_from(WdConsIssue).where(WdConsIssue.tag_seq == tag.tag_seq)):
        raise MtReject("has_cons_issue", "04 불출이 있는 용접재료 식별표는 무효로 할 수 없습니다.")
    tag.status = _c("3511", "무효", s)
    tag.voided_by, tag.voided_at, tag.void_reason = worker_seq, clock.now(), reason.strip()[:200]
    s.flush()
    iss = s.get(MtIssue, tag.issue_seq)
    if iss is not None:
        refresh_issue(s, iss)
    s.flush()
    return {"tag_seq": tag.tag_seq, "tag_no": tag.tag_no, "status_name": "무효", "notice": "실물에서 라벨을 떼십시오."}


def mt_tag_set_ncr(tag_seq: int, ncr_no: str, *, session: Session | None = None) -> None:
    """불일치로 05가 발행한 부적합번호를 식별표에 남긴다(7.14절 불일치 처리 ③)."""
    s = _s(session)
    tag = s.get(MtIdtag, tag_seq)
    if tag is None:
        raise MtNotFound("not_found", "없는 식별표입니다.")
    tag.ncr_no = (ncr_no or None) and ncr_no[:20]
    s.flush()


def mt_set_location(kind: str, seq: int, location: str | None, *, session: Session | None = None) -> None:
    """보관 위치(글, 50자). `kind` = `식별표`·`피스`."""
    s = _s(session)
    obj = s.get(MtIdtag if kind == "식별표" else MtPiece, seq)
    if obj is None:
        raise MtNotFound("not_found", f"없는 {kind}입니다.")
    loc = (location or "").strip()
    if len(loc) > 50:
        raise MtBad("bad_value", "위치는 50자까지입니다.")
    obj.location = loc or None
    s.flush()


def today_of(d: date | datetime | None = None) -> date:
    return d.date() if isinstance(d, datetime) else (d or clock.today())
