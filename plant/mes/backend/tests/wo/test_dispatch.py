"""배분·배분취소·순서 바꾸기·배분 워크센터 후보(02 7.6·7.7절). 시각은 시연 기준일 근처로 고정한다."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid

from mes.modules.md.models import MdCrew, MdCrewShift, MdWorkcenter
from mes.modules.wo import dispatch_services as ds
from mes.modules.wo.models import WoAssign, WoDispatchLog, WoProcWc, WoStatusHist

from .helpers import (
    crew_of, joints_fake, make_assign, nt_items, principal, recv, set_dispatched, status_of, wc_of, welder_fake, wo_by_no,
    worker_of,
)

NOW = datetime(2026, 12, 18, 9, 0)
HPHD = "HRS-260202-001-02-HPHD"


@pytest.fixture(autouse=True)
def frozen():
    with clock.freeze(NOW):
        yield


def _vals(s, crew_cd="WC150-A", start=date(2026, 12, 20), end=date(2026, 12, 22), shift="주간", **kw):
    c = crew_of(s, crew_cd)
    v = {"disp_wc_seq": c.wc_seq, "crew_seq": c.crew_seq, "plan_start": start, "plan_end": end,
         "plan_shift": code("2505", shift, session=s), "dispatch_note": None}
    v.update(kw)
    return v


def _logs(s, w):
    return list(s.scalars(select(WoDispatchLog).where(WoDispatchLog.wo_seq == w.wo_seq).order_by(WoDispatchLog.log_seq)))


# ---------------------------------------------------------------- 7.7 후보


def test_candidates_erp_wc_then_proc_wc(erp_call, db):  # 02 7.7: ERP 워크센터 → ERP 등록 → wo_proc_wc(시연 0005 → WC151)
    recv(erp_call, "T00000005", item_no=HPHD, routing_cd="HWELD", is_last_proc=True, plan_no="T-PLN-0003")
    with db() as s:
        c = ds.wo_candidates(wo_by_no(s, "T00000005").wo_seq, session=s)
        assert [x["wc_cd"] for x in c][:2] == ["WC150", "WC151"]
        assert c[0]["is_erp_wc"] and c[0]["crews"] == [crew_of(s, "WC150-A").crew_seq]
        assert not c[1]["is_erp_reg"] and c[1]["crews"] == [crew_of(s, "WC151-A").crew_seq]


def test_candidates_filtered(erp_call, db):  # 02 7.7 거르기: 같은 구분, 사용 중 작업반 하나 이상
    recv(erp_call, "T00000001")
    with db() as s:
        w = wo_by_no(s, "T00000001")
        wc170, p50 = wc_of(s, "WC170"), w.proc_seq
        bare = MdWorkcenter(wc_cd="TWC1", wc_name="시험 작업장", wc_kind=wc_of(s, "WC150").wc_kind, plant_seq=w.plant_seq,
                            prod_dept_cd="T900", use_yn=True)
        s.add(bare)
        s.flush()
        s.add(WoProcWc(plant_seq=w.plant_seq, proc_seq=p50, wc_seq=wc170.wc_seq, is_erp=False, sort_no=900, use_yn=True, reason="T"))
        s.add(WoProcWc(plant_seq=w.plant_seq, proc_seq=p50, wc_seq=bare.wc_seq, is_erp=False, sort_no=901, use_yn=True, reason="T"))
        s.flush()
        cds = [x["wc_cd"] for x in ds.wo_candidates(w.wo_seq, session=s)]
        assert "WC170" not in cds and "TWC1" not in cds and cds[0] == "WC150"


# ---------------------------------------------------------------- 7.6 배분


def test_dispatch_two_in_plan_order(erp_call, db):  # 02 7.6: 접수 → 배분, 순서는 생산계획번호 차례로 작업반 끝, 이력·알림
    recv(erp_call, "T00000003", plan_no="T-PLN-0002")
    recv(erp_call, "T00000001", plan_no="T-PLN-0001")
    with db() as s:
        a, b = wo_by_no(s, "T00000001"), wo_by_no(s, "T00000003")
        crew = crew_of(s, "WC150-A")
        base = max([w.sort_no or 0 for w in s.scalars(select(type(a)).where(type(a).crew_seq == crew.crew_seq))] + [0])
        r = ds.wo_dispatch([b.wo_seq, a.wo_seq], _vals(s, dispatch_note="메모"), None, principal(s, "170031"), session=s)
        assert r["dispatched"] == 2 and r["changed"] == 0
        assert (a.sort_no, b.sort_no) == (base + 10, base + 20)
        assert code_name(a.status) == "배분" and a.dispatched_at == NOW and a.dispatch_note == "메모"
        lg = _logs(s, a)[0]
        assert code_name(lg.act) == "배분" and lg.crew_after == crew.crew_seq and lg.wc_before is None
        h = s.scalars(select(WoStatusHist).where(WoStatusHist.wo_seq == a.wo_seq).order_by(WoStatusHist.hist_seq.desc())).first()
        assert code_name(h.event_kind) == "배분" and h.src_kind == "관리화면" and h.user_seq == principal(s, "170031").user_seq
        assert any(i.recipient_crew_seq == crew.crew_seq for i in nt_items(s, "WO-DISPATCHED"))


def test_dispatch_rejections(erp_call, db):  # 02 7.6 필수·후보·작업반·예정일
    recv(erp_call, "T00000001")
    with db() as s:
        w, u = wo_by_no(s, "T00000001"), principal(s)
        with pytest.raises(Invalid, match="작업반"):
            ds.wo_dispatch([w.wo_seq], _vals(s, crew_seq=None), None, u, session=s)
        with pytest.raises(Invalid, match="배분 후보"):
            ds.wo_dispatch([w.wo_seq], _vals(s, "WC170-A"), None, u, session=s)
        with pytest.raises(Invalid, match="사용 중 작업반"):
            ds.wo_dispatch([w.wo_seq], _vals(s, disp_wc_seq=wc_of(s, "WC150").wc_seq, crew_seq=crew_of(s, "WC151-A").crew_seq),
                           None, u, session=s)
        with pytest.raises(Invalid, match="늦습니다"):
            ds.wo_dispatch([w.wo_seq], _vals(s, start=date(2026, 12, 23), end=date(2026, 12, 22)), None, u, session=s)
        c = crew_of(s, "WC150-A")
        s.add(MdCrewShift(crew_seq=c.crew_seq, from_date=date(2027, 2, 1), to_date=date(2027, 2, 5),
                          pattern=code("1507", "휴무", session=s), reason="시험"))
        s.flush()
        with pytest.raises(Invalid, match="조업이 하루도 없습니다"):
            ds.wo_dispatch([w.wo_seq], _vals(s, start=date(2027, 2, 2), end=date(2027, 2, 4)), None, u, session=s)
        set_dispatched(s, w, status="공정완료")
        with pytest.raises(Conflict):
            ds.wo_dispatch([w.wo_seq], _vals(s), None, u, session=s)


def test_dispatch_warnings(erp_call, db):  # 02 7.6 경고: 납기·야간 조업·겹침·지난 시작·앞 공정·용접사 미배정 — 막지 않는다
    recv(erp_call, "T00000001", due_date="2026-12-21")
    recv(erp_call, "T00000002", proc_cd="P70", step_no=20, is_last_proc=True, wc_cd="WC170")
    recv(erp_call, "T00000009", plan_no="T-PLN-0009")
    with db() as s:
        a, b, o = wo_by_no(s, "T00000001"), wo_by_no(s, "T00000002"), wo_by_no(s, "T00000009")
        u = principal(s)
        ds.wo_dispatch([o.wo_seq], _vals(s, start=date(2026, 12, 21), end=date(2026, 12, 25)), None, u, session=s)
        r = ds.wo_dispatch([a.wo_seq], _vals(s, start=date(2026, 12, 17), end=date(2026, 12, 22), shift="야간"), None, u, session=s)
        text = " / ".join(r["warnings"])
        assert "납기일(2026-12-21)보다 늦음" in text and "오늘보다 이릅니다" in text and "T00000009" in text
        assert "용접사 미배정" in text and code_name(a.status) == "배분"
        assert "야간 조업 없음" in text  # WC150-A는 01-18부터 2교대지만 01-17은 1교대
        r2 = ds.wo_dispatch([b.wo_seq], _vals(s, "WC170-A", start=date(2026, 12, 16), end=date(2026, 12, 20)), None, u, session=s)
        assert any("앞 공정 T00000001" in x for x in r2["warnings"]) and not any("용접사" in x for x in r2["warnings"])


def test_dispatch_change_needs_reason_and_logs(erp_call, db):  # 02 7.6 배분변경: 사유 필수, 이력(변경), 바뀐 것 없으면 건너뜀
    recv(erp_call, "T00000001")
    with db() as s:
        w, u = wo_by_no(s, "T00000001"), principal(s)
        ds.wo_dispatch([w.wo_seq], _vals(s), None, u, session=s)
        assert ds.wo_dispatch([w.wo_seq], _vals(s), None, u, session=s)["unchanged"] == 1
        with pytest.raises(Invalid, match="사유"):
            ds.wo_dispatch([w.wo_seq], _vals(s, end=date(2026, 12, 26)), None, u, session=s)
        r = ds.wo_dispatch([w.wo_seq], _vals(s, end=date(2026, 12, 26)), "재검사 RT를 이 작업지시에서", u, session=s)
        assert r["changed"] == 1
        lg = _logs(s, w)[-1]
        assert code_name(lg.act) == "변경" and lg.end_before == date(2026, 12, 22) and lg.end_after == date(2026, 12, 26)
        assert lg.reason == "재검사 RT를 이 작업지시에서"
        events = [code_name(h.event_kind) for h in s.scalars(select(WoStatusHist).where(WoStatusHist.wo_seq == w.wo_seq))]
        assert events[-1] == "배분변경"
        assert ds.wo_dispatch([w.wo_seq], _vals(s, end=date(2026, 12, 26), dispatch_note="메모만"), None, u, session=s)["changed"] == 1


def test_progress_wc_change_blocked_crew_change_warns(erp_call, db):  # 02 7.6 진행: 워크센터 바꿈 막음, 같은 워크센터 다른 반은 경고
    recv(erp_call, "T00000005", item_no=HPHD, routing_cd="HWELD", is_last_proc=True, plan_no="T-PLN-0003")
    with db() as s:
        w, u = wo_by_no(s, "T00000005"), principal(s)
        set_dispatched(s, w, status="진행")
        with pytest.raises(Conflict, match="진행 중"):
            ds.wo_dispatch([w.wo_seq], _vals(s, "WC151-A"), "이동", u, session=s)
        c = crew_of(s, "WC150-A")
        b = MdCrew(plant_seq=c.plant_seq, wc_seq=c.wc_seq, crew_cd="TWC150-B", crew_name="시험 B반",
                   input_kind=c.input_kind, output_kind=c.output_kind, sort_order=99, use_yn=True)
        s.add(b)
        s.flush()
        r = ds.wo_dispatch([w.wo_seq], _vals(s, "TWC150-B"), "반 이동", u, session=s)
        assert any("열린 작업은 POP에서 먼저 종료" in x for x in r["warnings"]) and code_name(w.status) == "진행"


def test_dispatch_notifies_old_crew_on_crew_change(erp_call, db):  # 02 7.12 WO-DISPATCHED: 새 작업반 + 옛 작업반('다른 반으로 옮김')에 각각
    recv(erp_call, "T00000001")
    with db() as s:
        w, u = wo_by_no(s, "T00000001"), principal(s)
        c = crew_of(s, "WC150-A")
        b = MdCrew(plant_seq=c.plant_seq, wc_seq=c.wc_seq, crew_cd="TWC150-C", crew_name="시험 C반",
                   input_kind=c.input_kind, output_kind=c.output_kind, sort_order=98, use_yn=True)
        s.add(b)
        s.flush()
        ds.wo_dispatch([w.wo_seq], _vals(s), None, u, session=s)
        ds.wo_dispatch([w.wo_seq], _vals(s, "TWC150-C"), "반 이동", u, session=s)
        items = [i for i in nt_items(s, "WO-DISPATCHED") if i.ref_seq == w.wo_seq and i.recipient_crew_seq]
        old = [i.message for i in items if i.recipient_crew_seq == c.crew_seq]
        new = [i.message for i in items if i.recipient_crew_seq == b.crew_seq]
        assert len(old) == 2 and "다른 반으로 옮김" in old[-1] and "다른 반으로 옮김" not in old[0]  # 처음 배분 + 옮김
        assert len(new) == 1 and "다른 반으로 옮김" not in new[0]
        assert old[-1].startswith(f"{w.erp_wo_no} ") and " 다른 반으로 옮김 " in old[-1] and " 배분변경 " in new[0]  # {action} 자리


def test_dispatch_recheck_welders_on_date_change(erp_call, db, monkeypatch):  # 02 7.6 재검사: 일정변경 → 차단이면 자격만료
    joints_fake(monkeypatch)
    recv(erp_call, "T00000001")
    with db() as s:
        w, u = wo_by_no(s, "T00000001"), principal(s)
        wk = worker_of(s, "190027")
        ds.wo_dispatch([w.wo_seq], _vals(s), None, u, session=s)
        make_assign(s, w, wk)
    welder_fake(monkeypatch, {(wk, "GTAW"): lambda d: "만료" if d >= date(2027, 1, 1) else "유효"})
    with db() as s:
        w, u = wo_by_no(s, "T00000001"), principal(s)
        r = ds.wo_dispatch([w.wo_seq], _vals(s, start=date(2027, 1, 2), end=date(2027, 1, 3)), "일정 이동", u, session=s)
        a = s.scalars(select(WoAssign).where(WoAssign.wo_seq == w.wo_seq)).one()
        assert code_name(a.assign_status) == "자격만료" and any("자격 차단" in x for x in r["warnings"])
        assert len(nt_items(s, "WO-ASSIGN-BLOCKED")) >= 1


def test_dispatch_cancel(erp_call, db, make_worker):  # 02 7.6 배분취소: 배분만, 사유 필수, 배분 칸·배정 비움, 접수
    wk = make_worker("TWO-DC1")
    recv(erp_call, "T00000001")
    with db() as s:
        w, u = wo_by_no(s, "T00000001"), principal(s)
        ds.wo_dispatch([w.wo_seq], _vals(s), None, u, session=s)
        make_assign(s, w, wk)
        with pytest.raises(Invalid, match="사유"):
            ds.wo_dispatch_cancel(w.wo_seq, " ", u, session=s)
        assert ds.wo_dispatch_cancel(w.wo_seq, "계획 변경", u, session=s) == {"released": 1}
        assert code_name(w.status) == "접수" and w.crew_seq is None and w.sort_no is None and w.plan_start is None
        lg = _logs(s, w)[-1]
        assert code_name(lg.act) == "배분취소" and lg.crew_before is not None and lg.crew_after is None
        msgs = [i.message for i in nt_items(s, "WO-DISPATCHED") if i.ref_seq == w.wo_seq]  # 02 7.12 줄 틀 {action}
        assert " 배분 " in msgs[0] and " 배분취소 " in msgs[-1] and " 배분 " not in msgs[-1]
        set_dispatched(s, w, status="진행")
        with pytest.raises(Conflict):
            ds.wo_dispatch_cancel(w.wo_seq, "계획 변경", u, session=s)


def test_resequence(erp_call, db):  # 02 7.6 순서 바꾸기: 전체 순서, 간격 다시 매김, 순서변경 이력, 반장 범위
    for i in range(1, 4):
        recv(erp_call, f"T0000002{i}", plan_no=f"T-PLN-002{i}")
    with db() as s:
        ws = [wo_by_no(s, f"T0000002{i}") for i in range(1, 4)]
        crew = crew_of(s, "WC151-A")
        for i, w in enumerate(ws):
            set_dispatched(s, w, "WC151-A", sort_no=(i + 1) * 7)
        u = principal(s)
        with pytest.raises(Invalid, match="빠진 것"):
            ds.wo_resequence(crew.crew_seq, [ws[0].wo_seq, ws[1].wo_seq], u, session=s)
        r = ds.wo_resequence(crew.crew_seq, [w.wo_seq for w in reversed(ws)], u, session=s)
        assert r["changed"] == 3 and [w.sort_no for w in ws] == [30, 20, 10]
        assert code_name(_logs(s, ws[0])[-1].act) == "순서변경"
        with pytest.raises(Forbidden):  # 박서준은 WC150-A 반장이다
            ds.wo_resequence(crew.crew_seq, [w.wo_seq for w in ws], principal(s, "190027"), session=s)
        assert status_of(s, "T00000021") == "배분"
