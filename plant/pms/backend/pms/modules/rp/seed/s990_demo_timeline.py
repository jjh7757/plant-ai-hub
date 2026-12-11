"""시연 타임라인: 시연 프로젝트 `HRS-260302-001`의 사건을 날짜 순서대로 모든 모듈의 처리로 흘려 D(2027-01-18)에 이른다.

BL00 저장(2026-03-16, `pj/s900`) 뒤의 일이다. 각 사건은 `demo.at`으로 시각을 고정하고, 사람이 한 일은 그 사람의 실행 문맥으로, ERP가 한 일은 연동 수신 처리로,
날짜가 지나며 도는 것은 아침 배치(`demo.morning`)로 돌린다. 사건 도우미는 `wk/s910`, `gr/s920`, `mf/s930`, `rp/s940`에 있다.
여러 모듈의 사건이 한 날짜 줄에 섞여 있어(예: 2027-01-12에 NCR 처리중 → Over-run 등록 → 리스크 재평가) 모듈별 seed 파일로 나누지 않고 여기서 한 줄로 흘린다.

사건 목록(시나리오 5절, 설계서 02 7.16·03 4.6·04 4.6·05 7.9·06 4.7):
- 2026-03 ~ 12: 계획완료한 말단의 실적 승인, GR1 통과(03-27), GR2 반려(08-28) → 조건부통과(09-04) → 조건 이행·확인, 리스크 R-001~R-004, 월말 집계,
  비용·공수 월별 수신, 가공품 발주(11-20)·튜브 입고(11-30), 1호기 납품(12-15)
- 2026-12-21 ~ 2027-01-18: 가공품 납품예정일 변경 두 번, 착수지연 자동 이슈, 이슈 I-003, ERP 제작 실적, NCR-2027-0031, Over-run 21일,
  Catch-Up CU-001 → 변경계획 BL01, 아침 배치와 집계
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common import clock

from pms import demo
from pms.demo import d

from pms.modules.gr.seed import s920_demo_gate as G
from pms.modules.mf.seed import s930_demo_mfg as M
from pms.modules.pj.models import WbTask
from pms.modules.pj.seed import s900_demo_project as P
from pms.modules.rp.seed import s940_demo_cost as C
from pms.modules.wk.seed import s910_demo_progress as W

ORDER = 990

PM, PMO = "150012", "080003"
SEOHUN, SEOJUN, HANEUL, JIWOO, YUJIN = "170031", "190027", "200031", "160021", "210044"
HISTORY_END = (2026, 12, 20)  # 계획완료가 이 날 이전인 말단은 계획대로 끝났다고 본다(02 7.16 ②의 가정)
KEEP_OPEN = {"[2호기] 고압 튜브 벤딩·핀 가공"}  # 4.5.1은 12-19에 끝난다(02 7.16 ②)
# 필수 산출물을 시연 이름으로 올리는 작업(04 4.6 산출물 표). 이름이 없으면 `{작업명} 결과 문서`
DELIV_TITLES = {"승인도면 작성·제출": ("HRSG 일반배치도 승인도면", 3, "적합")}


def run(s) -> None:
    p = P.project(s)
    ev: list[tuple[date, str, int, object]] = []
    seq = [0]

    def add(day: date, hhmm: str, fn) -> None:
        seq[0] += 1
        ev.append((day, hhmm, seq[0], fn))

    st = _State()
    _history(s, p, add)
    _gates(p, add, st)
    _imports(p, add)
    _incident(p, add, st)
    _batches(add)
    with demo.quiet_mail():
        for day, hhmm, _n, fn in sorted(ev, key=lambda e: (e[0], e[1], e[2])):
            with demo.at(day, hhmm):
                fn(s)
                demo.flush_mail(s)
    demo.close_outbox(s)


class _State:
    """사건 사이에 넘기는 값(번호 등)."""

    def __init__(self) -> None:
        self.risk: dict[str, int] = {}
        self.overrun_seq: int | None = None
        self.catchup_seq: int | None = None
        self.cond_seq: int | None = None


def _task(s, name: str) -> WbTask:
    p = P.project(s)
    return P.tasks_by_name(s, p.pjt_seq)[name]


def _owner(s, t: WbTask) -> str | None:
    from pms.modules.pj.models import WbTaskAssign
    from pms.modules.sy.models import SyUser

    a = s.scalars(select(WbTaskAssign).where(WbTaskAssign.task_seq == t.task_seq, WbTaskAssign.is_main == True)).first()  # noqa: E712
    return s.get(SyUser, a.user_seq).emp_no if a else None


# ---------------------------------------------------------------- 2026-03 ~ 12: 계획대로 끝난 일


def _history(s, p, add) -> None:
    from plant_common.codes import code

    gate_flag = code("2005", "Key", session=s)
    end = d(*HISTORY_END)
    unit1_end = d(2026, 12, 18)
    for t in W.tasks(s, p.pjt_seq):
        if not t.is_leaf or t.task_flag_cd == gate_flag or t.plan_to is None:
            continue
        name = t.task_name or ""
        unit1 = name.startswith("[1호기]")
        if name in KEEP_OPEN:
            a, b = t.plan_from, d(2026, 12, 19)
        elif unit1:
            a, b = t.plan_from, min(t.plan_to, unit1_end)  # 1호기는 납품했으므로 현장 인도 확인까지 끝났다(2026-12-15 납품)
        elif t.plan_to <= end:
            a, b = t.plan_from, t.plan_to
        elif name in ("[2호기] 중압 모듈 조립 (헤더 취부)", "[2호기] 저압 모듈 조립 (헤더 취부)"):
            a, b = d(2027, 1, 4), d(2027, 1, 17)  # 중압·저압의 가공품은 제때 들어왔다(가정): 01-04 착수, 01-17 완료
        else:
            continue
        key, owner = t.task_seq, _owner(s, t)

        def f(s_, key=key, a=a, b=b, owner=owner, name=name):
            tt = s_.get(WbTask, key)
            if name in DELIV_TITLES:
                _special_deliverable(s_, tt, owner, name)
            if name in ("[2호기] 중압 모듈 조립 (헤더 취부)", "[2호기] 저압 모듈 조립 (헤더 취부)"):
                pass
            W.complete_leaf(s_, tt, a, b, pm_no=PM, owner_no=owner)

        add(b, "17:00", f)
        if name in ("[2호기] 중압 모듈 조립 (헤더 취부)", "[2호기] 저압 모듈 조립 (헤더 취부)"):
            add(a, "09:00", lambda s_, key=key: W.start(s_, s_.get(WbTask, key), SEOHUN))


def _special_deliverable(s, t: WbTask, owner: str, name: str) -> None:
    """04 4.6 산출물 표의 시연 이름·버전·평가: 승인도면은 v3까지 올라가 `적합`."""
    title, versions, ev = DELIV_TITLES[name]
    doc = G.register_deliverable(s, t.pjt_seq, owner, kind="승인도면", title=title, task_seq=t.task_seq, file_name="general-arrangement.pdf",
                                 text="HRSG 일반배치도 승인도면 v1", version_texts=[f"승인도면 v{i}" for i in range(2, versions + 1)])
    G.evaluate_deliverable(s, doc, PM, ev)


# ---------------------------------------------------------------- 게이트·리스크·산출물 (04 4.6)


def _gates(p, add, st: _State) -> None:
    pj = p.pjt_seq

    def gate_cycle(code, req_day, req_hhmm, decide_day, decision, opinion, report_name, report_text, conds=None):
        def req(s):
            g = G.gate(s, pj, code)
            G.upload_report(s, g, PM, report_name, report_text)
            G.all_pass(s, g, PM)
            G.request(s, g, PM, "심사를 요청합니다. 점검 결과를 모두 입력했습니다.")

        def dec(s):
            g = G.gate(s, pj, code)
            cond = None
            if conds:
                cond = [{"cond_text": c, "owner_user_seq": demo.uid(s, JIWOO), "due_date": due} for c, due in conds]
            G.decide(s, g, PMO, decision, opinion, cond)

        add(req_day, req_hhmm, req)
        add(decide_day, "10:00", dec)

    gate_cycle("GR1", d(2026, 3, 25), "16:00", d(2026, 3, 27), "통과", "착수 요건을 충족했습니다.", "gr1-kickoff-review.pdf", "GR1 착수 검토 심사 보고서 v1")

    def gr2_v1(s):
        g = G.gate(s, pj, "GR2")
        G.upload_report(s, g, PM, "gr2-design-review.pdf", "GR2 설계 검토 심사 보고서 v1")
        G.all_pass(s, g, PM)
        G.request(s, g, PM, "설계 검토를 요청합니다.")

    add(d(2026, 8, 26), "16:00", gr2_v1)
    add(d(2026, 8, 28), "10:00", lambda s: G.decide(s, G.gate(s, pj, "GR2"), PMO, "반려",
                                                  "발주처 도면 승인 회신 2건 미반영, 4호기 덕트 지지대 제작도면 미발행"))
    for day in (d(2026, 8, 29), d(2026, 9, 4)):  # I-001 게이트 지연 이슈: 지연 다음 날 생기고 판정 날 아침 지연 7일
        add(day, "06:00", lambda s, day=day: demo.morning(s, day, snapshot=False, only=("gr.daily",)))

    def gr2_v2(s):
        g = G.gate(s, pj, "GR2")
        G.upload_report(s, g, PM, "gr2-design-review.pdf", "GR2 설계 검토 심사 보고서 v2(보완)")
        G.request(s, g, PM, "지적 사항을 보완했습니다. 재심사를 요청합니다.")

    add(d(2026, 9, 2), "16:00", gr2_v2)

    def gr2_decide(s):
        g = G.gate(s, pj, "GR2")
        G.decide(s, g, PMO, "조건부통과", "4호기 덕트 지지대 도면 보완을 조건으로 통과합니다.",
                 [{"cond_text": "4호기 덕트 지지대 도면 보완", "owner_user_seq": demo.uid(s, JIWOO), "due_date": d(2026, 10, 30)}])

    add(d(2026, 9, 4), "10:00", gr2_decide)

    def fab_drawing_v1(s):
        t = _task(s, "제작도면 발행")
        st.risk["fab_doc"] = G.register_deliverable(s, pj, JIWOO, kind="제작도면", title="4호기 덕트 지지대 제작도면", task_seq=t.task_seq,
                                                    file_name="duct-support-unit4.pdf", text="4호기 덕트 지지대 제작도면 v1")

    add(d(2026, 9, 3), "14:00", fab_drawing_v1)

    def cond_done(s):
        from pms.modules.gr.models import GrCondition
        from pms.modules.gr import deliv

        cond = s.scalars(select(GrCondition).where(GrCondition.gate_seq == G.gate(s, pj, "GR2").gate_seq)).one()
        st.cond_seq = cond.cond_seq
        with demo.as_user(s, JIWOO) as u:  # 조건 보완 = 제작도면 새 버전을 올리고 이행 보고
            from pms.modules.gr.models import DvFile

            doc_seq = st.risk["fab_doc"]
            f = s.scalars(select(DvFile).where(DvFile.owner_key == str(doc_seq))).first()
            deliv.add_file(s, user_seq=u, doc_seq=doc_seq, file_name="duct-support-unit4.pdf", data="4호기 덕트 지지대 제작도면 v2(GR2 조건 보완)".encode("utf-8"),
                           file_seq=f.file_seq, ver_memo="GR2 조건 보완")
        G.cond_report(s, cond.cond_seq, JIWOO, "4호기 덕트 지지대 제작도면 v2 발행")
        G.evaluate_deliverable(s, st.risk["fab_doc"], PM, "적합")

    add(d(2026, 10, 28), "11:00", cond_done)
    add(d(2026, 10, 29), "10:00", lambda s: G.cond_confirm(s, st.cond_seq, PMO))

    # 라이선서 설계 기준서(통제기술)
    add(d(2026, 4, 6), "11:00", lambda s: G.register_deliverable(s, pj, JIWOO, kind="라이선서 설계 기준서", title="라이선서 HRSG 설계 기준", task_seq=None,
                                                                  file_name="licensor-design-basis.pdf", text="라이선서 HRSG 설계 기준 v1", grade="통제기술",
                                                                  origin="라이선서 제공"))

    # 리스크 R-001 ~ R-004 (식별 2026-11-20 ~, R-004는 곧 해결)
    def risks(s):
        stage = P.stage_tasks(s, pj)
        procure, make, insp = stage["조달"], stage["제작"], stage["검사·시험"]
        st.risk["R1"] = G.create_risk(s, pj, PM, class_cd="일정", title="고압 헤더 가공을 협력사 한 곳(대성정밀)에 맡김 — 소재 수급 차질 시 납기 지연",
                                      task_seq=procure.task_seq, prob="중", impact="상", response_cd="완화", owner_user_seq=demo.uid(s, HANEUL),
                                      due_date=d(2026, 12, 31), response_plan="소재 선발주와 분할 납품을 협의한다")["risk_seq"]
        st.risk["R2"] = G.create_risk(s, pj, PM, class_cd="기술", title="2~4호기 고압 모듈 용접 결함 재발 — 재작업으로 제작 일정 압박",
                                      task_seq=make.task_seq, prob="중", impact="중", response_cd="완화", owner_user_seq=demo.uid(s, SEOJUN),
                                      due_date=d(2027, 2, 26), response_plan="용접사 자격 확인과 선행 시험편 검사")["risk_seq"]
        st.risk["R3"] = G.create_risk(s, pj, PM, class_cd="품질", title="발주처 입회 검사 일정 충돌로 수압시험 지연", task_seq=insp.task_seq,
                                      prob="중", impact="중", response_cd="회피", owner_user_seq=demo.uid(s, YUJIN), due_date=d(2027, 3, 15),
                                      response_plan="입회 일정을 두 달 전에 확정한다")["risk_seq"]
        st.risk["R4"] = G.create_risk(s, pj, PM, class_cd="원가", title="수입 튜브 환율 상승", task_seq=procure.task_seq, prob="하", impact="중",
                                      response_cd="수용", owner_user_seq=demo.uid(s, PM), due_date=d(2026, 6, 30))["risk_seq"]

    add(d(2026, 11, 20), "15:00", risks)
    add(d(2026, 11, 27), "10:00", lambda s: G.resolve_risk(s, st.risk["R4"], PM, "튜브 발주를 고정 환율로 마쳐 위험이 해소되었다."))


# ---------------------------------------------------------------- ERP가 밤마다 보내는 것 (자재·납품·비용·공수)


def _imports(p, add) -> None:
    # 가공품 발주(11-20 밤): 최초 납품예정일 2026-12-28. 튜브(11-20 발주, 11-30 납품예정)는 11-30 밤 입고로 온다
    add(d(2026, 11, 20), "23:10", lambda s: M.receive_materials(s, M.materials(d(2026, 12, 28)), "PU20261120-1"))

    def link_mat(s):
        """이하늘이 05-08에서 가공품 두 줄(A01·B01)에 조달 작업(3.6)과 소요 작업(4.5.2)을 잇는다."""
        from pms.modules.mf import mat
        from pms.modules.mf.models import MfMat

        with demo.as_user(s, HANEUL) as u:
            for m in s.scalars(select(MfMat).where(MfMat.item_name.like(f"{M.HEADER_NAME}%")).order_by(MfMat.erp_bom_serl)):
                mat.link_mat(s, mat_seq=m.mat_seq, proc_task_key=_task(s, "[2호기] 가공품 입고").task_key,
                             use_task_key=_task(s, "[2호기] 고압 모듈 조립 (헤더 취부)").task_key, user_seq=u)

    add(d(2026, 11, 21), "10:00", link_mat)
    add(d(2026, 11, 30), "23:10", lambda s: M.receive_materials(s, M.materials(d(2026, 12, 28), tube_received=True), "PU20261130-2"))
    add(d(2026, 12, 15), "17:30", lambda s: M.receive_delivery(s, M.unit1_shipment()))
    add(d(2026, 12, 21), "23:10", lambda s: M.receive_materials(s, M.materials(d(2027, 1, 8), tube_received=True), "PU20261221-3"))
    add(d(2027, 1, 7), "23:10", lambda s: M.receive_materials(s, M.materials(d(2027, 1, 22), tube_received=True), "PU20270107-4"))
    # 월별 비용(ERP IF-PMS-07, 그 달의 값. 시각은 ERP 시연 seed가 보낸 때): 2026-03 ~ 10은 말일 밤, 2026-11은 12-04(원가 재시작월 이전의 누계를 11월에 실은 본문),
    # 2026-12 확정은 원가마감(2027-01-08 10:00), 2027-01은 잠정(01-12 밤 검사비 추가 품의, 01-17 밤 당월 출고분)
    month_end = {"202603": d(2026, 3, 31), "202604": d(2026, 4, 30), "202605": d(2026, 5, 31), "202606": d(2026, 6, 30), "202607": d(2026, 7, 31),
                 "202608": d(2026, 8, 31), "202609": d(2026, 9, 30), "202610": d(2026, 10, 31)}
    for ym, day in month_end.items():
        add(day, "23:30", lambda s, ym=ym: C.receive_cost(s, C.month_body(ym)))
    add(d(2026, 12, 4), "18:05", lambda s: C.receive_cost(s, C.month_body("202611")))
    add(d(2027, 1, 8), "10:00", lambda s: C.receive_cost(s, C.month_body("202612")))
    add(d(2027, 1, 12), "23:30", lambda s: C.receive_cost(s, C.month_body("202701", confirmed=False, values={C.INSP: (6_000_000, 0)})))   # RT 재검사 용역 6,000,000 추가 품의
    add(d(2027, 1, 17), "23:30", lambda s: C.receive_cost(s, C.month_body("202701", confirmed=False, send=12)))                                     # + 당월 출고분 31,000,000
    # 실적공수: 2026-07 ~ 11 확정(월말 밤), 2026-12 확정(2027-01-05), 2027-01 잠정(01-17)
    for m, day in ((7, d(2026, 7, 31)), (8, d(2026, 8, 31)), (9, d(2026, 9, 30)), (10, d(2026, 10, 31)), (11, d(2026, 11, 30))):
        add(day, "23:20", lambda s, m=m: C.receive_labor(s, C.labor_month_rows(2026, m), 1))

    def dec_labor(s):
        keys = {t.task_name: t.task_key for t in W.tasks(s, p.pjt_seq)}
        day1, day2 = d(2026, 12, 15), d(2026, 12, 28)
        rows = [C.labor_row(day1, "160022", 600, dept="D630", unit=M.UNIT1), C.labor_row(day2, "180041", 400, dept="D630", unit=M.UNIT2,
                                                                                       task_key=keys["[2호기] 고압 모듈 용접"]),
                C.labor_row(day2, "170031", 640, dept="D640")]
        C.receive_labor(s, rows, 1)

    add(d(2027, 1, 5), "23:20", dec_labor)

    def jan_labor(s):
        keys = {t.task_name: t.task_key for t in W.tasks(s, p.pjt_seq)}
        day = d(2027, 1, 17)
        rows = [C.labor_row(day, "190027", 88, dept="D630", unit=M.UNIT2, task_key=keys["[2호기] 고압 모듈 용접"], confirmed=False),
                C.labor_row(day, "160022", 50, dept="D630", confirmed=False), C.labor_row(day, "180041", 50, dept="D630", confirmed=False),
                C.labor_row(day, "X250031", 48, dept="D630", confirmed=False)]
        C.receive_labor(s, rows, 1)

    add(d(2027, 1, 17), "23:20", jan_labor)


# ---------------------------------------------------------------- 2026-12-21 ~ 2027-01-18: 지연 시연 사례


def _incident(p, add, st: _State) -> None:
    pj = p.pjt_seq
    A = "[2호기] 고압 모듈 용접"
    B = "[2호기] 고압 모듈 조립 (헤더 취부)"
    RT = "[2호기] 고압 모듈 비파괴검사(RT)"

    # 2026-12-28 02:10 IF-PMS-01로 비파괴검사 용역 검사원 정민규(`X260012`)의 계정이 생긴 뒤(s800) PM이 P1 팀 구성에 협력업체로 넣는다
    def partner(s):
        with demo.as_user(s, PM):
            P.add_member(s, P.project(s), "X260012", ["협력업체"], PM)

    add(d(2026, 12, 28), "10:00", partner)
    add(d(2026, 12, 21), "08:30", lambda s: W.start(s, _task(s, A), SEOJUN))                      # 박서준 `작업시작`
    add(d(2027, 1, 7), "11:00", lambda s: G.register_issue(
        s, pj, HANEUL, type_cd="일정 지연", severity_cd="중요", title="고압 헤더 가공품 납품 지연", task_seq=_task(s, B).task_seq,
        content="대성정밀(주)이 소재 입고 지연으로 가공품 납품예정일을 2027-01-08에서 2027-01-22로 다시 미뤘다.", action_user_seq=demo.uid(s, HANEUL),
        want_date=d(2027, 1, 22)))

    def erp40(s):
        t = _task(s, A)
        W.erp_actuals(s, M.PJT_NO, [{"task_key": t.task_key, "notice_no": 1, "act_from": d(2026, 12, 21).isoformat(), "act_to": None, "rate_raw": "0.4",
                                     "wo_done": 2, "wo_total": 5, "wo_rework": 0, "last_result_at": f"{d(2027, 1, 8).isoformat()}T07:20:00"}])

    add(d(2027, 1, 8), "07:30", erp40)
    add(d(2027, 1, 8), "10:30", lambda s: W.approve_request(s, _task(s, A).task_seq, PM, "작업지시 5건 중 2건 완료 확인"))

    def rt_report(s):
        t = _task(s, RT)
        G.register_deliverable(s, pj, YUJIN, kind="NDE 보고서", title="2호기 고압 모듈 RT 보고서 (불합격 포함)", task_seq=t.task_seq, file_name="rt-0107.pdf",
                               text="2호기 고압 모듈 원주 용접부 RT 불합격")

    add(d(2027, 1, 11), "15:00", rt_report)
    add(d(2027, 1, 11), "16:00", lambda s: M.receive_quality(s, M.ncr_rows(_task(s, A).task_key, status="발행", disp=None, notice=1)))
    add(d(2027, 1, 12), "09:20", lambda s: G.reassess_risk(s, st.risk["R2"], SEOJUN, prob="상"))                         # RT 불합격 다음 날 재평가
    add(d(2027, 1, 12), "14:05", lambda s: M.receive_quality(s, M.ncr_rows(_task(s, A).task_key, status="처리중", disp="보수", notice=2,
                                                                          rework_wo_no="202701120001")))

    def overrun(s):
        from pms.modules.mf.models import MfMat, MfNcr

        ncr = s.scalars(select(MfNcr).where(MfNcr.ncr_no == M.NCR_NO)).one()
        mats = list(s.scalars(select(MfMat).where(MfMat.item_name.like(f"{M.HEADER_NAME}%")).order_by(MfMat.erp_bom_serl)))  # 가공품 A01·B01 두 줄
        o = W.register_overrun(s, _task(s, A).task_seq, SEOJUN, days=21, cause="자재 입고 지연",
                               cause_text="고압 헤더 가공품이 01-22에야 들어와 헤더 취부가 18일 늦음. RT 불합격 보수 3일",
                               refs=[{"ref_type": "NCR", "ref_seq": ncr.ncr_seq}] + [{"ref_type": "조달", "ref_seq": m.mat_seq} for m in mats])
        st.overrun_seq = o.overrun_seq

    add(d(2027, 1, 12), "16:20", overrun)

    def catchup_new(s):
        from pms.modules.wk import catchup

        a, rt = _task(s, A), _task(s, RT)
        with demo.as_user(s, PM) as pm:
            c = catchup.create(
                s, pjt_seq=pj, user_seq=pm, title="2호기 고압 모듈 가공품 지연·RT 보수 만회",
                head={"method_cd": "인력·교대 추가", "method_text": "용접 2교대, 가공품 2회 분할 납품, RT 재검사 우선 배정", "deliv_impact_yn": True,
                      "deliv_units": "2호기"},
                tasks=[{"task_seq": a.task_seq, "new_from": d(2026, 12, 21), "new_to": d(2027, 2, 25), "overrun_seq": st.overrun_seq},  # 03-09 화면이 Over-run을 이어 준다
                       {"task_seq": rt.task_seq, "new_from": d(2027, 2, 28), "new_to": d(2027, 3, 1)}],
                actions=[{"action_text": "용접 2교대 편성(7일 단축)", "owner_seq": demo.uid(s, SEOHUN), "due_date": d(2027, 1, 18), "cut_days": 7},
                         {"action_text": "가공품 2회 분할 납품 요청(4일)", "owner_seq": demo.uid(s, HANEUL), "due_date": d(2027, 1, 20), "cut_days": 4},
                         {"action_text": "RT 재검사 우선 배정(3일)", "owner_seq": demo.uid(s, YUJIN), "due_date": d(2027, 1, 25), "cut_days": 3}])
            st.catchup_seq = c.catchup_seq
            catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=pm)

    add(d(2027, 1, 13), "10:00", lambda s: W.confirm_overrun(s, st.overrun_seq, PM, "확인했습니다. 만회 계획을 세우겠습니다."))
    add(d(2027, 1, 13), "11:00", catchup_new)

    def catchup_approve(s):
        from pms.modules.wk import catchup

        with demo.as_user(s, PMO) as u:
            catchup.approve(s, catchup_seq=st.catchup_seq, user_seq=u, text="승인합니다. 2교대 편성과 분할 납품을 확인하십시오.")

    add(d(2027, 1, 14), "09:30", catchup_approve)

    def bl01(s):
        """승인된 Catch-Up Plan의 계획 변경안을 열어 02-06에서 저장하고 변경계획 BL01을 저장한다(02 7.16 ③)."""
        from pms.modules.pj import baseline, edit, lock
        from pms.modules.wk import catchup

        with demo.as_user(s, PM) as pm:
            res = catchup.open_draft(s, catchup_seq=st.catchup_seq, user_seq=pm)
            rows = P.wbs_rows(s, pj)
            idx = {r["task_key"]: r for r in rows}
            for dr in res["draft_rows"]:
                idx[dr["task_key"]].update(plan_from=dr["plan_from"], plan_to=dr["plan_to"])
            sid = lock.lock_status(s, pjt_seq=pj)["session_id"]
            edit.save_tasks(s, pjt_seq=pj, rows=rows, deps=None, user_seq=pm, session_id=sid)
            lock.release_lock(s, pjt_seq=pj, user_seq=pm)
        with demo.at(d(2027, 1, 14), "17:40"), demo.as_user(s, PM) as pm:
            out = baseline.save_baseline(s, pjt_seq=pj, kind="변경", reason_cd=None, reason_text=None, user_seq=pm)
            if out["bl_no"] != "BL01":
                raise RuntimeError(f"변경계획 번호가 BL01이 아닙니다: {out['bl_no']}")

    add(d(2027, 1, 14), "17:00", bl01)

    def erp60(s):
        t = _task(s, A)
        W.erp_actuals(s, M.PJT_NO, [{"task_key": t.task_key, "notice_no": 2, "act_from": d(2026, 12, 21).isoformat(), "act_to": None, "rate_raw": "0.6",
                                     "wo_done": 3, "wo_total": 5, "wo_rework": 1, "last_result_at": f"{d(2027, 1, 16).isoformat()}T09:10:00"}])

    add(d(2027, 1, 16), "09:30", erp60)

    def gr3_refresh(s):
        from pms.modules.gr import gate_check

        with demo.as_user(s, PM) as pm:
            gate_check.refresh(s, G.gate(s, pj, "GR3"), pm)

    add(d(2027, 1, 18), "07:00", gr3_refresh)


# ---------------------------------------------------------------- 아침 배치


def _batches(add) -> None:
    from datetime import timedelta

    # 월말 집계(S-Curve·지난달 대비): 집계만 돌린다. 2026-12-31과 2027-01-01도.
    for day in (d(2026, 3, 31), d(2026, 4, 30), d(2026, 5, 31), d(2026, 6, 30), d(2026, 7, 31), d(2026, 8, 31), d(2026, 9, 30), d(2026, 10, 31), d(2026, 11, 30),
                d(2026, 12, 31), d(2027, 1, 1)):
        add(day, "06:00", lambda s, day=day: demo.morning(s, day, only=("rp_daily_snapshot",)))
    full = [d(2026, 12, 22), d(2027, 1, 5), d(2027, 1, 8), d(2027, 1, 12), d(2027, 1, 13), d(2027, 1, 14), d(2027, 1, 15), d(2027, 1, 16), d(2027, 1, 17),
            d(2027, 1, 18)]
    for day in full:
        add(day, "06:00", lambda s, day=day: demo.morning(s, day))
    for day in (d(2026, 12, 22), d(2027, 1, 5), d(2027, 1, 8), d(2027, 1, 13), d(2027, 1, 15), d(2027, 1, 18)):
        add(day, "09:00", lambda s, day=day: demo.nt_daily(s, day))
    _ = timedelta
