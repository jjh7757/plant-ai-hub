"""업무별외부키생성정의등록 (ERP 01 5.32절, 3.5·7.5절)."""

from datetime import date

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.numbering import next_no

from erp.modules.da.models import DaBizUnit
from erp.modules.sy.models import SyCodeInitial, SyDataChangeLog, SyExtKeyRule

P = "/api/v1/sy/FrmWSYExtKeyRule"


def _q(c, cond=None):
    r = c.post(f"{P}/query", json={"cond": cond or {}})
    assert r.status_code == 200, r.text
    return {r_["rule_cd"]: r_ for r_ in r.json()["sheets"]["sheet1"]["rows"]}


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": rows}})


def _u(row, **kw):
    return {**row, "_state": "U", **kw}


def test_seed_rows_and_samples_3_5(admin):
    rows = _q(admin)
    assert len(rows) >= 16 and rows["HR_EMP"]["rule_name"] == "사원번호"  # 다른 모듈이 자기 규칙을 더한다
    today = clock.today()
    assert rows["HR_ORDER"]["sample"] == f"{today:%Y%m%d}0001"
    assert rows["HR_EXT_EMP"]["sample"] == f"X{today:%y}0001"
    assert rows["DA_CUST"]["sample"] == "C00001"
    assert rows["PU_PO"]["sample"] == f"PUPO{today:%Y%m%d}0001"
    # 이니셜이 없는 단위를 쓰는 규칙은 견본을 못 만들고 이유를 보인다(프로젝트유형 코드값이 아직 없다)
    assert "견본 없음" in rows["PJT_NO"]["sample"]
    assert [r["rule_name"] for r in _q(admin, {"rule_name": "구매"}).values()][0].startswith("구매")


def test_pattern_validation_5_32(admin):
    row = _q(admin)["HR_ORDER"]
    cases = {"(A)": "(B)", "(A)(B)(B)": "(B)", "(C)(A)(B)": "단위", "(A)(B)#": "고정 문자", "(A)/(B)": "고정 문자"}
    for pat, word in cases.items():
        r = _save(admin, [_u(row, pattern=pat)])
        assert r.status_code == 422, pat
        assert any(word in e["message"] for e in r.json()["errors"]), (pat, r.json())
    # 정의한 단위는 구성정의에 써도 된다
    ok = _save(admin, [_u(row, pattern="(C)-(A)-(B)", init_c=code("1016", "사업단위"))])
    assert ok.status_code == 200, ok.text


def test_serial_len_and_not_below_issued(admin, db):
    row = _q(admin)["HR_ORDER"]
    assert _save(admin, [_u(row, serial_len=0)]).status_code == 422
    assert _save(admin, [_u(row, serial_len=10)]).status_code == 422
    with db() as s:
        for _ in range(12):
            next_no("HR_ORDER", date(2026, 12, 4), session=s)  # 일련번호 12까지 나갔다
    r = _save(admin, [_u(row, serial_len=1)])
    assert r.status_code == 422 and "12번까지" in r.json()["errors"][0]["message"]
    assert _save(admin, [_u(row, serial_len=2)]).status_code == 200


def test_change_pattern_changes_next_number_7_5(admin, db):
    row = _q(admin)["PU_PO"]
    assert _save(admin, [_u(row, pattern="PO-(A)-(B)", date_kind=code("1017", "YYMMDD"), serial_len=3)]).status_code == 200
    with db() as s:
        assert next_no("PU_PO", date(2026, 12, 5), session=s) == "PO-261205-001"
    assert _q(admin)["PU_PO"]["sample"].startswith("PO-") and _q(admin)["PU_PO"]["sample"].endswith("-001")


def test_auto_off_returns_none(admin, db):
    # 5.32 규칙: 자동생성여부를 끄면 그 문서의 번호 칸을 사람이 넣는다(next_no는 None)
    row = _q(admin)["DA_CUST"]
    assert _save(admin, [_u(row, auto_yn=False)]).status_code == 200
    with db() as s:
        assert next_no("DA_CUST", session=s) is None


def test_target_document_fixed_and_rows_fixed(admin, db):
    row = _q(admin)["HR_EMP"]
    assert _save(admin, [{**row, "_state": "A", "rule_seq": None}]).status_code == 409
    assert _save(admin, [{**row, "_state": "D"}]).status_code == 409
    # 대상 문서(rule_cd)는 고칠 수 없다: 보내도 값이 바뀌지 않는다
    assert _save(admin, [_u(row, rule_cd="OTHER", remark="비고")]).status_code == 200
    with db() as s:
        r = s.get(SyExtKeyRule, row["rule_seq"])
        assert r.rule_cd == "HR_EMP" and r.remark == "비고"


def test_change_recorded_7_8(admin, db):
    row = _q(admin)["HR_EMP"]
    assert _save(admin, [_u(row, pattern="E(A)(B)")]).status_code == 200
    with db() as s:
        logs = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_ext_key_rule")).all()
        assert logs and any("pattern" in x.changes for x in logs)
    hist = admin.get("/api/v1/sy/change-log", params={"program_id": "FrmWSYExtKeyRule", "table": "sy_ext_key_rule",
                                                      "key": str(row["rule_seq"])}).json()["rows"]
    assert any(h["field"] == "pattern" and h["after"] == "E(A)(B)" for h in hist)


def test_stem_length_guard(admin):
    row = _q(admin)["HR_EMP"]
    # 구성정의는 50자까지
    assert _save(admin, [_u(row, pattern="ABCDEFGHIJ" * 5 + "(A)(B)")]).status_code == 422
    # 줄기가 가장 길어졌을 때(날짜 8자, 단위 이니셜 5자씩) 50자를 넘으면 번호를 만들 수 없다
    units = {"init_c": code("1016", "사업단위"), "init_d": code("1016", "창고"), "init_e": code("1016", "단위")}
    r = _save(admin, [_u(row, pattern="ABCDEFGHIJ" * 3 + "(A)(C)(D)(E)(B)", date_kind=code("1017", "YYYYMMDD"), **units)])
    assert r.status_code == 422 and "50자" in r.json()["errors"][0]["message"]


def test_sample_uses_first_code_initial(admin, db):
    with db() as s:
        s.add(DaBizUnit(biz_unit_cd="TX1", biz_unit_name="시험"))
        s.flush()
        kind = code("1016", "사업단위", session=s)
        for bu in s.scalars(select(DaBizUnit)):  # 다른 시연 seed의 사업단위가 첫 코드여도 견본이 서도록 모두 이니셜을 둔다
            s.add(SyCodeInitial(initial_kind=kind, ref_seq=bu.biz_unit_seq, initial="TXA"))
    row = _q(admin)["HR_EMP"]
    assert _save(admin, [_u(row, pattern="(C)-(A)-(B)", init_c=code("1016", "사업단위"))]).status_code == 200
    first = _q(admin)["HR_EMP"]["sample"]
    assert first == f"TXA-{clock.today():%y}-0001"  # (C)-(A)-(B): 이니셜-연도 2자리-일련번호


def test_read_only_group_cannot_save(make_user, login_as):
    make_user("acc", ["회계"])
    c = login_as("acc")
    row = _q(c)["HR_EMP"]
    assert _save(c, [_u(row, remark="x")]).status_code == 403
    make_user("prod", ["생산"])
    assert login_as("prod").get(f"{P}/def").status_code == 403


