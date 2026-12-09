"""03 7.5절 작업정지: 열린 실적에만·열린 정지 하나, 해제, 정지 중 막는 것(`paused`), 종료 때 함께 끝남, 권하는 호출구분."""

from __future__ import annotations

import pytest

from mes.modules.pp import result_services as rs
from mes.modules.pp import services as pp

from .helpers import at, events, freeze, pctx, save, setup_wo, start, stop_rows

pytestmark = pytest.mark.usefixtures("no_hold")


def _rej(db, fn, *a, **kw):
    try:
        with db() as s:
            fn(*a, session=s, **kw)
    except rs.PpReject as e:
        return e
    raise AssertionError("거절되지 않았습니다")


def test_stop_start_end(db, pop_worker):  # 03 7.5 시작·해제, 작업이력 정지시작·정지해제
    freeze(at(9, 40, day=14))
    a = pop_worker("TPP0001")
    wo, _ = setup_wo(db, "TPP00001")
    r = start(db, wo, a)["result_seq"]
    with db() as s:
        out = rs.stop_start(r, "크레인·운반 대기", pctx(a), memo="천장 크레인", session=s)
    assert out["stop_reason_name"] == "크레인·운반 대기" and out["suggest_call_kind"] is None
    assert _rej(db, rs.stop_start, r, "자재대기", pctx(a)).code == "bad_status"  # 열린 정지는 하나
    freeze(at(10, 10, day=14))
    with db() as s:
        end = rs.stop_end(out["stop_seq"], pctx(a), session=s)
    assert end["stop_min"] == 30
    assert _rej(db, rs.stop_end, out["stop_seq"], pctx(a)).code == "bad_status"
    assert [k for k, _ in events(db, r)] == ["시작", "정지시작", "정지해제"]
    assert events(db, r)[-1][1] == "크레인·운반 대기 30분"


def test_suggest_quality_call(db, pop_worker):  # 03 5.5·7.5 정지와 호출: 검사대기 → 권하는 호출구분 품질
    freeze(at(9))
    a = pop_worker("TPP0002")
    wo, _ = setup_wo(db, "TPP00002")
    r = start(db, wo, a)["result_seq"]
    with db() as s:
        assert rs.stop_start(r, "검사대기", pctx(a), session=s)["suggest_call_kind"] == "품질"


def test_paused_blocks_panels_and_close_ends_stop(db, pop_worker):  # 03 7.5 정지 중: paused, [종료]는 되고 정지도 끝난다
    freeze(at(9))
    a = pop_worker("TPP0003")
    wo, _ = setup_wo(db, "TPP00003")
    r = start(db, wo, a)["result_seq"]
    with db() as s:
        rs.stop_start(r, "자재대기", pctx(a), session=s)
        o = pp.pp_open_result(wo, a, None, session=s)
        assert o["paused"] is True
        with pytest.raises(pp.PpReject) as e:
            pp.pp_require_open(wo, a, None, session=s)
        assert e.value.code == "paused"
    freeze(at(9, 30))
    save(db, "종료", pctx(a), {"result_seq": r})
    st = stop_rows(db, r)[0]
    assert st.to_at == at(9, 30) and st.end_kind == "실적종료" and st.stop_min == 30


def test_stop_only_open_and_member(db, pop_worker):  # 03 7.5 열린 실적에만, 묶음의 누구나(또는 반장)
    freeze(at(9))
    a, x = pop_worker("TPP0004"), pop_worker("TPP0005")
    wo, _ = setup_wo(db, "TPP00004")
    r = start(db, wo, a)["result_seq"]
    assert _rej(db, rs.stop_start, r, "자재대기", pctx(x)).code == "forbidden"
    assert _rej(db, rs.stop_start, r, "", pctx(a)).code == "bad_value"
    save(db, "종료", pctx(a), {"result_seq": r})
    assert _rej(db, rs.stop_start, r, "자재대기", pctx(a)).code == "not_open"
