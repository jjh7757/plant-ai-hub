"""03 자재투입·투입 취소·투입 후보 (MES 03 7.16절, 9.6절 송신).

`mt/services.py`의 `mt_input_add`(9.9절)·`mt_lineage_input`이 이 파일을 부르고, POP P03-07(`mt/pop/inputs.py`)과 실적 취소(`pp`)도 부른다.
모두 키워드 인자 `session=`(없으면 `current_session()`), 커밋하지 않는다. 거절은 `MtReject`(코드)이고 POP은 `tag_services.to_http`로 바꾼다.

## 거절 코드 (정함, 03 12절)

`not_found`, `no_open_result`(열린 실적·오늘 종료한 실적이 아님), `paused`(정지 중), `need_src`, `bad_qty`, `over_qty`,
`not_issued`(출고 통지 없음), `issue_canceled`, `not_received`, `consumable`(용접재료 — 04 불출), `not_verified`·`mismatch`·`used_up`·`void`(식별표),
`transfer_unverified`·`piece_hold`·`piece_used`(피스), `lot_not_done`(생산 Lot이 완성이 아님), `other_wo`(다른 작업지시로 출고: `detail.confirmable`이
참이면 `confirm_other_wo`로 다시), `other_project`(다른 프로젝트·호기 — 언제나 막음), `bad_status`, `need_reason`, `need_foreman`(투입 취소의 반장 확인).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db import current_session

from ..md.models import MdCrew, MdItem
from ..md.services import shift_of
from ..pp.models import PpEvent, PpResult, PpStop
from ..sy import services as _sy
from ..wo.models import WoWorkorder
from .models import MtIdtag, MtInput, MtIssue, MtPiece, MtProdLot
from .services import MtReject
from .tag_services import MtBad, MtForbidden, MtNotFound, dec, is_consumable, refresh_issue, tag_block_reason


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _c(major: str, name: str, s: Session) -> str:
    return _sy.code(major, name, session=s)


def _n(cd: str | None, s: Session) -> str | None:
    return _sy.code_name(cd, session=s) if cd else None


def _work_date_now(s: Session, crew_seq: int) -> Any:
    now = clock.now()
    try:
        return shift_of(crew_seq, now, session=s)["work_date"]
    except Exception:  # noqa: BLE001
        return now.date()


def _event(s: Session, kind: str, r: PpResult, worker_seq: int | None, term_seq: int | None, inp: MtInput, detail: str) -> None:
    s.add(PpEvent(occurred_at=clock.now(), plant_seq=r.plant_seq, crew_seq=r.crew_seq, term_seq=term_seq or r.term_seq, src_kind="POP",
                  worker_seq=worker_seq, event_kind=_c("3503", kind, s), wo_seq=r.wo_seq, result_seq=r.result_seq, ref_table="mt_input",
                  ref_seq=inp.input_seq, good_qty=None, bad_qty=None, detail=detail[:500]))


# ================================================================ 대상 실적


def target_result(s: Session, result_seq: int) -> PpResult:
    """투입할 실적: 열린 실적(정지 중이면 막음) 또는 오늘 근무일에 종료한 실적(7.16절 "실적")."""
    r = s.get(PpResult, result_seq) if result_seq else None
    if r is None:
        raise MtNotFound("not_found", "없는 실적입니다.")
    st = _n(r.status, s)
    if st == "작업중":
        if s.scalar(select(PpStop.stop_seq).where(PpStop.result_seq == r.result_seq, PpStop.to_at.is_(None))) is not None:
            raise MtReject("paused", "작업정지 중에는 투입하지 않습니다. 정지를 해제하십시오.")
        return r
    if st == "종료" and r.work_date == _work_date_now(s, r.crew_seq):
        return r
    raise MtReject("no_open_result", "열린 실적 또는 오늘 종료한 실적에만 투입합니다.")


# ================================================================ 원천 해석과 막기 (7.16절)


class _Src:
    """투입 원천: 피스·식별표·생산 Lot. `issue`는 그 자재의 출고 통지."""

    def __init__(self, s: Session, src: dict):
        self.s = s
        self.piece = self.tag = self.lot = None
        self.issue: MtIssue | None = None
        src = src or {}
        if src.get("piece_seq"):
            self.piece = s.get(MtPiece, int(src["piece_seq"]))
            if self.piece is None:
                raise MtNotFound("not_found", "없는 피스입니다.")
            self.tag = s.get(MtIdtag, self.piece.tag_seq)
            self.kind = "피스"
        elif src.get("tag_seq"):
            self.tag = s.get(MtIdtag, int(src["tag_seq"]))
            if self.tag is None:
                raise MtNotFound("not_found", "없는 식별표입니다.")
            self.kind = "식별표"
        elif src.get("prod_lot_seq"):
            self.lot = s.get(MtProdLot, int(src["prod_lot_seq"]))
            if self.lot is None:
                raise MtNotFound("not_found", "없는 생산 Lot입니다.")
            self.kind = "생산Lot"
        else:
            raise MtBad("need_src", "투입할 피스·식별표·생산 Lot을 고르십시오.")
        if self.tag is not None:
            self.issue = s.get(MtIssue, self.tag.issue_seq)
        else:
            live = [i for i in s.scalars(select(MtIssue).where(MtIssue.prod_lot_seq == self.lot.prod_lot_seq).order_by(MtIssue.issue_seq.desc()))]
            ok = [i for i in live if _n(i.out_kind, s) == "출고" and _n(i.recv_status, s) != "출고취소"]
            self.issue = (ok or live or [None])[0]

    @property
    def plant_seq(self) -> int:
        """원천(피스·식별표·생산 Lot)이 놓인 공장."""
        if self.lot is not None:
            return self.lot.plant_seq
        return self.piece.plant_seq if self.piece is not None else self.tag.plant_seq

    @property
    def item_seq(self) -> int:
        return self.lot.item_seq if self.lot is not None else self.tag.item_seq

    @property
    def lot_no(self) -> str:
        return self.lot.lot_no if self.lot is not None else (self.piece.lot_no if self.piece is not None else self.tag.lot_no)

    @property
    def heat_no(self) -> str | None:
        if self.lot is not None:
            return None
        return self.piece.heat_no if self.piece is not None else self.tag.heat_no

    @property
    def unit_cd(self) -> str:
        if self.lot is not None:
            return self.issue.unit_cd if self.issue is not None else "EA"
        return self.piece.unit_cd if self.piece is not None else self.tag.unit_cd


def block_of(s: Session, src: _Src, wo: WoWorkorder | None) -> tuple[str, str, dict] | None:
    """투입을 막는 사유 `(코드, 문장, detail)`. 된다면 None. 다른 작업지시 출고의 `경고`는 `other_wo` + `confirmable`."""
    if is_consumable(s, src.item_seq):
        return "consumable", "용접재료 — 04 불출(P04-06)로 받으세요.", {}
    iss = src.issue
    if iss is None:
        return "not_issued", "ERP에서 출고되지 않은 자재입니다(출고 통지 없음).", {}
    if _n(iss.out_kind, s) != "출고" or _n(iss.recv_status, s) == "출고취소":
        return "issue_canceled", "ERP에서 출고취소된 자재입니다.", {}
    if _n(iss.recv_status, s) == "수령대기":
        return "not_received", "수령 확인 전 자재입니다.", {}
    if src.piece is not None:
        name = _n(src.piece.status, s)
        if name == "이기대기" and _sy.env_bool("mt.transfer_verify_required", True, session=s):
            return "transfer_unverified", "이기 확인 전 피스입니다.", {}
        if name not in ("사용가능", "이기대기"):
            code = {"보류": "piece_hold"}.get(name or "", "piece_used")
            msg = {"보류": f"보류된 피스입니다({src.piece.hold_reason or ''}).", "투입": "이미 투입된 피스입니다.", "분할": "다시 자른 피스입니다(하위 피스를 투입하십시오).",
                   "폐기": "폐기된 피스입니다."}.get(name or "", "쓸 수 없는 피스입니다.")
            return code, msg, {}
    elif src.tag is not None:
        why = tag_block_reason(s, src.tag, iss)
        if why is not None and not (why[0] == "not_verified" and _n(src.tag.status, s) == "발행"
                                    and not _sy.env_bool("mt.verify_before_input", True, session=s)):
            return why[0], why[1], {}
    else:
        if _n(src.lot.status, s) != "완성":
            return "lot_not_done", f"생산 Lot {src.lot.lot_no}이(가) 완성 상태가 아닙니다({_n(src.lot.status, s)}).", {}
    if wo is not None:
        same_pu = (iss.pjt_no or None) == (wo.pjt_no or None) and (iss.unit_no or None) == (wo.unit_no or None)
        if iss.wo_seq == wo.wo_seq:
            return None
        if not same_pu:
            return "other_project", "다른 프로젝트·호기로 출고된 자재입니다.", {}
        if iss.wo_seq is not None:
            mode = (_sy.env("mt.other_wo_input", "경고", session=s) or "경고").strip()
            other = s.get(WoWorkorder, iss.wo_seq)
            msg = f"다른 작업지시({other.erp_wo_no if other else iss.erp_wo_no})로 출고된 자재입니다."
            return "other_wo", msg, {"confirmable": mode != "막기", "other_wo_no": other.erp_wo_no if other else iss.erp_wo_no}
    return None


# ================================================================ 투입 (7.16절)


def input_add(result_seq: int, src: dict, qty: Any, ctx: dict, *, session: Session | None = None) -> int:
    """`mt_input_add(result_seq, src, qty, ctx)`의 본문. `ctx` = {worker_seq, term_seq, confirm_other_wo?}."""
    s = _s(session)
    ctx = dict(ctx or {})
    r = target_result(s, result_seq)
    wo = s.get(WoWorkorder, r.wo_seq)
    source = _Src(s, src)
    if source.plant_seq != r.plant_seq:  # 투입 대상의 공장은 실적의 공장이어야 한다(절단 `_src_check`와 같은 대조)
        raise MtForbidden("forbidden", "이 실적의 공장 자료가 아닙니다.")
    why = block_of(s, source, wo)
    other_wo = False
    if why is not None:
        code, msg, detail = why
        if code == "other_wo" and detail.get("confirmable") and ctx.get("confirm_other_wo"):
            other_wo = True
        else:
            raise MtReject(code, msg, detail)
    if source.piece is not None:
        q = source.piece.qty
    elif source.lot is not None:
        q = source.lot.qty
    else:
        q = dec(qty, "투입수량")
        if q <= 0:
            raise MtBad("bad_qty", "투입수량은 0보다 커야 합니다.")
        if q > source.tag.remain_qty:
            raise MtBad("over_qty", f"남은 수량({source.tag.remain_qty.normalize():f}{source.tag.unit_cd})을 넘습니다.")
    now = clock.now()
    wseq, tseq = ctx.get("worker_seq"), ctx.get("term_seq")
    inp = MtInput(plant_seq=r.plant_seq, result_seq=r.result_seq, wo_seq=r.wo_seq, input_kind=_c("3515", source.kind, s),
                  tag_seq=source.tag.tag_seq if source.tag is not None else None, piece_seq=source.piece.piece_seq if source.piece is not None else None,
                  prod_lot_seq=source.lot.prod_lot_seq if source.lot is not None else None, issue_seq=source.issue.issue_seq,
                  item_seq=source.item_seq, lot_no=source.lot_no, heat_no=source.heat_no, qty=q, unit_cd=source.unit_cd,
                  status=_c("3516", "투입", s), other_wo=other_wo, input_by=wseq or 0, input_at=now, term_seq=tseq, pjt_no=wo.pjt_no,
                  unit_no=wo.unit_no)
    s.add(inp)
    s.flush()
    if source.piece is not None:
        source.piece.status = _c("3514", "투입", s)
    elif source.lot is not None:
        source.lot.status = _c("3517", "상위투입", s)
        source.lot.used_input_seq, source.lot.used_wo_seq = inp.input_seq, wo.wo_seq
    else:
        t = source.tag
        t.used_qty = t.used_qty + q
        t.remain_qty = t.qty - t.used_qty
        if t.remain_qty <= 0:
            t.status = _c("3511", "사용완료", s)
        if source.issue is not None:
            refresh_issue(s, source.issue)
    r.last_activity_at = now
    no = source.piece.piece_no if source.piece is not None else (source.tag.tag_no if source.tag is not None else source.lot.lot_no)
    _event(s, "투입", r, wseq, tseq, inp, f"{source.kind} {no} {q.normalize():f}{inp.unit_cd}" + (" (다른 작업지시 출고)" if other_wo else ""))
    s.flush()
    if _n(r.status, s) == "종료":  # 이미 종료된 실적이면 바로 IF-MES-06(7.18절)
        from ..pp import outbound as ob

        ob.enqueue_input_key(s, r, inp.item_seq, inp.lot_no)
    return inp.input_seq


def revert_input(s: Session, inp: MtInput, worker_seq: int | None, reason: str) -> None:
    """투입 하나를 `취소`로 되돌린다(송신 없음): 피스 → 사용가능, 식별표 사용 수량 −, 생산 Lot → 완성."""
    now = clock.now()
    inp.status = _c("3516", "취소", s)
    inp.canceled_by, inp.canceled_at, inp.cancel_reason = worker_seq, now, reason[:200]
    if inp.piece_seq:
        p = s.get(MtPiece, inp.piece_seq)
        if p is not None and _n(p.status, s) == "투입":
            p.status = _c("3514", "사용가능", s)
    elif inp.prod_lot_seq:
        lot = s.get(MtProdLot, inp.prod_lot_seq)
        if lot is not None and lot.used_input_seq == inp.input_seq:
            lot.status = _c("3517", "완성", s)
            lot.used_input_seq = lot.used_wo_seq = None
    elif inp.tag_seq:
        t = s.get(MtIdtag, inp.tag_seq)
        if t is not None:
            t.used_qty = max(Decimal("0"), t.used_qty - inp.qty)
            t.remain_qty = t.qty - t.used_qty
            if _n(t.status, s) == "사용완료" and t.remain_qty > 0:
                t.status = _c("3511", "대조완료", s)
            iss = s.get(MtIssue, t.issue_seq)
            if iss is not None:
                refresh_issue(s, iss)
    s.flush()


def input_cancel(input_seq: int, reason: str, ctx: dict, *, session: Session | None = None) -> dict:
    """투입 취소(7.16절): 사유★. 같은 근무일이면 투입한 사람, 그 밖은 반장(그 작업반의 반장이거나 반장 확인 `foreman_worker_seq`).
    이미 보낸 투입이면 같은 키(실적번호 + 자재 + LotNo)로 남은 합(없으면 0)을 다시 보낸다. 출력 `{input_seq, status_name, seq_no}`."""
    s = _s(session)
    ctx = dict(ctx or {})
    inp = s.get(MtInput, input_seq)
    if inp is None:
        raise MtNotFound("not_found", "없는 투입입니다.")
    if _n(inp.status, s) != "투입":
        raise MtReject("bad_status", "이미 취소된 투입입니다.")
    if not (reason or "").strip():
        raise MtBad("need_reason", "투입 취소 사유를 넣으십시오.")
    r = s.get(PpResult, inp.result_seq)
    wseq = ctx.get("worker_seq")
    crew = s.get(MdCrew, r.crew_seq) if r else None
    leader = crew.leader_worker_seq if crew else None
    same_day = r is not None and r.work_date == _work_date_now(s, r.crew_seq)
    if not ((same_day and wseq is not None and wseq == inp.input_by) or (wseq is not None and wseq == leader)
            or ctx.get("foreman_worker_seq") is not None):
        raise MtForbidden("need_foreman", "같은 근무일의 자기 투입만 취소합니다. 그 밖은 반장 확인이 필요합니다.")
    revert_input(s, inp, wseq, reason.strip())
    if r is not None:
        _event(s, "투입취소", r, wseq, ctx.get("term_seq"), inp, f"{reason.strip()}")
    s.flush()
    seq = None
    if r is not None and _n(r.status, s) == "종료":
        from ..pp import outbound as ob

        seq = ob.enqueue_input_key(s, r, inp.item_seq, inp.lot_no)
    return {"input_seq": inp.input_seq, "status_name": "취소", "seq_no": seq}


# ================================================================ 조회


def _src_no(s: Session, inp: MtInput) -> dict:
    p = s.get(MtPiece, inp.piece_seq) if inp.piece_seq else None
    t = s.get(MtIdtag, inp.tag_seq) if inp.tag_seq else None
    lot = s.get(MtProdLot, inp.prod_lot_seq) if inp.prod_lot_seq else None
    return {"piece_no": p.piece_no if p else None, "tag_no": t.tag_no if t else None, "prod_lot_no": lot.lot_no if lot else None,
            "prod_lot_plan_seq": lot.plan_seq if lot else None, "mill_cert_no": t.mill_cert_no if t else None}


def input_rows(s: Session, q) -> list[dict]:
    """투입 행 → 화면 행(03-09·P03-07 [이 작업지시의 투입] 칸)."""
    from ..ifm.models import IfOutbox
    from ..md.models import MdWorker

    out = []
    for inp in s.scalars(q):
        item = s.get(MdItem, inp.item_seq)
        r = s.get(PpResult, inp.result_seq)
        who = s.get(MdWorker, inp.input_by) if inp.input_by else None
        sent = None
        if r is not None and item is not None:
            o = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-06", IfOutbox.if_key == f"{r.result_no}|{item.item_no}|{inp.lot_no}"[:100])
                          .order_by(IfOutbox.outbox_seq.desc())).first()
            sent = _n(o.state, s) if o else None
        out.append({"input_seq": inp.input_seq, "result_seq": inp.result_seq, "result_no": r.result_no if r else None, "wo_seq": inp.wo_seq,
                    "input_kind": inp.input_kind, "input_kind_name": _n(inp.input_kind, s), **_src_no(s, inp),
                    "item_seq": inp.item_seq, "item_no": item.item_no if item else None, "item_name": item.item_name if item else None,
                    "spec": item.spec if item else None, "lot_no": inp.lot_no, "heat_no": inp.heat_no, "qty": inp.qty, "unit_cd": inp.unit_cd,
                    "input_by": inp.input_by, "input_by_name": who.worker_name if who else None, "input_at": inp.input_at,
                    "status": inp.status, "status_name": _n(inp.status, s), "other_wo": bool(inp.other_wo), "send_state_name": sent,
                    "cancel_reason": inp.cancel_reason})
    return out


def inputs_of_wo(wo_seq: int, *, session: Session | None = None) -> list[dict]:
    s = _s(session)
    return input_rows(s, select(MtInput).where(MtInput.wo_seq == wo_seq).order_by(MtInput.input_at.desc(), MtInput.input_seq.desc()))


def lineage(wo_seq: int, *, session: Session | None = None) -> list[dict]:
    """`mt_lineage_input(wo_seq)`의 본문(9.9절). 취소 포함, 투입 일시 순."""
    from ..wo.models import WoPlan

    s = _s(session)
    out = []
    for inp in s.scalars(select(MtInput).where(MtInput.wo_seq == wo_seq).order_by(MtInput.input_at, MtInput.input_seq)):
        item = s.get(MdItem, inp.item_seq)
        r = s.get(PpResult, inp.result_seq)
        src = _src_no(s, inp)
        iss = s.get(MtIssue, inp.issue_seq) if inp.issue_seq else None
        plan = s.get(WoPlan, src["prod_lot_plan_seq"]) if src["prod_lot_plan_seq"] else None
        out.append({"input_seq": inp.input_seq, "result_no": r.result_no if r else None, "input_kind": inp.input_kind,
                    "input_kind_name": _n(inp.input_kind, s), "tag_no": src["tag_no"], "piece_no": src["piece_no"],
                    "prod_lot_no": src["prod_lot_no"], "prod_lot_plan_no": plan.erp_plan_no if plan else None,
                    "item_no": item.item_no if item else None, "item_name": item.item_name if item else None, "lot_no": inp.lot_no,
                    "heat_no": inp.heat_no, "mill_cert_no": src["mill_cert_no"] or (iss.mill_cert_no if iss else None),
                    "attach_group_seq": iss.attach_group_seq if iss else None, "qty": inp.qty, "unit_cd": inp.unit_cd,
                    "input_at": inp.input_at, "status": inp.status, "status_name": _n(inp.status, s)})
    return out


def candidates(wo_seq: int, *, session: Session | None = None) -> list[dict]:
    """P03-07 [투입할 수 있는 자재]: 이 작업지시로 출고된 자재와 같은 프로젝트·호기의 작업지시 없는 출고(구분 `출고`, 수령 뒤).
    용접재료 식별표는 뺀다. 행 = 식별표(남은 수량 > 0)·그 피스(사용가능·이기대기·보류)·생산 Lot. 각 행에 `can_input`과 막는 사유를 싣는다."""
    s = _s(session)
    wo = s.get(WoWorkorder, wo_seq)
    if wo is None:
        return []
    out_cd = _c("3510", "출고", s)
    bad_recv = {_c("3509", "출고취소", s), _c("3509", "수령대기", s)}
    issues = [i for i in s.scalars(select(MtIssue).where(MtIssue.plant_seq == wo.plant_seq, MtIssue.out_kind == out_cd)
                                   .order_by(MtIssue.out_date.desc(), MtIssue.erp_out_no, MtIssue.erp_out_serl))
              if i.recv_status not in bad_recv and (i.wo_seq == wo.wo_seq or (i.wo_seq is None and (i.pjt_no or None) == (wo.pjt_no or None)
                                                                                 and (i.unit_no or None) == (wo.unit_no or None)))]
    rows: list[dict] = []
    for iss in issues:
        if is_consumable(s, iss.item_seq):
            continue
        item = s.get(MdItem, iss.item_seq)
        base = {"issue_seq": iss.issue_seq, "out_date": iss.out_date, "erp_out_no": iss.erp_out_no, "erp_out_serl": iss.erp_out_serl,
                "item_no": item.item_no if item else None, "item_name": item.item_name if item else None, "spec": item.spec if item else None,
                "lot_no": iss.lot_no, "heat_no": iss.heat_no, "unit_cd": iss.unit_cd}

        def add(kind: str, src: dict, **extra) -> None:
            why = block_of(s, _Src(s, src), wo)
            rows.append({**base, "kind": kind, **extra, "can_input": why is None or (why[0] == "other_wo" and why[2].get("confirmable")),
                         "block_code": why[0] if why else None, "block_message": why[1] if why else None})

        if iss.prod_lot_seq:
            lot = s.get(MtProdLot, iss.prod_lot_seq)
            if lot is not None and _n(lot.status, s) in ("완성", "생산중"):
                add("생산Lot", {"prod_lot_seq": lot.prod_lot_seq}, prod_lot_seq=lot.prod_lot_seq, prod_lot_no=lot.lot_no, remain_qty=lot.qty,
                    status_name=_n(lot.status, s))
            continue
        for t in s.scalars(select(MtIdtag).where(MtIdtag.issue_seq == iss.issue_seq).order_by(MtIdtag.tag_no)):
            tname = _n(t.status, s)
            if tname == "무효":
                continue
            if t.remain_qty > 0 and tname != "사용완료":
                add("식별표", {"tag_seq": t.tag_seq}, tag_seq=t.tag_seq, tag_no=t.tag_no, heat_no=t.heat_no, remain_qty=t.remain_qty,
                    status_name=tname)
            for p in s.scalars(select(MtPiece).where(MtPiece.tag_seq == t.tag_seq).order_by(MtPiece.piece_no)):
                if _n(p.status, s) not in ("사용가능", "이기대기", "보류"):
                    continue
                add("피스", {"piece_seq": p.piece_seq}, tag_seq=t.tag_seq, tag_no=t.tag_no, piece_seq=p.piece_seq, piece_no=p.piece_no,
                    length_mm=p.length_mm, remain_qty=p.qty, is_remnant=bool(p.is_remnant), status_name=_n(p.status, s))
    return rows


def scan_block(code: str, wo_seq: int, *, session: Session | None = None) -> dict | None:
    """QR 글 → 투입 원천과 막는 사유(P03-07 [투입] 창). `mt_scan_resolve`와 같은 규칙. 없으면 None."""
    from .services import mt_scan_resolve

    s = _s(session)
    hit = mt_scan_resolve(code, session=s)
    if hit is None:
        return None
    key = {"피스": "piece_seq", "식별표": "tag_seq", "생산Lot": "prod_lot_seq"}[hit["kind"]]
    src = {key: hit["seq"]}
    source = _Src(s, src)
    wo = s.get(WoWorkorder, wo_seq)
    if wo is not None and source.plant_seq != wo.plant_seq:  # 다른 공장의 식별표·피스·Lot 정보는 돌려주지 않는다(없는 것과 같다)
        return None
    why = block_of(s, source, wo)
    return {**hit, "src": src, "can_input": why is None or (why[0] == "other_wo" and why[2].get("confirmable")),
            "block_code": why[0] if why else None, "block_message": why[1] if why else None, "confirmable": bool(why and why[2].get("confirmable"))}

