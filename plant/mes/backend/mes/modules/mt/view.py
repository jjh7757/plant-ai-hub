"""03 자재(mt) 조회 행 만들기 — 관리 화면 03-06~03-08과 POP P03-09가 같이 쓴다(읽기만, 커밋하지 않는다).

키 이름은 6절 컬럼 이름이다. 코드 칸은 7자리 코드값이고 이름은 `…_name` 키로 더한다(화면 틀은 `code` 칸의 `…_nm`을 스스로 채우므로 관리 화면은 이름을 쓰지 않는다).
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..md.models import MdItem, MdWorker
from ..sy import services as _sy
from ..sy.attach_services import attach_list
from .models import MtIdtag, MtIssue, MtPiece


def cert_state(s: Session, iss: MtIssue) -> str:
    """성적서 사본 가져오기 상태: 없음·대기·완료·실패(파일 하나라도 실패면 실패, 아니면 하나라도 대기면 대기)."""
    if not iss.attach_group_seq:
        return "없음"
    files = attach_list(iss.attach_group_seq, session=s)
    if not files:
        return "없음"
    st = {f.get("fetch_status") or "완료" for f in files}
    return "실패" if "실패" in st else ("대기" if "대기" in st else "완료")


def worker_name_map(s: Session, ids) -> dict[int, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {w: n for w, n in s.execute(select(MdWorker.worker_seq, MdWorker.worker_name).where(MdWorker.worker_seq.in_(ids)))}


def issue_rows(s: Session, issues: list[MtIssue]) -> list[dict]:
    items = {i.item_seq: i for i in s.scalars(select(MdItem).where(MdItem.item_seq.in_({x.item_seq for x in issues} or {-1})))}
    names = worker_name_map(s, {x.received_by for x in issues})
    out = []
    for i in issues:
        it = items.get(i.item_seq)
        out.append({
            "issue_seq": i.issue_seq, "plant_seq": i.plant_seq, "out_date": i.out_date, "erp_out_no": i.erp_out_no, "erp_out_serl": i.erp_out_serl,
            "out_kind": i.out_kind, "seq_no": i.seq_no, "erp_wo_no": i.erp_wo_no, "pjt_no": i.pjt_no, "unit_no": i.unit_no,
            "item_no": it.item_no if it else None, "item_name": it.item_name if it else None, "spec": it.spec if it else None,
            "lot_no": i.lot_no, "heat_no": i.heat_no, "mill_cert_no": i.mill_cert_no, "qty": i.qty, "unit_cd": i.unit_cd,
            "out_wh_cd": i.out_wh_cd, "sec_grade": i.sec_grade, "file_count": i.file_count, "cert_state": cert_state(s, i),
            "recv_kind": i.recv_kind, "recv_status": i.recv_status, "received_by": i.received_by, "received_by_nm": names.get(i.received_by),
            "received_at": i.received_at, "tag_count": _tag_count(s, i.issue_seq),
            "untagged_qty": max(i.qty - (i.tagged_qty or Decimal("0")), Decimal("0")), "tagged_qty": i.tagged_qty, "last_recv_at": i.last_recv_at,
            "attach_group_seq": i.attach_group_seq, "wo_seq": i.wo_seq, "canceled_at": i.canceled_at,
            "recv_status_name": _sy.code_name(i.recv_status, session=s), "recv_kind_name": _sy.code_name(i.recv_kind, session=s),
        })
    return out


def _tag_count(s: Session, issue_seq: int) -> int:
    void = _sy.code("3511", "무효", session=s)
    return len(list(s.scalars(select(MtIdtag.tag_seq).where(MtIdtag.issue_seq == issue_seq, MtIdtag.status != void))))


def tag_rows(s: Session, tags: list[MtIdtag]) -> list[dict]:
    items = {i.item_seq: i for i in s.scalars(select(MdItem).where(MdItem.item_seq.in_({x.item_seq for x in tags} or {-1})))}
    names = worker_name_map(s, {x.verified_by for x in tags} | {x.issued_by for x in tags} | {x.released_by for x in tags})
    out = []
    for t in tags:
        it = items.get(t.item_seq)
        out.append({
            "tag_seq": t.tag_seq, "tag_no": t.tag_no, "plant_seq": t.plant_seq, "issue_seq": t.issue_seq, "item_seq": t.item_seq,
            "item_no": it.item_no if it else None, "item_name": it.item_name if it else None, "spec": it.spec if it else None,
            "lot_no": t.lot_no, "heat_no": t.heat_no, "mill_cert_no": t.mill_cert_no, "qty": t.qty, "unit_cd": t.unit_cd, "used_qty": t.used_qty,
            "remain_qty": t.remain_qty, "status": t.status, "status_name": _sy.code_name(t.status, session=s), "location": t.location,
            "print_count": t.print_count, "stamp_heat_no": t.stamp_heat_no, "cert_heat_no": t.cert_heat_no, "verify_result": t.verify_result,
            "verify_result_name": _sy.code_name(t.verify_result, session=s), "verified_by": t.verified_by,
            "verified_by_nm": names.get(t.verified_by), "verified_at": t.verified_at, "mismatch_note": t.mismatch_note,
            "released_by_nm": names.get(t.released_by), "released_at": t.released_at, "release_reason": t.release_reason, "ncr_no": t.ncr_no,
            "issued_by_nm": names.get(t.issued_by), "issued_at": t.issued_at, "pjt_no": t.pjt_no, "unit_no": t.unit_no,
            "sec_grade": t.sec_grade, "id_seq_no": t.id_seq_no,
        })
    return out
