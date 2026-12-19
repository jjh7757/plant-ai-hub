"""05 ITP 포인트 실행 시연 자료 (05 7.20절 "포인트 실행"): 과열기(ITP-202611150001)·증발기(ITP-202611150002)의 활동 10~40.

활동 10 자재 성적서 검토(자체 R·공인검사원 R), 20 마킹 이기 확인(자체 H·공인검사원 SW), 30 WPS·PQR·용접사 자격 검토(자체 R·공인검사원 R·발주처 A),
40 취부 검사(자체 H)의 근거 기록을 진짜 처리로 만든다. 자체 기록은 서류검토 기록(`insp_save` → `insp_confirm`, 포인트 `완료`),
외부 R·A는 근거 글을 단 `point_complete`, 공인검사원 SW는 발주처 서면 면제(`point_exempt`).
설계서와 다른 점(자체 판단): 증발기 활동 20의 공인검사원 SW는 설계서가 "일부 입회 — 0001 이기 입회"로 면제하지만 그 면제는 같은 활동의 다른 요청에서
실제 입회가 있어야 해(`_partial_attended`) 0001의 입회 요청까지 만들어야 한다 — 여기서는 발주처 서면 면제(한도경)로 닫는다. 활동 10~40은 설계서가 검사번호를 적지
않아 번호는 그 해 순번을 임의로 맞췄다(11월분: 01503~, 12월분: 00130).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from mes.demo_util import at, freeze_at, pdf, set_serial, unfreeze, user_seq, wo_seq, worker_seq

ORDER = 745
DEMO = True

# (생산계획 P50 작업지시, 활동10 시각, 활동30 시각, 활동20 시각(이기 확인), 활동40 시각(취부 검사), 번호 시작)
PLANS = [
    ("202611160001", "2026-11-18 10:55", "2026-11-17 13:30", "2026-11-18 13:40", "2026-11-29 16:20", 1501),
    ("202611160003", "2026-11-18 10:56", "2026-11-17 13:35", "2026-11-30 09:20", "2026-12-16 16:40", 1505),
]


def run(s):
    for wo_no, t10, t30, t20, t40, n in PLANS:
        one_plan(s, wo_no, t10, t30, t20, t40, n)
    # 순번을 낮춰 만들었으므로 이미 있는 번호(QI-2026-01568, QI-2026-00131) 뒤로 올려 둔다
    set_serial(s, "QI_INSP", date(2026, 11, 30), None, 1569)
    set_serial(s, "QI_INSP", date(2026, 12, 18), None, 132)
    unfreeze()


def one_plan(s, wo_no, t10, t30, t20, t40, serial):
    from mes.modules.qi import insp_services as ins
    from mes.modules.qi import itp_services as its
    from mes.modules.qi import point_services as ps
    from mes.modules.qi.common import Actor
    from mes.modules.qi.models import QiItpAct, QiWitness
    from mes.modules.sy import attach_services as att
    from mes.modules.wo.models import WoWorkorder

    wo = wo_seq(s, wo_no)
    plan = s.get(WoWorkorder, wo).plan_seq
    itp = its.itp_of_plan(plan, s)
    acts = {a.sort_no: a for a in s.scalars(select(QiItpAct).where(QiItpAct.itp_seq == itp.itp_seq))}
    yu = Actor(who=None, user_seq=user_seq(s, "210044"), worker_seq=worker_seq(s, "210044"))
    park = Actor(who=None, user_seq=user_seq(s, "190027"), worker_seq=worker_seq(s, "190027"))
    qa = Actor(who=None, user_seq=user_seq(s, "090014"), worker_seq=worker_seq(s, "090014"))
    han = s.scalar(select(QiWitness.witness_seq).where(QiWitness.witness_name == "한도경"))

    def record(sort_no, when, actor, mode, remark):
        freeze_at(when)
        if when[:4] == "2026":
            set_serial(s, "QI_INSP", at(when).date(), None, serial + {10: 0, 30: 1, 20: 2, 40: 3}[sort_no], force=True)
        else:
            set_serial(s, "QI_INSP", at(when).date(), None, 130, force=True)
        d = {"wo_seq": wo, "insp_form": "서류검토", "mode": mode, "stage": "초물" if mode == "자주" else "해당없음", "act_seq": acts[sort_no].act_seq,
             "judge": "합격", "insp_date": at(when).date(), "remark": remark}
        r = ins.insp_save(d, actor=actor, session=s)
        ins.insp_confirm(r["insp_seq"], actor=actor, session=s)

    def ext(sort_no, party, when, basis):
        freeze_at(when)
        ps.point_complete(act_seq=acts[sort_no].act_seq, insp_party=party, wo_seq=wo, done_at=at(when), basis=basis, session=s)

    record(30, t30, yu, "검사원", "WPS·PQR·용접사 자격 검토(04-01·04-04 기록)")
    ext(30, "공인검사원", t30, "서류확인 문해성")
    ext(30, "발주처", t30, "프로젝트 ITP 승인서(2026-08-31)")
    record(10, t10, yu, "검사원", "자재 성적서 검토: 식별표 대조 일치(03)")
    ext(10, "공인검사원", t10, "서류확인 문해성")
    record(20, t20, park, "자주", "마킹 이기 확인(03 피스 이기 확인)")
    freeze_at(t20)
    doc = att.attach_put(None, [("SW 면제 서면.pdf", pdf("sw waive"))], "사내", "자사", "05", None, None, session=s)[0]
    run_ = ps.ensure_run(acts[20].act_seq, "공인검사원", wo, session=s)
    ps.point_exempt(run_.run_seq, "발주처 서면 면제(SW)", doc, owner_witness_seq=han, actor=qa, session=s)
    record(40, t40, park, "자주", "취부 검사(04 취부 기록 전수 합격)")
