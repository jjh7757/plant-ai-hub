"""05 7.16 계측기·교정 처리(`calib_services`): 등록, 교정 기록, 승인, 영향 조회·조사."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from mes.modules.cl import calib_services as cs
from mes.modules.cl.models import ClCalib, ClCalibPoint, ClOot, ClOotItem
from mes.modules.nt.models import NtItem, NtRule

from ..md.helpers import grant_plants
from .helpers import add_charge, add_use, make_attach, make_calib, make_gauge

pytestmark = pytest.mark.usefixtures("d0118")

D = date(2027, 1, 18)


def _pt(text, ref, read, tol):
    return {"point_text": text, "ref_value": ref, "read_value": read, "tolerance": tol}


# ---------------------------------------------------------------- 5.21 계측기 등록


def test_register_defaults_cycle_from_kind(db, make_plant):  # 3.4: 교정 주기를 비우면 종류의 기본값(압력계 6, 열전대 12)
    p = make_plant("TP1")
    with db() as s:
        g = make_gauge(s, p, "TG-R1", kind="압력계")
        t = make_gauge(s, p, "TG-R2", kind="열전대")
        c = make_gauge(s, p, "TG-R3", kind="압력계", cycle=3)
        assert (g.cycle_months, t.cycle_months, c.cycle_months) == (6, 12, 3)
        assert code_name(g.status, session=s) == "사용" and code_name(g.valid_state, session=s) == "미교정"  # 4.3
        assert g.calib_date is None and g.due_date is None


def test_register_duplicate_no_409(db, make_plant):  # 5.21: 계측기번호 중복
    p = make_plant("TP1")
    with db() as s:
        make_gauge(s, p, "TG-R4")
        with pytest.raises(Conflict, match="TG-R4"):
            make_gauge(s, p, "TG-R4")


def test_register_validation_422(db, make_plant):  # 5.21: 종류·측정 범위·단위·주기
    p = make_plant("TP1")
    with db() as s:
        with pytest.raises(Invalid) as e:
            cs.gauge_register(p, "TG-R5", "이름", code("5526", "사용", session=s), 10, 1, "", cycle_months=0, session=s)
        f = {x.field for x in e.value.errors}
        assert {"gauge_kind", "range_max", "unit_name", "cycle_months"} <= f
        with pytest.raises(Invalid) as e2:
            cs.gauge_register(p, "TG-R6", "이름", code("5525", "압력계", session=s), None, None, "MPa", session=s)
        assert "range_min" in {x.field for x in e2.value.errors}


def test_register_workcenter_must_be_same_plant(db, make_plant):  # 5.21 위치 워크센터는 같은 공장
    from mes.modules.md.models import MdWorkcenter

    p, p2 = make_plant("TP1"), make_plant("TP2")
    with db() as s:
        wc = MdWorkcenter(wc_cd="TWCG", wc_name="x", wc_kind=code("6010", "사내생산", session=s), plant_seq=p2, prod_dept_cd="D630",
                          day_capa_min=0, use_yn=True, erp_deleted=False)
        s.add(wc)
        s.flush()
        with pytest.raises(Invalid) as e:
            make_gauge(s, p, "TG-R7", wc_seq=wc.wc_seq)
        assert e.value.errors[0].field == "wc_seq"


def test_gauge_no_immutable_and_discarded_locked(db, make_plant):  # 5.21 규칙 ②
    p = make_plant("TP1")
    with db() as s:
        g = make_gauge(s, p, "TG-U1")
        cs.gauge_update(g.gauge_seq, gauge_no="TG-U1", gauge_name="바뀐 이름", session=s)  # 같은 번호는 통과
        assert g.gauge_name == "바뀐 이름"
        with pytest.raises(Conflict, match="계측기번호"):
            cs.gauge_update(g.gauge_seq, gauge_no="TG-U2", session=s)
        cs.gauge_set_status(g.gauge_seq, "폐기", session=s)
        with pytest.raises(Conflict, match="폐기"):
            cs.gauge_update(g.gauge_seq, gauge_name="x", session=s)
        with pytest.raises(NotFound):
            cs.gauge_update(999999, gauge_name="x", session=s)


def test_status_transitions(db, make_plant):  # 4.3: 사용 ↔ 사용중지, 교정중, 폐기는 끝
    p = make_plant("TP1")
    with db() as s:
        g = make_gauge(s, p, "TG-S1")
        cs.gauge_set_status(g.gauge_seq, "사용중지", session=s)
        with pytest.raises(Conflict):
            cs.gauge_set_status(g.gauge_seq, "사용중지", session=s)  # 이미 그 상태
        cs.gauge_set_status(g.gauge_seq, "사용", session=s)  # 재개
        cs.gauge_set_status(g.gauge_seq, "교정중", session=s)  # 교정 보냄
        assert code_name(g.status, session=s) == "교정중"
        cs.gauge_set_status(g.gauge_seq, "폐기", session=s)
        with pytest.raises(Conflict):
            cs.gauge_set_status(g.gauge_seq, "사용", session=s)
        assert cs.gauge_label(g)["qr"] == "TG-S1"


# ---------------------------------------------------------------- 5.22 교정 기록


def test_calib_due_default_and_gauge_unchanged_before_approval(db, make_plant):  # 5.22 차기 교정일 기본 = 교정일 + 주기 − 1일, 승인 전엔 계측기 그대로
    p = make_plant("TP1")
    with db() as s:
        g = make_gauge(s, p, "TG-C1", cycle=6)
        c = make_calib(s, "TG-C1", date(2026, 12, 31), approved=False)
        assert c.due_date == date(2027, 6, 29)  # 12/31 + 6개월 = 6/30(말일로 맞춤) − 1일
        assert g.calib_date is None and code_name(g.valid_state, session=s) == "미교정"
        c2 = make_calib(s, "TG-C1", date(2027, 1, 10), due=date(2027, 3, 1), approved=False)
        assert c2.due_date == date(2027, 3, 1)  # 직접 넣은 차기 교정일은 그대로


def test_calib_requires_cert_files_and_valid_dates(db, make_plant):  # 5.22 ★ 성적서번호·성적서 첨부, 교정일·차기 교정일 순서
    p = make_plant("TP1")
    with db() as s:
        g = make_gauge(s, p, "TG-C2")
        base = {"calib_date": date(2027, 1, 10), "lab_kind": code("5529", "사내", session=s), "cert_no": "C-1",
                "judge": code("5527", "합격", session=s)}
        with pytest.raises(Invalid) as e:
            cs.calib_save(g.gauge_seq, None, base, [], attach_group_seq=make_attach(s, files=0), session=s)
        assert e.value.errors[0].field == "attach_group_seq"
        with pytest.raises(Invalid) as e:
            cs.calib_save(g.gauge_seq, None, {**base, "cert_no": " ", "due_date": date(2027, 1, 1)}, [],
                          attach_group_seq=make_attach(s), session=s)
        assert {"cert_no", "due_date"} <= {x.field for x in e.value.errors}
        with pytest.raises(Invalid) as e:
            cs.calib_save(g.gauge_seq, None, {**base, "calib_date": date(2027, 2, 1)}, [], attach_group_seq=make_attach(s), session=s)
        assert e.value.errors[0].field == "calib_date"  # 오늘보다 늦다
        with pytest.raises(Invalid) as e:
            cs.calib_save(g.gauge_seq, None, {**base, "lab_kind": None, "judge": None}, [], attach_group_seq=make_attach(s), session=s)
        assert {"lab_kind", "judge"} <= {x.field for x in e.value.errors}


def test_calib_points_computed_and_pass_judge_rule(db, make_plant):  # 5.22 측정점: 오차·판정은 서버가 계산, 합격인데 측정점 불합격이면 422
    p = make_plant("TP1")
    with db() as s:
        make_gauge(s, p, "TG-C3")
        c = make_calib(s, "TG-C3", date(2027, 1, 10), approved=False, points=[_pt("0", 0, "0.01", "0.05"), _pt("5", 5, 5.2, "0.05")],
                       judge="조정후합격")
        pts = list(s.scalars(select(ClCalibPoint).where(ClCalibPoint.calib_seq == c.calib_seq).order_by(ClCalibPoint.serl)))
        assert [str(x.error_value) for x in pts] == ["0.01000", "0.20000"] and [code_name(x.judge, session=s) for x in pts] == ["합격", "불합격"]
        with pytest.raises(Invalid) as e:
            make_calib(s, "TG-C3", date(2027, 1, 11), approved=False, points=[_pt("5", 5, 5.2, "0.05")], judge="합격")
        assert e.value.errors[0].field == "judge"
        with pytest.raises(Invalid) as e:
            make_calib(s, "TG-C3", date(2027, 1, 12), approved=False, points=[_pt("5", 5, None, "0.05")])
        assert e.value.errors[0].field == "read_value"
        got = cs.calib_get(c.calib_seq, session=s)
        assert len(got["points"]) == 2 and got["files"] == 1


def test_calib_duplicate_cert_no_409_per_gauge(db, make_plant):
    p = make_plant("TP1")
    with db() as s:
        make_gauge(s, p, "TG-C4")
        make_gauge(s, p, "TG-C5")
        make_calib(s, "TG-C4", date(2027, 1, 10), cert_no="C-DUP", approved=False)
        with pytest.raises(Conflict, match="C-DUP"):
            make_calib(s, "TG-C4", date(2027, 1, 11), cert_no="C-DUP", approved=False)
        make_calib(s, "TG-C5", date(2027, 1, 11), cert_no="C-DUP", approved=False)  # 다른 계측기는 같은 번호도 된다


def test_calib_approved_is_locked_and_discarded_blocks(db, make_plant):  # 5.22 삭제(승인 전), 승인된 기록은 고칠 수 없다
    p = make_plant("TP1")
    with db() as s:
        g = make_gauge(s, p, "TG-C6")
        c = make_calib(s, "TG-C6", date(2027, 1, 10), approved=False)
        seq = c.calib_seq
        cs.calib_delete(seq, session=s)
        assert s.get(ClCalib, seq) is None
        a = make_calib(s, "TG-C6", date(2027, 1, 11))
        with pytest.raises(Conflict):
            cs.calib_delete(a.calib_seq, session=s)
        with pytest.raises(Conflict):
            cs.calib_save(None, a.calib_seq, {"calib_date": D}, [], session=s)
        with pytest.raises(Conflict):
            cs.calib_reject(a.calib_seq, "x", session=s)
        cs.gauge_set_status(g.gauge_seq, "폐기", session=s)
        with pytest.raises(Conflict, match="폐기"):
            make_calib(s, "TG-C6", date(2027, 1, 12), approved=False)


def test_calib_reject_keeps_record_with_reason(db, make_plant):  # 5.22 [반려]
    p = make_plant("TP1")
    with db() as s:
        make_gauge(s, p, "TG-C7")
        c = make_calib(s, "TG-C7", date(2027, 1, 10), approved=False)
        cs.calib_reject(c.calib_seq, "성적서 흐림", session=s)
        assert c.adjust_note.startswith("[반려] 성적서 흐림") and c.approved_by is None
        with pytest.raises(Invalid):
            cs.calib_reject(c.calib_seq, " ", session=s)


# ---------------------------------------------------------------- 7.16 승인과 계측기 반영


def test_approve_updates_gauge(db, make_plant):  # 7.16 교정 저장: 마지막 교정·교정일·차기 교정일·성적서번호·유효상태
    p = make_plant("TP1")
    with db() as s:
        g = make_gauge(s, p, "TG-A1", cycle=12)
        make_calib(s, "TG-A1", date(2027, 1, 10), cert_no="C-A1")
        assert (g.calib_date, g.due_date, g.cert_no) == (date(2027, 1, 10), date(2028, 1, 9), "C-A1")
        assert code_name(g.valid_state, session=s) == "유효" and g.last_calib_seq is not None
        g2 = make_gauge(s, p, "TG-A2", cycle=1)
        make_calib(s, "TG-A2", date(2027, 1, 10))  # 차기 2/9 → 22일 남아 30일 안이라 만료임박
        assert code_name(g2.valid_state, session=s) == "만료임박"
        g3 = make_gauge(s, p, "TG-A3", cycle=1)
        make_calib(s, "TG-A3", date(2026, 11, 1))  # 차기 2026-11-30 → 오늘 기준 만료
        assert code_name(g3.valid_state, session=s) == "만료"


def test_approve_by_entered_user_is_forbidden(db, make_plant):  # 5.22 규칙 ①: 입력한 사람 아님
    p = make_plant("TP1")
    with db() as s:
        make_gauge(s, p, "TG-A4")
        c = make_calib(s, "TG-A4", date(2027, 1, 10), approved=False, entered_by=7)
        with pytest.raises(Forbidden):
            cs.calib_approve(c.calib_seq, by=7, session=s)
        cs.calib_approve(c.calib_seq, by=8, session=s)
        with pytest.raises(Conflict):
            cs.calib_approve(c.calib_seq, by=8, session=s)  # 이미 승인


def test_approve_needs_cert_file(db, make_plant):
    from mes.modules.sy import attach_services as att

    p = make_plant("TP1")
    with db() as s:
        make_gauge(s, p, "TG-A5")
        c = make_calib(s, "TG-A5", date(2027, 1, 10), approved=False)
        att.attach_delete(c.attach_group_seq, 1, "시험", session=s)
        with pytest.raises(Invalid, match="성적서"):
            cs.calib_approve(c.calib_seq, by=9, session=s)


def test_approved_record_with_older_date_does_not_replace_last(db, make_plant):  # 7.16: 마지막 교정은 교정일이 가장 늦은 승인 기록
    p = make_plant("TP1")
    with db() as s:
        g = make_gauge(s, p, "TG-A6", cycle=12)
        make_calib(s, "TG-A6", date(2027, 1, 10), cert_no="C-NEW")
        make_calib(s, "TG-A6", date(2026, 6, 1), cert_no="C-OLD")
        assert g.cert_no == "C-NEW"


def test_calibrating_gauge_returns_to_use_on_pass(db, make_plant):  # 7.16: 교정 중에는 사용 불가, 합격 승인이면 사용
    p = make_plant("TP1")
    with db() as s:
        g = make_gauge(s, p, "TG-A7")
        cs.gauge_set_status(g.gauge_seq, "교정중", session=s)
        make_calib(s, "TG-A7", date(2027, 1, 10))
        assert code_name(g.status, session=s) == "사용"


def test_fail_judgement_stops_gauge_and_opens_oot(db, make_plant, make_user):  # 7.16 교정 이탈: 불합격이면 사용중지 + 영향 조사(조사 기간 = 앞 교정일 ~ 이번 교정일) + CL-OOT
    p = make_plant("TP1")
    qa = make_user("tqa1", ["QAMGR"])
    grant_plants(db, qa.worker_seq, r=[p])  # 알림은 그 공장을 읽을 수 있는 품질책임자에게만
    with db() as s:
        g = make_gauge(s, p, "TG-O1", cycle=12)
        make_calib(s, "TG-O1", date(2026, 6, 1))
        add_use(s, "TG-O1", date(2026, 9, 1))
        add_use(s, "TG-O1", date(2026, 5, 1), n=2)  # 앞 교정 전의 사용은 조사 기간 밖
        add_use(s, "TG-O1", date(2026, 9, 5), n=3, status="취소")  # 취소된 검사는 뺀다
        c = make_calib(s, "TG-O1", date(2027, 1, 10), judge="불합격", as_found_ok=False)
        assert code_name(g.status, session=s) == "사용중지" and code_name(g.valid_state, session=s) == "미교정"
        o = s.scalars(select(ClOot).where(ClOot.gauge_seq == g.gauge_seq)).one()
        assert o.trigger == "불합격" and (o.period_from, o.period_to) == (date(2026, 6, 1), date(2027, 1, 10)) and o.calib_seq == c.calib_seq
        assert code_name(o.status, session=s) == "조사중"
        items = list(s.scalars(select(ClOotItem).where(ClOotItem.oot_seq == o.oot_seq)))
        assert len(items) == 1 and items[0].use_date == date(2026, 9, 1) and items[0].action == "미정" and items[0].src_kind == "검사"
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "CL-OOT")).one()
        n = s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq, NtItem.recipient_user_seq == qa.user_seq)).all()
        assert len(n) == 1 and "TG-O1" in n[0].message and "1건" in n[0].message


def test_as_found_out_of_tolerance_opens_oot_even_if_adjusted_pass(db, make_plant):  # 7.16: 교정 전 판정 이탈이면 합격이어도 조사(계기 이탈), 사용은 계속
    p = make_plant("TP1")
    with db() as s:
        g = make_gauge(s, p, "TG-O2")
        make_calib(s, "TG-O2", date(2026, 7, 1))
        c = make_calib(s, "TG-O2", date(2027, 1, 10), judge="조정후합격", as_found_ok=False)
        o = s.scalars(select(ClOot).where(ClOot.calib_seq == c.calib_seq)).one()
        assert o.trigger == "이탈" and code_name(g.status, session=s) == "사용"
        assert code_name(o.status, session=s) == "영향없음" and o.finding  # 쓴 기록이 없으면 바로 영향없음


def test_first_calibration_oot_period_starts_at_registration(db, make_plant):  # 앞 교정이 없으면 등록일부터
    p = make_plant("TP1")
    with db() as s:
        g = make_gauge(s, p, "TG-O3")
        make_calib(s, "TG-O3", date(2027, 1, 10), judge="불합격", as_found_ok=False)
        o = s.scalars(select(ClOot).where(ClOot.gauge_seq == g.gauge_seq)).one()
        assert o.period_from == min(g.created_at.date(), date(2027, 1, 10)) and o.period_to == date(2027, 1, 10)


def test_due_moved_earlier_opens_expired_use_oot(db, make_plant):  # 7.16 만료 뒤 사용: 차기 교정일이 앞당겨지면 그 사이의 사용을 찾아 `만료사용`
    p = make_plant("TP1")
    with db() as s:
        g = make_gauge(s, p, "TG-O4", cycle=12)
        make_calib(s, "TG-O4", date(2026, 12, 1), cert_no="C-1")  # 차기 2027-11-30
        add_use(s, "TG-O4", date(2027, 1, 5))
        add_use(s, "TG-O4", date(2026, 12, 20), n=2)
        # 잘못 넣었던 차기 교정일을 바로잡는 새 기록(같은 교정일이 더 늦은 기록이 되도록 하루 뒤): 차기 2027-01-02
        c = make_calib(s, "TG-O4", date(2026, 12, 2), due=date(2027, 1, 2), cert_no="C-2")
        assert g.due_date == date(2027, 1, 2)
        o = s.scalars(select(ClOot).where(ClOot.gauge_seq == g.gauge_seq, ClOot.trigger == "만료사용")).one()
        assert (o.period_from, o.period_to) == (date(2027, 1, 3), date(2027, 1, 18)) and o.calib_seq == c.calib_seq
        assert [i.use_date for i in s.scalars(select(ClOotItem).where(ClOotItem.oot_seq == o.oot_seq))] == [date(2027, 1, 5)]


def test_due_moved_earlier_without_use_makes_no_oot(db, make_plant):
    p = make_plant("TP1")
    with db() as s:
        g = make_gauge(s, p, "TG-O5", cycle=12)
        make_calib(s, "TG-O5", date(2026, 12, 1), cert_no="C-1")
        make_calib(s, "TG-O5", date(2026, 12, 2), due=date(2027, 1, 2), cert_no="C-2")
        assert s.scalars(select(ClOot).where(ClOot.gauge_seq == g.gauge_seq)).first() is None


# ---------------------------------------------------------------- 5.23 영향 조회


def test_impact_reads_inspections_hydro_and_pwht(db, make_plant):  # 7.16 영향 조회: qi_insp_gauge(검사·수압) + 04 ht_charge(열처리로·기록계, 기간이 겹치는 차지)
    p = make_plant("TP1")
    with db() as s:
        make_gauge(s, p, "TG-I1", kind="열처리로")
        add_use(s, "TG-I1", date(2027, 1, 5))
        add_use(s, "TG-I1", date(2027, 1, 6), n=2, form="수압시험")
        add_use(s, "TG-I1", date(2026, 12, 31), n=3)  # 기간 밖
        add_charge(s, p, "TCH-1", "TG-I1", "TG-X", datetime(2027, 1, 7, 8), unload=datetime(2027, 1, 8, 8), items=2)  # 열처리로 번호
        add_charge(s, p, "TCH-2", "TG-X", "TG-I1", datetime(2027, 1, 9, 8), unload=datetime(2027, 1, 10, 8), items=0)  # 기록계 번호, 장입 목록 없음
        add_charge(s, p, "TCH-3", "TG-I1", "TG-X", datetime(2027, 1, 1, 8), unload=datetime(2027, 1, 2, 8))  # 기간 밖
        add_charge(s, p, "TCH-4", "TG-Z", "TG-Z", datetime(2027, 1, 7, 8))  # 다른 계측기
        rows = cs.oot_impact("TG-I1", date(2027, 1, 3), date(2027, 1, 18), session=s)
        assert [(r["src_kind"], r["use_date"].day) for r in rows] == [("검사", 5), ("수압", 6), ("PWHT", 7), ("PWHT", 7), ("PWHT", 9)]
        assert {r["charge_no"] for r in rows if r["src_kind"] == "PWHT"} == {"TCH-1", "TCH-2"}
        assert rows[0]["unit_no"] == "TU-01" and rows[0]["insp_no"].startswith("TQ-")
        with pytest.raises(Invalid):
            cs.oot_impact("TG-I1", date(2027, 1, 18), date(2027, 1, 3), session=s)


def test_last_use(db, make_plant):  # 05-15 위 시트 `마지막 사용`: 검사·수압과 04 기록 중 가장 늦은 날
    p = make_plant("TP1")
    with db() as s:
        make_gauge(s, p, "TG-I2")
        assert cs.gauge_last_use("TG-I2", session=s) is None
        add_use(s, "TG-I2", date(2027, 1, 5))
        add_charge(s, p, "TCH-5", "TG-I2", "TG-I2", datetime(2027, 1, 9, 8))
        assert cs.gauge_last_use("TG-I2", session=s) == date(2027, 1, 9)
        assert cs.gauge_last_use("TG-I2", date(2027, 1, 8), session=s) == date(2027, 1, 5)


# ---------------------------------------------------------------- 7.16 조사


def _oot_with_items(s, p, no, uses=2):
    g = make_gauge(s, p, no)
    for n in range(uses):
        add_use(s, no, date(2027, 1, 5 + n), n=n + 1)
    return g, cs.oot_create(g.gauge_seq, "만료사용", date(2027, 1, 1), D, session=s)


def test_oot_record_decides_status(db, make_plant):  # 7.16 조사: 모든 행이 정해지면 상태가 정해진다(영향없음·부적합발행·재검사)
    p = make_plant("TP1")
    with db() as s:
        _, o = _oot_with_items(s, p, "TG-T1")
        r = cs.oot_record(o.oot_seq, [{"serl": 1, "action": "영향없음"}], None, session=s)
        assert r == {"status": "조사중", "undecided": 1, "pending_followups": []}
        with pytest.raises(Invalid, match="판단 근거"):  # 마지막 행을 정하면 판단 근거가 필요하다
            cs.oot_record(o.oot_seq, [{"serl": 2, "action": "영향없음"}], " ", session=s)
    with db() as s:
        o = s.scalars(select(ClOot).order_by(ClOot.oot_seq.desc())).first()
        assert code_name(o.status, session=s) == "조사중"  # 예외로 되돌려졌다
        r = cs.oot_record(o.oot_seq, [{"serl": 1, "action": "영향없음"}, {"serl": 2, "action": "영향없음"}], "교정 오차가 허용 범위 안", session=s)
        assert r["status"] == "영향없음" and o.decided_at is not None and o.finding == "교정 오차가 허용 범위 안"
        with pytest.raises(Conflict):
            cs.oot_record(o.oot_seq, [{"serl": 1, "action": "재검사"}], "x", session=s)  # 이미 정해진 조사


def test_oot_record_status_priority_and_followup_hook(db, make_plant):  # 부적합이 하나라도 있으면 부적합발행, 재검사만 있으면 재검사. 후속 처리 등록 시 키를 남긴다
    p = make_plant("TP1")
    kept = dict(cs.OOT_FOLLOWUPS)  # 다른 모듈이 등록해 둔 후속 처리(재검사 = 검사 요청 등)는 끝나고 되돌린다
    cs.OOT_FOLLOWUPS.clear()
    try:
        with db() as s:
            _, o = _oot_with_items(s, p, "TG-T2", uses=3)
            r = cs.oot_record(o.oot_seq, [{"serl": 1, "action": "재검사"}, {"serl": 2, "action": "부적합"}, {"serl": 3, "action": "영향없음"}],
                              "재검사·부적합 필요", session=s)
            assert r["status"] == "부적합발행" and r["pending_followups"] == [1, 2]  # 후속 처리가 등록되지 않았으면 알려 준다
        cs.register_oot_followup("재검사", lambda s_, o_, it: 700 + it.serl)
        cs.register_oot_followup("부적합", lambda s_, o_, it: 800 + it.serl)
        with db() as s:
            _, o = _oot_with_items(s, p, "TG-T3", uses=2)
            r = cs.oot_record(o.oot_seq, [{"serl": 1, "action": "재검사"}, {"serl": 2, "action": "영향없음"}], "재검사만", session=s)
            assert r["status"] == "재검사" and r["pending_followups"] == []
            it = s.get(ClOotItem, (o.oot_seq, 1))
            assert (it.retest_req_seq, it.ncr_seq) == (701, None)
        with pytest.raises(ValueError):
            cs.register_oot_followup("영향없음", lambda *a: None)
    finally:
        cs.OOT_FOLLOWUPS.clear()
        cs.OOT_FOLLOWUPS.update(kept)


def test_oot_record_validation(db, make_plant):
    p = make_plant("TP1")
    with db() as s:
        _, o = _oot_with_items(s, p, "TG-T4", uses=1)
        with pytest.raises(Invalid) as e:
            cs.oot_record(o.oot_seq, [{"serl": 9, "action": "영향없음"}, {"serl": 1, "action": "무시"}], "x", session=s)
        assert [(x.row, x.field) for x in e.value.errors] == [(0, "serl"), (1, "action")]
        with pytest.raises(NotFound):
            cs.oot_record(99999, [], "x", session=s)


def test_oot_record_rows_creates_expired_use_oot_when_none(db, make_plant):  # 5.23 [조사 기록] 창: 열린 조사가 없으면 고른 행으로 새로
    p = make_plant("TP1")
    with db() as s:
        g = make_gauge(s, p, "TG-T5")
        add_use(s, "TG-T5", date(2027, 1, 5))
        rows = cs.oot_impact("TG-T5", date(2027, 1, 1), D, session=s)
        r = cs.oot_record_rows(g.gauge_seq, rows, "영향없음", "사용 당시 오차 없음", session=s)
        assert r["status"] == "영향없음"
        o = cs.oot_get(r["oot_seq"], session=s)
        assert o["trigger"] == "만료사용" and o["items"][0]["action"] == "영향없음"
        with pytest.raises(Invalid):
            cs.oot_record_rows(g.gauge_seq, [], "영향없음", "x", session=s)


def test_oot_record_rows_adds_rows_missing_from_open_oot(db, make_plant):  # 열린 조사가 있으면 거기에, 없는 행은 더한다
    p = make_plant("TP1")
    with db() as s:
        g, o = _oot_with_items(s, p, "TG-T6", uses=1)
        add_use(s, "TG-T6", date(2027, 1, 9), n=9)
        rows = cs.oot_impact("TG-T6", date(2027, 1, 1), D, session=s)
        r = cs.oot_record_rows(g.gauge_seq, rows[:1], "영향없음", "일부", session=s)
        assert r["oot_seq"] == o.oot_seq and r["undecided"] == 0
        r2 = cs.oot_get(o.oot_seq, session=s)
        assert len(r2["items"]) == 1


# ---------------------------------------------------------------- 7.18 CL.CALIB.DAILY 판정(본문)


def test_daily_states_only_for_in_use_and_changed_only(db, make_plant):  # 7.16 매일 판정: 사용 계측기만, 바뀐 것만 쓴다
    p = make_plant("TP1")
    with db() as s:
        a = make_gauge(s, p, "TG-D1", cycle=12)
        make_calib(s, "TG-D1", date(2027, 1, 10))
        stopped = make_gauge(s, p, "TG-D2", status="사용중지")
        none = make_gauge(s, p, "TG-D3")
        r = cs.calib_daily(date(2027, 1, 18), session=s)
        assert code_name(a.valid_state, session=s) == "유효" and code_name(stopped.valid_state, session=s) == "미교정"
        assert code_name(none.valid_state, session=s) == "미교정" and r["changed"] == 0
        r = cs.calib_daily(date(2027, 12, 20), session=s)  # 차기 2028-01-09까지 20일 → 만료임박
        assert code_name(a.valid_state, session=s) == "만료임박" and r["to_soon"] >= 1
        r = cs.calib_daily(date(2028, 1, 10), session=s)  # 만료
        assert code_name(a.valid_state, session=s) == "만료" and r["to_expired"] >= 1
        assert {"gauge_no": "TG-D1", "last_use": None} in r["expired_today"]
        r = cs.calib_daily(date(2028, 1, 11), session=s)  # 이미 만료라 다시 바뀌지 않는다
        assert all(e["gauge_no"] != "TG-D1" for e in r["expired_today"])


def test_daily_records_last_use_of_expired_gauge(db, make_plant):  # 7.16 오늘 만료가 된 계측기는 어제까지의 마지막 사용을 남긴다
    p = make_plant("TP1")
    with db() as s:
        make_gauge(s, p, "TG-D4", cycle=1)
        make_calib(s, "TG-D4", date(2027, 1, 1))  # 차기 2027-01-31
        add_use(s, "TG-D4", date(2027, 1, 20))
        cs.calib_daily(date(2027, 1, 18), session=s)  # 만료임박으로
        r = cs.calib_daily(date(2027, 2, 1), session=s)
        assert r["expired_today"] == [{"gauge_no": "TG-D4", "last_use": date(2027, 1, 20)}]


def test_add_months_clamps_day():
    assert cs.add_months(date(2027, 1, 31), 1) == date(2027, 2, 28) and cs.add_months(date(2027, 11, 30), 3) == date(2028, 2, 29)
    assert cs.default_due(date(2027, 1, 10), 12) == date(2028, 1, 9)
