"""06-06 비용 관리, 06-07 비용현황 (06 5.2절, 7.4·7.12절, 8.1·8.2절): 정의·조회조건·건수 배지·가림(`CT_VIEW`)·규칙(403·409·422). 숫자는 4.7절 견본(`test_cost_calc`)이다."""

import pytest

from plant_common import clock
from plant_common.codes import code

from pms.modules.rp import services as rp

from .rpkit import NOW, cost_row, join, mkproj
from .test_cost_calc import p1_rows

L = "/api/v1/pms/rp"
P6, P7 = f"{L}/06-06", f"{L}/06-07"
NO1, NO2, NO3 = "CTSCR-001", "CTSCR-002", "CTSCR-003"
RID = "33333333-3333-3333-3333-333333333333"


def q(c, base, cond=None, **kw):
    return c.post(f"{base}/query", json={"cond": cond or {}, **kw})


def rows(r, sheet="sheet1"):
    assert r.status_code == 200, r.text
    return r.json()["sheets"][sheet]["rows"]


@pytest.fixture()
def world(db, make_user, make_dept):
    dept, other_dept = make_dept("CSDEPT", "비용부서"), make_dept("CSOTH", "다른부서")
    u = dict(pm=make_user("csm", ["PM"]), pmo=make_user("cspmo", ["PMO"]), dev=make_user("csdev", ["GENERAL"]), out=make_user("csout", ["GENERAL"]),
             exec=make_user("csexec", ["EXEC"]), pm2=make_user("csm2", ["PM"]), admin=make_user("csadm", ["SYSADMIN"]), dept=dept, other_dept=other_dept)
    with db() as s, clock.freeze(NOW):
        p1 = mkproj(s, NO1, pm=u["pm"], name="청솔복합 2단계 HRSG 제작", resp_dept_seq=dept)
        join(s, p1, u["dev"], "팀원")
        join(s, p1, u["pm2"], "팀원")  # 다른 PM이 이 프로젝트에서는 팀원이다: 보이지만 비용은 못 본다
        p2 = mkproj(s, NO2, pm=u["pm2"], name="종료된 프로젝트", status="종료", mgmt="종료", resp_dept_seq=other_dept)
        p3 = mkproj(s, NO3, pm=u["pm"], name="비밀 프로젝트", grade="대외비", resp_dept_seq=dept)
        assert rp.ct_receive_cost(s, body={"erp_pjt_no": NO1, "rows": p1_rows(NO1)}, if_request_id=RID)["errors"] == []
        rp.ct_receive_cost(s, body={"rows": [cost_row(NO2, "202612", "A-X", name="기타", send=1, budget=1000, cost=500, confirmed=True)]}, if_request_id=RID)
        rp.ct_receive_cost(s, body={"rows": [cost_row(NO3, "202701", "A-Y", name="기타", send=1, budget=1000, cost=100)]}, if_request_id=RID)
        u.update(p1=p1.pjt_seq, p2=p2.pjt_seq, p3=p3.pjt_seq)
    return u


def mine(rs, *nos):
    return [r for r in rs if r["pjt_no"] in nos]


# ---------------------------------------------------------------- 06-06 비용 관리


def test_5_2_def_06_06_names_conditions_badges_and_columns(world, login_as):
    """# 06 5.2·8.1: 화면 이름·메뉴코드 `PRJ05`·조회조건·건수 배지·열 이름은 설계서 글자 그대로다. 입력 칸과 저장 버튼이 없다."""
    d = login_as("csm").get(f"{P6}/def").json()["def"]
    assert (d["name"], d["kind"], d["menu_cd"], d["buttons"]) == ("비용 관리", "조회", "PRJ05", ["query"])
    assert [f["label"] for f in d["cond"] if not f.get("hidden")] == ["사업부", "부서", "조직 기준", "프로젝트 상태", "기간", "기간", "집행 기준"]
    assert [b["label"] for b in d["badges"]] == ["전체", "잔액 10% 미만", "예산 초과", "잠정 포함"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "프로젝트", "프로젝트번호", "PM", "부서", "상태", "총 예산", "차수", "품의 단계 누계", "원가 단계 누계", "잔액", "집행률", "진척률", "잔액 경고", "확정", "잠정", "최근 수신"]
    assert [f["label"] for f in d["head"]["fields"]][:7] == ["총 예산", "총 집행액", "다른 단계 누계", "다른 단계", "총 잔액", "전체 집행률", "잔액 10% 미만 건수"]
    assert {f["name"]: f.get("default") for f in d["cond"] if f.get("default")} == {"org_basis": "현재 조직", "status": "진행 중", "basis": "원가 단계"}


def test_8_1_menu_prj05_is_for_exec_pmo_pm_only(world, login_as):
    """# 06 8.1: `PRJ05`는 EXEC·PMO·PM. 일반(팀원)과 시스템 관리자(원가를 보지 않는다)는 화면을 열 수 없다(403)."""
    for who in ("csdev", "csout", "csadm"):
        assert q(login_as(who), P6).status_code == 403, who
    for who in ("csm", "cspmo", "csexec"):
        assert q(login_as(who), P6).status_code == 200, who


def test_5_2_list_reproduces_the_4_7_numbers_for_pm(world, login_as):
    """# 06 5.2·7.4·4.7: PM에게는 자기가 PM인 프로젝트만(참여 범위) 나오고 4.7절 숫자(총 예산 3,280 백만, 품의 1,806, 원가 878.08, 잔액 1,439.8, 집행률 26.8%)가 같다."""
    c = login_as("csm")
    r = q(c, P6, {"ym_from": "202611", "ym_to": "202701"})
    rs = rows(r)
    assert {x["pjt_no"] for x in rs} == {NO1, NO3}  # 팀원으로만 든 프로젝트는 없다. P2(종료)는 상태 조건이 `진행 중`이라 빠진다(그리고 PM이 아니다)
    p1 = mine(rs, NO1)[0]
    assert (p1["pjt_name"], p1["pm_name"], p1["status"], p1["dept_name"]) == ("청솔복합 2단계 HRSG 제작", "csm님", "시작전", "비용부서")
    assert (p1["budget_amt"], p1["appro_cum"], p1["cost_cum"], p1["balance"], p1["exec_rate"]) == (3_280_000_000, 1_806_000_000, 878_080_000, 1_439_800_000, 26.8)
    assert (p1["degree_text"], p1["low_cnt"], p1["over_cnt"], p1["warn_text"]) == ("차수 00", 2, 1, "미만 1 · 초과 1")
    assert (p1["confirm_text"], p1["has_provisional"], p1["last_confirmed_ym"]) == ("2026-12 확정 잠정", True, "202612") and p1["rate"] is None
    assert p1["last_recv_at"] is not None and "pjt_seq" in p1
    j = r.json()
    assert j["badges"] == {"all": 2, "low": 1, "over": 1, "prov": 2}  # P3(대외비)의 잠정 1월 100원 포함: 예산 1,000에 집행 100이라 정상
    # 카드는 조회한 프로젝트의 합(P3 포함)
    assert j["head"]["total_budget"] == 3_280_001_000 and j["head"]["total_exec"] == 878_080_100 and j["head"]["total_other"] == 1_806_000_000
    assert (j["head"]["other_label"], j["head"]["basis"], j["head"]["low_bal_cnt"]) == ("품의 단계", "원가 단계", 1)
    assert j["head"]["notice"] == "비용은 ERP에서 받은 값입니다. 예산과 집행은 ERP에서 입력합니다."
    assert j["sheets"]["sheet1"]["total"]["balance"] == 1_439_800_000 + 900 and j["sheets"]["sheet1"]["total"]["pjt_name"] == "합계"
    assert [(m["ym"], m["amt"], m["cum_amt"], m["is_provisional"]) for m in j["sheets"]["by_month"]["rows"]] == [
        ("202611", 710_000_000, 710_000_000, False), ("202612", 137_080_000, 847_080_000, False), ("202701", 31_000_100, 878_080_100, True)]
    assert {x["pjt_name"]: (x["budget_amt"], x["appro_cum"], x["cost_cum"]) for x in j["sheets"]["by_project"]["rows"]}["청솔복합 2단계 HRSG 제작"] == (
        3_280_000_000, 1_806_000_000, 878_080_000)


def test_8_2_projects_without_ct_view_are_left_out_of_rows_and_sums(world, login_as):
    """# 06 5.2·7.12·8.2: 프로젝트마다 `CT_VIEW`가 참인 것만 나온다. 팀원 역할뿐인 다른 PM에게는 P1이 보여도 비용 행·카드 숫자·차트에 들지 않는다(이름도 내보내지 않는다)."""
    r = q(login_as("csm2"), P6, {"ym_to": "202701", "status": "전체"})
    rs = rows(r)
    assert {x["pjt_no"] for x in rs} == {NO2}  # 자기가 PM인 종료 프로젝트만
    j = r.json()
    assert j["head"]["total_budget"] == 1000 and "청솔복합" not in str(j)
    assert [x["pjt_no"] for x in rows(q(login_as("csm2"), P6, {"status": "진행 중"}))] == []  # 종료 프로젝트는 `진행 중` 조건에서 빠진다


def test_7_12_scope_pmo_and_exec_see_all_but_still_by_ct_view(world, login_as):
    """# 06 7.12·8.2: 전사 범위(PMO·임원)는 팀이 아니어도 전 프로젝트의 비용을 본다(대외비 포함). 통제기술은 팀원이 아니면 보이지 않는다."""
    for who in ("cspmo", "csexec"):
        rs = rows(q(login_as(who), P6, {"ym_to": "202701", "status": "전체"}))
        assert {NO1, NO2, NO3} <= {x["pjt_no"] for x in rs}, who


def test_5_2_conditions_status_dept_basis_period_and_badges(world, login_as, db):
    """# 06 5.2: 프로젝트 상태(`진행 중` 기본 / `전체`), 부서(책임부서, 하위 포함), 집행 기준, 기간, 건수 배지가 덮는 조건 `warn`."""
    pmo = login_as("cspmo")
    base = {"ym_from": "202611", "ym_to": "202701"}
    assert NO2 not in {x["pjt_no"] for x in rows(q(pmo, P6, base))} and NO2 in {x["pjt_no"] for x in rows(q(pmo, P6, {**base, "status": "전체"}))}
    only_dept = rows(q(pmo, P6, {**base, "status": "전체", "dept_seq": world["dept"]}))
    assert {NO1, NO3} <= {x["pjt_no"] for x in only_dept} and NO2 not in {x["pjt_no"] for x in only_dept}
    # 집행 기준을 품의 단계로: 총 집행액과 다른 단계가 서로 바뀐다
    j = q(pmo, P6, {**base, "basis": "품의 단계", "dept_seq": world["dept"]}).json()
    assert (j["head"]["basis"], j["head"]["other_label"]) == ("품의 단계", "원가 단계") and j["head"]["total_exec"] == 1_806_000_000
    assert [m["amt"] for m in j["sheets"]["by_month"]["rows"]] == [229_470_000, 0, 6_000_000]  # 11월 품의, 12월 없음, 1월 추가 품의
    # 건수 배지: 누르면 `warn` 조건이 덮여 그 프로젝트만 나온다
    low = rows(q(pmo, P6, {**base, "dept_seq": world["dept"], "warn": "low"}))
    assert [x["pjt_no"] for x in low] == [NO1]
    assert [x["pjt_no"] for x in rows(q(pmo, P6, {**base, "dept_seq": world["dept"], "warn": "over"}))] == [NO1]
    assert {x["pjt_no"] for x in rows(q(pmo, P6, {**base, "dept_seq": world["dept"], "warn": "prov"}))} == {NO1, NO3}
    assert rows(q(pmo, P6, {"ym_from": "202611", "ym_to": "202612", "dept_seq": world["dept"], "warn": "prov"})) == []  # 기간에 잠정 달이 없다
    badges = q(pmo, P6, {**base, "dept_seq": world["dept"], "warn": "low"}).json()["badges"]
    assert badges == {"all": 2, "low": 1, "over": 1, "prov": 2}  # 건수는 `warn`을 뺀 조건에 맞는 전체
    d = pmo.get(f"{P6}/def").json()["def"]
    assert {b["id"]: b["cond"] for b in d["badges"]} == {"all": {"warn": ""}, "low": {"warn": "low"}, "over": {"warn": "over"}, "prov": {"warn": "prov"}}


def test_5_2_422_for_bad_range_basis_status_and_badge(world, login_as):
    """# 06 5.2: 기간의 시작이 끝보다 늦거나 집행 기준·상태·배지 값이 틀리면 422."""
    c = login_as("csm")
    for cond in ({"ym_from": "202702", "ym_to": "202701"}, {"basis": "예산 단계"}, {"status": "아무거나"}, {"warn": "xx"}):
        r = q(c, P6, cond)
        assert r.status_code == 422, (cond, r.text)


def test_5_2_default_period_is_this_year_january_to_this_month(world, login_as):
    """# 06 5.2: 기간 기본값은 올해 1월 ~ 이번 달."""
    today = clock.today()
    j = q(login_as("csm"), P6).json()
    assert (j["head"]["ym_from"], j["head"]["ym_to"]) == (f"{today.year}01", today.strftime("%Y%m"))


def test_5_2_jump_opens_06_07_for_the_project(world, login_as):
    """# 06 5.2: 행을 누르면 그 프로젝트의 06-07 비용현황(조회 화면 `cond`)."""
    c = login_as("csm")
    r = c.post(f"{P6}/jump/open", json={"rows": [{"pjt_seq": world["p1"]}]})
    assert r.status_code == 200 and r.json() == {"program_id": "06-07", "cond": {"pjt_seq": world["p1"]}}
    assert c.post(f"{P6}/jump/open", json={"rows": []}).status_code == 422


def test_5_0_excel_download_goes_through_check_for_secret_projects(world, login_as):
    """# 06 5.0·01 7.4: 엑셀은 PMS 공통 검사를 거친다. 등급 `사내` 행만이면 내려받고, 대외비 프로젝트 행이 있으면 사유를 요구한다(409 `reason_required`)."""
    c = login_as("cspmo")
    ok = c.get(f"{P6}/excel", params={"ym_to": "202701", "dept_seq": world["other_dept"], "status": "전체"})
    assert ok.status_code == 200 and "spreadsheetml" in ok.headers["content-type"]
    secret = c.get(f"{P6}/excel", params={"ym_to": "202701", "dept_seq": world["dept"]})
    assert secret.status_code == 409 and secret.json()["code"] == "reason_required"
    assert c.get(f"{P6}/excel", params={"ym_to": "202701", "dept_seq": world["dept"], "_reason": "분기 비용 점검 보고 준비"}).status_code == 200


def test_5_2_no_save_no_delete_no_actions(world, login_as):
    """# 06 5.2 규칙 1·개요 1.4: 입력 칸과 저장 버튼이 없다. 저장·삭제를 불러도 거절한다(PMS는 예산·집행을 입력받지 않는다)."""
    c = login_as("csm")
    assert c.post(f"{P6}/save", json={"head": None, "sheets": {}}).status_code == 403
    assert c.post(f"{P7}/save", json={"head": None, "sheets": {}}).status_code == 403


# ---------------------------------------------------------------- 06-07 비용현황


def test_5_2_def_06_07(world, login_as):
    """# 06 5.2·8.1: 06-07 이름·메뉴코드 `PIN07`·필수 프로젝트 조건·탭 `예산과목별`/`월별`."""
    d = login_as("csm").get(f"{P7}/def").json()["def"]
    assert (d["name"], d["menu_cd"]) == ("비용현황", "PIN07")
    assert [(f["name"], f["label"], f.get("required", False)) for f in d["cond"]] == [("pjt_seq", "프로젝트", True), ("ym_from", "기간", False), ("ym_to", "기간", False),
                                                                                       ("basis", "집행 기준", False)]
    assert [t["label"] for t in d["tabs"]] == ["예산과목별", "월별"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "예산분류", "예산과목", "예산", "차수", "품의 단계 누계", "품의 집행률", "원가 단계 누계", "원가 집행률", "잔액", "잔액 비율", "잔액 상태", "이번 달", "잠정"]


def test_8_2_06_07_is_closed_without_ct_view_and_for_outsiders(world, login_as):
    """# 06 5.2·8.2: `CT_VIEW`가 거짓이면 403과 `비용현황은 PM·PMO와 전사 조회 권한이 있는 사람만 봅니다`(숫자를 그리지 않는다). 못 보는 프로젝트는 403(01 7.2절)."""
    r = q(login_as("csdev"), P7, {"pjt_seq": world["p1"]})  # 팀원
    assert r.status_code == 403 and r.json()["message"] == "비용현황은 PM·PMO와 전사 조회 권한이 있는 사람만 봅니다"
    assert "3280000000" not in r.text
    assert q(login_as("csm2"), P7, {"pjt_seq": world["p1"]}).status_code == 403  # 다른 프로젝트의 PM이어도 이 프로젝트에서는 팀원
    r = q(login_as("csout"), P7, {"pjt_seq": world["p1"]})  # 팀도 아니고 범위도 아니다
    assert r.status_code == 403
    assert q(login_as("csm"), P7, {"pjt_seq": world["p1"]}).status_code == 200
    assert q(login_as("cspmo"), P7, {"pjt_seq": world["p1"]}).status_code == 200  # 전사 범위
    assert q(login_as("csm"), P7).status_code == 422  # 프로젝트 조건 필수(틀이 거절한다)


def test_5_2_06_07_accounts_tab_groups_subtotals_and_states(world, login_as):
    """# 06 5.2 탭 `예산과목별`: 분류마다 소계 줄, 분류의 순서는 그 분류의 가장 작은 과목 순서, 과목은 `sort_no` 순. 잔액이 문턱 미만이면 `미만`, 0 미만이면 `초과`. 합계 줄은 4.7절 숫자."""
    c = login_as("csm")
    r = q(c, P7, {"pjt_seq": world["p1"], "ym_from": "202611", "ym_to": "202701"})
    rs = rows(r, "accts")
    assert [(x["row_kind"], x["group_name"], x["acct_name"]) for x in rs] == [
        ("group", "재료비", "소계"), ("acct", "재료비", "직접재료비"), ("acct", "재료비", "간접재료비"),
        ("group", "노무비", "소계"), ("acct", "노무비", "직접노무비"), ("acct", "노무비", "간접노무비"),
        ("group", "경비", "소계"), ("acct", "경비", "여비교통비"), ("acct", "경비", "운반비"), ("acct", "경비", "검사비"), ("acct", "경비", "기타경비"),
        ("group", "외주비", "소계"), ("acct", "외주비", "외주가공비"), ("acct", "외주비", "외주용역비")]
    by = {x["acct_name"]: x for x in rs if x["row_kind"] == "acct"}
    assert (by["직접재료비"]["budget_amt"], by["직접재료비"]["appro_cum"], by["직접재료비"]["cost_cum"], by["직접재료비"]["cost_rate"], by["직접재료비"]["balance"],
            by["직접재료비"]["bal_rate"], by["직접재료비"]["bal_text"], by["직접재료비"]["month_amt"], by["직접재료비"]["month_prov"]) == (
        1_800_000_000, 1_650_000_000, 793_880_000, 44.1, 150_000_000, 8.3, "미만", 31_000_000, True)
    assert (by["검사비"]["balance"], by["검사비"]["bal_rate"], by["검사비"]["bal_text"], by["검사비"]["degree_text"]) == (-6_000_000, -4.0, "초과", "차수 00")
    assert (by["직접노무비"]["bal_text"], by["직접노무비"]["bal_rate"]) == ("", 94.6)
    sub = next(x for x in rs if x["row_kind"] == "group" and x["group_name"] == "경비")
    assert (sub["budget_amt"], sub["cost_cum"], sub["balance"]) == (100_000_000 * 3 + 150_000_000, 1_200_000 + 50_000_000 + 7_000_000, 98_800_000 + 100_000_000 - 6_000_000 + 93_000_000)
    tot = r.json()["sheets"]["accts"]["total"]
    assert (tot["acct_name"], tot["budget_amt"], tot["appro_cum"], tot["cost_cum"], tot["balance"], tot["cost_rate"]) == ("합계", 3_280_000_000, 1_806_000_000, 878_080_000,
                                                                                                                  1_439_800_000, 26.8)
    h = r.json()["head"]
    assert (h["budget_total"], h["exec_total"], h["other_total"], h["balance_total"], h["exec_rate"], h["low_bal_cnt"], h["over_budget_cnt"]) == (
        3_280_000_000, 878_080_000, 1_806_000_000, 1_439_800_000, 26.8, 2, 1)  # 잔액 10% 미만 건수는 과목 수(초과 포함)
    assert h["last_confirmed_ym"] == "202612" and h["has_provisional"] is True and h["no_cost"] is False and h["empty_message"] is None
    assert h["confirm_text"].startswith("최근 수신 ") and h["confirm_text"].endswith(" · 2026-12까지 확정") and h["pjt_nm"] == "청솔복합 2단계 HRSG 제작"


def test_5_2_06_07_months_tab_chart_and_table(world, login_as):
    """# 06 5.2 탭 `월별`: 차트(월 집행액 막대 + 누적 선 + 예산 가로선, 잠정 달은 빗금)와 표(행 = 예산과목, 열 = 연월 최근 12개월, 열 머리에 확정/잠정, 맨 오른쪽 합계). 받은 적 없는 달은 0."""
    r = q(login_as("csm"), P7, {"pjt_seq": world["p1"], "ym_from": "202610", "ym_to": "202702"})
    j = r.json()
    chart = j["sheets"]["month_chart"]["rows"]
    assert [(m["ym"], m["ym_text"], m["amt"], m["cum_amt"], m["budget_total"], m["is_provisional"]) for m in chart] == [
        ("202610", "2026-10", 0, 0, 3_280_000_000, False), ("202611", "2026-11", 710_000_000, 710_000_000, 3_280_000_000, False),
        ("202612", "2026-12", 137_080_000, 847_080_000, 3_280_000_000, False), ("202701", "2027-01", 31_000_000, 878_080_000, 3_280_000_000, True),
        ("202702", "2027-02", 0, 878_080_000, 3_280_000_000, False)]
    table = j["sheets"]["month_table"]
    labels = {c["name"]: c["label"] for c in table["columns"]}
    assert labels["m_202702"] == "2027-02" and labels["m_202611"] == "2026-11 확정" and labels["m_202701"] == "2027-01 잠정"  # 받은 적 없는 달은 표시 없음(10월은 집행 0이어도 받았다)
    assert [c["name"] for c in table["columns"]][-1] == "sum" and len([c for c in table["columns"] if c["name"].startswith("m_")]) == 5
    dm = next(x for x in table["rows"] if x["acct_name"] == "직접재료비")
    assert (dm["m_202610"], dm["m_202611"], dm["m_202612"], dm["m_202701"], dm["m_202702"], dm["sum"]) == (0, 710_000_000, 52_880_000, 31_000_000, 0, 793_880_000)
    appro = q(login_as("csm"), P7, {"pjt_seq": world["p1"], "ym_from": "202611", "ym_to": "202701", "basis": "품의 단계"}).json()
    assert [m["amt"] for m in appro["sheets"]["month_chart"]["rows"]] == [229_470_000, 0, 6_000_000]
    assert appro["head"]["exec_total"] == 1_806_000_000 and appro["head"]["other_label"] == "원가 단계"


def test_5_2_06_07_empty_project_and_default_period(world, login_as, db):
    """# 06 5.2 규칙 2: 프로젝트에 비용 행이 하나도 없으면 안내 문구. 기간 기본값은 프로젝트 계획시작 달 ~ 이번 달(아직 시작하지 않은 프로젝트는 이번 달 하나)."""
    with db() as s:
        p = mkproj(s, "CTSCR-EMPTY", pm=world["pm"], name="비용 없는 프로젝트")
        pj = p.pjt_seq
    j = q(login_as("csm"), P7, {"pjt_seq": pj}).json()
    assert j["head"]["no_cost"] is True and j["head"]["empty_message"] == "ERP에서 받은 비용이 없습니다. 실행예산이 확정되면 다음 날부터 보입니다."
    this = clock.today().strftime("%Y%m")
    assert j["head"]["ym_from"] == min("202703", this) and j["head"]["ym_to"] == this  # mkproj의 계획시작 2027-03-02. 이번 달이 더 이르면 이번 달
    assert j["sheets"]["accts"]["rows"] == [] and j["head"]["budget_total"] == 0 and j["head"]["exec_rate"] is None


def test_5_2_06_07_422_for_bad_range(world, login_as):
    """# 06 5.2: 기간의 시작이 끝보다 늦으면 422."""
    assert q(login_as("csm"), P7, {"pjt_seq": world["p1"], "ym_from": "202702", "ym_to": "202701"}).status_code == 422
    assert q(login_as("csm"), P7, {"pjt_seq": world["p1"], "basis": "예산"}).status_code == 422
