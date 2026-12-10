"""용접사·자격(WPQ)·연속성과 자격 상태 판정 — MES 04 7.3~7.6절, 4.3절, 9.3절 `welder_check`·`welder_log`.

화면 04-04·04-05·04-06, POP P04-08, 매일 배치 `WD.QUAL.DAILY`(`jobs/qual_daily.py`)가 쓴다. `mes.core`를 import하지 않는다(순환 방지).
세션 규약은 `mes/core.py` 머리말과 같다(키워드 `session=`, 커밋하지 않음). 작업자 인자 `who`에는 `Principal`이나 작업자 키를 넘긴다.

## 용접 기록(패스) 에이전트가 부르는 처리

| 처리 | 설명 |
|---|---|
| `welder_of(worker_seq)` | 작업자 → `WdWelder` 또는 None |
| `continuity_touch(worker_seq, process, used_date, *, joint_no, wo_no, user_seq)` | [패스 시작] 저장 때(7.4절): 그날 (용접사, 프로세스) 용접기록 줄을 만들거나 패스 수를 올리고 상태를 다시 판정 |
| `continuity_untouch(worker_seq, process, used_date, *, joint_no, user_seq)` | 패스 취소: 패스 수를 줄이고 0이면 그 줄을 `정정`("패스 취소") |
| `wpq_match(wpq, cond)` | 7.3절 순수 판정(WPQ 범위 대조). `cond` 키는 `wps_match`와 같다(`thk_mm`, `od_mm`, `position`/`weld_position`, `f_no`, `backing`) |
| `wpq_covers(worker_seq, process, cond, d)` | 그 용접사의 유효 WPQ 중 `cond`를 덮는 것(가장 최근 시험일) 또는 None |
| `welder_check(...)`, `welder_log(...)` | 9.3절(본문. `services.py`가 부른다) |
| `qual_judge(welder_seq, process, d)` (= `qual_state_of`) | 7.4절 한 계산 |

## 정한 것
- 개월 더하기는 같은 날짜, 그 달에 없으면 말일(7.4절). 기간·임박 일수는 설정(`wd.continuity_months`, `wd.qual_warn_days`)에서 읽는다.
- 시험일이 d보다 늦은 WPQ는 d의 판정에서 뺀다(미래 기준 판정은 오늘까지의 기록으로만 사슬을 만든다).
- 이력(`wd_qual_hist`)은 상태·마지막 사용일·만료일 중 하나가 바뀔 때, 그리고 WPQ 등록·취소·해제·수동기록 승인·정정 때 남긴다. 사건 `등록`은 쓰지 않는다
  (이력에 프로세스가 필요해 용접사 등록 자체는 01 변경 기록 `wd_welder`가 맡는다).
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, Errors, Forbidden, Invalid, NotFound

from ..md.models import MdWorker
from ..md.services import crew_leader, worker_active
from ..nt.services import nt_put
from ..sy import attach_services as att
from ..sy.services import Who, _s, code, code_name, env_int, group_members, has_func, system_user
from .models import WdWelder, WdWelderLog, WdWpq, WdQualHist, WdQualState, WdWpsLayer, WdWpsCombo, WdWpsRev
from .wps_services import process_names, wps_current_rev

OWNER_DOC = "04"
FN_WELDER_EDIT, FN_QUAL_CANCEL, FN_LOG_MANUAL, FN_LOG_APPROVE = "WD.WELDER.EDIT", "WD.QUAL.CANCEL", "WD.LOG.MANUAL", "WD.LOG.APPROVE"
STATES = ("유효", "만료임박", "만료", "취소", "자격없음")
BAD = ("만료", "취소", "자격없음")
WPQ_FIELDS = ("wpq_no", "process", "test_kind", "test_date", "test_wps_rev_seq", "cp_p_no", "cp_thk_mm", "cp_od_mm", "cp_position", "cp_f_no",
              "cp_backing", "test_method", "result", "witness", "test_org", "rng_thk_max_mm", "rng_od_min_mm", "rng_positions", "rng_f_nos",
              "rng_backing", "rng_p_nos", "sec_grade", "data_origin")
WPQ_EDITABLE = ("test_wps_rev_seq", "cp_p_no", "cp_thk_mm", "cp_od_mm", "cp_position", "cp_f_no", "cp_backing", "test_method", "witness",
                "test_org", "rng_thk_max_mm", "rng_od_min_mm", "rng_positions", "rng_f_nos", "rng_backing", "rng_p_nos")


# ================================================================ 작은 도우미


def add_months(d: date, n: int) -> date:
    """같은 날짜의 n개월 뒤. 그 달에 그 날이 없으면 그 달 말일(7.4절)."""
    m = d.month - 1 + n
    y, mo = d.year + m // 12, m % 12 + 1
    last = [31, 29 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][mo - 1]
    return date(y, mo, min(d.day, last))


def _day(d: Any) -> date:
    if d is None:
        return clock.today()
    return d.date() if isinstance(d, datetime) else d


def _dec(v: Any) -> Decimal | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        return Decimal(str(v).replace(",", ""))
    except InvalidOperation:
        raise Invalid(f"숫자가 아닙니다: {v}") from None


def _user(who: Who, s: Session) -> int | None:
    return att._actor(who, s)[0]


def process_cd(v: Any, s: Session, *, soft: bool = False) -> str | None:
    """프로세스 이름(GTAW)·코드값 → 코드값. 알 수 없으면 `soft`는 None, 아니면 422."""
    t = str(v or "").strip()
    names = process_names(s)
    if len(t) == 7 and t.isdigit() and t in names.values():
        return t
    if t.upper() in names:
        return names[t.upper()]
    if soft:
        return None
    raise Invalid(f"프로세스는 {', '.join(names)} 중에서 고르십시오: {v}")


def welder_of(worker_seq: int | None, *, session: Session | None = None) -> WdWelder | None:
    """작업자 키 → 용접사 행(없으면 None)."""
    if worker_seq is None:
        return None
    return _s(session).scalars(select(WdWelder).where(WdWelder.worker_seq == worker_seq)).first()


def welder_by_stamp(stamp_no: str, *, session: Session | None = None) -> WdWelder | None:
    return _s(session).scalars(select(WdWelder).where(WdWelder.stamp_no == str(stamp_no).strip())).first()


def _csv(v: Any) -> set[str]:
    return {x.strip().upper() for x in re.split(r"[,\s·]+", str(v or "")) if x.strip()}


# ================================================================ 7.3 자격 범위 대조


def wpq_match(wpq: WdWpq, cond: dict) -> dict:
    """7.3절 순수 판정. `cond`에 없거나 None인 키는 대조하지 않는다.

    | 키 | 대조 | 어긋나면 `code` |
    |---|---|---|
    | `thk_mm` | `rng_thk_max_mm`가 NULL이거나 이음 두께 ≤ 상한 | `WD_QUAL_THK` |
    | `od_mm` | `rng_od_min_mm`가 NULL이거나 외경 ≥ 하한 | `WD_QUAL_OD` |
    | `position`, `weld_position` | 자세가 `rng_positions` 안(**범위가 비면 범위 밖** — 두께·외경만 NULL이 무제한이다) | `WD_QUAL_POSITION` |
    | `f_no` | `rng_f_nos` 안(**범위가 비면 범위 밖**) | `WD_QUAL_FNO` |
    | `backing` | `rng_backing`이 비었거나 `있음·없음`이거나 같음 | `WD_QUAL_BACKING` |

    모재 P번호 범위(`rng_p_nos`)는 글로만 두고 대조하지 않는다(7.3절). 반환 `{ok, fails: [{field, code, message}]}`.
    """
    fails: list[dict] = []

    def fail(field: str, c: str, msg: str) -> None:
        fails.append({"field": field, "code": c, "message": msg})

    thk, od = _dec(cond.get("thk_mm")), _dec(cond.get("od_mm"))
    if thk is not None and wpq.rng_thk_max_mm is not None and thk > wpq.rng_thk_max_mm:
        fail("thk_mm", "WD_QUAL_THK", f"두께 {thk}mm가 자격 범위(상한 {wpq.rng_thk_max_mm}mm)를 넘습니다.")
    if od is not None and wpq.rng_od_min_mm is not None and od < wpq.rng_od_min_mm:
        fail("od_mm", "WD_QUAL_OD", f"외경 {od}mm가 자격 범위(하한 {wpq.rng_od_min_mm}mm)보다 작습니다.")
    for key in ("position", "weld_position"):
        v = cond.get(key)
        if v not in (None, "") and str(v).strip().upper() not in _csv(wpq.rng_positions):  # 빈 범위 = 덮는 자세 없음(7.3절)
            fail(key, "WD_QUAL_POSITION", f"자세 {str(v).strip().upper()}이(가) 자격 범위({wpq.rng_positions or '범위 없음'}) 밖입니다.")
    f = cond.get("f_no")
    if f not in (None, "") and str(f).strip().upper() not in _csv(wpq.rng_f_nos):  # 빈 범위 = 덮는 F번호 없음(7.3절)
        fail("f_no", "WD_QUAL_FNO", f"F번호 {str(f).strip()}이(가) 자격 범위({wpq.rng_f_nos or '범위 없음'}) 밖입니다.")
    b = cond.get("backing")
    if b not in (None, "") and wpq.rng_backing and wpq.rng_backing.strip() not in ("있음·없음", "있음,없음", "있음/없음", str(b).strip()):
        fail("backing", "WD_QUAL_BACKING", f"백킹 {b}이(가) 자격 범위({wpq.rng_backing}) 밖입니다.")
    return {"ok": not fails, "fails": fails}


def _valid_wpqs(s: Session, welder_seq: int, process: str, d: date | None = None) -> list[WdWpq]:
    q = select(WdWpq).where(WdWpq.welder_seq == welder_seq, WdWpq.process == process, WdWpq.status == code("4519", "유효", session=s))
    if d is not None:
        q = q.where(WdWpq.test_date <= d)
    return list(s.scalars(q.order_by(WdWpq.test_date.desc(), WdWpq.wpq_seq.desc())))


def wpq_covers(worker_seq: int, process: str, cond: dict, d: date | None = None, *, session: Session | None = None) -> WdWpq | None:
    """7.3절 `wpq_covers`: 그 용접사의 그 프로세스 유효 WPQ 중 `cond`를 모두 덮는 것(가장 최근 시험일). 없으면 None."""
    s = _s(session)
    w, pc = welder_of(worker_seq, session=s), process_cd(process, s, soft=True)
    if w is None or pc is None:
        return None
    for p in _valid_wpqs(s, w.welder_seq, pc, _day(d)):
        if wpq_match(p, cond)["ok"]:
            return p
    return None


# ================================================================ 7.4 판정


def qual_judge(welder_seq: int, process: str, d: date | datetime | None = None, *, session: Session | None = None) -> dict:
    """7.4절 사용일 사슬 판정(읽기만). 반환 `{state, last_used_date, last_used_src, expire_date, gov_wpq_seq, gov_wpq_no, cancel}`.

    `state`는 4503 이름. `cancel`은 `취소` 판정일 때 가장 최근 취소 WPQ의 `{date, reason}`."""
    s = _s(session)
    d = _day(d)
    pc = process_cd(process, s)
    out = {"state": "자격없음", "last_used_date": None, "last_used_src": None, "expire_date": None, "gov_wpq_seq": None,
           "gov_wpq_no": None, "cancel": None}
    wpqs = list(s.scalars(select(WdWpq).where(WdWpq.welder_seq == welder_seq, WdWpq.process == pc)))
    st = {n: code("4519", n, session=s) for n in ("유효", "취소", "불합격")}
    valid = sorted([w for w in wpqs if w.status == st["유효"] and w.test_date <= d], key=lambda w: (w.test_date, w.wpq_seq))
    if not valid:
        canceled = sorted([w for w in wpqs if w.status == st["취소"]], key=lambda w: (w.canceled_at or datetime.min, w.wpq_seq))
        if canceled and not any(w.status == st["유효"] for w in wpqs):
            last = canceled[-1]
            out.update(state="취소", cancel={"date": last.canceled_at.date() if last.canceled_at else None, "reason": last.cancel_reason})
        return out
    gov = valid[-1]
    n = env_int("wd.continuity_months", 6, session=s)
    warn = env_int("wd.qual_warn_days", 30, session=s)
    start = gov.test_date
    expire, last_used = add_months(start, n), start
    logs = list(s.scalars(select(WdWelderLog).where(
        WdWelderLog.welder_seq == welder_seq, WdWelderLog.process == pc, WdWelderLog.approval == code("4507", "승인", session=s),
        WdWelderLog.is_corrected == False, WdWelderLog.used_date > start, WdWelderLog.used_date <= d)  # noqa: E712
        .order_by(WdWelderLog.used_date, WdWelderLog.log_seq)))
    for lg in logs:
        if lg.used_date >= expire:  # 만료일 이후의 사용은 사슬을 잇지 않는다(이후 날짜도 마찬가지)
            break
        expire = max(expire, add_months(lg.used_date, n))
        last_used = lg.used_date
    day_logs = [lg for lg in logs if lg.used_date == last_used]
    if day_logs:
        rank = {"용접기록": 0, "수동기록": 1, "자격시험": 2}
        src = sorted(day_logs, key=lambda lg: rank.get(code_name(lg.src_kind, session=s), 9))[0].src_kind
    else:
        src = code("4506", "자격시험", session=s)
    state = "만료" if d >= expire else ("만료임박" if (expire - d).days <= warn else "유효")
    out.update(state=state, last_used_date=last_used, last_used_src=src, expire_date=expire, gov_wpq_seq=gov.wpq_seq, gov_wpq_no=gov.wpq_no)
    return out


qual_state_of = qual_judge


def _hist(s: Session, welder_seq: int, process: str, event: str, frm: str | None, to: str | None, j: dict, reason: str, *,
          ref: tuple[str, int] | None = None, by_user: int | None = None, job_run_seq: int | None = None) -> WdQualHist:
    h = WdQualHist(welder_seq=welder_seq, process=process, event=code("4516", event, session=s),
                   from_state=code("4503", frm, session=s) if frm else None, to_state=code("4503", to, session=s) if to else None,
                   last_used_date=j.get("last_used_date"), expire_date=j.get("expire_date"), reason=(reason or "")[:500],
                   ref_table=ref[0] if ref else None, ref_seq=ref[1] if ref else None, by_user=by_user, job_run_seq=job_run_seq,
                   at=clock.now().replace(microsecond=0))
    s.add(h)
    s.flush()
    return h


def qual_refresh(welder_seq: int, process: str, *, event: str | None = None, reason: str = "", by_user: int | None = None,
                 ref: tuple[str, int] | None = None, job_run_seq: int | None = None, today: date | None = None,
                 session: Session | None = None) -> dict:
    """오늘 기준으로 다시 판정해 `wd_qual_state`를 고친다(없으면 만든다). 상태·마지막 사용일·만료일이 바뀌었거나 `event`를 주면
    `wd_qual_hist`를 남긴다(`event`가 없으면 `판정변경`). 반환 `{**판정, changed, from_state}`."""
    s = _s(session)
    pc = process_cd(process, s)
    j = qual_judge(welder_seq, pc, today, session=s)
    row = s.get(WdQualState, (welder_seq, pc))
    old_state = code_name(row.qual_state, session=s) if row else None
    now = clock.now().replace(microsecond=0)
    new_cd = code("4503", j["state"], session=s)
    changed = row is None or (row.qual_state, row.last_used_date, row.expire_date) != (new_cd, j["last_used_date"], j["expire_date"])
    if row is None:
        row = WdQualState(welder_seq=welder_seq, process=pc, qual_state=new_cd, judged_at=now)
        s.add(row)
    row.qual_state, row.last_used_date, row.expire_date = new_cd, j["last_used_date"], j["expire_date"]
    row.last_used_src, row.gov_wpq_seq, row.judged_at = j["last_used_src"], j["gov_wpq_seq"], now
    if job_run_seq is not None:
        row.judged_job_run_seq = job_run_seq
    s.flush()
    if changed or event:
        _hist(s, welder_seq, pc, event or "판정변경", old_state, j["state"], j, reason or ("판정 결과가 바뀜" if changed else ""),
              ref=ref, by_user=by_user, job_run_seq=job_run_seq)
    return {**j, "changed": changed, "from_state": old_state}


# ================================================================ 연속성 기록 (용접 기록 출처)


def _src(name: str, s: Session) -> str:
    return code("4506", name, session=s)


def continuity_touch(worker_seq: int, process: str, used_date: date | datetime, *, joint_no: str | None = None, wo_no: str | None = None,
                     user_seq: int | None = None, src: str = "용접기록", session: Session | None = None) -> dict | None:
    """[패스 시작] 저장 때(7.4절): (용접사, 프로세스, 사용일, 용접기록) 한 줄을 만들거나 패스 수를 올리고 상태를 다시 판정한다.
    용접사가 아니면 None. 반환 `{log_seq, pass_count, **판정}`."""
    s = _s(session)
    w = welder_of(worker_seq, session=s)
    if w is None:
        return None
    pc, day = process_cd(process, s), _day(used_date)
    sysu = user_seq if user_seq is not None else system_user("SYSTEM", session=s)
    lg = s.scalars(select(WdWelderLog).where(WdWelderLog.welder_seq == w.welder_seq, WdWelderLog.process == pc, WdWelderLog.used_date == day,
                                             WdWelderLog.src_kind == _src(src, s))).first()
    now = clock.now().replace(microsecond=0)
    if lg is None:
        lg = WdWelderLog(welder_seq=w.welder_seq, process=pc, used_date=day, src_kind=_src(src, s), pass_count=0,
                         approval=code("4507", "승인", session=s), entered_by=sysu, entered_at=now, is_corrected=False)
        s.add(lg)
    elif lg.is_corrected:  # 정정됐던 줄에 새 패스가 생기면 되살린다
        lg.is_corrected, lg.correct_reason, lg.pass_count = False, None, 0
    lg.pass_count += 1
    if joint_no:
        lg.first_joint_no = lg.first_joint_no or joint_no
        lg.last_joint_no = joint_no
    if wo_no:
        nos = [x for x in (lg.wo_nos or "").split(",") if x]
        if wo_no not in nos:
            nos.append(wo_no)
        lg.wo_nos = ",".join(nos)[:200]
    s.flush()
    r = qual_refresh(w.welder_seq, pc, by_user=sysu, ref=("wd_welder_log", lg.log_seq), reason="용접 기록으로 사용일 갱신", session=s)
    return {"log_seq": lg.log_seq, "pass_count": lg.pass_count, **r}


def continuity_untouch(worker_seq: int, process: str, used_date: date | datetime, *, joint_no: str | None = None, user_seq: int | None = None,
                       session: Session | None = None) -> dict | None:
    """패스 취소(7.4절): 그날의 패스 수를 줄이고 0이면 그 줄을 `정정`(사유 "패스 취소")으로 둔다."""
    s = _s(session)
    w = welder_of(worker_seq, session=s)
    if w is None:
        return None
    pc, day = process_cd(process, s), _day(used_date)
    lg = s.scalars(select(WdWelderLog).where(WdWelderLog.welder_seq == w.welder_seq, WdWelderLog.process == pc, WdWelderLog.used_date == day,
                                             WdWelderLog.src_kind == _src("용접기록", s), WdWelderLog.is_corrected == False)).first()  # noqa: E712
    if lg is None:
        return None
    lg.pass_count = max(0, lg.pass_count - 1)
    if lg.pass_count == 0:
        lg.is_corrected, lg.correct_reason = True, "패스 취소"
    s.flush()
    by = user_seq if user_seq is not None else system_user("SYSTEM", session=s)
    r = qual_refresh(w.welder_seq, pc, event="정정" if lg.is_corrected else None, by_user=by, ref=("wd_welder_log", lg.log_seq),
                     reason="패스 취소", session=s)
    return {"log_seq": lg.log_seq, "pass_count": lg.pass_count, **r}


# ================================================================ 용접사 등록 (04-04)


def welder_register(data: dict, who: Who, *, session: Session | None = None) -> WdWelder:
    """용접사 등록: 01 작업자 + 스탬프. 스탬프·작업자 중복은 거절. `WD.WELDER.EDIT`는 화면이 본다."""
    s = _s(session)
    errs = Errors()
    stamp = str(data.get("stamp_no") or "").strip()
    wk = s.get(MdWorker, int(data["worker_seq"])) if data.get("worker_seq") else None
    if wk is None or wk.erp_deleted:
        errs.add("head", None, "worker_seq", "작업자를 고르십시오.")
    elif welder_of(wk.worker_seq, session=s) is not None:
        errs.add("head", None, "worker_seq", "이미 용접사로 등록된 작업자입니다.")
    if not stamp:
        errs.add("head", None, "stamp_no", "스탬프를 넣으십시오(예 W-07).")
    elif len(stamp) > 10:
        errs.add("head", None, "stamp_no", "스탬프는 10자까지입니다.")
    elif welder_by_stamp(stamp, session=s) is not None:
        errs.add("head", None, "stamp_no", f"스탬프 {stamp}은(는) 이미 쓰고 있습니다.")
    errs.raise_if_any()
    uid = _user(who, s)
    w = WdWelder(worker_seq=wk.worker_seq, stamp_no=stamp, status=code("4517", "사용", session=s), registered_at=clock.today(),
                 stamp_assigned_by=uid or 0, remark=(data.get("remark") or None))
    s.add(w)
    s.flush()
    return w


def welder_update(w: WdWelder, data: dict, *, session: Session | None = None) -> WdWelder:
    """스탬프·비고 고치기(스탬프 중복 불가)."""
    s = _s(session)
    if "stamp_no" in data and str(data["stamp_no"] or "").strip() and str(data["stamp_no"]).strip() != w.stamp_no:
        stamp = str(data["stamp_no"]).strip()
        other = welder_by_stamp(stamp, session=s)
        if other is not None and other.welder_seq != w.welder_seq:
            raise Invalid(f"스탬프 {stamp}은(는) 이미 쓰고 있습니다.", [])
        w.stamp_no = stamp[:10]
    if "remark" in data:
        w.remark = (data.get("remark") or None)
    s.flush()
    return w


def welder_set_status(welder_seq: int, status: str, *, session: Session | None = None) -> WdWelder:
    """[정지]·[사용]. 자격 기록은 그대로 둔다(4.3절)."""
    s = _s(session)
    w = s.get(WdWelder, welder_seq)
    if w is None:
        raise NotFound("없는 용접사입니다.")
    if code_name(w.status, session=s) == status:
        raise Conflict(f"이미 {status} 상태입니다.")
    w.status = code("4517", status, session=s)
    s.flush()
    return w


# ================================================================ WPQ (7.6절)


def _check_wpq(s: Session, d: dict, errs: Errors, row: int | None, *, new: bool) -> None:
    def need(name: str, label: str) -> None:
        if d.get(name) in (None, ""):
            errs.add("wpq", row, name, f"{label}을(를) 넣으십시오.")

    for n, lab in (("wpq_no", "WPQ 번호"), ("process", "프로세스"), ("test_kind", "시험구분"), ("test_date", "시험일"),
                   ("result", "결과"), ("witness", "감독자"), ("cp_thk_mm", "시험편 두께")):
        need(n, lab)
    if d.get("test_date") and d["test_date"] > clock.today():
        errs.add("wpq", row, "test_date", "시험일이 오늘보다 늦을 수 없습니다.")
    if d.get("result") and code_name(d["result"], session=s) not in ("합격", "불합격"):
        errs.add("wpq", row, "result", "결과는 합격·불합격 중에서 고르십시오.")


def _new_group(s: Session, wpq: WdWpq, group: int | None) -> int:
    if group:
        attg = att._group_row(s, group)
        if attg.src_table not in (None, "wd_wpq"):
            raise Invalid("이 WPQ에 붙일 수 없는 첨부 묶음입니다.")
        # 요청이 준 묶음 키의 소유 확인(M1): 용접사마다 묶음 하나를 WPQ들이 함께 쓰므로(12절) 그 용접사의 WPQ가 쓰는 묶음이거나
        # 아직 어느 문서에도 붙지 않은 묶음만 받는다. 다른 용접사의 WPQ나 다른 문서가 쓰는 묶음이면 거절한다.
        if s.scalars(select(WdWpq.wpq_seq).where(WdWpq.attach_group_seq == group, WdWpq.welder_seq != wpq.welder_seq)).first():
            raise Invalid("다른 용접사의 WPQ에 붙은 첨부 묶음입니다.")
        if attg.src_seq is not None:
            owner = s.get(WdWpq, attg.src_seq)
            if owner is None or owner.welder_seq != wpq.welder_seq:
                raise Invalid("다른 문서에 붙은 첨부 묶음입니다.")
        attg.src_table = "wd_wpq"
        if attg.src_seq is None:
            attg.src_seq = wpq.wpq_seq
        return group
    return att.attach_new_group(OWNER_DOC, "wd_wpq", wpq.wpq_seq, wpq.sec_grade, wpq.data_origin, session=s)


def welder_wpq_group(welder_seq: int, *, session: Session | None = None) -> int | None:
    """그 용접사의 WPQ들이 함께 쓰는 파일 묶음(화면 틀의 첨부 탭이 머리 하나에 묶음 하나라서 용접사마다 하나, 12절)."""
    return _s(session).scalar(select(WdWpq.attach_group_seq).where(WdWpq.welder_seq == welder_seq, WdWpq.attach_group_seq > 0)
                              .order_by(WdWpq.wpq_seq).limit(1))


def wpq_create(welder_seq: int, data: dict, who: Who, *, attach_group_seq: int | None = None, row: int | None = None,
               session: Session | None = None) -> WdWpq:
    """[WPQ 추가](7.6절). 결과 `합격`이면 WPQ `유효` + 연속성 `자격시험` 줄(승인) + 상태 다시 판정, `불합격`이면 WPQ `불합격`으로 남고 상태는 그대로.
    파일(WPQ 양식·시험 성적)은 필수: 용접사의 묶음에 파일이 있어야 한다."""
    s = _s(session)
    w = s.get(WdWelder, welder_seq)
    if w is None:
        raise NotFound("없는 용접사입니다.")
    errs = Errors()
    d = {k: data.get(k) for k in WPQ_FIELDS}
    for k in ("process", "test_kind", "result"):
        if d[k] not in (None, ""):
            major = {"process": "4501", "test_kind": "4518", "result": "6034"}[k]
            try:
                d[k] = process_cd(d[k], s) if k == "process" else (d[k] if (len(str(d[k])) == 7 and str(d[k]).isdigit()) else code(major, str(d[k]), session=s))
            except (Invalid, LookupError):
                errs.add("wpq", row, k, f"{k} 값이 맞지 않습니다: {d[k]}")
                d[k] = None
    for k in ("cp_thk_mm", "cp_od_mm", "rng_thk_max_mm", "rng_od_min_mm"):
        d[k] = _dec(d[k])
    d["wpq_no"] = str(d["wpq_no"] or "").strip()
    _check_wpq(s, d, errs, row, new=True)
    if d["wpq_no"] and s.scalars(select(WdWpq.wpq_seq).where(WdWpq.wpq_no == d["wpq_no"])).first() is not None:
        errs.add("wpq", row, "wpq_no", f"WPQ 번호 {d['wpq_no']}이(가) 이미 있습니다.")
    group = attach_group_seq or welder_wpq_group(welder_seq, session=s)
    if not group or not att.attach_list(group, session=s):
        errs.add("head", None, "attach_group_seq", "WPQ 양식·시험 성적 파일을 첨부하십시오.")
    errs.raise_if_any()
    pass_cd = code("6034", "합격", session=s)
    ok = d["result"] == pass_cd
    obj = WdWpq(welder_seq=welder_seq, status=code("4519", "유효" if ok else "불합격", session=s), attach_group_seq=0,
                **{k: v for k, v in d.items() if k not in ("sec_grade", "data_origin")},
                sec_grade=d["sec_grade"] or code("1511", "사내", session=s), data_origin=d["data_origin"] or code("1512", "자사", session=s))
    for k in ("cp_p_no", "cp_position", "cp_f_no", "cp_backing", "test_method", "rng_positions", "rng_f_nos"):
        if obj.__dict__.get(k) is None:
            setattr(obj, k, "")
    s.add(obj)
    s.flush()
    obj.attach_group_seq = _new_group(s, obj, group)
    uid = _user(who, s)
    if ok:
        s.add(WdWelderLog(welder_seq=welder_seq, process=obj.process, used_date=obj.test_date, src_kind=_src("자격시험", s), pass_count=0,
                          wpq_seq=obj.wpq_seq, approval=code("4507", "승인", session=s), entered_by=uid or 0,
                          entered_at=clock.now().replace(microsecond=0), is_corrected=False))
        s.flush()
    qual_refresh(welder_seq, obj.process, event="시험합격" if ok else "시험불합격", by_user=uid, ref=("wd_wpq", obj.wpq_seq),
                 reason=f"WPQ {obj.wpq_no} {code_name(obj.test_kind, session=s)}", session=s)
    return obj


def wpq_update(wpq: WdWpq, data: dict, *, session: Session | None = None) -> WdWpq:
    """저장된 WPQ의 서술·범위 칸만 고친다(프로세스·시험일·결과는 사슬이 걸려 있어 못 바꾼다)."""
    s = _s(session)
    for k in WPQ_EDITABLE:
        if k in data:
            v = data[k]
            if k in ("cp_thk_mm", "cp_od_mm", "rng_thk_max_mm", "rng_od_min_mm"):
                v = _dec(v)
            if v in ("", None) and k in ("cp_p_no", "cp_position", "cp_f_no", "cp_backing", "test_method", "rng_positions", "rng_f_nos", "witness"):
                v = ""
            if k in ("cp_thk_mm", "witness") and v in (None, ""):
                raise Invalid("시험편 두께·감독자는 비울 수 없습니다.")
            setattr(wpq, k, v)
    s.flush()
    return wpq


def assigned_wos(s: Session, worker_seq: int, process_name: str) -> list[tuple[str, date | None]]:
    """그 용접사의 배정(역할 `용접사`, 상태 `배정`) 중 그 프로세스를 쓰는 이음이 있는 열린(배분·진행) 작업지시 `[(작업지시번호, 예정 시작)]`."""
    from ..wo.models import WoAssign, WoWorkorder
    from . import services as wd_s

    st_open = [code("2501", n, session=s) for n in ("배분", "진행")]
    out: list[tuple[str, date | None]] = []
    q = (select(WoWorkorder).join(WoAssign, WoAssign.wo_seq == WoWorkorder.wo_seq)
         .where(WoAssign.worker_seq == worker_seq, WoAssign.role == code("2506", "용접사", session=s),
                WoAssign.assign_status == code("2508", "배정", session=s), WoWorkorder.status.in_(st_open))
         .order_by(WoWorkorder.erp_wo_no))
    for w in s.scalars(q):
        try:
            joints = wd_s.joint_list(w.wo_seq, session=s)
        except NotImplementedError:
            joints = []
        if any(process_name in (j.get("weld_processes") or []) for j in joints):
            out.append((w.erp_wo_no, w.plan_start))
    return out


def _affected_wos(s: Session, worker_seq: int, process_name: str) -> str:
    """`WD-QUAL-CANCELED` 줄에 적을 작업지시 번호들."""
    return ", ".join(dict.fromkeys(n for n, _ in assigned_wos(s, worker_seq, process_name))) or "없음"


def _recipients(s: Session, worker: MdWorker, *, groups: tuple[str, ...], leader: bool = True) -> list[tuple[str, int]]:
    from ..md.models import MdCrewMember

    out: list[tuple[str, int]] = []
    for g in groups:
        out += [("U", u) for u in group_members(g, worker.plant_seq, session=s)]
    if leader:
        today = clock.today()
        m = s.scalars(select(MdCrewMember).where(MdCrewMember.worker_seq == worker.worker_seq, MdCrewMember.is_primary == True,  # noqa: E712
                                                 MdCrewMember.from_date <= today).order_by(MdCrewMember.from_date.desc())).first()
        if m is not None:
            ld = crew_leader(m.crew_seq, session=s)
            if ld and ld.get("user_seq"):
                out.append(("U", ld["user_seq"]))
    return list(dict.fromkeys(out))


def wpq_cancel(wpq_seqs: list[int], reason: str, who: Who, *, session: Session | None = None) -> list[dict]:
    """[자격 취소](7.6절): 고른 유효 WPQ를 `취소`로, 사유 필수. 그 프로세스에 유효 WPQ가 남지 않으면 상태 `취소`. `WD-QUAL-CANCELED` 알림.
    반환: 프로세스별 `{welder_seq, process, state}`."""
    s = _s(session)
    if not has_func(who, FN_QUAL_CANCEL, session=s):
        raise Forbidden(f"자격 취소 권한({FN_QUAL_CANCEL})이 없습니다.")
    reason = (reason or "").strip()
    if not reason:
        raise Invalid("구체적인 사유를 넣으십시오.")
    if not wpq_seqs:
        raise Invalid("취소할 WPQ를 고르십시오.")
    uid, now = _user(who, s), clock.now().replace(microsecond=0)
    objs = []
    for q in dict.fromkeys(wpq_seqs):
        p = s.get(WdWpq, int(q))
        if p is None:
            raise NotFound("없는 WPQ입니다.")
        if code_name(p.status, session=s) != "유효":
            raise Conflict(f"WPQ {p.wpq_no}은(는) 유효 상태가 아니라 취소할 수 없습니다.")
        objs.append(p)
    done: dict[tuple[int, str], dict] = {}
    for p in objs:
        p.status, p.canceled_by, p.canceled_at, p.cancel_reason = code("4519", "취소", session=s), uid, now, reason[:500]
    s.flush()
    for p in objs:
        k = (p.welder_seq, p.process)
        r = qual_refresh(p.welder_seq, p.process, event="취소", by_user=uid, ref=("wd_wpq", p.wpq_seq), reason=reason, session=s)
        done[k] = {"welder_seq": p.welder_seq, "process": p.process, "state": r["state"]}
    for (ws_, pc), _r in done.items():
        w = s.get(WdWelder, ws_)
        wk = s.get(MdWorker, w.worker_seq)
        pn = code_name(pc, session=s)
        nt_put("WD-QUAL-CANCELED", _recipients(s, wk, groups=("WELDENG", "PRODCTL")),
               {"plant_seq": wk.plant_seq, "ref_table": "wd_welder", "ref_seq": w.welder_seq},
               {"stamp": w.stamp_no, "process": pn, "reason": reason, "wo_nos": _affected_wos(s, wk.worker_seq, pn)},
               f"WD-QUAL-CANCELED:{w.welder_seq}:{pc}:{now.isoformat()}", session=s)
    return list(done.values())


def wpq_release_cancel(wpq_seqs: list[int], reason: str, who: Who, *, session: Session | None = None) -> list[dict]:
    """[취소 해제](7.6절): 잘못 취소한 경우만. WPQ를 `유효`로 되돌리고 다시 판정한다(취소 사이 만료일이 지났으면 `만료`)."""
    s = _s(session)
    if not has_func(who, FN_QUAL_CANCEL, session=s):
        raise Forbidden(f"취소 해제 권한({FN_QUAL_CANCEL})이 없습니다.")
    reason = (reason or "").strip()
    if not reason:
        raise Invalid("취소 해제 사유를 넣으십시오.")
    uid, now = _user(who, s), clock.now().replace(microsecond=0)
    objs = []
    for q in dict.fromkeys(wpq_seqs):
        p = s.get(WdWpq, int(q))
        if p is None:
            raise NotFound("없는 WPQ입니다.")
        if code_name(p.status, session=s) != "취소":
            raise Conflict(f"WPQ {p.wpq_no}은(는) 취소 상태가 아닙니다.")
        objs.append(p)
    if not objs:
        raise Invalid("해제할 WPQ를 고르십시오.")
    out = []
    for p in objs:
        p.status, p.cancel_released_by, p.cancel_released_at, p.cancel_release_reason = code("4519", "유효", session=s), uid, now, reason[:500]
    s.flush()
    for p in objs:
        r = qual_refresh(p.welder_seq, p.process, event="취소해제", by_user=uid, ref=("wd_wpq", p.wpq_seq), reason=reason, session=s)
        out.append({"welder_seq": p.welder_seq, "process": p.process, "state": r["state"]})
    return out


def retest_plan_set(welder_seq: int, process: str, plan_date: date | None, *, session: Session | None = None) -> WdQualState:
    """재시험 예정일(사람이 넣는다. 판정에 쓰지 않는다)."""
    s = _s(session)
    row = s.get(WdQualState, (welder_seq, process_cd(process, s)))
    if row is None:
        raise NotFound("그 프로세스의 자격 상태가 없습니다.")
    row.retest_plan_date = plan_date
    s.flush()
    return row


# ================================================================ 7.5 수동 연속성 기록


def _log_scope_ok(s: Session, who: Who, welder: WdWelder) -> bool:
    """`WD.LOG.MANUAL`: `FOREMAN`은 자기 작업반 명단의 용접사만(8.2절). 용접관리(`WELDENG`)·관리자는 제한 없음."""
    from ..md.models import MdCrew
    from ..md.services import crew_members
    from ..sy import services as _sy

    if _sy.is_super(who):
        return True
    ws_ = getattr(who, "emp_seq", who)
    if has_func(who, FN_LOG_APPROVE, session=s):  # 용접관리: 기능 `WD.LOG.APPROVE` 보유자는 전부
        return True
    for c in s.scalars(select(MdCrew).where(MdCrew.leader_worker_seq == ws_)):
        if any(m["worker_seq"] == welder.worker_seq for m in crew_members(c.crew_seq, clock.today(), session=s)):
            return True
    return False


def manual_log_add(welder_seq: int, data: dict, who: Who, *, session: Session | None = None) -> WdWelderLog:
    """[수동 기록 추가](7.5절). 용접사·프로세스·사용일·장소·작업·감독자·증빙 파일 모두 필수. 사용일 ≤ 오늘, ≥ 오늘 − `wd.manual_log_days`,
    그 시점 만료일 이후면 거절. `대기`로 들어가고 `WD-LOG-APPROVE` 알림."""
    s = _s(session)
    if not has_func(who, FN_LOG_MANUAL, session=s):
        raise Forbidden(f"수동 기록 권한({FN_LOG_MANUAL})이 없습니다.")
    w = s.get(WdWelder, welder_seq)
    if w is None:
        raise NotFound("없는 용접사입니다.")
    if not _log_scope_ok(s, who, w):
        raise Forbidden("자기 작업반 명단의 용접사만 넣을 수 있습니다.")
    errs = Errors()
    pc = process_cd(data.get("process"), s, soft=True)
    if pc is None:
        errs.add("head", None, "process", "프로세스를 고르십시오.")
    used = data.get("used_date")
    if not used:
        errs.add("head", None, "used_date", "사용일을 넣으십시오.")
    for k, lab in (("place_text", "장소·작업"), ("supervisor", "감독자")):
        if not str(data.get(k) or "").strip():
            errs.add("head", None, k, f"{lab}을(를) 넣으십시오.")
    group = data.get("evidence_attach_group_seq") or data.get("attach_group_seq")
    if not group or not att.attach_list(group, session=s):
        errs.add("head", None, "attach_group_seq", "증빙 파일(작업 기록·사진)을 첨부하십시오.")
    errs.raise_if_any()
    g = att._group_row(s, group)  # 요청이 준 묶음 키의 소유 확인(M1): 이 표의 것이고 어느 문서에도 붙지 않은 새 묶음만 받는다
    if g.src_table not in (None, "wd_welder_log") or g.src_seq is not None or s.scalars(
            select(WdWelderLog.log_seq).where(WdWelderLog.evidence_attach_group_seq == group)).first():
        raise Invalid("다른 문서에 붙은 첨부 묶음입니다.")
    today = clock.today()
    limit = env_int("wd.manual_log_days", 30, session=s)
    if used > today:
        raise Invalid("사용일이 오늘보다 늦을 수 없습니다.", [])
    if (today - used).days > limit:
        raise Invalid(f"사용일이 오늘 − {limit}일보다 이릅니다. 수동 기록은 {limit}일 안의 사용만 받습니다.")
    j = qual_judge(welder_seq, pc, today, session=s)
    if j["expire_date"] is not None and used >= j["expire_date"]:
        raise Invalid("만료 뒤 사용은 연속성이 되지 않습니다 — 재시험.")
    if j["state"] in ("자격없음", "취소"):
        raise Invalid(f"{code_name(pc, session=s)} 자격이 {j['state']} 상태라 연속성 기록을 넣을 수 없습니다.")
    uid = _user(who, s)
    lg = WdWelderLog(welder_seq=welder_seq, process=pc, used_date=used, src_kind=_src("수동기록", s), pass_count=0,
                     place_text=str(data["place_text"]).strip()[:200], supervisor=str(data["supervisor"]).strip()[:100],
                     evidence_attach_group_seq=group, approval=code("4507", "대기", session=s), entered_by=uid or 0,
                     entered_at=clock.now().replace(microsecond=0), is_corrected=False)
    s.add(lg)
    s.flush()
    g.src_table = "wd_welder_log"
    g.src_seq = lg.log_seq
    wk = s.get(MdWorker, w.worker_seq)
    nt_put("WD-LOG-APPROVE", [("U", u) for u in group_members("WELDENG", wk.plant_seq, session=s)],
           {"plant_seq": wk.plant_seq, "ref_table": "wd_welder_log", "ref_seq": lg.log_seq},
           {"stamp": w.stamp_no, "process": code_name(pc, session=s), "used_date": used}, f"WD-LOG-APPROVE:{lg.log_seq}", session=s)
    return lg


def _pending(s: Session, log_seq: int) -> WdWelderLog:
    lg = s.get(WdWelderLog, log_seq)
    if lg is None:
        raise NotFound("없는 연속성 기록입니다. 다시 조회하십시오.")
    if code_name(lg.src_kind, session=s) != "수동기록":
        raise Conflict("수동 기록만 승인·반려할 수 있습니다.")
    if code_name(lg.approval, session=s) != "대기":
        raise Conflict("승인 대기 상태가 아닙니다.")
    return lg


def manual_log_approve(log_seq: int, who: Who, *, session: Session | None = None) -> dict:
    """[승인](7.5절): `WD.LOG.APPROVE`, 넣은 사람과 다른 사람. 승인하면 다시 판정하고 이력(수동기록승인)을 남긴다.
    사용일이 판정 시점의 사슬(옛 만료일)보다 늦으면 사슬이 잇지 못한다 — 만료일 이전 날짜의 늦은 승인만 상태를 되돌린다."""
    s = _s(session)
    if not has_func(who, FN_LOG_APPROVE, session=s):
        raise Forbidden(f"승인 권한({FN_LOG_APPROVE})이 없습니다.")
    lg = _pending(s, log_seq)
    uid = _user(who, s)
    if uid is not None and uid == lg.entered_by:
        raise Forbidden("넣은 사람과 다른 사람이 승인해야 합니다.")
    lg.approval, lg.approved_by, lg.approved_at = code("4507", "승인", session=s), uid, clock.now().replace(microsecond=0)
    s.flush()
    r = qual_refresh(lg.welder_seq, lg.process, event="수동기록승인", by_user=uid, ref=("wd_welder_log", lg.log_seq),
                     reason=f"수동 기록 {lg.used_date} 승인", session=s)
    return {"log_seq": lg.log_seq, **r}


def manual_log_reject(log_seq: int, reason: str, who: Who, *, session: Session | None = None) -> WdWelderLog:
    """[반려](7.5절): 사유 필수. 판정에 들어가지 않는다."""
    s = _s(session)
    if not has_func(who, FN_LOG_APPROVE, session=s):
        raise Forbidden(f"반려 권한({FN_LOG_APPROVE})이 없습니다.")
    if not (reason or "").strip():
        raise Invalid("반려 사유를 넣으십시오.")
    lg = _pending(s, log_seq)
    lg.approval, lg.reject_reason = code("4507", "반려", session=s), reason.strip()[:200]
    lg.approved_by, lg.approved_at = _user(who, s), clock.now().replace(microsecond=0)
    s.flush()
    return lg


def log_correct(log_seq: int, reason: str, who: Who, *, session: Session | None = None) -> dict:
    """[기록 정정](5.14절): 행을 지우지 않고 `정정` 표시와 사유를 남기고 판정에서 뺀다. `WD.LOG.APPROVE`."""
    s = _s(session)
    if not has_func(who, FN_LOG_APPROVE, session=s):
        raise Forbidden(f"기록 정정 권한({FN_LOG_APPROVE})이 없습니다.")
    if not (reason or "").strip():
        raise Invalid("정정 사유를 넣으십시오.")
    lg = s.get(WdWelderLog, log_seq)
    if lg is None:
        raise NotFound("없는 연속성 기록입니다.")
    if lg.is_corrected:
        raise Conflict("이미 정정한 기록입니다.")
    if code_name(lg.src_kind, session=s) == "자격시험":
        raise Conflict("자격시험 기록은 WPQ에서 바꿉니다.")
    lg.is_corrected, lg.correct_reason = True, reason.strip()[:200]
    s.flush()
    r = qual_refresh(lg.welder_seq, lg.process, event="정정", by_user=_user(who, s), ref=("wd_welder_log", lg.log_seq),
                     reason=reason.strip(), session=s)
    return {"log_seq": lg.log_seq, **r}


# ================================================================ 9.3 welder_check · welder_log


def welder_blocked(w: WdWelder, d: date | datetime | None = None, *, session: Session | None = None) -> str | None:
    """4.3절: 용접사가 정지됐거나 재직이 아니거나 계약기간 밖이면 그 사유 문장, 아니면 None. `welder_check`와 표시용 `qual_display`가 함께 쓴다."""
    s = _s(session)
    day = _day(d)
    if code_name(w.status, session=s) == "정지":
        return "용접사 정지"
    if not worker_active(w.worker_seq, day, session=s):
        wk = s.get(MdWorker, w.worker_seq)
        if wk is not None and wk.contract_to is not None and day > wk.contract_to:
            return f"계약기간 밖(계약종료 {wk.contract_to})"
        if wk is not None and wk.contract_from is not None and day < wk.contract_from:
            return f"계약기간 밖(계약시작 {wk.contract_from})"
        return "재직 중이 아님"
    return None


def qual_display(welder_seq: int, process: str, d: date | datetime | None = None, *, session: Session | None = None) -> dict:
    """화면 표시용 상태(04-05·P04-08·03 작업자 창). `welder_check`와 같은 순서: 정지·재직·계약기간을 먼저 보고(`자격없음`),
    아니면 `qual_judge` 결과 그대로. 반환은 `qual_judge`와 같은 키 + `blocked`(막은 사유 또는 None). 읽기만 한다."""
    s = _s(session)
    d = _day(d)
    w = s.get(WdWelder, welder_seq)
    j = qual_judge(welder_seq, process, d, session=s)
    why = welder_blocked(w, d, session=s) if w is not None else None
    if why:
        j = {**j, "state": "자격없음"}
    return {**j, "blocked": why}


def _res(result: str, message: str, j: dict | None = None, qual_no: str | None = None) -> dict:
    j = j or {}
    return {"result": result, "qual_no": qual_no or j.get("gov_wpq_no"), "expire_date": j.get("expire_date"),
            "last_used_date": j.get("last_used_date"), "message": message}


def welder_check_impl(worker_seq: int, weld_process: str, wps_no: str | None = None, d: date | datetime | None = None, *,
                      session: Session | None = None) -> dict:
    """9.3절·7.4절 표. 상태를 바꾸지 않는다. 오류는 예외 없이 `자격없음`과 사유."""
    s = _s(session)
    day = _day(d)
    pc = process_cd(weld_process, s, soft=True)
    if pc is None:
        return _res("자격없음", f"알 수 없는 용접 프로세스: {weld_process}")
    pn = code_name(pc, session=s)
    w = welder_of(worker_seq, session=s)
    if w is None:
        return _res("자격없음", "용접사 미등록")
    why = welder_blocked(w, day, session=s)
    if why:
        return _res("자격없음", why)
    j = qual_judge(w.welder_seq, pc, day, session=s)
    if j["state"] == "자격없음":
        return _res("자격없음", f"{pn} 자격 없음")
    if j["state"] == "취소":
        c = j["cancel"] or {}
        return _res("취소", f"{pn} 자격 취소({c.get('date') or ''}, {c.get('reason') or ''})")
    if wps_no:
        rev = wps_current_rev(wps_no, session=s)
        if rev is None:
            return _res("자격없음", f"WPS {wps_no}의 유효 개정이 없습니다.", j)
        layers = [x for x in s.scalars(select(WdWpsLayer).where(WdWpsLayer.wps_rev_seq == rev.wps_rev_seq)) if x.process == pc]
        if not layers:
            return _res("자격없음", f"{wps_no} Rev.{rev.rev_no}에 {pn} 층 없음", j)
        fs = {str(x.f_no).strip().upper() for x in layers if x.f_no}
        if not fs:
            fs = {str(c.f_no).strip().upper() for c in s.scalars(select(WdWpsCombo).where(WdWpsCombo.wps_rev_seq == rev.wps_rev_seq)) if c.f_no}
        positions = _csv(rev.positions)
        reasons: list[str] = []
        ok = False
        for p in _valid_wpqs(s, w.welder_seq, pc, day):
            rf, rp = _csv(p.rng_f_nos), _csv(p.rng_positions)
            f_ok = bool(rf) and (not fs or bool(fs & rf))  # 범위가 빈 WPQ는 덮지 않는다(7.3절)
            p_ok = bool(rp) and (not positions or bool(positions & rp))
            if f_ok and p_ok:
                ok = True
                break
            reasons.append(f"F번호 {', '.join(sorted(fs))} 없음" if not f_ok else f"자세 {rev.positions} 없음")
        if not ok:
            return _res("자격없음", f"자격 범위 밖: {reasons[0] if reasons else 'F번호·자세'}", j)
    if j["state"] == "만료":
        return _res("만료", f"{pn} 연속성 만료({j['expire_date']}, 마지막 사용 {j['last_used_date']})", j)
    left = (j["expire_date"] - day).days
    if j["state"] == "만료임박":
        return _res("만료임박", f"{pn} 만료임박(만료 {j['expire_date']}, D-{left})", j)
    return _res("유효", f"{pn} 유효(만료 {j['expire_date']})", j)


def welder_log_impl(worker_seq: int, process: str | None = None, from_: date | None = None, to: date | None = None, *,
                    session: Session | None = None) -> dict:
    """9.3절 `welder_log`. 정정된 행은 뺀다. 상태는 지금 판정이다."""
    s = _s(session)
    w = welder_of(worker_seq, session=s)
    if w is None:
        return {"stamp": None, "states": [], "logs": []}
    pc = process_cd(process, s, soft=True) if process else None
    if process and pc is None:
        return {"stamp": w.stamp_no, "states": [], "logs": []}
    procs = [pc] if pc else sorted({p.process for p in s.scalars(select(WdWpq).where(WdWpq.welder_seq == w.welder_seq))})
    states = []
    for p in procs:
        j = qual_judge(w.welder_seq, p, None, session=s)
        states.append({"process": code_name(p, session=s), "state": j["state"], "last_used_date": j["last_used_date"],
                       "expire_date": j["expire_date"], "gov_wpq_no": j["gov_wpq_no"]})
    q = select(WdWelderLog).where(WdWelderLog.welder_seq == w.welder_seq, WdWelderLog.is_corrected == False)  # noqa: E712
    if pc:
        q = q.where(WdWelderLog.process == pc)
    if from_:
        q = q.where(WdWelderLog.used_date >= from_)
    if to:
        q = q.where(WdWelderLog.used_date <= to)
    logs = [{"used_date": lg.used_date, "process": code_name(lg.process, session=s), "src_kind": code_name(lg.src_kind, session=s),
             "pass_count": lg.pass_count, "joint_nos": [x for x in dict.fromkeys((lg.first_joint_no, lg.last_joint_no)) if x],
             "wo_nos": [x for x in (lg.wo_nos or "").split(",") if x], "approval": code_name(lg.approval, session=s)}
            for lg in s.scalars(q.order_by(WdWelderLog.used_date.desc(), WdWelderLog.log_seq.desc()))]
    return {"stamp": w.stamp_no, "states": states, "logs": logs}
