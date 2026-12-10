"""01-26 예약작업등록 (MES 01 5.26절) — 설정 화면(시트만, 조회·저장 + [지금실행]).

- 행은 각 문서가 `@job`으로 등록하고 seed(`add_job`)로 넣는다. 여기서는 시각(예약유형·실행시각·요일·일자·간격)·대기 한도·
  사용·비고만 바꾼다. 예약명·작업명·담당 문서·선행 작업·한도 지남은 회색이고 서버도 옮기지 않는다(`readonly`).
  행 추가·삭제는 서버가 거절한다. 선행 관계는 4.8절의 seed로만 바뀐다.
- 저장하면 다음 실행 시각을 다시 계산한다. 사용을 끄면 비운다(다시 켤 때 옛 시각으로 바로 돌지 않게).
  변경은 데이터 변경 기록에 남는다(`sy_job.__change_log__`. 실행기가 바꾸는 칸은 뺐다).
- [지금실행]: 예약유형과 상관없이 한 번 실행하고 실행구분 `수동`으로 남긴다. 작업이 매개변수를 선언했으면(`@job(params=)`)
  입력 창의 값(기준일)을 넘기고, 필수 매개변수가 비면 422다.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Conflict, Errors, FieldError, Forbidden, Invalid, NotFound
from plant_common.jobs import next_run_of
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, save_rows, screen

from ..job_services import JOBS, run_job
from ..models import SyJob, SyJobRun

SCHEDULED = ("매일", "매주", "매월", "간격")  # 고를 수 있는 예약유형(즉시·수신은 예약이 아니다)

COLS = [
    F("job_seq", "예약 작업", "int", hidden=True),
    F("job_name", "예약명", readonly=True, width=180),
    F("task_name", "작업명", readonly=True, width=160),
    F("owner_doc", "담당 문서", readonly=True, width=60),
    F("job_kind", "예약유형", "code", major="1520", required=True, width=70),
    F("run_time", "실행시각", width=70),
    F("run_weekday", "요일", "int", width=50),
    F("run_day", "일자", "int", width=50),
    F("interval_min", "간격(분)", "int", width=60),
    F("prereq_tasks", "선행 작업", readonly=True, width=200),
    F("wait_max_min", "대기 한도(분)", "int", required=True, width=70),
    F("timeout_action", "한도 지남", readonly=True, width=60),
    F("use_yn", "사용", "check", default=True, width=50),
    F("next_run_at", "다음 실행", "datetime", readonly=True, width=140),
    F("last_result", "최근 결과", readonly=True, width=70),
    F("remark", "비고", width=200),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def parse_time(raw):
    if raw is None or raw == "":
        return None
    if hasattr(raw, "hour") and not isinstance(raw, datetime):
        return raw.replace(microsecond=0)
    s = str(raw).strip()
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).time()
        except ValueError:
            continue
    raise Invalid("실행시각은 HH:MM 형식으로 넣으십시오.")


@screen("01-26")
class JobScreen(Screen):
    module = "sy"
    name = "예약작업등록"
    kind = "설정"
    cond = [F("job_name", "예약명"), F("task_name", "작업명"), F("owner_doc", "담당 문서")]
    sheets = [Sheet(id="sheet1", label="예약 작업", key=["job_seq"], columns=COLS, row_add=False, row_delete=False)]
    actions = [
        Action(id="run_now", label="지금실행", need="rw", scope="rows",
               ask="고른 작업을 지금 한 번 실행합니다(예약 시각과 상관없이). 계속하시겠습니까?",
               params=[F("base_date", "기준일(작업이 물을 때)", "date")]),
    ]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(SyJob).order_by(SyJob.owner_doc, SyJob.job_seq)
        if cond.get("job_name"):
            q = q.where(SyJob.job_name.contains(cond["job_name"].strip()))
        if cond.get("task_name"):
            q = q.where(SyJob.task_name.contains(cond["task_name"].strip()))
        if cond.get("owner_doc"):
            q = q.where(SyJob.owner_doc == cond["owner_doc"].strip())
        jobs = list(s.scalars(q))
        runs = {r.run_seq: r for r in s.scalars(select(SyJobRun).where(
            SyJobRun.run_seq.in_({j.last_run_seq for j in jobs if j.last_run_seq} or [-1])))}
        rows = []
        for j in jobs:
            d = {c.name: getattr(j, c.name, None) for c in COLS if c.name != "last_result"}
            d["run_time"] = j.run_time.strftime("%H:%M") if j.run_time else None
            r = runs.get(j.last_run_seq)
            d["last_result"] = code_name(r.mes_result) if r else None
            rows.append(d)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        errs = Errors()
        for i, row in enumerate(rows):
            if row.get("_state") in ("A", "D"):
                errs.add("sheet1", i, None, "예약 작업은 각 문서가 seed로 넣습니다. 여기서는 시각·대기 한도·사용만 바꿉니다.")
        errs.raise_if_any()

        def validate(row: dict, i: int, errs: Errors) -> None:
            kind = code_name(row.get("job_kind"))
            if kind not in SCHEDULED:
                errs.add("sheet1", i, "job_kind", "예약유형은 매일·매주·매월·간격 중에서 고르십시오.")
                return
            try:
                row["run_time"] = parse_time(row.get("run_time"))
            except Invalid as e:
                errs.add("sheet1", i, "run_time", e.message)
                return
            if kind in ("매일", "매주", "매월") and row["run_time"] is None:
                errs.add("sheet1", i, "run_time", f"{kind} 작업은 실행시각이 필수입니다.")
            if kind == "매주" and not (row.get("run_weekday") and 1 <= int(row["run_weekday"]) <= 7):
                errs.add("sheet1", i, "run_weekday", "요일은 1(월)~7(일)로 넣으십시오.")
            if kind == "매월" and not (row.get("run_day") and 1 <= int(row["run_day"]) <= 31):
                errs.add("sheet1", i, "run_day", "일자는 1~31로 넣으십시오(달의 끝을 넘으면 마지막 날).")
            if kind == "간격" and not (row.get("interval_min") and int(row["interval_min"]) >= 1):
                errs.add("sheet1", i, "interval_min", "간격은 1분 이상이어야 합니다.")
            w = row.get("wait_max_min")
            if w is None or not 0 <= int(w) <= 1440:
                errs.add("sheet1", i, "wait_max_min", "대기 한도는 0~1440분입니다.")

        saved = save_rows(s, SyJob, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["job_seq"],
                          validate=validate)
        now = clock.now()
        for j in saved:
            j.next_run_at = next_run_of(j, now) if j.use_yn else None
        s.flush()
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}

    # ------------------------------------------------------------ 지금실행
    def action_run_now(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        if len(rows) != 1:
            raise Invalid("작업 한 행을 고르십시오.")
        j = ctx.session.get(SyJob, int(rows[0].get("job_seq") or 0))
        if j is None:
            raise NotFound("이미 없는 작업입니다. 다시 조회하십시오.")
        if j.locked_until and j.locked_until > clock.now():
            raise Conflict("이 작업은 지금 실행 중입니다. 끝난 뒤에 다시 하십시오.")
        if ctx.user.user_seq is None:
            raise Forbidden("실행자를 알 수 없습니다.")
        spec = JOBS.get(j.task_name)
        run_params: dict = {}
        for p in (spec.params if spec else []):
            v = params.get(p["name"])
            if v in (None, "") and p.get("required"):
                raise Invalid(f"{p.get('label') or p['name']}을(를) 넣으십시오.",
                              [FieldError("params", None, p["name"], "이 작업은 이 값이 필요합니다.")])
            if v not in (None, ""):
                run_params[p["name"]] = v
        job_seq = j.job_seq
        # 실행기는 자기 세션으로 한 번 돌고 커밋한다. 이 요청의 트랜잭션에는 아직 쓴 것이 없다.
        run_seq = run_job(job_seq, manual_by=ctx.user.user_seq, params=run_params)
        run = ctx.session.get(SyJobRun, run_seq)
        if run is not None:
            ctx.session.refresh(run)
        result = code_name(run.mes_result) if run else None
        detail = (run.mes_detail if run else None) or ""
        return {"message": f"실행했습니다(결과: {result or '알 수 없음'})." + (f" {detail}" if detail else ""),
                "result": {"run_seq": run_seq, "mes_result": result, "mes_detail": detail,
                           "processed_count": run.processed_count if run else None,
                           "error_count": run.error_count if run else None}}
