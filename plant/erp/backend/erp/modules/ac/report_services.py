"""회계 조회 화면 셋의 계산 (ERP 05 5.21 시산표조회·5.22 거래처별채권채무잔액조회·5.23 계정별원장조회, 7.6 채권·채무 잔액).

화면(`screens/FrmWACTrialBal`·`FrmWACCustBal`·`FrmWACLedger`)은 이 파일의 함수 결과를 행으로 옮기기만 한다. 읽기만 한다.

- 계정 잔액의 방향은 계정과목의 `bal_side`(D 차·C 대)를 따른다. 시산표는 차·대를 나눠 보이고, 원장·채권채무는 잔액방향이 +인 값이다.
- 회계연도는 1월~12월이다(회계단위에 회계연도 시작월 칸이 없다) [자체]. 거래처별 채권채무잔액의 `기초잔액`은 기준일이 든 해 1월 1일
  앞까지의 잔액이고, 증가·감소는 그 해 1월 1일부터 기준일까지의 잔액방향 쪽·반대쪽 금액이다. 그래서 `잔액 = 기초 + 증가 − 감소`이고
  `ac.services.get_cust_balance`의 잔액(회계일 ≤ 기준일 누계)과 같다 [자체].
- 건별 미반제와 경과일수는 7.6절 그대로다: 발생 행(채권이면 차변 행) 금액 − 그 행을 `clear_slip_seq`·`clear_serl`로 가리키는 반대 행 금액의 합.
  가리키는 곳이 없는 반대 행은 "미지정 반제" 한 줄로 따로 보인다.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.errors import Invalid

from .models import AcAccount, AcSlip, AcSlipRow


def ym_start(ym: str) -> date:
    return date(int(ym[:4]), int(ym[4:]), 1)


def ym_next_start(ym: str) -> date:
    y, m = int(ym[:4]), int(ym[4:])
    return date(y + (m == 12), m % 12 + 1, 1)


def _check_ym(ym: str | None, label: str) -> str:
    if not ym or len(ym) != 6 or not ym.isdigit() or not 1 <= int(ym[4:]) <= 12:
        raise Invalid(f"{label}은(는) YYYYMM 형식이어야 합니다.")
    return ym


# ---------------------------------------------------------------- 시산표 (5.21)


def trial_balance(s: Session, *, acc_unit_seq: int, ym_from: str, ym_to: str, approved_only: bool = True) -> tuple[list[dict], dict]:
    """시산표. 기간 앞의 잔액을 기초로, 기간의 차변·대변 합을 당기로, 그 합을 기말로 낸다.

    `approved_only`가 참(승인만)이면 승인된 전표만, 거짓(전체)이면 미승인 전표도 센다. 금액이 하나도 없는 계정은 뺀다.
    반환: (계정별 행들, 합계 행). 합계 행의 `balanced`는 기초·당기·기말 모두 차변 합 = 대변 합일 때 참이다(아니면 화면이 빨간색으로 보인다).
    """
    ym_from, ym_to = _check_ym(ym_from, "시작 연월"), _check_ym(ym_to, "끝 연월")
    if ym_from > ym_to:
        raise Invalid("시작 연월이 끝 연월보다 늦습니다.")
    start, end = ym_start(ym_from), ym_next_start(ym_to)

    def sums(*where):
        q = (select(AcSlipRow.acct_seq, func.coalesce(func.sum(AcSlipRow.dr_amt), 0), func.coalesce(func.sum(AcSlipRow.cr_amt), 0))
             .join(AcSlip, AcSlip.slip_seq == AcSlipRow.slip_seq).where(AcSlip.acc_unit_seq == acc_unit_seq, *where))
        if approved_only:
            q = q.where(AcSlip.is_approved == True)  # noqa: E712
        return {a: (int(d), int(c)) for a, d, c in s.execute(q.group_by(AcSlipRow.acct_seq))}

    opening = sums(AcSlip.acct_date < start)
    period = sums(AcSlip.acct_date >= start, AcSlip.acct_date < end)
    seqs = set(opening) | set(period)
    accts = {a.acct_seq: a for a in s.scalars(select(AcAccount).where(AcAccount.acct_seq.in_(seqs or {-1})))}
    rows = []
    tot = {"open_dr": 0, "open_cr": 0, "dr_amt": 0, "cr_amt": 0, "end_dr": 0, "end_cr": 0}
    for seq in sorted(seqs, key=lambda x: accts[x].acct_code):
        o_dr, o_cr = opening.get(seq, (0, 0))
        p_dr, p_cr = period.get(seq, (0, 0))
        open_net = o_dr - o_cr
        end_net = open_net + p_dr - p_cr
        if not (o_dr or o_cr or p_dr or p_cr):
            continue
        a = accts[seq]
        row = {"acct_seq": seq, "acct_code": a.acct_code, "acct_name": a.acct_name,
               "open_dr": max(open_net, 0), "open_cr": max(-open_net, 0), "dr_amt": p_dr, "cr_amt": p_cr,
               "end_dr": max(end_net, 0), "end_cr": max(-end_net, 0)}
        rows.append(row)
        for k in tot:
            tot[k] += row[k]
    balanced = tot["open_dr"] == tot["open_cr"] and tot["dr_amt"] == tot["cr_amt"] and tot["end_dr"] == tot["end_cr"]
    return rows, {"acct_name": "합계", **tot, "balanced": balanced}


# ---------------------------------------------------------------- 계정별원장 (5.23)


def ledger(s: Session, *, acc_unit_seq: int, date_from: date, date_to: date, acct_seq: int, cust_seq: int | None = None,
           pjt_seq: int | None = None, unit_seq: int | None = None, cc_seq: int | None = None,
           approved_only: bool = True) -> tuple[list[dict], dict]:
    """계정별원장. 첫 행은 기간 앞의 이월 잔액이다. 잔액(누계)은 계정의 잔액방향이 +다.

    거래처·프로젝트·호기·코스트센터 조건은 이월과 본문에 똑같이 건다. 반환: (행들, 합계 행(기간의 차변·대변 합)).
    """
    if date_from > date_to:
        raise Invalid("시작일이 끝일보다 늦습니다.")
    acct = s.get(AcAccount, acct_seq)
    if acct is None:
        raise Invalid("계정과목을 찾을 수 없습니다.")
    sign = 1 if acct.bal_side == "D" else -1

    def base(q):
        q = q.join(AcSlip, AcSlip.slip_seq == AcSlipRow.slip_seq).where(AcSlip.acc_unit_seq == acc_unit_seq, AcSlipRow.acct_seq == acct_seq)
        if approved_only:
            q = q.where(AcSlip.is_approved == True)  # noqa: E712
        for col, v in ((AcSlipRow.cust_seq, cust_seq), (AcSlipRow.pjt_seq, pjt_seq), (AcSlipRow.unit_seq, unit_seq), (AcSlipRow.cc_seq, cc_seq)):
            if v:
                q = q.where(col == v)
        return q

    dr0, cr0 = s.execute(base(select(func.coalesce(func.sum(AcSlipRow.dr_amt), 0), func.coalesce(func.sum(AcSlipRow.cr_amt), 0)))
                         .where(AcSlip.acct_date < date_from)).one()
    bal = sign * (int(dr0) - int(cr0))
    rows = [{"slip_seq": None, "serl": None, "acct_date": None, "slip_no": None, "summary": "이월", "dr_amt": None, "cr_amt": None, "balance": bal}]
    q = base(select(AcSlip, AcSlipRow)).where(AcSlip.acct_date >= date_from, AcSlip.acct_date <= date_to).order_by(
        AcSlip.acct_date, AcSlip.slip_no, AcSlipRow.serl)
    tdr = tcr = 0
    for slip, r in s.execute(q):
        bal += sign * (int(r.dr_amt or 0) - int(r.cr_amt or 0))
        tdr, tcr = tdr + int(r.dr_amt or 0), tcr + int(r.cr_amt or 0)
        rows.append({"slip_seq": slip.slip_seq, "serl": r.serl, "acct_date": slip.acct_date, "slip_no": slip.slip_no, "summary": r.summary,
                     "cust_seq": r.cust_seq, "pjt_seq": r.pjt_seq, "unit_seq": r.unit_seq, "cc_seq": r.cc_seq,
                     "dr_amt": int(r.dr_amt or 0), "cr_amt": int(r.cr_amt or 0), "balance": bal})
    return rows, {"summary": "합계", "dr_amt": tdr, "cr_amt": tcr, "balance": bal}


# ---------------------------------------------------------------- 거래처별 채권채무잔액 (5.22, 7.6)


@dataclass
class _Line:
    slip_seq: int
    serl: int
    acct_date: date
    slip_no: str
    dr: int
    cr: int
    clear_slip_seq: int | None
    clear_serl: int | None
    origin_kind: str | None
    origin_seq: int | None
    pjt_seq: int | None
    slip_type_seq: int


@dataclass
class _Group:
    cust_seq: int
    acct: AcAccount
    lines: list[_Line] = field(default_factory=list)


def _groups(s: Session, *, as_of: date, acc_unit_seq: int | None, bal_kind: str | None, acct_seq: int | None, cust_seq: int | None,
            pjt_seq: int | None) -> list[_Group]:
    """승인 전표 행을 (거래처, 계정)별로 모은다. 계정은 `acct_seq` 조건이 없으면 거래처필수 계정(`get_cust_balance`와 같다)."""
    q = (select(AcSlip, AcSlipRow, AcAccount).join(AcSlipRow, AcSlipRow.slip_seq == AcSlip.slip_seq)
         .join(AcAccount, AcAccount.acct_seq == AcSlipRow.acct_seq)
         .where(AcSlip.is_approved == True, AcSlip.acct_date <= as_of, AcSlipRow.cust_seq.is_not(None)))  # noqa: E712
    if acc_unit_seq:
        q = q.where(AcSlip.acc_unit_seq == acc_unit_seq)
    q = q.where(AcAccount.acct_seq == acct_seq) if acct_seq else q.where(AcAccount.need_cust == True)  # noqa: E712
    if bal_kind == "AR":
        q = q.where(AcAccount.bal_side == "D")
    elif bal_kind == "AP":
        q = q.where(AcAccount.bal_side == "C")
    if cust_seq:
        q = q.where(AcSlipRow.cust_seq == cust_seq)
    if pjt_seq:
        q = q.where(AcSlipRow.pjt_seq == pjt_seq)
    groups: dict[tuple[int, int], _Group] = {}
    for slip, r, a in s.execute(q.order_by(AcSlip.acct_date, AcSlip.slip_no, AcSlipRow.serl)):
        g = groups.setdefault((r.cust_seq, a.acct_seq), _Group(r.cust_seq, a))
        g.lines.append(_Line(slip.slip_seq, r.serl, slip.acct_date, slip.slip_no, int(r.dr_amt or 0), int(r.cr_amt or 0), r.clear_slip_seq,
                             r.clear_serl, r.origin_kind or slip.origin_kind, r.origin_seq if r.origin_kind else slip.origin_seq,
                             r.pjt_seq, slip.slip_type_seq))
    return list(groups.values())


def _split(g: _Group, as_of: date) -> tuple[list[tuple[_Line, int]], dict, int]:
    """한 (거래처, 계정)의 발생 행·반제 합·미지정 반제. 발생 행은 (행, 발생금액), 반제 합은 {(전표, 행번호): 금액}."""
    natural_dr = g.acct.bal_side == "D"
    occ, cleared, unspec = [], defaultdict(int), 0
    for ln in g.lines:
        nat, opp = (ln.dr, ln.cr) if natural_dr else (ln.cr, ln.dr)
        if nat > 0:
            occ.append((ln, nat))
        if opp > 0:
            if ln.clear_slip_seq is not None and ln.clear_serl is not None:
                cleared[(ln.clear_slip_seq, ln.clear_serl)] += opp
            else:
                unspec += opp
    return occ, cleared, unspec


def cust_balances(s: Session, *, as_of: date, acc_unit_seq: int | None = None, bal_kind: str | None = None, acct_seq: int | None = None,
                  cust_seq: int | None = None, pjt_seq: int | None = None, only_open: bool = False) -> tuple[list[dict], dict]:
    """위 시트: 거래처 × 계정 잔액. `bal_kind`는 `AR`(채권, 잔액방향 차)·`AP`(채무, 대)·비움(전체).

    행: `cust_seq`, `acct_seq`, `acct_code`, `acct_name`, `open_amt`(기초), `inc_amt`(증가), `dec_amt`(감소), `bal_amt`(잔액),
    `open_cnt`(미반제 건수), `max_days`(최장 경과일수). 잔액은 잔액방향이 +다(`get_cust_balance`와 같은 값).
    """
    year_start = date(as_of.year, 1, 1)
    rows = []
    for g in _groups(s, as_of=as_of, acc_unit_seq=acc_unit_seq, bal_kind=bal_kind, acct_seq=acct_seq, cust_seq=cust_seq, pjt_seq=pjt_seq):
        sign = 1 if g.acct.bal_side == "D" else -1
        opening = inc = dec = 0
        for ln in g.lines:
            net = sign * (ln.dr - ln.cr)
            if ln.acct_date < year_start:
                opening += net
            elif net >= 0:
                inc += net
            else:
                dec += -net
        occ, cleared, _ = _split(g, as_of)
        remains = [(ln, amt - cleared.get((ln.slip_seq, ln.serl), 0)) for ln, amt in occ]
        open_lines = [ln for ln, rem in remains if rem > 0]
        bal = opening + inc - dec
        if only_open and bal == 0:
            continue
        rows.append({"cust_seq": g.cust_seq, "acct_seq": g.acct.acct_seq, "acct_code": g.acct.acct_code, "acct_name": g.acct.acct_name,
                     "open_amt": opening, "inc_amt": inc, "dec_amt": dec, "bal_amt": bal, "open_cnt": len(open_lines),
                     "max_days": max(((as_of - ln.acct_date).days for ln in open_lines), default=None)})
    rows.sort(key=lambda r: (r["cust_seq"], r["acct_code"]))
    total = {"open_amt": sum(r["open_amt"] for r in rows), "inc_amt": sum(r["inc_amt"] for r in rows),
             "dec_amt": sum(r["dec_amt"] for r in rows), "bal_amt": sum(r["bal_amt"] for r in rows),
             "open_cnt": sum(r["open_cnt"] for r in rows)}
    return rows, total


def cust_balance_detail(s: Session, *, as_of: date, cust_seq: int, acct_seq: int, acc_unit_seq: int | None = None,
                        pjt_seq: int | None = None) -> list[dict]:
    """아래 시트: 그 거래처·계정의 발생 행별 반제·잔액·경과일수. 반제 대상 없이 들어온 반대 행은 "미지정 반제" 한 줄로 끝에 보인다.

    행: `slip_seq`, `serl`, `slip_no`, `acct_date`, `slip_type_seq`, `origin_kind`, `origin_seq`, `pjt_seq`, `gen_amt`(발생), `clear_amt`(반제),
    `rem_amt`(잔액), `elapsed_days`(미반제 잔액이 있는 행만). 미지정 반제 행은 `slip_seq`가 비고 `unspecified`가 참이다.
    """
    out = []
    for g in _groups(s, as_of=as_of, acc_unit_seq=acc_unit_seq, bal_kind=None, acct_seq=acct_seq, cust_seq=cust_seq, pjt_seq=pjt_seq):
        occ, cleared, unspec = _split(g, as_of)
        for ln, amt in occ:
            clr = cleared.get((ln.slip_seq, ln.serl), 0)
            rem = amt - clr
            out.append({"slip_seq": ln.slip_seq, "serl": ln.serl, "slip_no": ln.slip_no, "acct_date": ln.acct_date,
                        "slip_type_seq": ln.slip_type_seq, "origin_kind": ln.origin_kind, "origin_seq": ln.origin_seq, "pjt_seq": ln.pjt_seq,
                        "gen_amt": amt, "clear_amt": clr, "rem_amt": rem, "elapsed_days": (as_of - ln.acct_date).days if rem > 0 else None,
                        "unspecified": False})
        if unspec:
            out.append({"slip_seq": None, "serl": None, "slip_no": None, "acct_date": None, "slip_type_seq": None, "origin_kind": None,
                        "origin_seq": None, "pjt_seq": None, "gen_amt": 0, "clear_amt": unspec, "rem_amt": -unspec, "elapsed_days": None,
                        "unspecified": True})
    return out

