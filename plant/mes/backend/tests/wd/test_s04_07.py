"""04-07 용접재료기준등록 화면(04 5.15절, 7.7절, 8.1절)."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from mes.modules.md.models import MdItem, MdPlant
from mes.modules.md.seed.s310_accounts import DEMO_PASSWORD
from mes.modules.sy.models import SyDataChangeLog
from mes.modules.wd.models import WdConsumable

from .cons_helpers import ITEM, ITEM2, build, make_cons, screen_post, user_as

P = "04-07"


def _ids(db):
    with db() as s:
        return {"item": s.scalars(select(MdItem.item_seq).where(MdItem.item_no == ITEM)).one(),
                "item2": s.scalars(select(MdItem.item_seq).where(MdItem.item_no == ITEM2)).one(),
                "plant": s.scalars(select(MdPlant.plant_seq).where(MdPlant.biz_unit_cd == "P1")).one()}


def _row(item_seq, **kw):
    r = {"_state": "A", "item_seq": item_seq, "sfa_spec": "SFA-5.18", "aws_class": "ER70S-2", "f_no": "6", "a_no": "1",
         "form": "4511003", "dia_mm": "2.4", "processes": "4501001", "brand": "시험", "dry_required": True, "dry_temp_c": 300,
         "dry_hours": "1", "hold_oven_temp_c": 150, "quiver_temp_c": 70, "exposure_hours": "4", "redry_max": 1, "use_yn": True}
    r.update(kw)
    return r


def _save(c, rows):
    return screen_post(c, P, "save", {"head": None, "sheets": {"cons": rows}})


def _query(c, plant, **cond):
    r = screen_post(c, P, "query", {"cond": {"plant_seq": plant, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["cons"]["rows"]


def test_def_buttons_and_columns(make_user, login_as):  # 5.15 버튼: 신규·조회·저장·행삭제(삭제 없음), 시트 열
    c = user_as(make_user, login_as, "t_c07_a", ["WELDENG"])
    d = c.get(f"/api/v1/mes/wd/{P}/def").json()["def"]
    assert d["name"] == "용접재료기준등록" and d["buttons"] == ["new", "query", "save", "delete_row"]
    assert d["cond"][0]["name"] == "plant_seq"
    names = [f["name"] for f in d["sheets"][0]["columns"]]
    assert names[:4] == ["cons_seq", "item_seq", "sfa_spec", "aws_class"] and "redry_max" in names and "storage_note" in names
    assert next(f for f in d["sheets"][0]["columns"] if f["name"] == "processes")["type"] == "multi"


def test_save_query_and_change_log(db, make_user, login_as):  # 5.15 저장·조회, 6.0 @audited(데이터 변경 기록)
    ids = _ids(db)
    c = user_as(make_user, login_as, "t_c07_b", ["WELDENG"])
    r = _save(c, [_row(ids["item"], storage_note="건조 보관")])
    assert r.status_code == 200, r.text
    rows = _query(c, ids["plant"])
    assert len(rows) == 1 and rows[0]["item_no"] == ITEM and rows[0]["aws_class"] == "ER70S-2" and rows[0]["dry_hours"] == "1"
    assert rows[0]["form_nm"] == "솔리드와이어" and rows[0]["processes"] == "4501001" and rows[0]["updated_by_nm"]
    seq = rows[0]["cons_seq"]
    upd = {**rows[0], "_state": "U", "aws_class": "ER70S-6", "exposure_hours": "6"}
    assert _save(c, [upd]).status_code == 200
    assert _query(c, ids["plant"])[0]["aws_class"] == "ER70S-6"
    with db() as s:
        assert s.scalar(select(SyDataChangeLog.log_seq).where(SyDataChangeLog.table_name == "wd_consumable").limit(1)) is not None
        assert s.get(WdConsumable, seq).exposure_hours == 6


def test_rules_422(db, make_user, login_as):  # 5.15 규칙 ①(품목당 한 행) ②(건조 필요면 온도·시간)
    ids = _ids(db)
    c = user_as(make_user, login_as, "t_c07_c", ["WELDENG"])
    assert _save(c, [_row(ids["item"])]).status_code == 200
    dup = _save(c, [_row(ids["item"])])
    assert dup.status_code == 422 and any(e["field"] == "item_seq" and "이미 있습니다" in e["message"] for e in dup.json()["errors"])
    bad = _save(c, [_row(ids["item2"], dry_temp_c=None, dry_hours=None)])
    assert bad.status_code == 422 and {e["field"] for e in bad.json()["errors"]} == {"dry_temp_c", "dry_hours"}
    no_dry = _save(c, [_row(ids["item2"], dry_required=False, dry_temp_c=None, dry_hours=None, exposure_hours=None)])
    assert no_dry.status_code == 200  # 건조가 필요 없으면 온도·시간은 비워도 된다
    miss = _save(c, [_row(None)])
    assert miss.status_code == 422  # 품목★
    badproc = _save(c, [_row(ids["item2"], processes="4503001")])
    assert badproc.status_code == 422
    assert _save(c, [_row(ids["item2"], dia_mm="0")]).status_code == 422


def test_delete_row_blocked_by_records(db, pop_worker, make_user, login_as):  # 5.15 [행삭제](불출 기록이 없을 때), 품목은 못 바꾼다
    b = build(db, pop_worker, dry=False)
    with db() as s:
        from mes.modules.wd import cons_services as cs

        cs.cons_issue(b.tag_seq, b.worker, b.wo_seq, "1", crew_seq=b.crew_seq, now=clock.now(), session=s)
    ids = _ids(db)
    c = user_as(make_user, login_as, "t_c07_d", ["WELDENG"])
    rows = _query(c, ids["plant"])
    mine = next(r for r in rows if r["cons_seq"] == b.cons_seq)
    assert _save(c, [{**mine, "_state": "D"}]).status_code == 409
    chg = _save(c, [{**mine, "_state": "U", "item_seq": ids["item2"]}])
    assert chg.status_code == 422 and chg.json()["errors"][0]["field"] == "item_seq"
    with db() as s:
        fresh = make_cons(s, ITEM2)
        seq = fresh.cons_seq
    rows = _query(c, ids["plant"])
    free = next(r for r in rows if r["cons_seq"] == seq)
    assert _save(c, [{**free, "_state": "D"}]).status_code == 200
    assert all(r["cons_seq"] != seq for r in _query(c, ids["plant"]))


def test_query_conditions(db, make_user, login_as):  # 5.15 조회조건: 재료 규격·재료 분류·프로세스·형태·사용만
    ids = _ids(db)
    with db() as s:
        make_cons(s, ITEM, aws_class="ER70S-2", sfa_spec="SFA-5.18")
        make_cons(s, ITEM2, aws_class="ER90S-B3", sfa_spec="SFA-5.28", processes=code("4501", "SMAW", session=s), use_yn=False,
                  form=code("4511", "피복봉", session=s))
    c = user_as(make_user, login_as, "t_c07_e", ["WELDENG"])
    assert len(_query(c, ids["plant"])) == 2
    assert [r["aws_class"] for r in _query(c, ids["plant"], aws_class="B3")] == ["ER90S-B3"]
    assert [r["aws_class"] for r in _query(c, ids["plant"], sfa_spec="5.18")] == ["ER70S-2"]
    assert [r["aws_class"] for r in _query(c, ids["plant"], process="4501002")] == ["ER90S-B3"]  # SMAW
    assert [r["aws_class"] for r in _query(c, ids["plant"], form="4511002")] == ["ER90S-B3"]
    assert [r["aws_class"] for r in _query(c, ids["plant"], only_use=True)] == ["ER70S-2"]


def test_permissions(db, make_user, login_as, make_plant):  # 8.1: WELDENG RW, FOREMAN r(읽기만), WORKER 화면 없음, 다른 공장 403
    ids = _ids(db)
    w = user_as(make_user, login_as, "t_c07_f", ["WELDENG"])
    assert _save(w, [_row(ids["item"])]).status_code == 200
    fm = login_as("190027", DEMO_PASSWORD)
    assert screen_post(fm, P, "query", {"cond": {"plant_seq": ids["plant"]}}).status_code == 200
    assert _save(fm, [_row(ids["item2"])]).status_code == 403  # 읽기 권한만
    wk = user_as(make_user, login_as, "t_c07_g", ["WORKER"])
    assert screen_post(wk, P, "query", {"cond": {"plant_seq": ids["plant"]}}).status_code == 403
    other = make_plant("TP7")
    assert screen_post(w, P, "query", {"cond": {"plant_seq": other}}).status_code == 403  # 데이터 권한
