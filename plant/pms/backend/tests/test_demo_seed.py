"""시연 seed(`pms/demo.py`, `pj/seed/s900`, `wk/seed/s910`, `gr/seed/s920`, `mf/seed/s930`, `rp/seed/s940`, `rp/seed/s990`)가 끝난 모습.

시연 seed의 날짜는 시나리오 그대로 고정이다(D = 2026-12-18). 시각을 D로 고정하고 설계서 견본 숫자를 조회로 확인한다:
02 7.16(변경비교 7행, 호기별 출하 여유), 03 4.6(Over-run·Catch-Up·지연), 04 4.6(게이트·이슈·리스크), 05 7.9(NCR·조달 경고·납기 판정 흐름),
06 4.7(비용·공수·경보), 01 4.10(알림·연동 기록). 설계서 견본이 계산 규칙과 어긋나 다르게 나온 곳은 각 설계서 12절 표에 있다.
"""

from datetime import date, datetime

import pytest
from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.db import Database

from pms import demo
from pms.modules.gr.models import GrCondition, GrGate, GrReview, IsIssue, RkRisk
from pms.modules.mf import services as mf
from pms.modules.mf.models import MfMat, MfNcr
from pms.modules.pj import services as pj
from pms.modules.pj import snapshot
from pms.modules.pj.models import PjPlScope, PjProject, PjTeam, WbBaseline, WbTask
from pms.modules.rp.models import CtCostMonth, RpEarlyWarning, RpPjtDaily, RsLabor
from pms.modules.sy.models import IfLog, NtItem, NtRule, SyUser
from pms.modules.sy.seed.s800_demo_org import DEMO_PASSWORD
from pms.modules.wk import services as wk
from pms.modules.wk.models import WkActualReq, WkCatchup, WkOverrun

D = date(2026, 12, 18)
NO = "HRS-260202-001"


@pytest.fixture()
def w(db):
    with clock.freeze(datetime(2026, 12, 18, 9, 0)), db() as s:
        p = s.scalars(select(PjProject).where(PjProject.erp_pjt_no == NO)).one()
        ids = {"pjt": p.pjt_seq}
        ids["by_no"] = {t.wbs_no: t.task_seq for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq)) if t.wbs_no}
        ids["emp"] = {u.emp_no: u.user_seq for u in s.scalars(select(SyUser))}
    return ids


def test_demo_dates_are_fixed_scenario_dates():
    """# 시나리오 1절·대조 문서 2절: 시연 seed의 날짜는 옮기지 않는 고정 날짜다. D = 2026-12-18(금). 옛 `PMS_DEMO_SHIFT_DAYS`는 없다."""
    assert demo.demo_today() == D and demo.d(2026, 12, 18) == D and D.weekday() == 4 and demo.d(2026, 2, 2) == date(2026, 2, 2)
    assert not hasattr(demo, "shift_days") and not hasattr(demo, "ENV_KEY")


def test_demo_today_setting_moves_the_server_today(monkeypatch):
    """# 대조 문서 2절·3절: `PMS_DEMO_TODAY=2026-12-18`이면 `build_system`이 `clock.set_today`로 서버의 오늘을 D로 옮긴다(시각은 실제대로 흐른다). 비면 옮기지 않는다."""
    from pms.config import load_settings
    from pms.system import build_system

    try:
        monkeypatch.setenv("PMS_DEMO_TODAY", "2026-12-18")
        st = load_settings()
        assert st.demo_today == "2026-12-18"
        build_system(st, Database("sqlite://"))
        assert clock.today() == D and clock.offset().total_seconds() != 0
        monkeypatch.setenv("PMS_DEMO_TODAY", "")
        st = load_settings()
        assert st.demo_today == ""
    finally:
        clock.set_today(None)
    assert clock.offset().total_seconds() == 0


# ---------------------------------------------------------------- 프로젝트·호기·팀·WBS·기준선 (02)


def test_demo_task_keys_follow_the_shared_rule(db, w):
    """# `plant/docs/시연-자료-대조.md` 3.3절: 시연 프로젝트의 작업 키는 `uuid5(NAMESPACE_URL, "plant-demo/{프로젝트번호}/{WBS번호}")`다(reset마다 같은 값.
    ERP·MES 시연 seed가 같은 식으로 같은 작업을 가리킨다). 초기계획·변경계획의 스냅샷과 05 모듈·부적합, 06 실적공수가 가진 사본도 같은 값이다."""
    import uuid

    from pms.modules.mf.models import MfModule
    from pms.modules.pj.models import WbBaselineTask

    assert demo.demo_task_key(NO, "4.5.3") == str(uuid.uuid5(uuid.NAMESPACE_URL, "plant-demo/HRS-260202-001/4.5.3"))
    with db() as s:
        tasks = [t for t in s.scalars(select(WbTask).where(WbTask.pjt_seq == w["pjt"])) if t.wbs_no != "0"]
        assert len(tasks) == 113 and all(t.task_key == demo.demo_task_key(NO, t.wbs_no) for t in tasks)
        names = {t.task_name: t.wbs_no for t in tasks}
        assert (names["[2호기] 고압 모듈 용접"], names["[2호기] 고압 모듈 조립 (헤더 취부)"], names["[3호기] 고압 모듈 용접"]) == ("4.5.3", "4.5.2", "4.9.3")
        keys = {t.task_key for t in tasks}
        snap = s.execute(select(WbBaselineTask.task_key, WbBaselineTask.wbs_no).join(WbBaseline, WbBaseline.bl_seq == WbBaselineTask.bl_seq)
                         .where(WbBaseline.pjt_seq == w["pjt"])).all()
        assert snap and all(k == demo.demo_task_key(NO, no) for k, no in snap if no and no != "0")
        assert {m.task_key for m in s.scalars(select(MfModule).where(MfModule.pjt_seq == w["pjt"]))} <= keys
        assert s.scalars(select(MfNcr.task_key).where(MfNcr.ncr_no == "NCR-2026-0031")).one() == demo.demo_task_key(NO, "4.5.3")
        assert {k for k in s.scalars(select(RsLabor.task_key).where(RsLabor.pjt_seq == w["pjt"]).distinct()) if not k.startswith("00000000")} <= keys


def test_project_units_team_and_roles(db, w):
    """# 02 7.16 ① / 시나리오 4.1·2절: 프로젝트(대외비·자사·PM 김도윤·PMO 정민아), 호기 4기와 납품예정일, 팀 구성과 역할."""
    with db() as s:
        p = s.get(PjProject, w["pjt"])
        assert (p.pjt_name, code_name(p.sec_grade_cd), code_name(p.data_origin_cd), p.cust_name) == ("청솔복합 2단계 HRSG 제작", "대외비", "자사", "청솔에너지(주)")
        assert p.pm_user_seq == w["emp"]["150012"] and p.pmo_user_seq == w["emp"]["080003"] and code_name(p.mgmt_status_cd) == "진행"
        units = mf.list_units(s, pjt_seq=w["pjt"])
        assert [(u["erp_unit_no"], u["due_date"]) for u in units] == [(f"{NO}-0{i}", date(*x)) for i, x in
                                                                        enumerate([(2026, 11, 15), (2027, 2, 28), (2027, 5, 31), (2027, 8, 31)], 1)]
        roles = {}
        for m in s.scalars(select(PjTeam).where(PjTeam.pjt_seq == w["pjt"])):
            from pms.modules.pj import team

            roles[s.get(SyUser, m.user_seq).emp_no] = team.roles_of(s, m.team_seq)
        assert roles == {"150012": ["PM"], "070002": ["조회"], "080003": ["PMO"], "160021": ["PL", "팀원"], "170031": ["PL", "팀원"], "200031": ["팀원"],
                         "190027": ["팀원"], "210044": ["팀원"], "X260012": ["협력업체"]}
        scopes = {s.get(SyUser, s.get(PjTeam, x.team_seq).user_seq).emp_no: s.get(WbTask, x.task_seq).wbs_no for x in s.scalars(select(PjPlScope))}
        assert scopes == {"160021": "2", "170031": "4"}  # PL 두 명의 맡긴 범위(STAGE 2 설계, STAGE 4 제작)


def test_wbs_rows_and_baselines(db, w):
    """# 02 7.16 ①·③: 113행(+PROJECT 행), 모듈 12개, 초기계획 BL00(113행)과 변경계획 BL01(113행)."""
    with db() as s:
        assert s.scalar(select(func.count()).select_from(WbTask).where(WbTask.pjt_seq == w["pjt"])) == 114
        assert mf.module_counts(s, pjt_seq=w["pjt"]) is not None
        bls = list(s.scalars(select(WbBaseline).where(WbBaseline.pjt_seq == w["pjt"]).order_by(WbBaseline.bl_seq)))
        assert [(b.bl_no, b.task_count) for b in bls] == [("BL00", 113), ("BL01", 113)]


def test_7_16_change_comparison_and_ship_float(db, w):
    """# 02 7.16 ③: 변경비교 7행(4.5·4.5.3·4.5.4·5.4·5.5·5.6·6.3), 2호기 출하 계획 +7일, 호기별 출하 여유 +9·+12·+7(④)."""
    with db() as s, clock.freeze(datetime(2026, 12, 18, 9, 0)):
        b0, b1 = s.scalars(select(WbBaseline).where(WbBaseline.pjt_seq == w["pjt"]).order_by(WbBaseline.bl_seq)).all()
        cmp = snapshot.compare_snapshots(s, pjt_seq=w["pjt"], base_snap_seq=b1.snap_seq, compare_snap_seq=b0.snap_seq)
        plan_cols = {"plan_days", "plan_from", "plan_to"}
        ch = {x["wbs_no"] for x in cmp["rows"] if plan_cols & set(x["changed_fields"]) and x["change"] == "변경됨"}
        assert ch == {"4.5", "4.5.3", "4.5.4", "5.4", "5.5", "5.6", "6.3", "6.4"}  # 6.4는 한 달 앞당긴 달력의 작업일로 다시 계산되어 같이 바뀐다
        assert cmp["summary"]["added"] == 0 and cmp["summary"]["deleted"] == 0
        two = {x["wbs_no"]: x for x in cmp["rows"]}["4.5.4"]
        assert (two["base"]["plan_from"], two["base"]["plan_to"], two["base"]["plan_days"]) == (date(2027, 1, 31), date(2027, 2, 1), 2)
        assert [x["delta_days"] for x in cmp["summary"]["ship"]] == [7]
        rows = {x["unit_seq"]: x for x in pj.unit_forecast(s, pjt_seq=w["pjt"])}
        assert [rows[u]["due_float"] for u in sorted(rows)] == [0, 9, 12, 7]
        assert [(rows[u]["fc_to"]) for u in sorted(rows)][1:] == [date(2027, 2, 22), date(2027, 5, 18), date(2027, 8, 23)]
        t = {x.wbs_no: x for x in s.scalars(select(WbTask).where(WbTask.pjt_seq == w["pjt"]))}
        assert (t["4.5.3"].plan_to, t["4.5.3"].fc_to, t["4.5.3"].done_rate) == (date(2027, 1, 25), date(2027, 1, 25), 40)
        assert (t["4.5.4"].plan_from, t["6.3"].plan_to) == (date(2027, 1, 31), date(2027, 2, 22))
        assert float(t["4.5"].done_rate) == pytest.approx(49.4, abs=0.1) and t["4.5.1"].act_to == date(2026, 11, 19)  # 48.8은 BL00 기간 가중(02 12절), BL01은 용접 67일·RT 2일


# ---------------------------------------------------------------- 실적과 지연 (03)


def test_4_6_overrun_catchup_and_delays(db, w):
    """# 03 4.6: Over-run 21일(박서준, 12-12) `계획반영`(BL01), Catch-Up `CU-001`(진행, BL01 반영), 4.5.2 착수지연 14일, A에 ERP 60% 승인 대기."""
    with db() as s, clock.freeze(datetime(2026, 12, 18, 9, 0)):
        o = s.scalars(select(WkOverrun)).one()
        assert (o.overrun_days, code_name(o.status_cd), o.applied_bl_no, o.reg_by, o.expect_finish) == (21, "계획반영", "BL01", w["emp"]["190027"], date(2027, 2, 5))  # 작업일로 센 예상 완료(원래 2027-02-08 월)는 한 달 앞당긴 달력에서 02-05(금)
        assert o.reg_at.date() == date(2026, 12, 12) and o.alert_yn and o.confirmed_by == w["emp"]["150012"]
        cu = s.scalars(select(WkCatchup)).one()
        assert (cu.catchup_no, code_name(cu.status_cd), cu.applied_bl_no) == ("CU-001", "진행", "BL01")
        delays = {r["task_seq"]: r for r in wk.wk_delay_tasks(s, pjt_seq=w["pjt"])}
        b = delays[w["by_no"]["4.5.2"]]
        assert (b["status"], b["delay_type"], b["delay_days"]) == ("지연", "착수지연", 14)
        a = delays[w["by_no"]["4.5.3"]]
        assert a["overrun"]["days"] == 21 and a["catchup"]["catchup_no"] == "CU-001"
        pend = s.scalars(select(WkActualReq).where(WkActualReq.task_seq == w["by_no"]["4.5.3"], WkActualReq.req_status_cd == code("3030", "진행중"))).one()
        from pms.modules.sy.services import system_user
        assert pend.rate == 60 and pend.requester_seq == system_user("시스템(ERP)", session=s)
        approved = s.scalars(select(WkActualReq).where(WkActualReq.task_seq == w["by_no"]["4.5.3"], WkActualReq.req_status_cd == code("3030", "승인완료"))).all()
        assert [x.rate for x in approved][-1] == 40


# ---------------------------------------------------------------- 게이트·이슈·리스크 (04)


def test_4_6_gates_issues_risks(db, w):
    """# 04 4.6: GR1 통과, GR2 조건부통과(1차 반려 → 2차, 조건 1건 확인), GR3 진행, GR4~GR6 대기. 이슈 I-001~I-004, 리스크 R-001~R-004."""
    with db() as s, clock.freeze(datetime(2026, 12, 18, 9, 0)):
        gates = {g.gate_code: g for g in s.scalars(select(GrGate).where(GrGate.pjt_seq == w["pjt"]))}
        assert [code_name(gates[c].status_cd) for c in ("GR1", "GR2", "GR3", "GR4", "GR5", "GR6")] == ["통과", "조건부통과", "진행", "대기", "대기", "대기"]
        assert gates["GR1"].decided_on == date(2026, 2, 27) and gates["GR2"].decided_on == date(2026, 8, 4)
        assert [(r.review_no, code_name(r.status_cd)) for r in s.scalars(select(GrReview).where(GrReview.gate_seq == gates["GR2"].gate_seq).order_by(GrReview.review_no))] == [
            (1, "반려"), (2, "조건부통과")]
        cond = s.scalars(select(GrCondition).where(GrCondition.gate_seq == gates["GR2"].gate_seq)).one()
        assert (cond.cond_text, cond.due_date, code_name(cond.status_cd), cond.owner_user_seq) == ("4호기 덕트 지지대 도면 보완", date(2026, 9, 29), "확인", w["emp"]["160021"])
        issues = {i.issue_no: i for i in s.scalars(select(IsIssue).where(IsIssue.pjt_seq == w["pjt"]))}
        assert sorted(issues) == [1, 2, 3, 4]
        i1, i2, i3, i4 = (issues[n] for n in (1, 2, 3, 4))
        assert code_name(i1.status_cd) == "종료" and i1.title.startswith("GR2 설계 검토 심사 지연") and i1.delay_days == 7 and i1.raised_on == date(2026, 7, 29)
        assert (code_name(i2.severity_cd), i2.delay_days, i2.raised_on, i2.title.startswith("[2호기] 고압 모듈 조립")) == ("긴급", 14, date(2026, 12, 5), True)
        assert (i3.title, code_name(i3.severity_cd), s.get(SyUser, i3.raised_by).emp_no, i3.raised_on) == ("고압 헤더 가공품 납품 지연", "중요", "200031", date(2026, 12, 7))
        assert (code_name(i4.type_cd), code_name(i4.severity_cd), i4.is_gr_blocker, i4.blocker_gate_seq, i4.want_date) == ("품질 문제", "긴급", True, gates["GR4"].gate_seq, date(2026, 12, 25))
        risks = {r.risk_no: r for r in s.scalars(select(RkRisk).where(RkRisk.pjt_seq == w["pjt"]))}
        assert sorted(risks) == [1, 2, 3, 4]
        assert [(risks[n].prob, risks[n].impact, risks[n].score) for n in (1, 2, 3, 4)] == [(2, 3, 6), (3, 2, 6), (2, 2, 4), (1, 2, 2)]
        assert [code_name(risks[n].status_cd) for n in (1, 2, 3, 4)] == ["관리", "관리", "관리", "해결"]


# ---------------------------------------------------------------- 제조 확장 (05)


def test_7_9_ncr_mat_alert_and_due_flow(db, w):
    """# 05 7.9: NCR-2026-0031(처리중, 보수 R1)·2호기 자재 네 줄(가공품 A01·B01은 경고 2건, 튜브 T22·A1은 입고)·1호기 준수·납기 판정 흐름(+16 → −5 → +9, 예정 → 위험 → 주의)."""
    with db() as s, clock.freeze(datetime(2026, 12, 18, 9, 0)):
        n = s.scalars(select(MfNcr).where(MfNcr.ncr_no == "NCR-2026-0031")).one()
        assert (code_name(n.status_cd), code_name(n.disp_kind_cd), n.repair_rev, n.rework_wo_no, n.gr_blocker, n.task_key == s.scalars(
            select(WbTask.task_key).where(WbTask.task_seq == w["by_no"]["4.5.3"])).one()) == ("처리중", "보수", "R1", "202612120001", True, True)
        assert s.get(IsIssue, n.issue_seq).issue_no == 4
        assert mf.open_ncr_count(s, pjt_seq=w["pjt"])["counts"] == {w["pjt"]: 1}
        # ERP가 보낸 자재는 프로젝트 16줄(2~4호기와 공통 줄). 그중 2호기 네 줄: ERP 시연 seed의 BOM 순번 3·4(튜브)·7·8(가공품)과 값(대조 문서 3.4·3.6절)
        assert s.scalar(select(func.count()).select_from(MfMat).where(MfMat.pjt_seq == w["pjt"])) == 16
        mats = {m.item_no: m for m in s.scalars(select(MfMat).where(MfMat.pjt_seq == w["pjt"], MfMat.erp_unit_no == f"{NO}-02", MfMat.item_no.in_(
            ["PH-HPHDR-A01", "PH-HPHDR-B01", "RM-TB-210A1-3832", "RM-TB-213T22-3840"])))}
        assert sorted(mats) == ["PH-HPHDR-A01", "PH-HPHDR-B01", "RM-TB-210A1-3832", "RM-TB-213T22-3840"]
        assert [(m.erp_bom_serl, m.item_name, m.qty_unit, float(m.need_qty), m.vendor_name, m.last_po_no) for m in (
            mats["RM-TB-213T22-3840"], mats["RM-TB-210A1-3832"], mats["PH-HPHDR-A01"], mats["PH-HPHDR-B01"])] == [
            (3, "보일러 튜브", "M", 1800, "한빛강관(주)", "PUPO202610200001"), (4, "보일러 튜브", "M", 2400, "한빛강관(주)", "PUPO202610200001"),
            (7, "고압 헤더 가공품(HP 헤더 A)", "EA", 2, "대성정밀(주)", "PUPO202610200003"), (8, "고압 헤더 가공품(HP 헤더 B)", "EA", 1, "대성정밀(주)", "PUPO202610200003")]
        assert mats["PH-HPHDR-A01"].spec == "SA-335 P91 가공" and mats["RM-TB-213T22-3840"].spec == "SA-213 T22 Ø38.1×4.0t×12,000L"
        assert all(float(mats[k].in_qty) == float(mats[k].need_qty) for k in ("RM-TB-213T22-3840", "RM-TB-210A1-3832"))  # 튜브는 10-31에 전량 입고
        for k in ("PH-HPHDR-A01", "PH-HPHDR-B01"):
            m = mats[k]
            assert (m.orig_due_date, m.cur_due_date, m.due_shift_days) == (date(2026, 11, 27), date(2026, 12, 22), 25)
        alerts = mf.list_mat(s, pjt_seq=w["pjt"], alert="alert")
        assert sorted(x["item_no"] for x in alerts) == ["PH-HPHDR-A01", "PH-HPHDR-B01"] and all(x["use_task_key"] is not None for x in alerts)
        st = {u["unit_order"]: u for u in mf.unit_due_status(s, pjt_seqs=[w["pjt"]], base_date=D)["units"]}
        assert [st[i]["judge"] for i in (1, 2, 3, 4)] == ["준수", "주의", "예정", "예정"] and st[1]["deliv_date"] == date(2026, 11, 15)
        from pms.modules.rp.models import RpUnitDaily

        flow = [(x.base_date, x.float_days, code_name(x.due_judge_cd)) for x in s.scalars(select(RpUnitDaily).where(RpUnitDaily.unit_seq == st[2]["unit_seq"])
                                                                                       .order_by(RpUnitDaily.base_date))]
        assert (date(2026, 12, 12), 16, "예정") in flow and (date(2026, 12, 13), -5, "위험") in flow and (date(2026, 12, 15), 9, "주의") in flow


# ---------------------------------------------------------------- 자원·비용·현황 (06)


def test_4_7_cost_labor_snapshots_and_warnings(db, w):
    """# 06 4.7: 예산 3,280 / 품의 1,806 / 원가 878.29(백만, ERP가 보낸 달별 본문의 합), 실적공수 290.33 MH(ERP 실제 송신. 2026-11 확정 193.00 = 1호기 115.80 + 2호기 77.20, 2026-12-11 반영), 스냅샷(월말·12월 1일·최근 며칠), 조기 경보 3줄(6001001 하·6001003 중·6001006 중)."""
    with db() as s, clock.freeze(datetime(2026, 12, 18, 9, 0)):
        p1 = CtCostMonth.pjt_seq == w["pjt"]
        assert s.scalar(select(func.sum(CtCostMonth.cost_amt)).where(p1)) == 878_286_000 and s.scalar(select(func.sum(CtCostMonth.appro_amt)).where(p1)) == 1_806_000_000
        # 실적공수는 ERP가 MES 노무실적에서 보낸 날별 줄 그대로다(2026-11 확정·2026-12 잠정뿐. 2026-06~11은 ERP가 보낸 적이 없다)
        assert float(s.scalar(select(func.sum(RsLabor.mh)).where(RsLabor.pjt_seq == w["pjt"]))) == pytest.approx(290.33, abs=0.01)
        assert s.scalar(select(func.count()).select_from(RsLabor).where(RsLabor.pjt_seq == w["pjt"])) == 45
        days = [x.base_date for x in s.scalars(select(RpPjtDaily).where(RpPjtDaily.pjt_seq == w["pjt"]).order_by(RpPjtDaily.base_date))]
        assert days[0] == date(2026, 2, 28) and date(2026, 12, 1) in days and days[-1] == D and date(2026, 10, 31) in days
        ew = {e.rule_cd: e for e in s.scalars(select(RpEarlyWarning).where(RpEarlyWarning.status_cd == code("6003", "발생중")))}
        names = {code_name(k): code_name(v.level_cd) for k, v in ew.items()}
        assert names == {code_name("6001001"): "하", code_name("6001003"): "중", code_name("6001006"): "중"}
        assert any("검사비" in e.message for e in ew.values()) and any("제작 영향 18일" in e.message and "HP 헤더 A·HP 헤더 B" in e.message for e in ew.values())


def test_4_7_cost_follows_the_bodies_erp_sends(db, w):
    """# `plant/docs/시연-자료-대조.md` 3.8절: 비용은 ERP가 달마다 보낸 IF-PMS-07 본문 그대로다. 예산 합계 3,280,000,000, 차수 `00`, 예산과목 키는 ERP 키, 과목별 누계,
    2026-02 ~ 12 확정·2026-12 잠정, 2026-11 확정 원가의 여비교통비 1,200,000·기타경비 7,000,000. 검사비 품의 누계 156,000,000이 예산 150,000,000을 6,000,000 넘는다."""
    from pms.modules.rp import costcalc as cc
    from pms.modules.rp.models import CtBudgetAcct, CtPjtBudget

    with db() as s, clock.freeze(datetime(2026, 12, 18, 9, 0)):
        rows = cc.account_rows(s, w["pjt"], "202612")
        assert [(r["sort_no"], r["acct_name"], r["budget_amt"], r["appro_cum"], r["cost_cum"], r["budget_degree"]) for r in rows] == [
            (2, "직접재료비", 1_800_000_000, 1_650_000_000, 794_086_000, "00"), (3, "간접재료비", 100_000_000, 0, 0, "00"),
            (5, "직접노무비", 480_000_000, 0, 26_000_000, "00"), (6, "간접노무비", 100_000_000, 0, 0, "00"),
            (8, "여비교통비", 100_000_000, 0, 1_200_000, "00"), (9, "운반비", 100_000_000, 0, 0, "00"),
            (10, "검사비", 150_000_000, 156_000_000, 50_000_000, "00"), (11, "기타경비", 100_000_000, 0, 7_000_000, "00"),
            (13, "외주가공비", 300_000_000, 0, 0, "00"), (14, "외주용역비", 50_000_000, 0, 0, "00")]
        t = cc.summarize(rows, cc.month_status(s, w["pjt"], None, "202612"))
        assert (t["budget_total"], t["appro_cum"], t["cost_cum"], t["balance"], t["exec_rate"], t["low_bal_cnt"], t["over_budget_cnt"]) == (
            3_280_000_000, 1_806_000_000, 878_286_000, 1_439_800_000, 26.8, 2, 1)
        assert (t["last_confirmed_ym"], t["first_provisional_ym"]) == ("202611", "202612")
        assert {a.erp_acct_cd: (a.acct_name, a.group_cd) for a in s.scalars(select(CtBudgetAcct))} == {
            "2": ("직접재료비", "1"), "3": ("간접재료비", "1"), "5": ("직접노무비", "4"), "6": ("간접노무비", "4"), "8": ("여비교통비", "7"), "9": ("운반비", "7"),
            "10": ("검사비", "7"), "11": ("기타경비", "7"), "13": ("외주가공비", "12"), "14": ("외주용역비", "12")}
        assert s.scalar(select(func.sum(CtPjtBudget.budget_amt))) == 3_280_000_000
        months = {ym: (conf, appro, cost, send) for ym, conf, appro, cost, send in s.execute(
            select(CtCostMonth.ym, func.min(CtCostMonth.is_confirmed), func.sum(CtCostMonth.appro_amt), func.sum(CtCostMonth.cost_amt), func.max(CtCostMonth.send_no))
            .where(CtCostMonth.pjt_seq == w["pjt"]).group_by(CtCostMonth.ym))}
        assert sorted(months) == ["2026%02d" % m for m in range(2, 12)] + ["202612"]
        assert [months[ym][3] for ym in sorted(months)] == list(range(1, 11)) + [12]  # 송신 순번: 2026-02이 1, 2026-12은 12-12 밤 11·12-17 밤 12
        assert months["202610"] == (True, 229_470_000, 710_000_000, 9) and months["202611"] == (True, 0, 137_286_000, 10) and months["202612"][:3] == (False, 6_000_000, 31_000_000)
        assert all(months[ym][0] for ym in months if ym != "202612")  # 원가 재시작월 이전의 달도 확정으로 온다
        dec = {r["acct_name"]: r["month_cost"] for r in cc.account_rows(s, w["pjt"], "202611")}
        assert (dec["여비교통비"], dec["기타경비"], dec["직접노무비"], dec["검사비"], dec["직접재료비"]) == (1_200_000, 7_000_000, 26_000_000, 50_000_000, 53_086_000)


# ---------------------------------------------------------------- 알림·연동 기록 (01)


def test_4_10_notifications_and_integration_log(db, w):
    """# 01 4.10: 김도윤의 알림(PJ-NEW·IS-02·IS-05·MF-01·WK-OVERRUN-2W·MF-03·WK-CATCHUP-REQ), 연동 기록(IF-PMS-02·06·07·08·09·10)."""
    with db() as s:
        rules = {r for (r,) in s.execute(select(NtRule.rule_cd).join(NtItem, NtItem.rule_seq == NtRule.rule_seq).where(NtItem.recipient_seq == w["emp"]["150012"]))}
        assert {"PJ-NEW", "IS-02", "IS-05", "MF-01", "WK-OVERRUN-2W", "MF-03", "WK-CATCHUP-REQ"} <= rules
        # NCR 알림은 같은 merge_key라 종에서 한 건으로 센다
        keys = {x.merge_key for x in s.scalars(select(NtItem).where(NtItem.recipient_seq == w["emp"]["150012"])) if x.merge_key}
        assert "NCR:NCR-2026-0031" in keys
        logs = {n for (n,) in s.execute(select(IfLog.if_no).distinct())}
        assert {"IF-PMS-02", "IF-PMS-06", "IF-PMS-07", "IF-PMS-08", "IF-PMS-09", "IF-PMS-10"} <= logs
        first = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-02", IfLog.if_key == NO)).one()
        assert code_name(first.pms_result_cd) == "성공" and first.created_at.date() == date(2026, 2, 2)
        # ERP가 보낸 본문 89건이 모두 들어왔다(사건 순서 그대로): 연동 기록에 ERP 시연 대기열의 건수만큼 남는다
        got = {n: c for n, c in s.execute(select(IfLog.if_no, func.count()).where(IfLog.direction_cd == code("1202", "받음")).group_by(IfLog.if_no))}
        assert {k: got[k] for k in ("IF-PMS-01", "IF-PMS-02", "IF-PMS-03", "IF-PMS-06", "IF-PMS-07", "IF-PMS-08", "IF-PMS-09", "IF-PMS-10")} == {
            "IF-PMS-01": 2, "IF-PMS-02": 5, "IF-PMS-03": 1, "IF-PMS-06": 52, "IF-PMS-07": 13, "IF-PMS-08": 16, "IF-PMS-09": 1, "IF-PMS-10": 3}


# ---------------------------------------------------------------- 화면 API: 시연 로그인


def test_demo_login_screens_for_pm_and_partner(login_as, w):
    """김도윤(150012)이 로그인해 02-01 목록에 프로젝트가 보이고 02-06·03-08·06-02가 열린다. 협력업체 정민규(X260012)는 요약정보만 열고 비용현황은 403."""
    with clock.freeze(datetime(2026, 12, 18, 9, 0)):
        c = login_as("150012", DEMO_PASSWORD)
        r = c.post("/api/v1/pms/pj/02-01/query", json={"cond": {}})
        assert r.status_code == 200, r.text
        assert NO in {x["pjt_no"] for x in r.json()["sheets"]["sheet1"]["rows"]}
        cond = {"pjt_seq": w["pjt"]}
        for module, pid in (("pj", "02-06"), ("wk", "03-08"), ("rp", "06-02")):
            r = c.post(f"/api/v1/pms/{module}/{pid}/query", json={"cond": cond})
            assert r.status_code == 200, (pid, r.text)
        p = login_as("X260012", DEMO_PASSWORD)
        assert p.post("/api/v1/pms/pj/02-03/query", json={"cond": cond}).status_code == 200
        assert p.post("/api/v1/pms/rp/06-07/query", json={"cond": cond}).status_code == 403
