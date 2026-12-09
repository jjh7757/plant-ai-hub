"""02 5.8 02-08 결재선점검현황(조회·[처리됨]·[무시])과 03 등록 자리의 기본 동작(등록이 없을 때)."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from gw.modules.al import hooks
from gw.modules.al.daily import run_daily
from gw.modules.al.models import AlAbsence, AlCheckItem, AlLineRule
from gw.modules.al.services import (
    absence_list, absence_save, check_close, check_list, fav_save, register_ap_hook,
)
from gw.modules.og.models import OgEmp

from tests.al.helpers import BAE, JO, JUNG, KIM, LIM, NOH, absence, set_dept, uid

D = date
NOW = datetime(2027, 1, 14, 9, 0)


def work(s, emp_no, status):
    s.scalars(select(OgEmp).where(OgEmp.emp_no == emp_no)).one().work_status = code("2003", status, session=s)
    s.flush()


def open_item(s):
    """대결자 퇴직으로 열린 점검 항목 하나."""
    a = absence(s, LIM, D(2027, 1, 15), D(2027, 1, 19), JO, status="예정")
    work(s, JO, "퇴직")
    with clock.freeze(NOW):
        run_daily(s, since=NOW, today=D(2027, 1, 14))
    return a, s.scalars(select(AlCheckItem)).one()


def test_58_list_filters_and_display(db):  # 5.8 시트·조회조건: 발견일·점검종류·상태·원인 사원, 원인 사람 표시, 대상 문구
    with db() as s:
        a, it = open_item(s)
        rows = check_list(session=s)
        assert len(rows) == 1 and rows[0]["kind"] == "대결자 퇴직·휴직" and rows[0]["status"] == "열림" and rows[0]["emp_label"] == "조현우 과장"
        assert rows[0]["target_text"] == "부재 설정: 임수빈 부장 2027-01-15 ~ 2027-01-19" and rows[0]["source"] == "매일점검"
        assert check_list(kind="규칙 부서 종료", session=s) == [] and check_list(status="처리됨", session=s) == []
        assert len(check_list(emp_no=JO, session=s)) == 1 and check_list(emp_no=KIM, session=s) == []
        assert len(check_list(date_from=D(2027, 1, 14), date_to=D(2027, 1, 14), session=s)) == 1
        assert check_list(date_from=D(2027, 1, 15), session=s) == []


def test_58_list_target_text_for_rule_and_favorites(db):  # 5.8 대상: 규칙 `R1 ③ 사업관리본부장`, 즐겨찾기는 "개인 결재선 3개(주인 2명)"처럼 건수만
    with db() as s:
        set_dept(s, "D300", up=None, head=None)
        with clock.freeze(NOW):
            run_daily(s, since=NOW, today=D(2027, 1, 14))
        texts = {r["target_text"] for r in check_list(session=s)}
        assert {"규칙: R1 ③ 사업관리본부장", "규칙: R7 ③ 사업관리본부장"} <= texts  # R2 ③은 상위부서장(1)이라 점검 대상이 아니다
        assert "규칙: R2 ③ 사업관리본부장" not in texts


def test_58_close_needs_function(db):  # 8.2 AL.CHECK.CLOSE: 처리됨·무시는 기능 권한이 있어야
    with db() as s:
        _, it = open_item(s)
        with pytest.raises(Forbidden):
            check_close(it.check_seq, "무시", "사유", user=uid(s, JUNG), session=s)


def test_58_ignore_needs_note(db):  # 5.8 ③: [무시]는 메모 필수
    with db() as s:
        _, it = open_item(s)
        with pytest.raises(Invalid):
            check_close(it.check_seq, "무시", " ", user=uid(s, LIM), session=s)
        with clock.freeze(datetime(2027, 1, 14, 11, 0)):
            r = check_close(it.check_seq, "무시", "휴직 중이라 문제없음", user=uid(s, LIM), session=s)
        s.refresh(it)
        assert r["status"] == "무시" and (it.handled_by, it.handled_at, it.handle_note) == (uid(s, LIM), datetime(2027, 1, 14, 11, 0), "휴직 중이라 문제없음")
        with pytest.raises(Conflict):
            check_close(it.check_seq, "무시", "또", user=uid(s, LIM), session=s)  # 이미 닫힘
        with pytest.raises(NotFound):
            check_close(9999, "무시", "x", user=uid(s, LIM), session=s)
        assert [r["status"] for r in check_list(session=s)] == ["무시"]


def test_58_done_rechecks_target_and_needs_note_if_problem_remains(db):  # 5.8 ②: [처리됨]은 대상을 다시 검사해 문제가 남아 있으면 경고하고 메모를 받은 뒤에만 닫는다
    with db() as s:
        a, it = open_item(s)
        with pytest.raises(Invalid) as e:
            check_close(it.check_seq, "처리됨", None, user=uid(s, LIM), session=s)
        assert "아직 문제가 남아 있습니다" in str(e.value)
        s.refresh(it)
        assert s.scalars(select(AlCheckItem)).one().status == code("2514", "열림", session=s)  # 닫히지 않았다
        r = check_close(it.check_seq, "처리됨", "대결자를 바꾸는 중", user=uid(s, LIM), session=s)  # 메모를 남기면 닫힌다
        assert r["status"] == "처리됨" and "재직 아님" in r["remaining_problem"]
    with db() as s:
        a2 = absence(s, JUNG, D(2027, 1, 15), D(2027, 1, 19), BAE, status="예정")
        a2.check_yn = True
        it2 = AlCheckItem(found_at=NOW, first_found_at=NOW, check_kind=code("2513", "대결자 부서이동", session=s), emp_no=BAE, ref_table="al_absence",
                          ref_key=str(a2.absence_seq), summary="시험", status=code("2514", "열림", session=s), source="매일점검")
        s.add(it2)
        s.flush()
        r = check_close(it2.check_seq, "처리됨", None, user=uid(s, LIM), session=s)  # 문제가 없으면 메모 없이 닫힌다
        assert r["remaining_problem"] is None
        s.refresh(a2)
        assert a2.check_yn is False  # 열린 항목이 없으면 부재의 점검 표시도 끈다


def test_58_close_rule_item_clears_rule_flag(db):  # 규칙 점검 항목을 고쳐서 처리하면 규칙의 점검 필요가 꺼진다
    with db() as s:
        set_dept(s, "D300", up=None, head=None)
        with clock.freeze(NOW):
            run_daily(s, since=NOW, today=D(2027, 1, 14))
        item = s.scalars(select(AlCheckItem).where(AlCheckItem.ref_table == "al_line_rule_step")).first()
        rule = s.get(AlLineRule, int(item.ref_key.split(":")[0]))
        assert rule.check_yn is True
        with pytest.raises(Invalid):
            check_close(item.check_seq, "처리됨", None, user=uid(s, LIM), session=s)  # 아직 부서장이 없다
        set_dept(s, "D300", up=None, head="070002")
        for i in s.scalars(select(AlCheckItem).where(AlCheckItem.status == code("2514", "열림", session=s))):
            assert check_close(i.check_seq, "처리됨", None, user=uid(s, LIM), session=s)["remaining_problem"] is None
        s.refresh(rule)
        assert rule.check_yn is False


# ---------------------------------------------------------------- 03 등록 자리의 기본 동작 (hooks.py)

def test_hooks_defaults_without_registration(db):  # 등록이 없을 때: 03 처리는 건너뜀·빈 값. 부재 저장·목록·전결 규정 확정이 03 없이도 동작한다
    assert hooks.call_ap("ap_on_absence_change", LIM, "시작", {}) == {"moved": 0, "notified": 0}
    assert hooks.call_ap("ap_doc_brief", "X") is None
    assert hooks.call_ap("ap_waiting_steps_of", LIM) == [] and hooks.call_ap("ap_delegated_actions", 1) == []
    with db() as s:
        with clock.freeze(NOW):
            r = absence_save({"from_date": D(2027, 1, 14), "to_date": D(2027, 1, 16), "reason": "휴가", "delegate_emp_no": JO},
                             user=uid(s, LIM), session=s)
        assert r["status"] == "진행" and r["moved"] == 0
        assert absence_list(with_counts=True, session=s)[0]["waiting"] == 0


def test_hooks_register_and_unregister(db):  # register_ap_hook: 이름 검사, None이면 등록 해제
    with pytest.raises(ValueError):
        register_ap_hook("ap_nothing", lambda: None)
    register_ap_hook("ap_doc_brief", lambda doc_id: {"doc_id": doc_id})
    assert hooks.call_ap("ap_doc_brief", "A") == {"doc_id": "A"}
    register_ap_hook("ap_doc_brief", None)
    assert hooks.call_ap("ap_doc_brief", "A") is None
    # 알림 훅이 없으면 _notify는 아무것도 하지 않는다
    from gw.modules.al.notify import _notify
    assert _notify("AL-RULE-CHECK", [(1, "결재관리자")], {}, {}) is None
