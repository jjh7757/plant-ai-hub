"""02 7.9 조직 변동 대응 `al_on_org_change`(표 아홉 줄)와 멱등(같은 사건을 두 번 받아도 같은 결과)."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from gw.modules.al.models import AlAbsence, AlCheckItem, AlFavLine, AlLineRule
from gw.modules.al.services import al_on_org_change, delegate_of, fav_save
from gw.modules.fm.models import FmSeal, FmSealGrant
from gw.modules.og import services as og
from gw.modules.og.models import OgEmp
from gw.modules.sy.models import SyUser

from tests.al.helpers import BAE, HWANG, JO, JUNG, KANG, KIM, LEE, LIM, NOH, absence, mk_form, mk_rule, reg_row, set_duty, step, uid

D = date
NOW = datetime(2027, 1, 14, 9, 0)


def ev(s, kind, emp_no, **after):
    """한 사건을 처리하고 결과를 돌려준다. 사건의 `after`에는 kind가 들어 있다(01 `@og_listener` 규약)."""
    return al_on_org_change(emp_no, {"emp_no": emp_no}, {"emp_no": emp_no, "kind": kind, **after}, session=s)


def work(s, emp_no, status):
    s.scalars(select(OgEmp).where(OgEmp.emp_no == emp_no)).one().work_status = code("2003", status, session=s)
    s.flush()


def checks(s, kind=None):
    rows = list(s.scalars(select(AlCheckItem)))
    return [r for r in rows if kind is None or r.check_kind == code("2513", kind, session=s)]


def n_of(notices, rule_cd):
    return [x for x in notices if x["rule_cd"] == rule_cd]


def mk_seal(s, custodian=LIM, cd="TSEAL1"):
    seal = FmSeal(seal_cd=cd, seal_name="시험 직인", attach_group_seq=1, image_serl=1, image_hash="a" * 64, width_mm=24, height_mm=24,
                  position="문서끝", custodian_emp_no=custodian, valid_from=D(2026, 3, 2), use_yn=True)
    s.add(seal)
    s.flush()
    return seal


def test_79_registered_as_og_listener_for_four_kinds(db):  # 7.9: @og_listener(['퇴직','휴직','부서이동','직책변경'])로 등록, 01이 커밋 뒤 부른다
    kinds = {k for ks, fn in og._LISTENERS if fn is al_on_org_change for k in ks}
    assert kinds == {"퇴직", "휴직", "부서이동", "직책변경"}
    with db() as s:
        absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), JO, status="예정")
        work(s, JO, "퇴직")
        out = og.fire_og_events([{"kind": "퇴직", "emp_no": JO, "before": {"emp_no": JO}, "after": {"emp_no": JO, "kind": "퇴직"}}], session=s)
        assert out["errors"] == [] and out["listeners"] >= 1
        assert len(checks(s, "대결자 퇴직·휴직")) == 1


def test_79_retire_cancels_absences_of_that_person(db, ap):  # 7.9 퇴직 1줄: 원 결재자인 예정·진행 부재 → 취소(사유 "퇴직(IF-GW-01)"). 알림 없음
    with clock.freeze(NOW):
        with db() as s:
            a1 = absence(s, LIM, D(2027, 1, 10), D(2027, 1, 19), JO, status="진행")
            a2 = absence(s, LIM, D(2027, 2, 1), D(2027, 2, 5), JO, status="예정")
            a3 = absence(s, LIM, D(2026, 12, 1), D(2026, 12, 5), JO, status="끝남")
            other = absence(s, JUNG, D(2027, 1, 10), D(2027, 1, 19), BAE, status="진행")
            work(s, LIM, "퇴직")
            r = ev(s, "퇴직", LIM)
            assert r["canceled"] == 2
            for a in (a1, a2):
                s.refresh(a)
                assert (a.status, a.cancel_reason, a.canceled_at) == (code("2510", "취소", session=s), "퇴직(IF-GW-01)", NOW)
                assert a.canceled_by == s.scalar(select(SyUser.user_seq).where(SyUser.user_id == "SYSTEM-ERP"))  # 작업자는 SYSTEM-ERP
            for a in (a3, other):
                s.refresh(a)
            assert a3.status == code("2510", "끝남", session=s) and other.status == code("2510", "진행", session=s)
            assert [(e, k) for e, k, _ in ap.absence_calls] == [(LIM, "끝남")]  # 진행 중이던 것만 03에 끝남
            assert delegate_of(LIM, D(2027, 1, 15), session=s)["why"] == "부재 아님"
            assert ev(s, "퇴직", LIM)["canceled"] == 0  # 두 번째는 할 일이 없다


def test_79_delegate_retire_or_leave_flags_absence(db, notices, ap):  # 7.9 퇴직·휴직 2줄: 대결자인 예정·진행 부재 → 점검 필요. 대결자는 지우지 않는다. 항목 `대결자 퇴직·휴직`, AL-DELEGATE-INVALID → 원 결재자·결재관리자
    ap.waiting[LIM] = [{"doc_id": "C"}]
    with clock.freeze(NOW):
        with db() as s:
            a = absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), JO, status="예정")
            work(s, JO, "휴직")
            ev(s, "휴직", JO)
            s.refresh(a)
            assert a.check_yn is True and a.delegate_emp_no == JO and a.check_reason == "대결자 휴직"
            [it] = checks(s)
            assert (it.check_kind, it.ref_table, it.ref_key, it.emp_no, it.source, it.status) == (
                code("2513", "대결자 퇴직·휴직", session=s), "al_absence", str(a.absence_seq), JO, "조직변동", code("2514", "열림", session=s))
            assert it.change_text == "휴직 2027-01-14" and "조현우" in it.summary
            [n] = n_of(notices, "AL-DELEGATE-INVALID")
            assert dict(n["recipients"]) == {uid(s, LIM): "원결재자"} | {u: "결재관리자" for u in dict(n["recipients"]) if u != uid(s, LIM)}
            assert n["params"]["why"] == "휴직" and n["params"]["waiting"] == 1 and n["target"] == {"ref_table": "al_absence", "ref_key": str(a.absence_seq)}
            assert delegate_of(LIM, D(2027, 1, 15), session=s)["why"] == "재직 아님"  # 문서는 원 결재자에게 머문다


def test_79_idempotent_same_event_twice(db, notices):  # 7.9: 같은 사건을 두 번 받아도 결과가 같다(열린 점검 항목은 하나, 알림도 한 번)
    with clock.freeze(NOW):
        with db() as s:
            absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), JO, status="예정")
            work(s, JO, "퇴직")
            ev(s, "퇴직", JO)
            ev(s, "퇴직", JO)
            assert len(checks(s)) == 1 and len(n_of(notices, "AL-DELEGATE-INVALID")) == 1


def _rule_with_employee(s, emp):
    fs = mk_form(s)
    reg_row(s, fs, min_duty="팀원")
    return mk_rule(s, fs, [step("결재", "지정사원", "지정", emp=emp)])


def test_79_rule_designated_employee(db, notices):  # 7.9 퇴직·휴직 3줄: 규칙 단계의 지정사원 → 규칙 점검 필요. 항목 `규칙 사원 퇴직·휴직`, AL-RULE-CHECK → 결재관리자
    with clock.freeze(NOW):
        with db() as s:
            rs = _rule_with_employee(s, NOH)
            work(s, NOH, "퇴직")
            ev(s, "퇴직", NOH)
            ev(s, "퇴직", NOH)
            rule = s.get(AlLineRule, rs)
            assert rule.check_yn is True and "지정 사원 노은정" in rule.check_reason
            [it] = checks(s, "규칙 사원 퇴직·휴직")
            assert (it.ref_table, it.ref_key, it.emp_no) == ("al_line_rule_step", f"{rs}:1", NOH)
            [n] = n_of(notices, "AL-RULE-CHECK")
            assert all(r == "결재관리자" for _, r in n["recipients"]) and n["params"]["step_no"] == 1


def test_79_favorites_flagged_owner_notified(db, notices):  # 7.9 퇴직·휴직 4줄: 즐겨찾는 결재선의 칸 → 점검 표시(stale_yn). 항목 `즐겨찾기 사람 빠짐`(건수만), AL-FAV-STALE → 주인
    with clock.freeze(NOW):
        with db() as s:
            f1 = fav_save(KIM, "내 결재선", [{"line_kind": "결재", "emp_no": NOH}], session=s)["fav_seq"]
            f2 = fav_save(JUNG, "팀 결재선", [{"line_kind": "결재", "emp_no": NOH}, {"line_kind": "결재", "emp_no": BAE}], session=s)["fav_seq"]
            f3 = fav_save(JUNG, "다른 사람", [{"line_kind": "결재", "emp_no": BAE}], session=s)["fav_seq"]
            f4 = fav_save(NOH, "본인 것", [{"line_kind": "결재", "emp_no": NOH}], session=s)["fav_seq"]
            work(s, NOH, "퇴직")
            ev(s, "퇴직", NOH)
            ev(s, "퇴직", NOH)
            assert [(s.get(AlFavLine, f).stale_yn, s.get(AlFavLine, f).stale_note) for f in (f1, f2, f3, f4)] == [
                (True, "노은정 차장 퇴직"), (True, "노은정 차장 퇴직"), (False, None), (False, None)]
            [it] = checks(s, "즐겨찾기 사람 빠짐")
            assert it.summary.startswith("개인 결재선 2개(주인 2명)") and (it.ref_table, it.ref_key) == ("al_fav_line", NOH)
            assert "내 결재선" not in it.summary and "팀 결재선" not in it.summary  # 주인·이름을 보이지 않고 건수만
            n = n_of(notices, "AL-FAV-STALE")
            assert sorted(x["recipients"][0] for x in n) == sorted([(uid(s, KIM), "본인"), (uid(s, JUNG), "본인")]) and len(n) == 2
            assert {x["params"]["fav_name"] for x in n} == {"내 결재선", "팀 결재선"}


def test_79_retire_revokes_seal_grant_and_flags_custodian(db, notices):  # 7.9 퇴직 5줄: 직인 사용 허용(사원) 회수(사유 "퇴직(IF-GW-01)"), FM-SEAL-CHANGE → 결재관리자·보안감사 / 6줄: 직인 관리 담당 → 점검 + AL-RULE-CHECK
    with clock.freeze(NOW):
        with db() as s:
            seal = mk_seal(s, custodian=NOH)
            g = FmSealGrant(seal_seq=seal.seal_seq, grant_kind=code("2517", "사원", session=s), emp_no=NOH, reason="출력", granted_by=uid(s, LIM),
                            granted_at=D(2026, 3, 2))
            keep = FmSealGrant(seal_seq=seal.seal_seq, grant_kind=code("2517", "사원", session=s), emp_no=JUNG, reason="출력", granted_by=uid(s, LIM),
                               granted_at=D(2026, 3, 2))
            s.add_all([g, keep])
            s.flush()
            work(s, NOH, "퇴직")
            r = ev(s, "퇴직", NOH)
            s.refresh(g)
            s.refresh(keep)
            assert r["revoked"] == 1 and g.revoked_at == NOW and g.revoke_reason == "퇴직(IF-GW-01)" and keep.revoked_at is None
            [n] = n_of(notices, "FM-SEAL-CHANGE")
            assert {r for _, r in n["recipients"]} == {"결재관리자", "보안감사"}
            [it] = checks(s, "규칙 부서장 없음")
            assert (it.ref_table, it.ref_key, it.emp_no) == ("fm_seal_grant", f"seal:{seal.seal_seq}", NOH) and "직인 관리 담당" in it.summary
            assert len(n_of(notices, "AL-RULE-CHECK")) == 1
            ev(s, "퇴직", NOH)
            assert len(checks(s)) == 1 and len(n_of(notices, "FM-SEAL-CHANGE")) == 1


def test_79_leave_does_not_revoke_grant_but_flags_custodian(db, notices):  # 7.9 휴직: 직인 허용 회수는 퇴직만. 관리 담당 점검은 퇴직·휴직
    with clock.freeze(NOW):
        with db() as s:
            seal = mk_seal(s, custodian=NOH)
            g = FmSealGrant(seal_seq=seal.seal_seq, grant_kind=code("2517", "사원", session=s), emp_no=NOH, reason="출력", granted_by=uid(s, LIM),
                            granted_at=D(2026, 3, 2))
            s.add(g)
            s.flush()
            work(s, NOH, "휴직")
            assert ev(s, "휴직", NOH)["revoked"] == 0
            s.refresh(g)
            assert g.revoked_at is None and len(checks(s)) == 1 and n_of(notices, "FM-SEAL-CHANGE") == []


def test_79_dept_move_of_delegate(db, notices):  # 7.9 부서이동 7줄: 대결자인 예정·진행 부재의 대결자 조건(같은 부서·위 부서)을 다시 본다. 어긋나면 점검 필요 `대결자 부서이동`, AL-DELEGATE-INVALID
    with clock.freeze(NOW):
        with db() as s:
            a = absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), JO, status="예정")
            ev(s, "부서이동", JO, dept_cd="D120")  # 같은 부서 안의 변동: 어긋나지 않는다
            assert checks(s) == [] and a.check_yn is False
            s.scalars(select(OgEmp).where(OgEmp.emp_no == JO)).one().dept_cd = "D500"  # 구매팀으로 이동
            before = {"emp_no": JO, "dept_cd": "D120"}
            al_on_org_change(JO, before, {"emp_no": JO, "kind": "부서이동", "dept_cd": "D500"}, session=s)
            [it] = checks(s)
            assert it.check_kind == code("2513", "대결자 부서이동", session=s) and it.change_text == "재무팀 → 구매팀"
            s.refresh(a)
            assert a.check_yn is True and a.check_reason == "대결자 부서이동"
            [n] = n_of(notices, "AL-DELEGATE-INVALID")
            assert n["params"]["why"] == "부서이동"


def test_79_dept_move_of_designated_employee(db, notices):  # 7.9 부서이동 8줄: 규칙의 지정사원 → 점검 필요 `규칙 사원 부서이동`, AL-RULE-CHECK
    with clock.freeze(NOW):
        with db() as s:
            rs = _rule_with_employee(s, NOH)
            al_on_org_change(NOH, {"emp_no": NOH, "dept_cd": "D500"}, {"emp_no": NOH, "kind": "부서이동", "dept_cd": "D310"}, session=s)
            [it] = checks(s, "규칙 사원 부서이동")
            assert it.ref_key == f"{rs}:1" and it.change_text == "구매팀 → PM팀"
            assert len(n_of(notices, "AL-RULE-CHECK")) == 1


def test_79_duty_change_of_delegate(db, notices):  # 7.9 직책변경 9줄: 대결자인 부재 → 직책 서열 < al.delegate_min_duty이면 점검 필요 `대결자 직책변경`, AL-DELEGATE-INVALID(경고)
    with clock.freeze(NOW):
        with db() as s:
            a = absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), JO, status="예정")
            ev(s, "직책변경", JO)  # 파트장 그대로: 어긋나지 않는다
            assert checks(s) == []
            set_duty(s, JO, "팀원")  # 파트장 → 팀원
            ev(s, "직책변경", JO)
            [it] = checks(s)
            assert it.check_kind == code("2513", "대결자 직책변경", session=s)
            assert n_of(notices, "AL-DELEGATE-INVALID")[0]["params"]["why"] == "직책변경"
            s.refresh(a)
            assert a.check_yn is True


def test_79_unrelated_person_changes_nothing(db, notices):  # 7.13 D 02:00: 대결자·규칙 지정사원·즐겨찾는 결재선에 걸린 사람이 아니면 아무것도 남기지 않는다
    with clock.freeze(NOW):
        with db() as s:
            absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), JO, status="예정")
            for kind, who in (("퇴직", LEE), ("휴직", HWANG), ("부서이동", KIM), ("직책변경", NOH)):
                assert ev(s, kind, who) == {"checks": 0, "canceled": 0, "revoked": 0}
            assert checks(s) == [] and notices == []
            assert ev(s, "복직", LEE) == {"checks": 0, "canceled": 0, "revoked": 0}  # 복직은 이 모듈의 사건이 아니다
