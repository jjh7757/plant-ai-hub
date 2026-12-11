"""06 7.4 비용 계산과 `ct_pjt_summary`(04 `원가` 참고값). 4.7절 시연 사례(06-07 비용현황 표)의 숫자를 재현한다.

4.7절 표(D = 2027-01-18, 기간 2026-03 ~ 2027-01, 2026-12까지 확정, 2027-01 잠정)를 `ct_receive_cost`로 넣고 손으로 검산한다(원 단위).
값은 ERP가 달마다 보낸 IF-PMS-07 본문(`plant/docs/시연-자료-대조.md` 3.8절)이다: 2026-11까지는 직접재료비(품의 1,650,000,000)와 검사비(품의 150,000,000)뿐이고,
원가는 2026-11(원가 재시작월 이전의 누계 710,000,000)부터 있다.

| 과목 | 예산 | 품의 누계 | 원가 누계 | 원가 집행률 | 잔액 = 예산 − max(품의, 원가) | 잔액 비율 |
|---|---|---|---|---|---|---|
| 직접재료비 | 1,800,000,000 | 1,650,000,000 | 793,880,000 (= 710,000,000 + 52,880,000 + 31,000,000) | 44.1% | 150,000,000 | 8.3% |
| 검사비 | 150,000,000 | 156,000,000 (= 150,000,000 + 6,000,000) | 50,000,000 | 33.3% | −6,000,000 | −4.0% |
| 직접노무비 | 480,000,000 | 0 | 26,000,000 | 5.4% | 454,000,000 | 94.6% |
| 기타경비 | 100,000,000 | 0 | 7,000,000 | 7.0% | 93,000,000 | 93.0% |
| 여비교통비 | 100,000,000 | 0 | 1,200,000 | 1.2% | 98,800,000 | 98.8% |
| 나머지 5과목(간접재료비·간접노무비·운반비 각 100,000,000, 외주가공비 300,000,000, 외주용역비 50,000,000) | 650,000,000 | 0 | 0 | 0.0% | 650,000,000 | 100.0% |
| 합계 | 3,280,000,000 | 1,806,000,000 | 878,080,000 | 26.8% | 1,439,800,000 (= 150 + 454 + 98.8 + 93 − 6 + 650 백만) | |
"""

import pytest

from plant_common import clock

from pms.modules.rp import costcalc as cc
from pms.modules.rp import services as rp

from .rpkit import NOW, cost_row, join, mkproj

PJT = "CTCALC-001"
# (ERP 예산과목 키, 이름, 분류, 순서, 예산) — ERP 예산구조(`plant/docs/시연-자료-대조.md` 3.8절). 합계 3,280,000,000
ACCTS = [("2", "직접재료비", "재료비", 2, 1_800_000_000), ("3", "간접재료비", "재료비", 3, 100_000_000), ("5", "직접노무비", "노무비", 5, 480_000_000),
         ("6", "간접노무비", "노무비", 6, 100_000_000), ("8", "여비교통비", "경비", 8, 100_000_000), ("9", "운반비", "경비", 9, 100_000_000),
         ("10", "검사비", "경비", 10, 150_000_000), ("11", "기타경비", "경비", 11, 100_000_000), ("13", "외주가공비", "외주비", 13, 300_000_000),
         ("14", "외주용역비", "외주비", 14, 50_000_000)]
OTHERS = ["간접재료비", "간접노무비", "운반비", "외주가공비", "외주용역비"]  # 집행이 없는 5과목
# 그 달(당월)의 (품의 단계, 원가 단계). 적지 않은 과목은 (0, 0)이다. ERP가 보낸 본문의 값이다.
MONTHLY = {"202606": {"2": (1_236_480_000, 0)}, "202608": {"10": (150_000_000, 0)}, "202609": {"2": (70_750_000, 0)}, "202610": {"2": (113_300_000, 0)},
           "202611": {"2": (229_470_000, 710_000_000)},
           "202612": {"2": (0, 52_880_000), "5": (0, 26_000_000), "8": (0, 1_200_000), "10": (0, 50_000_000), "11": (0, 7_000_000)},
           "202701": {"2": (0, 31_000_000), "10": (6_000_000, 0)}}
SEND = {"202606": 4, "202608": 6, "202609": 7, "202610": 8, "202611": 9, "202612": 10, "202701": 11}  # 프로젝트마다 늘어나는 송신 순번(2026-03이 1)


def p1_rows(pjt: str = PJT) -> list[dict]:
    """4.7절 표를 만드는 IF-PMS-07 행: 집행이 있는 달(2026-06·08·09·10·11, 12 확정, 2027-01 잠정)마다 예산과목 10개를 한 줄씩. 차수는 `00`."""
    rows = []
    for ym, vals in MONTHLY.items():
        for acct, name, group, sort, budget in ACCTS:
            appro, cost = vals.get(acct, (0, 0))
            rows.append(cost_row(pjt, ym, acct, name=name, group=group, sort=sort, send=SEND[ym], budget=budget, degree="00", appro=appro, cost=cost,
                                 confirmed=ym != "202701"))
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
    assert m["bal_state_name"] == "미만" and m["budget_degree"] == "00" and (m["month_cost"], m["month_prov"]) == (31_000_000, True)
    i = rows["검사비"]
    assert (i["appro_cum"], i["cost_cum"], i["cost_rate"], i["balance"], i["bal_rate"], i["bal_state_name"]) == (156_000_000, 50_000_000, 33.3, -6_000_000, -4.0, "초과")
    assert i["month_appro"] == 6_000_000 and i["has_provisional"] is True  # 50÷150 = 33.33
    n = rows["직접노무비"]
    assert (n["appro_cum"], n["cost_cum"], n["cost_rate"], n["balance"], n["bal_rate"], n["bal_state_name"]) == (0, 26_000_000, 5.4, 454_000_000, 94.6, "정상")  # 26÷480 = 5.42
    e = rows["기타경비"]
    assert (e["cost_cum"], e["cost_rate"], e["balance"], e["bal_rate"]) == (7_000_000, 7.0, 93_000_000, 93.0)
    t = rows["여비교통비"]
    assert (t["cost_cum"], t["cost_rate"], t["balance"], t["bal_rate"]) == (1_200_000, 1.2, 98_800_000, 98.8)
    for name in OTHERS:
        o = rows[name]
        assert (o["appro_cum"], o["cost_cum"], o["cost_rate"], o["balance"], o["bal_rate"], o["bal_state_name"]) == (0, 0, 0.0, o["budget_amt"], 100.0, "정상")
    with db() as s:
        assert [a["sort_no"] for a in cc.account_rows(s, world["pjt"], "202701")] == [2, 3, 5, 6, 8, 9, 10, 11, 13, 14]  # 과목 순서(sort_no)대로


def test_7_4_project_totals_reproduce_the_4_7_cards(db, world):
    """# 06 7.4·4.7 요약 카드: 총 예산 3,280 백만 / 품의 1,806 / 원가 878.08 / 잔액 1,439.8(과목별 잔액의 합) / 집행률 26.8% / 잔액 10% 미만 2건(초과 포함)."""
    with db() as s, clock.freeze(NOW):
        accts = cc.account_rows(s, world["pjt"], "202701")
        t = cc.summarize(accts, cc.month_status(s, world["pjt"], None, "202701"))
        # 집행이 없는 5과목 합: 예산·잔액 650,000,000
        others = [a for a in accts if a["acct_name"] in OTHERS]
        assert (sum(a["budget_amt"] for a in others), sum(a["appro_cum"] for a in others), sum(a["cost_cum"] for a in others),
                sum(a["balance"] for a in others)) == (650_000_000, 0, 0, 650_000_000)
        assert len(accts) == 10
    assert (t["budget_total"], t["appro_cum"], t["cost_cum"], t["balance"]) == (3_280_000_000, 1_806_000_000, 878_080_000, 1_439_800_000)
    assert t["exec_cum"] == 878_080_000 and t["other_cum"] == 1_806_000_000 and t["exec_rate"] == 26.8  # 878.08÷3280 = 26.77
    assert (t["low_bal_cnt"], t["over_budget_cnt"]) == (2, 1)
    assert t["budget_total"] - t["cost_cum"] != t["balance"]  # 총 예산 − 총 집행 ≠ 총 잔액(7.4절: 과목별로 큰 쪽을 빼 더한다)
    assert (t["last_confirmed_ym"], t["has_provisional"], t["first_provisional_ym"]) == ("202612", True, "202701")
    with db() as s:  # 집행 기준을 품의 단계로 바꾸면 집행액과 다른 단계가 서로 바뀐다
        accts = cc.account_rows(s, world["pjt"], "202701")
        t2 = cc.summarize(accts, {}, cc.BASIS_APPRO)
    assert (t2["exec_cum"], t2["other_cum"], t2["exec_rate"]) == (1_806_000_000, 878_080_000, 55.1)  # 1806÷3280 = 55.06


def test_7_4_cutoff_month_and_provisional_flag(db, world):
    """# 06 7.4: 기준 연월까지의 누계. 2026-12까지 보면 직접재료비 원가 누계 762,880,000(ERP 06 7.9절 견본)이고 잠정 달이 없다."""
    with db() as s:
        rows = by_name(cc.account_rows(s, world["pjt"], "202612"))
        t = cc.summarize(list(rows.values()), cc.month_status(s, world["pjt"], None, "202612"))
    assert rows["직접재료비"]["cost_cum"] == 762_880_000 and rows["직접재료비"]["month_cost"] == 52_880_000 and rows["직접재료비"]["month_prov"] is False
    assert rows["직접재료비"]["balance"] == 150_000_000 and rows["검사비"]["appro_cum"] == 150_000_000 and rows["검사비"]["balance"] == 0  # 품의가 예산을 다 채웠다
    assert rows["검사비"]["bal_state_name"] == "미만"  # 잔액 0 = 0% < 10%
    assert t["has_provisional"] is False and t["last_confirmed_ym"] == "202612" and t["over_budget_cnt"] == 0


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
    assert t["over_budget_cnt"] == 2 and t["low_bal_cnt"] == 3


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
        3_280_000_000, 1_806_000_000, 878_080_000, 1_439_800_000, 55.1, 26.8)  # 품의 집행률 = 1,806 ÷ 3,280 = 55.06, 원가 집행률 = 26.77
    assert (ok["last_confirmed_ym"], ok["has_provisional"], ok["low_bal_cnt"], ok["over_budget_cnt"]) == ("202612", True, 2, 1)
    assert pmo["forbidden"] is False and pmo["ym"] == "202612" and pmo["has_provisional"] is False and pmo["cost_cum"] == 847_080_000  # 878.08 − 31 백만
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
    # 원가 월 집행액: 11월 710,000,000(원가 재시작월 이전의 누계), 12월 52,880,000 + 26,000,000 + 1,200,000 + 50,000,000 + 7,000,000 = 137,080,000, 1월 31,000,000
    assert [m["amt"] for m in ser] == [0, 710_000_000, 137_080_000, 31_000_000, 0]
    assert [m["cum_amt"] for m in ser] == [0, 710_000_000, 847_080_000, 878_080_000, 878_080_000]
    assert [m["is_provisional"] for m in ser] == [False, False, False, True, False] and [m["received"] for m in ser] == [True, True, True, True, False]  # 10월도 받았다(집행 0)
    # 품의 기준, 기간이 12월부터: 11월까지의 품의(1,236.48 + 150 + 70.75 + 113.3 + 229.47 = 1,800 백만)가 누적의 시작값
    assert [m["amt"] for m in appro] == [0, 6_000_000] and [m["cum_amt"] for m in appro] == [1_800_000_000, 1_806_000_000]


def test_7_4_account_month_matrix_is_limited_to_12_months(db, world):
    """# 06 5.2 탭 `월별` 표: 행 = 예산과목, 열 = 연월(최근 12개월), 칸 = 그 달 집행액(집행 기준), 맨 오른쪽 합계."""
    with db() as s:
        months, rows, prov = cc.account_month_matrix(s, world["pjt"], "202501", "202701", cc.BASIS_COST)
    assert months[0] == "202602" and months[-1] == "202701" and len(months) == 12
    assert prov == {"202606": False, "202608": False, "202609": False, "202610": False, "202611": False, "202612": False, "202701": True}
    dm = {r["acct_name"]: r for r in rows}["직접재료비"]
    assert (dm["m_202611"], dm["m_202612"], dm["m_202701"], dm["m_202610"], dm["sum"]) == (710_000_000, 52_880_000, 31_000_000, 0, 793_880_000)


def test_7_4_basis_is_validated():
    from plant_common.errors import Invalid

    assert cc.check_basis(None) == "원가 단계" and cc.check_basis("품의 단계") == "품의 단계"
    with pytest.raises(Invalid):
        cc.check_basis("예산 단계")
    assert cc.add_months("202601", -1) == "202512" and cc.ym_range("202611", "202702") == ["202611", "202612", "202701", "202702"]
