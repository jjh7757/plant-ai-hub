"""01-25 보관정책설정 (01 5.25절, 3.8절, 7.16절, 8.1절): 조회, 최소 검사, 줄이기의 사유·SY-POLICY-CHANGE, 문서·첨부 보존 기간, 읽기 권한. 시연 seed가 있다는 전제다."""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from gw.modules.nt.models import NtItem, NtRule
from gw.modules.sy.models import SyDataChangeLog, SyEnv, SyRetention
from gw.modules.sy.services import env

URL = "/api/v1/gw/sy/01-25"


@pytest.fixture()
def sysadm(make_user, login_as):
    make_user("t25adm", ["SYSADMIN"], name="시험관리")
    return login_as("t25adm")


@pytest.fixture()
def auditor(make_user, login_as):
    make_user("t25aud", ["AUDIT"], name="시험감사")
    return login_as("t25aud")


def load(c):
    r = c.post(URL + "/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return r.json()


def row_of(data, target_nm: str):
    return next(r for r in data["sheets"]["retention"]["rows"] if r["target_cd_nm"] == target_nm)


def save(c, data, rows, **head):
    h = {**data["head"], **head}
    return c.post(URL + "/save", json={"head": h, "sheets": {"retention": [{**r, "_state": "U"} for r in rows]}})


def notices(db):
    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "SY-POLICY-CHANGE")).one()
        return [i.card_json for i in s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq))]


def test_definition_tabs_and_columns(sysadm):  # 5.25절: 탭 `보관 정책 설정`·`로그 기간 설정`과 열
    d = sysadm.get(URL + "/def").json()["def"]
    assert [t["label"] for t in d["tabs"]] == ["보관 정책 설정", "로그 기간 설정"] and d["buttons"] == ["query", "save"]
    cols = [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert cols == ["보관대상", "테이블", "담당 문서", "보관 기간", "단위", "최소", "정리방식", "마지막 정리일시", "지운 건수"]
    ro = {c["name"] for c in d["sheets"][0]["columns"] if c.get("readonly")}
    assert {"target_cd", "table_name", "owner_doc", "min_text", "purge_kind", "last_purge_at", "last_purge_count"} <= ro


def test_query_policy_head_and_rows(sysadm):  # 5.25절 [보관 정책 설정]: 문서 보존 기간 10, 첨부 기본 10, 표시만, 회색 칸 / 3.8절 14행
    data = load(sysadm)
    h = data["head"]
    assert h["doc_retain_years"] == 10 and h["att_retain_years"] == 10 and h["overdue_action"] == "표시만"
    assert isinstance(h["overdue_docs"], int) and isinstance(h["overdue_files"], int)
    rows = data["sheets"]["retention"]["rows"]
    assert len(rows) == 14
    r = row_of(data, "연동 기록")
    assert r["keep_value"] == 1 and r["keep_unit"] == "년" and r["min_text"] == "1년"
    # 여러 테이블: 담당 문서가 @purge로 등록한 테이블이 쉼표로 함께 보인다(3.8절)
    assert {t.strip() for t in r["table_name"].split(",")} == {"if_log", "if_outbox", "ex_draft_reject"}
    assert [t.strip() for t in row_of(data, "문서 열람 이력")["table_name"].split(",")] == ["ap_view_log", "ap_print_log"]
    assert row_of(data, "결재 처리 이력")["keep_value"] is None


def test_overdue_counts_are_live(sysadm, db):  # 5.25절: 보존 기한이 지난 문서·첨부 수(회색)는 읽을 때 센다
    from gw.modules.sy.models import SyAttachFile, SyAttachGroup

    base = load(sysadm)["head"]["overdue_files"]
    with db() as s:
        g = SyAttachGroup(retain_until=clock.today().replace(year=clock.today().year - 1), sec_grade=code("1508", "사내", session=s))
        s.add(g)
        s.flush()
        s.add(SyAttachFile(attach_group_seq=g.attach_group_seq, serl=1, file_name="x.pdf", file_size=1, sec_grade=code("1508", "사내", session=s),
                           data_origin=code("1509", "자사", session=s)))
    assert load(sysadm)["head"]["overdue_files"] == base + 1


def test_minimum_is_enforced_with_field_error(sysadm, db):  # 5.25절 규칙: 최소보다 짧게 저장할 수 없다(422, 칸까지)
    data = load(sysadm)
    r = row_of(data, "첨부 열람 기록")  # 10년, 최소 10년
    resp = save(sysadm, data, [{**r, "keep_value": 9}], change_reason="시험")
    assert resp.status_code == 422
    e = resp.json()["errors"][0]
    assert (e["block"], e["row"], e["field"]) == ("retention", 0, "keep_value")  # 행 번호는 보낸 행의 순서
    assert "최소(10년)" in e["message"]
    with db() as s:
        assert s.scalars(select(SyRetention).where(SyRetention.target_cd == code("1528", "첨부 열람 기록"))).one().keep_value == 10


def test_minimum_across_all_rows_is_never_undercut(sysadm):  # 3.8절: 모든 행이 자기 최소 아래로는 저장되지 않는다
    data = load(sysadm)
    for r in data["sheets"]["retention"]["rows"]:
        if r["keep_value"] is None:
            continue
        mn = int(r["min_text"].rstrip("일월년"))
        resp = save(sysadm, data, [{**r, "keep_value": mn - 1}], change_reason="시험") if mn > 1 else save(sysadm, data, [{**r, "keep_value": 0}])
        assert resp.status_code == 422, r["target_cd_nm"]


def test_shortening_needs_reason_and_notifies_audit(sysadm, auditor, db):  # 5.25절: 기간을 줄이면 사유를 받고 SY-POLICY-CHANGE로 보안감사에
    data = load(sysadm)
    r = row_of(data, "로그인 기록")  # 2년, 최소 1년
    no_reason = save(sysadm, data, [{**r, "keep_value": 1}])
    assert no_reason.status_code == 422 and no_reason.json()["errors"][0]["field"] == "change_reason"
    assert not notices(db)
    ok = save(sysadm, data, [{**r, "keep_value": 1}], change_reason="개인정보 보관 최소화")
    assert ok.status_code == 200, ok.text
    with db() as s:
        assert s.scalars(select(SyRetention).where(SyRetention.target_cd == code("1528", "로그인 기록"))).one().keep_value == 1
        n = notices(db)
        assert len(n) >= 1 and any("로그인 기록" in c and "2년 → 1년" in c and "개인정보 보관 최소화" in c for c in n)
        # 변경은 데이터 변경 기록에 남는다
        assert s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_retention")).first() is not None
    # 다시 늘리는 것은 사유 없이, 알림 없이
    again = load(sysadm)
    n_before = len(notices(db))
    resp = save(sysadm, again, [{**row_of(again, "로그인 기록"), "keep_value": 3}])
    assert resp.status_code == 200 and len(notices(db)) == n_before


def test_applies_at_next_purge_not_immediately(sysadm, db):  # 5.25절: 줄인 기간은 다음 SY.LOG.PURGE부터 — 저장은 기록을 지우지 않는다
    from gw.modules.sy.models import SyLoginLog

    with db() as s:
        s.add(SyLoginLog(login_at=datetime(2025, 3, 1), input_user_id="t25-old", client_ip="1", user_agent="t",
                         result=code("1503", "성공", session=s)))
    data = load(sysadm)
    assert save(sysadm, data, [{**row_of(data, "로그인 기록"), "keep_value": 1}], change_reason="시험").status_code == 200
    with db() as s:
        assert s.scalars(select(SyLoginLog).where(SyLoginLog.input_user_id == "t25-old")).first() is not None


def test_no_period_rows_cannot_get_a_period(sysadm):  # 설계서가 비운 세부: 정리 안 함·파일 삭제 행은 기간을 정할 수 없다(더 막는 쪽)
    data = load(sysadm)
    for name in ("결재 처리 이력", "직인 사용 기록", "첨부 파일"):
        r = row_of(data, name)
        resp = save(sysadm, data, [{**r, "keep_value": 5, "keep_unit": "년"}], change_reason="시험")
        assert resp.status_code == 422 and resp.json()["errors"][0]["field"] == "keep_value", name


def test_unit_change_rules(sysadm, db):  # 단위: 월↔년은 최소를 정확히 옮길 수 있을 때만, 일은 월·년과 바꿀 수 없다
    data = load(sysadm)
    mail = row_of(data, "알림·메일 기록")  # 12월, 최소 6월
    assert save(sysadm, data, [{**mail, "keep_value": 1, "keep_unit": "년"}]).status_code == 422  # 6월을 년으로 정확히 옮길 수 없다
    body = row_of(data, "연동 대기열 본문")  # 30일, 최소 7일
    assert save(sysadm, data, [{**body, "keep_value": 1, "keep_unit": "월"}]).status_code == 422
    login = row_of(data, "로그인 기록")  # 2년, 최소 1년 → 24월, 최소 12월
    ok = save(sysadm, data, [{**login, "keep_value": 24, "keep_unit": "월"}])
    assert ok.status_code == 200, ok.text
    with db() as s:
        r = s.scalars(select(SyRetention).where(SyRetention.target_cd == code("1528", "로그인 기록"))).one()
        assert (r.keep_value, r.keep_unit, r.min_value) == (24, "월", 12)
    again = load(sysadm)
    assert save(sysadm, again, [{**row_of(again, "로그인 기록"), "keep_value": 11}], change_reason="시험").status_code == 422  # 최소 12월


def test_doc_and_attach_retention_years(sysadm, db):  # 5.25절 [보관 정책 설정]: env sy.doc_retain_years·att.retain_years, 줄이면 사유·알림
    data = load(sysadm)
    assert save(sysadm, data, [], doc_retain_years=0).status_code == 422
    assert save(sysadm, data, [], att_retain_years=100).status_code == 422
    assert save(sysadm, data, [], doc_retain_years=7).status_code == 422  # 줄이는데 사유 없음
    assert save(sysadm, data, [], doc_retain_years=7, change_reason="규정 개정").status_code == 200
    assert save(sysadm, load(sysadm), [], att_retain_years=12).status_code == 200  # 늘리기
    with db() as s:
        assert env("sy.doc_retain_years", session=s) == "7" and env("att.retain_years", session=s) == "12"
        assert s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_env")).first() is not None
    assert any("결재 문서 보존 기간" in c and "10년 → 7년" in c for c in notices(db))


def test_permissions_8_1(sysadm, auditor, make_user, login_as):  # 8.1절: SYSADMIN 읽고쓰기, AUDIT 읽기만(저장 403), 일반 403
    data = load(auditor)
    assert auditor.post(URL + "/save", json={"head": data["head"], "sheets": {}}).status_code == 403
    make_user("t25gen")
    assert login_as("t25gen").post(URL + "/query", json={"cond": {}}).status_code == 403
    assert sysadm.post(URL + "/save", json={"head": data["head"], "sheets": {}}).status_code == 200


def test_function_permission_needed_to_save(sysadm, db):  # 8.2절 SY.POLICY.EDIT가 없으면 저장 403
    from gw.modules.sy.models import SyFunc, SyGroupFuncAuth

    with db() as s:
        f = s.scalars(select(SyFunc).where(SyFunc.func_cd == "SY.POLICY.EDIT")).one()
        for a in s.scalars(select(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq)):
            s.delete(a)
    data = load(sysadm)
    assert sysadm.post(URL + "/save", json={"head": data["head"], "sheets": {}}).status_code == 403


def test_stale_row_is_rejected(sysadm):  # 낙관적 잠금: 다른 사람이 먼저 고친 행은 409
    data = load(sysadm)
    r = row_of(data, "계정 변경 기록")
    assert save(sysadm, data, [{**r, "keep_value": 6}]).status_code == 200
    assert save(sysadm, data, [{**r, "keep_value": 7}]).status_code == 409
