"""03 실적(pp) 관리 화면(03-01~03-04·03-12)이 같이 쓰는 도우미.

- 데이터 권한(03 8.3절): 조회는 읽기 공장만(`need_read_plant`), 처리는 쓰기 공장만(`need_write_plant`). 03-01~03-04의 실적·작업이력·호출에는
  도면·성적서 내용이 없어 등급으로 거르지 않는다(5.13절 규칙 ②).
- 거절 예외(`PpReject`·`MtReject`)는 코드에 맞는 상태로 바꾼다: 404 `not_found`, 403 `forbidden`·`need_foreman`·`self_verify`, 422 입력 오류,
  그 밖은 409. 거절 코드는 응답 `code`에, `detail`은 `detail`에 남는다(POP 라우터와 같은 표 — `pp/pop/_common.py`).
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import AppError, Conflict, Forbidden, Invalid, NotFound
from plant_common.screen import ScreenContext
from plant_common.screen.values import to_json_value

from ...ifm.models import IfOutbox
from ...md.models import MdWorker
from ...md.screens._common import need_read_plant, need_write_plant, plant_cond, read_plants, truth  # noqa: F401
from ...mt import tag_services as ts
from ...mt.services import MtReject
from ..result_services import PpReject

FORBIDDEN = {"forbidden", "need_foreman", "foreman_invalid", "self_verify", "not_cutter"}
INVALID = {"time_invalid", "bad_qty", "bad_value", "need_reason", "need_src", "over_qty", "no_worker"}


def http(code: str, message: str, detail: dict | None = None) -> AppError:
    extra = {"detail": to_json_value(detail or {})}
    if code == "not_found":
        return NotFound(message or code, code=code, **extra)
    if code in FORBIDDEN:
        return Forbidden(message or code, code=code, **extra)
    if code in INVALID or code.startswith("need_"):
        return Invalid(message or code, code=code, **extra)
    return Conflict(message or code, code=code, **extra)


def run(fn, *a, **kw):
    """처리를 부르고 `PpReject`·`MtReject`를 HTTP 오류로 바꿔 던진다."""
    try:
        return fn(*a, **kw)
    except PpReject as e:
        raise http(e.code, e.message, e.detail) from None
    except MtReject as e:
        if isinstance(e, ts.MtBad):
            raise Invalid(e.message or e.code, code=e.code, detail=to_json_value(e.detail)) from None
        raise http(e.code, e.message, e.detail) from None


def like(v: Any) -> str:
    return f"%{str(v).strip()}%"


def flag(cond: dict, name: str, default: bool = False) -> bool:
    v = cond.get(name)
    if v is None or v == "":
        return default
    return truth(v)


def codes_of(v: Any) -> list[str]:
    """쉼표로 이은 여러 값 조회조건 → 목록."""
    return [x.strip() for x in str(v or "").split(",") if x.strip()]


def to_date(v: Any) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise Invalid("날짜 형식이 맞지 않습니다.") from None


def day_range(a: Any, b: Any) -> tuple[datetime | None, datetime | None]:
    """기간 `[a, b]`(날짜) → (시작 시각, 끝 시각(다음 날 0시, 미포함))."""
    d0, d1 = to_date(a), to_date(b)
    return (datetime.combine(d0, time.min) if d0 else None, datetime.combine(d1 + timedelta(days=1), time.min) if d1 else None)


def need_rows(rows: list[dict], key: str, what: str = "행") -> list[int]:
    ids = [int(r[key]) for r in rows if r.get(key) not in (None, "")]
    if not ids:
        raise Invalid(f"{what}을(를) 먼저 고르십시오.")
    return ids


def pctx(ctx: ScreenContext, **extra) -> dict:
    """관리 화면에서 부르는 처리의 `ctx`(`pp_save_result` 등). 경로 `관리화면`, 사용자 = 로그인한 사람."""
    return {"src_kind": "관리화면", "principal": ctx.user, **extra}


def my_worker(ctx: ScreenContext) -> int | None:
    return ctx.user.emp_seq


def worker_names(s: Session, seqs: set[int | None]) -> dict[int, str]:
    ids = {x for x in seqs if x}
    if not ids:
        return {}
    return {w: n for w, n in s.execute(select(MdWorker.worker_seq, MdWorker.worker_name).where(MdWorker.worker_seq.in_(ids)))}


def latest_send_states(s: Session, if_no: str, keys: list[str]) -> dict[str, str | None]:
    """연동 키 → 마지막 송신 건의 상태 이름(보낸 적 없으면 키가 없다)."""
    from ...sy import services as _sy

    out: dict[str, str | None] = {}
    if not keys:
        return out
    for o in s.scalars(select(IfOutbox).where(IfOutbox.if_no == if_no, IfOutbox.if_key.in_(keys)).order_by(IfOutbox.outbox_seq)):
        out[o.if_key] = _sy.code_name(o.state, session=s)
    return out


# ================================================================ 작업공수·이상 표시 (7.10절, 5.14·5.15절)


def day_hours(s: Session, crew_seq: int, at: datetime) -> Decimal | None:
    """그날 조업시간(시간, 휴게 제외). 01 `shift_of`로 `at`이 든 조업을 찾는다. 조업외면 None."""
    from ...md.services import shift_of

    try:
        sh = shift_of(crew_seq, at, session=s)
    except Exception:  # noqa: BLE001
        return None
    if not sh.get("start_at") or not sh.get("end_at"):
        return None
    brk = sum(((b["end_at"] - b["start_at"]).total_seconds() for b in sh.get("breaks") or []), 0.0)
    sec = (sh["end_at"] - sh["start_at"]).total_seconds() - brk
    return Decimal(str(round(sec / 3600, 2))) if sec > 0 else None


def ratio_limits(s: Session) -> tuple[Decimal, Decimal]:
    from ...sy import services as _sy

    return (Decimal(_sy.env("pp.labor_over_ratio", "1.2", session=s) or "1.2"), Decimal(_sy.env("pp.labor_under_ratio", "0.5", session=s) or "0.5"))


def person_days(s: Session, results: list) -> list[dict]:
    """작업일 × 작업자의 하루 합(취소 실적 제외). 열린 실적은 지금까지로 센다.
    `{work_date, worker_seq, crew_seq, results, work_min, stop_min, labor_hr, day_hours, ratio, overlap, other_crew, flags[]}`."""
    from collections import defaultdict

    from ...sy import services as _sy
    from .. import result_services as rs
    from ..models import PpResultWorker

    canceled, live = _sy.code("3501", "취소", session=s), _sy.code("3501", "작업중", session=s)
    over, under = ratio_limits(s)
    agg: dict[tuple, dict] = {}
    overlaps_by_result: dict[int, list] = {}
    for r in results:
        if r.status == canceled:
            continue
        calc = rs.compute(s, r, clock.now(), save=False) if r.status == live else None
        rows = list(s.scalars(select(PpResultWorker).where(PpResultWorker.result_seq == r.result_seq)))
        ov = overlaps_by_result.setdefault(r.result_seq, rs.overlaps_of(s, r))
        for w in rows:
            a = agg.setdefault((r.work_date, w.worker_seq), {"work_date": r.work_date, "worker_seq": w.worker_seq, "crew_seq": r.crew_seq,
                                                             "results": set(), "work_min": 0, "stop_min": 0, "labor_hr": Decimal(0), "day_hours": None,
                                                             "overlap": False, "other_crew": False, "flags": []})
            a["results"].add(r.result_seq)
            if calc is None:
                a["work_min"] += w.work_min or 0
                a["labor_hr"] += Decimal(str(w.labor_hr or 0))
            else:  # 열린 실적의 사람별 값은 저장 전이라 실적 합만 있다 — 사람 수로 나눈다
                n = max(len(rows), 1)
                a["work_min"] += int(calc["work_min"] // n)
                a["labor_hr"] += Decimal(str(calc["labor_hr"])) / n
            a["stop_min"] += (w.stop_min or 0) if calc is None else int(calc["stop_min"])
            a["other_crew"] = a["other_crew"] or bool(w.other_crew)
            if any(o["worker_seq"] == w.worker_seq for o in ov):
                a["overlap"] = True
            if a["day_hours"] is None:
                a["day_hours"] = day_hours(s, r.crew_seq, w.from_at)
    out = []
    for a in agg.values():
        a["results"] = len(a["results"])
        a["labor_hr"] = a["labor_hr"].quantize(Decimal("0.00001"))
        hrs = a["day_hours"]
        a["ratio"] = (a["labor_hr"] / hrs).quantize(Decimal("0.01")) if hrs else None
        if a["ratio"] is not None and a["ratio"] > over:
            a["flags"].append(f"공수 비율 초과({a['ratio']})")
        if a["ratio"] is not None and a["ratio"] < under:
            a["flags"].append(f"공수 비율 미달({a['ratio']})")
        if a["overlap"]:
            a["flags"].append("시각 겹침")
        if a["other_crew"]:
            a["flags"].append("다른 반 작업자")
        out.append(a)
    return sorted(out, key=lambda x: (x["work_date"], x["worker_seq"]))
