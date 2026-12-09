"""품목별공정흐름유형등록 (ERP 04 5.1.3절)."""

import json

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ifm.models import IfOutbox
from erp.modules.pd.models import PdItemRouting, PdPlan, PdRoutingType

from .pdhelp import make_item

P = "/api/v1/pd/FrmWPDItemRouting"


def _routing(db, cd, rev="01"):
    with db() as s:
        return s.scalars(select(PdRoutingType).where(PdRoutingType.routing_cd == cd, PdRoutingType.routing_rev == rev)).one().routing_seq


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": rows}})


def _list(c, **cond):
    return c.post(f"{P}/query", json={"cond": cond}).json()["sheets"]["sheet1"]["rows"]


def _add(item_seq, routing_seq, default=False):
    return {"_state": "A", "item_seq": item_seq, "routing_seq": routing_seq, "is_default": default}


def _live(db, prefix):
    with db() as s:
        return [json.loads(o.payload)["rows"][0] for o in s.scalars(select(IfOutbox))
                if o.if_key.startswith(prefix) and o.state == code("1010", "대기")]


def test_def(admin):  # 5.1.3 조회조건과 시트
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["cond"]] == ["품목자산분류", "품목소분류", "품명", "품번", "미등록품목만"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "품번", "품명", "규격", "공정흐름유형", "공정흐름차수", "기본여부"]
    assert d["buttons"] == ["new", "query", "save", "delete_row", "delete"]


def test_attach_save_query_and_if_mes_01(admin, db):  # 5.1.3 저장 → 조회, 9.1 IF-MES-01 item-routings
    with db() as s:
        it = make_item(s, "TIR-001", "품목흐름 시험")
    harp, header = _routing(db, "HARP"), _routing(db, "HEADER")
    r = _save(admin, [_add(it, harp, True), _add(it, header)])
    assert r.status_code == 200, r.text
    rows = _list(admin, item_no="TIR-001")
    assert [(x["routing_cd"], x["routing_rev"], x["is_default"]) for x in rows] == [("HARP", "01", True), ("HEADER", "01", False)]
    assert rows[0]["item_no"] == "TIR-001" and rows[0]["item_nm"] == "품목흐름 시험" and rows[0]["spec"] == "시험 규격"
    sent = {x["routing_cd"]: x for x in _live(db, "item-routings:TIR-001:")}
    assert sent["HARP"]["item_no"] == "TIR-001" and sent["HARP"]["is_default"] is True and sent["HEADER"]["routing_rev"] == "01"


def test_one_default_per_item(admin, db):  # 5.1.3 품목 하나에 여러 유형, 기본은 하나
    with db() as s:
        it = make_item(s, "TIR-002")
    harp, header, drum = _routing(db, "HARP"), _routing(db, "HEADER"), _routing(db, "DRUM")
    r = _save(admin, [_add(it, harp, True), _add(it, header, True)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "is_default"
    r = _save(admin, [_add(it, harp), _add(it, header)])  # 기본이 없고 둘 이상
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "is_default"
    assert _save(admin, [_add(it, harp)]).status_code == 200  # 하나뿐이면 자동으로 기본
    assert [x["is_default"] for x in _list(admin, item_no="TIR-002")] == [True]
    # 다른 행을 기본으로 켜면 먼저 기본이던 행은 자동으로 꺼진다
    assert _save(admin, [_add(it, header, True)]).status_code == 200
    assert {x["routing_cd"]: x["is_default"] for x in _list(admin, item_no="TIR-002")} == {"HARP": False, "HEADER": True}
    # 같은 유형·차수를 두 번 붙일 수 없다
    r = _save(admin, [_add(it, drum), _add(it, drum)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "routing_seq"


def test_unused_routing_cannot_be_attached(admin, db):  # 5.1.2 사용하지 않는 유형·차수 불가
    with db() as s:
        it = make_item(s, "TIR-003")
        s.scalars(select(PdRoutingType).where(PdRoutingType.routing_cd == "MODULE")).one().use_yn = False
    r = _save(admin, [_add(it, _routing(db, "MODULE"))])
    assert r.status_code == 422 and "사용하지 않는" in r.json()["errors"][0]["message"]


def test_only_unregistered_items(admin, db):  # 5.1.3 ☐미등록품목만
    with db() as s:
        a = make_item(s, "TIR-004", "미등록 사내제작")
        b = make_item(s, "TIR-005", "등록 사내제작")
        make_item(s, "TIR-006", "구매품", proc_type="구매")
    assert _save(admin, [_add(b, _routing(db, "HARP"))]).status_code == 200
    rows = _list(admin, only_unreg=True, item_no="TIR-00")
    assert [x["item_no"] for x in rows] == ["TIR-004"] and rows[0]["routing_seq"] is None
    # 빈 행에 유형을 골라 저장하면(U로 와도) 붙는다
    rows[0]["_state"] = "U"; rows[0]["routing_seq"] = _routing(db, "HEADER")
    assert _save(admin, rows).status_code == 200
    assert [x["item_no"] for x in _list(admin, only_unreg=True, item_no="TIR-00")] == []
    assert {x["routing_cd"] for x in _list(admin, item_no="TIR-004")} == {"HEADER"} and a


def test_delete_blocked_by_plan_and_sends_deleted(admin, db):  # 5.1.3 계획이 쓰는 (품목, 유형)은 지우지 않는다
    with db() as s:
        it = make_item(s, "TIR-007")
    harp, header = _routing(db, "HARP"), _routing(db, "HEADER")
    assert _save(admin, [_add(it, harp, True), _add(it, header)]).status_code == 200
    with db() as s:
        s.add(PdPlan(plan_no="TPLAN0001", item_seq=it, routing_seq=harp, plan_qty=1))
    rows = {x["routing_cd"]: x for x in _list(admin, item_no="TIR-007")}
    rows["HARP"]["_state"] = "D"
    r = _save(admin, [rows["HARP"]])
    assert r.status_code == 409 and "생산계획" in r.json()["message"]
    rows["HEADER"]["_state"] = "D"
    assert _save(admin, [rows["HEADER"]]).status_code == 200
    assert [x["routing_cd"] for x in _list(admin, item_no="TIR-007")] == ["HARP"]
    assert [x for x in _live(db, "item-routings:TIR-007:") if x.get("deleted") and x["routing_cd"] == "HEADER"]


def test_attach_service_still_works_with_screen(admin, db):  # 5.1.3 붙이기 처리(02가 부른다)로 만든 행이 이 화면에 보인다
    from erp.modules.pd.services import attach_item_routing
    with db() as s:
        it = make_item(s, "TIR-008")
        assert attach_item_routing(s, item_seq=it, routing_seq=_routing(db, "CWELD")) is not None
    rows = _list(admin, item_no="TIR-008")
    assert [(x["routing_cd"], x["is_default"]) for x in rows] == [("CWELD", True)]
    assert [x for x in _live(db, "item-routings:TIR-008:")]  # IF-MES-01로 내려간다(붙이기 처리가 쌓는다)


def test_rw_needed(make_user, login_as, db):  # 8.1
    make_user("qcviewer3", ["품질"]); c = login_as("qcviewer3")
    assert _save(c, [_add(1, 1)]).status_code == 403
