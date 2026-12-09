"""01-23 예약작업등록 (그룹웨어 01 5.23절, 4.7절, 7.15절) — 설정 성격의 입력 화면(시트 하나).

- 행은 각 문서가 `@job`으로 등록하고 seed로 넣는다. 추가·삭제는 409. 회색 칸(작업명·담당 문서·선행 작업·한도 지남·다음 실행·최근 결과)은 못 고친다
  (선행 관계와 한도 지남 동작은 4.7절의 seed로만 바뀐다). 고치는 칸: 예약명, 예약유형·실행시각·요일·일자·간격, 대기 한도, 주말 건너뜀, 사용, 비고.
- 예약유형은 매일·매주·매월·간격만 고른다(즉시·수신은 예약이 아니다). 매일·매주·매월은 실행시각이 필수, 매주는 요일 1(월)~7(일), 매월은 일자 1~31
  (달의 끝을 넘으면 마지막 날), 간격은 1분 이상. 대기 한도는 0~1440분.
- 저장하면 `다음 실행`을 다시 계산한다. 사용을 끄면 비우고, 다시 켜면 지금부터 계산한다(옛 시각으로 바로 돌지 않게).
- `SY.LOG.PURGE`는 사용을 끌 수 없다(보관 기간이 지난 개인 정보가 남지 않게, 422 `use_yn`).
- [지금실행]: 기능권한 `SY.JOB.RUN`(8.2절)이 있어야 한다. 예약유형·사용 여부와 상관없이 한 번 실행하고 실행구분 `수동`으로 남긴다
  (`plant_common.jobs.run_job(manual_by=)`). 실행기는 자기 세션으로 돌고 커밋한다. 지금 실행 중인 작업은 409.
- 변경은 `sy_job`의 변경 기록이 자동으로 남긴다. 화면 권한: `SYSADMIN` 읽고쓰기, `AUDIT` 읽기(8.1절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Conflict, Errors, Forbidden, Invalid, NotFound
from plant_common.jobs import next_run_of, run_job
from plant_common.screen import Action, ChangeLog, F, Screen, ScreenContext, Sheet, apply, check_updated_at, screen

from ..models import SyJob, SyJobRun
from ..sys_services import NO_DISABLE, SCHEDULED, hhmm, parse_hhmm

COLS = [
    F("job_seq", "예약 작업", "int", hidden=True),
    F("job_name", "예약명", required=True, width=200),
    F("task_name", "작업명", readonly=True, width=170),
    F("owner_doc", "담당 문서", readonly=True, width=70),
    F("job_kind", "예약유형", "code", major="1519", required=True, width=80),
    F("run_time", "실행시각", width=80),
    F("run_weekday", "요일", "int", width=50),
    F("run_day", "일자", "int", width=50),
    F("interval_min", "간격(분)", "int", width=70),
    F("prereq_tasks", "선행 작업", readonly=True, width=240),
    F("wait_max_min", "대기 한도(분)", "int", width=90),
    F("timeout_action", "한도 지남", readonly=True, width=80),
    F("skip_weekend", "주말 건너뜀", "check", width=80),
    F("use_yn", "사용", "check", default=True, width=60),
    F("next_run_at", "다음 실행", "datetime", readonly=True, width=140),
    F("last_result", "최근 결과", readonly=True, width=80),
    F("remark", "비고", width=200),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("01-23")
class JobScreen(Screen):
    module = "sy"
    name = "예약작업등록"
    kind = "설정"
    buttons = ["query", "save"]  # 5.23절: 조회, 저장, [지금실행]
    cond = [F("job_name", "예약명"), F("task_name", "작업명"), F("owner_doc", "담당 문서")]
    change_log = ChangeLog(tables=["sy_job"], key="job_seq")
    sheets = [Sheet(id="sheet1", label="예약 작업", key=["job_seq"], columns=COLS, row_add=False, row_delete=False)]
    actions = [Action(id="run_now", label="지금실행", need="rw", scope="rows", action_cd="SY.JOB.RUN",
                      ask="고른 작업을 지금 한 번 실행합니다(예약 시각과 상관없이). 계속하시겠습니까?")]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(SyJob).order_by(SyJob.owner_doc, SyJob.job_seq)
        if (cond.get("job_name") or "").strip():
            q = q.where(SyJob.job_name.contains(cond["job_name"].strip()))
        if (cond.get("task_name") or "").strip():
            q = q.where(SyJob.task_name.contains(cond["task_name"].strip()))
        if (cond.get("owner_doc") or "").strip():
            q = q.where(SyJob.owner_doc == cond["owner_doc"].strip())
        jobs = list(s.scalars(q))
        runs = {r.run_seq: r for r in s.scalars(select(SyJobRun).where(SyJobRun.run_seq.in_({j.last_run_seq for j in jobs if j.last_run_seq} or [-1])))}
        rows = []
        for j in jobs:
            d = {c.name: getattr(j, c.name, None) for c in COLS if c.name not in ("last_result", "run_time")}
            d["run_time"] = hhmm(j.run_time)
            r = runs.get(j.last_run_seq)
            d["last_result"] = code_name(r.gw_result, session=s) if r else None
            rows.append(d)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        n = 0
        for i, r in enumerate(sheets.get("sheet1", [])):
            st = r.get("_state")
            if st in ("A", "D"):
                raise Conflict("예약 작업은 각 문서가 seed로 넣습니다. 여기서는 시각·대기 한도·사용만 바꿉니다.")
            if st != "U":
                continue
            j = s.get(SyJob, r.get("job_seq"))
            if j is None:
                errs.add("sheet1", i, "job_seq", "없는 예약 작업입니다. 다시 조회하십시오.")
                continue
            check_updated_at(j, r.get("updated_at"))
            before = errs.items[:]
            vals = self._check(r, j, i, errs)
            if len(errs.items) > len(before):
                continue
            was_use = bool(j.use_yn)
            apply(j, {**{k: v for k, v in r.items() if k != "run_time"}, **vals}, COLS, is_new=False)
            j.run_time = vals["run_time"]
            now = clock.now()
            if not j.use_yn:
                j.next_run_at = None
            else:
                changed_timing = (not was_use) or any(k in r for k in ("job_kind", "run_time", "run_weekday", "run_day", "interval_min"))
                if changed_timing or j.next_run_at is None:
                    j.next_run_at = next_run_of(j, now)
            n += 1
        errs.raise_if_any()
        s.flush()
        return {"key": None, "message": f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."}

    def _check(self, r: dict, j: SyJob, i: int, errs: Errors) -> dict:
        """한 줄의 검사. 정리한 값(`run_time` 포함)을 돌려준다."""

        def num(field, default):
            if field not in r:  # 요청에 없으면 그대로, 있는데 비었으면 지운 것이다
                return default
            v = r[field]
            return None if v in (None, "") else int(v)

        kind = code_name(r.get("job_kind")) if r.get("job_kind") else code_name(j.job_kind)
        vals: dict = {"run_time": j.run_time}
        if kind not in SCHEDULED:
            errs.add("sheet1", i, "job_kind", "예약유형은 매일·매주·매월·간격 중에서 고르십시오.")
            return vals
        if "job_name" in r and not (r.get("job_name") or "").strip():
            errs.add("sheet1", i, "job_name", "예약명은 필수 항목입니다.")
        elif (r.get("job_name") or "") and len(r["job_name"].strip()) > 50:
            errs.add("sheet1", i, "job_name", "예약명은 50자까지입니다.")
        try:
            vals["run_time"] = parse_hhmm(r["run_time"]) if "run_time" in r else j.run_time
        except ValueError as e:
            errs.add("sheet1", i, "run_time", str(e))
            return vals
        if kind in ("매일", "매주", "매월") and vals["run_time"] is None:
            errs.add("sheet1", i, "run_time", f"{kind} 작업은 실행시각이 필수입니다.")
        wd, day, iv = num("run_weekday", j.run_weekday), num("run_day", j.run_day), num("interval_min", j.interval_min)
        if kind == "매주" and not (wd and 1 <= wd <= 7):
            errs.add("sheet1", i, "run_weekday", "요일은 1(월)~7(일)로 넣으십시오.")
        if kind == "매월" and not (day and 1 <= day <= 31):
            errs.add("sheet1", i, "run_day", "일자는 1~31로 넣으십시오(달의 끝을 넘으면 마지막 날).")
        if kind == "간격" and not (iv and iv >= 1):
            errs.add("sheet1", i, "interval_min", "간격은 1분 이상이어야 합니다.")
        wait = num("wait_max_min", j.wait_max_min)
        if wait is None or not 0 <= wait <= 1440:
            errs.add("sheet1", i, "wait_max_min", "대기 한도는 0~1440분입니다.")
        use = bool(r["use_yn"]) if r.get("use_yn") is not None else bool(j.use_yn)
        if not use and j.task_name in NO_DISABLE:
            errs.add("sheet1", i, "use_yn", f"{j.job_name}({j.task_name})은(는) 사용을 끌 수 없습니다. 보관 기간이 지난 개인 정보가 남지 않게 하는 작업입니다.")
        return vals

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
        # 실행기는 자기 세션으로 한 번 돌고 커밋한다. 이 요청의 트랜잭션에는 쓰지 않았다.
        run_seq = run_job(j.job_seq, manual_by=ctx.user.user_seq)
        ctx.session.expire_all()
        run = ctx.session.get(SyJobRun, run_seq)
        result = (code_name(run.gw_result, session=ctx.session) if run else None) or "알 수 없음"
        detail = (run.gw_detail if run else None) or ""
        msg = f"실행했습니다(결과: {result})." + (f" {detail}" if detail else "")
        return {"message": msg, "result": {"run_seq": run_seq, "gw_result": result, "gw_detail": detail,
                                           "processed_count": run.processed_count if run else None,
                                           "error_count": run.error_count if run else None}}
