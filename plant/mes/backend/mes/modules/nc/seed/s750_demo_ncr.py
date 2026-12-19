"""05 부적합 시연 거래 자료 `NCR-2026-0031` (05 7.20절, 개요 10.3절, 02·04 시연 견본). `uv run mes reset`에만 들어간다.

`qi/seed/s740_demo_insp.py`가 1차 RT 묶음 `QI-2026-00118`을 확정하면 부적합 자동 초안이 생겨 있다(검사 기록의 `ncr_seq`). 여기서 진짜 처리로 이어 간다.

  2026-12-11 11:19 최유진 내용 수정·발행(제안 처리유형 보수) → IF-MES-07 순번 1
  2026-12-12 10:40 강태민 처리유형 결정(보수 R1, 원인 작업자 숙련) → 동의대기(쌓지 않음) · 10:45 문해성에게 메일 회부
             14:08 동의 기록(14:05 문해성 방문 동의, 조건부동의, 서명본) → 처리중/재작업지시대기, IF-MES-07 순번 2, `NC-DECIDED`
             15:02 ERP 재작업지시 `202612120001`을 IF-MES-08로 수신 → `ncr_rework_linked` → 04 `joint_start_repair` R1(대기) → 보수대기
             15:31 송지호 배정 시도(GTAW 자격 만료로 차단, `WO-ASSIGN-BLOCKED`), 박서준 배정 · 15:35 오세훈 배분(WC150-A, 12-21 ~ 12-22, 주간, 순서 30)
D(2026-12-18) 상태: 처리중 / 보수대기. 보수 용접·재검사는 D 뒤의 일이라 넣지 않는다.

설계서와 다른 점: 04 7.18절 견본은 D에 `wo_weld_done(202612120001)` = 0/1, 이음 `HPEV-CW-017` 불합격(보수 대기 R1)이고 05 7.20절도 같다(두 절이 맞는다).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common.codes import code

from mes.demo_util import at, close_mail, close_outbox, freeze_at, pdf, principal, receive, set_serial, unfreeze, user_seq, wo_seq, worker_seq
from mes.modules.wd.seed.s690_demo import T

ORDER = 750
DEMO = True


def actor_of(s, emp: str):
    from mes.modules.qi.common import Actor

    w = worker_seq(s, emp)
    return Actor(who=w, user_seq=user_seq(s, emp), worker_seq=w, channel="관리화면")


def run(s):
    from mes.modules.nc import ncr_services as ns
    from mes.modules.nc.models import NcNcr
    from mes.modules.qi.models import QiInsp, QiWitness
    from mes.modules.sy import attach_services as att

    insp = s.scalars(select(QiInsp).where(QiInsp.insp_no == "QI-2026-00118")).one()
    ncr_seq = insp.ncr_seq
    assert ncr_seq, "QI-2026-00118의 부적합 자동 초안이 없습니다"
    yu, tae = actor_of(s, "210044"), actor_of(s, "090014")
    # 11:19 최유진: 내용(제안 처리유형 보수)을 고쳐 발행. 번호는 설계서의 NCR-2026-0031
    T(at("2026-12-11 11:19"))
    ns.ncr_update(ncr_seq, {"proposed_disp": "보수", "content": "RT 결과 루트부 3시 방향 융합불량 6mm(QI-2026-00118 영상 017-1)"}, yu, session=s)
    set_serial(s, "NC_NCR", date(2026, 12, 11), None, 31)
    out = ns.ncr_issue(ncr_seq, yu, session=s)
    assert out["ncr_no"] == "NCR-2026-0031", out
    close_outbox(s)  # 11:20 IF-MES-07 순번 1 성공(다음 송신이 쌓이기 전에 나간 것으로)
    # 12-12 10:40 강태민 결정, 10:45 회부
    T(at("2026-12-12 10:40"))
    ns.ncr_decide(ncr_seq, {"disp_kind": "보수", "defect_cause_cd": "DC01", "disp_basis": "결함 제거 후 보수 용접, 보수부 RT 100%"}, tae, session=s)
    moon = s.scalar(select(QiWitness.witness_seq).where(QiWitness.witness_name == "문해성"))
    T(at("2026-12-12 10:45"))
    ns.ncr_refer(ncr_seq, {"witness_seq": moon, "ask_method": "메일", "note": "대상·결함·보수 절차 첨부", "asked_at": "2026-12-12 10:45"}, tae, session=s)
    # 14:08 대리 기록(14:05 방문 동의)
    T(at("2026-12-12 14:08"))
    sign = att.attach_put(None, [("NCR-2026-0031 동의 서명본.pdf", pdf("NCR-2026-0031 consent"))], "사내", "자사", "05", "nc_consent", None, session=s)[0]
    ns.ncr_consent(ncr_seq, {"answer": "조건부동의", "conditions": "보수 뒤 RT 영상 공인검사원 R", "answered_at": "2026-12-12 14:05",
                             "attach_group_seq": sign}, tae, session=s)
    close_outbox(s)  # 14:10 IF-MES-07 순번 2 성공
    # 15:02 재작업지시 수신(IF-MES-08) → 원부적합에 연결, 04 보수 R1 열림
    rework_order(s)
    # 15:31 배정(송지호는 GTAW 만료로 차단), 15:35 배분
    assign_and_dispatch(s)
    n = s.get(NcNcr, ncr_seq)
    close_outbox(s)
    close_mail(s)
    unfreeze()
    return n


def rework_order(s):
    from mes.modules.wo.receive import wo_receive_rework
    from mes.modules.wo.seed.s490_demo import ROWS, body

    b = body(ROWS[2], s)  # 0003의 본문을 바탕으로(같은 생산계획·품목·도면)
    b.update(wo_no="202612120001", seq_no=1, step_no=10, work_kind=code("6011", "재작업", session=s), status="작성", wo_date="2026-12-12",
             work_date="2026-12-21", due_date="2026-12-21", is_last_proc=False, orig_wo_no="202611160003", ncr_no="NCR-2026-0031")
    receive(s, wo_receive_rework, "IF-MES-08", "/if/v1/mes/rework-orders", b, "2026-12-12 15:02", key="202612120001")


def assign_and_dispatch(s):
    from mes.modules.md.models import MdWorkcenter
    from mes.modules.wo import dispatch_services as ds

    oh = principal(s, "170031")
    T(at("2026-12-12 15:31"))
    wo = wo_seq(s, "202612120001")
    r = ds.wo_assign_add(wo, worker_seq(s, "X250031"), "용접사", oh, session=s)  # 송지호: GTAW 만료(2026-12-08) → 차단
    assert not r["ok"], r
    T(at("2026-12-12 15:33"))
    r = ds.wo_assign_add(wo, worker_seq(s, "190027"), "용접사", oh, is_lead=True, session=s)
    assert r["ok"], r
    freeze_at("2026-12-12 15:35")
    from mes.demo_util import crew_seq

    wc = s.scalar(select(MdWorkcenter.wc_seq).where(MdWorkcenter.wc_cd == "WC150"))
    ds.wo_dispatch([wo], {"disp_wc_seq": wc, "crew_seq": crew_seq(s, "WC150-A"), "plan_start": date(2026, 12, 21), "plan_end": date(2026, 12, 22),
                          "plan_shift": "주간", "dispatch_note": None}, None, oh, session=s)
    # 12-15 16:10 3호기 202612070001 야간 배분(작업 순서 40) — 1단계가 이 시각까지 미뤄 둔 것
    from mes.modules.wo.seed.s490_demo import dispatch

    dispatch(s, "202612070001", "WC150", "WC150-A", date(2026, 12, 18), date(2026, 12, 29), "야간", "2026-12-15 16:10")
