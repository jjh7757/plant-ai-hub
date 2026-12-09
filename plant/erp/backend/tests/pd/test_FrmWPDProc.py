"""공정등록 (ERP 04 5.1.1절)."""

import json

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ifm.models import IfOutbox

P = "/api/v1/pd/FrmWPDProc"


def _row(cd, name, **kw):
    return {"_state": "A", "proc_cd": cd, "proc_name": name, "is_proc_insp": False, "is_last_default": False, "use_yn": True, **kw}


def _query(c, **cond):
    rows = c.post(f"{P}/query", json={"cond": cond}).json()["sheets"]["sheet1"]["rows"]
    return {r["proc_cd"]: r for r in rows}


def _outbox(db, prefix):
    with db() as s:
        return [(o.if_key, json.loads(o.payload)) for o in s.scalars(select(IfOutbox))
                if o.if_key.startswith(prefix) and o.state == code("1010", "대기")]


def test_def(admin):  # 5.1.1 화면 정의: 버튼 신규·조회·저장·행삭제, 조회조건 공정명·사용여부
    d = admin.get(f"{P}/def").json()["def"]
    assert d["head"] is None and [s["id"] for s in d["sheets"]] == ["sheet1"]
    assert d["buttons"] == ["new", "query", "save", "delete_row"]
    assert [c["name"] for c in d["cond"]] == ["proc_name", "use_yn"]
    names = [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert names == ["공정코드", "공정명", "공정약명", "공정검사여부", "최종공정여부", "공정설명", "순서", "사용여부"]


def test_seed_procs_listed(admin):
    rows = _query(admin)
    assert {"P10", "P20", "P30", "P40", "P50", "P60", "P70", "P80", "P90"} <= set(rows)
    assert rows["P80"]["proc_name"] == "수압시험" and rows["P80"]["is_proc_insp"] is True


def test_save_update_and_if_mes_01(admin, db):  # 5.1.1 저장 → IF-MES-01 processes, 9.1
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [
        _row("T10", "시험공정", proc_abbr="시험", is_proc_insp=True, sort_no=910, remark="설명")]}})
    assert r.status_code == 200, r.text
    row = _query(admin, proc_name="시험공정")["T10"]
    assert row["proc_abbr"] == "시험" and row["is_proc_insp"] is True and row["sort_no"] == 910
    sent = _outbox(db, "processes:T10")
    assert len(sent) == 1 and sent[0][1]["bundle"] == "processes"
    body = sent[0][1]["rows"][0]
    assert body["proc_cd"] == "T10" and body["is_proc_insp"] is True and body["use_yn"] is True and body["changed_at"]
    # 코드는 key_edit라 수정에서 바뀌지 않고, 사용여부를 끄면 다시 쌓인다(앞의 안 보낸 건은 취소)
    row["_state"] = "U"; row["proc_cd"] = "ZZZ"; row["use_yn"] = False
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [row]}}).status_code == 200
    assert "T10" in _query(admin, use_yn="0") and "ZZZ" not in _query(admin)
    with db() as s:
        live = [o for o in s.scalars(select(IfOutbox)) if o.if_key == "processes:T10" and o.state == code("1010", "대기")]
        assert len(live) == 1 and json.loads(live[0].payload)["rows"][0]["use_yn"] is False


def test_code_unique_and_required(admin):  # 5.1.1 공정코드*·공정명* 필수, 유일
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_row("P10", "중복")]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "proc_cd"
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_row("T11", "")]}})
    assert r.status_code == 422 and (r.json()["errors"][0]["row"], r.json()["errors"][0]["field"]) == (0, "proc_name")
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_row("T12", "가"), _row("T12", "나")]}})
    assert r.status_code == 422 and (r.json()["errors"][0]["row"], r.json()["errors"][0]["field"]) == (1, "proc_cd")


def test_delete_blocked_when_used_else_allowed(admin, db):  # 5.1.1 흐름유형에 쓴 공정·검사항목이 있는 공정은 지우지 않는다
    rows = _query(admin)
    p10 = rows["P10"]; p10["_state"] = "D"
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [p10]}})
    assert r.status_code == 409 and "사용여부" in r.json()["message"]
    admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_row("T20", "지울공정")]}})
    t20 = _query(admin)["T20"]; t20["_state"] = "D"
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [t20]}})
    assert r.status_code == 200, r.text
    assert "T20" not in _query(admin)
    # 보낸 적 있는 공정이라 지운 표시가 대기열에 쌓인다(01 9.1)
    with db() as s:
        live = [json.loads(o.payload)["rows"][0] for o in s.scalars(select(IfOutbox))
                if o.if_key == "processes:T20" and o.state == code("1010", "대기")]
        assert live and live[0]["deleted"] is True


def test_proc_insp_off_blocked_when_items_exist(admin):  # 5.2.2 공정검사여부가 꺼진 공정은 검사항목을 가질 수 없다
    p80 = _query(admin)["P80"]; p80["_state"] = "U"; p80["is_proc_insp"] = False
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [p80]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "is_proc_insp"


def test_rw_needed(make_user, login_as):  # 8.1 [생산] 기본정보: 품질은 읽기
    make_user("qcviewer", ["품질"]); c = login_as("qcviewer")
    assert c.get(f"{P}/def").json()["auth"]["can_read"] and not c.get(f"{P}/def").json()["auth"]["can_rw"]
    assert c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_row("T30", "권한")]}}).status_code == 403
    make_user("pdmgr", ["생산"]); m = login_as("pdmgr")
    assert m.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_row("T30", "권한")]}}).status_code == 200
