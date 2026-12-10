"""`RP.DAILY` 현황 집계·색인 대조·데이터북(매일 05:30, 선행 `WD.QUAL.DAILY`·`CL.CALIB.DAILY`·`QI.DAILY`·`WO.DAILY`, MES 06 7.18절)과
일일 알림의 대상 추출 `RP-CREW-DAY`(7.19절).

## 단계 등록형 (정함)

`RP.DAILY`는 등록된 단계를 `order` 순으로 돈다. 추적·데이터북 에이전트는 자기 단계를 같은 작업에 더한다:

```python
from mes.modules.rp.jobs.daily import register_rp_step

def my_step(ctx: JobContext, base_date: date) -> dict | None:
    ...
    return {"processed": n, "warnings": w, "detail": "차이=2"}

register_rp_step(20, "색인 대조", my_step)              # 같은 order를 다시 등록하면 바꾼다(모듈 다시 불러오기)
register_rp_step(30, "데이터북", my_step, fail_as="warning")
```

- `fn(ctx, base_date)`: `base_date`는 **기준일**(매개변수 `base_date`가 없으면 어제 — 7.18절). `ctx.base_date`(실행일)와 다르다. 반환 dict의 키(모두 선택):
  `processed`(처리 수), `warnings`(경고 수), `errors`(오류 수), `detail`(`키=값 키=값` 글 — 06-15가 읽는다).
- 한 단계가 예외를 내면 그 단계만 되돌리고(세이브포인트) 다음 단계는 돈다. `fail_as="error"`(기본)면 실행 기록의 오류로, `"warning"`이면 경고로 센다
  (7.18절: 1 집계는 "그 표만 실패", 2 색인 대조는 "경고로 남기고", 3·4 데이터북은 "그 줄만 실패").
- **06-15 계약**: 실행 기록(`sy_job_run.mes_detail`)에 `기준일=yyyy-mm-dd / {order}.{단계 이름}({detail}) / …`로 남는다. 06-15는 단계 `20`의 `차이`,
  단계 `30`의 `생성`·`수집`·`점검`, 단계 `40`의 `감지`를 읽는다. 그 키 이름으로 `detail`을 쓰면 06-15가 보인다.

| order | 단계 (7.18절 번호) | 이 파일 |
|---|---|---|
| 10 | 1. 집계(`rp_build`) | 등록함 |
| 20 | 2. 계보 색인 매일 대조(7.3절) | 자리만 — 추적 에이전트가 등록 (`차이=n`) |
| 30 | 3. 데이터북 자동 생성·자동 모으기·점검(7.8·7.9절) | 자리만 — 데이터북 에이전트가 등록 (`생성=n 수집=n 점검=n`) |
| 40 | 4. 발행본 원본 변경 감시(7.13절) | 자리만 — 데이터북 에이전트가 등록 (`감지=n`) |

알림은 넣지 않는다. 06:30 `NT.DAILY`가 아래 추출 처리로 뽑는다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, timedelta

from sqlalchemy import select

from plant_common.db import current_session

from ...md.models import MdCrew
from ...nt.services import nt_extractor
from ...sy import services as _sy
from ...sy.job_services import JobContext, JobResult, job, purge
from ..calc_services import rp_build
from ..models import RpCrewDay

log = logging.getLogger("mes.rp")

Step = Callable[[JobContext, date], "dict | None"]
STEPS: dict[int, tuple[str, Step, str]] = {}
TASK = "RP.DAILY"

for _t in ("rp_crew_day", "rp_wo_day", "rp_plan_day", "rp_unit_day", "rp_qi_day"):  # 6.7절 머리말: `rp.keep_years`(년)가 지난 날의 행은 SY.LOG.PURGE가 지운다
    purge(_t, "work_date", "rp.keep_years", default=3)


def register_rp_step(order: int, name: str, fn: Step, *, fail_as: str = "error") -> None:
    """`RP.DAILY`에 단계를 더한다(머리말). `fail_as`는 단계가 예외를 낼 때 실행 기록에서 세는 방식(`error`·`warning`)."""
    if fail_as not in ("error", "warning"):
        raise ValueError("fail_as는 error·warning 중 하나입니다.")
    STEPS[int(order)] = (name, fn, fail_as)


def target_date(ctx: JobContext) -> date:
    """기준일: 매개변수 `base_date`, 없으면 어제(7.18절)."""
    v = (ctx.params or {}).get("base_date")
    if isinstance(v, str) and v.strip():
        return date.fromisoformat(v.strip()[:10])
    if isinstance(v, date):
        return v
    return ctx.base_date - timedelta(days=1)


def _plant_param(ctx: JobContext) -> int | None:
    v = (ctx.params or {}).get("plant_seq")
    return int(v) if v not in (None, "") else None


# ================================================================ 1 집계


def step_build(ctx: JobContext, base_date: date) -> dict:
    r = rp_build(base_date, plant_seq=_plant_param(ctx), session=ctx.session)
    n = r["rows"]
    detail = f"작업반={n['crew']} 작업지시={n['wo']} 생산계획={n['plan']} 호기={n['unit']} 품질={n['qi']}"
    if r["errors"]:
        detail += " 실패=" + ",".join(t for t, _ in r["errors"]) + " " + "; ".join(m for _, m in r["errors"])[:300]
    return {"processed": sum(n.values()), "errors": len(r["errors"]), "detail": detail}


register_rp_step(10, "집계", step_build)


# ================================================================ 작업 본문


@job("RP.DAILY", prereq=["WD.QUAL.DAILY", "CL.CALIB.DAILY", "QI.DAILY", "WO.DAILY"],
     params=[{"name": "base_date", "label": "기준일", "type": "date", "required": False}])
def rp_daily(ctx: JobContext) -> JobResult:
    """7.18절. 등록된 단계를 순서대로 돈다. 한 단계가 실패해도 다음 단계는 돈다."""
    s = ctx.session
    day = target_date(ctx)
    processed = warnings = errors = 0
    parts: list[str] = [f"기준일={day.isoformat()}"]
    for order in sorted(STEPS):
        name, fn, fail_as = STEPS[order]
        try:
            with s.begin_nested():
                r = fn(ctx, day) or {}
        except Exception as e:  # noqa: BLE001 — 한 단계의 실패가 다음 단계를 막지 않는다
            log.warning("RP.DAILY %s 단계 실패", name, exc_info=True)
            if fail_as == "warning":
                warnings += 1
            else:
                errors += 1
            msg = f"{type(e).__name__}: {e}".replace("(", "[").replace(")", "]")[:200]
            parts.append(f"{order}.{name}(실패 {msg})")
            continue
        processed += int(r.get("processed") or 0)
        warnings += int(r.get("warnings") or 0)
        errors += int(r.get("errors") or 0)
        detail = str(r.get("detail") or "").replace("(", "[").replace(")", "]")
        parts.append(f"{order}.{name}({detail})")
    return JobResult(processed=processed, warnings=warnings, errors=errors, detail=" / ".join(parts)[:2000])


# ================================================================ 일일 알림의 대상 추출 (7.19절)


@nt_extractor("RP-CREW-DAY")
def rp_ext_crew_day(base_date: date) -> list[tuple]:
    """전일(기준일 − 1) 실적이 있는 작업반. 수신자 작업반 POP 띠와 반장. dedup_key = 작업반 + 기준일. `RP.DAILY`가 만든 `rp_crew_day`를 읽는다."""
    s = current_session()
    day = base_date - timedelta(days=1)
    grade = _sy.code("1511", "사내", session=s)
    out = []
    for r in s.scalars(select(RpCrewDay).where(RpCrewDay.work_date == day, RpCrewDay.result_cnt > 0).order_by(RpCrewDay.crew_seq)):
        crew = s.get(MdCrew, r.crew_seq)
        if crew is None:
            continue
        recipients: list[tuple[str, int]] = [("C", crew.crew_seq)]
        leader = _sy.user_of_worker(crew.leader_worker_seq, session=s) if crew.leader_worker_seq else None
        if leader:
            recipients.append(("U", leader))
        params = {"crew_name": crew.crew_name, "work_date": day, "result_cnt": r.result_cnt, "work_mh": r.work_mh,
                  "stop_min": r.stop_min, "late_cnt": r.late_start + r.late_end}
        out.append((recipients, {"plant_seq": crew.plant_seq, "ref_table": "md_crew", "ref_seq": crew.crew_seq, "sec_grade": grade},
                    params, f"{crew.crew_seq}:{day.isoformat()}", None, None))
    return out
