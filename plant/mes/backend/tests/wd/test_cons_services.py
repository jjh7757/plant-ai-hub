"""04 용접재료 처리(`cons_services`) 시험 — 04 7.7절 규칙과 `cons_available`(9.3절)의 판정 갈래마다."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.db.engine import bind_session
from plant_common.errors import Conflict, Invalid, NotFound

from mes.modules.nt.models import NtItem, NtRule
from mes.modules.wd import cons_services as cs
from mes.modules.wd.models import WdConsDry, WdConsIssue
from mes.modules.wd.services import cons_available

from ..wo.helpers import make_plan, make_wo
from .cons_helpers import ITEM, ITEM2, NOW, build, dry_and_store, make_cons, make_tag


def _issue(s, b, qty="2", at=NOW, **kw):
    kw.setdefault("container_no", "Q-01")
    return cs.cons_issue(b.tag_seq, b.worker, b.wo_seq, qty, crew_seq=b.crew_seq, by_worker=b.worker, now=at, session=s, **kw)


def _ready(s, b, at=NOW - timedelta(hours=10)):
    dry_and_store(s, b.tag_seq, at)


# ---------------------------------------------------------------- cons_available (9.3절, 7.7절 판정 1~5)


def test_available_no_tag(db):  # 7.7 판정: 식별표가 없으면
    with db() as s:
        assert cons_available(999999, session=s) == {"qty": 0, "ok": False, "reasons": ["식별표 없음"]}


def test_available_1_no_base(db):  # 7.7 판정 1: 품목이 wd_consumable(사용)에 없다
    with db() as s:
        t = make_tag(s, ITEM2)
        r = cons_available(t.tag_seq, session=s)
        assert r["ok"] is False and r["reasons"] == ["용접재료 기준 없음 — 04-07"] and r["qty"] == Decimal("5")
        make_cons(s, ITEM2, use_yn=False)  # 사용을 끄면 기준 없음과 같다
        assert cons_available(t.tag_seq, session=s)["reasons"] == ["용접재료 기준 없음 — 04-07"]


def test_available_2_tag_status_and_3_cancel(db):  # 7.7 판정 2·3: 대조완료만, 출고취소 아님
    with db() as s:
        make_cons(s, dry_required=False)
        cases = {"발행": "Lot 대조 전(03)", "불일치": "불일치·무효", "무효": "불일치·무효"}
        for st, msg in cases.items():
            t = make_tag(s, status=st)
            assert cons_available(t.tag_seq, session=s)["reasons"] == [msg]
        ok = make_tag(s)
        assert cons_available(ok.tag_seq, session=s)["ok"] is True
        cancel = make_tag(s, recv="출고취소")
        assert cons_available(cancel.tag_seq, session=s)["reasons"] == ["출고취소된 Lot"]


def test_available_4_dry_flow(db):  # 7.7 판정 4: 건조 → 보관투입. 건조가 필요 없는 재료는 건너뛴다
    with db() as s:
        make_cons(s)
        t = make_tag(s)
        assert cons_available(t.tag_seq, session=s)["reasons"] == ["건조 안 됨"]
        cs.cons_dry_record(t.tag_seq, "건조", "OV-151", 310, start_at=NOW - timedelta(hours=2), end_at=NOW, now=NOW, session=s)
        assert cons_available(t.tag_seq, session=s)["reasons"] == ["건조 안 됨 — 보관 오븐 투입 필요"]
        cs.cons_dry_record(t.tag_seq, "보관투입", "OV-151", 150, start_at=NOW, now=NOW, session=s)
        r = cons_available(t.tag_seq, session=s)
        assert r["ok"] is True and r["reasons"] == [] and r["qty"] == Decimal("5")
        n = make_tag(s)  # 건조가 필요 없는 재료는 건조 기록 없이도 가능
        s.get(type(t), n.tag_seq).item_seq = t.item_seq
    with db() as s:
        c = s.scalars(select(cs.WdConsumable)).one()
        c.dry_required = False
        s.flush()
        fresh = make_tag(s)
        assert cons_available(fresh.tag_seq, session=s)["ok"] is True


def test_available_5_qty_and_return_restores(db, pop_worker):  # 7.7 판정 5: 불출 가능 수량 = 식별표 수량 − Σ불출 + Σ반납
    b = build(db, pop_worker, dry=False)
    with db() as s:
        i = _issue(s, b, "5")
        r = cons_available(b.tag_seq, session=s)
        assert r["qty"] == Decimal("0") and r["ok"] is False and r["reasons"] == ["남은 양 없음"]
        cs.cons_return(i.issue_seq, "3", now=NOW + timedelta(hours=1), session=s)
        r = cons_available(b.tag_seq, session=s)
        assert r["qty"] == Decimal("3") and r["ok"] is True


def test_available_4_redry_needed_and_limit(db, pop_worker):  # 7.7 판정 4: 재건조 필요 → 재건조 뒤 가능 → 한도 초과(폐기)
    b = build(db, pop_worker)
    with db() as s:
        _ready(s, b)
        i = _issue(s, b, "2")
        cs.cons_return(i.issue_seq, "2", now=NOW, session=s)  # 건조가 필요한 재료의 반납은 재건조 필요가 기본으로 켜진다
        assert s.get(WdConsIssue, i.issue_seq).redry_needed is True
        assert cons_available(b.tag_seq, session=s)["reasons"] == ["재건조 필요"]
        dry_and_store(s, b.tag_seq, NOW + timedelta(hours=3))  # 첫 재건조(redry_count 1 ≤ 한도 1)
        assert cons_available(b.tag_seq, session=s)["ok"] is True
        assert cs.dry_summary(s, s.get(cs.MtIdtag, b.tag_seq), s.get(cs.WdConsumable, b.cons_seq))["redry_count"] == 1
        i2 = _issue(s, b, "1", NOW + timedelta(hours=4))
        cs.cons_return(i2.issue_seq, "1", now=NOW + timedelta(hours=5), session=s)
        assert cons_available(b.tag_seq, session=s)["reasons"] == ["재건조 한도 초과 — 폐기"]


def test_pass_through_dry_value_in_services_module(db):  # 9.3: services.cons_available은 cons_services의 판정과 같다
    with db() as s:
        make_cons(s, dry_required=False)
        t = make_tag(s)
        assert cons_available(t.tag_seq, session=s) == cs.cons_available(t.tag_seq, session=s)


# ---------------------------------------------------------------- 불출 (7.7절 "불출")


def test_issue_ok_limit_and_self_issue(db, pop_worker):  # 7.7 불출: 노출 한도 시각 = 불출 시각 + exposure_hours, 본인 불출 표시
    b = build(db, pop_worker, cons_kw={"exposure_hours": Decimal("2.5")})
    with db() as s:
        _ready(s, b)
        i = _issue(s, b, "2")
        assert i.limit_at == NOW + timedelta(minutes=150) and i.container_no == "Q-01" and i.self_issue is True
        assert i.status == cs._sy.code("4512", "사용중", session=s) and i.pjt_no == "T-PJT" and i.unit_cd == "KG"
        j = cs.cons_issue(b.tag_seq, b.worker, b.wo_seq, "1", container_no="Q-02", crew_seq=b.crew_seq, by_worker=1, now=NOW, session=s)
        assert j.self_issue is False  # 불출한 사람 ≠ 받은 사람


def test_issue_default_exposure_from_env(db, pop_worker):  # 7.7: 노출 한도가 비면 wd.cons_exposure_hours(4)
    b = build(db, pop_worker, cons_kw={"exposure_hours": None})
    with db() as s:
        _ready(s, b)
        assert _issue(s, b).limit_at == NOW + timedelta(hours=4)


def test_issue_no_limit_without_dry(db, pop_worker):  # 7.7: 건조가 필요 없는 재료는 한도 시각·건조통이 없다
    b = build(db, pop_worker, dry=False)
    with db() as s:
        i = cs.cons_issue(b.tag_seq, b.worker, b.wo_seq, "1", crew_seq=b.crew_seq, now=NOW, session=s)
        assert i.limit_at is None and i.container_no is None


def test_issue_blocked_rules(db, pop_worker):  # 7.7 불출: 판정·수량·건조통·용접사·프로젝트
    b = build(db, pop_worker)
    with db() as s:
        with pytest.raises(Conflict) as e:  # 판정 4(건조 안 됨)
            _issue(s, b)
        assert e.value.code == "cons_unavailable" and "건조 안 됨" in e.value.message and e.value.extra["reasons"] == ["건조 안 됨"]
        _ready(s, b)
        with pytest.raises(Invalid) as e:
            _issue(s, b, "6")
        assert e.value.code == "over_qty"
        with pytest.raises(Invalid) as e:
            _issue(s, b, "0")
        assert e.value.code == "invalid_qty"
        with pytest.raises(Invalid) as e:
            _issue(s, b, "x")
        assert e.value.code == "invalid_qty"
        with pytest.raises(Invalid) as e:  # 건조가 필요한 재료는 휴대 건조통 번호★
            _issue(s, b, container_no=None)
        assert e.value.code == "container_required"
        with pytest.raises(Invalid) as e:  # 받는 사람이 등록 용접사가 아니다
            cs.cons_issue(b.tag_seq, 1, b.wo_seq, "1", container_no="Q", crew_seq=b.crew_seq, now=NOW, session=s)
        assert e.value.code == "welder_invalid"
        s.scalars(select(cs.WdWelder).where(cs.WdWelder.welder_seq == b.welder_seq)).one().status = cs._sy.code("4517", "정지", session=s)
        s.flush()
        with pytest.raises(Invalid) as e:  # 정지된 용접사
            _issue(s, b)
        assert e.value.code == "welder_invalid"


def test_issue_project_mismatch(db, pop_worker):  # 7.7 불출: 작업지시의 프로젝트·호기가 식별표와 같아야 한다
    b = build(db, pop_worker)
    with db() as s:
        _ready(s, b)
        plan = make_plan(s, "T-PLAN-W02", plant_seq=b.plant_seq, pjt_no="OTHER-PJT")
        other = make_wo(s, plan, "TW00000002", "P50", "배분", crew_seq=b.crew_seq)
        with pytest.raises(Conflict) as e:
            cs.cons_issue(b.tag_seq, b.worker, other.wo_seq, "1", container_no="Q", crew_seq=b.crew_seq, now=NOW, session=s)
        assert e.value.code == "project_mismatch"
        with pytest.raises(Invalid):
            cs.cons_issue(b.tag_seq, b.worker, 999999, "1", container_no="Q", crew_seq=b.crew_seq, now=NOW, session=s)
        with pytest.raises(NotFound):
            cs.cons_issue(999999, b.worker, b.wo_seq, "1", now=NOW, session=s)


def test_issue_crew_falls_back_to_primary_crew(db, pop_worker):  # 작업반을 안 주고 작업지시도 배분 전이면 용접사의 주 작업반
    b = build(db, pop_worker, dry=False)
    with db() as s:
        plan = make_plan(s, "T-PLAN-W03", plant_seq=b.plant_seq)
        wo = make_wo(s, plan, "TW00000003", "P50", "접수")  # 배분 전: 작업반 없음
        i = cs.cons_issue(b.tag_seq, b.worker, wo.wo_seq, "1", now=NOW, session=s)
        assert i.crew_seq == b.crew_seq


# ---------------------------------------------------------------- 반납·폐기·한도 (7.7절)


def test_return_rules(db, pop_worker):  # 7.7 반납: 반납 수량 ≤ 불출 수량 − 폐기 수량, 폐기는 사유, 한 번만
    b = build(db, pop_worker)
    with db() as s:
        _ready(s, b)
        i = _issue(s, b, "4")
        with pytest.raises(Invalid) as e:
            cs.cons_return(i.issue_seq, "3", "2", reason="x", now=NOW, session=s)
        assert e.value.code == "over_qty"
        with pytest.raises(Invalid) as e:
            cs.cons_return(i.issue_seq, "2", "1", now=NOW, session=s)  # 폐기 수량이 있으면 사유
        assert e.value.code == "reason_required"
        r = cs.cons_return(i.issue_seq, "2", "1", reason="오염", now=NOW + timedelta(hours=1), by_worker=b.worker, session=s)
        assert r.qty_returned == 2 and r.qty_scrapped == 1 and r.status == cs._sy.code("4512", "반납", session=s)
        assert r.returned_by == b.worker and r.scrap_reason == "오염" and r.redry_needed is True  # 건조가 필요한 재료의 기본
        assert cons_available(b.tag_seq, session=s)["qty"] == Decimal("3")  # 5 − 4 + 2 (폐기분은 돌아오지 않는다)
        with pytest.raises(Conflict) as e:
            cs.cons_return(i.issue_seq, "1", now=NOW, session=s)
        assert e.value.code == "already_closed"
        with pytest.raises(NotFound):
            cs.cons_return(999999, "1", now=NOW, session=s)


def test_return_redry_choice_and_zero(db, pop_worker):  # 재건조 필요는 끌 수 있다. 반납이 0(다 썼다)이면 꺼진다
    b = build(db, pop_worker)
    with db() as s:
        _ready(s, b)
        i = _issue(s, b, "1")
        assert cs.cons_return(i.issue_seq, "1", redry_needed=False, now=NOW, session=s).redry_needed is False
        j = _issue(s, b, "1")
        r = cs.cons_return(j.issue_seq, "0", now=NOW, session=s)
        assert r.redry_needed is False and r.status == cs._sy.code("4512", "반납", session=s)


def test_scrap_rules(db, pop_worker):  # 7.7 폐기: 사유 필수, 반납 0이면 상태 폐기
    b = build(db, pop_worker, dry=False)
    with db() as s:
        i = _issue(s, b, "3", container_no=None)
        with pytest.raises(Invalid) as e:
            cs.cons_scrap(i.issue_seq, None, reason="", now=NOW, session=s)
        assert e.value.code == "reason_required"
        with pytest.raises(Invalid) as e:
            cs.cons_scrap(i.issue_seq, "4", reason="x", now=NOW, session=s)
        assert e.value.code == "over_qty"
        r = cs.cons_scrap(i.issue_seq, None, reason="습기", by_worker=b.worker, now=NOW, session=s)
        assert r.qty_scrapped == 3 and r.qty_returned == 0 and r.status == cs._sy.code("4512", "폐기", session=s)
        assert cons_available(b.tag_seq, session=s)["qty"] == Decimal("2")


def test_over_limit_and_watch(db, pop_worker):  # 7.7 노출 한도: WD.WATCH가 한도초과로 바꾸고 WD-CONS-OVER (작업반 POP 띠, 반장)
    b = build(db, pop_worker)
    with db() as s:
        _ready(s, b)
        i = _issue(s, b, "2")
        iseq = i.issue_seq
        assert cs.effective_status(s, i, NOW + timedelta(hours=3)) == "사용중"
        assert cs.cons_watch(NOW + timedelta(hours=3, minutes=59), session=s) == {"checked": 0, "over": []}
        assert cs.effective_status(s, i, NOW + timedelta(hours=5)) == "한도초과"  # 저장 전에도 시각으로 읽는다
        assert cs.limit_minutes(i, NOW + timedelta(hours=3, minutes=30)) == 30
        res = cs.cons_watch(NOW + timedelta(hours=4), session=s)
        assert res == {"checked": 1, "over": [iseq]}
        assert s.get(WdConsIssue, iseq).status == cs._sy.code("4512", "한도초과", session=s)
        assert cs.cons_watch(NOW + timedelta(hours=9), session=s)["over"] == []  # 한 번만
        rule = s.scalar(select(NtRule.rule_seq).where(NtRule.rule_cd == "WD-CONS-OVER"))
        items = list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule)))
        assert any(x.recipient_crew_seq == b.crew_seq and "ER70S-2" in x.message and "노출 한도" in x.message for x in items)


def test_over_limit_return_forces_redry(db, pop_worker):  # 7.7: 한도초과 재료는 반납(재건조 필요) 또는 폐기만
    b = build(db, pop_worker)
    with db() as s:
        _ready(s, b)
        i = _issue(s, b, "2")
        r = cs.cons_return(i.issue_seq, "2", redry_needed=False, now=NOW + timedelta(hours=6), session=s)  # 한도(4시간)를 넘긴 뒤
        assert r.redry_needed is True and r.status == cs._sy.code("4512", "반납", session=s)
        k = _issue(s, b, "1", NOW + timedelta(hours=7)) if cons_available(b.tag_seq, session=s)["ok"] else None
        assert k is None  # 재건조 전이라 다시 불출할 수 없다


def test_extend_limit_needs_redry(db, pop_worker):  # 7.7: [한도 연장]은 재건조 기록이 있을 때만 사유와 함께
    b = build(db, pop_worker)
    with db() as s:
        _ready(s, b)
        i = _issue(s, b, "2")
        at = NOW + timedelta(hours=5)
        with pytest.raises(Invalid) as e:
            cs.cons_extend_limit(i.issue_seq, "", now=at, session=s)
        assert e.value.code == "reason_required"
        with pytest.raises(Conflict) as e:
            cs.cons_extend_limit(i.issue_seq, "재건조 예정", now=at, session=s)
        assert e.value.code == "redry_required"
        dry_and_store(s, b.tag_seq, NOW + timedelta(hours=8))
        r = cs.cons_extend_limit(i.issue_seq, "재건조 완료", by_worker=b.worker, now=NOW + timedelta(hours=9), session=s)
        assert r.limit_at == NOW + timedelta(hours=13) and r.limit_extend_reason == "재건조 완료" and r.limit_extended_by == b.worker
        assert cs.effective_status(s, r, NOW + timedelta(hours=9)) == "사용중"


def test_pass_check_codes(db, pop_worker):  # 7.7 패스에서 Lot 고르기: WD_CONS_NOT_ISSUED·EXPOSED·WPS_FILLER·PROJECT, 다른 작업지시는 확인 창
    b = build(db, pop_worker)
    with db() as s:
        _ready(s, b)
        i = _issue(s, b, "2")
        ok = cs.cons_pass_check(i.issue_seq, b.worker, b.wo_seq, "ER70S-2", now=NOW + timedelta(hours=1), session=s)
        assert ok == {"ok": True, "code": None, "message": "", "confirm": False}
        assert cs.cons_pass_check(None, b.worker, b.wo_seq, now=NOW, session=s)["code"] == "WD_CONS_NOT_ISSUED"
        assert cs.cons_pass_check(i.issue_seq, 1, b.wo_seq, now=NOW, session=s)["code"] == "WD_CONS_NOT_ISSUED"  # 다른 사람 몫
        assert cs.cons_pass_check(i.issue_seq, b.worker, b.wo_seq, "ER90S-B3", now=NOW, session=s)["code"] == "WD_WPS_FILLER"
        assert cs.cons_pass_check(i.issue_seq, b.worker, b.wo_seq, now=NOW + timedelta(hours=5), session=s)["code"] == "WD_CONS_EXPOSED"
        plan = make_plan(s, "T-PLAN-W04", plant_seq=b.plant_seq, pjt_no="OTHER")
        far = make_wo(s, plan, "TW00000004", "P50", "배분", crew_seq=b.crew_seq)
        assert cs.cons_pass_check(i.issue_seq, b.worker, far.wo_seq, now=NOW, session=s)["code"] == "WD_CONS_PROJECT"
        plan2 = make_plan(s, "T-PLAN-W05", plant_seq=b.plant_seq)  # 같은 프로젝트·호기의 다른 작업지시
        near = make_wo(s, plan2, "TW00000005", "P50", "배분", crew_seq=b.crew_seq)
        r = cs.cons_pass_check(i.issue_seq, b.worker, near.wo_seq, now=NOW, session=s)
        assert r["ok"] is True and r["confirm"] is True
        cs.cons_return(i.issue_seq, "2", now=NOW, session=s)  # 반납한 불출은 쓸 수 없다
        assert cs.cons_pass_check(i.issue_seq, b.worker, b.wo_seq, now=NOW, session=s)["code"] == "WD_CONS_NOT_ISSUED"


# ---------------------------------------------------------------- 건조 기록 (5.17절, 7.7절)


def test_dry_rules(db, pop_worker):  # 5.17 ①②③
    b = build(db, pop_worker)
    with db() as s:
        two = NOW - timedelta(hours=2)
        with pytest.raises(Invalid) as e:  # ② 온도가 기준(300)보다 낮다
            cs.cons_dry_record(b.tag_seq, "건조", "OV-151", 250, start_at=two, end_at=NOW, now=NOW, session=s)
        assert e.value.code == "dry_condition" and "기준 300" in e.value.message
        with pytest.raises(Invalid) as e:  # ② 시간이 기준(1시간)보다 짧다
            cs.cons_dry_record(b.tag_seq, "건조", "OV-151", 310, start_at=NOW - timedelta(minutes=30), end_at=NOW, now=NOW, session=s)
        assert e.value.code == "dry_condition" and "짧습니다" in e.value.message
        with pytest.raises(Invalid) as e:  # 건조는 시작·끝이 필요하다
            cs.cons_dry_record(b.tag_seq, "건조", "OV-151", 310, start_at=NOW, now=NOW, session=s)
        assert e.value.code == "dry_condition"
        with pytest.raises(Conflict) as e:  # 보관투입은 앞선 유효 건조가 필요하다
            cs.cons_dry_record(b.tag_seq, "보관투입", "OV-151", 150, now=NOW, session=s)
        assert e.value.code == "not_dried"
        with pytest.raises(Conflict) as e:
            cs.cons_dry_record(b.tag_seq, "꺼냄", "OV-151", 150, now=NOW, session=s)
        assert e.value.code == "not_in_oven"
        with pytest.raises(Invalid) as e:
            cs.cons_dry_record(b.tag_seq, "굽기", "OV-151", 150, now=NOW, session=s)
        assert e.value.code == "invalid_act"
        with pytest.raises(Invalid) as e:
            cs.cons_dry_record(b.tag_seq, "보관투입", "  ", 150, now=NOW, session=s)
        assert e.value.code == "oven_required"
        d, warn = cs.cons_dry_record(b.tag_seq, "건조", "OV-151", 310, start_at=two, end_at=NOW, now=NOW, by_worker=b.worker, session=s)
        assert warn is None and d.redry_count == 0 and d.qty == Decimal("5") and d.by_worker == b.worker and d.gauge_warn is False
        cs.cons_dry_record(b.tag_seq, "보관투입", "OV-151", 150, now=NOW, session=s)
        cs.cons_dry_record(b.tag_seq, "꺼냄", "OV-151", 150, now=NOW + timedelta(hours=1), session=s)
        with pytest.raises(Invalid) as e:
            cs.cons_dry_record(b.tag_seq, "보관투입", "OV-151", 150, qty="9", now=NOW, session=s)
        assert e.value.code == "invalid_qty"


def test_dry_redry_limit(db, pop_worker):  # 5.17 ③: 재건조 횟수가 기준의 한도를 넘으면 막고 폐기를 안내
    b = build(db, pop_worker)  # redry_max = 1
    with db() as s:
        for k in range(2):  # 첫 건조(redry 0)와 재건조 1회
            d, _ = cs.cons_dry_record(b.tag_seq, "건조", "OV-151", 310, start_at=NOW + timedelta(hours=3 * k),
                                      end_at=NOW + timedelta(hours=3 * k + 2), now=NOW, session=s)
            assert d.redry_count == k
        with pytest.raises(Conflict) as e:
            cs.cons_dry_record(b.tag_seq, "건조", "OV-151", 310, start_at=NOW + timedelta(hours=9), end_at=NOW + timedelta(hours=11),
                               now=NOW, session=s)
        assert e.value.code == "redry_limit" and "폐기" in e.value.message
        assert s.scalar(select(cs.func.count()).select_from(WdConsDry).where(WdConsDry.tag_seq == b.tag_seq)) == 2


def test_dry_not_required_and_unverified(db, pop_worker):  # 5.17 ①: 건조가 필요한 재료만, 대조완료 식별표만
    b = build(db, pop_worker, dry=False)
    with db() as s:
        with pytest.raises(Invalid) as e:
            cs.cons_dry_record(b.tag_seq, "건조", "OV-151", 310, start_at=NOW - timedelta(hours=2), end_at=NOW, now=NOW, session=s)
        assert e.value.code == "dry_not_required"
        make_cons(s, ITEM2)
        raw = make_tag(s, ITEM2, status="발행")
        with pytest.raises(Conflict) as e:
            cs.cons_dry_record(raw.tag_seq, "건조", "OV-151", 310, start_at=NOW - timedelta(hours=2), end_at=NOW, now=NOW, session=s)
        assert e.value.code == "cons_unavailable"
        nobase = make_tag(s, "RM-TB-213T22-3840")
        with pytest.raises(Conflict):
            cs.cons_dry_record(nobase.tag_seq, "건조", "OV-151", 310, start_at=NOW - timedelta(hours=2), end_at=NOW, now=NOW, session=s)


def test_dry_gauge_warning(db, pop_worker, monkeypatch):  # 5.17 ④: 05 gauge_valid가 거짓이면 막지 않고 경고, 기록의 교정 경고를 켠다
    b = build(db, pop_worker)
    import mes.modules.cl.services as cl

    two = NOW - timedelta(hours=2)

    def not_yet(no, d, **kw):
        raise NotImplementedError("05 gauge_valid: 아직 구현 전")

    monkeypatch.setattr(cl, "gauge_valid", not_yet)
    with db() as s:  # 05가 아직 없으면(NotImplementedError) 경고하지 않는다
        d, warn = cs.cons_dry_record(b.tag_seq, "건조", "OV-151", 310, oven_gauge_no="TM-OV-151", start_at=two, end_at=NOW, now=NOW, session=s)
        assert warn is None and d.gauge_warn is False and d.oven_gauge_no == "TM-OV-151"
    calls = []
    monkeypatch.setattr(cl, "gauge_valid", lambda no, d, **kw: calls.append((no, d)) or {"valid": False, "message": "교정 만료"})
    with db() as s:
        d, warn = cs.cons_dry_record(b.tag_seq, "보관투입", "OV-151", 150, oven_gauge_no="TM-OV-151", now=NOW, session=s)
        assert warn == "오븐 온도계 교정 만료 — 05-15" and d.gauge_warn is True and calls == [("TM-OV-151", NOW.date())]
        e, warn2 = cs.cons_dry_record(b.tag_seq, "꺼냄", "OV-151", 150, oven_gauge_no="TM-OV-151", now=NOW, session=s)
        assert warn2 is None and e.gauge_warn is False  # 꺼냄은 부르지 않는다
    monkeypatch.setattr(cl, "gauge_valid", lambda no, d, **kw: {"valid": True})
    with db() as s:
        _, warn3 = cs.cons_dry_record(b.tag_seq, "건조", "OV-151", 310, oven_gauge_no="TM-OV-151", start_at=NOW + timedelta(hours=1),
                                      end_at=NOW + timedelta(hours=3), now=NOW, session=s)
        assert warn3 is None


# ---------------------------------------------------------------- 알림·기준 (7.17절, 5.15절)


def test_unreturned_extractor(db, pop_worker, make_user):  # 7.17: 불출 시각이 어제 이전이고 사용중·한도초과인 불출을 반장에게(일일)
    from mes.modules.md.models import MdCrew
    from mes.modules.wd.jobs.cons_extractors import wd_ext_cons_unreturned

    b = build(db, pop_worker, dry=False)
    foreman = make_user("t_cons_fm", ["FOREMAN"], plant="P1")
    with db() as s:
        crew = s.get(MdCrew, b.crew_seq)
        crew.leader_worker_seq = foreman.worker_seq
        old = cs.cons_issue(b.tag_seq, b.worker, b.wo_seq, "1", crew_seq=b.crew_seq, now=NOW - timedelta(days=1, hours=2), session=s)
        cs.cons_issue(b.tag_seq, b.worker, b.wo_seq, "1", crew_seq=b.crew_seq, now=NOW, session=s)  # 오늘 불출은 대상이 아니다
        with bind_session(s):
            out = wd_ext_cons_unreturned(NOW.date())
        assert len(out) == 1 and out[0][0] == [("U", foreman.user_seq)] and out[0][3] == f"issue:{old.issue_seq}"
        assert out[0][2]["n"] == 1 and out[0][2]["crew"] == crew.crew_name
        cs.cons_return(old.issue_seq, "1", now=NOW, session=s)
        with bind_session(s):
            assert wd_ext_cons_unreturned(NOW.date()) == []


def test_validate_base_and_records(db):  # 5.15 규칙 ①(품목당 한 행)·②(건조 필요면 온도·시간) + 기록이 있는 기준 판정
    from plant_common.errors import Errors

    with db() as s:
        c = make_cons(s)
        row = {"item_seq": c.item_seq, "dia_mm": "2.4", "form": c.form, "processes": c.processes, "dry_required": True,
               "dry_temp_c": 300, "dry_hours": "1"}
        errs = Errors()
        cs.cons_validate_base(row, s, errs, "cons", 0)  # 새 행인데 같은 품목
        assert [e.field for e in errs.items] == ["item_seq"] and "이미 있습니다" in errs.items[0].message
        errs = Errors()
        cs.cons_validate_base(row, s, errs, "cons", 0, cons_seq=c.cons_seq)  # 같은 행을 고치는 것은 괜찮다
        assert not errs
        errs = Errors()
        cs.cons_validate_base({**row, "dry_temp_c": None, "dry_hours": "0", "processes": ""}, s, errs, "cons", 1, cons_seq=c.cons_seq)
        assert {e.field for e in errs.items} == {"dry_temp_c", "dry_hours", "processes"}
        assert cs.cons_has_records(s, c.cons_seq) is False
        assert cs.is_consumable_item(c.item_seq, session=s) is True
        assert cs.is_consumable_item(-1, session=s) is False
