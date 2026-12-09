"""01-16 공정정보조회 (01 5.16절, 7.2절)."""

from __future__ import annotations

import io

from openpyxl import load_workbook
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import MdPlant, MdRouting

from .helpers import grant_plants, make_crew, make_wc, only

P = "/api/v1/mes/md/01-16"


def _q(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _p1(db):
    with db() as s:
        return s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P1")).one().plant_seq


def test_def(admin):  # 01 5.16: 탭·열(항목명 글자 그대로), 모두 읽기, Jump
    d = admin.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query"] and [t["label"] for t in d["tabs"]] == ["공정", "공정흐름유형", "워크센터"]
    assert d["tabs"][1]["left"] == ["routing"]
    sh = {s["id"]: s for s in d["sheets"]}
    vis = lambda sid: [f["label"] for f in sh[sid]["columns"] if not f.get("hidden")]  # noqa: E731
    assert vis("proc") == ["공정코드", "공정명", "공정약명", "공정검사여부", "최종공정여부(기본값)", "순서", "공정설명", "사용여부"]
    assert vis("routing") == ["유형코드", "유형명", "차수", "차수명", "사용여부"]
    assert vis("rstep") == ["순서", "공정", "공정명", "최종공정여부", "비고"]
    assert vis("wc") == ["워크센터코드", "워크센터명", "워크센터구분", "공장", "생산부서", "외주거래처", "현장창고", "1일 가용시간(분)", "사용여부",
                       "작업반 수(MES)", "작업반 없음 표시"]
    assert all(f.get("readonly") for s in d["sheets"] for f in s["columns"] if not f.get("hidden"))  # 모두 읽기
    assert [j["label"] for j in d["jumps"]] == ["작업반등록"] and all(s["editable"] is False for s in d["sheets"])
    assert [f["label"] for f in d["cond"]] == ["공장"] and d["cond"][0]["required"] is False
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {}}).status_code == 403  # 저장은 정의에도 구현에도 없다


def test_query_seed(admin, db):  # 시연 자료: 공정 P10~P90, 공정흐름유형 6개, 워크센터 10개
    s = _q(admin)
    procs = s["proc"]["rows"]
    assert [p["proc_cd"] for p in procs] == [f"P{n}0" for n in range(1, 10)]
    p90 = procs[-1]
    assert p90["proc_name"] == "도장·포장" and p90["is_last_default"] is True and p90["is_proc_insp"] is True and p90["sort_no"] == 90
    assert procs[0]["is_last_default"] is False and "마킹" in procs[0]["remark"] and procs[0]["use_yn"] is True
    routings = {(r["routing_cd"], r["routing_rev"]): r for r in s["routing"]["rows"]}
    assert set(routings) == {("HARP", "01"), ("HEADER", "01"), ("DRUM", "01"), ("MODULE", "01"), ("CWELD", "01"), ("HWELD", "01")}
    assert routings[("CWELD", "01")]["routing_name"] == "코일 원주 용접" and routings[("CWELD", "01")]["rev_name"]
    wcs = {w["wc_cd"]: w for w in s["wc"]["rows"]}
    assert len(wcs) == 10 and wcs["WC150"]["wc_name"] == "용접 1작업장" and wcs["WC150"]["wc_kind_nm"] == "사내생산"
    assert wcs["WC150"]["plant_nm"] == "본사·1공장" and wcs["WC150"]["prod_dept_nm"] == "용접팀"
    assert wcs["WC170"]["wc_kind_nm"] == "사내외주" and wcs["WC170"]["os_cust_nm"] == "한결비파괴검사(주)"
    assert wcs["WC150"]["crew_count"] == 1 and wcs["WC150"]["no_crew"] is False  # 3.6절: 모든 워크센터에 작업반이 있다
    assert wcs["WC150"]["day_capa_min"] == 0


def test_routing_steps_by_selection(admin):  # 01 5.16 탭 [공정흐름유형]: 왼쪽 선택 → 오른쪽 순서
    rows = {(r["routing_cd"]): r for r in _q(admin)["routing"]["rows"]}

    def steps(cd):
        r = admin.post(f"{P}/query", json={"cond": {}, "key": {"routing_seq": rows[cd]["routing_seq"]}, "from": "routing"})
        assert r.status_code == 200, r.text
        assert set(r.json()["sheets"]) == {"rstep"}  # 오른쪽만 준다
        return [(x["step_no"], x["proc_cd"], x["proc_name"], x["is_last"]) for x in r.json()["sheets"]["rstep"]["rows"]]

    assert steps("CWELD") == [(10, "P50", "용접", False), (20, "P70", "비파괴검사", True)]
    assert steps("HWELD") == [(10, "P50", "용접", True)]
    assert [x[1] for x in steps("DRUM")] == ["P10", "P20", "P40", "P50", "P70", "P60", "P70", "P80", "P90"]  # 같은 공정이 두 번 나올 수 있다
    assert admin.post(f"{P}/query", json={"cond": {}, "key": {"routing_seq": 999999}, "from": "routing"}).status_code == 404


def test_deleted_steps_hidden(admin, db):  # 7.8: 받은 목록에서 빠진 순서(erp_deleted)는 뺀다
    from mes.modules.md.models import MdRoutingStep

    r = [x for x in _q(admin)["routing"]["rows"] if x["routing_cd"] == "CWELD"][0]
    with db() as s:
        st = s.get(MdRoutingStep, (r["routing_seq"], 20))
        st.erp_deleted = True
    res = admin.post(f"{P}/query", json={"cond": {}, "key": {"routing_seq": r["routing_seq"]}, "from": "routing"}).json()
    assert [x["step_no"] for x in res["sheets"]["rstep"]["rows"]] == [10]


def test_workcenter_without_crew_flag(admin, db, make_plant):  # 01 5.16: 작업반이 없는 사용 중 워크센터는 표시한다
    tp1 = make_plant("TP1")
    make_wc(db, tp1, "TWC16A")
    wc_b = make_wc(db, tp1, "TWC16B")
    wc_c = make_wc(db, tp1, "TWC16C")
    make_wc(db, tp1, "TWC16D", use_yn=False)  # 사용 안 함은 표시하지 않는다
    make_crew(db, tp1, wc_b, "TC-16B")  # 작업반 있음
    make_crew(db, tp1, wc_c, "TC-16C", use_yn=False)  # 사용 중지된 작업반은 세지 않는다
    rows = {w["wc_cd"]: w for w in _q(admin, plant_seq=tp1)["wc"]["rows"]}
    assert set(rows) == {"TWC16A", "TWC16B", "TWC16C", "TWC16D"}  # 공장 조건
    assert rows["TWC16A"]["no_crew"] is True and rows["TWC16A"]["crew_count"] == 0
    assert rows["TWC16B"]["no_crew"] is False and rows["TWC16B"]["crew_count"] == 1
    assert rows["TWC16C"]["no_crew"] is True and rows["TWC16C"]["crew_count"] == 0
    assert rows["TWC16D"]["no_crew"] is False and rows["TWC16D"]["use_yn"] is False


def test_72_workcenters_by_read_plant(make_user, login_as, db, make_plant):  # 01 7.2: 워크센터는 읽기 공장의 것만
    tp1, tp2 = make_plant("TP1"), make_plant("TP2")
    make_wc(db, tp1, "TWC16E")
    make_wc(db, tp2, "TWC16F")
    u = make_user("tv16", ["VIEWER"], plant="TP1")
    grant_plants(db, u.worker_seq, r=[tp1])
    c = login_as("tv16")
    s = _q(c)
    assert [w["wc_cd"] for w in s["wc"]["rows"]] == ["TWC16E"]  # P1·TP2는 안 보인다
    assert len(s["proc"]["rows"]) == 9  # 공정은 공장이 없는 기준이다
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": tp2}}).status_code == 403
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": _p1(db)}}).status_code == 403


def test_jump_to_crew(admin, db, make_plant):  # 01 5.16 Jump [작업반등록]
    tp1 = make_plant("TP1")
    wc = make_wc(db, tp1, "TWC16G")
    r = admin.post(f"{P}/jump/to_crew", json={"rows": [{"wc_seq": wc, "plant_seq": tp1}]})
    assert r.status_code == 200 and r.json() == {"program_id": "01-03", "cond": {"plant_seq": tp1, "wc_seq": wc}}


def test_excel_and_permissions(make_user, login_as):  # 엑셀(시트 이름이 올바른지), 01 7.1: 읽기 없으면 403
    make_user("tp16", ["PRODCTL"])
    c = login_as("tp16")
    r = c.get(f"{P}/excel")
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    assert {"공정", "공정흐름유형", "워크센터"} <= set(wb.sheetnames)
    make_user("tw16", ["WORKER"])
    assert login_as("tw16").post(f"{P}/query", json={"cond": {}}).status_code == 403
    make_user("tv16x", ["VIEWER"])  # 읽기만(r): 엑셀 권한 없음
    assert login_as("tv16x").get(f"{P}/excel").status_code == 403
