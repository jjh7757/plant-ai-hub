"""프로젝트제조원가마감 화면 (ERP 06 5.15절, 8절). 마감·잠금·마감취소의 끝에서 끝까지는 test_co_close_e2e가 본다."""

from sqlalchemy import select

from erp.modules.da.models import DaAccUnit

P = "/api/v1/co/FrmWCOCostClose"


def _acc(db) -> int:
    with db() as s:
        return s.scalars(select(DaAccUnit).where(DaAccUnit.acc_unit_cd == "A01")).one().acc_unit_seq


def test_def_and_months(admin, db):  # 5.15 조회조건·시트(월마다 한 행)·버튼
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["cond"]] == ["회계단위", "연도"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "원가연월", "결산 실행 상태", "결산 후 데이터 체크 결과", "재무/원가 차이금액", "마감여부", "마감일시", "처리자"]
    assert {a["label"] for a in d["actions"]} == {"마감", "마감취소"}
    r = admin.post(f"{P}/query", json={"cond": {"acc_unit_seq": _acc(db), "year": 2026}})
    assert r.status_code == 200, r.text
    rows = r.json()["sheets"]["months"]["rows"]
    assert [x["yyyymm"] for x in rows] == [f"2026{m:02d}" for m in range(1, 13)] and {x["run_status"] for x in rows} == {"미실행"}


def test_close_without_run_and_reopen_unclosed_are_409(admin, db):  # 5.15 ② 완료가 아니면 마감 못 함, 마감되지 않은 달은 취소할 것이 없다
    row = {"acc_unit_seq": _acc(db), "yyyymm": "202612"}
    assert admin.post(f"{P}/actions/close", json={"rows": [row]}).status_code == 409
    assert admin.post(f"{P}/actions/reopen", json={"rows": [row]}).status_code == 409
    assert admin.post(f"{P}/actions/close", json={"rows": []}).status_code == 422


def test_permission(make_user, login_as, db):  # 8절: [마감]·[마감취소]는 원가 책임자(Action권한), 회계는 읽기만
    make_user("tcc_acct", ["회계"])
    c = login_as("tcc_acct")
    d = c.get(f"{P}/def").json()
    assert d["auth"]["can_read"] and not d["auth"]["can_rw"]
    assert c.post(f"{P}/actions/close", json={"rows": [{"acc_unit_seq": _acc(db), "yyyymm": "202612"}]}).status_code == 403
