"""06 7.4 비용 계산과 `ct_pjt_summary`(04 `원가` 참고값). 4.7절 시연 사례(06-07 비용현황 표)의 숫자를 재현한다.

4.7절 표(D = 2027-01-18, 기간 2026-03 ~ 2027-01, 2026-12까지 확정, 2027-01 잠정)를 `ct_receive_cost`로 넣고 손으로 검산한다(원 단위).

| 과목 | 예산 | 품의 누계 | 원가 누계 | 원가 집행률 | 잔액 = 예산 − max(품의, 원가) | 잔액 비율 |
|---|---|---|---|---|---|---|
| 직접재료비 | 1,800,000,000 | 1,650,000,000 | 793,880,000 (= 710,000,000 + 52,880,000 + 31,000,000) | 44.1% | 150,000,000 | 8.3% |
| 외주가공비 | 420,000,000 | 395,000,000 | 214,000,000 | 51.0% | 25,000,000 | 6.0% |
| 검사비 | 150,000,000 | 156,000,000 (= 150,000,000 + 6,000,000) | 98,000,000 (= 48,000,000 + 50,000,000) | 65.3% | −6,000,000 | −4.0% |
| 직접노무비 | 480,000,000 | 0 | 286,000,000 (= 260,000,000 + 26,000,000) | 59.6% | 194,000,000 | 40.4% |
| 나머지 6과목 | 550,000,000 | 120,000,000 | 168,000,000 | 30.5% | 382,000,000 (= 550,000,000 − 168,000,000) | — |
| 합계 | 3,400,000,000 | 2,321,000,000 | 1,559,880,000 | 45.9% | 745,000,000 (= 150 + 25 − 6 + 194 + 382 백만) | |
"""

import pytest

from plant_common import clock

from pms.modules.rp import costcalc as cc
from pms.modules.rp import services as rp

from .rpkit import NOW, cost_row, join, mkproj

PJT = "CTCALC-001"
OTHERS = [("A-IND-MAT", "간접재료비", "재료비", 2), ("A-IND-LAB", "간접노무비", "노무비", 4), ("A-TRIP", "여비교통비", "경비", 5),
          ("A-FREIGHT", "운반비", "경비", 6), ("A-ETC", "기타경비", "경비", 8), ("A-SVC", "외주용역비", "외주비", 10)]


def p1_rows(pjt: str = PJT) -> list[dict]:
    """4.7절 표를 만드는 IF-PMS-07 행: 2026-11·12 확정, 2027-01 잠정(과목마다 한 줄씩)."""
    def r(ym, acct, name, group, sort, budget, appro, cost, conf, send):
        return cost_row(pjt, ym, acct, name=name, group=group, sort=sort, send=send, budget=budget, degree="02", appro=appro, cost=cost, confirmed=conf)

    rows = []
    spec = [  # (키, 이름, 분류, 순서, 예산, {연월: (품의, 원가)})
        ("A-DMAT", "직접재료비", "재료비", 1, 1_800_000_000, {"202611": (1_650_000_000, 710_000_000), "202612": (0, 52_880_000), "202701": (0, 31_000_000)}),
        ("A-DLAB", "직접노무비", "노무비", 3, 480_000_000, {"202611": (0, 260_000_000), "202612": (0, 26_000_000), "202701": (0, 0)}),
        ("A-INSP", "검사비", "경비", 7, 150_000_000, {"202611": (150_000_000, 48_000_000), "202612": (0, 50_000_000), "202701": (6_000_000, 0)}),
        ("A-OUT", "외주가공비", "외주비", 9, 420_000_000, {"202611": (395_000_000, 214_000_000), "202612": (0, 0), "202701": (0, 0)}),
    ]
    for acct, name, group, sort, budget, by_ym in spec:
        for ym, (appro, cost) in by_ym.items():
            rows.append(r(ym, acct, name, group, sort, budget, appro, cost, ym != "202701", {"202611": 1, "202612": 2, "202701": 3}[ym]))
    for acct, name, group, sort in OTHERS:  # 나머지 6과목: 예산 100,000,000 ×5 + 50,000,000, 품의 20,000,000 ×6, 원가 28,000,000 ×6
        budget = 50_000_000 if acct == "A-SVC" else 100_000_000
        for ym, (appro, cost) in {"202611": (20_000_000, 28_000_000), "202612": (0, 0), "202701": (0, 0)}.items():
            rows.append(r(ym, acct, name, group, sort, budget, appro, cost, ym != "202701", {"202611": 1, "202612": 2, "202701": 3}[ym]))
    return rows


@pytest.fixture()
def world(db, make_user):
    u = dict(pm=make_user("cc_pm", ["PM"]), pmo=make_user("cc_pmo", ["PMO"]), dev=make_user("cc_dev", ["GENERAL"]), out=make_user("cc_out", ["GENERAL"]),
             exec=make_user("cc_exec", ["EXEC"]))
    with db() as s, clock.freeze(NOW):
        p = mkproj(s, PJT, pm=u["pm"], name="청솔복합 2단계 HRSG 제작")
        join(s, p, u["dev"], "팀원")
        res = rp.ct_receive_cost(s, body={"erp_pjt_no": PJT, "rows": p1_rows()}, if_request_id="11111111-1111-1111-1111-111111111111")
        assert res["result"] == "ok" and res["processed"] == len(p1_rows()) and res["errors"] == []
        u["pjt"] = p.pjt_seq
    return u


def by_name(rows):
    return {r["acct_name"]: r for r in rows}


def test_7_4_account_rows_reproduce_the_4_7_table(db, world):
    """# 06 7.4·4.7: 예산·품의 누계·원가 누계·집행률·잔액(= 예산 − max(품의, 원가))·잔액 비율. 소수 첫째 자리 %."""
    with db() as s, clock.freeze(NOW):
        rows = by_name(cc.account_rows(s, world["pjt"], "202701"))
    m = rows["직접재료비"]
    assert (m["budget_amt"], m["appro_cum"], m["cost_cum"]) == (1_800_000_000, 1_650_000_000, 793_880_000)
    assert (m["cost_rate"], m["appro_rate"], m["balance"], m["bal_rate"]) == (44.1, 91.7, 150_000_000, 8.3)  # 793.88÷1800 = 44.10, 1650÷1800 = 91.67, 150÷1800 = 8.33
    assert m["bal_state_name"] == "미만" and m["budget_degree"] == "02" and (m["month_cost"], m["month_prov"]) == (31_000_000, True)
    o = rows["외주가공비"]
    assert (o["cost_cum"], o["cost_rate"], o["balance"], o["bal_rate"], o["bal_state_name"]) == (214_000_000, 51.0, 25_000_000, 6.0, "미만")  # 214÷420 = 50.95 → 51.0, 25÷420 = 5.95 → 6.0
    i = rows["검사비"]
    assert (i["appro_cum"], i["cost_cum"], i["cost_rate"], i["balance"], i["bal_rate"], i["bal_state_name"]) == (156_000_000, 98_000_000, 65.3, -6_000_000, -4.0, "초과")
    assert i["month_appro"] == 6_000_000 and i["has_provisional"] is True
    n = rows["직접노무비"]
    assert (n["appro_cum"], n["cost_cum"], n["cost_rate"], n["balance"], n["bal_rate"], n["bal_state_name"]) == (0, 286_000_000, 59.6, 194_000_000, 40.4, "정상")
    with db() as s:
        assert [a["sort_no"] for a in cc.account_rows(s, world["pjt"], "202701")] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]  # 과목 순서(sort_no)대로


def test_7_4_project_totals_reproduce_the_4_7_cards(db, world):
    """# 06 7.4·4.7 요약 카드: 총 예산 3,400 백만 / 품의 2,321 / 원가 1,559.88 / 잔액 745(과목별 잔액의 합) / 집행률 45.9% / 잔액 10% 미만 3건(초과 포함)."""
    with db() as s, clock.freeze(NOW):
        accts = cc.account_rows(s, world["pjt"], "202701")
        t = cc.summarize(accts, cc.month_status(s, world["pjt"], None, "202701"))
        # 나머지 6과목 합: 예산 550,000,000 / 품의 120,000,000 / 원가 168,000,000 / 잔액 382,000,000
        others = [a for a in accts if a["acct_name"] in {n for _, n, _, _ in OTHERS}]
        assert (sum(a["budget_amt"] for a in others), sum(a["appro_cum"] for a in others), sum(a["cost_cum"] for a in others),
                sum(a["balance"] for a in others)) == (550_000_000, 120_000_000, 168_000_000, 382_000_000)
        assert len(accts) == 10
    assert (t["budget_total"], t["appro_cum"], t["cost_cum"], t["balance"]) == (3_400_000_000, 2_321_000_000, 1_559_880_000, 745_000_000)
    assert t["exec_cum"] == 1_559_880_000 and t["other_cum"] == 2_321_000_000 and t["exec_rate"] == 45.9  # 1559.88÷3400 = 45.88
    assert (t["low_bal_cnt"], t["over_budget_cnt"]) == (3, 1)
    assert t["budget_total"] - t["cost_cum"] != t["balance"]  # 총 예산 − 총 집행 ≠ 총 잔액(7.4절: 과목별로 큰 쪽을 빼 더한다)
    assert (t["last_confirmed_ym"], t["has_provisional"], t["first_provisional_ym"]) == ("202612", True, "202701")
    with db() as s:  # 집행 기준을 품의 단계로 바꾸면 집행액과 다른 단계가 서로 바뀐다
        accts = cc.account_rows(s, world["pjt"], "202701")
        t2 = cc.summarize(accts, {}, cc.BASIS_APPRO)
    assert (t2["exec_cum"], t2["other_cum"], t2["exec_rate"]) == (2_321_000_000, 1_559_880_000, 68.3)  # 2321÷3400 = 68.26


def test_7_4_cutoff_month_and_provisional_flag(db, world):
    """# 06 7.4: 기준 연월까지의 누계. 2026-12까지 보면 직접재료비 원가 누계 762,880,000(ERP 06 7.9절 견본)이고 잠정 달이 없다."""
    with db() as s:
        rows = by_name(cc.account_rows(s, world["pjt"], "202612"))
        t = cc.summarize(list(rows.values()), cc.month_status(s, world["pjt"], None, "202612"))
    assert rows["직접재료비"]["cost_cum"] == 762_880_000 and rows["직접재료비"]["month_cost"] == 52_880_000 and rows["직접재료비"]["month_prov"] is False
    assert rows["직접재료비"]["balance"] == 150_000_000 and rows["검사비"]["appro_cum"] == 150_000_000 and rows["검사비"]["balance"] == 0  # 품의가 예산을 다 채웠다
    assert rows["검사비"]["bal_state_name"] == "미만"  # 잔액 0 = 0% < 10%
    assert t["has_provisional"] is False and t["last_confirmed_ym"] == "202612"


def test_7_4_no_budget_account_is_over_budget_without_rate(db, world):
    """# 06 7.4 "예산이 없는 과목": 예산 0인데 집행이 오면 `예산 없음`, 잔액 비율 칸을 비우고 예산 초과로 센다."""
    from pms.modules.rp.services import ct_receive_cost

    with db() as s, clock.freeze(NOW):
        ct_receive_cost(s, body={"rows": [cost_row(PJT, "202701", "A-NEW", name="신규 과목", group="경비", sort=11, send=4, budget=0, cost=5_000)]},
                        if_request_id="22222222-2222-2222-2222-222222222222")
        rows = by_name(cc.account_rows(s, world["pjt"], "202701"))
        t = cc.summarize(list(rows.values()), {})
    n = rows["신규 과목"]
    assert (n["no_budget"], n["bal_rate"], n["balance"], n["bal_state_name"], n["cost_rate"]) == (True, None, -5_000, "초과", None)
    assert t["over_budget_cnt"] == 2 and t["low_bal_cnt"] == 4


def test_7_4_ct_pjt_summary_gives_numbers_only_to_ct_view(db, world):
    """# 06 7.4·8.2·9.3 `ct_pjt_summary`: `CT_VIEW`(PM·PMO 역할, 전사 범위)가 아니면 `forbidden`이고 숫자는 모두 None(개수는 0). 모든 키가 늘 있다."""
    keys = {"forbidden", "reason", "pjt_seq", "ym", "budget_total", "appro_cum", "cost_cum", "appro_rate", "cost_rate", "balance", "last_confirmed_ym",
            "has_provisional", "low_bal_cnt", "over_budget_cnt"}
    with db() as s, clock.freeze(NOW):
        ok = rp.ct_pjt_summary(s, pjt_seq=world["pjt"], viewer_user_seq=world["pm"])
        pmo = rp.ct_pjt_summary(s, pjt_seq=world["pjt"], ym="202612", viewer_user_seq=world["pmo"])
        boss = rp.ct_pjt_summary(s, pjt_seq=world["pjt"], viewer_user_seq=world["exec"])
        member = rp.ct_pjt_summary(s, pjt_seq=world["pjt"], viewer_user_seq=world["dev"])
        stranger = rp.ct_pjt_summary(s, pjt_seq=world["pjt"], viewer_user_seq=world["out"])
        nobody = rp.ct_pjt_summary(s, pjt_seq=world["pjt"], viewer_user_seq=0)
    assert set(ok) == keys and ok["forbidden"] is False and ok["reason"] is None and ok["ym"] == "202701"
    assert (ok["budget_total"], ok["appro_cum"], ok["cost_cum"], ok["balance"], ok["appro_rate"], ok["cost_rate"]) == (
        3_400_000_000, 2_321_000_000, 1_559_880_000, 745_000_000, 68.3, 45.9)  # 품의 집행률 = 2,321 ÷ 3,400 = 68.26, 원가 집행률 = 45.88
    assert (ok["last_confirmed_ym"], ok["has_provisional"], ok["low_bal_cnt"], ok["over_budget_cnt"]) == ("202612", True, 3, 1)
    assert pmo["forbidden"] is False and pmo["ym"] == "202612" and pmo["has_provisional"] is False and pmo["cost_cum"] == 1_528_880_000  # 1,559.88 − 31 백만
    assert boss["forbidden"] is False  # 전사 범위(임원)
    for no in (member, stranger, nobody):
        assert set(no) == keys and no["forbidden"] is True and no["reason"] == "forbidden"
        assert all(no[k] is None for k in ("budget_total", "appro_cum", "cost_cum", "appro_rate", "cost_rate", "balance", "last_confirmed_ym"))
        assert (no["has_provisional"], no["low_bal_cnt"], no["over_budget_cnt"]) == (False, 0, 0)


def test_7_4_ct_pjt_summary_for_project_without_cost(db, world):
    """# 06 7.4: 받은 비용이 없는 프로젝트는 예산 0·누계 0·비율 None(0으로 나누지 않는다)."""
    with db() as s, clock.freeze(NOW):
        p = mkproj(s, "CTCALC-EMPTY", pm=world["pm"])
        got = rp.ct_pjt_summary(s, pjt_seq=p.pjt_seq, viewer_user_seq=world["pm"])
    assert got["forbidden"] is False and (got["budget_total"], got["cost_cum"], got["balance"]) == (0, 0, 0)
    assert got["appro_rate"] is None and got["cost_rate"] is None and got["last_confirmed_ym"] is None and got["has_provisional"] is False


def test_7_4_month_series_and_provisional_months(db, world):
    """# 06 7.4 "월 집행액"·"잠정"·5.2 규칙 2: 달마다 월 집행액과 누적(기간 앞의 집행이 시작값), 잠정 달 표시, 받은 적 없는 달은 0."""
    with db() as s:
        ser = cc.month_series(s, [world["pjt"]], "202610", "202702", cc.BASIS_COST)
        appro = cc.month_series(s, [world["pjt"]], "202612", "202701", cc.BASIS_APPRO)
    assert [m["ym"] for m in ser] == ["202610", "202611", "202612", "202701", "202702"]
    # 원가 월 집행액: 11월 710,000,000 + 260,000,000 + 48,000,000 + 214,000,000 + 6 × 28,000,000 = 1,400,000,000, 12월 52,880,000 + 26,000,000 + 50,000,000 = 128,880,000, 1월 31,000,000
    assert [m["amt"] for m in ser] == [0, 1_400_000_000, 128_880_000, 31_000_000, 0]
    assert [m["cum_amt"] for m in ser] == [0, 1_400_000_000, 1_528_880_000, 1_559_880_000, 1_559_880_000]
    assert [m["is_provisional"] for m in ser] == [False, False, False, True, False] and [m["received"] for m in ser] == [False, True, True, True, False]
    # 품의 기준, 기간이 12월부터: 11월까지의 품의(1,650 + 150 + 395 + 120 = 2,315 백만)가 누적의 시작값
    assert [m["amt"] for m in appro] == [0, 6_000_000] and [m["cum_amt"] for m in appro] == [2_315_000_000, 2_321_000_000]


def test_7_4_account_month_matrix_is_limited_to_12_months(db, world):
    """# 06 5.2 탭 `월별` 표: 행 = 예산과목, 열 = 연월(최근 12개월), 칸 = 그 달 집행액(집행 기준), 맨 오른쪽 합계."""
    with db() as s:
        months, rows, prov = cc.account_month_matrix(s, world["pjt"], "202501", "202701", cc.BASIS_COST)
    assert months[0] == "202602" and months[-1] == "202701" and len(months) == 12
    assert prov == {"202611": False, "202612": False, "202701": True}
    dm = {r["acct_name"]: r for r in rows}["직접재료비"]
    assert (dm["m_202611"], dm["m_202612"], dm["m_202701"], dm["m_202610"], dm["sum"]) == (710_000_000, 52_880_000, 31_000_000, 0, 793_880_000)


def test_7_4_basis_is_validated():
    from plant_common.errors import Invalid

    assert cc.check_basis(None) == "원가 단계" and cc.check_basis("품의 단계") == "품의 단계"
    with pytest.raises(Invalid):
        cc.check_basis("예산 단계")
    assert cc.add_months("202601", -1) == "202512" and cc.ym_range("202611", "202702") == ["202611", "202612", "202701", "202702"]
