"""04 PWHT 차지 — 계획·장입·가열·출로·차트 판독·판정·취소 (MES 04 7.14절, 5.7·5.22·5.23절, 6.7절, 7.17절).

04-14 PWHT차지(관리 화면)와 P04-07 PWHT 패널(POP)이 같은 처리를 부른다. 이 파일은 `mes.core`를 import하지 않는다(순환을 막는다).

## 한눈에

| 처리 | 하는 일 |
|---|---|
| `charge_save(data, items, tcs, …)` | 계획 저장(신규·수정). 차지번호 채번, 장입 행 검사, 목표 계산, 열전대 |
| `charge_delete` / `charge_cancel` | 삭제(계획만) / 취소(계획·장입. 장입된 채로 남은 품목이 있으면 출로를 먼저) |
| `charge_recalc` | [목표 다시 계산] |
| `charge_load` / `charge_heat_start` / `charge_unload` | POP 장입·가열 시작·출로(열린 실적에 묶인다) |
| `charge_attach_files` | POP [차트 첨부] |
| `charge_chart_commit` | [차트 판독 저장]: 자동 대조 + 상태 `판정대기` + `HT-CHARGE-JUDGE` |
| `charge_judge` / `charge_link_ncr` | [판정](합격 → 이음 PWHT 반영, 불합격 → `HT-CHARGE-FAIL`) / 불합격 차지에 05 부적합번호 연결 |
| `calc_target` / `covered_joints` / `auto_check` | 목표 계산, 덮는 이음, 자동 대조(읽기만) |
| `charge_list` / `charge_view` / `charges_of_wo` / `pwht_book_items` | 조회(04-15, 패널, 06 데이터북 `weld_book_items`가 PWHT 목록으로 가져간다) |
| `panel_state` / `panel_on_close` / `panel_linked_count` | 03 패널 규약의 본문(`pop/pwht.py`가 `@pop_panel`로 감싼다) |

## 정한 것 (설계서가 비워 둔 세부. 04 12절 표와 같다)

- 거절은 `plant_common.errors`의 예외(422 `invalid`, 409 `conflict`, 403, 404). 본문 `code`에 업무 코드를 싣는다
  (`wo_in_other_charge`, `joint_in_other_charge`, `target_conflict`, `HT_GAUGE_INVALID`, `no_open_result` …).
- 판정·판독을 넣은 사람은 **사용자 키(`user_seq`)** 로 남긴다(`chart_by`·`judged_by`). 판정은 관리 화면에서만 하므로 같은 키로 견준다.
- 덮는 이음의 "현재 차수 용접 완료"는 `wd_joint.welded_at`이 있는 것으로 읽는다(6.5절 "용접 완료일시, 현재 차수").
- 하위 품목의 이음은 03 `mt_lineage_input`의 `생산Lot` 투입(취소 아님) → 그 생산계획의 작업지시 → 이음으로 찾는다(아직 구현 전이면 그 품목의 이음만).
- 목표 값이 없는 항목은 0으로 둔다(칸이 NOT NULL). 온도·유지 시간은 0이면 "없음"으로 읽는다. 덮는 이음이 없으면 자동 대조는 부적합이다("목표 조건 없음").
- 출로는 `장입`(가열 시작 전 중단)·`가열`·`출로`에서 받는다. 가열을 시작하지 않고 출로하면 상태는 `장입` 그대로이고(취소할 수 있게),
  가열을 시작한 뒤의 첫 출로에서 `출로`가 된다. 모든 행이 출로돼야 차트 판독을 받는다.
- 열전대를 더하고 빼는 것은 `가열` 전까지. 판독값(유지 최저·최고)은 모든 행이 출로된 뒤(`출로`·`판정대기`)에만 넣는다.
- `판정대기`에서 판독을 다시 저장하면 사건 `정정`으로 남기고 자동 대조를 다시 한다. 판정이 난 차지(`합격`·`불합격`)는 고치지 않는다(409 `ht_locked`).
  불합격 차지의 부적합번호 연결(`charge_link_ncr`)만 판정 뒤에도 할 수 있다(05가 돌려준 번호를 두는 자리).
- 한 작업지시가 한 차지에 둘 이상의 행으로 실리는 것은 `국부`에서 이음이 다를 때만이다.
- 삭제는 행을 지우고 기록(`ht_charge_log`)에 `취소` 사건("삭제 {차지번호}")만 남긴다(기록 테이블은 지우지 않는다).
"""

from __future__ import annotations

import base64
import binascii
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db import current_session
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from ..cl.models import ClGauge
from ..cl.calib_services import cl_notify_blocked
from ..cl.services import gauge_valid
from ..md.models import MdItem, MdWorker
from ..mt import services as mt_services
from ..nt.services import nt_put
from ..pp import services as pp_services
from ..sy import attach_services as att
from ..sy import services as _sy
from ..wd.models import WdJoint, WdJointHist, WdRepair, WdWps, WdWpsCombo, WdWpsRev
from ..wo.models import WoPlan, WoWorkorder
from ..wo.services import wo_get
from .models import HtCharge, HtChargeItem, HtChargeLog, HtTc

__all__ = [
    "OPEN_STATUS", "FN_EDIT", "FN_JUDGE", "FN_LOAD", "HtGaugeBlocked", "charge_save", "charge_delete", "charge_cancel", "charge_recalc",
    "charge_load", "charge_heat_start", "charge_unload", "charge_attach_files", "charge_chart_commit", "charge_judge", "charge_link_ncr",
    "calc_target", "covered_joints", "auto_check", "charge_list", "charge_view", "charge_get", "charges_of_wo", "pwht_book_items",
    "panel_state", "panel_on_close", "panel_linked_count", "gauge_state", "pwht_joints", "can_edit_charge", "latest_charge_of_wo",
]

FN_EDIT = "HT.CHARGE.EDIT"
FN_JUDGE = "HT.CHARGE.JUDGE"
FN_LOAD = "HT.LOAD"
PROC_CD = "P60"
OPEN_STATUS = ("계획", "장입", "가열", "출로", "판정대기")  # 4514 중 열린 것
WO_OK_STATUS = ("배분", "진행")  # 장입 행이 될 수 있는 작업지시 상태(2501)
_ONE_DAY = timedelta(days=1)
EDIT_STATUS = ("계획", "장입", "가열", "출로", "판정대기")  # 고칠 수 있는 상태
CHART_STATUS = ("출로", "판정대기")  # 판독값을 넣을 수 있는 상태


class HtGaugeBlocked(Conflict):
    """교정 만료 계측기로 장입하려 했다(7.14절). POP API가 `HT-GAUGE-INVALID` 알림이 남도록 요청의 쓰기를 커밋한다."""


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _c(s: Session, major: str, name: str) -> str:
    return _sy.code(major, name, session=s)


def _n(code_cd: str | None, s: Session) -> str | None:
    return _sy.code_name(code_cd, session=s) if code_cd else None


def _status(ch: HtCharge, s: Session) -> str:
    return _n(ch.status, s) or ""


def _i(v: Any, label: str, *, minimum: int | None = None, required: bool = False) -> int | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise Invalid(f"{label}을(를) 넣으십시오.", code="missing_field")
        return None
    try:
        n = int(float(str(v).strip())) if not isinstance(v, int) else v
    except (TypeError, ValueError):
        raise Invalid(f"{label}이(가) 숫자가 아닙니다.", code="invalid_field") from None
    if minimum is not None and n < minimum:
        raise Invalid(f"{label}은(는) {minimum} 이상이어야 합니다.", code="invalid_field")
    return n


def _dt(v: Any, label: str) -> datetime | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.replace(microsecond=0)
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    try:
        return datetime.fromisoformat(str(v)).replace(microsecond=0)
    except ValueError:
        raise Invalid(f"{label} 형식이 맞지 않습니다.", code="invalid_field") from None


def _log(s: Session, ch: HtCharge, event: str, at: datetime, *, by_user: int | None = None, by_worker: int | None = None,
         result_seq: int | None = None, term_seq: int | None = None, detail: str = "") -> None:
    s.add(HtChargeLog(charge_seq=ch.charge_seq, event=_c(s, "4524", event), at=at, by_user=by_user, by_worker=by_worker,
                      result_seq=result_seq, term_seq=term_seq, detail=(detail or "")[:500]))


# ================================================================ 덮는 이음과 목표 계산


def _lower_wo_seqs(s: Session, wo_seq: int) -> list[int]:
    """03 `mt_lineage_input`의 생산Lot 투입(취소 아님)이 가리키는 하위 생산계획의 작업지시들."""
    try:
        rows = mt_services.mt_lineage_input(wo_seq, session=s)
    except NotImplementedError:
        return []
    plan_nos = {r.get("prod_lot_plan_no") for r in rows
                if r.get("input_kind_name") == "생산Lot" and r.get("status_name") != "취소" and r.get("prod_lot_plan_no")}
    if not plan_nos:
        return []
    plans = list(s.scalars(select(WoPlan.plan_seq).where(WoPlan.erp_plan_no.in_(plan_nos))))
    if not plans:
        return []
    return list(s.scalars(select(WoWorkorder.wo_seq).where(WoWorkorder.plan_seq.in_(plans))))


def covered_joints(ht_kind: str, wo_seq: int, item_seq: int, joint_seq: int | None, *, session: Session | None = None) -> list[WdJoint]:
    """장입 행 하나가 덮는 이음(7.14절 "덮는 이음"). 국부면 그 행의 이음. 노내전체면 그 품목의 무효 아닌 이음과 하위 품목의 이음 중
    `pwht_req` = 1이고 현재 차수 용접이 끝난(`welded_at`) 것."""
    s = _s(session)
    if ht_kind == "국부":
        j = s.get(WdJoint, joint_seq) if joint_seq else None
        return [j] if j is not None and not j.is_void else []
    cond = (WdJoint.is_void == False, WdJoint.pwht_req == True, WdJoint.welded_at.is_not(None))  # noqa: E712
    found = {j.joint_seq: j for j in s.scalars(select(WdJoint).where(WdJoint.item_seq == item_seq, *cond))}
    lower = _lower_wo_seqs(s, wo_seq)
    if lower:
        for j in s.scalars(select(WdJoint).where(WdJoint.wo_seq.in_(lower), *cond)):
            found.setdefault(j.joint_seq, j)
    return sorted(found.values(), key=lambda j: j.joint_no)


def _combo_of(s: Session, j: WdJoint) -> WdWpsCombo | None:
    seq = j.combo_seq
    if j.repair_seq:
        rep = s.get(WdRepair, j.repair_seq)
        if rep is not None and rep.repair_combo_seq:
            seq = rep.repair_combo_seq
    return s.get(WdWpsCombo, seq) if seq else None


_METRICS = (  # (키, 라벨, 합치는 법: max 하한형·min 상한형, 콤보 칸)
    ("tgt_temp_min_c", "유지 온도 하한", max, "pwht_temp_min_c"),
    ("tgt_temp_max_c", "유지 온도 상한", min, "pwht_temp_max_c"),
    ("tgt_hold_min", "최소 유지(분)", max, "pwht_hold_min"),
    ("tgt_rate_from_c", "속도 제한 적용 온도", min, "pwht_rate_from_c"),
    ("tgt_heat_rate_max", "승온 속도 상한", min, "pwht_heat_rate_max"),
    ("tgt_cool_rate_max", "냉각 속도 상한", min, "pwht_cool_rate_max"),
    ("tgt_load_max_c", "장입·출로 온도 상한", min, "pwht_load_max_c"),
)


def calc_target(ht_kind: str, rows: list[dict], *, session: Session | None = None) -> dict:
    """장입 행들(`{wo_seq, item_seq, joint_seq}`)이 덮는 이음이 쓰는 WPS 조합에서 목표 조건을 계산한다(7.14절 "목표 계산", 읽기만).

    출력: `{tgt_temp_min_c, tgt_temp_max_c, tgt_hold_min, tgt_rate_from_c, tgt_heat_rate_max, tgt_cool_rate_max, tgt_load_max_c}`(없으면 None),
    `joint_count`, `joints`(이음번호 목록), `combos`(조합별 원래 값과 가장 엄한 항목: `[{wps_no, rev_no, combo_no, joint_count, 값…, strictest}]`),
    `conflict`(하한 > 상한), `warnings`."""
    s = _s(session)
    joints: dict[int, WdJoint] = {}
    for r in rows:
        for j in covered_joints(ht_kind, r["wo_seq"], r["item_seq"], r.get("joint_seq"), session=s):
            joints[j.joint_seq] = j
    by_combo: dict[int, list[WdJoint]] = {}
    combos: dict[int, WdWpsCombo] = {}
    for j in joints.values():
        cb = _combo_of(s, j)
        if cb is not None:
            combos[cb.combo_seq] = cb
            by_combo.setdefault(cb.combo_seq, []).append(j)
    out: dict[str, Any] = {k: None for k, *_ in _METRICS}
    strict: dict[int, list[str]] = {}
    for key, label, pick, col in _METRICS:
        vals = [(getattr(cb, col), cb.combo_seq) for cb in combos.values() if getattr(cb, col) is not None]
        if not vals:
            continue
        best = pick(v for v, _ in vals)
        out[key] = best
        for v, seq in vals:
            if v == best:
                strict.setdefault(seq, []).append(label)
    rows_out = []
    for seq, cb in sorted(combos.items(), key=lambda kv: kv[0]):
        rev = s.get(WdWpsRev, cb.wps_rev_seq)
        wps = s.get(WdWps, rev.wps_seq) if rev else None
        rows_out.append({"combo_seq": seq, "wps_no": wps.wps_no if wps else None, "rev_no": rev.rev_no if rev else None,
                         "combo_no": cb.combo_no, "joint_count": len(by_combo.get(seq, [])),
                         **{k: getattr(cb, col) for k, _l, _p, col in _METRICS}, "strictest": ", ".join(strict.get(seq, []))})
    warnings = []
    if not joints:
        warnings.append("PWHT 요구 이음 없음")
    lo, hi = out["tgt_temp_min_c"], out["tgt_temp_max_c"]
    return {**out, "joint_count": len(joints), "joints": [j.joint_no for j in joints.values()], "combos": rows_out,
            "conflict": lo is not None and hi is not None and lo > hi, "warnings": warnings}


def _apply_target(ch: HtCharge, t: dict) -> None:
    for key, *_ in _METRICS:
        v = t.get(key)
        if key in ("tgt_temp_min_c", "tgt_temp_max_c", "tgt_hold_min"):
            setattr(ch, key, v or 0)  # NOT NULL 칸: 0 = 없음
        else:
            setattr(ch, key, v)


def _check_target_conflict(t: dict) -> None:
    if t["conflict"]:
        raise Invalid(f"함께 열처리할 수 없는 조건입니다. 유지 온도 하한 {t['tgt_temp_min_c']}°C가 상한 {t['tgt_temp_max_c']}°C보다 높습니다.",
                      code="target_conflict")


# ================================================================ 계측기


def gauge_state(gauge_no: str | None, d: date | datetime, *, session: Session | None = None) -> dict:
    """05 `gauge_valid`의 결과를 화면·패널용으로 줄인 것: `{gauge_no, valid, due_date, message}`(valid가 None이면 확인하지 못함)."""
    s = _s(session)
    if not gauge_no:
        return {"gauge_no": gauge_no, "valid": None, "due_date": None, "message": ""}
    try:
        r = gauge_valid(gauge_no, d, session=s)
    except Exception:  # 확인하지 못함(valid None) — 막는 쪽(`gauge_blocks`)은 이것을 막음으로 본다. 화면·패널은 깨지지 않게 한다.
        return {"gauge_no": gauge_no, "valid": None, "due_date": None, "message": "계측기 유효 확인 실패", "block": True}
    return {"gauge_no": gauge_no, "valid": bool(r["valid"]), "due_date": r.get("due_date"), "message": r.get("message") or "",
            "block": bool(r.get("block"))}


def gauge_blocks(st: dict) -> bool:
    """`gauge_state` 결과가 장입을 막는가: 확인하지 못함(`valid` None)도 막는다(fail-closed). 거짓은 05 `block`(cl.block_expired)을 따른다."""
    return st["valid"] is None or (st["valid"] is False and st.get("block", True))


def _gauge_exists(s: Session, no: str) -> bool:
    return s.scalars(select(ClGauge.gauge_seq).where(ClGauge.gauge_no == no)).first() is not None


# ================================================================ 조회


def _wo_row(s: Session, wo_seq: int) -> dict | None:
    return wo_get(wo_seq, session=s)


def _item_rows(s: Session, ch: HtCharge) -> list[dict]:
    items = list(s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq).order_by(HtChargeItem.line_no)))
    wos = {w.wo_seq: w for w in s.scalars(select(WoWorkorder).where(WoWorkorder.wo_seq.in_({i.wo_seq for i in items} or {-1})))}
    its = {m.item_seq: m for m in s.scalars(select(MdItem).where(MdItem.item_seq.in_({i.item_seq for i in items} or {-1})))}
    joints = {j.joint_seq: j for j in s.scalars(select(WdJoint).where(WdJoint.joint_seq.in_({i.joint_seq for i in items if i.joint_seq} or {-1})))}
    people = {w.worker_seq: w.worker_name for w in s.scalars(select(MdWorker).where(MdWorker.worker_seq.in_(
        {x for i in items for x in (i.loaded_by, i.unloaded_by) if x} or {-1})))}
    out = []
    for i in items:
        w = wos.get(i.wo_seq)
        m = its.get(i.item_seq)
        j = joints.get(i.joint_seq) if i.joint_seq else None
        lim = ch.tgt_load_max_c
        out.append({
            "ci_seq": i.ci_seq, "charge_seq": i.charge_seq, "line_no": i.line_no, "wo_seq": i.wo_seq, "erp_wo_no": w.erp_wo_no if w else None,
            "wo_status": w.status if w else None, "wo_status_nm": _n(w.status, s) if w else None, "item_seq": i.item_seq,
            "item_no": m.item_no if m else None, "item_name": m.item_name if m else None, "joint_seq": i.joint_seq,
            "joint_no": j.joint_no if j else None, "position": i.position, "loaded_at": i.loaded_at, "loaded_by": i.loaded_by,
            "loaded_by_nm": people.get(i.loaded_by), "load_temp_c": i.load_temp_c, "unloaded_at": i.unloaded_at,
            "unloaded_by": i.unloaded_by, "unloaded_by_nm": people.get(i.unloaded_by), "unload_temp_c": i.unload_temp_c,
            "load_result_seq": i.load_result_seq, "unload_result_seq": i.unload_result_seq, "pjt_no": i.pjt_no, "unit_no": i.unit_no,
            "remark": i.remark, "updated_at": i.updated_at,
            "load_over": bool(lim and i.load_temp_c is not None and i.load_temp_c > lim),
            "unload_over": bool(lim and i.unload_temp_c is not None and i.unload_temp_c > lim)})
    return out


def _tc_rows(s: Session, ch: HtCharge) -> list[dict]:
    tcs = list(s.scalars(select(HtTc).where(HtTc.charge_seq == ch.charge_seq).order_by(HtTc.tc_seq)))
    lines = {i.ci_seq: i for i in s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq))}
    its = {m.item_seq: m.item_name for m in s.scalars(select(MdItem).where(MdItem.item_seq.in_({i.item_seq for i in lines.values()} or {-1})))}
    return [{"tc_seq": t.tc_seq, "charge_seq": t.charge_seq, "tc_no": t.tc_no, "channel": t.channel, "location": t.location,
             "ci_seq": t.ci_seq, "ci_line_no": lines[t.ci_seq].line_no if t.ci_seq in lines else None,
             "item_nm": its.get(lines[t.ci_seq].item_seq) if t.ci_seq in lines else None, "hold_min_c": t.hold_min_c,
             "hold_max_c": t.hold_max_c, "remark": t.remark, "updated_at": t.updated_at} for t in tcs]


def _head(s: Session, ch: HtCharge) -> dict:
    out = {c.key: getattr(ch, c.key) for c in ch.__mapper__.column_attrs}
    out.update(status_name=_n(ch.status, s), ht_kind_name=_n(ch.ht_kind, s), judge_name=_n(ch.judge, s), sec_grade_name=_n(ch.sec_grade, s))
    return out


def charge_view(ch: HtCharge, *, session: Session | None = None, on: date | None = None) -> dict:
    """차지 하나의 전부(머리 + 장입 행 + 열전대 + 장비 유효 + 진척). POP 패널과 04-14가 읽는다."""
    s = _s(session)
    d = on or clock.today()
    items = _item_rows(s, ch)
    head = _head(s, ch)
    head.update(tc_actual=len(list(s.scalars(select(HtTc.tc_seq).where(HtTc.charge_seq == ch.charge_seq)))),
                furnace=gauge_state(ch.furnace_gauge_no, d, session=s), recorder=gauge_state(ch.recorder_gauge_no, d, session=s),
                load_done=sum(1 for i in items if i["loaded_at"]), unload_done=sum(1 for i in items if i["unloaded_at"]),
                item_total=len(items))
    return {**head, "items": items, "tcs": _tc_rows(s, ch)}


def charge_get(key: int | str, *, session: Session | None = None) -> HtCharge | None:
    s = _s(session)
    if isinstance(key, str):
        return s.scalars(select(HtCharge).where(HtCharge.charge_no == key)).first()
    return s.get(HtCharge, key)


def _open_codes(s: Session) -> list[str]:
    return [_c(s, "4514", n) for n in OPEN_STATUS]


def charges_of_wo(wo_seq: int, *, session: Session | None = None, include_canceled: bool = False) -> list[HtCharge]:
    """작업지시가 실린 차지들(최근 것 먼저). 기본은 취소를 뺀다."""
    s = _s(session)
    q = (select(HtCharge).join(HtChargeItem, HtChargeItem.charge_seq == HtCharge.charge_seq).where(HtChargeItem.wo_seq == wo_seq)
         .order_by(HtCharge.charge_seq.desc()))
    rows = list(dict.fromkeys(s.scalars(q)))
    if not include_canceled:
        canceled = _c(s, "4514", "취소")
        rows = [c for c in rows if c.status != canceled]
    return rows


def latest_charge_of_wo(wo_seq: int, *, session: Session | None = None) -> HtCharge | None:
    rows = charges_of_wo(wo_seq, session=session)
    return rows[0] if rows else None


def charge_list(plant_seq: int, *, load_from: date | None = None, load_to: date | None = None, status: str | None = None,
                pjt_no: str | None = None, unit_no: str | None = None, item_seq: int | None = None, joint_no: str | None = None,
                furnace_gauge_no: str | None = None, charge_no: str | None = None, plan_from: date | None = None, plan_to: date | None = None,
                erp_wo_no: str | None = None, session: Session | None = None) -> list[dict]:
    """차지 목록(04-15 시트, 06 데이터북 PWHT 목록이 같은 처리를 쓴다). 한 줄 = 차지 하나. 등급으로 거르지 않는다(8.3절)."""
    s = _s(session)
    q = select(HtCharge).where(HtCharge.plant_seq == plant_seq)
    if status:
        q = q.where(HtCharge.status == status)
    if charge_no:
        q = q.where(HtCharge.charge_no.contains(charge_no.strip()))
    if furnace_gauge_no:
        q = q.where(HtCharge.furnace_gauge_no.contains(furnace_gauge_no.strip()))
    if load_from:
        q = q.where(HtCharge.load_start_at >= datetime(load_from.year, load_from.month, load_from.day))
    if load_to:
        q = q.where(HtCharge.load_start_at < datetime(load_to.year, load_to.month, load_to.day) + _ONE_DAY)
    if plan_from:
        q = q.where(HtCharge.plan_load_at >= datetime(plan_from.year, plan_from.month, plan_from.day))
    if plan_to:
        q = q.where(HtCharge.plan_load_at < datetime(plan_to.year, plan_to.month, plan_to.day) + _ONE_DAY)
    item_cond = []
    if pjt_no:
        item_cond.append(HtChargeItem.pjt_no.contains(pjt_no.strip()))
    if unit_no:
        item_cond.append(HtChargeItem.unit_no.contains(unit_no.strip()))
    if item_seq:
        item_cond.append(HtChargeItem.item_seq == int(item_seq))
    if erp_wo_no:
        item_cond.append(HtChargeItem.wo_seq.in_(select(WoWorkorder.wo_seq).where(WoWorkorder.erp_wo_no.contains(erp_wo_no.strip()))))
    if item_cond:
        q = q.where(HtCharge.charge_seq.in_(select(HtChargeItem.charge_seq).where(*item_cond)))
    if joint_no:
        q = q.where(HtCharge.charge_seq.in_(select(WdJoint.pwht_charge_seq).where(
            WdJoint.joint_no.contains(joint_no.strip()), WdJoint.pwht_charge_seq.is_not(None))))
    charges = list(s.scalars(q.order_by(HtCharge.plan_load_at.desc(), HtCharge.charge_seq.desc())))
    out = []
    for ch in charges:
        items = _item_rows(s, ch)
        wo_nos = list(dict.fromkeys(i["erp_wo_no"] for i in items if i["erp_wo_no"]))
        row = _head(s, ch)
        row.update(item_count=len(items), wo_nos=", ".join(wo_nos), hold_text=(f"{ch.act_temp_min_c}~{ch.act_temp_max_c}"
                                                                              if ch.act_temp_min_c is not None else None))
        out.append(row)
    return out



def pwht_joints(charge_seq: int, *, session: Session | None = None) -> list[dict]:
    """이 차지로 PWHT가 반영된 이음(04-15 아래 탭 [이음])."""
    s = _s(session)
    rows = []
    for j in s.scalars(select(WdJoint).where(WdJoint.pwht_charge_seq == charge_seq).order_by(WdJoint.joint_no)):
        rows.append({"joint_seq": j.joint_seq, "joint_no": j.joint_no, "status": j.status, "status_name": _n(j.status, s),
                     "repair_rev": j.repair_rev, "item_seq": j.item_seq, "wo_seq": j.wo_seq, "pwht_done_at": j.pwht_done_at,
                     "location": j.location, "last_insp_no": j.last_insp_no})
    return rows


def pwht_book_items(item_seq: int | None = None, unit_no: str | None = None, *, session: Session | None = None) -> list[dict]:
    """데이터북(06)이 가져가는 PWHT 기록(`weld_book_items`의 `pwht`): `[{charge_no, judge, judge_name, chart_bundle, status_name}]`.
    품목 또는 호기가 장입 행에 있는 차지 중 판정이 난(합격·불합격) 것. 04-15의 조회와 같은 차지 행을 쓴다(5.23절 규칙)."""
    s = _s(session)
    cond = []
    if item_seq is not None:
        cond.append(HtChargeItem.item_seq == item_seq)
    if unit_no:
        cond.append(HtChargeItem.unit_no == unit_no)
    if not cond:
        return []
    done = [_c(s, "4514", "합격"), _c(s, "4514", "불합격")]
    q = (select(HtCharge).where(HtCharge.status.in_(done), HtCharge.charge_seq.in_(select(HtChargeItem.charge_seq).where(*cond)))
         .order_by(HtCharge.charge_no))
    return [{"charge_seq": c.charge_seq, "charge_no": c.charge_no, "judge": c.judge, "judge_name": _n(c.judge, s),
             "status_name": _n(c.status, s), "judged_at": c.judged_at, "chart_bundle": c.chart_attach_group_seq} for c in s.scalars(q)]


# ================================================================ 권한 행 조건


def can_edit_charge(user: Any, wo_seqs: list[int], *, session: Session | None = None) -> bool:
    """`HT.CHARGE.EDIT`의 행 조건(8.2절): `FOREMAN`은 P60 워크센터 작업반(장입 행의 작업지시 작업반)의 반장일 때만. 다른 그룹(WELDENG·PRODCTL)과 설치 관리자는 조건 없음."""
    s = _s(session)
    from ..md.models import MdCrew

    if _sy.is_super(user):
        return True
    wseq = _sy.worker_seq_of(user)
    if wseq is None:
        return False
    groups = {g.group_cd for g in _sy.effective_groups(wseq, session=s)}
    if groups & {"WELDENG", "PRODCTL"}:
        return True
    if "FOREMAN" not in groups:
        return False
    mine = set(s.scalars(select(MdCrew.crew_seq).where(MdCrew.leader_worker_seq == wseq)))
    if not mine:
        return False
    crews = set(s.scalars(select(WoWorkorder.crew_seq).where(WoWorkorder.wo_seq.in_(wo_seqs or [-1]))))
    crews.discard(None)
    return crews <= mine


# ================================================================ 계획 저장 (7.14절 "계획")


def _resolve_wo(s: Session, row: dict, plant_seq: int, i: int) -> dict:
    wo = None
    key = row.get("erp_wo_no")
    if isinstance(key, str) and key.strip():
        wo = wo_get(key.strip(), session=s)
    elif row.get("wo_seq"):
        wo = wo_get(int(row["wo_seq"]), session=s)
    if wo is None:
        raise Invalid(f"장입 {i + 1}행: 없는 작업지시입니다.", code="no_such_wo")
    if wo["plant_seq"] != plant_seq:
        raise Invalid(f"장입 {i + 1}행: 다른 공장의 작업지시입니다.", code="wo_plant")
    if wo.get("proc_cd") != PROC_CD:
        raise Invalid(f"장입 {i + 1}행: 작업지시 {wo['erp_wo_no']}은(는) 열처리 공정({PROC_CD})이 아닙니다.", code="wo_not_p60")
    if (wo.get("status_name") or "") not in WO_OK_STATUS:
        raise Invalid(f"장입 {i + 1}행: 작업지시 {wo['erp_wo_no']}은(는) 배분·진행 상태가 아닙니다({wo.get('status_name')}).", code="wo_status")
    return wo


def _other_open_charge_of_wo(s: Session, wo_seq: int, except_charge: int | None) -> HtCharge | None:
    q = (select(HtCharge).join(HtChargeItem, HtChargeItem.charge_seq == HtCharge.charge_seq)
         .where(HtChargeItem.wo_seq == wo_seq, HtCharge.status.in_(_open_codes(s))))
    if except_charge:
        q = q.where(HtCharge.charge_seq != except_charge)
    return s.scalars(q).first()


def _other_open_charge_of_joint(s: Session, joint_seq: int, except_charge: int | None) -> HtCharge | None:
    q = (select(HtCharge).join(HtChargeItem, HtChargeItem.charge_seq == HtCharge.charge_seq)
         .where(HtChargeItem.joint_seq == joint_seq, HtCharge.status.in_(_open_codes(s))))
    if except_charge:
        q = q.where(HtCharge.charge_seq != except_charge)
    return s.scalars(q).first()


def _check_joint(s: Session, wo: dict, joint_no: Any, i: int) -> WdJoint:
    if not (isinstance(joint_no, str) and joint_no.strip()):
        raise Invalid(f"장입 {i + 1}행: 국부 열처리는 이음을 넣으십시오.", code="joint_required")
    j = s.scalars(select(WdJoint).where(WdJoint.joint_no == joint_no.strip())).first()
    if j is None:
        raise Invalid(f"장입 {i + 1}행: 없는 이음입니다({joint_no}).", code="no_such_joint")
    if j.is_void:
        raise Invalid(f"장입 {i + 1}행: 무효 처리된 이음입니다({j.joint_no}).", code="joint_void")
    if not j.pwht_req:
        raise Invalid(f"장입 {i + 1}행: PWHT를 요구하지 않는 이음입니다({j.joint_no}).", code="joint_not_pwht")
    if j.item_seq != wo["item_seq"]:
        raise Invalid(f"장입 {i + 1}행: 이음 {j.joint_no}은(는) 이 작업지시의 품목의 이음이 아닙니다.", code="joint_item")
    if j.pwht_done_at is not None:
        raise Conflict(f"이음 {j.joint_no}은(는) 이미 PWHT가 반영됐습니다.", code="joint_pwht_done")
    return j


def charge_save(data: dict, items: list[dict], tcs: list[dict], *, charge_seq: int | None = None, by_user: int | None = None,
                now: datetime | None = None, session: Session | None = None) -> tuple[HtCharge, list[str]]:
    """04-14 저장. 새 차지(`charge_seq` 없음)는 계획 상태로 만들고, 있는 차지는 상태가 허락하는 만큼만 고친다.

    `data`: `plant_seq`, `ht_kind`(코드값 또는 이름), `plan_load_at`, `furnace_gauge_no`, `recorder_gauge_no`, `procedure_ref`, `remark`,
    (판독) `hold_start_at`, `hold_end_at`, `act_heat_rate_max`, `act_cool_rate_max`, `attach_group_seq`.
    `items`·`tcs`: 시트 행(`_state` A·U·D). 출력: (차지, 경고 목록)."""
    s = _s(session)
    now = now or clock.now()
    warnings: list[str] = []
    ch = s.get(HtCharge, charge_seq) if charge_seq else None
    if charge_seq and ch is None:
        raise NotFound("차지가 없습니다. 다시 조회하십시오.")
    new = ch is None
    status = "계획" if new else _status(ch, s)
    if not new and status not in EDIT_STATUS:
        raise Conflict(f"{status} 차지는 고칠 수 없습니다.", code="ht_locked")

    def kind_name(v: Any) -> str:
        n = _n(v, s) if isinstance(v, str) and v.isdigit() else v
        if n not in ("노내전체", "국부"):
            raise Invalid("열처리구분을 고르십시오.", code="invalid_field")
        return n

    # ---- 머리
    if new:
        plant_seq = _i(data.get("plant_seq"), "공장", required=True)
        ht_kind = kind_name(data.get("ht_kind"))
        plan_at = _dt(data.get("plan_load_at"), "계획 장입 일시")
        if plan_at is None:
            raise Invalid("계획 장입 일시를 넣으십시오.", code="missing_field")
        for k, label in (("furnace_gauge_no", "열처리로 계측기 번호"), ("recorder_gauge_no", "기록계 계측기 번호")):
            if not (data.get(k) or "").strip():
                raise Invalid(f"{label}를 넣으십시오.", code="missing_field")
        ch = HtCharge(charge_no="(저장 중)", plant_seq=plant_seq, ht_kind=_c(s, "4515", ht_kind), status=_c(s, "4514", "계획"),
                      furnace_gauge_no=data["furnace_gauge_no"].strip(), recorder_gauge_no=data["recorder_gauge_no"].strip(),
                      procedure_ref=(data.get("procedure_ref") or None), plan_load_at=plan_at, tgt_temp_min_c=0, tgt_temp_max_c=0,
                      tgt_hold_min=0, tc_count=0, sec_grade=_c(s, "1511", "사내"), remark=(data.get("remark") or None))
        ch.charge_no = _sy.next_no("HT_CHARGE", plan_at, session=s)
        s.add(ch)
    else:
        plant_seq = ch.plant_seq
        ht_kind = _n(ch.ht_kind, s)
        if status == "계획":
            if data.get("ht_kind") not in (None, ""):
                ht_kind = kind_name(data["ht_kind"])
                ch.ht_kind = _c(s, "4515", ht_kind)
            if data.get("plan_load_at"):
                ch.plan_load_at = _dt(data["plan_load_at"], "계획 장입 일시")
            for k in ("furnace_gauge_no", "recorder_gauge_no"):
                if (data.get(k) or "").strip():
                    setattr(ch, k, data[k].strip())
        # 계획이 아니면 열처리구분·계획 장입 일시·계측기 번호는 고치지 않는다(보낸 값은 무시한다)
        if "procedure_ref" in data:
            ch.procedure_ref = data.get("procedure_ref") or None
        if "remark" in data:
            ch.remark = data.get("remark") or None
    for k, label in (("furnace_gauge_no", "열처리로"), ("recorder_gauge_no", "기록계")):
        if not _gauge_exists(s, getattr(ch, k)):
            raise Invalid(f"{label} 계측기 번호가 등록되어 있지 않습니다({getattr(ch, k)}).", code="no_such_gauge")
    s.flush()

    # ---- 장입 행
    rows_state: list[dict] = []
    existing = {i.ci_seq: i for i in s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq))}
    removed: set[int] = set()
    for idx, row in enumerate(items):
        st = row.get("_state")
        if st not in ("A", "U", "D"):
            continue
        if status not in ("계획", "장입"):
            raise Conflict("가열을 시작한 차지의 장입 목록은 고칠 수 없습니다.", code="ht_locked")
        if st == "D":
            obj = existing.get(int(row.get("ci_seq") or 0))
            if obj is None:
                raise Invalid(f"장입 {idx + 1}행: 이미 지워졌거나 없는 행입니다. 다시 조회하십시오.", code="no_such_row")
            if obj.loaded_at is not None:
                raise Conflict(f"장입 {obj.line_no}번 행은 이미 장입돼 뺄 수 없습니다.", code="ht_locked")
            removed.add(obj.ci_seq)
            continue
        rows_state.append({**row, "_idx": idx})
    for ci in removed:
        s.delete(existing.pop(ci))
    s.flush()
    kept = list(existing.values())
    for row in rows_state:
        i = row["_idx"]
        obj = None
        if row["_state"] == "U":
            obj = existing.get(int(row.get("ci_seq") or 0))
            if obj is None:
                raise Invalid(f"장입 {i + 1}행: 이미 지워졌거나 없는 행입니다. 다시 조회하십시오.", code="no_such_row")
            if obj.loaded_at is not None:
                # 장입된 행은 노 안 위치·비고만(품목·이음·작업지시는 장입 기록의 근거라 바꾸지 않는다)
                if "remark" in row:
                    obj.remark = row.get("remark") or ""
                continue
        wo = _resolve_wo(s, row, plant_seq, i)
        other = _other_open_charge_of_wo(s, wo["wo_seq"], ch.charge_seq)
        if other is not None:
            raise Conflict(f"작업지시 {wo['erp_wo_no']}은(는) 이미 차지 {other.charge_no}({_status(other, s)})에 실려 있습니다.", code="wo_in_other_charge")
        others = [k for k in kept if k is not obj]
        joint = None
        if ht_kind == "국부":
            joint = _check_joint(s, wo, row.get("joint_no"), i)
            o2 = _other_open_charge_of_joint(s, joint.joint_seq, ch.charge_seq)
            if o2 is not None:
                raise Conflict(f"이음 {joint.joint_no}은(는) 이미 차지 {o2.charge_no}({_status(o2, s)})에 실려 있습니다.", code="joint_in_other_charge")
            if any(k.joint_seq == joint.joint_seq for k in others):
                raise Conflict(f"이음 {joint.joint_no}이(가) 같은 차지에 두 번 실렸습니다.", code="joint_dup")
        elif any(k.wo_seq == wo["wo_seq"] for k in others):
            raise Conflict(f"작업지시 {wo['erp_wo_no']}이(가) 같은 차지에 두 번 실렸습니다.", code="wo_dup")
        vals = dict(wo_seq=wo["wo_seq"], item_seq=wo["item_seq"], joint_seq=joint.joint_seq if joint else None,
                    position=(row.get("position") or "").strip(), pjt_no=wo.get("pjt_no") or "", unit_no=wo.get("unit_no") or "",
                    remark=(row.get("remark") or "") if "remark" in row else (obj.remark if obj is not None else ""))
        if obj is not None:
            for k, v in vals.items():
                setattr(obj, k, v)
        else:
            line = row.get("line_no")
            obj = HtChargeItem(charge_seq=ch.charge_seq, line_no=int(line) if line else (max([k.line_no for k in kept] or [0]) + 1), **vals)
            s.add(obj)
            kept.append(obj)
        s.flush()
    live = list(s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq).order_by(HtChargeItem.line_no)))
    if not live:
        raise Invalid("장입 목록에 품목이 없습니다.", code="no_items")
    if len({i.line_no for i in live}) != len(live):
        raise Invalid("장입 순번이 겹칩니다.", code="invalid_field")
    # 열린 차지에 이미 실린 작업지시(저장 전 행)도 한 번 더: 새로 더한 행이 기존 열린 차지에 없는지는 위에서 봤다.

    # ---- 열전대
    tc_objs = {t.tc_seq: t for t in s.scalars(select(HtTc).where(HtTc.charge_seq == ch.charge_seq))}
    by_line = {i.line_no: i for i in live}
    for idx, row in enumerate(tcs):
        st = row.get("_state")
        if st not in ("A", "U", "D"):
            continue
        if st == "D":
            if status not in ("계획", "장입"):
                raise Conflict("가열을 시작한 차지의 열전대는 뺄 수 없습니다.", code="ht_locked")
            t = tc_objs.pop(int(row.get("tc_seq") or 0), None)
            if t is None:
                raise Invalid(f"열전대 {idx + 1}행: 이미 지워졌거나 없는 행입니다.", code="no_such_row")
            s.delete(t)
            continue
        if st == "A" and status not in ("계획", "장입"):
            raise Conflict("가열을 시작한 차지에는 열전대를 더할 수 없습니다.", code="ht_locked")
        no = (row.get("tc_no") or "").strip()
        loc = (row.get("location") or "").strip()
        if not no:
            raise Invalid(f"열전대 {idx + 1}행: 열전대 번호를 넣으십시오.", code="missing_field")
        if not loc:
            raise Invalid(f"열전대 {idx + 1}행: 붙인 위치를 넣으십시오.", code="missing_field")
        ci = None
        if row.get("ci_line_no") not in (None, ""):
            line_obj = by_line.get(int(row["ci_line_no"]))
            if line_obj is None:
                raise Invalid(f"열전대 {idx + 1}행: 붙인 품목(장입 순번 {row['ci_line_no']})이 없습니다.", code="no_such_row")
            ci = line_obj.ci_seq
        lo, hi = _i(row.get("hold_min_c"), "유지 구간 최저 온도"), _i(row.get("hold_max_c"), "유지 구간 최고 온도")
        if (lo is not None or hi is not None) and status not in CHART_STATUS:
            raise Invalid("차트 판독값은 모든 품목이 출로된 뒤에 넣습니다.", code="not_unloaded")
        if lo is not None and hi is not None and lo > hi:
            raise Invalid(f"열전대 {no}: 유지 구간 최저({lo})가 최고({hi})보다 높습니다.", code="invalid_field")
        if st == "A":
            t = HtTc(charge_seq=ch.charge_seq, tc_no=no, channel=(row.get("channel") or "").strip(), location=loc, ci_seq=ci,
                     hold_min_c=lo, hold_max_c=hi, remark=row.get("remark") or "")
            s.add(t)
        else:
            t = tc_objs.get(int(row.get("tc_seq") or 0))
            if t is None:
                raise Invalid(f"열전대 {idx + 1}행: 이미 지워졌거나 없는 행입니다.", code="no_such_row")
            t.tc_no, t.channel, t.location, t.ci_seq = no, (row.get("channel") or "").strip(), loc, ci
            t.hold_min_c, t.hold_max_c, t.remark = lo, hi, row.get("remark") or ""
    s.flush()
    all_tcs = list(s.scalars(select(HtTc).where(HtTc.charge_seq == ch.charge_seq)))
    if len({t.tc_no for t in all_tcs}) != len(all_tcs):
        raise Invalid("열전대 번호가 겹칩니다.", code="invalid_field")
    ch.tc_count = len(all_tcs)

    # ---- 판독 머리 칸
    chart_keys = ("hold_start_at", "hold_end_at", "act_heat_rate_max", "act_cool_rate_max")
    chart_given = any(data.get(k) not in (None, "") and str(data.get(k)) != str(getattr(ch, k) or "") for k in chart_keys)
    if chart_given and status not in CHART_STATUS:
        raise Invalid("차트 판독값은 모든 품목이 출로된 뒤에 넣습니다.", code="not_unloaded")
    if status in CHART_STATUS:
        for k in ("hold_start_at", "hold_end_at"):
            if k in data:
                setattr(ch, k, _dt(data[k], "유지 시각"))
        for k, label in (("act_heat_rate_max", "최대 승온 속도"), ("act_cool_rate_max", "최대 냉각 속도")):
            if k in data:
                setattr(ch, k, _i(data[k], label, minimum=0))
        _derive_actuals(ch, all_tcs)

    # ---- 첨부 묶음(화면 틀이 올린 묶음을 머리에 연결)
    grp = data.get("attach_group_seq")
    if grp and status in EDIT_STATUS and ch.chart_attach_group_seq != int(grp):
        ch.chart_attach_group_seq = int(grp)

    # ---- 등급·목표 계산
    wos = [wo_get(i.wo_seq, session=s) for i in live]
    grade = None
    for w in wos:
        grade = _sy.grade_max(grade, w["sec_grade"], session=s) if w else grade
    if grade:
        ch.sec_grade = grade
    if status in ("계획", "장입") or new:
        t = calc_target(ht_kind, [{"wo_seq": i.wo_seq, "item_seq": i.item_seq, "joint_seq": i.joint_seq} for i in live], session=s)
        _check_target_conflict(t)
        _apply_target(ch, t)
        warnings.extend(t["warnings"])
    s.flush()
    if new:
        _log(s, ch, "계획", now, by_user=by_user, detail=f"계획 {ch.charge_no}: {ht_kind}, 장입 {len(live)}행")
    elif status == "판정대기" and (chart_given or any(r.get("_state") in ("A", "U") for r in tcs)):
        _recheck(s, ch, now)
        _log(s, ch, "정정", now, by_user=by_user, detail="판독 정정(저장)")
    s.flush()
    return ch, warnings


def _derive_actuals(ch: HtCharge, tcs: list[HtTc]) -> None:
    ch.act_hold_min = (int((ch.hold_end_at - ch.hold_start_at).total_seconds() // 60)
                       if ch.hold_start_at and ch.hold_end_at and ch.hold_end_at > ch.hold_start_at else None)
    lows = [t.hold_min_c for t in tcs if t.hold_min_c is not None]
    highs = [t.hold_max_c for t in tcs if t.hold_max_c is not None]
    ch.act_temp_min_c = min(lows) if lows else None
    ch.act_temp_max_c = max(highs) if highs else None


def charge_recalc(charge_seq: int, *, by_user: int | None = None, now: datetime | None = None, session: Session | None = None) -> tuple[HtCharge, dict]:
    """[목표 다시 계산]: 지금의 WPS 조합 값으로 목표를 다시 구한다. 판정이 난 차지는 안 된다. 판정대기면 자동 대조도 다시 한다."""
    s = _s(session)
    now = now or clock.now()
    ch = _need(s, charge_seq)
    st = _status(ch, s)
    if st not in EDIT_STATUS:
        raise Conflict(f"{st} 차지는 고칠 수 없습니다.", code="ht_locked")
    items = list(s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)))
    t = calc_target(_n(ch.ht_kind, s), [{"wo_seq": i.wo_seq, "item_seq": i.item_seq, "joint_seq": i.joint_seq} for i in items], session=s)
    _check_target_conflict(t)
    _apply_target(ch, t)
    if st == "판정대기":
        _recheck(s, ch, now)
    s.flush()
    return ch, t


def _need(s: Session, charge_seq: int) -> HtCharge:
    ch = s.get(HtCharge, charge_seq)
    if ch is None:
        raise NotFound("차지가 없습니다. 다시 조회하십시오.")
    return ch


def charge_delete(charge_seq: int, *, by_user: int | None = None, now: datetime | None = None, session: Session | None = None) -> str:
    """삭제(계획만). 장입 기록이 하나라도 있으면 취소를 쓴다."""
    s = _s(session)
    now = now or clock.now()
    ch = _need(s, charge_seq)
    if _status(ch, s) != "계획":
        raise Conflict("계획 상태의 차지만 삭제할 수 있습니다. 장입된 차지는 [취소]를 쓰십시오.", code="not_plan")
    no = ch.charge_no
    _log(s, ch, "취소", now, by_user=by_user, detail=f"삭제 {no}")
    for model in (HtChargeItem, HtTc):
        for row in s.scalars(select(model).where(model.charge_seq == ch.charge_seq)):
            s.delete(row)
    s.delete(ch)
    s.flush()
    return no


def charge_cancel(charge_seq: int, reason: str, *, by_user: int | None = None, now: datetime | None = None,
                  session: Session | None = None) -> HtCharge:
    """[취소](계획·장입). 장입돼 아직 출로하지 않은 품목이 있으면 막는다(출로를 먼저 기록)."""
    s = _s(session)
    now = now or clock.now()
    ch = _need(s, charge_seq)
    st = _status(ch, s)
    if st not in ("계획", "장입"):
        raise Conflict(f"{st} 차지는 취소할 수 없습니다. 계획·장입 상태만 취소합니다.", code="cannot_cancel")
    if not (reason or "").strip():
        raise Invalid("취소 사유를 넣으십시오.", code="reason_required")
    stuck = [i for i in s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq))
             if i.loaded_at is not None and i.unloaded_at is None]
    if stuck:
        raise Conflict(f"장입된 품목 {len(stuck)}행이 있습니다. 출로를 먼저 기록하십시오.", code="loaded_items")
    ch.status = _c(s, "4514", "취소")
    _log(s, ch, "취소", now, by_user=by_user, detail=f"취소 사유: {reason.strip()}")
    s.flush()
    return ch


# ================================================================ POP 장입·가열 시작·출로·차트 첨부 (7.14절)


def _open_result(s: Session, wo_seq: int, worker_seq: int, term_seq: int | None) -> dict:
    r = pp_services.pp_open_result(wo_seq, worker_seq, term_seq, session=s)
    if r is None:
        raise Conflict("이 작업지시의 열린 실적이 없습니다. [시작]으로 작업을 연 뒤 기록하십시오.", code="no_open_result")
    if r.get("paused"):
        raise Conflict("정지 중인 실적에는 기록하지 않습니다. 정지를 푼 뒤 기록하십시오.", code="paused")
    return r


def _admin_users(s: Session, plant_seq: int, *groups: str) -> list[tuple[str, int]]:
    seen: dict[int, None] = {}
    for g in groups:
        for u in _sy.group_members(g, plant_seq, session=s):
            seen[u] = None
    return [("U", u) for u in seen]


def _target(ch: HtCharge) -> dict:
    return {"plant_seq": ch.plant_seq, "ref_table": "ht_charge", "ref_seq": ch.charge_seq, "sec_grade": "사내"}


def _check_gauges(s: Session, ch: HtCharge, d: date, *, crew_seq: int | None = None) -> None:
    """장입 전 두 계측기의 교정 유효(`ht.gauge_check`). 거짓이면 알림을 남기고 막는다."""
    if not _sy.env_bool("ht.gauge_check", True, session=s):
        return
    bad = []
    for no in (ch.furnace_gauge_no, ch.recorder_gauge_no):
        st = gauge_state(no, d, session=s)
        if gauge_blocks(st):
            bad.append((no, st["message"], st))
    if not bad:
        return
    recips = _admin_users(s, ch.plant_seq, "QAMGR", "WELDENG") + ([("C", crew_seq)] if crew_seq else [])
    for no, msg, st in bad:
        nt_put("HT-GAUGE-INVALID", recips, _target(ch), {"charge_no": ch.charge_no, "gauge_no": no}, f"HT-GAUGE:{ch.charge_seq}:{no}:{d.isoformat()}")
        # 05 `CL-BLOCKED`(7.16절): 자기 설정으로 막았으므로 막은 직후 직접 알린다(05 gauge_valid의 notify_ctx를 쓰지 않는다)
        cl_notify_blocked(no, d, {"block": True, "due_date": st.get("due_date"), "message": msg}, where="PWHT 장입", plant_seq=ch.plant_seq,
                          crew_seq=crew_seq, session=s)
    raise HtGaugeBlocked("; ".join(f"{no} {msg}" for no, msg, _st in bad) + " — 장입할 수 없습니다.", code="HT_GAUGE_INVALID")


def _lock_check(ch: HtCharge, s: Session, allowed: tuple[str, ...], what: str) -> str:
    st = _status(ch, s)
    if st not in allowed:
        if st in ("합격", "불합격", "취소"):
            raise Conflict(f"{st} 차지에는 {what}할 수 없습니다.", code="ht_locked")
        raise Conflict(f"지금 상태({st})에서는 {what}할 수 없습니다.", code="bad_state")
    return st


def charge_load(ci_seq: int, *, position: str | None, load_temp_c: Any, worker_seq: int, term_seq: int | None, crew_seq: int | None = None,
                now: datetime | None = None, session: Session | None = None) -> dict:
    """[장입]: 이 작업지시의 장입 행 하나를 노에 넣었다고 기록한다. 열린 실적에 묶인다. 장입 온도가 목표 상한을 넘으면 막지 않고 표시만 한다."""
    s = _s(session)
    now = now or clock.now()
    it = s.get(HtChargeItem, ci_seq)
    if it is None:
        raise NotFound("장입 행이 없습니다.")
    ch = _need(s, it.charge_seq)
    _lock_check(ch, s, ("계획", "장입"), "장입")
    if it.loaded_at is not None:
        raise Conflict("이미 장입한 행입니다.", code="already_loaded")
    pos = (position if position is not None else it.position or "").strip()
    if not pos:
        raise Invalid("노 안 위치를 넣으십시오.", code="missing_field")
    temp = _i(load_temp_c, "장입 온도(노 온도)", required=True)
    res = _open_result(s, it.wo_seq, worker_seq, term_seq)
    _check_gauges(s, ch, now.date(), crew_seq=crew_seq)
    it.position, it.loaded_at, it.loaded_by, it.load_temp_c, it.load_result_seq = pos, now, worker_seq, temp, res["result_seq"]
    if ch.load_start_at is None:
        ch.load_start_at = now
    if _status(ch, s) == "계획":
        ch.status = _c(s, "4514", "장입")
    s.flush()
    items = list(s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)))
    if all(i.loaded_at is not None for i in items):
        ch.load_end_at = max(i.loaded_at for i in items)
    over = bool(ch.tgt_load_max_c and temp > ch.tgt_load_max_c)
    _log(s, ch, "장입", now, by_worker=worker_seq, result_seq=res["result_seq"], term_seq=term_seq,
         detail=f"장입 {it.line_no}번 위치 {pos}, 노 온도 {temp}°C" + (f" — 장입 온도 상한 {ch.tgt_load_max_c}°C 초과" if over else ""))
    s.flush()
    return {"charge_seq": ch.charge_seq, "ci_seq": it.ci_seq, "status_name": _status(ch, s), "load_over": over, "result_seq": res["result_seq"],
            "message": f"장입을 기록했습니다.{' 장입 온도가 목표 상한을 넘었습니다(차지 기록에 표시).' if over else ''}"}


def charge_heat_start(charge_seq: int, *, wo_seq: int | None, worker_seq: int, term_seq: int | None, now: datetime | None = None,
                      session: Session | None = None) -> dict:
    """[가열 시작]: 모든 행이 장입되고 열전대 수가 `ht.tc_min` 이상일 때. 장입한 작업지시 중 하나의 열린 실적에 묶인다."""
    s = _s(session)
    now = now or clock.now()
    ch = _need(s, charge_seq)
    _lock_check(ch, s, ("장입",), "가열 시작")
    items = list(s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq).order_by(HtChargeItem.line_no)))
    pending = [i.line_no for i in items if i.loaded_at is None]
    if pending:
        raise Conflict(f"아직 장입하지 않은 행이 있습니다({', '.join(map(str, pending))}번).", code="not_all_loaded")
    tc_min = _sy.env_int("ht.tc_min", 2, session=s)
    tc_n = len(list(s.scalars(select(HtTc.tc_seq).where(HtTc.charge_seq == ch.charge_seq))))
    if tc_n < tc_min:
        raise Conflict(f"열전대가 {tc_n}개입니다. {tc_min}개 이상 붙여야 가열을 시작합니다(용접관리에 요청).", code="tc_short")
    wos = [wo_seq] if wo_seq else list(dict.fromkeys(i.wo_seq for i in items))
    res = None
    last: Exception | None = None
    for w in wos:
        if w not in {i.wo_seq for i in items}:
            raise Invalid("이 차지에 실리지 않은 작업지시입니다.", code="wo_not_in_charge")
        try:
            res = _open_result(s, w, worker_seq, term_seq)
            break
        except Conflict as e:
            last = e
    if res is None:
        raise last or Conflict("열린 실적이 없습니다.", code="no_open_result")
    ch.status, ch.heat_start_at = _c(s, "4514", "가열"), now
    ch.tc_count = tc_n
    _log(s, ch, "가열시작", now, by_worker=worker_seq, result_seq=res["result_seq"], term_seq=term_seq, detail=f"가열 시작, 열전대 {tc_n}개")
    s.flush()
    return {"charge_seq": ch.charge_seq, "status_name": "가열", "heat_start_at": now, "result_seq": res["result_seq"], "message": "가열 시작을 기록했습니다."}


def charge_unload(ci_seq: int, *, unload_temp_c: Any, worker_seq: int, term_seq: int | None, now: datetime | None = None,
                  session: Session | None = None) -> dict:
    """[출로]: 장입 행 하나를 노에서 뺐다고 기록한다. 열린 실적에 묶인다. 첫 출로(가열 뒤)에서 상태 `출로`."""
    s = _s(session)
    now = now or clock.now()
    it = s.get(HtChargeItem, ci_seq)
    if it is None:
        raise NotFound("장입 행이 없습니다.")
    ch = _need(s, it.charge_seq)
    st = _lock_check(ch, s, ("장입", "가열", "출로"), "출로")
    if it.loaded_at is None:
        raise Conflict("장입하지 않은 행은 출로할 수 없습니다.", code="not_loaded")
    if it.unloaded_at is not None:
        raise Conflict("이미 출로한 행입니다.", code="already_unloaded")
    temp = _i(unload_temp_c, "출로 온도(노 온도)", required=True)
    res = _open_result(s, it.wo_seq, worker_seq, term_seq)
    it.unloaded_at, it.unloaded_by, it.unload_temp_c, it.unload_result_seq = now, worker_seq, temp, res["result_seq"]
    if st == "가열":
        ch.status = _c(s, "4514", "출로")
    s.flush()
    items = list(s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)))
    if all(i.unloaded_at is not None for i in items):
        ch.unload_end_at = max(i.unloaded_at for i in items)
    over = bool(ch.tgt_load_max_c and temp > ch.tgt_load_max_c)
    _log(s, ch, "출로", now, by_worker=worker_seq, result_seq=res["result_seq"], term_seq=term_seq,
         detail=f"출로 {it.line_no}번, 노 온도 {temp}°C" + (f" — 출로 온도 상한 {ch.tgt_load_max_c}°C 초과" if over else ""))
    s.flush()
    return {"charge_seq": ch.charge_seq, "ci_seq": it.ci_seq, "status_name": _status(ch, s), "unload_over": over, "result_seq": res["result_seq"],
            "message": f"출로를 기록했습니다.{' 출로 온도가 목표 상한을 넘었습니다(차지 기록에 표시).' if over else ''}"}


def charge_attach_files(charge_seq: int, files: list[dict], *, worker_seq: int | None, term_seq: int | None, by_user: int | None = None,
                        now: datetime | None = None, session: Session | None = None) -> dict:
    """[차트 첨부](사진·파일): `files` = `[{name, data_b64}]`. 01 `attach_put`(출처 `POP촬영`)으로 차지의 차트 묶음에 올린다. 판정이 난 차지는 안 된다."""
    s = _s(session)
    now = now or clock.now()
    ch = _need(s, charge_seq)
    _lock_check(ch, s, ("장입", "가열", "출로", "판정대기"), "차트를 첨부")
    if not files:
        raise Invalid("올릴 파일이 없습니다.", code="missing_field")
    parts = []
    for f in files:
        name = str(f.get("name") or "chart.jpg")
        try:
            data = base64.b64decode(str(f.get("data_b64") or ""), validate=True)
        except (binascii.Error, ValueError):
            raise Invalid("파일 데이터가 올바르지 않습니다.", code="invalid_field") from None
        if not data:
            raise Invalid("빈 파일은 올릴 수 없습니다.", code="invalid_field")
        parts.append((name, data))
    grp, serls = att.attach_put(ch.chart_attach_group_seq, parts, ch.sec_grade, "자사", "04", "ht_charge", ch.charge_seq, "POP촬영", session=s)
    ch.chart_attach_group_seq = grp
    _log(s, ch, "차트입력", now, by_worker=worker_seq, by_user=by_user, term_seq=term_seq, detail=f"차트 파일 {len(serls)}개 첨부")
    s.flush()
    return {"charge_seq": ch.charge_seq, "attach_group_seq": grp, "count": len(serls), "message": f"차트 파일 {len(serls)}개를 첨부했습니다."}


# ================================================================ 차트 판독 저장과 자동 대조 (7.14절)


def auto_check(ch: HtCharge, *, session: Session | None = None) -> tuple[bool, str, list[dict]]:
    """자동 대조(7.14절): 유지 최저·최고, 유지 시간, 승온·냉각 속도, 장입·출로 온도, 열전대 수, 출로일 계측기 유효. 항목마다 적합·부적합.
    출력: (모두 적합인가, `auto_detail` 글(500자), 항목 목록 `[{name, ok, value, limit}]`)."""
    s = _s(session)
    tcs = list(s.scalars(select(HtTc).where(HtTc.charge_seq == ch.charge_seq)))
    items = list(s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)))
    rows: list[dict] = []

    def add(name: str, ok: bool, value: Any, limit: str) -> None:
        rows.append({"name": name, "ok": bool(ok), "value": value, "limit": limit})

    defined = ch.tgt_temp_min_c > 0 or ch.tgt_temp_max_c > 0 or ch.tgt_hold_min > 0
    if not defined:
        add("목표 조건", False, "없음", "PWHT 요구 이음 없음 — 판정자가 확인")
    lows = [t.hold_min_c for t in tcs if t.hold_min_c is not None]
    highs = [t.hold_max_c for t in tcs if t.hold_max_c is not None]
    if ch.tgt_temp_min_c > 0:
        add("유지 최저", bool(lows) and min(lows) >= ch.tgt_temp_min_c, min(lows) if lows else None, f"≥ {ch.tgt_temp_min_c}°C")
    if ch.tgt_temp_max_c > 0:
        add("유지 최고", bool(highs) and max(highs) <= ch.tgt_temp_max_c, max(highs) if highs else None, f"≤ {ch.tgt_temp_max_c}°C")
    if ch.tgt_hold_min > 0:
        add("유지 시간", ch.act_hold_min is not None and ch.act_hold_min >= ch.tgt_hold_min, ch.act_hold_min, f"≥ {ch.tgt_hold_min}분")
    if ch.tgt_heat_rate_max is not None:
        add("최대 승온 속도", ch.act_heat_rate_max is not None and ch.act_heat_rate_max <= ch.tgt_heat_rate_max, ch.act_heat_rate_max,
            f"≤ {ch.tgt_heat_rate_max}°C/h")
    if ch.tgt_cool_rate_max is not None:
        add("최대 냉각 속도", ch.act_cool_rate_max is not None and ch.act_cool_rate_max <= ch.tgt_cool_rate_max, ch.act_cool_rate_max,
            f"≤ {ch.tgt_cool_rate_max}°C/h")
    if ch.tgt_load_max_c is not None:
        temps = [t for i in items for t in (i.load_temp_c, i.unload_temp_c) if t is not None]
        add("장입·출로 온도", bool(temps) and max(temps) <= ch.tgt_load_max_c, max(temps) if temps else None, f"≤ {ch.tgt_load_max_c}°C")
    tc_min = _sy.env_int("ht.tc_min", 2, session=s)
    add("열전대 수", len(tcs) >= tc_min, len(tcs), f"≥ {tc_min}개")
    d = (ch.unload_end_at or clock.now()).date()
    for label, no in (("열처리로 교정", ch.furnace_gauge_no), ("기록계 교정", ch.recorder_gauge_no)):
        g = gauge_state(no, d, session=s)
        add(label, g["valid"] is True, no, f"{d.isoformat()} 유효" + (f" ({g['message']})" if g["valid"] is False and g["message"] else ""))
    detail = " | ".join(f"{r['name']} {'적합' if r['ok'] else '부적합'}({r['value']} / {r['limit']})" for r in rows)
    return all(r["ok"] for r in rows), detail[:500], rows


def _recheck(s: Session, ch: HtCharge, now: datetime) -> None:
    tcs = list(s.scalars(select(HtTc).where(HtTc.charge_seq == ch.charge_seq)))
    _derive_actuals(ch, tcs)
    ok, detail, _ = auto_check(ch, session=s)
    ch.auto_ok, ch.auto_detail = ok, detail


def charge_chart_commit(charge_seq: int, *, by_user: int | None, now: datetime | None = None, session: Session | None = None) -> dict:
    """[차트 판독 저장]: 모든 장입 행이 출로된 뒤, 유지 시각·열전대 판독·차트 파일을 확인하고 자동 대조를 한 다음 상태를 `판정대기`로 바꾼다.
    판정대기에서 다시 하면 사건 `정정`이다. 알림 `HT-CHARGE-JUDGE`."""
    s = _s(session)
    now = now or clock.now()
    ch = _need(s, charge_seq)
    st = _lock_check(ch, s, ("출로", "판정대기"), "차트 판독을 저장")
    items = list(s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)))
    pending = [i.line_no for i in items if i.unloaded_at is None]
    if pending:
        raise Conflict(f"아직 출로하지 않은 행이 있습니다({', '.join(map(str, pending))}번).", code="not_all_unloaded")
    tcs = list(s.scalars(select(HtTc).where(HtTc.charge_seq == ch.charge_seq)))
    if ch.hold_start_at is None or ch.hold_end_at is None:
        raise Invalid("유지 시작·끝 시각을 넣으십시오.", code="missing_field")
    if ch.hold_end_at <= ch.hold_start_at:
        raise Invalid("유지 끝이 유지 시작보다 늦어야 합니다.", code="invalid_field")
    if not tcs or any(t.hold_min_c is None or t.hold_max_c is None for t in tcs):
        raise Invalid("열전대마다 유지 구간 최저·최고 온도를 넣으십시오.", code="missing_field")
    if not ch.chart_attach_group_seq or not att.attach_list(ch.chart_attach_group_seq, session=s):
        raise Invalid("차트 파일을 첨부하십시오.", code="chart_required")
    _derive_actuals(ch, tcs)
    ok, detail, _rows = auto_check(ch, session=s)
    ch.auto_ok, ch.auto_detail = ok, detail
    ch.chart_by, ch.chart_at = by_user, now
    ch.status = _c(s, "4514", "판정대기")
    _log(s, ch, "정정" if st == "판정대기" else "차트입력", now, by_user=by_user,
         detail=("판독 정정: " if st == "판정대기" else "차트 판독 입력: ") + f"자동 대조 {'모두 적합' if ok else '부적합 있음'}")
    nt_put("HT-CHARGE-JUDGE", _admin_users(s, ch.plant_seq, "WELDENG", "QAMGR"), _target(ch), {"charge_no": ch.charge_no},
           f"HT-CHARGE-JUDGE:{ch.charge_seq}:{now.isoformat()}")
    s.flush()
    return {"charge_seq": ch.charge_seq, "status_name": "판정대기", "auto_ok": ok, "auto_detail": detail,
            "message": f"차트 판독을 저장했습니다. 자동 대조 {'모두 적합' if ok else '부적합 있음'} — 판정대기."}


# ================================================================ 판정 (7.14절)


def charge_judge(charge_seq: int, verdict: str, *, by_user: int | None, note: str | None = None, reason: str | None = None,
                 ncr_no: str | None = None, now: datetime | None = None, session: Session | None = None) -> dict:
    """[판정](`HT.CHARGE.JUDGE`는 부르는 쪽이 확인): `verdict` = `합격`·`불합격`. 판독을 넣은 사람과 달라야 한다. 자동 대조가 부적합인데 `합격`이면 사유.
    합격이면 같은 트랜잭션에서 덮는 이음마다 `pwht_charge_seq`·`pwht_done_at`과 `wd_joint_hist`(PWHT반영). 불합격이면 `HT-CHARGE-FAIL`."""
    s = _s(session)
    now = now or clock.now()
    ch = _need(s, charge_seq)
    _lock_check(ch, s, ("판정대기",), "판정")
    if verdict not in ("합격", "불합격"):
        raise Invalid("판정은 합격·불합격 중에서 고르십시오.", code="invalid_field")
    if ch.chart_by is not None and by_user is not None and ch.chart_by == by_user:
        raise Forbidden("차트 판독을 넣은 사람은 판정할 수 없습니다. 다른 사람이 판정하십시오.", code="same_person")
    if verdict == "합격" and not ch.auto_ok and not (reason or "").strip():
        raise Invalid("자동 대조가 부적합입니다. 합격으로 판정하려면 사유를 넣으십시오.", code="reason_required")
    memo = (note or "").strip()
    if verdict == "합격" and not ch.auto_ok and (reason or "").strip():
        memo = (memo + " / " if memo else "") + f"합격 사유: {reason.strip()}"
    ch.judge, ch.judged_by, ch.judged_at, ch.judge_note = _c(s, "6034", verdict), by_user, now, memo[:500] or None
    ch.status = _c(s, "4514", verdict)
    reflected: list[str] = []
    if verdict == "합격":
        for j in _joints_of_charge(s, ch):
            before = j.status
            j.pwht_charge_seq, j.pwht_done_at = ch.charge_seq, now
            s.add(WdJointHist(joint_seq=j.joint_seq, event=_c(s, "4521", "PWHT반영"), from_status=before, to_status=j.status,
                              repair_rev=j.repair_rev, ref_text=ch.charge_no, by_user=by_user, src="관리화면",
                              detail=f"PWHT 차지 {ch.charge_no} 합격", at=now))
            reflected.append(j.joint_no)
    else:
        if (ncr_no or "").strip():
            ch.ncr_no = ncr_no.strip()[:20]
        nt_put("HT-CHARGE-FAIL", _admin_users(s, ch.plant_seq, "QAMGR", "PRODCTL", "WELDENG"), _target(ch),
               {"charge_no": ch.charge_no, "auto_detail": ch.auto_detail or ""}, f"HT-CHARGE-FAIL:{ch.charge_seq}")
    _log(s, ch, "판정", now, by_user=by_user, detail=f"판정 {verdict}" + (f", 이음 {len(reflected)}개 PWHT 반영" if reflected else "") +
         (f", 부적합 {ch.ncr_no}" if ch.ncr_no else "") + (f" — {memo}" if memo else ""))
    s.flush()
    return {"charge_seq": ch.charge_seq, "status_name": verdict, "reflected": reflected,
            "message": f"{verdict}으로 판정했습니다." + (f" 이음 {len(reflected)}개에 PWHT를 반영했습니다." if reflected else
                                                          " 05 부적합관리에서 부적합을 발행하고 번호를 연결하십시오.")}


def _joints_of_charge(s: Session, ch: HtCharge) -> list[WdJoint]:
    kind = _n(ch.ht_kind, s)
    found: dict[int, WdJoint] = {}
    for i in s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)):
        for j in covered_joints(kind, i.wo_seq, i.item_seq, i.joint_seq, session=s):
            found[j.joint_seq] = j
    return sorted(found.values(), key=lambda j: j.joint_no)


def charge_link_ncr(charge_seq: int, ncr_no: str, *, by_user: int | None, now: datetime | None = None, session: Session | None = None) -> HtCharge:
    """불합격 차지에 05가 돌려준 부적합번호를 둔다(판정 뒤에도 할 수 있는 유일한 수정)."""
    s = _s(session)
    now = now or clock.now()
    ch = _need(s, charge_seq)
    if _status(ch, s) != "불합격":
        raise Conflict("불합격 차지에만 부적합번호를 연결합니다.", code="bad_state")
    if not (ncr_no or "").strip():
        raise Invalid("부적합번호를 넣으십시오.", code="missing_field")
    ch.ncr_no = ncr_no.strip()[:20]
    _log(s, ch, "정정", now, by_user=by_user, detail=f"부적합번호 연결 {ch.ncr_no}")
    s.flush()
    return ch


# ================================================================ 패널 규약의 본문 (03 5.2절, 04 7.13절)


def _panel_charges(s: Session, wo_seq: int) -> list[HtCharge]:
    return charges_of_wo(wo_seq, session=s)


def _done_state(s: Session, wo_seq: int) -> tuple[bool, str | None, HtCharge | None]:
    """(공정완료를 허락하는가, 막는 문구, 기준 차지). 기준 차지는 이 작업지시가 실린 가장 최근 차지(취소 제외)."""
    ch = latest_charge_of_wo(wo_seq, session=s)
    if ch is None:
        return False, "PWHT 차지가 없습니다 — 용접관리에 차지 계획을 요청하세요", None
    st = _status(ch, s)
    rows = list(s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq, HtChargeItem.wo_seq == wo_seq)))
    if st == "합격":
        if all(r.unloaded_at is not None for r in rows):
            return True, None, ch
        return False, f"PWHT 차지 {ch.charge_no} 출로하지 않은 행이 있습니다", ch
    if st == "판정대기":
        return False, f"PWHT 차지 {ch.charge_no} 판정 대기", ch
    if st == "불합격":
        return False, f"PWHT 차지 {ch.charge_no} 불합격 — 새 차지로 다시 열처리하세요", ch
    return False, f"PWHT 차지 {ch.charge_no} 판정 전({st})", ch


def panel_state(ctx: dict, *, session: Session | None = None, charge_seq: int | None = None) -> dict:
    """`HT_PWHT`의 `state(ctx)`(7.13절). 입력 `ctx`는 03 5.2절의 모양(`wo`가 `wo_get` 결과). 출력은 5.2절의 키 + 더한 키:
    `charge`(고른 차지의 전부, `charge_view`) · `charges`(이 작업지시가 실린 차지 요약, 최근 순) · `gauges_ok`."""
    s = _s(session)
    wo = ctx.get("wo") or {}
    wo_seq = wo.get("wo_seq") if isinstance(wo, dict) else None
    if not wo_seq:
        return {"can_save": False, "can_proc_done": False, "block_codes": ["HT_NO_CHARGE"], "messages": ["작업지시를 고르세요."],
                "progress": {"done": 0, "total": 0, "label": "출로"}, "pending_input": False, "selection": None, "charge": None,
                "charges": [], "gauges_ok": None}
    charges = _panel_charges(s, wo_seq)
    chosen = next((c for c in charges if c.charge_seq == (charge_seq or ctx.get("charge_seq"))), None)
    if chosen is None:
        chosen = next((c for c in charges if _status(c, s) in OPEN_STATUS), charges[0] if charges else None)
    codes: list[str] = []
    msgs: list[str] = []
    if chosen is None:
        return {"can_save": False, "can_proc_done": False, "block_codes": ["HT_NO_CHARGE"],
                "messages": ["이 작업지시가 실린 차지가 없습니다 — 용접관리에 차지 계획을 요청하세요"],
                "progress": {"done": 0, "total": 0, "label": "출로"}, "pending_input": False, "selection": None, "charge": None,
                "charges": [], "gauges_ok": None}
    view = charge_view(chosen, session=s, on=(ctx.get("now") or clock.now()).date() if isinstance(ctx.get("now"), datetime) else None)
    st = view["status_name"]
    can_save = st in ("계획", "장입", "가열", "출로")
    if not can_save:
        codes.append("HT_JUDGE_PENDING")
        msgs.append(f"PWHT 차지 {chosen.charge_no}은(는) {st} 상태입니다.")
    gauges_ok = None
    if st in ("계획", "장입") and _sy.env_bool("ht.gauge_check", True, session=s):
        bad = [g for g in (view["furnace"], view["recorder"]) if gauge_blocks(g)]
        gauges_ok = not bad
        if bad:
            codes.append("HT_GAUGE_INVALID")
            msgs.append("; ".join(f"{g['gauge_no']} {g['message']}" for g in bad) + " — 장입할 수 없습니다.")
    done_ok, done_msg, _base = _done_state(s, wo_seq)
    if not done_ok and done_msg and st in ("판정대기",) and "HT_JUDGE_PENDING" not in codes:
        codes.append("HT_JUDGE_PENDING")
    mine = [i for i in view["items"] if i["wo_seq"] == wo_seq]
    return {"can_save": can_save, "can_proc_done": done_ok, "block_codes": codes, "messages": msgs,
            "proc_done_message": done_msg, "progress": {"done": sum(1 for i in mine if i["unloaded_at"]), "total": len(mine), "label": "출로"},
            "pending_input": False,
            "selection": {"targets": [{"target_kind": "차지", "target_no": chosen.charge_no, "charge_seq": chosen.charge_seq,
                                       "charge_no": chosen.charge_no, "wo_seq": wo_seq, "erp_wo_no": wo.get("erp_wo_no")}], "insp_seq": None},
            "charge": view, "gauges_ok": gauges_ok,
            "charges": [{"charge_seq": c.charge_seq, "charge_no": c.charge_no, "status_name": _status(c, s), "ht_kind_name": _n(c.ht_kind, s)}
                        for c in charges]}


def panel_on_close(ctx: dict, *, session: Session | None = None) -> dict | None:
    """`HT_PWHT`의 `on_close(ctx)`(7.13절): 장입만 하고 가열 시작이 없는 차지가 있으면 경고 "가열 시작 미기록". 공정완료를 켜고 종료하는 실적이면
    (`ctx["proc_done"]` 또는 `ctx["result"]["is_proc_done"]`) 차지가 `합격`이고 이 작업지시의 행이 모두 출로됐을 때만 지나간다 — 아니면 `{"block": True, "messages": […]}`.
    자동·강제 종료는 틀이 막지 않는다(경고만)."""
    s = _s(session)
    wo = ctx.get("wo") or {}
    wo_seq = wo.get("wo_seq") if isinstance(wo, dict) else None
    if not wo_seq:
        return None
    result = ctx.get("result") or {}
    wants_done = bool(ctx.get("proc_done") or (isinstance(result, dict) and result.get("is_proc_done")))
    if wants_done:
        ok, msg, _ch = _done_state(s, wo_seq)
        if not ok:
            return {"block": True, "messages": [msg or "PWHT 차지의 판정이 합격이 아닙니다."]}
    warnings = []
    for c in charges_of_wo(wo_seq, session=s):
        if _status(c, s) == "장입" and c.heat_start_at is None:
            warnings.append("가열 시작 미기록")
            break
    return {"block": False, "messages": [], "warnings": warnings} if warnings else None


def panel_linked_count(result_seq: int, *, session: Session | None = None) -> int:
    """`linked_count(result_seq)`: 그 실적의 장입·출로 행 수 + 그 실적의 차지 기록 수."""
    s = _s(session)
    rows = s.scalar(select(func.count()).select_from(HtChargeItem).where(
        (HtChargeItem.load_result_seq == result_seq) | (HtChargeItem.unload_result_seq == result_seq))) or 0
    logs = s.scalar(select(func.count()).select_from(HtChargeLog).where(HtChargeLog.result_seq == result_seq)) or 0
    return int(rows + logs)

