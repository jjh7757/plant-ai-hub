"""공정흐름유형등록 (ERP 04 5.1.2절)."""

import json

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ifm.models import IfOutbox
from erp.modules.pd.models import PdProc, PdRoutingStep, PdRoutingType, PdWorkorder

P = "/api/v1/pd/FrmWPDRouting"


def _proc_seqs(db):
    with db() as s:
        return {p.proc_cd: p.proc_seq for p in s.scalars(select(PdProc))}


def _type_row(cd, name, rev="01", **kw):
    return {"_state": "A", "routing_cd": cd, "routing_name": name, "routing_rev": rev, "use_yn": True, **kw}


def _step(no, proc_seq, **kw):
    return {"_state": "A", "step_no": no, "proc_seq": proc_seq, **kw}


def _save(c, types=(), steps=(), head=None):
    return c.post(f"{P}/save", json={"head": head, "sheets": {"type": list(types), "step": list(steps)}})


def _open(c, cd, rev="01"):
    return c.post(f"{P}/query", json={"cond": {}, "key": {"routing_cd": cd, "routing_rev": rev}, "from": "type"}).json()


def _live_outbox(db, key):
    with db() as s:
        return [json.loads(o.payload)["rows"][0] for o in s.scalars(select(IfOutbox))
                if o.if_key == key and o.state == code("1010", "대기")]


def test_def_layout_and_actions(admin):  # 5.1.2 왼쪽 시트 + 오른쪽 시트, 버튼 신규·조회·저장·행삭제·차수등록
    d = admin.get(f"{P}/def").json()["def"]
    assert d["layout"]["left"] == ["type"] and {s["id"] for s in d["sheets"]} == {"type", "step"}
    assert d["buttons"] == ["new", "query", "save", "delete_row"] and [a["id"] for a in d["actions"]] == ["add_rev"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "공정흐름유형코드", "공정흐름유형명", "공정흐름차수", "공정흐름차수명", "사용여부"]
    assert [c["label"] for c in d["sheets"][1]["columns"] if not c.get("hidden")] == ["순서", "공정", "공정명", "최종공정여부", "비고"]


def test_query_left_then_right(admin):
    left = admin.post(f"{P}/query", json={"cond": {}}).json()
    assert left["head"] is None and "step" not in left["sheets"]
    codes = {(r["routing_cd"], r["routing_rev"]) for r in left["sheets"]["type"]["rows"]}
    assert {("HARP", "01"), ("HWELD", "01"), ("CWELD", "01")} <= codes
    right = _open(admin, "DRUM")  # 3.4 증기 드럼: P70이 두 번 나온다
    steps = right["sheets"]["step"]["rows"]
    assert right["head"]["routing_cd"] == "DRUM" and "type" not in right["sheets"]
    assert [r["proc_cd"] for r in steps] == ["P10", "P20", "P40", "P50", "P70", "P60", "P70", "P80", "P90"]
    assert [r["step_no"] for r in steps][:3] == [10, 20, 30] and steps[-1]["is_last"] and not steps[0]["is_last"]
    assert steps[0]["proc_nm"] == "절단"


def test_save_new_type_marks_last_and_sends_if_mes_01(admin, db):  # 5.1.2 마지막 순서가 최종공정(자동), 9.1 유형·차수 하나와 순서 목록 전부
    p = _proc_seqs(db)
    head = {"routing_cd": "TR1", "routing_rev": "01"}
    r = _save(admin, [_type_row("TR1", "시험 흐름", rev_name="시험 1차")],
              [_step(10, p["P10"]), _step(20, p["P50"], remark="본용접"), _step(30, p["P70"])], head)
    assert r.status_code == 200, r.text
    steps = _open(admin, "TR1")["sheets"]["step"]["rows"]
    assert [(x["step_no"], x["proc_cd"], x["is_last"]) for x in steps] == [(10, "P10", False), (20, "P50", False), (30, "P70", True)]
    body = _live_outbox(db, "routings:TR1-01")
    assert len(body) == 1
    assert body[0]["routing_name"] == "시험 흐름" and body[0]["rev_name"] == "시험 1차"
    assert [(x["step_no"], x["proc_cd"], x["is_last"], x["remark"]) for x in body[0]["steps"]] == [
        (10, "P10", False, None), (20, "P50", False, "본용접"), (30, "P70", True, None)]
    # 순서를 더하고 지우면 마지막 표시가 따라가고 다시 쌓인다(목록 전부)
    open_ = _open(admin, "TR1")
    last = next(x for x in open_["sheets"]["step"]["rows"] if x["step_no"] == 30)
    last["_state"] = "D"
    r = _save(admin, [], [last, _step(25, p["P60"])], open_["head"])
    assert r.status_code == 200, r.text
    steps = _open(admin, "TR1")["sheets"]["step"]["rows"]
    assert [(x["step_no"], x["is_last"]) for x in steps] == [(10, False), (20, False), (25, True)]
    assert [x["step_no"] for x in _live_outbox(db, "routings:TR1-01")[0]["steps"]] == [10, 20, 25]


def test_same_proc_twice_and_step_rules(admin, db):  # 3.4 같은 공정이 한 흐름에 두 번 가능, 순서는 유일, 사용하지 않는 공정 불가
    p = _proc_seqs(db)
    head = {"routing_cd": "TR2", "routing_rev": "01"}
    ok = _save(admin, [_type_row("TR2", "두 번")], [_step(10, p["P70"]), _step(20, p["P70"])], head)
    assert ok.status_code == 200, ok.text
    dup = _save(admin, [], [_step(10, p["P50"])], head)
    assert dup.status_code == 422 and dup.json()["errors"][0]["field"] == "step_no"
    with db() as s:
        s.get(PdProc, p["P90"]).use_yn = False
    off = _save(admin, [], [_step(30, p["P90"])], head)
    assert off.status_code == 422 and off.json()["errors"][0]["field"] == "proc_seq"
    none = _save(admin, [], [_step(40, p["P10"])], None)  # 어느 유형인지 모르면 거절
    assert none.status_code == 422


def test_rev_format_and_unique(admin):  # 5.1.2 공정흐름차수* 01부터, (유형코드, 차수) 유일
    r = _save(admin, [_type_row("TR3", "차수 형식", rev="1")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "routing_rev"
    r = _save(admin, [_type_row("HARP", "중복", rev="01")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "routing_cd"


def test_add_rev_copies_steps(admin, db):  # 5.1.2 차수등록
    r = admin.post(f"{P}/actions/add_rev", json={"key": {"routing_cd": "HEADER", "routing_rev": "01"},
                                                 "params": {"rev_name": "헤더 개정"}})
    assert r.status_code == 200, r.text
    assert r.json()["result"] == {"routing_cd": "HEADER", "routing_rev": "02"}
    new = _open(admin, "HEADER", "02")
    old = _open(admin, "HEADER", "01")
    assert [(x["step_no"], x["proc_seq"], x["is_last"]) for x in new["sheets"]["step"]["rows"]] == [
        (x["step_no"], x["proc_seq"], x["is_last"]) for x in old["sheets"]["step"]["rows"]]
    body = _live_outbox(db, "routings:HEADER-02")
    assert body and body[0]["rev_name"] == "헤더 개정" and len(body[0]["steps"]) == 6
    assert admin.post(f"{P}/actions/add_rev", json={"key": {"routing_cd": "HEADER", "routing_rev": "02"}, "params": {}}).json()["result"]["routing_rev"] == "03"
    assert admin.post(f"{P}/actions/add_rev", json={"params": {}}).status_code == 422


def test_workorder_locks_steps_but_not_new_rev(admin, db):  # 5.1.2 작업지시가 만들어진 차수는 고치지 않는다
    p = _proc_seqs(db)
    with db() as s:
        r = s.scalars(select(PdRoutingType).where(PdRoutingType.routing_cd == "MODULE")).one()
        s.add(PdWorkorder(wo_no="TWO0001", item_seq=1, wo_qty=1, routing_seq=r.routing_seq))
    head = {"routing_cd": "MODULE", "routing_rev": "01"}
    assert _save(admin, [], [_step(60, p["P10"])], head).status_code == 409
    open_ = _open(admin, "MODULE")
    row = open_["sheets"]["step"]["rows"][0]; row["_state"] = "D"
    assert _save(admin, [], [row], head).status_code == 409
    assert admin.post(f"{P}/actions/add_rev", json={"key": head, "params": {}}).status_code == 200  # 새 차수는 만든다
    # 새 차수는 고칠 수 있다
    assert _save(admin, [], [_step(60, p["P10"])], {"routing_cd": "MODULE", "routing_rev": "02"}).status_code == 200


def test_delete_type_blocked_when_in_use(admin, db):  # 5.1.2 품목에 붙은 유형은 지우지 않는다(04 안의 사용처)
    from erp.modules.pd.models import PdItemRouting
    p = _proc_seqs(db)
    assert _save(admin, [_type_row("TR4", "지울 유형")], [_step(10, p["P10"])], {"routing_cd": "TR4", "routing_rev": "01"}).status_code == 200
    with db() as s:
        seq = s.scalars(select(PdRoutingType).where(PdRoutingType.routing_cd == "TR4")).one().routing_seq
        s.add(PdItemRouting(item_seq=1, routing_seq=seq, is_default=True))
    row = next(r for r in admin.post(f"{P}/query", json={"cond": {}}).json()["sheets"]["type"]["rows"] if r["routing_cd"] == "TR4")
    row["_state"] = "D"
    r = _save(admin, [row])
    assert r.status_code == 409 and "품목별공정흐름유형" in r.json()["message"]
    with db() as s:
        for ir in s.scalars(select(PdItemRouting).where(PdItemRouting.routing_seq == seq)):
            s.delete(ir)
    assert _save(admin, [row]).status_code == 200
    with db() as s:
        assert s.scalars(select(PdRoutingType).where(PdRoutingType.routing_cd == "TR4")).first() is None
        assert not list(s.scalars(select(PdRoutingStep).where(PdRoutingStep.routing_seq == seq)))
    assert [x for x in _live_outbox(db, "routings:TR4-01") if x.get("deleted")]  # 보낸 적이 있어 지운 표시를 쌓는다


def test_rw_needed(make_user, login_as):  # 8.1
    make_user("qcviewer2", ["품질"]); c = login_as("qcviewer2")
    assert not c.get(f"{P}/def").json()["auth"]["can_rw"]
    assert [a["id"] for a in c.get(f"{P}/def").json()["def"]["actions"]] == []
    assert _save(c, [_type_row("TR9", "권한")]).status_code == 403
    assert c.post(f"{P}/actions/add_rev", json={"key": {"routing_cd": "HARP", "routing_rev": "01"}}).status_code == 403
