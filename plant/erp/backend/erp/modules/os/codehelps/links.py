"""외주(os)의 코드도움·`register_lookup`과 다른 모듈의 검사에 거는 확장점 (ERP 03 9.2절, 모듈 구현 안내 6절).

- 코드도움 종류 `os_creq`(외주계약요청번호), `os_contract`(계약번호 + 차수; 현재 차수만 낸다). 행 키는 `{종류}_seq`·`{종류}_cd`·`{종류}_nm`.
  `os_contract`의 `_cd`는 계약번호, `_nm`은 계약명이고 `rev`를 함께 싣는다.
- `register_in_use_check`·`register_item_unit_use_check`: 외주 문서가 쓴 거래처·품목·단위는 01 화면에서 지우지 못한다.
- `register_slip_origin("OSSETTLE", on_deleted=…)`(05 `ac/services.py`): 전표입력에서 외주정산처리 전표를 지우면 정산의 `slip_seq`·`slip_no`를 비운다.
  재료자원 진행수량은 구매 쪽 `bom_progress_total`이 외주계약요청까지 합쳐 02에 등록하므로 여기서 따로 등록하지 않는다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.screen import HelpRequest, codehelp

from ....lookups import register_lookup
from ...ac.services import register_slip_origin
from ...da.services import register_in_use_check, register_item_unit_use_check
from ..models import OsContract, OsContractItem, OsContractReq, OsContractReqRow, OsSettle, OsSettleRow
from ..services import SRC_SETTLE, receive_slip_deleted


@codehelp("os_creq", columns=[("os_creq_cd", "계약요청번호"), ("os_creq_date", "계약요청일"), ("os_creq_nm", "요청명")],
          value="os_creq_seq")
def creq_help(h: HelpRequest) -> list[dict]:
    q = select(OsContractReq).order_by(OsContractReq.creq_date.desc(), OsContractReq.creq_seq.desc())
    if h.ctx.get("biz_unit_seq"):
        q = q.where(OsContractReq.biz_unit_seq == int(h.ctx["biz_unit_seq"]))
    if h.q:
        q = q.where(OsContractReq.creq_no.contains(h.q))
    return [{"os_creq_seq": r.creq_seq, "os_creq_cd": r.creq_no, "os_creq_date": r.creq_date, "os_creq_nm": r.req_name}
            for r in h.session.scalars(q.limit(h.limit))]


@codehelp("os_contract", columns=[("os_contract_cd", "계약번호"), ("rev", "차수"), ("os_contract_nm", "계약명")],
          value="os_contract_seq")
def contract_help(h: HelpRequest) -> list[dict]:
    q = select(OsContract).where(OsContract.is_current == True).order_by(  # noqa: E712
        OsContract.ctr_date.desc(), OsContract.ctr_seq.desc())
    if h.ctx.get("biz_unit_seq"):
        q = q.where(OsContract.biz_unit_seq == int(h.ctx["biz_unit_seq"]))
    if h.ctx.get("cust_seq"):
        q = q.where(OsContract.cust_seq == int(h.ctx["cust_seq"]))
    if h.q:
        q = q.where(OsContract.ctr_no.contains(h.q) | OsContract.ctr_name.contains(h.q))
    return [{"os_contract_seq": r.ctr_seq, "os_contract_cd": r.ctr_no, "rev": r.rev, "os_contract_nm": r.ctr_name}
            for r in h.session.scalars(q.limit(h.limit))]


register_lookup("os_creq", OsContractReq, "creq_seq", "creq_no", "req_name")
register_lookup("os_contract", OsContract, "ctr_seq", "ctr_no", "ctr_name")


def _any(s: Session, *conds) -> bool:
    return any(s.scalars(select(col).where(col == val).limit(1)).first() is not None for col, val in conds)


def _cust_in_use(s: Session, cust_seq: int) -> str | None:
    return "외주 문서가 쓴 거래처입니다." if _any(s, (OsContract.cust_seq, cust_seq), (OsSettle.cust_seq, cust_seq)) else None


def _item_in_use(s: Session, item_seq: int) -> str | None:
    used = _any(s, (OsContractReqRow.item_seq, item_seq), (OsContractItem.item_seq, item_seq), (OsSettleRow.item_seq, item_seq))
    return "외주 문서가 쓴 품목입니다." if used else None


def _unit_in_use(s: Session, unit_seq: int) -> str | None:
    return "외주 문서가 쓴 단위입니다." if _any(s, (OsContractItem.price_unit, unit_seq)) else None


def _item_unit_in_use(s: Session, item_seq: int, unit_seq: int) -> str | None:
    q = select(OsContractItem.item_seq).where(OsContractItem.item_seq == item_seq, OsContractItem.price_unit == unit_seq).limit(1)
    return "외주 문서가 쓴 단위입니다." if s.scalars(q).first() is not None else None


register_in_use_check("da_cust", _cust_in_use)
register_in_use_check("da_item", _item_in_use)
register_in_use_check("da_unit", _unit_in_use)
register_item_unit_use_check(_item_unit_in_use)


def _on_settle_slip_deleted(s: Session, origin_seq: int, slip_seq: int) -> bool:
    """05 `on_deleted(s, origin_seq, slip_seq)` 모양으로 `receive_slip_deleted`를 감싼다."""
    return receive_slip_deleted(s, SRC_SETTLE, origin_seq, slip_seq)


register_slip_origin(SRC_SETTLE, on_deleted=_on_settle_slip_deleted)
