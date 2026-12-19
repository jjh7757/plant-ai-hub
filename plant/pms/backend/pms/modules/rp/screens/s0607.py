"""06-07 비용현황 (프로젝트 안) (설계서 06 5.2절, 7.4·7.12절, 8.2절) — 프로젝트 화면. 메뉴 `PIN07`(PARTNER를 뺀 그룹). 데이터는 `CT_VIEW`가 다시 연다.

- 프로젝트가 필수 조회조건이다. 첫 줄에서 01 `project_access`로 볼 수 있는 프로젝트인지 보고(403), `can(…, "CT_VIEW")`가 거짓이면 403
  `비용현황은 PM·PMO와 전사 조회 권한이 있는 사람만 봅니다`(숫자를 그리지 않는다. 8.2절).
- 입력 칸과 저장 버튼이 없다. 행을 눌러도 ERP 전표로 가지 않는다(규칙 1·3).
- 조회조건: 기간(`ym_from`~`ym_to`, 기본 프로젝트 계획시작 달 ~ 이번 달), 집행 기준(`원가 단계` 기본 / `품의 단계`).

## 응답 `{head, sheets}`

| 자리 | 뜻 |
|---|---|
| `head` | `pjt_seq`(+`pjt_no`·`pjt_nm`)·카드 다섯: `budget_total`·`exec_total`(집행 기준 누계)·`other_total`·`other_label`·`balance_total`·`exec_rate`·`low_bal_cnt`(문턱 미만 **과목 수**, 초과 포함)·`over_budget_cnt`. `last_recv_at`(최근 수신)·`last_confirmed_ym`·`confirm_text`(`최근 수신 2026-12-17 23:10 · 2026-11까지 확정`)·`has_provisional`·`no_cost`(참이면 `empty_message`를 보인다)·`notice`·`basis`·`ym_from`·`ym_to` |
| `accts` 예산과목별 (탭) | 예산분류 소계 줄(`row_kind` `group`) 아래에 그 분류의 과목 줄(`acct`). 분류의 순서는 그 분류에 든 과목 순서(`sort_no`)의 가장 작은 값. 열은 `group_name`·`acct_name`·`budget_amt`(+`degree_text`)·`appro_cum`·`appro_rate`·`cost_cum`·`cost_rate`·`balance`·`bal_rate`·`bal_text`(`미만`·`초과`·`예산 없음`)·`month_amt`(조회 끝 달의 집행 기준 월 집행액)·`month_prov`. `total`이 합계 줄 |
| `month_chart` 월별 (탭) | `월별 집행 추이`: 달마다 `ym`·`ym_text`·`amt`·`cum_amt`·`budget_total`(예산 가로선)·`is_provisional`(빗금) |
| `month_table` 월별 (탭) | 행 = 예산과목, 열 = 연월(최근 12개월). 열은 응답의 `columns`(`m_YYYYMM`, 라벨 `2026-12 잠정`·`2026-11 확정`)이고 `sum`이 맨 오른쪽 합계 |

받은 적이 없는 달은 0이다. 프로젝트에 비용 행이 하나도 없으면 `no_cost`가 참이다.
"""

from __future__ import annotations

from plant_common.errors import Forbidden
from plant_common.screen import F, Head, ScreenContext, Sheet, Tab, screen
from plant_common.screen.model import Field

from ....lookups import fill_help
from ....screenbase import PmsScreen
from .. import costcalc as cc
from ..uikit import BASIS_OPTIONS, COST_NOTICE, check_ym_range

NO_VIEW = "비용현황은 PM·PMO와 전사 조회 권한이 있는 사람만 봅니다"
NO_COST = "ERP에서 받은 비용이 없습니다. 실행예산이 확정되면 다음 날부터 보입니다."

ACCT_COLS = [
    F("row_kind", "구분", hidden=True), F("budget_acct_seq", "예산과목", "int", hidden=True),
    F("group_name", "예산분류", readonly=True, width=110), F("acct_name", "예산과목", readonly=True, width=130),
    F("budget_amt", "예산", "amount", readonly=True, width=120), F("degree_text", "차수", readonly=True, width=60),
    F("appro_cum", "품의 단계 누계", "amount", readonly=True, width=120), F("appro_rate", "품의 집행률", "rate", readonly=True, width=80),
    F("cost_cum", "원가 단계 누계", "amount", readonly=True, width=120), F("cost_rate", "원가 집행률", "rate", readonly=True, width=80),
    F("balance", "잔액", "amount", readonly=True, width=120), F("bal_rate", "잔액 비율", "rate", readonly=True, width=80),
    F("bal_text", "잔액 상태", readonly=True, width=80), F("bal_state", "잔액 상태 값", "int", hidden=True),
    F("month_amt", "이번 달", "amount", readonly=True, width=110), F("month_prov", "잠정", "check", readonly=True, width=50),
]
CHART_COLS = [
    F("ym", "연월", "yyyymm", readonly=True), F("ym_text", "연월", readonly=True), F("amt", "월 집행액", "amount", readonly=True),
    F("cum_amt", "누적 집행", "amount", readonly=True), F("budget_total", "예산", "amount", readonly=True), F("is_provisional", "잠정", "check", readonly=True),
]
TABLE_COLS = [F("budget_acct_seq", "예산과목", "int", hidden=True), F("group_name", "예산분류", readonly=True, width=110),
              F("acct_name", "예산과목", readonly=True, width=130), F("sum", "합계", "amount", readonly=True, width=120)]
HEAD_FIELDS = [
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True),
    F("budget_total", "총 예산", "amount", readonly=True), F("exec_total", "총 집행액", "amount", readonly=True),
    F("other_total", "다른 단계 누계", "amount", readonly=True), F("other_label", "다른 단계", readonly=True),
    F("balance_total", "총 잔액", "amount", readonly=True), F("exec_rate", "전체 집행률", "rate", readonly=True),
    F("low_bal_cnt", "잔액 10% 미만 건수", "int", readonly=True), F("over_budget_cnt", "예산 초과 건수", "int", readonly=True),
    F("last_recv_at", "최근 수신", "datetime", readonly=True), F("last_confirmed_ym", "마지막 확정 달", "yyyymm", readonly=True),
    F("confirm_text", "수신 안내", readonly=True), F("has_provisional", "잠정 포함", "check", readonly=True),
    F("no_cost", "비용 없음", "check", readonly=True), F("empty_message", "안내(비용 없음)", readonly=True), F("notice", "안내", readonly=True),
    F("basis", "집행 기준", readonly=True), F("ym_from", "시작 연월", "yyyymm", readonly=True), F("ym_to", "끝 연월", "yyyymm", readonly=True),
]


def _sums(rows: list[dict]) -> dict:
    """줄들의 합과 그 합으로 다시 센 비율(분류 소계·합계 줄)."""
    b, ap, co = (sum(r[k] for r in rows) for k in ("budget_amt", "appro_cum", "cost_cum"))
    bal = sum(r["balance"] for r in rows)
    return {"budget_amt": b, "appro_cum": ap, "cost_cum": co, "balance": bal, "appro_rate": cc._rate(ap, b), "cost_rate": cc._rate(co, b),
            "bal_rate": cc._rate(bal, b), "month_amt": sum(r["month_amt"] for r in rows), "month_prov": any(r["month_prov"] for r in rows)}


def acct_sheet(rows: list[dict], basis: str) -> tuple[list[dict], dict]:
    """과목 줄 → 분류 소계 줄과 과목 줄을 섞은 표와 합계 줄. 분류의 순서는 그 분류의 가장 작은 `sort_no`."""
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r["group_cd"], []).append(r)
    out = []
    for g in sorted(groups.values(), key=lambda g: (min(a["sort_no"] for a in g), g[0]["group_cd"])):
        month = lambda a: a["month_cost"] if basis == cc.BASIS_COST else a["month_appro"]  # noqa: E731
        items = [{**a, "month_amt": month(a), "month_prov": a["month_prov"]} for a in g]
        sub = _sums(items)
        out.append({"row_kind": "group", "group_name": g[0]["group_name"], "acct_name": "소계", **sub, "bal_text": "", "bal_state": 0})
        for a in items:
            out.append({"row_kind": "acct", "budget_acct_seq": a["budget_acct_seq"], "group_name": a["group_name"], "acct_name": a["acct_name"],
                        "budget_amt": a["budget_amt"], "degree_text": f"차수 {a['budget_degree']}", "appro_cum": a["appro_cum"],
                        "appro_rate": a["appro_rate"], "cost_cum": a["cost_cum"], "cost_rate": a["cost_rate"], "balance": a["balance"],
                        "bal_rate": a["bal_rate"], "bal_text": "예산 없음" if a["no_budget"] else {0: "", 1: "미만", 2: "초과"}[a["bal_state"]],
                        "bal_state": a["bal_state"], "month_amt": a["month_amt"], "month_prov": a["month_prov"]})
    total = _sums([{**a, "month_amt": a["month_cost"] if basis == cc.BASIS_COST else a["month_appro"]} for a in rows])
    return out, {"acct_name": "합계", **total}


@screen("06-07")
class CostStatusScreen(PmsScreen):
    module = "rp"
    menu_cd = "PIN07"
    in_menu = True
    name = "비용현황"
    kind = "조회"
    buttons = ["query"]
    cond = [F("pjt_seq", "프로젝트", "help", help="pjt", required=True), F("ym_from", "기간", "yyyymm"), F("ym_to", "기간", "yyyymm"),
            F("basis", "집행 기준", "select", options=BASIS_OPTIONS, default="원가 단계")]
    head = Head(key=["pjt_seq"], fields=HEAD_FIELDS)
    tabs = [Tab(id="accts", label="예산과목별", blocks=["accts"]), Tab(id="months", label="월별", blocks=["month_chart", "month_table"])]
    sheets = [
        Sheet(id="accts", label="예산과목별", key=["budget_acct_seq"], columns=ACCT_COLS, editable=False, row_add=False, row_delete=False, total_row=True),
        Sheet(id="month_chart", label="월별 집행 추이", key=["ym"], columns=CHART_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="month_table", label="월별 집행", key=["budget_acct_seq"], columns=TABLE_COLS, editable=False, row_add=False, row_delete=False),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        from ...pj.models import PjProject
        from ...sy.access import can

        s = ctx.session
        pjt = int(cond["pjt_seq"])
        self.require_project(ctx, pjt)  # 볼 수 없는 프로젝트: 403 (01 7.2절)
        if not can(s, ctx.user.user_seq, pjt, "CT_VIEW"):
            raise Forbidden(NO_VIEW)  # 8.2절: 숫자를 그리지 않는다
        basis = cc.check_basis(cond.get("basis"))
        p = s.get(PjProject, pjt)
        ym_to = cond.get("ym_to") or cc.this_ym()
        received = cc.month_status(s, pjt, None, "999912")  # 받은 달 → 잠정 여부(전 기간)
        # 기본 시작은 계획시작 달이다. 아직 시작하지 않은 프로젝트(계획시작이 이번 달 뒤)는 이번 달로 맞춘다.
        default_from = cc.ym_of(p.erp_plan_from) if p.erp_plan_from else (min(received) if received else ym_to)
        ym_from = cond.get("ym_from") or min(default_from, ym_to)
        check_ym_range(ym_from, ym_to)
        thr = cc.threshold(s)
        accts = cc.account_rows(s, pjt, ym_to, thr=thr)
        months = cc.month_status(s, pjt, None, ym_to)
        t = cc.summarize(accts, months, basis)
        recv = cc.last_received(s, [pjt]).get(pjt)
        recv_text = f"최근 수신 {recv.strftime('%Y-%m-%d %H:%M')}" if recv else ""
        if t["last_confirmed_ym"]:
            recv_text += f" · {cc.ym_text(t['last_confirmed_ym'])}까지 확정"
        no_cost = not accts and not received
        head = {"pjt_seq": pjt, "budget_total": t["budget_total"], "exec_total": t["exec_cum"], "other_total": t["other_cum"],
                "other_label": cc.BASIS_APPRO if basis == cc.BASIS_COST else cc.BASIS_COST, "balance_total": t["balance"], "exec_rate": t["exec_rate"],
                "low_bal_cnt": t["low_bal_cnt"], "over_budget_cnt": t["over_budget_cnt"], "last_recv_at": recv,
                "last_confirmed_ym": t["last_confirmed_ym"], "confirm_text": recv_text.strip(" ·"),
                "has_provisional": any(prov for ym, prov in months.items() if ym >= ym_from), "no_cost": no_cost,
                "empty_message": NO_COST if no_cost else None, "notice": COST_NOTICE, "basis": basis, "ym_from": ym_from, "ym_to": ym_to}
        fill_help(s, [head], "pjt_seq", "pjt")
        acct_rows, total = acct_sheet(accts, basis)
        series = cc.month_series(s, [pjt], ym_from, ym_to, basis)
        for m in series:
            m["ym_text"] = cc.ym_text(m["ym"])
            m["budget_total"] = t["budget_total"]
        mlist, mrows, prov = cc.account_month_matrix(s, pjt, ym_from, ym_to, basis)
        cols = list(TABLE_COLS[:-1]) + [Field(name=f"m_{ym}", label=f"{cc.ym_text(ym)} {'잠정' if prov.get(ym) else '확정' if ym in prov else ''}".strip(),
                                             type="amount", readonly=True, width=110) for ym in mlist] + [TABLE_COLS[-1]]
        return {"head": head, "sheets": {"accts": {"rows": acct_rows, "total": total}, "month_chart": {"rows": series},
                                         "month_table": {"rows": mrows, "columns": cols}}}
