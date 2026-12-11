"""05 부적합의 처리 — MES 05 4.4절(흐름·상태), 7.11절(발행), 7.12절(처리유형·동의·승인), 7.13절(재작업지시 연결·보수 허락),
7.14절(보수 진행·재검사·종결·재개), 7.15절(IF-MES-07 쌓기는 `outbound.py`), 7.19절(즉시 알림), 6.6절 `nc_ncr`·`nc_ncr_target`·`nc_consent`·`nc_ncr_hist`.

세션 규약은 `mes/core.py` 머리말과 같다(커밋하지 않는다, 부른 쪽 트랜잭션). 거절은 `NcReject`(`common.py`). 이 파일은 `mes.core`를 import하지 않는다.

## 상태 (6036 상태 / 5515 세부 진행, 4.4절)

```
(초안) — / 초안 ─[발행 NC.ISSUE]→ 발행 / 결정대기 (IF-MES-07)
결정대기 ─[처리유형 결정 NC.DECIDE]→ 동의대기(공인검사원 회부 필요) / 승인대기(발주처) / (필요 없음) ↓
동의·승인 모두 동의 → 처리중 / 재작업지시대기(재작업·보수) · 종결대기(특채) · 폐기처리대기(폐기)   (IF-MES-07, 처리유형확정 1, NC-DECIDED)
재작업지시대기 ─(02 IF-MES-08 → ncr_rework_linked)→ 보수대기 ─(NC.WATCH: 04 보수중)→ 보수중 ─(NC.WATCH: 모든 대상 용접완료)→
  재검사대기 / 재검사대기 (IF-MES-07, NC-RETEST, 재검사 요청) ─(재검사 합격)→ 재검사대기 / 종결대기 (NC-CLOSE-READY)
                                                          └(재검사 불합격)→ 처리중 / 결정대기 (IF-MES-07, 다음 차수를 다시 결정)
폐기처리대기 ─[폐기 확인]→ 처리중 / 종결대기
종결대기 ─[종결 NC.DECIDE, 처리완료]→ 종결 / 종결 (IF-MES-07, NC-CLOSED).  어느 미결 상태에서든 [종결, 부적합아님(사유★)]
종결 ─[재개 NC.DECIDE, 사유★]→ 처리중 / 결정대기 (IF-MES-07)
```

## 정한 것 (12절에 적음)

- 처리유형확정(`disp_confirmed`)과 쌓는 때: `outbound.py` 머리말. 결정만 하고 동의를 기다리는 동안(상태 `발행`)은 IF-MES-07을 쌓지 않는다(7.20절 견본의 01-12 10:40 "—").
- 자동 초안의 중복: 같은 발견 검사·같은 대상(이음은 이음 키, 그 밖은 대상 번호)의 미결 부적합이 있으면 `초안`은 그것을 돌려주고, `발행`은 그 초안을 발행한다
  (검사 확정의 자동 초안 뒤 POP P05-07이 같은 맥락으로 [발행]을 누르는 흐름).
- 초안 지우기: 검사 기록이 가리키지 않는 초안만. 검사 기록이 가리키는 초안은 `부적합아님`으로 닫는다(상태는 NULL 그대로 — ERP로 가지 않음).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..md.models import MdDefectCause, MdDefectType, MdItem
from ..qi.common import files_in, put_files
from ..sy import services as _sy
from ..wo.models import WoPlan, WoWorkorder
from .common import (
    DECIDING, DISP_KINDS, FUNC_CONSENT, FUNC_DECIDE, FUNC_DRAFT, FUNC_ISSUE, NO_WO_MSG, REPAIRING, TARGET_KINDS, Actor, NcReject,
    actor_of_ctx, cd, code_of, env_kinds, group_users, leader_user, log, need, nm, notify, now, quality_crews, sess, src_of, today, who_of,
)
from .models import NcConsent, NcNcr, NcNcrHist, NcNcrTarget
from .outbound import enqueue_ncr

AGREE = ("동의", "조건부동의")
KIND_AI, KIND_OWNER_SPECIAL, KIND_OWNER_REPAIR = "공인검사원회부", "발주처특채승인", "발주처보수동의"


# ================================================================ 공통


def load(key: int | str | None, s: Session, *, lock: bool = False) -> NcNcr:
    """키(int) 또는 부적합번호(str) → 행. 없으면 `not_found`."""
    n = None
    if key is not None and not isinstance(key, bool):
        if isinstance(key, int) or (isinstance(key, str) and key.isdigit() and not key.startswith("NCR")):
            q = select(NcNcr).where(NcNcr.ncr_seq == int(key))
        else:
            q = select(NcNcr).where(NcNcr.ncr_no == str(key).strip())
        n = s.scalars(q.with_for_update() if lock else q).first()
    if n is None:
        raise NcReject("not_found", f"부적합을 찾을 수 없습니다: {key}")
    return n


def step_of(n: NcNcr, s: Session) -> str | None:
    return nm(n.detail_step, s)


def status_of(n: NcNcr, s: Session) -> str | None:
    return nm(n.status, s)


def targets_of(n: NcNcr, s: Session) -> list[NcNcrTarget]:
    return list(s.scalars(select(NcNcrTarget).where(NcNcrTarget.ncr_seq == n.ncr_seq).order_by(NcNcrTarget.serl)))


def _set(n: NcNcr, s: Session, step: str, status: str | None | bool = False) -> None:
    """세부 진행(과 상태). `status=False`면 상태를 그대로 둔다."""
    n.detail_step = cd("5515", step, s)
    if status is not False:
        n.status = cd("6036", status, s) if status else None


def hist(n: NcNcr, event: str, s: Session, a: Actor | None, frm: tuple[str | None, str | None] | None = None, *, reason: str | None = None,
         seq_no: int | None = None, ref_text: str | None = None, changes: Any = None, src: str | None = None) -> NcNcrHist:
    fs, fp = frm if frm else (n.status, n.detail_step)
    h = NcNcrHist(ncr_seq=n.ncr_seq, event=cd("5521", event, s), from_status=fs, to_status=n.status, from_step=fp, to_step=n.detail_step,
                  changes=json.dumps(changes, ensure_ascii=False, default=str) if changes else None, reason=(reason or None) and reason[:200],
                  seq_no=seq_no, ref_text=(ref_text or None) and str(ref_text)[:100], by_user=a.user_seq if a else None,
                  by_worker=a.worker_seq if a else None, src=src or src_of(a), at=now())
    s.add(h)
    s.flush()
    return h


def _frm(n: NcNcr) -> tuple[str | None, str | None]:
    return n.status, n.detail_step


def _target(n: NcNcr) -> dict:
    return {"plant_seq": n.plant_seq, "ref_table": "nc_ncr", "ref_seq": n.ncr_seq, "sec_grade": n.sec_grade}


def _wo(wo_seq: int | None, s: Session) -> WoWorkorder | None:
    return s.get(WoWorkorder, wo_seq) if wo_seq else None


def _user_of(worker_seq: int | None, s: Session) -> list[tuple[str, int]]:
    u = _sy.user_of_worker(worker_seq, session=s) if worker_seq else None
    return [("U", u)] if u else []


def _merge(n: NcNcr) -> str | None:
    return f"NCR:{n.ncr_no}" if n.ncr_no else None


def _defect_type(v: Any, s: Session) -> int | None:
    if v in (None, ""):
        return None
    if isinstance(v, int) or (isinstance(v, str) and v.isdigit()):
        r = s.get(MdDefectType, int(v))
    else:
        r = s.scalars(select(MdDefectType).where((MdDefectType.defect_type_cd == str(v).strip()) | (MdDefectType.defect_type_name == str(v).strip()))).first()
    if r is None:
        raise NcReject("bad_value", f"없는 불량유형입니다: {v}", {"field": "defect_type_seq"})
    return r.defect_type_seq


def _defect_cause(v: Any, s: Session) -> int | None:
    if v in (None, ""):
        return None
    if isinstance(v, int) or (isinstance(v, str) and v.isdigit()):
        r = s.get(MdDefectCause, int(v))
    else:
        r = s.scalars(select(MdDefectCause).where((MdDefectCause.defect_cause_cd == str(v).strip()) | (MdDefectCause.defect_cause_name == str(v).strip()))).first()
    if r is None:
        raise NcReject("bad_value", f"없는 불량원인입니다: {v}", {"field": "defect_cause_seq"})
    return r.defect_cause_seq


def _qty(v: Any, default: Decimal = Decimal("1")) -> Decimal:
    if v in (None, ""):
        return default
    try:
        d = Decimal(str(v))
    except InvalidOperation:
        raise NcReject("bad_value", f"수량이 숫자가 아닙니다: {v}", {"field": "qty"}) from None
    if d <= 0:
        raise NcReject("bad_value", "수량은 0보다 커야 합니다.", {"field": "qty"})
    return d


# ================================================================ 7.11절 대상 확인과 결함을 만든 작업지시


def _resolve_targets(raw: list[dict], found_wo_seq: int | None, s: Session, plants: set[int] | None = None) -> tuple[list[dict], set[int]]:
    """대상 행(`ctx.targets`) → `nc_ncr_target` 칸 dict 목록과 결함을 만든 작업지시 키 집합(7.11절 순서 2·3).
    `plants`가 주어지면 대상(이음·피스·식별표·생산Lot·PWHT차지)이 속한 공장이 그 안이 아닐 때 403 `forbidden`(정보는 돌려주지 않는다, 8.3절 공장 범위).
    각 행 dict에 대상의 공장 `plant_seq`(품목은 공장이 없어 None)를 싣는다."""
    from ..mt import services as mt_s
    from ..wd import services as wd_s

    rows, wos, seen = [], set(), set()
    for t in raw or []:
        if not t:
            continue
        kind = t.get("target_kind")
        kind = nm(kind, s) if (isinstance(kind, str) and len(kind) == 7 and kind.isdigit()) else (kind or "").strip()
        if kind not in TARGET_KINDS:
            raise NcReject("bad_target", f"대상 구분은 {', '.join(TARGET_KINDS)} 중 하나입니다({kind or '없음'}).")
        r = {"target_kind": kind, "joint_seq": None, "piece_seq": None, "tag_seq": None, "prod_lot_seq": None, "item_seq": t.get("item_seq"),
             "charge_seq": None, "target_no": (t.get("target_no") or "").strip() or None, "defect_rev": t.get("defect_rev"),
             "qty": _qty(t.get("qty")), "jt_name": None}
        wo, tplant = None, None
        if kind == "이음":
            j = wd_s.joint_get(int(t["joint_seq"]) if t.get("joint_seq") else (r["target_no"] or None), session=s)
            if j is None or j.get("is_void"):
                raise NcReject("bad_target", f"{r['target_no'] or t.get('joint_seq')}은(는) 없거나 무효인 이음입니다.")
            rev = int(t["defect_rev"]) if t.get("defect_rev") not in (None, "") else int(j["repair_rev"] or 0)
            r.update(joint_seq=j["joint_seq"], target_no=j["joint_no"], defect_rev=rev, item_seq=j["item_seq"], jt_name=j.get("jt_name"), qty=Decimal("1"))
            tplant = j.get("plant_seq")
            wo = next((w["wo_seq"] for w in j.get("works") or [] if w["repair_rev"] == rev), None) or j["wo_seq"]
        elif kind == "피스":
            p = mt_s.mt_piece_get(int(t["piece_seq"]) if t.get("piece_seq") else r["target_no"], session=s)
            if p is None:
                raise NcReject("bad_target", f"없는 피스입니다: {r['target_no'] or t.get('piece_seq')}")
            from ..mt.models import MtCut, MtPiece

            pc = s.get(MtPiece, p["piece_seq"])
            cut = s.get(MtCut, pc.cut_seq) if pc is not None else None
            r.update(piece_seq=p["piece_seq"], target_no=p["piece_no"], item_seq=p.get("item_seq"), defect_rev=None)
            tplant = pc.plant_seq if pc is not None else None
            wo = cut.wo_seq if cut is not None else found_wo_seq
        elif kind == "식별표":
            g = mt_s.mt_tag_get(int(t["tag_seq"]) if t.get("tag_seq") else r["target_no"], session=s)
            if g is None:
                raise NcReject("bad_target", f"없는 식별표입니다: {r['target_no'] or t.get('tag_seq')}")
            r.update(tag_seq=g["tag_seq"], target_no=g["tag_no"], item_seq=g.get("item_seq"), defect_rev=None)
            tplant = g.get("plant_seq")
            wo = found_wo_seq  # 구매 자재: 만든 작업지시가 없다(7.11절 3)
        elif kind == "생산Lot":
            from ..mt.models import MtProdLot

            lot = s.get(MtProdLot, int(t["prod_lot_seq"])) if t.get("prod_lot_seq") else (
                s.scalars(select(MtProdLot).where(MtProdLot.lot_no == r["target_no"])).first() if r["target_no"] else None)
            if lot is None:
                raise NcReject("bad_target", f"없는 생산 Lot입니다: {r['target_no'] or t.get('prod_lot_seq')}")
            r.update(prod_lot_seq=lot.prod_lot_seq, target_no=lot.lot_no, item_seq=lot.item_seq, defect_rev=None)
            tplant = lot.plant_seq
            wo = lot.last_wo_seq or found_wo_seq
        elif kind == "품목":
            it = s.get(MdItem, int(t["item_seq"])) if t.get("item_seq") else (
                s.scalars(select(MdItem).where(MdItem.item_no == r["target_no"])).first() if r["target_no"] else None)
            if it is None:
                raise NcReject("bad_target", f"없는 품목입니다: {r['target_no'] or t.get('item_seq')}")
            r.update(item_seq=it.item_seq, target_no=it.item_no, defect_rev=None)
            wo = found_wo_seq
        else:  # PWHT차지
            from ..ht.models import HtCharge, HtChargeItem

            ch = s.get(HtCharge, int(t["charge_seq"])) if t.get("charge_seq") else (
                s.scalars(select(HtCharge).where(HtCharge.charge_no == r["target_no"])).first() if r["target_no"] else None)
            if ch is None:
                raise NcReject("bad_target", f"없는 PWHT 차지입니다: {r['target_no'] or t.get('charge_seq')}")
            ci = s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq).order_by(HtChargeItem.line_no)).first()
            r.update(charge_seq=ch.charge_seq, target_no=ch.charge_no, item_seq=r["item_seq"] or (ci.item_seq if ci else None), defect_rev=None)
            tplant = ch.plant_seq
            wo = ci.wo_seq if ci is not None else found_wo_seq
        if plants is not None and tplant is not None and tplant not in plants:
            raise NcReject("forbidden", "이 공장의 대상이 아닙니다.")
        dup_key = (kind, r["joint_seq"] or r["piece_seq"] or r["tag_seq"] or r["prod_lot_seq"] or r["charge_seq"] or r["target_no"], r["defect_rev"])
        if dup_key in seen:  # 같은 대상이 두 번이면 보수 차수가 두 번 열려 02 수신이 되돌아간다
            raise NcReject("bad_target", f"같은 대상이 두 번 들어 있습니다: {r['target_no']}")
        seen.add(dup_key)
        r["plant_seq"] = tplant
        if wo:
            wos.add(int(wo))
        rows.append(r)
    return rows, wos


def _target_text(rows: list[dict]) -> str:
    """대상 글(7.11절 순서 5): 이음 = `jt_name` + 이음번호(예 "원주 용접부 HPEV-CW-017"), 그 밖 = 구분 이름 + 번호. 여럿이면 "외 n"."""
    r = rows[0]
    head = f"{r['jt_name'] or '이음'} {r['target_no']}" if r["target_kind"] == "이음" else f"{r['target_kind']} {r['target_no']}"
    return (head + (f" 외 {len(rows) - 1}" if len(rows) > 1 else ""))[:200]


def _put_targets(n: NcNcr, rows: list[dict], s: Session) -> None:
    for t in targets_of(n, s):
        s.delete(t)
    s.flush()
    for serl, r in enumerate(rows, start=1):
        s.add(NcNcrTarget(ncr_seq=n.ncr_seq, serl=serl, target_kind=cd("5516", r["target_kind"], s), joint_seq=r["joint_seq"],
                          piece_seq=r["piece_seq"], tag_seq=r["tag_seq"], prod_lot_seq=r["prod_lot_seq"], item_seq=r["item_seq"],
                          charge_seq=r["charge_seq"], target_no=(r["target_no"] or "")[:40], defect_rev=r["defect_rev"], qty=r["qty"]))
    s.flush()


def _found(ctx: dict, s: Session) -> tuple[int | None, int | None]:
    """(발견 검사 키, 발견한 작업지시) — 발견한 작업지시는 그 검사의 작업지시(7.11절 순서 4, C5), 검사가 없으면 맥락의 작업지시."""
    from ..qi.models import QiInsp

    fi = ctx.get("found_insp_seq")
    i = s.get(QiInsp, int(fi)) if fi else None
    if fi and i is None:
        raise NcReject("bad_value", f"없는 발견 검사입니다: {fi}", {"field": "found_insp_seq"})
    return (i.insp_seq if i else None), (i.wo_seq if i else (int(ctx["wo_seq"]) if ctx.get("wo_seq") else None))


def _tkey(joint_seq: int | None, target_no: str | None) -> Any:
    return joint_seq or target_no


def _same_open(found_insp_seq: int | None, rows: list[dict], s: Session, *, wo_seq: int | None = None, group: bool = False) -> NcNcr | None:
    """같은 발견 검사의 미결 부적합(초안 포함, 종결 제외) 가운데 **이어 쓸 것** — 자동 초안과 POP [발행]의 중복을 막는다(7.11절 묶는 단위: 검사별·작업지시별).

    - 요청 대상(이음은 이음 키, 그 밖은 대상 번호)이 하나라도 겹치면 그 부적합(번호가 낮은 것)이다 — 대상이 일부만 겹쳐도 새로 만들지 않는다.
    - `group`(검사 불합격 자동 초안)이면 겹치지 않아도 같은 발견 검사·같은 결함 작업지시의 **초안**이 있으면 그것이다(이음마다 초안을 만들지 않고 한 초안에 대상을 더한다).
    """
    if not found_insp_seq:
        return None
    closed = cd("5515", "종결", s)
    draft = cd("5515", "초안", s)
    want = {_tkey(r["joint_seq"], r["target_no"]) for r in rows}
    first_group = None
    for n in s.scalars(select(NcNcr).where(NcNcr.found_insp_seq == found_insp_seq, NcNcr.detail_step != closed).order_by(NcNcr.ncr_seq)):
        have = {_tkey(t.joint_seq, t.target_no) for t in targets_of(n, s)}
        if have & want:
            return n
        if group and n.detail_step == draft and (wo_seq is None or n.wo_seq == wo_seq) and first_group is None:
            first_group = n
    return first_group


def _add_targets(n: NcNcr, rows: list[dict], a: Actor | None, s: Session) -> list[str]:
    """초안·결정대기 부적합에 아직 없는 대상 행을 더한다(대상 글·수량·내용 갱신, 이력 `수정`). 더한 대상 번호 목록."""
    have = {_tkey(t.joint_seq, t.target_no) for t in targets_of(n, s)}
    new = [r for r in rows if _tkey(r["joint_seq"], r["target_no"]) not in have]
    if not new:
        return []
    cur = targets_of(n, s)
    serl = max((t.serl for t in cur), default=0)
    for r in new:
        serl += 1
        s.add(NcNcrTarget(ncr_seq=n.ncr_seq, serl=serl, target_kind=cd("5516", r["target_kind"], s), joint_seq=r["joint_seq"], piece_seq=r["piece_seq"],
                          tag_seq=r["tag_seq"], prod_lot_seq=r["prod_lot_seq"], item_seq=r["item_seq"], charge_seq=r["charge_seq"],
                          target_no=(r["target_no"] or "")[:40], defect_rev=r["defect_rev"], qty=r["qty"]))
    s.flush()
    total = len(cur) + len(new)
    head = (n.target_text or "").split(" 외 ")[0]
    frm = _frm(n)
    n.target_text = (head + (f" 외 {total - 1}" if total > 1 else ""))[:200]
    n.qty = Decimal(str(n.qty)) + sum((r["qty"] for r in new), Decimal("0"))
    names = [r["target_no"] for r in new]
    hist(n, "수정", s, a, frm, changes=[{"field": "targets", "before": None, "after": names}], reason="같은 발견 검사의 대상 추가")
    return names


# ================================================================ 7.11절 ncr_create


def ncr_create(ctx: dict, data: dict, act: str, *, session: Session | None = None) -> dict:
    """신고·발행(`services.ncr_create`의 구현). 반환 `{ncr_seq, ncr_no, status, detail_step, status_name, detail_step_name, existing}`."""
    s = sess(session)
    if act not in ("초안", "발행"):
        raise NcReject("bad_act", f"act는 초안·발행 중 하나입니다({act}).")
    ctx = dict(ctx or {})
    data = dict(data or {})
    a = actor_of_ctx(ctx)
    auto = ctx.get("src") == "QI" and act == "초안"  # 검사 불합격 확정의 자동 초안(7.5·7.7절)은 확정한 사람의 기능과 따로다
    if not auto:  # 1
        need(a, FUNC_ISSUE if act == "발행" else FUNC_DRAFT, s, "부적합을 발행할" if act == "발행" else "부적합을 신고할")
    found_insp, found_wo = _found(ctx, s)
    scope = {int(p) for p in ctx["plant_scope"]} if ctx.get("plant_scope") is not None else None  # 부른 쪽이 허락한 공장(POP 단말 공장, 화면의 쓰기 공장)
    rows, wos = _resolve_targets(ctx.get("targets") or [], found_wo, s, scope)  # 2·3
    if not rows:
        raise NcReject("no_target", "부적합 대상을 하나 이상 넣으십시오.")
    if len(wos) > 1:
        raise NcReject("split_by_wo", "대상마다 결함을 만든 작업지시가 다릅니다. 작업지시별로 나눠 발행하십시오.",
                       {"wo_seqs": sorted(wos)})
    wo_seq = int(data["wo_seq"]) if data.get("wo_seq") else (next(iter(wos)) if wos else found_wo)
    w = _wo(wo_seq, s)
    dt = _defect_type(data.get("defect_type_seq") or data.get("defect_type_cd"), s)
    content = (data.get("content") or "").strip()
    via = code_of("5517", data.get("found_via") or ("검사" if found_insp else None), s, field="found_via")
    if w is None and any(r["target_kind"] in ("식별표", "품목") for r in rows):  # 입고 단계 자재 불량은 ERP 수입검사의 몫(6.6절 `wo_seq` NOT NULL, 7.11절 3)
        raise NcReject("missing_field", NO_WO_MSG, {"fields": ["wo_seq"]})
    miss = [f for f, v in (("wo_seq", w), ("defect_type_seq", dt), ("content", content), ("found_via", via)) if not v]
    if miss:  # 5
        raise NcReject("missing_field", "필수 항목이 빠졌습니다: " + ", ".join(miss), {"fields": miss})
    fw = _wo(found_wo, s)
    if fw is not None and fw.plant_seq != w.plant_seq:  # 키 둘(발견 작업지시·대상)의 소속 대조
        raise NcReject("bad_target", "대상이 발견한 작업지시와 다른 공장의 것입니다.")
    if scope is not None and w.plant_seq not in scope:  # 결함을 만든 작업지시가 부른 쪽의 공장 범위 밖(대상에서 공장을 정한 경우 포함)
        raise NcReject("forbidden", "이 공장의 부적합을 만들 권한이 없습니다.")
    if any(r.get("plant_seq") not in (None, w.plant_seq) for r in rows):  # 대상(이음·피스·식별표·Lot·차지)은 부적합과 같은 공장이어야 한다
        raise NcReject("bad_target", "대상이 결함을 만든 작업지시와 다른 공장의 것입니다.")
    dup = _same_open(found_insp, rows, s, wo_seq=w.wo_seq, group=(auto and act == "초안"))
    if dup is not None:
        added: list[str] = []
        if step_of(dup, s) == "초안":  # 대상이 더 오면 한 초안에 더한다(검사별·작업지시별 한 부적합)
            added = _add_targets(dup, rows, a, s)
            if added and content and content not in (dup.content or ""):
                dup.content = ((dup.content or "") + "\n" + content)[:1000]
        if act == "초안" or step_of(dup, s) != "초안":
            uncovered = [r["target_no"] for r in rows if _tkey(r["joint_seq"], r["target_no"]) not in {_tkey(t.joint_seq, t.target_no) for t in targets_of(dup, s)}]
            return {**_out(dup, s), "existing": True, "added": added, "uncovered": uncovered}
        return {**ncr_issue(dup.ncr_seq, a, data={**data, "content": content, "defect_type_seq": dt}, session=s), "existing": True, "added": added, "uncovered": []}
    t = now()
    n = NcNcr(ncr_no=None, plant_seq=w.plant_seq, status=None, detail_step=cd("5515", "초안", s), drafted_by=who_of(a), drafted_at=t,
              wo_seq=w.wo_seq, proc_seq=w.proc_seq, found_wo_seq=found_wo, found_insp_seq=found_insp, found_via=via,
              target_text=_target_text(rows), content=content[:1000], defect_type_seq=dt,
              defect_cause_seq=_defect_cause(data.get("defect_cause_seq") or data.get("defect_cause_cd"), s),
              proposed_disp=code_of("6035", data.get("proposed_disp"), s, field="proposed_disp", allowed=DISP_KINDS),
              lot_no=(data.get("lot_no") or None) and str(data["lot_no"]).strip()[:30],
              qty=_qty(data.get("qty"), Decimal(sum(r["qty"] for r in rows)) if rows else Decimal("1")),
              scrap_note=None, pjt_no=w.pjt_no, unit_no=w.unit_no, wbs_key=w.wbs_key, sec_grade=w.sec_grade, data_origin=w.data_origin)  # 8
    s.add(n)
    s.flush()
    _put_targets(n, rows, s)
    _attach(n, data, s)
    hist(n, "초안", s, a, (None, None), ref_text=ctx.get("src"))
    if act == "초안":  # 6
        _notify_draft(n, w, s)
        return {**_out(n, s), "existing": False}
    return {**ncr_issue(n.ncr_seq, a, session=s), "existing": False}  # 7


def _attach(n: NcNcr, data: dict, s: Session) -> None:
    """사진(01 `attach_put`): 묶음 키 `attach_group_seq` 또는 POP 본문 `files[{name, data_b64}]`."""
    from plant_common import attach as attachmod

    g = data.get("attach_group_seq")
    g = put_files(data.get("files"), group=int(g) if g else n.attach_group_seq, grade=n.sec_grade, table="nc_ncr", seq=n.ncr_seq, s=s)
    if g and g != n.attach_group_seq:
        attachmod.claim(int(g), "nc_ncr", n.ncr_seq, session=s)
        n.attach_group_seq = int(g)


def _out(n: NcNcr, s: Session) -> dict:
    return {"ncr_seq": n.ncr_seq, "ncr_no": n.ncr_no, "status": n.status, "detail_step": n.detail_step, "status_name": status_of(n, s),
            "detail_step_name": step_of(n, s), "target_text": n.target_text}


def _notify_draft(n: NcNcr, w: WoWorkorder, s: Session) -> None:
    """`NC-DRAFT`(검사원, 반장) — 7.11절 6. 반장 = 발견한 작업지시(없으면 결함 작업지시)의 작업반 반장."""
    fw = _wo(n.found_wo_seq, s) or w
    notify("NC-DRAFT", group_users("INSPECTOR", n.plant_seq, s) + leader_user(fw.crew_seq if fw else None, s), _target(n),
           {"wo_no": fw.erp_wo_no if fw else "", "target_text": n.target_text}, f"NC-DRAFT:{n.ncr_seq}", s=s)


def ncr_issue(ncr_seq: int, a: Actor | None, *, data: dict | None = None, session: Session | None = None) -> dict:
    """[발행](7.11절 7): 초안 → 번호 `next_no('NC_NCR', 발행일)`, 상태 `발행`, 세부 `결정대기`, 이력, IF-MES-07, `NC-ISSUED`."""
    s = sess(session)
    n = load(ncr_seq, s, lock=True)
    need(a, FUNC_ISSUE, s, "부적합을 발행할")
    if step_of(n, s) != "초안":
        raise NcReject("bad_state", f"초안만 발행합니다(지금 {step_of(n, s)}).")
    if data:
        _apply_edit(n, data, s)
    frm = _frm(n)
    d = today()
    n.ncr_no = _sy.next_no("NC_NCR", d, session=s)
    if not n.ncr_no:
        raise NcReject("bad_state", "부적합번호 채번 규칙(NC_NCR)이 자동생성이 아닙니다.")
    n.issue_date, n.issued_by = d, who_of(a)
    _set(n, s, "결정대기", "발행")
    seq = enqueue_ncr(n, s)
    hist(n, "발행", s, a, frm, seq_no=seq, ref_text=n.ncr_no)
    w = _wo(n.wo_seq, s)
    dt = s.get(MdDefectType, n.defect_type_seq)
    notify("NC-ISSUED", group_users("QAMGR", n.plant_seq, s) + group_users("PRODCTL", n.plant_seq, s) + leader_user(w.crew_seq if w else None, s),
           _target(n), {"ncr_no": n.ncr_no, "target_text": n.target_text, "defect_type": dt.defect_type_name if dt else "",
                        "proposed_disp": nm(n.proposed_disp, s) or "-"}, f"NC-ISSUED:{n.ncr_no}", merge_key=_merge(n), s=s)
    return _out(n, s)


EDIT_FIELDS = ("content", "defect_type_seq", "defect_cause_seq", "found_via", "proposed_disp", "lot_no", "qty", "targets", "attach_group_seq", "files")


def _apply_edit(n: NcNcr, data: dict, s: Session) -> list[dict]:
    """내용 고치기. 바뀐 칸 `[{field, before, after}]`."""
    ch: list[dict] = []

    def put(field: str, val: Any) -> None:
        old = getattr(n, field)
        if old != val:
            ch.append({"field": field, "before": old, "after": val})
            setattr(n, field, val)

    if "content" in data:
        c = (data.get("content") or "").strip()
        if not c:
            raise NcReject("missing_field", "부적합 내용은 필수입니다.", {"fields": ["content"]})
        put("content", c[:1000])
    if "defect_type_seq" in data or "defect_type_cd" in data:
        v = _defect_type(data.get("defect_type_seq") or data.get("defect_type_cd"), s)
        if v is None:
            raise NcReject("missing_field", "불량유형은 필수입니다.", {"fields": ["defect_type_seq"]})
        put("defect_type_seq", v)
    if "defect_cause_seq" in data or "defect_cause_cd" in data:
        put("defect_cause_seq", _defect_cause(data.get("defect_cause_seq") or data.get("defect_cause_cd"), s))
    if data.get("found_via"):
        put("found_via", code_of("5517", data["found_via"], s, field="found_via"))
    if "proposed_disp" in data:
        put("proposed_disp", code_of("6035", data.get("proposed_disp"), s, field="proposed_disp", allowed=DISP_KINDS))
    if "lot_no" in data:
        put("lot_no", (data.get("lot_no") or None) and str(data["lot_no"]).strip()[:30])
    if data.get("qty") not in (None, ""):
        put("qty", _qty(data["qty"]))
    if data.get("targets"):
        rows, wos = _resolve_targets(data["targets"], n.found_wo_seq, s, {n.plant_seq})
        if wos and n.wo_seq not in wos and len(wos) == 1 and not data.get("wo_seq"):
            w = _wo(next(iter(wos)), s)
            put("wo_seq", w.wo_seq)
            put("proc_seq", w.proc_seq)
        elif len(wos) > 1:
            raise NcReject("split_by_wo", "대상마다 결함을 만든 작업지시가 다릅니다. 작업지시별로 나눠 발행하십시오.", {"wo_seqs": sorted(wos)})
        before = [t.target_no for t in targets_of(n, s)]
        _put_targets(n, rows, s)
        if before != [r["target_no"] for r in rows]:
            ch.append({"field": "targets", "before": before, "after": [r["target_no"] for r in rows]})
        put("target_text", _target_text(rows))
    if data.get("wo_seq"):
        w = _wo(int(data["wo_seq"]), s)
        if w is None or w.plant_seq != n.plant_seq:
            raise NcReject("bad_value", "결함을 만든 작업지시가 없거나 다른 공장의 것입니다.", {"field": "wo_seq"})
        put("wo_seq", w.wo_seq)
        put("proc_seq", w.proc_seq)
        for f in ("pjt_no", "unit_no", "wbs_key", "sec_grade", "data_origin"):
            put(f, getattr(w, f))
    if data.get("attach_group_seq") or data.get("files"):
        _attach(n, data, s)
    s.flush()
    return ch


def ncr_update(ncr_seq: int, data: dict, a: Actor | None, *, session: Session | None = None) -> dict:
    """[저장] 내용 고치기(8.2절 `NC.ISSUE` "발행·내용 수정(결정 전)"). 초안은 신고한 사람(`NC.DRAFT`)도. 발행 뒤에는 `결정대기`까지.
    발행된 것이 바뀌면 이력 `수정`과 IF-MES-07(7.15절: 내용·불량유형·원인·대상·수량·LotNo)."""
    s = sess(session)
    n = load(ncr_seq, s, lock=True)
    st = step_of(n, s)
    if st == "초안":
        if not (a is None or a.can(FUNC_ISSUE, s) or (a.can(FUNC_DRAFT, s) and n.drafted_by and n.drafted_by == a.worker_seq)):
            raise NcReject("no_permission", f"초안은 신고한 사람이나 발행 권한({FUNC_ISSUE})이 있는 사람이 고칩니다.", {"func_cd": FUNC_ISSUE})
    elif st == "결정대기" and status_of(n, s) == "발행":
        need(a, FUNC_ISSUE, s, "부적합 내용을 고칠")
    else:
        raise NcReject("bad_state", f"처리유형을 결정한 부적합은 내용을 고칠 수 없습니다(지금 {st}). 처리유형 결정 화면에서 바꾸십시오.")
    frm = _frm(n)
    ch = _apply_edit(n, data, s)
    if ch:
        seq = enqueue_ncr(n, s) if n.ncr_no and any(c["field"] != "attach_group_seq" for c in ch) else None
        hist(n, "수정", s, a, frm, seq_no=seq, changes=ch)
    return {**_out(n, s), "changes": ch}


def ncr_delete_draft(ncr_seq: int, a: Actor | None, *, session: Session | None = None) -> dict:
    """초안 지우기(발행된 부적합은 지우지 않는다, 7.14절). 검사 기록이 가리키는 초안은 `부적합아님`으로 닫는다(정함)."""
    from ..qi.models import QiInsp

    s = sess(session)
    n = load(ncr_seq, s, lock=True)
    if step_of(n, s) != "초안":
        raise NcReject("bad_state", "발행된 부적합은 지우지 않습니다. 잘못 발행한 것은 종결구분 `부적합아님`으로 종결하십시오.")
    if not (a is None or a.can(FUNC_ISSUE, s) or (a.can(FUNC_DRAFT, s) and n.drafted_by and n.drafted_by == a.worker_seq)):
        raise NcReject("no_permission", f"초안은 신고한 사람이나 발행 권한({FUNC_ISSUE})이 있는 사람이 지웁니다.", {"func_cd": FUNC_ISSUE})
    if n.found_insp_seq or s.scalars(select(QiInsp.insp_seq).where(QiInsp.ncr_seq == n.ncr_seq).limit(1)).first() is not None:  # 검사에서 난 초안(발견 검사가 있는 모든 초안)
        raise NcReject("bad_state", "검사 기록이 가리키는 초안은 지우지 않고 종결구분 `부적합아님`으로 닫으십시오.")
    for t in targets_of(n, s):
        s.delete(t)
    for h in s.scalars(select(NcNcrHist).where(NcNcrHist.ncr_seq == n.ncr_seq)):
        s.delete(h)
    s.delete(n)
    s.flush()
    return {"ncr_seq": ncr_seq, "deleted": True}


# ================================================================ 7.12절 처리유형 결정·회부·동의·승인


def consents_needed(n: NcNcr, s: Session) -> list[str]:
    """지금 처리유형에 필요한 동의 구분(5518 이름) — 7.12절 "회부·승인 필요 판정"."""
    disp = nm(n.disp_kind, s)
    if not disp:
        return []
    out = []
    if disp in env_kinds("nc.ai_consent_kinds", "보수,특채", s):
        out.append(KIND_AI)
    if disp in env_kinds("nc.owner_approval_kinds", "특채", s):
        out.append(KIND_OWNER_SPECIAL if disp == "특채" else KIND_OWNER_REPAIR)
    elif disp in ("보수", "재작업") and _itp_owner_on_repair(n, s):
        out.append(KIND_OWNER_REPAIR)
    return out


def _itp_owner_on_repair(n: NcNcr, s: Session) -> bool:
    """그 생산계획 ITP의 `보수(발생 시)` 활동에 발주처 포인트가 있으면 보수에도 발주처 동의가 필요하다(7.12절)."""
    from ..qi.itp_services import itp_effective, itp_of_plan
    from ..qi.models import QiItpAct

    w = _wo(n.wo_seq, s)
    itp = itp_of_plan(w.plan_seq, s) if w else None
    if not itp_effective(itp, s):
        return False
    kind = cd("5503", "보수(발생 시)", s)
    return s.scalars(select(QiItpAct.act_seq).where(QiItpAct.itp_seq == itp.itp_seq, QiItpAct.act_kind == kind, QiItpAct.is_void == False,  # noqa: E712
                                                    QiItpAct.pt_owner.is_not(None)).limit(1)).first() is not None


def _consent_rows(n: NcNcr, kind: str, s: Session) -> list[NcConsent]:
    """**지금 결정**(`decide_rev` 회차)에 대한 그 구분의 동의 행(최근 순). 동의는 결정에 묶인다 — 결정을 되돌렸다 다시 하거나 재개 뒤 같은 결정을 해도
    옛 동의는 쓰지 않고 새로 받는다. 04의 보수 차수 번호(취소된 차수까지 올라간다)와는 상관없다."""
    q = select(NcConsent).where(NcConsent.ncr_seq == n.ncr_seq, NcConsent.kind == cd("5518", kind, s), NcConsent.disp_kind == n.disp_kind)
    return [c for c in s.scalars(q.order_by(NcConsent.consent_seq.desc())) if (c.decide_rev or 0) == (n.decide_rev or 0)]


def consent_ok(n: NcNcr, kind: str, s: Session) -> NcConsent | None:
    """그 구분의 가장 최근 응답이 동의·조건부동의면 그 행."""
    rows = _consent_rows(n, kind, s)
    c = rows[0] if rows else None
    return c if c is not None and nm(c.answer, s) in AGREE else None


def _advance(n: NcNcr, s: Session, a: Actor | None) -> int | None:
    """결정 뒤·동의 뒤: 남은 동의가 있으면 `동의대기`(공인검사원)·`승인대기`(발주처), 없으면 처리중으로(7.12절 "처리중으로"). 쌓은 순번."""
    for kind in consents_needed(n, s):
        if consent_ok(n, kind, s) is None:
            _set(n, s, "동의대기" if kind == KIND_AI else "승인대기")
            return None
    return _to_processing(n, s, a)


def _to_processing(n: NcNcr, s: Session, a: Actor | None) -> int | None:
    disp = nm(n.disp_kind, s)
    _set(n, s, {"재작업": "재작업지시대기", "보수": "재작업지시대기", "특채": "종결대기", "폐기": "폐기처리대기"}[disp], "처리중")
    seq = enqueue_ncr(n, s)
    w = _wo(n.wo_seq, s)
    notify("NC-DECIDED", group_users("PRODCTL", n.plant_seq, s) + leader_user(w.crew_seq if w else None, s) + _user_of(n.issued_by, s),
           _target(n), {"ncr_no": n.ncr_no, "disp_kind": disp, "repair_rev": f"R{n.repair_rev}" if n.repair_rev else ""},
           f"NC-DECIDED:{n.ncr_no}:{disp}:{n.repair_rev or 0}", merge_key=_merge(n), s=s)
    return seq


def _default_rev(n: NcNcr, s: Session) -> int:
    """보수 차수 기본값(7.12절): 대상 이음의 다음 차수(이음 차수의 최댓값 + 1). 이음이 없으면 지금 값 + 1."""
    from ..wd.models import WdJoint

    revs = [s.get(WdJoint, t.joint_seq).repair_rev or 0 for t in targets_of(n, s) if t.joint_seq and s.get(WdJoint, t.joint_seq) is not None]
    if revs:
        open_ = _open_repairs(n, s)
        return max(revs) + (0 if open_ and all(r.repair_rev == max(revs) for r in open_) and nm(n.detail_step, s) in REPAIRING else 1)
    return int(n.repair_rev or 0) + 1


def _open_repairs(n: NcNcr, s: Session) -> list:
    """이 부적합의 대상 행에 걸린, 취소되지 않은 04 보수."""
    from ..wd.models import WdRepair

    out = []
    for t in targets_of(n, s):
        r = s.get(WdRepair, t.repair_seq) if t.repair_seq else None
        if r is not None and nm(r.status, s) in ("대기", "보수중", "용접완료"):
            out.append(r)
    return out


def _cancel_repairs(n: NcNcr, s: Session, reason: str) -> None:
    """대상 행의 열린(`대기`) 보수를 04 `joint_cancel_repair`로 닫고 대상 행의 재작업 칸을 비운다. 04가 `repair_started`면 거절."""
    from ..wd import services as wd_s

    for t in targets_of(n, s):
        if not t.repair_seq:
            continue
        from ..wd.models import WdRepair

        r = s.get(WdRepair, t.repair_seq)
        if r is not None and nm(r.status, s) in ("대기", "보수중", "용접완료"):
            res = wd_s.joint_cancel_repair(t.repair_seq, reason, session=s)
            if not res.get("ok"):
                raise NcReject("repair_started", res.get("message") or "보수 기록이 있어 보수를 취소할 수 없습니다.",
                               {"04_code": res.get("code"), "joint_no": t.target_no})
        t.rework_wo_seq = t.repair_seq = None
    n.rework_wo_seq = None  # 머리의 옛 재작업지시번호도 비운다(새 재작업지시가 오면 다시 채운다)
    s.flush()


def _scrap_lot_default(n: NcNcr, s: Session) -> str | None:
    """폐기 대상 LotNo의 기본값: 대상이 생산Lot이면 그 LotNo, 식별표면 그 식별표의 LotNo."""
    from ..mt.models import MtIdtag

    for t in targets_of(n, s):
        if t.prod_lot_seq and t.target_no:
            return t.target_no[:30]
        g = s.get(MtIdtag, t.tag_seq) if t.tag_seq else None
        if g is not None and g.lot_no:
            return str(g.lot_no)[:30]
    return None


def ncr_decide(ncr_seq: int, data: dict, a: Actor | None, *, session: Session | None = None) -> dict:
    """[처리유형 결정](7.12절, 품질책임자 `NC.DECIDE`). `data`: `disp_kind`★(6035 이름·코드), `repair_rev`(보수·재작업, 기본 = 대상 이음의 다음 차수),
    `defect_cause_seq`(또는 `_cd`), `disp_basis`(특채는 필수), `lot_no`·`qty`(폐기). 처리중에서 바꾸면 결정대기로 돌아가 동의를 다시 받고,
    재작업지시가 연결된 보수를 다른 처리유형·차수로 바꾸면 04 `joint_cancel_repair`(보수 기록이 있으면 `repair_started`)."""
    s = sess(session)
    n = load(ncr_seq, s, lock=True)
    need(a, FUNC_DECIDE, s, "처리유형을 결정할")
    st, stat = step_of(n, s), status_of(n, s)
    if stat not in ("발행", "처리중") or st in ("초안", "종결", "재검사대기"):
        raise NcReject("bad_state", f"지금 상태에서는 처리유형을 결정할 수 없습니다({stat or '초안'} / {st}).")
    disp_cd = code_of("6035", data.get("disp_kind"), s, field="disp_kind", allowed=DISP_KINDS)
    if disp_cd is None:
        raise NcReject("missing_field", "처리유형은 필수입니다.", {"fields": ["disp_kind"]})
    disp = nm(disp_cd, s)
    basis = (data.get("disp_basis") or "").strip() or ((n.disp_basis or "") if disp_cd == n.disp_kind else "")
    if disp == "특채" and not basis:
        raise NcReject("need_basis", "특채는 처리 근거(기술 검토)를 넣어야 합니다.", {"fields": ["disp_basis"]})
    if disp in ("보수", "재작업"):
        rev = int(data["repair_rev"]) if data.get("repair_rev") not in (None, "") else _default_rev(n, s)
        if rev < 1:
            raise NcReject("bad_value", "보수 차수는 1 이상입니다.", {"field": "repair_rev"})
    else:
        rev = None
    frm = _frm(n)
    changed = (disp_cd != n.disp_kind) or (rev != n.repair_rev)
    if changed or stat == "처리중" or st == "결정대기":  # 결정이 새로 내려진다(동의·승인을 기다리는 중의 같은 결정 보완은 회부를 유지)
        n.decide_rev = (n.decide_rev or 0) + 1
    ch = []
    if changed and _open_repairs(n, s):
        _cancel_repairs(n, s, f"{n.ncr_no} 처리유형 변경 {nm(n.disp_kind, s)} R{n.repair_rev or 0} → {disp}{f' R{rev}' if rev else ''}")
    for f, v in (("disp_kind", disp_cd), ("repair_rev", rev), ("disp_basis", basis[:1000] or None)):
        if getattr(n, f) != v:
            ch.append({"field": f, "before": getattr(n, f), "after": v})
            setattr(n, f, v)
    if "defect_cause_seq" in data or "defect_cause_cd" in data:
        v = _defect_cause(data.get("defect_cause_seq") or data.get("defect_cause_cd"), s)
        if v != n.defect_cause_seq:
            ch.append({"field": "defect_cause_seq", "before": n.defect_cause_seq, "after": v})
            n.defect_cause_seq = v
    if disp == "폐기":
        if "lot_no" in data:
            n.lot_no = (data.get("lot_no") or None) and str(data["lot_no"]).strip()[:30]
        if data.get("qty") not in (None, ""):
            n.qty = _qty(data["qty"])
        if not n.lot_no:  # 7.12절 폐기: IF-MES-07에 대상 LotNo·수량을 싣는다(ERP 기타출고의 근거) — 대상 생산Lot·식별표의 번호가 기본값
            n.lot_no = _scrap_lot_default(n, s)
        if not n.lot_no:
            raise NcReject("missing_field", "폐기는 대상 LotNo가 필요합니다(ERP 기타출고의 근거).", {"fields": ["lot_no"]})
    n.decided_by, n.decided_at = who_of(a), now()
    seq = None
    if changed or st in DECIDING:
        _set(n, s, "결정대기")
        seq = _advance(n, s, a)
        if seq is None and stat == "처리중":  # 처리중에서 바꾸어 결정대기·동의대기로 돌아감: ERP의 처리유형확정을 내린다
            seq = enqueue_ncr(n, s)
    hist(n, "결정", s, a, frm, seq_no=seq, changes=ch or None, reason=(data.get("reason") or None))
    return {**_out(n, s), "consents_needed": consents_needed(n, s)}


def _witness(v: Any, kind: str, s: Session) -> int:
    from ..qi.models import QiWitness

    w = s.get(QiWitness, int(v)) if v not in (None, "") and str(v).isdigit() else None
    if w is None:
        raise NcReject("missing_field", "상대(05-18 외부입회자)를 고르십시오.", {"fields": ["witness_seq"]})
    party = nm(w.insp_party, s)
    want = "공인검사원" if kind == KIND_AI else "발주처"
    if party != want:
        raise NcReject("bad_value", f"{kind}의 상대는 {want}입니다({w.witness_name}: {party}).", {"field": "witness_seq"})
    return w.witness_seq


def _kind(v: Any, s: Session, default: str = KIND_AI) -> str:
    k = nm(v, s) if (isinstance(v, str) and len(v) == 7 and v.isdigit()) else ((v or "").strip() or default)
    if k not in (KIND_AI, KIND_OWNER_SPECIAL, KIND_OWNER_REPAIR):
        raise NcReject("bad_value", f"동의구분은 {KIND_AI}·{KIND_OWNER_SPECIAL}·{KIND_OWNER_REPAIR} 중 하나입니다.", {"field": "kind"})
    return k


def _to_dt(v: Any, field: str) -> datetime | None:
    from ..qi.common import to_dt

    try:
        return to_dt(v, field=field)
    except Exception:  # noqa: BLE001
        raise NcReject("bad_value", f"{field}의 형식이 틀립니다(YYYY-MM-DDTHH:MM).", {"field": field}) from None


def ncr_refer(ncr_seq: int, data: dict, a: Actor | None, *, session: Session | None = None) -> dict:
    """[공인검사원 회부](7.12절, `NC.CONSENT.RECORD`): 상대(05-18)·회부 일시·방법(5507)·내용 → `nc_consent`(응답 `대기`), 이력 `회부`.
    `data.kind`로 발주처 승인·동의 요청도 같은 처리로 남긴다. 1차는 담당이 메일·방문으로 전하고 기록만 한다."""
    s = sess(session)
    n = load(ncr_seq, s, lock=True)
    need(a, FUNC_CONSENT, s, "회부를 기록할")
    if not n.disp_kind or step_of(n, s) not in ("동의대기", "승인대기"):
        raise NcReject("bad_state", f"처리유형을 결정해 동의·승인을 기다릴 때만 회부합니다(지금 {step_of(n, s)}).")
    kind = _kind(data.get("kind"), s)
    method = code_of("5507", data.get("ask_method") or "메일", s, field="ask_method")
    c = NcConsent(ncr_seq=n.ncr_seq, kind=cd("5518", kind, s), witness_seq=_witness(data.get("witness_seq"), kind, s), disp_kind=n.disp_kind,
                  repair_rev=n.repair_rev, decide_rev=n.decide_rev, asked_at=_to_dt(data.get("asked_at"), "asked_at") or now(), ask_method=method,
                  answer=cd("5519", "대기", s), conditions=(data.get("note") or None) and str(data["note"])[:500], proxy_by=who_of(a), sign_method="대리")
    s.add(c)
    s.flush()
    hist(n, "회부", s, a, reason=f"{kind} {nm(method, s)}", ref_text=str(c.consent_seq))
    return {**_out(n, s), "consent_seq": c.consent_seq}


def ncr_consent(ncr_seq: int, data: dict, a: Actor | None, *, session: Session | None = None) -> dict:
    """[동의 기록]·[발주처 승인 기록](7.12절, `NC.CONSENT.RECORD`). `data`: `consent_seq`(회부 행, 없으면 `kind`의 마지막 대기 행 또는 새 행 —
    그때는 `witness_seq`★), `answer`★(동의·조건부동의·거부), `answered_at`(기본 지금), `conditions`(조건부동의는 필수), 서명본★(동의·조건부동의:
    `attach_group_seq` 또는 `files`). 거부 → 세부 `결정대기`(품질책임자가 다시 결정). 필요한 동의가 모두 되면 처리중(IF-MES-07·`NC-DECIDED`)."""
    s = sess(session)
    n = load(ncr_seq, s, lock=True)
    need(a, FUNC_CONSENT, s, "동의·승인을 기록할")
    if not n.disp_kind or step_of(n, s) not in ("동의대기", "승인대기"):
        raise NcReject("bad_state", f"동의·승인을 기다리는 부적합이 아닙니다(지금 {step_of(n, s)}).")
    c = None
    if data.get("consent_seq"):
        c = s.get(NcConsent, int(data["consent_seq"]))
        if c is None or c.ncr_seq != n.ncr_seq:  # 키 둘(부적합 + 동의 행)의 소속 대조
            raise NcReject("not_found", "이 부적합의 회부 기록이 아닙니다.")
        if (c.decide_rev or 0) != (n.decide_rev or 0):  # 지난 결정에 회부한 기록 — 그 결정은 바뀌었다
            raise NcReject("bad_state", "지난 처리유형 결정에 대한 회부 기록입니다. 지금 결정으로 다시 회부하십시오.")
        kind = nm(c.kind, s)
    else:
        kind = _kind(data.get("kind"), s, KIND_AI if step_of(n, s) == "동의대기" else (consents_needed(n, s) or [KIND_AI])[-1])
        c = next((x for x in _consent_rows(n, kind, s) if nm(x.answer, s) == "대기"), None)
    answer = code_of("5519", data.get("answer"), s, field="answer", allowed=("동의", "조건부동의", "거부"))
    if answer is None:
        raise NcReject("missing_field", "응답은 필수입니다.", {"fields": ["answer"]})
    ans = nm(answer, s)
    cond = (data.get("conditions") or "").strip()
    if ans == "조건부동의" and not cond:
        raise NcReject("missing_field", "조건부동의는 조건을 넣어야 합니다.", {"fields": ["conditions"]})
    at = _to_dt(data.get("answered_at"), "answered_at") or now()
    if c is None:
        c = NcConsent(ncr_seq=n.ncr_seq, kind=cd("5518", kind, s), witness_seq=_witness(data.get("witness_seq"), kind, s), disp_kind=n.disp_kind,
                      repair_rev=n.repair_rev, decide_rev=n.decide_rev, asked_at=_to_dt(data.get("asked_at"), "asked_at") or at,
                      ask_method=code_of("5507", data.get("ask_method") or "방문", s, field="ask_method"), answer=cd("5519", "대기", s),
                      proxy_by=who_of(a), sign_method="대리")
        s.add(c)
        s.flush()
    g = data.get("attach_group_seq")
    g = put_files(data.get("files"), group=int(g) if g else c.attach_group_seq, grade=n.sec_grade, table="nc_consent", seq=c.consent_seq, s=s)
    if ans in AGREE and not files_in(g, s):
        raise NcReject("need_sign", "동의·조건부동의는 서명본을 첨부해야 합니다(대리 기록).", {"fields": ["attach_group_seq"]})
    if g and g != c.attach_group_seq:
        from plant_common import attach as attachmod

        from ..sy.models import SyAttachGroup

        grp = s.get(SyAttachGroup, int(g))
        if grp is not None and grp.src_table == "nc_ncr" and grp.src_seq is None:
            # 05-10의 첨부 탭(attach_source = nc_ncr)으로 올린, 아직 어느 문서에도 붙지 않은 서명본 묶음은 이 동의 행의 것으로 넘긴다
            # (화면 틀의 처리 버튼은 파일을 싣지 못한다). 만든 사람 확인은 claim이 그대로 한다. 실연동 점검 D10
            grp.src_table = "nc_consent"
        attachmod.claim(int(g), "nc_consent", c.consent_seq, session=s)
        c.attach_group_seq = int(g)
    c.answer, c.answered_at, c.conditions, c.proxy_by = answer, at, (cond[:500] or c.conditions), who_of(a)
    s.flush()
    frm = _frm(n)
    seq = None
    if ans == "거부":
        _set(n, s, "결정대기")
        event = "거부"
    else:
        event = "동의" if kind == KIND_AI else "승인"
        seq = _advance(n, s, a)
    hist(n, event, s, a, frm, seq_no=seq, reason=f"{kind} {ans}" + (f" — {cond}" if cond else ""), ref_text=str(c.consent_seq))
    notify("NC-CONSENT", group_users("QAMGR", n.plant_seq, s) + _user_of(n.issued_by, s), _target(n),
           {"ncr_no": n.ncr_no, "kind": kind, "answer": ans}, f"NC-CONSENT:{c.consent_seq}:{ans}", merge_key=_merge(n), s=s)
    return {**_out(n, s), "consent_seq": c.consent_seq}


def ncr_scrap_confirm(ncr_seq: int, scrap_note: str, a: Actor | None, *, session: Session | None = None) -> dict:
    """[폐기 확인](7.12절 폐기, `NC.CONSENT.RECORD`): ERP 기타출고(불량폐기)번호 등을 글로 → 세부 `종결대기`."""
    s = sess(session)
    n = load(ncr_seq, s, lock=True)
    need(a, FUNC_CONSENT, s, "폐기 확인을 기록할")
    if step_of(n, s) != "폐기처리대기":
        raise NcReject("bad_state", f"폐기처리대기인 부적합만 폐기를 확인합니다(지금 {step_of(n, s)}).")
    note = (scrap_note or "").strip()
    if not note:
        raise NcReject("missing_field", "폐기 확인(ERP 기타출고번호 등)을 넣으십시오.", {"fields": ["scrap_note"]})
    frm = _frm(n)
    n.scrap_note = note[:100]
    _set(n, s, "종결대기")
    hist(n, "수정", s, a, frm, reason=f"폐기 확인 {n.scrap_note}")
    notify("NC-CONSENT", group_users("QAMGR", n.plant_seq, s), _target(n), {"ncr_no": n.ncr_no, "kind": "폐기 확인", "answer": "— 종결 가능"},
           f"NC-SCRAP:{n.ncr_no}", merge_key=_merge(n), s=s)
    return _out(n, s)


def _notify_close_ready(n: NcNcr, s: Session, insp_no: str | None) -> None:
    notify("NC-CLOSE-READY", group_users("QAMGR", n.plant_seq, s), _target(n), {"ncr_no": n.ncr_no, "insp_no": insp_no or "-"},
           f"NC-CLOSE-READY:{n.ncr_no}:{n.repair_rev or 0}:{insp_no or ''}", s=s)


# ================================================================ 7.13절 재작업지시 연결·보수 허락


def ncr_rework_linked(ncr_no: str, wo_seq: int, *, session: Session | None = None) -> dict:
    """7.13절 순서 1~8(02 IF-MES-08 수신 트랜잭션 안). 반환 `{ncr_seq, repair: [{joint_no, repair_seq, repair_rev, over_limit}], warnings}`."""
    from ..qi.point_services import point_add_rework
    from ..wd import services as wd_s
    from ..wo import services as wo_s

    s = sess(session)
    n = s.scalars(select(NcNcr).where(NcNcr.ncr_no == str(ncr_no or "").strip()).with_for_update()).first() if ncr_no else None
    if n is None:  # 1
        raise NcReject("not_found", f"부적합을 찾을 수 없습니다: {ncr_no}")
    st, disp = step_of(n, s), nm(n.disp_kind, s)
    ts = targets_of(n, s)
    pending = [t for t in ts if not t.rework_wo_seq]
    if not (status_of(n, s) == "처리중" and disp in ("재작업", "보수")
            and (st == "재작업지시대기" or (st in ("보수대기", "보수중") and pending))):  # 2
        raise NcReject("bad_state", f"{n.ncr_no}은(는) 재작업지시를 받을 상태가 아닙니다({status_of(n, s) or '초안'} / {st}, 처리유형 {disp or '없음'}).")
    w = wo_s.wo_get(int(wo_seq), session=s)
    allowed = {n.wo_seq} | {t.rework_wo_seq for t in ts if t.rework_wo_seq}
    if n.rework_wo_seq:
        allowed.add(n.rework_wo_seq)
    if w is not None:  # 앞 보수의 재작업지시(취소되지 않은 것)
        from ..wd.models import WdRepair

        for t in ts:
            if t.joint_seq:
                allowed |= {r.rework_wo_seq for r in s.scalars(select(WdRepair).where(WdRepair.joint_seq == t.joint_seq)) if nm(r.status, s) != "취소"}
        allowed.discard(None)  # 원작업지시가 없는 재작업지시는 통과시키지 않는다
    if w is None or w.get("work_kind_name") != "재작업" or w.get("orig_wo_seq") not in allowed:  # 3
        raise NcReject("bad_state", f"재작업지시의 작업구분·원작업지시가 {n.ncr_no}의 결함 작업지시와 맞지 않습니다.", {"04_code": None})
    a = Actor(who=None, channel="02")
    warns, made = [], []
    for t in pending:  # 4·5
        if t.joint_seq:
            r = wd_s.joint_start_repair(t.joint_seq, n.ncr_seq, n.ncr_no, w["wo_seq"], session=s)
            if not r.get("ok"):
                raise NcReject("bad_state", f"04가 보수 차수를 열지 않았습니다({r.get('code')}): {r.get('message') or ''}", {"04_code": r.get("code")})
            t.repair_seq = r["repair_seq"]
            if r["repair_rev"] != n.repair_rev:
                warns.append(f"{t.target_no} 보수 차수 R{r['repair_rev']}(결정 R{n.repair_rev})")
                n.repair_rev = r["repair_rev"]
            if r.get("over_limit"):
                warns.append(f"{t.target_no} R{r['repair_rev']} 보수 한도 초과 — 04-13 품질책임자 승인 필요")
            made.append({"joint_no": t.target_no, "repair_seq": r["repair_seq"], "repair_rev": r["repair_rev"], "over_limit": bool(r.get("over_limit"))})
        t.rework_wo_seq = w["wo_seq"]
        t.retest_insp_seq = t.retest_judge = None
    frm = _frm(n)
    n.rework_wo_seq = w["wo_seq"]  # 6
    if st == "재작업지시대기":
        _set(n, s, "보수대기")
    ai = consent_ok(n, KIND_AI, s)  # 7 (이력보다 먼저 — 실패가 이력에 남게)
    cond = "; ".join(c.conditions for c in (consent_ok(n, k, s) for k in consents_needed(n, s)) if c is not None and c.conditions and nm(c.answer, s) == "조건부동의")
    try:
        with s.begin_nested():  # 실패해도 재작업지시 연결은 그대로(7.13절 7은 ITP·활동이 있을 때의 일) — 그러나 삼키지 않고 이력·경고·알림으로 드러낸다
            point_add_rework(w["plan_seq"], w["wo_seq"], consent_at=ai.answered_at if ai else None,
                             consent_basis=f"부적합 동의 {n.ncr_no}" if ai else None, cond_note=cond or None, session=s)
    except Exception as e:  # noqa: BLE001
        warns.append(f"ITP 보수 활동 실행 행을 만들지 못했습니다: {e}")
        notify("NC-CONSENT", group_users("QAMGR", n.plant_seq, s), _target(n),
               {"ncr_no": n.ncr_no, "kind": "ITP 보수 활동 행", "answer": "— 만들지 못함: 05-02에서 확인(공인검사원 H 행 없음)"},
               f"NC-ITPROW:{n.ncr_no}:{w['wo_seq']}", merge_key=_merge(n), s=s)
    hist(n, "재작업지시연결", s, a, frm, ref_text=w.get("erp_wo_no"), reason="; ".join(warns)[:200] or None, src="02")
    return {"ncr_seq": n.ncr_seq, "repair": made, "warnings": warns}  # 8: 알림은 02·04가 merge_key NCR:{번호}로 낸다


def ncr_repair_allowed(ncr_seq: int, *, session: Session | None = None) -> dict:
    """7.13절 `ncr_repair_allowed` — 표의 조건을 모두 만족할 때만 `ok`(닫는 쪽)."""
    from ..qi.models import QiNdeJoint

    s = sess(session)
    n = s.get(NcNcr, int(ncr_seq)) if ncr_seq is not None and not isinstance(ncr_seq, bool) else None
    if n is None:
        return {"ok": False, "message": "부적합 없음", "ncr_no": None, "defect_text": None, "disposition": None, "consent_required": False,
                "consent_at": None}
    dt = s.get(MdDefectType, n.defect_type_seq)
    ind = []
    for t in targets_of(n, s):
        if t.joint_seq and n.found_insp_seq:
            j = s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == n.found_insp_seq, QiNdeJoint.joint_seq == t.joint_seq)).first()
            if j is not None and (j.ind_location or j.ind_size_mm is not None):
                size = f" {format(Decimal(j.ind_size_mm).normalize(), 'f')}mm" if j.ind_size_mm is not None else ""
                ind.append(f"{j.ind_location or ''}{size}".strip())
    defect_text = " ".join(x for x in [dt.defect_type_name if dt else "", ", ".join(ind)] if x).strip() or None
    need_kinds = consents_needed(n, s)
    ok_rows = [consent_ok(n, k, s) for k in need_kinds]
    agreed = [c for c in ok_rows if c is not None]
    last = max((c.answered_at for c in agreed if c.answered_at), default=None)
    out = {"ok": False, "message": "", "ncr_no": n.ncr_no, "defect_text": defect_text, "disposition": nm(n.disp_kind, s),
           "consent_required": KIND_AI in need_kinds or bool(need_kinds), "consent_at": last}
    no = n.ncr_no or f"초안 {n.ncr_seq}"
    if status_of(n, s) != "처리중" or nm(n.disp_kind, s) not in ("보수", "재작업") or step_of(n, s) not in ("보수대기", "보수중"):
        out["message"] = f"보수할 단계가 아닙니다({status_of(n, s) or '초안'} / {step_of(n, s)}, 처리유형 {nm(n.disp_kind, s) or '미결정'}) — {no}"
        return out
    for k, c in zip(need_kinds, ok_rows):
        if c is None:
            out["message"] = f"{'공인검사원 동의' if k == KIND_AI else '발주처 동의'} 대기 — {no}"
            return out
    out.update(ok=True, message=f"{no} {nm(n.disp_kind, s)} R{n.repair_rev or ''} 허락")
    return out


# ================================================================ 7.14절 보수 진행·재검사 (NC.WATCH가 부른다)


def _retest_request(n: NcNcr, s: Session, warnings: list[str], a: Actor | None = None) -> str | None:
    """재검사 요청(7.14절): 같은 생산계획의 검사 작업지시(발견한 작업지시)의 그 방법 ITP 활동, 대상 = 보수 이음(다음 차수). 요청자는 [재검사 요청]을 누른 사람 `a`
    (그 사람의 `QI.REQ` 권한을 본다 — 없으면 경고만), 자동 감시(`a` 없음)는 SYSTEM. 조건부동의의 조건을 요청 메모에 덧붙인다. 만들지 못하면 경고만(None)."""
    from plant_common.errors import AppError

    from ..qi.request_services import req_create, requestable_acts
    from ..wd.models import WdJointNde, WdRepair

    joints, items = [], set()
    for t in targets_of(n, s):
        r = s.get(WdRepair, t.repair_seq) if t.repair_seq else None
        if r is None or nm(t.retest_judge, s) == "합격":
            continue
        joints.append({"joint_seq": t.joint_seq, "joint_no": t.target_no, "repair_rev": r.repair_rev})
        items |= {x.insp_item_seq for x in s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == t.joint_seq, WdJointNde.repair_rev == r.repair_rev))}
    fw = _wo(n.found_wo_seq, s)
    if not joints or fw is None:
        warnings.append(f"{n.ncr_no} 재검사 요청을 만들 검사 작업지시·이음이 없습니다 — 05-04에서 요청하십시오.")
        return None
    acts = [x for x in requestable_acts(fw, s) if x["insp_item_seq"] in items and x["wo_seq"] == fw.wo_seq] or \
           [x for x in requestable_acts(fw, s) if x["insp_item_seq"] in items]
    if not acts:
        warnings.append(f"{n.ncr_no} 재검사할 ITP 활동이 없습니다(ITP 미확정 등) — 05-04에서 요청하십시오.")
        return None
    conds = [c.conditions for c in s.scalars(select(NcConsent).where(NcConsent.ncr_seq == n.ncr_seq, NcConsent.answer == cd("5519", "조건부동의", s)))
             if c.conditions]
    note = f"{n.ncr_no} 보수 R{n.repair_rev or ''} 재검사" + (" — 조건: " + "; ".join(conds) if conds else "")
    try:
        with s.begin_nested():
            r = req_create({"wo_seq": fw.wo_seq, "act_seq": acts[0]["act_seq"], "target_kind": "이음", "joints": joints,
                            "want_at": (now() + timedelta(days=1)).isoformat(), "note": note[:500]}, actor=a, session=s)
        return r["req_no"]
    except AppError as e:
        if getattr(e, "code", None) == "duplicate":
            return e.extra.get("req_no")
        warnings.append(f"{n.ncr_no} 재검사 요청 실패: {e.message}")
        return None


def _to_retest_wait(n: NcNcr, s: Session, a: Actor | None, warnings: list[str], *, auto: bool = True) -> None:
    frm = _frm(n)
    _set(n, s, "재검사대기", "재검사대기")
    seq = enqueue_ncr(n, s)
    req_no = _retest_request(n, s, warnings, None if auto else a) if (not auto or _sy.env_bool("nc.retest_auto_request", True, session=s)) else None
    hist(n, "재검사요청", s, a, frm, seq_no=seq, ref_text=req_no)
    notify("NC-RETEST", group_users("INSPECTOR", n.plant_seq, s) + [("C", c) for c in quality_crews(n.plant_seq, s)]
           + group_users("QAMGR", n.plant_seq, s), _target(n), {"ncr_no": n.ncr_no, "req_no": req_no or "-"},
           f"NC-RETEST:{n.ncr_no}:{n.repair_rev or 0}", merge_key=_merge(n), s=s)


def _retest_targets(n: NcNcr, s: Session) -> list[NcNcrTarget]:
    """재검사를 걸어야 하는 대상 행: 이음은 04 보수(`repair_seq`)가 걸린 것, 그 밖(피스·Lot…)은 재작업지시(`rework_wo_seq`)가 걸린 것(7.13절 5)."""
    return [t for t in targets_of(n, s) if (t.repair_seq if t.joint_seq else t.rework_wo_seq)]


def _retest_since(n: NcNcr, s: Session) -> datetime | None:
    """이음 없는 대상의 재검사는 마지막 `재검사대기` 진입(이력 `재검사요청`) 뒤에 확정된 검사만 센다."""
    h = s.scalars(select(NcNcrHist).where(NcNcrHist.ncr_seq == n.ncr_seq, NcNcrHist.event == cd("5521", "재검사요청", s))
                  .order_by(NcNcrHist.hist_seq.desc())).first()
    return h.at if h else None


def _retest_find(n: NcNcr, t: NcNcrTarget, s: Session) -> tuple[int, str, str] | None:
    """대상 행의 **지금 유효한** 재검사 `(검사 키, 판정 코드(5514), 검사번호)` 또는 None(7.14절 "재검사"·"재검사 합격").

    - 이음: 이 대상 행의 **지금 보수 차수**(`repair_seq`의 차수)의, 그 보수가 열린 뒤에 **확정**된 비파괴검사 이음 판독 중 합격·불합격 가운데 최근 것.
      앞 차수(재개 전·지난 결정)의 합격은 차수가 달라 세지 않는다. 취소·정정중 기록은 확정이 아니라 세지 않는다. `면제`는 합격이 아니라 세지 않는다(7.14절은 "재검사가 합격").
    - 이음이 아닌 대상(피스·Lot…): 재검사 요청을 한 뒤(`재검사요청` 이력 시각 이후)에 확정된 검사(발견 검사 제외)로 그 부적합의 작업지시·발견한 작업지시·재작업지시에서
      한 것의 합격·불합격 가운데 최근 것(사람이 [재검사 요청]을 누르고 그 검사가 합격이어야 한다)."""
    from ..qi.models import QiInsp, QiNdeJoint
    from ..wd.models import WdRepair

    done = cd("5509", "확정", s)
    if t.joint_seq:
        r = s.get(WdRepair, t.repair_seq) if t.repair_seq else None
        if r is None:
            return None
        row = s.execute(select(QiNdeJoint, QiInsp).join(QiInsp, QiInsp.insp_seq == QiNdeJoint.insp_seq)
                        .where(QiNdeJoint.joint_seq == t.joint_seq, QiNdeJoint.repair_rev == r.repair_rev, QiInsp.status == done,
                               QiInsp.confirmed_at >= r.opened_at,
                               QiNdeJoint.judge.in_([cd("5514", x, s) for x in ("합격", "불합격")]))
                        .order_by(QiInsp.confirmed_at.desc(), QiInsp.insp_seq.desc())).first()
        return (row[1].insp_seq, row[0].judge, row[1].insp_no) if row is not None else None
    since = _retest_since(n, s)
    if since is None or not t.rework_wo_seq:
        return None
    wos = {x for x in (n.wo_seq, n.found_wo_seq, t.rework_wo_seq) if x}
    q = select(QiInsp).where(QiInsp.status == done, QiInsp.wo_seq.in_(wos), QiInsp.confirmed_at >= since,
                             QiInsp.insp_seq != (n.found_insp_seq or 0), QiInsp.judge.in_([cd("6034", x, s) for x in ("합격", "불합격")]))
    i = s.scalars(q.order_by(QiInsp.confirmed_at.desc(), QiInsp.insp_seq.desc())).first()
    return (i.insp_seq, cd("5514", nm(i.judge, s), s), i.insp_no) if i is not None else None


def _retest_eval(n: NcNcr, s: Session, a: Actor | None) -> str | None:
    """재검사 판정 반영(7.14절 "재검사"·"재검사 합격"·"재검사 불합격"). `재검사대기`와 `종결대기`의 부적합을 본다.
    재검사를 걸어야 하는 대상 행마다 지금 유효한 재검사(`_retest_find`)를 찾아 `retest_insp_seq`·`retest_judge`(5514)를 채우고, 없으면(취소·정정중으로 무효가 됨) 비운다.
    - `재검사대기`: 모든 행이 판정되면 모두 합격 → `종결대기`(`NC-CLOSE-READY`), 하나라도 불합격 → `처리중`/`결정대기`(IF-MES-07).
    - `종결대기`: 모두 합격이면 그대로. 합격이던 재검사가 취소·정정돼 합격이 아니면 `재검사대기`로 되돌리고, 불합격이면 `처리중`/`결정대기`.
    불합격이면 **불합격한 대상 행만** 재작업지시·보수 칸을 비운다 — 합격한 행은 그대로 두어 다음 차수가 합격한 이음에 열리지 않는다.
    반환: 바꾼 결과(`close_ready`·`retest_fail`·`retest_reopened`) 또는 None."""
    st = step_of(n, s)
    if st not in ("재검사대기", "종결대기") or nm(n.disp_kind, s) not in ("보수", "재작업"):
        return None
    ts = _retest_targets(n, s)
    if not ts:
        return None
    last_no = None
    for t in ts:
        f = _retest_find(n, t, s)
        if f is None:
            t.retest_insp_seq = t.retest_judge = None
        else:
            t.retest_insp_seq, t.retest_judge, last_no = f[0], f[1], f[2]
    s.flush()
    judges = [nm(t.retest_judge, s) for t in ts]
    frm = _frm(n)
    if st == "종결대기" and all(j == "합격" for j in judges):
        return None
    if all(j == "합격" for j in judges):  # 재검사대기
        _set(n, s, "종결대기")
        hist(n, "재검사", s, a, frm, ref_text=last_no, reason="재검사 합격")
        _notify_close_ready(n, s, last_no)
        return "close_ready"
    if "불합격" not in judges:
        if st == "종결대기":  # 합격이던 재검사가 취소·정정됐다
            _set(n, s, "재검사대기")
            hist(n, "재검사", s, a, frm, reason="재검사 기록이 취소·정정돼 합격이 아닙니다 — 재검사대기로 되돌림")
            notify("NC-CONSENT", group_users("QAMGR", n.plant_seq, s), _target(n),
                   {"ncr_no": n.ncr_no, "kind": "재검사 기록 취소·정정", "answer": "— 종결대기에서 재검사대기로 되돌림"},
                   f"NC-RETEST-VOID:{n.ncr_no}:{now().isoformat()}", merge_key=_merge(n), s=s)
            return "retest_reopened"
        return None  # 재검사대기: 아직 모든 행이 판정되지 않았다
    _set(n, s, "결정대기", "처리중")
    old = []
    for t in ts:  # 다음 차수의 재작업지시를 다시 받는다(불합격한 행만 — 지난 차수의 보수·재검사는 04·검사 기록에 남는다)
        if nm(t.retest_judge, s) == "불합격":
            old.append({"serl": t.serl, "target_no": t.target_no, "rework_wo_seq": t.rework_wo_seq, "repair_seq": t.repair_seq})
            t.rework_wo_seq = t.repair_seq = None
    seq = enqueue_ncr(n, s)
    hist(n, "재검사", s, a, frm, seq_no=seq, ref_text=last_no, reason="재검사 불합격 — 다음 차수를 결정하십시오", changes=old or None)
    return "retest_fail"


def watch_one(n: NcNcr, s: Session, a: Actor | None = None) -> list[str]:
    """`NC.WATCH`의 부적합 하나(7.14절 표). 바꾼 것의 글 목록."""
    from ..wd.models import WdRepair

    done: list[str] = []
    warnings: list[str] = []
    st = step_of(n, s)
    if st in ("보수대기", "보수중"):
        ts = [t for t in targets_of(n, s) if t.joint_seq and nm(t.retest_judge, s) != "합격"]  # 재검사 합격한 행은 끝난 일(다음 차수는 불합격한 행만)
        states = {}
        for t in ts:
            r = s.get(WdRepair, t.repair_seq) if t.repair_seq else None
            states[t.serl] = nm(r.status, s) if r is not None else None
        canceled = [t for t in ts if states.get(t.serl) == "취소"]
        if canceled:
            frm = _frm(n)
            for t in canceled:
                t.rework_wo_seq = t.repair_seq = None
            _set(n, s, "재작업지시대기")
            hist(n, "수정", s, a, frm, reason="04 보수 취소 — 재작업지시 다시 대기", ref_text=", ".join(t.target_no for t in canceled))
            done.append("재작업지시대기")
            return done
        if st == "보수대기" and any(v in ("보수중", "용접완료", "합격", "불합격") for v in states.values()):
            frm = _frm(n)
            _set(n, s, "보수중")
            hist(n, "보수시작", s, a, frm)
            done.append("보수중")
        if ts and all(states.get(t.serl) in ("용접완료", "합격", "불합격") for t in ts):
            _to_retest_wait(n, s, a, warnings)
            done.append("재검사대기")
    if step_of(n, s) in ("재검사대기", "종결대기"):
        r = _retest_eval(n, s, a)
        if r:
            done.append(r)
    return done + [f"경고: {w}" for w in warnings]


def watch_run(*, session: Session | None = None) -> dict:
    """`NC.WATCH` 본문: 세부 진행이 보수대기·보수중·재검사대기인 부적합마다 `watch_one`."""
    s = sess(session)
    steps = [cd("5515", x, s) for x in ("보수대기", "보수중", "재검사대기", "종결대기")]
    n_all, changed, warns, errors = 0, 0, 0, 0
    lines = []
    for n in list(s.scalars(select(NcNcr).where(NcNcr.detail_step.in_(steps)).order_by(NcNcr.ncr_seq))):
        n_all += 1
        try:
            with s.begin_nested():  # 건별 저장점 — 한 건의 실패가 나머지를 멈추지 않는다
                r = watch_one(n, s)
        except Exception as e:  # noqa: BLE001
            errors += 1
            lines.append(f"{n.ncr_no}: 오류 {type(e).__name__}: {str(e)[:80]}")
            log.exception("NC.WATCH %s 처리 실패", n.ncr_no)
            continue
        if r:
            changed += 1
            warns += sum(1 for x in r if x.startswith("경고"))
            lines.append(f"{n.ncr_no}: {', '.join(r)}")
    return {"processed": n_all, "changed": changed, "warnings": warns, "errors": errors, "detail": "; ".join(lines)[:900] or f"대상 {n_all}건, 바뀜 없음"}


def ncr_retest_request(ncr_seq: int, a: Actor | None, *, session: Session | None = None) -> dict:
    """[재검사 요청](5.18절 버튼, `NC.CONSENT.RECORD`): 보수가 끝난 부적합을 `재검사대기`로(자동 감시를 기다리지 않음). 이음 대상이면 모든 보수가
    용접완료여야 한다. 이음이 없는 재작업(피스·Lot)은 사람이 재작업 완료를 확인하고 누른다(정함). 반환에 `req_no`, `warnings`."""
    from ..wd.models import WdRepair

    s = sess(session)
    n = load(ncr_seq, s, lock=True)
    need(a, FUNC_CONSENT, s, "재검사를 요청할")
    if step_of(n, s) not in ("보수대기", "보수중"):
        raise NcReject("bad_state", f"보수대기·보수중인 부적합만 재검사를 요청합니다(지금 {step_of(n, s)}).")
    for t in targets_of(n, s):
        if t.joint_seq:
            r = s.get(WdRepair, t.repair_seq) if t.repair_seq else None
            if r is None or nm(r.status, s) not in ("용접완료", "합격", "불합격"):
                raise NcReject("bad_state", f"{t.target_no}의 보수 용접이 끝나지 않았습니다.")
    warnings: list[str] = []
    _to_retest_wait(n, s, a, warnings, auto=False)
    h = s.scalars(select(NcNcrHist).where(NcNcrHist.ncr_seq == n.ncr_seq).order_by(NcNcrHist.hist_seq.desc())).first()
    return {**_out(n, s), "req_no": h.ref_text if h else None, "warnings": warnings}


def ncr_on_inspected(insp_seq: int, *, session: Session | None = None) -> list[dict]:
    """검사 확정(정정 확정 포함)이 부적합에 알리는 길(7.14절 "재검사"): 그 검사의 이음이 대상이거나 그 검사를 재검사로 걸어 둔 `재검사대기`·`종결대기` 부적합을
    다시 판정한다(종결대기도 — 합격이던 재검사가 정정으로 불합격이 되면 되돌린다). 이음이 없는 대상은 그 검사의 작업지시가 부적합의 작업지시·발견한 작업지시·
    재작업지시인 부적합. **`NC.WATCH`도 같은 판정을 10분마다 한다.** 반환 `[{ncr_seq, ncr_no, result}]`."""
    from ..qi.models import QiInsp, QiNdeJoint

    s = sess(session)
    i = s.get(QiInsp, insp_seq)
    if i is None:
        return []
    joints = set(s.scalars(select(QiNdeJoint.joint_seq).where(QiNdeJoint.insp_seq == insp_seq)))
    steps = [cd("5515", "재검사대기", s), cd("5515", "종결대기", s)]
    cond = [NcNcrTarget.retest_insp_seq == insp_seq, NcNcrTarget.rework_wo_seq == i.wo_seq]
    if joints:
        cond.append(NcNcrTarget.joint_seq.in_(joints))
    else:  # 비파괴검사 판독이 아닌 검사: 부적합의 작업지시·발견한 작업지시의 검사
        cond += [NcNcr.wo_seq == i.wo_seq, NcNcr.found_wo_seq == i.wo_seq]
    q = (select(NcNcr).join(NcNcrTarget, NcNcrTarget.ncr_seq == NcNcr.ncr_seq).where(NcNcr.detail_step.in_(steps), or_(*cond)).distinct())
    out = []
    for n in list(s.scalars(q)):
        r = _retest_eval(n, s, None)
        out.append({"ncr_seq": n.ncr_seq, "ncr_no": n.ncr_no, "result": r})
    return out


# ================================================================ 7.14절 종결·재개, 발견 검사 정정


def _joint_passed(t: NcNcrTarget, s: Session) -> bool:
    """이음의 결함 차수(`defect_rev`) 검사가 지금 합격인가: 그 차수의 검사 요구가 모두 합격·면제(04 `wd_joint_nde`)."""
    from ..wd.models import WdJointNde

    rows = list(s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == t.joint_seq, WdJointNde.repair_rev == (t.defect_rev or 0))))
    from ..wd.weld_services import VOID_NOTE

    rows = [r for r in rows if not (r.src_note or "").startswith(VOID_NOTE)]
    return bool(rows) and all(nm(r.req_status, s) in ("합격", "면제") for r in rows)


def _verify_retest(n: NcNcr, s: Session) -> None:
    """[종결] 직전에 재검사 근거를 다시 확인한다(7.14절 "모든 대상 행의 재검사가 합격"): 재검사를 걸어야 하는 대상 행마다 **지금도** 유효한(확정, 취소·정정중 아님)
    합격 검사가 있어야 한다. 종결대기에 들어간 뒤 그 기록이 취소·정정중이 된 부적합은 닫지 못한다(NC.WATCH·검사 확정이 재검사대기로 되돌린다)."""
    if nm(n.disp_kind, s) not in ("보수", "재작업"):
        return
    for t in _retest_targets(n, s):
        f = _retest_find(n, t, s)
        if f is None or nm(f[1], s) != "합격":
            raise NcReject("bad_state", f"{t.target_no}의 재검사 기록이 지금 유효한 합격이 아닙니다(취소·정정 중이거나 불합격). 재검사를 다시 확인하십시오.",
                           {"target_no": t.target_no})


def ncr_close(ncr_seq: int, close_kind: str, reason: str | None, a: Actor | None, *, session: Session | None = None, _system: bool = False,
              _no_pass_check: bool = False) -> dict:
    """[종결](7.14절, `NC.DECIDE`). `close_kind`: `처리완료`(세부 `종결대기` — 이음이 없는 재작업은 `재검사대기`에서도, 정함) 또는
    `부적합아님`(사유★, 미결 어디서든. 이음 대상이면 그 이음의 결함 차수 검사가 이미 합격이어야 하고, 열린 `대기` 보수는 04 `joint_cancel_repair`로 닫는다).
    번호가 있으면 IF-MES-07, `NC-CLOSED`. 초안(번호 없음)의 `부적합아님`은 세부만 `종결`로 둔다(ERP로 가지 않음)."""
    s = sess(session)
    n = load(ncr_seq, s, lock=True)
    if not _system:
        need(a, FUNC_DECIDE, s, "부적합을 종결할")
    kind = code_of("5520", close_kind, s, field="close_kind", allowed=("처리완료", "부적합아님"))
    kname = nm(kind, s)
    st = step_of(n, s)
    reason = (reason or "").strip()
    if st == "종결":
        raise NcReject("bad_state", "이미 종결된 부적합입니다.")
    if kname == "처리완료":
        if st != "종결대기":
            raise NcReject("bad_state", f"종결대기인 부적합만 처리완료로 종결합니다(지금 {st}).")
        _verify_retest(n, s)
    else:
        if not reason:
            raise NcReject("need_reason", "부적합아님으로 종결할 때는 사유를 넣으십시오.", {"fields": ["reason"]})
        for t in targets_of(n, s):
            if t.joint_seq and not _no_pass_check and not _joint_passed(t, s):
                raise NcReject("bad_state", f"{t.target_no}의 검사(R{t.defect_rev or 0})가 합격이 아닙니다. 검사를 정정한 뒤 종결하십시오.")
        _cancel_repairs(n, s, f"{n.ncr_no or '초안'} 부적합아님 종결: {reason}")
    frm = _frm(n)
    n.close_kind, n.closed_date, n.closed_by = kind, today(), (who_of(a) if a is not None else None)  # 시스템(행위자 없음)은 NULL
    if n.ncr_no:
        _set(n, s, "종결", "종결")
        seq = enqueue_ncr(n, s)
    else:
        _set(n, s, "종결")
        seq = None
    hist(n, "종결", s, a, frm, seq_no=seq, reason=reason or kname)
    if n.ncr_no:
        w = _wo(n.wo_seq, s)
        notify("NC-CLOSED", group_users("PRODCTL", n.plant_seq, s) + _user_of(n.issued_by, s) + leader_user(w.crew_seq if w else None, s),
               _target(n), {"ncr_no": n.ncr_no, "close_kind": kname}, f"NC-CLOSED:{n.ncr_no}:{n.last_seq_no or 0}", merge_key=_merge(n), s=s)
    return _out(n, s)


def _reset_progress(n: NcNcr, s: Session, only: list[NcNcrTarget] | None = None) -> list[dict]:
    """대상 행의 진행 칸(재작업지시·04 보수·재검사 검사·판정)과 머리의 재작업지시를 비운다(`only`면 그 행만). 옛 값 `[{serl, …}]`(이력용)."""
    old = []
    rows = only if only is not None else targets_of(n, s)
    for t in rows:
        if t.rework_wo_seq or t.repair_seq or t.retest_insp_seq or t.retest_judge:
            old.append({"serl": t.serl, "target_no": t.target_no, "rework_wo_seq": t.rework_wo_seq, "repair_seq": t.repair_seq,
                        "retest_insp_seq": t.retest_insp_seq, "retest_judge": nm(t.retest_judge, s)})
        t.rework_wo_seq = t.repair_seq = t.retest_insp_seq = t.retest_judge = None
    if only is None:
        n.rework_wo_seq = None
    s.flush()
    return old


def ncr_reopen(ncr_seq: int, reason: str, a: Actor | None, *, session: Session | None = None) -> dict:
    """[재개](7.14절, `NC.DECIDE`, 사유★): 종결 → 처리중/결정대기, IF-MES-07. 06 데이터북이 이미 발행된 호기면 경고(`warnings`)."""
    s = sess(session)
    n = load(ncr_seq, s, lock=True)
    need(a, FUNC_DECIDE, s, "부적합을 재개할")
    if step_of(n, s) != "종결" or not n.ncr_no:
        raise NcReject("bad_state", "종결된(발행된) 부적합만 재개합니다.")
    if not (reason or "").strip():
        raise NcReject("need_reason", "재개 사유를 넣으십시오.", {"fields": ["reason"]})
    frm = _frm(n)
    n.close_kind = n.closed_date = n.closed_by = None
    # 7.14절 재개: 대상 행의 진행 칸(재작업지시·보수·재검사)을 비운다 — 옛 보수·옛 재검사 합격으로 다시 종결되지 않게(옛 값은 이력에 남는다).
    # 새 처리유형 결정·동의·재작업지시·보수·재검사를 다시 거친다.
    old_progress = _reset_progress(n, s)
    _set(n, s, "결정대기", "처리중")
    seq = enqueue_ncr(n, s)
    hist(n, "재개", s, a, frm, seq_no=seq, reason=reason.strip(), changes=old_progress or None)
    w = _wo(n.wo_seq, s)
    notify("NC-CLOSED", group_users("PRODCTL", n.plant_seq, s) + _user_of(n.issued_by, s) + leader_user(w.crew_seq if w else None, s),
           _target(n), {"ncr_no": n.ncr_no, "close_kind": "재개 —"}, f"NC-REOPEN:{n.ncr_no}:{seq}", merge_key=_merge(n), s=s)
    warnings = []
    try:
        from ..book.services import book_of_unit

        b = book_of_unit(n.unit_no, n.plant_seq, session=s) if n.unit_no else None
        if b and b.get("issued_at"):
            warnings.append(f"발행된 데이터북 {b.get('book_no')} — 06에서 재발행 검토")
    except Exception as e:  # noqa: BLE001  06이 아직 없거나 고치는 중이어도 삼키지 않는다 — 경고로 싣는다
        log.warning("재개 %s: 데이터북 발행 확인 실패 %s", n.ncr_no, e)
        warnings.append(f"발행된 데이터북 여부를 확인하지 못했습니다({type(e).__name__}) — 06에서 재발행 검토")
    return {**_out(n, s), "warnings": warnings}


def ncr_on_insp_corrected(insp_seq: int, *, session: Session | None = None, who: Actor | None = None) -> list[dict]:
    """검사 정정 확정·취소가 부르는 길(7.14절 "부적합 아님", 04 `open_repair` 알림 대응). `who` = 정정·취소한 사람(이력의 행위자).

    1) 이 검사를 **재검사**로 걸어 둔 `재검사대기`·`종결대기` 부적합은 다시 판정한다(합격이던 재검사가 취소·정정되면 `재검사대기`로 되돌아간다).
    2) 이 검사를 **발견 검사**로 가진 미결 부적합 가운데 불합격이 아니게 된 것(이음 대상은 결함 차수 검사가 지금 합격·면제, 그 밖은 검사 판정이 불합격이 아니거나 취소):
       - **초안**(번호 없음): `부적합아님`(사유 "발견 검사 {검사번호} 정정·취소")으로 자동 종결, 행위자 = `who`(이력).
       - **발행된 것**(결정대기든 처리유형 결정 뒤든): **자동으로 닫지 않는다** — 종결은 품질책임자(`NC.DECIDE`)의 일이다(7.14절 종결, 8.2절). 이력에
         "발견 검사 정정됨 — 품질책임자가 [종결(부적합아님)]을 눌러야 함"을 남기고 품질책임자에게 알린다(결과 `review`). 보수 기록이 있는 건도 같다.
    반환 `[{ncr_seq, ncr_no, result(closed·review·retest_reopened·retest_fail …), message}]`."""
    from ..qi.models import QiInsp

    s = sess(session)
    i = s.get(QiInsp, insp_seq)
    if i is None:
        return []
    out: list[dict] = []
    steps = [cd("5515", "재검사대기", s), cd("5515", "종결대기", s)]
    for n in list(s.scalars(select(NcNcr).join(NcNcrTarget, NcNcrTarget.ncr_seq == NcNcr.ncr_seq)
                            .where(NcNcr.detail_step.in_(steps), NcNcrTarget.retest_insp_seq == insp_seq).distinct())):
        r = _retest_eval(n, s, who)
        if r:
            out.append({"ncr_seq": n.ncr_seq, "ncr_no": n.ncr_no, "result": r, "message": f"{n.ncr_no} 재검사 기록 {i.insp_no} 변경 — {r}"})
    closed = cd("5515", "종결", s)
    for n in list(s.scalars(select(NcNcr).where(NcNcr.found_insp_seq == insp_seq, NcNcr.detail_step != closed).order_by(NcNcr.ncr_seq))):
        ts = targets_of(n, s)
        joint_ts = [t for t in ts if t.joint_seq]
        canceled = nm(i.status, s) == "취소"
        still = (not canceled) and (any(not _joint_passed(t, s) for t in joint_ts) if joint_ts else nm(i.judge, s) == "불합격")
        if still:
            continue
        what = "취소" if canceled else "정정"
        if step_of(n, s) == "초안":
            try:
                with s.begin_nested():
                    ncr_close(n.ncr_seq, "부적합아님", f"발견 검사 {i.insp_no} {what}", who, session=s, _system=True, _no_pass_check=canceled)
                out.append({"ncr_seq": n.ncr_seq, "ncr_no": n.ncr_no, "result": "closed", "message": f"초안 {n.ncr_seq} 부적합아님 종결"})
            except NcReject as e:
                out.append({"ncr_seq": n.ncr_seq, "ncr_no": n.ncr_no, "result": e.code, "message": e.message})
            continue
        msg = f"발견 검사 {i.insp_no} {what}됨 — 품질책임자가 [종결(부적합아님)]을 눌러야 합니다"
        frm = _frm(n)
        hist(n, "수정", s, who, frm, reason=msg[:200], ref_text=i.insp_no)
        notify("NC-CONSENT", group_users("QAMGR", n.plant_seq, s), _target(n), {"ncr_no": n.ncr_no, "kind": f"발견 검사 {i.insp_no} {what}",
                                                                                 "answer": "— 부적합 아님 종결 검토"},
               f"NC-REVIEW:{n.ncr_seq}:{i.correct_cnt}:{what}", merge_key=_merge(n), s=s)
        out.append({"ncr_seq": n.ncr_seq, "ncr_no": n.ncr_no, "result": "review", "message": msg})
    return out


# ================================================================ 조회


def open_ncr(scope: dict, *, session: Session | None = None) -> list[dict]:
    """`services.open_ncr`의 구현(9.4절)."""
    s = sess(session)
    keys = [k for k in ("plan_seq", "wo_seq", "unit_no", "pjt_no", "item_seq", "joint_seq") if (scope or {}).get(k) not in (None, "")]
    if len(keys) != 1:
        raise NcReject("bad_scope", "범위 키(plan_seq·wo_seq·unit_no·pjt_no·item_seq·joint_seq)는 하나만 줍니다.")
    k, v = keys[0], scope[keys[0]]
    closed = cd("6036", "종결", s)
    q = select(NcNcr).where(NcNcr.ncr_no.is_not(None), NcNcr.status.is_not(None), NcNcr.status != closed)
    if k in ("plan_seq", "wo_seq", "item_seq"):
        col = {"plan_seq": WoWorkorder.plan_seq, "wo_seq": WoWorkorder.wo_seq, "item_seq": WoWorkorder.item_seq}[k]
        wos = select(WoWorkorder.wo_seq).where(col == int(v))
        q = q.where(NcNcr.wo_seq.in_(wos) | NcNcr.found_wo_seq.in_(wos)) if k != "item_seq" else q.where(NcNcr.wo_seq.in_(wos))
    elif k == "joint_seq":
        q = q.where(NcNcr.ncr_seq.in_(select(NcNcrTarget.ncr_seq).where(NcNcrTarget.joint_seq == int(v))))
    else:
        q = q.where(getattr(NcNcr, k) == str(v).strip())
    d0 = today()
    out = []
    for n in s.scalars(q.order_by(NcNcr.issue_date, NcNcr.ncr_seq)):
        w = _wo(n.wo_seq, s)
        out.append({"ncr_seq": n.ncr_seq, "ncr_no": n.ncr_no, "issue_date": n.issue_date, "status": n.status, "detail_step": n.detail_step,
                    "disp_kind": n.disp_kind, "target_text": n.target_text, "wo_no": w.erp_wo_no if w else None,
                    "days": (d0 - n.issue_date).days if n.issue_date else None, "status_name": nm(n.status, s),
                    "detail_step_name": nm(n.detail_step, s), "disp_kind_name": nm(n.disp_kind, s)})
    return out


def plan_of(n: NcNcr, s: Session) -> WoPlan | None:
    w = _wo(n.wo_seq, s)
    return s.get(WoPlan, w.plan_seq) if w else None
