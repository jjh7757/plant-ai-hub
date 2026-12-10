"""조달 경고 (05 7.5절, 4.4절, 7.8절 MF-02, 8.3절 연결 권한, 9.1절 `list_mat`·`task_blockers`·`mat_summary`)."""

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Forbidden, Invalid

from pms.modules.mf import mat as mat_mod
from pms.modules.mf import mat_alert
from pms.modules.mf import services as mf
from pms.modules.mf.models import MfMat, MfMatAlert, MfMatLink

from .mfkit import add_procure, items
from ..pj.pjkit import mk

D = date
BASE = D(2027, 1, 8)    # 시연 12-21 밤 받은 01-08 → 01-08 배치 아님: 7.9절 흐름의 2027-01-08 `MF.DAILY`(01-07 밤 받은 01-22)


def mkmat(s, w, serl=7, unit="u2", **kw) -> MfMat:
    base = dict(pjt_seq=w["pjt"], erp_bom_serl=serl, erp_unit_no="MFW-1-02" if unit == "u2" else "", unit_seq=w.get(unit), item_no=f"IT-{serl}",
                item_name="고압 헤더 가공품", stage_cd=code("5005", "발주"), need_qty=Decimal(1), in_qty=Decimal(0), orig_due_date=D(2026, 12, 28),
                cur_due_date=D(2027, 1, 22), erp_delay_days=0, alert_level=0, is_gone=False, sec_grade=code("1008", "사내"))
    base.update(kw)
    m = MfMat(**base)
    s.add(m)
    s.flush()
    return m


def alerts(s, m, open_only=True):
    q = select(MfMatAlert).where(MfMatAlert.mat_seq == m.mat_seq).order_by(MfMatAlert.alert_seq)
    return {code_name(a.alert_kind_cd): a for a in s.scalars(q) if not open_only or a.closed_at is None}


@pytest.fixture()
def demo(db, mfw):
    """시연 견본: 고압 헤더 가공품(현재 납품예정일 2027-01-22), 조달 작업 `[2호기] 가공품 입고`(계획완료 12-31), 소요 작업 4.5.2(계획시작 01-04)."""
    with db() as s:
        pr = add_procure(s, mfw)
        m = mkmat(s, mfw)
        with clock.freeze(datetime(2027, 1, 8, 9, 0)):    # 연결이 그 자리에서 경고를 계산하므로 "오늘"을 기준일로 맞춘다
            mat_mod.link_mat(s, mat_seq=m.mat_seq, proc_task_key=pr["proc_key"], use_task_key=pr["use_key"], user_seq=mfw["pm"])
        return {**mfw, **pr, "mat": m.mat_seq}


def test_7_5_demo_fab_impact_18_and_plan_over_22(db, demo):
    """# 05 7.5·7.9: 현재 납품예정일 01-22, 소요 작업 계획시작 01-04 → 제작 영향 18일, 조달 작업 계획완료 12-31 → 작업 계획 초과 22일. ERP 지연 0이라 납품 지연은 없다. 행 상태는 가장 심한 `경고`(2)."""
    with db() as s:
        r = mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=BASE)
        m = s.get(MfMat, demo["mat"])
        a = alerts(s, m)
        assert {k: v.cur_days for k, v in a.items()} == {"제작 영향": 18, "작업 계획 초과": 22}
        assert m.alert_level == 2 and "납품 지연" not in a
        assert (a["제작 영향"].opened_at, a["제작 영향"].max_days) == (BASE, 18)
        assert r["mats"] == 1


def test_7_5_delay_alert_works_without_links(db, mfw):
    """# 05 7.4·7.5: 연결이 없는 자재도 ERP 지연 일수로 `납품 지연`(경고) 경고는 받는다."""
    with db() as s:
        m = mkmat(s, mfw, erp_delay_days=9)
        mat_alert.compute(s, pjt_seq=mfw["pjt"], base_date=BASE)
        assert {k: v.cur_days for k, v in alerts(s, m).items()} == {"납품 지연": 9} and m.alert_level == 2


def test_7_5_caution_only_levels(db, mfw):
    """# 05 7.5 심한 정도: `작업 계획 초과`만 있으면 주의(1)다. 소요 작업이 이미 완료면 제작 영향은 없다(완료가 아니며 조건)."""
    with db() as s:
        pr = add_procure(s, mfw)
        m = mkmat(s, mfw)
        from pms.modules.pj.models import WbTask

        s.get(WbTask, pr["use_seq"]).status_cd = code("3010", "완료")
        mat_mod.link_mat(s, mat_seq=m.mat_seq, proc_task_key=pr["proc_key"], use_task_key=pr["use_key"], user_seq=mfw["pm"])
        assert {k: v.cur_days for k, v in alerts(s, m).items()} == {"작업 계획 초과": 22} and m.alert_level == 1


def test_7_5_no_due_date_skips_fab_and_over(db, mfw):
    """# 05 7.5: 발주 전이라 D가 없으면 `제작 영향`·`작업 계획 초과`를 계산하지 않는다."""
    with db() as s:
        pr = add_procure(s, mfw)
        m = mkmat(s, mfw, cur_due_date=None, stage_cd=code("5005", "발주"))
        mat_mod.link_mat(s, mat_seq=m.mat_seq, proc_task_key=pr["proc_key"], use_task_key=pr["use_key"], user_seq=mfw["pm"])
        assert alerts(s, m) == {} and m.alert_level == 0


def test_7_5_not_ordered_window(db, mfw):
    """# 05 7.5 미발주: 단계가 요청 전·요청·품의, 조달 작업 연결, 계획완료 − 기준일 ≤ MF_NOPO_WARN_DAYS(30)면 주의. 발주 단계면 아니다. 값 = 남은 일수."""
    with db() as s:
        pr = add_procure(s, mfw, proc_to=D(2027, 2, 1))        # 기준일 01-08과 24일 차이
        m = mkmat(s, mfw, stage_cd=code("5005", "품의"), cur_due_date=None)
        mat_mod.link_mat(s, mat_seq=m.mat_seq, proc_task_key=pr["proc_key"], use_task_key=None, user_seq=mfw["pm"])
        mat_alert.compute(s, pjt_seq=mfw["pjt"], base_date=BASE)
        assert {k: v.cur_days for k, v in alerts(s, m).items()} == {"미발주": 24} and m.alert_level == 1
        m.stage_cd = code("5005", "발주")
        mat_alert.compute(s, pjt_seq=mfw["pjt"], base_date=BASE)
        assert alerts(s, m) == {} and m.alert_level == 0
        # 30일 밖이면 경고 없음
        m.stage_cd = code("5005", "요청")
        mat_alert.compute(s, pjt_seq=mfw["pjt"], base_date=D(2026, 12, 1))
        assert alerts(s, m) == {}


def test_7_5_received_all_or_gone_closes(db, demo):
    """# 05 7.5: 입고수량이 필요수량에 이르렀거나 `ERP에서 없어짐`인 행은 경고를 계산하지 않고 열린 경고를 닫는다."""
    with db() as s:
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=BASE)
        m = s.get(MfMat, demo["mat"])
        assert m.alert_level == 2
        m.in_qty = Decimal(1)
        r = mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=D(2027, 1, 9))
        assert r["closed"] == 2 and alerts(s, m) == {} and m.alert_level == 0
        assert {a.closed_at for a in alerts(s, m, open_only=False).values()} == {D(2027, 1, 9)}
        m.in_qty = Decimal(0)
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=D(2027, 1, 10))
        assert m.alert_level == 2
        m.is_gone = True
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=D(2027, 1, 11))
        assert m.alert_level == 0 and alerts(s, m) == {}


def test_7_5_reopen_same_day_reuses_row(db, demo):
    """# 05 6.12: 고유 키(자재, 종류, 처음 잡힌 날) — 같은 날 닫았다 다시 잡히면 그 줄을 다시 연다(새 줄을 만들지 않는다)."""
    with db() as s:
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=BASE)
        m = s.get(MfMat, demo["mat"])
        m.in_qty = Decimal(1)
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=BASE)
        m.in_qty = Decimal(0)
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=BASE)
        rows = alerts(s, m, open_only=False)
        assert len(s.scalars(select(MfMatAlert).where(MfMatAlert.mat_seq == m.mat_seq)).all()) == 2 and all(a.closed_at is None for a in rows.values())


def test_7_5_value_tracks_and_max(db, demo):
    """# 05 6.12: 값이 바뀌면 `cur_days`가 따라가고 `max_days`는 열린 동안의 가장 큰 값이다."""
    with db() as s:
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=BASE)
        m = s.get(MfMat, demo["mat"])
        m.cur_due_date = D(2027, 1, 30)
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=D(2027, 1, 9))
        m.cur_due_date = D(2027, 1, 20)
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=D(2027, 1, 10))
        a = alerts(s, m)["제작 영향"]
        assert (a.cur_days, a.max_days) == (16, 26)


def test_4_4_ack_and_worsen_reopens_attention(db, demo):
    """# 05 4.4·7.5: 확인(메모 필수) → 행 상태 `확인함`(9). 값이 확인한 때보다 나빠지면 확인이 풀려 다시 경고(2). 같거나 좋아지면 확인함 그대로."""
    with db() as s:
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=BASE)
        with pytest.raises(Invalid):
            mat_alert.ack(s, mat_seq=demo["mat"], memo="  ", user_seq=demo["pm"])
        r = mat_alert.ack(s, mat_seq=demo["mat"], memo="협력사와 협의 중", user_seq=demo["pm"])
        m = s.get(MfMat, demo["mat"])
        assert r["acked"] == 2 and r["alert_level"] == 9 and m.alert_level == 9
        a = alerts(s, m)["제작 영향"]
        assert (a.ack_by, a.ack_memo, a.ack_days) == (demo["pm"], "협력사와 협의 중", 18) and a.ack_at is not None
        m.cur_due_date = D(2027, 1, 20)
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=D(2027, 1, 9))
        assert m.alert_level == 9 and alerts(s, m)["제작 영향"].cur_days == 16
        m.cur_due_date = D(2027, 1, 23)
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=D(2027, 1, 10))
        a = alerts(s, m)["제작 영향"]
        assert a.cur_days == 19 and a.ack_days is None and m.alert_level == 2 and a.ack_memo == "협력사와 협의 중"


def test_4_4_ack_without_open_alerts_is_conflict(db, mfw):
    from plant_common.errors import Conflict

    with db() as s:
        m = mkmat(s, mfw)
        with pytest.raises(Conflict):
            mat_alert.ack(s, mat_seq=m.mat_seq, memo="x", user_seq=mfw["pm"])


def test_5_8_relink_recomputes_now(db, mfw):
    """# 05 5.8 규칙 ①: 연결을 바꾸면 그날 배치를 기다리지 않고 그 줄의 경고를 바로 다시 계산한다. 연결 풀기도 같다."""
    with db() as s:
        pr = add_procure(s, mfw)
        m = mkmat(s, mfw)
        assert m.alert_level == 0
        mat_mod.link_mat(s, mat_seq=m.mat_seq, proc_task_key=None, use_task_key=pr["use_key"], user_seq=mfw["pm"])
        assert set(alerts(s, m)) == {"제작 영향"} and m.alert_level == 2     # 오늘(clock) 기준: D − 계획시작은 기준일과 무관
        mat_mod.link_mat(s, mat_seq=m.mat_seq, proc_task_key=None, use_task_key=None, user_seq=mfw["pm"])
        assert s.get(MfMatLink, m.mat_seq) is None and m.alert_level == 0 and alerts(s, m) == {}


def test_8_3_link_permissions_and_row_condition(db, mfw):
    """# 05 8.3: 자재 연결·경고 확인은 `MF_LINK`: PM·PL, 그리고 행 조건 = 조달 STAGE 작업의 담당자. 검사 담당 팀원·PMO·프로젝트 밖 사람은 못 한다(Forbidden)."""
    with db() as s:
        pr = add_procure(s, mfw)
        m = mkmat(s, mfw)
        assert mat_mod.can_link_mat(s, mfw["pm"], mfw["pjt"]) is True
        assert mat_mod.can_link_mat(s, mfw["dev"], mfw["pjt"]) is True      # 조달 STAGE 작업 `[2호기] 가공품 입고`의 담당자
        assert mat_mod.can_link_mat(s, mfw["qa"], mfw["pjt"]) is False      # 검사·시험 STAGE 담당자는 NCR만
        assert mat_mod.can_link_mat(s, mfw["pmo"], mfw["pjt"]) is False
        assert mat_mod.can_link_mat(s, mfw["out"], mfw["pjt"]) is False
        for who in ("qa", "pmo", "out"):
            with pytest.raises(Forbidden):
                mat_mod.link_mat(s, mat_seq=m.mat_seq, proc_task_key=pr["proc_key"], use_task_key=None, user_seq=mfw[who])
        mat_mod.link_mat(s, mat_seq=m.mat_seq, proc_task_key=pr["proc_key"], use_task_key=None, user_seq=mfw["dev"])
        link = s.get(MfMatLink, m.mat_seq)
        assert link.linked_by == mfw["dev"] and link.linked_at is not None


def test_8_3_link_task_must_belong_to_project(db, mfw, make_user):
    """# 05 5.7 규칙 ④: 고르는 작업은 그 프로젝트의 작업이어야 한다(다른 프로젝트 작업이나 모르는 키는 422)."""
    with db() as s:
        m = mkmat(s, mfw)
        with pytest.raises(Invalid):
            mat_mod.link_mat(s, mat_seq=m.mat_seq, proc_task_key="no-such-key", use_task_key=None, user_seq=mfw["pm"])


def test_9_1_list_mat_and_alert_filter(db, demo):
    """# 05 9.1 `list_mat`: 기본은 경고·주의만, `all`은 전부, 작업 키(조달·소요 어느 쪽이든)·호기로 거른다. 출력 키는 12.1절. `ERP에서 없어짐`은 넣지 않는다."""
    with db() as s:
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=BASE)
        ok = mkmat(s, demo, serl=8, item_name="보일러 튜브")
        gone = mkmat(s, demo, serl=9, item_name="사라진 행", erp_delay_days=3, is_gone=True)
        rows = mf.list_mat(s, pjt_seq=demo["pjt"])
        assert [r["item_name"] for r in rows] == ["고압 헤더 가공품"]
        r = rows[0]
        assert (r["alert_level"], r["alert_kind"], r["alert_days"], r["stage"], r["erp_delay_days"], r["last_po_no"] if "last_po_no" in r else None) == (2, "제작 영향", 18, "발주", 0, None)
        assert (r["proc_task_key"], r["use_task_key"]) == (demo["proc_key"], demo["use_key"]) and r["impact_days"] == 18 and r["plan_over_days"] == 22
        assert r["action_dept_seq"] is None or isinstance(r["action_dept_seq"], int)
        assert {x["item_name"] for x in mf.list_mat(s, pjt_seqs=[demo["pjt"]], alert="all")} == {"고압 헤더 가공품", "보일러 튜브"}
        assert [x["mat_seq"] for x in mf.list_mat(s, pjt_seq=demo["pjt"], alert="all", task_key=demo["use_key"])] == [demo["mat"]]
        assert [x["mat_seq"] for x in mf.list_mat(s, pjt_seq=demo["pjt"], alert="all", task_key=demo["proc_key"])] == [demo["mat"]]
        assert [x["mat_seq"] for x in mf.list_mat(s, pjt_seq=demo["pjt"], alert="all", unit_seq=demo["u2"])] == [demo["mat"], ok.mat_seq]
        assert mf.list_mat(s, pjt_seqs=[]) == [] and gone.mat_seq not in {x["mat_seq"] for x in mf.list_mat(s, pjt_seq=demo["pjt"], alert="all")}


def test_9_1_task_blockers_mats_filled(db, demo):
    """# 05 9.1·7.3: `task_blockers`의 `mats` = 연결된 조달·소요 작업에 걸린 열린 경고 자재(가장 심한 경고 하나). 100%는 막지 않는다(`block_100`은 NCR만)."""
    with db() as s:
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=BASE)
        out = mf.task_blockers(s, task_keys=[demo["use_key"], demo["proc_key"], demo["keys"][1]])
        for k in (demo["use_key"], demo["proc_key"]):
            assert out[k]["mats"] == [{"mat_seq": demo["mat"], "item_name": "고압 헤더 가공품", "alert_kind_cd": code("5007", "제작 영향"), "alert_kind": "제작 영향", "days": 18}]
            assert out[k]["block_100"] is False and out[k]["ncrs"] == []
        assert out[demo["keys"][1]]["mats"] == []
        # 모듈 작업(요약 행)에서 하위 작업 포함으로 부르면 그 아래 말단 작업의 것을 모은다
        sub = mf.task_blockers(s, task_keys=[demo["mod_key"]], include_children=True)
        assert [x["mat_seq"] for x in sub[demo["mod_key"]]["mats"]] == [demo["mat"]]


def test_9_1_mat_summary_uses_alerts(db, demo):
    """# 05 9.1 `mat_summary`: 연결된 행 수·최대 제작 영향 일수·경고·주의 행 수(확인함은 세지 않는다)."""
    with db() as s:
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=BASE)
        assert mf.mat_summary(s, pjt_seq=demo["pjt"]) == {"linked_cnt": 1, "in_done_cnt": 0, "max_erp_delay_days": 0, "max_impact_days": 18, "alert_cnt": 1}
        mat_alert.ack(s, mat_seq=demo["mat"], memo="확인", user_seq=demo["pm"])
        assert mf.mat_summary(s, pjt_seq=demo["pjt"])["alert_cnt"] == 0


def test_7_8_mf02_extract_new_and_worsened(db, demo):
    """# 05 7.8 MF-02: 새로 열린 경고(수신자 = PM + 연결된 조달·소요 작업 담당자), 같은 값은 다시 알리지 않고, 알린 값보다 7일 넘게 나빠지면 다시 알린다. 같은 자재는 merge_key로 합친다."""
    with db() as s:
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=BASE)
        out = mf.mf_extract_mat_alert(s, base_date=BASE)
        assert len(out) == 2                                        # 제작 영향, 작업 계획 초과
        recipients, target, params, dedup, imp, merge = out[0]
        assert set(recipients) == {demo["pm"], demo["dev"]}        # 조달 작업 담당 dev(용접 담당이기도 하다)와 PM
        assert target["pjt_seq"] == demo["pjt"] and target["ref_table"] == "mf_mat" and target["ref_seq"] == demo["mat"]
        assert params["item_name"] == "고압 헤더 가공품" and params["unit_text"] == "2호기" and "제작 영향 18일" in {p[2]["alert_text"] for p in out}
        assert params["pjt_no"] == "MFW-1" and merge == f"MAT:{demo['mat']}"
        assert mf.mf_extract_mat_alert(s, base_date=BASE) == []    # 알린 값을 남겼다 — 같은 값은 다시 알리지 않는다
        m = s.get(MfMat, demo["mat"])
        m.cur_due_date = D(2027, 1, 25)                            # +3일: 7일 이내
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=D(2027, 1, 9))
        assert mf.mf_extract_mat_alert(s, base_date=D(2027, 1, 9)) == []
        m.cur_due_date = D(2027, 1, 30)                            # 알린 값(18, 22)보다 +12·+8: 7일 넘게 나빠졌다
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=D(2027, 1, 10))
        again = mf.mf_extract_mat_alert(s, base_date=D(2027, 1, 10))
        assert {p[2]["alert_text"] for p in again} == {"제작 영향 26일", "작업 계획 초과 30일"}


def test_7_8_mf02_skips_acked_and_nonrunning(db, demo):
    """# 05 7.8: 확인된 경고는 알리지 않는다. 진행이 아닌 프로젝트(홀드)는 알리지 않는다."""
    from pms.modules.pj.models import PjProject

    with db() as s:
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=BASE)
        mat_alert.ack(s, mat_seq=demo["mat"], memo="확인", user_seq=demo["pm"])
        assert mf.mf_extract_mat_alert(s, base_date=BASE) == []
        m = s.get(MfMat, demo["mat"])
        m.erp_delay_days = 4                                        # 새 경고(납품 지연)는 알린다
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=D(2027, 1, 9))
        assert [p[2]["alert_text"] for p in mf.mf_extract_mat_alert(s, base_date=D(2027, 1, 9))] == ["납품 지연 4일"]
        m.erp_delay_days = 9
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=D(2027, 1, 10))
        s.get(PjProject, demo["pjt"]).mgmt_status_cd = code("2002", "홀드")
        assert mf.mf_extract_mat_alert(s, base_date=D(2027, 1, 10)) == []


def test_7_8_mf02_through_nt_daily_puts_items(db, demo):
    """# 05 7.8 MF-02: 09:00 NT.DAILY가 규칙의 extractor 칸 이름으로 대상 추출 처리를 찾아 `nt_put`을 거쳐 알림 항목을 만든다(PM·담당자, 경고마다 한 줄, 같은 자재는 merge_key 하나)."""
    from pms.modules.sy.models import NtRule
    from pms.modules.sy.nt_mail import find_extractor, run_daily

    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "MF-02")).one()
        assert find_extractor(rule) is not None
        mat_alert.compute(s, pjt_seq=demo["pjt"], base_date=BASE)
        stats = run_daily(s, BASE)
        got = items(s, "MF-02", demo["pjt"])
        assert {x.recipient_seq for x in got} == {demo["pm"], demo["dev"]} and len(got) == 4 and stats.failed == 0
        assert {x.merge_key for x in got} == {f"MAT:{demo['mat']}"}
        assert got[0].link_url == f"/projects/{demo['pjt']}/procurement?mat={demo['mat']}"
        again = run_daily(s, BASE)                                  # 같은 기준일에 다시 돌려도 중복이 생기지 않는다
        assert len(items(s, "MF-02", demo["pjt"])) == 4 and again.failed == 0
