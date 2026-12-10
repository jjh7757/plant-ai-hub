"""PIN 처리 (01 7.5절 PIN 모양·저장·발급·잠금 해제, 4.5절 PIN 상태, 7.15절 기록)."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid

from mes.modules.md.seed.s310_accounts import DEMO_PIN
from mes.modules.sy import pin_services as ps
from mes.modules.sy.models import SyAccountChangeLog, SyWorkerPin


def _logs(s, worker_seq, kind=None):
    out = [l for l in s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_kind == "작업자",
                                                                SyAccountChangeLog.target_seq == worker_seq))]
    return [l for l in out if kind is None or code_name(l.work_kind) == kind]


# ---------------------------------------------------------------- 모양 (7.5절)


def test_shape_length_and_digits(db):  # 01 7.5 PIN 모양: 숫자 6자리(pop.pin_len)
    with db():
        for bad in ("", "12345", "1234567", "12a456", "１２３４５６", "12 456"):
            assert ps.validate_pin_shape(bad, "X123") == [f"PIN은 숫자 6자리입니다."], bad
        assert ps.validate_pin_shape("482615", "X123") == []


def test_shape_same_digit_run(db):  # 01 7.5: 같은 숫자 4개 이상 연속은 거절
    with db():
        for bad in ("111182", "821111", "829999", "000052"):
            assert any("같은 숫자" in m for m in ps.validate_pin_shape(bad, None)), bad
        assert ps.validate_pin_shape("118811", None) == [] and ps.validate_pin_shape("111482", None) == []  # 3개 연속은 된다


def test_shape_step_run(db):  # 01 7.5: 오름·내림 연속 6자리(123456 등)
    with db():
        for bad in ("123456", "234567", "345678", "456789", "654321", "987654", "543210", "012345"):
            assert any("연속 숫자" in m for m in ps.validate_pin_shape(bad, None)), bad
        for ok in ("123450", "123465", "135791", "654329"):
            assert ps.validate_pin_shape(ok, None) == [], ok


def test_shape_emp_no_tail(db):  # 01 7.5: 사번의 숫자 끝 6자리
    with db():
        assert any("사번" in m for m in ps.validate_pin_shape("250031", "X250031"))
        assert any("사번" in m for m in ps.validate_pin_shape("190027", "190027"))
        assert ps.validate_pin_shape("250032", "X250031") == []
        assert ps.validate_pin_shape("250031", "X25") == []  # 사번 숫자가 PIN 자리수보다 짧으면 비교하지 않는다
        assert any("사번" in m for m in ps.validate_pin_shape("482615", "AB-9482615"))  # 끝 6자리만 본다


def test_shape_recent_history(db):  # 01 7.5: 최근 3개 PIN은 거절
    with db():
        hist = [ps.hash_pin(p) for p in ("482615", "739104", "260815", "918273")]
        for old in ("482615", "739104", "260815"):
            assert any("다시 쓸 수 없습니다" in m for m in ps.validate_pin_shape(old, None, hist)), old
        assert ps.validate_pin_shape("918273", None, hist) == []  # 네 번째 이전은 쓸 수 있다
        with pytest.raises(Invalid):
            ps.assert_pin_shape("482615", None, hist)
        ps.assert_pin_shape("555123", None, hist)


# ---------------------------------------------------------------- 저장 (Argon2id)


def test_hash_and_verify(db):  # 01 7.5 PIN 저장: Argon2id 해시, 원문은 저장하지 않는다
    h1, h2 = ps.hash_pin("482615"), ps.hash_pin("482615")
    assert h1 != h2 and "482615" not in h1 and h1.startswith("$argon2id$")  # 소금이 다르다
    assert ps.verify_pin(h1, "482615") and not ps.verify_pin(h1, "482616") and not ps.verify_pin(None, "482615")


def test_seed_demo_pin_verifies(db):  # 시연 seed의 PIN은 DEMO_PIN이고 `인증`이다
    with db() as s:
        row = s.scalars(select(SyWorkerPin)).first()
        assert ps.verify_pin(row.pin_hash, DEMO_PIN) and ps.pin_state(row) == "인증"


# ---------------------------------------------------------------- 발급 (01-05 [PIN 발급])


def test_issue_pin(db, make_user, make_worker):  # 01 7.5 발급·4.5 임시, 7.15 PIN발급 기록(원문 없음)
    u = make_user("tpin1", ["PRODCTL"])
    w = make_worker("TW1001", pop=True)
    with db() as s:
        assert ps.pin_state(ps.get_pin(w)) == "없음"
        raw = ps.issue_pin(w, u.user_seq)
        assert len(raw) == 6 and raw.isdigit() and ps.validate_pin_shape(raw, "TW1001") == []
        row = ps.get_pin(w)
        assert ps.verify_pin(row.pin_hash, raw) and raw not in row.pin_hash
        assert ps.pin_state(row) == "임시" and row.fail_count == 0 and row.locked_at is None
        assert row.issued_by == u.user_seq and row.issued_at is not None and row.changed_at is None
        assert ps.pin_history_of(row) == [row.pin_hash]
        logs = _logs(s, w, "PIN발급")
        assert len(logs) == 1 and raw not in logs[0].detail and row.pin_hash not in logs[0].detail
        assert json.loads(logs[0].detail) == {"emp_no": "TW1001", "kind": "발급"}


def test_issue_twice_conflicts(db, make_worker):  # 이미 PIN이 있으면 [PIN 초기화]를 쓴다
    w = make_worker("TW1002", pop=True)
    with db():
        ps.issue_pin(w, 1)
        with pytest.raises(Conflict, match="PIN 초기화"):
            ps.issue_pin(w, 1)


def test_issue_requires_active_pop_worker(db, make_worker):  # 01 5.5: 재직이 아니거나 POP 사용이 꺼진 작업자에게는 발급하지 않는다
    retired = make_worker("TW1003", pop=True, work_status="퇴직")
    leave = make_worker("TW1004", pop=True, work_status="휴직")
    off = make_worker("TW1005", pop=False)
    with db():
        for w in (retired, leave, off):
            with pytest.raises(Conflict):
                ps.issue_pin(w, 1)
            with pytest.raises(Conflict):
                ps.reset_pin(w, 1)
        with pytest.raises(Conflict, match="없는 작업자"):
            ps.issue_pin(999999, 1)
        assert ps.get_pin(retired) is None


def test_temp_pin_follows_shape_rules(db, make_worker):  # 임시 PIN도 모양 규칙을 지킨다(사번 끝자리 제외)
    w = make_worker("TW123456", pop=True)
    with db():
        pins = []
        for _ in range(15):
            if ps.get_pin(w) is None:
                pins.append(ps.issue_pin(w, 1))
            else:
                pins.append(ps.reset_pin(w, 1))
        for p in pins:
            assert len(p) == 6 and p.isdigit() and p != "123456"
            assert not ps._has_same_run(p, 4) and not ps._has_step_run(p, 6)


# ---------------------------------------------------------------- 초기화·잠금 해제


def test_reset_pin(db, make_worker):  # 01 4.5 [PIN 초기화] → 새 임시, 잠금·실패 횟수도 푼다
    w = make_worker("TW1006", pop=True)
    with db() as s:
        first = ps.issue_pin(w, 1)
        row = ps.get_pin(w)
        row.pin_type = code("1535", "인증")
        row.fail_count, row.locked_at = 5, clock.now()
        assert ps.pin_state(row) == "잠김"
        second = ps.reset_pin(w, 2)
        row = ps.get_pin(w)
        assert second != first and ps.verify_pin(row.pin_hash, second) and not ps.verify_pin(row.pin_hash, first)
        assert ps.pin_state(row) == "임시" and row.fail_count == 0 and row.locked_at is None and row.issued_by == 2
        assert len(ps.pin_history_of(row)) == 2
        kinds = [json.loads(l.detail)["kind"] for l in _logs(s, w, "PIN발급")]
        assert sorted(kinds) == ["발급", "초기화"]


def test_reset_without_pin_conflicts(db, make_worker):
    w = make_worker("TW1007", pop=True)
    with db():
        with pytest.raises(Conflict, match="PIN 발급"):
            ps.reset_pin(w, 1)


def test_history_keeps_latest_three(db, make_worker):  # pop.pin_reuse_limit(3)
    w = make_worker("TW1008", pop=True)
    with db():
        ps.issue_pin(w, 1)
        for _ in range(5):
            ps.reset_pin(w, 1)
        assert len(ps.pin_history_of(ps.get_pin(w))) == 3
        assert ps.pin_history_of(ps.get_pin(w))[0] == ps.get_pin(w).pin_hash


def test_unlock_pin(db, make_worker, make_user):  # 01 7.5 잠금 해제: 실패 횟수 0, 계정 변경 기록 PIN잠금해제(반장 기록)
    boss = make_user("tfore", ["FOREMAN"])
    w = make_worker("TW1009", pop=True)
    with db() as s:
        ps.issue_pin(w, boss.user_seq)
        row = ps.get_pin(w)
        row.fail_count, row.locked_at = 5, clock.now()
        ps.unlock_pin(w, boss.user_seq, by_worker_seq=boss.worker_seq)
        row = ps.get_pin(w)
        assert row.fail_count == 0 and row.locked_at is None and row.unlock_by == boss.user_seq and row.unlock_at
        assert ps.pin_state(row) == "임시"  # 잠금만 풀린다. 임시/인증은 그대로
        logs = _logs(s, w, "PIN잠금해제")
        assert len(logs) == 1 and logs[0].actor_worker_seq == boss.worker_seq
    with db():
        with pytest.raises(Conflict):
            ps.unlock_pin(make_worker("TW1010", pop=True), 1)  # PIN이 없다


# ---------------------------------------------------------------- 작업자가 바꿈 (P01-03)


def test_change_pin(db, make_worker):  # 01 4.5: 임시 → 첫 로그인 변경 → 인증
    w = make_worker("TW1011", pop=True)
    with db() as s:
        raw = ps.issue_pin(w, 1)
        ps.change_pin(w, raw, "739104")
        row = ps.get_pin(w)
        assert ps.pin_state(row) == "인증" and ps.verify_pin(row.pin_hash, "739104") and row.changed_at is not None
        assert len(ps.pin_history_of(row)) == 2
        logs = _logs(s, w, "PIN변경")
        assert len(logs) == 1 and "739104" not in logs[0].detail and row.pin_hash not in logs[0].detail


def test_change_pin_failures(db, make_worker):
    w = make_worker("TW1012", pop=True)
    with db():
        raw = ps.issue_pin(w, 1)
        with pytest.raises(ps.PinMismatch):  # 현재 PIN이 틀림(실패 횟수는 부른 쪽이 센다)
            ps.change_pin(w, "000001", "739104")
        assert ps.get_pin(w).fail_count == 0
        for bad in ("12345", "111182", "123456", "TW1012", raw):  # 모양·같은 값
            with pytest.raises(Invalid):
                ps.change_pin(w, raw, bad)
        assert ps.pin_state(ps.get_pin(w)) == "임시"  # 실패하면 그대로
        ps.change_pin(w, raw, "739104")
        with pytest.raises(Invalid, match="다시 쓸 수 없습니다"):  # 최근 3개(지금 PIN·임시 PIN)는 못 쓴다
            ps.change_pin(w, "739104", raw)
        ps.change_pin(w, "739104", "260815")
        with pytest.raises(Invalid, match="다시 쓸 수 없습니다"):
            ps.change_pin(w, "260815", "739104")
        assert isinstance(ps.PinMismatch("x"), Invalid)


def test_change_pin_locked_or_missing(db, make_worker):
    w = make_worker("TW1013", pop=True)
    with db():
        with pytest.raises(Conflict, match="PIN이 없습니다"):
            ps.change_pin(w, "482615", "739104")
        raw = ps.issue_pin(w, 1)
        ps.get_pin(w).locked_at = clock.now()
        with pytest.raises(Conflict, match="잠겨"):
            ps.change_pin(w, raw, "739104")


def test_pin_state_values(db, make_worker):  # 01-05 PIN 상태: 없음·임시·인증·잠김
    w = make_worker("TW1014", pop=True)
    with db():
        assert ps.pin_state(None) == "없음"
        ps.issue_pin(w, 1)
        row = ps.get_pin(w)
        assert ps.pin_state(row) == "임시"
        row.locked_at = clock.now()
        assert ps.pin_state(row) == "잠김"
