"""05 계측기·교정 처리 — MES 05 7.16절(계측기·교정·`gauge_valid`), 7.18절 `CL.CALIB.DAILY`의 판정, 3.4절(교정 주기 기본값), 6.7절 테이블.

화면 05-13·05-14·05-15와 예약 작업 `CL.CALIB.DAILY`가 쓴다. 다른 문서가 부르는 처리는 `cl/services.py`의 `gauge_valid`(본문은 여기 `gauge_valid_check`)다.

세션 규약은 `mes/core.py` 머리말과 같다(키워드 `session=`, 없으면 지금 열린 세션, 커밋하지 않는다). 거절은 `plant_common.errors`의
`Invalid`(422)·`Conflict`(409)·`Forbidden`(403)·`NotFound`(404)다. 이 파일은 `mes.core`를 import하지 않는다(순환을 막는다).

## 흐름 요약

- 계측기: 등록(사용·미교정) → 교정 기록 입력 → 승인(마지막 교정·차기 교정일·성적서번호·유효상태가 계측기에 반영) → 매일 `CL.CALIB.DAILY`가 유효상태를 다시 판정.
- 교정 이탈(교정 전 허용 범위 밖)이거나 교정 불합격이면 승인 때 영향 조사 `cl_oot`를 만들고 `CL-OOT` 알림. 차기 교정일이 앞당겨지면
  그 사이의 사용이 있을 때 계기 `만료사용`으로 만든다.
- 영향 조회 `oot_impact`는 그 계측기를 쓴 검사·수압(`qi_insp_gauge`)과 04 PWHT 차지(`ht_charge`의 `furnace_gauge_no`·`recorder_gauge_no`)를 읽는다.
- 조사 기록 `oot_record`: 행마다 조치(`영향없음`·`재검사`·`부적합`). 재검사 요청·부적합 발행은 검사요청(05-04)·부적합(05-10) 쪽 처리가 있어야 하므로
  `register_oot_followup(조치, fn)`으로 그 쪽이 등록한다(등록이 없으면 조치만 기록하고 후속은 사람이 한다).

## 정한 것(설계서가 비워 둔 세부)

- 조사 행의 조치 초깃값은 `미정`(6.7절 `action` 칸이 NOT NULL이라). 모든 행이 정해지면 조사 상태가 정해진다.
- 교정 판정이 `불합격`인 기록이 마지막 승인 교정이면 계측기 유효상태는 `미교정`(유효한 교정이 없다는 뜻), 상태는 `사용중지`.
- 승인 전 기록의 `반려`는 기록을 남기고 조정 내용 앞에 `[반려] 사유`를 붙인다(6.7절에 반려 칸이 없다). 입력자가 고쳐 다시 승인을 받는다.
"""

from __future__ import annotations

import calendar
from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.db import current_session
from plant_common.errors import Conflict, Errors, Forbidden, Invalid, NotFound

from ..ht.models import HtCharge, HtChargeItem
from ..md.models import MdCust, MdWorkcenter
from ..qi.models import QiInsp, QiInspGauge
from ..sy import attach_services as att
from ..sy.models import SyCode
from ..sy.services import code, code_name, env_bool, env_int, group_members
from ..wo.models import WoWorkorder
from .models import ClCalib, ClCalibPoint, ClGauge, ClOot, ClOotItem

OWNER_DOC = "05"
ACTIONS = ("영향없음", "재검사", "부적합")
UNDECIDED = "미정"
PASS_JUDGES = ("합격", "조정후합격")


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _d(v: date | datetime | None) -> date:
    if v is None:
        return clock.today()
    return v.date() if isinstance(v, datetime) else v


def _user() -> int | None:
    return ctxmod.current().user_seq


def add_months(d: date, n: int) -> date:
    """달력 달 더하기. 도착한 달에 같은 날이 없으면 그 달의 마지막 날."""
    m = d.month - 1 + n
    y, mo = d.year + m // 12, m % 12 + 1
    return date(y, mo, min(d.day, calendar.monthrange(y, mo)[1]))


def default_due(calib_date: date, cycle_months: int) -> date:
    """차기 교정일 기본값 = 교정일 + 주기 − 1일(5.22절)."""
    return add_months(calib_date, cycle_months) - timedelta(days=1)


def kind_default_cycle(gauge_kind: str, *, session: Session | None = None) -> int | None:
    """3.4절: 계측기종류(5525)의 추가 열 `기본주기(개월)`."""
    s = _s(session)
    c = s.get(SyCode, gauge_kind)
    try:
        return int(c.attr1) if c is not None and c.attr1 not in (None, "") else None
    except ValueError:
        return None


# ================================================================ 계측기 (5.21절, 7.16절)

GAUGE_FIELDS = ("gauge_name", "gauge_kind", "maker", "model", "serial_no", "range_min", "range_max", "unit_name",
                "accuracy_text", "wc_seq", "owner_cust_seq", "cycle_months", "remark")


def _check_gauge(s: Session, plant_seq: int, d: dict, errs: Errors, block: str = "gauge", row: int | None = None) -> None:
    if d.get("gauge_kind") is None or code_name(d["gauge_kind"], session=s) is None or not str(d["gauge_kind"]).startswith("5525"):
        errs.add(block, row, "gauge_kind", "계측기 종류가 올바르지 않습니다.")
    lo, hi = d.get("range_min"), d.get("range_max")
    if lo is not None and hi is not None and Decimal(str(lo)) > Decimal(str(hi)):
        errs.add(block, row, "range_max", "측정 범위의 최대값이 최소값보다 작습니다.")
    cyc = d.get("cycle_months")
    if cyc is not None and int(cyc) < 1:
        errs.add(block, row, "cycle_months", "교정 주기는 1개월 이상이어야 합니다.")
    if d.get("wc_seq"):
        wc = s.get(MdWorkcenter, int(d["wc_seq"]))
        if wc is None:
            errs.add(block, row, "wc_seq", "없는 워크센터입니다.")
        elif wc.plant_seq != plant_seq:
            errs.add(block, row, "wc_seq", "다른 공장의 워크센터입니다.")
    if d.get("owner_cust_seq") and s.get(MdCust, int(d["owner_cust_seq"])) is None:
        errs.add(block, row, "owner_cust_seq", "없는 협력사입니다.")


def gauge_get(key: int | str, *, session: Session | None = None) -> ClGauge | None:
    """계측기 행. `int` = gauge_seq, `str` = 계측기번호."""
    s = _s(session)
    if isinstance(key, int):
        return s.get(ClGauge, key)
    return s.scalars(select(ClGauge).where(ClGauge.gauge_no == key)).first()


def gauge_register(plant_seq: int, gauge_no: str, gauge_name: str, gauge_kind: str, range_min: Any, range_max: Any,
                   unit_name: str, *, cycle_months: int | None = None, block: str = "gauge", row: int | None = None,
                   session: Session | None = None, **more: Any) -> ClGauge:
    """계측기 등록(5.21절). 상태 `사용`, 유효상태 `미교정`. 교정 주기를 비우면 종류의 기본값(3.4절).
    계측기번호는 중복을 막고(409) 저장한 뒤에는 바꿀 수 없다(5.21절 규칙 ②)."""
    s = _s(session)
    no = (gauge_no or "").strip()
    errs = Errors()
    if not no:
        errs.add(block, row, "gauge_no", "계측기번호는 필수 항목입니다.")
    if not (gauge_name or "").strip():
        errs.add(block, row, "gauge_name", "이름은 필수 항목입니다.")
    d = {"gauge_kind": gauge_kind, "range_min": range_min, "range_max": range_max, "cycle_months": cycle_months,
         "wc_seq": more.get("wc_seq"), "owner_cust_seq": more.get("owner_cust_seq")}
    if range_min is None or range_max is None:
        errs.add(block, row, "range_min", "측정 범위(최소·최대)는 필수 항목입니다.")
    if not (unit_name or "").strip():
        errs.add(block, row, "unit_name", "단위는 필수 항목입니다.")
    _check_gauge(s, plant_seq, d, errs, block, row)
    errs.raise_if_any()
    if s.scalars(select(ClGauge.gauge_seq).where(ClGauge.gauge_no == no)).first() is not None:
        raise Conflict(f"이미 있는 계측기번호입니다: {no}")
    cyc = cycle_months or kind_default_cycle(gauge_kind, session=s) or 12
    g = ClGauge(gauge_no=no, gauge_name=gauge_name.strip(), gauge_kind=gauge_kind, plant_seq=plant_seq,
                range_min=Decimal(str(range_min)), range_max=Decimal(str(range_max)), unit_name=unit_name.strip(),
                cycle_months=int(cyc), valid_state=code("5528", "미교정", session=s), status=code("5526", "사용", session=s),
                **{k: more.get(k) for k in ("maker", "model", "serial_no", "accuracy_text", "wc_seq", "owner_cust_seq", "remark")})
    s.add(g)
    s.flush()
    return g


def gauge_update(gauge_seq: int, *, block: str = "gauge", row: int | None = None, session: Session | None = None,
                 **fields: Any) -> ClGauge:
    """계측기 수정. 계측기번호(`gauge_no`)를 다른 값으로 주면 409(04 차지·기록이 글로 가리킨다). 폐기된 계측기는 고치지 못한다(409).
    마지막 교정·차기 교정일·유효상태·상태는 교정 기록·처리 버튼이 바꾸므로 여기서 받지 않는다."""
    s = _s(session)
    g = s.get(ClGauge, gauge_seq)
    if g is None:
        raise NotFound("없는 계측기입니다. 다시 조회하십시오.")
    if "gauge_no" in fields and (fields["gauge_no"] or "").strip() != g.gauge_no:
        raise Conflict("계측기번호는 저장한 뒤에는 바꿀 수 없습니다.")
    if code_name(g.status, session=s) == "폐기":
        raise Conflict("폐기한 계측기는 고칠 수 없습니다.")
    merged = {k: fields.get(k, getattr(g, k)) for k in GAUGE_FIELDS}
    errs = Errors()
    _check_gauge(s, g.plant_seq, merged, errs, block, row)
    if not (merged["gauge_name"] or "").strip():
        errs.add(block, row, "gauge_name", "이름은 필수 항목입니다.")
    errs.raise_if_any()
    for k in GAUGE_FIELDS:
        if k in fields:
            v = fields[k]
            if k in ("range_min", "range_max") and v is not None:
                v = Decimal(str(v))
            setattr(g, k, v)
    s.flush()
    return g


_TRANSITIONS = {  # 5526: (지금 상태 → 갈 수 있는 상태)
    "사용": ("교정중", "사용중지", "폐기"),
    "교정중": ("사용", "사용중지", "폐기"),
    "사용중지": ("사용", "교정중", "폐기"),
    "폐기": (),
}


def gauge_set_status(gauge_seq: int, to: str, *, session: Session | None = None) -> ClGauge:
    """상태 바꾸기: `사용중지`·`사용`(재개)·`교정중`(교정 보냄)·`폐기`(4.3절). 폐기는 되돌릴 수 없다(409)."""
    s = _s(session)
    g = s.get(ClGauge, gauge_seq)
    if g is None:
        raise NotFound("없는 계측기입니다. 다시 조회하십시오.")
    now = code_name(g.status, session=s)
    if to not in _TRANSITIONS or to == now or to not in _TRANSITIONS.get(now, ()):
        raise Conflict(f"'{now}' 계측기를 '{to}'(으)로 바꿀 수 없습니다.")
    g.status = code("5526", to, session=s)
    if to == "사용":
        refresh_gauge(g, clock.today(), session=s)
    s.flush()
    return g


def gauge_label(g: ClGauge) -> dict:
    """[라벨 출력](5.21절): 계측기번호·차기 교정일 QR 라벨 한 장의 내용. QR 값은 계측기번호(POP QR 읽기가 `gauge_valid`로 잇는다)."""
    return {"gauge_no": g.gauge_no, "gauge_name": g.gauge_name, "due_date": g.due_date, "calib_date": g.calib_date,
            "qr": g.gauge_no}


# ================================================================ 유효상태 (4.3절, 7.16절 "매일 판정")


def last_approved(g_seq: int, s: Session, upto: date | None = None) -> ClCalib | None:
    """승인된 교정 기록 중 교정일이 가장 늦은 것(같으면 나중에 만든 것). `upto`가 있으면 그날까지의 것만."""
    q = select(ClCalib).where(ClCalib.gauge_seq == g_seq, ClCalib.approved_by.is_not(None))
    if upto is not None:
        q = q.where(ClCalib.calib_date <= upto)
    return s.scalars(q.order_by(ClCalib.calib_date.desc(), ClCalib.calib_seq.desc())).first()


def calc_state(last: ClCalib | None, today: date, warn_days: int, s: Session) -> str:
    """유효상태 이름: 미교정(승인 교정 없음·불합격) / 만료(오늘 > 차기 교정일) / 만료임박(차기 교정일 − 오늘 ≤ 경고 일수) / 유효."""
    if last is None or code_name(last.judge, session=s) not in PASS_JUDGES:
        return "미교정"
    if today > last.due_date:
        return "만료"
    if (last.due_date - today).days <= warn_days:
        return "만료임박"
    return "유효"


def refresh_gauge(g: ClGauge, today: date, *, session: Session | None = None) -> tuple[str, str]:
    """마지막 승인 교정을 다시 찾아 계측기의 교정일·차기 교정일·성적서번호·유효상태를 맞춘다. (이전 유효상태, 새 유효상태) 이름."""
    s = _s(session)
    old = code_name(g.valid_state, session=s)
    last = last_approved(g.gauge_seq, s)
    g.last_calib_seq = last.calib_seq if last else None
    g.calib_date = last.calib_date if last else None
    g.due_date = last.due_date if last else None
    g.cert_no = last.cert_no if last else None
    new = calc_state(last, today, env_int("cl.warn_days", 30, session=s), s)
    g.valid_state = code("5528", new, session=s)
    s.flush()
    return old, new


def calib_daily(today: date | None = None, *, session: Session | None = None) -> dict:
    """`CL.CALIB.DAILY`(7.18절) 본문: 상태 `사용` 계측기마다 유효상태를 판정하고 바뀐 것만 쓴다.

    반환: `{gauges, changed, to_soon, to_expired, expired_today: [{gauge_no, last_use}]}`.
    `expired_today` = 오늘 처음 만료가 된 계측기(전날까지 유효·만료임박이었던 것)와 어제까지의 마지막 사용일(7.16절)."""
    s = _s(session)
    day = today or clock.today()
    warn = env_int("cl.warn_days", 30, session=s)
    out = {"gauges": 0, "changed": 0, "to_soon": 0, "to_expired": 0, "expired_today": []}
    for g in s.scalars(select(ClGauge).where(ClGauge.status == code("5526", "사용", session=s)).order_by(ClGauge.gauge_no)):
        out["gauges"] += 1
        last = last_approved(g.gauge_seq, s)
        new = calc_state(last, day, warn, s)
        old = code_name(g.valid_state, session=s)
        if new == old:
            continue
        g.valid_state = code("5528", new, session=s)
        out["changed"] += 1
        if new == "만료임박":
            out["to_soon"] += 1
        elif new == "만료":
            out["to_expired"] += 1
            if old != "미교정":
                out["expired_today"].append({"gauge_no": g.gauge_no, "last_use": gauge_last_use(g.gauge_no, day - timedelta(days=1), session=s)})
    s.flush()
    return out


# ================================================================ gauge_valid (7.16절, 9.4절)


def gauge_valid_check(gauge_no: str, d: date | datetime, *, session: Session | None = None) -> dict:
    """`cl.services.gauge_valid`의 본문. 판정 순서와 문구는 7.16절 표 그대로다."""
    s = _s(session)
    day = _d(d)
    g = s.scalars(select(ClGauge).where(ClGauge.gauge_no == (gauge_no or "").strip())).first()
    out = {"valid": False, "gauge_name": None, "calib_date": None, "due_date": None, "cert_no": None, "message": "", "block": False}
    if g is None:  # 1
        out["message"] = f"등록되지 않은 계측기 {gauge_no}"
    else:
        out["gauge_name"] = g.gauge_name
        rec = last_approved(g.gauge_seq, s, upto=day)  # 그날 유효했던 교정 기록(과거 날짜로 물으면 그때의 기록)
        if rec is not None:
            out.update(calib_date=rec.calib_date, due_date=rec.due_date, cert_no=rec.cert_no)
        status = code_name(g.status, session=s)
        if status != "사용":  # 2
            out["message"] = f"{status} 계측기"
        elif rec is None:  # 3
            out["message"] = "교정 기록 없음"
        elif code_name(rec.judge, session=s) not in PASS_JUDGES:
            out["message"] = "교정 불합격"
        elif not (rec.calib_date <= day <= rec.due_date):  # 4
            out["message"] = f"교정 만료 {rec.due_date.isoformat()}"
        else:
            out["valid"] = True
    out["block"] = (not out["valid"]) and env_bool("cl.block_expired", True, session=s)
    return out


def cl_notify_blocked(gauge_no: str, d: date | datetime, check: dict, *, where: str, plant_seq: int | None = None, crew_seq: int | None = None,
                      session: Session | None = None) -> list[int]:
    """`CL-BLOCKED`(7.16절 "거짓이고 막았으면", 7.19절): 만료·미교정 계측기로 저장을 **막았을 때** 품질책임자와 그 작업반(POP 띠)에 즉시 알린다.
    `check` = `gauge_valid`가 준 dict(`block`이 참일 때만 낸다 — 꺼져 있어 경고만 했으면 알리지 않는다). `where` = 막은 자리의 말("PWHT 장입"·"수압시험 저장" …).
    `plant_seq` 기본은 계측기의 공장(등록 안 된 계측기면 주어야 품질책임자가 정해진다), `crew_seq` = 그 작업반. 같은 계측기·같은 날(`d`)은 한 번
    (`dedup_key` = 계측기번호 + 날짜 + 자리, 수신자마다). 커밋하지 않는다. 반환: 새로 만든 알림 키 목록."""
    s = _s(session)
    if not check or not check.get("block"):
        return []
    from ..nt.services import nt_put

    day = _d(d)
    g = s.scalars(select(ClGauge).where(ClGauge.gauge_no == (gauge_no or "").strip())).first()
    plant = plant_seq or (g.plant_seq if g is not None else None)
    recips = [("U", u) for u in group_members("QAMGR", plant, session=s)] if plant else []
    if crew_seq:
        recips.append(("C", int(crew_seq)))
    due = check.get("due_date")
    return nt_put("CL-BLOCKED", recips, {"plant_seq": plant, "ref_table": "cl_gauge", "ref_seq": g.gauge_seq if g is not None else None, "sec_grade": "사내"},
                  {"gauge_no": gauge_no, "due_date": due.isoformat() if due else (check.get("message") or "기록 없음"), "where": where},
                  f"{gauge_no}:{day.isoformat()}:{where}"[:100], None, session=s)


def gauge_last_use(gauge_no: str, upto: date | None = None, *, session: Session | None = None) -> date | None:
    """그 계측기를 쓴 기록(검사·수압의 `qi_insp_gauge`, PWHT 차지) 중 가장 늦은 날. 05-15 위 시트의 `마지막 사용`."""
    s = _s(session)
    cancel = code("5509", "취소", session=s)
    q = (select(func.max(QiInsp.insp_date)).join(QiInspGauge, QiInspGauge.insp_seq == QiInsp.insp_seq)
         .where(QiInspGauge.gauge_no == gauge_no, QiInsp.status != cancel))
    if upto is not None:
        q = q.where(QiInsp.insp_date <= upto)
    best = s.scalar(q)
    cq = select(HtCharge).where((HtCharge.furnace_gauge_no == gauge_no) | (HtCharge.recorder_gauge_no == gauge_no))
    for c in s.scalars(cq):
        cd = _charge_date(c)
        if cd is not None and (upto is None or cd <= upto) and (best is None or cd > best):
            best = cd
    return best


def _charge_date(c: HtCharge) -> date | None:
    t = c.load_start_at or c.plan_load_at
    return t.date() if t else None


# ================================================================ 교정 기록 (5.22절, 7.16절)

CALIB_FIELDS = ("calib_date", "due_date", "lab_kind", "lab_name", "cert_no", "as_found_ok", "judge", "adjust_note")


def point_judge(ref: Decimal, read: Decimal, tol: Decimal, s: Session) -> tuple[Decimal, str]:
    """측정점 하나: 오차 = 지시값 − 기준값, 판정 = |오차| ≤ 허용 오차면 합격(ERP 6034)."""
    err = read - ref
    return err, code("6034", "합격" if abs(err) <= abs(tol) else "불합격", session=s)


def _dec(v: Any) -> Decimal | None:
    return None if v in (None, "") else Decimal(str(v))


def _has_files(group_seq: int | None, s: Session) -> bool:
    return bool(group_seq) and bool(att.attach_list(group_seq, session=s))


def _parse_points(s: Session, points: list[dict], errs: Errors, block: str = "points") -> list[dict]:
    """측정점 입력을 검사하고 오차·판정을 계산한다(쓰지 않는다). 삭제 표시(`_state` D) 행은 뺀다."""
    out: list[dict] = []
    for i, p in enumerate(points):
        if p.get("_state") == "D":
            continue
        ref, read, tol = _dec(p.get("ref_value")), _dec(p.get("read_value")), _dec(p.get("tolerance"))
        if not (p.get("point_text") or "").strip():
            errs.add(block, i, "point_text", "측정점은 필수 항목입니다.")
        if ref is None or read is None:
            errs.add(block, i, "read_value", "기준값과 지시값을 넣으십시오.")
            continue
        if tol is None or tol < 0:
            errs.add(block, i, "tolerance", "허용 오차는 0 이상이어야 합니다.")
            continue
        err, j = point_judge(ref, read, tol, s)
        out.append({"point_text": (p.get("point_text") or "").strip(), "ref_value": ref, "read_value": read, "error_value": err,
                    "tolerance": tol, "judge": j, "judge_name": code_name(j, session=s)})
    return out


def _write_points(s: Session, calib: ClCalib, parsed: list[dict]) -> None:
    """측정점을 통째로 바꾼다(교정 기록 하나의 측정점은 소수라 행마다 비교하지 않는다)."""
    for old in s.scalars(select(ClCalibPoint).where(ClCalibPoint.calib_seq == calib.calib_seq)):
        s.delete(old)
    s.flush()
    for n, p in enumerate(parsed, start=1):
        s.add(ClCalibPoint(calib_seq=calib.calib_seq, serl=n, **{k: v for k, v in p.items() if k != "judge_name"}))
    s.flush()


def _validate_calib(s: Session, g: ClGauge, d: dict, judges: list[str], errs: Errors, today: date) -> None:
    if d["calib_date"] > today:
        errs.add("head", None, "calib_date", "교정일이 오늘보다 늦습니다.")
    if d["due_date"] < d["calib_date"]:
        errs.add("head", None, "due_date", "차기 교정일이 교정일보다 앞입니다.")
    if not (d.get("cert_no") or "").strip():
        errs.add("head", None, "cert_no", "성적서번호는 필수 항목입니다.")
    if code_name(d["lab_kind"], session=s) is None or not str(d["lab_kind"]).startswith("5529"):
        errs.add("head", None, "lab_kind", "교정기관구분이 올바르지 않습니다.")
    if code_name(d["judge"], session=s) is None or not str(d["judge"]).startswith("5527"):
        errs.add("head", None, "judge", "교정 판정이 올바르지 않습니다.")
    elif code_name(d["judge"], session=s) == "합격" and "불합격" in judges:
        errs.add("head", None, "judge", "측정점에 불합격이 있어 교정 판정을 '합격'으로 할 수 없습니다.")


def calib_save(gauge_seq: int | None, calib_seq: int | None, data: dict, points: list[dict] | None = None, *,
               attach_group_seq: int | None = None, entered_by: int | None = None, session: Session | None = None) -> ClCalib:
    """교정 기록 저장(5.22절·7.16절). `calib_seq`가 없으면 새 기록, 있으면 승인 전 기록만 고친다(409).

    `data`: calib_date, due_date(비우면 교정일 + 주기 − 1일), lab_kind, lab_name, cert_no, as_found_ok, judge, adjust_note.
    `points`: 측정점(point_text, ref_value, read_value, tolerance). 오차·판정은 서버가 계산한다.
    성적서 파일이 든 첨부 묶음이 있어야 한다(★). 폐기한 계측기·확정(승인)된 기록은 409."""
    s = _s(session)
    today = clock.today()
    if calib_seq:
        c = s.get(ClCalib, calib_seq)
        if c is None:
            raise NotFound("없는 교정 기록입니다. 다시 조회하십시오.")
        if c.approved_by is not None:
            raise Conflict("승인된 교정 기록은 고칠 수 없습니다.")
        g = s.get(ClGauge, c.gauge_seq)
    else:
        c = None
        g = s.get(ClGauge, gauge_seq) if gauge_seq else None
        if g is None:
            raise Invalid("계측기를 고르십시오.", [])
    if g is None:
        raise NotFound("없는 계측기입니다.")
    if code_name(g.status, session=s) == "폐기":
        raise Conflict("폐기한 계측기의 교정 기록은 만들 수 없습니다.")
    errs = Errors()
    cd = data.get("calib_date")
    if cd is None:
        errs.add("head", None, "calib_date", "교정일은 필수 항목입니다.")
        errs.raise_if_any()
    due = data.get("due_date") or default_due(cd, g.cycle_months)
    afo = data.get("as_found_ok")
    afo = True if afo in (None, "") else (afo is True or str(afo).strip().lower() in ("1", "true", "y", "yes"))
    d = {"calib_date": cd, "due_date": due, "lab_kind": data.get("lab_kind"), "lab_name": data.get("lab_name"),
         "cert_no": (data.get("cert_no") or "").strip(), "as_found_ok": afo, "judge": data.get("judge"),
         "adjust_note": data.get("adjust_note")}
    dup = select(ClCalib.calib_seq).where(ClCalib.gauge_seq == g.gauge_seq, ClCalib.cert_no == d["cert_no"])
    if c is not None:
        dup = dup.where(ClCalib.calib_seq != c.calib_seq)
    if d["cert_no"] and s.scalars(dup).first() is not None:
        raise Conflict(f"이 계측기에 이미 있는 성적서번호입니다: {d['cert_no']}")
    group = attach_group_seq or (c.attach_group_seq if c is not None and c.attach_group_seq else None)
    if not _has_files(group, s):
        errs.add("head", None, "attach_group_seq", "교정 성적서 파일을 첨부하십시오.")
    parsed = _parse_points(s, points or [], errs)
    _validate_calib(s, g, d, [p["judge_name"] for p in parsed], errs, today)
    errs.raise_if_any()
    if c is None:
        c = ClCalib(gauge_seq=g.gauge_seq, entered_by=entered_by or _user() or 0, attach_group_seq=0, **d)
        s.add(c)
        s.flush()
    for k, v in d.items():
        setattr(c, k, v)
    _write_points(s, c, parsed)
    if group and group != c.attach_group_seq:
        from plant_common import attach as attachmod

        attachmod.claim(group, "cl_calib", c.calib_seq, session=s)
        c.attach_group_seq = group
    s.flush()
    return c


def calib_delete(calib_seq: int, *, session: Session | None = None) -> None:
    """승인 전 기록만 지운다(5.22절 버튼 `삭제(승인 전)`). 승인된 기록은 409."""
    s = _s(session)
    c = s.get(ClCalib, calib_seq)
    if c is None:
        raise NotFound("없는 교정 기록입니다.")
    if c.approved_by is not None:
        raise Conflict("승인된 교정 기록은 지울 수 없습니다.")
    for p in s.scalars(select(ClCalibPoint).where(ClCalibPoint.calib_seq == calib_seq)):
        s.delete(p)
    s.delete(c)
    s.flush()


def calib_reject(calib_seq: int, reason: str, *, session: Session | None = None) -> ClCalib:
    """[반려](5.22절): 승인 전 기록에 `[반려] 사유`를 남긴다. 이미 승인된 기록은 409."""
    s = _s(session)
    c = s.get(ClCalib, calib_seq)
    if c is None:
        raise NotFound("없는 교정 기록입니다.")
    if c.approved_by is not None:
        raise Conflict("승인된 교정 기록은 반려할 수 없습니다.")
    if not (reason or "").strip():
        raise Invalid("반려 사유를 넣으십시오.")
    old = c.adjust_note or ""
    if old.startswith("[반려] "):
        old = old.split(" / ", 1)[1] if " / " in old else ""
    c.adjust_note = (f"[반려] {reason.strip()}" + (f" / {old}" if old else ""))[:200]
    s.flush()
    return c


def calib_approve(calib_seq: int, *, by: int | None = None, session: Session | None = None) -> dict:
    """[승인](5.22절, 7.16절). 입력한 사람은 승인하지 못한다(403). 성적서 파일이 있어야 한다.

    승인하면 ① 계측기의 마지막 교정·교정일·차기 교정일·성적서번호·유효상태를 맞추고(교정중이던 계측기는 합격이면 `사용`, 불합격이면 `사용중지`),
    ② 교정 전 이탈이거나 불합격이면 영향 조사(계기 `이탈`·`불합격`)를, ③ 차기 교정일이 앞당겨지면 그 사이의 사용을 찾아 `만료사용` 조사를 만든다.
    반환: `{calib_seq, gauge_no, state, oot_seqs: [..]}`."""
    s = _s(session)
    c = s.get(ClCalib, calib_seq)
    if c is None:
        raise NotFound("없는 교정 기록입니다. 다시 조회하십시오.")
    if c.approved_by is not None:
        raise Conflict("이미 승인된 교정 기록입니다.")
    user = by if by is not None else _user()
    if user and user == c.entered_by:
        raise Forbidden("교정 기록을 입력한 사람은 승인할 수 없습니다.")
    if not _has_files(c.attach_group_seq, s):
        raise Invalid("교정 성적서 파일이 없습니다.")
    g = s.get(ClGauge, c.gauge_seq)
    if code_name(g.status, session=s) == "폐기":
        raise Conflict("폐기한 계측기의 교정 기록은 승인할 수 없습니다.")
    today = clock.today()
    prev = last_approved(g.gauge_seq, s)  # 이 기록을 넣기 전의 마지막 승인 교정
    old_due = g.due_date
    c.approved_by, c.approved_at = user or 0, clock.now()
    s.flush()
    refresh_gauge(g, today, session=s)
    judge = code_name(c.judge, session=s)
    if judge in PASS_JUDGES and code_name(g.status, session=s) == "교정중":
        g.status = code("5526", "사용", session=s)
    elif judge == "불합격" and code_name(g.status, session=s) != "사용중지":
        g.status = code("5526", "사용중지", session=s)
    s.flush()
    oots: list[int] = []
    trigger = "불합격" if judge == "불합격" else ("이탈" if not c.as_found_ok else None)
    if trigger:
        start = prev.calib_date if prev is not None else min(g.created_at.date() if g.created_at else c.calib_date, c.calib_date)
        oots.append(oot_create(g.gauge_seq, trigger, start, c.calib_date, calib_seq=c.calib_seq, session=s).oot_seq)
    if judge in PASS_JUDGES and old_due is not None and g.due_date is not None and g.due_date < old_due:
        lo, hi = g.due_date + timedelta(days=1), min(old_due, today)  # 차기 교정일이 앞당겨졌다: 앞당겨진 만료일 다음 날 ~ 원래 만료일
        if lo <= hi and oot_impact(g.gauge_no, lo, hi, session=s):
            oots.append(oot_create(g.gauge_seq, "만료사용", lo, hi, calib_seq=c.calib_seq, session=s).oot_seq)
    return {"calib_seq": c.calib_seq, "gauge_no": g.gauge_no, "state": code_name(g.valid_state, session=s), "oot_seqs": oots}


def calib_get(calib_seq: int, *, session: Session | None = None) -> dict | None:
    """교정 기록 머리 + 측정점 + 첨부 파일 수. 없으면 None."""
    s = _s(session)
    c = s.get(ClCalib, calib_seq)
    if c is None:
        return None
    pts = [{k: getattr(p, k) for k in ("serl", "point_text", "ref_value", "read_value", "error_value", "tolerance", "judge")}
           for p in s.scalars(select(ClCalibPoint).where(ClCalibPoint.calib_seq == calib_seq).order_by(ClCalibPoint.serl))]
    row = {k: getattr(c, k) for k in ("calib_seq", "gauge_seq", "calib_date", "due_date", "lab_kind", "lab_name", "cert_no",
                                      "as_found_ok", "judge", "adjust_note", "entered_by", "approved_by", "approved_at",
                                      "attach_group_seq")}
    row["points"] = pts
    row["files"] = len(att.attach_list(c.attach_group_seq, session=s)) if c.attach_group_seq else 0
    return row


# ================================================================ 영향 조회·조사 (7.16절, 5.23절)

OOT_FOLLOWUPS: dict[str, Callable[[Session, ClOot, ClOotItem], int | None]] = {}


def register_oot_followup(action: str, fn: Callable[[Session, ClOot, ClOotItem], int | None]) -> None:
    """조사 조치의 후속 처리를 등록한다. `action` = `재검사`(검사 요청을 만들고 요청 키를 돌려줌 → `retest_req_seq`) 또는
    `부적합`(`ncr_create`로 부적합을 열고 부적합 키를 돌려줌 → `ncr_seq`). 검사요청(05-04)·부적합(05-10)을 만드는 쪽이 부른다."""
    if action not in ("재검사", "부적합"):
        raise ValueError(f"후속 처리를 등록할 수 있는 조치는 재검사·부적합입니다: {action}")
    OOT_FOLLOWUPS[action] = fn


def oot_impact(gauge_no: str, d_from: date, d_to: date, *, session: Session | None = None) -> list[dict]:
    """영향 조회(5.23절 아래 시트): 그 계측기를 `d_from`~`d_to`에 쓴 기록. 취소된 검사는 뺀다.

    행: `{src_kind(검사·수압·PWHT), insp_seq, insp_no, charge_seq, charge_no, use_date, wo_seq, wo_no, item_seq, unit_no, judge}`.
    ① `qi_insp_gauge`(검사·수압) ② 04 `ht_charge`의 열처리로·기록계 번호(장입~출로 기간이 겹치는 차지, 장입 목록 행마다)."""
    s = _s(session)
    if d_from > d_to:
        raise Invalid("조회 기간의 시작이 끝보다 늦습니다.")
    cancel = code("5509", "취소", session=s)
    hydro = code("5512", "수압시험", session=s)
    rows: list[dict] = []
    q = (select(QiInsp, WoWorkorder.erp_wo_no, WoWorkorder.item_seq)
         .join(QiInspGauge, QiInspGauge.insp_seq == QiInsp.insp_seq)
         .outerjoin(WoWorkorder, WoWorkorder.wo_seq == QiInsp.wo_seq)
         .where(QiInspGauge.gauge_no == gauge_no, QiInsp.insp_date >= d_from, QiInsp.insp_date <= d_to, QiInsp.status != cancel)
         .order_by(QiInsp.insp_date, QiInsp.insp_seq))
    for i, wo_no, item_seq in s.execute(q):
        rows.append({"src_kind": "수압" if i.insp_form == hydro else "검사", "insp_seq": i.insp_seq, "insp_no": i.insp_no,
                     "charge_seq": None, "charge_no": None, "use_date": i.insp_date, "wo_seq": i.wo_seq, "wo_no": wo_no,
                     "item_seq": item_seq, "unit_no": i.unit_no, "judge": i.judge})
    cq = select(HtCharge).where((HtCharge.furnace_gauge_no == gauge_no) | (HtCharge.recorder_gauge_no == gauge_no))
    for c in s.scalars(cq.order_by(HtCharge.charge_no)):
        start = c.load_start_at or c.plan_load_at
        end = c.unload_end_at or c.hold_end_at or start
        if start is None or start.date() > d_to or end.date() < d_from:
            continue
        items = list(s.execute(select(HtChargeItem, WoWorkorder.erp_wo_no).outerjoin(WoWorkorder, WoWorkorder.wo_seq == HtChargeItem.wo_seq)
                               .where(HtChargeItem.charge_seq == c.charge_seq).order_by(HtChargeItem.line_no)))
        base = {"src_kind": "PWHT", "insp_seq": None, "insp_no": None, "charge_seq": c.charge_seq, "charge_no": c.charge_no,
                "use_date": start.date(), "judge": c.judge}
        if not items:
            rows.append({**base, "wo_seq": None, "wo_no": None, "item_seq": None, "unit_no": None})
        for ci, wo_no in items:
            rows.append({**base, "wo_seq": ci.wo_seq, "wo_no": wo_no, "item_seq": ci.item_seq, "unit_no": ci.unit_no})
    rows.sort(key=lambda r: (r["use_date"], r["src_kind"]))
    return rows


def _item_key(r: dict) -> tuple:
    return (r.get("src_kind"), r.get("insp_seq"), r.get("charge_seq"), r.get("wo_seq"), r.get("unit_no"))


def oot_create(gauge_seq: int, trigger: str, period_from: date, period_to: date, *, calib_seq: int | None = None,
               session: Session | None = None) -> ClOot:
    """영향 조사 만들기. 조사 대상은 영향 조회 결과(행마다 조치 `미정`). 대상이 없으면 바로 `영향없음`.
    계기 = `이탈`·`불합격`·`만료사용`. `CL-OOT` 알림(품질책임자)을 낸다(7.19절)."""
    s = _s(session)
    if trigger not in ("이탈", "불합격", "만료사용"):
        raise Invalid("조사 계기는 이탈·불합격·만료사용 중 하나입니다.")
    g = s.get(ClGauge, gauge_seq)
    if g is None:
        raise NotFound("없는 계측기입니다.")
    rows = oot_impact(g.gauge_no, period_from, period_to, session=s)
    o = ClOot(gauge_seq=gauge_seq, trigger=trigger, period_from=period_from, period_to=period_to, calib_seq=calib_seq,
              status=code("5530", "조사중" if rows else "영향없음", session=s),
              finding=None if rows else "조사 기간에 쓴 기록이 없습니다.")
    s.add(o)
    s.flush()
    for n, r in enumerate(rows, start=1):
        s.add(ClOotItem(oot_seq=o.oot_seq, serl=n, src_kind=r["src_kind"], insp_seq=r["insp_seq"], charge_seq=r["charge_seq"],
                        use_date=r["use_date"], wo_seq=r["wo_seq"], item_seq=r["item_seq"], unit_no=r["unit_no"], action=UNDECIDED))
    s.flush()
    from ..nt.services import nt_put

    nt_put("CL-OOT", [("U", u) for u in group_members("QAMGR", g.plant_seq, session=s)],
           {"plant_seq": g.plant_seq, "ref_table": "cl_oot", "ref_seq": o.oot_seq},
           {"gauge_no": g.gauge_no, "trigger": trigger, "n": len(rows)}, f"CL-OOT:{o.oot_seq}", session=s)
    return o


def oot_get(oot_seq: int, *, session: Session | None = None) -> dict | None:
    """조사 머리 + 대상 행(`items`). 없으면 None."""
    s = _s(session)
    o = s.get(ClOot, oot_seq)
    if o is None:
        return None
    items = [{k: getattr(i, k) for k in ("serl", "src_kind", "insp_seq", "charge_seq", "use_date", "wo_seq", "item_seq", "unit_no",
                                          "action", "ncr_seq", "retest_req_seq")}
             for i in s.scalars(select(ClOotItem).where(ClOotItem.oot_seq == oot_seq).order_by(ClOotItem.serl))]
    row = {k: getattr(o, k) for k in ("oot_seq", "gauge_seq", "trigger", "period_from", "period_to", "calib_seq", "status", "finding",
                                      "decided_by", "decided_at")}
    row["items"] = items
    return row


def oot_open_for(gauge_seq: int, *, session: Session | None = None) -> ClOot | None:
    """그 계측기의 `조사중` 조사 중 가장 나중 것."""
    s = _s(session)
    return s.scalars(select(ClOot).where(ClOot.gauge_seq == gauge_seq, ClOot.status == code("5530", "조사중", session=s))
                     .order_by(ClOot.oot_seq.desc())).first()


def oot_record(oot_seq: int, decisions: list[dict], finding: str | None, *, session: Session | None = None) -> dict:
    """[조사 기록](5.23절, 7.16절): `decisions` = `[{serl, action(영향없음·재검사·부적합)}]`, `finding` = 판단 근거.

    품질책임자(`CL.OOT`)가 한다(권한은 화면이 건다). `조사중`인 조사만(409). 조치가 `재검사`·`부적합`이고 후속 처리가 등록돼 있으면
    그것을 불러 요청·부적합 키를 행에 남긴다. 모든 행이 정해지면 조사 상태를 정한다(판단 근거 필수, 422): 전부 영향없음 → `영향없음`,
    부적합이 하나라도 있으면 `부적합발행`, 그 밖에는 `재검사`.
    반환: `{status, undecided, pending_followups: [serl]}`."""
    s = _s(session)
    o = s.get(ClOot, oot_seq)
    if o is None:
        raise NotFound("없는 조사입니다. 다시 조회하십시오.")
    if code_name(o.status, session=s) != "조사중":
        raise Conflict("이미 정해진 조사입니다.")
    errs = Errors()
    items = {i.serl: i for i in s.scalars(select(ClOotItem).where(ClOotItem.oot_seq == oot_seq))}
    pending: list[int] = []
    for n, dcs in enumerate(decisions or []):
        it = items.get(int(dcs.get("serl") or 0))
        act = dcs.get("action")
        if it is None:
            errs.add("items", n, "serl", "없는 조사 대상입니다.")
        elif act not in ACTIONS:
            errs.add("items", n, "action", "조치는 영향없음·재검사·부적합 중 하나입니다.")
    errs.raise_if_any()
    for dcs in decisions or []:
        it = items[int(dcs["serl"])]
        it.action = dcs["action"]
        it.ncr_seq = it.retest_req_seq = None
        fn = OOT_FOLLOWUPS.get(it.action)
        if fn is not None:
            seq = fn(s, o, it)
            if it.action == "부적합":
                it.ncr_seq = seq
            else:
                it.retest_req_seq = seq
        elif it.action in ("재검사", "부적합"):
            pending.append(it.serl)
    if (finding or "").strip():
        o.finding = finding.strip()[:1000]
    s.flush()
    undecided = [i for i in items.values() if i.action == UNDECIDED]
    if not undecided:
        if not (o.finding or "").strip():
            raise Invalid("판단 근거를 넣으십시오.", [])
        acts = {i.action for i in items.values()}
        o.status = code("5530", "부적합발행" if "부적합" in acts else ("재검사" if "재검사" in acts else "영향없음"), session=s)
        o.decided_by, o.decided_at = _user() or 0, clock.now()
    s.flush()
    return {"status": code_name(o.status, session=s), "undecided": len(undecided), "pending_followups": sorted(pending)}


def oot_record_rows(gauge_seq: int, rows: list[dict], action: str, finding: str, *, session: Session | None = None) -> dict:
    """영향 조회 행(`oot_impact`의 행)을 골라 한 번에 조치를 정한다. 그 계측기의 `조사중` 조사가 있으면 거기에,
    없으면 고른 행의 사용일 범위로 `만료사용` 조사를 새로 만들어(5.23절 [조사 기록] 창) 기록한다. 고른 행이 조사 대상에 없으면 더한다."""
    s = _s(session)
    if action not in ACTIONS:
        raise Invalid("조치는 영향없음·재검사·부적합 중 하나입니다.")
    if not rows:
        raise Invalid("조사할 행을 고르십시오.")
    g = s.get(ClGauge, gauge_seq)
    if g is None:
        raise NotFound("없는 계측기입니다.")
    days = [_d(r["use_date"]) if not isinstance(r["use_date"], str) else date.fromisoformat(r["use_date"][:10]) for r in rows]
    # 요청 행은 그대로 믿지 않는다: 그 계측기를 실제로 쓴 기록(영향 조회 결과)에 있는 행만 받고, 값은 서버가 찾은 것을 쓴다
    real = {_item_key(x): x for x in oot_impact(g.gauge_no, min(days), max(days), session=s)}
    for r in rows:
        if _item_key(r) not in real:
            raise Invalid("그 계측기를 쓴 기록이 아닌 행이 있습니다. 영향 조회를 다시 하십시오.")
    o = oot_open_for(gauge_seq, session=s)
    if o is None:
        o = oot_create(gauge_seq, "만료사용", min(days), max(days), session=s)
        if code_name(o.status, session=s) != "조사중":
            raise Conflict("그 기간에 쓴 기록이 없습니다.")
    have = {_item_key(r): r for r in oot_get(o.oot_seq, session=s)["items"]}
    serl_of = {k: v["serl"] for k, v in have.items()}
    nxt = max([v["serl"] for v in have.values()] or [0])
    decisions = []
    for r in rows:
        k = _item_key(r)
        if k not in serl_of:
            nxt += 1
            x = real[k]
            s.add(ClOotItem(oot_seq=o.oot_seq, serl=nxt, src_kind=x["src_kind"], insp_seq=x.get("insp_seq"), charge_seq=x.get("charge_seq"),
                            use_date=x["use_date"], wo_seq=x.get("wo_seq"), item_seq=x.get("item_seq"), unit_no=x.get("unit_no"), action=UNDECIDED))
            serl_of[k] = nxt
        decisions.append({"serl": serl_of[k], "action": action})
    s.flush()
    res = oot_record(o.oot_seq, decisions, finding, session=s)
    res["oot_seq"] = o.oot_seq
    return res
