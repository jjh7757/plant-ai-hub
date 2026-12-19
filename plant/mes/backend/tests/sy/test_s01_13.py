"""01-13 업무별외부키생성정의등록 (01 5.13절, 3.3·7.7절)."""

from __future__ import annotations

import json
from datetime import date

from sqlalchemy import select

from plant_common import clock

from mes import core
from mes.modules.sy.models import SyDataChangeLog, SyExtKeyRule, SyExtKeySeq

P = "/api/v1/mes/sy/01-13"


def _sysadmin(make_user, login_as, uid="tekadm"):
    make_user(uid, ["SYSADMIN"])
    return login_as(uid)


def _rules(c):
    r = c.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return {x["rule_cd"]: x for x in r.json()["sheets"]["rule"]["rows"]}


def _save(c, *rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"rule": list(rows)}})


def _u(row, **kw):
    return {**row, "_state": "U", **kw}


def test_def(make_user, login_as):  # 01 5.13: 시트 열, 버튼
    c = _sysadmin(make_user, login_as)
    d = c.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query", "save"] and d["cond"] == []
    sh = d["sheets"][0]
    assert [f["label"] for f in sh["columns"] if not f.get("hidden")][:11] == [
        "외부키생성정의명", "대상 문서", "담당 문서", "자동생성여부", "구성정의", "(A)년월일구분", "(B)일련번호자릿수",
        "(C)단위(공장)", "(P) 뜻", "견본번호", "비고"]
    ro = {f["name"] for f in sh["columns"] if f.get("readonly")}
    assert {"rule_name", "rule_cd", "owner_doc", "parent_desc", "sample"} <= ro
    assert sh["row_add"] is False and sh["row_delete"] is False


def test_query_rows_and_samples(make_user, login_as):  # 3.3절: 규칙 15개, 견본은 오늘 날짜와 견본 부모값
    c = _sysadmin(make_user, login_as)
    rules = _rules(c)
    assert len(rules) >= 15 and {"PP_RESULT", "QI_INSP", "SY_TERM", "MT_PIECE", "DB_BOOK", "WD_JOINT"} <= set(rules)
    y = clock.today()
    assert rules["PP_RESULT"]["sample"] == f"WR{y:%Y%m%d}0001"
    assert rules["QI_INSP"]["sample"] == f"QI-{y:%Y}-00001"
    assert rules["MT_PIECE"]["sample"] == "MI202611180003-01"  # (P) 견본 부모값은 저장된 견본번호에서 되찾는다
    assert rules["WD_JOINT"]["sample"] == "HPEV-CW-001"
    assert rules["DB_BOOK"]["sample"] == "DB-HRS-260202-001-01" and rules["QI_ITP"]["sample"] == "ITP-202611150002"
    assert rules["PP_RESULT"]["updated_by_nm"] is not None or "updated_at" in rules["PP_RESULT"]
    t = rules["SY_TERM"]
    assert t["unit_c"] == "공장" and t["parent_desc"] is None and t["sample"].startswith("POP-") and t["sample"].endswith("-001")
    assert rules["MD_STD_WI"]["parent_desc"] == "공정코드"


def test_update_rule_changes_next_no_and_logs(make_user, login_as, db):  # 7.7 계산이 바뀐 구성정의를 쓴다, 변경 기록
    c = _sysadmin(make_user, login_as)
    row = _rules(c)["QI_INSP"]
    r = _save(c, _u(row, serial_len=6, pattern="QC-(A)-(B)", remark="시험"))
    assert r.status_code == 200, r.text
    with db() as s:
        assert core.next_no("QI_INSP", date(2026, 12, 11), session=s) == "QC-2026-000001"
    new = _rules(c)["QI_INSP"]
    assert new["pattern"] == "QC-(A)-(B)" and new["serial_len"] == 6 and new["remark"] == "시험"
    assert new["sample"] == f"QC-{clock.today():%Y}-000001"
    with db() as s:
        assert s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.rule_cd == "QI_INSP")).one().sample == new["sample"]
        log = [x for x in s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_ext_key_rule",
                                                                    SyDataChangeLog.work_kind == "수정"))]
    ch = json.loads(log[-1].changes)
    assert ch["pattern"] == ["QI-(A)-(B)", "QC-(A)-(B)"] and ch["serial_len"] == [5, 6] and "sample" in ch


def test_auto_yn_off_returns_none(make_user, login_as, db):  # 7.7 1: 자동생성여부가 꺼지면 사람이 넣은 번호
    c = _sysadmin(make_user, login_as)
    assert _save(c, _u(_rules(c)["PP_RESULT"], auto_yn=False)).status_code == 200
    with db() as s:
        assert core.next_no("PP_RESULT", date(2026, 12, 11), session=s) is None


def test_pattern_validation(make_user, login_as):  # 5.13: (B)가 한 번 이하, 고정 문자, 짝
    c = _sysadmin(make_user, login_as)
    rules = _rules(c)
    qi = rules["QI_INSP"]
    cases = [
        (qi, {"pattern": "QI-(B)-(B)"}, "pattern"),  # (B)가 둘
        (qi, {"pattern": "QI-(A)-(B)(A)"}, "pattern"),  # (A)가 둘
        (qi, {"pattern": "QI-(A)-(B)", "serial_len": 0}, "serial_len"),  # (B)가 있는데 자릿수 0
        (qi, {"pattern": "QI-(A)", "serial_len": 5}, "serial_len"),  # (B)가 없는데 자릿수가 있다
        (qi, {"pattern": "QI-(A)-(B)", "serial_len": 10}, "serial_len"),
        (qi, {"pattern": "QI-(A)-(B)", "date_kind": "없음"}, "date_kind"),  # (A)가 있는데 없음
        (qi, {"pattern": "QI-(B)", "date_kind": "YYYY"}, "date_kind"),  # (A)가 없는데 년월일구분
        (qi, {"pattern": "QI/(A)-(B)"}, "pattern"),  # 고정 문자
        (qi, {"pattern": "QI-(X)-(B)"}, "pattern"),  # 모르는 자리표시
        (qi, {"pattern": "QI-(A)-(B)", "unit_c": "공장"}, "unit_c"),  # (C)가 없는데 단위
        (qi, {"pattern": "QI-(C)-(A)-(B)"}, "unit_c"),  # (C)가 있는데 단위가 없다
        (qi, {"pattern": "QI-(A)-(B)", "date_kind": "YYYYMM"}, "date_kind"),
        (qi, {"pattern": "(P)-QI-(A)-(B)"}, "pattern"),  # (P)를 받지 않는 규칙에 (P)를 더함
        (rules["MT_PIECE"], {"pattern": "PC-(B)"}, "pattern"),  # (P)를 쓰는 규칙에서 (P)를 지움
        (rules["QI_ITP"], {"pattern": "ITP-"}, "pattern"),
        (qi, {"pattern": "Q" * 51}, "pattern"),
    ]
    for base, change, field in cases:
        r = _save(c, _u(base, **change))
        assert r.status_code == 422, (change, r.text)
        e = r.json()["errors"][0]
        assert (e["block"], e["row"], e["field"]) == ("rule", 0, field), (change, e)
    r = _save(c, _u(rules["QI_ITP"], pattern=""))  # 구성정의는 필수(화면 틀)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "pattern"


def test_pattern_validation_ok_cases(make_user, login_as):  # (C)·(P) 그대로, (A) 형식 바꿈
    c = _sysadmin(make_user, login_as)
    rules = _rules(c)
    assert _save(c, _u(rules["SY_TERM"], pattern="TERM-(C)-(B)", serial_len=4),
                 _u(rules["MD_STD_WI"], pattern="WI_(P)-(B)"),
                 _u(rules["PP_RESULT"], date_kind="YYMMDD", pattern="WR(A)(B)")).status_code == 200
    assert _rules(c)["PP_RESULT"]["sample"] == f"WR{clock.today():%y%m%d}0001"
    assert _rules(c)["MD_STD_WI"]["sample"] == "WI_P50-001"


def test_b_less_rule_needs_no_serial(make_user, login_as):  # (B)가 없는 규칙(ITP)은 자릿수 0
    c = _sysadmin(make_user, login_as)
    row = _rules(c)["QI_ITP"]
    assert row["serial_len"] == 0
    assert _save(c, _u(row, remark="비고만")).status_code == 200
    r = _save(c, _u(_rules(c)["QI_ITP"], serial_len=3))
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "serial_len"


def test_cannot_shrink_below_issued(make_user, login_as, db):  # 이미 낸 번호보다 자릿수를 줄일 수 없다(다음 번호를 못 만든다)
    c = _sysadmin(make_user, login_as)
    with db() as s:
        rule = s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.rule_cd == "HT_CHARGE")).one()
        s.add(SyExtKeySeq(rule_seq=rule.rule_seq, stem="HT-2026-", unit_key="", last_serial=123, updated_at=clock.now()))
    r = _save(c, _u(_rules(c)["HT_CHARGE"], serial_len=2))
    assert r.status_code == 422
    assert r.json()["errors"][0]["field"] == "serial_len" and "123" in r.json()["errors"][0]["message"]
    assert _save(c, _u(_rules(c)["HT_CHARGE"], serial_len=3)).status_code == 200


def test_warning_when_rule_already_issued(make_user, login_as, db):  # 5.13: 이미 번호를 낸 규칙의 구성정의를 바꾸면 경고
    c = _sysadmin(make_user, login_as)
    with db() as s:
        assert core.next_no("NC_NCR", date(2026, 12, 11), session=s) == "NCR-2026-0001"
    r = _save(c, _u(_rules(c)["NC_NCR"], pattern="NC-(A)-(B)"))
    assert r.status_code == 200 and "경고" in r.json()["message"] and "다음 번호부터" in r.json()["message"]
    with db() as s:  # 다음 번호는 새 줄기로 센다
        assert core.next_no("NC_NCR", date(2026, 12, 11), session=s) == "NC-2026-0001"
    r = _save(c, _u(_rules(c)["TR_CASE"], remark="새로 낸 적 없는 규칙"))  # 번호를 낸 적 없으면 경고가 없다
    assert r.status_code == 200 and "경고" not in r.json()["message"]
    r = _save(c, _u(_rules(c)["NC_NCR"], remark="구성정의는 그대로"))  # 구성정의가 안 바뀌면 경고 없음
    assert "경고" not in r.json()["message"]


def test_rows_cannot_be_added_or_deleted(make_user, login_as):  # 5.13 추가·삭제하지 않는다
    c = _sysadmin(make_user, login_as)
    row = _rules(c)["QI_INSP"]
    assert _save(c, {**row, "_state": "A", "rule_cd": "X_NEW"}).status_code == 422  # 화면 틀이 막는다
    assert _save(c, {**row, "_state": "D"}).status_code == 422
    assert _rules(c)["QI_INSP"]["pattern"] == "QI-(A)-(B)"


def test_readonly_columns_are_not_saved(make_user, login_as):  # 대상 문서·(P) 뜻·견본번호는 회색
    c = _sysadmin(make_user, login_as)
    row = _rules(c)["MT_PIECE"]
    r = _save(c, _u(row, rule_cd="HACK", rule_name="바꿈", parent_desc="바꿈", sample="X", remark="비고"))
    assert r.status_code == 200
    now = _rules(c)["MT_PIECE"]
    assert (now["rule_cd"], now["rule_name"], now["parent_desc"]) == ("MT_PIECE", "피스번호", "식별표 번호")
    assert now["remark"] == "비고"


def test_unknown_row_and_stale_lock(make_user, login_as):
    c = _sysadmin(make_user, login_as)
    r = _save(c, {"_state": "U", "rule_seq": 99999, "pattern": "X-(B)", "date_kind": "없음", "serial_len": 3})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "rule_seq"
    r = _save(c, _u(_rules(c)["QI_INSP"], remark="x", updated_at="2001-01-01T00:00:00"))
    assert r.status_code == 409


def test_permissions_403(make_user, login_as):  # 01-13은 SYSADMIN만 RW(8.1)
    make_user("tekv", ["VIEWER"])
    c = login_as("tekv")
    assert c.get(f"{P}/def").status_code == 403
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 403
    assert _save(c).status_code == 403
    make_user("tekp", ["PRODCTL"])
    assert login_as("tekp").get(f"{P}/def").status_code == 403
