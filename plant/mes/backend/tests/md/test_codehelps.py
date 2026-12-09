"""기준정보 코드도움 보충(`md/codehelps/md_more.py`): dept, item, cust, proc, wc, routing, wh."""

from __future__ import annotations

from mes import lookups
from mes.modules.sy.seed.s120_groups import add_group

from .recv_util import TS, cv, plant_row, send

H = "/api/v1/mes/sy/codehelp/"


def _feed(erp_call):
    for p in ("TP1", "TP2"):
        send(erp_call, "biz-units", plant_row(p, f"시험공장 {p}"))
    send(erp_call, "depts", {"dept_cd": "TD30", "dept_name": "시험부서", "up_dept_cd": None, "biz_unit_cd": "TP1",
                             "use_yn": True, "changed_at": TS})
    send(erp_call, "depts", {"dept_cd": "TD31", "dept_name": "닫힌부서", "up_dept_cd": None, "biz_unit_cd": "TP1",
                             "use_yn": False, "changed_at": TS})
    for no, grade in (("TW-H-1", 2), ("TW-H-2", 4)):
        send(erp_call, "items", {"item_no": no, "item_name": f"품목 {no}", "spec": "규격", "asset_name": "", "class_s": None,
                                 "base_unit_cd": "EA", "proc_type": cv("1107", "구매"), "is_lot": False, "material": "",
                                 "item_status": cv("1105", "사용"), "sec_grade": grade, "data_origin": 1, "changed_at": TS})
    send(erp_call, "items", {"item_no": "TW-H-3", "item_name": "중지품목", "item_status": cv("1105", "중지"),
                             "proc_type": cv("1107", "구매"), "sec_grade": 2, "data_origin": 1, "changed_at": TS})
    send(erp_call, "customers", {"cust_cd": "TC-H1", "cust_name": "시험거래처", "biz_reg_no": None,
                                 "trade_status": cv("1104", "거래중"), "cust_class": None, "cust_kinds": [], "changed_at": TS})
    send(erp_call, "processes", {"proc_cd": "TPH1", "proc_name": "시험공정", "proc_abbr": "", "is_proc_insp": False,
                                 "is_last_default": False, "sort_no": 1, "remark": None, "use_yn": True, "changed_at": TS})
    send(erp_call, "routings", {"routing_cd": "TWRH", "routing_name": "시험흐름", "routing_rev": "01", "rev_name": None,
                                "use_yn": True, "steps": [{"step_no": 10, "proc_cd": "TPH1", "is_last": True}], "changed_at": TS})
    for p in ("TP1", "TP2"):
        send(erp_call, "warehouses", {"wh_cd": f"TWH-{p}", "wh_name": f"창고 {p}", "biz_unit_cd": p,
                                      "wh_type": cv("1111", "자재창고"), "cust_cd": None, "use_yn": True, "changed_at": TS})
        send(erp_call, "workcenters", {"wc_cd": f"TWC-{p}", "wc_name": f"WC {p}", "wc_kind": cv("6010", "사내생산"),
                                       "biz_unit_cd": p, "prod_dept_cd": None, "os_cust_cd": None, "field_wh_cd": None,
                                       "day_capa_min": 0, "use_yn": True, "changed_at": TS})


def _rows(c, kind, q=None, ctx=None):
    import json

    params = {"q": q} if q else {}
    if ctx:
        params["ctx"] = json.dumps(ctx)
    r = c.get(H + kind, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_dept_item_cust_proc_routing(admin, erp_call):
    _feed(erp_call)
    d = _rows(admin, "dept", "TD3")
    assert [x["dept_cd"] for x in d["rows"]] == ["TD30"] and d["value"] == "dept_seq" and d["rows"][0]["dept_nm"] == "시험부서"
    i = _rows(admin, "item", "TW-H")  # 중지 품목은 안 나온다
    assert [x["item_no"] for x in i["rows"]] == ["TW-H-1", "TW-H-2"] and i["value"] == "item_seq" and i["rows"][1]["item_nm"] == "품목 TW-H-2"
    assert [x["cust_cd"] for x in _rows(admin, "cust", "TC-H")["rows"]] == ["TC-H1"]
    assert [x["proc_nm"] for x in _rows(admin, "proc", "TPH")["rows"]] == ["시험공정"]
    r = _rows(admin, "routing", "TWRH")
    assert r["rows"][0]["routing_rev"] == "01" and r["value"] == "routing_seq"


def test_item_masked_above_grade_ceiling(make_user, login_as, erp_call, db):  # 7.2 등급 상한: 상한을 넘는 품목은 품명을 가린다
    _feed(erp_call)
    with db() as s:
        add_group(s, "TGH", "시험그룹(공장 행 없음)")
    make_user("tch1", ["TGH"], plant="TP1")
    rows = {x["item_no"]: x for x in _rows(login_as("tch1"), "item", "TW-H")["rows"]}
    assert rows["TW-H-1"]["item_nm"] == "품목 TW-H-1" and rows["TW-H-2"]["item_nm"] == "***"  # 기본 상한 대외비 < 통제기술


def test_wc_wh_read_plants_only(make_user, login_as, erp_call, db):  # 공장에 매인 것은 읽기 공장만
    _feed(erp_call)
    with db() as s:
        add_group(s, "TGH", "시험그룹(공장 행 없음)")
    make_user("tch2", ["TGH"], plant="TP1")
    c = login_as("tch2")
    assert [x["wc_cd"] for x in _rows(c, "wc", "TWC-")["rows"]] == ["TWC-TP1"]
    assert [x["wh_cd"] for x in _rows(c, "wh", "TWH-")["rows"]] == ["TWH-TP1"]


def test_wc_wh_plant_ctx_and_admin(admin, erp_call, db):  # ctx.plant_seq로 그 공장 것만
    _feed(erp_call)
    from sqlalchemy import select

    from mes.modules.md.models import MdPlant

    with db() as s:
        tp2 = s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "TP2")).one().plant_seq
    assert {x["wc_cd"] for x in _rows(admin, "wc", "TWC-")["rows"]} == {"TWC-TP1", "TWC-TP2"}
    assert [x["wh_cd"] for x in _rows(admin, "wh", "TWH-", {"plant_seq": tp2})["rows"]] == ["TWH-TP2"]


def test_lookups_registered():  # fill_help용 조회 종류 routing·wh
    assert {"routing", "wh", "dept", "item", "cust", "proc", "wc"} <= set(lookups.LOOKUPS)
