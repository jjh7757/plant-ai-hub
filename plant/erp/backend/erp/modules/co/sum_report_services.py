"""결산 결과 조회 화면 셋의 읽기 처리 (ERP 06 5.18·5.19·5.20절). 이 파일은 계산하지 않고 **읽기만 한다**.

읽는 결과 테이블은 결산 처리(다른 묶음)가 6절 표대로 채운다. 이 화면들이 기대하는 칸의 뜻은 각 함수 docstring과 `co/NEEDS.md` 6절에 적었다.

- 회계실적집계조회(5.18): `co_cc_cost`(자체발생 행) + 조회 때 05 `ac_slip`·`ac_slip_row`에서 집계한 회계발생금액.
- 배부내역조회(5.19): `co_cc_cost`(배부함·배부받음·자체발생), `co_alloc_method`(단계), 프로젝트→호기 배부는 `co_pjt_cost`·`co_unit_cost`.
- 프로젝트재고금액상세조회(5.20): `co_pjt_stock_price` + 조회 때 04 `lg_stock_ledger`에서 집계한 수불 기준 재고.
- 모든 결과는 회계단위 × 원가연월의 프로젝트 결산 실행(`co_close_run`, 결산구분 PJT) 행으로 찾는다. 실행이 없으면 빈 결과다.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.codes import code, code_name
from plant_common.web.principal import Principal

from ..ac.models import AcAccount, AcSlip, AcSlipRow
from ..da.models import DaBizUnit, DaItem, DaItemAsset
from ..lg import stock_services as ss
from ..lg.models import LgStockLedger
from ..pj import services as pj
from ..pj.models import PjProject
from .master_services import cost_scope_accounts, month_end
from .models import (CoAllocMethod, CoCcCost, CoCloseRun, CoCostAcct, CoCostCenter, CoPjtCost, CoPjtStockPrice, CoUnitCost)

ZERO = Decimal(0)


def month_start(yyyymm: str) -> date:
    return date(int(yyyymm[:4]), int(yyyymm[4:]), 1)


def pjt_run(s: Session, acc_unit_seq: int, yyyymm: str) -> CoCloseRun | None:
    """회계단위 × 원가연월의 프로젝트 결산 실행(결산구분 PJT). 없으면 None."""
    return s.scalars(select(CoCloseRun).where(CoCloseRun.acc_unit_seq == acc_unit_seq, CoCloseRun.yyyymm == yyyymm,
                                              CoCloseRun.close_kind == code("8004", "PJT", session=s))).first()


def _sum(rows: list[dict], names: list[str]) -> dict:
    return {n: sum((r.get(n) or 0 for r in rows), 0) for n in names}


# ------------------------------------------------------------------ 회계실적집계조회 (5.18)

ACCT_SUM_AMOUNTS = ["mfg_amt", "sga_amt", "pjt_mfg_amt", "pjt_sga_amt", "total_amt", "item_amt", "ledger_amt", "diff_amt"]


def ledger_by_cost_center(s: Session, acc_unit_seq: int, yyyymm: str, cc_seq: int | None = None) -> list[tuple[AcSlipRow, AcSlip]]:
    """회계발생금액의 원천: 그 달 승인된 전표 행 가운데 원가계정범위(제조원가명세서의 재료비·노무비·경비 계정)에 들고 코스트센터가 있는 행.
    결산이 만든 전표(`ac_slip.close_run_seq`가 있는 것)는 제외한다(자기가 만든 결과를 다시 세지 않는다)."""
    scope = list(cost_scope_accounts(s))
    q = (select(AcSlipRow, AcSlip).join(AcSlip, AcSlip.slip_seq == AcSlipRow.slip_seq)
         .where(AcSlip.acc_unit_seq == acc_unit_seq, AcSlip.is_approved == True, AcSlip.acct_date >= month_start(yyyymm),  # noqa: E712
                AcSlip.acct_date <= month_end(yyyymm), AcSlip.close_run_seq.is_(None), AcSlipRow.cc_seq.is_not(None),
                AcSlipRow.acct_seq.in_(scope or [-1])).order_by(AcSlip.slip_no, AcSlipRow.serl))
    if cc_seq is not None:
        q = q.where(AcSlipRow.cc_seq == cc_seq)
    return [(r, sl) for r, sl in s.execute(q)]


def acct_sum_rows(s: Session, acc_unit_seq: int, yyyymm: str, *, cc_class: str | None = None, both_only: bool = False) -> tuple[list[dict], dict]:
    """위 시트(코스트센터별). 열의 뜻:

    - 제조비용·판관비용 = 코스트센터의 `자체발생` 행 금액 중 원가계정의 비용구분(`co_cost_acct.cost_type`)이 제조·판관인 것의 합.
    - 프로젝트제조·판관비용 = 그중 `co_cc_cost.is_pjt`가 켜진 행(코스트센터가 프로젝트직접이거나 원가항목이 프로젝트·호기인 행).
    - 총금액 = 제조비용 + 판관비용. 원가항목비용 = 행에 프로젝트(`pjt_seq`)가 있는 금액.
    - 회계발생금액 = 조회 때 그 코스트센터의 전표 행(`ledger_by_cost_center`) 차변 − 대변. 차이금액 = 회계발생금액 − 총금액.
    """
    run = pjt_run(s, acc_unit_seq, yyyymm)
    if run is None:
        return [], {}
    mfg, sga = code("3001", "제조", session=s), code("3001", "판관", session=s)
    accts = {a.cost_acct_seq: a for a in s.scalars(select(CoCostAcct))}
    agg: dict[int, dict] = {}
    for r in s.scalars(select(CoCcCost).where(CoCcCost.run_seq == run.run_seq, CoCcCost.amt_kind == code("8006", "자체발생", session=s))):
        d = agg.setdefault(r.cc_seq, {"mfg_amt": 0, "sga_amt": 0, "pjt_mfg_amt": 0, "pjt_sga_amt": 0, "item_amt": 0})
        a, amt = accts.get(r.cost_acct_seq), int(r.amt or 0)
        if a is not None and a.cost_type == mfg:
            d["mfg_amt"] += amt
            d["pjt_mfg_amt"] += amt if r.is_pjt else 0
        elif a is not None and a.cost_type == sga:
            d["sga_amt"] += amt
            d["pjt_sga_amt"] += amt if r.is_pjt else 0
        if r.pjt_seq is not None:
            d["item_amt"] += amt
    ledger: dict[int, int] = {}
    for row, _slip in ledger_by_cost_center(s, acc_unit_seq, yyyymm):
        ledger[row.cc_seq] = ledger.get(row.cc_seq, 0) + int(row.dr_amt or 0) - int(row.cr_amt or 0)
    ids = set(agg) | set(ledger)
    ccs = {c.cc_seq: c for c in s.scalars(select(CoCostCenter).where(CoCostCenter.cc_seq.in_(ids or [-1])))}
    want_class = code("8001", cc_class, session=s) if cc_class and not str(cc_class).isdigit() else cc_class
    rows = []
    for cc_seq in sorted(ids, key=lambda i: (ccs[i].cc_code if i in ccs else "", i)):
        cc = ccs.get(cc_seq)
        if want_class and (cc is None or cc.cc_class != want_class):
            continue
        d = agg.get(cc_seq) or {"mfg_amt": 0, "sga_amt": 0, "pjt_mfg_amt": 0, "pjt_sga_amt": 0, "item_amt": 0}
        if both_only and not (d["mfg_amt"] and d["sga_amt"]):
            continue
        total = d["mfg_amt"] + d["sga_amt"]
        rows.append({"cc_seq": cc_seq, "cc_class": cc.cc_class if cc else None, **d, "total_amt": total, "ledger_amt": ledger.get(cc_seq, 0),
                     "diff_amt": ledger.get(cc_seq, 0) - total})
    return rows, _sum(rows, ACCT_SUM_AMOUNTS)


def acct_sum_slip_rows(s: Session, acc_unit_seq: int, yyyymm: str, cc_seq: int) -> list[dict]:
    """아래 왼쪽: 그 코스트센터의 회계 전표 행(계정과목, 비용구분, 차변, 대변, 잔액, 전표행번호)."""
    out = []
    acct_type = {a.acct_seq: a.cost_type for a in s.scalars(select(AcAccount))}
    for row, slip in ledger_by_cost_center(s, acc_unit_seq, yyyymm, cc_seq):
        dr, cr = int(row.dr_amt or 0), int(row.cr_amt or 0)
        out.append({"slip_seq": slip.slip_seq, "serl": row.serl, "acct_seq": row.acct_seq, "cost_type": row.cost_type or acct_type.get(row.acct_seq), "dr_amt": dr, "cr_amt": cr,
                    "bal_amt": dr - cr, "slip_row_no": f"{slip.slip_no}-{row.serl}"})
    return out


def acct_sum_cost_rows(s: Session, acc_unit_seq: int, yyyymm: str, cc_seq: int) -> list[dict]:
    """아래 오른쪽: 그 코스트센터의 원가계정별 자체발생 금액(원가계정과목, 제조/판관구분, 원가계정종류, 금액, 원가항목비용)."""
    run = pjt_run(s, acc_unit_seq, yyyymm)
    if run is None:
        return []
    accts = {a.cost_acct_seq: a for a in s.scalars(select(CoCostAcct))}
    agg: dict[int, dict] = {}
    for r in s.scalars(select(CoCcCost).where(CoCcCost.run_seq == run.run_seq, CoCcCost.cc_seq == cc_seq,
                                              CoCcCost.amt_kind == code("8006", "자체발생", session=s))):
        d = agg.setdefault(r.cost_acct_seq, {"amt": 0, "item_amt": 0})
        d["amt"] += int(r.amt or 0)
        d["item_amt"] += int(r.amt or 0) if r.pjt_seq is not None else 0
    out = []
    for seq in sorted(agg, key=lambda i: (accts[i].cost_acct_name if i in accts else "", i)):
        a = accts.get(seq)
        out.append({"cost_acct_seq": seq, "cost_type": a.cost_type if a else None, "cost_elem": a.cost_elem if a else None, **agg[seq]})
    return out


# ------------------------------------------------------------------ 배부내역조회 (5.19)

NODES = [("N1", "프로젝트공통 → 프로젝트간접/직접 배부", (1,)), ("N2", "프로젝트간접 → 프로젝트직접 배부", (2,)),
         ("N3", "프로젝트 → 호기 배부", None), ("N4", "코스트센터배부리스트확인", (1, 2, None))]
STEPS_OF = {nid: steps for nid, _label, steps in NODES}


def alloc_tree() -> list[dict]:
    return [{"node_id": nid, "node_label": label} for nid, label, _ in NODES]


def _methods(s: Session, rows: list[CoCcCost]) -> dict[int, CoAllocMethod]:
    ids = {r.method_seq for r in rows if r.method_seq}
    return {m.method_seq: m for m in s.scalars(select(CoAllocMethod).where(CoAllocMethod.method_seq.in_(ids or [-1])))}


def _cc_rows(s: Session, run: CoCloseRun) -> tuple[list[CoCcCost], dict[int, CoAllocMethod]]:
    rows = list(s.scalars(select(CoCcCost).where(CoCcCost.run_seq == run.run_seq).order_by(CoCcCost.cc_cost_seq)))
    return rows, _methods(s, rows)


def _step(r: CoCcCost, methods: dict[int, CoAllocMethod]) -> int | None:
    m = methods.get(r.method_seq) if r.method_seq else None
    return m.step_no if m else None


def _alloc_kinds(s: Session):
    return {k: code("8006", k, session=s) for k in ("자체발생", "배부받음", "배부함")}


def alloc_top_rows(s: Session, acc_unit_seq: int, yyyymm: str, node_id: str, user: Principal | None = None) -> list[dict]:
    """위 시트(보내는 코스트센터별). 열의 뜻 (코스트센터 배부 노드 N1·N2·N4):

    - 자체발생액 = `자체발생` 행의 합. 배부받은금액 = 이 노드의 단계보다 앞 단계에서 `배부받음` 행으로 받은 금액.
    - 배부대상금액 = 자체발생액 + 배부받은금액. 배부한금액 = 이 노드의 단계에서 `배부함` 행으로 보낸 금액. 차액 = 배부대상금액 − 배부한금액.
    - 단계는 행의 `method_seq`가 가리키는 배부방법(`co_alloc_method.step_no`)이다. 방법이 없는 배부함 행(미등록 코스트센터의 기준 배부)은 N4에만 나온다.
    프로젝트 → 호기 배부 노드(N3)는 프로젝트마다 한 행이다: 자체발생액 = 호기 없는(공통) 원가 중 자재출고·직접전표, 배부받은금액 = 공통 원가 중 코스트센터배부,
    배부한금액 = 호기배부 행 중 호기에 들어간 양수 금액. 배부방법 = 호기별 원가(`co_unit_cost`)의 배부기준.
    """
    run = pjt_run(s, acc_unit_seq, yyyymm)
    if run is None:
        return []
    if node_id == "N3":
        return _hogi_top_rows(s, run, user)
    steps = STEPS_OF.get(node_id)
    if steps is None:
        return []
    kinds = _alloc_kinds(s)
    rows, methods = _cc_rows(s, run)
    max_step = max(x for x in steps if x is not None)
    senders: dict[int, dict] = {}
    for r in rows:
        if r.amt_kind == kinds["배부함"] and _step(r, methods) in steps:
            senders.setdefault(r.cc_seq, {"own_amt": 0, "recv_amt": 0, "alloc_amt": 0, "methods": []})
    if None not in steps:  # 받는 쪽이 없어 하나도 배부하지 못한 보내는 코스트센터도 그 분류의 노드에 차액으로 보이게 한다(7.4절)
        from .alloc_services import SENDER_CLASS

        cls = {code("8001", SENDER_CLASS[st], session=s) for st in steps if st in SENDER_CLASS}
        sent_any = {r.cc_seq for r in rows if r.amt_kind == kinds["배부함"]}  # 조금이라도 보낸 코스트센터는 원래 노드(방법 없는 배부는 N4)에 나온다
        own_ccs = {r.cc_seq for r in rows if r.amt_kind in (kinds["자체발생"], kinds["배부받음"]) and r.pjt_seq is None and int(r.amt or 0)
                   and r.cc_seq not in sent_any}
        for c in s.scalars(select(CoCostCenter).where(CoCostCenter.cc_seq.in_(own_ccs or {-1}), CoCostCenter.cc_class.in_(cls or {""}))):
            senders.setdefault(c.cc_seq, {"own_amt": 0, "recv_amt": 0, "alloc_amt": 0, "methods": []})
    for r in rows:
        d = senders.get(r.cc_seq)
        if d is None:
            continue
        st = _step(r, methods)
        if r.amt_kind == kinds["자체발생"]:
            d["own_amt"] += int(r.amt or 0)
        elif r.amt_kind == kinds["배부받음"] and st is not None and st < max_step:
            d["recv_amt"] += int(r.amt or 0)
        elif r.amt_kind == kinds["배부함"] and st in steps:
            d["alloc_amt"] += int(r.amt or 0)
            m = methods.get(r.method_seq) if r.method_seq else None
            name = code_name(m.method, session=s) if m else None
            if name and name not in d["methods"]:
                d["methods"].append(name)
    for hidden in _hidden_activity_centers(s, user) & set(senders):
        del senders[hidden]  # 권한 없는 프로젝트의 활동센터가 보내는 행은 내지 않는다(02 8.3절)
    ccs = {c.cc_seq: c for c in s.scalars(select(CoCostCenter).where(CoCostCenter.cc_seq.in_(list(senders) or [-1])))}
    out = []
    for cc_seq in sorted(senders, key=lambda i: (ccs[i].cc_code if i in ccs else "", i)):
        d = senders[cc_seq]
        target = d["own_amt"] + d["recv_amt"]
        out.append({"node_id": node_id, "from_cc_seq": cc_seq, "pjt_seq": None, "method_nm": "/".join(d["methods"]) or None, "own_amt": d["own_amt"],
                    "recv_amt": d["recv_amt"], "target_amt": target, "alloc_amt": d["alloc_amt"], "diff_amt": target - d["alloc_amt"]})
    return out


def _hidden_activity_centers(s: Session, user: Principal | None) -> set[int]:
    """사용자가 프로젝트 권한이 없는 프로젝트의 활동센터(`co_cost_center.src_pjt_seq`가 그 프로젝트). 이 센터의 금액은 프로젝트의 금액이므로
    위·아래 시트에서 빼야 한다(02 8.3절). 화면이 넘긴 코스트센터 키를 그대로 믿으면 권한 없는 프로젝트의 센터를 직접 불러 볼 수 있다."""
    if user is None:
        return set()
    ok = pj.accessible_pjt_seqs(s, user)
    if ok is None:
        return set()
    return {c.cc_seq for c in s.scalars(select(CoCostCenter).where(CoCostCenter.src_pjt_seq.is_not(None))) if c.src_pjt_seq not in ok}


def _hogi_costs(s: Session, run: CoCloseRun, pjt_seq: int | None = None) -> list[CoPjtCost]:
    q = select(CoPjtCost).where(CoPjtCost.run_seq == run.run_seq, CoPjtCost.is_provisional == False)  # noqa: E712
    if pjt_seq is not None:
        q = q.where(CoPjtCost.pjt_seq == pjt_seq)
    return list(s.scalars(q.order_by(CoPjtCost.pjt_cost_seq)))


def _activity_center(s: Session, pjt_seq: int) -> int | None:
    return s.scalar(select(CoCostCenter.cc_seq).where(CoCostCenter.src_pjt_seq == pjt_seq).order_by(CoCostCenter.cc_seq))


def _hogi_top_rows(s: Session, run: CoCloseRun, user: Principal | None = None) -> list[dict]:
    kinds = {k: code("8013", k, session=s) for k in ("자재출고", "직접전표", "코스트센터배부", "호기배부")}
    per: dict[int, dict] = {}
    for r in _hogi_costs(s, run):
        d = per.setdefault(r.pjt_seq, {"own_amt": 0, "recv_amt": 0, "alloc_amt": 0, "has": False})
        if r.src_kind == kinds["호기배부"]:
            d["has"] = True
            if r.unit_seq is not None and int(r.amt or 0) > 0:
                d["alloc_amt"] += int(r.amt or 0)
        elif r.unit_seq is None and r.src_kind == kinds["코스트센터배부"]:
            d["recv_amt"] += int(r.amt or 0)
        elif r.unit_seq is None:
            d["own_amt"] += int(r.amt or 0)
    ok = pj.accessible_pjt_seqs(s, user) if user is not None else None  # 권한 없는 프로젝트의 금액은 내지 않는다(02 8.3절)
    if ok is not None:
        per = {k: v for k, v in per.items() if k in ok}
    basis: dict[int, list[str]] = {}
    for u in s.scalars(select(CoUnitCost).where(CoUnitCost.run_seq == run.run_seq).order_by(CoUnitCost.unit_seq, CoUnitCost.cost_elem)):
        nm = code_name(u.alloc_basis_kind, session=s)
        if nm and nm not in basis.setdefault(u.pjt_seq, []):
            basis[u.pjt_seq].append(nm)
    projects = {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_(list(per) or [-1]), PjProject.is_current == True))}  # noqa: E712
    out = []
    for pjt_seq in sorted(per, key=lambda i: (projects[i].pjt_no if i in projects else "", i)):
        d = per[pjt_seq]
        if not d["has"] and not basis.get(pjt_seq):
            continue  # 호기 배부가 일어나지 않은 프로젝트는 이 노드에 없다
        target = d["own_amt"] + d["recv_amt"]
        out.append({"node_id": "N3", "from_cc_seq": _activity_center(s, pjt_seq), "pjt_seq": pjt_seq, "method_nm": "/".join(basis.get(pjt_seq, [])) or None,
                    "own_amt": d["own_amt"], "recv_amt": d["recv_amt"], "target_amt": target, "alloc_amt": d["alloc_amt"], "diff_amt": target - d["alloc_amt"]})
    return out


def alloc_detail_rows(s: Session, acc_unit_seq: int, yyyymm: str, node_id: str, from_cc_seq: int | None, pjt_seq: int | None,
                      user: Principal | None = None) -> list[dict]:
    """아래 왼쪽 `보내는 코스트센터의 세부금액내역`: 원가계정마다 자체발생액·배부받은금액·배부대상금액(위 시트와 같은 정의)."""
    run = pjt_run(s, acc_unit_seq, yyyymm)
    if run is None:
        return []
    per: dict[int, dict] = {}
    if node_id == "N3":
        if user is not None and not pj.has_project_access(s, pjt_seq or 0, user):
            return []  # 권한 없는 프로젝트의 금액은 내지 않는다(02 8.3절)
        kinds = {k: code("8013", k, session=s) for k in ("코스트센터배부", "호기배부")}
        for r in _hogi_costs(s, run, pjt_seq):
            if r.unit_seq is not None or r.src_kind == kinds["호기배부"]:
                continue
            d = per.setdefault(r.cost_acct_seq, {"own_amt": 0, "recv_amt": 0})
            d["recv_amt" if r.src_kind == kinds["코스트센터배부"] else "own_amt"] += int(r.amt or 0)
    else:
        if from_cc_seq in _hidden_activity_centers(s, user):
            return []  # 권한 없는 프로젝트의 활동센터는 그 프로젝트의 금액이다(02 8.3절)
        steps = STEPS_OF.get(node_id) or ()
        max_step = max((x for x in steps if x is not None), default=0)
        kinds = _alloc_kinds(s)
        rows, methods = _cc_rows(s, run)
        for r in rows:
            if r.cc_seq != from_cc_seq:
                continue
            st = _step(r, methods)
            if r.amt_kind == kinds["자체발생"]:
                per.setdefault(r.cost_acct_seq, {"own_amt": 0, "recv_amt": 0})["own_amt"] += int(r.amt or 0)
            elif r.amt_kind == kinds["배부받음"] and st is not None and st < max_step:
                per.setdefault(r.cost_acct_seq, {"own_amt": 0, "recv_amt": 0})["recv_amt"] += int(r.amt or 0)
    accts = {a.cost_acct_seq: a for a in s.scalars(select(CoCostAcct))}
    return [{"from_cc_seq": from_cc_seq, "cost_acct_seq": seq, **d, "target_amt": d["own_amt"] + d["recv_amt"]}
            for seq, d in sorted(per.items(), key=lambda kv: (accts[kv[0]].cost_acct_name if kv[0] in accts else "", kv[0]))]


def alloc_target_rows(s: Session, user: Principal, acc_unit_seq: int, yyyymm: str, node_id: str, from_cc_seq: int | None,
                      pjt_seq: int | None) -> list[dict]:
    """아래 오른쪽 `받는 대상의 배부받는 금액과 비율`. N1·N2·N4: 그 코스트센터의 `배부함` 행(받는 코스트센터 `counter_cc_seq`, 프로젝트·호기, 원가계정, 금액, 기준값, 비율).
    N3: 그 프로젝트의 호기배부 양수 행(호기별 원가 `co_unit_cost`에서 같은 원가요소의 기준값·비율). 권한 없는 프로젝트의 행은 뺀다(02 8.3절)."""
    run = pjt_run(s, acc_unit_seq, yyyymm)
    if run is None:
        return []
    out: list[dict] = []
    if node_id == "N3":
        if not pj.has_project_access(s, pjt_seq or 0, user):
            return []
        uc = {(u.unit_seq, u.cost_elem): u for u in s.scalars(select(CoUnitCost).where(CoUnitCost.run_seq == run.run_seq, CoUnitCost.pjt_seq == pjt_seq))}
        hogi = code("8013", "호기배부", session=s)
        for r in _hogi_costs(s, run, pjt_seq):
            if r.src_kind != hogi or r.unit_seq is None or int(r.amt or 0) <= 0:
                continue
            u = uc.get((r.unit_seq, r.cost_elem))
            out.append({"to_cc_seq": _activity_center(s, pjt_seq), "pjt_seq": pjt_seq, "unit_seq": r.unit_seq, "cost_acct_seq": r.cost_acct_seq,
                        "recv_amt": int(r.amt or 0), "basis_value": u.alloc_basis_value if u else None, "rate": u.alloc_rate if u else None})
        return out
    if from_cc_seq in _hidden_activity_centers(s, user):
        return []
    steps = STEPS_OF.get(node_id) or ()
    rows, methods = _cc_rows(s, run)
    ok = pj.accessible_pjt_seqs(s, user)
    kinds = _alloc_kinds(s)
    for r in rows:
        if r.cc_seq != from_cc_seq or r.amt_kind != kinds["배부함"] or _step(r, methods) not in steps:
            continue
        if ok is not None and r.pjt_seq and r.pjt_seq not in ok:
            continue
        out.append({"to_cc_seq": r.counter_cc_seq, "pjt_seq": r.pjt_seq, "unit_seq": r.unit_seq, "cost_acct_seq": r.cost_acct_seq,
                    "recv_amt": int(r.amt or 0), "basis_value": r.basis_value, "rate": r.rate})
    return out


# ------------------------------------------------------------------ 프로젝트재고금액상세조회 (5.20)

STOCK_QTY = ["begin_qty", "in_qty", "trans_in_qty", "prod_in_qty", "out_qty", "other_out_qty", "trans_out_qty", "stock_qty", "end_qty", "diff_qty"]
STOCK_AMT = ["begin_amt", "in_amt", "trans_in_amt", "out_amt", "other_out_amt", "trans_out_amt", "stock_amt", "end_amt", "diff_amt"]


def _ledger_stock(s: Session, acc_unit_seq: int, to_ym: str, pairs: set[tuple[int, int]]) -> dict[tuple[int, int], tuple[Decimal, int | None]]:
    """(품목, 프로젝트 풀(0 = 공용))마다 `to_ym` 말일까지의 수불 원장 누계: (재고수량, 재고금액). 금액은 평가대상 행만(없으면 None)."""
    biz = list(s.scalars(select(DaBizUnit.biz_unit_seq).where(DaBizUnit.acc_unit_seq == acc_unit_seq)))
    items = {i for i, _ in pairs}
    out: dict[tuple[int, int], list] = {}
    q = (select(LgStockLedger).where(LgStockLedger.item_seq.in_(items or [-1]), LgStockLedger.biz_unit_seq.in_(biz or [-1]),
                                     LgStockLedger.io_date <= month_end(to_ym)))
    for r in s.scalars(q):
        k = (r.item_seq, int(r.pjt_seq or 0))
        if k not in pairs:
            continue
        d = out.setdefault(k, [ZERO, None])
        if r.is_stocked:
            d[0] += ss.dec(r.qty) * int(r.io_dir)
        if r.is_valued and r.amount is not None:
            d[1] = (d[1] or 0) + int(r.amount) * int(r.io_dir)
    return {k: (v[0], v[1]) for k, v in out.items()}


def pjt_stock_rows(s: Session, user: Principal, cond: dict) -> tuple[list[dict], dict]:
    """프로젝트재고금액상세 행. 조건: `acc_unit_seq`, `yyyymm_from`~`yyyymm_to`, `asset_seq`, `class_s_seq`, `item_name`, `item_no`, `pjt_seq`, `include_common`, `by_asset`.

    열의 뜻 (품목 × 프로젝트 풀 한 줄, 기간에 결산 실행이 있는 달의 `co_pjt_stock_price` 행을 모은 것):
    - 기초 = 기간 안 첫 행의 기초, 구매·대체입고·생산·출고·기타출고·대체출고 = 기간 안 행의 합(구매 = `in_*`), 결산 후 재고(B·D) = 기간 안 마지막 행의 기말.
    - 재고수량(A)·재고금액(C) = 조회 때 수불 원장(04 `lg_stock_ledger`)의 기간 끝 달 말일까지 누계(수량은 `is_stocked`, 금액은 `is_valued`인 행의 방향 × 금액).
      그래서 단가계산 전에는 출고금액이 0이라 재고금액(C)이 큰 값으로 나온다. 차이수량 = A − B, 차이금액 = C − D.
    - 사내제작 품목(`is_qty_only`)은 금액 칸이 비어 있다(수량관리). `include_common`이 꺼져 있으면 공용 풀(`pool_pjt_seq` = 0)은 뺀다.
    - `by_asset`이면 품목자산분류마다 합쳐 한 줄로 보인다(품명 칸에 분류 이름).
    """
    acc, fr, to = int(cond["acc_unit_seq"]), cond["yyyymm_from"], cond["yyyymm_to"]
    runs = {r.run_seq: r.yyyymm for r in s.scalars(select(CoCloseRun).where(
        CoCloseRun.acc_unit_seq == acc, CoCloseRun.close_kind == code("8004", "PJT", session=s), CoCloseRun.yyyymm >= fr, CoCloseRun.yyyymm <= to))}
    if not runs:
        return [], {}
    q = select(CoPjtStockPrice).where(CoPjtStockPrice.run_seq.in_(list(runs)))
    if not cond.get("include_common"):
        q = q.where(CoPjtStockPrice.pool_pjt_seq != 0)
    if cond.get("pjt_seq"):
        q = q.where(CoPjtStockPrice.pool_pjt_seq == int(cond["pjt_seq"]))
    vis = ss.project_visible(s, user, CoPjtStockPrice.pool_pjt_seq)
    if vis is not None:
        q = q.where(vis)
    iq = select(DaItem.item_seq)
    for col, key in ((DaItem.asset_seq, "asset_seq"), (DaItem.class_s_seq, "class_s_seq")):
        if cond.get(key):
            iq = iq.where(col == int(cond[key]))
    if cond.get("item_name"):
        iq = iq.where(DaItem.item_name.contains(str(cond["item_name"]).strip()))
    if cond.get("item_no"):
        iq = iq.where(DaItem.item_no.contains(str(cond["item_no"]).strip()))
    q = q.where(CoPjtStockPrice.item_seq.in_(iq))
    recs = sorted(s.scalars(q), key=lambda r: (runs[r.run_seq], r.item_seq, r.pool_pjt_seq))
    groups: dict[tuple[int, int], list[CoPjtStockPrice]] = {}
    for r in recs:
        groups.setdefault((r.item_seq, r.pool_pjt_seq), []).append(r)
    ledger = _ledger_stock(s, acc, to, set(groups))

    def n(v):
        return ss.dec(v)

    def a(v):
        return int(v or 0)

    rows = []
    for (item_seq, pool), rs in groups.items():
        first, last = rs[0], rs[-1]
        qty_only = any(r.is_qty_only for r in rs)
        led_q, led_a = ledger.get((item_seq, pool), (ZERO, None))
        row = {"item_seq": item_seq, "pjt_seq": pool or None, "is_qty_only": qty_only,
               "begin_qty": n(first.begin_qty), "begin_amt": a(first.begin_amt),
               "in_qty": sum((n(r.in_qty) for r in rs), ZERO), "in_amt": sum(a(r.in_amt) for r in rs),
               "trans_in_qty": sum((n(r.trans_in_qty) for r in rs), ZERO), "trans_in_amt": sum(a(r.trans_in_amt) for r in rs),
               "prod_in_qty": sum((n(r.prod_in_qty) for r in rs), ZERO),
               "out_qty": sum((n(r.out_qty) for r in rs), ZERO), "out_amt": sum(a(r.out_amt) for r in rs),
               "other_out_qty": sum((n(r.other_out_qty) for r in rs), ZERO), "other_out_amt": sum(a(r.other_out_amt) for r in rs),
               "trans_out_qty": sum((n(r.trans_out_qty) for r in rs), ZERO), "trans_out_amt": sum(a(r.trans_out_amt) for r in rs),
               "stock_qty": led_q, "end_qty": n(last.end_qty), "stock_amt": led_a or 0, "end_amt": a(last.end_amt)}
        row["diff_qty"] = row["stock_qty"] - row["end_qty"]
        row["diff_amt"] = row["stock_amt"] - row["end_amt"]
        rows.append(row)
    items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_({r["item_seq"] for r in rows} or [-1])))}
    if cond.get("by_asset"):
        rows = _by_asset(s, rows, items)
    else:
        for r in rows:
            r["asset_seq"] = items[r["item_seq"]].asset_seq if r["item_seq"] in items else None
        ss.fill_items(s, rows)
        ss.fill_projects(s, rows)
        rows.sort(key=lambda r: (r.get("item_no") or "", r.get("pjt_no") or ""))
    for r in rows:
        if r["is_qty_only"]:  # 수량관리: 금액 칸은 비운다
            for f in STOCK_AMT:
                r[f] = None
    total = {f: sum((r[f] or 0 for r in rows), ZERO if f in STOCK_QTY else 0) for f in STOCK_QTY + STOCK_AMT}
    return rows, total


def _by_asset(s: Session, rows: list[dict], items: dict) -> list[dict]:
    names = {x.asset_seq: x.asset_name for x in s.scalars(select(DaItemAsset))}
    groups: dict[int | None, dict] = {}
    for r in rows:
        asset = items[r["item_seq"]].asset_seq if r["item_seq"] in items else None
        g = groups.get(asset)
        if g is None:
            g = groups[asset] = {"item_seq": None, "asset_seq": asset, "pjt_seq": None, "is_qty_only": True, "item_name": names.get(asset) or "(미분류)",
                                 "item_no": None, "spec": None, "base_unit_nm": None, "pjt_no": None,
                                 **{f: (ZERO if f in STOCK_QTY else 0) for f in STOCK_QTY + STOCK_AMT}}
        for f in STOCK_QTY + STOCK_AMT:
            g[f] += r[f] or 0
        g["is_qty_only"] = g["is_qty_only"] and r["is_qty_only"]
    return sorted(groups.values(), key=lambda g: g["item_name"])
