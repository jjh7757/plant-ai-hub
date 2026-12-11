"""IF-PMS-08 자재 갈래 수신 (설계서 05 7.4절, 연동 계약 4.2절): 조달 자재 `mf_mat`, 납품예정일 변경 이력 `mf_mat_due_hist`.

본문은 ERP가 이미 보내는 모양이다(`erp/modules/pu/interfaces/pms_procure.py`):
`{kind: "materials", batch_id, pjt_no, rows: [행…], batch_end: {batch_id, row_count}}`. 프로젝트 하나에 한 건이고 연동 키는 `MAT:{프로젝트번호}`다.
프로젝트가 없을 때의 보류는 `pq.dispatch`가 이미 했다.

행 키는 **ERP 코드의 이름 그대로** 읽는다(05 6.9절 칸 이름과 다른 것은 아래 표처럼 받는 쪽에서 맞춘다. `plant/pms/연동-요청.md`):

| ERP 행 키 | `mf_mat` 칸 | 비고 |
|---|---|---|
| `bom_serl` | `erp_bom_serl` | 필수 |
| `unit_no` | `erp_unit_no` | 호기 공통 줄은 `""` |
| `unit` | `qty_unit` | 단위 이름 |
| `supply_kind` `{code, name}` | `supply_kind_cd` | 이름이 5006 소분류 이름과 같을 때 코드로 |
| `stage` | `stage_cd` | 5005 소분류 이름(요청 전·요청·품의·발주·납품·입고) |
| `delay_days` | `erp_delay_days` | |
| `sec_grade` | `sec_grade` | 정수 1~4 → 코드 1008 |
| 그 밖 `item_no`·`item_name`·`spec`·`need_qty`·`req_qty`·`appr_qty`·`po_qty`·`dlv_qty`·`in_qty`·`last_po_no`·`vendor_name`·`orig_due_date`·`cur_due_date` | 같은 이름 | |

6.9절 이름(`erp_unit_no`·`qty_unit`·`erp_delay_days`·`supply_kind_cd`)으로 와도 받는다.
**순서(연동 계약 6절 "순서")**: 배치 번호 `PU{YYYYMMDD}-{실행 순번}`은 ERP가 일 배치를 돌 때마다 커진다(날짜, 같은 날이면 실행 순번). 이미 받은 배치 번호
(`mf_mat.last_batch_id`의 최댓값)보다 **작은** 번호의 본문은 옛 배치가 뒤늦게 온 것이라 통째로 건너뛴다(`skipped`와 경고). 그대로 반영하면 납품예정일이 되돌아가
변경 이력이 다시 쌓이고 끝 표시가 새 행을 `ERP에서 없어짐`으로 가린다. 같은 번호는 덮어쓴다(같은 건 다시 받기). 번호가 이 모양이 아니면 순서를 알 수 없으니 거르지 않는다.
수신에서는 경고를 계산하지 않는다(5절: 매일 배치 `MF.DAILY`가 한꺼번에 계산해 알림이 하루 한 번만 나가게 한다). 단 ERP에서 없어진 행의 열린 경고는 닫는다.
"""

from __future__ import annotations

import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock

from ..sy.models import SyCode
from .models import MfMat, MfMatDueHist, MfUnit
from .services import _by_num, _d, _dec, _level


def _pick(row: dict, *names):
    for n in names:
        if row.get(n) is not None:
            return row[n]
    return None


def _name_codes(s: Session, major: str) -> dict[str, str]:
    return {c.code_name: c.code_cd for c in s.scalars(select(SyCode).where(SyCode.major_cd == major))}


_BATCH_ORDER = re.compile(r"(\d{8})-(\d+)$")


def batch_order(batch_id: str | None) -> tuple[int, int] | None:
    """배치 번호 `PU20270117-18` → (20270117, 18). 이 모양이 아니면 None(순서를 알 수 없다)."""
    m = _BATCH_ORDER.search(batch_id or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def last_batch_order(s: Session, pjt: int) -> tuple[int, int] | None:
    """그 프로젝트가 이미 반영한 가장 큰 배치 번호(순서를 알 수 있는 것만)."""
    seen = [batch_order(b) for b in s.scalars(select(MfMat.last_batch_id).where(MfMat.pjt_seq == pjt, MfMat.last_batch_id.is_not(None)).distinct())]
    seen = [x for x in seen if x is not None]
    return max(seen) if seen else None


def receive_materials(s: Session, body: dict, if_request_id: str | None = None, *, project=None) -> dict:
    """자재 갈래. `project`는 02 `pj_project` 행(부른 쪽이 찾았다). 행마다 세이브포인트라 한 줄이 틀리면 그 줄만 `errors`에 담는다(9.3절)."""
    if project is None:
        from ..pj.models import PjProject

        project = s.scalars(select(PjProject).where(PjProject.erp_pjt_no == str(body.get("pjt_no") or "").strip())).first()
    pjt = project.pjt_seq
    pjt_no = project.erp_pjt_no
    now = clock.now()
    rows = [r for r in (body.get("rows") or []) if isinstance(r, dict)]
    end = body.get("batch_end") if isinstance(body.get("batch_end"), dict) else None
    batch_id = str(body.get("batch_id") or (end or {}).get("batch_id") or "").strip()[:30] or None

    order, last = batch_order(batch_id), last_batch_order(s, pjt)
    if order is not None and last is not None and order < last:
        return {"result": "ok", "processed": 0, "skipped": len(rows), "errors": [], "gone_cnt": 0,
                "warnings": [f"MAT:{pjt_no}: 배치 {batch_id}는 이미 반영한 배치보다 옛 것이라 건너뛰었습니다"]}
    units = {u.erp_unit_no: u for u in s.scalars(select(MfUnit).where(MfUnit.pjt_seq == pjt))}
    existing = {(m.erp_bom_serl, m.erp_unit_no): m for m in s.scalars(select(MfMat).where(MfMat.pjt_seq == pjt))}
    kinds, stages = _name_codes(s, "5006"), _name_codes(s, "5005")
    processed = 0
    errors: list[dict] = []
    warnings: list[str] = []

    for r in rows:
        unit_no = str(_pick(r, "unit_no", "erp_unit_no") or "").strip()
        try:
            serl = int(r["bom_serl"] if r.get("bom_serl") is not None else r["erp_bom_serl"])
        except (KeyError, TypeError, ValueError):
            errors.append({"key": f"MAT:{pjt_no}:?:{unit_no}", "message": "재료자원 행 번호(bom_serl)가 없거나 숫자가 아닙니다"})
            continue
        key = f"MAT:{pjt_no}:{serl}:{unit_no}"
        had = (serl, unit_no) in existing
        try:
            with s.begin_nested():
                warns = _save_row(s, pjt, serl, unit_no, r, existing, units, kinds, stages, batch_id, if_request_id, now, key)
            warnings += warns
            processed += 1
        except Exception as e:  # noqa: BLE001  행 하나의 실패가 나머지를 막지 않는다
            if not had:
                existing.pop((serl, unit_no), None)  # 세이브포인트가 되돌린 새 행
            errors.append({"key": key, "message": str(e)})

    gone = _hide_gone(s, pjt, batch_id, end, warnings)
    return {"result": "partial" if errors else "ok", "processed": processed, "skipped": 0, "errors": errors, "warnings": warnings, "gone_cnt": gone}


def _save_row(s: Session, pjt: int, serl: int, unit_no: str, r: dict, existing: dict, units: dict, kinds: dict, stages: dict,
              batch_id: str | None, rid: str | None, now, key: str) -> list[str]:
    warns: list[str] = []
    unit = units.get(unit_no) if unit_no else None
    if unit_no and unit is None:
        warns.append(f"{key}: 호기번호 '{unit_no}'를 찾지 못해 호기 없이 저장했습니다")
    sk = _pick(r, "supply_kind", "supply_kind_cd")
    sk_name = sk.get("name") if isinstance(sk, dict) else sk
    supply_cd = kinds.get(str(sk_name).strip()) if sk_name not in (None, "") else None
    if sk_name not in (None, "") and supply_cd is None:
        warns.append(f"{key}: 조달구분 '{sk_name}'에 맞는 코드가 없습니다")
    stage_raw = r.get("stage")
    stage_cd = stages.get(str(stage_raw).strip()) if stage_raw not in (None, "") else None
    if stage_raw not in (None, "") and stage_cd is None:
        warns.append(f"{key}: 진행 단계 '{stage_raw}'에 맞는 코드가 없습니다")
    grade = _by_num(s, "1008", r.get("sec_grade"), "사내")
    cur_due, orig_due = _d(r.get("cur_due_date")), _d(r.get("orig_due_date"))

    m = existing.get((serl, unit_no))
    created = m is None
    if created:
        m = MfMat(pjt_seq=pjt, erp_bom_serl=serl, erp_unit_no=unit_no, sec_grade=grade, alert_level=0, is_gone=False)
        s.add(m)
    before_due = None if created else m.cur_due_date
    m.unit_seq = unit.unit_seq if unit else None
    m.supply_kind_cd = supply_cd
    m.item_no, m.item_name, m.spec = r.get("item_no"), r.get("item_name"), r.get("spec")
    m.qty_unit = _pick(r, "unit", "qty_unit")
    m.need_qty = _dec(r.get("need_qty"))
    m.stage_cd = stage_cd
    m.req_qty, m.appr_qty, m.po_qty = _dec(r.get("req_qty")), _dec(r.get("appr_qty")), _dec(r.get("po_qty"))
    m.dlv_qty, m.in_qty = _dec(r.get("dlv_qty")), _dec(r.get("in_qty"))
    m.last_po_no, m.vendor_name = r.get("last_po_no"), r.get("vendor_name")
    m.cur_due_date = cur_due
    if orig_due is not None or created:
        m.orig_due_date = orig_due if orig_due is not None else cur_due  # 최초는 한 번 받으면 지우지 않는다
    m.due_shift_days = (m.cur_due_date - m.orig_due_date).days if m.cur_due_date and m.orig_due_date else None
    delay = _pick(r, "delay_days", "erp_delay_days")
    m.erp_delay_days = int(delay) if delay not in (None, "") else 0
    if not created and _level(s, grade) < _level(s, m.sec_grade):
        pass  # 받은 등급이 낮으면 지금 등급을 둔다(연동 계약 3절)
    else:
        m.sec_grade = grade
    m.is_gone = False  # 다시 오면 끈다(7.4절 4)
    m.last_batch_id = batch_id
    m.if_request_id = rid
    m.recv_at = now
    s.flush()
    existing[(serl, unit_no)] = m
    # 7.4절 2: 현재 납품예정일이 지난 값과 다르면 한 줄(처음 받는 값은 변경이 아니다)
    if before_due is not None and cur_due is not None and cur_due != before_due:
        s.add(MfMatDueHist(mat_seq=m.mat_seq, before_date=before_due, after_date=cur_due, shift_days=(cur_due - before_due).days, po_no=m.last_po_no, recv_at=now))
        s.flush()
    return warns


def _hide_gone(s: Session, pjt: int, batch_id: str | None, end: dict | None, warnings: list[str]) -> int:
    """7.4절 4: 끝 표시의 행 수와 이번 배치 번호로 받은 행 수가 같으면 이 배치에 오지 않은 행을 `ERP에서 없어짐`으로 가린다.
    다르면(덜 옴) 아무것도 가리지 않고 경고를 남긴다. 끝 표시가 없으면 가리지 않는다."""
    if end is None or not batch_id:
        return 0
    try:
        want = int(end.get("row_count"))
    except (TypeError, ValueError):
        warnings.append(f"끝 표시의 행 수가 숫자가 아니어서 없어진 행을 가리지 않았습니다(배치 {batch_id})")
        return 0
    if str(end.get("batch_id") or batch_id) != batch_id:
        warnings.append(f"끝 표시의 배치 번호({end.get('batch_id')})가 본문의 배치 번호({batch_id})와 달라 없어진 행을 가리지 않았습니다")
        return 0
    got = s.scalar(select(func.count()).select_from(MfMat).where(MfMat.pjt_seq == pjt, MfMat.last_batch_id == batch_id)) or 0
    if got != want:
        warnings.append(f"끝 표시의 행 수({want})와 받은 행 수({got})가 달라 없어진 행을 가리지 않았습니다(배치 {batch_id})")
        return 0
    stale = list(s.scalars(select(MfMat).where(MfMat.pjt_seq == pjt, MfMat.is_gone.is_(False),
                                               (MfMat.last_batch_id.is_(None)) | (MfMat.last_batch_id != batch_id))))
    if not stale:
        return 0
    from .mat_alert import close_alerts

    for m in stale:
        m.is_gone = True
    s.flush()
    close_alerts(s, [m.mat_seq for m in stale], clock.today())
    return len(stale)
