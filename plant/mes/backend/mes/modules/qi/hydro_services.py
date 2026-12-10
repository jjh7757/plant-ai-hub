"""05 수압시험 — MES 05 7.9절, 5.6·5.16절, 6.5절 `qi_hydro`·`qi_hydro_step`, 3.2절 설정(`qi.hydro_factor_default`·`qi.gauge_range_min_pct`·
`qi.gauge_range_max_pct`·`qi.hydro_gauge_count`).

세션 규약은 `mes/core.py` 머리말과 같다(커밋하지 않는다). 이 파일은 `mes.core`를 import하지 않는다. 기능 `QI.HYDRO`.

| 처리 | 규칙 |
|---|---|
| `hydro_save` | 자체 수압 기록(검사형태 수압시험, 검사방식 검사원, 검사주체 자체)과 `qi_hydro`. 시험 압력 = MAWP × 계수(ITP 수압 활동의 `hydro_factor`, 없으면 `qi.hydro_factor_default`). 계산값과 다른 시험 압력은 사유★. 압력계 `qi.hydro_gauge_count`대 이상(확정·단계 기록 때 검사), 눈금 비율 = 시험 압력 ÷ 최대 눈금(작은 쪽)이 범위 밖이면 경고 |
| `hydro_step` | 승압 단계(시각·압력·두 계측기 지시). 압력계 수가 모자라면 409 `QI_GAUGE_COUNT`, 하나라도 그날 무효(막기 설정)면 409 `QI_GAUGE_INVALID`(7.9절 "단계 기록부터 막는다") |
| `hydro_hold` | [유지 시작]·[유지 끝](유지 시간 = 끝 − 시작, 분), 유지 중 강하 |
| `hydro_leak` | [누설 확인]: 누설 유무★·위치, 검사 압력 육안 |
| 확정(`prepare_confirm`) | 압력계 수·유효, 유지 끝, 유지 시간 ≥ ITP 활동 `hold_min`(짧으면 409 `QI_HOLD_SHORT`), 누설 확인. 항목 줄(검사항목 = 활동의 항목, 없으면 `HYDRO`): 판정은 넣은 값, 없으면 누설 없음·육안 이상 없음 → 합격(7.9절 "판정") |

외부 포인트(공인검사원 H·발주처 W)는 P05-08·05-05의 입회확인 기록으로 따로 확정한다(검사 기록 하나 = 검사주체 하나).
"""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, Errors, FieldError, Invalid

from ..md.models import MdInspItem
from ..sy.services import env, env_int
from ..wo.models import WoWorkorder
from . import insp_services as ins
from .common import Actor, cd, nm, now, row, sess, to_date, to_dt
from .models import QiHydro, QiHydroStep, QiInsp, QiInspGauge, QiInspItem, QiItp, QiItpAct

__all__ = ["hydro_save", "hydro_step", "hydro_hold", "hydro_leak", "prepare_confirm", "hydro_view", "hydro_act", "hydro_of_wo"]

Q3 = Decimal("0.001")


def _dec(v: Any, what: str, field: str, errs: Errors | None = None) -> Decimal | None:
    if v in (None, ""):
        return None
    try:
        return Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        if errs is not None:
            errs.add("head", None, field, f"{what}은(는) 숫자입니다.")
            return None
        raise Invalid(f"{what}은(는) 숫자입니다.", [FieldError("head", None, field, "숫자가 아닙니다.")], code="bad_value") from None


def hydro_act(wo: WoWorkorder, s: Session) -> QiItpAct | None:
    """이 작업지시 공정의 ITP 수압 활동(활동종류 `수압시험`)."""
    from .itp_services import itp_effective, itp_of_plan

    itp = itp_of_plan(wo.plan_seq, s)
    if not itp_effective(itp, s):
        return None
    return s.scalars(select(QiItpAct).where(QiItpAct.itp_seq == itp.itp_seq, QiItpAct.is_void == False,  # noqa: E712
                                            QiItpAct.act_kind == cd("5503", "수압시험", s), QiItpAct.proc_seq == wo.proc_seq)
                     .order_by(QiItpAct.sort_no)).first()


def hydro_of_wo(wo_seq: int, s: Session) -> QiInsp | None:
    """그 작업지시의 자체 수압 기록(취소 제외, 가장 최근)."""
    return s.scalars(select(QiInsp).where(QiInsp.wo_seq == wo_seq, QiInsp.insp_form == cd("5512", "수압시험", s),
                                          QiInsp.mode != cd("5511", "입회확인", s), QiInsp.status != cd("5509", "취소", s))
                     .order_by(QiInsp.insp_seq.desc())).first()


def _rec(insp_seq: Any, s: Session, *, editable: bool = True) -> tuple[QiInsp, QiHydro]:
    i = ins.load(insp_seq, s)
    h = s.get(QiHydro, i.insp_seq)
    if h is None:
        raise Conflict("수압시험 기록이 아닙니다.", code="bad_form")
    if editable and nm(i.status, s) not in ins.EDITABLE:
        raise Conflict(f"{nm(i.status, s)} 기록은 고칠 수 없습니다(정정을 먼저 하십시오).", code="not_editable")
    return i, h


def _ratio(test: Decimal | None, gauges: list[dict]) -> Decimal | None:
    tops = [Decimal(g["gauge"].range_max) for g in gauges if g["gauge"].range_max]
    if not test or not tops or min(tops) <= 0:
        return None
    return (test / min(tops) * 100).quantize(Decimal("0.1"), ROUND_HALF_UP)


def _ratio_warn(ratio: Decimal | None, s: Session) -> str | None:
    if ratio is None:
        return None
    lo, hi = Decimal(env("qi.gauge_range_min_pct", "25", session=s) or "25"), Decimal(env("qi.gauge_range_max_pct", "67", session=s) or "67")
    if ratio < lo or ratio > hi:
        return f"압력계 눈금 범위 확인 — 눈금 비율 {ratio}%(설정 {lo}~{hi}%)"
    return None


def hydro_save(data: dict, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[저장](P05-06 머리, 05-08): `insp_seq`(고칠 때), `wo_seq`★, `insp_date`(시험일, 기본 오늘), `act_seq`(기본 그 공정의 수압 활동),
    `target_item_seq`(기본 작업지시 품목), `prod_lot_no`, `mawp_mpa`★, `factor`(기본 활동 값·설정), `test_mpa`(기본 계산값, 다르면 `test_mpa_reason`★),
    `medium`★(물·기타), `water_temp_c`★, `gauges`[{gauge_no, use_role}](전체), `inspector_seq`, `result_seq`, `remark`.
    압력계가 그날 무효(막기)면 409 `QI_GAUGE_INVALID`. 반환 `hydro_view` + `warnings`."""
    s = sess(session)
    ins.need(actor, ins.FUNC_HYDRO, s, "수압시험을 기록할")
    errs = Errors()
    warnings: list[str] = []
    cur = None
    if data.get("insp_seq"):
        cur, h = _rec(data["insp_seq"], s)
        wo = s.get(WoWorkorder, cur.wo_seq)
    else:
        wo = s.get(WoWorkorder, int(data["wo_seq"])) if data.get("wo_seq") not in (None, "") else None
        if wo is None:
            raise Invalid("작업지시를 고르십시오.", [FieldError("head", None, "wo_seq", "필수 항목입니다.")], code="need_wo")
        h = None
    ins.need_row(actor, ins.FUNC_HYDRO, wo, s)
    act = ins._act_of(wo, data.get("act_seq"), s) if data.get("act_seq") else (s.get(QiItpAct, cur.act_seq) if cur and cur.act_seq else hydro_act(wo, s))
    mawp = _dec(data.get("mawp_mpa"), "설계압력", "mawp_mpa", errs) if "mawp_mpa" in data else (h.mawp_mpa if h else None)
    if mawp is None or mawp <= 0:
        errs.add("head", None, "mawp_mpa", "설계압력(MAWP)은 필수 항목입니다.")
    factor = _dec(data.get("factor"), "계수", "factor", errs) if data.get("factor") not in (None, "") else (
        Decimal(act.hydro_factor) if act and act.hydro_factor else (h.factor if h else Decimal(env("qi.hydro_factor_default", "1.5", session=s) or "1.5")))
    medium = (data.get("medium") if "medium" in data else (h.medium if h else None)) or None
    if not medium:
        errs.add("head", None, "medium", "매체는 필수 항목입니다.")
    temp = data.get("water_temp_c") if "water_temp_c" in data else (h.water_temp_c if h else None)
    if temp in (None, ""):
        errs.add("head", None, "water_temp_c", "수온은 필수 항목입니다.")
    errs.raise_if_any()
    calc = (Decimal(mawp) * Decimal(factor)).quantize(Q3, ROUND_HALF_UP)
    test = _dec(data.get("test_mpa"), "시험 압력", "test_mpa") if data.get("test_mpa") not in (None, "") else calc
    reason = (data.get("test_mpa_reason") or (h.test_mpa_reason if h else None) or "").strip() or None
    if test.quantize(Q3) != calc and not reason:
        raise Invalid("계산값과 다른 시험 압력은 사유가 필수입니다.", [FieldError("head", None, "test_mpa_reason", "사유를 넣으십시오.")],
                      code="need_reason")
    d = ins.resolve_date(data.get("insp_date"), wo=wo, cur=cur.insp_date if cur else None, actor=actor, s=s,
                         editable=cur is None or nm(cur.status, s) == "작성", what="시험일")
    gauges = None
    if "gauges" in data:
        gauges = ins._gauge_rows(data.get("gauges"), d, s, notify_ctx={"where": "수압시험", "plant_seq": wo.plant_seq,
                                                                       "crew_seq": actor.crew_seq if actor else None}, warnings=warnings)
    if cur is None:
        i = ins.insp_new(wo=wo, form="수압시험", mode="검사원", stage="해당없음", party="자체", d=d, s=s, actor=actor, act=act,
                         req_seq=int(data["req_seq"]) if data.get("req_seq") else None,
                         inspector_seq=int(data.get("inspector_seq") or 0) or (actor.worker_seq if actor else None),
                         result_seq=data.get("result_seq"), remark=data.get("remark"))
        h = QiHydro(insp_seq=i.insp_seq, target_item_seq=int(data.get("target_item_seq") or wo.item_seq), mawp_mpa=mawp, factor=factor, test_mpa=test,
                    medium=str(medium)[:20], water_temp_c=int(temp))
        s.add(h)
    else:
        i = cur
        i.insp_date = d
        if data.get("inspector_seq"):
            i.inspector_seq = int(data["inspector_seq"])
        if "remark" in data:
            i.remark = (data.get("remark") or None) and str(data["remark"])[:500]
        h.mawp_mpa, h.factor, h.test_mpa, h.medium, h.water_temp_c = mawp, factor, test, str(medium)[:20], int(temp)
        if data.get("target_item_seq"):
            h.target_item_seq = int(data["target_item_seq"])
    h.test_mpa_reason = reason if test.quantize(Q3) != calc else None
    if "prod_lot_no" in data:
        h.prod_lot_no = (data.get("prod_lot_no") or None) and str(data["prod_lot_no"])[:30]
    s.flush()
    if gauges is not None:
        ins.set_gauges(i, gauges, s)
    g_all = _gauges(i, s, warnings, check=False)
    h.gauge_ratio_pct = _ratio(test, g_all)
    w = _ratio_warn(h.gauge_ratio_pct, s)
    if w:
        warnings.append(w)
    s.flush()
    out = hydro_view(i.insp_seq, session=s)
    out["warnings"] = warnings
    return out


def _gauges(i: QiInsp, s: Session, warnings: list[str], *, check: bool = True, actor: Actor | None = None) -> list[dict]:
    rows = [{"gauge_no": g.gauge_no, "use_role": g.use_role} for g in s.scalars(select(QiInspGauge).where(QiInspGauge.insp_seq == i.insp_seq)
                                                                                .order_by(QiInspGauge.gauge_seq))]
    if check:
        need_n = env_int("qi.hydro_gauge_count", 2, session=s)
        if len(rows) < need_n:
            raise Conflict(f"압력계를 {need_n}대 이상 넣으십시오(지금 {len(rows)}대).", code="QI_GAUGE_COUNT")
    return ins._gauge_rows(rows, i.insp_date, s,
                           notify_ctx={"where": "수압시험", "plant_seq": i.plant_seq, "crew_seq": actor.crew_seq if actor else None} if check else None,
                           warnings=warnings)


def _when(raw: Any, actor: Actor | None, s: Session, what: str = "시각") -> datetime:
    """단계·유지의 시각(7.9절). **POP은 서버 시각만** — 받은 `at`은 쓰지 않는다(유지 시간 = 끝 − 시작이라 클라이언트 시각으로 만들 수 있다).
    관리 화면의 사후 입력은 미래 불가(422 `date_future`)·`qi.correct_days` 이내만(422 `date_old`). 시스템 호출은 그대로."""
    t = now()
    if actor is not None and actor.channel == "POP":
        return t
    at = to_dt(raw, what, field="at")
    if at is None:
        return t
    if actor is None or actor.who is None:
        return at
    if at > t:
        raise Invalid(f"{what}은(는) 지금 이후일 수 없습니다.", [FieldError("head", None, "at", "미래 시각입니다.")], code="date_future")
    days = env_int("qi.correct_days", 7, session=s)
    if (t.date() - at.date()).days > days:
        raise Invalid(f"{what}은(는) 오늘부터 {days}일 이내만 넣을 수 있습니다.", [FieldError("head", None, "at", f"{days}일 이내만 가능합니다.")], code="date_old")
    return at


def hydro_step(insp_seq: int, data: dict, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[단계 기록]: `at`(기본 지금), `pressure_mpa`★, `gauge1_mpa`, `gauge2_mpa`, `note`. 압력계 확인이 먼저(머리말)."""
    s = sess(session)
    ins.need(actor, ins.FUNC_HYDRO, s, "수압시험을 기록할")
    i, h = _rec(insp_seq, s)
    ins.need_row(actor, ins.FUNC_HYDRO, s.get(WoWorkorder, i.wo_seq), s)
    warnings: list[str] = []
    _gauges(i, s, warnings, actor=actor)
    p = _dec(data.get("pressure_mpa"), "압력", "pressure_mpa")
    if p is None:
        raise Invalid("압력은 필수 항목입니다.", [FieldError("head", None, "pressure_mpa", "필수 항목입니다.")], code="need_value")
    no = (max(s.scalars(select(QiHydroStep.step_no).where(QiHydroStep.insp_seq == i.insp_seq)), default=0) or 0) + 1
    g1, g2 = _dec(data.get("gauge1_mpa"), "압력계 1", "gauge1_mpa"), _dec(data.get("gauge2_mpa"), "압력계 2", "gauge2_mpa")
    if g1 is not None and g2 is not None and p and abs(g1 - g2) > p * Decimal("0.05"):
        warnings.append(f"두 압력계의 지시 차가 큽니다({g1} / {g2} MPa)")  # 7.9절 "표시만"
    s.add(QiHydroStep(insp_seq=i.insp_seq, step_no=no, at=_when(data.get("at"), actor, s), pressure_mpa=p, gauge1_mpa=g1,
                      gauge2_mpa=g2, note=str(data.get("note") or "")[:100]))
    s.flush()
    out = hydro_view(i.insp_seq, session=s)
    out["warnings"] = warnings
    return out


def hydro_hold(insp_seq: int, data: dict, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[유지 시작]·[유지 끝]: `action`★(`start`·`end`), `at`(기본 지금), `drop_mpa`(끝에서)."""
    s = sess(session)
    ins.need(actor, ins.FUNC_HYDRO, s, "수압시험을 기록할")
    i, h = _rec(insp_seq, s)
    ins.need_row(actor, ins.FUNC_HYDRO, s.get(WoWorkorder, i.wo_seq), s)
    warnings: list[str] = []
    _gauges(i, s, warnings, actor=actor)
    at = _when(data.get("at"), actor, s)
    act = data.get("action")
    if act == "start":
        h.hold_from, h.hold_to, h.hold_min = at, None, None
    elif act == "end":
        if h.hold_from is None:
            raise Conflict("유지 시작을 먼저 기록하십시오.", code="bad_state")
        if at < h.hold_from:
            raise Invalid("유지 끝이 시작보다 앞섭니다.", [FieldError("head", None, "at", "시각이 틀립니다.")], code="time_invalid")
        h.hold_to = at
        h.hold_min = int((at - h.hold_from).total_seconds() // 60)
        if data.get("drop_mpa") not in (None, ""):
            h.drop_mpa = _dec(data["drop_mpa"], "강하", "drop_mpa")
    else:
        raise Invalid("action은 start·end입니다.", code="bad_value")
    s.flush()
    out = hydro_view(i.insp_seq, session=s)
    out["warnings"] = warnings
    return out


def hydro_leak(insp_seq: int, data: dict, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[누설 확인]: `leak_yn`★(bool), `leak_location`(누설이면★), `visual_ok`(bool), `drop_mpa`."""
    s = sess(session)
    ins.need(actor, ins.FUNC_HYDRO, s, "수압시험을 기록할")
    i, h = _rec(insp_seq, s)
    ins.need_row(actor, ins.FUNC_HYDRO, s.get(WoWorkorder, i.wo_seq), s)
    if data.get("leak_yn") is None:
        raise Invalid("누설 유무는 필수 항목입니다.", [FieldError("head", None, "leak_yn", "필수 항목입니다.")], code="need_value")
    h.leak_yn = bool(data["leak_yn"])
    if h.leak_yn and not (data.get("leak_location") or "").strip():
        raise Invalid("누설이면 위치를 넣으십시오.", [FieldError("head", None, "leak_location", "필수 항목입니다.")], code="need_value")
    h.leak_location = (data.get("leak_location") or None) and str(data["leak_location"])[:200]
    if "visual_ok" in data:
        h.visual_ok = None if data["visual_ok"] is None else bool(data["visual_ok"])
    if data.get("drop_mpa") not in (None, ""):
        h.drop_mpa = _dec(data["drop_mpa"], "강하", "drop_mpa")
    s.flush()
    return hydro_view(i.insp_seq, session=s)


def min_hold(i: QiInsp, s: Session) -> int | None:
    """최소 유지 분 = 그 기록의 ITP 수압 활동의 `hold_min`(7.9절 "유지"). 환경설정 기본값은 없다. 활동이 없거나 비었으면 None(기준을 모름)."""
    a = s.get(QiItpAct, i.act_seq) if i.act_seq else None
    return int(a.hold_min) if a is not None and a.hold_min and a.hold_min > 0 else None


def prepare_confirm(i: QiInsp, actor: Actor | None, s: Session, *, judge: Any = None) -> list[str]:
    """확정 조건과 항목 줄(머리말 표의 "확정")."""
    h = s.get(QiHydro, i.insp_seq)
    if h is None:
        raise Conflict("수압시험 기록이 아닙니다.", code="bad_form")
    warnings: list[str] = []
    _gauges(i, s, warnings, actor=actor)
    if h.hold_from is None or h.hold_to is None:
        raise Conflict("유지 시작·끝을 기록하십시오.", code="QI_HOLD_OPEN")
    need_min = min_hold(i, s)
    if need_min is None:  # 기준을 모르면 막는다(0분으로 치면 어떤 유지도 통과한다)
        raise Conflict("ITP 수압 활동의 최소 유지 시간(hold_min)을 알 수 없어 확정할 수 없습니다. ITP 활동을 연결하거나 최소 유지를 넣으십시오.",
                       code="QI_HOLD_UNKNOWN")
    if (h.hold_min or 0) < need_min:
        raise Conflict(f"유지 시간 {h.hold_min or 0}분이 ITP 최소 유지 {need_min}분보다 짧습니다.", code="QI_HOLD_SHORT",
                       hold_min=h.hold_min, min_hold=need_min)
    if h.leak_yn is None:
        raise Conflict("누설 확인을 먼저 기록하십시오.", code="QI_LEAK_UNCHECKED")
    a = s.get(QiItpAct, i.act_seq) if i.act_seq else None
    item = s.get(MdInspItem, a.insp_item_seq) if a is not None and a.insp_item_seq else None
    if item is None:
        item = s.scalars(select(MdInspItem).where(MdInspItem.insp_item_cd == "HYDRO")).first()
    j = ins._code("6034", judge, s, allowed=ins.JUDGES)
    if j is None:
        cur = s.scalars(select(QiInspItem).where(QiInspItem.insp_seq == i.insp_seq, QiInspItem.insp_item_seq == item.insp_item_seq)).first()
        j = cur.item_judge if cur is not None and judge is None and nm(i.status, s) == "정정중" else None
    if j is None:
        j = cd("6034", "합격" if (not h.leak_yn and h.visual_ok is not False) else "불합격", s)
    ins.set_items(i, [{"insp_item": item, "result_value": f"{format(Decimal(h.test_mpa).normalize(), 'f')} MPa {h.hold_min}분"[:50],
                       "item_judge": j, "note": h.leak_location, "sort_no": 1}], s)
    return warnings


def hydro_view(insp_seq: int, *, session: Session | None = None) -> dict:
    """수압 기록 한 건(5.6·5.16절): 머리(`insp_row` + `qi_hydro`), `steps[]`, `gauges[]`, `witness[]`(연결된 입회확인 기록), 활동의 최소 유지 분."""
    s = sess(session)
    i = ins.load(insp_seq, s)
    h = s.get(QiHydro, i.insp_seq)
    head = ins.insp_row(i, s)
    if h is not None:
        head.update({k: v for k, v in row(h).items() if k != "insp_seq"})
    head["min_hold"] = min_hold(i, s) or 0
    from ..cl.models import ClGauge

    gauges = []
    for g in s.scalars(select(QiInspGauge).where(QiInspGauge.insp_seq == i.insp_seq).order_by(QiInspGauge.gauge_seq)):
        cg = s.get(ClGauge, g.gauge_seq)
        gauges.append({**{k: v for k, v in row(g).items() if k != "insp_seq"}, "range_min": cg.range_min if cg else None,
                       "range_max": cg.range_max if cg else None, "unit_name": cg.unit_name if cg else None})
    steps = [{k: v for k, v in row(x).items() if k != "insp_seq"}
             for x in s.scalars(select(QiHydroStep).where(QiHydroStep.insp_seq == i.insp_seq).order_by(QiHydroStep.step_no))]
    wit = []
    for w in s.scalars(select(QiInsp).where(QiInsp.link_insp_seq == i.insp_seq).order_by(QiInsp.insp_seq)):
        r = ins.insp_row(w, s)
        wit.append({k: r.get(k) for k in ("insp_seq", "insp_no", "insp_party_name", "witness_kind_name", "status_name", "judge_name", "insp_date",
                                          "witness_seq", "remark")})
    return {"head": head, "steps": steps, "gauges": gauges, "witness": wit}
