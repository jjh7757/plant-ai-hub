"""수동 연속성 기록과 승인(04 7.5절), 늦은 승인으로 사슬 잇기, 기록 정정(5.14절)."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Conflict, Forbidden, Invalid

from mes.modules.md.services import crew_members
from mes.modules.nt.models import NtItem
from mes.modules.wd import qual_services as qs
from mes.modules.wd.models import WdQualHist, WdWelder, WdWelderLog

from ..md.docs_util import principal
from ..wo.helpers import crew_of, principal as seed_principal, worker_of
from .helpers import add_wpq, make_welder, qual_file

TODAY = datetime(2027, 1, 12, 9, 0)


@pytest.fixture()
def scene(db, make_worker, make_user):
    wk = make_worker("TQ-M1", plant="P1")
    with db() as s:
        w = make_welder(s, wk, "T-M1")
        add_wpq(s, w, "GTAW", date(2026, 7, 8))  # 만료일 2027-01-08 → 2027-01-12에는 만료
        return {"worker": wk, "welder": w.welder_seq,
                "a": principal(make_user("tq_m_a", groups=["WELDENG"], plant="P1")), "b": principal(make_user("tq_m_b", groups=["WELDENG"], plant="P1"))}


def data(s, **kw):
    d = {"process": "GTAW", "used_date": date(2026, 12, 25), "place_text": "3공장 보일러 수리 현장", "supervisor": "홍감독(외주사)",
         "evidence_attach_group_seq": qual_file(s, "evidence.pdf")}
    d.update(kw)
    return d


def test_add_pending_does_not_count_and_notifies(db, scene):  # 7.5: 수동 기록은 대기로 들어가고 승인 전에는 판정에 들어가지 않는다. WD-LOG-APPROVE(용접관리)
    with db() as s, clock.freeze(TODAY):
        lg = qs.manual_log_add(scene["welder"], data(s), scene["a"], session=s)
        assert code_name(lg.approval) == "대기" and code_name(lg.src_kind) == "수동기록" and lg.entered_by == scene["a"].user_seq
        j = qs.qual_judge(scene["welder"], "GTAW", clock.today(), session=s)
        assert j["state"] == "만료" and j["expire_date"] == date(2027, 1, 8)
        assert s.scalars(select(NtItem).where(NtItem.ref_table == "wd_welder_log", NtItem.ref_seq == lg.log_seq)).first() is not None


def test_late_approval_reconnects_chain(db, scene):  # 7.5·4.3: 만료일 전 날짜의 늦은 승인은 사슬을 이어 상태가 만료에서 돌아온다. 이력 수동기록승인
    with db() as s, clock.freeze(TODAY):
        qs.qual_refresh(scene["welder"], "GTAW", session=s)  # 아침 배치가 만료로 판정해 둔 상태
        lg = qs.manual_log_add(scene["welder"], data(s), scene["a"], session=s)
        with pytest.raises(Forbidden):  # 넣은 사람과 다른 사람이 승인해야 한다
            qs.manual_log_approve(lg.log_seq, scene["a"], session=s)
        r = qs.manual_log_approve(lg.log_seq, scene["b"], session=s)
        assert code_name(lg.approval) == "승인" and lg.approved_by == scene["b"].user_seq
        assert r["state"] == "유효" and r["from_state"] == "만료" and r["expire_date"] == date(2027, 6, 25)
        h = s.scalars(select(WdQualHist).where(WdQualHist.welder_seq == scene["welder"]).order_by(WdQualHist.hist_seq.desc())).first()
        assert code_name(h.event) == "수동기록승인" and code_name(h.from_state) == "만료" and code_name(h.to_state) == "유효"
        with pytest.raises(Conflict):  # 이미 처리됨(대기가 아니다)
            qs.manual_log_approve(lg.log_seq, scene["b"], session=s)


def test_after_expiry_date_is_refused(db, scene):  # 7.5: 사용일이 그 시점의 만료일 이후면 받지 않는다("만료 뒤 사용은 연속성이 되지 않습니다 — 재시험")
    with db() as s, clock.freeze(TODAY):
        with pytest.raises(Invalid, match="만료 뒤 사용"):
            qs.manual_log_add(scene["welder"], data(s, used_date=date(2027, 1, 10)), scene["a"], session=s)


def test_manual_log_validation(db, scene):  # 7.5: 필수 항목, 사용일 ≤ 오늘, ≥ 오늘 − wd.manual_log_days(30일)
    with db() as s, clock.freeze(TODAY):
        with pytest.raises(Invalid) as e:
            qs.manual_log_add(scene["welder"], {"process": "GTAW", "used_date": date(2026, 12, 25)}, scene["a"], session=s)
        assert {x.field for x in e.value.errors} == {"place_text", "supervisor", "attach_group_seq"}
        with pytest.raises(Invalid, match="오늘보다 늦"):
            qs.manual_log_add(scene["welder"], data(s, used_date=date(2027, 1, 13)), scene["a"], session=s)
        with pytest.raises(Invalid, match="30일"):
            qs.manual_log_add(scene["welder"], data(s, used_date=date(2026, 12, 1)), scene["a"], session=s)
        with pytest.raises(Invalid):  # 그 프로세스 자격이 없다
            qs.manual_log_add(scene["welder"], data(s, process="FCAW"), scene["a"], session=s)


def test_reject_needs_reason_and_does_not_count(db, scene):  # 7.5 반려: 사유★, 판정에 들어가지 않는다
    with db() as s, clock.freeze(TODAY):
        lg = qs.manual_log_add(scene["welder"], data(s), scene["a"], session=s)
        with pytest.raises(Invalid):
            qs.manual_log_reject(lg.log_seq, " ", scene["b"], session=s)
        qs.manual_log_reject(lg.log_seq, "증빙 불충분", scene["b"], session=s)
        assert code_name(lg.approval) == "반려" and lg.reject_reason == "증빙 불충분"
        assert qs.qual_judge(scene["welder"], "GTAW", clock.today(), session=s)["state"] == "만료"
        with pytest.raises(Conflict):
            qs.manual_log_approve(lg.log_seq, scene["b"], session=s)


def test_correct_removes_from_chain(db, scene):  # 5.14 ⑤: 정정은 지우지 않고 정정 표시와 사유를 남기고 판정에서 뺀다. 이력 정정
    with db() as s, clock.freeze(TODAY):
        lg = qs.manual_log_add(scene["welder"], data(s), scene["a"], session=s)
        qs.manual_log_approve(lg.log_seq, scene["b"], session=s)
        r = qs.log_correct(lg.log_seq, "날짜 오입력", scene["b"], session=s)
        assert lg.is_corrected and lg.correct_reason == "날짜 오입력" and r["state"] == "만료"
        assert s.get(WdWelderLog, lg.log_seq) is not None
        assert code_name(s.scalars(select(WdQualHist).order_by(WdQualHist.hist_seq.desc())).first().event) == "정정"
        with pytest.raises(Conflict):
            qs.log_correct(lg.log_seq, "또", scene["b"], session=s)


def test_permissions_and_foreman_scope(db, scene, make_worker, make_user):  # 8.2: 승인은 WD.LOG.APPROVE(WELDENG), 반장은 자기 작업반 명단의 용접사만 수동 기록
    outsider = make_worker("TQ-M2", plant="P1")
    with db() as s, clock.freeze(TODAY):
        foreman = seed_principal(s, "190027")  # 박서준 WC150-A 반장
        member = next(m["worker_seq"] for m in crew_members(crew_of(s, "WC150-A").crew_seq, clock.today(), session=s)
                      if m["worker_seq"] != worker_of(s, "190027"))
        mw = make_welder(s, member, "T-M3")
        add_wpq(s, mw, "GTAW", date(2026, 7, 8))
        lg = qs.manual_log_add(mw.welder_seq, data(s), foreman, session=s)  # 자기 작업반 명단
        assert code_name(lg.approval) == "대기"
        with pytest.raises(Forbidden):  # 반장은 승인할 수 없다
            qs.manual_log_approve(lg.log_seq, foreman, session=s)
        with pytest.raises(Forbidden):  # 명단 밖 용접사
            qs.manual_log_add(scene["welder"], data(s), foreman, session=s)
        nobody = principal(make_user("tq_m_none", plant="P1"))
        with pytest.raises(Forbidden):
            qs.manual_log_add(mw.welder_seq, data(s), nobody, session=s)
        assert outsider
