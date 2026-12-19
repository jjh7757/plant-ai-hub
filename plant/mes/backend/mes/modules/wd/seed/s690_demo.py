"""04 용접 시연 거래 자료 — 2호기 고압 모듈 용접 (개요 10.2·10.3절, 04 7.18절, 03 7.22절). `uv run mes reset`에만 들어간다.

03(자재 절단·투입·실적)과 02(배정·상태)의 시연 자료가 용접 기록과 같은 실적 안에서 얽혀 한 파일로 합쳤다: 취부·패스는 열린 실적이 있어야 하고,
절단·투입은 그 실적 안에서 하며, 공정완료·ERP 완료 수신은 용접이 끝나야 한다. 그래서 시각 순서대로 한 대본(timeline)으로 쓴다.

대본(시연 기준일 2026-12-18의 상태를 만든다)
- 11-17 10:40 / 11:40 이음 일람표 확정: 0001(HPSH-CW-001~048), 0003(HPEV-CW-001~060). 11-18 15:10 0005(헤더 10개). 용접사 배정.
- 11-18 0001: 튜브 T22 절단·투입 후 48개 이음 용접, 11-29 공정완료 -> 16:42 ERP 완료(IF-MES-02).
  11월 실적 시각: 11-18 13:04~16:55(두 사람), 11-21~12-30 오전 08:05~12:00, 오후 13:05~16:55, 11-29 오후 13:02~16:42, 11-30 08:10~12:00(두 사람).
  11월 2호기 공수 합이 77.20000시간(4,632분)이 되게 맞춘 시각이다(2026-12-11 반영). ERP 11월 원가의 용접 WC 배부 비 1호기 : 2호기 : P2 = 3 : 2 : 5가
  MES 공수(사람마다 정수 분, 소수 5자리 시간)로 정확히 나오게 한다(1호기 115.80000·P2 193.00000시간은 `pp/seed/s897_demo_dec.py`).
  전에는 오전이 11:58에 끝나 합이 76.84994시간이었고, 그 1.5배·2.5배는 정수 분으로 만들 수 없었다.
- 11-30 0003: `WR202611300001` 튜브 절단(피스 -01·-02·잔재 -03, 이기 확인, 투입). 12-04 ~ 12-16 60개 이음 용접(취부·패스 셋·완료).
  12-05 `HPEV-CW-017`(`WR202612050003`), 12-14 실적 둘(`WR202612140002`·`0005`), 12-16 `WR202612160007` 공정완료 -> 17:22 ERP 완료 수신.
- 이음 상태: 증발기 60개와 과열기 48개 모두 `검사대기`(용접 완료, RT 100% 대기). RT·판정은 2단계(05) 몫.

이음 낱낱의 값(위치·시각·모재 피스)은 설계서에 없어 규칙에서 채웠다(자체 값): 한 이음의 취부 1회·패스 3개(루트·필러·캡), 하루 6개 안팎.
모재 피스는 한 튜브에서 자른 두 피스(-01·-02)를 모든 이음의 모재 A·B로 쓴다(설계서의 `HPEV-CW-017`만 A = -02, B = -01).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from plant_common import clock

from mes.demo_util import (
    at, close_mail, close_outbox, crew_seq, freeze_at, pdf, principal, receive, set_serial, term_seq, unfreeze, user_seq, wo_seq,
    worker_seq,
)
from mes.modules.md.models import MdDrawing, MdDrawingItem, MdDrawingRev, MdItem
from mes.modules.sy import attach_services as att
from mes.modules.wd import weldmap_services as wm
from mes.modules.wd.models import WdJointType, WdWps
from mes.modules.wo import dispatch_services as ds
from plant_common.codes import code

ORDER = 720  # 05 기준 seed(700)·ITP(705) 뒤. 파일 이름은 설계 대역(690)을 따랐다
DEMO = True

WORKERS = {"박서준": "190027", "송지호": "X250031", "임도현": "160022", "장하준": "180041", "윤가람": "130027", "오세훈": "170031"}


def jt_seq(s, abbr):
    return s.scalar(select(WdJointType.jt_seq).where(WdJointType.jt_abbr == abbr))


def wps_seq(s, no):
    return s.scalar(select(WdWps.wps_seq).where(WdWps.wps_no == no))


def header_drawing(s):
    """헤더 조립체 도면 `D-HRS260202-HPHD-001` Rev.A(01 기준정보 견본이 이 도면은 넣지 않았다 -> 직접 넣는다. 일람표가 도면 Rev를 요구한다)."""
    item = s.scalars(select(MdItem).where(MdItem.item_no == "HRS-260202-001-02-HPHD")).one()
    d = MdDrawing(drawing_no="D-HRS260202-HPHD-001", title="고압 헤더 조립체 조립도", erp_pjt_no=item.erp_pjt_no, use_yn=True)
    s.add(d)
    s.flush()
    s.add(MdDrawingItem(dwg_seq=d.dwg_seq, item_seq=item.item_seq))
    grp = att.attach_new_group("01", "md_drawing_rev", None, "대외비", "자사", session=s)
    att.attach_put(grp, [("D-HRS260202-HPHD-001 Rev.A.pdf", pdf())], "대외비", "자사", "01", "md_drawing_rev", None, session=s)
    uid = user_seq(s, WORKERS["윤가람"])
    r = MdDrawingRev(dwg_seq=d.dwg_seq, rev_no="A", status=code("1510", "유효", session=s), change_summary="초판",
                     effective_from=date(2026, 11, 1), sec_grade=code("1511", "대외비", session=s), data_origin=code("1512", "자사", session=s),
                     sheet_count=2, attach_group_seq=grp, registered_by=uid, approved_by=user_seq(s, WORKERS["오세훈"]),
                     approved_at=datetime(2026, 11, 1, 9, 0))
    s.add(r)
    s.flush()
    d.current_rev_seq = r.dwg_rev_seq
    s.flush()


def make_map(s, erp_wo_no, when, joints, *, drawing_rev=None):
    """일람표를 만들고 이음을 더해 확정한다. `joints` = [(이음유형, 개수, 템플릿)]."""
    freeze_at(when[0])
    who = principal(s, WORKERS["윤가람"])
    mp = wm.weldmap_create(erp_wo_no, who, dwg_rev_no=drawing_rev, session=s)
    for abbr, n, tpl in joints:
        wm.joints_add_range(mp.map_seq, jt_seq(s, abbr), n, tpl, who, start_loc=tpl.pop("_loc", None) if "_loc" in tpl else None, session=s)
    freeze_at(when[1])
    wm.weldmap_confirm(mp.map_seq, who, session=s)
    return mp


def assign(s, erp_wo_no, emp, when, *, lead=False):
    freeze_at(when)
    r = ds.wo_assign_add(wo_seq(s, erp_wo_no), worker_seq(s, emp), "용접사", principal(s, WORKERS["오세훈"]), is_lead=lead, session=s)
    assert r["ok"], r
    return r


def run(s):
    header_drawing(s)
    tube = dict(weld_position="5G", thk_mm="4.0", od_mm="38.1", _loc="A-01")
    # ---- 11-17 ~ 11-18 이음 일람표 확정(윤가람)
    make_map(s, "202611160001", ("2026-11-17 10:20", "2026-11-17 10:40"),
             [("CW", 48, {**tube, "wps_seq": wps_seq(s, "WPS-GT-012"), "combo_no": 2})])
    make_map(s, "202611160003", ("2026-11-17 11:20", "2026-11-17 11:40"),
             [("CW", 60, {**tube, "wps_seq": wps_seq(s, "WPS-GT-012"), "combo_no": 1})])
    gs = wps_seq(s, "WPS-GS-021")
    make_map(s, "202611160005", ("2026-11-18 14:50", "2026-11-18 15:10"),
             [("EP", 4, {"weld_position": "2G", "thk_mm": "16", "od_mm": "273.1", "wps_seq": gs, "combo_no": 1, "_loc": "H-EP-01"}),
              ("NZ", 4, {"weld_position": "5G", "thk_mm": "7.1", "od_mm": "114.3", "wps_seq": gs, "combo_no": 1, "_loc": "H-NZ-01"}),
              ("FL", 2, {"weld_position": "2G", "thk_mm": "16", "od_mm": "273.1", "wps_seq": gs, "combo_no": 1, "_loc": "H-FL-01"})],
             drawing_rev="A")
    # ---- 용접사 배정(오세훈)
    assign(s, "202611160001", "190027", "2026-11-17 11:50", lead=True)
    assign(s, "202611160003", "190027", "2026-11-17 11:52", lead=True)
    assign(s, "202611160005", "160022", "2026-11-18 15:30", lead=True)
    assign(s, "202611160005", "180041", "2026-11-18 15:31")
    flow_0001(s)
    flow_0003(s)
    after(s)
    close_outbox(s)
    close_mail(s)
    unfreeze()


# ================================================================ 용접 흐름 도우미

TERM = "POP-P1-005"
JOINT_FIRST_PASS = {"HPEV": {"root": 18, "filler": 140, "cap": 165}, "HPSH": {"root": 160, "filler": 220, "cap": 230}}


def T(dt: datetime) -> datetime:
    clock.set_frozen(dt)
    return dt


class Env:
    """한 작업지시의 흐름이 같이 쓰는 값."""

    def __init__(self, s, wo_no, abbr, crew_cd="WC150-A"):
        from mes.modules.md.models import MdCrew
        from mes.modules.wo.models import WoWorkorder

        self.s, self.wo_no, self.abbr = s, wo_no, abbr
        self.wo = wo_seq(s, wo_no)
        w = s.get(WoWorkorder, self.wo)
        self.plant = w.plant_seq
        self.crew = crew_seq(s, crew_cd)
        self.term = term_seq(s, TERM)
        self.pieces: tuple[int, int] | None = None
        self.qi_serial: int | None = None  # 공정완료 직전 자주검사의 설계서 번호(05 7.20절: QI-2026-01568, QI-2026-00131)
        self.joint_seq = {j.joint_no: j.joint_seq for j in s.scalars(select(_Joint()).where(_Joint().wo_seq == self.wo))}

    def ctx(self, emp):
        return {"src_kind": "POP", "worker_seq": worker_seq(self.s, emp), "term_seq": self.term, "crew_seq": self.crew}

    def actor(self, emp):
        from mes.modules.wd.weld_services import Actor

        return Actor(worker_seq=worker_seq(self.s, emp), term_seq=self.term, crew_seq=self.crew, plant_seq=self.plant)


def _Joint():
    from mes.modules.wd.models import WdJoint

    return WdJoint


def tag_seq_of(s, tag_no):
    from mes.modules.mt.models import MtIdtag

    return s.scalar(select(MtIdtag.tag_seq).where(MtIdtag.tag_no == tag_no))


def start_result(env, when, workers, *, serial=None):
    """실적 시작(POP). `workers` = [(사번, 역할)] 첫 사람이 로그인한 사람(대표)."""
    from mes.modules.pp import services as pp

    s = env.s
    d = when.date()
    if serial:
        set_serial(s, "PP_RESULT", d, None, serial)
    T(when)
    r = pp.pp_save_result("시작", env.ctx(workers[0][0]), {
        "wo_seq": env.wo, "confirm_overtime": True,
        "workers": [{"worker_seq": worker_seq(s, e), "role": role} for e, role in workers]}, session=s)
    return r


def close_result(env, emp, result_seq, end, *, proc_done=False):
    from mes.modules.pp import services as pp

    T(end)
    data = {"result_seq": result_seq, "end_at": end}
    if proc_done:
        data.update(is_proc_done=True)
    return pp.pp_save_result("종료", env.ctx(emp), data, session=env.s)


def cut_and_input(env, tag_no, *, cut_emp, verify_emp, when_cut, when_verify, result_seq, lengths=(3250, 2900), remnant_location=None):
    """절단(이기) -> 이기 확인(다른 사람) -> 투입. 피스 번호 두 개를 돌려준다(잔재는 투입하지 않는다)."""
    from mes.modules.mt import cut_services as cs
    from mes.modules.mt import services as mt

    s = env.s
    T(when_cut)
    out = cs.mt_cut_save(result_seq, {"tag_seq": tag_seq_of(s, tag_no)},
                         [{"length_mm": n, "transfer_method": "마커"} for n in lengths], {"worker_seq": worker_seq(s, cut_emp), "term_seq": env.term},
                         stock_length_mm=12000, kerf_mm=3, remnant={"location": remnant_location} if remnant_location else None, session=s)
    T(when_verify)
    seqs = [p["piece_seq"] for p in out["pieces"] if not p["is_remnant"]]
    for p in out["pieces"]:
        cs.mt_piece_transfer_verify(p["piece_seq"], worker_seq(s, verify_emp), session=s)
    for ps in seqs:
        mt.mt_input_add(result_seq, {"piece_seq": ps}, None, {"worker_seq": worker_seq(s, verify_emp), "term_seq": env.term}, session=s)
    env.pieces = (seqs[0], seqs[1])
    return out


def schedule(joint_no, t0, special=None):
    """한 이음의 시각표(분 오프셋). `special`이면 설계서 값(HPEV-CW-017)."""
    if special:
        return dict(fit=0, root=(15, 40), filler=(45, 65), cap=(70, 90), done=95, total=100)
    return dict(fit=0, root=(10, 33), filler=(36, 55), cap=(57, 70), done=72, total=75)


def weld_joint(env, emp, joint_no, t0, issue_seq, *, special=False, swap=False, per=None, measurer=None):
    """취부(가용접 포함) -> 패스 셋(루트·필러·캡) -> 용접 완료. 끝난 다음 이음의 시작 시각을 돌려준다."""
    from mes.modules.wd import weld_services as wd

    s = env.s
    a = env.actor(emp)
    sch = schedule(joint_no, t0, special)
    js = env.joint_seq[joint_no]
    pa, pb = env.pieces if not swap else env.pieces[::-1]
    pre = JOINT_FIRST_PASS[env.abbr]
    T(t0 + timedelta(minutes=sch["fit"]))
    wd.fitup_save(env.wo, js, {
        "gap_mm": "2.5", "hilo_mm": "0.3", "bevel_deg": "37.5", "clean_ok": True, "purge_ok": True, "judge": "합격",
        "base_a": {"kind": "피스", "seq": pa}, "base_b": {"kind": "피스", "seq": pb}, "confirm_input": True,
        "tack": {"layer_kind": "가용접", "cons_issue_seq": issue_seq, "preheat_c": pre["root"]}}, a, session=s)
    weld_seq = None
    for layer, key in (("루트", "root"), ("필러", "filler"), ("캡", "cap")):
        a0, a1 = sch[key]
        T(t0 + timedelta(minutes=a0))
        body = {"wo_seq": env.wo, "joint_seq": js, "layer_kind": layer, "cons_issue_seq": issue_seq, "position": "5G"}
        body["preheat_c" if layer == "루트" else "interpass_c"] = pre[key]
        r = wd.pass_start(env.wo, js, body, a, session=s)
        weld_seq = r["weld_seq"]
        T(t0 + timedelta(minutes=a1))
        wd.pass_end(r["pass_seq"], a, session=s)
    T(t0 + timedelta(minutes=sch["done"]))
    wd.weld_complete(weld_seq, env.wo, {"vt_judge": "합격", "vt_checks": ["비드 외관"], "stamp_marked": True}, a, joint_seq=js, session=s)
    return t0 + timedelta(minutes=sch["total"])


def issue_cons(env, tag_no, emp, qty, when):
    from mes.modules.wd import cons_services as cs

    s = env.s
    w = worker_seq(s, emp)
    T(when)
    return cs.cons_issue(tag_seq_of(s, tag_no), w, env.wo, qty, by_worker=w, term_seq=env.term, now=when, session=s)


def return_cons(env, issue, emp, issued, used, when):
    from mes.modules.wd import cons_services as cs

    T(when)
    cs.cons_return(issue.issue_seq, Decimal(str(issued)) - Decimal(str(used)), 0, by_worker=worker_seq(env.s, emp), now=when, session=env.s)


def weld_session(env, emp, issue, start, end, joints, *, workers, serial=None, first_t0=None, special=(), swap=(), proc_done=False, stop=None,
                 remove=None):
    """실적 하나: 시작 -> 이음들 -> 종료. 닫은 실적(`result_no`)을 돌려준다."""
    from mes.modules.pp import services as pp
    from mes.modules.pp import result_services as rs

    s = env.s
    r = start_result(env, start, workers, serial=serial)
    t = first_t0 or (start + timedelta(minutes=5))
    def do_stop(t):
        stop[2] = True
        T(stop[0])
        st = rs.stop_start(r["result_seq"], stop[3], env.ctx(emp), session=s)
        T(stop[1])
        rs.stop_end(st["stop_seq"], env.ctx(emp), session=s)
        return max(t, stop[1])

    for jn in joints:
        # 정지는 이음과 이음 사이에 둔다: 다음 이음이 정지 시작 뒤까지 걸리면 그 이음을 정지 해제 뒤로 미룬다(패스 도중에 멈추지 않게).
        # "이음을 시작할 때 정지 시작이 이미 지났는가"로만 보면, 정지 앞에서 끝나는 마지막 이음 뒤로는 정지가 한 번도 걸리지 않는다
        span = timedelta(minutes=schedule(jn, t, jn in special)["total"])
        if stop and not stop[2] and t + span > stop[0]:
            t = do_stop(t)
        t = weld_joint(env, emp, jn, t, issue.issue_seq, special=jn in special, swap=jn in swap)
    if stop and not stop[2]:
        do_stop(t)
    if remove:
        T(remove[0])
        rs.worker_remove(r["result_seq"], worker_seq(s, remove[1]), env.ctx(emp), reason=remove[2], session=s)
    if proc_done:
        self_check(env, emp, r["result_seq"], end - timedelta(minutes=8))
    close_result(env, emp, r["result_seq"], end, proc_done=proc_done)
    return r


def self_check(env, emp, result_seq, when):
    """공정완료 직전 자주검사 종물(05 7.6절): 05 QI_POINT 패널이 "자주검사 종물 확정·합격"을 공정완료의 조건으로 본다. 05의 처리를 부른다.
    육안(VT) 판정은 04 이음 육안 요약(모두 합격)이 기본값이다. 이 기록은 2단계(05)가 이어받는 자료가 아니라 공정완료에 필요한 선행 자료다."""
    from mes.modules.qi import insp_services as ins
    from mes.modules.qi.common import Actor

    from mes.modules.qi import itp_services as its
    from mes.modules.qi.models import QiItpAct
    from mes.modules.wo.models import WoWorkorder

    s = env.s
    w = worker_seq(s, emp)
    a = Actor(who=w, user_seq=user_seq(s, emp), worker_seq=w, term_seq=env.term, crew_seq=env.crew, channel="POP")
    T(when)
    if env.qi_serial:  # 05 7.20절의 검사번호(그 해의 순번)에 맞춘다
        set_serial(s, "QI_INSP", when.date(), None, env.qi_serial, force=True)
    itp = its.itp_of_plan(s.get(WoWorkorder, env.wo).plan_seq, s)
    act = s.scalars(select(QiItpAct).where(QiItpAct.itp_seq == itp.itp_seq, QiItpAct.sort_no == 50)).one()  # 활동 50 용접부 육안(자체 H)
    r = ins.self_check_save({"wo_seq": env.wo, "mode": "자주", "stage": "종물", "result_seq": result_seq, "act_seq": act.act_seq}, actor=a, session=s)
    ins.insp_confirm(r["insp_seq"], actor=a, session=s)


def jn(abbr, a, b=None):
    return [f"{abbr}-CW-{n:03d}" for n in range(a, (b or a) + 1)]


# ================================================================ 0001 과열기 코일 (11-18 ~ 11-29)

def flow_0001(s):
    from mes.demo_util import receive
    from mes.modules.wo.receive import wo_receive
    from mes.modules.wo.seed.s490_demo import ROWS, body

    env = Env(s, "202611160001", "HPSH")
    env.qi_serial = 1568  # QI-2026-01568
    J = lambda a, b=None: jn("HPSH", a, b)  # noqa: E731
    days = [("2026-11-18", [J(1, 2)]), ("2026-11-21", [J(3, 5), J(6, 8)]), ("2026-11-22", [J(9, 11), J(12, 14)]),
            ("2026-11-23", [J(15, 17), J(18, 20)]), ("2026-11-24", [J(21, 23), J(24, 26)]), ("2026-11-25", [J(27, 29), J(30, 32)]),
            ("2026-11-27", [J(33, 35), J(36, 38)]), ("2026-11-28", [J(39, 41), J(42, 44)]), ("2026-11-29", [J(45, 47), J(48)])]
    first = True
    for d, parts in days:
        day = date.fromisoformat(d)
        n = sum(len(p) for p in parts)
        issued, used = round(n * 0.1 + 0.2, 2), round(n * 0.1, 2)
        if first:  # 11-18: 오후에 시작(13:05), 절단·투입 뒤 용접
            r = start_result(env, at(f"{d} 13:04"), [("190027", "용접사"), ("X250031", "보조")])
            cut_and_input(env, "MI202611180002", cut_emp="X250031", verify_emp="190027", when_cut=at(f"{d} 13:30"), when_verify=at(f"{d} 13:45"),
                          result_seq=r["result_seq"])
            iss = issue_cons(env, "MI202611170004", "190027", issued, at(f"{d} 13:50"))
            t = at(f"{d} 14:00")
            for j in parts[0]:
                t = weld_joint(env, "190027", j, t, iss.issue_seq)
            close_result(env, "190027", r["result_seq"], at(f"{d} 16:55"))
            return_cons(env, iss, "190027", issued, used, at(f"{d} 17:00"))
            first = False
            continue
        iss = issue_cons(env, "MI202611170004", "190027", issued, at(f"{d} 08:02"))
        for k, joints in enumerate(parts):
            if not joints:
                continue
            last = d == "2026-11-29" and k == 1
            st = at(f"{d} 08:05") if k == 0 else (at(f"{d} 13:02") if last else at(f"{d} 13:05"))
            en = at(f"{d} 12:00") if k == 0 else (at(f"{d} 16:42") if last else at(f"{d} 16:55"))
            weld_session(env, "190027", iss, st, en, joints, workers=[("190027", "용접사")], proc_done=last)
        return_cons(env, iss, "190027", issued, used, at(f"{d} 17:00"))
    # 11-29 16:42 ERP 완료 수신
    receive(s, wo_receive, "IF-MES-02", "/if/v1/mes/work-orders", body(ROWS[0], s, seq_no=2, status="완료"), "2026-11-29 16:42", key="202611160001")


# ================================================================ 0003 증발기 코일 (11-30 ~ 12-16)

def flow_0003(s):
    from mes.demo_util import receive
    from mes.modules.wo.receive import wo_receive
    from mes.modules.wo.seed.s490_demo import ROWS, body

    env = Env(s, "202611160003", "HPEV")
    env.qi_serial = 131  # QI-2026-00131
    J = lambda a, b=None: jn("HPEV", a, b)  # noqa: E731
    # 11-30 절단·투입(WR202611300001)
    r = start_result(env, at("2026-11-30 08:10"), [("190027", "용접사"), ("X250031", "보조")])
    cut_and_input(env, "MI202611180003", cut_emp="X250031", verify_emp="190027", when_cut=at("2026-11-30 09:05"), when_verify=at("2026-11-30 09:15"),
                  result_seq=r["result_seq"], remnant_location="용접 1작업장 잔재 랙 R-2")  # 03 7.22절: 잔재 -03의 보관 위치
    close_result(env, "190027", r["result_seq"], at("2026-11-30 12:00"))
    P, S = ("190027", "용접사"), ("X250031", "보조")
    TAG = "MI202611170005"
    # (날짜, [세션: (시작, 끝, 이음, 옵션)], 불출, 사용)
    days = [
        ("2026-12-04", [("08:05", "11:58", J(1, 3), {}), ("13:05", "16:55", J(4, 6), {})], 1.1, 0.6),
        ("2026-12-05", [("08:00", "11:58", J(17, 18), dict(serial=3, first="08:40", workers=[P, S], special=("HPEV-CW-017",), swap=("HPEV-CW-017",))),
                        ("13:05", "16:50", J(15, 16) + J(19), {})], 2.0, 0.8),
        ("2026-12-06", [("08:05", "11:58", J(20) + J(7, 8), {}), ("13:05", "16:55", J(9, 11), {})], 1.1, 0.6),
        ("2026-12-07", [("08:05", "11:58", J(12, 14), {}), ("13:05", "16:55", J(21, 23), {})], 1.1, 0.6),
        ("2026-12-08", [("08:05", "11:58", J(24, 26), {}), ("13:05", "16:55", J(27, 29), {})], 1.1, 0.6),
        ("2026-12-09", [("08:05", "11:58", J(30, 32), {})], 0.8, 0.2),
        ("2026-12-11", [("08:05", "11:58", J(33, 35), {}), ("13:05", "16:55", J(36, 38), dict(serial=7))], 1.1, 0.6),  # 0002·0006은 0004 RT(05 시연 seed)
        ("2026-12-12", [("08:05", "11:58", J(39, 41), {}), ("13:05", "16:55", J(42, 44), {})], 1.1, 0.6),
        ("2026-12-13", [("08:05", "11:58", J(45, 47), {}), ("13:05", "16:55", J(48, 50), {})], 1.1, 0.6),
        ("2026-12-14", [("08:05", "12:00", J(51, 52), dict(serial=2, stop=[at("2026-12-14 09:40"), at("2026-12-14 10:10"), False, "크레인·운반 대기"])),
                        ("13:00", "17:00", J(53, 55), dict(serial=5, workers=[P, S], remove=(at("2026-12-14 15:00"), "X250031", "자재 정리")))], 1.1, 0.6),
        ("2026-12-16", [("08:02", "12:00", J(56, 58), dict(serial=3)),
                        ("13:00", "17:20", J(59, 60), dict(serial=7, workers=[P, S], proc_done=True,
                                                                  remove=(at("2026-12-16 17:00"), "X250031", "퇴근")))], 1.3, 0.8),
    ]
    # 반장 확인(03 7.22절): 12-14의 두 실적은 17:10, 12-16의 두 실적은 17:35에 박서준(`WC150-A` 반장)이 확인했다
    confirm_at = {"2026-12-14": "17:10", "2026-12-16": "17:35"}
    closed: dict[str, list[int]] = {}

    def foreman_confirm(d):
        from mes.modules.pp import result_services as rs

        T(at(f"{d} {confirm_at[d]}"))
        out = rs.confirm_results(closed[d], env.ctx("190027"), session=s)
        assert out["count"] == len(closed[d]), out

    for d, sessions, issued, used in days:
        iss = issue_cons(env, TAG, "190027", issued, at(f"{d} 07:58"))
        for st, en, joints, opt in sessions:
            kw = dict(opt)
            first = kw.pop("first", None)
            r = weld_session(env, "190027", iss, at(f"{d} {st}"), at(f"{d} {en}"), joints, workers=kw.pop("workers", [P]),
                             first_t0=at(f"{d} {first}") if first else None, **kw)
            closed.setdefault(d, []).append(r["result_seq"])
        if confirm_at.get(d, "99:99") < "17:30":  # 시각 순서대로: 17:10 확인 -> 17:30 용접재료 반납
            foreman_confirm(d)
        return_cons(env, iss, "190027", issued, used, at(f"{d} 17:30"))
    receive(s, wo_receive, "IF-MES-02", "/if/v1/mes/work-orders", body(ROWS[2], s, seq_no=2, status="완료"), "2026-12-16 17:22", key="202611160003")
    foreman_confirm("2026-12-16")  # 17:35 — 17:22 ERP 완료 수신 뒤


def after(s):
    """3호기 일람표(12-11 10:20 확정), 자격 판정 갱신(아침 배치가 한 것처럼)."""
    from mes.modules.wd import qual_services as qs
    from mes.modules.wd.models import WdQualState, WdWelder

    make_map(s, "202612070001", ("2026-12-11 10:00", "2026-12-11 10:20"),
             [("CW", 48, dict(weld_position="5G", thk_mm="4.0", od_mm="38.1", wps_seq=wps_seq(s, "WPS-GT-012"), combo_no=2, _loc="C-01"))])
    e7018(s)
    welders = list(s.scalars(select(WdWelder)))
    for day in ("2026-11-09", "2026-12-01", "2026-12-08", "2026-12-18"):
        freeze_at(f"{day} 05:10")
        for w in welders:
            for proc in ("GTAW", "SMAW"):
                qs.qual_refresh(w.welder_seq, proc, today=date.fromisoformat(day), session=s)


def e7018(s):
    """2026-12-15 ERP 출고 `202612150003`(E7018 20 KG, 작업지시 없음·2호기) -> 식별표 `MI202612150002`(WC151-A 임도현 11:30 대조 일치)
    -> 13:00~14:00 건조 350°C(오븐 `OV-151`) -> 14:05 보관투입 120°C. 0005(12-25~)에서 불출 예정이라 불출은 하지 않는다.
    설계서의 `WC151-A` 반장은 01 seed에 없어 임도현이 한 것으로 했다(자체). 온도계(`TM-OV-151`)는 05 계측기 견본이 있어야 해서 적지 않았다."""
    from mes.modules.mt.seed.s580_demo import receive_and_tag, receive_issue
    from mes.modules.wd import cons_services as cs

    receive_issue(s, "202612150003")  # ERP가 실제로 보낸 본문(10:04, 성적서 파일 참조 포함)을 그대로 받는다
    set_serial(s, "MT_IDTAG", date(2026, 12, 15), None, 2)
    no = receive_and_tag(s, "202612150003", 1, recv_at="2026-12-15 11:10", tag_at="2026-12-15 11:20", verify_at="2026-12-15 11:30",
                         heat="E7-12031", worker="160022", term="POP-P1-007", location="용접 2작업장 자재 랙")
    assert no == "MI202612150002", no
    tag = tag_seq_of(s, no)
    w, term = worker_seq(s, "160022"), term_seq(s, "POP-P1-007")
    d1, d2 = at("2026-12-15 13:00"), at("2026-12-15 14:00")
    T(d2)
    cs.cons_dry_record(tag, "건조", "OV-151", 350, start_at=d1, end_at=d2, by_worker=w, term_seq=term, now=d2, session=s)
    T(at("2026-12-15 14:05"))
    cs.cons_dry_record(tag, "보관투입", "OV-151", 120, start_at=at("2026-12-15 14:05"), by_worker=w, term_seq=term, now=at("2026-12-15 14:05"),
                       session=s)
