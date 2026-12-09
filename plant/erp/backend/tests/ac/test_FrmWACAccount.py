"""계정과목등록 (ERP 05 5.8절)."""

from datetime import date

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ac import services
from erp.modules.ac.models import AcAccount

from .slipkit import make_slip, system_ctx

P = "/api/v1/ac/FrmWACAccount"
NEW = "98765"


def _rows(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def _by_code(c, cd, **cond):
    return next(r for r in _rows(c, include_unused=True, **cond) if r["acct_code"] == cd)


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": rows}})


def _new_row(**kw):
    return {"_state": "A", "acct_code": NEW, "acct_name": "시험계정", "acct_class": code("3009", "자산"), "bal_side": "D",
            "is_postable": True, "use_yn": True, **kw}


def test_definition_and_query(acc):  # 5.8 조회조건·시트 열
    d = acc.get(f"{P}/def").json()["def"]
    assert [f["name"] for f in d["cond"]] == ["acc_unit_seq", "acct_class", "acct_name", "cost_type", "include_unused"]
    cols = [c["name"] for c in d["sheets"][0]["columns"]]
    assert cols[:11] == ["acct_seq", "acct_code", "acct_name", "acct_class", "bal_side", "cost_type", "cost_acct_kind", "is_postable",
                         "need_cust", "need_cc", "need_evidence"]
    assert "mgmt4_req" in cols and cols[-2:] == ["updated_by_nm", "updated_at"]
    assert set(d["buttons"]) == {"new", "query", "save", "delete_row"}
    rows = _rows(acc)
    assert len(rows) >= 41 and rows[0]["acct_code"] == "10100"
    r = next(x for x in rows if x["acct_code"] == "10800")
    assert r["acct_class_nm"] == "자산" and r["need_cust"] and r["mgmt1_nm"] == "거래처" and r["mgmt2_nm"] == "세금계산서번호"
    assert [x["acct_code"] for x in _rows(acc, acct_name="(제)급여")] == ["50300"]
    assert {x["acct_code"] for x in _rows(acc, cost_type=code("3001", "판관"))} >= {"80100", "81100", "82300"}
    assert {x["acct_code"] for x in _rows(acc, acct_class=code("3009", "부채"))} >= {"25100", "25900"}


def test_seed_resave_is_unchanged(acc, db):  # 화면으로 다시 저장해도 seed와 같은 값
    def snap():
        with db() as s:
            return {a.acct_code: tuple(getattr(a, c.key) for c in AcAccount.__table__.columns
                                       if c.key not in ("updated_at", "updated_by", "created_at", "created_by"))
                    for a in s.scalars(select(AcAccount))}

    before = snap()
    rows = [{**r, "_state": "U"} for r in _rows(acc, include_unused=True)]
    r = _save(acc, rows)
    assert r.status_code == 200, r.text
    assert snap() == before


def test_add_update_delete_unused_account(acc, db):  # 5.8 기본 저장·삭제(전표에 안 쓰인 계정)
    r = _save(acc, [_new_row()])
    assert r.status_code == 200, r.text
    row = _by_code(acc, NEW)
    assert row["acct_name"] == "시험계정" and row["use_yn"] and not row["need_cc"]
    r = _save(acc, [{**row, "_state": "U", "acct_name": "시험계정2", "need_cust": True}])
    assert r.status_code == 200, r.text
    row = _by_code(acc, NEW)
    assert row["acct_name"] == "시험계정2" and row["need_cust"] and row["updated_by_nm"]
    assert _save(acc, [{**row, "_state": "D"}]).status_code == 200
    assert all(x["acct_code"] != NEW for x in _rows(acc, include_unused=True))
    # 사용여부를 끄면 기본 조회에서 빠지고 미사용 포함에서 보인다
    r10 = _by_code(acc, "93000")
    assert _save(acc, [{**r10, "_state": "U", "use_yn": False}]).status_code == 200
    assert all(x["acct_code"] != "93000" for x in _rows(acc))
    assert _by_code(acc, "93000")["use_yn"] is False


def test_rule1_slip_used_account_cannot_be_deleted_or_changed(acc, db):  # 5.8 ① 전표에 쓰인 계정은 삭제할 수 없다
    with system_ctx(), db() as s:
        make_slip(s, "20261201-8801", date(2026, 12, 1), [("10100", 10, 0, None, None), ("25300", 0, 10, "C00003", None)])
    row = _by_code(acc, "10100")
    r = _save(acc, [{**row, "_state": "D"}])
    assert r.status_code == 409 and "전표에 쓰인 계정" in r.json()["message"] and "사용여부" in r.json()["message"]
    r = _save(acc, [{**row, "_state": "U", "bal_side": "C"}])  # 핵심 속성
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "bal_side"
    r = _save(acc, [{**row, "_state": "U", "acct_class": code("3009", "부채")}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "acct_class"
    # 이름·사용여부는 바꿀 수 있다(미사용으로만 바꾼다)
    r = _save(acc, [{**row, "_state": "U", "acct_name": "현금(변경)", "use_yn": False}])
    assert r.status_code == 200, r.text
    assert _by_code(acc, "10100")["use_yn"] is False


def test_rule1_other_module_references_lock_account(acc):  # 5.8 ① 06 원가계정·02 예산구조가 가리키는 계정
    row = _by_code(acc, "50300")  # 06 원가계정 (제)급여(제조), 02 예산구조의 노무비
    r = _save(acc, [{**row, "_state": "D"}])
    assert r.status_code == 409 and ("06 원가계정" in r.json()["message"] or "02 예산구조" in r.json()["message"])
    r = _save(acc, [{**row, "_state": "U", "cost_acct_kind": code("3010", "경비")}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "cost_acct_kind"
    # 자동전표 설정이 쓰는 계정(부가세예수금)은 지울 수 없다
    r = _save(acc, [{**_by_code(acc, "25500"), "_state": "D"}])
    assert r.status_code == 409 and "자동전표" in r.json()["message"]


def test_rule2_cost_type_forces_cc_required(acc):  # 5.8 ② 비용구분이 있는 계정은 코스트센터필수
    r = _save(acc, [_new_row(acct_code="98766", acct_class=code("3009", "비용"), bal_side="D", cost_type=code("3001", "제조"), need_cc=False)])
    assert r.status_code == 200, r.text
    assert _by_code(acc, "98766")["need_cc"] is True
    # 비용구분이 없는 계정은 그대로
    assert _save(acc, [_new_row(acct_code="98767", need_cc=False)]).status_code == 200
    assert _by_code(acc, "98767")["need_cc"] is False


def test_validation_code_dup_and_mgmt(acc):  # 3.1 계정코드 5자리 숫자·유일, 관리항목 1~4
    r = _save(acc, [_new_row(acct_code="ABC12")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "acct_code"
    r = _save(acc, [_new_row(acct_code="10100")])
    assert r.status_code == 422 and "이미 있습니다" in r.json()["errors"][0]["message"]
    r = _save(acc, [_new_row(acct_code="98771"), _new_row(acct_code="98771")])
    assert r.status_code == 422
    two = _by_code(acc, "10800")  # 관리항목1 거래처, 관리항목2 세금계산서번호
    r = _save(acc, [{**two, "_state": "U", "mgmt2_seq": two["mgmt1_seq"]}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "mgmt1_seq"
    r = _save(acc, [_new_row(acct_code="98772", mgmt3_req=True)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "mgmt3_req"
    r = _save(acc, [_new_row(acct_code="98773", bal_side="X")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "bal_side"


def test_optimistic_lock(acc):  # 다른 사람이 먼저 고친 행
    row = _by_code(acc, "93000")
    assert _save(acc, [{**row, "_state": "U", "sort_no": 77}]).status_code == 200
    r = _save(acc, [{**row, "_state": "U", "sort_no": 78, "updated_at": "2000-01-01T00:00:00"}])
    assert r.status_code == 409


def test_permissions(make_user, login_as):  # 8절: 회계 읽고쓰기, 원가 읽기
    make_user("cost1", ["원가"])
    c = login_as("cost1")
    d = c.get(f"{P}/def").json()
    assert d["auth"]["can_read"] and not d["auth"]["can_rw"] and "save" not in d["def"]["buttons"]
    assert _save(c, [_new_row()]).status_code == 403
    make_user("buyer1", ["구매/수입"])
    assert login_as("buyer1").get(f"{P}/def").status_code == 403


def test_changed_account_drives_posting_checks(acc, db):  # 저장한 계정 속성을 전표 검사가 읽는다(거래처필수)
    row = _by_code(acc, "93000")
    assert _save(acc, [{**row, "_state": "U", "need_cust": True}]).status_code == 200
    with system_ctx(), db() as s:
        from erp.modules.ac import slip_services as ss
        from erp.modules.ac.models import AcSlipType
        from erp.modules.ac.services import SlipRowDraft

        t = s.scalars(select(AcSlipType).where(AcSlipType.slip_type_name == "일반전표")).one()
        a = services.find_account(s, "93000")
        cash = services.find_account(s, "10100")
        rows = [SlipRowDraft(serl=1, acct_seq=a.acct_seq, dr_amt=5, summary="x"), SlipRowDraft(serl=2, acct_seq=cash.acct_seq, cr_amt=5, summary="x")]
        errs = ss.validate_rows(s, t, rows)
        assert any(e.field == "cust_seq" for e in errs.items)
