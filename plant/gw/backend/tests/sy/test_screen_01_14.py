"""01-14 업무별외부키생성정의등록 (01 5.14절, 3.3절, 7.10절, 8.1절): 규칙 넷, 견본번호, 저장 검사, 이미 번호가 나간 규칙의 변경 제한. 시연 seed가 있다는 전제다."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock

from gw.core import next_no
from gw.modules.sy.models import SyDataChangeLog, SyExtKeyRule

URL = "/api/v1/gw/sy/01-14"
T0 = datetime(2026, 11, 18, 9, 0, 0)


@pytest.fixture()
def sysadm(make_user, login_as):
    make_user("t14adm", ["SYSADMIN"])
    return login_as("t14adm")


@pytest.fixture()
def auditor(make_user, login_as):
    make_user("t14aud", ["AUDIT"])
    return login_as("t14aud")


def rows(c, cond=None):
    r = c.post(URL + "/query", json={"cond": cond or {}})
    assert r.status_code == 200, r.text
    return {x["rule_cd"]: x for x in r.json()["sheets"]["sheet1"]["rows"]}


def save(c, rs):
    return c.post(URL + "/save", json={"head": None, "sheets": {"sheet1": rs}})


def upd(row, **kw):
    return {**row, "_state": "U", **kw}


def err_fields(r):
    return {(e["block"], e["row"], e["field"]) for e in r.json()["errors"]}


def test_definition_matches_5_14(sysadm):  # 5.14: 시트 열과 회색 칸, 구성정의★
    d = sysadm.get(URL + "/def").json()["def"]
    assert d["buttons"] == ["query", "save"] and sysadm.get(URL + "/def").json()["auth"]["can_rw"]
    sheet = d["sheets"][0]
    shown = [c for c in sheet["columns"] if not c["hidden"]]
    assert [c["label"] for c in shown] == ["외부키생성정의명", "대상 문서", "담당 문서", "자동생성여부", "구성정의", "(A)년월일구분",
                                                    "(B)일련번호자릿수", "(P) 뜻", "견본번호", "비고"]
    gray = {c["label"] for c in shown if c["readonly"]}
    assert gray == {"외부키생성정의명", "대상 문서", "담당 문서", "(P) 뜻", "견본번호"}
    assert {c["name"] for c in sheet["columns"] if c["required"]} == {"pattern"} and not sheet["row_add"] and not sheet["row_delete"]


def test_four_rules_3_3(sysadm):  # 3.3: 규칙은 대상 문서마다 하나, 넷
    r = rows(sysadm)
    assert list(r) == ["AP_DOC_ID", "AP_DOC_NO", "EX_DRAFT_NO", "FM_SEAL_USE"]
    assert (r["AP_DOC_NO"]["rule_name"], r["AP_DOC_NO"]["pattern"], r["AP_DOC_NO"]["date_kind"], r["AP_DOC_NO"]["serial_len"]) == (
        "문서번호", "(P)-(A)-(B)", "YYYY", 4)
    assert r["AP_DOC_NO"]["parent_desc"].startswith("양식의 번호 머리") and r["AP_DOC_ID"]["parent_desc"] is None
    assert [x["rule_name"] for x in rows(sysadm, {"rule_name": "문서"}).values()] == ["결재문서ID", "문서번호"]


def test_sample_is_next_number_without_consuming(sysadm, db):  # 7.10: 견본번호 = 오늘 날짜로 다음에 나갈 번호(소비하지 않는다). (P)는 견본 부모 `PPR`
    with clock.freeze(T0):
        r = rows(sysadm)
        assert r["AP_DOC_ID"]["sample"] == "GW20261118-000001" and r["AP_DOC_NO"]["sample"] == "PPR-2026-0001"
        assert r["EX_DRAFT_NO"]["sample"] == "EX20261118-0001" and r["FM_SEAL_USE"]["sample"] == "SEAL-2026-0001"
        with db() as s:
            assert next_no("AP_DOC_ID", date(2026, 11, 18), session=s) == "GW20261118-000001"
            assert next_no("AP_DOC_NO", date(2026, 11, 19), "PPR", session=s) == "PPR-2026-0001"
        r = rows(sysadm)
        assert r["AP_DOC_ID"]["sample"] == "GW20261118-000002" and r["AP_DOC_NO"]["sample"] == "PPR-2026-0002"
        assert rows(sysadm)["AP_DOC_ID"]["sample"] == "GW20261118-000002"  # 조회가 번호를 쓰지 않는다


def test_no_add_no_delete(sysadm):  # 5.14: 행은 추가·삭제하지 않는다(화면 틀이 422로 막는다)
    row = rows(sysadm)["AP_DOC_ID"]
    assert save(sysadm, [{**row, "_state": "A", "rule_seq": None, "rule_cd": "NEW_ONE"}]).status_code == 422
    assert save(sysadm, [{**row, "_state": "D"}]).status_code == 422


def test_save_changes_pattern_and_sample(sysadm, db):  # 5.14: 구성정의·(A)·(B)·자동생성·비고를 고친다. 대상 문서·이름은 못 바꾼다
    row = rows(sysadm)["EX_DRAFT_NO"]
    r = save(sysadm, [upd(row, pattern="EXT(A)-(B)", serial_len=5, remark="시험", rule_cd="HACK", rule_name="바꾼이름")])
    assert r.status_code == 200, r.text
    with db() as s:
        rule = s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.rule_cd == "EX_DRAFT_NO")).one()
        assert (rule.pattern, rule.serial_len, rule.remark, rule.rule_name) == ("EXT(A)-(B)", 5, "시험", "연동작성건번호")
        assert rule.sample.startswith("EXT") and rule.sample.endswith("-00001")
        assert next_no("EX_DRAFT_NO", date(2026, 11, 18), session=s) == "EXT20261118-00001"
        logs = [lg for lg in s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_ext_key_rule"))]
        assert logs  # 변경 기록


def test_pattern_validation_5_14(sysadm):  # 5.14: (B)는 한 번 이하, (A)(B)(P) 밖의 자리표시자·고정 문자·자릿수 범위
    row = rows(sysadm)["AP_DOC_ID"]
    cases = {
        "GW(A)-(B)(B)": "pattern", "GW(C)-(B)": "pattern", "GW (A)-(B)": "pattern", "GW(A)-(P)-(B)": "pattern", "": "pattern",
        "G" * 51: "pattern",
    }
    for pat, field in cases.items():
        r = save(sysadm, [upd(row, pattern=pat)])
        assert r.status_code == 422 and ("sheet1", 0, field) in err_fields(r), pat
    for ln in (0, 10):
        r = save(sysadm, [upd(row, serial_len=ln)])
        assert r.status_code == 422 and ("sheet1", 0, "serial_len") in err_fields(r), ln
    r = save(sysadm, [upd(row, pattern="GW-(B)", date_kind="없음")])  # (A) 없이도 된다
    assert r.status_code == 200
    r = save(sysadm, [upd(rows(sysadm)["AP_DOC_ID"], pattern="GW(A)-(B)", date_kind="없음")])  # (A)가 있는데 년월일구분이 없음
    assert r.status_code == 422 and ("sheet1", 0, "date_kind") in err_fields(r)


def test_parent_part_cannot_be_removed_5_14(sysadm):  # 5.14: (P)를 쓰는 규칙에서 (P)가 지워지지 않았는지 검사한다. 쓰지 않는 규칙에 (P)를 넣는 것도 막는다
    r = save(sysadm, [upd(rows(sysadm)["AP_DOC_NO"], pattern="PPR-(A)-(B)")])
    assert r.status_code == 422 and ("sheet1", 0, "pattern") in err_fields(r) and "(P)" in r.json()["errors"][0]["message"]
    r = save(sysadm, [upd(rows(sysadm)["AP_DOC_ID"], pattern="GW(P)(A)-(B)")])
    assert r.status_code == 422 and ("sheet1", 0, "pattern") in err_fields(r)


def test_doc_no_30_chars_limit_5_14(sysadm):  # 5.14: 문서번호의 구성정의는 ERP `appr_doc_no` varchar(30)이라 30자를 넘는 정의를 거절한다
    row = rows(sysadm)["AP_DOC_NO"]
    r = save(sysadm, [upd(row, pattern="(P)-LONGLONGLONG-(A)-(B)")])  # 10 + 1 + 12 + 1 + 4 + 1 + 4 = 33
    assert r.status_code == 422 and "30" in r.json()["errors"][0]["message"]
    assert save(sysadm, [upd(row, pattern="(P)-(A)-(B)", serial_len=6)]).status_code == 200  # 10 + 1 + 4 + 1 + 6 = 22


def test_shrinking_digits_below_issued_rejected_and_change_warns(sysadm, db):  # 5.14: 이미 번호를 낸 규칙은 자릿수를 줄이지 못하고, 구성정의를 바꾸면 경고한다(다음 번호부터)
    with clock.freeze(T0), db() as s:
        for _ in range(12):
            next_no("EX_DRAFT_NO", date(2026, 11, 18), session=s)  # 12번까지 나갔다
    row = rows(sysadm)["EX_DRAFT_NO"]
    r = save(sysadm, [upd(row, serial_len=1)])
    assert r.status_code == 422 and ("sheet1", 0, "serial_len") in err_fields(r)
    r = save(sysadm, [upd(row, serial_len=6)])  # 늘리는 것은 된다. 이미 낸 규칙이라 경고
    assert r.status_code == 200 and "다음 번호부터" in r.json()["message"]
    r = save(sysadm, [upd(rows(sysadm)["FM_SEAL_USE"], remark="비고만")])  # 번호를 안 낸 규칙, 비고만 바꾸면 경고 없다
    assert r.status_code == 200 and "다음 번호부터" not in r.json()["message"]
    r = save(sysadm, [upd(rows(sysadm)["EX_DRAFT_NO"], pattern="EX(A)_(B)")])  # 이미 낸 규칙의 구성정의 변경 → 경고
    assert r.status_code == 200 and "다음 번호부터" in r.json()["message"]


def test_auto_off_warns(sysadm):  # 7.10 1단계: 자동생성여부를 끄면 부른 쪽이 번호를 넘겨야 한다 — 끄는 순간 경고
    r = save(sysadm, [upd(rows(sysadm)["EX_DRAFT_NO"], auto_yn=False)])
    assert r.status_code == 200 and "자동생성을 껐습니다" in r.json()["message"]


def test_preview_action_does_not_save(sysadm, db):  # 구현이 더한 [미리보기]: 저장하지 않고 입력값으로 견본번호를 만든다
    row = rows(sysadm)["AP_DOC_NO"]
    with clock.freeze(T0):
        r = sysadm.post(URL + "/actions/preview", json={"rows": [upd(row, pattern="(P)/(A)")]})
        assert r.status_code == 422
        r = sysadm.post(URL + "/actions/preview", json={"rows": [upd(row, pattern="(P)_(A)_(B)", serial_len=3)]})
        assert r.status_code == 200 and r.json()["result"]["sample"] == "PPR_2026_001"
    with db() as s:
        assert s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.rule_cd == "AP_DOC_NO")).one().pattern == "(P)-(A)-(B)"


def test_permissions_8_1(sysadm, auditor, make_user, login_as):  # 8.1: SYSADMIN 읽고쓰기, AUDIT 읽기, 일반 사원 403
    assert rows(auditor)
    assert save(auditor, [upd(rows(auditor)["AP_DOC_ID"], remark="x")]).status_code == 403
    make_user("t14gen")
    g = login_as("t14gen")
    assert g.post(URL + "/query", json={"cond": {}}).status_code == 403


def test_stale_row_conflict(sysadm):  # 2.2: 다른 사람이 먼저 고쳤으면 409
    row = rows(sysadm)["FM_SEAL_USE"]
    assert save(sysadm, [upd(row, remark="먼저")]).status_code == 200
    assert save(sysadm, [upd(row, remark="늦게", updated_at="2001-01-01T00:00:00")]).status_code == 409
