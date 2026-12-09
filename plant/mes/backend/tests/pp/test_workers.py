"""03 7.3절 작업자 묶음: 추가·빼기·대표, 한 사람 한 실적, 다른 반, 역할 기본값(02 배정), 마지막 사람."""

from __future__ import annotations

import pytest

from mes.modules.pp import result_services as rs

from ..wo.helpers import make_assign
from .helpers import at, events, freeze, pctx, result, setup_wo, start, worker_rows

pytestmark = pytest.mark.usefixtures("no_hold")


def _call(db, fn, *a, **kw):
    with db() as s:
        return fn(*a, session=s, **kw)


def _rej(db, fn, *a, **kw) -> rs.PpReject:
    try:
        _call(db, fn, *a, **kw)
    except rs.PpReject as e:
        return e
    raise AssertionError("거절되지 않았습니다")


def test_add_remove_rep(db, pop_worker):  # 03 7.3 들어오고 빠짐·대표·작업인원, 작업이력(넣은 사람)
    freeze(at(13))
    a, b = pop_worker("TPW0001"), pop_worker("TPW0002")
    wo, _ = setup_wo(db, "TPW00001")
    r = start(db, wo, a)["result_seq"]
    out = _call(db, rs.worker_add, r, b, pctx(a), role="보조")
    assert out["worker_seq"] == b and out["other_crew"] is False
    freeze(at(15))
    _call(db, rs.worker_remove, r, b, pctx(a), reason="자재 정리")
    rows = worker_rows(db, r)
    assert [(x.worker_seq, x.from_at, x.to_at, x.leave_reason) for x in rows] == [(a, at(13), None, None), (b, at(13), at(15), "자재 정리")]
    freeze(at(15, 30))
    _call(db, rs.worker_add, r, b, pctx(a))  # 다시 들어오면 새 행
    assert len(worker_rows(db, r)) == 3 and result(db, r)["worker_cnt"] == 2  # 서로 다른 사람 수
    _call(db, rs.worker_set_rep, r, b, pctx(a))
    assert result(db, r)["rep_worker_seq"] == b
    kinds = [k for k, _ in events(db, r)]
    assert kinds.count("작업자추가") == 2 and "작업자빠짐" in kinds


def test_rep_leaves_and_last_worker(db, pop_worker):  # 03 7.3 대표가 빠지면 먼저 들어온 사람, 5.4 ④ 마지막 사람은 뺄 수 없다
    freeze(at(9))
    a, b, c = pop_worker("TPW0011"), pop_worker("TPW0012"), pop_worker("TPW0013")
    wo, _ = setup_wo(db, "TPW00011")
    r = start(db, wo, a, workers=[{"worker_seq": a}, {"worker_seq": b}])["result_seq"]
    freeze(at(9, 10))
    _call(db, rs.worker_add, r, c, pctx(a))
    _call(db, rs.worker_remove, r, a, pctx(a), reason="다른 작업")
    assert result(db, r)["rep_worker_seq"] == b
    _call(db, rs.worker_remove, r, c, pctx(b))
    e = _rej(db, rs.worker_remove, r, b, pctx(b))
    assert e.code == "last_worker"


def test_one_person_one_open_result(db, pop_worker):  # 03 7.3 한 사람 한 실적: 확인 창 뒤 거기서 빼고 넣는다
    freeze(at(9))
    a, b = pop_worker("TPW0021"), pop_worker("TPW0022")
    wo1, _ = setup_wo(db, "TPW00021")
    wo2, _ = setup_wo(db, "TPW00022")
    r1 = start(db, wo1, a, workers=[{"worker_seq": a}, {"worker_seq": b}])["result_seq"]
    r2 = start(db, wo2, b, workers=[{"worker_seq": b}], confirm_move=True)["result_seq"]  # b는 r1에서 빠진다
    e = _rej(db, rs.worker_add, r2, a, pctx(b))
    assert e.code == "worker_busy" and e.detail["workers"][0]["result_seq"] == r1
    e = _rej(db, rs.worker_add, r2, a, pctx(b), confirm_move=True)
    assert e.code == "worker_busy" and e.detail["confirmable"] is False  # a는 r1의 마지막 사람
    with db() as s:
        assert len([x for x, _r in rs.open_rows_of_worker(s, b)]) == 1


def test_other_crew_and_role_default(db, pop_worker):  # 03 7.3 후보·역할(02 배정 역할 기본), 다른 반 표시
    freeze(at(9))
    a = pop_worker("TPW0031")
    other = pop_worker("TPW0032", crew="WC151-A")
    welder = pop_worker("TPW0033")
    wo, _ = setup_wo(db, "TPW00031")
    with db() as s:
        from mes.modules.wo.models import WoWorkorder

        make_assign(s, s.get(WoWorkorder, wo), welder, "용접사")
    r = start(db, wo, a)["result_seq"]
    assert _call(db, rs.worker_add, r, "TPW0032", pctx(a))["other_crew"] is True  # 사번으로도 넣는다
    _call(db, rs.worker_add, r, welder, pctx(a))
    roles = {x["worker_seq"]: x["role_name"] for x in result(db, r)["workers"]}
    assert roles[welder] == "용접사" and roles[other] == "작업자"


def test_inactive_and_outsider_rejected(db, pop_worker):  # 03 7.3 재직이 끝난 사람, 실적 밖 사람의 조작
    freeze(at(9))
    a, gone, stranger = pop_worker("TPW0041"), pop_worker("TPW0042", work_status="퇴직"), pop_worker("TPW0043")
    wo, _ = setup_wo(db, "TPW00041")
    r = start(db, wo, a)["result_seq"]
    assert _rej(db, rs.worker_add, r, gone, pctx(a)).code == "forbidden"
    assert _rej(db, rs.worker_add, r, stranger, pctx(stranger)).code == "forbidden"  # 실적의 작업자·반장만
