"""06 7.6 조기 경보 규칙(6001001~6001006), 4.4 경보 상태(발생중·해소), 3.3 `RP_EW_HIGH` 알림. 4.7절 시연 사례의 경보 띠 줄을 재현한다."""

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from pms.modules.pj.models import WbTask
from pms.modules.rp import services as rp
from pms.modules.rp.models import RpEarlyWarning
from tests.pj.pjkit import patch

from .rpkit import alerts
from .snapkit import D, NCR_NO, p1_world, units


def run(db, base=D):
    with db() as s, clock.freeze(datetime.combine(base, datetime.min.time().replace(hour=6, minute=30))):
        return rp.rp_daily_snapshot(s, base_date=base)


def ews(db, pjt, *, status=None):
    with db() as s:
        out = []
        for e in s.scalars(select(RpEarlyWarning).where(RpEarlyWarning.pjt_seq == pjt).order_by(RpEarlyWarning.ew_seq)):
            if status and code_name(e.status_cd) != status:
                continue
            out.append({"seq": e.ew_seq, "rule": code_name(e.rule_cd), "level": code_name(e.level_cd), "msg": e.message, "ref": (e.ref_kind, e.ref_key),
                        "status": code_name(e.status_cd), "first": e.first_date, "last": e.last_date, "resolved": e.resolved_date, "notified": e.notified_at,
                        "target": e.target_name, "over": e.over_days, "due": e.due_date, "dept": e.action_dept_seq, "unit": e.unit_seq})
        return out


@pytest.fixture()
def w(monkeypatch, db, make_user, make_dept):
    return p1_world(monkeypatch, db, make_user, make_dept)


def test_4_7_warning_band_rows_for_p1(w, db):
    """# 06 4.7·7.6: D 집계의 P1 경보 3줄 — 6001003 중(가공품 제작 영향 18일), 6001006 중(검사비 6,000,000원 초과), 6001001 하(2호기 주의). 6001002·6001005·6001004는 걸리지 않는다."""
    r = run(db)
    assert (r["ew_new_cnt"], r["ew_resolved_cnt"], r["ew_notified_cnt"]) == (3, 0, 0)  # 상이 없어 RP_EW_HIGH도 없다
    got = {e["rule"]: e for e in ews(db, w["p1"])}
    assert set(got) == {"호기 납기 위험", "자재가 작업 시작을 막음", "예산 초과"}
    m = got["자재가 작업 시작을 막음"]
    assert (m["level"], m["msg"], m["ref"], m["target"], m["over"], m["dept"]) == (
        "중", "고압 헤더 가공품 납품예정 01-22, 작업 계획시작 01-04 (제작 영향 18일)", ("MAT", "PO-2026-1207"), "[2호기] 고압 모듈 조립 (헤더 취부)", 18, w["purchase_dept"])
    assert m["due"] == date(2027, 3, 31)  # 띠의 납기 D-72는 그 호기의 납품예정일에서 온다
    c = got["예산 초과"]
    assert (c["level"], c["msg"], c["ref"], c["dept"]) == ("중", "예산과목 검사비 예산 초과 6,000,000원", ("COST", "검사비"), w["dept"])
    u = got["호기 납기 위험"]
    assert (u["level"], u["msg"], u["ref"], u["target"], u["over"], u["due"], u["dept"]) == (
        "하", "출하 예상 03-22, 납기 03-31까지 여유 9일(납기 판정 주의)", ("NCR", NCR_NO), "2호기", -9, date(2027, 3, 31), w["dept"])
    assert all(e["status"] == "발생중" and e["first"] == D and e["last"] == D for e in got.values())
    with db() as s:
        from pms.modules.rp.models import RpPjtDaily

        x = s.scalars(select(RpPjtDaily).where(RpPjtDaily.base_date == D, RpPjtDaily.pjt_seq == w["p1"])).one()
        assert (x.ew_cnt, code_name(x.ew_max_level_cd)) == (3, "중")  # 발생중 경보의 최고 등급(6.4절)


def test_7_6_rule_6001003_is_high_when_task_critical_and_sends_ew_high_once(w, db):
    """# 06 7.6·3.3·4.4: 소요 작업이 크리티컬이면 6001003은 상 → RP_EW_HIGH가 PM과 PMO에게 한 번. 같은 날 다시 돌려도 알림이 겹치지 않는다."""
    with db() as s:
        s.scalars(select(WbTask).where(WbTask.task_key == w["task_key"])).one().is_critical = True
    r = run(db)
    assert r["ew_notified_cnt"] == 2
    assert len(alerts(db, "RP_EW_HIGH", w["pm"])) == 1 and len(alerts(db, "RP_EW_HIGH", w["pmo"])) == 1
    it = alerts(db, "RP_EW_HIGH", w["pm"])[0]
    assert "고압 헤더 가공품" in it.message and "제작 영향 18일" in it.message
    run(db)
    run(db, D + timedelta(days=1))  # 다음 날 계속 성립해도 처음 한 번뿐
    assert len(alerts(db, "RP_EW_HIGH", w["pm"])) == 1
    e = [x for x in ews(db, w["p1"]) if x["rule"] == "자재가 작업 시작을 막음"]
    assert len(e) == 1 and e[0]["level"] == "상" and e[0]["notified"] is not None and e[0]["last"] == D + timedelta(days=1)


def test_4_4_resolves_when_cause_disappears_and_notifies_again_when_it_returns(w, db, monkeypatch):
    """# 06 4.4·3.3: 원인이 없어지면 다음 집계에서 저절로 `해소`(해소일), 다시 생기면 새 경보이고 상이면 알림도 다시."""
    with db() as s:
        s.scalars(select(WbTask).where(WbTask.task_key == w["task_key"])).one().is_critical = True
    run(db)
    import pms.modules.mf.services as mf

    on = mf.list_mat
    patch(monkeypatch, "mf", list_mat=lambda s, **k: [])
    r = run(db, D + timedelta(days=1))
    assert r["ew_resolved_cnt"] == 1
    gone = [e for e in ews(db, w["p1"]) if e["rule"] == "자재가 작업 시작을 막음"]
    assert [(e["status"], e["resolved"]) for e in gone] == [("해소", D + timedelta(days=1))]
    patch(monkeypatch, "mf", list_mat=on)
    r = run(db, D + timedelta(days=2))
    again = [e for e in ews(db, w["p1"]) if e["rule"] == "자재가 작업 시작을 막음"]
    assert [e["status"] for e in again] == ["해소", "발생중"] and again[1]["first"] == D + timedelta(days=2) and again[1]["seq"] != gone[0]["seq"]
    assert r["ew_notified_cnt"] == 2 and len(alerts(db, "RP_EW_HIGH", w["pm"])) == 2


def test_7_6_rule_continues_as_same_warning_when_basis_changes(w, db, monkeypatch):
    """# 06 6.4(같은 경보 판정 키)·7.6: 6001001은 호기마다 하나라 첫째 원인이 바뀌어도, 6001003은 발주번호가 바뀌어도 같은 경보로 이어져 내용·근거만 고친다."""
    run(db)
    before = {e["rule"]: e["seq"] for e in ews(db, w["p1"])}
    import pms.modules.mf.services as mf

    m0 = mf.list_mat

    def mats(s, **k):
        rows = m0(s, **k)
        for r in rows:
            r["last_po_no"], r["impact_days"] = "PO-NEW", 20
        return rows

    patch(monkeypatch, "mf", list_mat=mats)
    run(db, D + timedelta(days=1))
    after = {e["rule"]: e for e in ews(db, w["p1"], status="발생중")}
    assert {k: v["seq"] for k, v in after.items()} == before
    assert after["자재가 작업 시작을 막음"]["ref"] == ("MAT", "PO-NEW") and "제작 영향 20일" in after["자재가 작업 시작을 막음"]["msg"]
    assert after["자재가 작업 시작을 막음"]["first"] == D and after["자재가 작업 시작을 막음"]["last"] == D + timedelta(days=1)


def test_7_6_rule_6001003_groups_material_rows_of_the_same_order(w, db, monkeypatch):
    """# 06 7.6: 같은 호기·소요 작업·발주번호의 자재 줄(고압 헤더 가공품 A01·B01은 같은 발주)은 경보 하나로 묶인다. 품명은 `고압 헤더 가공품(HP 헤더 A·HP 헤더 B)`, 영향 일수는 가장 큰 줄의 값.
    다른 발주의 줄은 따로 경보가 된다."""
    import pms.modules.mf.services as mf

    m0 = mf.list_mat

    def mats(s, **k):
        rows = m0(s, **k)
        if not rows:
            return rows
        a = dict(rows[0], mat_seq=7, item_name="고압 헤더 가공품(HP 헤더 A)", impact_days=18)
        b = dict(rows[0], mat_seq=8, item_name="고압 헤더 가공품(HP 헤더 B)", impact_days=16)
        c = dict(rows[0], mat_seq=9, item_name="배관 서포트", last_po_no="PO-OTHER", impact_days=5)
        return [a, b, c]

    patch(monkeypatch, "mf", list_mat=mats)
    run(db)
    got = [e for e in ews(db, w["p1"]) if e["rule"] == "자재가 작업 시작을 막음"]
    assert sorted((e["msg"], e["over"]) for e in got) == [
        ("고압 헤더 가공품(HP 헤더 A·HP 헤더 B) 납품예정 01-22, 작업 계획시작 01-04 (제작 영향 18일)", 18),
        ("배관 서포트 납품예정 01-22, 작업 계획시작 01-04 (제작 영향 5일)", 5)]
    run(db, D + timedelta(days=1))  # 다음 날에도 같은 두 경보로 이어진다(새 경보가 생기지 않는다)
    assert len([e for e in ews(db, w["p1"], status="발생중") if e["rule"] == "자재가 작업 시작을 막음"]) == 2


def test_7_6_rule_6001001_levels_and_no_ew_high(w, db, monkeypatch):
    """# 06 7.6·3.3: 위험 + 예상 지연 ≥ 14일 → 상, 위험이어도 그 미만이고 납기까지 > 30일이면 중, 지연 → 상. 6001001은 05가 알리므로 상이어도 RP_EW_HIGH를 넣지 않는다."""
    import pms.modules.mf.services as mf

    ids = w["ids"]

    def with_judge(judge, float_days, due=date(2027, 3, 31)):
        def f(s, *, pjt_seqs, base_date=None):
            us = units(w["p1"], ids)
            us[1].update(judge=judge, float_days=float_days, due_date=due, fc_ship_date=due - timedelta(days=float_days))
            return {"units": us, "projects": []}
        return f

    patch(monkeypatch, "mf", unit_due_status=with_judge("위험", -5))
    run(db)
    e = next(x for x in ews(db, w["p1"]) if x["rule"] == "호기 납기 위험")
    assert (e["level"], e["msg"], e["over"]) == ("중", "출하 예상 04-05, 납기 03-31보다 5일 늦음", 5)  # 4.7절 01-13 줄과 같은 문장
    patch(monkeypatch, "mf", unit_due_status=with_judge("위험", -14))
    run(db, D + timedelta(days=1))
    assert next(x for x in ews(db, w["p1"], status="발생중") if x["rule"] == "호기 납기 위험")["level"] == "상"
    patch(monkeypatch, "mf", unit_due_status=with_judge("위험", -2, due=date(2027, 2, 10)))  # 납기까지 23일 ≤ 30
    run(db, D + timedelta(days=2))
    assert next(x for x in ews(db, w["p1"], status="발생중") if x["rule"] == "호기 납기 위험")["level"] == "상"
    patch(monkeypatch, "mf", unit_due_status=with_judge("지연", -3))
    run(db, D + timedelta(days=3))
    assert next(x for x in ews(db, w["p1"], status="발생중") if x["rule"] == "호기 납기 위험")["level"] == "상"
    assert alerts(db, "RP_EW_HIGH", w["pm"]) == []


def test_7_6_rule_6001002_ncr_near_due(w, db, monkeypatch):
    """# 06 7.6: 미결 NCR의 호기 납기까지 ≤ 30일이면 경보(중), ≤ 14일이면 상. 납기가 72일 남은 4.7절 NCR은 걸리지 않는다."""
    import pms.modules.mf.services as mf

    ids = w["ids"]
    run(db)
    assert not [e for e in ews(db, w["p1"]) if e["rule"] == "납기 임박 미결 NCR"]
    for i, (days, lvl) in enumerate(((25, "중"), (10, "상")), start=1):
        base = D + timedelta(days=i)
        due = base + timedelta(days=days)

        def f(s, *, pjt_seqs, base_date=None, _due=due):
            us = units(w["p1"], ids)
            us[1].update(due_date=_due, fc_ship_date=_due - timedelta(days=9))
            return {"units": us, "projects": []}

        patch(monkeypatch, "mf", unit_due_status=f)
        run(db, base)
        e = next(x for x in ews(db, w["p1"], status="발생중") if x["rule"] == "납기 임박 미결 NCR")
        assert (e["level"], e["msg"], e["ref"]) == (lvl, f"납기 D-{days}, 미결 NCR {NCR_NO}", ("NCR", NCR_NO))
    assert len(alerts(db, "RP_EW_HIGH", w["pm"])) == 1  # 상으로 올라간 것은 한 번 알린다


def test_7_6_rule_6001004_overrun_without_catchup(w, db, monkeypatch):
    """# 06 7.6: 열린(유효) Over-run이 2주 이상이고 PM 알림 뒤 5일이 지나도록 Catch-Up Plan이 없으면 상. 4일째는 걸리지 않고 Catch-Up이 등록되면 걸리지 않는다."""
    import pms.modules.wk.services as wk

    def delays(s, **k):
        return [{"task_seq": w["task_seq"], "task_key": w["task_key"], "pjt_seq": w["p1"], "status": "진행중", "delay_days": 0, "catchup": None, "is_gate": False,
                 "overrun_effective_yn": True, "overrun": {"overrun_seq": 5, "days": 21, "status": "확인", "reg_at": datetime(2027, 1, 12, 9), "alerted_at": datetime(2027, 1, 12, 9)}}]

    patch(monkeypatch, "wk", wk_delay_tasks=lambda s, *, pjt_seq=None, **k: delays(s) if pjt_seq == w["p1"] else [])
    run(db, date(2027, 1, 16))  # 알림 뒤 4일
    assert not [e for e in ews(db, w["p1"]) if e["rule"] == "Over-run 미조치"]
    run(db, date(2027, 1, 17))  # 5일
    e = next(x for x in ews(db, w["p1"]) if x["rule"] == "Over-run 미조치")
    assert (e["level"], e["msg"], e["ref"], e["dept"]) == ("상", "Over-run 21일, PM 알림 뒤 5일 동안 Catch-Up Plan 없음", ("OVERRUN", "2027-01-12"), w["dept"])
    assert len(alerts(db, "RP_EW_HIGH", w["pmo"])) == 1

    def with_cu(s, *, pjt_seq=None, **k):
        r = delays(s)
        r[0]["catchup"] = {"catchup_no": "CU-001"}
        return r

    patch(monkeypatch, "wk", wk_delay_tasks=lambda s, *, pjt_seq=None, **k: with_cu(s) if pjt_seq == w["p1"] else [])
    r = run(db, date(2027, 1, 18))
    assert r["ew_resolved_cnt"] >= 1 and next(x for x in ews(db, w["p1"]) if x["rule"] == "Over-run 미조치")["status"] == "해소"


def test_7_6_rule_6001005_gr_blocker(w, db, monkeypatch):
    """# 06 7.6: 미해소 GR 블로커의 대상 게이트 계획일까지 ≤ 14일이면 중, 계획일이 지났으면 상. 14일보다 멀면 걸리지 않는다(4.7절 GR4)."""
    import pms.modules.gr.services as gr

    base = gr.issue_summary

    def blk(plan):
        def f(s, *, pjt_seq=None, pjt_seqs=None, as_of=None):
            r = base(s, pjt_seq=pjt_seq, pjt_seqs=pjt_seqs, as_of=as_of)
            if pjt_seq == w["p1"]:
                r["gr_blockers"] = [{"issue_seq": 0, "issue_no": 4, "issue_label": "I-004", "gate_code": "GR4", "gate_plan_to": plan, "title": "NCR", "pjt_seq": pjt_seq}]
            return r
        return f

    from pms.modules.gr.models import IsIssue
    import pms.modules.gr.models as gm

    # 이슈 행이 없어도 판정은 돈다(조치 부서만 비운다)
    patch(monkeypatch, "gr", issue_summary=blk(date(2027, 3, 1)))
    run(db)
    assert not [e for e in ews(db, w["p1"]) if e["rule"] == "GR 블로커"]
    patch(monkeypatch, "gr", issue_summary=blk(date(2027, 1, 25)))
    run(db, D + timedelta(days=1))
    e = next(x for x in ews(db, w["p1"], status="발생중") if x["rule"] == "GR 블로커")
    assert (e["level"], e["msg"], e["ref"]) == ("중", "GR4 계획 01-25, 블로커 이슈 I-004 미해결", ("ISSUE", "I-004"))
    patch(monkeypatch, "gr", issue_summary=blk(date(2027, 1, 10)))
    run(db, D + timedelta(days=2))
    assert next(x for x in ews(db, w["p1"], status="발생중") if x["rule"] == "GR 블로커")["level"] == "상"


def test_4_4_closed_projects_have_no_warnings(w, db):
    """# 06 4.4: 종료한 프로젝트는 경보를 판정하지 않고 열린 경보는 다음 집계에서 해소된다."""
    run(db)
    from pms.modules.pj.models import PjProject

    with db() as s:
        p = s.get(PjProject, w["p1"])
        p.status_cd, p.mgmt_status_cd, p.closed_at = code("2001", "종료", session=s), code("2002", "종료", session=s), datetime(2027, 1, 18)
    r = run(db, D + timedelta(days=1))
    assert r["ew_resolved_cnt"] == 3 and not ews(db, w["p1"], status="발생중")
