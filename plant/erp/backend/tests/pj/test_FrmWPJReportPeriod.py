"""WBS진척보고주기생성 (ERP 02 5.1절 S08, 3.7절)."""

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from erp.modules.pj.master_services import week_period_name
from erp.modules.pj.models import PjProgressReport, PjReportPeriod

from .masterkit import biz_unit, ctx_system

P = "/api/v1/pj/FrmWPJReportPeriod"


@pytest.fixture()
def bu(db):
    with db() as s:
        return {"s1": biz_unit(s, "S1").biz_unit_seq, "p1": biz_unit(s, "P1").biz_unit_seq}


def _gen(c, biz, y0, y1, **cond):
    """[보고주기생성]은 지금 조회조건을 같이 보낸다(Action.send = cond)."""
    return c.post(f"{P}/actions/generate", json={"cond": {"biz_unit_seq": biz, "year_from": y0, "year_to": y1, **cond}})


def _q(c, biz, y0, y1):
    r = c.post(f"{P}/query", json={"cond": {"biz_unit_seq": biz, "year_from": y0, "year_to": y1}})
    assert r.status_code == 200, r.text
    return {k: v["rows"] for k, v in r.json()["sheets"].items()}


def test_def(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert [t["label"] for t in d["tabs"]] == ["월차", "주차", "순차"] and d["head"] is None
    assert d["actions"][0]["id"] == "generate" and d["buttons"] == ["query", "save", "delete_row"]
    assert {c["name"] for c in d["cond"] if c["required"]} == {"biz_unit_seq", "year_from", "year_to"}
    assert [c["name"] for c in d["cond"]] == ["biz_unit_seq", "year_from", "year_to", "start_date", "week_basis", "seq_days"]  # S08 조회조건
    assert d["actions"][0]["send"] == ["cond"] and "params" not in d["actions"][0]


def test_query_requires_conditions(admin):
    assert admin.post(f"{P}/query", json={"cond": {}}).status_code == 422


# ---- 3.7절: 이름 형식과 분할
def test_week_names_follow_thursday_rule():
    assert week_period_name(date(2025, 12, 29)) == "2026-01W"
    assert week_period_name(date(2026, 12, 28)) == "2026-53W"  # 3.7절의 예
    assert week_period_name(date(2027, 1, 4)) == "2027-01W"
    assert week_period_name(date(2026, 11, 30)) == "2026-49W"


def test_generate_month_and_week(admin, bu):
    r = _gen(admin, bu["s1"], 2026, 2026)
    assert r.status_code == 200, r.text
    assert r.json()["result"] == {"month": 12, "week": 53, "seq": 0, "skipped": 0}
    rows = _q(admin, bu["s1"], 2026, 2026)
    months, weeks = rows["month"], rows["week"]
    assert [m["period_name"] for m in months][:2] == ["2026-01M", "2026-02M"] and months[1]["to_date"] == "2026-02-28"
    assert months[0]["period_kind_cd_nm"] == "월차" and months[0]["from_date"] == "2026-01-01"
    names = [w["period_name"] for w in weeks]
    assert names[0] == "2026-01W" and names[-1] == "2026-53W" and weeks[0]["from_date"] == "2025-12-29" and weeks[0]["to_date"] == "2026-01-04"
    assert weeks[-1]["from_date"] == "2026-12-28" and rows["seq"] == []
    assert all(w["from_date"] < nxt["from_date"] for w, nxt in zip(weeks, weeks[1:]))  # 7일씩 이어진다
    # 같은 달·같은 주를 다시 만들면 덮어쓰지 않고 건너뛴다
    r = _gen(admin, bu["s1"], 2026, 2026)
    assert r.json()["result"] == {"month": 0, "week": 0, "seq": 0, "skipped": 65} and "건너뛰" in r.json()["message"]


def test_generate_matches_seed_weeks(admin, bu):  # seed(공장 사업단위 2026~2027)와 같은 이름·구간이라 전부 건너뛴다
    r = _gen(admin, bu["p1"], 2026, 2027)
    assert r.status_code == 200 and r.json()["result"]["week"] == 0, r.text
    assert r.json()["result"]["month"] == 24


def test_generate_seq(admin, bu):
    r = _gen(admin, bu["s1"], 2026, 2026, seq_days=14, start_date="2026-01-05")
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert res["seq"] == 26 and res["month"] == 12
    seq = _q(admin, bu["s1"], 2026, 2026)["seq"]
    assert seq[0]["period_name"] == "2026-01P" and seq[0]["from_date"] == "2026-01-05" and seq[0]["to_date"] == "2026-01-18"
    assert seq[1]["from_date"] == "2026-01-19"
    weeks = _q(admin, bu["s1"], 2026, 2026)["week"]
    assert weeks[0]["from_date"] == "2026-01-05" and weeks[0]["period_name"] == "2026-02W"  # 시작일부터 7일씩


def test_generate_rejects(admin, bu):
    r = _gen(admin, bu["s1"], 2027, 2026)
    assert r.status_code == 422 and any(e["field"] == "year_to" and e["block"] == "cond" for e in r.json()["errors"])
    r = _gen(admin, bu["s1"], 2026, 2026, week_basis="월 단위")
    assert r.status_code == 422 and any(e["field"] == "week_basis" for e in r.json()["errors"])
    r = _gen(admin, bu["s1"], 2026, 2026, seq_days=0)
    assert r.status_code == 422
    assert _gen(admin, 999999, 2026, 2026).status_code == 422
    r = admin.post(f"{P}/actions/generate", json={"cond": {"year_from": 2026}})
    assert r.status_code == 422 and {e["field"] for e in r.json()["errors"]} == {"biz_unit_seq", "year_to"}
    assert admin.post(f"{P}/actions/generate", json={}).status_code == 422
    assert admin.post(f"{P}/actions/generate", json={"cond": {"biz_unit_seq": bu["s1"], "year_from": "x"}}).status_code == 422


def test_query_range_and_unit(admin, bu):
    _gen(admin, bu["s1"], 2026, 2027)
    one = _q(admin, bu["s1"], 2027, 2027)
    assert [m["period_name"] for m in one["month"]][0] == "2027-01M" and len(one["month"]) == 12
    assert one["week"][0]["period_name"] in ("2026-53W", "2027-01W")  # 2026-12-28 주는 2027년 범위에 걸친다
    assert _q(admin, bu["p1"], 2027, 2027)["month"] == []  # 사업단위가 다르면 보이지 않는다


# ---- 직접 고치기·지우기
def test_manual_rows_and_duplicates(admin, bu):
    new = {"_state": "A", "biz_unit_seq": bu["s1"], "period_name": "2030-01W", "from_date": "2030-01-01", "to_date": "2030-01-07"}
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"week": [new]}})
    assert r.status_code == 200, r.text
    got = _q(admin, bu["s1"], 2030, 2030)["week"]
    assert len(got) == 1 and got[0]["period_kind_cd_nm"] == "주차"  # 구분은 시트가 정한다
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"week": [new]}})
    assert r.status_code == 422 and any(e["field"] == "period_name" and e["block"] == "week" for e in r.json()["errors"])
    # 같은 이름이라도 구분이 다르면 다른 차수다
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {"seq": [new]}}).status_code == 200
    bad = {**new, "period_name": "2030-02W", "to_date": "2029-01-01"}
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"week": [bad]}})
    assert r.status_code == 422 and any(e["field"] == "to_date" for e in r.json()["errors"])
    upd = {**got[0], "_state": "U", "to_date": "2030-01-08"}
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {"week": [upd]}}).status_code == 200
    assert _q(admin, bu["s1"], 2030, 2030)["week"][0]["to_date"] == "2030-01-08"
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {"week": [{**got[0], "_state": "D"}]}}).status_code == 200
    assert _q(admin, bu["s1"], 2030, 2030)["week"] == []


def test_period_with_progress_report_cannot_be_deleted(admin, bu, db):  # S08 규칙
    _gen(admin, bu["s1"], 2031, 2031)
    row = _q(admin, bu["s1"], 2031, 2031)["week"][3]
    with ctx_system(), db() as s:
        s.add(PjProgressReport(pjt_seq=1, period_seq=row["period_seq"], biz_unit_seq=bu["s1"]))
        s.commit()
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"week": [{**row, "_state": "D"}]}})
    assert r.status_code == 409 and row["period_name"] in r.json()["message"]
    other = _q(admin, bu["s1"], 2031, 2031)["week"][4]
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {"week": [{**other, "_state": "D"}]}}).status_code == 200
    with db() as s:
        assert s.scalars(select(PjReportPeriod).where(PjReportPeriod.period_seq == row["period_seq"])).one()
        assert code_name(s.scalars(select(PjReportPeriod).where(PjReportPeriod.period_seq == row["period_seq"])).one().period_kind_cd) == "주차"
    _ = code


def test_rw_needed(make_user, login_as, bu):
    make_user("pjmaster4", ["프로젝트"])
    make_user("pjreader4", ["영업/수출"])
    assert _gen(login_as("pjmaster4"), bu["s1"], 2040, 2040).status_code == 200
    c = login_as("pjreader4")
    assert _gen(c, bu["s1"], 2041, 2041).status_code == 403
    assert c.post(f"{P}/query", json={"cond": {"biz_unit_seq": bu["s1"], "year_from": 2040, "year_to": 2040}}).status_code == 200
