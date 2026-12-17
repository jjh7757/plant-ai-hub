"""상태가 바뀔 때만 사건이 생기는가."""

from plantcollect.model import SRC_SERVER, CheckResult
from plantcollect.tracker import apply

from .conftest import at


def res(level, *, failed=False, thr=1, cid="svc:erp"):
    return CheckResult(check_id=cid, source=SRC_SERVER, category="서비스", level=level, failed=failed, fail_threshold=thr,
                       title="ERP 응답 없음", ok_title="ERP 응답", detail="x", asset="erp", metrics={"n": 1})


def test_정상이_계속되면_보내지_않는다(state):
    for i in range(5):
        assert apply(state, [res("정상")], at(i)) == []
    assert state.pending == []


def test_바뀔_때만_보낸다_상_유지는_한_번(state):
    evs = apply(state, [res("상")], at(0))
    assert len(evs) == 1 and evs[0]["severity"] == "상" and evs[0]["title"] == "ERP 응답 없음"
    assert evs[0]["metrics"]["previous_level"] == "정상"
    assert apply(state, [res("상")], at(5)) == []  # 그대로
    assert apply(state, [res("상")], at(10)) == []
    assert len(state.pending) == 1


def test_복구는_정보_심각도로_한_번(state):
    apply(state, [res("중")], at(0))
    evs = apply(state, [res("정상")], at(5))
    assert len(evs) == 1 and evs[0]["severity"] == "정보" and evs[0]["title"].endswith("(복구)")
    assert apply(state, [res("정상")], at(10)) == []


def test_단계가_바뀌면_다시_보낸다(state):
    apply(state, [res("중")], at(0))
    evs = apply(state, [res("상")], at(5))
    assert [e["severity"] for e in evs] == ["상"] and evs[0]["metrics"]["previous_level"] == "중"


def test_응답_없음은_2회_연속이어야_상(state):
    assert apply(state, [res("상", failed=True, thr=2)], at(0)) == []  # 한 번 실패: 그대로 정상
    assert state.levels["svc:erp"]["fails"] == 1
    evs = apply(state, [res("상", failed=True, thr=2)], at(5))
    assert len(evs) == 1 and evs[0]["severity"] == "상"
    assert apply(state, [res("상", failed=True, thr=2)], at(10)) == []  # 3회째는 그대로


def test_한_번_실패_뒤_성공하면_아무것도_보내지_않는다(state):
    apply(state, [res("상", failed=True, thr=2)], at(0))
    assert apply(state, [res("정상")], at(5)) == []
    assert state.levels["svc:erp"]["fails"] == 0
    # 연속 횟수가 다시 센다: 실패 한 번으로는 여전히 안 보낸다
    assert apply(state, [res("상", failed=True, thr=2)], at(10)) == []


def test_출처_사건_ID는_점검과_단계와_시각으로_정해진다(state):
    ev = apply(state, [res("상")], at(0))[0]
    assert ev["source"] == "서버점검" and ev["source_event_id"].startswith("svc:erp|상|") and len(ev["source_event_id"]) <= 100
    assert ev["occurred_at"] == "2027-01-18T06:00:00"
    other = apply(state, [res("정상")], at(1))[0]
    assert other["source_event_id"] != ev["source_event_id"]


def test_상태는_파일로_이어진다(cfg, state):
    apply(state, [res("상")], at(0))
    state.save()
    from plantcollect.state import State
    again = State.load(cfg.state_path)
    assert apply(again, [res("상")], at(5)) == []  # 재시작 뒤에도 같은 이상을 다시 알리지 않는다
    assert len(again.pending) == 1


def test_점검_주기를_설정으로_줄인다():
    from plantcollect.config import Config
    from plantcollect.records import classify
    from plantcollect.runner import every

    cfg = Config.from_env({"PLANTCOLLECT_EVERY_SEC": "10"})
    assert every(cfg, "services") == 10 and every(cfg, "disk") == 10 and every(cfg, "dlp") == 10
    assert every(Config.from_env({}), "services") == 300 and every(Config.from_env({}), "disk") == 3600
    assert classify("ERP 프로그램이 끝났습니다(종료 코드 1). 5초 뒤에 다시 시작합니다.") == "오류" and classify("끝났습니다(종료 코드 0)") == "정보"
