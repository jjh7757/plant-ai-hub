"""제품별공정별워크센터등록 (ERP 04 5.1.6절)."""

import json

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ifm.models import IfOutbox
from erp.modules.pd.models import PdRoutingType, PdWorkcenter
from erp.modules.pd.services import attach_item_routing

from .pdhelp import make_item

P = "/api/v1/pd/FrmWPDItemProcWc"


@pytest.fixture()
def base(db):
    with db() as s:
        item = make_item(s, "TPW-001", "공정별 WC 시험")
        r = s.scalars(select(PdRoutingType).where(PdRoutingType.routing_cd == "CWELD")).one()
        attach_item_routing(s, item_seq=item, routing_seq=r.routing_seq)
        wcs = {w.wc_cd: w.wc_seq for w in s.scalars(select(PdWorkcenter))}
        return {"item": item, "routing": r.routing_seq, "wc": wcs}


def _head(base):
    return {"item_seq": base["item"], "routing_seq": base["routing"]}


def _add(step, wc, **kw):
    return {"_state": "A", "step_no": step, "wc_seq": wc, **kw}


def _save(c, base, rows, head=True):
    return c.post(f"{P}/save", json={"head": _head(base) if head else None, "sheets": {"sheet1": rows}})


def _open(c, base):
    return c.post(f"{P}/query", json={"cond": {}, "key": _head(base)}).json()


def _live(db, prefix):
    with db() as s:
        return [json.loads(o.payload)["rows"][0] for o in s.scalars(select(IfOutbox))
                if o.if_key.startswith(prefix) and o.state == code("1010", "대기")]


def test_def(admin):  # 5.1.6 조회조건과 시트
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["cond"]] == ["품명", "품번", "공정흐름유형", "공정흐름차수"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "순서", "공정", "워크센터", "기본여부", "공정품명", "공정품번", "표준작업시간(분)"]
    assert d["head"]["key"] == ["item_seq", "routing_seq"]


def test_save_query_and_default_per_step(admin, db, base):  # 5.1.6 한 공정에 여러 워크센터, 하나가 기본, IF-MES-01 item-proc-wcs
    wc = base["wc"]
    r = _save(admin, base, [_add(10, wc["WC150"], proc_item_name="용접 완료 코일", proc_item_no="TPW-001-P50", std_time_min=120),
                            _add(10, wc["WC151"]), _add(20, wc["WC170"])])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "is_default"  # 순서 10에 기본이 없고 둘 이상
    r = _save(admin, base, [_add(10, wc["WC150"], is_default=True, proc_item_name="용접 완료 코일", proc_item_no="TPW-001-P50",
                                 std_time_min=120), _add(10, wc["WC151"]), _add(20, wc["WC170"])])
    assert r.status_code == 200, r.text
    q = _open(admin, base)
    assert q["head"]["item_no"] == "TPW-001" and q["head"]["routing_cd"] == "CWELD" and q["head"]["routing_rev"] == "01"
    rows = q["sheets"]["sheet1"]["rows"]
    assert [(x["step_no"], x["wc_cd"], x["is_default"], x["proc_nm"]) for x in rows] == [
        (10, "WC150", True, "용접"), (10, "WC151", False, "용접"), (20, "WC170", True, "비파괴검사")]
    assert rows[0]["proc_item_name"] == "용접 완료 코일" and rows[0]["std_time_min"] == 120
    sent = {x["wc_cd"]: x for x in _live(db, "item-proc-wcs:TPW-001:")}
    assert set(sent) == {"WC150", "WC151", "WC170"} and sent["WC150"]["is_default"] is True
    assert sent["WC150"]["routing_cd"] == "CWELD" and sent["WC150"]["step_no"] == 10 and sent["WC150"]["proc_item_no"] == "TPW-001-P50"
    # 다른 줄을 기본으로 켜면 먼저 기본이던 줄은 자동으로 꺼진다
    rows[1]["_state"] = "U"; rows[1]["is_default"] = True
    assert _save(admin, base, [rows[1]]).status_code == 200
    assert {x["wc_cd"]: x["is_default"] for x in _open(admin, base)["sheets"]["sheet1"]["rows"] if x["step_no"] == 10} == {"WC150": False, "WC151": True}
    # 둘 이상 켜면 거절
    rows = _open(admin, base)["sheets"]["sheet1"]["rows"]
    for x in rows[:2]:
        x["_state"] = "U"; x["is_default"] = True
    assert _save(admin, base, rows[:2]).status_code == 422


def test_no_query_key_opens_first_match(admin, base):  # 규격 2.0 키 없는 조회는 조건에 맞는 첫 한 건
    assert _save(admin, base, [_add(10, base["wc"]["WC150"])]).status_code == 200
    q = admin.post(f"{P}/query", json={"cond": {"item_no": "TPW-001"}}).json()
    assert q["head"]["item_seq"] == base["item"] and len(q["sheets"]["sheet1"]["rows"]) == 1
    none = admin.post(f"{P}/query", json={"cond": {"item_no": "NOPE-NOPE"}}).json()
    assert none["head"] is None and none["sheets"]["sheet1"]["rows"] == []


def test_step_must_belong_to_routing_and_item_must_have_it(admin, db, base):  # 5.1.6 순서는 그 유형·차수의 공정 순서, 품목에 붙은 유형만
    r = _save(admin, base, [_add(15, base["wc"]["WC150"])])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "step_no"
    with db() as s:
        harp = s.scalars(select(PdRoutingType).where(PdRoutingType.routing_cd == "HARP")).one().routing_seq
    r = admin.post(f"{P}/save", json={"head": {"item_seq": base["item"], "routing_seq": harp}, "sheets": {"sheet1": [_add(10, base["wc"]["WC110"])]}})
    assert r.status_code == 422 and "붙지 않은" in r.json()["message"]
    assert _save(admin, base, [_add(10, base["wc"]["WC150"])], head=False).status_code == 422


def test_duplicate_and_unused_workcenter(admin, db, base):  # 5.1.6 같은 순서·같은 워크센터는 한 번, 사용하지 않는 워크센터 불가
    assert _save(admin, base, [_add(10, base["wc"]["WC150"])]).status_code == 200
    r = _save(admin, base, [_add(10, base["wc"]["WC150"])])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "wc_seq"
    with db() as s:
        s.scalars(select(PdWorkcenter).where(PdWorkcenter.wc_cd == "WC160")).one().use_yn = False
    r = _save(admin, base, [_add(10, base["wc"]["WC160"])])
    assert r.status_code == 422 and "사용하지 않는" in r.json()["errors"][0]["message"]


def test_delete_row_sends_deleted_and_repicks_default(admin, db, base):  # 5.1.6 기본 줄을 지우면 남은 한 줄이 기본, 지운 줄은 deleted로
    wc = base["wc"]
    assert _save(admin, base, [_add(10, wc["WC150"], is_default=True), _add(10, wc["WC151"])]).status_code == 200
    rows = _open(admin, base)["sheets"]["sheet1"]["rows"]
    rows[0]["_state"] = "D"
    assert _save(admin, base, [rows[0]]).status_code == 200
    left = _open(admin, base)["sheets"]["sheet1"]["rows"]
    assert [(x["wc_cd"], x["is_default"]) for x in left] == [("WC151", True)]
    live = {x["wc_cd"]: x for x in _live(db, "item-proc-wcs:TPW-001:")}
    assert live["WC150"].get("deleted") is True and live["WC151"]["is_default"] is True


def test_rw_needed(make_user, login_as, base):  # 8.1
    make_user("qcviewer5", ["품질"])
    assert _save(login_as("qcviewer5"), base, [_add(10, base["wc"]["WC150"])]).status_code == 403
