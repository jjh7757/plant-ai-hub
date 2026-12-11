"""01-18 조직·거래처·창고조회 (01 5.18절, 7.2절)."""

from __future__ import annotations

import io

from openpyxl import load_workbook
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import MdPlant, MdWh

from .helpers import grant_plants, make_crew, make_term, make_wc, only

P = "/api/v1/mes/md/01-18"


def _q(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _p1(db):
    with db() as s:
        return s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P1")).one().plant_seq


def test_def(admin):  # 01 5.18: 탭·열(항목명 글자 그대로), 모두 읽기
    d = admin.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query"] and [t["label"] for t in d["tabs"]] == ["공장", "부서", "사원", "거래처", "창고"]
    assert [f["label"] for f in d["cond"]] == ["공장"]
    sh = {s["id"]: s for s in d["sheets"]}
    vis = lambda sid: [f["label"] for f in sh[sid]["columns"] if not f.get("hidden")]  # noqa: E731
    assert vis("plant")[:9] == ["사업단위코드", "공장명", "사용여부", "공장 약호", "POP 사용", "작업반 수", "단말 수", "최종 수신일시", "비고"]
    assert vis("dept") == ["부서코드", "부서명", "상위부서", "사업단위", "사용여부"]
    assert vis("worker") == ["사번", "성명", "공장", "부서", "근무부서", "직무", "고용형태", "내/외부사원유형", "소속업체", "재직구분", "계약시작일",
                             "계약종료일", "최종 수신일시"]
    assert vis("cust") == ["거래처코드", "거래처명", "사업자번호", "거래처분류", "거래처종류", "거래상태"]
    assert vis("wh") == ["창고코드", "창고명", "공장", "창고종류", "외주거래처", "사용여부"]
    assert all(f.get("readonly") for s in d["sheets"] for f in s["columns"] if not f.get("hidden"))
    assert "email" not in {f["name"] for s in d["sheets"] for f in s["columns"]}  # 이메일은 보이지 않는다
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {}}).status_code == 403


def test_query_seed(admin):  # 시연 자료: 공장 3, 부서 21, 사원 12, 거래처 3, 창고(공장마다 자재·제품·불량 + 외주처창고)
    s = _q(admin)
    plants = {r["biz_unit_cd"]: r for r in s["plant"]["rows"]}
    assert set(plants) == {"P1", "P2", "P3"} and plants["P1"]["crew_count"] == 10 and plants["P1"]["pop_use_yn"] is True
    depts = {r["dept_cd"]: r for r in s["dept"]["rows"]}
    assert len(depts) == 21 and depts["D630"]["dept_name"] == "용접팀" and depts["D630"]["up_dept_nm"] == "생산본부"
    assert depts["D630"]["biz_unit_nm"] == "P1 본사·1공장" and depts["D100"]["up_dept_nm"] is None
    assert depts["D200"]["biz_unit_nm"] == "S1"  # 서울사무소는 공장이 아니라 코드만 보인다
    workers = {r["emp_no"]: r for r in s["worker"]["rows"]}
    assert len(workers) == 12
    w = workers["X250031"]
    assert (w["worker_name"], w["plant_nm"], w["dept_nm"], w["job_nm"], w["employ_type_nm"], w["emp_kind_nm"], w["cust_nm"],
            w["work_status_nm"], w["contract_from"], w["contract_to"]) == (
        "송지호", "본사·1공장", "용접팀", "용접", "소속외근로자", "외부사원", "한울산업(주)", "재직", "2025-04-01", "2027-03-31")
    assert workers["190027"]["contract_from"] is None and w["erp_changed_at"]
    custs = {r["cust_cd"]: r for r in s["cust"]["rows"]}
    assert set(custs) == {"C00002", "C00004", "C00006"}
    c = custs["C00004"]
    assert c["cust_name"] == "한결비파괴검사(주)" and c["cust_class_nm"] == "검사용역" and c["cust_kinds_nm"] == "외주처"
    assert custs["C00002"]["cust_kinds_nm"] == "구매처, 외주처" and c["trade_status_nm"] and len(c["biz_reg_no"]) == 10
    whs = {r["wh_cd"]: r for r in s["wh"]["rows"]}
    assert whs["P1-OS01"]["os_cust_nm"] == "대성정밀(주)" and whs["P1-OS01"]["wh_type_nm"] == "외주처창고"
    assert {w_["plant_nm"] for w_ in whs.values()} == {"본사·1공장", "2공장", "3공장"}


def test_plant_cond_narrows(admin, db):  # 조회조건 공장: 공장·사원·창고 탭을 좁힌다
    p1 = _p1(db)
    s = _q(admin, plant_seq=p1)
    assert [r["biz_unit_cd"] for r in s["plant"]["rows"]] == ["P1"]
    assert {r["plant_nm"] for r in s["worker"]["rows"]} == {"본사·1공장"} and {r["plant_nm"] for r in s["wh"]["rows"]} == {"본사·1공장"}
    assert len(s["dept"]["rows"]) == 21 and len(s["cust"]["rows"]) == 3  # 부서·거래처는 공장이 없다
    with db() as s_:
        p2 = s_.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P2")).one().plant_seq
    assert _q(admin, plant_seq=p2)["worker"]["rows"] == []


def test_72_scope(make_user, login_as, db, make_plant, make_worker):  # 01 7.2: 사원 탭은 데이터 권한의 공장 안에서만 보인다
    tp1, tp2 = make_plant("TP1"), make_plant("TP2")
    make_worker("TW1801", plant="TP1", name="일공장사람")
    make_worker("TW1802", plant="TP2", name="이공장사람")
    make_worker("TW1803", plant=None, name="공장없는사람")
    with db() as s:
        s.add(MdWh(wh_cd="TWH18A", wh_name="시험창고A", plant_seq=tp1, wh_type=code("1111", "자재창고", session=s), use_yn=True,
                   erp_deleted=False))
        s.add(MdWh(wh_cd="TWH18B", wh_name="시험창고B", plant_seq=tp2, wh_type=code("1111", "자재창고", session=s), use_yn=True,
                   erp_deleted=False))
    u = make_user("tv18", ["VIEWER"], plant="TP1")
    grant_plants(db, u.worker_seq, r=[tp1])
    c = login_as("tv18")
    s = _q(c)
    assert [r["biz_unit_cd"] for r in s["plant"]["rows"]] == ["TP1"]
    emps = {r["emp_no"] for r in s["worker"]["rows"]}
    assert "TW1801" in emps and "Ttv18" in emps and not ({"TW1802", "TW1803", "190027"} & emps)
    assert [r["wh_cd"] for r in s["wh"]["rows"]] == ["TWH18A"]
    assert len(s["dept"]["rows"]) >= 21 and len(s["cust"]["rows"]) >= 3  # 공장이 없는 기준은 거르지 않는다
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": tp2}}).status_code == 403
    grant_plants(db, u.worker_seq, r=[tp2])  # 읽기 공장을 늘리면 보인다
    assert {"TW1802"} <= {r["emp_no"] for r in _q(c)["worker"]["rows"]}


def test_plant_tab_same_as_01_02(admin, db, make_plant):  # 01 5.18 탭 [공장]: 01-02와 같은 열(작업반 수·단말 수 포함)
    tp1 = make_plant("TP1")
    k = make_crew(db, tp1, make_wc(db, tp1, "TWC18"), "TC-18")
    make_term(db, tp1, k, "POP-TP1-981")
    r = [x for x in _q(admin)["plant"]["rows"] if x["biz_unit_cd"] == "TP1"][0]
    assert r["crew_count"] == 1 and r["term_count"] == 1 and r["plant_abbr"] == "TP1"
    o = admin.post("/api/v1/mes/md/01-02/query", json={"cond": {}}).json()["sheets"]["plant"]["rows"]
    assert [x for x in o if x["biz_unit_cd"] == "TP1"][0] == r


def test_excel_and_permissions(make_user, login_as):
    make_user("tp18", ["PRODCTL"])
    r = login_as("tp18").get(f"{P}/excel")
    assert r.status_code == 200
    names = set(load_workbook(io.BytesIO(r.content)).sheetnames)
    assert {"공장", "부서", "사원", "거래처", "창고"} <= names
    make_user("tw18", ["WORKER"])
    assert login_as("tw18").post(f"{P}/query", json={"cond": {}}).status_code == 403
