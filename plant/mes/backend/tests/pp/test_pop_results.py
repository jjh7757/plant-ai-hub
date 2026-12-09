"""POP 실적 API (03 5.4~5.9·5.12절, 9.10절): 시작·종료·정지·작업자·작업이력·공정완료 판정·정정(반장 확인)·취소·시작취소·로그아웃."""

from __future__ import annotations

import pytest

from ..conftest import POP_PIN

from .helpers import FOREMAN, at, freeze, long_idle, make_leader, result, setup_wo, worker_seq

from .scr import quiet_panels  # noqa: E402,F401  04·05 패널이 공정완료를 막지 않게

pytestmark = pytest.mark.usefixtures("no_hold", "weld_done", "quiet_panels")
B = "/api/v1/pop/pp"


def test_start_close_flow(db, pop_login, pop_worker):  # 03 5.7 [시작]·[종료], 5.5 정지, 5.4 작업자, 5.9 작업이력
    freeze(at(8))
    long_idle(db)
    pop_worker("TPQ0002", groups=("WORKER",))
    wo, _ = setup_wo(db, "TPQ00001")
    c = pop_login(FOREMAN)
    r = c.post(f"{B}/results/start", json={"wo_seq": wo})
    assert r.status_code == 200, r.text
    res = r.json()
    seq = res["result_seq"]
    assert res["result"]["rep_name"] and res["result"]["term_no"].startswith("TPOP-")
    assert c.post(f"{B}/results/{seq}/workers", json={"action": "add", "emp_no": "TPQ0002", "role": "보조"}).status_code == 200
    ws = c.get(f"{B}/results/{seq}/workers").json()
    assert len(ws["rows"]) == 2 and any(x["source"] == "명단" for x in ws["candidates"])
    freeze(at(9, 40))
    st = c.post(f"{B}/results/{seq}/stops", json={"stop_reason": "크레인·운반 대기"}).json()
    assert c.post(f"{B}/results/{seq}/stops", json={"stop_reason": "자재대기"}).status_code == 409
    freeze(at(10, 10))
    assert c.post(f"{B}/stops/{st['stop_seq']}/end").json()["stop_min"] == 30
    freeze(at(11, 50))
    chk = c.get(f"{B}/proc-done-check?wo={wo}&result={seq}").json()
    assert chk["ok"] is True and chk["calc"]["work_min"] == 200 and chk["calc"]["worker_cnt"] == 2 and chk["good_qty"] == "1"
    r = c.post(f"{B}/results/{seq}/close", json={"end_at": "2027-01-19T11:40:00"})
    assert r.status_code == 200, r.text
    assert r.json()["result"]["work_min"] == 190 and r.json()["seq_no"] == 1
    h = c.get(f"{B}/history?scope=wo&wo={wo}").json()
    kinds = [e["event_kind_name"] for e in h["events"]]
    assert kinds[:2] == ["시작", "작업자추가"] and "정지시작" in kinds and kinds[-1] == "종료"
    assert h["results"][0]["send_state_name"] == "대기" and h["can_confirm"] is True
    assert c.post(f"{B}/results/{seq}/confirm", json={}).json()["count"] == 1


def test_error_shapes(db, pop_login, pop_worker):  # 03 8.4 POP에서 막는 것: 시작 불가·권한·시각 오류의 본문 {code, message, detail}
    from mes.modules.wo.models import WoWorkorder

    freeze(at(9))
    long_idle(db)
    pop_worker("TPQ0011", groups=("WORKER",))
    wo, _ = setup_wo(db, "TPQ00011")
    with db() as s:
        s.get(WoWorkorder, wo).is_stopped = True
    c = pop_login("TPQ0011")
    r = c.post(f"{B}/results/start", json={"wo_seq": wo})
    assert r.status_code == 409 and r.json()["code"] == "stopped" and r.json()["detail"]["code"] == "stopped"
    wo2, _ = setup_wo(db, "TPQ00012")
    seq = c.post(f"{B}/results/start", json={"wo_seq": wo2}).json()["result_seq"]
    r = c.post(f"{B}/results/{seq}/close", json={"is_proc_done": True})
    assert r.status_code == 409 and r.json()["code"] == "proc_done_blocked"
    r = c.post(f"{B}/results/{seq}/close", json={"end_at": "2027-01-19T07:00:00"})
    assert r.status_code == 422 and r.json()["code"] == "time_invalid"
    assert c.post(f"{B}/results/{seq}/confirm", json={}).status_code == 403  # PP.CONFIRM 없음


def test_logout_keeps_open_result(db, pop_login, pop_worker):  # 03 7.9 로그아웃·교대는 열린 작업에 영향이 없다
    freeze(at(9))
    long_idle(db)
    pop_worker("TPQ0021", groups=("WORKER",))
    wo, _ = setup_wo(db, "TPQ00021")
    c = pop_login("TPQ0021")
    seq = c.post(f"{B}/results/start", json={"wo_seq": wo}).json()["result_seq"]
    assert c.post("/api/v1/pop/auth/logout", json={"reason": "manual"}).status_code == 200
    assert result(db, seq)["status_name"] == "작업중"
    c2 = pop_login("TPQ0021")  # 다른 단말에서 다시 로그인해도 그 작업을 본다
    d = c2.get(f"{B}/main").json()
    assert any(x["result_seq"] == seq for x in d["head"]["my_open"])


def test_edit_with_foreman_token(db, pop_login, pop_worker):  # 03 5.12 반장 확인: /auth/foreman-confirm의 토큰으로 정정·취소
    freeze(at(8))
    long_idle(db)
    pop_worker("TPQ0031", groups=("WORKER",))
    pop_worker("TPQ0032", groups=("WORKER",))
    wo, _ = setup_wo(db, "TPQ00031")
    c = pop_login("TPQ0031")
    seq = c.post(f"{B}/results/start", json={"wo_seq": wo}).json()["result_seq"]
    freeze(at(10))
    c.post(f"{B}/results/{seq}/close", json={})
    other = pop_login("TPQ0032")
    r = other.post(f"{B}/results/{seq}/edit", json={"reason": "시각 정정", "end_at": "2027-01-19T09:50:00"})
    assert r.status_code == 403 and r.json()["code"] == "need_foreman" and r.json()["detail"]["ref"] == f"result:{seq}"
    tok = other.post("/api/v1/pop/auth/foreman-confirm", json={"emp_no": FOREMAN, "pin": POP_PIN, "func_cd": "PP.EDIT.CREW",
                                                                "ref": f"result:{seq}"}).json()
    assert tok["ok"] is True
    bad = other.post(f"{B}/results/{seq}/edit", json={"reason": "x", "confirm_token": tok["confirm_token"] + "x"})
    assert bad.status_code == 403 and bad.json()["code"] == "foreman_invalid"
    r = other.post(f"{B}/results/{seq}/edit", json={"reason": "시각 정정", "end_at": "2027-01-19T09:50:00", "confirm_token": tok["confirm_token"]})
    assert r.status_code == 200, r.text
    assert r.json()["seq_no"] == 2 and r.json()["result"]["work_min"] == 110
    d = other.get(f"{B}/results/{seq}").json()
    assert [h["act_name"] for h in d["hist"]] == ["종료", "정정"] and d["hist"][-1]["confirm_worker_name"] and d["linked_count"] == 0
    r = other.post(f"{B}/results/{seq}/cancel", json={"reason": "중복", "confirm_token": tok["confirm_token"]})
    assert r.status_code == 200 and result(db, seq)["status_name"] == "취소"


def test_start_cancel_api(db, pop_login, pop_worker):  # 03 5.7 [시작취소]: 30분 안 본인
    freeze(at(8))
    long_idle(db)
    pop_worker("TPQ0041", groups=("WORKER",))
    wo, _ = setup_wo(db, "TPQ00041")
    c = pop_login("TPQ0041")
    seq = c.post(f"{B}/results/start", json={"wo_seq": wo}).json()["result_seq"]
    freeze(at(8, 10))
    r = c.post(f"{B}/results/{seq}/start-cancel", json={})
    assert r.status_code == 200 and r.json()["seq_no"] == 0


def test_workers_show_welder_stamp_and_quals(db, pop_login, pop_worker):  # 03 5.4 P03-03: 용접사의 스탬프와 프로세스별 자격 상태(04에서 읽는다)
    from datetime import date, timedelta

    from ..wd.helpers import add_wpq, make_welder

    freeze(at(8))
    long_idle(db)
    wk = pop_worker("TPQ0031", groups=("WORKER",))
    pop_worker("TPQ0032", groups=("WORKER",))  # 용접사가 아닌 작업자
    today = date(2027, 1, 19)
    with db() as s:
        w = make_welder(s, wk, "T-PQ31")
        add_wpq(s, w, "GTAW", today - timedelta(days=100), wpq_no="WQ-TPQ31-GT")
        add_wpq(s, w, "SMAW", today - timedelta(days=170), wpq_no="WQ-TPQ31-SM")
    wo, _ = setup_wo(db, "TPQ00031")
    c = pop_login(FOREMAN)
    cand = c.get(f"{B}/worker-candidates?wo={wo}").json()["candidates"]
    row = next(x for x in cand if x["emp_no"] == "TPQ0031")
    assert row["stamp_no"] == "T-PQ31"
    q = {x["process"]: x for x in row["quals"]}
    assert q["GTAW"]["state_name"] == "유효" and q["SMAW"]["state_name"] == "만료임박" and q["SMAW"]["expire_date"]
    assert "stamp_no" not in next(x for x in cand if x["emp_no"] == "TPQ0032")
    seq = c.post(f"{B}/results/start", json={"wo_seq": wo}).json()["result_seq"]
    assert c.post(f"{B}/results/{seq}/workers", json={"action": "add", "emp_no": "TPQ0031", "role": "보조"}).status_code == 200
    rows = c.get(f"{B}/results/{seq}/workers").json()["rows"]
    mine = next(x for x in rows if x["emp_no"] == "TPQ0031")
    assert mine["stamp_no"] == "T-PQ31" and {x["process"] for x in mine["quals"]} == {"GTAW", "SMAW"}
    assert "stamp_no" not in next(x for x in rows if x["emp_no"] == FOREMAN)  # 용접사가 아니면 비운다


def _other_crew_case(db, pop_login, pop_worker, no: str):
    """WC150-A의 종료 실적 하나와 열린 실적 하나, 그리고 WC151-A 단말에 로그인한 작업자·반장."""
    freeze(at(8))
    long_idle(db)
    pop_worker(f"TP{no}1", groups=("WORKER",))
    pop_worker(f"TP{no}2", crew="WC151-A", groups=("WORKER",))
    boss = pop_worker(f"TP{no}3", crew="WC151-A", groups=("WORKER", "FOREMAN"))
    make_leader(db, boss, "WC151-A")
    wo, _ = setup_wo(db, f"TP{no}0001")
    wo2, _ = setup_wo(db, f"TP{no}0002")
    mine = pop_login(f"TP{no}1")
    done = mine.post(f"{B}/results/start", json={"wo_seq": wo}).json()["result_seq"]
    freeze(at(9))
    mine.post(f"{B}/results/{done}/close", json={})
    opened = mine.post(f"{B}/results/start", json={"wo_seq": wo2}).json()["result_seq"]
    return mine, pop_login(f"TP{no}2", crew="WC151-A"), pop_login(f"TP{no}3", crew="WC151-A"), done, opened


def test_other_crew_terminal_cannot_write(db, pop_login, pop_worker):  # 03 8.2 PP.WORK·7.9: 다른 작업반 단말에서는 남의 작업반 실적을 못 고친다
    mine, other, boss, done, opened = _other_crew_case(db, pop_login, pop_worker, "R1")
    msg = "이 단말의 작업반 실적이 아닙니다."
    for path, body in ((f"{opened}/close", {}), (f"{opened}/stops", {"stop_reason": "자재대기"}), (f"{opened}/start-cancel", {}),
                       (f"{opened}/workers", {"action": "add", "emp_no": FOREMAN}), (f"{done}/edit", {"reason": "x"}),
                       (f"{done}/cancel", {"reason": "x"})):
        r = other.post(f"{B}/results/{path}", json=body)
        assert r.status_code == 403 and r.json()["message"] == msg, (path, r.text)
    r = boss.post(f"{B}/results/{done}/confirm", json={})  # 다른 작업반 반장도 남의 작업반 실적은 확인하지 못한다
    assert r.status_code == 403 and r.json()["message"] == msg
    assert result(db, opened)["status_name"] == "작업중" and result(db, done)["status_name"] == "종료"
    assert other.get(f"{B}/results/{opened}").status_code == 403  # 자기가 들지 않은 남의 작업반 실적은 보지도 못한다
    assert mine.get(f"{B}/results/{opened}").status_code == 200


def test_other_crew_member_can_read_but_not_write(db, pop_login, pop_worker):  # 03 7.3: 넣어진 다른 반 작업자는 자기가 든 실적을 보기만 한다
    mine, other, _boss, _done, opened = _other_crew_case(db, pop_login, pop_worker, "R2")
    r = mine.post(f"{B}/results/{opened}/workers", json={"action": "add", "emp_no": "TPR22", "role": "보조"})
    assert r.status_code == 200, r.text
    assert other.get(f"{B}/results/{opened}").status_code == 200
    assert other.get(f"{B}/results/{opened}/workers").status_code == 200
    assert other.post(f"{B}/results/{opened}/close", json={}).status_code == 403


def test_same_crew_other_terminal_can_close(db, pop_login, pop_worker):  # 03 7.9: 그 작업반의 단말 어디서나
    mine, _other, _boss, _done, opened = _other_crew_case(db, pop_login, pop_worker, "R3")
    pop_worker("TPR34", groups=("WORKER",))
    second = pop_login("TPR34")  # 같은 WC150-A의 다른 단말
    assert second.post(f"{B}/results/{opened}/stops", json={"stop_reason": "자재대기"}).status_code == 403  # 작업자 묶음이 아니라 거절은 그대로
    r = mine.post(f"{B}/results/{opened}/close", json={})
    assert r.status_code == 200
    d = second.get(f"{B}/results/{opened}")
    assert d.status_code == 200


def test_other_crew_foreman_token_rejected(db, pop_login, pop_worker):  # 03 8.2 PP.EDIT.CREW: 자기가 반장인 작업반만
    mine, _other, boss, done, opened = _other_crew_case(db, pop_login, pop_worker, "R4")
    # 다른 작업반 반장이 자기 단말에서 토큰을 받아도 WC150-A 실적에는 쓰지 못한다(같은 작업반 단말에서 내밀어도 마찬가지)
    for tok_ref, path, body in ((f"result:{done}", f"{done}/edit", {"reason": "x", "end_at": "2027-01-19T08:50:00"}),
                                (f"result:{done}", f"{done}/cancel", {"reason": "x"}),
                                (f"result:{opened}", f"{opened}/start-cancel", {})):
        tok = boss.post("/api/v1/pop/auth/foreman-confirm", json={"emp_no": "TPR43", "pin": POP_PIN, "func_cd": "PP.EDIT.CREW", "ref": tok_ref})
        assert tok.status_code == 200, tok.text
        r = boss.post(f"{B}/results/{path}", json={**body, "confirm_token": tok.json()["confirm_token"]})
        assert r.status_code == 403 and r.json()["message"] == "이 단말의 작업반 실적이 아닙니다."
    # 서비스에서 직접: 확인한 사람이 그 실적 작업반의 반장이 아니면 forbidden
    from .helpers import pctx, reject

    boss_seq = worker_seq(db, "TPR43")
    e = reject(db, "정정", pctx(worker_seq(db, "TPR41"), confirm_worker_seq=boss_seq), {"result_seq": done, "reason": "x"})
    assert e.code == "forbidden" and "반장만" in e.message
    e = reject(db, "취소", pctx(worker_seq(db, "TPR42"), confirm_worker_seq=boss_seq), {"result_seq": done, "reason": "x"})
    assert e.code == "forbidden"
    assert result(db, done)["status_name"] == "종료"
