"""06-15 현황집계기록 (MES 06 5.15절, 7.18절, 8.1절, 8.2절). `RP.DAILY`의 실행 기록과 집계 표의 행 수를 보이는 처리 화면.

- 시트 `runs`: 한 줄 = `RP.DAILY` 실행 한 번(`sy_job_run`). 기준일은 실행 기록 `mes_detail`의 `기준일=yyyy-mm-dd`(작업이 적어 둔다, 없으면 실행일 − 1일).
  집계 행 수(작업반·작업지시·생산계획·호기·품질)는 그 기준일의 `rp_*_day` 행 수이고(공장 하나의 것), 색인 대조 차이 수·데이터북 자동 생성·수집·점검 수·
  원본 변경 감지 수는 작업이 단계 `20`·`30`·`40`의 `detail`로 남긴 값이다(`jobs/daily.py` 머리말의 계약). 그 단계가 아직 없으면 비어 있다.
  실행 기록이 없어도 [다시 집계]로 만든 날(`rp_crew_day.rebuilt`)은 실행구분 없는 줄로 보인다.
- [다시 집계](기준일★, 공장★): 기능 `RP.REBUILD`(시스템관리자·생산관리). 그날(그 공장)의 `rp_*_day` 행을 지우고 다시 만들고 `다시 집계` 표시를 남긴다(규칙 ①).
  지난 날의 상태는 원본 이력으로 되짚으므로 뒤늦게 고친 원본이 있으면 그날 아침 값과 다를 수 있다(규칙 ②). 오늘 이후의 날은 집계하지 않는다(오늘 값은 저장하지 않는다, 6.7절).
- 데이터 권한(8.3절): 조회조건의 공장이 읽기 공장이 아니면 403(집계 행 수가 공장 것이다).
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.screen import Action, F, Jump, Screen, ScreenContext, Sheet, screen

from ...sy.models import SyJob, SyJobRun
from ..calc_services import rp_build
from ..models import RpCrewDay, RpPlanDay, RpQiDay, RpUnitDay, RpWoDay
from ._common import need_read_plant, need_write_plant, plant_cond, to_date
from ...sy import services as _sy

PID = "06-15"
FUNC = "RP.REBUILD"
TASK = "RP.DAILY"
STEP = re.compile(r"(\d+)\.([^(/]*)\(([^)]*)\)")
BASE = re.compile(r"기준일=(\d{4}-\d{2}-\d{2})")
KV = re.compile(r"(\S+?)=(\S+)")

COLS = [
    F("base_date", "기준일", "date", readonly=True, width=95),
    F("run_seq", "실행", "int", hidden=True),
    F("run_kind", "실행구분", "code", major="1521", readonly=True, width=70),
    F("started_at", "시작", "datetime", readonly=True, width=130),
    F("ended_at", "끝", "datetime", readonly=True, width=130),
    F("mes_result", "결과", "code", major="1519", readonly=True, width=60),
    F("crew_cnt", "작업반", "int", readonly=True, width=65),
    F("wo_cnt", "작업지시", "int", readonly=True, width=70),
    F("plan_cnt", "생산계획", "int", readonly=True, width=70),
    F("unit_cnt", "호기", "int", readonly=True, width=55),
    F("qi_cnt", "품질", "int", readonly=True, width=55),
    F("index_diff", "색인 대조 차이", "int", readonly=True, width=95),
    F("book_text", "데이터북 생성·수집·점검", readonly=True, width=150),
    F("changed_cnt", "원본 변경 감지", "int", readonly=True, width=95),
    F("rebuilt", "다시 집계", "check", readonly=True, width=70),
    F("warn_text", "경고", readonly=True, width=300),
]


def parse_detail(detail: str | None) -> dict:
    """`RP.DAILY`가 남긴 `mes_detail`을 읽는다: `{base_date, steps: {order: (이름, {키: 값})}, notes, failed}`."""
    text = detail or ""
    m = BASE.search(text)
    steps: dict[int, tuple[str, dict]] = {}
    failed: list[str] = []
    for order, name, body in STEP.findall(text):
        name = name.strip(" /;")
        if body.startswith("실패"):
            failed.append(f"{name} {body}")
            steps[int(order)] = (name, {})
        else:
            steps[int(order)] = (name, dict(KV.findall(body)))
    head = text.split("기준일=")[0].strip(" ;/") if "기준일=" in text else ""
    return {"base_date": date.fromisoformat(m.group(1)) if m else None, "steps": steps, "notes": head, "failed": failed}


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


@screen(PID)
class RebuildLogScreen(Screen):
    module = "rp"
    name = "현황집계기록"
    kind = "처리"
    cond = [
        plant_cond(required=True),
        F("base_from", "기준일(부터)", "date"),
        F("base_to", "기준일(까지)", "date"),
    ]
    sheets = [Sheet(id="runs", label="집계 기록", key=["base_date", "run_seq"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    total_row=True)]
    actions = [Action(id="rebuild", label="다시 집계", need="rw", scope="none", action_cd=FUNC,
                      ask="그날의 현황 집계를 지우고 원본에서 다시 만듭니다. 계속하시겠습니까?",
                      params=[F("plant_seq", "공장", "help", help="plant", required=True),
                              F("base_date", "기준일", "date", required=True)])]
    jumps = [Jump(id="to_monitor", label="작업처리결과모니터링", target="01-31", from_="runs")]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        plant = cond.get("plant_seq")
        need_read_plant(ctx, plant)
        d_to = to_date(cond.get("base_to")) or clock.today()
        d_from = to_date(cond.get("base_from")) or (d_to - timedelta(days=30))
        counts: dict[str, dict[date, int]] = {}
        for k, model in (("crew", RpCrewDay), ("wo", RpWoDay), ("plan", RpPlanDay), ("unit", RpUnitDay), ("qi", RpQiDay)):
            counts[k] = {d: n for d, n in s.execute(select(model.work_date, func.count()).where(
                model.plant_seq == plant, model.work_date >= d_from, model.work_date <= d_to).group_by(model.work_date))}
        rebuilt = {d for d in s.scalars(select(RpCrewDay.work_date).where(
            RpCrewDay.plant_seq == plant, RpCrewDay.rebuilt == True, RpCrewDay.work_date >= d_from, RpCrewDay.work_date <= d_to))}  # noqa: E712
        job_seq = s.scalar(select(SyJob.job_seq).where(SyJob.task_name == TASK))
        rows, seen = [], set()
        runs = list(s.scalars(select(SyJobRun).where(SyJobRun.job_seq == job_seq).order_by(SyJobRun.run_seq.desc()))) if job_seq else []
        for r in runs:
            info = parse_detail(r.mes_detail)
            day = info["base_date"] or (r.base_date - timedelta(days=1))
            if not (d_from <= day <= d_to):
                continue
            seen.add(day)
            rows.append(self._row(day, r, info, counts, rebuilt))
        for day in sorted(set(counts["crew"]) | rebuilt, reverse=True):  # 실행 기록 없이 [다시 집계]로 만든 날
            if day not in seen and day in rebuilt:
                rows.append(self._row(day, None, None, counts, rebuilt))
        rows.sort(key=lambda r: (r["base_date"], r["run_seq"] or 0), reverse=True)
        return {"head": None, "sheets": {"runs": {"rows": rows, "total": {"base_date": f"{len(rows)}건"}}}}

    @staticmethod
    def _row(day: date, run: SyJobRun | None, info: dict | None, counts: dict, rebuilt: set) -> dict:
        steps = (info or {}).get("steps", {})
        s20, s30, s40 = (steps.get(k, ("", {}))[1] for k in (20, 30, 40))
        book = " · ".join(f"{n} {s30[k]}" for k, n in (("생성", "생성"), ("수집", "수집"), ("점검", "점검")) if k in s30)
        warn = [x for x in ((info or {}).get("notes"), *(info or {}).get("failed", [])) if x]
        if run is not None and run.warn_count and not warn:
            warn = [f"경고 {run.warn_count}건"]
        return {"base_date": day, "run_seq": run.run_seq if run else None, "run_kind": run.run_kind if run else None,
                "started_at": run.started_at if run else None, "ended_at": run.ended_at if run else None,
                "mes_result": run.mes_result if run else None, "crew_cnt": counts["crew"].get(day, 0), "wo_cnt": counts["wo"].get(day, 0),
                "plan_cnt": counts["plan"].get(day, 0), "unit_cnt": counts["unit"].get(day, 0), "qi_cnt": counts["qi"].get(day, 0),
                "index_diff": _int(s20.get("차이")), "book_text": book, "changed_cnt": _int(s40.get("감지")),
                "rebuilt": day in rebuilt, "warn_text": "; ".join(warn)}

    # ---------- [다시 집계] (규칙 ①) ----------
    def action_rebuild(self, ctx: ScreenContext, key, rows, params: dict) -> dict:
        plant, day = params.get("plant_seq"), to_date(params.get("base_date"))
        need_write_plant(ctx, plant, "다시 집계")  # 집계 행을 다시 쓰는 처리는 쓰기 범위
        if day is None or day >= clock.today():
            raise Invalid("오늘 이후의 날은 집계하지 않습니다(오늘 값은 저장하지 않고 화면을 열 때 계산합니다). 지난 날을 고르십시오.")
        r = rp_build(day, plant_seq=plant, session=ctx.session, rebuilt=True)
        if r["errors"]:
            raise Invalid("다시 집계하지 못했습니다: " + "; ".join(f"{t} {m}" for t, m in r["errors"]))
        n = r["rows"]
        return {"message": f"{day} 현황을 다시 집계했습니다(작업반 {n['crew']}·작업지시 {n['wo']}·생산계획 {n['plan']}·호기 {n['unit']}·품질 {n['qi']}).",
                "result": {"base_date": day.isoformat(), **n}}

    # ---------- Jump ----------
    def jump_to_monitor(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("base_date"):
            raise Invalid("기록 줄을 고르십시오.")
        day = to_date(rows[0]["base_date"]) + timedelta(days=1)  # 실행은 기준일 다음 날 아침이다
        return {"program_id": "01-31", "cond": {"run_from": day, "run_to": day, "task_name": TASK}}
