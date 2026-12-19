"""시연 3가-5. MES가 보낸 11월 작업실적(IF-MES-03)·노무실적(IF-MES-04)·검사(IF-MES-07)를 수신 처리로 받는다 (04 7.5절, MES 03 9.3·9.4절).

**본문은 모두 MES가 실제로 보낸 것**이다(`peer.py` 견본 `fixture/mes_outbox.json`): 이 단계는 견본에서 11월 작업일의 실적을 MES가 만든 시각 순서로 꺼내
받는다(MES 대기열 시각 + 20초). 실적 하나에 IF-MES-03 한 건, 그 실적의 작업자마다 IF-MES-04 한 건(+2초), 같은 실적의 생산입고 대상(IF-MES-05)·
자재투입(IF-MES-06)을 같이(+4초) 받는다. 1호기·P2의 공정완료 전 자주검사(IF-MES-07)도 그 시각에 받는다(2호기 `QI-2026-01568`은 `d86_jan.py`).
2026-12-11 반영: 전에는 1호기·P2의 실적(IF-MES-03 22건·IF-MES-04 48건·IF-MES-07 1건)을 이 파일이 지어 받았다. 지금은 MES 시연 seed가 원천이다.

| 작업지시 | 공정·워크센터 | 작업일 | 작업자(MES 시연 seed) |
|---|---|---|---|
| `202610240001`(1호기 고압 헤더 조립체 보강 용접) | P50 WC150 | 11-01~12-10 작업일, 08:00~16:15(11-10은 16:09 공정완료, 8분 전 VT 자주검사 `QI-2026-01541`) → 자동 생산입고 → 완료 | 임도현·장하준 (`pp/seed/s897_demo_dec.py`) |
| `202610260001`~`0003`(P2 헤더 절단·성형·조립) | P10 WC110 / P20 WC120 / P40 WC140 | 11-01 오전·오후, 11-02 (각 공정완료, 자주검사 `QI-2026-01538`~`01540`) | 송지호 / 박서준·송지호 |
| `202610260004`(P2 헤더 용접) | P50 WC150 | 11-03~12-17 작업일(11-11부터 장하준 합류) | 박서준·송지호(·장하준) |
| `202611160001`·`0003`(2호기 과열기·증발기) | P50 WC150 | 11-18~12-31 (`wd/seed/s690_demo.py`) | 박서준(·송지호) |

06 7.4절 2단계(용접WC 배부, 기준 프로젝트 공수) 1호기 : 2호기 : P2 = 115.80000 : 77.20000 : 193.00000시간 = 3 : 2 : 5. 모두 MES 공수 그대로다
(사람마다 정수 분, 시간 = 분 ÷ 60 소수 5자리. 1호기·P2는 행마다 3의 배수 분이라 끝수가 없고, 2호기는 끝수가 서로 지워진다).

견본에 1호기 실적이 아직 없을 때(견본을 다시 뽑는 첫 바퀴)만 `_bootstrap`이 1호기·P2 실적을 지어 받는다(2호기 공수의 1.5배·2.5배). 다음 바퀴의
MES 견본으로 바뀌고, `tests/demo/test_peer_fixture.py`가 지어 받은 통지가 없음을 본다.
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
    """일한 날. 시나리오를 한 달 앞당길 때(2026-12-19, `plant/tools/rebase_dates.py`) 요일은 원래 달력(한 달 뒤 같은 날)을 따른다.
    새 달력의 평일로 고르면 일한 날 수가 달라져 MES 공수(ERP 원가의 배부 비 3 : 2 : 5)가 바뀐다. 이 범위의 날은 모두 1~25일이라 같은 날이 있다."""
    d, e = date.fromisoformat(first), date.fromisoformat(last)
    out = []
    while d <= e:
        orig = date(d.year + d.month // 12, d.month % 12 + 1, d.day)
        if orig.weekday() < 5:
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


U1_WO = "202610240001"
DEC_WOS = {U1_WO, "202610260001", "202610260002", "202610260003", "202610260004"}  # 이 단계가 자주검사(IF-MES-07)도 받는 작업지시


def _at(row: dict) -> datetime:
    return datetime.fromisoformat(row["created_at"][:19])


def receive_result(s, row: dict) -> None:
    """견본의 실적 한 건(IF-MES-03)과 그 노무(IF-MES-04)·생산입고 대상·자재투입을 받는다."""
    p = row["payload"]
    at = _at(row) + timedelta(seconds=20)
    u.receive(s, "IF-MES-03", p, account_id=MES, at=at, path=peer.path_of(row))
    for lb in peer.rows("IF-MES-04"):
        if lb["payload"]["result_no"] == p["result_no"] and lb["payload"].get("result_seq_no") == p.get("seq_no"):
            u.receive(s, "IF-MES-04", lb["payload"], account_id=MES, at=at + timedelta(seconds=2), path=peer.path_of(lb))
    receive_followups(s, p["result_no"], at + timedelta(seconds=4))


def _bootstrap(s, dec: list[dict]) -> list[tuple[datetime, int, object]]:
    """견본에 1호기 실적이 없을 때만: 1호기·P2 실적을 2호기 공수(견본)의 1.5배·2.5배로 지어 낸다(옛 방식). [(시각, 순서, Res)]."""
    u2 = {r["payload"]["result_no"] for r in dec if r["payload"]["wo_no"] in ("202611160001", "202611160003")}
    w2 = sum((Decimal(lb["payload"]["labor_hr"]) for lb in peer.rows("IF-MES-04") if lb["payload"]["result_no"] in u2), Decimal(0))
    print(f"  d78: MES 견본에 1호기 실적이 없어 1호기·P2 실적을 지어 받습니다(견본을 다시 뽑는 첫 바퀴, 2호기 {w2}시간)")
    days1 = _workdays("2026-11-01", "2026-11-10")
    r1 = spread(U1_WO, [(d, ["160022", "180041"]) for d in days1], w2 * Decimal("1.5"), last_done=True)
    weld = [(d, ["190027", "X250031"] + (["180041"] if d >= "2026-11-11" else [])) for d in _workdays("2026-11-03", "2026-11-17")]
    rp = spread("202610260004", weld, w2 * Decimal("2.5"))
    for wo, a, b, emps in (("202610260001", "2026-11-01 08:00", "2026-11-01 12:00", ["X250031"]),
                           ("202610260002", "2026-11-01 13:00", "2026-11-01 17:00", ["190027", "X250031"]),
                           ("202610260003", "2026-11-02 08:00", "2026-11-02 17:00", ["190027", "X250031"])):
        x, y, pp = _people_same(a, b, emps)
        rp.append(Res(wo, x, y, pp, proc_done=True))
    allr = r1 + rp
    number(allr)
    return [(r.end, 1, r) for r in allr]


def _send_synthetic(s, r: Res) -> None:
    from ..modules.pd.models import PdProc, PdWorkcenter
    from ..modules.pj.models import PjProject, PjUnit

    wo = s.scalars(select(PdWorkorder).where(PdWorkorder.wo_no == r.wo_no)).one()
    if r.wo_no == U1_WO and r.proc_done:  # 1호기 최종 공정: 공정검사(VT) 합격이 있어야 생산입고된다(04 7.5절)
        pjt = s.scalars(select(PjProject).where(PjProject.pjt_seq == wo.pjt_seq, PjProject.is_current.is_(True))).one()
        vt_at = r.end - timedelta(minutes=8)
        u.receive(s, "IF-MES-07", {
            "insp_no": "QI-2026-01541", "seq_no": 1, "insp_date": vt_at.date().isoformat(), "wo_no": r.wo_no, "pjt_no": pjt.pjt_no,
            "unit_no": s.get(PjUnit, wo.unit_seq).unit_no, "wbs_key": wo.wbs_key, "proc_cd": "P50", "insp_kind": "공정검사",
            "insp_party": "자체", "judge": "합격", "inspector_emp_no": "160022", "sec_grade": wo.sec_grade, "data_origin": wo.data_origin,
            "items": [{"insp_item_cd": "VT", "result_value": "이상 없음", "item_judge": "합격"}]}, account_id=MES, at=vt_at + timedelta(seconds=20))
    send(s, r, wo, s.get(PdProc, wo.proc_seq).proc_cd, s.get(PdWorkcenter, wo.wc_seq).wc_cd)


def run(s) -> None:
    dec = [r for r in peer.rows("IF-MES-03") if str(r["payload"].get("work_date", "")).startswith("2026-11")]
    events: list[tuple[datetime, int, object]] = [(_at(r), 1, r) for r in dec]
    events += [(_at(r), 0, r) for r in peer.rows("IF-MES-07")
               if r["payload"].get("insp_no") and r["payload"].get("wo_no") in DEC_WOS and r["created_at"][:7] == "2026-11"]
    if not any(r["payload"]["wo_no"] == U1_WO for r in dec):
        events = [e for e in events if not (e[1] == 0)] + _bootstrap(s, dec)
    for _t, kind, obj in sorted(events, key=lambda e: (e[0], e[1])):
        if isinstance(obj, Res):
            _send_synthetic(s, obj)
        elif kind == 0:
            u.receive(s, "IF-MES-07", obj["payload"], account_id=MES, at=_at(obj) + timedelta(seconds=20), path=peer.path_of(obj))
            continue
        else:
            receive_result(s, obj)
        u.mark_outbox_sent(s, delay=timedelta(seconds=30))
    s.flush()
