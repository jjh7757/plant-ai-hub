"""결산 탭 2의 3. 프로젝트 원가 결산전표처리 (ERP 06 5.10절 탭 2의 3., 5.14절, 6.18절, 3.5절; 05 7.2절 6·7·8번).

세 단계가 같은 흐름이다: 결산 결과에서 내역(`co_cogs_slip`)을 만들고 → 05 `create_auto_slip`(원천 종류 `COCLOSE`, `close_run_seq`, 회계일 = 원가연월
말일) → `approve_slip`. 다시 돌리거나 취소하면 승인취소 → `delete_auto_slip` → 내역 삭제. 프로젝트원가결산전표처리 화면(`FrmWCOCloseSlip`)도
이 파일의 처리를 부른다.

| 전표처리구분 | 단계 | 05 전표유형 | 분개(차 / 대) | 한 행 |
|---|---|---|---|---|
| 프로젝트재료비대체 | 3-1) | 프로젝트재료비대체 | 원재료비·부재료비 / 원재료·부재료 | 품목자산분류 × 프로젝트 × 호기(출고 행의 호기) |
| 프로젝트원가대체 | 3-2) | 프로젝트원가전표 | 재공품 / 재료비·노무비·경비 집합계정 | 프로젝트 × 원가요소(5.14절 ③) |
| 프로젝트매출원가 | 3-3) | 프로젝트매출원가전표 | 제품매출원가 / 재공품 | 호기(5.14절 ③, 호기 0 = 프로젝트) |

- 계정은 원가전표대체계정(3.5절)에서 읽는다. 등록되지 않았으면 단계 오류다(확인할 수 없으면 통과로 두지 않는다). 05가 만든 전표의 계정이 내역과
  다르면(05 자동전표계정설정과 06 원가전표대체계정이 어긋남) 역시 오류로 막는다.
- 원천 키: 05의 같은 (원천 종류, 원천 키)에는 전표가 하나뿐인데 결산 실행 하나에 전표가 셋이라 `origin_seq = run_seq × 10 + 구분 번호(1·2·3)`로
  둔다 [자체]. `close_run_seq`는 `run_seq` 그대로다(회계실적 집계·재무/원가 비교가 이 전표를 빼는 열쇠).
- `item_class`(품목자산분류)는 01 `da_item_asset`의 키를 글자로 담는다(품목자산분류는 코드가 아니라 테이블이다) [자체].
- 금액이 음수(출고취소의 반대 매출원가, 7.7절)인 행은 05가 차대를 뒤집어 분개한다.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict

from ..ac import services as ac
from ..ac.models import AcAccount, AcSlip, AcSlipRow
from ..da.models import DaItem, DaItemAsset
from ..lg.models import LgStockLedger
from .close_data import biz_units_of
from .close_engine import (MSG_SKIP, RUN_STEPS, STEP_BY_CODE, StepContext, StepError, StepResult, get_run, invalidate, register_slip_probe,
                           register_step, step_index)
from .master_services import month_end
from .models import CoCloseRun, CoCloseStep, CoCogsSlip, CoPjtCost, CoSlipAcct, CoUnitCost

ORIGIN = "COCLOSE"  # 05 `ORIGIN_KINDS`의 06 결산 원천
ELEMS = ("재료비", "노무비", "경비")


@dataclass(frozen=True)
class SlipKind:
    name: str  # 전표처리구분(`co_cogs_slip.slip_kind`)
    step: str
    slip_type: str  # 05 전표유형 이름
    no: int  # 원천 키의 끝자리
    desc: str  # 처리내역


MAT = SlipKind("프로젝트재료비대체", "T2_3_1_SLIP_MAT", "프로젝트재료비대체", 1, "프로젝트출고")
PJT = SlipKind("프로젝트원가대체", "T2_3_2_SLIP_PJT", "프로젝트원가전표", 2, "프로젝트원가대체")
COGS = SlipKind("프로젝트매출원가", "T2_3_3_SLIP_COGS", "프로젝트매출원가전표", 3, "프로젝트매출원가")
KINDS: dict[str, SlipKind] = {k.name: k for k in (MAT, PJT, COGS)}
BY_NO = {k.no: k for k in KINDS.values()}


def kind_of(name: str | None) -> SlipKind:
    k = KINDS.get(name or "")
    if k is None:
        raise Conflict(f"전표처리구분은 {'·'.join(KINDS)} 중 하나입니다.")
    return k


def origin_seq(run: CoCloseRun, kind: SlipKind) -> int:
    return run.run_seq * 10 + kind.no


def decode(s: Session, oseq: int) -> tuple[CoCloseRun, SlipKind]:
    run = s.get(CoCloseRun, oseq // 10)
    kind = BY_NO.get(oseq % 10)
    if run is None or kind is None:
        raise Conflict(f"결산 전표의 원천 키 {oseq}에 맞는 결산 실행이 없습니다.")
    return run, kind


def slip_of(s: Session, run: CoCloseRun, kind: SlipKind) -> AcSlip | None:
    return s.scalars(select(AcSlip).where(AcSlip.origin_kind == ORIGIN, AcSlip.origin_seq == origin_seq(run, kind))).first()


def saved_rows(s: Session, run: CoCloseRun, kind: SlipKind) -> list[CoCogsSlip]:
    return list(s.scalars(select(CoCogsSlip).where(CoCogsSlip.run_seq == run.run_seq, CoCogsSlip.slip_kind == kind.name).order_by(CoCogsSlip.serl)))


# ------------------------------------------------------------------ 원가전표대체계정 (3.5절)

def slip_acct(s: Session, item_code: str) -> int:
    r = s.scalars(select(CoSlipAcct).where(CoSlipAcct.item_code == item_code, CoSlipAcct.use_yn.is_(True))).first()
    if r is None or not r.acct_seq:
        raise StepError(f"원가전표대체계정 '{item_code}'이(가) 등록되지 않았습니다. 원가전표대체계정등록에서 넣으십시오.")
    return r.acct_seq


def material_accts(s: Session) -> dict[int, int]:
    """프로젝트 재료비계정 행들: 재료비 계정 → 짝이 되는 재고 계정."""
    out = {}
    for r in s.scalars(select(CoSlipAcct).where(CoSlipAcct.item_code.like("프로젝트 재료비계정%"), CoSlipAcct.use_yn.is_(True))):
        if r.acct_seq:
            out[r.acct_seq] = r.inv_acct_seq
    return out


def _acct_name(s: Session, acct_seq: int | None) -> str:
    a = s.get(AcAccount, acct_seq) if acct_seq else None
    return a.acct_name if a else "(없음)"


# ------------------------------------------------------------------ 내역 만들기 (5.14절 ① 저장값이 아니라 결산 결과를 다시 읽는다)

def _project_info(s: Session, pjt_seq: int) -> tuple[int | None, int | None]:
    """(활동센터 코스트센터, 담당부서 = 프로젝트 책임부서)."""
    from ..pj import services as pj
    from . import services as co

    p = pj.current_project(s, pjt_seq)
    f = co.find_cost_center(s, "프로젝트", pjt_seq)
    return (f["cc_seq"] if f else None), (p.resp_dept_seq if p else None)


def _mat_rows(s: Session, run: CoCloseRun) -> list[dict]:
    """3-1): 그 달 단가가 정해진 프로젝트 출고(04 수불 원장, 4-2)와 같은 원천)를 품목자산분류 × 프로젝트 × 호기로 모은다."""
    biz = biz_units_of(s, run.acc_unit_seq)
    q = select(LgStockLedger).where(LgStockLedger.biz_unit_seq.in_(biz or [-1]), LgStockLedger.ym == run.yyyymm, LgStockLedger.src_kind == "PJOUT",
                                    LgStockLedger.io_dir == -1, LgStockLedger.pjt_seq.is_not(None), LgStockLedger.is_valued.is_(True))
    pairs = material_accts(s)
    groups: dict[tuple, int] = defaultdict(int)
    accts: dict[int, tuple[int, int]] = {}
    for r in s.scalars(q.order_by(LgStockLedger.ledger_seq)):
        it = s.get(DaItem, r.item_seq)
        asset = s.get(DaItemAsset, it.asset_seq) if it and it.asset_seq else None
        if r.amount is None:
            raise StepError(f"프로젝트출고(원장 {r.ledger_seq})의 출고금액이 없습니다. 단가계산을 먼저 하십시오.")
        if asset is None or not asset.material_acc_seq:
            raise StepError(f"품목자산분류 '{asset.asset_name if asset else '-'}'의 재료비 계정이 비어 있습니다.")
        if asset.asset_seq not in accts:
            dr = asset.material_acc_seq
            if dr not in pairs:
                raise StepError(f"원가전표대체계정에 프로젝트 재료비계정({_acct_name(s, dr)})이 없습니다(품목자산분류 '{asset.asset_name}').")
            cr = pairs[dr]
            if not cr or cr != asset.inv_acc_seq:
                raise StepError(f"품목자산분류 '{asset.asset_name}'의 재고 계정({_acct_name(s, asset.inv_acc_seq)})과 원가전표대체계정의 짝 계정"
                                f"({_acct_name(s, cr)})이 다릅니다.")
            accts[asset.asset_seq] = (dr, cr)
        groups[(asset.asset_seq, r.pjt_seq, r.unit_seq)] += int(r.amount)
    out = []
    for (asset_seq, pjt, unit), amt in sorted(groups.items(), key=lambda kv: tuple(x or 0 for x in kv[0])):
        if amt == 0:
            continue
        dr, cr = accts[asset_seq]
        out.append(dict(item_class=str(asset_seq), pjt_seq=pjt, unit_seq=unit, dr_acct_seq=dr, cr_acct_seq=cr, amt=amt))
    return out


def _pjt_rows(s: Session, run: CoCloseRun) -> list[dict]:
    """3-2): 프로젝트 원가(`co_pjt_cost`, 그 실행)를 프로젝트 × 원가요소로 모은다. 호기배부 쌍은 합이 0이라 그대로 더해도 된다."""
    wip = slip_acct(s, "프로젝트 재공품계정")
    elem = {code("8003", n, session=s): n for n in ELEMS}
    groups: dict[tuple[int, str], int] = defaultdict(int)
    for r in s.scalars(select(CoPjtCost).where(CoPjtCost.run_seq == run.run_seq, CoPjtCost.is_provisional.is_(False))):
        n = elem.get(r.cost_elem)
        if n is None:
            raise StepError(f"프로젝트 원가 행(프로젝트 {r.pjt_seq})의 원가요소를 알 수 없습니다.")
        groups[(r.pjt_seq, n)] += int(r.amt or 0)
    pool = {n: slip_acct(s, f"{n}집합계정") for n in ELEMS if any(k[1] == n and v for k, v in groups.items())}
    out = []
    for (pjt, n), amt in sorted(groups.items(), key=lambda kv: (kv[0][0], ELEMS.index(kv[0][1]))):
        if amt:
            out.append(dict(pjt_seq=pjt, unit_seq=None, cost_elem=code("8003", n, session=s), dr_acct_seq=wip, cr_acct_seq=pool[n], amt=amt))
    return out


def _cogs_rows(s: Session, run: CoCloseRun) -> list[dict]:
    """3-3): 호기별 원가(`co_unit_cost`)의 매출원가를 호기마다 한 행으로. 호기 0(프로젝트 공통 잔여)은 호기 없는 행이다."""
    rows: dict[tuple[int, int], int] = defaultdict(int)
    for r in s.scalars(select(CoUnitCost).where(CoUnitCost.run_seq == run.run_seq)):
        rows[(r.pjt_seq, r.unit_seq or 0)] += int(r.cogs_amt or 0)
    if not any(rows.values()):
        return []
    dr, cr = slip_acct(s, "프로젝트 매출원가계정"), slip_acct(s, "프로젝트 재공품계정")
    return [dict(pjt_seq=pjt, unit_seq=unit or None, dr_acct_seq=dr, cr_acct_seq=cr, amt=amt)
            for (pjt, unit), amt in sorted(rows.items()) if amt]


BUILDERS = {MAT.name: _mat_rows, PJT.name: _pjt_rows, COGS.name: _cogs_rows}


def rebuild_rows(s: Session, run: CoCloseRun, kind: SlipKind) -> list[CoCogsSlip]:
    """내역을 지우고 결산 결과에서 다시 만든다. 전표가 있으면 막는다(5.14절 ②)."""
    if slip_of(s, run, kind) is not None:
        raise StepError("기존 전표를 지운 뒤 조회하십시오([결산처리취소]로 이 전표 단계를 지웁니다).")
    s.execute(delete(CoCogsSlip).where(CoCogsSlip.run_seq == run.run_seq, CoCogsSlip.slip_kind == kind.name))
    now = clock.now()
    out = []
    for i, r in enumerate(BUILDERS[kind.name](s, run), start=1):
        cc, dept = _project_info(s, r["pjt_seq"])
        row = CoCogsSlip(run_seq=run.run_seq, slip_kind=kind.name, serl=i, item_class=r.get("item_class"), proc_desc=kind.desc, pjt_seq=r["pjt_seq"],
                         unit_seq=r.get("unit_seq"), cost_elem=r.get("cost_elem"), dr_acct_seq=r["dr_acct_seq"], dr_amt=r["amt"],
                         cr_acct_seq=r["cr_acct_seq"], cr_amt=r["amt"], cc_seq=cc, dept_seq=dept, last_work_at=now)
        s.add(row)
        out.append(row)
    s.flush()
    return out


# ------------------------------------------------------------------ 전표 만들기·지우기 (05 처리를 부른다)

def build_request(s: Session, oseq: int, *, dept_seq: int | None = None, emp_seq: int | None = None,
                  remark: str | None = None) -> ac.AutoSlipRequest:
    """저장된 내역으로 05 자동전표 요청을 만든다(전표입력(자동전표) 창의 미리보기도 이것을 쓴다)."""
    run, kind = decode(s, oseq)
    rows = saved_rows(s, run, kind)
    if not rows:
        raise StepError(f"{kind.name} 내역이 없습니다. [내역조회] 뒤에 저장하십시오.")
    last = month_end(run.yyyymm)
    reps: dict[str, int] = {}
    lines = []
    for r in rows:
        line = ac.AutoSlipLine(amounts={"COST": int(r.dr_amt or 0)}, pjt_seq=r.pjt_seq, unit_seq=r.unit_seq or None, origin_serl=r.serl,
                               summary_vars={"원천일": last.isoformat()})
        if kind is MAT:  # 05가 품목자산분류의 처리계정(재료비·재고)으로 계정을 정하므로 그 분류의 품목 하나를 준다
            if r.item_class not in reps:
                it = s.scalars(select(DaItem.item_seq).where(DaItem.asset_seq == int(r.item_class)).order_by(DaItem.item_seq)).first()
                if it is None:
                    raise StepError(f"품목자산분류 {r.item_class}의 품목이 없습니다.")
                reps[r.item_class] = it
            line.item_seq = reps[r.item_class]
        elif kind is PJT:
            line.acct_seq = r.cr_acct_seq
        lines.append(line)
    return ac.AutoSlipRequest(slip_type=kind.slip_type, acc_unit_seq=run.acc_unit_seq, acct_date=last, origin_kind=ORIGIN, origin_seq=oseq,
                              lines=lines, dept_seq=dept_seq, emp_seq=emp_seq, remark=remark or f"{run.yyyymm} {kind.name} 결산 전표",
                              close_run_seq=run.run_seq)


def post(s: Session, run: CoCloseRun, kind: SlipKind, user_seq: int | None, *, approve: bool, dept_seq: int | None = None,
         emp_seq: int | None = None, remark: str | None = None) -> ac.AutoSlipResult:
    """저장된 내역으로 전표를 만들고(회계일 = 원가연월 말일), `approve`면 같은 사용자 이름으로 승인한다(05 3.5절). 내역에 전표행번호를 남긴다."""
    req = build_request(s, origin_seq(run, kind), dept_seq=dept_seq, emp_seq=emp_seq, remark=remark)
    res = ac.create_auto_slip(s, req, user_seq=user_seq)
    if approve and not res.is_approved:
        ac.approve_slip(s, res.slip_seq, user_seq=user_seq, approve_date=req.acct_date)
    link_rows(s, run, kind, res.slip_seq)
    return res


def link_rows(s: Session, run: CoCloseRun, kind: SlipKind, slip_seq: int) -> None:
    """내역 행마다 전표행번호를 잇고, 05가 만든 분개의 계정·금액이 내역과 같은지 본다(다르면 오류)."""
    srows = list(s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == slip_seq).order_by(AcSlipRow.serl)))
    rows = saved_rows(s, run, kind)
    allowed = {r.dr_acct_seq for r in rows} | {r.cr_acct_seq for r in rows}
    odd = sorted({_acct_name(s, x.acct_seq) for x in srows if x.acct_seq not in allowed})
    if odd:
        raise StepError(f"05가 만든 {kind.slip_type} 전표의 계정({', '.join(odd)})이 원가전표대체계정과 다릅니다. 05 자동전표계정설정과 06 원가전표대체계정을 맞추십시오.")
    for r in rows:
        line_acct = r.cr_acct_seq if kind is PJT else r.dr_acct_seq  # 행마다 한 줄씩 생기는 쪽
        hit = next((x for x in srows if x.origin_serl == r.serl and x.acct_seq == line_acct), None)
        amt = int(r.dr_amt or 0)
        if hit is None or abs(int(hit.dr_amt or 0) - int(hit.cr_amt or 0)) != abs(amt):
            raise StepError(f"{kind.name} 내역 {r.serl}행의 금액이 전표와 맞지 않습니다.")
        r.slip_seq, r.slip_serl, r.last_work_at = slip_seq, hit.serl, clock.now()
    total = sum(int(x.dr_amt or 0) for x in srows)
    if total != sum(int(x.cr_amt or 0) for x in srows):
        raise StepError("결산 전표의 차변과 대변 합이 다릅니다.")
    s.flush()


def remove_slip(s: Session, run: CoCloseRun, kind: SlipKind, user_seq: int | None) -> str | None:
    """그 구분의 결산 전표를 승인취소 → 05 `delete_auto_slip`으로 지우고 내역의 전표 키를 비운다. 지운 전표번호."""
    sl = slip_of(s, run, kind)
    if sl is None:
        return None
    if sl.is_approved:
        ac.cancel_slip_approval(s, sl.slip_seq, user_seq=user_seq)
    res = ac.delete_auto_slip(s, sl.slip_seq, origin_kind=ORIGIN, origin_seq=origin_seq(run, kind), user_seq=user_seq)
    if not res.ok:
        raise StepError(f"{kind.name} 전표 {res.slip_no}를 지울 수 없습니다: {res.reason}")
    for r in saved_rows(s, run, kind):
        r.slip_seq = r.slip_serl = None
    s.flush()
    return res.slip_no


# ------------------------------------------------------------------ 결산 단계

def _step(kind: SlipKind):
    def fn(ctx: StepContext) -> StepResult:
        remove_slip(ctx.s, ctx.run, kind, ctx.user_seq)
        rows = rebuild_rows(ctx.s, ctx.run, kind)
        if not rows:  # 3-3)은 매출원가가 있을 때만(조건 단계). 3-1)·3-2)도 원가가 없는 달은 만들 전표가 없다
            return StepResult(MSG_SKIP, skipped=True)
        res = post(ctx.s, ctx.run, kind, ctx.user_seq, approve=True)
        return StepResult(f"전표번호 : {res.slip_no} (승인)")
    return fn


def _cancel(kind: SlipKind):
    def fn(ctx: StepContext) -> None:
        remove_slip(ctx.s, ctx.run, kind, ctx.user_seq)
        ctx.s.execute(delete(CoCogsSlip).where(CoCogsSlip.run_seq == ctx.run.run_seq, CoCogsSlip.slip_kind == kind.name))
        ctx.s.flush()
    return fn


def _probe(kind: SlipKind):
    def fn(s: Session, run: CoCloseRun) -> list[str]:
        sl = slip_of(s, run, kind)
        return [sl.slip_no] if sl is not None else []
    return fn


for _k in KINDS.values():
    register_step(_k.step, _step(_k), _cancel(_k))
    register_slip_probe(_k.step, _probe(_k))


# ------------------------------------------------------------------ 05 원천 등록 (COCLOSE는 여기 한 곳에서만 등록한다)

def _decode_or_none(s: Session, oseq: int) -> tuple[CoCloseRun, SlipKind] | None:
    try:
        return decode(s, oseq)
    except Conflict:
        return None


def _on_posted(s: Session, oseq: int, slip_seq: int, slip_no: str) -> None:
    """05가 전표를 저장한 직후. 결산 단계·화면은 `link_rows`로 전표행번호까지 잇는다. 결산 실행에 맞지 않는 원천 키면 할 일이 없다."""
    got = _decode_or_none(s, oseq)
    if got is None:
        return
    for r in saved_rows(s, *got):
        r.slip_seq = slip_seq
    s.flush()


def _on_deleted(s: Session, oseq: int, slip_seq: int) -> bool:
    """05에서 결산 전표를 지웠을 때(4.4절 전표 삭제 통지): 내역의 전표 키를 비우고 그 전표 단계부터 완료를 끈다."""
    got = _decode_or_none(s, oseq)
    if got is None:  # 결산 실행에 매달리지 않은 원천 키: 비울 내역이 없다
        return True
    run, kind = got
    for r in saved_rows(s, run, kind):
        if r.slip_seq == slip_seq:
            r.slip_seq = r.slip_serl = None
    invalidate(s, run, kind.step, "전표가 지워졌습니다. 이 단계부터 다시 처리하십시오.")
    return True


ac.register_slip_origin(ORIGIN, build_request=lambda s, oseq: build_request(s, oseq), on_posted=_on_posted, on_deleted=_on_deleted)


# ------------------------------------------------------------------ 화면(프로젝트원가결산전표처리)이 쓰는 것

def steps_before_done(s: Session, run: CoCloseRun, kind: SlipKind) -> None:
    """전표 내역은 결산 결과에서 만들므로 그 앞 단계가 모두 완료여야 한다."""
    have = {r.step_code: r for r in s.scalars(select(CoCloseStep).where(CoCloseStep.run_seq == run.run_seq))}
    for d in RUN_STEPS[:step_index(kind.step)]:
        r = have.get(d.code)
        if r is None or not r.is_done:
            raise Conflict(f"앞 결산 단계 '{STEP_BY_CODE[d.code].name}'이(가) 완료되지 않았습니다. 프로젝트제조결산처리(통합)에서 먼저 처리하십시오.")


def run_for(s: Session, acc_unit_seq: int, yyyymm: str) -> CoCloseRun:
    run = get_run(s, acc_unit_seq, yyyymm)
    if run is None:
        raise Conflict(f"{yyyymm}에는 결산 실행이 없습니다. 프로젝트제조결산처리(통합)에서 먼저 처리하십시오.")
    return run


def elem_name(s: Session, cost_elem: str | None) -> str | None:
    return code_name(cost_elem, session=s) if cost_elem else None
