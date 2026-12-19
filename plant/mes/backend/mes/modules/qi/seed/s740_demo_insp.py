"""05 검사 시연 거래 자료 (05 7.20절, 03 7.22절, 개요 10.3절): 과열기 RT, 증발기 1차 RT(`QI-2026-00118`, 이음 `HPEV-CW-017` 불합격), 검사 요청.
`uv run mes reset`에만 들어간다.

대본(진짜 처리를 그 시각으로 얼려 부른다)
- 2026-12-08 13:10 최유진이 0002(과열기 RT, P70)를 시작 `WR202612080003` → RT 묶음(48개, 디지털) 촬영·판독 → 14:55 확정 `QI-2026-00087`(48/0/0)
  → 15:00 공정완료(양품 1) → 15:12 ERP 완료 수신. 같은 날 16:10 박서준이 0004의 RT 검사를 요청 `QR202612080002`(이음 001~030, 희망 12-11 08:30),
  16:40 최유진 접수.
- 2026-12-11 08:30 한결비파괴검사(주) 촬영원이 `POP-P1-009`에서 0004를 시작 `WR202612110002`(0004 배분 → 진행) → 촬영(08:30 ~ 10:20), 09:50 관리자호출(품질)
  → 09:54 접수, 10:30 최유진이 판독 실적 `WR202612110006` 시작 → 판독 → 11:05 묶음 확정 `QI-2026-00118`(29/1/0, `HPEV-CW-017` 융합불량)
  → 04 `joint_set_inspected`, IF-MES-07 순번 1, `QI-REJECT`, 부적합 자동 초안(`NCR-2026-0031`의 시작). 11:06 관리자호출 조치완료.
- 2026-12-16 17:25 박서준이 0004의 두 번째 RT 요청 `QR202612160003`(이음 031~060, 희망 12-19 08:30), 12-18 08:40 최유진 접수.
부적합 발행~재작업지시는 `nc/seed/s750_demo_ncr.py`가 이어서 한다.

번호: 검사번호는 시각 순서가 아니라 파일 순서로 만들기 때문에 `set_serial(force=True)`로 설계서 번호(`00087`, `00118`)에 맞춘다.
설계서에서 처리가 만들 수 없어 자체 판단한 것: 과열기 RT의 촬영자·시각(설계서는 최유진 실적만 적음 → 최유진이 촬영·판독), 이음마다 영상 파일 1장(자리표시 PNG),
증발기 RT의 촬영원은 외부직원이 한 명(구태오)뿐이라 설계서의 "2명" 중 한 명.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from mes.demo_util import at, close_outbox, freeze_at, receive, set_serial, term_seq, unfreeze, user_seq, wo_seq, worker_seq
from mes.modules.wd.seed.s690_demo import Env, T, close_result, start_result

ORDER = 740
DEMO = True

PNG = "iVBORw0KGgo="  # 자리표시 영상 한 장
XR = "XR-HG-02"


def actor_of(env: Env, emp: str):
    from mes.modules.qi.common import Actor

    w = worker_seq(env.s, emp)
    return Actor(who=w, user_seq=user_seq(env.s, emp), worker_seq=w, term_seq=env.term, crew_seq=env.crew, channel="POP")


def rt_env(s, wo_no: str, abbr: str, term: str = "POP-P1-009") -> Env:
    env = Env(s, wo_no, abbr, crew_cd="WC170-A")
    env.term = term_seq(s, term)
    return env


def joint_seqs(s, prefix: str, a: int, b: int) -> list[tuple[int, str]]:
    from mes.modules.wd.models import WdJoint

    nos = [f"{prefix}-CW-{n:03d}" for n in range(a, b + 1)]
    rows = {j.joint_no: j.joint_seq for j in s.scalars(select(WdJoint).where(WdJoint.joint_no.in_(nos)))}
    return [(rows[n], n) for n in nos]


def rt_item(s) -> int:
    from mes.modules.md.models import MdInspItem

    return s.scalars(select(MdInspItem.insp_item_seq).where(MdInspItem.insp_item_cd == "RT")).one()


def make_batch(env: Env, emp: str, when: str, joints, *, result_seq, req_seq=None, serial=None):
    """RT 묶음을 새로 만든다(`QI.NDE.READ` 또는 `QI.NDE.SHOOT`을 가진 사람이 POP에서). 검사번호를 설계서 번호에 맞춘다."""
    from mes.modules.md.models import MdStdDocRev
    from mes.modules.qi import nde_services as nde

    s = env.s
    T(at(when))
    if serial:
        set_serial(s, "QI_INSP", at(when).date(), None, serial, force=True)
    doc = s.scalars(select(MdStdDocRev).where(MdStdDocRev.doc_seq == 2, MdStdDocRev.rev_no == "3")).one()
    data = {"wo_seq": env.wo, "insp_item_seq": rt_item(s), "joints": [{"joint_seq": j} for j, _ in joints], "std_doc_rev_seq": doc.doc_rev_seq,
            "technique": "X선 이중벽 단일상", "gauge_no": XR, "media_kind": "디지털(CR·DR)", "result_seq": result_seq}
    if req_seq:
        data["req_seq"] = req_seq
    out = nde.nde_batch_create(data, actor=actor_of(env, emp), session=s)
    return out["head"]["insp_seq"]


def shoot(env: Env, emp: str, insp_seq: int, joints, t0: str, minutes: float, result_seq, *, per_joint_images=1):
    """이음마다 촬영 기록(필름·영상 번호, 디지털 영상 첨부). 촬영 일시는 t0부터 이음당 `minutes`분."""
    from mes.modules.qi import nde_services as nde

    rows = []
    t = at(t0)
    for js, no in joints:
        suffix = no.rsplit("-", 1)[-1]
        names = [f"{suffix}-{i}" for i in range(1, per_joint_images + 1)]
        rows.append({"joint_seq": js, "media_no": ",".join(names), "media_cnt": per_joint_images, "shot_at": t,
                     "files": [{"name": f"{no}_{n}.png", "data_b64": PNG} for n in names]})
        t += timedelta(minutes=minutes)
    T(t)
    nde.nde_shots(insp_seq, rows, actor=actor_of(env, emp), result_seq=result_seq, session=env.s)


def read_all(env: Env, emp: str, insp_seq: int, joints, when: str, result_seq, fail: dict | None = None):
    """판독(최유진). `fail` = {이음번호: {불량유형, 위치, 크기, 수}}면 그 이음만 불합격."""
    from mes.modules.qi import nde_services as nde

    T(at(when))
    rows = []
    for js, no in joints:
        if fail and no in fail:
            f = fail[no]
            rows.append({"joint_seq": js, "judge": "불합격", "defect_type_cd": f["type"], "ind_location": f["loc"], "ind_size_mm": f["size"],
                         "ind_cnt": f["cnt"]})
        else:
            rows.append({"joint_seq": js, "judge": "합격"})
    nde.nde_reads(insp_seq, rows, actor=actor_of(env, emp), result_seq=result_seq, session=env.s)


def confirm(env: Env, emp: str, insp_seq: int, when: str) -> dict:
    from mes.modules.qi import insp_services as ins

    T(at(when))
    return ins.insp_confirm(insp_seq, actor=actor_of(env, emp), session=env.s)


def run(s):
    superheater_rt(s)
    evaporator_rt(s)
    close_outbox(s)
    unfreeze()


# ================================================================ 과열기 RT (0002)

def self_done(env: Env, emp: str, result_seq: int, when: str):
    """공정완료의 조건(05 QI_POINT 패널): 자주검사 종물 확정·합격과 그 공정의 필수 자체 검사항목 결과. 최유진이 종물 자주검사를 항목 모두 합격으로 확정한다
    (설계서가 번호를 적지 않은 기록이라 순번은 `QI-2026-00087` 다음이다 — 자체 판단)."""
    from mes.modules.qi import insp_services as ins
    from mes.modules.wo.models import WoWorkorder

    s = env.s
    T(at(when))
    wo = s.get(WoWorkorder, env.wo)
    items = ins.default_self_items(wo, s)
    for it in items:
        it["item_judge"] = it["item_judge"] or "합격"
    from mes.modules.qi.common import Actor

    a = Actor(who=None, user_seq=user_seq(s, emp), worker_seq=worker_seq(s, emp), term_seq=env.term, crew_seq=env.crew, channel="POP")  # 검사원은 QI.SELF가 없어 권한 판정 없이
    r = ins.self_check_save({"wo_seq": env.wo, "mode": "자주", "stage": "종물", "result_seq": result_seq, "items": items}, actor=a, session=s)
    ins.insp_confirm(r["insp_seq"], actor=a, session=s)


def superheater_rt(s):
    from mes.modules.wo.receive import wo_receive
    from mes.modules.wo.seed.s490_demo import ROWS, body

    env = rt_env(s, "202611160002", "HPSH")
    joints = joint_seqs(s, "HPSH", 1, 48)
    r = start_result(env, at("2026-12-08 13:10"), [("210044", "검사원")])  # WR202612080003
    rs = r["result_seq"]
    insp = make_batch(env, "210044", "2026-12-08 13:12", joints, result_seq=rs, serial=87)  # QI-2026-00087
    shoot(env, "210044", insp, joints, "2026-12-08 13:15", 1.5, rs)
    read_all(env, "210044", insp, joints, "2026-12-08 14:40", rs)
    out = confirm(env, "210044", insp, "2026-12-08 14:55")
    assert out["insp_no"] == "QI-2026-00087" and out["judge_name"] == "합격", out
    self_done(env, "210044", rs, "2026-12-08 14:58")
    close_result(env, "210044", rs, at("2026-12-08 15:00"), proc_done=True)
    receive(s, wo_receive, "IF-MES-02", "/if/v1/mes/work-orders", body(ROWS[1], s, seq_no=2, status="완료"), "2026-12-08 15:12", key="202611160002")


# ================================================================ 증발기 1차 RT (0004)

REQ_ACT_SORT = 60  # ITP 활동 60 방사선투과검사


def request_rt(s, when: str, emp: str, joints, want: str, *, serial: int, note: str | None = None) -> dict:
    """박서준이 POP(`POP-P1-005`)에서 0004의 RT 검사를 요청한다(`req_create`). 번호 `QR…`의 순번은 설계서에 맞춘다."""
    from mes.modules.qi import itp_services as its
    from mes.modules.qi import request_services as rq
    from mes.modules.qi.models import QiItpAct
    from mes.modules.wo.models import WoWorkorder

    env = Env(s, "202611160003", "HPEV")  # 박서준의 패널은 P50(0003, WC150-A, POP-P1-005): 요청은 고른 P70 활동의 작업지시(0004)에 걸린다(05 7.3절)
    T(at(when))
    set_serial(s, "QI_REQ", at(when).date(), None, serial, force=True)
    plan = s.get(WoWorkorder, env.wo).plan_seq
    act = s.scalars(select(QiItpAct).where(QiItpAct.itp_seq == its.itp_of_plan(plan, s).itp_seq, QiItpAct.sort_no == REQ_ACT_SORT)).one()
    out = rq.req_create({"wo_seq": env.wo, "act_seq": act.act_seq, "target_kind": "이음", "want_at": want, "note": note,
                         "joints": [{"joint_seq": j, "joint_no": no, "repair_rev": 0} for j, no in joints]},
                        actor=actor_of(env, emp), session=s)
    return out


def accept_request(s, req_seq: int, when: str, emp: str = "210044") -> dict:
    from mes.modules.qi import request_services as rq

    env = rt_env(s, "202611160004", "HPEV")
    T(at(when))
    return rq.req_accept(req_seq, actor=actor_of(env, emp), session=s)


def evaporator_rt(s):
    from mes.modules.pp import call_services as calls
    from mes.modules.qi.models import QiReq
    from mes.modules.wd.models import WdJoint  # noqa: F401

    first = joint_seqs(s, "HPEV", 1, 30)
    # 12-08 요청·접수
    rq1 = request_rt(s, "2026-12-08 16:10", "190027", first, "2026-12-11 08:30", serial=2)
    assert rq1["req_no"] == "QR202612080002", rq1
    accept_request(s, rq1["req_seq"], "2026-12-08 16:40")
    # 12-11 촬영(한결비파괴검사(주) 촬영원, 08:30 ~ 12:00) — 0004 배분 → 진행
    env = rt_env(s, "202611160004", "HPEV")
    set_serial(s, "PP_RESULT", at("2026-12-11 08:30").date(), None, 2, force=True)
    shoot_r = start_result(env, at("2026-12-11 08:30"), [("X260001", "작업자")])
    assert shoot_r["result_no"] == "WR202612110002", shoot_r
    insp = make_batch(env, "X260001", "2026-12-11 08:32", first, result_seq=shoot_r["result_seq"], req_seq=rq1["req_seq"], serial=118)
    shoot(env, "X260001", insp, first, "2026-12-11 08:40", 2.6, shoot_r["result_seq"], per_joint_images=2)
    # 09:50 관리자호출(품질, 불량 발견) · 09:54 최유진 접수
    T(at("2026-12-11 09:50"))
    ctx = {"plant_seq": env.plant, "crew_seq": env.crew, "term_seq": env.term, "worker_seq": worker_seq(s, "X260001")}
    call = calls.call_create(ctx, {"call_kind": "품질", "call_reason": "불량 발견", "memo": "HPEV-CW-017 필름에 지시", "wo_seq": env.wo}, session=s)
    T(at("2026-12-11 09:54"))
    calls.call_receive(call["call_seq"], worker_seq(s, "210044"), session=s)
    # 10:30 판독 실적(최유진) → 판독 → 11:05 확정
    reader = rt_env(s, "202611160004", "HPEV")
    set_serial(s, "PP_RESULT", at("2026-12-11 10:30").date(), None, 6, force=True)
    read_r = start_result(reader, at("2026-12-11 10:30"), [("210044", "검사원")])
    assert read_r["result_no"] == "WR202612110006", read_r
    read_all(reader, "210044", insp, first, "2026-12-11 11:00", read_r["result_seq"],
             fail={"HPEV-CW-017": {"type": "DT03", "loc": "루트, 3시 방향", "size": "6.0", "cnt": 1}})
    out = confirm(reader, "210044", insp, "2026-12-11 11:05")
    assert out["insp_no"] == "QI-2026-00118" and out["judge_name"] == "불합격" and len(out["ncr_drafts"]) == 1, out
    close_result(reader, "210044", read_r["result_seq"], at("2026-12-11 11:10"))
    T(at("2026-12-11 11:06"))
    calls.call_done(call["call_seq"], worker_seq(s, "210044"), "판독 불합격 — 부적합 발행", session=s)
    close_result(env, "X260001", shoot_r["result_seq"], at("2026-12-11 12:00"))
    # 12-16 2차 요청, 12-18 접수
    rq2 = request_rt(s, "2026-12-16 17:25", "190027", joint_seqs(s, "HPEV", 31, 60), "2026-12-19 08:30", serial=3)
    assert rq2["req_no"] == "QR202612160003", rq2
    accept_request(s, rq2["req_seq"], "2026-12-18 08:40")
    set_serial(s, "QI_INSP", at("2026-12-18").date(), None, 132)  # 이미 만든 `QI-2026-00131` 다음 번호로 올려 둔다
    s.get(QiReq, rq1["req_seq"])
    return out
