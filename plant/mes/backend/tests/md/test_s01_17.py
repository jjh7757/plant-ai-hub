"""01-17 품질정보조회 (01 5.17절)."""

from __future__ import annotations

import io
from decimal import Decimal

from openpyxl import load_workbook
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import MdDefectType, MdInspItem, MdProc, MdProcInspItem

P = "/api/v1/mes/md/01-17"


def _q(c, key=None, from_=None):
    body = {"cond": {}}
    if key:
        body.update(key=key, **{"from": from_})
    r = c.post(f"{P}/query", json=body)
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def test_def(admin):  # 01 5.17: 탭·열(항목명 글자 그대로), 모두 읽기
    d = admin.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query"] and d["cond"] == []
    assert [t["label"] for t in d["tabs"]] == ["검사항목", "공정별검사항목", "불량유형", "불량원인"] and d["tabs"][1]["left"] == ["proc"]
    sh = {s["id"]: s for s in d["sheets"]}
    vis = lambda sid: [f["label"] for f in sh[sid]["columns"] if not f.get("hidden")]  # noqa: E731
    assert vis("insp") == ["검사항목코드", "검사항목명", "수입검사", "공정검사", "최종검사", "검사방법", "판정방식", "기준값", "하한", "상한", "단위",
                           "사용여부"]
    assert vis("proc") == ["공정코드", "공정명"]
    assert vis("pinsp") == ["순서", "검사항목", "검사주체", "입회구분", "필수여부", "비고"]
    assert vis("dtype") == ["불량유형코드", "불량유형명", "관련 검사항목", "사용여부"]
    assert vis("dcause") == ["불량원인코드", "불량원인명", "사용여부"]
    assert all(f.get("readonly") for s in d["sheets"] for f in s["columns"] if not f.get("hidden"))
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {}}).status_code == 403


def test_query_seed_inspection_items(admin):  # 시연 자료(ERP 04 3.6절): 검사항목 15, 수입·공정·최종 구분, 판정방식
    rows = {r["insp_item_cd"]: r for r in _q(admin)["insp"]["rows"]}
    assert len(rows) == 15
    assert rows["MTR"]["is_incoming"] is True and rows["MTR"]["is_process"] is False and rows["MTR"]["judge_kind"] == "P"
    assert rows["DIM"]["is_incoming"] and rows["DIM"]["is_process"] and rows["DIM"]["is_final"] and rows["DIM"]["judge_kind"] == "N"
    assert rows["DIM"]["unit_name"] == "mm" and rows["RT"]["insp_item_name"] == "방사선투과(RT)" and rows["RT"]["method"] == "RT"
    assert rows["HYDRO"]["is_final"] is True and rows["VT"]["use_yn"] is True and rows["DIM"]["lower_limit"] is None


def test_numeric_limits_shown(admin, db):  # 수치 판정의 기준값·하한·상한
    with db() as s:
        s.add(MdInspItem(insp_item_cd="TQ17", insp_item_name="시험 치수", is_incoming=False, is_process=True, is_final=False,
                         method="치수", judge_kind="N", std_value="10.0", lower_limit=Decimal("9.5"), upper_limit=Decimal("10.5"),
                         unit_name="mm", use_yn=False, erp_deleted=False))
    r = [x for x in _q(admin)["insp"]["rows"] if x["insp_item_cd"] == "TQ17"][0]
    assert (r["std_value"], r["lower_limit"], r["upper_limit"], r["use_yn"]) == ("10.0", "9.5", "10.5", False)  # 사용 안 함도 보인다


def test_process_items_by_proc(admin, db):  # 01 5.17 탭 [공정별검사항목]: 왼쪽은 공정검사여부가 켜진 공정, 고르면 오른쪽
    with db() as s:
        p = s.scalars(select(MdProc).where(MdProc.proc_cd == "P20")).one()
        p.is_proc_insp = False  # 공정검사여부가 꺼진 공정은 왼쪽에 안 나온다
    left = _q(admin)["proc"]["rows"]
    assert [x["proc_cd"] for x in left] == ["P10", "P30", "P40", "P50", "P60", "P70", "P80", "P90"]
    by = {x["proc_cd"]: x for x in left}

    def right(cd):
        s = _q(admin, {"proc_seq": by[cd]["proc_seq"]}, "proc")
        assert set(s) == {"pinsp"}  # 오른쪽만 준다
        return s["pinsp"]["rows"]

    p70 = right("P70")
    assert [(r["sort_no"], r["insp_label"]) for r in p70] == [(10, "RT 방사선투과(RT)"), (20, "UT 초음파(UT)"), (30, "MT 자분(MT)"), (40, "PT 침투(PT)")]
    assert p70[0]["insp_party_nm"] == "자체" and p70[0]["witness_kind"] is None and p70[0]["is_required"] is True and [r["is_required"] for r in p70[1:]] == [False, False, False]
    p80 = right("P80")
    assert [(r["insp_label"], r["insp_party_nm"], r["witness_kind_nm"]) for r in p80] == [("HYDRO 수압시험", "공인검사원", "H")]


def test_same_item_two_parties_and_deleted_hidden(admin, db):  # 6.6: 같은 검사항목에 검사주체가 둘, 받은 목록에서 빠진 줄은 뺀다
    with db() as s:
        p = s.scalars(select(MdProc).where(MdProc.proc_cd == "P50")).one()
        vt = s.scalars(select(MdInspItem).where(MdInspItem.insp_item_cd == "VT")).one()
        s.add(MdProcInspItem(proc_seq=p.proc_seq, insp_item_seq=vt.insp_item_seq, insp_party=code("6032", "공인검사원", session=s),
                             sort_no=20, is_required=False, erp_deleted=False))
        s.add(MdProcInspItem(proc_seq=p.proc_seq, insp_item_seq=vt.insp_item_seq, insp_party=code("6032", "발주처", session=s),
                             sort_no=30, is_required=False, erp_deleted=True))
        seq = p.proc_seq
    rows = _q(admin, {"proc_seq": seq}, "proc")["pinsp"]["rows"]
    assert [(r["insp_label"], r["insp_party_nm"], r["is_required"]) for r in rows] == [
        ("VT 용접부 육안(VT)", "자체", True), ("VT 용접부 육안(VT)", "공인검사원", False)]
    assert admin.post(f"{P}/query", json={"cond": {}, "key": {"proc_seq": 999999}, "from": "proc"}).status_code == 404


def test_defect_types_and_causes(admin, db):  # 01 5.17 탭 [불량유형], [불량원인]
    s = _q(admin)
    dt = {r["defect_type_cd"]: r for r in s["dtype"]["rows"]}
    assert len(dt) == 9 and dt["DT01"]["defect_type_name"] == "기공" and dt["DT01"]["insp_label"] == "RT 방사선투과(RT)"
    assert dt["DT07"]["insp_label"] == "HYDRO 수압시험" and dt["DT01"]["use_yn"] is True
    dc = {r["defect_cause_cd"]: r for r in s["dcause"]["rows"]}
    assert len(dc) == 7 and dc["DC03"]["defect_cause_name"] == "예열 부족"
    with db() as s_:  # 관련 검사항목이 없으면 비워서 보인다(7.8절: 없으면 비우고 경고)
        s_.add(MdDefectType(defect_type_cd="TDT1", defect_type_name="시험 불량", insp_item_seq=None, use_yn=False, erp_deleted=False))
    r = [x for x in _q(admin)["dtype"]["rows"] if x["defect_type_cd"] == "TDT1"][0]
    assert r["insp_label"] is None and r["use_yn"] is False


def test_excel_and_permissions(make_user, login_as):
    make_user("tp17", ["PRODCTL"])
    r = login_as("tp17").get(f"{P}/excel")
    assert r.status_code == 200
    assert {"검사항목", "공정", "불량유형", "불량원인"} <= set(load_workbook(io.BytesIO(r.content)).sheetnames)
    make_user("tw17", ["WORKER"])
    assert login_as("tw17").post(f"{P}/query", json={"cond": {}}).status_code == 403
    make_user("tv17", ["VIEWER"])  # 읽기는 된다
    assert login_as("tv17").post(f"{P}/query", json={"cond": {}}).status_code == 200
