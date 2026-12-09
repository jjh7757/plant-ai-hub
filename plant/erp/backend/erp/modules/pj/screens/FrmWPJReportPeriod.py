"""WBS진척보고주기생성 (ERP 02 5.1절 S08, 3.7절) — 처리 화면. 사업단위·연도 범위로 월차·주차·순차 보고차수를 만든다.

- 조회조건 `사업단위 ★`, `생성기간(연도~연도) ★`로 그 범위의 차수를 탭 월차·주차·순차 시트에 보인다. 시트는 직접 고치고 지울 수도 있다.
- [보고주기생성]: 설계서는 보고주기시작일·주차생성기준·순차기간(일)도 조회조건 줄에 두지만, 화면 틀의 처리 버튼은 조회조건을 보내지 않으므로
  이 세 값은 [보고주기생성]을 누르면 뜨는 입력 창(`params`)에 사업단위·연도와 함께 둔다 [자체]. 만드는 규칙은 `master_services.generate_report_periods`.
- 같은 사업단위·구분에 같은 차수명이 있으면 덮어쓰지 않고 건너뛴다. 진척보고(PMS가 보낸 값)가 걸린 차수는 지울 수 없다.
- 시트의 구분은 시트가 정한다(월차 시트에 넣은 행은 월차). 그래서 구분 열은 읽기 전용이다.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Errors, Invalid
from plant_common.screen import Action, ChangeLog, F, Screen, ScreenContext, Sheet, Tab, save_rows, screen

from ..master_services import generate_report_periods, period_in_use
from ..models import PjReportPeriod

KINDS = [("month", "월차"), ("week", "주차"), ("seq", "순차")]


def _cols() -> list:
    return [
        F("period_seq", "보고차수", "int", hidden=True),
        F("biz_unit_seq", "사업단위", "int", hidden=True, key_edit=True, default="@cond.biz_unit_seq"),
        F("period_kind_cd", "구분", "code", major="7013", readonly=True, width=70),
        F("period_name", "차수명", required=True, width=120),
        F("from_date", "시작일", "date", required=True, width=110),
        F("to_date", "종료일", "date", required=True, width=110),
        F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
    ]


@screen("FrmWPJReportPeriod")
class ReportPeriodScreen(Screen):
    name = "WBS진척보고주기생성"
    kind = "처리"
    buttons = ["query", "save", "delete_row"]
    actions = [
        Action(id="generate", label="보고주기생성", need="rw", scope="none", params=[
            F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
            F("year_from", "생성기간(부터)", "int", required=True),
            F("year_to", "생성기간(까지)", "int", required=True),
            F("start_date", "보고주기시작일", "date"),
            F("week_basis", "주차생성기준", "select", default="년 단위",
              options=[{"value": "년 단위", "label": "년 단위"}, {"value": "월 단위", "label": "월 단위"}]),
            F("seq_days", "순차기간(일)", "int"),
        ]),
    ]
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
        F("year_from", "생성기간(부터)", "int", required=True),
        F("year_to", "생성기간(까지)", "int", required=True),
    ]
    tabs = [Tab(id="t_month", label="월차", blocks=["month"]), Tab(id="t_week", label="주차", blocks=["week"]),
            Tab(id="t_seq", label="순차", blocks=["seq"])]
    sheets = [Sheet(id=sid, label=label, key=["period_seq"], columns=_cols()) for sid, label in KINDS]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        lo, hi = date(int(cond["year_from"]), 1, 1), date(int(cond["year_to"]), 12, 31)
        out = {}
        for sid, label in KINDS:
            q = (select(PjReportPeriod).where(PjReportPeriod.biz_unit_seq == cond["biz_unit_seq"],
                                              PjReportPeriod.period_kind_cd == code("7013", label, session=s),
                                              PjReportPeriod.from_date <= hi, PjReportPeriod.to_date >= lo)
                 .order_by(PjReportPeriod.from_date))
            out[sid] = {"rows": [{c.name: getattr(p, c.name, None) for c in self.sheet(sid).columns} for p in s.scalars(q)]}
        return {"head": None, "sheets": out}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        n = 0
        for sid, label in KINDS:
            rows = sheets.get(sid, [])
            kind_cd = code("7013", label, session=s)
            seen: set[tuple] = set()

            def validate(row: dict, i: int, errs: Errors, sid=sid, kind_cd=kind_cd, label=label) -> None:
                if row.get("from_date") and row.get("to_date") and row["from_date"] > row["to_date"]:
                    errs.add(sid, i, "to_date", "종료일은 시작일보다 빠를 수 없습니다.")
                name = (row.get("period_name") or "").strip()
                biz = row.get("biz_unit_seq")
                if row.get("_state") == "A" and not biz:
                    errs.add(sid, i, "biz_unit_seq", "사업단위를 조회한 뒤 행을 추가하십시오.")
                if name and biz:
                    q = select(PjReportPeriod.period_seq).where(PjReportPeriod.biz_unit_seq == biz,
                                                                PjReportPeriod.period_kind_cd == kind_cd,
                                                                PjReportPeriod.period_name == name)
                    if row.get("period_seq"):
                        q = q.where(PjReportPeriod.period_seq != row["period_seq"])
                    if s.scalars(q).first() is not None or (biz, name) in seen:
                        errs.add(sid, i, "period_name", f"{label} 차수명 {name}이(가) 이 사업단위에 이미 있습니다.")
                    seen.add((biz, name))

            def before_delete(p: PjReportPeriod, i: int, label=label) -> None:
                if period_in_use(s, p.period_seq):
                    raise Conflict(f"{label} 차수 {p.period_name}에 진척보고가 걸려 있어 지울 수 없습니다.")

            def after_apply(p: PjReportPeriod, row: dict, i: int, kind_cd=kind_cd) -> None:
                p.period_kind_cd = kind_cd
                p.period_name = (p.period_name or "").strip()

            saved = save_rows(s, PjReportPeriod, rows, parent={}, fields=self.sheet(sid).columns, block=sid, serl=None,
                              key=["period_seq"], validate=validate, before_delete=before_delete, after_apply=after_apply)
            n += len(saved) + sum(1 for r in rows if r.get("_state") == "D")
        return {"key": None, "message": f"저장했습니다({n}건)."}

    def action_generate(self, ctx: ScreenContext, key, rows, params: dict) -> dict:
        r = generate_report_periods(ctx.session, params["biz_unit_seq"], int(params["year_from"]), int(params["year_to"]),
                                    start=params.get("start_date"), week_basis=params.get("week_basis") or "년 단위",
                                    seq_days=params.get("seq_days"))
        made = r["month"] + r["week"] + r["seq"]
        msg = f"보고차수를 만들었습니다(월차 {r['month']}, 주차 {r['week']}, 순차 {r['seq']}건)."
        if r["skipped"]:
            msg += f" 이미 있는 {r['skipped']}건은 건너뛰었습니다."
        if not made and not r["skipped"]:
            raise Invalid("만들 보고차수가 없습니다.")
        return {"message": msg, "result": r}
