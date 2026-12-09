"""01-11 사용자로그인정책 (01 5.11절, 7.3·7.12절, 8.1·8.2절): 조회·저장, 값의 범위, 정책 완화의 사유와 SY-POLICY-CHANGE. 시연 seed가 있다는 전제다."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from plant_common.codes import code

from gw.modules.nt.models import NtItem, NtRule
from gw.modules.sy.models import SyDataChangeLog, SyFunc, SyGroupFuncAuth, SyLoginPolicy

URL = "/api/v1/gw/sy/01-11"


@pytest.fixture()
def sysadm(make_user, login_as):
    make_user("t11adm", ["SYSADMIN"])
    return login_as("t11adm")


@pytest.fixture()
def auditor(make_user, login_as):
    make_user("t11aud", ["AUDIT"])
    return login_as("t11aud")


def head(c):
    r = c.post(URL + "/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    return r.json()["head"]


def save(c, **chg):
    h = {**head(c), **chg}
    return c.post(URL + "/save", json={"head": h, "sheets": {}})


def notices(db):
    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "SY-POLICY-CHANGE")).one()
        return [(i.recipient_user_seq, i.card_json) for i in s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq))]


def test_definition_matches_5_11(sysadm):  # 5.11: 머리 [비밀번호]·[세션]·[2단계 인증]의 항목
    d = sysadm.get(URL + "/def").json()["def"]
    assert d["buttons"] == ["query", "save"] and [t["label"] for t in d["tabs"]] == ["비밀번호", "세션", "2단계 인증"]
    lab = {f["name"]: f["label"] for f in d["head"]["fields"]}
    pw = d["tabs"][0]["head_fields"]
    assert [lab[n] for n in pw] == ["비밀번호 최소 자리수", "같은 문자 반복 제한", "필수 숫자", "필수 대문자", "필수 소문자", "필수 특수문자",
                                   "비밀번호 유효일수", "비밀번호 실패허용 횟수", "최근 n회 이내 사용한 비밀번호 재사용 제한"]
    assert [lab[n] for n in d["tabs"][1]["head_fields"]] == ["세션종료 기준시간(분)", "화면잠금 기준시간(분)", "휴면처리 기간(일)"]
    assert [lab[n] for n in d["tabs"][2]["head_fields"][:6]] == ["2단계 인증 사용", "대상", "허용 수단", "인증번호 자리수", "인증번호 유효시간(분)",
                                                                "인증번호 실패 허용"]
    req = {f["name"] for f in d["head"]["fields"] if f["required"]}
    assert {"pw_min_len", "pw_repeat_limit", "pw_valid_days", "fail_limit", "reuse_limit", "session_timeout_min", "lock_screen_min",
            "dormant_days"} <= req  # ★
    assert [o["label"] for o in next(f for f in d["head"]["fields"] if f["name"] == "mfa_target")["options"]] == ["관리 그룹", "지정 사용자", "전체"]


def test_permissions_8_1_8_2(sysadm, auditor, make_user, login_as, db):  # 8.1: SYSADMIN 쓰기, AUDIT 읽기, 일반 403 / 8.2: SY.POLICY.EDIT
    assert head(auditor)["pw_min_len"] == 9
    assert auditor.post(URL + "/save", json={"head": head(auditor), "sheets": {}}).status_code == 403
    make_user("t11gen")
    assert login_as("t11gen").post(URL + "/query", json={"cond": {}}).status_code == 403
    with db() as s:
        f = s.scalars(select(SyFunc).where(SyFunc.func_cd == "SY.POLICY.EDIT")).one()
        for a in s.scalars(select(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq)):
            s.delete(a)
    assert save(sysadm).status_code == 403


def test_seed_values_5_11(sysadm):  # 5.11 seed: 9자리, 3번 연속 금지, 숫자·영문·특수문자, 90일, 5회, 3회, 세션 30분, 잠금 15분, 휴면 90일, 2단계 관리 그룹 6자리 5분 5회
    h = head(sysadm)
    assert (h["pw_min_len"], h["pw_repeat_limit"], h["req_digit"], h["req_lower"], h["req_special"], h["pw_valid_days"], h["fail_limit"],
            h["reuse_limit"], h["session_timeout_min"], h["lock_screen_min"], h["dormant_days"]) == (9, 3, True, True, True, 90, 5, 3, 30, 15, 90)
    assert h["mfa_use"] is True and h["mfa_target"] == "admin" and h["mfa_code_len"] == 6 and h["mfa_code_valid_min"] == 5 and h["mfa_fail_limit"] == 5
    assert h["mfa_methods"] == code("1505", "E-mail")


def test_tightening_needs_no_reason_and_applies_5_11(sysadm, db):  # 엄격하게 바꾸면 사유 없이 저장되고 알림은 없다
    r = save(sysadm, pw_min_len=12, fail_limit=3, session_timeout_min=20)
    assert r.status_code == 200, r.text
    assert "다음 로그인" in r.json()["message"]
    h = head(sysadm)
    assert (h["pw_min_len"], h["fail_limit"], h["session_timeout_min"]) == (12, 3, 20)
    assert notices(db) == []


def test_new_policy_is_used_by_password_check_5_11_7_3(sysadm, db, make_user):  # 바꾼 자리수가 비밀번호 규칙에 쓰인다
    from gw.modules.sy.login import password_rules_text
    assert save(sysadm, pw_min_len=14).status_code == 200
    with db() as s:
        assert "14자 이상" in password_rules_text(s)


@pytest.mark.parametrize("field,value", [
    ("pw_min_len", 7), ("pw_min_len", 65), ("pw_valid_days", 366), ("fail_limit", 0), ("fail_limit", 21), ("reuse_limit", 25),
    ("session_timeout_min", 4), ("session_timeout_min", 481), ("lock_screen_min", 0), ("dormant_days", 29),
    ("mfa_code_len", 3), ("mfa_code_valid_min", 31), ("mfa_fail_limit", 11), ("pw_repeat_limit", 11),
])
def test_value_ranges_5_11(sysadm, db, field, value):  # 값의 범위 검사: 422, 칸까지
    before = head(sysadm)[field]
    r = save(sysadm, **{field: value})
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert (e["block"], e["row"], e["field"]) == ("head", None, field) and "사이" in e["message"]
    assert head(sysadm)[field] == before


def test_required_fields_5_11(sysadm):  # ★ 필수 칸을 비우면 422
    r = save(sysadm, pw_min_len=None)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "pw_min_len"


def test_bad_mfa_target_and_method_5_11(sysadm):  # 대상은 admin·all·listed, 수단은 E-mail뿐, 사용하면 수단이 있어야 한다
    r = save(sysadm, mfa_target="nobody")
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "mfa_target"
    r = save(sysadm, mfa_methods="")
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "mfa_methods"
    r = save(sysadm, mfa_methods="1505999")
    assert r.status_code == 422


@pytest.mark.parametrize("chg,item", [
    ({"pw_min_len": 8}, "비밀번호 최소 자리수"),
    ({"pw_valid_days": 120}, "비밀번호 유효일수"),
    ({"pw_valid_days": 0}, "비밀번호 유효일수"),
    ({"fail_limit": 10}, "비밀번호 실패허용 횟수"),
    ({"pw_repeat_limit": 0}, "같은 문자 반복 제한"),
    ({"pw_repeat_limit": 5}, "같은 문자 반복 제한"),
    ({"reuse_limit": 1}, "재사용 제한"),
    ({"req_special": False}, "필수 특수문자"),
    ({"session_timeout_min": 60}, "세션종료 기준시간"),
    ({"lock_screen_min": 30}, "화면잠금 기준시간"),
    ({"dormant_days": 180}, "휴면처리 기간"),
    ({"mfa_use": False}, "2단계 인증 사용"),
    ({"mfa_code_len": 4}, "인증번호 자리수"),
    ({"mfa_code_valid_min": 10}, "인증번호 유효시간"),
    ({"mfa_fail_limit": 8}, "인증번호 실패 허용"),
])
def test_weakening_needs_reason_and_notifies_audit_5_11_7_12(sysadm, db, chg, item):  # 5.11: 약하게 바꾸면 사유, SY-POLICY-CHANGE를 보안감사에
    r = save(sysadm, **chg)
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert (e["block"], e["field"]) == ("head", "change_reason")
    assert notices(db) == []
    r = save(sysadm, change_reason="외부 감사 지적 대응", **chg)
    assert r.status_code == 200 and "보안감사에 알렸습니다" in r.json()["message"]
    n = notices(db)
    assert len(n) == 1 and item in n[0][1] and "외부 감사 지적 대응" in n[0][1] and "시험t11adm" in n[0][1]
    with db() as s:
        from gw.modules.sy.models import SyUser
        assert n[0][0] == s.scalars(select(SyUser).where(SyUser.user_id == "110008")).one().user_seq  # 윤가영
        assert s.get(SyLoginPolicy, 1) is not None


def test_mfa_target_narrowing_is_weakening_5_11(sysadm, db):  # 대상 줄이기: 전체 → 관리 그룹은 완화, 관리 그룹 → 전체는 강화
    assert save(sysadm, mfa_target="all").status_code == 200 and notices(db) == []
    assert save(sysadm, mfa_target="admin").status_code == 422
    r = save(sysadm, mfa_target="admin", change_reason="대상 축소")
    assert r.status_code == 200 and "2단계 인증 대상" in notices(db)[0][1]


def test_unchanged_save_is_quiet_5_11(sysadm, db):  # 바뀐 게 없으면 알림도 기록도 없다
    with db() as s:
        n = len(list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_login_policy"))))
    r = save(sysadm)
    assert r.status_code == 200 and "0건" in r.json()["message"]
    assert notices(db) == []
    with db() as s:
        assert len(list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_login_policy")))) == n


def test_change_is_recorded_7_16(sysadm, db):  # 7.16: 로그인 정책 변경은 데이터 변경 기록에 변경 전·후로 남는다
    assert save(sysadm, pw_min_len=11).status_code == 200
    with db() as s:
        logs = list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_login_policy").order_by(SyDataChangeLog.log_seq)))
    assert logs and "pw_min_len" in logs[-1].changes
    ch = json.loads(logs[-1].changes)["pw_min_len"]
    assert ch == [9, 11] or [int(x) for x in ch] == [9, 11]


def test_stale_save_409(sysadm):  # 규격 2.2: 낙관적 잠금
    r = save(sysadm, pw_min_len=10, updated_at="2020-01-01T00:00:00")
    assert r.status_code == 409
