"""03 4.4 Over-run 상태, 5.3 등록 창의 규칙, 7.10 Over-run 규칙, 7.16 프로젝트 종료.

작업 A = `4.5.3` 고압 모듈 용접(담당 `mem`, PM `pm`, PMO `pmo`). 선후 A → RT → 출하 ◆(2호기, 납품예정일 03-17). 기준 시각은 `cukit.REG_AT`(2027-01-12 16:20).
"""

from datetime import date

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid

from pms.modules.sy.models import NtItem
from pms.modules.wk import actual, overrun
from pms.modules.wk import services as wk
from pms.modules.wk.models import WkCatchup, WkOverrun, WkOverrunRef, WkTaskState

from .cukit import REG_AT, items, make_world, task


@pytest.fixture()
def world(db, make_user, monkeypatch):
    return make_world(db, make_user, monkeypatch, "WKOR")


def reg(s, w, days=21, user=None, **kw):
    kw.setdefault("cause", "자재 입고 지연")
    kw.setdefault("cause_text", "고압 헤더 가공품이 늦게 들어옴")
    return overrun.register(s, task_seq=kw.pop("task", w.a), user_seq=user or w.mem, days=days, **kw)


def status(o):
    return code_name(o.status_cd)


# ---------------------------------------------------------------- 7.10 등록


def test_7_10_register_takes_effect_at_once_and_moves_forecast_not_plan(db, world):
    """# 03 7.10 입력 단위(추가 필요 기간)·기준(등록 시점 현재 계획완료일)·등록 즉시 효력(02 예상 일정에 들어감)·일정에 쓰임(WBS 계획은 그대로)."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        assert task(s, w.a).fc_to == date(2027, 2, 15) and task(s, w.ship).fc_to == date(2027, 3, 1)
        o = reg(s, w)
        assert (o.plan_finish, o.overrun_days, o.expect_finish) == (date(2027, 2, 15), 21, date(2027, 3, 8))
        assert status(o) == "등록" and o.reg_by == w.mem and o.reg_at == REG_AT and o.alert_yn is True
        a, rt, ship = task(s, w.a), task(s, w.rt), task(s, w.ship)
        assert a.plan_to == date(2027, 2, 15)  # 계획은 그대로
        assert (a.fc_to, rt.fc_to, ship.fc_to) == (date(2027, 3, 8), date(2027, 3, 13), date(2027, 3, 14))  # 예상은 21일 밀린 대로
        assert [x["overrun_days"] for x in wk.wk_open_overruns(s, pjt_seq=w.pjt)] == [21]
        st = s.get(WkTaskState, w.a)  # 7.10 판정에 쓰임: 작업상태 지연진행, 상태(날짜)는 그대로
        assert code_name(st.work_status_cd) == "지연진행" and st.overrun_effective_yn is True and st.overrun_days == 21


def test_5_3_days_and_expect_finish_are_computed_from_each_other(db, world):
    """# 03 5.3 둘 중 하나를 넣으면 다른 하나를 계산한다. 둘 다 오면 기간이 기준이고 예상 완료일은 서버가 다시 계산한다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        o = overrun.register(s, task_seq=w.a, user_seq=w.mem, expect_finish=date(2027, 3, 1), cause="자재 입고 지연", cause_text="x")
        assert o.overrun_days == 14 and o.expect_finish == date(2027, 3, 1)
        o2 = overrun.register(s, task_seq=w.a, user_seq=w.mem, days=10, expect_finish=date(2027, 4, 1), cause="자재 입고 지연", cause_text="x")
        assert (o2.overrun_days, o2.expect_finish) == (10, date(2027, 2, 25))


@pytest.mark.parametrize("kw, field", [
    (dict(days=0), "overrun_days"), (dict(days=366), "overrun_days"), (dict(days=None), "overrun_days"),
    (dict(days=5, cause=None), "cause_cd"), (dict(days=5, cause="없는 원인"), "cause_cd"), (dict(days=5, cause_text="  "), "cause_text"),
])
def test_5_3_input_checks(db, world, kw, field):
    """# 03 5.3 추가 필요 기간 1~365 · 원인 구분 · 원인 내용은 필수(★). 422이고 칸 오류가 `params`의 칸 이름을 가리킨다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        with pytest.raises(Invalid) as e:
            reg(s, w, **kw)
        assert field in {x.field for x in e.value.errors} and {x.block for x in e.value.errors} == {"params"}


def test_5_3_expect_finish_before_plan_finish_is_invalid(db, world):
    """# 03 5.3 예상 완료일이 계획완료일 이전이면 추가 필요 기간이 0 이하라 거절한다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        with pytest.raises(Invalid):
            overrun.register(s, task_seq=w.a, user_seq=w.mem, expect_finish=date(2027, 2, 10), cause="자재 입고 지연", cause_text="x")


def test_7_10_only_the_assignee_registers(db, world):
    """# 03 7.10 등록자는 작업 담당자(01 `WK_OVERRUN`: 담당 조건). PM·다른 팀원도 담당이 아니면 403."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        for who in (w.pm, w.other, w.pmo, w.out):
            with pytest.raises(Forbidden):
                reg(s, w, user=who)


def test_5_3_cannot_register_on_summary_gate_done_or_held(db, world):
    """# 03 5.3 완료(100% 승인)된 작업, 요약 행, 게이트 작업에는 등록할 수 없다(409). 홀드·종료 프로젝트도."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        with pytest.raises(Conflict, match="요약"):
            reg(s, w, task=w.mod)
        w.fx.gates.add(w.b)
        with pytest.raises(Conflict, match="게이트"):
            reg(s, w, task=w.b)
        w.fx.gates.clear()
        task(s, w.a).done_rate = 100
        with pytest.raises(Conflict, match="완료"):
            reg(s, w)
        task(s, w.a).done_rate = 40
        from pms.modules.pj.models import PjProject

        s.get(PjProject, w.pjt).mgmt_status_cd = code("2002", "홀드", session=s)
        with pytest.raises(Conflict, match="홀드"):
            reg(s, w)


# ---------------------------------------------------------------- 4.4 / 7.10 하나만 열림(대체)


def test_4_4_new_registration_replaces_the_open_one(db, world):
    """# 03 4.4 등록: 같은 작업의 열린 건(등록·확인·계획반영)은 종료(사유 `새 등록으로 대체`). 7.10 하나만 열림."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        first = reg(s, w, days=21)
        overrun.confirm(s, overrun_seq=first.overrun_seq, user_seq=w.pm)
        second = reg(s, w, days=7)
        s.refresh(first)
        assert status(first) == "종료" and first.close_reason == "새 등록으로 대체" and first.replaced_by == second.overrun_seq and first.closed_at == REG_AT
        assert status(second) == "등록"
        open_rows = s.scalars(select(WkOverrun).where(WkOverrun.task_seq == w.a, WkOverrun.status_cd.in_(overrun.open_codes(s)))).all()
        assert [o.overrun_seq for o in open_rows] == [second.overrun_seq]
        assert task(s, w.a).fc_to == date(2027, 2, 22)  # 대체한 7일로 예상이 다시 계산된다


def test_4_4_replacing_a_plan_reflected_overrun_is_allowed(db, world):
    """# 03 4.4 계획반영 상태의 건도 새 등록으로 대체된다(열린 건 = 등록·확인·계획반영)."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        first = reg(s, w)
        first.status_cd = code("3070", "계획반영", session=s)
        second = reg(s, w, days=3)
        s.refresh(first)
        assert status(first) == "종료" and status(second) == "등록"


def test_4_4_no_new_registration_while_in_catchup(db, world):
    """# 03 4.4 만회계획 상태에서는 새 등록을 막는다(`Catch-Up Plan (번호) 검토 중입니다. PM에게 알려 주세요.`)."""
    from pms.modules.wk import catchup

    w = world
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w)
        c = catchup.create(s, pjt_seq=w.pjt, user_seq=w.pm, title="만회", tasks=[{"task_seq": w.a, "overrun_seq": o.overrun_seq, "new_from": date(2026, 12, 21),
                                                                                  "new_to": date(2027, 2, 25)}])
        assert status(o) == "만회계획" and o.catchup_seq == c.catchup_seq
        with pytest.raises(Conflict, match=r"Catch-Up Plan \(CU-001\) 검토 중입니다\. PM에게 알려 주세요\."):
            reg(s, w, days=3)


# ---------------------------------------------------------------- 7.10 2주 알림


def test_7_10_two_week_alert_pm_mail_and_screen_pmo_screen_only(db, world):
    """# 03 7.10 추가 필요 기간 ≥ 14일이면 저장 즉시 PM에게 `WK-OVERRUN-2W`(화면 + 단독 메일), PMO에게 화면 알림. `alerted_at`이 남는다."""
    w = world
    w.fx.ncr_rows.append({"ncr_seq": 7, "pjt_seq": w.pjt, "ncr_no": "NCR-2027-0031"})
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w, days=21, refs=[{"ref_type": "NCR", "ref_seq": 7, "ref_label": "NCR-2027-0031 RT 불합격 보수"}])
        assert o.alerted_at == REG_AT
        pm_items, pmo_items = items(s, "WK-OVERRUN-2W", w.pm), items(s, "WK-OVERRUN-2W", w.pmo)
        assert len(pm_items) == len(pmo_items) == 1 and not items(s, "WK-OVERRUN-2W", w.mem)
        pm_i, pmo_i = pm_items[0], pmo_items[0]
        assert code_name(pm_i.mail_status_cd) == "대기" and pm_i.screen_yn is True
        assert code_name(pmo_i.mail_status_cd) == "메일없음" and pmo_i.screen_yn is True  # PMO는 화면만
        assert pm_i.dedup_key == str(o.overrun_seq) and pm_i.pjt_seq == w.pjt and pm_i.ref_table == "wk_overrun" and pm_i.ref_seq == o.overrun_seq
        assert "+21일" in pm_i.message and "고압 모듈 용접" in pm_i.message and "NCR-2027-0031" in pm_i.message and "2027-03-08" in pm_i.message
        assert pm_i.link_url == f"/projects/{w.pjt}/delay?overrun={o.overrun_seq}"


def test_7_10_no_alert_under_two_weeks(db, world):
    """# 03 7.10 14일 미만이면 알림이 없다(`alert_yn` 0, `alerted_at` 비움)."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w, days=13)
        assert o.alert_yn is False and o.alerted_at is None and not items(s, "WK-OVERRUN-2W")


def test_7_10_alert_threshold_is_a_config_value(db, world):
    """# 03 7.10 문턱은 설정 `wk.overrun_alert_days`다(기본 14)."""
    from pms.modules.sy.services import set_config

    w = world
    with clock.freeze(REG_AT), db() as s:
        set_config("wk.overrun_alert_days", 7, session=s)
        reg(s, w, days=8)
        assert len(items(s, "WK-OVERRUN-2W", w.pm)) == 1


def test_7_10_replacement_alerts_again_only_if_still_two_weeks(db, world):
    """# 03 7.10 다시 알림: 대체 등록도 14일 이상이면 다시 보내고, 14일 미만으로 줄면 보내지 않는다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        reg(s, w, days=21)
        reg(s, w, days=15)
        assert len(items(s, "WK-OVERRUN-2W", w.pm)) == 2
        reg(s, w, days=5)
        assert len(items(s, "WK-OVERRUN-2W", w.pm)) == 2


def test_7_15_overrun_2w_rule_is_mandatory_single_urgent(db):
    """# 03 7.15 `WK-OVERRUN-2W`: 즉시·긴급·단독·필수(끌 수 없음)."""
    from pms.modules.sy.models import NtRule

    with db() as s:
        r = s.scalars(select(NtRule).where(NtRule.rule_cd == "WK-OVERRUN-2W")).one()
        assert code_name(r.timing_cd) == "즉시" and code_name(r.importance_cd) == "긴급" and code_name(r.mail_group_cd) == "단독"
        assert r.mandatory_yn is True and r.optout_yn is False


# ---------------------------------------------------------------- 4.4 확인·취소


def test_4_4_pm_confirms_once_with_optional_text(db, world):
    """# 03 4.4 등록 → 확인(PM). 의견은 선택. 5.8 `Over-run 확인`: 읽었다는 표시이고 효력은 이미 등록 때 났다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w)
        overrun.confirm(s, overrun_seq=o.overrun_seq, user_seq=w.pm, text="확인했습니다")
        assert status(o) == "확인" and (o.confirmed_by, o.confirm_text, o.confirmed_at) == (w.pm, "확인했습니다", REG_AT)
        assert task(s, w.a).fc_to == date(2027, 3, 8)  # 효력은 그대로
        with pytest.raises(Conflict, match="이미 확인"):
            overrun.confirm(s, overrun_seq=o.overrun_seq, user_seq=w.pm)


@pytest.mark.parametrize("who", ["mem", "other", "pmo", "out", "partner"])
def test_8_2_only_the_pm_confirms(db, world, who):
    """# 03 8.2 Over-run 확인은 그 프로젝트의 PM만(`WK_OVERRUN_OK` + `pm_user_seq`). 등록자·PMO도 403."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w)
        with pytest.raises(Forbidden):
            overrun.confirm(s, overrun_seq=o.overrun_seq, user_seq=getattr(w, who))


def test_4_4_registrant_cancels_only_while_registered(db, world):
    """# 03 4.4 등록 → 등록 취소(등록자). 7.10 취소 때도 02 예상 일정을 다시 계산한다. 확인된 건은 취소할 수 없다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w)
        assert task(s, w.a).fc_to == date(2027, 3, 8)
        with pytest.raises(Forbidden):
            overrun.cancel(s, overrun_seq=o.overrun_seq, user_seq=w.pm)
        overrun.cancel(s, overrun_seq=o.overrun_seq, user_seq=w.mem)
        assert status(o) == "취소" and o.close_reason == "등록 취소" and o.closed_at == REG_AT
        assert task(s, w.a).fc_to == date(2027, 2, 15) and not wk.wk_open_overruns(s, pjt_seq=w.pjt)
        with pytest.raises(Conflict):
            overrun.cancel(s, overrun_seq=o.overrun_seq, user_seq=w.mem)
        o2 = reg(s, w)
        overrun.confirm(s, overrun_seq=o2.overrun_seq, user_seq=w.pm)
        with pytest.raises(Conflict, match="취소할 수 없습니다"):
            overrun.cancel(s, overrun_seq=o2.overrun_seq, user_seq=w.mem)


# ---------------------------------------------------------------- 4.4 / 7.16 종료


def test_4_4_closed_when_task_reaches_100_percent(db, world):
    """# 03 4.4 등록·확인·만회계획·계획반영 → 100% 승인 → 종료(사유 `작업 완료`). 02 예상 일정에 남지 않는다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w)
        actual.pm_input(s, task_seq=w.a, user_seq=w.pm, act_from=date(2026, 12, 21), act_to=date(2027, 1, 12), rate=100)
        assert status(o) == "종료" and o.close_reason == "작업 완료"
        assert task(s, w.a).fc_to == date(2027, 1, 12) and not wk.wk_open_overruns(s, pjt_seq=w.pjt, effective_only=False)


def test_7_16_project_close_ends_open_overruns(db, world):
    """# 03 7.16 종료: 열린 Over-run 종료(`프로젝트 종료`), 작성중·승인요청·진행 Catch-Up을 취소. 출력 `overruns_closed`·`catchups_canceled`."""
    from pms.modules.wk import catchup

    w = world
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w)
        c = catchup.create(s, pjt_seq=w.pjt, user_seq=w.pm, title="만회", tasks=[{"task_seq": w.a, "overrun_seq": o.overrun_seq, "new_from": date(2026, 12, 21),
                                                                                  "new_to": date(2027, 2, 25)}])
        out = wk.wk_on_project_status(s, pjt_seq=w.pjt, mgmt_status="종료")
        assert out["overruns_closed"] == 1 and out["catchups_canceled"] == 1
        assert status(o) == "종료" and o.close_reason == "프로젝트 종료"
        assert code_name(c.status_cd) == "취소" and c.cancel_text == "프로젝트 종료"


def test_7_16_hold_leaves_overruns_alone(db, world):
    """# 03 7.16 홀드는 판정·알림 대상에서만 뺀다. Over-run은 그대로 둔다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w)
        out = wk.wk_on_project_status(s, pjt_seq=w.pjt, mgmt_status="홀드")
        assert out["overruns_closed"] == 0 and status(o) == "등록"


# ---------------------------------------------------------------- 관련 근거 (6.5 wk_overrun_ref)


def test_6_5_refs_are_saved_in_order_without_duplicates(db, world):
    """# 03 6.5 `wk_overrun_ref`: 구분(NCR·조달·이슈)·번호·넣은 시점의 문구 사본. 같은 근거는 한 번만."""
    w = world
    w.fx.ncr_rows.append({"ncr_seq": 1, "pjt_seq": w.pjt, "ncr_no": "NCR-2027-0031"})
    w.fx.mat_rows.append({"mat_seq": 2, "pjt_seq": w.pjt, "item_name": "조달 2"})
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w, refs=[{"ref_type": "NCR", "ref_seq": 1, "ref_label": "NCR-2027-0031 RT 불합격"}, {"ref_type": "조달", "ref_seq": 2},
                            {"ref_type": "NCR", "ref_seq": 1}])
        rows = s.scalars(select(WkOverrunRef).where(WkOverrunRef.overrun_seq == o.overrun_seq).order_by(WkOverrunRef.serl)).all()
        assert [(r.serl, r.ref_type, r.ref_seq, r.ref_label) for r in rows] == [(1, "NCR", 1, "NCR-2027-0031 RT 불합격"), (2, "조달", 2, "조달 2")]


def test_6_5_ref_label_is_read_from_05_when_missing(db, world):
    """# 03 6.5 문구 사본을 주지 않으면 05 `list_ncr`·`list_mat`에서 읽는다."""
    w = world
    w.fx.ncr_rows.append({"ncr_seq": 9, "ncr_no": "NCR-2027-0031", "content": "RT 불합격 보수", "pjt_seq": w.pjt})
    w.fx.mat_rows.append({"mat_seq": 4, "item_name": "고압 헤더 가공품", "pjt_seq": w.pjt})
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w, refs=[{"ref_type": "NCR", "ref_seq": 9}, {"ref_type": "조달", "ref_seq": 4}])
        assert overrun.ref_text(s, o.overrun_seq) == "NCR-2027-0031 RT 불합격 보수, 고압 헤더 가공품"


def test_6_5_ref_type_and_issue_project_are_checked(db, world):
    """# 03 6.5 구분은 NCR·조달·이슈만. 이슈는 이 프로젝트의 것이어야 한다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        with pytest.raises(Invalid):
            reg(s, w, refs=[{"ref_type": "기타", "ref_seq": 1}])
        with pytest.raises(Invalid):
            reg(s, w, refs=[{"ref_type": "이슈", "ref_seq": 987654}])


def test_5_10_m4_mail_has_the_design_title_and_body(db, world):
    """# 03 5.10 양식 M4: 제목 `[시스템 이름] Over-run 2주 이상: {작업} +{일수}일`, 본문 프로젝트·작업·담당자·계획완료·추가 필요 기간·예상 완료일·원인·관련 근거·`지연 관리에서 보기`."""
    from pms.modules.sy.models import SyUser
    from pms.modules.sy.nt_mail import build_single, site_name

    w = world
    w.fx.ncr_rows.append({"ncr_seq": 1, "pjt_seq": w.pjt, "ncr_no": "NCR-2027-0031"})
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w, refs=[{"ref_type": "NCR", "ref_seq": 1, "ref_label": "NCR-2027-0031 RT 불합격 보수"}])
        item = items(s, "WK-OVERRUN-2W", w.pm)[0]
        from pms.modules.sy.models import NtRule

        rule = s.get(NtRule, item.rule_seq)
        subject, text, links = build_single(s, s.get(SyUser, w.pm), item, rule)
        assert subject == f"[{site_name(s)}] Over-run 2주 이상: 고압 모듈 용접 +21일"
        for piece in ("WKOR-001", "시험 WKOR-001", "고압 모듈 용접", "박서준", "2027-02-15", "2027-03-08", "+21일", "자재 입고 지연", "NCR-2027-0031 RT 불합격 보수"):
            assert piece in text, piece
        assert links and links[0].endswith(f"/projects/{w.pjt}/delay?overrun={o.overrun_seq}")


def test_5_10_m5_seed_matches_design(db):
    """# 03 5.10 양식 M5: 제목 `[시스템 이름] 작업 {승인완료/반려}: {작업}`, 본문 작업·요청 값·결과·처리자·작업승인 내용 또는 반려 사유."""
    from pms.modules.sy.models import NtRule

    with db() as s:
        r = s.scalars(select(NtRule).where(NtRule.rule_cd == "WK-APPROVE-RESULT")).one()
        assert r.title_tpl == "[{site_name}] 작업 {result}: {task_name}" and code_name(r.mail_group_cd) == "단독"
        for ph in ("{task_name}", "{req_text}", "{result}", "{decider_name}", "{decide_text}"):
            assert ph in r.line_tpl


def test_perm_9_ncr_and_procurement_refs_must_belong_to_the_tasks_project(db, world):
    """# 권한 점검 9: 이슈뿐 아니라 NCR·조달 근거도 그 작업의 프로젝트 것이어야 한다. 다른 프로젝트의 것이면 `Invalid`, 이 프로젝트의 것은 등록된다."""
    w = world
    w.fx.ncr_rows += [{"ncr_seq": 31, "pjt_seq": w.pjt, "ncr_no": "NCR-P9-1"}, {"ncr_seq": 32, "pjt_seq": w.pjt + 999, "ncr_no": "NCR-OTHER"}]
    w.fx.mat_rows += [{"mat_seq": 41, "pjt_seq": w.pjt, "item_name": "내 자재"}, {"mat_seq": 42, "pjt_seq": w.pjt + 999, "item_name": "남의 자재"}]
    with clock.freeze(REG_AT), db() as s:
        for bad in ({"ref_type": "NCR", "ref_seq": 32}, {"ref_type": "조달", "ref_seq": 42}, {"ref_type": "NCR", "ref_seq": 987654}):
            with pytest.raises(Invalid):
                reg(s, w, refs=[bad])
        assert s.scalars(select(WkOverrun).where(WkOverrun.task_seq == w.a)).all() == []  # 거부된 요청은 아무것도 남기지 않는다
        o = reg(s, w, refs=[{"ref_type": "NCR", "ref_seq": 31}, {"ref_type": "조달", "ref_seq": 41}])
        assert overrun.ref_text(s, o.overrun_seq) == "NCR-P9-1, 내 자재"
