"""기준선 저장·삭제와 IF-PMS-04 WBS 내보내기 (PMS 02 7.9·7.18절, 02-09, 4.4절 번호, 9.1절 "WBS 내보내기").

| 처리 | 설명 |
|---|---|
| `check_baseline(s, *, pjt_seq, has_unsaved=False)` | 7.9절 저장 점검. `{"blocking": [...], "warnings": [...]}`. 02-09 창이 열 때 보인다(아무것도 쓰지 않는다) |
| `save_baseline(s, *, pjt_seq, kind, reason_cd, reason_text, user_seq, description=None, has_unsaved=False)` | 초기계획(`kind="초기"`, `BL00`) 또는 변경계획(`kind="변경"`, `BL01`…) 저장 |
| `delete_baseline(s, *, pjt_seq, bl_no, user_seq)` | 초기계획 삭제(`PJ_BASELINE0_LOCK` 전, 변경계획이 없을 때만) |
| `update_baseline_description(s, *, pjt_seq, bl_no, description, user_seq)` | 설명 고치기(마지막 변경계획 또는 아직 변경계획이 없는 초기계획) |
| `build_wbs_payload(s, pjt_seq, bl_no=None)` | IF-PMS-04 본문(아래). 기준선이 없으면 None(`GET …/wbs`는 `404 no_baseline`) |

### 점검 (7.9절)
막는 것(`blocking`, `save_baseline`은 `Conflict`·`Invalid`): `UNSAVED`(편집 중 저장하지 않은 바꿈 — 화면이 `has_unsaved`로 알린다, 다른 사람이 편집 잠금을 쥔 경우도 같다),
`PROJECT_CLOSED`(홀드·종료), `DATE_BLANK`(계획 날짜가 빈 말단), `CYCLE`(선행관계 순환).
경고(`warnings`, 막지 않는다): `NO_ASSIGNEE`(담당자 없는 말단. 마일스톤 제외), `KEY_NOT_LAST`(Key 작업이 없거나 마지막이 아닌 STAGE), `NO_SHIP`(출하 마일스톤 없는 호기),
`SHIP_LATE`(출하 마일스톤 계획이 납품예정일보다 늦은 호기), `DELIV_UNSET`(지정 산출물 종류가 `미지정`인 주요 작업), `GATE`(04 `gate_sync` 경고 — 저장 결과에만).
항목: `{"code", "message", "count", "task_keys"(최대 20), "unit_seq"?}`.

### 저장 규칙 (02-09)
- PM만 저장한다(`WB_BASELINE`). 초기계획은 하나다. 실적이 승인되기 전(`PJ_BASELINE0_LOCK` = `실적 승인 뒤`) 또는 저장 전(`저장 즉시`)에는 다시 저장(덮어쓰기)할 수 있고, 그 뒤에는 `Conflict`(`baseline0_locked`).
- 변경계획은 초기계획이 있어야 하고(`no_initial`), 번호는 1부터 올라가며 사유(발주처 요청·설계 변경·자재 지연·제작 지연·재작업·Catch-Up Plan·기타)가 필수다.
  `pj_project.pending_catchup_seq`가 있으면 `catchup_seq`로 남고 사유 기본값은 `Catch-Up Plan`이다.
- 기준선 작업 행은 PROJECT 행을 뺀 작업 전부다. 가중치 `weight_days`는 말단 = 계획 기간 일 수(마일스톤 0), 요약 = 하위 말단 합. STAGE의 상위 키는 비운다.
- 저장 순서(한 트랜잭션): 기준선 머리·작업 → 스냅샷(`초기계획 저장`/`변경계획 저장`) → 히스토리 `기준선`("BL01 저장, 사유 Catch-Up Plan (CU-001)") → `PJ-BL-SAVED`(변경계획만, 프로젝트 PMO에게)
  → IF-PMS-04 통지 `enqueue`(자체 투자 프로젝트는 보내지 않는다) → 04 `gate_sync` → `pending_catchup_seq`가 있으면 03 `wk_catchup_applied`(`catchup_seq`, `bl_no`) 뒤 비움(7.18절)
  → `recalc_forecast` → 03 `wk_rejudge` → 프로젝트 상태 다시 판정(7.10절, 사유 `기준선 저장`).
- 출력: `{"ok", "bl_seq", "bl_no", "bl_name", "kind", "task_count", "snap_seq", "overwritten"(bool), "if_outbox_seq"(자체 투자면 None), "warnings", "catchup": 03의 반환 또는 None,
  "gate", "rejudge", "status": 판정 결과 한 줄}`.

### IF-PMS-04 본문 `build_wbs_payload` (9.1절 "WBS 내보내기" 표의 영문 스네이크 키)
```
{"erp_pjt_no": ERP 프로젝트번호, "baseline_no": "BL01", "bl_name": "변경계획1", "saved_at": ISO 시각, "plan_from", "plan_to": 그 기준선의 PROJECT 계획,
 "tasks": [{"task_key", "parent_key"(STAGE는 None), "wbs_no", "task_name"(STAGE는 표준 STAGE 이름), "task_type"("STAGE"|"모듈"|"TASK"), "task_flag"("주요"|"Key"|None),
            "plan_from", "plan_to", "plan_days", "weight"(= `weight_days`: 말단 = 계획 기간 일 수, 요약 = 하위 말단 합), "plan_mh"(1차는 늘 None), "erp_unit_no"(ERP 호기번호, 호기 공통이면 None),
            "dept_cd"(담당 부서의 ERP 부서코드, 없으면 None)}]}
```
날짜는 `YYYY-MM-DD` 글. 가장 최근 기준선(또는 `bl_no`로 고른 것)의 값이고 지금 계획(편집 저장분)은 보내지 않는다. 키 이름은 ERP `wbs_services.py` 머리말을 따랐다(`task_type`·`task_flag`는 코드 이름 글). 연동 키는 프로젝트번호(`erp_pjt_no`)다 — 새 통지가 아직 안 보낸 옛 통지를 대체한다. 송신 경로 `POST /if/v1/erp/pms-wbs`는 `interfaces/wbs_out.py`.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, Forbidden, Invalid

from ..sy.models import SyDept
from ..sy.services import config, dept_of, enqueue
from .common import (
    cd, children_map, gr_gate_sync, is_work_leaf, load_deps, load_tasks, mf_units, name_of, project_of, root_of, stage_names, title_of, type_cds,
    user_name_map, wk_rejudge,
)
from .edit import ship_late_warnings
from .history import History
from .models import PjProject, WbBaseline, WbBaselineTask, WbSnapshot, WbTask, WbTaskAssign

REASONS = ("발주처 요청", "설계 변경", "자재 지연", "제작 지연·재작업", "Catch-Up Plan", "기타")


def _item(code_: str, message: str, tasks: list[WbTask] | None = None, **extra) -> dict:
    keys = [t.task_key for t in (tasks or [])]
    return {"code": code_, "message": message, "count": len(keys) if tasks is not None else extra.pop("count", 1), "task_keys": keys[:20], **extra}


def check_baseline(s: Session, *, pjt_seq: int, has_unsaved: bool = False, by_user_seq: int | None = None) -> dict:
    from . import schedule
    from .lock import lock_status

    p = project_of(s, pjt_seq)
    tasks = load_tasks(s, pjt_seq)
    ch = children_map(tasks)
    types = type_cds(s)
    stages = stage_names(s)
    blocking: list[dict] = []
    if has_unsaved:
        blocking.append(_item("UNSAVED", "저장하지 않은 바뀐 내용이 있습니다. 먼저 저장하십시오."))
    elif by_user_seq is not None:
        lk = lock_status(s, pjt_seq=pjt_seq)
        if lk and lk["user_seq"] != by_user_seq:
            blocking.append(_item("UNSAVED", f"{lk['user_name']}님이 편집 중입니다. 편집이 끝난 뒤 저장하십시오."))
    if name_of(s, p.mgmt_status_cd) in ("홀드", "종료"):
        blocking.append(_item("PROJECT_CLOSED", "홀드·종료된 프로젝트는 기준선을 저장할 수 없습니다."))
    leaves = [t for t in tasks if is_work_leaf(t, ch, types)]
    blank = [t for t in leaves if t.plan_from is None or t.plan_to is None]
    if blank:
        blocking.append(_item("DATE_BLANK", f"계획 날짜가 빈 작업이 {len(blank)}건 있습니다(ID {', '.join(str(t.disp_id) for t in blank[:10])}).", blank))
    deps = load_deps(s, pjt_seq)
    leaf_seqs = {t.task_seq for t in leaves}
    preds: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for d in deps:
        if d.pred_task_seq in leaf_seqs and d.succ_task_seq in leaf_seqs:
            preds[d.succ_task_seq].append((d.pred_task_seq, d.lag_days or 0))
    cyc = schedule.find_cycle(sorted(leaf_seqs), preds)
    if cyc:
        by_seq = {t.task_seq: t for t in tasks}
        blocking.append(_item("CYCLE", "선행관계가 순환합니다: ID " + ", ".join(str(by_seq[c].disp_id) for c in sorted(cyc)[:10]), [by_seq[c] for c in cyc]))

    warnings: list[dict] = []
    assigned = {a for a in s.scalars(select(WbTaskAssign.task_seq).where(WbTaskAssign.task_seq.in_(leaf_seqs or {-1})))}
    no_assign = [t for t in leaves if not t.is_milestone and t.task_seq not in assigned]
    if no_assign:
        warnings.append(_item("NO_ASSIGNEE", f"담당자가 없는 작업이 {len(no_assign)}건 있습니다.", no_assign))
    key_cd = cd(s, "2005", "Key")
    for st in (t for t in tasks if t.task_type_cd == types["STAGE"]):
        under = [x for x in leaves if _is_under(x, st, tasks)]
        keys = [x for x in under if x.task_flag_cd == key_cd]
        label = f"STAGE {title_of(st, stages)}"
        if not keys:
            warnings.append(_item("KEY_NOT_LAST", f"{label}에 Key 작업이 없습니다.", [st]))
            continue
        last_to = max((x.plan_to for x in under if x.plan_to), default=None)
        if last_to and max((k.plan_to for k in keys if k.plan_to), default=None) != last_to:
            warnings.append(_item("KEY_NOT_LAST", f"{label}의 Key 작업이 마지막 작업이 아닙니다.", keys))
    ship_cd = cd(s, "2006", "출하")
    ship_units = {t.unit_seq for t in leaves if t.is_milestone and t.proc_cd == ship_cd and t.unit_seq is not None}
    for u in mf_units(s, pjt_seq):
        if u["unit_seq"] not in ship_units:
            warnings.append(_item("NO_SHIP", f"{u.get('unit_order') or u['unit_seq']}호기에 출하 마일스톤이 없습니다.", unit_seq=u["unit_seq"], count=1))
    warnings += ship_late_warnings(s, pjt_seq, tasks)
    main_cd = cd(s, "2005", "주요")
    unset = [t for t in leaves if t.task_flag_cd == main_cd and t.deliv_kind_seq is None]
    if unset:
        warnings.append(_item("DELIV_UNSET", f"지정 산출물 종류가 `미지정`인 주요 작업이 {len(unset)}건 있습니다.", unset))
    return {"blocking": blocking, "warnings": warnings}


def _is_under(t: WbTask, anc: WbTask, tasks: list[WbTask]) -> bool:
    by_seq = {x.task_seq: x for x in tasks}
    cur = t
    while cur is not None and cur.parent_seq is not None:
        if cur.parent_seq == anc.task_seq:
            return True
        cur = by_seq.get(cur.parent_seq)
    return False


def _next_no(s: Session, pjt_seq: int) -> tuple[int, str]:
    nums = [int(b[2:]) for b in s.scalars(select(WbBaseline.bl_no).where(WbBaseline.pjt_seq == pjt_seq)) if b[2:].isdigit()]
    n = max(nums, default=0) + 1
    if n > 99:
        raise Conflict("기준 계획 번호는 BL99까지입니다.")
    return n, f"BL{n:02d}"


def _initial(s: Session, pjt_seq: int) -> WbBaseline | None:
    return s.scalars(select(WbBaseline).where(WbBaseline.pjt_seq == pjt_seq, WbBaseline.bl_kind_cd == cd(s, "2008", "초기계획"))
                     .order_by(WbBaseline.bl_seq)).first()


def _initial_locked(s: Session, pjt_seq: int, tasks: list[WbTask]) -> bool:
    mode = config("PJ_BASELINE0_LOCK", "실적 승인 뒤", session=s)
    if mode == "저장 즉시":
        return True
    return any(t.act_from is not None for t in tasks if t.is_leaf)


def _require_pm(p: PjProject, user_seq: int) -> None:
    if p.pm_user_seq != user_seq:
        raise Forbidden("기준선은 프로젝트 PM만 저장할 수 있습니다.")


def _write_tasks(s: Session, bl: WbBaseline, pjt_seq: int) -> int:
    tasks = load_tasks(s, pjt_seq)
    by_seq = {t.task_seq: t for t in tasks}
    stages = stage_names(s)
    units = {u["unit_seq"]: u.get("erp_unit_no") or u.get("unit_no") for u in mf_units(s, pjt_seq)}
    n = 0
    for t in sorted(tasks, key=lambda t: t.disp_id or 0):
        if t.parent_seq is None:
            continue
        par = by_seq.get(t.parent_seq)
        s.add(WbBaselineTask(bl_seq=bl.bl_seq, task_key=t.task_key, parent_key=par.task_key if par and par.parent_seq is not None else None,
                             wbs_no=t.wbs_no, disp_id=t.disp_id, task_name=title_of(t, stages), task_type_cd=t.task_type_cd,
                             task_flag_cd=t.task_flag_cd, proc_cd=t.proc_cd, stage_seq=t.stage_seq, unit_seq=t.unit_seq,
                             erp_unit_no=units.get(t.unit_seq) if t.unit_seq is not None else None, dept_seq=t.dept_seq,
                             is_milestone=bool(t.is_milestone), is_leaf=bool(t.is_leaf), plan_from=t.plan_from, plan_to=t.plan_to,
                             plan_days=t.plan_days, weight_days=t.weight_days))
        n += 1
    s.flush()
    return n


def save_baseline(s: Session, *, pjt_seq: int, kind: str, reason_cd: str | None, reason_text: str | None, user_seq: int,
                  description: str | None = None, has_unsaved: bool = False, path: str = "화면") -> dict:
    from . import schedule, snapshot, status

    p = project_of(s, pjt_seq)
    _require_pm(p, user_seq)
    if kind not in ("초기", "변경"):
        raise Invalid("기준선 종류는 초기 또는 변경입니다.")
    chk = check_baseline(s, pjt_seq=pjt_seq, has_unsaved=has_unsaved, by_user_seq=user_seq)
    if chk["blocking"]:
        b = chk["blocking"][0]
        exc = Invalid if b["code"] in ("DATE_BLANK", "CYCLE") else Conflict
        raise exc(" ".join(x["message"] for x in chk["blocking"]), **({"blocking": chk["blocking"]} if exc is Conflict else {}))
    tasks = load_tasks(s, pjt_seq)
    root = root_of(tasks)
    init = _initial(s, pjt_seq)
    overwritten = False
    if kind == "초기":
        if init is not None:
            if _initial_locked(s, pjt_seq, tasks):
                raise Conflict("초기계획은 실적이 승인된 뒤에는 다시 저장하거나 지울 수 없습니다. 변경계획으로 저장하십시오.", code="baseline0_locked")
            overwritten = True
        reason_name, reason_text = None, None
    else:
        if init is None:
            raise Conflict("변경계획은 초기계획을 저장한 뒤에 저장할 수 있습니다.", code="no_initial")
        reason_name = reason_cd or ("Catch-Up Plan" if p.pending_catchup_seq else None)
        if reason_name not in REASONS:
            raise Invalid("변경 사유를 고르십시오(" + " / ".join(REASONS) + ").")
    now = clock.now()
    catchup = p.pending_catchup_seq if kind == "변경" else None
    if overwritten:
        bl = init
        s.execute(delete(WbBaselineTask).where(WbBaselineTask.bl_seq == bl.bl_seq))
        bl.description, bl.saved_by, bl.saved_at = description, user_seq, now
        bl.act_dept_seq = dept_of(user_seq, session=s)
        bl.plan_from, bl.plan_to = root.plan_from, root.plan_to
    else:
        if kind == "초기":
            num, bl_no, name, kind_cd = 0, "BL00", "초기계획", cd(s, "2008", "초기계획")
        else:
            num, bl_no = _next_no(s, pjt_seq)
            name, kind_cd = f"변경계획{num}", cd(s, "2008", "변경계획")
        bl = WbBaseline(pjt_seq=pjt_seq, bl_no=bl_no, bl_kind_cd=kind_cd, bl_name=name, description=description, reason_cd=reason_name,
                        reason_text=reason_text, catchup_seq=catchup, saved_by=user_seq, saved_at=now, act_dept_seq=dept_of(user_seq, session=s),
                        plan_from=root.plan_from, plan_to=root.plan_to, task_count=0)
        s.add(bl)
        s.flush()
    bl.task_count = _write_tasks(s, bl, pjt_seq)
    snap_seq = snapshot.make_snapshot(s, pjt_seq=pjt_seq, trigger="초기계획 저장" if kind == "초기" else "변경계획 저장", user_seq=user_seq, bl_seq=bl.bl_seq)
    bl.snap_seq = snap_seq
    p.current_bl_seq = bl.bl_seq
    h = History(s, pjt_seq, user_seq, path)
    line = f"{bl.bl_no} {'다시 저장' if overwritten else '저장'}"
    if kind == "변경":
        line += f", 사유 {reason_name}" + (f" ({_catchup_label(s, catchup)})" if catchup else "")
    h.add("기준선", "기준선", after=line, src_kind="기준선", src_key=bl.bl_no)
    h.attach_snapshot(snap_seq)
    if kind == "변경":
        from ..sy.services import nt_put

        if p.pmo_user_seq:
            nt_put("PJ-BL-SAVED", [p.pmo_user_seq], {"pjt_seq": pjt_seq, "ref_table": "wb_baseline", "ref_seq": bl.bl_seq},
                   {"pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "actor_name": user_name_map(s, [user_seq]).get(user_seq) or "",
                    "bl_no": bl.bl_no, "bl_name": bl.bl_name, "pjt_seq": pjt_seq}, dedup_key=f"{pjt_seq}:{bl.bl_no}:{bl.bl_seq}:{snap_seq}", session=s)
    outbox_seq = None
    if name_of(s, p.kind_cd) != "자체 투자":
        row = enqueue("IF-PMS-04", p.erp_pjt_no, build_wbs_payload(s, pjt_seq, bl.bl_no), src=("wb_baseline", bl.bl_seq),
                      sec_grade=p.sec_grade_cd, session=s)
        outbox_seq = row.outbox_seq
    bl.if_outbox_seq = outbox_seq
    s.flush()

    gate = gr_gate_sync(s, pjt_seq)
    warnings = chk["warnings"] + [{"code": "GATE", "message": w, "count": 1, "task_keys": []} for w in (gate.get("warnings") or [])]
    applied = None
    if p.pending_catchup_seq:
        try:
            from pms.modules.wk import services as wk

            applied = wk.wk_catchup_applied(s, catchup_seq=p.pending_catchup_seq, bl_no=bl.bl_no)
        except ImportError:
            applied = None
        if isinstance(applied, dict) and not applied.get("ok", True):
            warnings.append({"code": "CATCHUP_NOT_APPLIED", "message": applied.get("reason") or "Catch-Up 반영 표시를 하지 못했습니다.", "count": 1, "task_keys": []})
        p.pending_catchup_seq = None
    schedule.recalc_forecast(s, pjt_seq=pjt_seq)
    rejudge = wk_rejudge(s, pjt_seq)
    judged = status.judge_project_status(s, pjt_seq=pjt_seq, reason="기준선 저장", by_user_seq=user_seq)["results"][0]
    s.flush()
    return {"ok": True, "bl_seq": bl.bl_seq, "bl_no": bl.bl_no, "bl_name": bl.bl_name, "kind": kind, "task_count": bl.task_count, "snap_seq": snap_seq,
            "overwritten": overwritten, "if_outbox_seq": outbox_seq, "warnings": warnings, "catchup": applied, "gate": gate, "rejudge": rejudge,
            "status": judged}


def delete_baseline(s: Session, *, pjt_seq: int, bl_no: str, user_seq: int, path: str = "화면") -> dict:
    p = project_of(s, pjt_seq)
    _require_pm(p, user_seq)
    bl = s.scalars(select(WbBaseline).where(WbBaseline.pjt_seq == pjt_seq, WbBaseline.bl_no == bl_no)).first()
    if bl is None:
        raise Invalid("기준선을 찾을 수 없습니다.")
    if bl.bl_no != "BL00":
        raise Conflict("변경계획은 지울 수 없습니다.", code="baseline_not_deletable")
    if s.scalar(select(WbBaseline.bl_seq).where(WbBaseline.pjt_seq == pjt_seq, WbBaseline.bl_no != "BL00").limit(1)) is not None:
        raise Conflict("변경계획이 있으면 초기계획을 지울 수 없습니다.", code="baseline_not_deletable")
    if _initial_locked(s, pjt_seq, load_tasks(s, pjt_seq)):
        raise Conflict("초기계획은 실적이 승인된 뒤에는 다시 저장하거나 지울 수 없습니다.", code="baseline0_locked")
    s.execute(update(WbSnapshot).where(WbSnapshot.bl_seq == bl.bl_seq).values(bl_seq=None))
    s.execute(delete(WbBaselineTask).where(WbBaselineTask.bl_seq == bl.bl_seq))
    s.delete(bl)
    s.flush()
    if p.current_bl_seq == bl.bl_seq:
        p.current_bl_seq = None
    History(s, pjt_seq, user_seq, path).add("기준선", "기준선", before=f"{bl_no} 삭제", src_kind="기준선", src_key=bl_no)
    s.flush()
    return {"ok": True, "bl_no": bl_no}


def update_baseline_description(s: Session, *, pjt_seq: int, bl_no: str, description: str | None, user_seq: int) -> dict:
    p = project_of(s, pjt_seq)
    _require_pm(p, user_seq)
    last = s.scalar(select(WbBaseline.bl_no).where(WbBaseline.pjt_seq == pjt_seq).order_by(WbBaseline.bl_no.desc()))
    bl = s.scalars(select(WbBaseline).where(WbBaseline.pjt_seq == pjt_seq, WbBaseline.bl_no == bl_no)).first()
    if bl is None:
        raise Invalid("기준선을 찾을 수 없습니다.")
    if bl_no != last:
        raise Conflict("마지막 기준선의 설명만 고칠 수 있습니다.", code="baseline_not_editable")
    bl.description = description
    s.flush()
    return {"ok": True, "bl_no": bl_no}


def build_wbs_payload(s: Session, pjt_seq: int, bl_no: str | None = None) -> dict | None:
    p = project_of(s, pjt_seq)
    q = select(WbBaseline).where(WbBaseline.pjt_seq == pjt_seq)
    bl = s.scalars(q.where(WbBaseline.bl_no == bl_no)).first() if bl_no else s.scalars(q.order_by(WbBaseline.bl_no.desc())).first()
    if bl is None:
        return None
    dept_cd = {d.dept_seq: d.dept_cd for d in s.scalars(select(SyDept))}
    rows = s.scalars(select(WbBaselineTask).where(WbBaselineTask.bl_seq == bl.bl_seq).order_by(WbBaselineTask.disp_id)).all()
    iso = lambda d: d.isoformat() if isinstance(d, date) else None  # noqa: E731
    return {"erp_pjt_no": p.erp_pjt_no, "baseline_no": bl.bl_no, "bl_name": bl.bl_name, "saved_at": bl.saved_at.isoformat(timespec="seconds"),
            "plan_from": iso(bl.plan_from), "plan_to": iso(bl.plan_to),
            "tasks": [{"task_key": r.task_key, "parent_key": r.parent_key, "wbs_no": r.wbs_no, "task_name": r.task_name,
                       "task_type": name_of(s, r.task_type_cd), "task_flag": name_of(s, r.task_flag_cd), "plan_from": iso(r.plan_from),
                       "plan_to": iso(r.plan_to), "plan_days": r.plan_days, "weight": r.weight_days, "plan_mh": None,
                       "erp_unit_no": r.erp_unit_no, "dept_cd": dept_cd.get(r.dept_seq) if r.dept_seq is not None else None} for r in rows]}


def _catchup_label(s, catchup_seq) -> str:
    """Catch-Up Plan의 화면 번호(03 `wk_catchup.catchup_no`, 프로젝트 안 순번 `CU-001`). 03 표를 읽기만 한다."""
    try:
        from ..wk.models import WkCatchup

        row = s.get(WkCatchup, catchup_seq)
        no = getattr(row, "catchup_no", None) if row is not None else None
    except Exception:  # 03 모듈이 없거나 행이 없으면 내부 키로 적는다
        no = None
    if no is None:
        return f"CU-{int(catchup_seq):03d}"
    return str(no) if str(no).upper().startswith("CU") else f"CU-{int(no):03d}"
