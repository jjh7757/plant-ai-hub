"""06 7.13 IF-PMS-10 실적공수 수신(서명한 요청으로 `POST /if/v1/pms/labor-hours`), 4.6 실적공수 행의 상태, `rs_pjt_mh`·`rs_mh_by`(조직 기준 `현재`는 01 `dept_rollup`).

4.7절 실적공수 표(P1 = 청솔복합 2단계 HRSG 제작)를 재현한다:
2026-07 ~ 11 확정 14,200 + 2026-12 용접팀 1,000(1호기 600, 2호기 400) + 2026-12 조립팀 640 + 2027-01-01 ~ 17 잠정 용접팀 236(박서준 88, 나머지 148) = 16,076 MH.
"""

import uuid
from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.integration.outbox import held_count, release_hold

from pms.modules.pj.models import WbTask
from pms.modules.rp import labor
from pms.modules.rp import services as rp
from pms.modules.rp.models import EMPTY_TASK_KEY, RsLabor

from .rpkit import LABOR_URL, NOW, issue_key, labor_row, mkproj, post
from tests.pj.pjkit import mk, root

PJT = "LBIN-001"
D = date(2027, 1, 18)


@pytest.fixture()
def key(db):
    return issue_key(db)


@pytest.fixture()
def world(db, make_user, make_dept):
    weld, asm = make_dept("LBWELD", "용접팀"), make_dept("LBASM", "조립팀")
    u = dict(pm=make_user("lbpm", ["PM"]), park=make_user("lb_park", ["GENERAL"], dept_seq=weld, name="박서준"),
             oh=make_user("lb_oh", ["GENERAL"], dept_seq=asm, name="오세훈"), weld=weld, asm=asm)
    with db() as s:
        from tests.pj.screenkit import join

        p = mkproj(s, PJT, pm=u["pm"], name="청솔복합 2단계 HRSG 제작", with_root=False)
        r = root(s, p.pjt_seq, p.pjt_name)
        t = mk(s, p.pjt_seq, "[2호기] 고압 모듈 용접", r, frm=date(2026, 12, 21), to=date(2027, 2, 15))
        other = mkproj(s, "LBIN-OTHER", pm=u["pm"], with_root=False)
        r2 = root(s, other.pjt_seq, "다른 프로젝트")
        t2 = mk(s, other.pjt_seq, "다른 작업", r2, frm=date(2027, 1, 4), to=date(2027, 1, 10))
        join(s, p, u["park"], "팀원")
        from pms.modules.mf.models import MfUnit

        for no, n in (("LBIN-001-01", "1호기"), ("LBIN-001-02", "2호기")):
            s.add(MfUnit(pjt_seq=p.pjt_seq, erp_unit_no=no, unit_name=n, sec_grade=code("1008", "사내", session=s), data_origin=code("1009", "자사", session=s)))
        s.flush()
        u.update(pjt=p.pjt_seq, task=t.task_seq, tkey=t.task_key, other_key=t2.task_key,
                 units={x.erp_unit_no: x.unit_seq for x in s.scalars(select(MfUnit).where(MfUnit.pjt_seq == p.pjt_seq))})
    return u


def saved(db, pjt, **where):
    with db() as s:
        q = select(RsLabor).where(RsLabor.pjt_seq == pjt)
        for k, v in where.items():
            q = q.where(getattr(RsLabor, k) == v)
        return list(s.scalars(q.order_by(RsLabor.labor_seq)))


def test_7_13_receives_row_and_finds_person_task_unit_dept(client, key, db, world):
    """# 06 7.13 1~5·9: 프로젝트·사람(사번)·작업(작업 키)·호기(호기번호)·부서(부서코드)를 찾고 원천을 6011 코드로 바꿔 저장한다. 응답 `{result, processed, errors[]}`."""
    rid = str(uuid.uuid4())
    row = labor_row(PJT, "2027-01-12", "lb_park", 8, task_key=world["tkey"], unit="LBIN-001-02", dept="LBWELD", send=11)
    with clock.freeze(NOW):
        r = post(client, key, LABOR_URL, {"erp_pjt_no": PJT, "rows": [row]}, rid=rid)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["result"] == "ok" and j["processed"] == 1 and j["errors"] == [] and j["held"] == 0
    (x,) = saved(db, world["pjt"])
    assert (x.work_date, x.emp_no, x.user_seq, x.task_key, x.task_seq) == (date(2027, 1, 12), "lb_park", world["park"], world["tkey"], world["task"])
    assert (x.erp_unit_no, x.unit_seq, x.dept_cd, x.dept_seq) == ("LBIN-001-02", world["units"]["LBIN-001-02"], "LBWELD", world["weld"])
    assert (float(x.mh), x.is_confirmed, x.confirmed_at, x.send_seq, x.sent_at, x.if_request_id, x.received_at) == (8.0, False, None, 11, NOW, rid, NOW)
    with db() as s:
        assert x.src_cd == code("6011", "MES 노무실적", session=s)


def test_7_13_unknown_emp_task_unit_dept_are_kept_with_warnings(client, key, db, world):
    """# 06 7.13 2~4: 사번·작업·호기·부서를 못 찾으면 그 칸만 비우고 `warn`(`unknown_emp`·`unknown_task`·`unknown_unit`·`unknown_dept`). 행은 저장한다(프로젝트 합계가 ERP와 어긋나지 않게).
    다른 프로젝트의 작업 키도 `unknown_task`다."""
    rows = [labor_row(PJT, "2027-01-12", "nobody", 6, task_key=str(uuid.uuid4()), unit="LBIN-001-09", dept="NODEPT"),
            labor_row(PJT, "2027-01-12", "lb_oh", 4, task_key=world["other_key"])]
    with clock.freeze(NOW):
        r = post(client, key, LABOR_URL, {"rows": [{**x, "pjt_no": PJT} for x in rows]})
    j = r.json()
    assert j["processed"] == 2
    assert sorted((e["level"], e["code"]) for e in j["errors"]) == [("warn", "unknown_dept"), ("warn", "unknown_emp"), ("warn", "unknown_task"),
                                                                      ("warn", "unknown_task"), ("warn", "unknown_unit")]
    a, b = saved(db, world["pjt"], emp_no="nobody")[0], saved(db, world["pjt"], emp_no="lb_oh")[0]
    assert (a.user_seq, a.task_seq, a.unit_seq, a.dept_seq, a.dept_cd, a.erp_unit_no) == (None, None, None, None, "NODEPT", "LBIN-001-09")
    assert (b.user_seq, b.task_seq) == (world["oh"], None) and b.task_key == world["other_key"]
    assert next(e for e in j["errors"] if e["code"] == "unknown_emp")["key"].startswith(f"{PJT}/2027-01-12/nobody/")


def test_7_13_no_task_key_is_stored_as_empty_guid_and_key_is_per_task_and_source(client, key, db, world):
    """# 06 7.13 3·연동 키: 작업 키가 비어 오면 그대로 두고(`unknown_task` 경고 없음) 빈 GUID로 저장한다. 같은 일자·사원이라도 작업 키·원천이 다르면 다른 행이다. 대문자 작업 키는 소문자로 맞춘다."""
    with clock.freeze(NOW):
        r = post(client, key, LABOR_URL, {"rows": [
            labor_row(PJT, "2027-01-12", "lb_park", 3), labor_row(PJT, "2027-01-12", "lb_park", 5, task_key=world["tkey"].upper()),
            labor_row(PJT, "2027-01-12", "lb_park", 2, src="인적자원실적")]})
    assert r.json()["processed"] == 3 and r.json()["errors"] == []
    got = {(x.task_key, x.src_cd): float(x.mh) for x in saved(db, world["pjt"])}
    with db() as s:
        mes, hr = code("6011", "MES 노무실적", session=s), code("6011", "인적자원실적", session=s)
    assert got == {(EMPTY_TASK_KEY, mes): 3.0, (world["tkey"], mes): 5.0, (EMPTY_TASK_KEY, hr): 2.0}
    assert saved(db, world["pjt"], task_key=world["tkey"])[0].task_seq == world["task"]


def test_7_13_5_unknown_source_is_rejected_per_row(client, key, db, world):
    """# 06 7.13 5: 모르는 원천은 저장하지 않고 `errors[]`에 `level` `error`(`unknown_src`)로 돌린다. 나머지 행은 처리한다."""
    with clock.freeze(NOW):
        r = post(client, key, LABOR_URL, {"rows": [labor_row(PJT, "2027-01-12", "lb_park", 3, src="수기 입력"), labor_row(PJT, "2027-01-13", "lb_park", 4)]})
    j = r.json()
    assert j["processed"] == 1 and [(e["level"], e["code"]) for e in j["errors"]] == [("error", "unknown_src")]
    assert [x.work_date for x in saved(db, world["pjt"])] == [date(2027, 1, 13)]


def test_7_13_7_same_key_is_overwritten_and_zero_is_cancel(client, key, db, world):
    """# 06 7.13 7·4.6: 연동 키가 같으면 공수·확정 여부를 덮어쓴다. 공수 0은 취소된 실적이라 행은 남기고 합계(`rs_pjt_mh`)에서 뺀다. 취소 뒤 다시 공수가 오면 되살아난다."""
    def send(mh, seq):
        with clock.freeze(NOW):
            return post(client, key, LABOR_URL, {"rows": [labor_row(PJT, "2027-01-12", "lb_park", mh, task_key=world["tkey"], send=seq)]})

    send(8, 1)
    send(6, 2)
    (x,) = saved(db, world["pjt"])
    assert float(x.mh) == 6.0
    with db() as s:
        assert rp.rs_pjt_mh(s, pjt_seq=world["pjt"], base_date=D)["mh_total"] == 6.0
    send(0, 3)  # MES 실적 취소
    (x,) = saved(db, world["pjt"])
    assert float(x.mh) == 0.0
    with db() as s:
        got = rp.rs_pjt_mh(s, pjt_seq=world["pjt"], base_date=D)
        assert got["mh_total"] == 0.0 and got["by_src"] == [] and got["last_recv_at"] == NOW  # 취소 행도 받은 시각에는 든다
        assert rp.rs_mh_by(s, pjt_seqs=[world["pjt"]], date_from=date(2027, 1, 1), date_to=date(2027, 1, 31)) == []
    send(7, 4)
    assert float(saved(db, world["pjt"])[0].mh) == 7.0


def test_7_13_erp_month_body_is_accepted_as_sent(client, key, db, world):
    """# 06 7.13·12절: ERP가 보내는 본문(`plant-erp` `pj/interfaces/pms_labor.py`) 그대로 받는다. 프로젝트 × 연월 한 건, 머리에 `ym`·`is_confirmed`·`sec_grade`·
    `data_origin`(읽지 않는 추가 키), 작업 키가 없으면 빈 글, 호기가 없으면 null, 부서가 없으면 빈 글, 공수는 소수 둘의 숫자, 취소는 공수 0,
    인적자원실적은 일자가 그 달 말일. 연동 기록의 키는 ERP 대기열과 같은 `프로젝트번호:연월`이다."""
    from pms.modules.sy.models import IfLog

    def row(day, emp, mh, *, task="", unit=None, dept="", src="MES 노무실적", seq=3):
        return {"pjt_no": PJT, "work_date": day, "emp_no": emp, "task_key": task, "unit_no": unit, "dept_cd": dept, "src": src, "mh": mh,
                "is_confirmed": False, "send_seq": seq}

    def body(rows, seq):
        return {"erp_pjt_no": PJT, "send_seq": seq, "ym": "202701", "is_confirmed": False, "sec_grade": 3, "data_origin": 1, "rows": rows}

    rows = [row("2027-01-12", "lb_park", 7.5, task=world["tkey"], unit="LBIN-001-02", dept="LBWELD"),
            row("2027-01-13", "lb_park", 2.25),  # 작업·호기·부서가 없는 공수
            row("2027-01-31", "lb_oh", 160.0, dept="LBASM", src="인적자원실적")]
    with clock.freeze(NOW):
        r = post(client, key, LABOR_URL, body(rows, 3))
    j = r.json()
    assert r.status_code == 200 and j["result"] == "ok" and j["processed"] == 3 and j["errors"] == [] and j["warnings"] == [], r.text
    a, b, c = saved(db, world["pjt"])
    assert (float(a.mh), a.task_seq, a.unit_seq, a.dept_seq, a.send_seq) == (7.5, world["task"], world["units"]["LBIN-001-02"], world["weld"], 3)
    assert (float(b.mh), b.task_key, b.task_seq, b.erp_unit_no, b.unit_seq, b.dept_cd, b.dept_seq) == (2.25, EMPTY_TASK_KEY, None, None, None, "", None)
    assert (c.work_date, float(c.mh), c.user_seq) == (date(2027, 1, 31), 160.0, world["oh"])
    with db() as s:
        assert c.src_cd == code("6011", "인적자원실적", session=s)
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-10").order_by(IfLog.log_seq.desc())).first()
        assert log.if_key == f"{PJT}:202701"
    with clock.freeze(NOW):  # 13일 실적이 취소되면 ERP는 그 키를 공수 0으로 한 번 보낸다(나머지는 그대로 다시 싣는다)
        r = post(client, key, LABOR_URL, body([{**rows[0], "send_seq": 4}, {**rows[2], "send_seq": 4}, row("2027-01-13", "lb_park", 0.0, seq=4)], 4))
    assert r.json()["processed"] == 3 and r.json()["errors"] == []
    assert [float(x.mh) for x in saved(db, world["pjt"])] == [7.5, 0.0, 160.0]
    with db() as s:
        assert rp.rs_pjt_mh(s, pjt_seq=world["pjt"], base_date=date(2027, 2, 1))["mh_total"] == 167.5  # 기준일 전날까지


def test_7_13_6_older_send_seq_is_dropped_with_warning(client, key, db, world):
    """# 06 7.13 6: 저장된 송신 순번이 더 크면 늦게 도착한 옛 값이라 버린다(`processed`에는 넣고 `warn` `stale_send`). 같은 순번은 덮어쓴다. 순번이 없으면 늘 새 값으로 본다."""
    def send(mh, seq):
        with clock.freeze(NOW):
            return post(client, key, LABOR_URL, {"rows": [labor_row(PJT, "2027-01-12", "lb_park", mh, task_key=world["tkey"], send=seq)]}).json()

    send(8, 5)
    j = send(99, 4)
    assert j["processed"] == 1 and [(e["level"], e["code"]) for e in j["errors"]] == [("warn", "stale_send")]
    assert float(saved(db, world["pjt"])[0].mh) == 8.0
    assert send(9, 5)["errors"] == [] and float(saved(db, world["pjt"])[0].mh) == 9.0
    with clock.freeze(NOW):
        post(client, key, LABOR_URL, {"rows": [labor_row(PJT, "2027-01-12", "lb_park", 1, task_key=world["tkey"])]})  # 순번이 없다
    x = saved(db, world["pjt"])[0]
    assert float(x.mh) == 1.0 and x.send_seq == 5  # 저장된 순번은 그대로 둔다


def test_4_6_provisional_confirmed_and_cancelled_close(client, key, db, world):
    """# 06 4.6: 잠정 → 확정(공수마감, `confirmed_at` 기록) → 공수마감 취소로 잠정 복귀(`confirmed_at` 비움). `rs_pjt_mh`는 확정분·잠정분을 나눠 준다."""
    def send(mh, conf, day):
        with clock.freeze(NOW.replace(day=day)):
            post(client, key, LABOR_URL, {"rows": [labor_row(PJT, "2026-12-21", "lb_park", mh, task_key=world["tkey"], confirmed=conf)]})
        return saved(db, world["pjt"])[0]

    x = send(8, False, 1)
    assert (x.is_confirmed, x.confirmed_at) == (False, None)
    with db() as s:
        got = rp.rs_pjt_mh(s, pjt_seq=world["pjt"], base_date=D)
    assert (got["mh_provisional"], got["mh_confirmed"], got["has_provisional"], got["last_confirmed_ym"]) == (8.0, 0.0, True, None)
    x = send(8, True, 2)
    assert (x.is_confirmed, x.confirmed_at) == (True, NOW.replace(day=2))
    with db() as s:
        got = rp.rs_pjt_mh(s, pjt_seq=world["pjt"], base_date=D)
    assert (got["mh_confirmed"], got["mh_provisional"], got["last_confirmed_ym"]) == (8.0, 0.0, "202612")
    x = send(8, False, 3)
    assert (x.is_confirmed, x.confirmed_at) == (False, None)


def test_7_13_1_unknown_project_is_held_then_released(client, key, db, world):
    """# 06 7.13 1: 프로젝트가 아직 없으면 요청 전체를 보류한다(200, `held` 1, 사유 `프로젝트 없음 번호`). 02가 만든 뒤 `release_hold`로 다시 처리된다."""
    body = {"rows": [labor_row(PJT, "2027-01-12", "lb_park", 1), labor_row("LBIN-LATE", "2027-01-12", "lb_park", 2)]}
    with clock.freeze(NOW):
        r = post(client, key, LABOR_URL, body)
    assert r.status_code == 200 and r.json()["held"] == 1 and r.json()["processed"] == 0
    with db() as s:
        assert held_count("프로젝트 없음 LBIN-LATE", session=s) == 1
        assert s.scalars(select(RsLabor)).first() is None
        mkproj(s, "LBIN-LATE", pm=world["pm"])
        assert release_hold("프로젝트 없음 LBIN-LATE", session=s) == 1
    with db() as s, clock.freeze(NOW):
        for _ in range(2):  # 덮어쓰기라 몇 번 처리해도 같다
            out = rp.rs_receive_labor(s, body=body, if_request_id=str(uuid.uuid4()))
            assert out["result"] == "ok" and out["processed"] == 2
        assert len(s.scalars(select(RsLabor)).all()) == 2


def test_7_13_bad_rows_and_bodies_are_reported(client, key, db, world):
    """# 06 7.13: 일자·공수·사번이 틀린 행은 그 행만 `error`(`invalid`)로 돌리고, rows가 없는 본문도 `invalid`다. 응답 200."""
    rows = [labor_row(PJT, "2027-13-40", "lb_park", 1), labor_row(PJT, "2027-01-12", "lb_park", -3), labor_row(PJT, "2027-01-12", "", 2),
            labor_row(PJT, "2027-01-12", "lb_park", "많이"), labor_row(PJT, "2027-01-14", "lb_park", 4)]
    with clock.freeze(NOW):
        j = post(client, key, LABOR_URL, {"rows": rows}).json()
        nobody = post(client, key, LABOR_URL, {"x": 1}).json()
    assert j["processed"] == 1 and [(e["level"], e["code"]) for e in j["errors"]] == [("error", "invalid")] * 4
    assert nobody["errors"][0]["code"] == "invalid"


def test_7_13_closed_and_hold_projects_are_accepted(client, key, db, world):
    """# 06 7.13 8: 종료·홀드 프로젝트도 받는다(공수마감은 프로젝트가 끝난 뒤에도 돈다)."""
    with db() as s:
        mkproj(s, "LBIN-END", pm=world["pm"], status="종료", mgmt="종료")
    with clock.freeze(NOW):
        r = post(client, key, LABOR_URL, {"rows": [labor_row("LBIN-END", "2027-01-12", "lb_park", 1, confirmed=True)]})
    assert r.json()["processed"] == 1 and r.json()["held"] == 0


def test_7_13_2_relink_fills_empty_keys_once_person_task_unit_dept_exist(client, key, db, world, make_user, make_dept):
    """# 06 7.13 2: 사번이 나중에 IF-PMS-01로 생기면 일별 집계 ①이 `relink_labor`로 같은 사번의 빈 `user_seq`(와 부서·호기·작업)를 채운다. 이미 채운 칸은 건드리지 않는다."""
    with clock.freeze(NOW):
        post(client, key, LABOR_URL, {"rows": [labor_row(PJT, "2027-01-12", "late_emp", 5, task_key=world["tkey"], unit="LBIN-001-01", dept="LBLATE")]})
    assert saved(db, world["pjt"])[0].user_seq is None and saved(db, world["pjt"])[0].dept_seq is None
    late_user, late_dept = make_user("late_emp", ["GENERAL"]), make_dept("LBLATE", "늦은 부서")
    with db() as s:
        assert labor.relink_labor(s, pjt_seq=world["pjt"]) == 1
        assert labor.relink_labor(s, pjt_seq=world["pjt"]) == 0
    x = saved(db, world["pjt"])[0]
    assert (x.user_seq, x.dept_seq, x.task_seq, x.unit_seq) == (late_user, late_dept, world["task"], world["units"]["LBIN-001-01"])


def test_4_7_labor_table_reproduces_16076_mh(db, world, make_user):
    """# 06 4.7·7.13 조회: 4.7절 실적공수 표. 14,200 + 1,000 + 640 + 236 = 16,076 MH(확정 15,840 + 잠정 236), 마지막 확정 연월 2026-12, 원천은 MES 노무실적뿐."""
    ws = [make_user(f"lb_w{i}", ["GENERAL"], dept_seq=world["weld"]) for i in range(3)]
    body_rows = []
    for ym_day, mh in (("2026-07-15", 3000), ("2026-08-15", 2900), ("2026-09-15", 2800), ("2026-10-15", 2800), ("2026-11-15", 2700)):  # 14,200
        body_rows.append(labor_row(PJT, ym_day, "lb_oh", mh, dept="LBASM", confirmed=True))
    body_rows += [labor_row(PJT, "2026-12-10", "lb_park", 600, dept="LBWELD", unit="LBIN-001-01", confirmed=True),  # 용접팀 1,000 (1호기 600, 2호기 400)
                  labor_row(PJT, "2026-12-11", "lb_park", 400, dept="LBWELD", unit="LBIN-001-02", confirmed=True),
                  labor_row(PJT, "2026-12-12", "lb_oh", 640, dept="LBASM", confirmed=True),  # 조립팀 640
                  labor_row(PJT, "2027-01-12", "lb_park", 88, task_key=world["tkey"], dept="LBWELD", unit="LBIN-001-02"),  # 잠정 용접팀 236 = 88 + 50 + 50 + 48
                  labor_row(PJT, "2027-01-12", "lb_w0", 50, dept="LBWELD", unit="LBIN-001-02"), labor_row(PJT, "2027-01-12", "lb_w1", 50, dept="LBWELD", unit="LBIN-001-02"),
                  labor_row(PJT, "2027-01-12", "lb_w2", 48, dept="LBWELD", unit="LBIN-001-02")]
    with db() as s, clock.freeze(NOW):
        out = rp.rs_receive_labor(s, body={"erp_pjt_no": PJT, "rows": body_rows}, if_request_id=str(uuid.uuid4()))
        assert out["processed"] == len(body_rows) and [e["code"] for e in out["errors"]] == []
        got = rp.rs_pjt_mh(s, pjt_seq=world["pjt"], base_date=D)
        assert (got["mh_total"], got["mh_confirmed"], got["mh_provisional"], got["has_provisional"]) == (16_076.0, 15_840.0, 236.0, True)
        assert got["last_confirmed_ym"] == "202612" and got["last_work_date"] == date(2027, 1, 12) and got["src_note"] == "MES 노무실적만(설계·PM 공수 없음)"
        assert [b["src"] for b in got["by_src"]] == ["MES 노무실적"]
        assert rp.rs_pjt_mh(s, pjt_seq=world["pjt"], base_date=D, unit_seq=world["units"]["LBIN-001-01"])["mh_total"] == 600.0
        weld = {r["key"]: r for r in rp.rs_mh_by(s, pjt_seqs=[world["pjt"]], date_from=date(2026, 12, 1), date_to=date(2027, 1, 31), group_by="부서")}
        assert weld[world["weld"]]["mh"] == 1_236.0 and weld[world["asm"]]["mh"] == 640.0  # 용접팀 1,000 + 236, 조립팀 640
        jan = {r["key"]: r for r in rp.rs_mh_by(s, pjt_seqs=[world["pjt"]], date_from=date(2027, 1, 1), date_to=date(2027, 1, 17), group_by="부서")}
        assert jan[world["weld"]]["mh"] == 236.0 and jan[world["weld"]]["has_provisional"] is True
        by_person = {r["key"]: r["mh"] for r in rp.rs_mh_by(s, pjt_seqs=[world["pjt"]], date_from=date(2027, 1, 1), date_to=date(2027, 1, 17), group_by="사람")}
        assert by_person[world["park"]] == 88.0
        by_task = {r["key"]: r["mh"] for r in rp.rs_mh_by(s, pjt_seqs=[world["pjt"]], date_from=date(2027, 1, 1), date_to=date(2027, 1, 17), group_by="작업")}
        assert by_task == {world["task"]: 88.0, None: 148.0}  # 박서준 몫 88, 작업 키 없이 같은 작업을 한 나머지 148은 `배정 밖 공수`


def test_7_13_rs_mh_by_current_org_follows_dept_rollup(db, world, make_dept):
    """# 06 7.13 `rs_mh_by` 조직 기준·01 7.7: `당시`는 받은 그날 부서, `현재`는 `dept_rollup(부서, 현재)`로 후속 부서를 끝까지 따라간 현재 부서로 묶는다.
    (예: 용접팀이 종료되고 후속이 제관용접팀이면 2026-12의 용접팀 공수가 `현재` 기준에서는 제관용접팀 몫이다.)"""
    from pms.modules.sy.models import SyDept

    succ = make_dept("LBSUCC", "제관용접팀")
    with db() as s, clock.freeze(NOW):
        old = s.get(SyDept, world["weld"])
        old.use_yn, old.succ_dept_seq = False, succ
        s.flush()
        rp.rs_receive_labor(s, body={"erp_pjt_no": PJT, "rows": [labor_row(PJT, "2026-12-10", "lb_park", 600, dept="LBWELD", confirmed=True),
                                                                labor_row(PJT, "2026-12-10", "lb_oh", 40, dept="LBASM", confirmed=True),
                                                                labor_row(PJT, "2026-12-11", "ghost", 7, confirmed=True)]},
                            if_request_id=str(uuid.uuid4()))
        kw = dict(pjt_seqs=[world["pjt"]], date_from=date(2026, 12, 1), date_to=date(2026, 12, 31), group_by="부서")
        then = {r["key"]: r["mh"] for r in rp.rs_mh_by(s, org_basis="당시", **kw)}
        now = {r["key"]: r["mh"] for r in rp.rs_mh_by(s, org_basis="현재", **kw)}
    assert then == {world["weld"]: 600.0, world["asm"]: 40.0, None: 7.0}
    assert now == {succ: 600.0, world["asm"]: 40.0, None: 7.0}
