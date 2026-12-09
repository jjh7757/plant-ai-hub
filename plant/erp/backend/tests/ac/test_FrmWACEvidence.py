"""증빙등록 (ERP 05 5.10절)."""

from datetime import date

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ac.models import AcEvidence, AcSlipRow
from erp.modules.sy.models import SyMinorCode

from .slipkit import make_slip, system_ctx

P = "/api/v1/ac/FrmWACEvidence"


def _rows(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def _row(c, name):
    return next(r for r in _rows(c) if r["evidence_name"] == name)


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": rows}})


def test_definition_and_query(acc):  # 5.10 시트 열
    d = acc.get(f"{P}/def").json()["def"]
    assert [c["name"] for c in d["sheets"][0]["columns"]] == ["evidence_cd", "evidence_name", "vat_kind", "is_electronic", "vat_acct_seq",
                                                              "use_yn", "sort_no"]
    rows = _rows(acc)
    assert [r["evidence_name"] for r in rows[:3]] == ["전자세금계산서(일반과세)", "전자세금계산서(영세율)", "전자계산서(면세)"]
    t = rows[0]
    assert t["vat_kind_nm"] == "과세" and t["is_electronic"] and t["vat_acct_cd"] == "13500" and t["vat_acct_nm"] == "부가세대급금"
    assert _row(acc, "증빙없음")["vat_kind_nm"] == "없음"


def test_seed_resave_is_unchanged(acc, db):  # 화면으로 다시 저장해도 seed와 같다(기본 증빙 default_for_bill_kind 포함)
    def snap():
        with db() as s:
            return ([(e.evidence_cd, e.vat_kind, e.is_electronic, e.vat_acct_seq, e.default_for_bill_kind) for e in s.scalars(select(AcEvidence))],
                    [(m.minor_cd, m.minor_name, m.sort_order, m.use_yn, m.attr1) for m in
                     s.scalars(select(SyMinorCode).where(SyMinorCode.major_cd.in_(["3006", "3007"])).order_by(SyMinorCode.minor_cd))])

    before = snap()
    assert _save(acc, [{**r, "_state": "U"} for r in _rows(acc)]).status_code == 200
    assert snap() == before


def test_add_update_delete(acc, db):  # 새 증빙은 3007 소분류 + 속성
    r = _save(acc, [{"_state": "A", "evidence_name": "시험증빙", "vat_kind": code("3011", "면세"), "is_electronic": True, "use_yn": True, "sort_no": 99}])
    assert r.status_code == 200, r.text
    row = _row(acc, "시험증빙")
    assert row["evidence_cd"].startswith("3007") and row["vat_kind_nm"] == "면세" and row["is_electronic"]
    assert code("3007", "시험증빙") == row["evidence_cd"]  # 코드 표에도 들어간다
    vat = next(r2 for r2 in _rows(acc) if r2["vat_acct_cd"] == "13500")["vat_acct_seq"]
    r = _save(acc, [{**row, "_state": "U", "evidence_name": "시험증빙2", "vat_acct_seq": vat, "use_yn": False}])
    assert r.status_code == 200, r.text
    row = _row(acc, "시험증빙2")
    assert row["vat_acct_nm"] == "부가세대급금" and row["use_yn"] is False
    assert _save(acc, [{**row, "_state": "D"}]).status_code == 200
    assert all(x["evidence_name"] != "시험증빙2" for x in _rows(acc))
    with db() as s:
        assert s.get(SyMinorCode, row["evidence_cd"]) is None and s.scalars(select(AcEvidence).where(AcEvidence.evidence_cd == row["evidence_cd"])).first() is None


def test_slip_used_evidence_cannot_be_deleted_or_retyped(acc, db):  # 전표가 쓴 증빙은 삭제·부가세구분 변경 불가
    card = _row(acc, "신용카드")
    with system_ctx(), db() as s:
        make_slip(s, "20261203-8803", date(2026, 12, 3), [("10100", 5, 0, None, None), ("25300", 0, 5, "C00003", None)])
        s.scalars(select(AcSlipRow).where(AcSlipRow.summary == "시험")).first().evidence_cd = card["evidence_cd"]
    r = _save(acc, [{**card, "_state": "D"}])
    assert r.status_code == 409 and "전표에 쓰인 증빙" in r.json()["message"]
    r = _save(acc, [{**card, "_state": "U", "vat_kind": code("3011", "면세")}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "vat_kind"
    assert _save(acc, [{**card, "_state": "U", "is_electronic": True, "use_yn": False}]).status_code == 200
    # 세금계산서종류(3006)의 기본 증빙으로 쓰인 증빙도 지울 수 없다
    r = _save(acc, [{**_row(acc, "영수증(불공제)"), "_state": "D"}])
    assert r.status_code == 409 and "3006" in r.json()["message"]


def test_validation(acc):
    r = _save(acc, [{"_state": "A", "evidence_name": "신용카드", "vat_kind": code("3011", "과세")}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "evidence_name"
    r = _save(acc, [{"_state": "A", "evidence_name": "계정없음", "vat_kind": code("3011", "과세"), "vat_acct_seq": 999999}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "vat_acct_seq"
    r = _save(acc, [{"_state": "A", "evidence_name": "구분없음"}])  # 부가세구분 필수
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "vat_kind"


def test_permissions(make_user, login_as):
    make_user("cost3", ["원가"])
    c = login_as("cost3")
    assert len(_rows(c)) >= 7
    assert _save(c, [{"_state": "A", "evidence_name": "남의증빙", "vat_kind": code("3011", "과세")}]).status_code == 403
