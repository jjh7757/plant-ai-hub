"""공정별검사항목등록 (ERP 04 5.2.2절, 6.2절 키 변경)."""

import json

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ifm.models import IfOutbox
from erp.modules.pd.models import PdProc
from erp.modules.qc.models import QcInspItem, QcProcInspItem

P = "/api/v1/qc/FrmWQCProcInspItem"


@pytest.fixture()
def base(db):
    with db() as s:
        procs = {p.proc_cd: p.proc_seq for p in s.scalars(select(PdProc))}
        items = {i.insp_item_cd: i.insp_item_seq for i in s.scalars(select(QcInspItem))}
        parties = {n: code("6032", n, session=s) for n in ("자체", "발주처", "공인검사원")}
        witness = {n: code("6033", n, session=s) for n in ("H", "W", "SW", "R")}
        return {"proc": procs, "item": items, "party": parties, "w": witness}


def _open(c, proc_seq):
    return c.post(f"{P}/query", json={"cond": {}, "key": {"proc_seq": proc_seq}, "from": "proc"}).json()


def _save(c, proc_seq, rows):
    return c.post(f"{P}/save", json={"head": {"proc_seq": proc_seq}, "sheets": {"item": rows}})


def _add(base, item, party="자체", **kw):
    return {"_state": "A", "insp_item_seq": base["item"][item], "insp_party": base["party"][party], "is_required": False, **kw}


def _live(db, key):
    with db() as s:
        return [json.loads(o.payload)["rows"][0] for o in s.scalars(select(IfOutbox))
                if o.if_key == key and o.state == code("1010", "대기")]


def test_def_layout(admin):  # 5.2.2 왼쪽 시트 + 오른쪽 시트
    d = admin.get(f"{P}/def").json()["def"]
    assert d["layout"]["left"] == ["proc"] and [c["label"] for c in d["cond"]] == ["공정"]
    assert [c["label"] for c in d["sheets"][1]["columns"] if not c.get("hidden")] == [
        "순서", "검사항목", "검사주체", "입회구분", "필수여부", "비고"]
    assert d["sheets"][1]["key"] == ["insp_item_seq", "insp_party"]  # 6.2 키에 검사주체가 있다


def test_left_lists_only_inspected_procs_then_right(admin, db, base):  # 5.2.2 왼쪽: 공정검사여부가 켜진 공정
    with db() as s:
        s.get(PdProc, base["proc"]["P30"]).is_proc_insp = False
    left = admin.post(f"{P}/query", json={"cond": {}}).json()
    assert left["head"] is None
    cds = [r["proc_cd"] for r in left["sheets"]["proc"]["rows"]]
    assert "P30" not in cds and {"P10", "P80"} <= set(cds)
    right = _open(admin, base["proc"]["P80"])
    assert right["head"]["proc_cd"] == "P80" and "proc" not in right["sheets"]
    row = right["sheets"]["item"]["rows"][0]
    assert row["insp_item_cd"] == "HYDRO" and row["insp_party_nm"] == "공인검사원" and row["witness_kind_nm"] == "H" and row["is_required"]
    one = admin.post(f"{P}/query", json={"cond": {"proc_seq": base["proc"]["P10"]}}).json()
    assert [r["proc_cd"] for r in one["sheets"]["proc"]["rows"]] == ["P10"]


def test_two_parties_same_item_allowed_and_sent_whole_list(admin, db, base):  # 6.2 키 (공정, 검사항목, 검사주체), 9.1 공정 하나와 목록 전부
    p80 = base["proc"]["P80"]
    r = _save(admin, p80, [_add(base, "HYDRO", "자체", sort_no=5, remark="자체 입회")])
    assert r.status_code == 200, r.text
    rows = _open(admin, p80)["sheets"]["item"]["rows"]
    assert [(x["insp_item_cd"], x["insp_party_nm"]) for x in rows] == [("HYDRO", "자체"), ("HYDRO", "공인검사원")]  # 순서 5가 먼저
    body = _live(db, "proc-insp-items:P80")
    assert len(body) == 1 and body[0]["proc_cd"] == "P80" and len(body[0]["items"]) == 2
    got = {(x["insp_item_cd"], x["insp_party"]["name"]): x for x in body[0]["items"]}
    assert got[("HYDRO", "공인검사원")]["witness_kind"]["name"] == "H" and got[("HYDRO", "공인검사원")]["is_required"] is True
    assert got[("HYDRO", "자체")]["remark"] == "자체 입회" and got[("HYDRO", "자체")]["sort_no"] == 5
    dup = _save(admin, p80, [_add(base, "HYDRO", "자체")])  # 같은 키는 한 번
    assert dup.status_code == 422 and dup.json()["errors"][0]["field"] == "insp_party"


def test_update_and_delete_resend_full_list(admin, db, base):  # 9.1 받는 쪽이 빠진 항목을 지우므로 목록 전부
    p70 = base["proc"]["P70"]
    rows = _open(admin, p70)["sheets"]["item"]["rows"]
    assert len(rows) == 4
    gone = next(x for x in rows if x["insp_item_cd"] == "PT"); gone["_state"] = "D"
    mt = next(x for x in rows if x["insp_item_cd"] == "MT"); mt["_state"] = "U"; mt["remark"] = "수정"
    assert _save(admin, p70, [gone, mt]).status_code == 200
    body = _live(db, "proc-insp-items:P70")[0]
    assert sorted(x["insp_item_cd"] for x in body["items"]) == ["MT", "RT", "UT"]
    assert next(x for x in body["items"] if x["insp_item_cd"] == "MT")["remark"] == "수정"
    # 마지막 항목까지 지우면 빈 목록을 보낸다
    for x in _open(admin, p70)["sheets"]["item"]["rows"]:
        x["_state"] = "D"
        _save(admin, p70, [x])
    assert _live(db, "proc-insp-items:P70")[0]["items"] == []


def test_proc_without_inspection_cannot_be_picked(admin, db, base):  # 5.2.2 공정검사여부가 꺼진 공정은 고를 수 없다
    with db() as s:
        s.get(PdProc, base["proc"]["P90"]).is_proc_insp = False
    r = _save(admin, base["proc"]["P90"], [_add(base, "NPLT", "발주처")])
    assert r.status_code == 409 and "공정검사여부" in r.json()["message"]
    assert _save(admin, None, [_add(base, "NPLT")]).status_code == 422
    h = admin.get("/api/v1/sy/codehelp/proc", params={"program_id": "FrmWQCProcInspItem"}).json()
    assert "P90" not in [x["proc_cd"] for x in h["rows"]] and "P10" in [x["proc_cd"] for x in h["rows"]]


def test_only_process_inspection_items(admin, base):  # 5.2.2 검사항목은 공정검사 체크된 것만
    r = _save(admin, base["proc"]["P10"], [_add(base, "MTR")])  # 자재성적서 대조는 수입검사 전용
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "insp_item_seq"
    h = admin.get("/api/v1/sy/codehelp/insp_item", params={"program_id": "FrmWQCProcInspItem"}).json()
    cds = [x["insp_item_cd"] for x in h["rows"]]
    assert "RT" in cds and "MTR" not in cds


def test_waivable_external_party_cannot_be_required(admin, base):  # 5.2.2 운영 규칙: W·SW 외부 주체는 필수로 두지 않는다
    p80 = base["proc"]["P80"]
    r = _save(admin, p80, [_add(base, "HYDRO", "발주처", witness_kind=base["w"]["W"], is_required=True)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "is_required"
    r = _save(admin, p80, [_add(base, "HYDRO", "발주처", witness_kind=base["w"]["SW"], is_required=True)])
    assert r.status_code == 422
    # 필수가 아니거나, H 점이거나, 자체면 둘 수 있다
    ok = _save(admin, p80, [_add(base, "HYDRO", "발주처", witness_kind=base["w"]["W"], is_required=False)])
    assert ok.status_code == 200, ok.text
    rows = _open(admin, p80)["sheets"]["item"]["rows"]
    mine = next(x for x in rows if x["insp_party_nm"] == "발주처"); mine["_state"] = "U"; mine["is_required"] = True
    assert _save(admin, p80, [mine]).status_code == 422  # 고쳐서 필수로 만들 때도 막는다
    mine["witness_kind"] = base["w"]["H"]
    assert _save(admin, p80, [mine]).status_code == 200
    assert _save(admin, base["proc"]["P10"], [_add(base, "VT", "자체", witness_kind=base["w"]["W"], is_required=True)]).status_code == 200


def test_key_change_in_model(db):  # 6.2 키 변경: 같은 공정·검사항목에 검사주체만 다른 두 행이 들어간다
    with db() as s:
        p = s.scalars(select(PdProc).where(PdProc.proc_cd == "P20")).one().proc_seq
        i = s.scalars(select(QcInspItem).where(QcInspItem.insp_item_cd == "DIM")).one().insp_item_seq
        own = code("6032", "자체", session=s)
        for party in ("발주처", "공인검사원"):
            s.add(QcProcInspItem(proc_seq=p, insp_item_seq=i, insp_party=code("6032", party, session=s)))
    with db() as s:
        assert len(list(s.scalars(select(QcProcInspItem).where(QcProcInspItem.proc_seq == p, QcProcInspItem.insp_item_seq == i)))) == 3
        assert s.get(QcProcInspItem, (p, i, own)) is not None


def test_rw_needed(make_user, login_as, base):  # 8.1 [PJT품질] 공정검사: 품질 읽고쓰기, 생산·프로젝트 읽기
    make_user("pmviewer", ["프로젝트"]); make_user("qcmgr2", ["품질"])
    p = base["proc"]["P10"]
    assert _save(login_as("pmviewer"), p, [_add(base, "VT", "발주처")]).status_code == 403
    assert _save(login_as("qcmgr2"), p, [_add(base, "VT", "발주처")]).status_code == 200
