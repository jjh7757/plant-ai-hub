"""02 7.13 편집 잠금, 7.15 히스토리."""

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Conflict, Forbidden

from pms.modules.pj import lock
from pms.modules.pj.history import History
from pms.modules.pj.models import PjEditLock, PjHistory
from pms.modules.sy.models import NtItem

from .pjkit import project


def _p(s, no, pm):
    return project(s, no, pm_user_seq=pm)


def test_lock_one_editor_and_other_window(db, make_user):
    """# 02 7.13 프로젝트마다 한 사람만. 남이 쥐면 거절하며 누가 언제부터인지 보인다. 같은 사람의 다른 창은 가져올지 묻는다."""
    a, b = make_user("lk1a", name="가가"), make_user("lk1b")
    with db() as s:
        p = _p(s, "TST-LK1", a)
        with clock.freeze(datetime(2027, 1, 18, 9, 0)):
            r = lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=a, session_id="W1")
            assert r["ok"] and r["took_over"] is False
            r = lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=b)
            assert (r["ok"], r["error"], r["locked_by"], r["locked_name"], r["locked_since"]) == (False, "locked", a, None or r["locked_name"], datetime(2027, 1, 18, 9, 0))
            assert r["locked_name"] == "가가"
            r = lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=a, session_id="W2")
            assert r["ok"] is False and r["error"] == "other_window"
            assert lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=a, session_id="W2", take_over=True)["took_over"] is True
            assert lock.heartbeat(s, pjt_seq=p.pjt_seq, user_seq=a, session_id="W1") == {"ok": False, "error": "lost"}  # 앞 창은 잃었다
            assert lock.heartbeat(s, pjt_seq=p.pjt_seq, user_seq=a, session_id="W2")["ok"]
            assert lock.release_lock(s, pjt_seq=p.pjt_seq, user_seq=b) is False
            assert lock.release_lock(s, pjt_seq=p.pjt_seq, user_seq=a, session_id="W2") is True
            assert s.get(PjEditLock, p.pjt_seq) is None


def test_lock_idle_timeout_releases_on_next_request(db, make_user):
    """# 02 7.13 `PJ_LOCK_IDLE_MIN`(60분) 동안 신호도 동작도 없으면 다음 요청 때 푼다(히스토리 `잠금`). 신호를 보내면 시간이 갱신된다."""
    a, b = make_user("lk2a"), make_user("lk2b")
    with db() as s:
        p = _p(s, "TST-LK2", a)
        with clock.freeze(datetime(2027, 1, 18, 9, 0)):
            lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=a, session_id="W1")
        with clock.freeze(datetime(2027, 1, 18, 9, 59)):
            assert lock.heartbeat(s, pjt_seq=p.pjt_seq, user_seq=a, session_id="W1")["ok"]
            assert lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=b)["error"] == "locked"
        with clock.freeze(datetime(2027, 1, 18, 10, 58)):  # 신호 59분 뒤: 아직
            assert lock.lock_status(s, pjt_seq=p.pjt_seq)["user_seq"] == a
        with clock.freeze(datetime(2027, 1, 18, 11, 0)):  # 60분
            assert lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=b, session_id="X")["ok"]
        h = s.scalars(select(PjHistory).where(PjHistory.pjt_seq == p.pjt_seq)).one()
        assert (h.item_name, h.path_cd) == ("시간 초과 해제", "배치") and h.kind_cd.endswith("008")
        with clock.freeze(datetime(2027, 1, 18, 12, 30)):
            with pytest.raises(Conflict) as e:
                lock.require_lock(s, pjt_seq=p.pjt_seq, user_seq=b, session_id="X")
            assert e.value.code == "lock_required"
            assert lock.sweep_idle_locks(s) == 0


def test_force_release_pm_and_sysadmin_notify_holder(db, make_user):
    """# 02 7.13 PM과 시스템 관리자는 [잠금 해제]로 남의 잠금을 푼다. 쥔 사람에게 `PJ-LOCK-FORCED`, 히스토리 `잠금`. 그 밖의 사람은 못 한다."""
    pm, holder, admin, other = make_user("lk3pm", name="김도윤"), make_user("lk3h"), make_user("lk3ad", ["SYSADMIN"], name="관리자"), make_user("lk3o")
    with db() as s:
        p = _p(s, "TST-LK3", pm)
        lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=holder, session_id="W")
        with pytest.raises(Forbidden):
            lock.force_release(s, pjt_seq=p.pjt_seq, by_user_seq=other)
        assert s.get(PjEditLock, p.pjt_seq) is not None
        r = lock.force_release(s, pjt_seq=p.pjt_seq, by_user_seq=pm)
        assert r == {"ok": True, "released": True, "holder": holder}
        n = s.scalars(select(NtItem).where(NtItem.recipient_seq == holder, NtItem.pjt_seq == p.pjt_seq)).one()
        assert "김도윤님이 편집 잠금을 해제했습니다" in n.message
        h = s.scalars(select(PjHistory).where(PjHistory.pjt_seq == p.pjt_seq, PjHistory.item_name == "강제 해제")).one()
        assert h.by_user_seq == pm and "편집 중" in h.before_val
        lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=holder, session_id="W")
        assert lock.force_release(s, pjt_seq=p.pjt_seq, by_user_seq=admin)["released"]
        assert lock.force_release(s, pjt_seq=p.pjt_seq, by_user_seq=pm)["released"] is False  # 없으면 그대로


def test_release_on_close_and_closed_project_cannot_lock(db, make_user):
    """# 02 7.13 프로젝트가 종료되면 잠금을 강제로 푼다. 홀드·종료면 [편집]이 흐리다(잠금을 못 잡는다)."""
    from plant_common.codes import code

    a = make_user("lk4a")
    with db() as s:
        p = _p(s, "TST-LK4", a)
        lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=a, session_id="W")
        assert lock.release_on_close(s, pjt_seq=p.pjt_seq) is True and lock.release_on_close(s, pjt_seq=p.pjt_seq) is False
        p.mgmt_status_cd = code("2002", "종료", session=s)
        with pytest.raises(Conflict) as e:
            lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=a)
        assert e.value.code == "project_closed"
        assert s.scalars(select(PjHistory).where(PjHistory.item_name == "프로젝트 종료로 해제", PjHistory.pjt_seq == p.pjt_seq)).one().path_cd == "연동"


def test_history_batches_kinds_and_paths(db, make_user):
    """# 02 7.15 한 번의 저장에서 생긴 줄은 같은 묶음 번호, 다음 묶음은 번호가 오른다. 구분(2010)·경로(화면·연동·배치·처리)·원천을 남긴다."""
    a = make_user("hs1")
    with db() as s:
        p = _p(s, "TST-HS1", a)
        h1 = History(s, p.pjt_seq, a, "화면")
        h1.add("프로젝트 정보", "PMO", "없음", "정민아")
        h1.add("팀 구성", "역할", "팀원", "PL", label="x")
        s.flush()
        h2 = History(s, p.pjt_seq, a, "연동")
        h2.add("연동", "완료 요청", None, "거부: GATE_OPEN", src_kind="IF-PMS-03", src_key=7)
        s.flush()
        rows = s.scalars(select(PjHistory).where(PjHistory.pjt_seq == p.pjt_seq).order_by(PjHistory.hist_seq)).all()
        assert [r.batch_no for r in rows] == [1, 1, 2] and h2.batch_no == 2
        assert [r.path_cd for r in rows] == ["화면", "화면", "연동"] and rows[2].src_key == "7" and rows[0].before_val == "없음"
