"""구매(pu)의 코드도움·코드도움 종류(`register_lookup`)와 다른 모듈의 검사에 거는 확장점 (ERP 03 9.2절, 모듈 구현 안내 6절).

이 파일은 `codehelps/` 안에 있어 앱이 뜰 때 불러오는 것만으로 등록된다.

- 코드도움 종류 `pu_req`·`pu_appro`·`pu_po`·`pu_delv`·`pu_in`: 문서 번호 찾기(조회조건의 발주번호 등). 행 키는 `{종류}_seq`·`{종류}_cd`(번호)·`{종류}_nm`(거래처 이름, 요청·품의는 번호).
  `ctx`로 `biz_unit_seq`·`cust_seq`·`doc_kind`(GEN·PJT)를 줄 수 있다. 사용 중지 개념이 없는 문서이므로 모두 낸다.
- `register_in_use_check`: 구매 문서가 쓴 거래처·창고·품목·단위는 01 화면에서 지우지 못한다.
- `register_item_unit_use_check`: 구매 문서가 쓴 (품목, 단위)의 환산값을 바꾸지 못한다.
- `register_bom_progress_source`(02 `pj/services.py`): 재료자원 진행수량에 구매요청 + 외주계약요청 수량을 넣는다. `bom_progress_total`이
  외주 몫(`os.services.contract_request_progress`)까지 합쳐 주므로 외주는 따로 등록하지 않는다(두 번 세지 않는다).
- `register_slip_origin("PUSETTLE", build_request=…, on_posted=…, on_deleted=…)`(05 `ac/services.py`): 전표 창의 분개 요청(`build_request`), 전표가 저장되면
  정산에 전표를 남기고 입고 행을 `정산`으로(`on_posted`), 전표입력에서 구매매입정산처리 전표를 지우면 정산의 `slip_seq`·`slip_no`를 비운다(`on_deleted`).
  같은 원천 종류를 다시 등록하면 앞의 등록이 지워지므로 이 한 곳에서만 등록한다.
"""

from __future__ import annotations

from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from plant_common.screen import HelpRequest, codehelp

from ....lookups import register_lookup
from ...ac.services import register_slip_origin
from ...da.models import DaCust
from ...da.services import register_in_use_check, register_item_unit_use_check
from ...pj import services as pj
from ...pj.services import register_bom_progress_source
from ..models import (
    PuAppro, PuApproRow, PuDelv, PuDelvRow, PuIn, PuInRow, PuPo, PuPoRow, PuPrice, PuReq, PuReqRow, PuSettle,
    PuSettleRow,
)
from ..services import SRC_SETTLE, bom_progress_total, receive_slip_deleted
from ..settle_services import build_request as settle_build_request
from ..settle_services import on_posted as settle_on_posted

# (종류, 머리 모델, 키 칸, 번호 칸, 날짜 칸, 거래처 칸 또는 None, 이름, 명세 모델)
DOCS = [
    ("pu_req", PuReq, "req_seq", "req_no", "req_date", None, "구매요청", PuReqRow),
    ("pu_appro", PuAppro, "appro_seq", "appro_no", "appro_date", None, "구매품의", PuApproRow),
    ("pu_po", PuPo, "po_seq", "po_no", "po_date", "cust_seq", "구매발주", PuPoRow),
    ("pu_delv", PuDelv, "delv_seq", "delv_no", "delv_date", "cust_seq", "구매납품", PuDelvRow),
    ("pu_in", PuIn, "in_seq", "in_no", "in_date", "cust_seq", "구매입고", PuInRow),
]


def _make_help(kind, model, seq, no, date_col, cust_col, label, row_model):
    columns = [(f"{kind}_cd", f"{label}번호"), (f"{kind}_date", "일자"), (f"{kind}_nm", "거래처" if cust_col else "번호")]

    @codehelp(kind, columns=columns, value=f"{kind}_seq")
    def _help(h: HelpRequest) -> list[dict]:
        q = select(model).order_by(getattr(model, date_col).desc(), getattr(model, seq).desc())
        if h.ctx.get("biz_unit_seq"):
            q = q.where(model.biz_unit_seq == int(h.ctx["biz_unit_seq"]))
        if h.ctx.get("doc_kind") and hasattr(model, "doc_kind"):
            q = q.where(model.doc_kind == h.ctx["doc_kind"])
        if cust_col and h.ctx.get("cust_seq"):
            q = q.where(getattr(model, cust_col) == int(h.ctx["cust_seq"]))
        if h.q:
            q = q.where(getattr(model, no).contains(h.q))
        ok = pj.accessible_pjt_seqs(h.session, h.user) if h.user is not None else None
        if ok is not None:  # 프로젝트 행이 있는데 권한 있는 프로젝트의 행이 하나도 없는 문서는 번호도 내지 않는다(8.1절). 프로젝트 없는 문서는 낸다
            rk, rp = getattr(row_model, seq), row_model.pjt_seq
            q = q.where(or_(~exists().where(rk == getattr(model, seq), rp.is_not(None)),
                            exists().where(rk == getattr(model, seq), rp.in_(ok or [-1]))))
        rows = list(h.session.scalars(q.limit(h.limit)))
        names = {}
        if cust_col and rows:
            ids = {getattr(r, cust_col) for r in rows}
            names = {c.cust_seq: c.cust_name for c in h.session.scalars(select(DaCust).where(DaCust.cust_seq.in_(ids)))}
        return [{f"{kind}_seq": getattr(r, seq), f"{kind}_cd": getattr(r, no), f"{kind}_date": getattr(r, date_col),
                 f"{kind}_nm": names.get(getattr(r, cust_col)) if cust_col else getattr(r, no)} for r in rows]

    register_lookup(kind, model, seq, no, no)
    return _help


for _d in DOCS:
    _make_help(*_d)


# ---------------------------------------------------------------- 다른 모듈의 검사에 거는 확장점


def _used(s: Session, *conds) -> bool:
    """(모델 칸 == 값) 조건 중 하나라도 맞는 행이 있는가."""
    for col, val in conds:
        if s.scalars(select(col).where(col == val).limit(1)).first() is not None:
            return True
    return False


def _cust_in_use(s: Session, cust_seq: int) -> str | None:
    used = _used(s, (PuPrice.cust_seq, cust_seq), (PuPo.cust_seq, cust_seq), (PuDelv.cust_seq, cust_seq),
                 (PuIn.cust_seq, cust_seq), (PuSettle.cust_seq, cust_seq), (PuReqRow.cust_seq, cust_seq),
                 (PuApproRow.cust_seq, cust_seq))
    return "구매 문서나 구매단가가 쓴 거래처입니다." if used else None


def _wh_in_use(s: Session, wh_seq: int) -> str | None:
    used = _used(s, (PuReqRow.wh_seq, wh_seq), (PuApproRow.wh_seq, wh_seq), (PuPoRow.wh_seq, wh_seq),
                 (PuDelvRow.wh_seq, wh_seq), (PuInRow.wh_seq, wh_seq))
    return "구매 문서가 쓴 창고입니다." if used else None


def _item_in_use(s: Session, item_seq: int) -> str | None:
    used = _used(s, (PuPrice.item_seq, item_seq), (PuReqRow.item_seq, item_seq), (PuApproRow.item_seq, item_seq),
                 (PuPoRow.item_seq, item_seq), (PuDelvRow.item_seq, item_seq), (PuInRow.item_seq, item_seq),
                 (PuSettleRow.item_seq, item_seq))
    return "구매 문서나 구매단가가 쓴 품목입니다." if used else None


def _unit_in_use(s: Session, unit_seq: int) -> str | None:
    used = _used(s, (PuPrice.pu_unit, unit_seq), (PuReqRow.unit_code, unit_seq), (PuApproRow.pu_unit, unit_seq),
                 (PuPoRow.unit_code, unit_seq), (PuDelvRow.unit_code, unit_seq), (PuInRow.unit_code, unit_seq))
    return "구매 문서가 쓴 단위입니다." if used else None


def _item_unit_in_use(s: Session, item_seq: int, unit_seq: int) -> str | None:
    pairs = [(PuPrice, "item_seq", "pu_unit"), (PuReqRow, "item_seq", "unit_code"), (PuApproRow, "item_seq", "pu_unit"),
             (PuPoRow, "item_seq", "unit_code"), (PuDelvRow, "item_seq", "unit_code"), (PuInRow, "item_seq", "unit_code")]
    for m, ic, uc in pairs:
        q = select(getattr(m, ic)).where(getattr(m, ic) == item_seq, getattr(m, uc) == unit_seq).limit(1)
        if s.scalars(q).first() is not None:
            return "구매 문서가 쓴 단위입니다."
    return None


register_in_use_check("da_cust", _cust_in_use)
register_in_use_check("da_wh", _wh_in_use)
register_in_use_check("da_item", _item_in_use)
register_in_use_check("da_unit", _unit_in_use)
register_item_unit_use_check(_item_unit_in_use)


# ---------------------------------------------------------------- 02·05가 열어 둔 등록 자리 (다른 02~06 모듈을 import해도 되는 단계)

register_bom_progress_source(bom_progress_total)  # 02 재료자원 진행수량 갱신(구매요청 + 외주계약요청). 같은 함수는 한 번만 걸린다


def _on_settle_slip_deleted(s: Session, origin_seq: int, slip_seq: int) -> bool:
    """05 `on_deleted(s, origin_seq, slip_seq)` 모양으로 `receive_slip_deleted`를 감싼다(원천 종류는 등록 이름이 정한다)."""
    return receive_slip_deleted(s, SRC_SETTLE, origin_seq, slip_seq)


# 05의 register_slip_origin은 원천 종류마다 세 처리를 한꺼번에 등록한다(다시 부르면 앞의 등록이 지워진다). 여기가 PUSETTLE의 유일한 등록 자리다.
register_slip_origin(SRC_SETTLE, build_request=settle_build_request, on_posted=settle_on_posted, on_deleted=_on_settle_slip_deleted)
