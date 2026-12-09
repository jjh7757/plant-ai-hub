"""이음 일람표(weld map) 등록·확정·이음번호, 이음 현황 집계 — MES 04 7.8절, 5.18·5.19·5.26절.

화면 04-10·04-11·04-18과 시험·시연 seed가 쓴다. `mes.core`를 import하지 않는다(순환을 막는다). 세션 규약은 `mes/core.py` 머리말과 같다
(키워드 `session=`, 커밋하지 않는다). 작업자 인자 `who`에는 로그인한 사람(`Principal`)이나 작업자 키(int), 시드·시험은 None도 된다.

## 다른 에이전트가 쓰는 처리

| 처리 | 설명 |
|---|---|
| `weldmap_create(wo, who, *, drawing_no=None, dwg_rev_no=None, remark=None)` | 작업지시(키·번호·행)의 일람표 머리를 만든다(상태 `작성`). 이미 있으면 409 |
| `joints_save(map_seq, rows, who, *, block="joints")` | 이음 행 저장(`_state` A·U·D). 이음번호 채번, 기본 검사 요구 복사, P번호·조합·PWHT 요구 채움. `{added, updated, deleted, warnings}` |
| `joint_add(map_seq, data, who)` | 이음 하나 추가(= `joints_save`의 A 한 줄). `WdJoint` |
| `joints_add_range(map_seq, jt_seq, count, template, who, *, start_loc=None)` | 같은 값의 이음을 `count`개 만든다([범위 추가]) |
| `nde_save(map_seq, rows, who)` | 이음의 검사 요구(차수 0) 저장 |
| `weldmap_confirm(map_seq, who)` / `weldmap_confirm_cancel(map_seq, who, reason=None)` | 확정 / 확정 취소(7.8절) |
| `joint_void(joint_seq, reason, who)` | 무효 표시 |
| `weldmap_issues(map_seq)` | 확정을 막는 것의 목록(`head`·`joints` 각각) — 읽기만 |
| `joint_wps_cond(j, check_effective=…)` | 이음 → `wps_match`의 `cond`(이음 조건 + 환경설정 `wd.wps_rev_block`) |
| `weld_wo_of(wo)` | 일람표를 가질 수 있는 작업지시인가(용접 공정, 재작업 아님, 접수 이후) |
| `status_wo_rows(...)`·`status_joint_rows(...)`·`joint_display_rows(...)` | 04-11 집계·이음 행 보기, 04-18 본문 |

시험 seed 쓰는 법: `m = weldmap_create(wo_seq, None); weldmap … joint_add(m.map_seq, {"jt_seq":…, "location":"A-01", "weld_position":"5G",
"thk_mm":"4.0", "wps_seq":…}, None); weldmap_confirm(m.map_seq, who)`. `who`가 None이면 기능 권한 검사를 건너뛴다(시스템 처리).

## 정한 것(설계서가 비워 둔 세부, 04 12절 표에도 있다)

- 행 번호(422의 `row`)는 호출한 `rows` 목록의 순서다. 확정·확정 취소 처리의 오류 행은 화면 시트의 조회 순서(이음 키 순, 무효 포함)다.
- 확정한 사람(`confirmed_by`)은 사용자 키(`user_seq`)다(WPS와 같다).
- 이음 행삭제는 `작성` 일람표의 `미착수`·기록 없는 이음만이다. 확정된 일람표의 이음은 지우지 않고 무효로 한다(6.0절: 이음 행은 지우지 않는다).
  `작성` 일람표에서 지운 이음의 번호는 다시 쓰지 않으며 이력(`무효`)에 번호가 남는다.
- 이음유형은 이음번호에 쓰였으므로 저장한 뒤에는 바꾸지 못한다(바꾸려면 무효로 하고 새로 등록).
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, Errors, FieldError, Forbidden, Invalid, NotFound
from plant_common.web import Principal

from ..md.models import MdDrawing, MdDrawingRev, MdInspItem, MdItem
from ..mt.models import MtIdtag, MtProdLot
from ..mt.services import mt_piece_get, mt_tag_get
from ..sy import attach_services as att
from ..sy.services import Who, _s, code, code_name, env_bool, has_func, next_no
from ..wo.models import WoPlan, WoWorkorder
from ..wo.services import is_weld_wo
from .models import (
    WdConsIssue, WdConsumable, WdFitup, WdJoint, WdJointHist, WdJointNde, WdJointType, WdJointTypeNde, WdRepair, WdWeld, WdWeldPass,
    WdWeldmap, WdWps, WdWpsCombo, WdWpsRev,
)
from .wps_services import _actor_user, _dec, _norm_code, pno_of, wps_combo_candidates, wps_combo_match, wps_match

FN_EDIT, FN_CONFIRM = "WD.JOINT.EDIT", "WD.WELDMAP.CONFIRM"
OWNER_DOC = "04"
SRC = "관리화면"
MAX_RANGE = 500

# `wps_match`가 돌려주는 어긋난 항목 이름 → 화면 시트(04-10)의 칸 이름
FIELD_MAP = {"wps_rev_seq": "rev_no", "combo_seq": "combo_no", "base_a_p_no": "base_a_no", "base_b_p_no": "base_b_no"}


# ================================================================ 도우미


def _c(major: str, name: str, s: Session) -> str:
    return code(major, name, session=s)


def _nm(c: Any, s: Session) -> str | None:
    return code_name(c, session=s) if c else None


def _need_func(who: Who, func_cd: str, what: str, s: Session) -> None:
    """`who`가 None(시스템 처리·시험 seed)이면 건너뛴다. 사람이면 기능 권한이 있어야 한다."""
    if who is not None and not has_func(who, func_cd, session=s):
        raise Forbidden(f"{what} 권한({func_cd})이 없습니다.")


def _worker_of(who: Who) -> int | None:
    if isinstance(who, Principal):
        return who.emp_seq
    return who if isinstance(who, int) else None


def _hist(s: Session, j: WdJoint, event: str, frm: str | None, to: str | None, who: Who, *, detail: str = "", ref_text: str = "") -> None:
    s.add(WdJointHist(joint_seq=j.joint_seq, event=_c("4521", event, s), from_status=frm, to_status=to, repair_rev=j.repair_rev or 0,
                      ref_text=ref_text[:100], by_user=_actor_user(who, s) if who is not None else None, by_worker=_worker_of(who),
                      src=SRC, detail=detail[:500], at=clock.now()))


def _text(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _truth(v: Any) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "y", "yes")


def _truth_or_none(v: Any) -> bool | None:
    return None if v is None or (isinstance(v, str) and not v.strip()) else _truth(v)


def _recount(s: Session, mp: WdWeldmap) -> None:
    mp.joint_cnt = int(s.scalar(select(func.count()).select_from(WdJoint).where(WdJoint.map_seq == mp.map_seq, WdJoint.is_void == False)) or 0)  # noqa: E712


def weld_wo_of(wo: int | str | WoWorkorder, *, session: Session | None = None) -> WoWorkorder:
    """일람표를 가질 수 있는 작업지시(5.18절 규칙 ①, 7.8절): 공정이 `wo.weld_proc_cds`, 재작업지시가 아님, 접수 이후이고 취소·완료가 아님.
    아니면 422(필드 `erp_wo_no`)·없으면 404."""
    s = _s(session)
    w = wo if isinstance(wo, WoWorkorder) else (s.get(WoWorkorder, wo) if isinstance(wo, int)
                                                 else s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == _text(wo))).first())
    if w is None:
        raise NotFound("작업지시가 없습니다.")

    def bad(msg: str) -> Invalid:
        return Invalid(msg, [FieldError("head", None, "erp_wo_no", msg)])

    if not is_weld_wo(w, session=s):
        raise bad("용접 공정(설정 wo.weld_proc_cds)의 작업지시가 아닙니다.")
    if w.orig_wo_seq is not None:
        raise bad("재작업지시는 일람표를 갖지 않습니다. 보수 차수로 이음을 가져옵니다.")
    if w.status in (_c("2501", "취소", s), _c("2501", "완료", s)):
        raise bad(f"{_nm(w.status, s)} 상태의 작업지시에는 일람표를 만들 수 없습니다.")
    return w


def weldmap_get(map_seq: int | None = None, wo_seq: int | None = None, *, session: Session | None = None) -> WdWeldmap | None:
    s = _s(session)
    if map_seq:
        return s.get(WdWeldmap, map_seq)
    if wo_seq:
        return s.scalars(select(WdWeldmap).where(WdWeldmap.wo_seq == wo_seq)).first()
    return None


def _map(s: Session, map_seq: int) -> WdWeldmap:
    mp = s.get(WdWeldmap, map_seq)
    if mp is None:
        raise NotFound("이음 일람표가 없습니다.")
    return mp


def is_confirmed(mp: WdWeldmap, s: Session) -> bool:
    return mp.status == _c("4520", "확정", s)


def map_joints(s: Session, map_seq: int) -> list[WdJoint]:
    """화면 시트의 조회 순서: 이음 키 순(무효 포함)."""
    return list(s.scalars(select(WdJoint).where(WdJoint.map_seq == map_seq).order_by(WdJoint.joint_seq)))


def _started(s: Session, joint_seqs: list[int]) -> set[int]:
    """기록이 있는 이음(취부·용접 기록·보수 행이 하나라도 있는 것). 취소한 기록도 기록이다."""
    if not joint_seqs:
        return set()
    out: set[int] = set()
    for model in (WdFitup, WdWeld, WdRepair):
        out |= set(s.scalars(select(model.joint_seq).where(model.joint_seq.in_(joint_seqs))))
    return out


def joint_editable(s: Session, j: WdJoint) -> str | None:
    """이음을 바꾸거나 지울 수 있는가(7.8절 "확정 뒤": 기록이 없는 미착수 이음만). 안 되면 이유 글, 되면 None."""
    if j.is_void:
        return "무효인 이음입니다."
    if j.status != _c("4504", "미착수", s):
        return f"{_nm(j.status, s)} 상태의 이음은 바꿀 수 없습니다(미착수만)."
    if j.joint_seq in _started(s, [j.joint_seq]):
        return "기록이 있는 이음은 바꿀 수 없습니다."
    return None


# ================================================================ 일람표 머리


def _drawing(s: Session, drawing_no: Any, rev_no: Any, errs: Errors) -> tuple[str, str] | None:
    """도면번호·Rev(01 `md_drawing`). Rev를 비우면 유효 Rev."""
    no = _text(drawing_no)
    if not no:
        errs.add("head", None, "drawing_no", "도면번호를 넣으십시오.")
        return None
    d = s.scalars(select(MdDrawing).where(MdDrawing.drawing_no == no)).first()
    if d is None:
        errs.add("head", None, "drawing_no", f"도면 {no}이(가) 01 도면 기준에 없습니다.")
        return None
    rev_no = _text(rev_no)
    if rev_no:
        r = s.scalars(select(MdDrawingRev).where(MdDrawingRev.dwg_seq == d.dwg_seq, MdDrawingRev.rev_no == rev_no)).first()
        if r is None:
            errs.add("head", None, "dwg_rev_no", f"도면 {no}에 Rev.{rev_no}가 없습니다.")
            return None
        return d.drawing_no, r.rev_no
    r = s.get(MdDrawingRev, d.current_rev_seq) if d.current_rev_seq else None
    if r is None:
        errs.add("head", None, "dwg_rev_no", f"도면 {no}의 유효 Rev가 없습니다. Rev를 넣으십시오.")
        return None
    return d.drawing_no, r.rev_no


def _item_abbr(s: Session, item_seq: int) -> str:
    it = s.get(MdItem, item_seq)
    abbr = _text(it.item_abbr) if it is not None else ""
    if not abbr:
        raise Invalid("품목 약호가 비어 있습니다. 01-15에서 품목 약호를 넣으세요.", [FieldError("head", None, "item_abbr", "01-15에서 품목 약호를 넣으세요.")])
    return abbr


def default_drawing(s: Session, w: WoWorkorder) -> str | None:
    """작업지시의 기본 도면번호: 생산계획의 도면번호, 없으면 품목의 도면번호."""
    plan = s.get(WoPlan, w.plan_seq)
    it = s.get(MdItem, w.item_seq)
    return _text(plan.drawing_no if plan else None) or _text(it.drawing_no if it else None) or None


def weldmap_create(wo: int | str | WoWorkorder, who: Who = None, *, drawing_no: Any = None, dwg_rev_no: Any = None, remark: Any = None,
                   session: Session | None = None) -> WdWeldmap:
    """일람표 머리를 만든다(상태 `작성`). 기능 `WD.JOINT.EDIT`. 도면번호·Rev는 비우면 작업지시의 도면과 그 유효 Rev(01).
    규칙: 작업지시 하나에 일람표 하나(409), 품목 약호가 비면 422, 용접 작업지시가 아니면 422."""
    s = _s(session)
    _need_func(who, FN_EDIT, "일람표 등록", s)
    w = weld_wo_of(wo, session=s)
    if s.scalars(select(WdWeldmap).where(WdWeldmap.wo_seq == w.wo_seq)).first() is not None:
        raise Conflict("이 작업지시에는 이미 일람표가 있습니다.")
    _item_abbr(s, w.item_seq)
    errs = Errors()
    dwg = _drawing(s, _text(drawing_no) or default_drawing(s, w), dwg_rev_no, errs)
    errs.raise_if_any()
    mp = WdWeldmap(plant_seq=w.plant_seq, wo_seq=w.wo_seq, item_seq=w.item_seq, drawing_no=dwg[0], dwg_rev_no=dwg[1],
                   status=_c("4520", "작성", s), joint_cnt=0, pjt_no=w.pjt_no or "", unit_no=w.unit_no or "", wbs_key=w.wbs_key,
                   sec_grade=w.sec_grade, data_origin=w.data_origin, remark=_text(remark) or None)
    s.add(mp)
    s.flush()
    mp.map_attach_group_seq = att.attach_new_group(OWNER_DOC, "wd_weldmap", mp.map_seq, w.sec_grade, w.data_origin, session=s)
    s.flush()
    return mp


def weldmap_update_head(mp: WdWeldmap | int, who: Who = None, *, drawing_no: Any = None, dwg_rev_no: Any = None, remark: Any = None,
                        session: Session | None = None) -> WdWeldmap:
    """도면번호·Rev·비고를 고친다. 도면은 `작성` 일람표만(확정 뒤 409), 비고는 언제든."""
    s = _s(session)
    _need_func(who, FN_EDIT, "일람표 수정", s)
    mp = _map(s, mp) if isinstance(mp, int) else mp
    if remark is not None:
        mp.remark = _text(remark) or None
    if drawing_no is not None or dwg_rev_no is not None:
        new_no = _text(drawing_no) or mp.drawing_no
        new_rev = _text(dwg_rev_no) if drawing_no is None or _text(drawing_no) == mp.drawing_no else _text(dwg_rev_no)
        if new_rev == "" and new_no == mp.drawing_no:
            new_rev = mp.dwg_rev_no
        if (new_no, new_rev) != (mp.drawing_no, mp.dwg_rev_no):
            if is_confirmed(mp, s):
                raise Conflict("확정된 일람표의 도면은 바꿀 수 없습니다. 확정을 취소한 뒤 고치십시오.")
            errs = Errors()
            dwg = _drawing(s, new_no, new_rev, errs)
            errs.raise_if_any()
            mp.drawing_no, mp.dwg_rev_no = dwg
    s.flush()
    return mp


# ================================================================ 이음 행 검사·저장 (7.8절)


class _Row:
    """한 줄의 입력을 검사한 결과."""

    def __init__(self) -> None:
        self.values: dict = {}
        self.warnings: list[str] = []


def _resolve_wps(s: Session, row: dict, cur: dict, i: int, errs: Errors, block: str) -> WdWpsRev | None:
    """WPS·Rev 정하기. `wps_seq`·`wps_no`(+`rev_no`)가 있으면 그 WPS의 그 Rev(없으면 유효 개정, 같은 WPS를 그대로 두면 지금 개정), 없으면 `wps_rev_seq`."""
    old = s.get(WdWpsRev, cur["wps_rev_seq"]) if cur.get("wps_rev_seq") else None
    wps: WdWps | None = None
    if row.get("wps_seq") not in (None, ""):
        wps = s.get(WdWps, int(row["wps_seq"]))
    elif _text(row.get("wps_no")):
        wps = s.scalars(select(WdWps).where(WdWps.wps_no == _text(row["wps_no"]))).first()
    if wps is None and (row.get("wps_seq") not in (None, "") or _text(row.get("wps_no"))):
        errs.add(block, i, "wps_seq", "없는 WPS입니다.")
        return None
    if wps is None and row.get("wps_rev_seq") not in (None, ""):
        rev = s.get(WdWpsRev, int(row["wps_rev_seq"]))
        if rev is None:
            errs.add(block, i, "wps_seq", "없는 WPS 개정입니다.")
        return rev
    if wps is None:
        if old is not None:
            return old
        errs.add(block, i, "wps_seq", "WPS를 고르십시오.")
        return None
    rev_no = _text(row.get("rev_no"))
    if rev_no:
        rev = s.scalars(select(WdWpsRev).where(WdWpsRev.wps_seq == wps.wps_seq, WdWpsRev.rev_no == rev_no)).first()
        if rev is None:
            errs.add(block, i, "rev_no", f"{wps.wps_no}에 Rev.{rev_no}가 없습니다.")
        return rev
    if old is not None and old.wps_seq == wps.wps_seq:
        return old
    rev = s.get(WdWpsRev, wps.current_rev_seq) if wps.current_rev_seq else None
    if rev is None:
        errs.add(block, i, "wps_seq", f"{wps.wps_no}의 유효 개정이 없습니다.")
    return rev


def _resolve_base(s: Session, side: str, kind: Any, no: Any, seq: Any, plant_seq: int, i: int, errs: Errors, block: str) -> dict:
    """모재 A·B(5.18·7.8절): 구분(`3515`)과 번호(피스 번호·식별표 번호·생산 LotNo) 또는 키. 03 `mt_piece_get`·`mt_tag_get`으로 품목·용해번호를 가져오고
    품목 재질의 P번호를 04-17에서 찾는다. 비워 둘 수 있다."""
    empty = {"kind": None, "seq": None, "no": None, "heat": None, "p_no": None, "material": None}
    no, has_seq = _text(no), seq not in (None, "")
    if not _text(kind) and not no and not has_seq:
        return empty
    label = side.upper()
    kf = f"base_{side}_kind"
    if not _text(kind):
        errs.add(block, i, kf, f"모재 {label}의 구분(피스·식별표·생산Lot)을 고르십시오.")
        return empty
    try:
        kcd = _norm_code("3515", kind, s, f"모재 {label} 구분")
    except Invalid as e:
        errs.add(block, i, kf, e.message)
        return empty
    kname = _nm(kcd, s)
    key: int | str | None = int(seq) if has_seq else (no or None)
    if key is None:
        errs.add(block, i, f"base_{side}_no", f"모재 {label}의 번호를 넣으십시오.")
        return empty
    nf = f"base_{side}_no"
    item_seq = heat = plant = None
    rseq = rno = None
    if kname == "피스":
        p = mt_piece_get(key, session=s)
        if p is not None:
            rseq, rno, heat, item_seq, plant = p["piece_seq"], p["piece_no"], p["heat_no"], p["item_seq"], p["plant_seq"]
    elif kname == "식별표":
        t = mt_tag_get(key, session=s)
        if t is not None:
            rseq, rno, heat, item_seq, plant = t["tag_seq"], t["tag_no"], t["heat_no"], t["item_seq"], t["plant_seq"]
    else:
        lot = s.get(MtProdLot, key) if isinstance(key, int) else s.scalars(select(MtProdLot).where(MtProdLot.lot_no == key)).first()
        if lot is not None:
            rseq, rno, item_seq, plant = lot.prod_lot_seq, lot.lot_no, lot.item_seq, lot.plant_seq
    if rseq is None:
        errs.add(block, i, nf, f"{kname} {key}이(가) 없습니다.")
        return empty
    if plant != plant_seq:
        errs.add(block, i, nf, f"{kname} {rno}은(는) 다른 공장의 것입니다.")
        return empty
    item = s.get(MdItem, item_seq)
    material = _text(item.material) if item else ""
    pn = pno_of(material, session=s)
    return {"kind": kcd, "seq": rseq, "no": rno, "heat": heat, "p_no": pn["p_no"] if pn else None, "material": material}


_SAVE_FIELDS = ("sheet_no", "location", "weld_position", "od_mm", "thk_mm", "remark")


def _cur_of(j: WdJoint | None) -> dict:
    if j is None:
        return {}
    return {"jt_seq": j.jt_seq, "sheet_no": j.sheet_no, "location": j.location, "weld_position": j.weld_position, "od_mm": j.od_mm,
            "thk_mm": j.thk_mm, "base_a_kind": j.base_a_kind, "base_a_seq": j.base_a_seq, "base_a_no": j.base_a_no,
            "base_b_kind": j.base_b_kind, "base_b_seq": j.base_b_seq, "base_b_no": j.base_b_no, "wps_rev_seq": j.wps_rev_seq,
            "combo_seq": j.combo_seq, "pwht_req": j.pwht_req, "remark": j.remark}


def _prepare(s: Session, mp: WdWeldmap, row: dict, existing: WdJoint | None, i: int, errs: Errors, block: str) -> _Row | None:
    """한 줄을 검사해 저장할 값을 만든다. 오류는 `errs`에 쌓고 None. 7.8절·7.2절(저장 때의 대조: 자세·두께·외경)."""
    out = _Row()
    n0 = len(errs.items)
    cur = _cur_of(existing)
    g = lambda k: row[k] if k in row else cur.get(k)  # noqa: E731

    # 이음유형
    jt = s.get(WdJointType, int(g("jt_seq"))) if g("jt_seq") not in (None, "") else None
    if jt is None:
        errs.add(block, i, "jt_seq", "이음유형을 고르십시오.")
    elif existing is None and not jt.use_yn:
        errs.add(block, i, "jt_seq", f"이음유형 {jt.jt_abbr}은(는) 사용하지 않습니다.")
    elif existing is not None and jt.jt_seq != existing.jt_seq:
        errs.add(block, i, "jt_seq", "이음유형은 바꿀 수 없습니다(이음번호에 쓰였습니다). 무효로 하고 새로 등록하십시오.")

    sheet_no, location = _text(g("sheet_no")), _text(g("location"))
    weld_position = _text(g("weld_position")).upper()
    if not location:
        errs.add(block, i, "location", "위치를 넣으십시오.")
    elif len(location) > 50:
        errs.add(block, i, "location", "위치는 50자까지입니다.")
    if len(sheet_no) > 10:
        errs.add(block, i, "sheet_no", "도면 시트는 10자까지입니다.")
    if not weld_position:
        errs.add(block, i, "weld_position", "자세를 넣으십시오.")
    elif len(weld_position) > 5:
        errs.add(block, i, "weld_position", "자세는 5자까지입니다(예 5G).")
    thk = od = None
    try:
        thk = _dec(g("thk_mm"))
        od = _dec(g("od_mm"))
    except Invalid as e:
        errs.add(block, i, "thk_mm", e.message)
    if thk is None or thk <= 0:
        errs.add(block, i, "thk_mm", "두께(mm)를 0보다 크게 넣으십시오.")
    if od is not None and od <= 0:
        errs.add(block, i, "od_mm", "외경(mm)은 0보다 커야 합니다(없으면 비우십시오).")

    # 모재 A·B
    bases = {}
    for side in ("a", "b"):
        cur_kind, cur_no, cur_seq = g(f"base_{side}_kind"), g(f"base_{side}_no"), g(f"base_{side}_seq")
        # 번호 글을 바꾸지 않았는데 키만 남아 있으면 키로 찾는다. 번호를 바꿨으면 번호로
        if f"base_{side}_no" in row and existing is not None and _text(row[f"base_{side}_no"]) != _text(getattr(existing, f"base_{side}_no")):
            cur_seq = None
        bases[side] = _resolve_base(s, side, cur_kind, cur_no, cur_seq, mp.plant_seq, i, errs, block)
        label = side.upper()
        if bases[side]["kind"] and not bases[side]["p_no"]:
            out.warnings.append(f"모재 {label} 재질 '{bases[side]['material'] or '(재질 없음)'}'의 P번호 대응이 없습니다(04-17). 확정할 수 없습니다.")

    # WPS·조합
    rev = _resolve_wps(s, row, cur, i, errs, block)
    chosen: WdWpsCombo | None = None
    if rev is not None:
        if (existing is None or rev.wps_rev_seq != existing.wps_rev_seq) and code_name(rev.status, session=s) != "유효":
            errs.add(block, i, "rev_no", f"WPS 개정이 유효하지 않습니다(지금 {_nm(rev.status, s)}). 유효 개정을 고르십시오.")
            rev = None
    if rev is not None and thk is not None and thk > 0 and len(errs.items) == n0:
        pa, pb = bases["a"]["p_no"], bases["b"]["p_no"]
        cond = {"weld_position": weld_position, "thk_mm": thk, "od_mm": od}
        m = wps_match(rev.wps_rev_seq, cond, session=s)
        for f in m["fails"]:
            errs.add(block, i, FIELD_MAP.get(f["field"], f["field"]), f["message"])
        if m["ok"]:
            cands = wps_combo_candidates(rev.wps_rev_seq, pa, pb, thk, od, session=s)
            ask_no, ask_seq = row.get("combo_no"), row.get("combo_seq")
            unchanged = existing is not None and rev.wps_rev_seq == existing.wps_rev_seq
            explicit = None
            if ask_no not in (None, ""):
                explicit = next((c for c in wps_combos_of(s, rev.wps_rev_seq) if c.combo_no == int(ask_no)), None)
                if explicit is None:
                    errs.add(block, i, "combo_no", f"이 WPS 개정에 조합 {ask_no}이(가) 없습니다.")
            elif ask_seq not in (None, ""):
                explicit = next((c for c in wps_combos_of(s, rev.wps_rev_seq) if c.combo_seq == int(ask_seq)), None)
                if explicit is None:
                    errs.add(block, i, "combo_no", "이 WPS 개정의 조합이 아닙니다.")
            keep = (existing.combo_seq if unchanged and existing is not None else None)
            if explicit is not None:
                # 사람이 고른 조합은 두께·외경 범위(와 모재가 있으면 P번호 짝)에 맞아야 한다
                if explicit.combo_seq not in {c.combo_seq for c in cands} and not (existing and explicit.combo_seq == existing.combo_seq and unchanged):
                    errs.add(block, i, "combo_no", f"조합 {explicit.combo_no}이(가) 두께·외경·모재 P번호에 맞지 않습니다.")
                else:
                    chosen = explicit
            elif keep is not None and keep in {c.combo_seq for c in cands}:
                chosen = next(c for c in cands if c.combo_seq == keep)
            else:
                chosen = wps_combo_match(rev.wps_rev_seq, pa, pb, thk, od, session=s)
            if chosen is None and len(errs.items) == n0:
                out.warnings.append("WPS 조합을 정하지 못했습니다(후보 " + (f"{len(cands)}개 — 조합 번호를 고르십시오" if cands else "없음") + "). 확정할 수 없습니다.")
    if len(errs.items) > n0:
        return None
    combo_changed = existing is not None and (chosen.combo_seq if chosen else None) != existing.combo_seq
    pw = _truth_or_none(row.get("pwht_req")) if "pwht_req" in row else (existing.pwht_req if existing is not None and not combo_changed else None)
    if pw is None:
        pw = bool(chosen.pwht_req) if chosen is not None else False
    out.values = {"jt_seq": jt.jt_seq, "sheet_no": sheet_no or None, "location": location, "weld_position": weld_position, "od_mm": od,
                  "thk_mm": thk, "wps_rev_seq": rev.wps_rev_seq, "combo_seq": chosen.combo_seq if chosen else None, "pwht_req": pw,
                  "remark": _text(g("remark")) or None}
    for side in ("a", "b"):
        b = bases[side]
        out.values.update({f"base_{side}_kind": b["kind"], f"base_{side}_seq": b["seq"], f"base_{side}_no": b["no"],
                           f"base_{side}_heat": b["heat"], f"base_{side}_p_no": b["p_no"]})
    return out


def wps_combos_of(s: Session, wps_rev_seq: int) -> list[WdWpsCombo]:
    return list(s.scalars(select(WdWpsCombo).where(WdWpsCombo.wps_rev_seq == wps_rev_seq).order_by(WdWpsCombo.combo_no)))


def _copy_default_nde(s: Session, j: WdJoint, jt: WdJointType) -> None:
    """이음유형의 기본 검사 요구를 차수 0의 `대기` 요구로 복사한다(7.8절 기본값)."""
    for d in s.scalars(select(WdJointTypeNde).where(WdJointTypeNde.jt_seq == jt.jt_seq).order_by(WdJointTypeNde.sort_no)):
        s.add(WdJointNde(joint_seq=j.joint_seq, repair_rev=0, insp_item_seq=d.insp_item_seq, extent_pct=d.extent_pct, stage=d.stage,
                         req_status=_c("4509", "대기", s), is_extra=False, src_note="일람표"))


def _diff_text(old: dict, new: dict) -> str:
    return ", ".join(f"{k} {old.get(k)}→{new.get(k)}" for k in new if str(old.get(k) or "") != str(new.get(k) or ""))


def joints_save(map_seq: int, rows: list[dict], who: Who = None, *, block: str = "joints", session: Session | None = None) -> dict:
    """이음 행 저장(7.8절). `rows`의 `_state`는 `A`(추가)·`U`(수정)·`D`(삭제), 없으면 건너뛴다.

    - 이음번호는 `A` 행을 목록 순서대로 `next_no('WD_JOINT', 오늘, parent=품목 약호-이음유형 약호)`로 채번한다. 품목 약호가 비면 422.
    - 필수: 이음유형·위치·자세·두께·WPS. 이음유형의 기본 검사 요구가 차수 0으로 복사된다. 모재 A·B는 비워 둘 수 있다.
    - 확정 전에는 미착수·기록 없는 이음만 바꾸고 지운다(아니면 409). 확정된 일람표는 추가는 되고(바로 확정 상태 = 확정 검사를 통과해야 함),
      바꾸기는 미착수·기록 없는 이음만, 삭제는 없다(무효로 한다).
    - 반환: `{"added": [{joint_seq, joint_no}], "updated": [...], "deleted": [...], "warnings": [글]}`. `warnings`는 저장은 됐지만 확정을 막을 것.
    """
    s = _s(session)
    _need_func(who, FN_EDIT, "일람표 이음 저장", s)
    mp = _map(s, map_seq)
    confirmed = is_confirmed(mp, s)
    errs = Errors()
    plan: list[tuple[str, int, dict | None, WdJoint | None, _Row | None]] = []
    abbr: str | None = None
    for i, row in enumerate(rows or []):
        st = (row.get("_state") or "").upper()
        if st not in ("A", "U", "D"):
            continue
        j: WdJoint | None = None
        if st in ("U", "D"):
            j = s.get(WdJoint, int(row["joint_seq"])) if row.get("joint_seq") not in (None, "") else None
            if j is None or j.map_seq != mp.map_seq:
                errs.add(block, i, "joint_no", "이 일람표의 이음이 아닙니다. 다시 조회하십시오.")
                continue
            why = joint_editable(s, j)
            if why:
                raise Conflict(f"{j.joint_no}: {why}")
            if st == "D" and confirmed:
                raise Conflict(f"{j.joint_no}: 확정된 일람표의 이음은 지우지 않고 무효로 합니다.")
        if st == "D":
            plan.append((st, i, row, j, None))
            continue
        if st == "A" and abbr is None:
            abbr = _item_abbr(s, mp.item_seq)
        pr = _prepare(s, mp, row, j, i, errs, block)
        plan.append((st, i, row, j, pr))
    errs.raise_if_any("입력값을 확인하십시오.")

    out: dict = {"added": [], "updated": [], "deleted": [], "warnings": []}
    touched: dict[int, int] = {}
    now_status = _c("4504", "미착수", s)
    for st, i, row, j, pr in plan:
        if st == "D":
            assert j is not None
            _hist(s, j, "무효", j.status, j.status, who, detail="일람표 작성 중 삭제", ref_text=j.joint_no)
            for n in s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq)):
                s.delete(n)
            s.delete(j)
            s.flush()
            out["deleted"].append({"joint_seq": j.joint_seq, "joint_no": j.joint_no})
            continue
        assert pr is not None
        v = pr.values
        out["warnings"] += [f"{(j.joint_no if j else f'행 {i + 1}')}: {w}" for w in pr.warnings]
        if st == "A":
            jt = s.get(WdJointType, v["jt_seq"])
            no = next_no("WD_JOINT", clock.today(), parent=f"{abbr}-{jt.jt_abbr}", session=s)
            if no is None:
                raise Invalid("이음번호 자동 채번이 꺼져 있습니다(01 채번 규칙 WD_JOINT).")
            j = WdJoint(joint_no=no, plant_seq=mp.plant_seq, map_seq=mp.map_seq, item_seq=mp.item_seq, wo_seq=mp.wo_seq,
                        drawing_no=mp.drawing_no, status=now_status, repair_rev=0, is_void=False, pjt_no=mp.pjt_no or None,
                        unit_no=mp.unit_no or None, wbs_key=mp.wbs_key, sec_grade=mp.sec_grade, data_origin=mp.data_origin, **v)
            s.add(j)
            s.flush()
            _copy_default_nde(s, j, jt)
            _hist(s, j, "등록", None, now_status, who, detail=f"{jt.jt_abbr} {v['location']} {v['weld_position']}", ref_text=no)
            out["added"].append({"joint_seq": j.joint_seq, "joint_no": no})
        else:
            assert j is not None
            before = _cur_of(j)
            for k, val in v.items():
                setattr(j, k, val)
            after = _cur_of(j)
            diff = _diff_text(before, {k: after[k] for k in after if k in before})
            if diff:
                _hist(s, j, "변경", j.status, j.status, who, detail=diff)
            out["updated"].append({"joint_seq": j.joint_seq, "joint_no": j.joint_no})
        touched[j.joint_seq] = i
        s.flush()
    _recount(s, mp)
    if confirmed and touched:
        # 확정된 일람표의 추가·수정 이음은 바로 확정 상태이므로 확정 검사를 통과해야 한다(롤백은 호출한 쪽 트랜잭션이 한다)
        errs = Errors()
        for jseq, i in touched.items():
            for it in _joint_issues(s, mp, s.get(WdJoint, jseq), env_bool("wd.wps_rev_block", True, session=s)):
                errs.add(block, i, it["field"], it["message"])
        errs.raise_if_any("확정된 일람표에 넣을 수 없는 이음이 있습니다.")
        for a in out["added"]:
            _hist(s, s.get(WdJoint, a["joint_seq"]), "확정", now_status, now_status, who, detail="확정된 일람표에 추가")
    s.flush()
    return out


def joint_add(map_seq: int, data: dict, who: Who = None, *, session: Session | None = None) -> WdJoint:
    """이음 하나를 더한다(`joints_save`의 A 한 줄). 오류는 422."""
    s = _s(session)
    r = joints_save(map_seq, [{**data, "_state": "A"}], who, session=s)
    return s.get(WdJoint, r["added"][0]["joint_seq"])


def _next_location(start: str, n: int) -> str:
    """시작 위치에서 n번째(0부터) 위치. 끝의 숫자를 같은 자릿수로 늘린다(`A-01` → `A-02`). 숫자가 없으면 `-n+1`을 붙인다. 비면 `n+1`."""
    start = (start or "").strip()
    if not start:
        return str(n + 1)
    m = re.match(r"^(.*?)(\d+)$", start)
    if m:
        return f"{m.group(1)}{int(m.group(2)) + n:0{len(m.group(2))}d}"
    return start if n == 0 else f"{start}-{n + 1}"


def joints_add_range(map_seq: int, jt_seq: int, count: int, template: dict | None = None, who: Who = None, *,
                     start_loc: str | None = None, session: Session | None = None) -> dict:
    """[범위 추가](5.18절): 같은 값(`template`: 도면 시트·자세·외경·두께·WPS·Rev·모재 …)의 이음을 `count`개 만든다. 위치는 시작 위치에서 하나씩 늘린다.
    `joints_save`의 결과를 그대로 돌려준다. 개수는 1~500."""
    s = _s(session)
    if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= MAX_RANGE:
        raise Invalid(f"개수는 1~{MAX_RANGE}개입니다.", [FieldError("params", None, "count", f"개수는 1~{MAX_RANGE}개입니다.")])
    t = {k: v for k, v in (template or {}).items() if not k.startswith("_") and k not in ("joint_seq", "location", "jt_seq")}
    rows = [{**t, "_state": "A", "jt_seq": jt_seq, "location": _next_location(start_loc or "", n)} for n in range(count)]
    return joints_save(map_seq, rows, who, block="params", session=s)


def nde_save(map_seq: int, rows: list[dict], who: Who = None, *, block: str = "nde", session: Session | None = None) -> dict:
    """이음의 검사 요구(차수 0) 저장(5.18절 탭 [검사 요구]). 행: `_state`(A·U·D), `nde_seq`, `joint_seq`(A), `insp_item_seq`★, `extent_pct`★, `stage`★.
    기록이 없는 미착수 이음만(409). 같은 (방법, 시점)은 한 줄. 확정된 일람표는 요구가 하나 이상 남아야 한다."""
    s = _s(session)
    _need_func(who, FN_EDIT, "검사 요구 저장", s)
    mp = _map(s, map_seq)
    errs = Errors()
    joints: dict[int, WdJoint] = {}
    touched: set[int] = set()
    plan = []
    for i, row in enumerate(rows or []):
        st = (row.get("_state") or "").upper()
        if st not in ("A", "U", "D"):
            continue
        n = s.get(WdJointNde, int(row["nde_seq"])) if st in ("U", "D") and row.get("nde_seq") not in (None, "") else None
        jseq = n.joint_seq if n is not None else (int(row["joint_seq"]) if row.get("joint_seq") not in (None, "") else None)
        if (st in ("U", "D") and n is None) or jseq is None:
            errs.add(block, i, "insp_item_seq", "검사 요구의 이음을 알 수 없습니다. 다시 조회하십시오.")
            continue
        j = joints.get(jseq) or s.get(WdJoint, jseq)
        if j is None or j.map_seq != mp.map_seq:
            errs.add(block, i, "insp_item_seq", "이 일람표의 이음이 아닙니다.")
            continue
        joints[jseq] = j
        why = joint_editable(s, j)
        if why:
            raise Conflict(f"{j.joint_no}: {why}")
        if n is not None and (n.repair_rev != 0 or n.req_status != _c("4509", "대기", s)):
            raise Conflict(f"{j.joint_no}: 차수 0의 대기 중인 요구만 바꿀 수 있습니다.")
        if st != "D":
            item = s.get(MdInspItem, int(row["insp_item_seq"])) if row.get("insp_item_seq") not in (None, "") else None
            if item is None:
                errs.add(block, i, "insp_item_seq", "검사 방법을 고르십시오.")
            try:
                pct = _dec(row.get("extent_pct"))
            except Invalid as e:
                pct, _ = None, errs.add(block, i, "extent_pct", e.message)
            if pct is None or not 0 < pct <= 100:
                errs.add(block, i, "extent_pct", "범위(%)는 0 초과 100 이하입니다.")
            try:
                stage = _norm_code("4508", row.get("stage"), s, "시점")
            except Invalid as e:
                stage = None
                errs.add(block, i, "stage", e.message)
            if item is not None and pct is not None and stage is not None:
                plan.append((st, i, n, j, {"insp_item_seq": item.insp_item_seq, "extent_pct": pct, "stage": stage}))
        else:
            plan.append((st, i, n, j, None))
    errs.raise_if_any("입력값을 확인하십시오.")
    # 쓰기 전에 결과를 미리 맞춰 본다: 같은 (방법, 시점) 중복, 확정된 일람표의 빈 요구
    final: dict[int, dict] = {}
    for jseq in {p[3].joint_seq for p in plan}:
        final[jseq] = {r.nde_seq: (r.insp_item_seq, r.stage) for r in s.scalars(
            select(WdJointNde).where(WdJointNde.joint_seq == jseq, WdJointNde.repair_rev == 0))}
    added_keys: dict[int, list] = {jseq: [] for jseq in final}
    for st, i, n, j, v in plan:
        if st == "D":
            final[j.joint_seq].pop(n.nde_seq, None)
        elif st == "U":
            final[j.joint_seq][n.nde_seq] = (v["insp_item_seq"], v["stage"])
        else:
            added_keys[j.joint_seq].append((v["insp_item_seq"], v["stage"]))
    for jseq, cur in final.items():
        keys = list(cur.values()) + added_keys[jseq]
        no = joints[jseq].joint_no
        if len(keys) != len(set(keys)):
            raise Invalid(f"{no}: 같은 방법·시점의 검사 요구가 둘 있습니다.")
        if not keys and is_confirmed(mp, s):
            raise Invalid(f"{no}: 확정된 일람표의 이음에는 검사 요구가 하나 이상 있어야 합니다.")
    out = {"added": 0, "updated": 0, "deleted": 0}
    for st, i, n, j, v in plan:
        touched.add(j.joint_seq)
        if st == "D":
            s.delete(n)
            out["deleted"] += 1
        elif st == "A":
            s.add(WdJointNde(joint_seq=j.joint_seq, repair_rev=0, req_status=_c("4509", "대기", s), is_extra=False, src_note="일람표", **v))
            out["added"] += 1
        else:
            for k, val in v.items():
                setattr(n, k, val)
            out["updated"] += 1
        s.flush()
    for jseq in touched:
        _hist(s, joints[jseq], "변경", joints[jseq].status, joints[jseq].status, who, detail="검사 요구 변경")
    s.flush()
    return out


# ================================================================ 확정 검사 (7.8절)


def joint_wps_cond(j: WdJoint, *, check_effective: bool = False) -> dict:
    """이음 → `wps_match`의 `cond`(이음 컬럼 이름 그대로). `check_effective`는 설정 `wd.wps_rev_block`."""
    return {"check_effective": check_effective, "base_a_p_no": j.base_a_p_no, "base_b_p_no": j.base_b_p_no, "thk_mm": j.thk_mm, "od_mm": j.od_mm,
            "combo_seq": j.combo_seq, "weld_position": j.weld_position}


def _joint_issues(s: Session, mp: WdWeldmap, j: WdJoint, check_effective: bool) -> list[dict]:
    """확정을 막는 것(7.8절): 조합 없음, 모재의 P번호 대응 없음, WPS 대조 실패(7.2절), 검사 요구 없음."""
    out: list[dict] = []

    def add(field: str, code_: str, msg: str) -> None:
        out.append({"joint_seq": j.joint_seq, "joint_no": j.joint_no, "field": field, "code": code_, "message": f"{j.joint_no}: {msg}"})

    if j.combo_seq is None:
        add("combo_no", "WD_WPS_COMBO", "WPS 조합이 없습니다(모재·두께·외경에 맞는 조합이 없거나 여럿입니다).")
    for side in ("a", "b"):
        if getattr(j, f"base_{side}_kind") and not getattr(j, f"base_{side}_p_no"):
            add(f"base_{side}_no", "WD_PNO_MISSING", f"모재 {side.upper()}의 재질에 P번호 대응이 없습니다(04-17).")
    for f in wps_match(j.wps_rev_seq, joint_wps_cond(j, check_effective=check_effective), session=s)["fails"]:
        if j.combo_seq is None and f["code"] == "WD_WPS_COMBO":
            continue
        add(FIELD_MAP.get(f["field"], f["field"]), f["code"], f["message"])
    if not s.scalar(select(func.count()).select_from(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq, WdJointNde.repair_rev == 0)):
        add("jt_seq", "WD_NDE_MISSING", "검사 요구가 하나도 없습니다.")
    return out


def weldmap_issues(map_seq: int, *, session: Session | None = None) -> dict:
    """확정을 막는 것의 목록(읽기만): `{head: [{field, message}], joints: [{row, joint_seq, joint_no, field, code, message}]}`.
    `row`는 화면 시트의 순서(이음 키 순, 무효 포함)다. 무효 이음은 보지 않는다."""
    s = _s(session)
    mp = _map(s, map_seq)
    head: list[dict] = []
    joints = map_joints(s, map_seq)
    if not _text(mp.drawing_no):
        head.append({"field": "drawing_no", "message": "도면번호가 없습니다."})
    if not [j for j in joints if not j.is_void]:
        head.append({"field": "erp_wo_no", "message": "이음이 하나도 없습니다."})
    ce = env_bool("wd.wps_rev_block", True, session=s)
    rows = []
    for idx, j in enumerate(joints):
        if j.is_void:
            continue
        rows += [{"row": idx, **it} for it in _joint_issues(s, mp, j, ce)]
    return {"head": head, "joints": rows}


def weldmap_confirm(map_seq: int, who: Who = None, *, session: Session | None = None) -> WdWeldmap:
    """확정(7.8절, 기능 `WD.WELDMAP.CONFIRM`). 모든 이음에 WPS·조합이 있고(모재가 있으면 P번호 짝까지 맞고) 검사 요구가 하나 이상이며 도면번호가 있어야 한다.
    어긋나면 422(행·칸까지). 이미 확정이면 409. 이음마다 `wd_joint_hist`(확정)."""
    s = _s(session)
    _need_func(who, FN_CONFIRM, "일람표 확정", s)
    mp = _map(s, map_seq)
    if is_confirmed(mp, s):
        raise Conflict("이미 확정된 일람표입니다.")
    w = s.get(WoWorkorder, mp.wo_seq)
    if w is not None and w.status in (_c("2501", "취소", s), _c("2501", "완료", s)):
        raise Conflict(f"{_nm(w.status, s)} 상태의 작업지시의 일람표는 확정할 수 없습니다.")
    iss = weldmap_issues(map_seq, session=s)
    if iss["head"] or iss["joints"]:
        errs = Errors()
        for h in iss["head"]:
            errs.add("head", None, h["field"], h["message"])
        for it in iss["joints"]:
            errs.add("joints", it["row"], it["field"], it["message"])
        errs.raise_if_any(f"확정할 수 없습니다: {len(iss['head']) + len(iss['joints'])}건을 고치십시오. " + errs.items[0].message)
    now = clock.now()
    mp.status, mp.confirmed_by, mp.confirmed_at = _c("4520", "확정", s), _actor_user(who, s) if who is not None else None, now
    st = _c("4504", "미착수", s)
    for j in map_joints(s, map_seq):
        if not j.is_void:
            _hist(s, j, "확정", j.status, j.status or st, who, detail="일람표 확정")
    _recount(s, mp)
    s.flush()
    return mp


def weldmap_confirm_cancel(map_seq: int, who: Who = None, reason: str | None = None, *, session: Session | None = None) -> WdWeldmap:
    """확정 취소(7.8절, 기능 `WD.WELDMAP.CONFIRM`): 기록이 있는 이음이 하나도 없을 때만(있으면 409). 이음 이력에 `변경`("확정 취소")."""
    s = _s(session)
    _need_func(who, FN_CONFIRM, "일람표 확정 취소", s)
    mp = _map(s, map_seq)
    if not is_confirmed(mp, s):
        raise Conflict("확정된 일람표가 아닙니다.")
    joints = map_joints(s, map_seq)
    started = _started(s, [j.joint_seq for j in joints])
    st0 = _c("4504", "미착수", s)
    blocked = [j.joint_no for j in joints if j.status != st0 or j.joint_seq in started]
    if blocked:
        raise Conflict("기록이 있는 이음이 있어 확정을 취소할 수 없습니다: " + ", ".join(blocked[:5]) + (f" 외 {len(blocked) - 5}개" if len(blocked) > 5 else ""))
    mp.status, mp.confirmed_by, mp.confirmed_at = _c("4520", "작성", s), None, None
    for j in joints:
        if not j.is_void:
            _hist(s, j, "변경", j.status, j.status, who, detail="확정 취소" + (f": {reason.strip()}" if reason and reason.strip() else ""))
    s.flush()
    return mp


def joint_void(joint_seq: int, reason: str, who: Who = None, *, session: Session | None = None) -> WdJoint:
    """무효 표시(5.18절 ⑤, 7.8절): 사유 필수. 기록이 있는 이음도 할 수 있다(기록은 남는다). 이음 수가 줄고 번호는 다시 쓰지 않는다."""
    s = _s(session)
    _need_func(who, FN_EDIT, "이음 무효 처리", s)
    j = s.get(WdJoint, joint_seq)
    if j is None:
        raise NotFound("없는 이음입니다.")
    if not _text(reason):
        raise Invalid("무효 사유를 넣으십시오.", [FieldError("params", None, "reason", "무효 사유를 넣으십시오.")])
    if j.is_void:
        raise Conflict(f"{j.joint_no}은(는) 이미 무효입니다.")
    j.is_void, j.void_reason = True, _text(reason)[:200]
    _hist(s, j, "무효", j.status, j.status, who, detail=j.void_reason, ref_text=j.joint_no)
    _recount(s, _map(s, j.map_seq))
    s.flush()
    return j


# ================================================================ 04-11 집계·이음 행 보기, 04-18 본문


def _status_names(s: Session) -> dict[str, str]:
    return {_c("4504", n, s): n for n in ("미착수", "취부", "용접", "검사대기", "합격", "불합격", "보수")}


def _joint_query(s: Session, plant_seq: int, *, pjt_no=None, unit_no=None, item_seq=None, erp_wo_no=None, wo_seq=None, joint_no=None,
                 statuses: list[str] | None = None, welder_seq=None, wps_no=None, weld_from: date | None = None, weld_to: date | None = None,
                 has_repair: bool = False, pwht_pending: bool = False):
    """04-11 조회조건으로 거른 이음의 select. 무효 이음은 뺀다(규칙: 수에서 빠짐)."""
    q = select(WdJoint, WoWorkorder).join(WoWorkorder, WoWorkorder.wo_seq == WdJoint.wo_seq).where(
        WdJoint.plant_seq == plant_seq, WdJoint.is_void == False)  # noqa: E712
    if pjt_no:
        q = q.where(WdJoint.pjt_no.contains(_text(pjt_no)))
    if unit_no:
        q = q.where(WdJoint.unit_no.contains(_text(unit_no)))
    if item_seq:
        q = q.where(WdJoint.item_seq == int(item_seq))
    if wo_seq:
        q = q.where(WdJoint.wo_seq == int(wo_seq))
    if erp_wo_no:
        q = q.where(WoWorkorder.erp_wo_no.contains(_text(erp_wo_no)))
    if joint_no:
        q = q.where(WdJoint.joint_no.contains(_text(joint_no).upper()))
    if statuses:
        q = q.where(WdJoint.status.in_([_norm_code("4504", x, s, "이음 상태") for x in statuses]))
    if wps_no:
        q = q.where(exists().where(WdWpsRev.wps_rev_seq == WdJoint.wps_rev_seq, WdWps.wps_seq == WdWpsRev.wps_seq,
                                   WdWps.wps_no.contains(_text(wps_no))))
    pass_cancel = _c("4523", "취소", s)
    weld_cancel = _c("4522", "취소", s)
    if welder_seq:
        q = q.where(exists().where(WdWeld.joint_seq == WdJoint.joint_seq, WdWeld.status != weld_cancel, WdWeldPass.weld_seq == WdWeld.weld_seq,
                                   WdWeldPass.status != pass_cancel, WdWeldPass.welder_seq == int(welder_seq)))
    if weld_from or weld_to:
        conds = [WdWeld.joint_seq == WdJoint.joint_seq, WdWeld.status != weld_cancel, WdWeldPass.weld_seq == WdWeld.weld_seq,
                 WdWeldPass.status != pass_cancel]
        if weld_from:
            conds.append(WdWeldPass.start_at >= datetime.combine(weld_from, datetime.min.time()))
        if weld_to:
            conds.append(WdWeldPass.start_at < datetime.combine(weld_to, datetime.min.time()).replace(hour=23, minute=59, second=59))
        q = q.where(exists().where(*conds))
    if has_repair:
        q = q.where(WdJoint.repair_rev > 0)
    if pwht_pending:
        q = q.where(WdJoint.pwht_req == True, WdJoint.pwht_done_at.is_(None))  # noqa: E712
    return q


def status_wo_rows(plant_seq: int, *, session: Session | None = None, **cond: Any) -> list[dict]:
    """04-11 위 시트: 작업지시별 요약. 이음 수(무효 제외)·상태별 수·열린 보수 수·용접 진척(%)(미착수·취부가 아닌 이음 / 전체)."""
    s = _s(session)
    names = _status_names(s)
    q = _joint_query(s, plant_seq, **cond).order_by(WoWorkorder.erp_wo_no, WdJoint.joint_seq)
    rows: dict[int, dict] = {}
    open_repair = {_c("4510", n, s) for n in ("대기", "보수중", "용접완료")}
    repairs = {r.repair_seq: r for r in s.scalars(select(WdRepair).where(WdRepair.status.in_(open_repair)))}
    for j, w in s.execute(q):
        r = rows.get(w.wo_seq)
        if r is None:
            it = s.get(MdItem, w.item_seq)
            r = rows[w.wo_seq] = {"wo_seq": w.wo_seq, "erp_wo_no": w.erp_wo_no, "item_name": it.item_name if it else None, "joint_cnt": 0,
                                  "cnt_not_started": 0, "cnt_fitup": 0, "cnt_welding": 0, "cnt_wait_insp": 0, "cnt_pass": 0, "cnt_fail": 0,
                                  "cnt_repair": 0, "repair_open": 0}
        r["joint_cnt"] += 1
        key = {"미착수": "cnt_not_started", "취부": "cnt_fitup", "용접": "cnt_welding", "검사대기": "cnt_wait_insp", "합격": "cnt_pass",
               "불합격": "cnt_fail", "보수": "cnt_repair"}[names[j.status]]
        r[key] += 1
        if j.repair_seq and j.repair_seq in repairs:
            r["repair_open"] += 1
    for r in rows.values():
        done = r["joint_cnt"] - r["cnt_not_started"] - r["cnt_fitup"]
        r["progress_pct"] = Decimal(done * 100) / Decimal(r["joint_cnt"]) if r["joint_cnt"] else Decimal(0)
        r["progress_pct"] = r["progress_pct"].quantize(Decimal("0.1"))
    return list(rows.values())


def joint_display_rows(joints: list[WdJoint], *, session: Session | None = None) -> list[dict]:
    """이음 행 보기(04-11 아래 시트, 06 계보가 쓴다, 04-18 본문): 상태(불합격이면 "보수 대기 Rn"), 용접사 스탬프, 재료 분류·Lot, 예열·층간 범위, 검사 요구와 결과,
    PWHT, 부적합번호 …"""
    s = _s(session)
    if not joints:
        return []
    from ..ht.models import HtCharge

    seqs = [j.joint_seq for j in joints]
    jts = {t.jt_seq: t for t in s.scalars(select(WdJointType))}
    wps_names: dict[int, tuple[str, str]] = {}
    for rev in s.scalars(select(WdWpsRev).where(WdWpsRev.wps_rev_seq.in_({j.wps_rev_seq for j in joints}))):
        w = s.get(WdWps, rev.wps_seq)
        wps_names[rev.wps_rev_seq] = (w.wps_no if w else "", rev.rev_no)
    combos = {c.combo_seq: c.combo_no for c in s.scalars(select(WdWpsCombo).where(WdWpsCombo.combo_seq.in_({j.combo_seq for j in joints if j.combo_seq})))}
    insp = {i.insp_item_seq: i.insp_item_cd for i in s.scalars(select(MdInspItem))}
    nde: dict[int, list[WdJointNde]] = {}
    for n in s.scalars(select(WdJointNde).where(WdJointNde.joint_seq.in_(seqs)).order_by(WdJointNde.nde_seq)):
        nde.setdefault(n.joint_seq, []).append(n)
    repairs: dict[int, list[WdRepair]] = {}
    for r in s.scalars(select(WdRepair).where(WdRepair.joint_seq.in_(seqs)).order_by(WdRepair.repair_rev)):
        repairs.setdefault(r.joint_seq, []).append(r)
    pass_cancel, weld_cancel = _c("4523", "취소", s), _c("4522", "취소", s)
    from .models import WdWelder

    stamps = {w.welder_seq: w.stamp_no for w in s.scalars(select(WdWelder))}
    pq = (select(WdWeld.joint_seq, WdWeldPass, WdWeld.started_at).join(WdWeldPass, WdWeldPass.weld_seq == WdWeld.weld_seq)
          .where(WdWeld.joint_seq.in_(seqs), WdWeld.status != weld_cancel, WdWeldPass.status != pass_cancel).order_by(WdWeldPass.pass_seq))
    passes: dict[int, list[WdWeldPass]] = {}
    for jseq, p, _ in s.execute(pq):
        passes.setdefault(jseq, []).append(p)
    tag_ids = {p.tag_seq for ps in passes.values() for p in ps if p.tag_seq}
    tags = {t.tag_seq: t for t in s.scalars(select(MtIdtag).where(MtIdtag.tag_seq.in_(tag_ids)))} if tag_ids else {}
    issue_ids = {p.cons_issue_seq for ps in passes.values() for p in ps if p.cons_issue_seq}
    cons_of_issue = {}
    if issue_ids:
        cons_of_issue = {i.issue_seq: s.get(WdConsumable, i.cons_seq) for i in s.scalars(select(WdConsIssue).where(WdConsIssue.issue_seq.in_(issue_ids)))}
    charges = {c.charge_seq: c for c in s.scalars(select(HtCharge).where(HtCharge.charge_seq.in_({j.pwht_charge_seq for j in joints if j.pwht_charge_seq})))}
    started = _started(s, seqs)
    names = _status_names(s)
    out = []
    for j in joints:
        jt = jts.get(j.jt_seq)
        ps = passes.get(j.joint_seq, [])
        reps = repairs.get(j.joint_seq, [])
        open_rep = next((r for r in reps if r.repair_seq == j.repair_seq), None) if j.repair_seq else None
        status_text = names.get(j.status, _nm(j.status, s) or "")
        if status_text == "불합격" and open_rep is not None and open_rep.status == _c("4510", "대기", s):
            status_text = f"보수 대기 R{open_rep.repair_rev}"
        cur_nde = [n for n in nde.get(j.joint_seq, []) if n.repair_rev == (j.repair_rev or 0)]
        nde_text = " / ".join(f"{insp.get(n.insp_item_seq, '?')} {n.extent_pct.normalize():f}% {_nm(n.req_status, s)}" for n in cur_nde)
        lots, classes = [], []
        for p in ps:
            t = tags.get(p.tag_seq) if p.tag_seq else None
            if t is not None and t.lot_no not in lots:
                lots.append(t.lot_no)
            c = cons_of_issue.get(p.cons_issue_seq) if p.cons_issue_seq else None
            if c is not None and c.aws_class not in classes:
                classes.append(c.aws_class)
        pre = [p.preheat_c for p in ps if p.preheat_c is not None]
        inter = [p.interpass_c for p in ps if p.interpass_c is not None]
        chg = charges.get(j.pwht_charge_seq) if j.pwht_charge_seq else None
        ncr = next((r.ncr_no for r in reversed(reps) if r.ncr_no), None)
        wps_no, rev_no = wps_names.get(j.wps_rev_seq, ("", ""))
        welders = []
        for p in ps:
            st = stamps.get(p.welder_seq)
            if st and st not in welders:
                welders.append(st)
        out.append({
            "joint_seq": j.joint_seq, "joint_no": j.joint_no, "wo_seq": j.wo_seq, "status": j.status, "status_text": status_text,
            "repair_rev": j.repair_rev or 0, "jt_abbr": jt.jt_abbr if jt else None, "jt_name": jt.jt_name if jt else None,
            "sheet_no": j.sheet_no, "location": j.location, "weld_position": j.weld_position, "od_mm": j.od_mm, "thk_mm": j.thk_mm,
            "wps_text": f"{wps_no} Rev.{rev_no}" if wps_no else "", "combo_no": combos.get(j.combo_seq),
            "welders_text": ", ".join(welders), "lots_text": ", ".join(lots), "filler_text": ", ".join(classes),
            "base_a_text": " ".join(x for x in (j.base_a_no, f"({j.base_a_heat})" if j.base_a_heat else "") if x),
            "base_b_text": " ".join(x for x in (j.base_b_no, f"({j.base_b_heat})" if j.base_b_heat else "") if x),
            "base_a_p_no": j.base_a_p_no, "base_b_p_no": j.base_b_p_no,
            "fitup_at": j.fitup_at, "welded_at": j.welded_at, "nde_text": nde_text, "last_insp_no": j.last_insp_no,
            "preheat_text": (f"{min(pre)}~{max(pre)}" if pre else ""), "interpass_text": (f"{min(inter)}~{max(inter)}" if inter else ""),
            "pwht_req": j.pwht_req, "pwht_charge_no": chg.charge_no if chg else None, "pwht_done_at": j.pwht_done_at, "ncr_no": ncr,
            "has_record": j.joint_seq in started, "remark": j.remark,
        })
    return out


def status_joint_rows(plant_seq: int, *, session: Session | None = None, limit: int = 3000, **cond: Any) -> list[dict]:
    """04-11 아래 시트: 이음 행. 조건은 `status_wo_rows`와 같다."""
    s = _s(session)
    q = _joint_query(s, plant_seq, **cond).order_by(WoWorkorder.erp_wo_no, WdJoint.joint_no).limit(limit)
    return joint_display_rows([j for j, _ in s.execute(q)], session=s)
