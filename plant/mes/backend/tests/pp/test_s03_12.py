"""03-12 공정별패널등록 (03 5.24절, 3.3절, 5.2절): 정의·조회·저장 규칙·권한·변경 기록."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import MdProc
from mes.modules.pp import services as pp
from mes.modules.pp.models import PpPanelMap
from mes.modules.sy.models import SyDataChangeLog

from .scr import p1_seq, row_of, user_as

P = "/api/v1/mes/pp/03-12"


@pytest.fixture(autouse=True)
def panels(app, monkeypatch):
    """04·05 패널이 아직 등록되지 않았어도 시험이 흔들리지 않게 빠진 패널코드만 끼워 넣는다(등록 모양은 같다)."""
    for cd, slot, doc in (("WD_WELD", "작업조건", "04"), ("HT_PWHT", "작업조건", "04"), ("PP_CUT", "작업조건", "03"), ("QI_POINT", "품질검사", "05"),
                          ("QI_NDE", "작업조건", "05"), ("QI_HYDRO", "작업조건", "05")):
        if cd not in pp.PANELS:
            monkeypatch.setitem(pp.PANELS, cd, pp.PanelSpec(cd, slot, doc, lambda c: {}, lambda c: None, lambda seq: 0, object()))


def _q(c, db):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}})
    assert r.status_code == 200, r.text
    return r.json()


def _proc(db, cd):
    with db() as s:
        return s.scalars(select(MdProc.proc_seq).where(MdProc.proc_cd == cd)).one()


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"map": rows}})


def _new(db, proc, slot, panel, **kw):
    return {"_state": "A", "plant_seq": p1_seq(db), "proc_seq": _proc(db, proc), "slot": code("3508", slot), "panel_cd": panel, **kw}


def test_def(admin):  # 5.24 버튼·조회조건·시트 열(항목명 글자 그대로), 패널코드 선택지는 등록된 것
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "공정별패널등록" and d["kind"] == "설정" and d["buttons"] == ["query", "save"]
    assert [f["label"] for f in d["cond"]] == ["공장"]
    cols = [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")]
    assert cols[:8] == ["공정", "자리", "패널코드", "담당 문서", "패널명", "순서", "사용", "비고"]
    opts = {o["value"] for c in d["sheets"][0]["columns"] if c["name"] == "panel_cd" for o in c["options"]}
    assert opts == set(pp.PANELS) and {"PP_CUT", "WD_WELD", "QI_POINT"} <= opts
    ro = {c["name"]: c.get("readonly", False) for c in d["sheets"][0]["columns"]}
    assert ro["owner_doc"] and ro["panel_name"]


def test_query_seed(db, admin):  # 3.3 공정별 패널 seed
    j = admin.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}}).json()
    rows = j["sheets"]["map"]["rows"]
    p50 = [r for r in rows if r["proc_cd"] == "P50"]
    assert {(r["slot_nm"], r["panel_cd"]) for r in p50} == {("작업조건", "WD_WELD"), ("품질검사", "QI_POINT")}
    w = next(r for r in p50 if r["panel_cd"] == "WD_WELD")
    assert w["owner_doc"] == "04" and w["panel_name"] == "용접 패널" and w["use_yn"] is True
    assert next(r for r in rows if r["proc_cd"] == "P10" and r["slot_nm"] == "작업조건")["panel_cd"] == "PP_CUT"
    assert [r for r in rows if r["proc_cd"] == "P20" and r["slot_nm"] == "작업조건"] == []  # (없음)


def test_save_update_and_audit(db, admin):  # 5.24 ② 끄기, ③ 바뀐 내용은 01 데이터 변경 기록
    rows = admin.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}}).json()["sheets"]["map"]["rows"]
    cut = next(r for r in rows if r["panel_cd"] == "PP_CUT")
    r = _save(admin, [{**cut, "_state": "U", "use_yn": False, "remark": "시험"}])
    assert r.status_code == 200 and "빈 카드" in r.json()["message"]
    with db() as s:
        m = s.get(PpPanelMap, cut["map_seq"])
        assert m.use_yn is False and m.remark == "시험"
        logs = list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "pp_panel_map", SyDataChangeLog.row_key == str(cut["map_seq"]))))
        assert logs and any("use_yn" in lg.changes for lg in logs)
    j = admin.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}}).json()
    assert row_of(j, "map", map_seq=cut["map_seq"])["use_yn"] is False
    w = next(r for r in rows if r["panel_cd"] == "WD_WELD")
    r = _save(admin, [{**w, "_state": "U", "use_yn": False}])
    assert r.status_code == 200 and "wo_weld_done" in r.json()["message"]  # 5.24 ② 용접 공정의 공정완료 판단은 패널과 별개


def test_one_active_panel_per_slot(db, admin):  # 5.24 ① 한 공정의 한 자리에 사용 중인 패널은 하나
    r = _save(admin, [_new(db, "P50", "작업조건", "PP_CUT")])  # P50 작업조건에는 WD_WELD가 이미 사용 중
    assert r.status_code == 422 and "하나" in r.json()["errors"][0]["message"]
    rows = admin.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}}).json()["sheets"]["map"]["rows"]
    w = next(x for x in rows if x["panel_cd"] == "WD_WELD")
    r = _save(admin, [{**w, "_state": "U", "use_yn": False}, _new(db, "P50", "작업조건", "PP_CUT")])  # 끄고 바꿔 넣기는 된다
    assert r.status_code == 200
    r = _save(admin, [_new(db, "P20", "작업조건", "PP_CUT"), _new(db, "P20", "작업조건", "WD_WELD", use_yn=True)])  # 한 요청의 두 행
    assert r.status_code == 422
    r = _save(admin, [_new(db, "P20", "작업조건", "PP_CUT"), _new(db, "P20", "작업조건", "WD_WELD", use_yn=False)])
    assert r.status_code == 200
    with db() as s:
        rows = list(s.scalars(select(PpPanelMap).where(PpPanelMap.proc_seq == _proc(db, "P20"), PpPanelMap.slot == code("3508", "작업조건", session=s))))
        assert {(m.panel_cd, m.owner_doc, m.use_yn) for m in rows} == {("PP_CUT", "03", True), ("WD_WELD", "04", False)}


def test_only_registered_panels_and_slot(db, admin):  # 5.2 등록된 패널코드만, 자리가 맞아야 한다
    r = _save(admin, [_new(db, "P20", "작업조건", "NOPE_PANEL")])
    assert r.status_code == 422 and "등록되지 않은" in r.json()["errors"][0]["message"]
    r = _save(admin, [_new(db, "P20", "품질검사", "WD_WELD")])  # WD_WELD는 작업조건 자리의 패널
    assert r.status_code == 422 and "작업조건 자리" in r.json()["errors"][0]["message"]
    r = _save(admin, [{**_new(db, "P20", "작업조건", "PP_CUT"), "proc_seq": 99999}])
    assert r.status_code == 422
    r = _save(admin, [{**_new(db, "P20", "작업조건", "PP_CUT"), "slot": None}])
    assert r.status_code == 422
    assert _save(admin, [{"_state": "D", "map_seq": 1}]).status_code == 422  # 지우지 않는다(화면 틀이 row_delete=False를 강제)


def test_cannot_change_key_after_save(db, admin):  # 저장한 뒤에는 공정·자리를 바꿀 수 없다, 낙관적 잠금
    rows = admin.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}}).json()["sheets"]["map"]["rows"]
    cut = next(r for r in rows if r["panel_cd"] == "PP_CUT")
    assert _save(admin, [{**cut, "_state": "U", "proc_seq": _proc(db, "P20")}]).status_code == 422
    assert _save(admin, [{**cut, "_state": "U", "updated_at": "2000-01-01T00:00:00", "remark": "x"}]).status_code == 409


def test_permissions(db, admin, make_user, login_as, make_plant):  # 5.24 ④ SYSADMIN만 저장, 다른 그룹은 읽기만(8.1), 공장 범위
    rows = admin.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}}).json()["sheets"]["map"]["rows"]
    cut = next(r for r in rows if r["panel_cd"] == "PP_CUT")
    pc = user_as(make_user, login_as, "t_pc_s12a", ["PRODCTL"])
    assert pc.post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}}).status_code == 200
    assert _save(pc, [{**cut, "_state": "U", "remark": "x"}]).status_code == 403
    sa = user_as(make_user, login_as, "t_sa_s12a", ["SYSADMIN"])
    assert _save(sa, [{**cut, "_state": "U", "remark": "y"}]).status_code == 200
    assert user_as(make_user, login_as, "t_wk_s12a", ["WORKER"]).post(f"{P}/query", json={"cond": {"plant_seq": p1_seq(db)}}).status_code == 403
    assert pc.post(f"{P}/query", json={"cond": {"plant_seq": make_plant("TP1")}}).status_code == 403  # 읽기 공장 밖
    assert sa.post(f"{P}/query", json={"cond": {}}).status_code == 422
    assert _save(sa, []).json()["message"] == "저장할 내용이 없습니다."
