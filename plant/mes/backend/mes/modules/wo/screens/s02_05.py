"""02-05 작업지시진행조회 (MES 02 5.5절, 7.10절, 8.3절).

- 위 시트 `agg`(집계): 집계기준(워크센터·작업반·공정·생산계획·프로젝트·호기)별로 지시·상태별 건수·중단·늦음·완료율. 첫 행은 합계(`total`).
  줄을 고르면(`select_query`, `key={group_key}`, `from="agg"`) 아래 시트 `detail`(명세)만 다시 채운다.
- 건수는 **기준일 현재의 상태**로 센다(규칙 ①). 기준일이 지난 날이면 `wo_status_hist`로 그날 끝 시각의 상태를 되짚는다(7.10절).
  예정일은 되짚지 않고 지금 값을 쓴다. 그날 아직 받지 않은 작업지시는 세지 않는다.
- 완료율 = 완료 ÷ (지시 − 취소). `재작업 제외`(기본 켬)는 재작업지시를 지시·건수·분자·분모 모두에서 뺀다. `취소 제외`(기본 켬)는 취소를 뺀다
  (그러면 취소 열은 0). 늦음은 저장하지 않고 기준일로 계산한다(규칙 ③, `query_services.late_of` = `wo_late_of`와 같은 표).
- 기간은 예정 종료일 기준이고 예정이 없는 미배분은 ERP 작업예정일로 본다. 기간을 비우면 이번 달이다(서버 기본).
- 데이터 권한(8.3절): 공장은 읽기 공장만(403). **건수 집계는 등급과 상관없이 세고**, 명세에서는 열람 상한보다 높은 등급 행을 빼고 합계 행에
  "보이지 않는 행 n건"을 적는다.
- WBS로는 묶지 않는다(규칙 ④).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import FieldError, Invalid
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ..models import WoStatusHist, WoWorkorder
from ..query_services import GROUP_BASES, late_of, lookups_of, progress_groups, states_on
from ._common import flag, need_read_plant, plant_cond, scope, to_date

PID = "02-05"

AGG_COLS = [
    F("group_key", "집계 키", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("wc_seq", "워크센터", "int", hidden=True),
    F("crew_seq", "작업반", "int", hidden=True),
    F("proc_seq", "공정", "int", hidden=True),
    F("pjt_no", "프로젝트", hidden=True),
    F("unit_no", "호기", hidden=True),
    F("erp_plan_no", "생산계획", hidden=True),
    F("group_label", "집계기준", readonly=True, width=200),
    F("n_total", "지시", "int", readonly=True, width=60),
    F("n_recv", "접수", "int", readonly=True, width=60),
    F("n_dispatch", "배분", "int", readonly=True, width=60),
    F("n_run", "진행", "int", readonly=True, width=60),
    F("n_proc_done", "공정완료", "int", readonly=True, width=70),
    F("n_done", "완료", "int", readonly=True, width=60),
    F("n_cancel", "취소", "int", readonly=True, width=60),
    F("n_stopped", "중단", "int", readonly=True, width=60),
    F("n_start_late", "시작늦음", "int", readonly=True, width=70),
    F("n_end_late", "종료늦음", "int", readonly=True, width=70),
    F("done_rate", "완료율(%)", "rate", readonly=True, width=80),
]
DETAIL_COLS = [
    F("wo_seq", "작업지시", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("work_kind", "작업구분", "code", major="6011", readonly=True, width=80),
    F("proc_seq", "공정", "help", help="proc", readonly=True, width=90),
    F("step_no", "순서", "int", readonly=True, width=50),
    F("status", "상태", "code", major="2501", readonly=True, width=80),
    F("is_stopped", "중단", "check", readonly=True, width=45),
    F("crew_seq", "작업반", "help", help="crew", readonly=True, width=100),
    F("plan_start", "예정 시작", "date", readonly=True, width=95),
    F("plan_end", "예정 종료", "date", readonly=True, width=95),
    F("started_at", "실제 시작", "datetime", readonly=True, width=140),
    F("proc_done_at", "공정완료일시", "datetime", readonly=True, width=140),
    F("done_at", "완료 수신일시", "datetime", readonly=True, width=140),
    F("late_kind", "늦음구분", "code", major="2510", readonly=True, width=80),
    F("late_days", "늦음 일수", "int", readonly=True, width=70),
]


def _month_range(today: date) -> tuple[date, date]:
    first = today.replace(day=1)
    nxt = (first.replace(year=first.year + 1, month=1) if first.month == 12 else first.replace(month=first.month + 1))
    return first, nxt.fromordinal(nxt.toordinal() - 1)


@screen(PID)
class WoProgressScreen(Screen):
    module = "wo"
    name = "작업지시진행조회"
    kind = "조회"
    cond = [
        plant_cond(required=True),
        F("period_from", "기간(부터)", "date"),
        F("period_to", "기간(까지)", "date"),
        F("base_date", "기준일", "date", default="today"),
        F("group_by", "집계기준", "select", required=True, default="워크센터",
          options=[{"value": b, "label": b} for b in GROUP_BASES]),
        F("work_kind", "작업구분", "code", major="6011"),
        F("exclude_rework", "재작업 제외", "check", default=True),
        F("exclude_cancel", "취소 제외", "check", default=True),
    ]
    sheets = [
        Sheet(id="agg", label="집계", key=["group_key"], columns=AGG_COLS, editable=False, row_add=False, row_delete=False,
              total_row=True, select_query=True),
        Sheet(id="detail", label="명세", key=["wo_seq"], columns=DETAIL_COLS, editable=False, row_add=False, row_delete=False,
              total_row=True),
    ]
    jumps = [
        Jump(id="to_board", label="작업지시관리", target="02-03", from_="agg"),
        Jump(id="to_query", label="작업지시조회", target="02-04", from_="detail"),
    ]

    # ---------- 조회 ----------
    def _targets(self, ctx: ScreenContext, cond: dict) -> list[WoWorkorder]:
        """공장·기간·작업구분·재작업 제외로 고른 작업지시. 등급은 거르지 않는다(건수 집계는 센다, 8.3절)."""
        s = ctx.session
        d1, d2 = to_date(cond.get("period_from")), to_date(cond.get("period_to"))
        if d1 is None and d2 is None:
            d1, d2 = _month_range(clock.today())
        basis_day = func.coalesce(WoWorkorder.plan_end, WoWorkorder.erp_work_date)
        q = select(WoWorkorder).where(WoWorkorder.plant_seq == cond["plant_seq"])
        if d1:
            q = q.where(basis_day >= d1)
        if d2:
            q = q.where(basis_day <= d2)
        if cond.get("work_kind"):
            q = q.where(WoWorkorder.work_kind == cond["work_kind"])
        if flag(cond, "exclude_rework", True):
            q = q.where(WoWorkorder.work_kind != code("6011", "재작업", session=s))
        return list(s.scalars(q.order_by(WoWorkorder.erp_wo_no)))

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        need_read_plant(ctx, cond.get("plant_seq"))
        basis = cond.get("group_by") or "워크센터"
        if basis not in GROUP_BASES:
            msg = f"집계기준은 {', '.join(GROUP_BASES)} 중 하나입니다."
            raise Invalid(msg, [FieldError("cond", None, "group_by", msg)])
        day = to_date(cond.get("base_date")) or clock.today()
        wos = self._targets(ctx, cond)
        states = states_on(s, wos, day)
        if flag(cond, "exclude_cancel", True):
            wos = [w for w in wos if (states.get(w.wo_seq) or (None,))[0] != "취소"]
        lk = lookups_of(s, wos)
        rows, total, members = progress_groups(s, wos, states, basis, day, lk)
        for r in rows:
            r["plant_seq"] = cond["plant_seq"]
        if key and key.get("group_key") is not None:  # 위 시트에서 고른 줄 → 아래 명세만
            return {"head": None, "sheets": {"detail": self._detail(ctx, members.get(str(key["group_key"]), []), states, day)}}
        cols = [c.model_copy(update={"label": basis}) if c.name == "group_label" else c for c in AGG_COLS]
        return {"head": None, "sheets": {"agg": {"rows": rows, "total": total, "columns": cols},
                                         "detail": {"rows": [], "total": {"erp_wo_no": "0건", "row_count": 0, "hidden_count": 0}}}}

    def _detail(self, ctx: ScreenContext, group: list[WoWorkorder], states: dict, day: date) -> dict:
        """고른 줄의 작업지시. 등급이 열람 상한보다 높은 행은 뺀다(8.3절). 상태는 기준일의 상태다."""
        s = ctx.session
        sc = scope(ctx)
        visible = [w for w in group if w.sec_grade in sc.grades]
        hidden = len(group) - len(visible)
        first_start: dict[int, object] = {}
        if visible:
            run = code("2502", "시작", session=s)
            for seq, at in s.execute(select(WoStatusHist.wo_seq, func.min(WoStatusHist.occurred_at)).where(
                    WoStatusHist.wo_seq.in_([w.wo_seq for w in visible]), WoStatusHist.event_kind == run).group_by(
                    WoStatusHist.wo_seq)):
                first_start[seq] = at
        rows = []
        for w in visible:
            name, stopped = states.get(w.wo_seq, (None, bool(w.is_stopped)))
            kind, days = late_of(name, w.plan_start, w.plan_end, day)
            rows.append({
                "wo_seq": w.wo_seq, "plant_seq": w.plant_seq, "erp_wo_no": w.erp_wo_no, "work_kind": w.work_kind,
                "proc_seq": w.proc_seq, "step_no": w.step_no, "status": code("2501", name, session=s) if name else None,
                "is_stopped": stopped, "crew_seq": w.crew_seq, "plan_start": w.plan_start, "plan_end": w.plan_end,
                "started_at": first_start.get(w.wo_seq) or w.started_at, "proc_done_at": w.proc_done_at, "done_at": w.done_at,
                "late_kind": code("2510", kind, session=s), "late_days": days,
            })
        for field, kind_ in (("proc_seq", "proc"), ("crew_seq", "crew")):
            fill_help(s, rows, field, kind_)
        note = f"{len(rows)}건" + (f" / 보이지 않는 행 {hidden}건" if hidden else "")
        return {"rows": rows, "total": {"erp_wo_no": note, "row_count": len(rows), "hidden_count": hidden}}

    # ---------- Jump ----------
    def jump_to_board(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """[작업지시관리]: 고른 집계 줄의 공장·워크센터·작업반·프로젝트·호기로 02-03을 연다(조회조건 이름은 설계서 6절 컬럼 이름으로 추정)."""
        if not rows:
            raise Invalid("집계 줄을 고르십시오.")
        r = rows[0]
        cond = {k: r[k] for k in ("plant_seq", "wc_seq", "crew_seq", "pjt_no", "unit_no") if r.get(k)}
        return {"program_id": "02-03", "cond": cond}

    def jump_to_query(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """[작업지시조회]: 고른 명세 행의 작업지시번호로 02-04를 연다."""
        if not rows or not rows[0].get("erp_wo_no"):
            raise Invalid("명세에서 작업지시를 고르십시오.")
        return {"program_id": "02-04", "cond": {"plant_seq": rows[0].get("plant_seq"), "erp_wo_no": rows[0]["erp_wo_no"]}}
