"""프로젝트배부기준등록 (ERP 06 5.8절, 7.11절)."""

import json

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from erp.modules.co.models import CoAllocBasis, CoAllocBasisValue, CoClose, CoCostCenter
from erp.modules.da.models import DaAccUnit

from tests.pj.projectkit import create_project, make_confirmed_project

P = "/api/v1/co/FrmWCOPjtAllocBasis"
YM = "202612"


@pytest.fixture()
def env(admin, db):
    with db() as s:
        acc = s.scalars(select(DaAccUnit).order_by(DaAccUnit.acc_unit_seq)).first().acc_unit_seq
        basis = s.scalars(select(CoAllocBasis).where(CoAllocBasis.basis_name == "정률법")).one().basis_seq
        auto = s.scalars(select(CoAllocBasis).where(CoAllocBasis.basis_name == "프로젝트 공수")).one().basis_seq
        wc = s.scalars(select(CoCostCenter).where(CoCostCenter.src_wc_seq.is_not(None)).order_by(CoCostCenter.cc_code)).all()
        kinds = {k: code("8007", k, session=s) for k in ("코스트센터", "프로젝트", "호기")}
    pjt = make_confirmed_project(admin, db, units=2)
    return {"acc": acc, "basis": basis, "auto": auto, "wc": [c.cc_seq for c in wc[:3]], "kinds": kinds, "pjt": pjt}


def _cond(env, ym=YM, basis=None):
    return {"acc_unit_seq": env["acc"], "yyyymm": ym, "basis_seq": basis or env["basis"]}


def _q(c, env, **kw):
    r = c.post(f"{P}/query", json={"cond": _cond(env, **kw)})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def _row(env, kind, target, value="10", **kw):
    return {"_state": "A", "acc_unit_seq": env["acc"], "yyyymm": YM, "basis_seq": env["basis"],
            "target_kind": env["kinds"][kind], "target_seq": target, "basis_value": value, **kw}


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": rows}})


def test_def(admin):  # 5.8 머리·시트·버튼
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["cond"]] == ["회계단위", "원가연월", "배부기준"]
    assert [a["label"] for a in d["actions"]] == ["전월데이터복사"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "보내는 코스트센터", "받는 대상구분", "받는 대상", "프로젝트번호", "호기품명", "배부기준값"]


def test_query_needs_conditions(admin):
    r = admin.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 422


def test_save_three_target_kinds_and_resave(admin, db, env):  # 5.8 시트: 받는 대상 = 코스트센터·프로젝트·호기
    pjt = env["pjt"]
    rows = [_row(env, "코스트센터", env["wc"][0], "30", from_cc_seq=env["wc"][1]),
            _row(env, "프로젝트", pjt.pjt_seq, "40"),
            _row(env, "호기", pjt.unit_seqs[0], "50.5", from_cc_seq=env["wc"][2])]
    r = _save(admin, rows)
    assert r.status_code == 200 and "3건" in r.json()["message"], r.text
    got = {x["target_kind_nm"]: x for x in _q(admin, env)}
    cc = got["코스트센터"]
    assert cc["target_seq"] == env["wc"][0] and cc["from_cc_seq"] == env["wc"][1] and cc["from_cc_nm"] and cc["basis_value"] == "30"
    pj = got["프로젝트"]
    assert pj["target_seq"] == pjt.pjt_seq and pj["pjt_no"] == pjt.pjt_no and pj["from_cc_seq"] is None  # 보내는 쪽 비움 = 공통
    un = got["호기"]
    assert un["target_seq"] == pjt.unit_seqs[0] and un["pjt_no"] == pjt.pjt_no and un["unit_name"] and un["basis_value"] == "50.5"
    with db() as s:  # 풀어 넣은 칸: 프로젝트·호기는 받는 코스트센터가 그 프로젝트의 활동센터
        vals = {code_: v for v in s.scalars(select(CoAllocBasisValue).where(CoAllocBasisValue.yyyymm == YM, CoAllocBasisValue.basis_seq == env["basis"]))
                for code_ in [v.target_kind]}
        act = s.scalars(select(CoCostCenter).where(CoCostCenter.src_pjt_seq == pjt.pjt_seq)).one().cc_seq
        v_pj, v_un = vals[env["kinds"]["프로젝트"]], vals[env["kinds"]["호기"]]
        assert v_pj.to_cc_seq == act and v_pj.pjt_seq == pjt.pjt_seq and v_pj.unit_seq is None and v_pj.is_manual
        assert v_un.to_cc_seq == act and v_un.pjt_seq == pjt.pjt_seq and v_un.unit_seq == pjt.unit_seqs[0]
    r = _save(admin, [{**x, "_state": "U"} for x in _q(admin, env)])  # 다시 저장해도 같다
    assert r.status_code == 200, r.text
    assert {x["target_kind_nm"]: (x["target_seq"], x["basis_value"]) for x in _q(admin, env)} == {k: (v["target_seq"], v["basis_value"]) for k, v in got.items()}


def test_update_and_delete_row(admin, env):
    assert _save(admin, [_row(env, "코스트센터", env["wc"][0], "5")]).status_code == 200
    (row,) = _q(admin, env)
    assert _save(admin, [{**row, "_state": "U", "basis_value": "7.25"}]).status_code == 200
    assert _q(admin, env)[0]["basis_value"] == "7.25"
    assert _save(admin, [{**row, "_state": "D"}]).status_code == 200
    assert _q(admin, env) == []


def test_other_months_and_bases_are_separate(admin, env):
    assert _save(admin, [_row(env, "코스트센터", env["wc"][0])]).status_code == 200
    assert _q(admin, env, ym="202701") == []


def test_duplicate_target_is_rejected(admin, env):
    assert _save(admin, [_row(env, "코스트센터", env["wc"][0], from_cc_seq=env["wc"][1])]).status_code == 200
    r = _save(admin, [_row(env, "코스트센터", env["wc"][0], from_cc_seq=env["wc"][1])])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "target_seq"
    assert _save(admin, [_row(env, "코스트센터", env["wc"][0], from_cc_seq=env["wc"][2])]).status_code == 200  # 보내는 쪽이 다르면 다른 행
    r = _save(admin, [_row(env, "프로젝트", env["pjt"].pjt_seq), _row(env, "프로젝트", env["pjt"].pjt_seq)])
    assert r.status_code == 422


def test_validations(admin, env):
    r = _save(admin, [_row(env, "코스트센터", env["wc"][0], "-1")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "basis_value"
    r = _save(admin, [_row(env, "코스트센터", 99999999)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "target_seq"
    r = _save(admin, [_row(env, "호기", 99999999)])
    assert r.status_code == 422
    r = _save(admin, [_row(env, "코스트센터", env["wc"][0], target_kind=None)])
    assert r.status_code == 422


def test_only_manual_pjt_bases_accept_values(admin, env):  # 5.8 머리: 자동계산 아님 + 프로젝트배부사용
    r = _save(admin, [{**_row(env, "코스트센터", env["wc"][0]), "basis_seq": env["auto"]}])
    assert r.status_code == 422 and "자동계산" in r.json()["message"]
    h = admin.get("/api/v1/sy/codehelp/co_basis").json()["rows"]
    names = {x["co_basis_nm"] for x in h}
    assert "정률법" in names and "프로젝트 공수" not in names


def test_unconfirmed_project_is_rejected(admin, db, env):  # 02 8.3·4.2: 확정되지 않은 프로젝트
    pjt = create_project(admin, db, units=1)
    r = _save(admin, [_row(env, "프로젝트", pjt.pjt_seq)])
    assert r.status_code == 409 and "확정" in r.json()["message"]


def test_project_data_authority(admin, make_user, login_as, env):  # 02 8.3: 프로젝트권한이 없는 사람은 그 프로젝트를 못 넣는다
    make_user("co_cost1", ["원가"])
    c = login_as("co_cost1")
    assert c.get(f"{P}/def").json()["auth"]["can_rw"] is True
    r = _save(c, [_row(env, "프로젝트", env["pjt"].pjt_seq)])
    assert r.status_code == 403
    assert _save(c, [_row(env, "코스트센터", env["wc"][0])]).status_code == 200  # 코스트센터는 프로젝트 권한과 무관


def test_closed_month_blocks_everything(admin, db, env):  # 7.11: 원가 마감된 달의 값은 고치지 못한다
    assert _save(admin, [_row(env, "코스트센터", env["wc"][0])]).status_code == 200
    (row,) = _q(admin, env)
    with db() as s:
        s.add(CoClose(acc_unit_seq=env["acc"], yyyymm=YM, close_kind=code("8004", "PJT", session=s), is_closed=True, closed_at=clock.now()))
    for body in ([_row(env, "코스트센터", env["wc"][1])], [{**row, "_state": "U", "basis_value": "99"}], [{**row, "_state": "D"}]):
        r = _save(admin, body)
        assert r.status_code == 409 and "마감" in r.json()["message"], r.text
    assert _q(admin, env)[0]["basis_value"] == "10"  # 조회는 된다
    r = admin.post(f"{P}/actions/copy_prev", json={"cond": _cond(env)})  # 마감된 달로는 가져오지 못한다
    assert r.status_code == 409 and "마감" in r.json()["message"]
    assert admin.post(f"{P}/actions/copy_prev", json={"cond": _cond(env, ym="202701")}).status_code == 200  # 마감된 달에서 가져오는 것은 된다


def test_copy_prev_month(admin, env):  # 5.8 [전월데이터복사]: 전월 값을 새 행으로 가져온다(저장은 사용자가)
    pjt = env["pjt"]
    r = admin.post(f"{P}/actions/copy_prev", json={"cond": _cond(env)})
    assert r.status_code == 422 and "넣은 값이 없습니다" in r.json()["message"]
    prev = [{**_row(env, "코스트센터", env["wc"][0], "11", from_cc_seq=env["wc"][1]), "yyyymm": "202611"},
            {**_row(env, "프로젝트", pjt.pjt_seq, "22"), "yyyymm": "202611"}]
    assert _save(admin, prev).status_code == 200
    r = admin.post(f"{P}/actions/copy_prev", json={"cond": _cond(env)})
    assert r.status_code == 200, r.text
    body = r.json()
    new = body["rows"]["sheet1"]
    assert len(new) == 2 and {x["_state"] for x in new} == {"A"} and {x["yyyymm"] for x in new} == {YM}
    assert {x["basis_value"] for x in new} == {"11", "22"} and _q(admin, env) == []  # 아직 저장 전
    assert _save(admin, [{**x, "basis_value": x["basis_value"]} for x in new]).status_code == 200
    assert {x["basis_value"] for x in _q(admin, env)} == {"11", "22"}
    again = admin.post(f"{P}/actions/copy_prev", json={"cond": _cond(env)})
    assert again.status_code == 409  # 이미 값이 있으면 거절


def test_permissions(make_user, login_as, env):
    make_user("co_acc7", ["회계"])
    c = login_as("co_acc7")
    assert c.get(f"{P}/def").json()["auth"]["can_rw"] is False
    assert _save(c, [_row(env, "코스트센터", env["wc"][0])]).status_code == 403
    assert c.post(f"{P}/query", json={"cond": _cond(env)}).status_code == 200


def test_target_codehelp_follows_the_kind(admin, env):  # 받는 대상 코드도움은 구분에 따라 코스트센터·프로젝트·호기를 낸다
    import json

    def help_(kind, q=""):
        r = admin.get("/api/v1/sy/codehelp/co_target", params={"q": q, "program_id": "FrmWCOPjtAllocBasis",
                                                               "ctx": json.dumps({"target_kind": env["kinds"][kind]})})
        assert r.status_code == 200, r.text
        return {x["co_target_seq"]: x for x in r.json()["rows"]}

    pjt = env["pjt"]
    assert set(env["wc"]) <= set(help_("코스트센터"))
    assert pjt.pjt_seq in help_("프로젝트", pjt.pjt_no) and help_("프로젝트", pjt.pjt_no)[pjt.pjt_seq]["co_target_cd"] == pjt.pjt_no
    assert set(pjt.unit_seqs) <= set(help_("호기", pjt.pjt_no))
    assert admin.get("/api/v1/sy/codehelp/co_target", params={"ctx": "{}"}).json()["rows"] == []
    assert env["wc"][0] in {x["co_cc_seq"] for x in admin.get("/api/v1/sy/codehelp/co_cc").json()["rows"]}


# ---------------------------------------------------------------- 설계서 대조 검토 지적: 행의 소속 대조·프로젝트 권한

PREV = "202611"


def _closed_month_value(admin, db, env):
    """전월(PREV)에 수기 값을 하나 넣고 그 달을 원가 마감한다. 값의 행을 돌려준다."""
    assert _save(admin, [{**_row(env, "코스트센터", env["wc"][0], "10"), "yyyymm": PREV}]).status_code == 200
    (row,) = admin.post(f"{P}/query", json={"cond": _cond(env, ym=PREV)}).json()["sheets"]["sheet1"]["rows"]
    with db() as s:
        s.add(CoClose(acc_unit_seq=env["acc"], yyyymm=PREV, close_kind=code("8004", "PJT", session=s), is_closed=True, closed_at=clock.now()))
    return row


def _value(db, seq):
    with db() as s:
        v = s.get(CoAllocBasisValue, seq)
        return None if v is None else (v.acc_unit_seq, v.yyyymm, v.basis_seq, v.basis_value, v.is_manual, v.run_seq)


def test_delete_closed_month_row_with_open_month_label_is_rejected(admin, db, env):  # 마감된 달의 행을 열린 달 이름표로 지우는 우회
    row = _closed_month_value(admin, db, env)
    r = _save(admin, [{**row, "_state": "D", "yyyymm": YM}])
    assert r.status_code in (409, 422), r.text
    assert _value(db, row["basis_value_seq"]) is not None


def test_update_cannot_move_row_to_other_month_or_basis(admin, db, env):  # 수정은 키 칸(회계단위·원가연월·배부기준)을 옮기지 못한다
    assert _save(admin, [_row(env, "코스트센터", env["wc"][0], "10")]).status_code == 200
    (row,) = _q(admin, env)
    for patch in ({"yyyymm": "202701"}, {"basis_seq": env["auto"]}):
        r = _save(admin, [{**row, "_state": "U", "basis_value": "99", **patch}])
        assert r.status_code in (409, 422), r.text
        got = _value(db, row["basis_value_seq"])
        assert got[1] == YM and got[2] == env["basis"] and str(got[3]) in ("10", "10.00000"), got


def test_update_closed_month_row_with_open_month_label_is_rejected(admin, db, env):
    row = _closed_month_value(admin, db, env)
    r = _save(admin, [{**row, "_state": "U", "yyyymm": YM, "basis_value": "99"}])
    assert r.status_code in (409, 422), r.text
    got = _value(db, row["basis_value_seq"])
    assert got[1] == PREV and str(got[3]) in ("10", "10.00000")


def test_auto_rows_cannot_be_updated_or_deleted(admin, db, env):  # 자동 집계 행은 수기 행으로 바뀌거나 지워지지 않는다
    with db() as s:
        v = CoAllocBasisValue(acc_unit_seq=env["acc"], yyyymm=YM, basis_seq=env["basis"], target_kind=env["kinds"]["코스트센터"],
                              to_cc_seq=env["wc"][0], basis_value=5, is_manual=False, run_seq=None)
        s.add(v)
        s.flush()
        seq = v.basis_value_seq
    row = {"basis_value_seq": seq, "acc_unit_seq": env["acc"], "yyyymm": YM, "basis_seq": env["basis"], "target_kind": env["kinds"]["코스트센터"],
           "target_seq": env["wc"][0], "basis_value": "77", "updated_at": None}
    for state in ("U", "D"):
        r = _save(admin, [{**row, "_state": state}])
        assert r.status_code in (409, 422), (state, r.text)
    got = _value(db, seq)
    assert got is not None and got[4] is False and str(got[3]) in ("5", "5.00000")


def test_project_row_of_forbidden_project_cannot_be_changed_or_seen(admin, db, make_user, login_as, env):  # 기존 행의 프로젝트에도 권한을 건다
    pjt = env["pjt"]
    assert _save(admin, [_row(env, "프로젝트", pjt.pjt_seq, "40")]).status_code == 200
    (row,) = _q(admin, env)
    make_user("co_cost2", ["원가"])
    c = login_as("co_cost2")
    assert _q(c, env) == []  # 조회에서도 가려진다
    for state in ("U", "D"):
        r = _save(c, [{**row, "_state": state, "basis_value": "1"}])
        assert r.status_code == 403, (state, r.text)
    assert _value(db, row["basis_value_seq"]) is not None
    assert len(_q(admin, env)) == 1


def test_cost_center_codehelp_hides_activity_centers_of_forbidden_projects(admin, make_user, login_as, env):  # 프로젝트 활동센터(코드 = 프로젝트번호)는 프로젝트 권한으로 거른다
    r = admin.get("/api/v1/sy/codehelp/co_cc", params={"q": env["pjt"].pjt_no})
    assert r.status_code == 200
    seen_admin = {x["co_cc_cd"] for x in r.json()["rows"]}
    assert env["pjt"].pjt_no in seen_admin
    make_user("co_cost5", ["원가"])
    c = login_as("co_cost5")
    assert env["pjt"].pjt_no not in {x["co_cc_cd"] for x in c.get("/api/v1/sy/codehelp/co_cc", params={"q": env["pjt"].pjt_no}).json()["rows"]}
    got = c.get("/api/v1/sy/codehelp/co_target", params={"q": env["pjt"].pjt_no, "ctx": json.dumps({"target_kind": env["kinds"]["코스트센터"]})})
    assert env["pjt"].pjt_no not in {x["co_target_cd"] for x in got.json()["rows"]}
    assert env["wc"][0] in {x["co_cc_seq"] for x in c.get("/api/v1/sy/codehelp/co_cc").json()["rows"]}  # 일반 센터는 그대로


def test_change_log_button_shows_manual_value_history(admin, env):  # 화면이 선언한 변경내역이 실제로 남는다
    assert _save(admin, [_row(env, "코스트센터", env["wc"][0], "5")]).status_code == 200
    (row,) = _q(admin, env)
    assert _save(admin, [{**row, "_state": "U", "basis_value": "8"}]).status_code == 200
    r = admin.get("/api/v1/sy/change-log", params={"program_id": "FrmWCOPjtAllocBasis", "table": "co_alloc_basis_value", "key": str(row["basis_value_seq"])})
    assert r.status_code == 200 and len(r.json()["rows"]) >= 2, r.text  # 추가·수정


def test_every_change_log_table_declared_by_a_co_screen_is_logged():  # 화면이 ChangeLog를 선언한 테이블은 모델이 변경 이력을 켠다
    import re
    from pathlib import Path

    from erp.db import Base
    from erp.modules.co import screens as co_screens

    models = {m.class_.__tablename__: m.class_ for m in Base.registry.mappers}
    declared = set()
    for f in Path(co_screens.__file__).parent.glob("FrmW*.py"):
        for m in re.finditer(r"ChangeLog\(tables=\[([^\]]*)\]", f.read_text(encoding="utf-8")):
            declared |= set(re.findall(r'"([a-z_]+)"', m.group(1)))
    assert declared
    assert [t for t in sorted(declared) if not getattr(models[t], "__change_log__", False)] == []
