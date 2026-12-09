"""`welder_check`(04 7.4절 표, 9.3절)와 송지호 견본(7.18절), 02 배정 검사와의 맞물림."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name

from mes.modules.wd import services as wd
from mes.modules.wd import qual_services as qs
from mes.modules.wo import dispatch_services as ds
from mes.modules.wo.models import WoAssign, WoAssignCheck

from ..md.docs_util import principal as principal_of
from ..wo.helpers import make_plan, make_wo, set_dispatched
from .helpers import add_log, add_wpq, make_joint, make_welder, make_wps

KEYS = {"result", "qual_no", "expire_date", "last_used_date", "message"}


def check(s, worker, proc="GTAW", wps=None, d=date(2026, 8, 1)):
    r = wd.welder_check(worker, proc, wps, d, session=s)
    assert set(r) == KEYS
    return r


def song(db, make_worker, no="TQ-SONG"):
    """송지호(W-19) 견본: 한울산업 외부직원 계약 ~2027-02-28, GTAW 2025-03-10 시험, 마지막 용접 2026-07-08(사슬은 5개월 안쪽 간격)."""
    wk = make_worker(no, plant="P1", ext=True, contract_to=date(2027, 2, 28))
    with db() as s:
        w = make_welder(s, wk, "T-W19")
        add_wpq(s, w, "GTAW", date(2025, 3, 10), wpq_no="WQ-T-W19-GT-01", rng_f="6", thk_max="8.0", od_min="25")
        for d in (date(2025, 8, 1), date(2026, 1, 15), date(2026, 7, 8)):
            add_log(s, w, "GTAW", d)
        return wk, w.welder_seq


def test_unregistered_stopped_contract_inactive(db, make_worker):  # 04 7.4 표 1·2: 미등록·정지·계약기간 밖·재직 아님 → 자격없음과 사유
    wk = make_worker("TQ-C1", plant="P1", ext=True, contract_to=date(2027, 2, 28))
    gone = make_worker("TQ-C2", plant="P1", work_status="퇴직")
    with db() as s:
        assert check(s, wk)["message"] == "용접사 미등록" and check(s, wk)["result"] == "자격없음"
        w = make_welder(s, wk, "T-C1")
        add_wpq(s, w, "GTAW", date(2026, 7, 8))
        assert check(s, wk, d=date(2026, 8, 1))["result"] == "유효"
        r = check(s, wk, d=date(2027, 3, 1))
        assert r["result"] == "자격없음" and "계약기간 밖(계약종료 2027-02-28)" in r["message"]
        w.status = qs.code("4517", "정지", session=s)
        r = check(s, wk, d=date(2026, 8, 1))
        assert r["result"] == "자격없음" and r["message"] == "용접사 정지"
        g = make_welder(s, gone, "T-C2")
        add_wpq(s, g, "GTAW", date(2026, 7, 8))
        assert "재직" in check(s, gone)["message"]
        assert check(s, wk, "XXXX")["result"] == "자격없음"


def test_states_and_messages(db, make_worker, make_user):  # 04 7.4 표 3·6: 유효·만료임박·만료·취소·자격없음과 message
    wk = make_worker("TQ-C3", plant="P1")
    with db() as s:
        w = make_welder(s, wk, "T-C3")
        p = add_wpq(s, w, "GTAW", date(2026, 7, 8))
        r = check(s, wk, d=date(2026, 8, 1))
        assert (r["result"], r["qual_no"], r["expire_date"], r["last_used_date"]) == ("유효", p.wpq_no, date(2027, 1, 8), date(2026, 7, 8))
        assert r["message"] == "GTAW 유효(만료 2027-01-08)"
        r = check(s, wk, d=date(2026, 12, 20))
        assert r["result"] == "만료임박" and "D-19" in r["message"]
        r = check(s, wk, d=date(2027, 1, 8))
        assert r["message"] == "GTAW 연속성 만료(2027-01-08, 마지막 사용 2026-07-08)" and r["result"] == "만료"
        assert check(s, wk, "SMAW")["message"] == "SMAW 자격 없음"
        qa = principal_of(make_user("tq_wc_qa", groups=["QAMGR"], plant="P1"))
        with clock.freeze(datetime(2026, 9, 1, 9, 0)):
            qs.wpq_cancel([p.wpq_seq], "품질 사유", qa, session=s)
        r = check(s, wk, d=date(2026, 9, 2))
        assert r["result"] == "취소" and "품질 사유" in r["message"] and "2026-09-01" in r["message"]


def test_future_date_assumes_no_use(db, make_worker):  # 04 7.4: d가 미래면 "그날까지 쓰지 않았을 때"의 판정(사슬은 오늘까지의 기록으로)
    wk = make_worker("TQ-C4", plant="P1")
    with db() as s:
        w = make_welder(s, wk, "T-C4")
        add_wpq(s, w, "GTAW", date(2026, 7, 8))
        assert check(s, wk, d=date(2026, 12, 1))["result"] == "유효"
        assert check(s, wk, d=date(2027, 1, 30))["result"] == "만료"


def test_wps_layer_and_range(db, make_worker):  # 04 7.4 표 4·5: WPS 층·F번호·자세 대조
    wk = make_worker("TQ-C5", plant="P1")
    with db() as s:
        w = make_welder(s, wk, "T-C5")
        add_wpq(s, w, "GTAW", date(2026, 7, 8), rng_f="6", rng_pos="1G,6G")
        add_wpq(s, w, "SMAW", date(2026, 7, 8), rng_f="4", rng_pos="1G,6G")
        w1 = make_wps(s, "WPS-TQ-1", positions="2G,6G")  # GTAW 층, 조합 F6
        d = date(2026, 8, 1)
        assert check(s, wk, "GTAW", "WPS-TQ-1", d)["result"] == "유효"
        r = check(s, wk, "SMAW", "WPS-TQ-1", d)
        assert r["result"] == "자격없음" and r["message"] == "WPS-TQ-1 Rev.1에 SMAW 층 없음"
        w2 = make_wps(s, "WPS-TQ-2", processes=("SMAW",), combos=[{"f_no": "6"}])  # SMAW 자격은 F4만
        r = check(s, wk, "SMAW", "WPS-TQ-2", d)
        assert r["result"] == "자격없음" and r["message"].startswith("자격 범위 밖: F번호 6")
        w3 = make_wps(s, "WPS-TQ-3", positions="3G,4G")  # 자세가 겹치지 않음
        r = check(s, wk, "GTAW", "WPS-TQ-3", d)
        assert r["result"] == "자격없음" and "자세" in r["message"]
        r = check(s, wk, "GTAW", "WPS-NOPE", d)
        assert r["result"] == "자격없음" and "WPS-NOPE" in r["message"]
        assert w1 and w2 and w3


def test_song_jiho_sample(db, make_worker, make_user):  # 04 7.18·4.3: 송지호 GTAW 마지막 사용 2026-07-08 → 만료 2027-01-08, 01-08 배치 만료, 01-12 welder_check = 만료
    wk, wseq = song(db, make_worker)
    with db() as s:
        for d, want in ((date(2026, 12, 8), "유효"), (date(2026, 12, 9), "만료임박"), (date(2027, 1, 7), "만료임박"), (date(2027, 1, 8), "만료")):
            assert qs.qual_judge(wseq, "GTAW", d, session=s)["state"] == want
        with clock.freeze(datetime(2027, 1, 12, 15, 31)):
            r = wd.welder_check(wk, "GTAW", None, date(2027, 1, 21), session=s)
            r2 = wd.welder_check(wk, "GTAW", None, date(2027, 1, 22), session=s)
        for x in (r, r2):
            assert x == {"result": "만료", "qual_no": "WQ-T-W19-GT-01", "expire_date": date(2027, 1, 8), "last_used_date": date(2026, 7, 8),
                         "message": "GTAW 연속성 만료(2027-01-08, 마지막 사용 2026-07-08)"}
        assert wd.welder_check(wk, "SMAW", None, date(2027, 1, 12), session=s)["result"] == "자격없음"


def test_real_welder_check_through_02_assignment(db, make_worker):  # 02 7.8 맞물림: 가짜 없이 진짜 welder_check로 wo_assign_check·wo_assign_add가 만료를 차단한다
    song_wk, _ = song(db, make_worker)
    ok = make_worker("TQ-PARK", plant="P1")
    with db() as s:
        pk = make_welder(s, ok, "T-W07")
        add_wpq(s, pk, "GTAW", date(2026, 11, 1), wpq_no="WQ-T-W07-GT-01")
        add_log(s, pk, "GTAW", date(2027, 1, 11))
        wps = make_wps(s, "WPS-TQ-GT", positions="1G,2G,5G,6G")
        wo = set_dispatched(s, make_wo(s, make_plan(s, "T-PLAN-WC"), "T0000000611", "P50", "배분"), "WC150-A",
                            start=date(2027, 1, 21), end=date(2027, 1, 22))
        make_joint(s, wps.rev, wps.combos[0], "TQ-WC-001", wo=wo)
        with clock.freeze(datetime(2027, 1, 12, 15, 31)):
            c = ds.wo_assign_check(wo.wo_seq, song_wk, "용접사", session=s)
            assert c["subject"] and c["result"] == "차단" and "GTAW 연속성 만료(2027-01-08" in c["message"]
            line = c["lines"][0]
            assert (line["process"], line["wps_no"], line["welder_result"], line["welder_result_end"]) == ("GTAW", "WPS-TQ-GT", "만료", "만료")
            chk = list(s.scalars(select(WoAssignCheck).where(WoAssignCheck.wo_seq == wo.wo_seq)))[0]
            assert chk.qual_no == "WQ-T-W19-GT-01" and chk.expire_date == date(2027, 1, 8) and chk.last_used_date == date(2026, 7, 8)
            res = ds.wo_assign_add(wo.wo_seq, song_wk, "용접사", principal_of_seed(s), session=s)
            assert res["ok"] is False and res["result"] == "차단"
            assert s.scalars(select(WoAssign).where(WoAssign.wo_seq == wo.wo_seq, WoAssign.worker_seq == song_wk)).first() is None
            res = ds.wo_assign_add(wo.wo_seq, ok, "용접사", principal_of_seed(s), session=s)
            assert res["ok"] is True and res["result"] == "허용"


def principal_of_seed(s):
    from ..wo.helpers import principal

    return principal(s, "170031")
