"""05-18 외부입회자등록 (05 5.26절)."""

from __future__ import annotations

import pytest

from plant_common.codes import code

from mes.modules.qi.models import QiWitness
from mes.modules.sy.models import SyDataChangeLog

from .helpers import actor, err_fields, make_cust

pytestmark = pytest.mark.usefixtures("d0118")
P = "/api/v1/mes/qi/05-18"


def _qa(make_user, login_as, db, make_plant, uid="tq18q", groups=("QAMGR",)):
    return actor(make_user, login_as, db, make_plant, uid, groups)[0]


def _row(db, name="문해성", party="공인검사원", **kw):
    with db() as s:
        return {"_state": "A", "witness_name": name, "cust_seq": make_cust(s, "TCUST18"), "insp_party": code("6032", party, session=s), **kw}


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"witness": rows}})


def _list(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["witness"]["rows"]


def test_def(make_user, login_as, db, make_plant):  # 5.26: 시트 열(항목명 글자 그대로), 설정 화면의 기본 버튼
    c = _qa(make_user, login_as, db, make_plant)
    d = c.get(f"{P}/def").json()["def"]
    assert d["kind"] == "설정" and d["buttons"] == ["query", "save"] and d["cond"] == []
    assert [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")] == [
        "입회자번호", "성명", "소속", "주체", "자격·직위", "연락처", "메일", "서명 견본 첨부", "프로젝트", "사용"]
    ro = {f["label"]: f.get("readonly", False) for f in d["sheets"][0]["columns"]}
    assert ro["입회자번호"] and ro["서명 견본 첨부"] and not ro["성명"]


def test_save_query_update(make_user, login_as, db, make_plant):
    c = _qa(make_user, login_as, db, make_plant)
    r = _save(c, [_row(db, phone="010-1111-2222", email="a@example.test", cert_text="공인검사원 AI-1", pjt_no="TPJ-1")])
    assert r.status_code == 200, r.text
    row = next(x for x in _list(c) if x["witness_name"] == "문해성")
    assert row["use_yn"] is True and row["insp_party_nm"] == "공인검사원" and row["cust_cd"] == "TCUST18" and row["has_sign"] is False
    r = _save(c, [{**row, "_state": "U", "use_yn": False, "phone": ""}])
    assert r.status_code == 200
    got = next(x for x in _list(c) if x["witness_name"] == "문해성")
    assert got["use_yn"] is False and got["phone"] is None
    assert _save(c, [{**got, "_state": "U", "updated_at": "2020-01-01T00:00:00"}]).status_code == 409
    assert _save(c, [{**got, "_state": "U", "witness_seq": 99999}]).status_code == 404
    assert _save(c, []).json()["message"] == "저장할 내용이 없습니다."


def test_validation_422(make_user, login_as, db, make_plant):  # 5.26: 주체는 공인검사원·발주처만, 필수 칸, 형식
    c = _qa(make_user, login_as, db, make_plant)
    r = _save(c, [_row(db, party="자체")])
    assert r.status_code == 422 and ("witness", 0, "insp_party") in err_fields(r)
    r = _save(c, [_row(db), _row(db, email="not-mail")])
    assert r.status_code == 422 and ("witness", 1, "email") in err_fields(r)
    r = _save(c, [{**_row(db), "witness_name": None}])
    assert r.status_code == 422 and ("witness", 0, "witness_name") in err_fields(r)


def test_permissions(make_user, login_as, db, make_plant):  # 8.1: VIEWER·WORKER 열 수 없음, INSPECTOR는 QI.NOTICE로 저장, 기능 없으면 403
    assert actor(make_user, login_as, db, make_plant, "tq18v", ["VIEWER"])[0].get(f"{P}/def").status_code == 403
    assert actor(make_user, login_as, db, make_plant, "tq18w", ["WORKER"])[0].get(f"{P}/def").status_code == 403
    ins = _qa(make_user, login_as, db, make_plant, "tq18i", ("INSPECTOR",))
    assert _save(ins, [_row(db, "한도경", "발주처")]).status_code == 200
    ro = _qa(make_user, login_as, db, make_plant, "tq18p", ("PRODCTL",))  # 화면은 읽기, 저장은 403
    assert ro.post(f"{P}/query", json={"cond": {}}).status_code == 200 and _save(ro, [_row(db, "x")]).status_code == 403


def test_function_needed(make_user, login_as, db, make_plant):  # 8.2 QI.NOTICE
    from mes.modules.sy.models import SyFunc, SyGroupFuncAuth

    c = _qa(make_user, login_as, db, make_plant)
    with db() as s:
        f = s.query(SyFunc).filter_by(func_cd="QI.NOTICE").one()
        for a in s.query(SyGroupFuncAuth).filter_by(func_seq=f.func_seq):
            s.delete(a)
    r = _save(c, [_row(db)])
    assert r.status_code == 403 and "QI.NOTICE" in r.json()["message"]


def test_change_log(make_user, login_as, db, make_plant):  # 5.26 @audited
    c = _qa(make_user, login_as, db, make_plant)
    _save(c, [_row(db)])
    with db() as s:
        assert s.query(SyDataChangeLog).filter_by(table_name="qi_witness").count() >= 1
        assert s.query(QiWitness).count() == 1
