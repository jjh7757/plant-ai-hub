"""04 용접재료 — 기준·불출·반납·폐기·건조 기록·노출 한도 (MES 04 7.7절, 5.6·5.15~5.17절, 6.4절, 7.17절).

화면(04-07·04-08·04-09)과 POP(P04-06)이 같은 처리를 부른다. 이 파일은 `mes.core`를 import하지 않는다(순환을 막는다. `wd/services.py`가 `cons_available`을 여기서 가져간다).

## 한눈에

| 처리 | 하는 일 |
|---|---|
| `cons_available(tag_seq)` | 9.3절. 용접재료 식별표를 지금 불출할 수 있는지: `{qty, ok, reasons}` (아래 판정 1~5) |
| `cons_issue(...)` | 불출(7.7절 "불출"). 식별표 → 용접사·작업지시 앞. `wd_cons_issue` 행을 만든다 |
| `cons_return(...)` / `cons_scrap(...)` | 반납·폐기(7.7절 "반납·폐기·한도"). 불출 행을 닫는다 |
| `cons_extend_limit(...)` | [한도 연장]: 재건조 기록이 있을 때만 사유와 함께 |
| `cons_dry_record(...)` | 건조·보관 투입·꺼냄 기록(5.17절). 건조 조건·재건조 한도·오븐 온도계 교정 경고 |
| `cons_watch(now)` | `WD.WATCH` ①: 노출 한도가 지난 `사용중` 불출 → `한도초과` + `WD-CONS-OVER`. 예약 작업 등록은 04의 `WD.WATCH` 작성자가 이 함수를 부른다 |
| `cons_pass_check(...)` | 패스에서 Lot 고르기(7.7절 "패스에서 Lot 고르기"): `WD_CONS_NOT_ISSUED`·`WD_CONS_EXPOSED`·`WD_WPS_FILLER`·`WD_CONS_PROJECT` + 같은 프로젝트·호기의 다른 작업지시면 확인 창 |
| `cons_validate_base(row, s)` | 04-07 기준 행 검사 |

거절은 `plant_common.errors`의 예외다(422 `invalid`·409 `conflict`·403·404). 본문 `code`에 업무 코드를 싣는다(예: `cons_unavailable`, `project_mismatch`, `over_qty`).

## 정한 것 (설계서가 비워 둔 세부. 04 12절 표와 같다)

- 불출 가능 수량 `qty` = 식별표 수량 − Σ불출 + Σ반납. 폐기한 양은 돌아오지 않는다(반납 수량에 넣지 않는다).
- 건조 기록의 순서는 `dry_seq`(입력 순서)다. `건조`는 시작·끝이 모두 있어야 저장한다(끝난 건조만 기록). `보관투입`·`꺼냄`은 `start_at`(일시)만 쓴다.
  `꺼냄`은 기록일 뿐이고 불출 가능 판정에는 쓰지 않는다(판정 4: 마지막 유효 `건조` 뒤에 `보관투입`이 있으면 된다).
- `redry_count` = 그 식별표의 앞선 `건조` 행 수(첫 건조 0, 재건조 1…). 새 `건조`를 저장할 때 `redry_count` > `redry_max`이면 막는다(`redry_max`가 비면 한도 없음).
- `재건조 필요`: 반납(`redry_needed`)한 시각 이후에 시작한 유효 `건조`가 없으면. 그 다음 건조가 한도를 넘으면 `재건조 한도 초과 — 폐기`.
- 한도초과(노출 한도 시각이 지난 `사용중`)는 `WD.WATCH`가 저장하고, 읽을 때와 반납·폐기·연장 때는 시각으로 바로 판정해 둘이 어긋나지 않게 한다.
- 한도초과 불출의 반납은 `재건조 필요`가 반드시 켜진다(건조가 필요한 재료). 반납 수량이 0이면(다 썼다) `재건조 필요`는 꺼진다.
- 불출 행의 상태: 반납 수량 > 0 또는 둘 다 0 → `반납`, 반납 0·폐기 > 0 → `폐기`.
- `issued_by`는 로그인한 사람의 작업자 키(설치 관리자처럼 작업자가 없으면 0).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db import current_session
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from ..md.models import MdCrew, MdCrewMember, MdItem, MdWorker
from ..md.services import crew_leader, crew_members, worker_active
from ..mt.models import MtIdtag, MtIssue
from ..nt.services import nt_put
from ..sy import services as _sy
from ..sy.models import SyPopTerminal
from ..wo.services import wo_get
from .models import WdConsDry, WdConsIssue, WdConsumable, WdWeldPass, WdWelder

__all__ = [
    "cons_available", "cons_issue", "cons_return", "cons_scrap", "cons_extend_limit", "cons_dry_record", "cons_watch",
    "cons_pass_check", "cons_validate_base", "cons_of_item", "cons_of_tag", "is_consumable_item", "issue_rows", "tag_view",
    "effective_status", "limit_minutes", "exposure_hours_of", "tag_totals", "dry_summary", "OPEN_STATUS",
]

OPEN_STATUS = ("사용중", "한도초과")  # 4512 중 열린 것(아직 반납·폐기하지 않음)
ZERO = Decimal("0")


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _dec(v: Any, what: str = "수량") -> Decimal:
    try:
        d = Decimal(str(v).strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise Invalid(f"{what}이 숫자가 아닙니다.", code="invalid_qty") from None
    if not d.is_finite():
        raise Invalid(f"{what}이 숫자가 아닙니다.", code="invalid_qty")
    return d


def _d(v: Any) -> Decimal:
    return Decimal(str(v)) if v is not None else ZERO


def _now(now: datetime | None) -> datetime:
    return (now or clock.now()).replace(microsecond=0)


def _fmt_qty(d: Decimal) -> str:
    t = format(d.normalize(), "f")
    return t


# ================================================================ 기준 읽기


def cons_of_item(s: Session, item_seq: int | None, *, active_only: bool = True) -> WdConsumable | None:
    if item_seq is None:
        return None
    q = select(WdConsumable).where(WdConsumable.item_seq == item_seq)
    if active_only:
        q = q.where(WdConsumable.use_yn == True)  # noqa: E712
    return s.scalars(q).first()


def cons_of_tag(s: Session, tag: MtIdtag, *, active_only: bool = True) -> WdConsumable | None:
    return cons_of_item(s, tag.item_seq, active_only=active_only)


def is_consumable_item(item_seq: int, *, session: Session | None = None) -> bool:
    """품목이 용접재료 기준(`wd_consumable`, 사용)에 있는가. 03이 투입에서 뺄 때와 같은 판정이다."""
    return cons_of_item(_s(session), item_seq) is not None


def exposure_hours_of(s: Session, cons: WdConsumable) -> Decimal:
    """노출 한도(시간): 기준의 값, 비면 `wd.cons_exposure_hours`(기본 4)."""
    if cons.exposure_hours is not None:
        return _d(cons.exposure_hours)
    return Decimal(_sy.env_int("wd.cons_exposure_hours", 4, session=s))


def _name(code_cd: str | None, s: Session) -> str | None:
    return _sy.code_name(code_cd, session=s) if code_cd else None


# ================================================================ 불출 가능 판정 (9.3절 `cons_available`, 7.7절)


def tag_totals(s: Session, tag_seq: int) -> dict:
    """식별표의 불출·반납·폐기 누계와 `불출 중`(열린 불출의 남은 양)."""
    open_codes = [_sy.code("4512", n, session=s) for n in OPEN_STATUS]
    row = s.execute(select(func.coalesce(func.sum(WdConsIssue.qty_issued), 0), func.coalesce(func.sum(WdConsIssue.qty_returned), 0),
                           func.coalesce(func.sum(WdConsIssue.qty_scrapped), 0)).where(WdConsIssue.tag_seq == tag_seq)).one()
    issued, returned, scrapped = (Decimal(str(x)) for x in row)
    out_row = s.execute(select(func.coalesce(func.sum(WdConsIssue.qty_issued), 0), func.coalesce(func.sum(WdConsIssue.qty_returned), 0),
                               func.coalesce(func.sum(WdConsIssue.qty_scrapped), 0))
                        .where(WdConsIssue.tag_seq == tag_seq, WdConsIssue.status.in_(open_codes))).one()
    o_i, o_r, o_s = (Decimal(str(x)) for x in out_row)
    return {"issued": issued, "returned": returned, "scrapped": scrapped, "in_use": o_i - o_r - o_s}


def _dry_rows(s: Session, tag_seq: int) -> list[WdConsDry]:
    return list(s.scalars(select(WdConsDry).where(WdConsDry.tag_seq == tag_seq).order_by(WdConsDry.dry_seq)))


def _dry_hours(r: WdConsDry) -> Decimal:
    if r.end_at is None:
        return ZERO
    return Decimal(str((r.end_at - r.start_at).total_seconds())) / Decimal(3600)


def _dry_valid(r: WdConsDry, cons: WdConsumable, kind_dry: str) -> bool:
    """끝난 `건조`이고 온도·시간이 기준 이상(판정 4)."""
    if r.act_kind != kind_dry or r.end_at is None:
        return False
    if cons.dry_temp_c is not None and r.temp_c < cons.dry_temp_c:
        return False
    if cons.dry_hours is not None and _dry_hours(r) + Decimal("0.0001") < _d(cons.dry_hours):
        return False
    return True


def dry_summary(s: Session, tag: MtIdtag, cons: WdConsumable | None) -> dict:
    """건조 상태 요약: `{dry_required, ok, reason, last_dry_at, in_oven, redry_count, text}`. `ok`는 판정 4를 통과했는가."""
    if cons is None or not cons.dry_required:
        return {"dry_required": False, "ok": True, "reason": None, "last_dry_at": None, "in_oven": None, "redry_count": 0,
                "text": "건조 필요 아님"}
    kd, kh = _sy.code("4513", "건조", session=s), _sy.code("4513", "보관투입", session=s)
    rows = _dry_rows(s, tag.tag_seq)
    dries = [r for r in rows if r.act_kind == kd]
    redry_done = max(len(dries) - 1, 0)
    last_valid = next((r for r in reversed(rows) if _dry_valid(r, cons, kd)), None)
    in_oven = bool(last_valid and any(r.act_kind == kh and r.dry_seq > last_valid.dry_seq for r in rows))
    base = {"dry_required": True, "last_dry_at": last_valid.end_at if last_valid else None, "in_oven": in_oven,
            "redry_count": redry_done}

    def result(reason: str | None) -> dict:
        text = "건조 안 됨" if last_valid is None else (
            f"마지막 건조 {last_valid.end_at:%m-%d %H:%M} · {'보관 오븐 투입' if in_oven else '오븐 투입 전'} · 재건조 {redry_done}회")
        return {**base, "ok": reason is None, "reason": reason, "text": text}

    if last_valid is None:
        return result("건조 안 됨")
    if cons.redry_max is not None and redry_done > cons.redry_max:
        return result("재건조 한도 초과 — 폐기")
    done_codes = [_sy.code("4512", n, session=s) for n in ("반납", "폐기")]
    last_ret = s.scalar(select(func.max(WdConsIssue.returned_at)).where(
        WdConsIssue.tag_seq == tag.tag_seq, WdConsIssue.redry_needed == True, WdConsIssue.status.in_(done_codes)))  # noqa: E712
    if last_ret is not None and last_valid.start_at < last_ret:
        if cons.redry_max is not None and redry_done + 1 > cons.redry_max:
            return result("재건조 한도 초과 — 폐기")
        return result("재건조 필요")
    if not in_oven:
        return result("건조 안 됨 — 보관 오븐 투입 필요")
    return result(None)


def cons_available(tag_seq: int, *, session: Session | None = None) -> dict:
    """용접재료 식별표의 불출 가능 판정(9.3절 `cons_available(tag_seq)`, 7.7절). 읽기만 한다.

    출력: `{qty: Decimal, ok: bool, reasons: [str]}`. `qty` = 식별표 수량 − Σ불출 + Σ반납(판정과 상관없이 늘 계산한다).
    `reasons`는 판정 1~5 중 걸린 것을 순서대로 모두 담는다(`ok`는 사유가 없을 때만 참):

    | 순서 | 사유 문장 |
    |---|---|
    | 1 | "용접재료 기준 없음 — 04-07" |
    | 2 | "Lot 대조 전(03)"(발행) / "불일치·무효"(불일치·무효) / "식별표 상태 {이름}"(그 밖) |
    | 3 | "출고취소된 Lot" |
    | 4 | "건조 안 됨" / "건조 안 됨 — 보관 오븐 투입 필요" / "재건조 필요" / "재건조 한도 초과 — 폐기" (건조가 필요한 재료만) |
    | 5 | "남은 양 없음" |

    식별표가 없으면 `{"qty": 0, "ok": False, "reasons": ["식별표 없음"]}`.
    """
    s = _s(session)
    tag = s.get(MtIdtag, tag_seq)
    if tag is None:
        return {"qty": ZERO, "ok": False, "reasons": ["식별표 없음"]}
    tot = tag_totals(s, tag_seq)
    qty = _d(tag.qty) - tot["issued"] + tot["returned"]
    reasons: list[str] = []
    cons = cons_of_tag(s, tag)
    if cons is None:  # 1
        reasons.append("용접재료 기준 없음 — 04-07")
    st = _name(tag.status, s)  # 2
    if st == "발행":
        reasons.append("Lot 대조 전(03)")
    elif st in ("불일치", "무효"):
        reasons.append("불일치·무효")
    elif st != "대조완료":
        reasons.append(f"식별표 상태 {st}")
    iss = s.get(MtIssue, tag.issue_seq) if tag.issue_seq else None  # 3
    if iss is not None and _name(iss.recv_status, s) == "출고취소":
        reasons.append("출고취소된 Lot")
    if cons is not None and cons.dry_required:  # 4
        ds = dry_summary(s, tag, cons)
        if ds["reason"]:
            reasons.append(ds["reason"])
    if qty <= 0:  # 5
        reasons.append("남은 양 없음")
    return {"qty": qty, "ok": not reasons, "reasons": reasons}


# ================================================================ 불출·노출 한도


def effective_status(s: Session, issue: WdConsIssue, now: datetime) -> str:
    """불출 행의 상태 이름. `사용중`인데 노출 한도 시각이 지났으면 `한도초과`(예약 작업이 저장하기 전에도 같게 읽는다)."""
    name = _name(issue.status, s) or ""
    if name == "사용중" and issue.limit_at is not None and issue.limit_at <= now:
        return "한도초과"
    return name


def limit_minutes(issue: WdConsIssue, now: datetime) -> int | None:
    """한도까지 남은 분(지났으면 0). 한도가 없으면 None."""
    if issue.limit_at is None:
        return None
    return max(int((issue.limit_at - now).total_seconds() // 60), 0)


def _sync_over(s: Session, issue: WdConsIssue, now: datetime) -> str:
    """쓰기 전에 그 불출의 한도초과를 저장하고 상태 이름을 돌려준다."""
    name = effective_status(s, issue, now)
    if name == "한도초과" and _name(issue.status, s) == "사용중":
        issue.status = _sy.code("4512", "한도초과", session=s)
        s.flush()
    return name


def _welder_of_worker(s: Session, worker_seq: int) -> WdWelder | None:
    return s.scalars(select(WdWelder).where(WdWelder.worker_seq == worker_seq)).first()


def _tag_or_404(s: Session, tag_seq: int) -> MtIdtag:
    t = s.get(MtIdtag, tag_seq)
    if t is None:
        raise NotFound("없는 식별표입니다.")
    return t


def _same_project(tag: MtIdtag, wo: dict) -> bool:
    """03 7.16절과 같은 원칙: 식별표에 프로젝트·호기가 있으면 작업지시와 같아야 한다."""
    if tag.pjt_no and tag.pjt_no != wo.get("pjt_no"):
        return False
    if tag.unit_no and tag.unit_no != wo.get("unit_no"):
        return False
    return True


def cons_issue(tag_seq: int, welder_worker_seq: int, wo_seq: int, qty: Any, *, container_no: str | None = None,
               crew_seq: int | None = None, by_worker: int | None = None, term_seq: int | None = None, remark: str | None = None,
               now: datetime | None = None, session: Session | None = None) -> WdConsIssue:
    """불출(7.7절 "불출", 5.6·5.16절). 식별표(= 용접재료 Lot)에서 용접사·작업지시 앞으로. 커밋하지 않는다.

    `welder_worker_seq` = 받는 용접사의 01 작업자 키(`wd_welder.worker_seq`). `crew_seq`가 없으면 작업지시의 작업반, 그것도 없으면
    용접사의 주 작업반. 거절: 판정 1~5(409 `cons_unavailable`, 본문 `reasons`), 수량(422 `invalid_qty`·`over_qty`), 용접사(422 `welder_invalid`),
    작업지시(422 `wo_invalid`·409 `project_mismatch`), 휴대 건조통(422 `container_required`).
    """
    s = _s(session)
    at = _now(now)
    tag = _tag_or_404(s, tag_seq)
    cons = cons_of_tag(s, tag)
    avail = cons_available(tag_seq, session=s)
    if not avail["ok"]:
        raise Conflict("불출할 수 없습니다: " + " / ".join(avail["reasons"]), code="cons_unavailable", reasons=avail["reasons"])
    q = _dec(qty)
    if q <= 0:
        raise Invalid("수량은 0보다 커야 합니다.", code="invalid_qty")
    if q > avail["qty"]:
        raise Invalid(f"불출 가능 수량 {_fmt_qty(avail['qty'])} {tag.unit_cd}을(를) 넘습니다.", code="over_qty")
    welder = _welder_of_worker(s, welder_worker_seq)
    if welder is None or _name(welder.status, s) != "사용":
        raise Invalid("받는 사람이 등록된(사용) 용접사가 아닙니다.", code="welder_invalid")
    if not worker_active(welder_worker_seq, at, session=s):
        raise Invalid("받는 용접사가 재직·계약기간 안이 아닙니다.", code="welder_invalid")
    wo = wo_get(wo_seq, session=s)
    if wo is None:
        raise Invalid("없는 작업지시입니다.", code="wo_invalid")
    if wo["plant_seq"] != tag.plant_seq:
        raise Invalid("식별표와 작업지시의 공장이 다릅니다.", code="wo_invalid")
    if wo.get("status_name") in ("완료", "취소"):
        raise Invalid(f"{wo['status_name']}된 작업지시에는 불출할 수 없습니다.", code="wo_invalid")
    if not _same_project(tag, wo):
        raise Conflict(f"식별표의 프로젝트·호기({tag.pjt_no or '-'}·{tag.unit_no or '-'})가 작업지시({wo.get('pjt_no') or '-'}·"
                       f"{wo.get('unit_no') or '-'})와 다릅니다.", code="project_mismatch")
    limit_at = None
    container = (container_no or "").strip() or None
    if cons.dry_required:
        if container is None:
            raise Invalid("건조가 필요한 재료는 휴대 건조통 번호를 넣어야 합니다.", code="container_required")
        limit_at = at + timedelta(minutes=int(exposure_hours_of(s, cons) * 60))
    crew = crew_seq or wo.get("crew_seq")
    if crew is None:
        m = s.scalars(select(MdCrewMember).where(MdCrewMember.worker_seq == welder_worker_seq, MdCrewMember.is_primary == True,  # noqa: E712
                                                  MdCrewMember.from_date <= at.date())
                      .order_by(MdCrewMember.from_date.desc())).first()
        crew = m.crew_seq if m else None
    if crew is None:
        raise Invalid("작업반을 알 수 없습니다. 작업지시를 배분하거나 용접사의 주 작업반을 정하십시오.", code="crew_unknown")
    row = WdConsIssue(
        plant_seq=tag.plant_seq, tag_seq=tag.tag_seq, cons_seq=cons.cons_seq, welder_seq=welder.welder_seq, wo_seq=wo_seq,
        crew_seq=crew, qty_issued=q, unit_cd=tag.unit_cd, issued_at=at, issued_by=by_worker or 0, container_no=container,
        limit_at=limit_at, qty_returned=ZERO, qty_scrapped=ZERO, redry_needed=False,
        status=_sy.code("4512", "사용중", session=s), self_issue=bool(by_worker and by_worker == welder_worker_seq),
        term_seq=term_seq, pjt_no=tag.pjt_no, unit_no=tag.unit_no, remark=(remark or None))
    s.add(row)
    s.flush()
    return row


# ================================================================ 반납·폐기·한도 연장


def _issue_open(s: Session, issue_seq: int, now: datetime) -> tuple[WdConsIssue, str]:
    issue = s.get(WdConsIssue, issue_seq)
    if issue is None:
        raise NotFound("없는 불출입니다.")
    name = _sync_over(s, issue, now)
    if name not in OPEN_STATUS:
        raise Conflict(f"이미 {name} 처리된 불출입니다.", code="already_closed")
    return issue, name


def _close(s: Session, issue: WdConsIssue, returned: Decimal, scrapped: Decimal, now: datetime, by_worker: int | None, *,
           reason: str | None, redry: bool, remark: str | None) -> WdConsIssue:
    issue.qty_returned, issue.qty_scrapped = returned, scrapped
    issue.returned_at, issue.returned_by = now, by_worker or 0
    issue.scrap_reason = reason or None
    issue.redry_needed = redry
    if remark:
        issue.remark = remark[:200]
    issue.status = _sy.code("4512", "폐기" if returned == 0 and scrapped > 0 else "반납", session=s)
    s.flush()
    return issue


def cons_return(issue_seq: int, qty_returned: Any, qty_scrapped: Any = 0, *, redry_needed: bool | None = None, reason: str | None = None,
                remark: str | None = None, by_worker: int | None = None, now: datetime | None = None,
                session: Session | None = None) -> WdConsIssue:
    """반납(7.7절 "반납·폐기·한도"). 불출 행을 닫고 남은 양을 불출 가능 수량으로 돌린다. 폐기 수량이 있으면 `reason`(폐기 사유)이 필요하다.

    반납 수량 + 폐기 수량 ≤ 불출 수량(422 `over_qty`). 건조가 필요한 재료는 `redry_needed` 기본이 참이고,
    한도초과 불출은 늘 참이다. 반납 수량이 0이면 거짓이다.
    """
    s = _s(session)
    at = _now(now)
    issue, name = _issue_open(s, issue_seq, at)
    cons = s.get(WdConsumable, issue.cons_seq)
    r, sc = _dec(qty_returned, "반납 수량"), _dec(qty_scrapped, "폐기 수량")
    if r < 0 or sc < 0:
        raise Invalid("수량은 0 이상이어야 합니다.", code="invalid_qty")
    if r + sc > _d(issue.qty_issued):
        raise Invalid(f"반납 수량과 폐기 수량의 합이 불출 수량 {_fmt_qty(_d(issue.qty_issued))}을(를) 넘습니다.", code="over_qty")
    if sc > 0 and not (reason or "").strip():
        raise Invalid("폐기 수량이 있으면 사유를 넣어야 합니다.", code="reason_required")
    redry = bool(cons and cons.dry_required) and r > 0
    if redry:
        redry = True if (name == "한도초과" or redry_needed is None) else bool(redry_needed)
    return _close(s, issue, r, sc, at, by_worker, reason=(reason or None), redry=redry, remark=remark)


def cons_scrap(issue_seq: int, qty_scrapped: Any = None, *, reason: str | None = None, by_worker: int | None = None,
               now: datetime | None = None, session: Session | None = None) -> WdConsIssue:
    """폐기: 불출 행을 닫으며 `qty_scrapped`(비우면 불출 수량 전부)를 폐기한다. 사유 필수. 반납 수량은 0이다."""
    s = _s(session)
    at = _now(now)
    issue, _ = _issue_open(s, issue_seq, at)
    sc = _d(issue.qty_issued) if qty_scrapped in (None, "") else _dec(qty_scrapped, "폐기 수량")
    if sc <= 0:
        raise Invalid("폐기 수량은 0보다 커야 합니다.", code="invalid_qty")
    if sc > _d(issue.qty_issued):
        raise Invalid(f"폐기 수량이 불출 수량 {_fmt_qty(_d(issue.qty_issued))}을(를) 넘습니다.", code="over_qty")
    if not (reason or "").strip():
        raise Invalid("폐기 사유를 넣어야 합니다.", code="reason_required")
    return _close(s, issue, ZERO, sc, at, by_worker, reason=reason, redry=False, remark=None)


def cons_extend_limit(issue_seq: int, reason: str, *, by_worker: int | None = None, now: datetime | None = None,
                      session: Session | None = None) -> WdConsIssue:
    """[한도 연장](5.16절, 7.7절): 사유와 함께, 불출 뒤에 끝난 `건조` 기록(재건조)이 있을 때만. 한도 시각 = 지금 + 노출 한도, 상태 `사용중`."""
    s = _s(session)
    at = _now(now)
    issue, _ = _issue_open(s, issue_seq, at)
    if not (reason or "").strip():
        raise Invalid("한도 연장 사유를 넣어야 합니다.", code="reason_required")
    cons = s.get(WdConsumable, issue.cons_seq)
    if issue.limit_at is None or cons is None or not cons.dry_required:
        raise Invalid("노출 한도가 없는 재료입니다.", code="no_limit")
    kd = _sy.code("4513", "건조", session=s)
    redried = [r for r in _dry_rows(s, issue.tag_seq) if _dry_valid(r, cons, kd) and r.start_at >= issue.issued_at]
    if not redried:
        raise Conflict("불출 뒤의 재건조 기록(04-09)이 있어야 한도를 연장할 수 있습니다.", code="redry_required")
    issue.limit_at = at + timedelta(minutes=int(exposure_hours_of(s, cons) * 60))
    issue.limit_extended_by, issue.limit_extend_reason = by_worker or 0, reason.strip()[:200]
    issue.status = _sy.code("4512", "사용중", session=s)
    s.flush()
    return issue


def cons_watch(now: datetime | None = None, *, session: Session | None = None) -> dict:
    """`WD.WATCH` ①(4.7·7.16절): `사용중`이고 `limit_at` < 지금인 불출을 `한도초과`로 바꾸고 `WD-CONS-OVER`를 낸다(작업반 POP 띠, 반장).

    `limit_at` ≤ 지금을 넘은 것으로 본다(한도 시각 정각에 넘긴다). 돌려주는 값: `{checked, over: [issue_seq]}`. 커밋하지 않는다(부른 예약 작업이 한다).
    """
    s = _s(session)
    at = _now(now)
    run = _sy.code("4512", "사용중", session=s)
    over: list[int] = []
    rows = list(s.scalars(select(WdConsIssue).where(WdConsIssue.status == run, WdConsIssue.limit_at.is_not(None),
                                                    WdConsIssue.limit_at <= at).order_by(WdConsIssue.issue_seq)))
    for iss in rows:
        iss.status = _sy.code("4512", "한도초과", session=s)
        over.append(iss.issue_seq)
        tag, cons = s.get(MtIdtag, iss.tag_seq), s.get(WdConsumable, iss.cons_seq)
        welder = s.get(WdWelder, iss.welder_seq)
        leader = crew_leader(iss.crew_seq, session=s)
        recipients: list[tuple[str, int]] = [("C", iss.crew_seq)]
        if leader and leader.get("user_seq"):
            recipients.append(("U", leader["user_seq"]))
        nt_put("WD-CONS-OVER", recipients,
               {"plant_seq": iss.plant_seq, "ref_table": "wd_cons_issue", "ref_seq": iss.issue_seq, "sec_grade": "사내"},
               {"stamp": welder.stamp_no if welder else "", "aws_class": cons.aws_class if cons else "", "tag_no": tag.tag_no if tag else "",
                "limit_at": f"{iss.limit_at:%m-%d %H:%M}"},
               dedup_key=f"CONS-OVER:{iss.issue_seq}", merge_key=f"CONS:{iss.crew_seq}", base_date=at.date(), session=s)
    s.flush()
    return {"checked": len(rows), "over": over}


# ================================================================ 패스에서 Lot 고르기 (7.7절)


def cons_pass_check(issue_seq: int | None, welder_worker_seq: int, wo_seq: int, filler_class: str | None = None, *,
                    now: datetime | None = None, as_of: datetime | None = None, session: Session | None = None) -> dict:
    """패스 저장 때 재료 Lot(= 불출 행)을 맞춰 본다. 읽기만 한다.

    출력 `{ok, code, message, confirm}`. 막는 코드(7.7절·8.4절): `WD_CONS_NOT_ISSUED`(그 용접사에게 `사용중`인 불출이 아님),
    `WD_CONS_EXPOSED`(노출 한도 초과), `WD_WPS_FILLER`(재료 분류가 조합과 다름. `filler_class`를 줄 때만), `WD_CONS_PROJECT`(프로젝트·호기가 다름).
    통과해도 불출의 작업지시와 패스의 작업지시가 다르면(같은 프로젝트·호기 안) `confirm` = True(확인 창 뒤 받는다).
    `as_of`(패스 정정, 7.15절): 그 시각 기준으로 본다 — 지금은 반납·폐기된 불출이라도 그 시각에 불출 중(불출 시각 ≤ `as_of` ≤ 반납 시각)이었으면 통과하고,
    노출 한도는 `as_of`가 한도 시각 전이어야 한다. 나머지(용접사·분류·프로젝트·호기)는 같은 판정이다.
    """
    s = _s(session)
    at = _now(now)
    ok = {"ok": True, "code": None, "message": "", "confirm": False}

    def no(code_: str, msg: str) -> dict:
        return {"ok": False, "code": code_, "message": msg, "confirm": False}

    iss = s.get(WdConsIssue, issue_seq) if issue_seq else None
    welder = _welder_of_worker(s, welder_worker_seq)
    if iss is None or welder is None or iss.welder_seq != welder.welder_seq:
        return no("WD_CONS_NOT_ISSUED", "그 용접사에게 불출된(사용중) 용접재료가 아닙니다.")
    if as_of is None:
        if effective_status(s, iss, at) not in OPEN_STATUS:
            return no("WD_CONS_NOT_ISSUED", "그 용접사에게 불출된(사용중) 용접재료가 아닙니다.")
        exposed = effective_status(s, iss, at) == "한도초과"
    else:
        open_now = (_name(iss.status, s) or "") in OPEN_STATUS
        in_use = iss.issued_at <= as_of and (open_now if iss.returned_at is None and open_now else (iss.returned_at is not None and as_of <= iss.returned_at))
        if not in_use:
            return no("WD_CONS_NOT_ISSUED", "그 시각에 그 용접사에게 불출 중이던 용접재료가 아닙니다.")
        exposed = iss.limit_at is not None and as_of >= iss.limit_at
    if exposed:
        return no("WD_CONS_EXPOSED", "용접재료 노출 한도를 넘었습니다. 반납·재건조하십시오.")
    cons = s.get(WdConsumable, iss.cons_seq)
    if filler_class and cons and cons.aws_class != filler_class:
        return no("WD_WPS_FILLER", f"재료 분류 {cons.aws_class}이(가) WPS 조합의 {filler_class}와 다릅니다.")
    wo = wo_get(wo_seq, session=s)
    # 7.7절: 프로젝트·호기가 같아야 한다 — 불출 쪽이 비어 있다고 대조를 건너뛰지 않는다(공용 재료를 허용하는 문장이 없다, 12절)
    if wo is None or (iss.pjt_no or None) != (wo.get("pjt_no") or None) or (iss.unit_no or None) != (wo.get("unit_no") or None):
        return no("WD_CONS_PROJECT", "불출된 재료의 프로젝트·호기가 작업지시와 다릅니다.")
    return {**ok, "confirm": iss.wo_seq != wo_seq}


# ================================================================ 건조 기록 (5.17절)


def cons_dry_record(tag_seq: int, act_kind: str, oven_no: str, temp_c: Any, *, qty: Any = None, start_at: datetime | None = None,
                    end_at: datetime | None = None, oven_gauge_no: str | None = None, remark: str | None = None,
                    by_worker: int | None = None, term_seq: int | None = None, now: datetime | None = None,
                    session: Session | None = None) -> tuple[WdConsDry, str | None]:
    """건조·보관 투입·꺼냄 기록(5.17절). 돌려주는 값은 `(행, 교정 경고 문장 또는 None)`.

    규칙: ① 건조가 필요한 재료만(422 `dry_not_required`), 식별표는 `대조완료`·출고취소 아님(409 `cons_unavailable`).
    ② `건조`는 시작·끝이 필요하고 온도 ≥ 기준 온도, 시간 ≥ 기준 시간(422 `dry_condition`). ③ 새 `건조`의 재건조 횟수가 `redry_max`를 넘으면 막고
    폐기를 안내한다(409 `redry_limit`). `보관투입`은 앞선 유효 `건조`가, `꺼냄`은 앞선 `보관투입`이 있어야 한다(409 `not_dried`·`not_in_oven`).
    ④ `건조`·`보관투입` 저장 때 `oven_gauge_no`가 있으면 05 `gauge_valid(번호, 오늘)`를 부르고, 거짓이면 막지 않고 `gauge_warn`을 켜고 경고 문장을 돌려준다.
    """
    s = _s(session)
    at = _now(now)
    tag = _tag_or_404(s, tag_seq)
    cons = cons_of_tag(s, tag)
    if cons is None:
        raise Conflict("용접재료 기준(04-07)에 없는 품목입니다.", code="cons_unavailable", reasons=["용접재료 기준 없음 — 04-07"])
    if not cons.dry_required:
        raise Invalid("건조가 필요한 재료가 아닙니다(04-07 기준).", code="dry_not_required")
    st = _name(tag.status, s)
    if st != "대조완료":
        raise Conflict(f"식별표가 대조완료가 아닙니다({st}). 03에서 용해번호를 대조하십시오.", code="cons_unavailable", reasons=[f"식별표 상태 {st}"])
    iss = s.get(MtIssue, tag.issue_seq) if tag.issue_seq else None
    if iss is not None and _name(iss.recv_status, s) == "출고취소":
        raise Conflict("출고취소된 Lot입니다.", code="cons_unavailable", reasons=["출고취소된 Lot"])
    kind = _name(act_kind, s) if (act_kind or "").isdigit() else act_kind
    if kind not in ("건조", "보관투입", "꺼냄"):
        raise Invalid("동작은 건조·보관투입·꺼냄 중 하나입니다.", code="invalid_act")
    oven = (oven_no or "").strip()
    if not oven:
        raise Invalid("오븐 번호를 넣으십시오.", code="oven_required")
    try:
        temp = int(Decimal(str(temp_c)))
    except (InvalidOperation, ValueError):
        raise Invalid("온도를 숫자로 넣으십시오.", code="invalid_temp") from None
    q = _d(tag.qty) if qty in (None, "") else _dec(qty)
    if q <= 0 or q > _d(tag.qty):
        raise Invalid(f"수량은 0보다 크고 식별표 수량 {_fmt_qty(_d(tag.qty))} 이하여야 합니다.", code="invalid_qty")
    start = (start_at or at).replace(microsecond=0)
    end = end_at.replace(microsecond=0) if end_at else None
    rows = _dry_rows(s, tag_seq)
    kd, kh, ko = (_sy.code("4513", n, session=s) for n in ("건조", "보관투입", "꺼냄"))
    redry_count = sum(1 for r in rows if r.act_kind == kd)
    if kind == "건조":
        if end is None:
            raise Invalid("건조는 시작과 끝 시각을 모두 넣어야 합니다.", code="dry_condition")
        if end <= start:
            raise Invalid("건조 끝 시각이 시작보다 늦어야 합니다.", code="dry_condition")
        if cons.dry_temp_c is not None and temp < cons.dry_temp_c:
            raise Invalid(f"건조 온도 {temp}°C가 기준 {cons.dry_temp_c}°C보다 낮습니다.", code="dry_condition")
        hours = Decimal(str((end - start).total_seconds())) / Decimal(3600)
        if cons.dry_hours is not None and hours + Decimal("0.0001") < _d(cons.dry_hours):
            raise Invalid(f"건조 시간 {hours:.2f}시간이 기준 {_fmt_qty(_d(cons.dry_hours))}시간보다 짧습니다.", code="dry_condition")
        if cons.redry_max is not None and redry_count > cons.redry_max:
            raise Conflict(f"재건조 한도({cons.redry_max}회)를 넘었습니다. 이 재료는 폐기하십시오.", code="redry_limit")
    else:
        end = None
        last_valid = next((r for r in reversed(rows) if _dry_valid(r, cons, kd)), None)
        if kind == "보관투입" and last_valid is None:
            raise Conflict("유효한 건조 기록이 없어 보관 오븐에 넣을 수 없습니다. 먼저 건조하십시오.", code="not_dried")
        if kind == "꺼냄" and not any(r.act_kind == kh for r in rows):
            raise Conflict("보관 오븐에 넣은 기록이 없습니다.", code="not_in_oven")
    warn_text = None
    gauge = (oven_gauge_no or "").strip() or None
    if kind in ("건조", "보관투입") and gauge:
        warn_text = _gauge_warning(gauge, at.date())
    row = WdConsDry(plant_seq=tag.plant_seq, tag_seq=tag_seq, cons_seq=cons.cons_seq, act_kind=_sy.code("4513", kind, session=s),
                    oven_no=oven[:30], oven_gauge_no=gauge, gauge_warn=warn_text is not None, qty=q, temp_c=temp, start_at=start,
                    end_at=end, redry_count=redry_count, by_worker=by_worker or 0, term_seq=term_seq,
                    remark=(remark or None))
    s.add(row)
    s.flush()
    return row, warn_text


def _gauge_warning(gauge_no: str, d: date) -> str | None:
    """05 `gauge_valid`가 거짓이면 경고 문장. 05가 아직 없으면(`NotImplementedError`) 경고하지 않는다."""
    try:
        from ..cl.services import gauge_valid

        r = gauge_valid(gauge_no, d)
    except NotImplementedError:
        return None
    return None if r.get("valid") else "오븐 온도계 교정 만료 — 05-15"


# ================================================================ 보이기용 묶음 (화면·POP이 같이 쓴다)


def issue_rows(s: Session, issues: list[WdConsIssue], now: datetime | None = None) -> list[dict]:
    """불출 행들을 보이는 모양으로(5.6·5.16절). 이름·번호는 한 번에 모아 읽는다."""
    at = _now(now)
    if not issues:
        return []
    tags = {t.tag_seq: t for t in s.scalars(select(MtIdtag).where(MtIdtag.tag_seq.in_({i.tag_seq for i in issues})))}
    cons = {c.cons_seq: c for c in s.scalars(select(WdConsumable).where(WdConsumable.cons_seq.in_({i.cons_seq for i in issues})))}
    welders = {w.welder_seq: w for w in s.scalars(select(WdWelder).where(WdWelder.welder_seq.in_({i.welder_seq for i in issues})))}
    wseqs = {w.worker_seq for w in welders.values()} | {i.issued_by for i in issues if i.issued_by}
    names = {w: n for w, n in s.execute(select(MdWorker.worker_seq, MdWorker.worker_name).where(MdWorker.worker_seq.in_(wseqs or {-1})))}
    wos = {}
    from ..wo.models import WoWorkorder

    for w in s.scalars(select(WoWorkorder).where(WoWorkorder.wo_seq.in_({i.wo_seq for i in issues}))):
        wos[w.wo_seq] = w.erp_wo_no
    terms = {t.term_seq: t.term_no for t in s.scalars(select(SyPopTerminal).where(SyPopTerminal.term_seq.in_(
        {i.term_seq for i in issues if i.term_seq} or {-1})))}
    passes = dict(s.execute(select(WdWeldPass.cons_issue_seq, func.count()).where(
        WdWeldPass.cons_issue_seq.in_({i.issue_seq for i in issues})).group_by(WdWeldPass.cons_issue_seq)).all())
    out = []
    for i in issues:
        t, c, w = tags.get(i.tag_seq), cons.get(i.cons_seq), welders.get(i.welder_seq)
        st = effective_status(s, i, at)
        usage = _d(i.qty_issued) - _d(i.qty_returned) - _d(i.qty_scrapped) if st not in OPEN_STATUS else None
        out.append({
            "issue_seq": i.issue_seq, "tag_seq": i.tag_seq, "tag_no": t.tag_no if t else None, "item_seq": t.item_seq if t else None,
            "aws_class": c.aws_class if c else None, "dia_mm": c.dia_mm if c else None, "lot_no": t.lot_no if t else None,
            "heat_no": t.heat_no if t else None, "dry_required": bool(c and c.dry_required),
            "welder_seq": i.welder_seq, "worker_seq": w.worker_seq if w else None, "stamp_no": w.stamp_no if w else None,
            "worker_name": names.get(w.worker_seq) if w else None, "wo_seq": i.wo_seq, "erp_wo_no": wos.get(i.wo_seq),
            "crew_seq": i.crew_seq, "qty_issued": i.qty_issued, "unit_cd": i.unit_cd, "issued_at": i.issued_at,
            "issued_by": i.issued_by, "issued_by_nm": names.get(i.issued_by), "container_no": i.container_no, "limit_at": i.limit_at,
            "limit_min": limit_minutes(i, at) if st in OPEN_STATUS else None, "qty_returned": i.qty_returned,
            "qty_scrapped": i.qty_scrapped, "returned_at": i.returned_at, "usage_qty": usage, "redry_needed": i.redry_needed,
            "status": _sy.code("4512", st, session=s) if st else i.status, "status_name": st, "self_issue": i.self_issue,
            "term_no": terms.get(i.term_seq), "pass_count": int(passes.get(i.issue_seq, 0)), "pjt_no": i.pjt_no, "unit_no": i.unit_no,
            "scrap_reason": i.scrap_reason, "limit_extend_reason": i.limit_extend_reason, "remark": i.remark,
        })
    return out


def tag_view(s: Session, tag: MtIdtag, now: datetime | None = None) -> dict:
    """용접재료 식별표를 보이는 모양으로(5.6·5.16절): 품명·분류·지름·Lot·제조 Lot·상태·건조 상태·불출 가능 수량 + 판정."""
    cons = cons_of_tag(s, tag, active_only=False)
    item = s.get(MdItem, tag.item_seq)
    tot = tag_totals(s, tag.tag_seq)
    av = cons_available(tag.tag_seq, session=s)
    ds = dry_summary(s, tag, cons if cons is not None and cons.use_yn else None)
    return {
        "tag_seq": tag.tag_seq, "tag_no": tag.tag_no, "plant_seq": tag.plant_seq, "item_seq": tag.item_seq,
        "item_no": item.item_no if item else None, "item_name": item.item_name if item else None, "cons_seq": cons.cons_seq if cons else None,
        "aws_class": cons.aws_class if cons else None, "dia_mm": cons.dia_mm if cons else None, "lot_no": tag.lot_no, "heat_no": tag.heat_no,
        "pjt_no": tag.pjt_no, "unit_no": tag.unit_no, "status": tag.status, "status_name": _name(tag.status, s), "qty": tag.qty,
        "unit_cd": tag.unit_cd, "in_use_qty": tot["in_use"], "returned_total": tot["returned"], "scrapped_total": tot["scrapped"],
        "avail_qty": av["qty"], "ok": av["ok"], "reasons": av["reasons"], "dry_required": ds["dry_required"],
        "dry_text": ds["text"], "last_dry_at": ds["last_dry_at"], "in_oven": ds["in_oven"], "redry_count": ds["redry_count"],
        "exposure_hours": exposure_hours_of(s, cons) if cons is not None and cons.dry_required else None,
    }


# ================================================================ 04-07 기준 검사 (5.15절)


def cons_validate_base(row: dict, s: Session, errs, block: str, i: int, *, cons_seq: int | None = None) -> None:
    """기준 행 하나의 입력 검사. `errs`는 `plant_common.errors.Errors`. 규칙 ①(품목당 한 행)·②(건조 필요면 온도·시간)."""
    item_seq = row.get("item_seq")
    if item_seq in (None, ""):
        return  # 필수 검사는 라우터가 이미 했다
    if s.get(MdItem, int(item_seq)) is None:
        errs.add(block, i, "item_seq", "없는 품목입니다.")
    else:
        dup = s.scalars(select(WdConsumable).where(WdConsumable.item_seq == int(item_seq))).first()
        if dup is not None and dup.cons_seq != cons_seq:
            errs.add(block, i, "item_seq", "이 품목의 용접재료 기준이 이미 있습니다(품목 하나에 기준 행 하나).")
    try:
        if _d(row.get("dia_mm")) <= 0:
            errs.add(block, i, "dia_mm", "지름은 0보다 커야 합니다.")
    except (InvalidOperation, ValueError):
        errs.add(block, i, "dia_mm", "지름을 숫자로 넣으십시오.")
    forms = {c["code"] for c in _sy.code_list("4511", session=s)}
    if row.get("form") and row["form"] not in forms:
        errs.add(block, i, "form", "형태가 4511 코드에 없습니다.")
    procs = [p for p in str(row.get("processes") or "").split(",") if p.strip()]
    ok_procs = {c["code"] for c in _sy.code_list("4501", session=s)}
    if not procs:
        errs.add(block, i, "processes", "쓰는 프로세스를 하나 이상 고르십시오.")
    elif any(p.strip() not in ok_procs for p in procs):
        errs.add(block, i, "processes", "쓰는 프로세스가 4501 코드에 없습니다.")
    dry = row.get("dry_required") in (True, 1, "1", "true", "True")
    if dry:
        for name, label in (("dry_temp_c", "건조 온도"), ("dry_hours", "건조 시간")):
            v = row.get(name)
            if v in (None, "") or _positive(v) is False:
                errs.add(block, i, name, f"건조가 필요하면 {label}을(를) 0보다 큰 수로 넣어야 합니다.")
        v = row.get("exposure_hours")
        if v not in (None, "") and _positive(v) is False:
            errs.add(block, i, "exposure_hours", "노출 한도는 0보다 큰 수여야 합니다.")
    for name, label in (("hold_oven_temp_c", "보관 오븐 온도"), ("quiver_temp_c", "휴대 건조통 온도"), ("redry_max", "재건조 한도")):
        v = row.get(name)
        if v not in (None, ""):
            try:
                if int(Decimal(str(v))) < 0:
                    errs.add(block, i, name, f"{label}은(는) 0 이상이어야 합니다.")
            except (InvalidOperation, ValueError):
                errs.add(block, i, name, f"{label}을(를) 숫자로 넣으십시오.")


def _positive(v: Any) -> bool | None:
    try:
        return Decimal(str(v)) > 0
    except (InvalidOperation, ValueError):
        return False


def cons_has_records(s: Session, cons_seq: int) -> bool:
    """기준에 불출·건조 기록이 있는가(있으면 행을 지울 수 없다. 5.15절 [행삭제])."""
    return bool(s.scalar(select(func.count()).select_from(WdConsIssue).where(WdConsIssue.cons_seq == cons_seq))
                or s.scalar(select(func.count()).select_from(WdConsDry).where(WdConsDry.cons_seq == cons_seq)))


def crew_roster_welders(s: Session, crew_seq: int, d: date | datetime | None = None) -> list[dict]:
    """작업반 명단(그날)의 등록(`사용`) 용접사: `[{worker_seq, welder_seq, stamp_no, worker_name}]` (P04-06 받는 용접사 목록)."""
    members = [m["worker_seq"] for m in crew_members(crew_seq, d, session=s)]
    if not members:
        return []
    used = _sy.code("4517", "사용", session=s)
    q = (select(WdWelder, MdWorker.worker_name).join(MdWorker, MdWorker.worker_seq == WdWelder.worker_seq)
         .where(WdWelder.worker_seq.in_(members), WdWelder.status == used).order_by(WdWelder.stamp_no))
    return [{"worker_seq": w.worker_seq, "welder_seq": w.welder_seq, "stamp_no": w.stamp_no, "worker_name": n} for w, n in s.execute(q)]


def crew_of(s: Session, crew_seq: int) -> MdCrew | None:
    return s.get(MdCrew, crew_seq)
