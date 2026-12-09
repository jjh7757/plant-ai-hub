"""프로젝트예산대비실적현황 (ERP 06 5.26절, 7.9절, 8절)."""

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from erp.modules.pj.models import PjAuth, PjProject
from erp.modules.sy.models import SyUser

from .costkit import YM, budget, budget_acct, budget_actual, close_run, pjt_cost, project, system_ctx

P = "/api/v1/co/FrmWCOPjtBudgetActual"


def _q(c, **cond):
    r = c.post(f"{P}/query", json={"cond": {"yyyymm": YM, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _top(c, **cond):
    return _q(c, **cond)["sheet1"]


def _detail(c, pjt, **cond):
    r = c.post(f"{P}/query", json={"cond": {"yyyymm": YM, **cond}, "key": {"pjt_seq": pjt}, "from": "sheet1"})
    assert r.status_code == 200, r.text
    sh = r.json()["sheets"]
    assert set(sh) == {"detail"}
    return sh["detail"]


def _data(db, no="TC-26001"):
    """예산(확정 최종 차수 0차): 직접재료비 1,800 · 직접노무비 600 · 검사비 200 · 외주가공비 300. 새 차수(1차, 미확정)는 9,999.
    품의 단계 누계 / 원가 단계 누계: 재료 1,650 / 762 · 노무 0 / 300 · 검사 150 / 160 · 외주 300 / 100 · 구조 밖(0) 0 / 40."""
    with system_ctx(), db() as s:
        p, us = project(s, no)
        budget(s, p, 0, {"직접재료비": 1800, "직접노무비": 600, "검사비": 200, "외주가공비": 300})
        budget(s, p, 1, {"직접재료비": 9999}, confirmed=False)
        for name, ap, co in (("직접재료비", 1650, 762), ("직접노무비", 0, 300), ("검사비", 150, 160), ("외주가공비", 300, 100)):
            budget_actual(s, p, budget_acct(s, name), appro_cum=ap, cost_cum=co)
        budget_actual(s, p, 0, appro_cum=0, cost_cum=40)
        r = close_run(s)
        u1, u2 = us[0].unit_seq, us[1].unit_seq
        pjt_cost(s, r, p, u1, "재료비", "원재료비(제조)", "자재출고", 500, budget_acct_seq=budget_acct(s, "직접재료비"))
        pjt_cost(s, r, p, u2, "재료비", "원재료비(제조)", "자재출고", 262, budget_acct_seq=budget_acct(s, "직접재료비"))
        pjt_cost(s, r, p, u1, "노무비", "(제)급여(제조)", "코스트센터배부", 300, budget_acct_seq=budget_acct(s, "직접노무비"))
        pjt_cost(s, r, p, None, "경비", "(제)지급수수료(제조)", "직접전표", 160, budget_acct_seq=budget_acct(s, "검사비"))
        pjt_cost(s, r, p, u2, "경비", "(제)외주가공비(제조)", "직접전표", 100, budget_acct_seq=budget_acct(s, "외주가공비"))
        pjt_cost(s, r, p, u1, "경비", "(제)소모품비(제조)", "직접전표", 40)  # 예산구조에 없는 원가계정
        pjt_cost(s, None, p, u1, "재료비", "원재료비(제조)", "자재출고", 5000, prov=True, budget_acct_seq=budget_acct(s, "직접재료비"))
        return p.pjt_seq, u1, u2


def test_def(admin):  # 5.26 조회조건·위 시트·아래 시트
    d = admin.get(f"{P}/def").json()["def"]
    assert d["kind"] == "조회"
    assert [c["label"] for c in d["cond"]] == ["사업단위", "계획기간(시작)", "계획기간(끝)", "프로젝트유형", "프로젝트", "프로젝트번호", "프로젝트책임부서",
                                               "완료프로젝트", "기준연월", "집행단계", "호기별로보기"]
    c = {x["name"]: x for x in d["cond"]}
    assert c["yyyymm"]["required"] and c["stage"]["default"] == "both" and [o["label"] for o in c["stage"]["options"]] == ["둘 다", "품의", "원가"]
    top, low = d["sheets"]
    assert top["select_query"] and top["total_row"]
    assert [x["label"] for x in top["columns"] if not x.get("hidden")] == [
        "프로젝트유형", "프로젝트", "프로젝트번호", "계획시작일", "계획종료일", "프로젝트책임자", "프로젝트책임부서", "잠정여부",
        "재료비 예산금액", "재료비 실적금액", "경비 예산금액", "경비 실적금액", "기타금액 예산금액", "기타금액 실적금액", "합계 예산금액", "합계 실적금액"]
    assert [x["label"] for x in low["columns"] if not x.get("hidden")] == [
        "예산분류", "예산과목", "예산금액", "품의 단계 집행 누계", "품의 집행률", "원가 단계 집행 누계", "원가 집행률", "잔여예산"]
    assert [j["id"] for j in d["jumps"]] == ["to_project", "to_budget"]


def test_period_required(admin):
    assert admin.post(f"{P}/query", json={"cond": {}}).status_code == 422


def test_top_sheet_budget_vs_actual(admin, db):  # 5.26 위 시트: 재료비·경비·기타금액·합계의 예산금액/실적금액, 확정 최종 차수, 원가 단계
    pjt, u1, u2 = _data(db)
    sh = _top(admin, pjt_seq=pjt)
    (r,) = sh["rows"]
    assert (r["mat_budget"], r["mat_actual"]) == (1800, 762)
    assert (r["exp_budget"], r["exp_actual"]) == (200, 160)  # 새 차수(미확정, 9,999)는 안 쓴다
    assert (r["etc_budget"], r["etc_actual"]) == (600 + 300, 300 + 100 + 40)  # 노무비·외주비 분류와 구조 밖 원가계정(③)은 기타금액
    assert (r["tot_budget"], r["tot_actual"]) == (2900, 1362)
    assert r["pjt_no"] == "TC-26001" and r["type_name"] and r["provisional_nm"] == "확정"
    t = sh["total"]
    assert t["pjt_name"] == "합계" and (t["tot_budget"], t["tot_actual"]) == (2900, 1362)


def test_budget_uses_latest_confirmed_rev_and_zero_when_none(admin, db):  # 5.26 ②: 확정된 최종 차수만, 새 차수는 확정 전까지 앞 차수
    pjt, *_ = _data(db)
    with system_ctx(), db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt)).one()
        budget(s, p, 2, {"직접재료비": 2000}, confirmed=True)  # 새 차수 확정
        p2, _us = project(s, "TC-26002")
        budget(s, p2, 0, {"직접재료비": 123}, confirmed=False)  # 확정 전: 예산 0
        budget_actual(s, p2, budget_acct(s, "직접재료비"), cost_cum=50)
        pjt2 = p2.pjt_seq
    (r,) = _top(admin, pjt_seq=pjt)["rows"]
    assert (r["mat_budget"], r["tot_budget"]) == (2000, 2000)
    (r2,) = _top(admin, pjt_seq=pjt2)["rows"]
    assert (r2["tot_budget"], r2["mat_actual"]) == (0, 50)


def test_provisional_mark(admin, db):  # 5.26 ①: 결산 전 달(행이 없거나 확정값이 아닌 행)은 `잠정`
    pjt, *_ = _data(db)
    with system_ctx(), db() as s:
        p2, _ = project(s, "TC-26003")
        budget(s, p2, 0, {"직접재료비": 100})
        budget_actual(s, p2, budget_acct(s, "직접재료비"), cost_cum=10, final=False)
        p3, _ = project(s, "TC-26004")
        budget(s, p3, 0, {"직접재료비": 100})
    by = {r["pjt_no"]: r for r in _top(admin)["rows"]}
    assert by["TC-26001"]["provisional_nm"] == "확정" and by["TC-26003"]["provisional_nm"] == "잠정"
    assert by["TC-26004"]["provisional_nm"] == "잠정" and by["TC-26004"]["tot_actual"] == 0  # 그 달 행이 없다
    assert _top(admin, yyyymm="202611", pjt_seq=pjt)["rows"][0]["provisional_nm"] == "잠정"


def test_detail_both_stages(admin, db):  # 5.26 아래 시트: 예산, 품의·원가 집행 누계와 집행률, 잔여예산 = 예산 − 둘 중 큰 집행
    pjt, *_ = _data(db)
    d = _detail(admin, pjt)
    assert "columns" not in d or [c["name"] for c in d["columns"]] == [
        "budget_acct_seq", "class_nm", "budget_acct_nm", "budget_amt", "appro_cum", "appro_rate", "cost_cum", "cost_rate", "remain_amt"]
    by = {r["budget_acct_nm"]: r for r in d["rows"]}
    m = by["직접재료비"]
    assert (m["class_nm"], m["budget_amt"], m["appro_cum"], m["cost_cum"]) == ("재료비", 1800, 1650, 762)
    assert Decimal(str(m["appro_rate"])) == Decimal("91.67") and Decimal(str(m["cost_rate"])) == Decimal("42.33")  # 7.9절 예: 품의 91.7%, 원가 42.4% 꼴
    assert m["remain_amt"] == 1800 - 1650
    ins = by["검사비"]
    assert (ins["class_nm"], ins["remain_amt"]) == ("경비", 200 - 160)  # 원가 집행이 더 크면 그쪽
    etc = by["기타금액"]
    assert (etc["budget_amt"], etc["cost_cum"], etc["appro_rate"], etc["cost_rate"], etc["remain_amt"]) == (0, 40, None, None, -40)
    assert list(by) == ["직접재료비", "직접노무비", "검사비", "외주가공비", "기타금액"]  # 예산구조 순서, 기타금액은 끝
    t = d["total"]
    assert (t["budget_amt"], t["appro_cum"], t["cost_cum"]) == (2900, 2100, 1362)


def test_detail_stage_selects_columns(admin, db):  # 5.26 집행단계: 품의·원가·둘 다
    pjt, *_ = _data(db)
    cols = lambda d: [c["name"] for c in d["columns"]]  # noqa: E731
    assert cols(_detail(admin, pjt, stage="appro")) == ["budget_acct_seq", "class_nm", "budget_acct_nm", "budget_amt", "appro_cum", "appro_rate", "remain_amt"]
    assert cols(_detail(admin, pjt, stage="cost")) == ["budget_acct_seq", "class_nm", "budget_acct_nm", "budget_amt", "cost_cum", "cost_rate", "remain_amt"]
    assert "appro_cum" in cols(_detail(admin, pjt, stage="both")) and "cost_cum" in cols(_detail(admin, pjt, stage="both"))
    assert admin.post(f"{P}/query", json={"cond": {"yyyymm": YM, "stage": "x"}}).status_code == 422


def test_detail_by_unit(admin, db):  # 5.26 ☐호기별로보기: 원가 단계 집행을 호기별 열로(예산은 호기별로 두지 않는다)
    pjt, u1, u2 = _data(db)
    d = _detail(admin, pjt, by_unit=True)
    names = [c["name"] for c in d["columns"]]
    assert names[-1] == "remain_amt" and {f"unit_{u1}", f"unit_{u2}", "unit_0"} <= set(names)
    labels = {c["name"]: c["label"] for c in d["columns"]}
    assert labels["unit_0"] == "원가 (공통)" and labels[f"unit_{u1}"].endswith("1호기")
    by = {r["budget_acct_nm"]: r for r in d["rows"]}
    assert (by["직접재료비"][f"unit_{u1}"], by["직접재료비"][f"unit_{u2}"], by["직접재료비"]["unit_0"]) == (500, 262, 0)  # 잠정 집계 5,000은 뺀다
    assert by["검사비"]["unit_0"] == 160 and by["외주가공비"][f"unit_{u2}"] == 100 and by["기타금액"][f"unit_{u1}"] == 40
    for r in d["rows"]:  # 호기별 합 = 원가 단계 누계
        assert r[f"unit_{u1}"] + r[f"unit_{u2}"] + r["unit_0"] == r["cost_cum"], r["budget_acct_nm"]
    assert not any(n.startswith("unit_") for n in [c["name"] for c in _detail(admin, pjt, by_unit=True, stage="appro")["columns"]])  # 품의만이면 호기 열이 없다
    assert not any(n.startswith("unit_") for n in [c["name"] for c in _detail(admin, pjt)["columns"]])


def test_conditions(admin, db):  # 5.26 조회조건: 사업단위·계획기간·유형·프로젝트번호·책임부서·완료프로젝트
    pjt, *_ = _data(db)
    with system_ctx(), db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt)).one()
        p.plan_from, p.plan_to = date(2026, 6, 1), date(2027, 5, 31)
        from erp.modules.hr.models import HrEmp
        emp = s.scalars(select(HrEmp).where(HrEmp.dept_seq.is_not(None)).order_by(HrEmp.emp_no)).first()
        p.resp_emp_seq, p.resp_dept_seq = emp.emp_seq, emp.dept_seq
        bu, tp, dept, emp_no = p.biz_unit_seq, p.type_seq, emp.dept_seq, emp.emp_no
        p2, _u = project(s, "TC-26010", status="완료")
        budget(s, p2, 0, {"직접재료비": 10})
        pjt2 = p2.pjt_seq
    nos = lambda **c: [r["pjt_no"] for r in _top(admin, **c)["rows"]]  # noqa: E731
    assert nos(biz_unit_seq=bu, pjt_no="TC-2600") == ["TC-26001"]
    assert nos(type_seq=tp) == ["TC-26001"] and nos(resp_dept_seq=dept, pjt_seq=pjt) == ["TC-26001"]
    assert nos(plan_from="2027-05-01", pjt_no="TC-260") == ["TC-26001"] and nos(plan_from="2027-06-01", pjt_no="TC-260") == []  # 계획기간과 겹치는 프로젝트
    assert nos(plan_to="2026-05-31", pjt_no="TC-260") == []
    assert "TC-26010" not in nos(pjt_no="TC-260") and nos(pjt_no="TC-2601", include_done=True) == ["TC-26010"]  # ☐완료프로젝트
    r = _top(admin, pjt_seq=pjt)["rows"][0]
    assert r["resp_emp_seq"] and r["resp_emp_no"] == emp_no and r["resp_dept_nm"]


def test_unconfirmed_project_is_not_listed(admin, db):  # 작성 중 프로젝트는 확정 예산이 없어 나오지 않는다
    _data(db)
    with system_ctx(), db() as s:
        project(s, "TC-26020", status="작성")
    assert "TC-26020" not in [r["pjt_no"] for r in _top(admin, pjt_no="TC-260")["rows"]]


def test_project_data_authority(admin, db, make_user, login_as):  # 8절·02 8.3: 프로젝트 PM은 권한 있는 프로젝트만, 권한 없는 프로젝트는 403
    pjt, *_ = _data(db)
    with system_ctx(), db() as s:
        p2, _u = project(s, "TC-26030")
        budget(s, p2, 0, {"직접재료비": 10})
        pjt2 = p2.pjt_seq
    uid = make_user("pm26", ["프로젝트"])
    with db() as s:
        s.add(PjAuth(pjt_seq=pjt, emp_seq=s.get(SyUser, uid).emp_seq, grant_kind="수동"))
    c = login_as("pm26")
    assert c.get(f"{P}/def").json()["auth"]["can_read"] is True
    assert [r["pjt_no"] for r in _top(c, pjt_no="TC-260")["rows"]] == ["TC-26001"]
    assert c.post(f"{P}/query", json={"cond": {"yyyymm": YM, "pjt_seq": pjt2}}).status_code == 403
    assert c.post(f"{P}/query", json={"cond": {"yyyymm": YM}, "key": {"pjt_seq": pjt2}}).status_code == 403
    assert c.post(f"{P}/jump/to_budget", json={"rows": [{"pjt_seq": pjt2}]}).status_code == 403
    assert _detail(c, pjt)["rows"]


def test_permission_groups(make_user, login_as, db):  # 8절: 프로젝트(읽기), 원가(읽기). 그룹이 없으면 못 연다
    make_user("cost26", ["원가"])
    make_user("none26", [])
    a = login_as("cost26").get(f"{P}/def").json()
    assert a["auth"]["can_read"] is True and not a["auth"]["can_rw"]
    assert login_as("none26").get(f"{P}/def").status_code == 403


def test_jumps(admin, db):
    pjt, *_ = _data(db)
    r = admin.post(f"{P}/jump/to_project", json={"rows": [{"pjt_seq": pjt}]})
    assert r.json()["program_id"] == "FrmWPJProject" and r.json()["key"]["pjt_seq"] == pjt
    r = admin.post(f"{P}/jump/to_budget", json={"rows": [{"pjt_seq": pjt}]})
    assert r.json() == {"program_id": "FrmWPJBudget", "key": {"pjt_seq": pjt}}
    assert admin.post(f"{P}/jump/to_budget", json={"rows": []}).status_code == 422


def test_amounts_are_hidden_without_amount_permission(db, make_user, login_as):  # 8절: 금액 열은 그룹별세부권한 `금액`이 있어야 보인다
    from erp.modules.sy.models import SyGroupDetailAuth, SyProcMenu, SyUserGroup

    pjt, *_ = _data(db)
    uid = make_user("cost26b", ["원가"])
    with db() as s:
        s.add(PjAuth(pjt_seq=pjt, emp_seq=s.get(SyUser, uid).emp_seq, grant_kind="수동"))
        g =s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == "원가")).one()
        m = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_name == "[PJT] 실행예산/ISSUE")).one()
        s.get(SyGroupDetailAuth, (g.group_seq, m.proc_menu_seq)).can_amount = False
    c = login_as("cost26b")
    assert c.get(f"{P}/def").json()["auth"]["can_amount"] is False
    sh = _top(c, pjt_seq=pjt)
    (r,) = sh["rows"]
    assert r["pjt_no"] == "TC-26001" and r["mat_budget"] is None and r["tot_actual"] is None and sh["total"]["tot_budget"] is None
    d = _detail(c, pjt)
    assert all(x["budget_amt"] is None and x["cost_cum"] is None and x["cost_rate"] is None for x in d["rows"])
