"""자격 상태 표시(04 4.3절): 정지·계약기간 밖·재직 아님이면 04-05·P04-08·03 작업자 창 모두 `자격없음`(`welder_check`와 같은 판정)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from plant_common import clock

from mes.modules.md.models import MdWorker
from mes.modules.pp.pop._common import welder_info
from mes.modules.wd import qual_services as qs

from ..wo.helpers import p1
from .helpers import add_wpq, make_welder

BASE = "/api/v1/mes/wd/04-05"
POP = "/api/v1/pop/wd"
TODAY = clock.today()


def test_qual_display_matches_welder_check(db, make_worker):  # 정지·계약기간 밖 용접사는 표시도 자격없음, 정상은 qual_judge 그대로
    ok = make_worker("TQD-1", plant="P1")
    stopped = make_worker("TQD-2", plant="P1")
    gone = make_worker("TQD-3", plant="P1", ext=True, contract_to=TODAY - timedelta(days=1))
    with db() as s:
        seqs = {}
        for key, wk, stamp in (("ok", ok, "T-QD1"), ("stop", stopped, "T-QD2"), ("gone", gone, "T-QD3")):
            w = make_welder(s, wk, stamp)
            add_wpq(s, w, "GTAW", TODAY - timedelta(days=20))
            seqs[key] = (w, wk)
        seqs["stop"][0].status = qs.code("4517", "정지", session=s)
        for key, expect in (("ok", "유효"), ("stop", "자격없음"), ("gone", "자격없음")):
            w, wk = seqs[key]
            d = qs.qual_display(w.welder_seq, "GTAW", TODAY, session=s)
            assert d["state"] == expect
            assert qs.qual_judge(w.welder_seq, "GTAW", TODAY, session=s)["state"] == "유효"  # 판정 자체는 그대로(표시만 다르다)
            assert (d["blocked"] is None) == (expect == "유효")
            assert (qs.welder_check_impl(wk, "GTAW", None, TODAY, session=s)["result"] == "자격없음") == (expect == "자격없음")
        assert "정지" in qs.qual_display(seqs["stop"][0].welder_seq, "GTAW", TODAY, session=s)["blocked"]
        assert "계약기간 밖" in qs.qual_display(seqs["gone"][0].welder_seq, "GTAW", TODAY, session=s)["blocked"]


@pytest.fixture()
def users(make_user):
    return {"view": make_user("tqd_view", groups=["VIEWER"], plant="P1")}


def test_s04_05_and_03_info(db, make_worker, login_as, users):  # 04-05 상태 열과 03 작업자 창의 `welder_info`
    stopped = make_worker("TQD-5", plant="P1")
    gone = make_worker("TQD-6", plant="P1", ext=True, contract_to=TODAY - timedelta(days=1))
    with db() as s:
        plant = p1(s).plant_seq
        for wk, stamp in ((stopped, "T-QD5"), (gone, "T-QD6")):
            w = make_welder(s, wk, stamp)
            add_wpq(s, w, "GTAW", TODAY - timedelta(days=20))
            qs.qual_refresh(w.welder_seq, "GTAW", session=s)  # 아침 배치는 `유효`로 판정해 둔다
            if wk == stopped:
                w.status = qs.code("4517", "정지", session=s)
    r = login_as("tqd_view").post(f"{BASE}/query", json={"cond": {"plant_seq": plant}})
    assert r.status_code == 200, r.text
    got = {x["stamp_no"]: x["qual_state_nm"] for x in r.json()["sheets"]["status"]["rows"] if x["stamp_no"].startswith("T-QD")}
    assert got == {"T-QD5": "자격없음", "T-QD6": "자격없음"}
    with db() as s:
        for wk in (stopped, gone):
            assert [q["state_name"] for q in welder_info(wk, s)["quals"]] == ["자격없음"]


def test_pop_card_stopped(db, pop_worker, pop_login):  # P04-08 내 자격: 정지된 용접사는 프로세스 상태가 자격없음
    wk = pop_worker("TQD-P1", crew="WC150-A")
    with db() as s:
        w = make_welder(s, wk, "T-QDP")
        add_wpq(s, w, "GTAW", TODAY - timedelta(days=20))
        w.status = qs.code("4517", "정지", session=s)
    c = pop_login("TQD-P1")
    d = c.get(f"{POP}/welders/{wk}/card").json()
    assert [p["state"] for p in d["processes"]] == ["자격없음"]
