"""02 7.6 부재와 대결: `delegate_of` 표 여섯 줄, `delegators_of`, `absence_of`, `delegate_problem`, 대결자의 조건 표 여섯 줄,
부재 설정(본인·결재관리자) 표, 4.3 상태 전이(저장·취소·오늘 끝내기·대결 거절), 대결자 후보 순서, 7.13 임수빈의 부재."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from gw.modules.al.models import AlAbsence, AlCheckItem
from gw.modules.al.services import (
    absence_cancel, absence_candidates, absence_check, absence_decline, absence_end_today, absence_list, absence_of,
    absence_preview, absence_save, delegate_of, delegate_problem, delegators_of,
)
from gw.modules.og.models import OgEmp

from tests.al.helpers import BAE, HWANG, JO, JUNG, KANG, KIM, LEE, LIM, NOH, absence, set_duty, uid

D = date
J15, J19, J20 = D(2027, 1, 15), D(2027, 1, 19), D(2027, 1, 20)


def dof(s, who=LIM, on=J15, grade=None, drafter=None):
    return delegate_of(who, on, grade, drafter, session=s)


# ---------------------------------------------------------------- 7.6 delegate_of 표 여섯 줄

def test_76_dof1_not_absent(db):  # 7.6 delegate_of 1줄: on_date가 든 부재(예정·진행)가 없음 → 부재 아님
    with db() as s:
        assert dof(s) == {"none": True, "why": "부재 아님", "absence_seq": None}
        absence(s, LIM, J15, J19, JO, status="취소")  # 취소·끝남은 효력이 없다
        absence(s, LIM, D(2027, 1, 10), D(2027, 1, 12), JO, status="끝남")
        assert dof(s)["why"] == "부재 아님"
        absence(s, LIM, D(2027, 2, 1), D(2027, 2, 3), JO)
        assert dof(s, on=D(2027, 1, 31))["why"] == "부재 아님" and dof(s, on=D(2027, 2, 4))["why"] == "부재 아님"


def test_76_dof2_no_delegate(db):  # 7.6 delegate_of 2줄: 대결자가 비어 있음(거절·점검) → 대결자 없음
    with db() as s:
        a = absence(s, LIM, J15, J19, None)
        r = dof(s)
        assert (r["none"], r["why"], r["absence_seq"]) == (True, "대결자 없음", a.absence_seq)


def test_76_dof3_delegate_is_drafter(db):  # 7.6 delegate_of 3줄: 대결자가 그 문서의 기안자 → 기안자 본인
    with db() as s:
        absence(s, LIM, J15, J19, JO)
        assert dof(s, drafter=JO)["why"] == "기안자 본인"
        assert dof(s, drafter=HWANG)["none"] is False


def test_76_dof4_delegate_not_eligible(db):  # 7.6 delegate_of 4줄: emp_can_join_line 거짓 → 그 사유(재직 아님·계정 중지·등급 자격 없음)
    with db() as s:
        absence(s, LIM, J15, J19, JO)
        emp = s.scalars(select(OgEmp).where(OgEmp.emp_no == JO)).one()
        emp.work_status = code("2003", "퇴직", session=s)
        assert dof(s)["why"] == "재직 아님"
        emp.work_status = code("2003", "재직", session=s)
        from gw.modules.sy.models import SyUser
        u = s.scalars(select(SyUser).where(SyUser.emp_seq == emp.emp_seq)).one()
        u.user_status = code("1501", "영구중지", session=s)
        assert dof(s)["why"] == "계정 중지"
        u.user_status = code("1501", "영구사용", session=s)
        assert dof(s, grade="통제기술")["why"] == "등급 자격 없음"  # 원 결재자에게 자격이 있어도 대결자에게 없으면 대결하지 않는다
        assert dof(s, grade="사내")["none"] is False


def test_76_dof5_delegate_also_absent_no_chain(db):  # 7.6 delegate_of 5줄: 대결자도 그날 부재 → 대결자 부재. 대결자의 대결자를 따르지 않는다
    with db() as s:
        absence(s, LIM, J15, J19, JO)
        absence(s, JO, D(2027, 1, 18), D(2027, 1, 22), HWANG)  # 조현우의 대결자는 황지민
        assert dof(s, on=D(2027, 1, 17))["delegate_emp_no"] == JO
        r = dof(s, on=D(2027, 1, 18))
        assert (r["none"], r["why"]) == (True, "대결자 부재")  # 황지민에게 넘기지 않는다
        assert r["absence_seq"] is not None


def test_76_dof6_delegate_found(db):  # 7.6 delegate_of 6줄(그 밖): 대결자. 7.13 문서 C의 값
    with db() as s:
        a = absence(s, LIM, J15, J19, JO, status="예정")  # 예정이라도 기간에 들면 대결자(날짜로만 판정)
        r = dof(s, grade="사내", drafter=HWANG)
        assert r == {"none": False, "delegate_emp_no": JO, "label": "조현우 과장(파트장)", "absence_seq": a.absence_seq,
                     "from_date": J15, "to_date": J19, "reason_cd": code("2509", "휴가", session=s)}
        assert dof(s, on=J19)["delegate_emp_no"] == JO and dof(s, on=J20)["why"] == "부재 아님"  # 두 날 모두 포함
        assert dof(s, on=D(2027, 1, 14))["why"] == "부재 아님"


def test_76_dof_order_first_matching_line_wins(db):  # 표는 위에서부터 처음 맞는 줄: 대결자 없음이 기안자 본인보다 앞
    with db() as s:
        absence(s, LIM, J15, J19, None)
        assert dof(s, drafter=JO)["why"] == "대결자 없음"


def test_76_delegators_of(db):  # 7.6 delegators_of: 그날 그 사람을 대결자로 둔 원 결재자들(예정·진행)
    with db() as s:
        a1 = absence(s, LIM, J15, J19, JO)
        a2 = absence(s, JUNG, D(2027, 1, 18), D(2027, 1, 25), JO, status="예정")
        absence(s, NOH, J15, J19, JO, status="취소")
        absence(s, KIM, J15, J19, HWANG)
        assert delegators_of(JO, D(2027, 1, 14), session=s) == []
        assert delegators_of(JO, J15, session=s) == [{"emp_no": LIM, "absence_seq": a1.absence_seq}]
        assert delegators_of(JO, D(2027, 1, 18), session=s) == [{"emp_no": LIM, "absence_seq": a1.absence_seq},
                                                                  {"emp_no": JUNG, "absence_seq": a2.absence_seq}]
        assert delegators_of(JO, J20, session=s) == [{"emp_no": JUNG, "absence_seq": a2.absence_seq}]


def test_76_absence_of(db):  # 9.2 absence_of: 그날의 부재 또는 None (01 머리 띠 배지·03 카드)
    with db() as s:
        assert absence_of(LIM, J15, session=s) is None
        a = absence(s, LIM, J15, J19, JO)
        assert absence_of(LIM, J15, session=s) == {"absence_seq": a.absence_seq, "from_date": J15, "to_date": J19,
                                                    "reason_cd": code("2509", "휴가", session=s), "delegate_emp_no": JO}
        assert absence_of(LIM, J20, session=s) is None


def test_76_delegate_problem(db, notices):  # 7.6 delegate_problem: 원 결재자·결재관리자에게 AL-DELEGATE-INVALID, 같은 부재·같은 why는 하루 한 번(dedup)
    with db() as s:
        a = absence(s, JUNG, J15, J19, KIM)
        with clock.freeze(datetime(2027, 1, 15, 10, 0)):
            delegate_problem(a.absence_seq, "DOC-9", "기안자 본인", session=s)
            delegate_problem(a.absence_seq, "DOC-10", "기안자 본인", session=s)
            delegate_problem(a.absence_seq, "DOC-9", "부재 아님", session=s)  # 문제가 아니다
        got = [n for n in notices if n["rule_cd"] == "AL-DELEGATE-INVALID"]
        assert len(got) == 2 and got[0]["dedup_key"] == got[1]["dedup_key"] == f"delegate-invalid:{a.absence_seq}:기안자 본인:2027-01-15"
        roles = dict(got[0]["recipients"])
        assert roles[uid(s, JUNG)] == "원결재자" and roles[uid(s, LIM)] == "결재관리자"
        assert got[0]["params"]["why"] == "기안자 본인" and got[0]["params"]["emp_no"] == JUNG
        assert s.scalars(select(AlCheckItem)).first() is None  # 문서마다 다른 사유는 점검 항목이 아니다
        with clock.freeze(datetime(2027, 1, 16, 10, 0)):
            delegate_problem(a.absence_seq, "DOC-9", "기안자 본인", session=s)
        assert notices[-1]["dedup_key"].endswith(":2027-01-16")  # 날이 바뀌면 키가 다르다
        delegate_problem(a.absence_seq, "DOC-9", "재직 아님", session=s)  # 퇴직·휴직은 점검 항목이 생긴다
        assert s.scalars(select(AlCheckItem)).one().ref_key == str(a.absence_seq)


# ---------------------------------------------------------------- 7.6 대결자의 조건 표 여섯 줄 (본인 설정 / 결재관리자 설정)

def codes_of(r, key):
    return [x["code"] for x in r[key]]


def test_76_cond1_delegate_is_self(db):  # 7.6 대결자의 조건 1줄: 대결자가 원 결재자 본인 → 막음(둘 다)
    with db() as s:
        for admin in (False, True):
            r = absence_check(LIM, LIM, J15, J19, by_admin=admin, session=s)
            assert "대결자 본인" in codes_of(r, "blocks")


def test_76_cond2_delegate_cannot_join_line(db, make_user):  # 7.6 대결자의 조건 2줄: emp_can_join_line(대결자, 시작일) 거짓 → 막음(둘 다)
    make_user("T7001", dept="D120", duty="파트장", work_status="퇴직", emp_no="T7001")
    with db() as s:
        for admin in (False, True):
            r = absence_check(LIM, "T7001", J15, J19, by_admin=admin, session=s)
            assert "자격" in codes_of(r, "blocks") and "재직 아님" in r["blocks"][0]["message"]


def test_76_cond3_delegate_has_overlapping_absence(db):  # 7.6 대결자의 조건 3줄: 대결자에게 같은 기간에 겹치는 예정·진행 부재 → 막음(둘 다)
    with db() as s:
        absence(s, JO, D(2027, 1, 19), D(2027, 1, 22), HWANG)
        for admin in (False, True):
            assert "겹침" in codes_of(absence_check(LIM, JO, J15, J19, by_admin=admin, session=s), "blocks")
        assert "겹침" not in codes_of(absence_check(LIM, JO, J15, D(2027, 1, 18), session=s), "blocks")  # 하루 앞에서 끝나면 겹치지 않는다
        absence(s, KIM, J15, J19, NOH, status="취소")
        assert "겹침" not in codes_of(absence_check(LIM, KIM, J15, J19, session=s), "blocks")


def test_76_cond4_delegate_duty_not_in_rank_table(db, make_user):  # 7.6 대결자의 조건 4줄: 대결자의 직책이 지금 판의 서열 표에 없음 → 막음(둘 다)
    make_user("T7002", dept="D120", duty=None, emp_no="T7002")
    with db() as s:
        for admin in (False, True):
            r = absence_check(LIM, "T7002", J15, J19, by_admin=admin, session=s)
            assert "직책 서열" in codes_of(r, "blocks")


def test_76_cond5_delegate_dept_not_in_chain(db):  # 7.6 대결자의 조건 5줄: 부서가 원 결재자의 부서도 위 부서 사슬도 아님 → 본인 막음 / 결재관리자 경고
    with db() as s:
        r = absence_check(LIM, NOH, J15, J19, by_admin=False, session=s)  # 노은정: 구매팀 팀장(서열 30)
        assert codes_of(r, "blocks") == ["부서"] and r["warnings"] == []
        r = absence_check(LIM, NOH, J15, J19, by_admin=True, session=s)
        assert r["blocks"] == [] and codes_of(r, "warnings") == ["부서"]
        # 위 부서 사슬의 부서는 된다: 정민아(D310)의 위 부서 D300의 배성훈
        assert absence_check(JUNG, BAE, J15, J19, session=s) == {"blocks": [], "warnings": []}


def test_76_cond6_delegate_below_min_duty(db):  # 7.6 대결자의 조건 6줄: 서열 < al.delegate_min_duty(파트장) → 본인 막음 / 결재관리자 경고
    with db() as s:
        r = absence_check(LIM, HWANG, J15, J19, by_admin=False, session=s)  # 황지민: 같은 부서의 팀원(10 < 20)
        assert codes_of(r, "blocks") == ["최소 직책"]
        r = absence_check(LIM, HWANG, J15, J19, by_admin=True, session=s)
        assert r["blocks"] == [] and codes_of(r, "warnings") == ["최소 직책"]
        assert absence_check(LIM, JO, J15, J19, session=s) == {"blocks": [], "warnings": []}  # 서열 20 ≥ 20: 7.13 견본
    # 최소 직책 설정을 바꾸면 따라간다
    with db() as s:
        from gw.modules.sy.services import env_set
        env_set("al.delegate_min_duty", code("2005", "팀장", session=s), session=s)
        assert codes_of(absence_check(LIM, JO, J15, J19, session=s), "blocks") == ["최소 직책"]


# ---------------------------------------------------------------- 7.6 부재 설정 표 (본인 / 결재관리자)

def save(s, who, **data):
    base = {"from_date": J15, "to_date": J19, "reason": "휴가", "delegate_emp_no": JO}
    base.update(data)
    return absence_save(base, user=uid(s, who), session=s)


def test_76_set_own_only_others_need_admin(db):  # 7.6 설정 표 1줄(누구의 부재): 본인은 자기 것만, 남의 것은 결재관리자(AL.ABSENCE.OTHERS)만
    with clock.freeze(datetime(2027, 1, 8, 10, 12)):
        with db() as s:
            with pytest.raises(Forbidden):
                save(s, JUNG, emp_no=LIM)  # 일반 사용자는 남의 것을 못 만든다
            r = save(s, LIM, emp_no=JUNG, delegate_emp_no=BAE, set_reason="장기 출장", from_date=D(2027, 1, 20), to_date=D(2027, 3, 31))
            assert r["set_kind"] == "결재관리자" and r["status"] == "예정"
            a = s.get(AlAbsence, r["absence_seq"])
            assert a.emp_no == JUNG and a.set_by == uid(s, LIM) and a.set_reason == "장기 출장"


def test_76_set_start_not_in_the_past(db):  # 7.6 설정 표 2줄(시작일): 오늘 이후(지난 날은 누구도 안 됨) — al.absence_backdate 해제 상태와 무관
    with clock.freeze(datetime(2027, 1, 8, 10, 12)):
        with db() as s:
            with pytest.raises(Invalid) as e:
                save(s, LIM, from_date=D(2027, 1, 7), to_date=J19)
            assert "지난 날" in str(e.value)
            with pytest.raises(Invalid):
                save(s, LIM, emp_no=JUNG, from_date=D(2027, 1, 7), to_date=J19, delegate_emp_no=BAE, set_reason="사유")  # 결재관리자도
            assert save(s, LIM, from_date=D(2027, 1, 8), to_date=D(2027, 1, 9))["status"] == "진행"  # 오늘부터는 된다


def test_76_set_max_days_30_for_self_none_for_admin(db):  # 7.6 설정 표 3줄(기간): 본인 30일 이내, 결재관리자 한도 없음(90일 넘으면 경고)
    with clock.freeze(datetime(2027, 1, 8, 10, 12)):
        with db() as s:
            assert save(s, LIM, from_date=J15, to_date=D(2027, 2, 13))["status"] == "예정"  # 30일(15일~다음 달 13일)
            with pytest.raises(Invalid) as e:
                save(s, LIM, from_date=D(2027, 3, 1), to_date=D(2027, 3, 31))  # 31일
            assert "30일" in str(e.value)
            r = save(s, LIM, emp_no=JUNG, delegate_emp_no=BAE, set_reason="휴직 준비", from_date=D(2027, 4, 1), to_date=D(2027, 7, 15))
            assert [w["code"] for w in r["warnings"]] == ["90일 초과"]  # 106일
            r = save(s, LIM, emp_no=KIM, delegate_emp_no=NOH, set_reason="출장", from_date=D(2027, 4, 1), to_date=D(2027, 5, 1))
            assert [w["code"] for w in r["warnings"]] == ["부서"]  # 91일이 아니라 31일: 90일 경고는 없고 부서 경고만(결재관리자 설정)


def test_76_set_admin_own_absence_uses_self_rules(db):  # 5.5 ②: 결재관리자도 자기 부재는 본인 규칙(30일 한도·대결자 조건 막음)
    with clock.freeze(datetime(2027, 1, 8, 10, 12)):
        with db() as s:
            with pytest.raises(Invalid):
                save(s, LIM, from_date=J15, to_date=D(2027, 3, 15))  # 59일
            with pytest.raises(Invalid):
                save(s, LIM, delegate_emp_no=NOH)  # 다른 부서 대결자: 본인 규칙이라 막음
            assert save(s, LIM)["set_kind"] == "본인"


def test_76_set_no_overlap(db):  # 7.6 설정 표 4줄(겹침): 같은 사람의 예정·진행 부재와 겹칠 수 없다(둘 다)
    with clock.freeze(datetime(2027, 1, 8, 10, 12)):
        with db() as s:
            r = save(s, LIM)
            with pytest.raises(Invalid) as e:
                save(s, LIM, from_date=J19, to_date=J20)
            assert "겹칩니다" in str(e.value)
            with pytest.raises(Invalid):
                save(s, LIM, emp_no=LIM, from_date=J19, to_date=J20)
            cancel = absence_cancel(r["absence_seq"], "계획 변경", user=uid(s, LIM), session=s)
            assert cancel["status"] == "취소"
            assert save(s, LIM, from_date=J19, to_date=J20)["status"] == "예정"  # 취소한 부재와는 겹쳐도 된다
            # 같은 부재를 고칠 때는 자기 자신과 겹친 것으로 보지 않는다
            seq = s.scalars(select(AlAbsence.absence_seq).where(AlAbsence.status == code("2510", "예정", session=s))).one()
            assert absence_save({"to_date": D(2027, 1, 21)}, user=uid(s, LIM), absence_seq=seq, session=s)["absence_seq"] == seq


def test_76_set_reason_required_for_others(db):  # 7.6 설정 표 5줄(설정 사유): 본인은 없음, 결재관리자가 남의 것을 설정할 때 필수
    with clock.freeze(datetime(2027, 1, 8, 10, 12)):
        with db() as s:
            with pytest.raises(Invalid) as e:
                save(s, LIM, emp_no=JUNG, delegate_emp_no=BAE)
            assert "설정 사유" in str(e.value)
            save(s, JUNG, delegate_emp_no=BAE)  # 본인은 설정 사유 없이


def test_76_set_notice_recipients(db, notices, ap):  # 7.6 설정 표 6줄(알림): 본인 → 대결자 / 결재관리자 → 원 결재자·대결자에게 AL-DELEGATE-SET
    ap.waiting[LIM] = [{"doc_id": "D1"}, {"doc_id": "D2"}]
    with clock.freeze(datetime(2027, 1, 8, 10, 12)):
        with db() as s:
            save(s, LIM)
            n = [x for x in notices if x["rule_cd"] == "AL-DELEGATE-SET"]
            assert len(n) == 1 and n[0]["recipients"] == [(uid(s, JO), "대결자")]
            p = n[0]["params"]
            assert (p["from_date"], p["to_date"], p["reason"], p["waiting"]) == ("2027-01-15", "2027-01-19", "휴가", 2)
            save(s, LIM, emp_no=JUNG, delegate_emp_no=BAE, set_reason="출장", from_date=D(2027, 2, 1), to_date=D(2027, 2, 5))
            n2 = [x for x in notices if x["rule_cd"] == "AL-DELEGATE-SET"][-1]
            assert dict(n2["recipients"]) == {uid(s, JUNG): "원결재자", uid(s, BAE): "대결자"}


# ---------------------------------------------------------------- 4.3 부재 상태와 03 알림

def test_43_start_today_is_in_progress_and_tells_03(db, ap):  # 4.3: 시작일 = 오늘 → 진행(저장 즉시), 03에 시작
    ap.moved = 3
    with clock.freeze(datetime(2027, 1, 15, 9, 0)):
        with db() as s:
            r = save(s, LIM)
            assert (r["status"], r["moved"]) == ("진행", 3)
            a = s.get(AlAbsence, r["absence_seq"])
            assert a.started_at == datetime(2027, 1, 15, 9, 0)
            assert [(e, k, c["delegate_emp_no"]) for e, k, c in ap.absence_calls] == [(LIM, "시작", JO)]


def test_43_future_start_is_scheduled_no_03_call(db, ap):  # 4.3: 시작일 > 오늘 → 예정, 03에 알리지 않는다
    with clock.freeze(datetime(2027, 1, 8, 9, 0)):
        with db() as s:
            assert save(s, LIM)["status"] == "예정"
            assert ap.absence_calls == []


def test_43_cancel_scheduled(db, ap, notices):  # 4.3: 예정 → 취소: 03에 알림 없음, 대결자에게 AL-DELEGATE-SET(취소 안내)
    with clock.freeze(datetime(2027, 1, 8, 9, 0)):
        with db() as s:
            r = save(s, LIM)
            notices.clear()
            with pytest.raises(Invalid):
                absence_cancel(r["absence_seq"], "", user=uid(s, LIM), session=s)  # 사유 필수
            with pytest.raises(Forbidden):
                absence_cancel(r["absence_seq"], "사유", user=uid(s, JUNG), session=s)
            out = absence_cancel(r["absence_seq"], "일정 변경", user=uid(s, LIM), session=s)
            assert out == {"absence_seq": r["absence_seq"], "status": "취소", "was": "예정"}
            assert ap.absence_calls == []
            a = s.get(AlAbsence, r["absence_seq"])
            assert (a.cancel_reason, a.canceled_by) == ("일정 변경", uid(s, LIM)) and a.canceled_at == datetime(2027, 1, 8, 9, 0)
            assert notices[-1]["rule_cd"] == "AL-DELEGATE-SET" and notices[-1]["params"]["what"] == "취소"
            with pytest.raises(Conflict):
                absence_cancel(r["absence_seq"], "다시", user=uid(s, LIM), session=s)  # 이미 취소


def test_43_cancel_in_progress_tells_03_end(db, ap):  # 4.3: 진행 → 취소: 03에 끝남(문서가 원 결재자에게 돌아간다)
    with clock.freeze(datetime(2027, 1, 15, 9, 0)):
        with db() as s:
            r = save(s, LIM)
            absence_cancel(r["absence_seq"], "복귀", user=uid(s, LIM), session=s)
            assert [k for _, k, _ in ap.absence_calls] == ["시작", "끝남"]


def test_43_change_delegate_in_progress_end_then_start(db, ap, notices):  # 4.3: 진행 중 대결자 바꿈: 끝남(옛 대결자) 뒤 새 대결자로 시작, 새 대결자에게 AL-DELEGATE-SET
    with clock.freeze(datetime(2027, 1, 15, 9, 0)):
        with db() as s:
            r = save(s, LIM)
            ap.absence_calls.clear()
            notices.clear()
            out = absence_save({"delegate_emp_no": KANG}, user=uid(s, LIM), absence_seq=r["absence_seq"], session=s)
            assert out["status"] == "진행"
            assert [(k, c["delegate_emp_no"]) for _, k, c in ap.absence_calls] == [("끝남", JO), ("시작", KANG)]
            n = [x for x in notices if x["rule_cd"] == "AL-DELEGATE-SET"]
            assert n[-1]["recipients"] == [(uid(s, KANG), "대결자")] and n[-1]["params"]["what"] == "바꿈"
            # 대결자를 그대로 두고 종료일만 늘리면 03에 알리지 않는다
            ap.absence_calls.clear()
            absence_save({"to_date": D(2027, 1, 20)}, user=uid(s, LIM), absence_seq=r["absence_seq"], session=s)
            assert ap.absence_calls == []


def test_43_end_today(db, ap):  # 4.3: 진행 → [오늘 끝내기]: 종료일 = 오늘, 다음 날 끝남(그날까지는 진행)
    with clock.freeze(datetime(2027, 1, 16, 9, 0)):
        with db() as s:
            absence_row = absence(s, LIM, J15, J19, JO)
            out = absence_end_today(absence_row.absence_seq, user=uid(s, LIM), session=s)
            assert out["to_date"] == D(2027, 1, 16) and out["status"] == "진행"
            assert delegate_of(LIM, D(2027, 1, 16), session=s)["delegate_emp_no"] == JO  # 오늘은 아직 대결
            assert delegate_of(LIM, D(2027, 1, 17), session=s)["why"] == "부재 아님"
            sched = absence(s, KIM, D(2027, 1, 20), D(2027, 1, 22), NOH, status="예정")
            with pytest.raises(Conflict):
                absence_end_today(sched.absence_seq, user=uid(s, KIM), session=s)  # 진행 중인 부재만


def test_56_decline_by_delegate(db, ap, notices):  # 5.6 ③ [대결 거절]: 대결자를 비우고 점검 필요를 켜고 AL-DELEGATE-INVALID. 진행 중이면 03에 끝남
    with clock.freeze(datetime(2027, 1, 16, 9, 0)):
        with db() as s:
            a = absence(s, LIM, J15, J19, JO)
            with pytest.raises(Forbidden):
                absence_decline(a.absence_seq, "사유", user=uid(s, HWANG), session=s)  # 대결자 본인만
            with pytest.raises(Invalid):
                absence_decline(a.absence_seq, " ", user=uid(s, JO), session=s)
            out = absence_decline(a.absence_seq, "업무 과다", user=uid(s, JO), session=s)
            assert out["status"] == "진행"
            s.refresh(a)
            assert a.delegate_emp_no is None and a.check_yn and a.decline_reason == "업무 과다" and a.declined_at == datetime(2027, 1, 16, 9, 0)
            assert [k for _, k, _ in ap.absence_calls] == ["끝남"]
            n = [x for x in notices if x["rule_cd"] == "AL-DELEGATE-INVALID"]
            assert n and n[-1]["params"]["why"] == "거절" and dict(n[-1]["recipients"])[uid(s, LIM)] == "원결재자"
            assert delegate_of(LIM, D(2027, 1, 17), session=s)["why"] == "대결자 없음"  # 문서는 원 결재자에게 머문다


# ---------------------------------------------------------------- 7.6 대결자 후보 순서, 목록, 미리보기

def test_76_candidates_order(db):  # 7.6 후보의 순서: 같은 부서의 서열 높은 순 → 위 부서 사슬의 부서장 → (결재관리자만) 그 밖
    with db() as s:
        c = absence_candidates(LIM, session=s)
        assert [(x["emp_no"], x["group"]) for x in c] == [(JO, "같은 부서"), (KANG, "위 부서")]  # 황지민(팀원)은 본인 설정이면 빠진다
        assert c[0]["label"] == "조현우 과장(파트장)" and c[0]["rank_no"] == 20
        c = absence_candidates(LIM, for_admin=True, keyword="배성훈", session=s)
        assert [(x["emp_no"], x["group"]) for x in c] == [(JO, "같은 부서"), (HWANG, "같은 부서"), (KANG, "위 부서"), (BAE, "그 밖")]
        assert [x["emp_no"] for x in absence_candidates(JUNG, session=s)] == [BAE]  # 팀장 정민아: 같은 부서엔 파트장 이상이 없다


def test_76_list_hides_reason_text_from_others(db):  # 8.3: 사유 설명은 본인·결재관리자만 보인다
    with db() as s:
        a = absence(s, JUNG, J15, J19, BAE)
        a.reason_text = "가족 사정"
        rows = absence_list(emp_no=JUNG, viewer_emp_no=KIM, session=s)
        assert rows[0]["reason_text"] is None and rows[0]["reason"] == "휴가"
        assert absence_list(emp_no=JUNG, viewer_emp_no=JUNG, session=s)[0]["reason_text"] == "가족 사정"
        assert absence_list(emp_no=JUNG, viewer_emp_no=KIM, viewer_is_admin=True, session=s)[0]["reason_text"] == "가족 사정"
        assert absence_list(delegate_emp_no=BAE, status="진행", session=s)[0]["emp_no"] == JUNG
        assert absence_list(dept_cd="D120", session=s) == [] and len(absence_list(dept_cd="D300", session=s)) == 1


def test_76_list_counts_from_03(db, ap):  # 5.5 시트: 대결 대기·대결 처리는 03 처리에서(등록 없으면 0)
    with db() as s:
        a = absence(s, LIM, J15, J19, JO)
        assert (absence_list(with_counts=True, session=s)[0]["waiting"], absence_list(with_counts=True, session=s)[0]["delegated"]) == (0, 0)
        ap.waiting[LIM] = [{"doc_id": "C"}]
        ap.actions[a.absence_seq] = [{"doc_id": "C"}, {"doc_id": "E"}]
        row = absence_list(with_counts=True, session=s)[0]
        assert (row["waiting"], row["delegated"]) == (1, 2)


def test_713_lim_absence(db, ap, notices):  # 7.13 임수빈의 부재 (02-06, 2027-01-08 10:12 저장): 예정, 조현우에게 AL-DELEGATE-SET, 안내문
    with clock.freeze(datetime(2027, 1, 8, 10, 12)):
        with db() as s:
            pre = absence_preview(LIM, J15, J19, JO, user=uid(s, LIM), session=s)
            assert pre["blocks"] == [] and pre["warnings"] == [] and pre["waiting_count"] == 0
            assert pre["message"] == "지금 내 차례인 진행 문서 0건은 2027-01-15부터 조현우 과장에게 갑니다."
            r = save(s, LIM)
            a = s.get(AlAbsence, r["absence_seq"])
            assert (a.status, a.set_kind, a.reason_cd) == (code("2510", "예정", session=s), code("2511", "본인", session=s),
                                                          code("2509", "휴가", session=s))
            assert notices[-1]["rule_cd"] == "AL-DELEGATE-SET" and notices[-1]["recipients"] == [(uid(s, JO), "대결자")]
            assert notices[-1]["params"]["waiting"] == 0
            assert delegate_of(LIM, J15, "사내", HWANG, session=s)["delegate_emp_no"] == JO
            assert ap.absence_calls == []  # 예정이라 03에는 아직 알리지 않는다


def test_76_edit_rules(db):  # 진행 중인 부재: 시작일은 못 바꾸고 종료일은 오늘 이후. 끝난 부재는 못 고친다
    with clock.freeze(datetime(2027, 1, 16, 9, 0)):
        with db() as s:
            a = absence(s, LIM, J15, J19, JO)
            with pytest.raises(Invalid):
                absence_save({"from_date": D(2027, 1, 17)}, user=uid(s, LIM), absence_seq=a.absence_seq, session=s)
            with pytest.raises(Invalid):
                absence_save({"to_date": D(2027, 1, 14)}, user=uid(s, LIM), absence_seq=a.absence_seq, session=s)
            assert absence_save({"to_date": D(2027, 1, 20)}, user=uid(s, LIM), absence_seq=a.absence_seq, session=s)["status"] == "진행"
            done = absence(s, KIM, D(2027, 1, 1), D(2027, 1, 3), NOH, status="끝남")
            with pytest.raises(Conflict):
                absence_save({"to_date": D(2027, 1, 20)}, user=uid(s, KIM), absence_seq=done.absence_seq, session=s)
            with pytest.raises(NotFound):
                absence_save({}, user=uid(s, LIM), absence_seq=999, session=s)


def test_76_bad_date_strings_are_422_with_field(db):  # 7.6 부재 저장: `YYYY-MM-DD`가 아닌 날짜 문자열은 500이 아니라 칸 이름이 든 422
    with db() as s:
        for field, bad in (("from_date", "2027/01/15"), ("from_date", "내일"), ("from_date", "2027-13-40"), ("to_date", "20270119"),
                           ("to_date", "2027-W03-1"), ("to_date", 20270119)):
            with pytest.raises(Invalid) as e:
                save(s, LIM, **{"from_date": "2027-02-01", "to_date": "2027-02-03", field: bad})
            assert [x.field for x in e.value.errors] == [field], (field, bad)
        assert save(s, LIM, from_date="2027-02-01", to_date="2027-02-03")["absence_seq"]  # 올바른 꼴은 그대로 받는다
