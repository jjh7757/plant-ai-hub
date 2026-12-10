"""자재·상품 단가계산 (ERP 06 7.1·7.2절, 5.10절 탭 1의 1-4)·2-1)·2-2), 6.14절 `co_pjt_stock_price`).

- 단가 풀은 품목 × 프로젝트(`pool_pjt_seq`, 0 = 공용)다. 호기는 풀을 나누지 않는다. 풀 안에서는 월총평균이다.
- 실적집계(1-4)는 수량과 입고 금액만 채운 풀 행을 만들고(출고 금액 0), 단가계산(2-1·2-2)이 단가·출고 금액·기말을 채우고
  04 수불 단가 되쓰기(`lg.services.write_back_prices`)와 02 출고 단가 되쓰기(`pj.services.write_back_out_price`)를 부른다.
- 평가대상이 아닌 수불 행(`is_valued = 0`, 사내제작 품목 등)은 금액 계산에 넣지 않는다. 그 품목의 풀은 수량만(`is_qty_only`, 7.2절).
- 마감구분(04 `item_close_kind`)이 `자재`인 품목이 자재 단계, `제상품`인 품목이 상품 단계의 대상이다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..da.models import DaItem, DaItemAsset
from ..lg import services as lg
from ..lg.models import LgStockLedger
from .close_data import ZERO, biz_units_of, round_won
from .close_engine import StepContext, StepError, prior_run
from .master_services import get_env
from .models import CoPjtStockPrice

MAT, GDS = lg.CLOSE_KIND_MATERIAL, lg.CLOSE_KIND_GOODS
PRICE_Q = Decimal("0.0001")

IN_KINDS = {"구매입고", "기타입고", "기초재고", "실사조정입고"}
SKIP_KINDS = {"이동입고", "이동출고"}  # 같은 풀 안에서 창고만 옮긴다
EVAL_KEY = {"자재": "MAT_EVAL_METHOD", "상품": "GOODS_EVAL_METHOD", "제품": "PROD_EVAL_METHOD"}
AVG_METHODS = {"월총평균법", "프로젝트개별법"}  # 1차는 풀 안 월총평균만(7.1절)


def _d(v) -> Decimal:
    return Decimal(str(v)) if v is not None else ZERO


@dataclass
class Pool:
    item_seq: int
    pool_pjt: int
    eval_method: str
    is_qty_only: bool = False
    begin_qty: Decimal = ZERO
    begin_amt: int = 0
    prev_price: Decimal | None = None
    in_qty: Decimal = ZERO
    in_amt: int = 0
    prod_in_qty: Decimal = ZERO
    trans_in: list = field(default_factory=list)  # (입고 원장 행, 보내는 풀 키, 짝 출고 원장 키)
    outs: list = field(default_factory=list)  # 프로젝트출고
    others: list = field(default_factory=list)  # 기타출고 등
    trans_outs: list = field(default_factory=list)
    # 계산 결과
    unit_price: Decimal | None = None
    trans_in_amt: int = 0
    amounts: dict = field(default_factory=dict)  # 원장 키 → 금액
    rounding_amt: int = 0
    priced: bool = False

    def q(self, rows) -> Decimal:
        return sum((_d(r.qty) for r in rows), ZERO)

    @property
    def trans_in_qty(self) -> Decimal:
        return self.q(r for r, _k, _o in self.trans_in)

    @property
    def end_qty(self) -> Decimal:
        return (self.begin_qty + self.in_qty + self.trans_in_qty + self.prod_in_qty
                - self.q(self.outs) - self.q(self.others) - self.q(self.trans_outs))

    def amt(self, rows) -> int:
        return sum(self.amounts.get(r.ledger_seq, 0) for r in rows)


def _item_kinds(s: Session, item_seqs: set[int]) -> dict[int, str]:
    return {i: lg.item_close_kind(s, i) for i in item_seqs}


def _env(ctx: StepContext, key: str) -> str:
    row = get_env(ctx.s, ctx.company_seq, key)
    if row is None or not row.env_value:
        raise StepError(f"원가계산체계의 {key} 값이 비어 있습니다. 원가계산체계정의에서 정하십시오.")
    return row.env_value


def check_methods(ctx: StepContext, kind: str) -> str:
    """평가법 확인(3.2절, 7.1절). 자재는 프로젝트개별법, 상품은 월총평균법만 1차에 계산한다."""
    if kind == MAT:
        v = _env(ctx, "MAT_EVAL_METHOD")
        if v != "프로젝트개별법":
            raise StepError(f"자재재고자산평가법이 '{v}'입니다. 1차의 자재단가계산은 프로젝트개별법만 계산합니다.")
        return v
    v = _env(ctx, "GOODS_EVAL_METHOD")
    if v != "월총평균법":
        raise StepError(f"상품재고자산평가법이 '{v}'입니다. 1차는 월총평균법만 계산합니다.")
    return v


def _common_method(ctx: StepContext, item: DaItem, cache: dict) -> str:
    """공용 재고 풀의 평가법: 품목자산분류의 평가구분(01 `eval_group`)이 가리키는 원가계산체계의 평가법. 1차는 월총평균만."""
    from plant_common.codes import code_name

    asset = ctx.s.get(DaItemAsset, item.asset_seq) if item and item.asset_seq else None
    group = code_name(asset.eval_group, session=ctx.s) if asset and asset.eval_group else "자재"
    key = EVAL_KEY.get(group, "MAT_EVAL_METHOD")
    if key not in cache:
        cache[key] = _env(ctx, key)
    if cache[key] not in AVG_METHODS:
        raise StepError(f"공용 재고({item.item_no})의 평가법이 '{cache[key]}'입니다. 1차는 월총평균만 계산합니다.")
    return "월총평균"


def build_pools(ctx: StepContext, kind: str) -> dict[tuple[int, int], Pool]:
    """그 달 수불 원장과 앞 결산 실행의 기말로 풀을 만든다(수량·입고 금액까지). 계산 순서·단가는 `price_pools`."""
    s = ctx.s
    biz = biz_units_of(s, ctx.acc_unit_seq)
    rows = list(s.scalars(select(LgStockLedger).where(LgStockLedger.biz_unit_seq.in_(biz or [-1]), LgStockLedger.ym == ctx.yyyymm)
                          .order_by(LgStockLedger.io_date, LgStockLedger.ledger_seq)))
    kinds = _item_kinds(s, {r.item_seq for r in rows})
    rows = [r for r in rows if kinds[r.item_seq] == kind and r.is_stocked]  # 재고관리를 하지 않는 품목(호기 등)은 재고 평가 대상이 아니다
    prev = prior_run(s, ctx.acc_unit_seq, ctx.yyyymm)
    prev_rows = list(s.scalars(select(CoPjtStockPrice).where(CoPjtStockPrice.run_seq == prev.run_seq))) if prev else []
    pk = _item_kinds(s, {r.item_seq for r in prev_rows})
    prev_rows = [r for r in prev_rows if pk[r.item_seq] == kind]
    items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_({r.item_seq for r in rows} | {r.item_seq for r in prev_rows} or {-1})))}
    method_cache: dict = {}
    pools: dict[tuple[int, int], Pool] = {}

    def pool(item_seq: int, pjt: int | None) -> Pool:
        k = (item_seq, int(pjt or 0))
        if k not in pools:
            label = ("프로젝트개별법" if k[1] else _common_method(ctx, items.get(item_seq), method_cache)) if kind == MAT else "월총평균"
            pools[k] = Pool(item_seq, k[1], label)
        return pools[k]

    for p in prev_rows:
        if _d(p.end_qty) == 0 and int(p.end_amt or 0) == 0:
            continue
        pl = pool(p.item_seq, p.pool_pjt_seq)
        pl.begin_qty, pl.begin_amt, pl.is_qty_only = _d(p.end_qty), int(p.end_amt or 0), bool(p.is_qty_only)
        pl.prev_price = _d(p.unit_price) if p.unit_price is not None else None
    if prev is None:
        _begin_from_ledger(ctx, kind, biz, pool)

    names = {k.code: k.name for k in lg.IO_KINDS.values()}
    trf_out = {(r.src_seq, r.src_serl): r for r in rows if r.src_kind == "LGTRF" and r.io_dir < 0}
    valued_seen: set[tuple[int, int]] = set()
    for r in rows:
        name = names.get(r.io_kind, r.io_kind)
        if name in SKIP_KINDS:
            continue
        pl = pool(r.item_seq, r.pjt_seq)
        if r.is_valued:
            valued_seen.add((pl.item_seq, pl.pool_pjt))
        if r.io_dir > 0:
            if name == "대체입고":
                o = trf_out.get((r.src_seq, r.src_serl))
                if o is None:
                    raise StepError(f"대체입고(원장 {r.ledger_seq})의 짝이 되는 대체출고가 그 달에 없습니다.")
                pl.trans_in.append((r, (o.item_seq, int(o.pjt_seq or 0)), o.ledger_seq))
            elif name in IN_KINDS or (name == "생산입고" and r.is_valued):
                pl.in_qty += _d(r.qty)
                if r.is_valued:
                    if r.amount is None:
                        raise StepError(f"{name} 수불(원장 {r.ledger_seq}, 품목 {_no(items, r.item_seq)})에 금액이 없어 단가를 계산할 수 없습니다.")
                    pl.in_amt += int(r.amount)
            elif name == "생산입고":
                pl.prod_in_qty += _d(r.qty)
            else:
                raise StepError(f"{name} 수불(원장 {r.ledger_seq})은 1차 단가계산이 다루지 않는 입고입니다(2차).")
        elif name == "프로젝트출고":
            pl.outs.append(r)
        elif name == "대체출고":
            pl.trans_outs.append(r)
        else:
            pl.others.append(r)
    moved = {(r.item_seq, int(r.pjt_seq or 0)) for r in rows if names.get(r.io_kind) not in SKIP_KINDS}
    for k, pl in pools.items():
        if k in valued_seen:
            pl.is_qty_only = False
        elif k in moved:  # 그 달 행이 모두 평가대상이 아니다 → 수량관리(7.2절)
            pl.is_qty_only = True
    return pools


def _no(items: dict, item_seq: int) -> str:
    it = items.get(item_seq)
    return it.item_no if it else str(item_seq)


def _begin_from_ledger(ctx: StepContext, kind: str, biz: list[int], pool) -> None:
    """앞 결산 실행이 없을 때(첫 결산)의 기초: 그 달 이전 수불 원장 누계. 금액은 평가대상 행의 금액 누계이고, 출고 금액이 되쓰이지 않은
    행이 있으면 이전 입고의 평균 단가 × 기초수량으로 매긴다 [자체]."""
    s = ctx.s
    rows = list(s.scalars(select(LgStockLedger).where(LgStockLedger.biz_unit_seq.in_(biz or [-1]), LgStockLedger.ym < ctx.yyyymm)))
    kinds = _item_kinds(s, {r.item_seq for r in rows})
    acc: dict[tuple[int, int], dict] = {}
    for r in rows:
        if kinds[r.item_seq] != kind or not r.is_stocked:
            continue
        k = (r.item_seq, int(r.pjt_seq or 0))
        a = acc.setdefault(k, {"q": ZERO, "amt": 0, "in_q": ZERO, "in_amt": 0, "missing": False, "valued": False})
        a["q"] += _d(r.qty) * r.io_dir
        if r.is_valued:
            a["valued"] = True
            if r.amount is None:
                a["missing"] = a["missing"] or r.io_dir < 0
            else:
                a["amt"] += int(r.amount) * r.io_dir
                if r.io_dir > 0:
                    a["in_q"] += _d(r.qty)
                    a["in_amt"] += int(r.amount)
    for k, a in acc.items():
        if a["q"] == 0:
            continue
        pl = pool(*k)
        pl.begin_qty = a["q"]
        pl.is_qty_only = not a["valued"]
        if a["valued"]:
            pl.begin_amt = round_won(a["q"] * Decimal(a["in_amt"]) / a["in_q"]) if a["missing"] and a["in_q"] else a["amt"]


def price_pools(pools: dict[tuple[int, int], Pool]) -> None:
    """7.1절 계산. 공용 풀을 먼저, 대체입고는 보내는 풀의 당월 단가로. 같은 달 서로 대체(순환)는 2차라 오류로 멈춘다."""
    order = sorted(pools, key=lambda k: (k[1] != 0, k))
    pending = list(order)
    while pending:
        progressed = False
        for k in list(pending):
            senders = {snd for _r, snd, _o in pools[k].trans_in if snd != k and snd in pools}
            if all(pools[x].priced for x in senders):
                _price_one(pools, pools[k])
                pending.remove(k)
                progressed = True
        if not progressed:
            raise StepError("같은 달에 프로젝트 풀끼리 서로 대체한 자재가 있어 계산 순서를 정할 수 없습니다(전월 단가 적용은 2차).")


def _price_one(pools: dict, pl: Pool) -> None:
    pl.priced = True
    if pl.is_qty_only:
        return
    for r, snd, out_key in pl.trans_in:
        pl.trans_in_amt += pools[snd].amounts.get(out_key, 0) if snd in pools else 0
    total_qty = pl.begin_qty + pl.in_qty + pl.trans_in_qty
    total_amt = Decimal(pl.begin_amt + pl.in_amt + pl.trans_in_amt)
    outs = sorted(pl.outs + pl.others + pl.trans_outs, key=lambda r: (r.io_date, r.ledger_seq))
    out_qty = sum((_d(r.qty) for r in outs), ZERO)
    if total_qty > 0:
        pl.unit_price = (total_amt / total_qty).quantize(PRICE_Q, rounding=ROUND_HALF_UP)
    if not outs:
        return
    if total_qty <= 0 or out_qty > total_qty:
        raise StepError(f"품목 {pl.item_seq}·풀 {pl.pool_pjt or '공용'}: 기초와 입고보다 많이 출고되어 단가를 계산할 수 없습니다.")
    out_total = round_won(total_amt * out_qty / total_qty)
    run = 0
    for r in outs[:-1]:
        a = round_won(total_amt * _d(r.qty) / total_qty)
        pl.amounts[r.ledger_seq] = a
        run += a
    last = outs[-1]
    pl.amounts[last.ledger_seq] = out_total - run
    pl.rounding_amt = pl.amounts[last.ledger_seq] - round_won(total_amt * _d(last.qty) / total_qty)


# ------------------------------------------------------------------ 결과 행과 되쓰기

def delete_rows(ctx: StepContext, kind: str) -> None:
    s = ctx.s
    rows = list(s.scalars(select(CoPjtStockPrice).where(CoPjtStockPrice.run_seq == ctx.run.run_seq)))
    kinds = _item_kinds(s, {r.item_seq for r in rows})
    for r in rows:
        if kinds[r.item_seq] == kind:
            s.delete(r)
    s.flush()


def write_rows(ctx: StepContext, kind: str, pools: dict[tuple[int, int], Pool], *, priced: bool) -> int:
    """풀 행(6.14절)을 다시 쓴다. `priced`가 아니면 출고 금액·단가·기말금액은 비워 둔다(단가계산 전, NEEDS 6절 '수량만 채워 둔 행')."""
    delete_rows(ctx, kind)
    n = 0
    for (item, pjt), pl in sorted(pools.items()):
        qo = pl.is_qty_only
        row = CoPjtStockPrice(run_seq=ctx.run.run_seq, item_seq=item, pool_pjt_seq=pjt, eval_method=pl.eval_method, is_qty_only=qo,
                              begin_qty=pl.begin_qty, begin_amt=None if qo else pl.begin_amt, in_qty=pl.in_qty, in_amt=None if qo else pl.in_amt,
                              trans_in_qty=pl.trans_in_qty, trans_in_amt=None if qo else (pl.trans_in_amt if priced else 0),
                              prod_in_qty=pl.prod_in_qty, out_qty=pl.q(pl.outs), other_out_qty=pl.q(pl.others), trans_out_qty=pl.q(pl.trans_outs),
                              end_qty=pl.end_qty)
        if not qo:
            row.out_amt = pl.amt(pl.outs) if priced else 0
            row.other_out_amt = pl.amt(pl.others) if priced else 0
            row.trans_out_amt = pl.amt(pl.trans_outs) if priced else 0
            if priced:
                row.unit_price = pl.unit_price
                row.end_amt = pl.begin_amt + pl.in_amt + pl.trans_in_amt - row.out_amt - row.other_out_amt - row.trans_out_amt
                row.rounding_amt = pl.rounding_amt
        ctx.s.add(row)
        n += 1
    ctx.s.flush()
    return n


def write_back(ctx: StepContext, pools: dict[tuple[int, int], Pool]) -> int:
    """4.5절: 04 수불(출고·대체·기타출고 행, 대체입고 행)과 02 프로젝트 출고 행에 단가·금액을 되쓴다."""
    from ..pj import services as pj

    wb: list[lg.PriceWriteBack] = []
    for pl in pools.values():
        if pl.is_qty_only:
            continue
        for r in pl.outs + pl.others + pl.trans_outs:
            if r.is_valued:
                wb.append(lg.PriceWriteBack(unit_price=pl.unit_price or ZERO, amount=pl.amounts.get(r.ledger_seq, 0), ledger_seq=r.ledger_seq))
                if r.src_kind == "PJOUT":
                    pj.write_back_out_price(ctx.s, r.src_seq, r.src_serl, pl.unit_price or ZERO, pl.amounts.get(r.ledger_seq, 0))
        for r, snd, out_key in pl.trans_in:
            if r.is_valued and snd in pools:
                wb.append(lg.PriceWriteBack(unit_price=pools[snd].unit_price or ZERO, amount=pools[snd].amounts.get(out_key, 0), ledger_seq=r.ledger_seq))
    return lg.write_back_prices(ctx.s, rows=wb, acc_unit_seq=ctx.acc_unit_seq, ym=ctx.yyyymm) if wb else 0


def clear_write_back(ctx: StepContext, kind: str) -> int:
    """결산처리취소(4.5절 끝 문장): 같은 되쓰기 처리를 빈 값으로 다시 불러 04·02의 칸을 비운다."""
    from ..pj import services as pj

    s = ctx.s
    biz = biz_units_of(s, ctx.acc_unit_seq)
    rows = list(s.scalars(select(LgStockLedger).where(LgStockLedger.biz_unit_seq.in_(biz or [-1]), LgStockLedger.ym == ctx.yyyymm,
                                                      LgStockLedger.is_valued.is_(True))))
    kinds = _item_kinds(s, {r.item_seq for r in rows})
    wb = []
    for r in rows:
        if kinds[r.item_seq] != kind or (r.io_dir > 0 and r.src_kind != "LGTRF") or r.src_kind == "LGMOV":
            continue
        if r.unit_price is None and r.amount is None:
            continue
        wb.append(lg.PriceWriteBack(unit_price=None, amount=None, ledger_seq=r.ledger_seq))
        if r.src_kind == "PJOUT":
            pj.write_back_out_price(s, r.src_seq, r.src_serl, None, None)
    return lg.write_back_prices(s, rows=wb, acc_unit_seq=ctx.acc_unit_seq, ym=ctx.yyyymm) if wb else 0


def has_target(ctx: StepContext, kind: str) -> bool:
    """조건 단계의 대상: 그 달 그 마감구분의 수불이 있거나 앞 결산에서 넘어온 기말이 있다."""
    return bool(build_pools(ctx, kind))
