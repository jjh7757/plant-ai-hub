"""시연 3가-5. MES가 보낸 12월 작업실적(IF-MES-03)·노무실적(IF-MES-04)을 수신 처리로 받는다 (04 7.5절, MES 03 9.3·9.4절).

상대가 실제로 보낸 본문은 `peer.py` 견본(`fixture/mes_outbox.json`)이라 `util.receive`가 견본에 있는 실적·노무는 그 본문으로 받는다(이 파일이 지은 본문은 키와 시각을
정할 뿐이고, 견본에 없는 1호기·P2 실적만 이 파일이 지은 본문 그대로다). 같은 실적의 생산입고 대상(IF-MES-05)·자재투입(IF-MES-06)도 견본에서 같이 받는다.
본문 모양은 MES의 송신 코드(`mes/modules/pp/outbound.py` `result_payload`·`enqueue_labor`)와 같다. 실적 하나에 IF-MES-03 한 건,
그 실적의 작업자마다 IF-MES-04 한 건이 온다(실적 종료 1분 뒤 수신). 실적번호는 MES 채번(`WR` + 작업일 + 그날 순번)이다.

## 2호기 (MES 시연 seed `wd/seed/s690_demo.py`의 실적 시각 그대로)

| 작업지시 | 작업일 | 실적 | 작업자 | 비고 |
|---|---|---|---|---|
| `202612160001` | 12-18 13:05~16:55 | `WR202612180001` | 박서준(대표)·송지호 | 절단·투입 뒤 용접 |
| `202612160001` | 12-21~12-29 작업일마다 08:05~11:58, 13:05~16:55 | 그날 `0001`·`0002` | 박서준 | |
| `202612160001` | 12-30 08:05~11:58, 13:05~16:42 | `WR202612300001`·`0002` | 박서준 | 16:42 공정완료(양품 1) → ERP 작업지시 완료 → IF-MES-02(완료) |
| `202612160003` | 12-31 08:10~12:00 | `WR202612310001` | 박서준·송지호 | 튜브 절단·투입(MES 시연 seed). 착수는 이 날이다(작업예정일은 12-28이지만 MES 배분이 12-31부터다. 실적의 원천인 MES를 따랐다) |

작업시간(분)은 MES 계산과 같다(조업 휴게 12:00~13:00을 빼고 사람마다). 공수 = 분 ÷ 60(소수 5자리 반올림).

## 1호기·P2 (시연 3가가 정함 — MES 시연 seed에 없는 작업지시)

06 7.4절 2단계(용접WC 배부, 기준 프로젝트 공수)의 공수 비가 1호기 : 2호기 : P2 = 3 : 2 : 5가 되게 1호기·P2의 공수를 2호기 공수에서 정한다
(1호기 = 2호기 × 1.5, P2 = 2호기 × 2.5). 2호기 공수는 위 실적이 정하므로 1호기·P2의 마지막 작업자 한 명의 공수에서 끝수를 맞췄다
(그 행은 공수가 작업시간(분) ÷ 60과 1분 안쪽으로 다르다). 절단·성형·조립WC의 12월 공수는 P2뿐이다(06 7.4절 1단계의 절단·조립WC 배부액이 P2로 간다).

| 작업지시 | 공정·워크센터 | 작업일 | 작업자 |
|---|---|---|---|
| `202611240001`(1호기 고압 헤더 조립체 보강 용접) | P50 WC150 | 12-01~12-04, 12-07~12-10. 12-10 마지막 실적 8분 전 용접부 육안(VT) 자주검사 합격(IF-MES-07 `QI-2026-01541`, 윤가람) → 공정완료 → 자동 생산입고 → 완료 | 임도현·장하준 |
| `202611260001` (P2 헤더) | P10 절단 WC110 | 12-01 오전 | 송지호 |
| `202611260002` | P20 성형 WC120 | 12-01 오후 | 박서준·송지호 |
| `202611260003` | P40 조립 WC140 | 12-02 | 박서준·송지호 |
| `202611260004` | P50 용접 WC150 | 12-03~12-17 작업일(12-11부터 장하준 합류) | 박서준·송지호·장하준 |
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select

from ..modules.pd.models import PdWorkorder
from . import peer
from . import util as u

ORDER = 78

MES = "mes-to-erp"
Q5 = Decimal("0.00001")
BREAK = (12, 13)


def hours(minutes: int) -> Decimal:
    return (Decimal(minutes) / Decimal(60)).quantize(Q5, rounding=ROUND_HALF_UP)


def net_minutes(start: datetime, end: datetime) -> int:
    """조업 휴게(12:00~13:00)를 뺀 분."""
    total = (end - start).total_seconds() / 60
    b0 = start.replace(hour=BREAK[0], minute=0, second=0)
    b1 = start.replace(hour=BREAK[1], minute=0, second=0)
    ov = max(0.0, (min(end, b1) - max(start, b0)).total_seconds() / 60)
    return int(round(total - ov))


def end_after(start: datetime, minutes: int) -> datetime:
    """`start`부터 휴게를 빼고 `minutes`분 일한 끝 시각."""
    t = start
    left = minutes
    while left > 0:
        if BREAK[0] <= t.hour < BREAK[1]:
            t = t.replace(hour=BREAK[1], minute=0)
            continue
        nxt = t + timedelta(minutes=left)
        brk = t.replace(hour=BREAK[0], minute=0)
        if t < brk < nxt:
            left -= int((brk - t).total_seconds() // 60)
            t = brk
            continue
        return nxt
    return t


@dataclass
class Res:
    wo_no: str
    start: datetime
    end: datetime
    people: list[tuple[str, int, Decimal]]  # (사번, 작업시간(분), 공수)
    proc_done: bool = False
    result_no: str = ""
    extra: dict = field(default_factory=dict)


def _people_same(start: str, end: str, emps: list[str]) -> tuple[datetime, datetime, list]:
    s0, s1 = u.dt(start), u.dt(end)
    m = net_minutes(s0, s1)
    return s0, s1, [(e, m, hours(m)) for e in emps]


def unit2_results() -> list[Res]:
    """MES 시연 seed의 2호기 실적(12월분)."""
    out: list[Res] = []
    a, b, pp = _people_same("2026-12-18 13:05", "2026-12-18 16:55", ["190027", "X250031"])
    out.append(Res("202612160001", a, b, pp))
    for d in ("2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24", "2026-12-25", "2026-12-28", "2026-12-29", "2026-12-30"):
        a, b, pp = _people_same(f"{d} 08:05", f"{d} 11:58", ["190027"])
        out.append(Res("202612160001", a, b, pp))
        last = d == "2026-12-30"
        a, b, pp = _people_same(f"{d} 13:05", f"{d} {'16:42' if last else '16:55'}", ["190027"])
        out.append(Res("202612160001", a, b, pp, proc_done=last))
    a, b, pp = _people_same("2026-12-31 08:10", "2026-12-31 12:00", ["190027", "X250031"])
    out.append(Res("202612160003", a, b, pp))
    return out


def spread(wo_no: str, slots: list[tuple[str, list[str]]], target: Decimal, *, last_done: bool = False, start: str = "08:00") -> list[Res]:
    """`slots` = [(작업일, [사번…])]. 사람마다 같은 작업시간(3의 배수 분: 공수가 소수 5자리에서 떨어진다)을 주고, 마지막 사람의 공수로
    합이 `target`이 되게 끝수를 맞춘다."""
    n = sum(len(e) for _d, e in slots)
    base = int((target * 60 / n) // 3) * 3
    rest = target - hours(base) * (n - 1)
    assert Decimal(3) < rest < Decimal(10), (wo_no, base, rest)
    out: list[Res] = []
    k = 0
    for i, (d, emps) in enumerate(slots):
        s0 = u.dt(f"{d} {start}")
        people = []
        for e in emps:
            k += 1
            if k == n:
                m = int((rest * 60).to_integral_value(rounding=ROUND_HALF_UP))
                people.append((e, m, rest))
            else:
                people.append((e, base, hours(base)))
        end = max(end_after(s0, m) for _e, m, _h in people)
        out.append(Res(wo_no, s0, end, people, proc_done=last_done and i == len(slots) - 1))
    return out


def _workdays(first: str, last: str) -> list[str]:
    d, e = date.fromisoformat(first), date.fromisoformat(last)
    out = []
    while d <= e:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def number(results: list[Res]) -> None:
    """MES 채번: 작업일마다 시작 시각 순으로 `WR{작업일}{순번 4자리}`."""
    by_day: dict[date, list[Res]] = {}
    for r in results:
        by_day.setdefault(r.start.date(), []).append(r)
    for d, rs in by_day.items():
        for n, r in enumerate(sorted(rs, key=lambda x: (x.start, x.wo_no)), start=1):
            r.result_no = f"WR{d:%Y%m%d}{n:04d}"


def send(s, r: Res, wo: PdWorkorder, proc_cd: str, wc_cd: str) -> None:
    labor = sum((h for _e, _m, h in r.people), Decimal(0))
    good = Decimal(1) if r.proc_done else Decimal(0)
    body = {"result_no": r.result_no, "seq_no": 1, "is_canceled": False, "wo_no": r.wo_no, "proc_cd": proc_cd, "wc_cd": wc_cd,
            "work_date": r.start.date().isoformat(), "prod_qty": str(good), "good_qty": str(good), "bad_qty": "0", "defect_type_cd": None,
            "lot_no": None, "rep_emp_no": r.people[0][0], "start_at": r.start.isoformat(), "end_at": r.end.isoformat(),
            "work_min": r.extra.get("work_min", net_minutes(r.start, r.end)), "worker_cnt": len(r.people), "labor_hr": format(labor.normalize(), "f"),
            "is_proc_done": r.proc_done, "close_kind": "정상"}
    at = r.end + timedelta(seconds=20)
    u.receive(s, "IF-MES-03", body, account_id=MES, at=at)
    for e, m, h in r.people:
        lb = {"result_no": r.result_no, "wo_no": r.wo_no, "emp_no": e, "work_min": m, "worker_cnt": len(r.people),
              "labor_hr": format(h.normalize(), "f"), "result_seq_no": 1}
        u.receive(s, "IF-MES-04", lb, account_id=MES, at=at + timedelta(seconds=2))
    receive_followups(s, r.result_no, at + timedelta(seconds=4))


def receive_followups(s, result_no: str, at: datetime) -> None:
    """그 실적에 MES가 같이 보낸 생산입고 대상(IF-MES-05 `prod-in-targets`)·자재투입(IF-MES-06)을 받는다. 본문은 모두 MES가 실제로 보낸 것(견본)이라
    단계 파일이 지어내지 않는다. 마감된 달의 실적이면 ERP가 보류한다(받는 처리가 정한다)."""
    for if_no in ("IF-MES-05", "IF-MES-06"):
        for row in peer.rows(if_no):
            if row["payload"].get("result_no") == result_no and not row["payload"].get("tag_no"):
                u.receive(s, if_no, row["payload"], account_id=MES, at=at, path=peer.path_of(row))


def run(s) -> None:
    from ..modules.pd.models import PdProc, PdWorkcenter
    from ..modules.pj.models import PjProject, PjUnit

    u2 = unit2_results()
    w2 = sum((h for r in u2 for _e, _m, h in r.people), Decimal(0))
    days1 = _workdays("2026-12-01", "2026-12-10")
    r1 = spread("202611240001", [(d, ["160022", "180041"]) for d in days1], w2 * Decimal("1.5"), last_done=True)
    weld = [(d, ["190027", "X250031"] + (["180041"] if d >= "2026-12-11" else [])) for d in _workdays("2026-12-03", "2026-12-17")]
    rp = spread("202611260004", weld, w2 * Decimal("2.5"))
    a, b, pp = _people_same("2026-12-01 08:00", "2026-12-01 12:00", ["X250031"])
    rp.append(Res("202611260001", a, b, pp, proc_done=True))
    a, b, pp = _people_same("2026-12-01 13:00", "2026-12-01 17:00", ["190027", "X250031"])
    rp.append(Res("202611260002", a, b, pp, proc_done=True))
    a, b, pp = _people_same("2026-12-02 08:00", "2026-12-02 17:00", ["190027", "X250031"])
    rp.append(Res("202611260003", a, b, pp, proc_done=True))
    allr = u2 + r1 + rp
    number(allr)
    assert [r.result_no for r in u2][-1] == "WR202612310001" and u2[0].result_no == "WR202612180001"
    for r in sorted(allr, key=lambda x: x.end):
        wo = s.scalars(select(PdWorkorder).where(PdWorkorder.wo_no == r.wo_no)).one()
        if r.wo_no == "202611240001" and r.proc_done:  # 1호기 최종 공정: 공정검사(VT) 합격이 있어야 생산입고된다(04 7.5절)
            pjt = s.scalars(select(PjProject).where(PjProject.pjt_seq == wo.pjt_seq, PjProject.is_current.is_(True))).one()
            vt_at = r.end - timedelta(minutes=8)
            u.receive(s, "IF-MES-07", {
                "insp_no": "QI-2026-01541", "seq_no": 1, "insp_date": vt_at.date().isoformat(), "wo_no": r.wo_no, "pjt_no": pjt.pjt_no,
                "unit_no": s.get(PjUnit, wo.unit_seq).unit_no, "wbs_key": wo.wbs_key, "proc_cd": "P50", "insp_kind": "공정검사",
                "insp_party": "자체", "judge": "합격", "inspector_emp_no": "130027", "sec_grade": wo.sec_grade, "data_origin": wo.data_origin,
                "items": [{"insp_item_cd": "VT", "result_value": "이상 없음", "item_judge": "합격"}]}, account_id=MES, at=vt_at + timedelta(seconds=20))
        send(s, r, wo, s.get(PdProc, wo.proc_seq).proc_cd, s.get(PdWorkcenter, wo.wc_seq).wc_cd)
        u.mark_outbox_sent(s, delay=timedelta(seconds=30))
    s.flush()
