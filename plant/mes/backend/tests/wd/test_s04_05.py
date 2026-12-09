"""04-05 용접사자격현황 화면 (MES 04 5.13절, 7.4절): 조회조건, 기준일 계산, 합계, 공장 데이터 권한, Jump."""

from __future__ import annotations

from datetime import timedelta

import pytest

from plant_common import clock

from mes import core
from mes.modules.wd import qual_services as qs
from mes.modules.md.models import MdCrewMember

from ..wo.helpers import crew_of, p1
from .helpers import add_wpq, make_welder

BASE = "/api/v1/mes/wd/04-05"
TODAY = clock.today()


@pytest.fixture()
def users(make_user):
    return {"edit": make_user("s45_edit", groups=["WELDENG"], plant="P1"), "view": make_user("s45_view", groups=["VIEWER"], plant="P1"),
            "none": make_user("s45_none", plant="P1")}


@pytest.fixture()
def scene(db, make_worker):
    a, b, c = make_worker("TS45-A", plant="P1", name="가만료"), make_worker("TS45-B", plant="P1", name="나임박", ext=True), make_worker("TS45-C", plant="P1", name="다유효")
    with db() as s:
        crew = crew_of(s, "WC150-A")
        s.add(MdCrewMember(crew_seq=crew.crew_seq, worker_seq=a, from_date=TODAY - timedelta(days=400), is_primary=True))
        out = {"plant": p1(s).plant_seq, "crew": crew.crew_seq}
        for key, wk, stamp, proc, days in (("a", a, "T-45A", "GTAW", 200), ("b", b, "T-45B", "SMAW", 170), ("c", c, "T-45C", "GTAW", 10)):
            w = make_welder(s, wk, stamp)
            add_wpq(s, w, proc, TODAY - timedelta(days=days))
            qs.qual_refresh(w.welder_seq, proc, session=s)  # 아침 배치가 한 판정
            out[key] = w.welder_seq
    return out


def rows(c, scene, **cond):
    r = c.post(f"{BASE}/query", json={"cond": {"plant_seq": scene["plant"], **cond}})
    assert r.status_code == 200, r.text
    return {x["stamp_no"]: x for x in r.json()["sheets"]["status"]["rows"] if x["stamp_no"].startswith("T-45")}, r.json()["sheets"]["status"]


def test_definition(login_as, users):  # 04 5.13 조회조건·시트 열·Jump
    d = login_as("s45_edit").get(f"{BASE}/def").json()["def"]
    assert d["name"] == "용접사자격현황" and d["cond"][0]["name"] == "plant_seq" and d["cond"][0]["required"]
    assert [f["label"] for f in d["cond"]] == ["공장", "기준일", "작업반", "프로세스", "상태", "소속", "배정된 용접사만"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "스탬프", "성명", "사번", "소속", "주 작업반", "프로세스", "상태", "마지막 사용일", "출처", "만료일", "남은 일수", "근거 WPQ", "재시험 예정일", "배정 작업지시(예정 시작)"]
    assert {j["id"]: j["target"] for j in d["jumps"]} == {"to_welder": "04-04", "to_log": "04-06"}
    assert login_as("s45_none").get(f"{BASE}/def").status_code == 403
    st = next(f for f in d["cond"] if f["name"] == "status")  # 5.13: 상태 기본값 만료임박·만료·취소(미리 채움. 비워서 조회하면 전체)
    assert st["default"] == ",".join(core.code("4503", n) for n in ("만료임박", "만료", "취소"))


def test_today_states_and_total(login_as, users, scene):  # 5.13 ①: 기준일이 오늘이면 wd_qual_state를 그대로. 첫 행 합계 = 상태별 인원
    r, sheet = rows(login_as("s45_view"), scene)
    assert {k: v["qual_state_nm"] for k, v in r.items()} == {"T-45A": "만료", "T-45B": "만료임박", "T-45C": "유효"}
    assert r["T-45A"]["crew_name"] and r["T-45B"]["cust_name"] is None and r["T-45C"]["days_left"] > 100 and r["T-45B"]["days_left"] <= 30
    assert r["T-45A"]["last_used_src_nm"] == "자격시험" and r["T-45A"]["gov_wpq_no"].startswith("WQ-T-45A")
    assert "만료" in sheet["total"]["stamp_no"]


def test_filters(login_as, users, scene):  # 5.13 조회조건: 프로세스, 상태(여럿), 소속, 작업반, 배정된 용접사만
    c = login_as("s45_view")
    assert set(rows(c, scene, process=core.code("4501", "SMAW"))[0]) == {"T-45B"}
    bad = ",".join([core.code("4503", "만료"), core.code("4503", "만료임박")])
    assert set(rows(c, scene, status=bad)[0]) == {"T-45A", "T-45B"}
    assert set(rows(c, scene, kind="external")[0]) == {"T-45B"} and "T-45B" not in rows(c, scene, kind="internal")[0]
    assert set(rows(c, scene, crew_seq=scene["crew"])[0]) == {"T-45A"}
    assert rows(c, scene, assigned_only=True)[0] == {}


def test_future_base_date_uses_chain_computation(login_as, users, scene):  # 5.13 ① 미래 날짜: 7.4절 계산("그날까지 사용이 없을 때"). 02 배정 검사의 d2와 같은 계산
    c = login_as("s45_view")
    r, _ = rows(c, scene, base_date=(TODAY + timedelta(days=30)).isoformat())
    assert r["T-45B"]["qual_state_nm"] == "만료" and r["T-45C"]["qual_state_nm"] == "유효"
    r, _ = rows(c, scene, base_date=(TODAY - timedelta(days=150)).isoformat())
    assert r["T-45A"]["qual_state_nm"] == "유효" and r["T-45C"]["qual_state_nm"] == "자격없음"  # 그날은 C의 시험일 전


def test_plant_scope_and_jumps(login_as, users, scene, make_plant, db):  # 8.3 공장 데이터 권한(읽기 공장만), Jump [용접사등록]·[연속성기록]
    from mes.modules.sy.seed.s120_groups import add_data_auth

    c = login_as("s45_view")
    tp1 = make_plant("TP1")
    with db() as s:
        add_data_auth(s, "공장", worker_seq=users["view"].worker_seq, plant_seq=tp1, read=True)
    assert c.post(f"{BASE}/query", json={"cond": {"plant_seq": scene["plant"]}}).status_code == 403
    e = login_as("s45_edit")
    row = {"welder_seq": scene["a"], "process": core.code("4501", "GTAW")}
    assert e.post(f"{BASE}/jump/to_welder", json={"rows": [row]}).json()["key"] == {"welder_seq": scene["a"]}
    cond = e.post(f"{BASE}/jump/to_log", json={"rows": [row]}).json()["cond"]
    assert cond["plant_seq"] == scene["plant"] and cond["welder_seq"] == scene["a"] and cond["process"] == row["process"]
    assert e.post(f"{BASE}/jump/to_log", json={"rows": []}).status_code == 422
