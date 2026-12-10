"""06 7.5 IF-PMS-07 비용 현황 수신(서명한 요청으로 `POST /if/v1/pms/costs`), 4.2 비용 행의 상태, 3.3 `CT_LOW_BAL` 알림."""

import uuid

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.integration.outbox import held_count, release_hold

from pms.modules.rp.models import CtBudgetAcct, CtCostMonth, CtPjtBudget

from .rpkit import COST_URL, NOW, alerts, cost_row, issue_key, join, mkproj, post


@pytest.fixture()
def key(db):
    return issue_key(db)


@pytest.fixture()
def world(db, make_user):
    pm = make_user("ctpm", ["PM"])
    with db() as s:
        p = mkproj(s, "CTIN-001", pm=pm, name="비용 시험")
        return {"pm": pm, "pjt": p.pjt_seq}


def month(db, pjt, ym, acct="A-MAT"):
    with db() as s:
        a = s.scalars(select(CtBudgetAcct).where(CtBudgetAcct.erp_acct_cd == acct)).one()
        return s.scalars(select(CtCostMonth).where(CtCostMonth.pjt_seq == pjt, CtCostMonth.ym == ym, CtCostMonth.budget_acct_seq == a.budget_acct_seq)).one()


def budget(db, pjt, acct="A-MAT"):
    with db() as s:
        a = s.scalars(select(CtBudgetAcct).where(CtBudgetAcct.erp_acct_cd == acct)).one()
        return s.scalars(select(CtPjtBudget).where(CtPjtBudget.pjt_seq == pjt, CtPjtBudget.budget_acct_seq == a.budget_acct_seq)).one()


def test_7_5_receives_rows_and_creates_account_budget_and_month(client, key, db, world):
    """# 06 7.5 1·2·4·5·8: 프로젝트를 찾고, 예산과목(키·이름·분류·순서)을 만들고, 월별 집행과 현재 예산을 쓴다. 응답 `{result, processed, errors[]}`."""
    rid = str(uuid.uuid4())
    body = {"rows": [cost_row("CTIN-001", "202612", "A-MAT", name="직접재료비", group="재료비", sort=1, send=5, budget=1_800_000_000, degree="02",
                              appro=1_650_000_000, cost=52_880_000, confirmed=True),
                     cost_row("CTIN-001", "202612", "A-INSP", name="검사비", group="경비", sort=7, send=5, budget=150_000_000, degree="02")]}
    with clock.freeze(NOW):
        r = post(client, key, COST_URL, body, rid=rid)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["result"] == "ok" and j["processed"] == 2 and j["errors"] == [] and j["held"] == 0
    m = month(db, world["pjt"], "202612")
    assert (m.appro_amt, m.cost_amt, m.is_confirmed, m.send_no, m.budget_degree) == (1_650_000_000, 52_880_000, True, 5, "02")
    assert m.if_request_id == rid and m.confirmed_at == NOW and m.received_at == NOW
    b = budget(db, world["pjt"])
    assert (b.budget_amt, b.budget_degree, b.src_send_no) == (1_800_000_000, "02", 5)
    with db() as s:
        a = s.scalars(select(CtBudgetAcct).where(CtBudgetAcct.erp_acct_cd == "A-INSP")).one()
        assert (a.acct_name, a.group_cd, a.group_name, a.sort_no, a.last_recv_at) == ("검사비", "G-경비", "경비", 7, NOW)


def test_7_5_envelope_defaults_apply_to_rows_without_their_own(client, key, db, world):
    """# 06 7.5: 머리의 `erp_pjt_no`·`send_seq`는 행에 같은 키가 없을 때의 기본값이다(프로젝트마다 한 건씩 보내는 ERP의 봉투 모양)."""
    rows = [cost_row("CTIN-001", "202701", "A-MAT"), cost_row("CTIN-001", "202701", "A-ELC", name="전기", sort=2)]
    for r in rows:
        del r["pjt_no"], r["send_no"]
    with clock.freeze(NOW):
        r = post(client, key, COST_URL, {"erp_pjt_no": "CTIN-001", "send_seq": 9, "rows": rows})
    assert r.status_code == 200 and r.json()["processed"] == 2, r.text
    assert month(db, world["pjt"], "202701").send_no == 9


def test_7_5_3_older_send_no_arriving_late_is_dropped_with_warning(client, key, db, world):
    """# 06 7.5 3 / 연동 계약 4.2: 같은 키에 저장된 송신 순번이 더 크면 버린다(`processed`에는 넣고 `errors[]`에 `warn` `stale_send_no`). 같은 순번은 덮어쓴다."""
    with clock.freeze(NOW):
        post(client, key, COST_URL, {"rows": [cost_row("CTIN-001", "202701", send=7, cost=500)]})
        r = post(client, key, COST_URL, {"rows": [cost_row("CTIN-001", "202701", send=6, cost=111, budget=5)]})
    j = r.json()
    assert j["processed"] == 1 and [(e["level"], e["code"]) for e in j["errors"]] == [("warn", "stale_send_no")]
    assert j["errors"][0]["key"] == "CTIN-001/202701/A-MAT"
    assert month(db, world["pjt"], "202701").cost_amt == 500 and budget(db, world["pjt"]).budget_amt == 1_000_000  # 옛 값은 아무것도 고치지 않았다
    with clock.freeze(NOW):
        post(client, key, COST_URL, {"rows": [cost_row("CTIN-001", "202701", send=7, cost=700)]})  # 같은 순번: 다시 보낸 것
        post(client, key, COST_URL, {"rows": [cost_row("CTIN-001", "202701", send=8, cost=900)]})
    assert month(db, world["pjt"], "202701").cost_amt == 900


def test_4_2_confirm_then_cancel_close_returns_to_provisional(client, key, db, world):
    """# 06 4.2: 잠정 → 확정(`confirmed_at` 기록) → 마감취소로 잠정 복귀(`confirmed_at` 비움, 응답에는 알림 글) → 다시 확정."""
    with clock.freeze(NOW):
        post(client, key, COST_URL, {"rows": [cost_row("CTIN-001", "202612", send=1, cost=100)]})
    m = month(db, world["pjt"], "202612")
    assert (m.is_confirmed, m.confirmed_at) == (False, None)
    t1 = NOW.replace(hour=23)
    with clock.freeze(t1):
        post(client, key, COST_URL, {"rows": [cost_row("CTIN-001", "202612", send=2, cost=150, confirmed=True)]})
    m = month(db, world["pjt"], "202612")
    assert (m.is_confirmed, m.cost_amt, m.confirmed_at) == (True, 150, t1)
    t2 = NOW.replace(day=19)
    with clock.freeze(t2):
        r = post(client, key, COST_URL, {"rows": [cost_row("CTIN-001", "202612", send=3, cost=120, confirmed=False)]})
    m = month(db, world["pjt"], "202612")
    assert (m.is_confirmed, m.cost_amt, m.confirmed_at, m.send_no) == (False, 120, None, 3)
    assert r.json()["errors"] == [] and r.json()["processed"] == 1
    with clock.freeze(t2.replace(day=20)):
        post(client, key, COST_URL, {"rows": [cost_row("CTIN-001", "202612", send=4, cost=160, confirmed=True)]})
    assert month(db, world["pjt"], "202612").confirmed_at == t2.replace(day=20)


def test_7_5_5_current_budget_changes_only_with_a_larger_send_no(client, key, db, world):
    """# 06 7.5 5: `ct_pjt_budget`은 받은 송신 순번이 `src_send_no`보다 클 때만 고친다. 과거 달 행의 `budget_amt`는 그 달 송신 시점의 예산으로 남는다."""
    with clock.freeze(NOW):
        post(client, key, COST_URL, {"rows": [cost_row("CTIN-001", "202611", send=3, budget=100, degree="01")]})
        post(client, key, COST_URL, {"rows": [cost_row("CTIN-001", "202612", send=5, budget=250, degree="02")]})
        post(client, key, COST_URL, {"rows": [cost_row("CTIN-001", "202610", send=4, budget=777, degree="09")]})  # 새 달 행이지만 순번이 작다
    b = budget(db, world["pjt"])
    assert (b.budget_amt, b.budget_degree, b.src_send_no) == (250, "02", 5)
    assert month(db, world["pjt"], "202611").budget_amt == 100 and month(db, world["pjt"], "202610").budget_amt == 777


def test_7_5_1_unknown_project_is_held_then_released(client, key, db, world):
    """# 06 7.5 1: 프로젝트가 아직 없으면 요청 전체를 보류한다(200, `held` 1, 사유 `프로젝트 없음 번호`, 아무것도 쓰지 않는다). 02가 만든 뒤 `release_hold`로 다시 처리된다."""
    body = {"rows": [cost_row("CTIN-001", "202701", cost=1), cost_row("CTIN-LATE", "202701", cost=2)]}
    with clock.freeze(NOW):
        r = post(client, key, COST_URL, body)
    assert r.status_code == 200 and r.json()["held"] == 1 and r.json()["processed"] == 0
    with db() as s:
        assert held_count("프로젝트 없음 CTIN-LATE", session=s) == 1
        assert s.scalars(select(CtCostMonth).where(CtCostMonth.pjt_seq == world["pjt"])).first() is None  # 있는 프로젝트의 행도 아직 안 쓴다
        mkproj(s, "CTIN-LATE", pm=world["pm"])
        assert release_hold("프로젝트 없음 CTIN-LATE", session=s) == 1
        assert held_count("프로젝트 없음", session=s) == 0
    from pms.modules.rp.services import ct_receive_cost

    with db() as s, clock.freeze(NOW):  # 01이 다시 넘기는 것과 같은 본문: 덮어쓰기라 몇 번 처리해도 결과가 같다
        for _ in range(2):
            out = ct_receive_cost(s, body=body, if_request_id=str(uuid.uuid4()))
            assert out["result"] == "ok" and out["processed"] == 2
        assert len(s.scalars(select(CtCostMonth)).all()) >= 2


def test_7_5_bad_row_is_reported_and_others_are_processed(client, key, db, world):
    """# 06 7.5: 틀린 행은 그 행만 `errors[]`(`level` `error`)로 돌리고 나머지는 처리한다. 응답 200."""
    rows = [cost_row("CTIN-001", "2027-1x"), cost_row("CTIN-001", "202701", "A-OK", name="정상"), cost_row("CTIN-001", "202701", "A-MAT", cost=1.5)]
    with clock.freeze(NOW):
        r = post(client, key, COST_URL, {"rows": rows})
    j = r.json()
    assert r.status_code == 200 and j["processed"] == 1
    assert [(e["level"], e["code"]) for e in j["errors"]] == [("error", "invalid"), ("error", "invalid")]
    assert month(db, world["pjt"], "202701", "A-OK").cost_amt == 0
    with clock.freeze(NOW):
        assert post(client, key, COST_URL, {"nothing": 1}).json()["errors"][0]["code"] == "invalid"  # rows가 없는 본문


def test_7_5_account_name_group_and_order_are_overwritten(client, key, db, world):
    """# 06 3.4·7.5 2: 이름·분류·순서가 바뀌어 오면 덮어쓴다(원천은 ERP). 지우지 않는다."""
    with clock.freeze(NOW):
        post(client, key, COST_URL, {"rows": [cost_row("CTIN-001", "202612", "A-MAT", name="직접재료비", group="재료비", sort=1, send=1)]})
        post(client, key, COST_URL, {"rows": [cost_row("CTIN-001", "202701", "A-MAT", name="주요재료비", group="자재", sort=3, send=2)]})
    with db() as s:
        a = s.scalars(select(CtBudgetAcct).where(CtBudgetAcct.erp_acct_cd == "A-MAT")).one()
        assert (a.acct_name, a.group_name, a.sort_no) == ("주요재료비", "자재", 3)


def test_7_5_6_closed_and_hold_projects_are_accepted(client, key, db, world, make_user):
    """# 06 7.5 6: 종료·홀드 프로젝트도 받는다(ERP 원가 마감은 프로젝트가 끝난 뒤에도 돈다)."""
    with db() as s:
        mkproj(s, "CTIN-END", pm=world["pm"], status="종료", mgmt="종료")
        mkproj(s, "CTIN-HLD", pm=world["pm"], status="홀드", mgmt="홀드")
    with clock.freeze(NOW):
        r = post(client, key, COST_URL, {"rows": [cost_row("CTIN-END", "202701", cost=1, confirmed=True), cost_row("CTIN-HLD", "202701", cost=1)]})
    assert r.json()["processed"] == 2 and r.json()["held"] == 0


def test_3_3_low_balance_alert_on_worsening_only(client, key, db, world):
    """# 06 3.3·7.5 7: 잔액 비율이 문턱(`CT_LOW_BAL_RATE` 10%) 미만으로, 또는 0 미만으로 나빠질 때 PM에게 `CT_LOW_BAL` 한 번. 좋아지는 쪽은 알리지 않는다.

    예산 1,000원: 집행 800 → 잔액 20%(정상). 950 → 5% 미만(알림 1). 1,200 → −20% 초과(알림 2). 600으로 되돌아옴(알림 없음). 다시 950 → 미만(알림 3)."""
    pm = world["pm"]

    def send(n, cost):
        with clock.freeze(NOW.replace(day=n)):
            return post(client, key, COST_URL, {"rows": [cost_row("CTIN-001", "202701", send=n, budget=1000, cost=cost)]})

    send(1, 800)
    assert alerts(db, "CT_LOW_BAL", pm) == []
    assert budget(db, world["pjt"]).low_bal_state == 0
    send(2, 950)
    got = alerts(db, "CT_LOW_BAL", pm)
    assert len(got) == 1 and budget(db, world["pjt"]).low_bal_state == 1
    assert "5.0%(문턱 미만)" in got[0].message and "CTIN-001" in got[0].message and "잔액 50원" in got[0].message
    send(3, 1200)
    got = alerts(db, "CT_LOW_BAL", pm)
    assert len(got) == 2 and budget(db, world["pjt"]).low_bal_state == 2 and "초과" in got[1].message and "-20.0%" in got[1].message
    send(4, 600)
    assert len(alerts(db, "CT_LOW_BAL", pm)) == 2 and budget(db, world["pjt"]).low_bal_state == 0
    send(5, 950)
    assert len(alerts(db, "CT_LOW_BAL", pm)) == 3
    send(6, 960)  # 같은 상태(미만)에서 값만 바뀌어도 다시 알리지 않는다
    assert len(alerts(db, "CT_LOW_BAL", pm)) == 3


def test_3_3_low_balance_uses_max_of_appro_and_cost_and_no_budget_is_over(client, key, db, world):
    """# 06 7.4·3.3: 잔액 = 예산 − max(품의 누계, 원가 누계). 품의만 많아도 잔액이 줄고, 예산 0인데 집행이 오면 초과(잔액 비율 없음)."""
    pm = world["pm"]
    with clock.freeze(NOW):
        post(client, key, COST_URL, {"rows": [cost_row("CTIN-001", "202701", "A-INSP", name="검사비", send=1, budget=150_000_000, appro=156_000_000, cost=0)]})
        post(client, key, COST_URL, {"rows": [cost_row("CTIN-001", "202701", "A-ETC", name="기타", send=1, budget=0, cost=10)]})
    got = alerts(db, "CT_LOW_BAL", pm)
    assert len(got) == 2
    assert any("검사비" in a.message and "-4.0%(초과)" in a.message and "-6,000,000원" in a.message for a in got)
    assert any("기타" in a.message and "-%(초과)" in a.message for a in got)


def test_7_4_balance_state_boundaries():
    """# 06 7.4·3.2: 잔액 비율이 문턱 **미만**이면 문턱 미만(정확히 10.0%는 정상), 잔액 < 0이면 초과, 예산 0이면 비율이 없다."""
    from pms.modules.rp.cost import balance_state

    assert balance_state(1000, 0, 0, 10) == (0, 1000, 100.0)
    assert balance_state(1000, 900, 0, 10)[0] == 0  # 잔액 100 = 10.0%
    assert balance_state(1000, 901, 0, 10)[0] == 1  # 9.9%
    assert balance_state(1000, 0, 1000, 10) == (1, 0, 0.0)  # 잔액 0은 초과가 아니라 문턱 미만
    assert balance_state(1000, 0, 1001, 10)[0] == 2
    assert balance_state(0, 0, 0, 10) == (0, 0, None)
    assert balance_state(0, 5, 0, 10) == (2, -5, None)


# ---------------------------------------------------------------- ERP가 실제로 보내는 모양 (`plant-erp` `co/interfaces/pms_budget.py`)

MAT = ("12", "직접재료비", 1, "3", "재료비")
ETC = ("0", "기타금액", 999999, "0", "기타금액")  # 예산구조에 없는 원가


def erp_body(pjt_no: str, ym: str, send: int, accts: list[tuple], *, confirmed: bool = False) -> dict:
    """ERP `build_payload`가 만드는 본문 그대로: 프로젝트 × 연월 한 건, 머리에 `ym`·`is_confirmed`·`sec_grade`·`data_origin`, 행에 그 달의 예산과목 전부.
    `accts`의 한 줄 = `((예산과목 키, 이름, 순서, 분류 키, 분류 이름), 예산, 차수, 품의 집행, 원가 집행)`."""
    rows = [{"pjt_no": pjt_no, "ym": ym, "acct_cd": a[0], "acct_name": a[1], "acct_sort_no": a[2], "group_cd": a[3], "group_name": a[4], "send_no": send,
             "budget_amt": budget, "budget_degree": degree, "appro_amt": appro, "cost_amt": cost, "is_confirmed": confirmed}
            for a, budget, degree, appro, cost in accts]
    return {"erp_pjt_no": pjt_no, "send_seq": send, "ym": ym, "is_confirmed": confirmed, "sec_grade": 3, "data_origin": 1, "rows": rows}


def test_7_5_erp_month_body_is_accepted_as_sent(client, key, db, world):
    """# 06 7.5·12절: ERP가 보내는 본문(머리의 추가 키 `ym`·`is_confirmed`·`sec_grade`·`data_origin`, 차수 `"2"`·null, 기타금액 과목 `"0"`)을 그대로 받는다.
    차수는 두 자리로 맞추고(`2` → `02`, 없으면 `00`), 연동 기록의 키는 ERP 대기열과 같은 `프로젝트번호:연월`이다."""
    from pms.modules.sy.models import IfLog

    body = erp_body("CTIN-001", "202612", 7, [(MAT, 1_800_000_000, "2", 0, 52_880_000), (ETC, 0, None, 0, 1_000)], confirmed=True)
    with clock.freeze(NOW):
        r = post(client, key, COST_URL, body)
    j = r.json()
    assert r.status_code == 200 and j["result"] == "ok" and j["processed"] == 2 and j["errors"] == [], r.text
    m = month(db, world["pjt"], "202612", "12")
    assert (m.cost_amt, m.budget_amt, m.budget_degree, m.is_confirmed, m.send_no) == (52_880_000, 1_800_000_000, "02", True, 7)
    e = month(db, world["pjt"], "202612", "0")
    assert (e.cost_amt, e.budget_amt, e.budget_degree) == (1_000, 0, "00")
    assert budget(db, world["pjt"], "12").budget_degree == "02"
    with db() as s:
        a = s.scalars(select(CtBudgetAcct).where(CtBudgetAcct.erp_acct_cd == "0")).one()
        assert (a.acct_name, a.group_cd, a.group_name, a.sort_no) == ("기타금액", "0", "기타금액", 999999)
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-07").order_by(IfLog.log_seq.desc())).first()
        assert log.if_key == "CTIN-001:202612"


def test_7_5_budget_degree_is_two_digits():
    """# 06 6.2절 `budget_degree` char(2): 숫자 차수는 앞을 0으로 채운다. 06-06이 글자로 견주므로 `2`가 `10`보다 크게 나오지 않게 한다."""
    from pms.modules.rp.cost import norm_degree

    assert [norm_degree(v) for v in ("2", 2, "02", 0, "0", None, "", "10", " 3 ", "R1")] == ["02", "02", "02", "00", "00", "00", "00", "10", "03", "R1"]
    assert max(norm_degree("2"), norm_degree("10")) == "10"


def test_7_5_9_account_missing_from_month_body_is_zeroed(client, key, db, world):
    """# 06 7.5 9: 머리에 `ym`이 있는 본문은 그 프로젝트·연월의 과목 전부다. 본문에 없는 그 달의 과목은 집행액·예산을 0으로 맞추고 순번을 올린다.
    다른 달·다른 프로젝트의 행은 그대로이고, 늦게 온 옛 본문은 0으로 맞춘 행을 되살리지 못하며, 과목이 다시 오면 그 값으로 덮어쓴다."""
    with db() as s:
        other = mkproj(s, "CTIN-OTH", pm=world["pm"]).pjt_seq
    with clock.freeze(NOW):
        post(client, key, COST_URL, erp_body("CTIN-001", "202611", 2, [(MAT, 1000, "1", 0, 10), (ETC, 0, None, 0, 7)], confirmed=True))
        post(client, key, COST_URL, erp_body("CTIN-OTH", "202612", 9, [(ETC, 0, None, 0, 33)]))
        post(client, key, COST_URL, erp_body("CTIN-001", "202612", 3, [(MAT, 1000, "1", 0, 100), (ETC, 0, None, 0, 500)]))
    assert budget(db, world["pjt"], "0").low_bal_state == 2  # 예산 없는 과목에 집행: 초과
    with clock.freeze(NOW.replace(day=19)):  # ERP에서 기타금액 500이 직접재료비로 옮겨져 그 달의 기타금액 행이 없어졌다
        r = post(client, key, COST_URL, erp_body("CTIN-001", "202612", 4, [(MAT, 1000, "1", 0, 600)]))
    j = r.json()
    assert j["processed"] == 1 and j["errors"] == [] and any("본문에 없는 예산과목 1건" in w for w in j["warnings"]), r.text
    e = month(db, world["pjt"], "202612", "0")
    assert (e.cost_amt, e.appro_amt, e.budget_amt, e.send_no, e.received_at) == (0, 0, 0, 4, NOW.replace(day=19))
    assert month(db, world["pjt"], "202612", "12").cost_amt == 600
    assert month(db, world["pjt"], "202611", "0").cost_amt == 7 and month(db, other, "202612", "0").cost_amt == 33  # 다른 달·다른 프로젝트
    assert budget(db, world["pjt"], "0").src_send_no == 4
    with clock.freeze(NOW.replace(day=20)):  # 옛 본문이 늦게 왔다
        r = post(client, key, COST_URL, erp_body("CTIN-001", "202612", 3, [(MAT, 1000, "1", 0, 100), (ETC, 0, None, 0, 500)]))
    assert [x["code"] for x in r.json()["errors"]] == ["stale_send_no", "stale_send_no"]
    assert month(db, world["pjt"], "202612", "0").cost_amt == 0 and month(db, world["pjt"], "202612", "12").cost_amt == 600
    with clock.freeze(NOW.replace(day=21)):
        post(client, key, COST_URL, erp_body("CTIN-001", "202612", 5, [(MAT, 1000, "1", 0, 600), (ETC, 0, None, 0, 50)]))
    assert month(db, world["pjt"], "202612", "0").cost_amt == 50


def test_7_5_9_zeroing_needs_month_head_and_a_clean_request(client, key, db, world):
    """# 06 7.5 9: 머리에 `ym`이 없는 본문(행마다 싣는 모양)과 처리하지 못한 행이 있는 본문에서는 0으로 맞추지 않는다(뒤쪽은 응답 `warnings`).
    빈 `rows`에 머리만 온 본문은 그 달의 과목이 모두 없어진 것이라 전부 0으로 맞추고, 머리의 확정 여부를 따른다."""
    with clock.freeze(NOW):
        post(client, key, COST_URL, erp_body("CTIN-001", "202612", 3, [(MAT, 1000, "1", 0, 100), (ETC, 0, None, 0, 500)]))
        post(client, key, COST_URL, {"erp_pjt_no": "CTIN-001", "send_seq": 4, "rows": [cost_row("CTIN-001", "202612", "12", send=4, cost=110)]})
    assert month(db, world["pjt"], "202612", "0").cost_amt == 500
    bad = erp_body("CTIN-001", "202612", 5, [(MAT, 1000, "1", 0, 1.5)])
    with clock.freeze(NOW):
        r = post(client, key, COST_URL, bad)
    assert any("0으로 맞추지 않았습니다" in w for w in r.json()["warnings"]), r.text
    assert month(db, world["pjt"], "202612", "0").cost_amt == 500
    with clock.freeze(NOW.replace(day=19)):
        r = post(client, key, COST_URL, erp_body("CTIN-001", "202612", 6, [], confirmed=True))
    assert r.status_code == 200 and r.json()["processed"] == 0 and r.json()["held"] == 0, r.text
    for cd in ("12", "0"):
        m = month(db, world["pjt"], "202612", cd)
        assert (m.cost_amt, m.budget_amt, m.send_no, m.is_confirmed, m.confirmed_at) == (0, 0, 6, True, NOW.replace(day=19))
    assert budget(db, world["pjt"], "12").budget_amt == 0
