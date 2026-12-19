"""11월 초 1호기·P2 시연 거래 자료 (2026-12-11 반영, `plant/docs/시연-자료-대조.md` 17번). `uv run mes reset`에만 들어간다.

ERP 11월 원가의 1호기 보강 용접(`202610240001`)·P2 헤더(`BLR-260701-002`, `202610260001`~`0004`)의 작업실적·노무실적·자주검사는 MES가 원천이다.
전에는 ERP 시연 seed가 그 본문(IF-MES-03 22건·IF-MES-04 48건·IF-MES-07 1건)을 지어 받았고 MES에는 그 작업지시의 실적이 없었다.
이 seed가 MES 처리(받기·배분·실적·식별표·용접·자주검사)를 그 시각대로 불러 MES가 실제로 보내는 본문을 만든다. ERP는 그 본문을 견본
(`erp/demo/fixture/mes_outbox.json`)으로 받는다(`erp/demo/d78_mes.py`).

대본
- 10-24 09:00·10-26 09:00 ERP 작업지시 받기(IF-MES-02, ERP가 보낸 본문 `demo_fixture/erp_work.json` 그대로).
- 10-25·10-27 ITP 확정(1호기 생산계획 `202610230001`, P2 `202610250001`. 05 처리, `wo/seed/s705_demo_itp.py`의 `confirm_itp`).
- 10-31 오세훈 배분: 1호기 → WC150-A(11-01~12-10), P2 0001 → WC110-A, 0002 → WC120-A, 0003 → WC140-A, 0004 → WC150-A(11-03~12-17).
  1호기 용접사 배정 임도현(대표)·장하준. 11-01 09:30 윤가람이 1호기 이음 일람표(노즐 보강 `NZ` 4개, `WPS-GS-021`)를 확정한다.
- 1호기: 11-01 ~ 11-10 작업일마다 실적 하나(임도현·장하준 용접사). 11-01 ~ 11-03은 개선·예열 준비(용접 없음).
  11-04 09:30·09:40 ERP 출고 `202611040001`(강판 16 TON)·`202611040002`(ER70S-2 10 KG·E7018 20 KG)를 받아 10:00 임도현이 수령 → 식별표
  `MI202611040001`~`0003`, 용해번호 대조 10:10·10:12·10:14. E7018은 10:20~11:20 건조(350°C), 11:25 보관투입(120°C).
  11-04·11-07·11-08·11-09 이음 하나씩 용접(취부 → 루트 GTAW ER70S-2 → 필러·캡 SMAW E7018 → 완료·육안 합격). 모재는 강판 식별표(보강판)다.
  11-10 16:01 임도현 자주검사 종물(VT 합격, `QI-2026-01541`) → 16:09 박서준(WC150-A 반장)이 공정완료 → 생산입고 대상 통지.
- P2: 11-01 0001 절단(송지호 08:00~12:00), 0002 성형(박서준·송지호 13:00~17:00), 11-02 0003 조립(박서준·송지호 08:00~17:00) — 각 공정완료 8분 전
  자주검사 종물(`QI-2026-01538`~`01540`) → 박서준이 공정완료. 0004 용접(P50) 11-03 ~ 11-17 작업일(11-11부터 장하준 합류, 공정완료 없음).
- ERP의 완료 통지(IF-MES-02 순번 2)는 ERP가 보낸 때 받는다(견본에 있으면).

공수(사람마다 정수 분, 시간 = 분 ÷ 60 소수 5자리): 모든 행이 3의 배수 분이라 시간이 끝수 없이 떨어진다.
- 1호기: 11-01 ~ 11-09 435분(08:00~16:15), 11-10 429분(08:00~16:09) × 2명 = 6,948분 = 115.80000시간
- P2 0004: 11-03 435분, 11-04 ~ 11-10 432분(08:00~16:12) × 2명, 11-11 ~ 11-17 426분(08:00~16:06) × 3명 = 11,580분 = 193.00000시간
- 2호기 11월(`wd/seed/s690_demo.py`) 4,632분 = 77.20000시간. 그래서 용접 WC 공수 1호기 : 2호기 : P2 = 115.8 : 77.2 : 193.0 = 3 : 2 : 5 (ERP 06 7.4절).

순서: 다른 시연 seed 뒤, 나머지 ERP 작업지시·출고를 받는 `wo/seed/s900_demo_erp_rest.py` 앞(`ORDER = 897`). 앞선 seed가 만든 순번은 밀리지 않는다.
ERP 견본에 1호기 용접재료 출고(`202611040002`)가 아직 없으면(견본을 처음 다시 뽑는 첫 바퀴) 1호기는 건너뛴다(`s900`이 받기만 한다).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from mes.demo_util import (
    at, close_outbox, crew_seq, freeze_at, load_fixture, principal, receive, receive_work, set_serial, term_seq, unfreeze, user_seq,
    worker_seq,
)
from plant_common import clock

ORDER = 897
DEMO = True

U1_WO = "202610240001"
P2_WOS = ["202610260001", "202610260002", "202610260003", "202610260004", "202610260005", "202610260006"]
CONS_OUT = "202611040002"
IM, JANG, PARK, SONG, YOON = "160022", "180041", "190027", "X250031", "130027"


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


def _end(d: str, minutes: int, start: str = "08:00") -> str:
    """`start`부터 휴게(12:00~13:00)를 빼고 `minutes`분 일한 끝 시각."""
    t = datetime.fromisoformat(f"{d} {start}")
    morning = (datetime.fromisoformat(f"{d} 12:00") - t).total_seconds() / 60
    if minutes <= morning:
        return (t + timedelta(minutes=minutes)).strftime("%H:%M")
    return (datetime.fromisoformat(f"{d} 13:00") + timedelta(minutes=minutes - morning)).strftime("%H:%M")


U1_DAYS = [(d, 429 if d == "2026-11-10" else 435) for d in _workdays("2026-11-01", "2026-11-10")]
P2_WELD_DAYS = [(d, 435 if d == "2026-11-03" else (432 if d <= "2026-11-10" else 426), [PARK, SONG] + ([JANG] if d >= "2026-11-11" else []))
                for d in _workdays("2026-11-03", "2026-11-17")]
# 이음(일람표 순서 0~3)과 용접사. 이음번호는 MES 채번(`{품목약어}-NZ-{순번}`)이 정한다
U1_JOINT_DAYS = {"2026-11-04": (0, IM), "2026-11-07": (1, JANG), "2026-11-08": (2, IM), "2026-11-09": (3, JANG)}


def T(text: str) -> datetime:
    t = at(text)
    clock.set_frozen(t)
    return t


class Ctx:
    def __init__(self, s, wo_no: str, crew_cd: str, term_no: str):
        from mes.demo_util import wo_seq
        from mes.modules.wo.models import WoWorkorder

        self.s, self.wo_no = s, wo_no
        self.wo = wo_seq(s, wo_no)
        self.plant = s.get(WoWorkorder, self.wo).plant_seq
        self.crew, self.term = crew_seq(s, crew_cd), term_seq(s, term_no)

    def ctx(self, emp):
        return {"src_kind": "POP", "worker_seq": worker_seq(self.s, emp), "term_seq": self.term, "crew_seq": self.crew}

    def actor(self, emp):
        from mes.modules.wd.weld_services import Actor

        return Actor(worker_seq=worker_seq(self.s, emp), term_seq=self.term, crew_seq=self.crew, plant_seq=self.plant)


def start(c: Ctx, when: str, workers: list[tuple[str, str]]) -> dict:
    from mes.modules.pp import services as pp

    T(when)
    return pp.pp_save_result("시작", c.ctx(workers[0][0]), {
        "wo_seq": c.wo, "confirm_overtime": True,
        "workers": [{"worker_seq": worker_seq(c.s, e), "role": role} for e, role in workers]}, session=c.s)


def close(c: Ctx, emp: str, result_seq: int, when: str, *, proc_done: bool = False) -> dict:
    from mes.modules.pp import services as pp

    end = T(when)
    data = {"result_seq": result_seq, "end_at": end}
    if proc_done:
        data.update(is_proc_done=True)
    return pp.pp_save_result("종료", c.ctx(emp), data, session=c.s)


def self_check(c: Ctx, emp: str, result_seq: int, when: str, serial: int, items: list[tuple[str, str | None, str]]) -> str:
    """자주검사 종물(05 7.6절) 저장·확정. `items` = [(검사항목 코드, 측정값, 판정)]. 검사번호 `QI-2026-{serial}`."""
    from mes.modules.md.models import MdInspItem
    from mes.modules.qi import insp_services as ins
    from mes.modules.qi.common import Actor
    from mes.modules.qi.models import QiInsp

    s = c.s
    w = worker_seq(s, emp)
    a = Actor(who=w, user_seq=user_seq(s, emp), worker_seq=w, term_seq=c.term, crew_seq=c.crew, channel="POP")
    t = T(when)
    set_serial(s, "QI_INSP", t.date(), None, serial, force=True)
    rows = []
    for cd, value, judge in items:
        it = s.scalar(select(MdInspItem.insp_item_seq).where(MdInspItem.insp_item_cd == cd))
        rows.append({"insp_item_seq": it, "result_value": value, "item_judge": judge, "note": None})
    r = ins.self_check_save({"wo_seq": c.wo, "mode": "자주", "stage": "종물", "result_seq": result_seq, "items": rows}, actor=a, session=s)
    ins.insp_confirm(r["insp_seq"], actor=a, session=s)
    return s.get(QiInsp, r["insp_seq"]).insp_no


def _receive_done(s, work: list[dict], wo_no: str) -> None:
    """ERP가 보낸 완료 통지(IF-MES-02 순번 2)를 ERP가 만든 시각에 받는다. 견본에 없으면(첫 바퀴) 받지 않는다."""
    from mes.modules.wo.receive import wo_receive

    for e in work:
        p = e["payload"]
        if e["if_no"] == "IF-MES-02" and p["wo_no"] == wo_no and p["seq_no"] == 2:
            receive(s, wo_receive, "IF-MES-02", "/if/v1/mes/work-orders", p, e["created_at"][:19], key=wo_no)


# ================================================================ 준비: 받기·ITP·배분


def _prepare(s, work: list[dict], with_unit1: bool) -> None:
    from mes.modules.wo.seed.s490_demo import dispatch
    from mes.modules.wo.seed.s705_demo_itp import confirm_itp

    wos = ([U1_WO] if with_unit1 else []) + P2_WOS
    receive_work(s, [e for e in work if e["if_no"] == "IF-MES-02" and e["payload"]["wo_no"] in wos and e["payload"]["seq_no"] == 1])
    if with_unit1:
        confirm_itp(s, "202610230001", "2026-10-25 10:00")
    confirm_itp(s, "202610250001", "2026-10-27 10:00")
    d = date.fromisoformat
    if with_unit1:
        dispatch(s, U1_WO, "WC150", "WC150-A", d("2026-11-01"), d("2026-11-10"), "주간", "2026-10-31 09:20",
                 note="1호기 헤더 보강 용접. 헤더 용접 자격자(WC151-A 임도현·장하준) 지원")
    for wo_no, wc, crew, a, b in (("202610260001", "WC110", "WC110-A", "2026-11-01", "2026-11-01"),
                                  ("202610260002", "WC120", "WC120-A", "2026-11-01", "2026-11-01"),
                                  ("202610260003", "WC140", "WC140-A", "2026-11-02", "2026-11-02"),
                                  ("202610260004", "WC150", "WC150-A", "2026-11-03", "2026-11-17")):
        dispatch(s, wo_no, wc, crew, d(a), d(b), "주간", "2026-10-31 09:30")
    if with_unit1:
        from mes.modules.wd.seed.s690_demo import assign, make_map, wps_seq

        assign(s, U1_WO, IM, "2026-10-31 10:00", lead=True)
        assign(s, U1_WO, JANG, "2026-10-31 10:01")
        make_map(s, U1_WO, ("2026-11-01 09:20", "2026-11-01 09:30"),
                 [("NZ", 4, {"weld_position": "5G", "thk_mm": "7.1", "od_mm": "114.3", "wps_seq": wps_seq(s, "WPS-GS-021"), "combo_no": 1,
                             "_loc": "H1-NZ-01"})], drawing_rev="A")


# ================================================================ 1호기 자재·용접


def _tags(s) -> dict[str, str]:
    """11-04 출고 두 건 받기 → 임도현 수령·식별표·대조, E7018 건조·보관투입. {품번: 식별표 번호}."""
    from mes.modules.mt.seed.s580_demo import receive_and_tag, receive_issue
    from mes.modules.wd import cons_services as cs
    from mes.modules.wd.seed.s690_demo import tag_seq_of

    receive_issue(s, "202611040001")
    receive_issue(s, CONS_OUT)
    set_serial(s, "MT_IDTAG", date(2026, 11, 4), None, 1)
    loc = "용접 1작업장 자재 랙 R-2"
    kw = dict(worker=IM, term="POP-P1-006", location=loc)
    tags = {
        "PL-SA516G70-P1": receive_and_tag(s, "202611040001", 1, recv_at="2026-11-04 10:00", tag_at="2026-11-04 10:02",
                                          verify_at="2026-11-04 10:10", heat="P70-60871", **kw),
        "CM-ER70S2-24": receive_and_tag(s, CONS_OUT, 1, recv_at="2026-11-04 10:03", tag_at="2026-11-04 10:04", verify_at="2026-11-04 10:12",
                                        heat="S2-60977", **kw),
        "CM-E7018-32": receive_and_tag(s, CONS_OUT, 2, recv_at="2026-11-04 10:05", tag_at="2026-11-04 10:06", verify_at="2026-11-04 10:14",
                                       heat="E7-09052", **kw),
    }
    assert list(tags.values()) == ["MI202611040001", "MI202611040002", "MI202611040003"], tags
    tag = tag_seq_of(s, tags["CM-E7018-32"])
    w, term = worker_seq(s, IM), term_seq(s, "POP-P1-006")
    d1, d2 = T("2026-11-04 10:20"), T("2026-11-04 11:20")
    cs.cons_dry_record(tag, "건조", "OV-151", 350, start_at=d1, end_at=d2, by_worker=w, term_seq=term, now=d2, session=s)
    t3 = T("2026-11-04 11:25")
    cs.cons_dry_record(tag, "보관투입", "OV-151", 120, start_at=t3, by_worker=w, term_seq=term, now=t3, session=s)
    return tags


def _weld(c: Ctx, joint_idx: int, emp: str, d: str, tags: dict[str, str], first: bool) -> None:
    """이음 하나: 용접재료 불출(13:00) → 취부(13:10, 모재 강판 식별표 투입) → 루트 GTAW → 필러·캡 SMAW → 완료(육안 합격) → 남은 재료 반납(16:05)."""
    from mes.modules.wd import cons_services as cs
    from mes.modules.wd import weld_services as wd
    from mes.modules.wd.models import WdJoint
    from mes.modules.wd.seed.s690_demo import tag_seq_of

    s = c.s
    w = worker_seq(s, emp)
    T(f"{d} 13:00")
    g = cs.cons_issue(tag_seq_of(s, tags["CM-ER70S2-24"]), w, c.wo, Decimal("0.5"), by_worker=w, term_seq=c.term, now=at(f"{d} 13:00"),
                      session=s)
    T(f"{d} 13:01")
    e = cs.cons_issue(tag_seq_of(s, tags["CM-E7018-32"]), w, c.wo, Decimal("1.1"), container_no=f"Q-{emp[-3:]}", by_worker=w, term_seq=c.term,
                      now=at(f"{d} 13:01"),
                      session=s)
    a = c.actor(emp)
    js = list(s.scalars(select(WdJoint.joint_seq).where(WdJoint.wo_seq == c.wo).order_by(WdJoint.joint_no)))[joint_idx]
    plate = {"kind": "식별표", "no": tags["PL-SA516G70-P1"]}
    T(f"{d} 13:10")
    body = {"gap_mm": "2.0", "hilo_mm": "0.5", "bevel_deg": "30", "clean_ok": True, "judge": "합격", "base_a": plate, "base_b": plate,
            "confirm_input": True}
    if first:
        body.update(base_a_qty="16", base_b_qty="16")
    wd.fitup_save(c.wo, js, body, a, session=s)
    weld_seq = None
    for layer, iss, t0, t1, temp in (("루트", g, "13:20", "13:55", ("preheat_c", 100)), ("필러", e, "14:05", "14:50", ("interpass_c", 180)),
                                     ("캡", e, "15:00", "15:40", ("interpass_c", 200))):
        T(f"{d} {t0}")
        r = wd.pass_start(c.wo, js, {"wo_seq": c.wo, "joint_seq": js, "layer_kind": layer, "cons_issue_seq": iss.issue_seq, "position": "5G",
                                     temp[0]: temp[1]}, a, session=s)
        weld_seq = r["weld_seq"]
        T(f"{d} {t1}")
        wd.pass_end(r["pass_seq"], a, session=s)
    T(f"{d} 15:45")
    wd.weld_complete(weld_seq, c.wo, {"vt_judge": "합격", "vt_checks": ["비드 외관"], "stamp_marked": True}, a, joint_seq=js, session=s)
    T(f"{d} 16:05")
    cs.cons_return(g.issue_seq, Decimal("0.2"), 0, by_worker=w, now=at(f"{d} 16:05"), session=s)
    cs.cons_return(e.issue_seq, 0, 0, by_worker=w, now=at(f"{d} 16:05"), session=s)  # E7018은 다 쓴다(반납하면 재건조가 필요하다)


# ================================================================ 흐름


def run(s):
    work = load_fixture("erp_work")
    with_unit1 = any(e["if_no"] == "IF-MES-09" and e["payload"].get("out_no") == CONS_OUT for e in work)
    if not with_unit1:
        print(f"  s897: ERP 견본에 1호기 용접재료 출고 {CONS_OUT}가 없어 1호기를 건너뜁니다(견본을 다시 뽑는 첫 바퀴)")
    _prepare(s, work, with_unit1)
    u1 = Ctx(s, U1_WO, "WC150-A", "POP-P1-006") if with_unit1 else None
    p = {wo: Ctx(s, wo, crew, term) for wo, crew, term in (("202610260001", "WC110-A", "POP-P1-001"), ("202610260002", "WC120-A", "POP-P1-002"),
                                                          ("202610260003", "WC140-A", "POP-P1-004"), ("202610260004", "WC150-A", "POP-P1-005"))}
    W, H = "용접사", "작업자"
    tags: dict[str, str] = {}
    weld = {d: (m, emps) for d, m, emps in P2_WELD_DAYS}
    days = sorted({d for d, _m in U1_DAYS} | set(weld))
    first_joint = True
    for d in days:
        u1m = dict(U1_DAYS).get(d) if u1 else None
        late = None  # 17:00에 끝나는 P2 0002·0003(공정완료)
        # 08:00 시작: 1호기·P2 0001(11-01)·0003(11-02)·0004(11-03~)
        r1 = start(u1, f"{d} 08:00", [(IM, W), (JANG, W)]) if u1m else None
        if d == "2026-11-01":
            ra = start(p["202610260001"], f"{d} 08:00", [(SONG, H)])
            self_check(p["202610260001"], SONG, ra["result_seq"], f"{d} 11:52", 1538, [("HEAT", None, "합격"), ("DIM", "3250", "합격")])
            close(p["202610260001"], PARK, ra["result_seq"], f"{d} 12:00", proc_done=True)
            _receive_done(s, work, "202610260001")
            late = ("202610260002", start(p["202610260002"], f"{d} 13:00", [(PARK, H), (SONG, H)]), 1539, [("DIM", "273.1", "합격")])
        if d == "2026-11-02":
            late = ("202610260003", start(p["202610260003"], f"{d} 08:00", [(PARK, H), (SONG, H)]), 1540, [("FIT", None, "합격")])
        rw = None
        if d in weld:
            m, emps = weld[d]
            rw = start(p["202610260004"], f"{d} 08:00", [(e, H) for e in emps])
        if u1m and d == "2026-11-04":
            tags = _tags(s)
        if u1m and d in U1_JOINT_DAYS:
            joint, emp = U1_JOINT_DAYS[d]
            _weld(u1, joint, emp, d, tags, first_joint)
            first_joint = False
        # 끝: 시각 순서대로
        ends = []
        if r1:
            ends.append((_end(d, u1m), "u1"))
        if rw:
            ends.append((_end(d, weld[d][0]), "p2"))
        if late:
            ends.append(("17:00", "late"))
        for hhmm, who in sorted(ends):
            if who == "late":
                wo_no, r, serial, items = late
                self_check(p[wo_no], PARK, r["result_seq"], f"{d} 16:52", serial, items)
                close(p[wo_no], PARK, r["result_seq"], f"{d} 17:00", proc_done=True)
                _receive_done(s, work, wo_no)
            elif who == "p2":
                close(p["202610260004"], PARK, rw["result_seq"], f"{d} {hhmm}")
            elif d == "2026-11-10":
                t = (datetime.fromisoformat(f"{d} {hhmm}") - timedelta(minutes=8)).strftime("%H:%M")
                no = self_check(u1, IM, r1["result_seq"], f"{d} {t}", 1541, [("VT", None, "합격")])
                assert no == "QI-2026-01541", no
                close(u1, PARK, r1["result_seq"], f"{d} {hhmm}", proc_done=True)
                _receive_done(s, work, U1_WO)
            else:
                close(u1, IM, r1["result_seq"], f"{d} {hhmm}")
    close_outbox(s)
    unfreeze()
