"""06-06 비용 관리 (설계서 06 5.2절, 7.4·7.12절, 8.1·8.2절) — 여러 프로젝트의 예산과 집행을 모아 본다. 메뉴 `PRJ05`(EXEC·PMO·PM. 시스템 관리자는 없다).

- 비용은 ERP에서 받은 값이다. 이 화면에는 입력 칸과 저장 버튼이 없다(개요 1.4절).
- 목록은 01 `visible_projects`(`list_projects(user=)`)로 한 번에 거르고, 프로젝트마다 `can(…, "CT_VIEW")`가 참인 것만 남긴다(PM·PMO와 전사 범위. 7.12절).
  카드·차트 숫자도 남은 프로젝트의 것만 센다.
- 조회조건: 사업부, 부서(책임부서·하위 포함), 조직 기준(`현재 조직` 기본), 프로젝트 상태(`진행 중` 기본 = 시작전·진행중·지연 / `전체`),
  기간(`ym_from`~`ym_to`, 기본 올해 1월 ~ 이번 달), 집행 기준(`원가 단계` 기본 / `품의 단계`). 조직 기준 `당시 조직`은 기간 끝 달의 말일(오늘을 넘지 않는다)의
  부서 경로로 책임부서가 걸리는지 보고(01 `dept_rollup`), `현재 조직`은 후속 부서를 따라간 현재 경로로 본다.
- 건수 배지: `전체` · `잔액 10% 미만`(과목이 하나라도 문턱 미만인 프로젝트, 초과 포함) · `예산 초과`(잔액 < 0인 과목이 있는 프로젝트) ·
  `잠정 포함`(조회 기간에 잠정 달이 있는 프로젝트). 배지를 누르면 조회조건 `warn`(`low`·`over`·`prov`)이 덮여 다시 조회된다. 건수는 `warn`을 뺀 조건에 맞는 프로젝트 전체를 센다.

## 응답 `{head, sheets, badges}`

| 자리 | 뜻 |
|---|---|
| `head` | 요약 카드 다섯: `total_budget`(총 예산)·`total_exec`(총 집행액, 집행 기준 누계 합)·`total_other`·`other_label`(아래 줄의 다른 단계 누계와 그 이름)·`total_balance`(총 잔액: 과목별 `예산 − max(품의, 원가)`의 합)·`exec_rate`(총 집행액 ÷ 총 예산, %)·`low_bal_cnt`(잔액 10% 미만 프로젝트 수). `notice`(안내 문구)·`basis`·`ym_from`·`ym_to` |
| `sheet1` 목록 | 프로젝트마다 한 줄: `pjt_seq`·`pjt_no`·`pjt_name`·`pm_name`·`dept_name`·`status`·`budget_amt`·`budget_degree`(+`degree_text` `차수 02`)·`appro_cum`·`cost_cum`·`balance`·`exec_rate`·`rate`(실적 진척률, 03 `wk_project_delay`)·`low_cnt`·`over_cnt`(+`warn_text`)·`last_confirmed_ym`(+`confirm_text` `2026-12 확정`)·`has_provisional`(+`prov_text`)·`last_recv_at`. 행을 두 번 누르면 06-07 |
| `by_project` 차트 | `프로젝트별 예산 vs 집행`: 프로젝트마다 `pjt_seq`·`pjt_name`·`budget_amt`·`appro_cum`·`cost_cum` |
| `by_month` 차트 | `월별 집행 추이`: 달마다 `ym`·`ym_text`·`amt`(집행 기준 월 집행액)·`cum_amt`(누적)·`is_provisional`(잠정인 달은 빗금) |
"""

from __future__ import annotations

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.screen import F, Head, Jump, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ....screenbase import Badge, PmsScreen
from .. import costcalc as cc
from ..uikit import BASIS_OPTIONS, COST_NOTICE, check_ym_range, month_end, org_basis_cond

IN_PROGRESS = ("시작전", "진행중", "지연")
WARN_OPTIONS = [{"value": "low", "label": "잔액 10% 미만"}, {"value": "over", "label": "예산 초과"}, {"value": "prov", "label": "잠정 포함"}]
STATUS_OPTIONS = [{"value": "진행 중", "label": "진행 중"}, {"value": "전체", "label": "전체"}]

LIST_COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("pjt_name", "프로젝트", readonly=True, width=220), F("pjt_no", "프로젝트번호", readonly=True, width=120),
    F("pm_name", "PM", readonly=True, width=80), F("dept_name", "부서", readonly=True, width=120),
    F("status", "상태", readonly=True, width=70),
    F("budget_amt", "총 예산", "amount", readonly=True, width=120), F("degree_text", "차수", readonly=True, width=60),
    F("appro_cum", "품의 단계 누계", "amount", readonly=True, width=120), F("cost_cum", "원가 단계 누계", "amount", readonly=True, width=120),
    F("balance", "잔액", "amount", readonly=True, width=120), F("exec_rate", "집행률", "rate", readonly=True, width=70),
    F("rate", "진척률", "rate", readonly=True, width=70),
    F("warn_text", "잔액 경고", readonly=True, width=110), F("low_cnt", "미만 과목", "int", hidden=True), F("over_cnt", "초과 과목", "int", hidden=True),
    F("confirm_text", "확정", readonly=True, width=100), F("has_provisional", "잠정", "check", readonly=True, width=50),
    F("last_recv_at", "최근 수신", "datetime", readonly=True, width=140),
]
PROJECT_CHART_COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True), F("pjt_name", "프로젝트", readonly=True), F("budget_amt", "예산", "amount", readonly=True),
    F("appro_cum", "품의 단계", "amount", readonly=True), F("cost_cum", "원가 단계", "amount", readonly=True),
]
MONTH_CHART_COLS = [
    F("ym", "연월", "yyyymm", readonly=True), F("ym_text", "연월", readonly=True), F("amt", "월 집행액", "amount", readonly=True),
    F("cum_amt", "누적 집행", "amount", readonly=True), F("is_provisional", "잠정", "check", readonly=True),
]
CARDS = [
    F("total_budget", "총 예산", "amount", readonly=True), F("total_exec", "총 집행액", "amount", readonly=True),
    F("total_other", "다른 단계 누계", "amount", readonly=True), F("other_label", "다른 단계", readonly=True),
    F("total_balance", "총 잔액", "amount", readonly=True), F("exec_rate", "전체 집행률", "rate", readonly=True),
    F("low_bal_cnt", "잔액 10% 미만 건수", "int", readonly=True),
    F("notice", "안내", readonly=True), F("basis", "집행 기준", readonly=True), F("ym_from", "시작 연월", "yyyymm", readonly=True),
    F("ym_to", "끝 연월", "yyyymm", readonly=True),
]


def project_rows(ctx: ScreenContext, cond: dict) -> dict:
    """조건에 맞고 `CT_VIEW`가 참인 프로젝트의 줄·합계·차트 자료. 06-06이 쓴다(테스트도 부른다)."""
    from ...pj import services as pj
    from ...sy.access import can
    from ...sy.models import SyBizUnit
    from ...sy.org import dept_rollup
    from ...wk import services as wk

    s, uid = ctx.session, ctx.user.user_seq
    today = clock.today()
    basis = cc.check_basis(cond.get("basis"))
    ym_to = cond.get("ym_to") or cc.this_ym()
    ym_from = cond.get("ym_from") or f"{today.year}01"
    check_ym_range(ym_from, ym_to)
    status = (cond.get("status") or "진행 중").strip()
    if status not in ("진행 중", "전체"):
        raise Invalid(f"프로젝트 상태는 진행 중이나 전체여야 합니다: {status}")
    biz_cd = None
    if cond.get("biz_unit_seq"):
        bu = s.get(SyBizUnit, int(cond["biz_unit_seq"]))
        if bu is None:
            raise Invalid("사업부를 찾을 수 없습니다.")
        biz_cd = bu.biz_unit_cd
    org = "당시 조직" if (cond.get("org_basis") or "현재 조직").startswith("당시") else "현재 조직"
    on = min(month_end(ym_to), today)
    thr = cc.threshold(s)
    items = []
    for p in pj.list_projects(s, user=uid, biz_unit_cd=biz_cd):
        if status == "진행 중" and p["status"] not in IN_PROGRESS:
            continue
        if cond.get("dept_seq") and (p["resp_dept_seq"] is None
                                     or int(cond["dept_seq"]) not in {n.dept_seq for n in dept_rollup(s, p["resp_dept_seq"], org, on)}):
            continue
        if not can(s, uid, p["pjt_seq"], "CT_VIEW"):  # 7.12절: 권한이 없는 프로젝트는 이름도 숫자도 내보내지 않는다
            continue
        accts = cc.account_rows(s, p["pjt_seq"], ym_to, thr=thr)
        months = cc.month_status(s, p["pjt_seq"], None, ym_to)
        t = cc.summarize(accts, months, basis)
        prov_in_period = any(prov for ym, prov in months.items() if ym >= ym_from)
        items.append({"p": p, "t": t, "prov": prov_in_period, "degree": max((a["budget_degree"] for a in accts), default=None)})
    received = cc.last_received(s, [i["p"]["pjt_seq"] for i in items])
    rows = []
    for i in items:
        p, t = i["p"], i["t"]
        rate = wk.wk_project_delay_get(s, pjt_seq=p["pjt_seq"]).get("rate")
        warn = [f"미만 {t['low_bal_cnt'] - t['over_budget_cnt']}" if t["low_bal_cnt"] - t["over_budget_cnt"] else "",
                f"초과 {t['over_budget_cnt']}" if t["over_budget_cnt"] else ""]
        rows.append({"pjt_seq": p["pjt_seq"], "pjt_no": p["erp_pjt_no"], "pjt_name": p["pjt_name"], "pm_name": p["pm_name"],
                     "resp_dept_seq": p["resp_dept_seq"], "status": p["status"], "budget_amt": t["budget_total"],
                     "budget_degree": i["degree"], "degree_text": f"차수 {i['degree']}" if i["degree"] else "", "appro_cum": t["appro_cum"],
                     "cost_cum": t["cost_cum"], "balance": t["balance"], "exec_rate": t["exec_rate"], "rate": rate,
                     "low_cnt": t["low_bal_cnt"], "over_cnt": t["over_budget_cnt"], "warn_text": " · ".join(w for w in warn if w),
                     "last_confirmed_ym": t["last_confirmed_ym"],
                     "confirm_text": (f"{cc.ym_text(t['last_confirmed_ym'])} 확정" if t["last_confirmed_ym"] else "") + (" 잠정" if i["prov"] else ""),
                     "has_provisional": i["prov"], "last_recv_at": received.get(p["pjt_seq"]), "exec_cum": t["exec_cum"], "other_cum": t["other_cum"]})
    return {"rows": rows, "basis": basis, "ym_from": ym_from, "ym_to": ym_to}


@screen("06-06")
class CostManageScreen(PmsScreen):
    module = "rp"
    menu_cd = "PRJ05"
    in_menu = True
    name = "비용 관리"
    kind = "조회"
    buttons = ["query"]
    badges = [Badge("all", "전체", {"warn": ""}), Badge("low", "잔액 10% 미만", {"warn": "low"}), Badge("over", "예산 초과", {"warn": "over"}),
              Badge("prov", "잠정 포함", {"warn": "prov"})]
    cond = [F("biz_unit_seq", "사업부", "help", help="biz_unit"), F("dept_seq", "부서", "help", help="dept"), org_basis_cond(),
            F("status", "프로젝트 상태", "select", options=STATUS_OPTIONS, default="진행 중"),
            F("ym_from", "기간", "yyyymm"), F("ym_to", "기간", "yyyymm"),
            F("basis", "집행 기준", "select", options=BASIS_OPTIONS, default="원가 단계"),
            F("warn", "건수 배지", "select", options=WARN_OPTIONS, hidden=True)]
    head = Head(key=[], fields=CARDS)
    jumps = [Jump(id="open", label="비용현황", target="06-07", from_="sheet1")]
    sheets = [
        Sheet(id="sheet1", label="프로젝트", key=["pjt_seq"], columns=LIST_COLS, editable=False, row_add=False, row_delete=False, total_row=True,
              dblclick_jump="open"),
        Sheet(id="by_project", label="프로젝트별 예산 vs 집행", key=["pjt_seq"], columns=PROJECT_CHART_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="by_month", label="월별 집행 추이", key=["ym"], columns=MONTH_CHART_COLS, editable=False, row_add=False, row_delete=False),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        res = project_rows(ctx, cond)
        rows, basis = res["rows"], res["basis"]
        badges = {"all": len(rows), "low": sum(1 for r in rows if r["low_cnt"]), "over": sum(1 for r in rows if r["over_cnt"]),
                  "prov": sum(1 for r in rows if r["has_provisional"])}
        warn = cond.get("warn")
        if warn:
            keep = {"low": lambda r: r["low_cnt"] > 0, "over": lambda r: r["over_cnt"] > 0, "prov": lambda r: r["has_provisional"]}.get(warn)
            if keep is None:
                raise Invalid(f"건수 배지 조건을 알 수 없습니다: {warn}")
            rows = [r for r in rows if keep(r)]
        pjts = [r["pjt_seq"] for r in rows]
        budget = sum(r["budget_amt"] for r in rows)
        ex, ot = sum(r["exec_cum"] for r in rows), sum(r["other_cum"] for r in rows)
        total = {"pjt_name": "합계", "budget_amt": budget, "appro_cum": sum(r["appro_cum"] for r in rows), "cost_cum": sum(r["cost_cum"] for r in rows),
                 "balance": sum(r["balance"] for r in rows), "exec_rate": cc._rate(ex, budget)}
        head = {"total_budget": budget, "total_exec": ex, "total_other": ot,
                "other_label": cc.BASIS_APPRO if basis == cc.BASIS_COST else cc.BASIS_COST, "total_balance": total["balance"],
                "exec_rate": total["exec_rate"], "low_bal_cnt": sum(1 for r in rows if r["low_cnt"]), "notice": COST_NOTICE, "basis": basis,
                "ym_from": res["ym_from"], "ym_to": res["ym_to"]}
        out_rows = fill_help(s, [dict(r) for r in rows], "resp_dept_seq", "dept")
        for r in out_rows:
            r["dept_name"] = r.get("resp_dept_nm")
        series = cc.month_series(s, pjts, res["ym_from"], res["ym_to"], basis)
        for m in series:
            m["ym_text"] = cc.ym_text(m["ym"])
        return {"head": head, "sheets": {"sheet1": {"rows": out_rows, "total": total},
                                         "by_project": {"rows": [{k: r[k] for k in ("pjt_seq", "pjt_name", "budget_amt", "appro_cum", "cost_cum")} for r in rows]},
                                         "by_month": {"rows": series}},
                "badges": badges}

    def jump_open(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("pjt_seq") is None:
            raise Invalid("프로젝트를 고르십시오.")
        return {"program_id": "06-07", "cond": {"pjt_seq": rows[0]["pjt_seq"]}}
