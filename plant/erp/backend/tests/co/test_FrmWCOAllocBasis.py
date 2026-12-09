"""배부기준등록 (ERP 06 5.7절, 3.6절)."""

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.co.models import CoAllocBasis, CoAllocBasisValue

P = "/api/v1/co/FrmWCOAllocBasis"


def _list(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return {x["basis_name"]: x for x in r.json()["sheets"]["sheet1"]["rows"]}


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": rows}})


def test_def(admin):  # 5.7 시트 항목
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "배부기준", "자동계산여부", "제조배부사용", "판관배부사용", "프로젝트배부사용", "전사공통 판관배부 사용", "조합배부사용",
        "배부기준원천", "원천구분", "순서", "배부기준설명"]


def test_seed_matches_section_3_6(admin):  # 3.6 표
    rows = _list(admin)
    pj = rows["프로젝트 공수"]
    assert pj["is_auto"] and pj["use_pjt"] and not pj["use_mfg"] and not pj["use_sga"] and pj["basis_source"] == "PJT_LABOR"
    assert rows["인원수"]["use_mfg"] and rows["인원수"]["use_sga"] and rows["인원수"]["use_pjt"]
    assert rows["정률법"]["is_auto"] is False and rows["정률법"]["use_pjt"] and rows["정률법"]["use_mfg"]
    assert rows["작업공수"]["use_mfg"] and not rows["작업공수"]["use_pjt"]


def test_resave_seed_unchanged(admin, db):  # seed를 화면으로 다시 저장해도 같다
    rows = _list(admin)
    with db() as s:
        before = sorted((b.basis_name, b.is_auto, b.use_mfg, b.use_sga, b.use_pjt, b.use_corp_sga, b.is_combo, b.basis_source, b.sort_no, b.is_system)
                        for b in s.scalars(select(CoAllocBasis)))
    r = _save(admin, [{**v, "_state": "U"} for v in rows.values()])
    assert r.status_code == 200, r.text
    with db() as s:
        assert before == sorted((b.basis_name, b.is_auto, b.use_mfg, b.use_sga, b.use_pjt, b.use_corp_sga, b.is_combo, b.basis_source, b.sort_no, b.is_system)
                                for b in s.scalars(select(CoAllocBasis)))


def test_add_manual_basis(admin, db):  # 화면에서 더하는 기준은 자동계산이 아닌 수기 기준
    r = _save(admin, [{"_state": "A", "basis_name": "시험 배부기준", "is_auto": True, "use_pjt": True, "basis_source": "HACK",
                       "basis_desc": "시험", "use_mfg": False}])
    assert r.status_code == 200, r.text
    row = _list(admin)["시험 배부기준"]
    assert row["is_auto"] is False and row["is_system"] is False and row["basis_source"] is None and row["use_pjt"] is True
    assert row["source_kind_nm"] == "ERP" and row["sort_no"] >= 11


def test_duplicate_name_and_required(admin):
    r = _save(admin, [{"_state": "A", "basis_name": "프로젝트 공수"}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "basis_name"
    r = _save(admin, [{"_state": "A", "basis_name": "중복 시험"}, {"_state": "A", "basis_name": "중복 시험"}])
    assert r.status_code == 422
    assert _save(admin, [{"_state": "A", "basis_name": ""}]).status_code == 422


def test_system_row_flags_editable_but_name_locked(admin):  # 시스템 행: 사용 칸은 고치고 이름·원천은 고정
    row = _list(admin)["프로젝트 직접비"]
    r = _save(admin, [{**row, "_state": "U", "basis_name": "다른 이름"}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "basis_name"
    r = _save(admin, [{**row, "_state": "U", "use_mfg": True, "basis_desc": "고친 설명", "basis_source": "X", "is_auto": False}])
    assert r.status_code == 200, r.text
    after = _list(admin)["프로젝트 직접비"]
    assert after["use_mfg"] is True and after["basis_desc"] == "고친 설명" and after["is_auto"] is True and after["basis_source"] == "PJT_DIRECT"


def test_cannot_delete_system_or_auto_basis(admin):  # 5.7 규칙: 자동계산 기준은 시스템 행이라 지우지 못한다
    rows = _list(admin)
    for nm in ("프로젝트 공수", "정률법"):  # 정률법은 자동이 아니지만 시스템 행이다
        r = _save(admin, [{**rows[nm], "_state": "D"}])
        assert r.status_code == 409, (nm, r.text)
    assert "프로젝트 공수" in _list(admin)


def test_delete_manual_basis_unless_used(admin, db):
    assert _save(admin, [{"_state": "A", "basis_name": "지울 기준"}, {"_state": "A", "basis_name": "쓰이는 기준"}]).status_code == 200
    rows = _list(admin)
    with db() as s:
        s.add(CoAllocBasisValue(acc_unit_seq=1, yyyymm="202612", basis_seq=rows["쓰이는 기준"]["basis_seq"],
                                target_kind=code("8007", "코스트센터", session=s), basis_value=1, is_manual=True))
    r = _save(admin, [{**rows["쓰이는 기준"], "_state": "D"}])
    assert r.status_code == 409 and "co_alloc_basis_value" in r.json()["message"]
    assert _save(admin, [{**rows["지울 기준"], "_state": "D"}]).status_code == 200
    assert "지울 기준" not in _list(admin)


def test_permissions(make_user, login_as):
    make_user("co_acc6", ["회계"])
    c = login_as("co_acc6")
    assert c.get(f"{P}/def").json()["auth"]["can_rw"] is False
    assert _save(c, []).status_code == 403
