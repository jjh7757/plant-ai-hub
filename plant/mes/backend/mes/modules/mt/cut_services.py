"""03 절단·이기·피스·잔재 처리 (MES 03 7.15절).

POP 절단 패널 P03-10(`pp` 에이전트가 만드는 POP 라우터)과 관리 화면 03-08이 같이 부른다. 모두 키워드 인자 `session=`을 받고 커밋하지 않는다.
P03-10 라우터가 부를 처리의 서명:

| 처리 | 쓰는 곳 |
|---|---|
| `mt_cut_save(result_seq, src, pieces, ctx, *, stock_length_mm=None, use_qty=None, loss_qty=None, kerf_mm=None, remnant=None, remark=None)` | [저장] — 절단 기록·피스·잔재 채번 |
| `mt_cut_preview(src, pieces, *, stock_length_mm=None, use_qty=None, loss_qty=None, kerf_mm=None)` | 패널의 계산 표시(저장하지 않는다) |
| `mt_piece_transfer_verify(piece_seq, verifier_worker_seq)` | [이기 확인] — 반장 확인 토큰의 반장 키를 넘긴다 |
| `mt_piece_edit(piece_seq, worker_seq, *, length_mm=None, qty=None, dims_text=None, transfer_method=None, transfer_mark=None, location=None)` | 이기 확인 전 고치기 |
| `mt_cut_cancel(cut_seq, reason, *, worker_seq, foreman_worker_seq=None)` | 이기 확인 전 절단 취소 |
| `mt_piece_scrap(piece_seq, reason, *, worker_seq)` | [폐기] |
| `mt_cut_summary(result_seq)` | `@pop_panel('PP_CUT')`의 `linked_count`(그 실적의 절단 건수, 취소한 절단 제외) |
| `default_stock_length_mm(item_seq)` | 원재 길이 기본값(품목 규격의 `…12,000L`) |

`src` = `{tag_seq}` 또는 `{piece_seq}`. `ctx` = `{worker_seq, term_seq}`. 거절은 `tag_services.MtReject` 계열이고 `tag_services.to_http(e)`로 HTTP 오류로 바꾼다.
열린 실적(`result_seq`)인지만 이 처리가 본다(상태 `작업중`). 정지 중 거절은 틀(P03-10 라우터)이 `pp_open_result`의 `paused`로 먼저 막는다(5.2절).

## 수량 계산 (7.15절)

- 길이 단위 품목(식별표 단위 `M`): 피스·잔재 수량 = 길이(mm) ÷ 1,000. 식별표에서 한 본을 자르면 사용 수량 = 원재 길이 ÷ 1,000,
  절단 횟수 = 피스 수, 잔재 길이 = 원재 길이 − 피스 길이 합 − 절단 여유 × 절단 횟수, 손실 = 사용 수량 − (피스 + 잔재 수량 합).
  피스 합과 (피스 수 − 1)번의 여유가 원재 길이보다 크면 거절한다(`over_length`). 잔재가 0 이하이면 잔재 피스는 만들지 않고 그 몫은 손실에 든다.
- 그 밖 품목: 피스 수량은 사람이 넣는다. 사용 수량 `use_qty`(없으면 피스 합), 손실 `loss_qty`(기본 0), 잔재 = 사용 수량 − 피스 합 − 손실.
  피스 합 + 손실 ≤ 사용 수량 ≤ 식별표 남은 수량이어야 한다.
- 피스에서 다시 자르면 원 피스 수량 전부가 사용 수량이고(`consumed_qty`), 원 피스는 `분할`이 된다. 식별표의 사용 수량은 다시 늘지 않는다.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db import current_session

from ..md.models import MdItem
from ..pp.models import PpEvent, PpResult
from ..sy import services as _sy
from .models import MtCut, MtIdtag, MtInput, MtIssue, MtPiece
from .services import MtReject
from .tag_services import MtBad, MtForbidden, MtNotFound, dec, is_consumable, tag_block_reason

Q5 = Decimal("0.00001")


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _c(major: str, name: str, s: Session) -> str:
    return _sy.code(major, name, session=s)


def _n(code_cd: str | None, s: Session) -> str | None:
    return _sy.code_name(code_cd, session=s) if code_cd else None


def _q(d: Decimal) -> Decimal:
    return d.quantize(Q5, rounding=ROUND_HALF_UP)


def default_stock_length_mm(item_seq: int, *, session: Session | None = None) -> int | None:
    """원재 길이 기본값: 품목 규격 끝의 `…12,000L`에서 읽는다. 없으면 None (5.11절 원재)."""
    s = _s(session)
    it = s.get(MdItem, item_seq)
    m = re.search(r"([\d,]+)\s*L\b", it.spec or "") if it else None
    return int(m.group(1).replace(",", "")) if m else None


# ================================================================ 원재 해석


class _Src:
    """절단 원재: 식별표 또는 피스."""

    def __init__(self, s: Session, src: dict):
        self.s = s
        self.piece: MtPiece | None = None
        if src.get("piece_seq"):
            self.piece = s.get(MtPiece, int(src["piece_seq"]))
            if self.piece is None:
                raise MtNotFound("not_found", "없는 피스입니다.")
            self.tag = s.get(MtIdtag, self.piece.tag_seq)
        elif src.get("tag_seq"):
            self.tag = s.get(MtIdtag, int(src["tag_seq"]))
            if self.tag is None:
                raise MtNotFound("not_found", "없는 식별표입니다.")
        else:
            raise MtBad("need_src", "자를 식별표나 피스를 고르십시오.")
        self.issue = s.get(MtIssue, self.tag.issue_seq)
        self.kind = "피스" if self.piece is not None else "식별표"

    def check(self) -> None:
        """원재가 `대조완료` 식별표 또는 `사용가능` 피스인가(7.15절). 아니면 거절."""
        s = self.s
        if is_consumable(s, self.tag.item_seq):
            raise MtReject("consumable", "용접재료는 자르지 않습니다. 불출은 04에서 합니다.")
        why = tag_block_reason(s, self.tag, self.issue) if self.piece is None else None
        if self.piece is not None:
            if self.issue is not None and self.issue.recv_status == _c("3509", "출고취소", s):
                raise MtReject("issue_canceled", "ERP에서 출고취소된 자재입니다.")
            name = _n(self.piece.status, s)
            if name != "사용가능":
                msg = {"이기대기": "이기 확인 전 피스는 자르지 않습니다.", "보류": f"보류된 피스입니다({self.piece.hold_reason or ''}).",
                       "분할": "이미 다시 자른 피스입니다.", "투입": "투입된 피스입니다.", "폐기": "폐기된 피스입니다."}.get(name or "", "쓸 수 없는 피스입니다.")
                code = {"이기대기": "transfer_unverified", "보류": "piece_hold"}.get(name or "", "piece_used")
                raise MtReject(code, msg)
        elif why is not None:
            raise MtReject(why[0], why[1])

    @property
    def unit_cd(self) -> str:
        return self.piece.unit_cd if self.piece is not None else self.tag.unit_cd


# ================================================================ 계산


def _plan(src: _Src, pieces: list[dict], *, stock_length_mm: int | None, use_qty: Any, loss_qty: Any, kerf_mm: int | None, s: Session) -> dict:
    """저장 없이 계산한다. `{is_len, consumed, kerf, kerf_total, loss, items: [{length_mm, qty, ...}], remnant: {length_mm, qty} | None, stock_mm}`."""
    if not pieces:
        raise MtBad("need_pieces", "피스를 한 개 이상 넣으십시오.")
    kerf = int(kerf_mm) if kerf_mm is not None else _sy.env_int("mt.cut_kerf_mm", 3, session=s)
    if kerf < 0:
        raise MtBad("bad_value", "절단 여유는 0 이상입니다.")
    is_len = src.unit_cd == "M"
    items: list[dict] = []
    for i, p in enumerate(pieces, start=1):
        if is_len:
            try:
                ln = int(p.get("length_mm"))
            except (TypeError, ValueError):
                raise MtBad("bad_value", f"{i}번째 피스의 길이(mm)를 넣으십시오.") from None
            if ln <= 0:
                raise MtBad("bad_value", f"{i}번째 피스의 길이는 0보다 커야 합니다.")
            items.append({"length_mm": ln, "qty": _q(Decimal(ln) / 1000)})
        else:
            q = dec(p.get("qty"), f"{i}번째 피스의 수량")
            if q <= 0:
                raise MtBad("bad_qty", f"{i}번째 피스의 수량은 0보다 커야 합니다.")
            ln = p.get("length_mm")
            items.append({"length_mm": int(ln) if ln not in (None, "") else None, "qty": _q(q)})
    piece_sum = sum((x["qty"] for x in items), Decimal("0"))
    remnant: dict | None = None
    if is_len:
        stock = src.piece.length_mm if src.piece is not None else (stock_length_mm or default_stock_length_mm(src.tag.item_seq, session=s))
        if not stock:
            raise MtBad("need_stock_length", "원재 길이(mm)를 넣으십시오.")
        stock = int(stock)
        consumed = src.piece.qty if src.piece is not None else _q(Decimal(stock) / 1000)
        lens = sum(x["length_mm"] for x in items)
        n = len(items)
        if lens + kerf * (n - 1) > stock:
            raise MtBad("over_length", f"피스 길이의 합과 절단 여유가 원재 길이({stock}mm)를 넘습니다.")
        rem_len = stock - lens - kerf * n
        if rem_len > 0:
            remnant = {"length_mm": rem_len, "qty": _q(Decimal(rem_len) / 1000)}
            kerf_total = kerf * n
        else:
            kerf_total = kerf * (n - 1)
        loss = consumed - piece_sum - (remnant["qty"] if remnant else Decimal("0"))
        if loss < 0:
            loss = Decimal("0")
        return {"is_len": True, "consumed": consumed, "kerf": kerf, "kerf_total": kerf_total, "loss": _q(loss), "items": items,
                "remnant": remnant, "stock_mm": stock}
    base = src.piece.qty if src.piece is not None else (dec(use_qty, "사용 수량") if use_qty not in (None, "") else piece_sum)
    lossq = dec(loss_qty, "손실 수량") if loss_qty not in (None, "") else Decimal("0")
    if lossq < 0:
        raise MtBad("bad_qty", "손실 수량은 0 이상입니다.")
    if piece_sum + lossq > base:
        raise MtBad("over_qty", f"피스 합과 손실이 사용 수량({base.normalize():f})을 넘습니다.")
    rem = base - piece_sum - lossq
    if rem > 0:
        remnant = {"length_mm": None, "qty": _q(rem)}
    return {"is_len": False, "consumed": _q(base), "kerf": kerf, "kerf_total": 0, "loss": _q(lossq), "items": items, "remnant": remnant,
            "stock_mm": None}


def mt_cut_preview(src: dict, pieces: list[dict], *, stock_length_mm: int | None = None, use_qty: Any = None, loss_qty: Any = None,
                   kerf_mm: int | None = None, session: Session | None = None) -> dict:
    """패널의 계산 표시. 저장하지 않는다. 출력 `{consumed_qty, kerf_mm, loss_qty, remnant: {length_mm, qty} | None, remain_qty}`."""
    s = _s(session)
    source = _Src(s, src)
    p = _plan(source, pieces, stock_length_mm=stock_length_mm, use_qty=use_qty, loss_qty=loss_qty, kerf_mm=kerf_mm, s=s)
    remain = source.tag.remain_qty - (p["consumed"] if source.piece is None else Decimal("0"))
    return {"consumed_qty": p["consumed"], "kerf_mm": p["kerf_total"], "loss_qty": p["loss"], "remnant": p["remnant"], "remain_qty": remain}


# ================================================================ 저장


def _method(s: Session, v: Any, what: str) -> str:
    if v in (None, ""):
        raise MtBad("need_method", f"{what}의 이기방법을 고르십시오.")
    t = str(v).strip()
    if len(t) == 7 and t.isdigit() and t.startswith("3513"):
        return t
    try:
        return _c("3513", t, s)
    except LookupError:
        raise MtBad("bad_value", f"{what}: 알 수 없는 이기방법입니다({t}).") from None


def _event(s: Session, kind: str, res: PpResult, worker_seq: int | None, term_seq: int | None, ref_seq: int, detail: str) -> None:
    s.add(PpEvent(occurred_at=clock.now(), plant_seq=res.plant_seq, crew_seq=res.crew_seq, term_seq=term_seq or res.term_seq, src_kind="POP",
                  worker_seq=worker_seq, event_kind=_c("3503", kind, s), wo_seq=res.wo_seq, result_seq=res.result_seq, ref_table="mt_cut",
                  ref_seq=ref_seq, detail=detail[:500]))


def _new_piece(s: Session, src: _Src, cut: MtCut, *, qty: Decimal, length_mm: int | None, dims: str | None, method: str, mark: str | None,
               location: str | None, remnant: bool, worker_seq: int | None, now) -> MtPiece:
    tag = src.tag
    piece_no = _sy.next_no("MT_PIECE", None, parent=tag.tag_no, session=s)
    verified = not _sy.env_bool("mt.transfer_verify_required", True, session=s)
    p = MtPiece(piece_no=piece_no, plant_seq=tag.plant_seq, tag_seq=tag.tag_seq, cut_seq=cut.cut_seq,
                parent_piece_seq=src.piece.piece_seq if src.piece is not None else None, item_seq=tag.item_seq, lot_no=tag.lot_no, heat_no=tag.heat_no,
                qty=qty, unit_cd=src.unit_cd, length_mm=length_mm, dims_text=(dims or None) and dims[:100], is_remnant=remnant,
                status=_c("3514", "사용가능" if verified else "이기대기", s), transfer_method=method,
                transfer_mark=((mark or "").strip() or f"{tag.heat_no} {piece_no}")[:100], transfer_by=worker_seq or 0, transfer_at=now,
                location=(location or None) and location[:50], print_count=0, pjt_no=tag.pjt_no, unit_no=tag.unit_no)
    s.add(p)
    s.flush()
    return p


def mt_cut_save(result_seq: int, src: dict, pieces: list[dict], ctx: dict, *, stock_length_mm: int | None = None, use_qty: Any = None,
                loss_qty: Any = None, kerf_mm: int | None = None, remnant: dict | None = None, remark: str | None = None,
                session: Session | None = None) -> dict:
    """절단 저장: 절단 기록 한 건 + 피스(순번 차례, 잔재는 끝) 채번. 열린 실적(`작업중`)에 묶는다.

    `pieces[]` = `{length_mm | qty, dims_text?, transfer_method★(이름 또는 코드), transfer_mark?(기본 "{용해번호} {피스번호}"), location?}`.
    `remnant` = `{transfer_method?(기본: 마지막 피스와 같게), transfer_mark?, location?}`.
    출력 `{cut_seq, consumed_qty, kerf_mm, loss_qty, pieces: [{piece_seq, piece_no, qty, length_mm, is_remnant, status, status_name}],
    remnant_length_mm, tag_remain_qty}`. 거절: `no_open_result`, `not_verified`·`mismatch`·`used_up`·`void`·`issue_canceled`(원 식별표), `consumable`,
    `transfer_unverified`·`piece_hold`·`piece_used`(원 피스), `over_qty`·`over_length`·`bad_qty`·`bad_value`·`need_*`(입력).
    """
    s = _s(session)
    res = s.get(PpResult, result_seq)
    if res is None or res.status != _c("3501", "작업중", s):
        raise MtReject("no_open_result", "열린 실적이 있어야 절단을 저장할 수 있습니다. 작업을 먼저 시작하십시오.")
    source = _Src(s, src)
    source.check()
    plan = _plan(source, pieces, stock_length_mm=stock_length_mm, use_qty=use_qty, loss_qty=loss_qty, kerf_mm=kerf_mm, s=s)
    methods = [_method(s, p.get("transfer_method"), f"{i}번째 피스") for i, p in enumerate(pieces, start=1)]
    tag = source.tag
    if source.piece is None and plan["consumed"] > tag.remain_qty:
        raise MtBad("over_qty", f"사용 수량이 식별표의 남은 수량({tag.remain_qty.normalize():f}{tag.unit_cd})을 넘습니다.")
    worker_seq, term_seq = ctx.get("worker_seq"), ctx.get("term_seq")
    now = clock.now()
    cut = MtCut(plant_seq=tag.plant_seq, src_kind=source.kind, tag_seq=tag.tag_seq, src_piece_seq=source.piece.piece_seq if source.piece else None,
                stock_length_mm=plan["stock_mm"], consumed_qty=plan["consumed"], kerf_mm=plan["kerf_total"], loss_qty=plan["loss"],
                result_seq=res.result_seq, wo_seq=res.wo_seq, crew_seq=res.crew_seq, term_seq=term_seq or res.term_seq or 0,
                cut_by=worker_seq or 0, cut_at=now, remark=(remark or None) and remark[:200])
    s.add(cut)
    s.flush()
    made: list[MtPiece] = []
    for p, it, method in zip(pieces, plan["items"], methods):
        made.append(_new_piece(s, source, cut, qty=it["qty"], length_mm=it["length_mm"], dims=p.get("dims_text"), method=method,
                               mark=p.get("transfer_mark"), location=p.get("location"), remnant=False, worker_seq=worker_seq, now=now))
    if plan["remnant"] is not None:
        rm = remnant or {}
        method = _method(s, rm.get("transfer_method") or pieces[-1].get("transfer_method"), "잔재")
        made.append(_new_piece(s, source, cut, qty=plan["remnant"]["qty"], length_mm=plan["remnant"]["length_mm"], dims=None, method=method,
                               mark=rm.get("transfer_mark"), location=rm.get("location"), remnant=True, worker_seq=worker_seq, now=now))
    if source.piece is not None:
        source.piece.status = _c("3514", "분할", s)
    else:
        tag.used_qty = tag.used_qty + plan["consumed"]
        tag.remain_qty = tag.qty - tag.used_qty
        if tag.remain_qty <= 0:
            tag.status = _c("3511", "사용완료", s)
    _event(s, "절단", res, worker_seq, term_seq, cut.cut_seq, f"{tag.tag_no} → 피스 {len(made)}개")
    s.flush()
    return {"cut_seq": cut.cut_seq, "consumed_qty": plan["consumed"], "kerf_mm": plan["kerf_total"], "loss_qty": plan["loss"],
            "pieces": [_piece_out(p, s) for p in made], "remnant_length_mm": plan["remnant"]["length_mm"] if plan["remnant"] else None,
            "tag_remain_qty": tag.remain_qty}


def _piece_out(p: MtPiece, s: Session) -> dict:
    return {"piece_seq": p.piece_seq, "piece_no": p.piece_no, "qty": p.qty, "length_mm": p.length_mm, "is_remnant": bool(p.is_remnant),
            "status": p.status, "status_name": _n(p.status, s), "transfer_mark": p.transfer_mark}


# ================================================================ 이기 확인·고치기·폐기·절단 취소


def mt_piece_transfer_verify(piece_seq: int, verifier_worker_seq: int | None, *, session: Session | None = None) -> dict:
    """이기 확인(7.15절): `이기대기` → `사용가능`. 이기한 사람과 다른 사람이어야 한다(`self_verify`).
    POP에서는 반장 확인 토큰이 가리키는 반장의 `worker_seq`를, 관리 화면에서는 로그인한 사람의 작업자 키를 넘긴다."""
    s = _s(session)
    p = s.get(MtPiece, piece_seq)
    if p is None:
        raise MtNotFound("not_found", "없는 피스입니다.")
    if verifier_worker_seq is None:
        raise MtForbidden("self_verify", "확인하는 사람을 알 수 없습니다.")
    if verifier_worker_seq == p.transfer_by:
        raise MtForbidden("self_verify", "자기가 이기한 피스는 자기가 확인할 수 없습니다.")
    if _n(p.status, s) != "이기대기":
        raise MtReject("bad_status", f"이기 확인할 수 있는 피스가 아닙니다(상태 {_n(p.status, s)}).")
    p.status = _c("3514", "사용가능", s)
    p.verified_by, p.verified_at = verifier_worker_seq, clock.now()
    s.flush()
    return {"piece_seq": p.piece_seq, "piece_no": p.piece_no, "status_name": "사용가능", "verified_by": verifier_worker_seq}


def mt_piece_edit(piece_seq: int, worker_seq: int | None, *, length_mm: int | None = None, qty: Any = None, dims_text: str | None = None,
                  transfer_method: Any = None, transfer_mark: str | None = None, location: str | None = None,
                  session: Session | None = None) -> dict:
    """이기 확인 전 고치기(7.15절): 자른 사람만, `이기대기`일 때만. 확인 뒤에는 고치지 않는다(폐기하고 다시 기록).
    길이 단위 피스는 길이를 고치면 수량이 따라 바뀐다. 용해번호·LotNo는 고칠 수 없다(식별표에서 물려받음)."""
    s = _s(session)
    p = s.get(MtPiece, piece_seq)
    if p is None:
        raise MtNotFound("not_found", "없는 피스입니다.")
    if _n(p.status, s) != "이기대기":
        raise MtReject("bad_status", "이기 확인 전(이기대기)인 피스만 고칠 수 있습니다.")
    if p.transfer_by != worker_seq:
        raise MtForbidden("not_cutter", "자른 사람만 고칠 수 있습니다.")
    if length_mm is not None:
        if p.unit_cd != "M":
            p.length_mm = int(length_mm)
        else:
            if int(length_mm) <= 0:
                raise MtBad("bad_value", "길이는 0보다 커야 합니다.")
            p.length_mm = int(length_mm)
            p.qty = _q(Decimal(p.length_mm) / 1000)
    if qty is not None and p.unit_cd != "M":
        q = dec(qty)
        if q <= 0:
            raise MtBad("bad_qty", "수량은 0보다 커야 합니다.")
        p.qty = _q(q)
    if dims_text is not None:
        p.dims_text = dims_text[:100] or None
    if transfer_method not in (None, ""):
        p.transfer_method = _method(s, transfer_method, "피스")
    if transfer_mark is not None:
        if not transfer_mark.strip():
            raise MtBad("need_mark", "이기 표시를 넣으십시오.")
        p.transfer_mark = transfer_mark.strip()[:100]
    if location is not None:
        p.location = location.strip()[:50] or None
    s.flush()
    return _piece_out(p, s)


def mt_piece_scrap(piece_seq: int, reason: str, *, worker_seq: int | None, session: Session | None = None) -> dict:
    """피스 폐기(03-08 [폐기], 기능 `MT.PIECE.SCRAP`): 투입된 피스는 폐기할 수 없다(투입을 먼저 취소). 사유 필수."""
    s = _s(session)
    p = s.get(MtPiece, piece_seq)
    if p is None:
        raise MtNotFound("not_found", "없는 피스입니다.")
    if not (reason or "").strip():
        raise MtBad("need_reason", "폐기 사유를 넣으십시오.")
    name = _n(p.status, s)
    if name == "폐기":
        raise MtReject("bad_status", "이미 폐기한 피스입니다.")
    if s.scalar(select(func.count()).select_from(MtInput).where(MtInput.piece_seq == p.piece_seq, MtInput.status == _c("3516", "투입", s))) or name in ("투입", "분할"):
        raise MtReject("has_input", "투입·분할된 피스는 폐기할 수 없습니다. 투입을 먼저 취소하십시오.")
    p.status = _c("3514", "폐기", s)
    p.scrap_reason, p.scrapped_by, p.scrapped_at = reason.strip()[:200], worker_seq, clock.now()
    s.flush()
    return {"piece_seq": p.piece_seq, "piece_no": p.piece_no, "status_name": "폐기"}


CANCEL_MARK = "[취소]"


def mt_cut_cancel(cut_seq: int, reason: str, *, worker_seq: int | None, foreman_worker_seq: int | None = None,
                  session: Session | None = None) -> dict:
    """절단 취소(정함, 7.15절 "고치기"의 연장): 그 절단의 피스가 모두 아직 `이기대기`(이기 확인 전)이고 투입되지 않았을 때, 자른 사람(또는 반장 확인을 받은
    사람)이 한다. 피스·잔재는 `폐기`(사유 "절단 취소")가 되고 원재의 사용 수량·상태가 되돌아온다. 절단 기록은 지우지 않고 비고 앞에 `[취소]`를 붙인다."""
    s = _s(session)
    cut = s.get(MtCut, cut_seq)
    if cut is None:
        raise MtNotFound("not_found", "없는 절단 기록입니다.")
    if (cut.remark or "").startswith(CANCEL_MARK):
        raise MtReject("bad_status", "이미 취소한 절단입니다.")
    if not (reason or "").strip():
        raise MtBad("need_reason", "취소 사유를 넣으십시오.")
    if cut.cut_by != worker_seq and foreman_worker_seq is None:
        raise MtForbidden("not_cutter", "자른 사람이나 반장 확인을 받은 사람만 취소할 수 있습니다.")
    pieces = list(s.scalars(select(MtPiece).where(MtPiece.cut_seq == cut.cut_seq)))
    if any(_n(p.status, s) != "이기대기" for p in pieces):
        raise MtReject("transfer_done", "이기 확인 뒤이거나 쓴 피스가 있어 절단을 취소할 수 없습니다. 피스를 폐기하십시오.")
    now = clock.now()
    for p in pieces:
        p.status = _c("3514", "폐기", s)
        p.scrap_reason, p.scrapped_by, p.scrapped_at = f"절단 취소: {reason.strip()}"[:200], worker_seq or foreman_worker_seq, now
    if cut.src_piece_seq:
        src = s.get(MtPiece, cut.src_piece_seq)
        if src is not None and _n(src.status, s) == "분할":
            src.status = _c("3514", "사용가능", s)
    else:
        tag = s.get(MtIdtag, cut.tag_seq)
        tag.used_qty = max(Decimal("0"), tag.used_qty - cut.consumed_qty)
        tag.remain_qty = tag.qty - tag.used_qty
        if _n(tag.status, s) == "사용완료" and tag.remain_qty > 0:
            tag.status = _c("3511", "대조완료", s)
    cut.remark = f"{CANCEL_MARK} {reason.strip()} {cut.remark or ''}".strip()[:200]
    res = s.get(PpResult, cut.result_seq)
    if res is not None:
        _event(s, "절단", res, worker_seq, None, cut.cut_seq, f"절단 취소 {cut.cut_seq}: {reason.strip()}")
    s.flush()
    return {"cut_seq": cut.cut_seq, "pieces": [_piece_out(p, s) for p in pieces]}


def mt_cut_summary(result_seq: int, *, session: Session | None = None) -> dict:
    """`@pop_panel('PP_CUT')`용: 그 실적의 절단 건수(취소 제외)와 마지막 절단. 절단이 있는 실적은 취소할 수 없다(7.8·7.15절)."""
    s = _s(session)
    cuts = [c for c in s.scalars(select(MtCut).where(MtCut.result_seq == result_seq).order_by(MtCut.cut_seq))
            if not (c.remark or "").startswith(CANCEL_MARK)]
    return {"count": len(cuts), "last_cut_seq": cuts[-1].cut_seq if cuts else None}
