"""01-15 예약 작업 (설계서 01 5.15절, 4.9절). 설정 > 연동 관리, 메뉴 `SET11`.

- 행은 각 문서가 `@job`과 seed(`add_job`)로 등록한다. 여기서는 **실행시각·요일·일자·간격·대기 한도·사용**만 바꾼다. 예약명·예약유형·선행 작업·
  한도 지남·비고는 읽기 전용이고 서버도 요청 값을 무시한다(선행 관계는 seed로만 바꾼다). 행 추가·삭제는 거절한다.
- 저장하면 바뀐 줄의 `다음 실행`을 다시 계산한다(사용 안 함이면 비운다 — 다시 켤 때 옛 시각으로 바로 돌지 않게). 변경은 감사 기록 `예약작업변경`.
  `NT.DAILY`의 시각을 바꾸면 알림 메일 머리의 기준 시각도 바뀐다(`nt_mail.daily_clock`이 이 행을 읽는다).
- 선행 작업보다 이른 시각으로 바꿔도 선행이 끝나기를 기다린다(`runner.run_due_with_prereq`).
- `지금 실행`: 선행을 기다리지 않고 한 번 돌리고 실행구분 `수동`으로 남긴다(`runner.run_now`). 작업이 매개변수를 선언했으면(`declare_job_params`)
  `매개변수` 칸에 `이름=값, 이름=값`(또는 JSON)으로 넣고, 선언에 없는 이름·빠진 필수 값·형식 오류는 실행 전에 422로 거절한다. 선언한 값은 `매개변수` 열에 보인다.
"""

from __future__ import annotations

from datetime import time

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Errors, Invalid, NotFound
from plant_common.jobs import next_run_of
from plant_common.screen import Action, F, ScreenContext, Sheet, check_updated_at, screen

from ....screenbase import PmsScreen
from ..models import SyJob, SyJobRun
from ..runner import JOB_PARAMS, run_now
from ..services import audit

EDITABLE = ("run_time", "run_weekday", "run_day", "interval_min", "wait_max_min", "use_yn")

COLS = [
    F("job_seq", "예약 작업", "int", hidden=True),
    F("job_name", "예약명", readonly=True, width=170),
    F("task_name", "작업명", readonly=True, width=160),
    F("job_kind_cd", "예약유형", "code", major="1204", readonly=True, width=70),
    F("run_time", "실행시각", width=80),
    F("run_weekday", "요일", "int", width=50),
    F("run_day", "일자", "int", width=50),
    F("interval_min", "간격(분)", "int", width=70),
    F("prereq_tasks", "선행 작업", readonly=True, width=240),
    F("wait_max_min", "대기 한도(분)", "int", width=90),
    F("timeout_action", "한도 지남", readonly=True, width=70),
    F("use_yn", "사용", "check", width=50),
    F("next_run_at", "다음 실행", "datetime", readonly=True, width=140),
    F("last_result", "최근 결과", readonly=True, width=80),
    F("owner_doc", "담당 문서", readonly=True, width=70),
    F("remark", "비고", readonly=True, width=200),
    F("param_names", "매개변수", readonly=True, width=160),
    F("updated_at", "최종작업일시", "datetime", readonly=True, hidden=True),
]


def parse_hhmm(v) -> time | None:
    if v in (None, ""):
        return None
    if isinstance(v, time):
        return v
    try:
        parts = [int(x) for x in str(v).strip().split(":")]
        return time(*parts[:3])
    except (ValueError, TypeError):
        raise Invalid(f"실행시각은 HH:MM 모양으로 넣으십시오: {v}") from None


def _b(v) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "y", "예")


def _snap(j: SyJob) -> dict:
    return {"run_time": j.run_time.strftime("%H:%M") if j.run_time else None, "run_weekday": j.run_weekday, "run_day": j.run_day,
            "interval_min": j.interval_min, "wait_max_min": j.wait_max_min, "use_yn": bool(j.use_yn)}


@screen("01-15")
class JobScreen(PmsScreen):
    module = "sy"
    menu_cd = "SET11"
    in_menu = True
    menu_label = "예약 작업"
    name = "예약 작업"
    kind = "설정"
    buttons = ["query", "save"]
    cond = [F("job_name", "예약명"), F("task_name", "작업명"), F("owner_doc", "담당 문서")]
    sheets = [Sheet(id="sheet1", label="예약 작업", key=["job_seq"], columns=COLS, row_add=False, row_delete=False)]
    actions = [Action(id="run_now", label="지금 실행", need="rw", scope="rows",
                      ask="고른 작업을 지금 한 번 실행합니다(예약 시각·선행 작업과 상관없이). 계속하시겠습니까?",
                      params=[F("run_params", "매개변수(이름=값, …)", "textarea")])]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(SyJob).order_by(SyJob.owner_doc, SyJob.run_time, SyJob.job_seq)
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
            d = {c.name: getattr(j, c.name, None) for c in COLS if c.name not in ("last_result", "param_names", "run_time")}
            d["run_time"] = j.run_time.strftime("%H:%M") if j.run_time else None
            r = runs.get(j.last_run_seq)
            d["last_result"] = code_name(r.pms_result_cd) if r is not None and r.pms_result_cd else None
            d["param_names"] = ", ".join(f"{f.name}({f.label})" for f in JOB_PARAMS.get(j.task_name, [])) or None
            rows.append(d)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        todo: list[tuple[SyJob, dict]] = []
        for i, row in enumerate(sheets.get("sheet1", [])):
            st = row.get("_state")
            if st in ("A", "D"):
                errs.add("sheet1", i, None, "예약 작업은 각 문서가 등록합니다. 여기서는 시각·대기 한도·사용만 바꿉니다.")
                continue
            if st != "U":
                continue
            j = s.get(SyJob, int(row.get("job_seq") or 0))
            if j is None:
                errs.add("sheet1", i, "job_seq", "이미 없는 예약 작업입니다. 다시 조회하십시오.")
                continue
            check_updated_at(j, row.get("updated_at"))
            new = {n: row.get(n) for n in EDITABLE if n in row}
            kind = code_name(j.job_kind_cd)
            try:
                rt = parse_hhmm(new["run_time"]) if "run_time" in new else j.run_time
            except Invalid as e:
                errs.add("sheet1", i, "run_time", e.message)
                continue
            wd = _int(new.get("run_weekday"), j.run_weekday) if "run_weekday" in new else j.run_weekday
            dd = _int(new.get("run_day"), j.run_day) if "run_day" in new else j.run_day
            iv = _int(new.get("interval_min"), j.interval_min) if "interval_min" in new else j.interval_min
            wm = _int(new.get("wait_max_min"), j.wait_max_min) if "wait_max_min" in new else j.wait_max_min
            if kind in ("매일", "매주", "매월") and rt is None:
                errs.add("sheet1", i, "run_time", f"{kind} 작업은 실행시각이 필수입니다.")
            if kind == "매주" and not (wd and 1 <= wd <= 7):
                errs.add("sheet1", i, "run_weekday", "요일은 1(월)~7(일)로 넣으십시오.")
            if kind == "매월" and not (dd and 1 <= dd <= 31):
                errs.add("sheet1", i, "run_day", "일자는 1~31로 넣으십시오(달의 끝을 넘으면 마지막 날).")
            if kind == "간격" and not (iv and iv >= 1):
                errs.add("sheet1", i, "interval_min", "간격은 1분 이상이어야 합니다.")
            if wm is None or not (0 <= wm <= 1440):
                errs.add("sheet1", i, "wait_max_min", "대기 한도는 0~1440분으로 넣으십시오.")
            use = _b(new["use_yn"]) if "use_yn" in new else bool(j.use_yn)
            todo.append((j, {"run_time": rt, "run_weekday": wd, "run_day": dd, "interval_min": iv, "wait_max_min": wm, "use_yn": use}))
        errs.raise_if_any("입력값을 확인하십시오.")
        now, changed = clock.now(), 0
        for j, new in todo:
            before = _snap(j)
            for n, v in new.items():
                setattr(j, n, v)
            s.flush()
            after = _snap(j)
            diff = [k for k in after if after[k] != before[k]]
            if not diff:
                continue
            changed += 1
            j.next_run_at = next_run_of(j, now) if j.use_yn else None
            audit("예약작업변경", "sy_job", j.job_seq, f"{j.task_name} {j.job_name}", {k: before[k] for k in diff},
                  {k: after[k] for k in diff}, session=s)
        s.flush()
        return {"key": None, "message": f"저장했습니다({changed}건 바뀜)." if changed else "바뀐 것이 없습니다."}

    # ---------- 지금 실행 ----------
    def action_run_now(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        if len(rows) != 1 or rows[0].get("job_seq") is None:
            raise Invalid("작업 한 행을 고르십시오.")
        if ctx.session.get(SyJob, int(rows[0]["job_seq"])) is None:
            raise NotFound("이미 없는 예약 작업입니다. 다시 조회하십시오.")
        out = run_now(ctx.session, int(rows[0]["job_seq"]), ctx.user.user_seq, (params or {}).get("run_params"))
        return {"message": f"실행했습니다(결과: {out['result'] or '알 수 없음'})." + (f" {out['detail']}" if out["detail"] else ""),
                "result": out}


def _int(v, default):
    if v in (None, ""):
        return None
    try:
        return int(v)
    except (ValueError, TypeError):
        return default
