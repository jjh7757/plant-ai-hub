"""P04-08 내 자격 POP API (04 5.8절, 9.2절 `/api/v1/pop/wd/welders/{작업자}/card`): 본인·반장 범위, 응답 항목, 외부직원."""

from __future__ import annotations

from datetime import date, timedelta

from plant_common import clock

from mes.modules.md.models import MdCrewMember

from ..wo.helpers import crew_of
from .helpers import add_log, add_wpq, make_welder

B = "/api/v1/pop/wd"
TODAY = clock.today()
FOREMAN = "190027"  # 박서준: WC150-A 반장


def setup(db, pop_worker, emp_no="TP08-1", *, ext=False):
    wk = pop_worker(emp_no, crew="WC150-A", ext=ext)
    with db() as s:
        w = make_welder(s, wk, "T-P08")
        add_wpq(s, w, "GTAW", TODAY - timedelta(days=100), rng_f="6", thk_max="8.0", od_min="25", rng_pos="1G,6G", wpq_no="WQ-T-P08-GT")
        add_wpq(s, w, "SMAW", TODAY - timedelta(days=170), wpq_no="WQ-T-P08-SM")
        for i in range(12):  # 최근 10줄만
            add_log(s, w, "GTAW", TODAY - timedelta(days=90 - i * 5), first_joint_no=f"J-{i}", wo_nos="W1")
        add_log(s, w, "GTAW", TODAY - timedelta(days=1), is_corrected=True)
        from mes.modules.wd import qual_services as qs

        for p in ("GTAW", "SMAW"):
            qs.qual_refresh(w.welder_seq, p, session=s)
    return wk


def test_login_required(pop_terminal):  # 01 7.5: POP 세션이 없으면 401
    c = pop_terminal("WC150-A")
    assert c.get(f"{B}/welders/1/card").status_code == 401 and c.get(f"{B}/welders").status_code == 401


def test_my_card(db, pop_worker, pop_login):  # 5.8: 위(성명·사번·스탬프·소속·상태) / 프로세스별 / 자격 범위 / 최근 사용 10줄
    wk = setup(db, pop_worker)
    c = pop_login("TP08-1")
    r = c.get(f"{B}/welders/{wk}/card")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["worker"]["stamp_no"] == "T-P08" and d["worker"]["emp_no"] == "TP08-1" and d["worker"]["status"] == "사용" and d["can_pick"] is False
    by = {p["process"]: p for p in d["processes"]}
    assert by["GTAW"]["state"] == "유효" and by["GTAW"]["days_left"] > 30 and by["GTAW"]["gov_wpq_no"] == "WQ-T-P08-GT"
    assert by["SMAW"]["state"] == "만료임박" and by["SMAW"]["days_left"] <= 30 and by["SMAW"]["expire_date"] and by["SMAW"]["last_used_date"]
    rng = {x["wpq_no"]: x for x in d["ranges"]}
    assert float(rng["WQ-T-P08-GT"]["thk_max_mm"]) == 8.0 and float(rng["WQ-T-P08-GT"]["od_min_mm"]) == 25.0 and rng["WQ-T-P08-GT"]["positions"] == "1G,6G"
    assert rng["WQ-T-P08-GT"]["f_nos"] == "6"
    assert len(d["recent"]) == 10 and d["recent"][0]["used_date"] > d["recent"][-1]["used_date"]  # 정정된 줄은 뺐다
    assert all(x["src_kind"] in ("용접기록", "자격시험") for x in d["recent"])


def test_others_forbidden_and_not_welder(db, pop_worker, pop_login):  # 5.8 규칙: 본인만(반장은 자기 작업반 명단의 용접사). 용접사가 아니면 404
    wk = setup(db, pop_worker)
    other = pop_worker("TP08-2", crew="WC150-A")
    c = pop_login("TP08-2")
    assert c.get(f"{B}/welders/{wk}/card").status_code == 403
    r = c.get(f"{B}/welders/{other}/card")
    assert r.status_code == 404 and r.json()["code"] == "not_welder"
    assert c.get(f"{B}/welders").json() == {"rows": [], "can_pick": False}


def test_foreman_picks_crew_welder(db, pop_worker, pop_login):  # 5.8 규칙: 반장은 자기 작업반 명단의 용접사를 고를 수 있다(읽기만)
    wk = setup(db, pop_worker)
    with db() as s:  # 명단 밖 용접사
        outsider = pop_worker("TP08-3", crew=None)
        make_welder(s, outsider, "T-P09")
        crew = crew_of(s, "WC150-A")
        assert any(m.worker_seq == wk for m in s.query(MdCrewMember).filter_by(crew_seq=crew.crew_seq))
    c = pop_login(FOREMAN)
    lst = c.get(f"{B}/welders").json()
    assert lst["can_pick"] is True and "T-P08" in [r["stamp_no"] for r in lst["rows"]] and "T-P09" not in [r["stamp_no"] for r in lst["rows"]]
    r = c.get(f"{B}/welders/{wk}/card")
    assert r.status_code == 200 and r.json()["worker"]["stamp_no"] == "T-P08" and r.json()["can_pick"] is True
    assert c.get(f"{B}/welders/{outsider}/card").status_code == 403
    assert c.post(f"{B}/welders/{wk}/card", json={}).status_code == 405  # 읽기만
