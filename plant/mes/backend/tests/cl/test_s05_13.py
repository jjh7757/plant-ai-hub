"""05-13 계측기등록 (05 5.21절)."""

from __future__ import annotations

from datetime import date

import pytest

from plant_common.codes import code

from mes.modules.cl import calib_services as cs
from mes.modules.cl.models import ClGauge

from .helpers import actor, err_fields, make_calib, make_cust, make_gauge

pytestmark = pytest.mark.usefixtures("d0118")

P = "/api/v1/mes/cl/05-13"


def _qa(make_user, login_as, db, make_plant, uid="tg13q", groups=("QAMGR",), **kw):
    return actor(make_user, login_as, db, make_plant, uid, groups, **kw)


def _row(plant, no, **kw):
    return {"_state": "A", "plant_seq": plant, "gauge_no": no, "gauge_name": f"계측기 {no}", "gauge_kind": code("5525", "압력계"),
            "range_min": "0", "range_max": "10", "unit_name": "MPa", **kw}


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"gauge": rows}})


def _list(c, plant, **cond):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": plant, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["gauge"]["rows"]


def test_def(make_user, login_as, db, make_plant):  # 5.21: 버튼·조회조건·시트 열·처리 버튼·Jump (항목명 글자 그대로)
    c, _ = _qa(make_user, login_as, db, make_plant)
    d = c.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save"] and d["kind"] == "입력"
    assert [f["label"] for f in d["cond"]] == ["공장", "계측기종류", "상태", "유효상태", "위치", "소유"] and d["cond"][0]["required"] is True
    cols = [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")]
    assert cols[:5] == ["계측기번호", "이름", "종류", "제조사", "모델"]
    for lb in ("제조번호", "측정 범위 최소", "측정 범위 최대", "단위", "분해능·정확도", "위치 워크센터", "소유 협력사", "교정 주기(개월)", "마지막 교정일",
               "차기 교정일", "성적서번호", "유효상태", "상태", "비고"):
        assert lb in cols
    ro = {f["label"]: f.get("readonly", False) for f in d["sheets"][0]["columns"]}
    assert ro["마지막 교정일"] and ro["차기 교정일"] and ro["성적서번호"] and ro["유효상태"] and ro["상태"] and not ro["이름"]
    assert [a["label"] for a in d["actions"]] == ["사용중지", "사용 재개", "폐기", "라벨 출력"]
    assert [j["label"] for j in d["jumps"]] == ["교정기록", "계측기교정현황"]


def test_cond_plant_required(admin):
    r = admin.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 422 and ("cond", None, "plant_seq") in err_fields(r)


def test_save_new_and_default_cycle(make_user, login_as, db, make_plant):  # 3.4 주기 기본값, 4.3 등록 = 사용·미교정
    c, _ = _qa(make_user, login_as, db, make_plant)
    p = make_plant("TP1")
    r = _save(c, [_row(p, "TG-W1"), _row(p, "TG-W2", gauge_kind=code("5525", "열전대")), _row(p, "TG-W3", cycle_months=3)])
    assert r.status_code == 200, r.text
    rows = {x["gauge_no"]: x for x in _list(c, p)}
    assert [rows[n]["cycle_months"] for n in ("TG-W1", "TG-W2", "TG-W3")] == [6, 12, 3]
    assert rows["TG-W1"]["status_nm"] == "사용" and rows["TG-W1"]["valid_state_nm"] == "미교정" and rows["TG-W1"]["gauge_kind_nm"] == "압력계"


def test_save_duplicate_409_and_validation_422(make_user, login_as, db, make_plant):  # 5.21: 번호 중복, 필수·범위
    c, _ = _qa(make_user, login_as, db, make_plant)
    p = make_plant("TP1")
    assert _save(c, [_row(p, "TG-W4")]).status_code == 200
    r = _save(c, [_row(p, "TG-W4")])
    assert r.status_code == 409 and "TG-W4" in r.json()["message"]
    r = _save(c, [_row(p, "TG-W5", range_min="10", range_max="1")])
    assert r.status_code == 422 and ("gauge", 0, "range_max") in err_fields(r)
    r = _save(c, [{**_row(p, "TG-W6"), "range_min": None}])  # 필수 칸 비움은 틀이 먼저 거른다
    assert r.status_code == 422 and ("gauge", 0, "range_min") in err_fields(r)
    r = _save(c, [_row(p, "TG-W7"), _row(p, "TG-W8", cycle_months=0)])
    assert r.status_code == 422 and ("gauge", 1, "cycle_months") in err_fields(r)


def test_update_number_immutable_and_readonly_ignored(make_user, login_as, db, make_plant):  # 5.21 규칙 ②, 회색 칸은 요청 값을 믿지 않는다
    c, _ = _qa(make_user, login_as, db, make_plant)
    p = make_plant("TP1")
    _save(c, [_row(p, "TG-W9")])
    row = next(x for x in _list(c, p) if x["gauge_no"] == "TG-W9")
    r = _save(c, [{**row, "_state": "U", "gauge_no": "TG-W9X"}])
    assert r.status_code == 409 and "계측기번호" in r.json()["message"]
    r = _save(c, [{**row, "_state": "U", "gauge_name": "바뀜", "status": code("5526", "폐기"), "due_date": "2030-01-01", "valid_state": code("5528", "유효")}])
    assert r.status_code == 200, r.text
    got = next(x for x in _list(c, p) if x["gauge_no"] == "TG-W9")
    assert got["gauge_name"] == "바뀜" and got["status_nm"] == "사용" and got["due_date"] is None and got["valid_state_nm"] == "미교정"
    stale = {**got, "_state": "U", "updated_at": "2020-01-01T00:00:00"}
    assert _save(c, [stale]).status_code == 409  # 낙관적 잠금


def test_filters(make_user, login_as, db, make_plant):  # 5.21 조회조건: 종류·상태·유효상태·위치·소유
    c, _ = _qa(make_user, login_as, db, make_plant)
    p = make_plant("TP1")
    with db() as s:
        cust = make_cust(s, "TCUSTG")
        make_gauge(s, p, "TG-F1")
        make_gauge(s, p, "TG-F2", kind="열전대", status="사용중지")
        make_gauge(s, p, "TG-F3", owner_cust_seq=cust)
        make_calib(s, "TG-F1", date(2027, 1, 10))
    nos = lambda **k: sorted(x["gauge_no"] for x in _list(c, p, **k) if x["gauge_no"].startswith("TG-F"))  # noqa: E731
    assert nos() == ["TG-F1", "TG-F2", "TG-F3"]
    assert nos(gauge_kind=code("5525", "열전대")) == ["TG-F2"]
    assert nos(status=code("5526", "사용중지")) == ["TG-F2"]
    assert nos(valid_state=code("5528", "유효")) == ["TG-F1"]
    assert nos(owner_kind="partner") == ["TG-F3"] and nos(owner_kind="own") == ["TG-F1", "TG-F2"]


def test_status_actions(make_user, login_as, db, make_plant):  # 5.21 [사용중지]·[사용 재개]·[폐기]
    c, _ = _qa(make_user, login_as, db, make_plant)
    p = make_plant("TP1")
    _save(c, [_row(p, "TG-X1")])
    row = next(x for x in _list(c, p) if x["gauge_no"] == "TG-X1")
    act = lambda a, rows: c.post(f"{P}/actions/{a}", json={"rows": rows})  # noqa: E731
    assert act("stop", [row]).status_code == 200
    assert next(x for x in _list(c, p) if x["gauge_no"] == "TG-X1")["status_nm"] == "사용중지"
    assert act("stop", [row]).status_code == 409  # 이미 그 상태
    assert act("resume", [row]).status_code == 200
    assert act("discard", [row]).status_code == 200
    assert act("resume", [row]).status_code == 409  # 폐기는 되돌릴 수 없다
    assert act("stop", []).status_code == 422
    assert act("stop", [{"gauge_seq": 99999}]).status_code == 404


def test_label_output(make_user, login_as, db, make_plant):  # 5.21 [라벨 출력]: 계측기번호·차기 교정일 QR
    c, _ = _qa(make_user, login_as, db, make_plant)
    p = make_plant("TP1")
    with db() as s:
        make_gauge(s, p, "TG-X2", cycle=12)
        make_calib(s, "TG-X2", date(2027, 1, 10))
    row = next(x for x in _list(c, p) if x["gauge_no"] == "TG-X2")
    r = c.post(f"{P}/actions/label", json={"rows": [row]})
    lab = r.json()["result"]["labels"][0]
    assert lab["gauge_no"] == "TG-X2" and lab["due_date"] == "2028-01-09" and lab["qr"] == "TG-X2"


def test_jumps(make_user, login_as, db, make_plant):  # 5.21 Jump [교정기록](05-14)·[계측기교정현황](05-15)
    c, _ = _qa(make_user, login_as, db, make_plant)
    p = make_plant("TP1")
    _save(c, [_row(p, "TG-X3")])
    row = next(x for x in _list(c, p) if x["gauge_no"] == "TG-X3")
    for jid, target in (("to_calib", "05-14"), ("to_status", "05-15")):
        r = c.post(f"{P}/jump/{jid}", json={"rows": [row]})
        assert r.status_code == 200 and r.json()["program_id"] == target
        assert r.json()["cond"]["gauge_no"] == "TG-X3" and r.json()["cond"]["plant_seq"] == p and r.json()["cond"]["plant_cd"] == "TP1"


def test_read_only_groups_cannot_save(make_user, login_as, db, make_plant):  # 8.1: WELDENG·FOREMAN은 R
    p = make_plant("TP1")
    for uid, grp in (("tg13w", "WELDENG"), ("tg13f", "FOREMAN")):
        c, _ = actor(make_user, login_as, db, make_plant, uid, [grp])
        assert _list(c, p) is not None
        assert _save(c, [_row(p, f"TG-RO-{grp}")]).status_code == 403
        d = c.get(f"{P}/def").json()
        assert d["auth"]["can_rw"] is False and d["def"]["buttons"] == ["query"] and d["def"]["actions"][0]["label"] == "라벨 출력"
        assert c.post(f"{P}/actions/stop", json={"rows": []}).status_code == 403


def test_no_screen_permission_403(make_user, login_as, db, make_plant):  # 8.1: WORKER는 화면 권한 없음
    c, _ = actor(make_user, login_as, db, make_plant, "tg13x", ["WORKER"])
    assert c.get(f"{P}/def").status_code == 403


def test_function_permission_needed_for_save(admin, db, make_plant, make_user, login_as):  # 8.2 CL.GAUGE.EDIT: 기능 권한이 없으면 화면 읽고쓰기가 있어도 403
    from mes.modules.sy.models import SyFunc, SyGroupFuncAuth

    p = make_plant("TP1")
    c, _ = actor(make_user, login_as, db, make_plant, "tg13y", ["INSPECTOR"])
    with db() as s:  # 기능 권한 행만 지운다
        f = s.query(SyFunc).filter_by(func_cd="CL.GAUGE.EDIT").one()
        for a in s.query(SyGroupFuncAuth).filter_by(func_seq=f.func_seq):
            s.delete(a)
    r = _save(c, [_row(p, "TG-FN")])
    assert r.status_code == 403 and "CL.GAUGE.EDIT" in r.json()["message"]
    assert c.post(f"{P}/actions/stop", json={"rows": [{"gauge_seq": 1}]}).status_code == 403


def test_plant_data_scope(make_user, login_as, db, make_plant):  # 8.3: 읽기 공장만 조회, 쓰기 공장만 저장
    p, p2 = make_plant("TP1"), make_plant("TP2")
    c, _ = actor(make_user, login_as, db, make_plant, "tg13d", ["QAMGR"], rw=(), r=("TP1",))
    assert _list(c, p) == []  # 읽기 공장이라 조회는 된다
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": p2}}).status_code == 403  # 읽기 권한 없는 공장
    assert _save(c, [_row(p, "TG-DS")]).status_code == 403  # 읽기만 있는 공장에는 저장 못 함
    c2, _ = actor(make_user, login_as, db, make_plant, "tg13e", ["QAMGR"], rw=("TP2",))
    assert _save(c2, [_row(p2, "TG-DS2")]).status_code == 200
    with db() as s:
        assert s.query(ClGauge).filter_by(gauge_no="TG-DS2").one().plant_seq == p2


def test_change_log_recorded(make_user, login_as, db, make_plant):  # 6.0 `cl_gauge` 변경 기록(@audited) — 모델의 __change_log__
    from mes.modules.sy.models import SyDataChangeLog

    c, _ = _qa(make_user, login_as, db, make_plant)
    p = make_plant("TP1")
    _save(c, [_row(p, "TG-CL")])
    with db() as s:
        assert s.query(SyDataChangeLog).filter_by(table_name="cl_gauge").count() >= 1
