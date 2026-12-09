"""회사기본정보 (ERP 01 5.1절) — 법인 한 줄 머리 화면."""

import pytest

P = "/api/v1/sy/FrmWSYCompany"


def _head(admin):
    return admin.post(f"{P}/query", json={"cond": {}}).json()["head"]


def test_def_buttons_and_required(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query", "save"]  # 5.1 버튼: 조회, 저장 (신규·삭제 없음)
    req = {f["name"] for f in d["head"]["fields"] if f.get("required")}
    assert req == {"company_name", "ceo_name", "base_currency", "fiscal_start_month", "base_lang"}
    ro = {f["name"] for f in d["head"]["fields"] if f.get("readonly")}
    assert "main_biz_reg_nm" in ro


def test_query_company_and_main_biz_reg(admin):
    h = _head(admin)
    assert h["company_name"] == "해담중공업(가칭)"  # 회사 이름은 seed 한 곳(300대)에서 바꾼다
    assert h["main_biz_reg_nm"] == "해담중공업(가칭) 본사"  # 대표사업자 = 주사업장인 사업자
    assert h["base_currency"] == "KRW" and h["fiscal_start_month"] == 1 and h["base_lang"] == "ko"


def test_save_updates_and_optimistic_lock(admin):
    h = _head(admin)
    r = admin.post(f"{P}/save", json={"head": {**h, "address": "새 주소", "tel": "02-111-2222"}, "sheets": {}})
    assert r.status_code == 200, r.text
    h2 = _head(admin)
    assert h2["address"] == "새 주소" and h2["tel"] == "02-111-2222"
    assert h2["updated_by_nm"] == "admin"
    # 2.2 낙관적 잠금: 다른 시각의 updated_at이면 409
    r = admin.post(f"{P}/save", json={"head": {**h2, "updated_at": "2000-01-01T00:00:00", "address": "x"}, "sheets": {}})
    assert r.status_code == 409


def test_required_and_value_rules(admin):
    h = _head(admin)
    r = admin.post(f"{P}/save", json={"head": {**h, "company_name": "", "ceo_name": ""}, "sheets": {}})
    assert r.status_code == 422
    assert {e["field"] for e in r.json()["errors"]} >= {"company_name", "ceo_name"}
    r = admin.post(f"{P}/save", json={"head": {**h, "fiscal_start_month": 13, "base_currency": "원"}, "sheets": {}})
    assert r.status_code == 422
    assert {e["field"] for e in r.json()["errors"]} == {"fiscal_start_month", "base_currency"}


def test_company_cannot_be_deleted_or_added(admin):
    # 5.1 규칙: 법인은 seed로 하나. 화면에서 지울 수 없다
    h = _head(admin)
    assert admin.post(f"{P}/delete", json={"key": {"company_seq": h["company_seq"]}}).status_code == 403


def test_permission(make_user, login_as):
    make_user("nobody", ["영업/수출"])  # [운영] 전사정보 권한 없음
    assert login_as("nobody").get(f"{P}/def").status_code == 403
    make_user("acct", ["회계"])  # 전사정보 R
    c = login_as("acct")
    assert c.get(f"{P}/def").status_code == 200
    h = c.post(f"{P}/query", json={"cond": {}}).json()["head"]
    assert c.post(f"{P}/save", json={"head": {**h, "tel": "1"}, "sheets": {}}).status_code == 403
    _ = pytest
