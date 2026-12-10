"""POP 용접 기록 — 취부·패스·용접 완료, 막는 조건, 용접 완료 판정, 패널 규격, 기록 정정 (MES 04 7.9·7.12·7.13·7.15절, 5.1~5.4·5.20절).

보수 차수(7.11절)는 `repair_services.py`, 검사 반영(7.10절)과 06이 읽는 계보·데이터북은 `insp_services.py`다. `wd/services.py`의
`wo_weld_done`은 여기의 `wo_weld_done_impl`을 부른다. `mes.core`를 import하지 않는다(순환을 막는다). 세션 규약은 `mes/core.py` 머리말과 같다
(키워드 `session=`, 없으면 `current_session()`, 커밋하지 않는다).

## 한눈에

| 처리 | 하는 일 |
|---|---|
| `fitup_save(wo_seq, joint_seq, body, a)` | P04-02 취부(측정·판정·모재·가용접 패스). 7.9절 1~4·7~11·13·15 |
| `pass_check(wo_seq, joint_seq, body, a)` | P04-03 저장 전 검사(줄마다 통과·막힘). 저장하지 않는다 |
| `pass_start(…)` / `pass_end(pass_seq, a)` / `pass_cancel_pop(pass_seq, a)` | [패스 시작]·[패스 끝]·[취소](10분 안, 같은 사람) |
| `weld_complete(weld_seq, wo_seq, body, a)` | P04-04 용접 완료(육안 자주검사). 이음 상태 7.10절, 보수면 보수 상태·PWHT 다시 요구(7.11절) |
| `wo_weld_done_impl(wo_seq)` | 7.12절 `wo_weld_done` |
| `panel_state(ctx)` / `panel_on_close(ctx)` / `panel_linked_count(result_seq)` | 7.13절 `WD_WELD` 패널 본문 |
| `pass_edit`·`pass_cancel_admin`·`fitup_edit`·`weld_edit` | 7.15절 정정·취소(`wd_weld_edit`·`wd_joint_hist`) |

## 거절

예외다(`plant_common.errors`). 본문 `{code, message, detail}`.
- 409 `WdBlocked`(= `Conflict`): 7.9절 막는 코드(`WD_…`) 그대로. `notified`가 참이면 `WD-WELD-BLOCKED`를 넣었다(POP은 `keep_writes()`로 알림을 남긴다).
- 409 03의 코드: `no_open_result`·`paused`(열린 실적), `stopped`(ERP 중단), `confirm_required`(`detail.kind` = `other_wo`·`base_input`·`no_cap`),
  `WD_BASE_INPUT_REJECTED`(03 `mt_input_add` 거절, `detail.mt_code`), `not_open`(실적이 이미 끝남), `insp_judged`(검사 판정 뒤 취소), `has_passes`.
- 422 `Invalid`: `need_*`(필수 칸), `bad_value`, `not_editable`(고칠 수 없는 칸), `time_invalid`.
- 403: `forbidden`(다른 공장·작업반, 남의 기록), 404 `not_found`.

## 정한 것 (04 12절 표에도 적었다)

- "고른 이음"(패널 `selection`)은 화면이 `ctx["joint_seq"]`로 넘기면 그것, 없으면 이 실적(없으면 이 단말)이 마지막으로 기록한 이음이다.
- 재료 Lot: **모든 용접 패스에 필수**(5.3절 재료 Lot★, 7.2·7.7절). 층의 `filler_class`가 비면 조합의 `filler_class`를 쓰는 층이라 역시 필요하다. 용가재 없음을 WPS가 명시하는 칸은 설계서에 없다.
- 용접 완료는 취소 아닌 패스가 하나 이상 있어야 한다(`WD_NO_PASS`). 진행 중 패스가 있으면 `WD_PASS_OPEN`.
- 온도계(선택 `gauge_no`): 05 `gauge_valid`가 거짓이고 `block`이면 `WD_GAUGE_INVALID`, 아니면 경고. 번호는 기록의 `note` 앞에 `[온도계 …]`로 남긴다.
- 정상 종료와 자동·강제 종료의 구분: `on_close(ctx)`의 `ctx["close_kind"]`가 있으면 그것, 없으면 `ctx["worker_seq"]`가 있으면 정상 종료.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db import current_session
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from ..md.models import MdInspItem, MdItem, MdWorker
from ..md.services import crew_leader, shift_of, worker_active
from ..nt.services import nt_put
from ..pp.models import PpResult, PpResultWorker
from ..sy import services as _sy
from ..wo.services import wo_get
from . import cons_services as cs
from . import qual_services as qs
from .models import (
    WdConsIssue, WdConsumable, WdFitup, WdJoint, WdJointHist, WdJointNde, WdRepair, WdWeld, WdWeldEdit, WdWeldmap, WdWeldPass, WdWelder,
    WdWpq, WdWpsCombo, WdWpsLayer, WdWpsRev,
)
from .weldmap_services import joint_wps_cond
from .wps_services import pno_of, wps_match

log = logging.getLogger("mes.wd")

OWNER_DOC = "04"
FN_FITUP, FN_WELD, FN_EDIT, FN_EDIT_POP = "WD.FITUP.RECORD", "WD.WELD.RECORD", "WD.WELD.EDIT", "WD.WELD.EDIT.POP"
FN_PREP, FN_OVER, FN_JOINT_EDIT = "WD.REPAIR.PREP", "WD.REPAIR.OVER", "WD.JOINT.EDIT"
CANCEL_MIN = 10  # P04-03 [취소]: 시작 뒤 10분 안
PENDING_SHOW = 20  # 7.12절: pending_joints 최대 20개
NOTIFY_PREFIX = ("WD_QUAL_", "WD_WPS_", "WD_PREHEAT_", "WD_INTERPASS_", "WD_PURGE_", "WD_CONS_", "WD_WELDER_", "WD_GAUGE_")
OPEN_REPAIR = ("대기", "보수중", "용접완료")
VT_ITEMS = ("비드 외관", "언더컷", "표면 기공·균열", "덧살 높이", "스패터·아크 스트라이크")


class WdBlocked(Conflict):
    """7.9절 막힘(409). `notified` = `WD-WELD-BLOCKED`를 넣었는가(POP은 이 요청의 쓰기를 남긴다)."""

    def __init__(self, code: str, message: str, *, notified: bool = False, **detail: Any):
        super().__init__(message, code=code, detail=detail)
        self.notified = notified


@dataclass
class Actor:
    """기록하는 사람. POP은 `worker_seq`·`term_seq`·`crew_seq`·`plant_seq`, 관리 화면은 `user`(Principal)와 `src="관리화면"`."""

    worker_seq: int | None = None
    term_seq: int | None = None
    crew_seq: int | None = None
    plant_seq: int | None = None
    user: Any = None
    src: str = "POP"
    extra: dict = field(default_factory=dict)

    def user_seq(self, s: Session) -> int | None:
        if self.user is not None and getattr(self.user, "user_seq", None):
            return self.user.user_seq
        if self.worker_seq:
            return _sy.user_of_worker(self.worker_seq, session=s)
        return None


@dataclass
class Scene:
    """저장 한 번의 맥락(7.9절 1~5를 통과한 것)."""

    wo: dict
    joint: WdJoint
    repair: WdRepair | None
    rev: int
    result: dict | None
    weldmap: WdWeldmap
    warnings: list[str] = field(default_factory=list)

    @property
    def rework(self) -> bool:
        return self.repair is not None

    @property
    def wps_rev_seq(self) -> int:
        return self.repair.repair_wps_rev_seq if self.repair is not None else self.joint.wps_rev_seq

    @property
    def combo_seq(self) -> int | None:
        return self.repair.repair_combo_seq if self.repair is not None else self.joint.combo_seq


# ================================================================ 작은 도우미


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _c(major: str, name: str, s: Session) -> str:
    return _sy.code(major, name, session=s)


def _n(cd: str | None, s: Session) -> str | None:
    return _sy.code_name(cd, session=s) if cd else None


def now() -> datetime:
    return clock.now().replace(microsecond=0)


def _code_of(major: str, v: Any, s: Session, what: str) -> str:
    """이름이나 7자리 코드값 → 코드값. 모르면 422 `bad_value`."""
    t = str(v or "").strip()
    if not t:
        raise Invalid(f"{what}을(를) 넣으십시오.", code="need_value")
    if len(t) == 7 and t.isdigit():
        return t
    try:
        return _c(major, t, s)
    except Exception:  # noqa: BLE001
        raise Invalid(f"알 수 없는 {what}입니다: {t}", code="bad_value") from None


def _dec(v: Any, what: str, *, required: bool = False) -> Decimal | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise Invalid(f"{what}을(를) 넣으십시오.", code="need_value", field=what)
        return None
    try:
        return Decimal(str(v).replace(",", "").strip())
    except InvalidOperation:
        raise Invalid(f"{what}이(가) 숫자가 아닙니다: {v}", code="bad_value") from None


def _int(v: Any, what: str) -> int | None:
    d = _dec(v, what)
    return None if d is None else int(d)


def _truth(v: Any) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "y", "yes", "on")


def _dt(v: Any, what: str) -> datetime | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.replace(microsecond=0)
    try:
        return datetime.fromisoformat(str(v).strip().replace(" ", "T")).replace(microsecond=0)
    except ValueError:
        raise Invalid(f"{what} 형식이 맞지 않습니다(YYYY-MM-DDTHH:MM): {v}", code="bad_value") from None


def stamp_of(s: Session, welder_seq: int | None) -> str | None:
    w = s.get(WdWelder, welder_seq) if welder_seq else None
    return w.stamp_no if w else None


def hist(s: Session, j: WdJoint, event: str, frm: str | None, to: str | None, a: Actor | None, *, ref_text: str = "", detail: str = "",
         result_seq: int | None = None, rev: int | None = None, src: str | None = None, at: datetime | None = None) -> None:
    """`wd_joint_hist` 한 줄(6.5절). `src`: POP·관리화면·05·배치."""
    s.add(WdJointHist(joint_seq=j.joint_seq, event=_c("4521", event, s), from_status=frm, to_status=to,
                      repair_rev=j.repair_rev if rev is None else rev, ref_text=(ref_text or "")[:100], result_seq=result_seq,
                      by_worker=a.worker_seq if a else None, by_user=a.user_seq(s) if a else None,
                      src=(src or (a.src if a else "배치"))[:10], detail=(detail or "")[:500], at=at or now()))


def weld_of(s: Session, joint_seq: int, rev: int) -> WdWeld | None:
    """(이음, 차수)의 취소 아닌 용접 기록."""
    return s.scalars(select(WdWeld).where(WdWeld.joint_seq == joint_seq, WdWeld.repair_rev == rev,
                                          WdWeld.status != _c("4522", "취소", s)).order_by(WdWeld.weld_seq.desc())).first()


def passes_of(s: Session, weld_seq: int, *, live: bool = True) -> list[WdWeldPass]:
    q = select(WdWeldPass).where(WdWeldPass.weld_seq == weld_seq)
    if live:
        q = q.where(WdWeldPass.status != _c("4523", "취소", s))
    return list(s.scalars(q.order_by(WdWeldPass.pass_no, WdWeldPass.pass_seq)))


def nde_rows(s: Session, joint_seq: int, rev: int) -> list[WdJointNde]:
    """그 차수의 검사 요구(보수 취소로 무효 표시한 행은 뺀다)."""
    rows = s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == joint_seq, WdJointNde.repair_rev == rev).order_by(WdJointNde.nde_seq))
    return [n for n in rows if not (n.src_note or "").startswith(VOID_NOTE)]


VOID_NOTE = "보수 취소(무효)"


def status_after_weld(s: Session, j: WdJoint, rev: int) -> str:
    """7.10절 "용접 완료 때": 그 차수의 요구 중 `대기`·`보류`가 있으면 `검사대기`, 없으면 `용접`(코드값)."""
    waiting = {_c("4509", "대기", s), _c("4509", "보류", s)}
    if any(n.req_status in waiting for n in nde_rows(s, j.joint_seq, rev)):
        return _c("4504", "검사대기", s)
    return _c("4504", "용접", s)


def open_repair_of(s: Session, j: WdJoint) -> WdRepair | None:
    codes = {_c("4510", n, s) for n in OPEN_REPAIR}
    return s.scalars(select(WdRepair).where(WdRepair.joint_seq == j.joint_seq, WdRepair.status.in_(codes))
                     .order_by(WdRepair.repair_rev.desc())).first()


def wo_targets(s: Session, wo: dict) -> list[tuple[WdJoint, WdRepair | None, int]]:
    """7.12절 대상 이음: 재작업지시면 그 작업지시를 `rework_wo_seq`로 가진 보수(취소 제외)의 이음, 아니면 `wo_seq`가 그 작업지시인 무효 아닌 이음.
    (이음, 보수 또는 None, 차수) 목록, 이음번호 순."""
    out: list[tuple[WdJoint, WdRepair | None, int]] = []
    if wo.get("work_kind_name") == "재작업":
        canceled = _c("4510", "취소", s)
        q = (select(WdJoint, WdRepair).join(WdRepair, WdRepair.joint_seq == WdJoint.joint_seq)
             .where(WdRepair.rework_wo_seq == wo["wo_seq"], WdRepair.status != canceled, WdJoint.is_void == False))  # noqa: E712
        for j, r in s.execute(q):
            out.append((j, r, r.repair_rev))
    else:
        for j in s.scalars(select(WdJoint).where(WdJoint.wo_seq == wo["wo_seq"], WdJoint.is_void == False)):  # noqa: E712
            out.append((j, None, 0))
    out.sort(key=lambda t: (t[0].joint_no, t[2]))
    return out


def _env_bool(key: str, default: bool, s: Session) -> bool:
    return _sy.env_bool(key, default, session=s)


# ================================================================ 7.9절 1~6: 맥락과 공통 막음


def _open_result(s: Session, wo_seq: int, a: Actor) -> dict:
    """1: 03 `pp_require_open`. 없으면 409 `no_open_result`, 정지 중이면 409 `paused`(03의 코드 그대로)."""
    from ..pp import services as pp_s  # 부를 때 모듈 속성으로 찾는다(시험이 바꿔 끼운다)

    try:
        return pp_s.pp_require_open(wo_seq, a.worker_seq, a.term_seq, session=s)
    except pp_s.PpReject as e:
        raise Conflict(e.message or e.code, code=e.code, detail=dict(e.detail or {})) from None


def block(code: str, message: str, **detail: Any) -> WdBlocked:
    return WdBlocked(code, message, **detail)


def scene(s: Session, wo_seq: int, joint_seq: int, a: Actor, kind: str, *, need_result: bool = True) -> Scene:
    """7.9절 1~5(`kind`: `fitup`·`pass`·`complete`·`prep`). 처음 걸린 것에서 예외."""
    wo = wo_get(int(wo_seq), session=s) if wo_seq not in (None, "") else None
    if wo is None:
        raise NotFound("작업지시가 없습니다.")
    if a.plant_seq is not None and wo["plant_seq"] != a.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    j = s.get(WdJoint, int(joint_seq)) if joint_seq not in (None, "") else None
    if j is None:
        raise NotFound("이음이 없습니다.")
    # 1. 03 틀: 열린 실적·정지·ERP 중단
    if wo.get("is_stopped"):
        raise Conflict("ERP에서 중단된 작업지시입니다.", code="stopped", detail={})
    result = _open_result(s, wo["wo_seq"], a) if need_result else None
    # 2. 일람표 확정
    mp = s.get(WdWeldmap, j.map_seq)
    if mp is None or mp.status != _c("4520", "확정", s):
        raise block("WD_WELDMAP_NOT_CONFIRMED", "이음 일람표가 확정되지 않았습니다 — 용접관리에 확정을 요청하십시오.")
    # 3. 이 작업지시의 이음, 무효 아님
    rework = wo.get("work_kind_name") == "재작업"
    rep: WdRepair | None = None
    if rework:
        canceled = _c("4510", "취소", s)
        rep = s.scalars(select(WdRepair).where(WdRepair.joint_seq == j.joint_seq, WdRepair.rework_wo_seq == wo["wo_seq"],
                                               WdRepair.status != canceled).order_by(WdRepair.repair_rev.desc())).first()
        if rep is None:
            raise block("WD_JOINT_NOT_IN_WO", f"{j.joint_no}은(는) 이 재작업지시의 보수 이음이 아닙니다.")
    elif j.wo_seq != wo["wo_seq"]:
        raise block("WD_JOINT_NOT_IN_WO", f"{j.joint_no}은(는) 이 작업지시의 이음이 아닙니다.")
    if j.is_void:
        raise block("WD_JOINT_VOID", f"{j.joint_no}은(는) 무효인 이음입니다({j.void_reason or ''}).")
    # 4. 상태
    st = _n(j.status, s)
    if rework:
        rst = _n(rep.status, s)
        ok = {"prep": ("대기",), "pass": ("대기", "보수중"), "complete": ("대기", "보수중")}.get(kind, ())
        if rst not in ok:
            msg = ("보수 차수는 결함 제거 확인(P04-05)이 취부를 대신합니다." if kind == "fitup"
                   else f"보수 R{rep.repair_rev}이(가) {rst} 상태라 {_KIND_NAME.get(kind, kind)}을(를) 저장할 수 없습니다.")
            raise block("WD_JOINT_STATE", msg, repair_status=rst)
        rev = rep.repair_rev
    else:
        w0 = weld_of(s, j.joint_seq, 0)
        if st not in ("미착수", "취부") or (w0 is not None and _n(w0.status, s) == "완료"):
            msg = "보수는 재작업지시에서 합니다." if st in ("불합격", "보수") else f"{j.joint_no}은(는) {st} 상태라 기록할 수 없습니다."
            raise block("WD_JOINT_STATE", msg, joint_status=st)
        rev = 0
    sc = Scene(wo=wo, joint=j, repair=rep, rev=rev, result=result, weldmap=mp)
    # 5. 보수
    if rep is not None and kind in ("prep", "pass"):
        if rep.over_limit and _n(rep.over_approval, s) != "승인":
            raise block("WD_REPAIR_OVER_LIMIT", f"보수 R{rep.repair_rev}은(는) 차수 한도를 넘어 품질책임자의 승인 전에는 할 수 없습니다(04-13).")
        if kind == "prep":
            allowed = ncr_allowed(s, rep)
            if not allowed.get("ok"):
                raise block("WD_REPAIR_NOT_ALLOWED", allowed.get("message") or "부적합의 보수 허락이 없습니다(05).", ncr=allowed)
        if kind == "pass" and _n(rep.exc_judge, s) != "합격":
            raise block("WD_REPAIR_NOT_PREPARED", "결함 제거 확인(P04-05 보수 준비)이 합격이어야 보수 패스를 저장합니다.")
    return sc


_KIND_NAME = {"fitup": "취부", "pass": "패스", "complete": "용접 완료", "prep": "보수 준비"}


NCR_UNKNOWN_MSG = "부적합의 보수 허락을 확인할 수 없음 — 05 허락 판정이 없거나 실패했습니다"


def ncr_allowed(s: Session, rep: WdRepair) -> dict:
    """05 `ncr_repair_allowed(ncr_seq)`. 05가 아직 없거나(NotImplementedError) 예외가 나면 허락을 확인할 수 없으므로 **막는다**(`ok: False`)."""
    from ..nc import services as nc_s

    if rep.ncr_seq is None:
        return {"ok": False, "message": "보수에 부적합이 연결되지 않았습니다.", "ncr_no": rep.ncr_no}
    try:
        return nc_s.ncr_repair_allowed(rep.ncr_seq, session=s)
    except Exception as e:  # 미구현·실패 = 허락 불명 → 닫는다(fail-closed)
        return {"ok": False, "message": NCR_UNKNOWN_MSG, "ncr_no": rep.ncr_no, "error": type(e).__name__}


def passed_fitup(s: Session, joint_seq: int, rev: int = 0) -> WdFitup | None:
    return s.scalars(select(WdFitup).where(WdFitup.joint_seq == joint_seq, WdFitup.repair_rev == rev, WdFitup.judge == _c("6034", "합격", s))
                     .order_by(WdFitup.fitup_seq.desc())).first()


# ================================================================ 7.9절 7~14: 패스 검사


def _welder_worker(s: Session, body: dict, a: Actor) -> int | None:
    v = body.get("welder_worker_seq") or body.get("worker_seq")
    if v not in (None, ""):
        return int(v)
    if body.get("emp_no"):
        w = s.scalars(select(MdWorker).where(MdWorker.emp_no == str(body["emp_no"]).strip())).first()
        if w is None:
            raise NotFound("없는 사번입니다.")
        return w.worker_seq
    if body.get("welder_seq"):
        w = s.get(WdWelder, int(body["welder_seq"]))
        return w.worker_seq if w else None
    return a.worker_seq


def layer_for(s: Session, wps_rev_seq: int, layer_kind: str) -> WdWpsLayer | None:
    """개정의 그 층. `가용접` 층이 없으면 `루트` 층(5.2절)."""
    rows = {x.layer_kind: x for x in s.scalars(select(WdWpsLayer).where(WdWpsLayer.wps_rev_seq == wps_rev_seq))}
    if layer_kind in rows:
        return rows[layer_kind]
    if layer_kind == _c("4505", "가용접", s):
        return rows.get(_c("4505", "루트", s))
    return None


def result_welders(s: Session, result_seq: int) -> list[int]:
    """7.9절 7: 이 실적의 작업자 행 중 역할 `용접사`이고 빠지지 않은 사람."""
    role = _c("2506", "용접사", s)
    return [w.worker_seq for w in s.scalars(select(PpResultWorker).where(PpResultWorker.result_seq == result_seq, PpResultWorker.role == role,
                                                                       PpResultWorker.to_at.is_(None)))]


def _qual_code(state: str) -> str:
    return {"만료": "WD_QUAL_EXPIRED", "취소": "WD_QUAL_CANCELED"}.get(state, "WD_QUAL_NONE")


def _issue_for(s: Session, body: dict, welder: WdWelder | None, at: datetime) -> int | None:
    """재료 Lot: `cons_issue_seq`, 아니면 식별표(`tag_seq`·`tag_no`)로 그 용접사의 열린 불출을 찾는다(없으면 0 = 막힘)."""
    if body.get("cons_issue_seq") not in (None, ""):
        return int(body["cons_issue_seq"])
    tag = body.get("tag_seq") or body.get("tag_no")
    if tag in (None, ""):
        return None
    from ..mt.models import MtIdtag

    t = s.get(MtIdtag, int(tag)) if str(tag).isdigit() else s.scalars(select(MtIdtag).where(MtIdtag.tag_no == str(tag).strip().upper())).first()
    if t is None or welder is None:
        return 0
    for iss in s.scalars(select(WdConsIssue).where(WdConsIssue.tag_seq == t.tag_seq, WdConsIssue.welder_seq == welder.welder_seq)
                         .order_by(WdConsIssue.issue_seq.desc())):
        if cs.effective_status(s, iss, at) in cs.OPEN_STATUS:
            return iss.issue_seq
    return 0


def gauge_check(s: Session, gauge_no: Any, at: datetime) -> tuple[bool, str | None]:
    """온도계(05 `gauge_valid`). (막음, 문구). 읽기만 한다(알림은 막은 자리에서 `notify_gauge`)."""
    no = str(gauge_no or "").strip()
    if not no:
        return False, None
    from ..cl import services as cl_s

    g = cl_s.gauge_valid(no, at, session=s)
    if g.get("valid"):
        return False, None
    return bool(g.get("block")), f"온도계 {no}: {g.get('message') or '교정 유효 아님'}"


def notify_gauge(s: Session, sc: Scene, gauge_no: Any, at: datetime, a: Actor) -> None:
    """온도계 때문에 막았을 때 `CL-BLOCKED`(05 `gauge_valid`의 `notify_ctx`, 7.16절). 같은 계측기·날·자리는 05가 한 번만 낸다."""
    no = str(gauge_no or "").strip()
    if not no:
        return
    from ..cl import services as cl_s

    cl_s.gauge_valid(no, at, session=s, notify_ctx={"where": "용접 온도계", "plant_seq": sc.wo.get("plant_seq"),
                                                    "crew_seq": a.crew_seq or sc.wo.get("crew_seq")})


def evaluate_pass(s: Session, sc: Scene, body: dict, a: Actor, *, tack: bool = False, at: datetime | None = None) -> dict:
    """7.9절 7~14(패스·가용접). 모든 줄을 계산하고 처음 막힌 줄을 `block_code`로 둔다. 읽기만 한다.

    반환 `{ok, block_code, message, lines[{item, ok, code, message}], warnings[], confirm, data}`. `data`는 저장에 쓸 값."""
    at = at or now()
    lines: list[dict] = []
    warns: list[str] = list(sc.warnings)

    def line(item: str, code: str | None, message: str) -> None:
        lines.append({"item": item, "ok": code is None, "code": code, "message": message})

    j = sc.joint
    lk = _code_of("4505", body.get("layer_kind") or ("가용접" if tack else None), s, "층")
    layer = layer_for(s, sc.wps_rev_seq, lk)
    combo = s.get(WdWpsCombo, sc.combo_seq) if sc.combo_seq else None
    rev = s.get(WdWpsRev, sc.wps_rev_seq)
    process = layer.process if layer is not None else None
    proc_name = _n(process, s) if process else None
    position = str(body.get("position") or j.weld_position or "").strip().upper()
    worker = _welder_worker(s, body, a)
    welder = qs.welder_of(worker, session=s) if worker else None
    first_repair_pass = False
    weld = weld_of(s, j.joint_seq, sc.rev)
    if sc.rework:
        first_repair_pass = weld is None or not passes_of(s, weld.weld_seq)

    # 7. 실적의 용접사
    if sc.result is None or worker not in result_welders(s, sc.result["result_seq"]):
        line("용접사", "WD_WELDER_NOT_IN_RESULT", "용접사가 이 실적에 역할 '용접사'로 들어 있지 않습니다(보조·작업자는 패스를 할 수 없습니다).")
    else:
        line("용접사", None, f"{stamp_of(s, welder.welder_seq) if welder else ''} 실적의 용접사")
    # 8. 용접사 등록·재직
    if welder is None or _n(welder.status, s) != "사용":
        line("용접사 등록", "WD_WELDER_NOT_REGISTERED", "등록된(사용) 용접사가 아닙니다(04-04).")
    elif not worker_active(worker, at.date(), session=s):
        line("용접사 등록", "WD_WELDER_INACTIVE", "재직·계약기간 안이 아닌 작업자입니다.")
    else:
        line("용접사 등록", None, f"스탬프 {welder.stamp_no}")
    check_qual = not tack or _env_bool("wd.tack_qual_check", True, s)
    qual = None
    wpq: WdWpq | None = None
    f_no = (layer.f_no if layer is not None and layer.f_no else None) or (combo.f_no if combo else None)
    # 9. 자격 상태
    if check_qual and welder is not None and process:
        qual = qs.qual_judge(welder.welder_seq, process, at.date(), session=s)
        if qual["state"] in ("유효", "만료임박"):
            line("자격", None, f"{proc_name} {qual['state']}(만료 {qual['expire_date']})")
        else:
            msg = {"만료": f"{proc_name} 연속성 만료({qual['expire_date']}, 마지막 사용 {qual['last_used_date']})",
                   "취소": f"{proc_name} 자격 취소"}.get(qual["state"], f"{proc_name} 자격 없음")
            line("자격", _qual_code(qual["state"]), msg)
        # 10. 자격 범위
        cond = {"thk_mm": j.thk_mm, "od_mm": j.od_mm, "position": position or None, "f_no": f_no, "backing": rev.backing if rev else None}
        wpqs = list(s.scalars(select(WdWpq).where(WdWpq.welder_seq == welder.welder_seq, WdWpq.process == process,
                                                  WdWpq.status == _c("4519", "유효", s), WdWpq.test_date <= at.date())
                              .order_by(WdWpq.test_date.desc(), WdWpq.wpq_seq.desc())))
        wpq = next((p for p in wpqs if qs.wpq_match(p, cond)["ok"]), None)
        if wpq is not None:
            line("자격 범위", None, f"{wpq.wpq_no}")
        else:
            fails = qs.wpq_match(wpqs[0], cond)["fails"] if wpqs else []
            line("자격 범위", "WD_QUAL_RANGE", " / ".join(f["message"] for f in fails) or "자격 범위를 덮는 유효 WPQ가 없습니다.")
    elif check_qual and welder is not None and layer is None:
        warns.append("WPS에 없는 층이라 자격을 판정하지 않음")  # 막힘은 아래 WPS 줄(WD_WPS_LAYER)
    elif not check_qual:
        warns.append("가용접 용접사 자격 검사를 하지 않음(설정 wd.tack_qual_check)")

    # 11~13. WPS 대조(7.2절) — 재료 분류는 12(불출 대조)에서 본다
    kname = _n(lk, s)
    pre_req = _env_bool("wd.preheat_required", True, s) and (kname in ("가용접", "루트") or first_repair_pass)
    int_req = _env_bool("wd.interpass_required", True, s) and kname in ("필러", "캡", "이면")
    preheat, interpass = _int(body.get("preheat_c"), "예열"), _int(body.get("interpass_c"), "층간")
    cond = {**joint_wps_cond(j, check_effective=_env_bool("wd.wps_rev_block", True, s)), "combo_seq": sc.combo_seq,
            "position": position or None, "layer_kind": lk, "process": process, "preheat_c": preheat, "preheat_required": pre_req,
            "interpass_c": interpass, "interpass_required": int_req}
    if not sc.rework:
        fu = passed_fitup(s, j.joint_seq, 0)
        cond["purge_ok"] = bool(fu.purge_ok) if fu is not None else (True if tack else None)
        if tack:
            cond["purge_ok"] = _truth(body.get("purge_ok")) if "purge_ok" in body else cond["purge_ok"]
    m = wps_match(sc.wps_rev_seq, cond, session=s)
    wps_fails = [f for f in m["fails"] if f["code"] not in ("WD_WPS_FILLER", "WD_PREHEAT_LOW", "WD_PREHEAT_MISSING", "WD_INTERPASS_HIGH",
                                                             "WD_INTERPASS_MISSING")]
    temp_fails = [f for f in m["fails"] if f["code"].startswith(("WD_PREHEAT", "WD_INTERPASS"))]
    if wps_fails:
        line("WPS", wps_fails[0]["code"], " / ".join(f["message"] for f in wps_fails))
    else:
        line("WPS", None, f"{_wps_label(s, sc.wps_rev_seq)} {kname} {proc_name or ''}".strip())
    # 12. 재료
    want = (layer.filler_class if layer is not None and layer.filler_class else None) or (combo.filler_class if combo else None)
    issue_seq = _issue_for(s, body, welder, at)
    confirm = None
    cons_issue = None
    if issue_seq is None:
        line("재료", "WD_CONS_NOT_ISSUED", "재료 Lot(불출된 용접재료)을 고르십시오.")
    else:
        r = cs.cons_pass_check(issue_seq or None, worker or 0, sc.wo["wo_seq"], want, now=at, session=s)
        if not r["ok"]:
            line("재료", r["code"], r["message"])
        else:
            cons_issue = s.get(WdConsIssue, issue_seq)
            line("재료", None, f"{_issue_label(s, cons_issue)}")
            if r["confirm"] and not _truth(body.get("confirm_other_wo")):
                confirm = {"kind": "other_wo", "message": "다른 작업지시로 불출된 재료입니다(같은 프로젝트·호기). 이 패스에 씁니까?"}
    # 13. 예열·층간
    if temp_fails:
        line("예열·층간", temp_fails[0]["code"], " / ".join(f["message"] for f in temp_fails))
    else:
        line("예열·층간", None, f"예열 {preheat if preheat is not None else '-'} · 층간 {interpass if interpass is not None else '-'}")
    # 14. 진행 중 패스(같은 이음, 같은 용접사)
    if welder is not None and not tack:
        opened = s.scalar(select(func.count()).select_from(WdWeldPass).join(WdWeld, WdWeld.weld_seq == WdWeldPass.weld_seq)
                          .where(WdWeld.joint_seq == j.joint_seq, WdWeldPass.welder_seq == welder.welder_seq,
                                 WdWeldPass.status == _c("4523", "진행", s)))
        if opened:
            line("진행 중 패스", "WD_PASS_OPEN", "이 이음에서 그 용접사의 진행 중 패스가 있습니다 — [패스 끝]을 먼저 하십시오.")
    # 온도계
    gblock, gmsg = gauge_check(s, body.get("gauge_no"), at)
    if gblock:
        line("온도계", "WD_GAUGE_INVALID", gmsg)
    elif gmsg:
        warns.append(gmsg)
    first = next((x for x in lines if not x["ok"]), None)
    return {"ok": first is None, "block_code": first["code"] if first else None, "message": first["message"] if first else "",
            "lines": lines, "warnings": warns, "confirm": confirm,
            "qual": ({"state": qual["state"], "expire_date": qual["expire_date"]} if qual else None),
            "data": {"layer": layer, "layer_kind": lk, "process": process, "welder": welder, "worker": worker, "wpq": wpq, "qual": qual,
                     "combo": combo, "position": position, "preheat": preheat, "interpass": interpass, "cons_issue": cons_issue,
                     "gauge_no": str(body.get("gauge_no") or "").strip() or None}}


def _wps_label(s: Session, wps_rev_seq: int | None) -> str:
    from .models import WdWps

    rev = s.get(WdWpsRev, wps_rev_seq) if wps_rev_seq else None
    w = s.get(WdWps, rev.wps_seq) if rev else None
    return f"{w.wps_no} Rev.{rev.rev_no}" if rev and w else ""


def _issue_label(s: Session, iss: WdConsIssue | None) -> str:
    if iss is None:
        return ""
    from ..mt.models import MtIdtag

    t, c = s.get(MtIdtag, iss.tag_seq), s.get(WdConsumable, iss.cons_seq)
    return f"{c.aws_class if c else ''} {t.tag_no if t else ''}".strip()


def notify_blocked(s: Session, sc: Scene, code: str, message: str, welder: WdWelder | None, a: Actor) -> bool:
    """`WD-WELD-BLOCKED`(반장, 용접관리), merge_key `JOINT:{이음번호}`(7.17절). 넣었으면 참."""
    if not code.startswith(NOTIFY_PREFIX):
        return False
    crew = a.crew_seq or sc.wo.get("crew_seq")
    rec: list[tuple[str, int]] = []
    leader = crew_leader(crew, session=s) if crew else None
    if leader and leader.get("user_seq"):
        rec.append(("U", leader["user_seq"]))
    rec += [("U", u) for u in _sy.group_members("WELDENG", sc.wo["plant_seq"], session=s) if ("U", u) not in rec]
    if not rec:
        return False
    stamp = welder.stamp_no if welder else ""
    at = now()
    try:
        nt_put("WD-WELD-BLOCKED", rec, {"plant_seq": sc.wo["plant_seq"], "ref_table": "wd_joint", "ref_seq": sc.joint.joint_seq,
                                        "sec_grade": "사내"},
               {"joint_no": sc.joint.joint_no, "stamp": stamp, "block_code": code, "message": message[:200]},
               f"WB:{sc.joint.joint_no}:{code}:{stamp}:{at:%Y%m%d%H%M}"[:100], merge_key=f"JOINT:{sc.joint.joint_no}"[:100], session=s)
    except LookupError:
        log.warning("WD-WELD-BLOCKED 규칙 없음")
        return False
    return True


def _raise_eval(s: Session, sc: Scene, ev: dict, a: Actor) -> None:
    if ev["ok"]:
        return
    if ev["block_code"] == "WD_GAUGE_INVALID":
        notify_gauge(s, sc, ev["data"]["gauge_no"], now(), a)
    notified = notify_blocked(s, sc, ev["block_code"], ev["message"], ev["data"]["welder"], a)
    raise WdBlocked(ev["block_code"], ev["message"], notified=notified, lines=ev["lines"], joint_no=sc.joint.joint_no)


def _need_confirm(kind: str, message: str, **extra: Any) -> Conflict:
    return Conflict(message, code="confirm_required", detail={"kind": kind, "message": message, **extra})


# ================================================================ 저장: 패스


def _ensure_weld(s: Session, sc: Scene, a: Actor, at: datetime) -> WdWeld:
    w = weld_of(s, sc.joint.joint_seq, sc.rev)
    if w is not None:
        return w
    w = WdWeld(joint_seq=sc.joint.joint_seq, repair_rev=sc.rev, wo_seq=sc.wo["wo_seq"], repair_seq=sc.repair.repair_seq if sc.repair else None,
               status=_c("4522", "진행", s), started_at=at, stamp_marked=False,
               first_result_seq=sc.result["result_seq"] if sc.result else None)
    s.add(w)
    s.flush()
    if sc.repair is not None:
        sc.repair.weld_seq = w.weld_seq
    hist(s, sc.joint, "용접시작", sc.joint.status, sc.joint.status, a, rev=sc.rev, result_seq=w.first_result_seq,
         ref_text=sc.wo.get("erp_wo_no") or "", detail=f"R{sc.rev} 용접 시작")
    return w


def _note(body: dict, data: dict) -> str | None:
    note = str(body.get("note") or "").strip()
    if data.get("gauge_no"):
        note = f"[온도계 {data['gauge_no']}] {note}".strip()
    return note[:200] or None


def _save_pass(s: Session, sc: Scene, ev: dict, body: dict, a: Actor, at: datetime, *, status: str, end_at: datetime | None) -> WdWeldPass:
    d = ev["data"]
    w = _ensure_weld(s, sc, a, at)
    nos = [p.pass_no for p in passes_of(s, w.weld_seq, live=False)]
    is_tack = _n(d["layer_kind"], s) == "가용접"
    pass_no = (max(nos) + 1) if nos else (0 if is_tack else 1)
    qual = d["qual"] or {}
    p = WdWeldPass(weld_seq=w.weld_seq, pass_no=pass_no, layer_kind=d["layer_kind"], welder_seq=d["welder"].welder_seq,
                   process=d["process"], wps_rev_seq=sc.wps_rev_seq, combo_seq=sc.combo_seq or 0,
                   layer_seq=d["layer"].layer_seq if d["layer"] is not None else 0,
                   cons_issue_seq=d["cons_issue"].issue_seq if d["cons_issue"] is not None else None,
                   tag_seq=d["cons_issue"].tag_seq if d["cons_issue"] is not None else None,
                   filler_dia_mm=_dia(body, d["layer"]),
                   position=d["position"] or sc.joint.weld_position, preheat_c=d["preheat"], interpass_c=d["interpass"],
                   amp=_dec(body.get("amp"), "전류"), volt=_dec(body.get("volt"), "전압"), result_seq=sc.result["result_seq"],
                   start_at=at, end_at=end_at, status=_c("4523", status, s),
                   qual_state_at_save=_c("4503", qual.get("state") or "유효", s), qual_expire_at_save=qual.get("expire_date"),
                   wpq_seq=d["wpq"].wpq_seq if d["wpq"] is not None else (qual.get("gov_wpq_seq") or 0),
                   recorded_by=a.worker_seq or 0, term_seq=a.term_seq, note=_note(body, d))
    s.add(p)
    s.flush()
    try:
        qs.continuity_touch(d["worker"], d["process"], at, joint_no=sc.joint.joint_no, wo_no=sc.wo.get("erp_wo_no"),
                            user_seq=a.user_seq(s), session=s)
    except Exception:  # noqa: BLE001 — 사용일 갱신 실패가 기록을 막지 않게 하되 남긴다
        log.exception("연속성 갱신 실패(pass %s)", p.pass_seq)
        raise
    # 보수 첫 기록: 이음 `보수`, 보수 `보수중`(7.11절)
    if sc.repair is not None and _n(sc.repair.status, s) == "대기":
        sc.repair.status = _c("4510", "보수중", s)
    if sc.repair is not None and _n(sc.joint.status, s) == "불합격":
        frm = sc.joint.status
        sc.joint.status = _c("4504", "보수", s)
        hist(s, sc.joint, "보수시작", frm, sc.joint.status, a, rev=sc.rev, result_seq=p.result_seq, ref_text=sc.repair.ncr_no or "")
    s.flush()
    return p


def _dia(body: dict, layer: WdWpsLayer | None) -> Decimal | None:
    """지름: 입력값, 없으면 층의 값(`2.4`·`2.4~3.2`의 앞)."""
    if body.get("filler_dia_mm") not in (None, ""):
        return _dec(body.get("filler_dia_mm"), "지름")
    try:
        return Decimal(str(layer.filler_dia_text or "").split("~")[0].strip()) if layer is not None else None
    except (InvalidOperation, ValueError):
        return None


def pass_check(wo_seq: int, joint_seq: int, body: dict, a: Actor, *, session: Session | None = None) -> dict:
    """P04-03 저장 전 검사(`POST passes/check`). 1~6에서 막히면 `{ok: False, block_code, message, lines: [], stage: "common"}`. 아무것도 쓰지 않는다."""
    s = _s(session)
    try:
        sc = scene(s, wo_seq, joint_seq, a, "pass")
        _fitup_gate(s, sc)
    except (WdBlocked, Conflict) as e:
        return {"ok": False, "block_code": e.code, "message": e.message, "lines": [], "warnings": [], "confirm": None, "stage": "common"}
    ev = evaluate_pass(s, sc, body, a)
    return {k: v for k, v in ev.items() if k != "data"} | {"stage": "pass", "joint_no": sc.joint.joint_no, "repair_rev": sc.rev,
                                                            "process": _n(ev["data"]["process"], s),
                                                            "wpq_no": ev["data"]["wpq"].wpq_no if ev["data"]["wpq"] else None}


def _fitup_gate(s: Session, sc: Scene) -> None:
    """7.9절 6: 합격 취부(`wd.fitup_required`). 보수 차수는 결함 제거 확인으로 대신한다."""
    if sc.rework or not _env_bool("wd.fitup_required", True, s):
        return
    if passed_fitup(s, sc.joint.joint_seq, 0) is None:
        raise block("WD_FITUP_MISSING", f"{sc.joint.joint_no}에 합격 취부 기록이 없습니다 — [취부]를 먼저 하십시오.")


def pass_start(wo_seq: int, joint_seq: int, body: dict, a: Actor, *, session: Session | None = None) -> dict:
    """[패스 시작](7.9절, 5.3절): 검사 통과 뒤 상태 `진행`, 시작 = 지금. 연속성 기록·자격 판정을 같은 트랜잭션에서 갱신한다."""
    s = _s(session)
    at = now()
    sc = scene(s, wo_seq, joint_seq, a, "pass")
    _fitup_gate(s, sc)
    ev = evaluate_pass(s, sc, body, a, at=at)
    _raise_eval(s, sc, ev, a)
    if ev["confirm"]:
        raise _need_confirm(ev["confirm"]["kind"], ev["confirm"]["message"])
    p = _save_pass(s, sc, ev, body, a, at, status="진행", end_at=None)
    return {"pass_seq": p.pass_seq, "weld_seq": p.weld_seq, "pass_no": p.pass_no, "joint_no": sc.joint.joint_no, "repair_rev": sc.rev,
            "status_name": "진행", "qual": ev["qual"], "wpq_no": ev["data"]["wpq"].wpq_no if ev["data"]["wpq"] else None,
            "lines": ev["lines"], "warnings": ev["warnings"]}


def _pass_scope(s: Session, pass_seq: int, a: Actor) -> tuple[WdWeldPass, WdWeld, WdJoint]:
    p = s.get(WdWeldPass, int(pass_seq))
    if p is None:
        raise NotFound("패스가 없습니다.")
    w = s.get(WdWeld, p.weld_seq)
    j = s.get(WdJoint, w.joint_seq)
    if a.plant_seq is not None and j.plant_seq != a.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    r = s.get(PpResult, p.result_seq)
    if a.src == "POP" and a.crew_seq is not None and r is not None and r.crew_seq != a.crew_seq:
        raise Forbidden("이 단말의 작업반 기록이 아닙니다.")
    return p, w, j


def pass_end(pass_seq: int, a: Actor, *, session: Session | None = None) -> dict:
    """[패스 끝]: 진행 중 패스의 끝 = 지금, 상태 `완료`. 그 실적이 열려 있어야 한다(닫혔으면 `on_close`가 이미 닫았다)."""
    s = _s(session)
    p, w, j = _pass_scope(s, pass_seq, a)
    if _n(p.status, s) != "진행":
        raise Conflict(f"진행 중 패스가 아닙니다({_n(p.status, s)}).", code="bad_status", detail={})
    r = s.get(PpResult, p.result_seq)
    if r is None or _n(r.status, s) != "작업중":
        raise Conflict("패스를 시작한 실적이 이미 종료되었습니다.", code="not_open", detail={})
    p.end_at, p.status = max(now(), p.start_at), _c("4523", "완료", s)
    s.flush()
    return {"pass_seq": p.pass_seq, "status_name": "완료", "end_at": p.end_at, "joint_no": j.joint_no}


def pass_cancel_pop(pass_seq: int, a: Actor, *, session: Session | None = None) -> dict:
    """P04-03 [취소]: 진행 중 패스를 지운다(행은 `취소`로 남김). 시작 뒤 10분 안이고 같은 사람(기록한 사람이나 그 용접사)일 때만."""
    s = _s(session)
    p, w, j = _pass_scope(s, pass_seq, a)
    if _n(p.status, s) != "진행":
        raise Conflict("진행 중 패스만 취소합니다(끝난 패스는 04-12에서 사유와 함께 취소).", code="bad_status", detail={})
    welder = s.get(WdWelder, p.welder_seq)
    if a.worker_seq not in (p.recorded_by, welder.worker_seq if welder else None):
        raise Forbidden("패스를 기록한 사람만 취소할 수 있습니다.", code="forbidden")
    if now() > p.start_at + timedelta(minutes=CANCEL_MIN):
        raise Conflict(f"시작 뒤 {CANCEL_MIN}분이 지났습니다 — 용접관리에 04-12 [패스 취소]를 요청하십시오.", code="time_over", detail={})
    _cancel_pass_rows(s, p, w, j, "POP 취소", a)
    return {"pass_seq": p.pass_seq, "status_name": "취소"}


def _cancel_pass_rows(s: Session, p: WdWeldPass, w: WdWeld, j: WdJoint, reason: str, a: Actor) -> None:
    p.status = _c("4523", "취소", s)
    s.flush()
    welder = s.get(WdWelder, p.welder_seq)
    if welder is not None:
        qs.continuity_untouch(welder.worker_seq, p.process, p.start_at, joint_no=j.joint_no, user_seq=a.user_seq(s), session=s)
    s.add(WdWeldEdit(table_name="wd_weld_pass", row_seq=p.pass_seq, action="취소", changes=json.dumps([{"item": "status", "before": "진행/완료", "after": "취소"}],
                                                                                                     ensure_ascii=False),
                     reason=reason[:200], by_user=a.user_seq(s), by_worker=a.worker_seq, at=now()))
    hist(s, j, "정정", j.status, j.status, a, rev=w.repair_rev, result_seq=p.result_seq, detail=f"패스 {p.pass_no} 취소: {reason}")


# ================================================================ 저장: 취부 (P04-02)


def resolve_base(s: Session, spec: Any, plant_seq: int) -> dict | None:
    """모재 하나: `{kind(피스·식별표·생산Lot), seq, no}` 또는 QR 글(`code`) → `{kind, kind_cd, seq, no, heat, item_seq, p_no, input_wo_seq, src}`."""
    from ..mt import services as mt_s
    from ..mt.models import MtProdLot

    if spec in (None, "", {}):
        return None
    if isinstance(spec, str):
        spec = {"code": spec}
    kind = spec.get("kind")
    seq, no = spec.get("seq"), spec.get("no") or spec.get("code")
    if not kind and no:
        r = mt_s.mt_scan_resolve(str(no), session=s)
        if r is None:
            raise Invalid(f"모재를 찾을 수 없습니다: {no}", code="bad_value")
        kind, seq = r["kind"], r["seq"]
    kind = {"piece": "피스", "tag": "식별표", "prod_lot": "생산Lot"}.get(kind, kind)
    if kind == "피스":
        p = mt_s.mt_piece_get(int(seq) if seq else str(no), session=s)
        if p is None:
            raise Invalid("없는 피스입니다.", code="bad_value")
        out = {"seq": p["piece_seq"], "no": p["piece_no"], "heat": p.get("heat_no"), "item_seq": p["item_seq"],
               "input_wo_seq": (p.get("input") or {}).get("wo_seq"), "src": {"piece_seq": p["piece_seq"]}, "plant_seq": p.get("plant_seq")}
    elif kind == "식별표":
        t = mt_s.mt_tag_get(int(seq) if seq else str(no), session=s)
        if t is None:
            raise Invalid("없는 식별표입니다.", code="bad_value")
        out = {"seq": t["tag_seq"], "no": t["tag_no"], "heat": t.get("heat_no"), "item_seq": t["item_seq"], "input_wo_seq": None,
               "src": {"tag_seq": t["tag_seq"]}, "remain_qty": t.get("remain_qty"), "plant_seq": t.get("plant_seq")}
    elif kind == "생산Lot":
        lot = s.get(MtProdLot, int(seq)) if seq else s.scalars(select(MtProdLot).where(MtProdLot.lot_no == str(no))).first()
        if lot is None:
            raise Invalid("없는 생산 Lot입니다.", code="bad_value")
        out = {"seq": lot.prod_lot_seq, "no": lot.lot_no, "heat": None, "item_seq": lot.item_seq, "input_wo_seq": None,
               "src": {"prod_lot_seq": lot.prod_lot_seq}, "plant_seq": lot.plant_seq}
    else:
        raise Invalid(f"모재 구분은 피스·식별표·생산Lot입니다: {kind}", code="bad_value")
    if out.get("plant_seq") not in (None, plant_seq):
        raise Invalid("다른 공장의 자재입니다.", code="bad_value")
    item = s.get(MdItem, out["item_seq"]) if out["item_seq"] else None
    pm = pno_of(item.material if item else None, session=s)
    out.update(kind=kind, kind_cd=_c("3515", kind, s), p_no=pm["p_no"] if pm else None, material=item.material if item else None)
    return out


def base_inputted(s: Session, base: dict, wo_seq: int) -> bool:
    """7.9절 15: 모재가 이 작업지시에 투입됐는가. 피스는 `mt_piece_get`의 투입 작업지시, 식별표·생산 Lot은 `mt_lineage_input`."""
    from ..mt import services as mt_s

    if base["kind"] == "피스":
        return base.get("input_wo_seq") == wo_seq
    try:
        rows = mt_s.mt_lineage_input(wo_seq, session=s)
    except NotImplementedError:
        return False
    key = "tag_no" if base["kind"] == "식별표" else "prod_lot_no"
    return any(r.get(key) == base["no"] and r.get("status_name") != "취소" for r in rows)


def fitup_save(wo_seq: int, joint_seq: int, body: dict, a: Actor, *, session: Session | None = None) -> dict:
    """P04-02 취부 저장(7.9절, 5.2절). 순서: 1~4 → (가용접) 7~10·13 → 11(P번호·퍼지) → 15(모재 투입) → 저장.

    `body`: `{gap_mm★, hilo_mm★, bevel_deg?, clean_ok?, purge_ok?, judge★(합격·불합격), note?, gauge_no?, base_a?, base_b?(각 {kind, seq|no} 또는 QR 글),
    confirm_input?(모재 투입 확인), base_a_qty?·base_b_qty?(식별표 투입 수량, 없으면 남은 수량), tack?{welder_worker_seq|emp_no, cons_issue_seq|tag_no,
    preheat_c, position, amp, volt, gauge_no, confirm_other_wo}}`.
    """
    from ..mt import services as mt_s

    s = _s(session)
    at = now()
    sc = scene(s, wo_seq, joint_seq, a, "fitup")
    j = sc.joint
    gap, hilo = _dec(body.get("gap_mm"), "루트 간격", required=True), _dec(body.get("hilo_mm"), "단차", required=True)
    bevel = _dec(body.get("bevel_deg"), "개선 각도")
    judge = _code_of("6034", body.get("judge"), s, "판정")
    prev_ok = passed_fitup(s, j.joint_seq, 0)
    w0 = weld_of(s, j.joint_seq, 0)
    if prev_ok is not None and w0 is not None and passes_of(s, w0.weld_seq):
        raise block("WD_JOINT_STATE", "패스가 있는 이음은 재취부할 수 없습니다(5.2절 ④).")
    # 모재(A·B)
    bases = {}
    for side in ("a", "b"):
        spec = body.get(f"base_{side}")
        if spec not in (None, "", {}):
            bases[side] = resolve_base(s, spec, j.plant_seq)
        elif getattr(j, f"base_{side}_seq") is not None:
            kind = _n(getattr(j, f"base_{side}_kind"), s)
            bases[side] = resolve_base(s, {"kind": kind, "seq": getattr(j, f"base_{side}_seq")}, j.plant_seq)
        else:
            raise Invalid(f"모재 {side.upper()}를 읽으십시오(QR).", code=f"need_base_{side}")
    # 가용접(7~10·13)
    tack = body.get("tack") if isinstance(body.get("tack"), dict) else None
    ev = None
    if tack:
        tack_body = {**tack, "layer_kind": "가용접"}
        ev = evaluate_pass(s, sc, {**tack_body, "purge_ok": body.get("purge_ok")}, a, tack=True, at=at)
        _raise_eval(s, sc, ev, a)
        if ev["confirm"]:
            raise _need_confirm(ev["confirm"]["kind"], ev["confirm"]["message"])
    # 11. P번호·퍼지(7.2절)
    cond = {"base_a_p_no": bases["a"]["p_no"], "base_b_p_no": bases["b"]["p_no"], "combo_seq": j.combo_seq, "purge_ok": _truth(body.get("purge_ok"))}
    m = wps_match(j.wps_rev_seq, cond, session=s)
    fails = [f for f in m["fails"] if f["code"] in ("WD_WPS_PNO", "WD_WPS_COMBO", "WD_PURGE_NOT_READY")]
    if any(not bases[x]["p_no"] for x in ("a", "b")):
        fails.insert(0, {"code": "WD_WPS_PNO", "message": "모재 재질의 P번호 대응이 없습니다(04-17)."})
    if fails:
        notified = notify_blocked(s, sc, fails[0]["code"], fails[0]["message"], None, a)
        raise WdBlocked(fails[0]["code"], " / ".join(f["message"] for f in fails), notified=notified, joint_no=j.joint_no)
    gblock, gmsg = gauge_check(s, body.get("gauge_no"), at)
    if gblock:
        notify_gauge(s, sc, body.get("gauge_no"), at, a)
        raise block("WD_GAUGE_INVALID", gmsg)
    warnings = list(sc.warnings) + ([gmsg] if gmsg else []) + (ev["warnings"] if ev else [])
    # 15. 모재 투입(03 mt_input_add) — 확인 창 뒤 같은 트랜잭션
    need_input = [b for b in (bases["a"], bases["b"]) if not base_inputted(s, b, sc.wo["wo_seq"])]
    seen: set[tuple[str, int]] = set()
    need_input = [b for b in need_input if not ((b["kind"], b["seq"]) in seen or seen.add((b["kind"], b["seq"])))]
    if need_input and not _truth(body.get("confirm_input")):
        nos = ", ".join(b["no"] for b in need_input)
        raise _need_confirm("base_input", f"{nos}를 이 작업지시에 투입합니다", bases=[{"kind": b["kind"], "no": b["no"]} for b in need_input])
    inputs = []
    for side, b in bases.items():
        if b not in need_input:
            continue
        qty = body.get(f"base_{side}_qty") if b["kind"] == "식별표" else None
        if b["kind"] == "식별표" and qty in (None, ""):
            qty = b.get("remain_qty")
        try:
            inputs.append(mt_s.mt_input_add(sc.result["result_seq"], b["src"], qty,
                                            {"worker_seq": a.worker_seq, "term_seq": a.term_seq, "confirm_other_wo": _truth(body.get("confirm_other_wo"))},
                                            session=s))
        except mt_s.MtReject as e:
            raise WdBlocked("WD_BASE_INPUT_REJECTED", f"{b['no']} 투입 거절(03): {e.message or e.code}", mt_code=e.code,
                            mt_detail=dict(e.detail or {})) from None
        need_input = [x for x in need_input if x is not b]
    # 저장
    for side, b in bases.items():
        setattr(j, f"base_{side}_kind", b["kind_cd"])
        setattr(j, f"base_{side}_seq", b["seq"])
        setattr(j, f"base_{side}_no", b["no"])
        setattr(j, f"base_{side}_heat", b["heat"])
        setattr(j, f"base_{side}_p_no", b["p_no"])
    if j.combo_seq is None and m.get("combo_seq"):
        j.combo_seq = m["combo_seq"]
    f = WdFitup(joint_seq=j.joint_seq, repair_rev=0, result_seq=sc.result["result_seq"], gap_mm=gap, hilo_mm=hilo, bevel_deg=bevel,
                clean_ok=_truth(body.get("clean_ok")), purge_ok=_truth(body.get("purge_ok")) if "purge_ok" in body else None, judge=judge,
                is_refit=prev_ok is not None, measured_by=a.worker_seq or 0, at=at, term_seq=a.term_seq or 0,
                note=_note(body, {"gauge_no": str(body.get("gauge_no") or "").strip() or None}) or "")
    s.add(f)
    s.flush()
    tack_pass = None
    if tack and ev is not None:
        tack_pass = _save_pass(s, sc, ev, {**tack}, a, at, status="완료", end_at=at)
        f.tack_pass_seq = tack_pass.pass_seq
    frm = j.status
    if _n(judge, s) == "합격":
        if _n(j.status, s) == "미착수":
            j.status = _c("4504", "취부", s)
        j.fitup_at = at
        hist(s, j, "취부", frm, j.status, a, rev=0, result_seq=f.result_seq, detail="재취부" if f.is_refit else "취부 합격")
    else:
        hist(s, j, "취부", frm, j.status, a, rev=0, result_seq=f.result_seq, detail="취부 불합격 — 다시 맞춘 뒤 새 취부 기록")
    s.flush()
    return {"fitup_seq": f.fitup_seq, "joint_no": j.joint_no, "judge_name": _n(judge, s), "is_refit": f.is_refit,
            "joint_status_name": _n(j.status, s), "tack_pass_seq": tack_pass.pass_seq if tack_pass else None, "input_seqs": inputs,
            "warnings": warnings}


# ================================================================ 저장: 용접 완료 (P04-04)


def apply_complete(s: Session, j: WdJoint, w: WdWeld, rep: WdRepair | None, a: Actor | None, at: datetime, result_seq: int | None) -> dict:
    """용접 기록을 `완료`로 두고 이음 상태를 7.10절대로 바꾼다. 보수면 보수 `용접완료`, PWHT가 반영돼 있었으면 풀고 다시 요구(7.11절)."""
    w.status, w.done_at, w.done_by, w.done_result_seq = _c("4522", "완료", s), at, a.worker_seq if a else None, result_seq
    frm = j.status
    j.status = status_after_weld(s, j, w.repair_rev)
    j.welded_at = at
    pwht_reset = False
    if rep is not None:
        rep.status = _c("4510", "용접완료", s)
        rep.weld_seq = w.weld_seq
        if j.pwht_done_at is not None or j.pwht_charge_seq is not None:
            old = j.pwht_charge_seq
            j.pwht_done_at, j.pwht_charge_seq = None, None
            rep.pwht_reset = True
            pwht_reset = True
            hist(s, j, "PWHT해제", j.status, j.status, a, rev=w.repair_rev, result_seq=result_seq, ref_text=_charge_no(s, old),
                 detail="PWHT 뒤 보수 — PWHT 다시 요구")
        hist(s, j, "보수완료", frm, j.status, a, rev=w.repair_rev, result_seq=result_seq, ref_text=rep.ncr_no or "")
    else:
        hist(s, j, "용접완료", frm, j.status, a, rev=w.repair_rev, result_seq=result_seq)
    s.flush()
    return {"joint_status": j.status, "joint_status_name": _n(j.status, s), "pwht_reset": pwht_reset}


def undo_complete(s: Session, j: WdJoint, w: WdWeld, a: Actor | None, reason: str) -> None:
    """완료를 되돌린다(7.15절 패스 취소·육안 판정 정정): 용접 기록 `진행`, 이음 `취부`(R0)·`보수`(보수), 보수 `보수중`."""
    w.status, w.done_at, w.done_by, w.done_result_seq = _c("4522", "진행", s), None, None, None
    frm = j.status
    rep = s.get(WdRepair, w.repair_seq) if w.repair_seq else None
    j.status = _c("4504", "보수" if rep is not None else "취부", s)
    j.welded_at = None
    if rep is not None:
        rep.status = _c("4510", "보수중", s)
    hist(s, j, "정정", frm, j.status, a, rev=w.repair_rev, detail=f"용접 완료 되돌림: {reason}")
    s.flush()


def _charge_no(s: Session, charge_seq: int | None) -> str:
    if not charge_seq:
        return ""
    from ..ht.models import HtCharge

    c = s.get(HtCharge, charge_seq)
    return c.charge_no if c else ""


def weld_complete(weld_seq: int | None, wo_seq: int, body: dict, a: Actor, *, joint_seq: int | None = None,
                  session: Session | None = None) -> dict:
    """P04-04 용접 완료(5.4절). `body`: `{vt_judge★, vt_checks?[항목], stamp_marked?, vt_note?, files?[{name, data_b64}], confirm_no_cap?}`.

    ① 진행 중 패스가 있으면 `WD_PASS_OPEN` ② 캡 층 패스가 없으면 확인 창(`confirm_required` kind `no_cap`) ③ 육안 불합격은 기록만 ④ 합격이면 7.10절."""
    s = _s(session)
    at = now()
    w = s.get(WdWeld, int(weld_seq)) if weld_seq not in (None, "") else None
    jseq = w.joint_seq if w is not None else joint_seq
    sc = scene(s, wo_seq, jseq, a, "complete")
    if w is None:
        w = weld_of(s, sc.joint.joint_seq, sc.rev)
    if w is None or w.joint_seq != sc.joint.joint_seq or w.repair_rev != sc.rev or _n(w.status, s) == "취소":
        raise block("WD_NO_PASS", "이 차수의 패스 기록이 없습니다.")
    ps = passes_of(s, w.weld_seq)
    if not ps:
        raise block("WD_NO_PASS", "이 차수의 패스 기록이 없습니다.")
    if any(_n(p.status, s) == "진행" for p in ps):
        raise block("WD_PASS_OPEN", "진행 중 패스가 있습니다 — [패스 끝]을 먼저 하십시오.")
    judge = _code_of("6034", body.get("vt_judge"), s, "육안 판정")
    if not any(_n(p.layer_kind, s) == "캡" for p in ps) and _n(judge, s) == "합격" and not _truth(body.get("confirm_no_cap")):
        raise _need_confirm("no_cap", "캡 층 패스가 없습니다. 용접 완료로 저장합니까?")
    checks = body.get("vt_checks")
    if isinstance(checks, (list, tuple)):
        checks = ",".join(str(x) for x in checks)
    w.vt_judge, w.vt_checks = judge, (str(checks or "")[:100] or None)
    w.stamp_marked = _truth(body.get("stamp_marked"))
    w.vt_note = (str(body.get("vt_note") or "").strip()[:200]) or None
    if body.get("files"):
        w.vt_attach_group_seq = put_photos(s, w.vt_attach_group_seq, body["files"], "wd_weld", w.weld_seq)
    out = {"weld_seq": w.weld_seq, "joint_no": sc.joint.joint_no, "repair_rev": sc.rev, "vt_judge_name": _n(judge, s), "warnings": list(sc.warnings)}
    if _n(judge, s) != "합격":
        hist(s, sc.joint, "정정", sc.joint.status, sc.joint.status, a, rev=sc.rev, result_seq=sc.result["result_seq"],
             detail="육안 자주검사 불합격 — 손질 뒤 다시")
        s.flush()
        return {**out, "completed": False, "joint_status_name": _n(sc.joint.status, s), "nde": []}
    res = apply_complete(s, sc.joint, w, sc.repair, a, at, sc.result["result_seq"])
    remain = [{"insp_item_cd": _insp_cd(s, n.insp_item_seq), "extent_pct": n.extent_pct, "stage_name": _n(n.stage, s),
               "req_status_name": _n(n.req_status, s)} for n in nde_rows(s, sc.joint.joint_seq, sc.rev)
              if _n(n.req_status, s) in ("대기", "보류")]
    return {**out, "completed": True, **res, "nde": remain, "pwht_req": sc.joint.pwht_req}


def put_photos(s: Session, group: int | None, files: list, table: str, seq: int) -> int:
    """사진(01 `attach_put`, 출처 `POP촬영`). `files` = `[{name, data_b64}]`."""
    import base64

    from ..sy import attach_services as att

    items = []
    for f in files or []:
        try:
            items.append((str(f.get("name") or "photo.jpg"), base64.b64decode(f.get("data_b64") or "")))
        except Exception:  # noqa: BLE001
            raise Invalid("사진 파일을 읽을 수 없습니다.", code="bad_value") from None
    if not items:
        return group
    return att.attach_put(group, items, "사내", "자사", OWNER_DOC, table, seq, "POP촬영", session=s)[0]


def _insp_cd(s: Session, insp_item_seq: int | None) -> str | None:
    it = s.get(MdInspItem, insp_item_seq) if insp_item_seq else None
    return it.insp_item_cd if it else None


# ================================================================ 7.12절 wo_weld_done


def wo_weld_done_impl(wo_seq: int, *, session: Session | None = None) -> dict:
    s = _s(session)
    wo = wo_get(wo_seq, session=s)
    if wo is None:
        return {"done": False, "welded": 0, "total": 0, "pending_joints": [], "message": "작업지시 없음"}
    rework = wo.get("work_kind_name") == "재작업"
    if not rework:
        mp = s.scalars(select(WdWeldmap).where(WdWeldmap.wo_seq == wo["wo_seq"])).first()
        if mp is not None and mp.status != _c("4520", "확정", s):
            return {"done": False, "welded": 0, "total": mp.joint_cnt or 0, "pending_joints": [], "message": "이음 일람표 확정 전"}
    targets = wo_targets(s, wo)
    if not targets:
        ok = _env_bool("wd.done_without_joints", False, s)
        return {"done": ok, "welded": 0, "total": 0, "pending_joints": [],
                "message": "이음 없음 — 공정완료 허락(설정)" if ok else "이음 일람표 없음 — 용접관리에 등록 요청"}
    welded, pending = 0, []
    open_cd = _c("4523", "진행", s)
    for j, rep, rev in targets:
        w = weld_of(s, j.joint_seq, rev)
        done = w is not None and _n(w.status, s) == "완료"
        if done and s.scalar(select(func.count()).select_from(WdWeldPass).where(WdWeldPass.weld_seq == w.weld_seq, WdWeldPass.status == open_cd)):
            done = False
        if done:
            welded += 1
        else:
            pending.append(f"{j.joint_no}(R{rev})" if rework else j.joint_no)
    total = len(targets)
    shown = pending[:PENDING_SHOW] + ([f"외 {len(pending) - PENDING_SHOW}개"] if len(pending) > PENDING_SHOW else [])
    if not pending:
        msg = f"{'보수 ' if rework else ''}이음 {total}개 용접 완료"
    else:
        msg = f"{'보수 용접' if rework else '용접'} 안 된 이음 {len(pending)}개: " + ", ".join(shown[:5]) + (" …" if len(shown) > 5 else "")
    return {"done": not pending, "welded": welded, "total": total, "pending_joints": shown, "message": msg}


# ================================================================ 7.13절 패널 WD_WELD


def _ctx_result_seq(ctx: dict) -> int | None:
    r = ctx.get("result")
    return r.get("result_seq") if isinstance(r, dict) else None


def selected_joint(s: Session, ctx: dict, targets: list[tuple[WdJoint, WdRepair | None, int]]) -> tuple[WdJoint, int] | None:
    """고른 이음(정함): 화면이 준 `ctx["joint_seq"]`(또는 `ctx["selection"]["joint_seq"]`), 없으면 이 실적(없으면 이 단말)이 마지막으로 기록한 이음."""
    by_seq = {j.joint_seq: (j, rev) for j, _r, rev in targets}
    sel = ctx.get("selection")
    want = ctx.get("joint_seq") or (sel.get("joint_seq") if isinstance(sel, dict) else None)
    if want and int(want) in by_seq:
        return by_seq[int(want)]
    if not by_seq:
        return None
    rs = _ctx_result_seq(ctx)
    q = (select(WdWeld.joint_seq).join(WdWeldPass, WdWeldPass.weld_seq == WdWeld.weld_seq)
         .where(WdWeld.joint_seq.in_(list(by_seq)), WdWeldPass.status != _c("4523", "취소", s)))
    q = q.where(WdWeldPass.result_seq == rs) if rs else q.where(WdWeldPass.term_seq == ctx.get("term_seq"))
    last = s.scalars(q.order_by(WdWeldPass.pass_seq.desc())).first()
    if last is None:
        fq = select(WdFitup.joint_seq).where(WdFitup.joint_seq.in_(list(by_seq)))
        fq = fq.where(WdFitup.result_seq == rs) if rs else fq.where(WdFitup.term_seq == ctx.get("term_seq"))
        last = s.scalars(fq.order_by(WdFitup.fitup_seq.desc())).first()
    return by_seq.get(last) if last else None


def selection_of(s: Session, j: WdJoint, rev: int) -> dict:
    """`selection`: `targets[]` = [{target_kind "이음", joint_seq, target_no, defect_rev, qty, stamps[]}](05 `ncr_create`의 대상 모양),
    `insp_seq` = 그 차수의 불합격 검사(없으면 최근 검사, 없으면 None)."""
    w = weld_of(s, j.joint_seq, rev)
    stamps: list[str] = []
    if w is not None:
        for p in reversed(passes_of(s, w.weld_seq)):
            st = stamp_of(s, p.welder_seq)
            if st and st not in stamps:
                stamps.append(st)
    rows = [n for n in nde_rows(s, j.joint_seq, rev) if n.insp_seq]
    bad = [n for n in rows if _n(n.req_status, s) == "불합격"]
    pick = (bad or sorted(rows, key=lambda n: (n.judged_at or datetime.min, n.nde_seq)))
    insp = pick[-1].insp_seq if pick else None
    return {"targets": [{"target_kind": "이음", "joint_seq": j.joint_seq, "target_no": j.joint_no, "defect_rev": rev, "qty": 1, "stamps": stamps}],
            "insp_seq": insp}


def panel_state(ctx: dict, *, session: Session | None = None) -> dict:
    """7.13절 `state(ctx)`. 틀이 열린 실적·정지·시작 불가로 `can_save`를 덮는다(03 5.2절)."""
    s = _s(session)
    wo = ctx.get("wo") or {}
    if not wo.get("wo_seq"):
        return {"can_save": False, "can_proc_done": False, "block_codes": ["WD_NO_JOINTS"], "messages": ["작업지시가 없습니다."], "progress": None,
                "pending_input": False, "selection": None}
    targets = wo_targets(s, wo)
    codes, msgs = [], []
    rework = wo.get("work_kind_name") == "재작업"
    maps = {j.map_seq for j, _r, _v in targets}
    if not rework:
        mp = s.scalars(select(WdWeldmap).where(WdWeldmap.wo_seq == wo["wo_seq"])).first()
        maps = {mp.map_seq} if mp else set()
    confirmed = bool(maps) and all((m := s.get(WdWeldmap, x)) is not None and m.status == _c("4520", "확정", s) for x in maps)
    if not confirmed:
        codes.append("WD_WELDMAP_NOT_CONFIRMED")
        msgs.append("이음 일람표 확정 전" if maps else "이음 일람표 없음 — 용접관리에 등록 요청")
    elif not targets:
        codes.append("WD_NO_JOINTS")
        msgs.append("대상 이음이 없습니다.")
    done = wo_weld_done_impl(wo["wo_seq"], session=s)
    if not done["done"]:
        codes.append("WD_NOT_DONE")
        if done["message"] not in msgs:
            msgs.append(done["message"])
    rs = _ctx_result_seq(ctx)
    pending = bool(rs and s.scalar(select(func.count()).select_from(WdWeldPass).where(WdWeldPass.result_seq == rs,
                                                                                    WdWeldPass.status == _c("4523", "진행", s))))
    sel = selected_joint(s, ctx, targets)
    return {"can_save": confirmed and bool(targets), "can_proc_done": done["done"], "block_codes": codes, "messages": msgs,
            "progress": {"done": done["welded"], "total": done["total"], "label": "보수 이음" if rework else "이음"},
            "pending_input": pending, "selection": selection_of(s, *sel) if sel else None, "weld_done": done}


def panel_on_close(ctx: dict, *, session: Session | None = None) -> dict | None:
    """7.13절 `on_close(ctx)`: 이 실적의 `진행` 패스를 종료 시각으로 닫는다. 정상 종료 `완료`, 자동·강제 종료 `미완`. 막지 않는다."""
    s = _s(session)
    rs = _ctx_result_seq(ctx)
    if not rs:
        return None
    r = s.get(PpResult, rs)
    end = (r.end_at if r is not None and r.end_at else None) or now()
    kind = ctx.get("close_kind") or ("정상" if ctx.get("worker_seq") else "자동종료")
    status = "완료" if kind == "정상" else "미완"
    opened = list(s.scalars(select(WdWeldPass).where(WdWeldPass.result_seq == rs, WdWeldPass.status == _c("4523", "진행", s))))
    for p in opened:
        p.end_at, p.status = max(end, p.start_at), _c("4523", status, s)
    s.flush()
    if not opened:
        return None
    if status == "완료":
        return {"block": False, "messages": [f"패스 끝을 실적 종료 시각으로 닫음 {len(opened)}개"]}
    return {"block": False, "messages": [f"진행 중 패스 {len(opened)}개를 미완으로 닫음({kind})"]}


def panel_linked_count(result_seq: int, *, session: Session | None = None) -> int:
    """7.13절 `linked_count`: 그 실적의 취부 + 취소 아닌 패스 + 완료(`done_result_seq`) + 결함 제거 확인(`exc_result_seq`)."""
    s = _s(session)

    def cnt(q) -> int:
        return int(s.scalar(q) or 0)

    return (cnt(select(func.count()).select_from(WdFitup).where(WdFitup.result_seq == result_seq))
            + cnt(select(func.count()).select_from(WdWeldPass).where(WdWeldPass.result_seq == result_seq, WdWeldPass.status != _c("4523", "취소", s)))
            + cnt(select(func.count()).select_from(WdWeld).where(WdWeld.done_result_seq == result_seq, WdWeld.status == _c("4522", "완료", s)))
            + cnt(select(func.count()).select_from(WdRepair).where(WdRepair.exc_result_seq == result_seq)))


# ================================================================ 7.15절 기록 정정


PASS_EDITABLE = ("preheat_c", "interpass_c", "amp", "volt", "cons_issue_seq", "start_at", "end_at", "note", "filler_dia_mm")
PASS_FIXED = ("joint_seq", "repair_rev", "welder_seq", "welder_worker_seq", "process", "result_seq", "layer_kind", "pass_no")
FITUP_EDITABLE = ("gap_mm", "hilo_mm", "bevel_deg", "clean_ok", "purge_ok", "judge", "note")
WELD_EDITABLE = ("vt_judge", "vt_checks", "stamp_marked", "vt_note")


def judged(s: Session, joint_seq: int, rev: int) -> bool:
    """그 차수의 검사 요구 중 판정된(`합격`·`불합격`) 것이 있는가."""
    done = {_c("4509", "합격", s), _c("4509", "불합격", s)}
    return any(n.req_status in done for n in nde_rows(s, joint_seq, rev))


def _edit_log(s: Session, table: str, seq: int, action: str, changes: list[dict], reason: str, a: Actor) -> None:
    s.add(WdWeldEdit(table_name=table, row_seq=seq, action=action, changes=json.dumps(changes, ensure_ascii=False, default=str),
                     reason=reason[:200], by_user=a.user_seq(s), by_worker=a.worker_seq, at=now()))


def _need_reason(reason: Any) -> str:
    r = str(reason or "").strip()
    if not r:
        raise Invalid("사유를 넣으십시오.", code="need_reason")
    return r


def _pop_edit_guard(s: Session, rec_worker: int | None, rec_at: datetime, result_seq: int, a: Actor) -> None:
    """POP 정정(7.15절, `WD.WELD.EDIT.POP`): 기록한 사람이나 그 작업반 반장이 같은 근무일 안에."""
    r = s.get(PpResult, result_seq)
    crew = r.crew_seq if r is not None else a.crew_seq
    leader = crew_leader(crew, session=s) if crew else None
    is_leader = bool(leader and leader.get("worker_seq") == a.worker_seq)
    if a.worker_seq != rec_worker and not is_leader:
        raise Forbidden("기록한 사람이나 그 작업반 반장만 고칠 수 있습니다.", code="forbidden")
    try:
        d0 = shift_of(crew, rec_at, session=s)["work_date"]
        d1 = shift_of(crew, now(), session=s)["work_date"]
    except Exception as e:  # noqa: BLE001 — 근무일을 못 정하면 같은 근무일 판정을 달력 날짜로 대신하지 않고 거절한다
        raise Invalid("근무일을 확인할 수 없어 POP에서 고칠 수 없습니다 — 용접관리에 04-12 정정을 요청하십시오.", code="shift_unknown") from e
    if d0 != d1:
        raise Conflict("같은 근무일의 기록만 POP에서 고칩니다 — 용접관리에 04-12 정정을 요청하십시오.", code="time_over", detail={})


def pass_edit(pass_seq: int, changes: dict, reason: Any, a: Actor, *, pop: bool = False, session: Session | None = None) -> dict:
    """패스 정정(7.15절). 고칠 수 있는 칸: 측정값(예열·층간·전류·전압), 재료 Lot(같은 분류·같은 용접사 불출 안), 시각(그 실적 안), 메모, 지름.
    이음·차수·용접사·프로세스·실적은 422 `not_editable`. 정정 뒤 7.2·7.7절 대조를 다시 하고 맞지 않으면 저장하지 않는다(409 그 코드)."""
    s = _s(session)
    reason = _need_reason(reason)
    p, w, j = _pass_scope(s, pass_seq, a)
    if _n(p.status, s) == "취소":
        raise Conflict("취소된 패스는 고칠 수 없습니다.", code="bad_status", detail={})
    bad = [k for k in changes if k in PASS_FIXED]
    if bad:
        raise Invalid(f"고칠 수 없는 칸입니다({', '.join(bad)}). 용접사를 잘못 넣었으면 패스를 취소한 뒤 다시 기록하십시오.", code="not_editable")
    if pop:
        _pop_edit_guard(s, p.recorded_by, p.start_at, p.result_seq, a)
    new = {k: v for k, v in changes.items() if k in PASS_EDITABLE}
    if not new:
        raise Invalid("고칠 값을 넣으십시오.", code="need_value")
    vals: dict[str, Any] = {}
    for k, v in new.items():
        if k in ("preheat_c", "interpass_c"):
            vals[k] = _int(v, k)
        elif k in ("amp", "volt", "filler_dia_mm"):
            vals[k] = _dec(v, k)
        elif k in ("start_at", "end_at"):
            vals[k] = _dt(v, k)
        elif k == "cons_issue_seq":
            vals[k] = int(v) if v not in (None, "") else None
        else:
            vals[k] = (str(v or "").strip()[:200]) or None
    # 비울 수 없는 칸: 시작·종료 시각, 재료 Lot(모든 패스 필수). 예열·층간은 아래에서 7.9절 13의 필수 판정으로 본다
    for k in ("start_at", "end_at", "cons_issue_seq"):
        if k in vals and vals[k] is None and getattr(p, k) is not None:
            raise Invalid("이 칸은 비울 수 없습니다. 값을 넣으십시오.", code="need_value", detail={"field": k})
    r = s.get(PpResult, p.result_seq)
    st, en = vals.get("start_at", p.start_at), vals.get("end_at", p.end_at)
    if ("start_at" in vals or "end_at" in vals) and r is not None:
        lo, hi = r.start_at, r.end_at or now()
        if st is None or st < lo or st > hi or (en is not None and (en < st or en > hi)):
            raise Invalid(f"시각은 그 실적({r.result_no})의 시작~종료 안이어야 합니다.", code="time_invalid")
    # 대조 다시(7.2·7.7절) — 재료는 패스 시작과 같은 판정(`cons_pass_check`)을 그 패스 시각 기준으로 한다
    welder = s.get(WdWelder, p.welder_seq)
    layer = s.get(WdWpsLayer, p.layer_seq) if p.layer_seq else None
    combo = s.get(WdWpsCombo, p.combo_seq) if p.combo_seq else None
    new_iss = vals.get("cons_issue_seq")
    if new_iss is not None and (new_iss != p.cons_issue_seq or "start_at" in vals):
        want = (layer.filler_class if layer is not None and layer.filler_class else None) or (combo.filler_class if combo else None)
        old_iss = s.get(WdConsIssue, p.cons_issue_seq) if p.cons_issue_seq else None
        iss = s.get(WdConsIssue, new_iss)
        if iss is None or welder is None or iss.welder_seq != welder.welder_seq:
            raise WdBlocked("WD_CONS_NOT_ISSUED", "그 용접사에게 불출된 재료가 아닙니다.")
        chk = cs.cons_pass_check(new_iss, welder.worker_seq, w.wo_seq, want, as_of=vals.get("start_at", p.start_at), session=s)
        if not chk["ok"]:
            raise WdBlocked(chk["code"], chk["message"])
        c_new, c_old = s.get(WdConsumable, iss.cons_seq), (s.get(WdConsumable, old_iss.cons_seq) if old_iss else None)
        if c_old and c_new and c_old.aws_class != c_new.aws_class:
            raise WdBlocked("WD_WPS_FILLER", f"재료 분류 {c_new.aws_class}이(가) 맞지 않습니다(같은 분류만).")
        if chk["confirm"] and new_iss != p.cons_issue_seq and not _truth(changes.get("confirm_other_wo")):
            raise _need_confirm("other_wo", "다른 작업지시로 불출된 재료입니다(같은 프로젝트·호기). 이 패스에 씁니까?")
        vals["tag_seq"] = iss.tag_seq
    cond = {"combo_seq": p.combo_seq or None, "preheat_c": vals.get("preheat_c", p.preheat_c), "interpass_c": vals.get("interpass_c", p.interpass_c)}
    kname = _n(p.layer_kind, s)
    if "preheat_c" in vals or "interpass_c" in vals:
        live = [x.pass_no for x in passes_of(s, w.weld_seq)]
        first_repair = w.repair_rev > 0 and bool(live) and p.pass_no == min(live)
        # 패스 시작과 같은 필수 판정(7.9절 13, 3.2절): 그 층에 필수인 측정값은 정정으로 지울 수 없다
        cond["preheat_required"] = "preheat_c" in vals and _env_bool("wd.preheat_required", True, s) and (kname in ("가용접", "루트") or first_repair)
        cond["interpass_required"] = "interpass_c" in vals and _env_bool("wd.interpass_required", True, s) and kname in ("필러", "캡", "이면")
    m = wps_match(p.wps_rev_seq, cond, session=s)
    tf = [f for f in m["fails"] if f["code"].startswith(("WD_PREHEAT", "WD_INTERPASS"))]
    if tf:
        raise WdBlocked(tf[0]["code"], tf[0]["message"])
    keys = list(new) + (["tag_seq"] if "tag_seq" in vals and "tag_seq" not in new else [])
    before = {k: getattr(p, k) for k in keys}
    old_day = p.start_at.date()
    for k, v in vals.items():
        setattr(p, k, v)
    s.flush()
    if welder is not None and p.start_at.date() != old_day and _n(p.status, s) != "취소":
        qs.continuity_untouch(welder.worker_seq, p.process, old_day, joint_no=j.joint_no, user_seq=a.user_seq(s), session=s)
        qs.continuity_touch(welder.worker_seq, p.process, p.start_at, joint_no=j.joint_no, user_seq=a.user_seq(s), session=s)
    diff = [{"item": k, "before": before.get(k), "after": getattr(p, k)} for k in keys if before.get(k) != getattr(p, k)]
    _edit_log(s, "wd_weld_pass", p.pass_seq, "정정", diff, reason, a)
    hist(s, j, "정정", j.status, j.status, a, rev=w.repair_rev, result_seq=p.result_seq, detail=f"패스 {p.pass_no} 정정: {reason}")
    s.flush()
    return {"pass_seq": p.pass_seq, "changes": diff}


def pass_cancel_admin(pass_seq: int, reason: Any, a: Actor, *, session: Session | None = None) -> dict:
    """04-12 [패스 취소](7.15절): 그 차수의 검사 요구가 하나라도 판정됐으면 409 `insp_judged`. 취소하면 연속성·자격을 다시 판정하고,
    용접 완료 뒤의 취소는 용접 기록을 `진행`으로 되돌리고 이음 상태를 다시 계산한다."""
    s = _s(session)
    reason = _need_reason(reason)
    p, w, j = _pass_scope(s, pass_seq, a)
    if _n(p.status, s) == "취소":
        raise Conflict("이미 취소된 패스입니다.", code="bad_status", detail={})
    if judged(s, j.joint_seq, w.repair_rev):
        raise Conflict("검사가 판정된 이음의 패스는 취소할 수 없습니다(정정만).", code="insp_judged", detail={})
    was_done = _n(w.status, s) == "완료"
    _cancel_pass_rows(s, p, w, j, reason, a)
    if was_done:
        undo_complete(s, j, w, a, f"패스 {p.pass_no} 취소")
    return {"pass_seq": p.pass_seq, "status_name": "취소", "joint_status_name": _n(j.status, s)}


def fitup_edit(fitup_seq: int, changes: dict, reason: Any, a: Actor, *, pop: bool = False, session: Session | None = None) -> dict:
    """취부 정정(7.15절). 검사가 판정된 뒤에는 메모만. 판정을 바꾸면 이음 상태를 다시 계산한다(패스가 있으면 409 `has_passes`)."""
    s = _s(session)
    reason = _need_reason(reason)
    f = s.get(WdFitup, int(fitup_seq))
    if f is None:
        raise NotFound("취부 기록이 없습니다.")
    j = s.get(WdJoint, f.joint_seq)
    if a.plant_seq is not None and j.plant_seq != a.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    if pop:
        _pop_edit_guard(s, f.measured_by, f.at, f.result_seq, a)
    new = {k: v for k, v in changes.items() if k in FITUP_EDITABLE}
    if [k for k in changes if k not in FITUP_EDITABLE]:
        raise Invalid("고칠 수 없는 칸입니다(측정값·청결·퍼지·판정·메모만).", code="not_editable")
    if not new:
        raise Invalid("고칠 값을 넣으십시오.", code="need_value")
    if judged(s, j.joint_seq, f.repair_rev) and set(new) - {"note"}:
        raise Conflict("검사가 판정된 이음의 취부는 메모만 고칩니다.", code="insp_judged", detail={})
    before = {k: getattr(f, k) for k in new}
    for k, v in new.items():
        if k in ("gap_mm", "hilo_mm", "bevel_deg"):
            setattr(f, k, _dec(v, k, required=k != "bevel_deg"))
        elif k in ("clean_ok", "purge_ok"):
            setattr(f, k, _truth(v))
        elif k == "judge":
            setattr(f, k, _code_of("6034", v, s, "판정"))
        else:
            setattr(f, k, (str(v or "").strip()[:200]))
    if "judge" in new and before["judge"] != f.judge:
        w0 = weld_of(s, j.joint_seq, 0)
        if w0 is not None and passes_of(s, w0.weld_seq):
            raise Conflict("패스가 있는 이음의 취부 판정은 바꿀 수 없습니다.", code="has_passes", detail={})
        frm = j.status
        if passed_fitup(s, j.joint_seq, 0) is not None:
            j.status = _c("4504", "취부", s) if _n(j.status, s) == "미착수" else j.status
        elif _n(j.status, s) == "취부":
            j.status, j.fitup_at = _c("4504", "미착수", s), None
        if frm != j.status:
            hist(s, j, "정정", frm, j.status, a, rev=0, result_seq=f.result_seq, detail=f"취부 판정 정정: {reason}")
    diff = [{"item": k, "before": before[k], "after": getattr(f, k)} for k in new if before[k] != getattr(f, k)]
    _edit_log(s, "wd_fitup", f.fitup_seq, "정정", diff, reason, a)
    hist(s, j, "정정", j.status, j.status, a, rev=f.repair_rev, result_seq=f.result_seq, detail=f"취부 정정: {reason}")
    s.flush()
    return {"fitup_seq": f.fitup_seq, "changes": diff, "joint_status_name": _n(j.status, s)}


def weld_edit(weld_seq: int, changes: dict, reason: Any, a: Actor, *, session: Session | None = None) -> dict:
    """용접 완료(육안) 정정(7.15절). 검사가 판정된 뒤에는 메모만. 육안 판정을 바꾸면 이음 상태를 다시 계산한다."""
    s = _s(session)
    reason = _need_reason(reason)
    w = s.get(WdWeld, int(weld_seq))
    if w is None or _n(w.status, s) == "취소":
        raise NotFound("용접 기록이 없습니다.")
    j = s.get(WdJoint, w.joint_seq)
    if a.plant_seq is not None and j.plant_seq != a.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    new = {k: v for k, v in changes.items() if k in WELD_EDITABLE}
    if [k for k in changes if k not in WELD_EDITABLE]:
        raise Invalid("고칠 수 없는 칸입니다(육안 판정·항목·스탬프 표시·메모만).", code="not_editable")
    if not new:
        raise Invalid("고칠 값을 넣으십시오.", code="need_value")
    if judged(s, j.joint_seq, w.repair_rev) and set(new) - {"vt_note"}:
        raise Conflict("검사가 판정된 이음의 용접 완료는 메모만 고칩니다.", code="insp_judged", detail={})
    before = {k: getattr(w, k) for k in new}
    for k, v in new.items():
        if k == "vt_judge":
            w.vt_judge = _code_of("6034", v, s, "육안 판정")
        elif k == "stamp_marked":
            w.stamp_marked = _truth(v)
        elif k == "vt_checks":
            w.vt_checks = (",".join(v) if isinstance(v, (list, tuple)) else str(v or ""))[:100] or None
        else:
            w.vt_note = (str(v or "").strip()[:200]) or None
    if "vt_judge" in new and before["vt_judge"] != w.vt_judge:
        ok = _n(w.vt_judge, s) == "합격"
        if ok and _n(w.status, s) == "진행":
            ps = passes_of(s, w.weld_seq)
            if not ps or any(_n(p.status, s) == "진행" for p in ps):
                raise Conflict("진행 중 패스가 있거나 패스가 없어 완료로 바꿀 수 없습니다.", code="bad_status", detail={})
            rep = s.get(WdRepair, w.repair_seq) if w.repair_seq else None
            apply_complete(s, j, w, rep, a, now(), w.done_result_seq or (ps[-1].result_seq if ps else None))
        elif not ok and _n(w.status, s) == "완료":
            undo_complete(s, j, w, a, f"육안 판정 정정: {reason}")
    diff = [{"item": k, "before": before[k], "after": getattr(w, k)} for k in new if before[k] != getattr(w, k)]
    _edit_log(s, "wd_weld", w.weld_seq, "정정", diff, reason, a)
    hist(s, j, "정정", j.status, j.status, a, rev=w.repair_rev, detail=f"용접 완료 정정: {reason}")
    s.flush()
    return {"weld_seq": w.weld_seq, "changes": diff, "joint_status_name": _n(j.status, s)}


# ================================================================ 7.16절 오래된 패스 점검 (WD.WATCH ②)


def stale_passes_close(*, session: Session | None = None) -> list[int]:
    """`진행` 패스 중 그 실적이 이미 종료된 것 → 실적 종료 시각으로 `미완`(패널 `on_close`가 실패한 경우). 닫은 패스 키 목록."""
    s = _s(session)
    working = _c("3501", "작업중", s)
    out = []
    q = (select(WdWeldPass, PpResult).join(PpResult, PpResult.result_seq == WdWeldPass.result_seq)
         .where(WdWeldPass.status == _c("4523", "진행", s), PpResult.status != working))
    for p, r in s.execute(q):
        p.end_at, p.status = max(r.end_at or now(), p.start_at), _c("4523", "미완", s)
        out.append(p.pass_seq)
    s.flush()
    return out
