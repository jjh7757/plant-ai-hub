"""스냅샷과 변경비교 (PMS 02 7.14절, 02-10 계획비교·02-11 변경비교).

스냅샷은 작업 행 전체(PROJECT 행 포함)를 그때의 값으로 복사한 것이다(`wb_snapshot`, `wb_snapshot_task`). 편집 저장·템플릿 생성·다시 만들기 전·
초기계획 저장·변경계획 저장 때 남기고, 실적 반영(03)으로는 남기지 않는다. 스냅샷은 지우지 않는다.

| 처리 | 설명 |
|---|---|
| `make_snapshot(s, *, pjt_seq, trigger, user_seq, bl_seq=None)` | 스냅샷을 만들고 바로 앞 스냅샷과 비교한 추가·삭제·변경 수를 적는다. `snap_seq` 반환 |
| `list_snapshots(s, *, pjt_seq)` | 02-11 비교일·기준일 콤보의 줄(최신이 먼저) |
| `compare_snapshots(s, *, pjt_seq, base_snap_seq, compare_snap_seq)` | 02-11. `base_snap_seq`가 None이면 `현재`(지금 WBS) |
| `compare_baselines(s, *, pjt_seq, base="현재", compare="초기")` | 02-10 계획비교. 지금 계획(또는 다른 기준선)과 기준선의 계획 날짜·편차 |

### `compare_snapshots` 출력 (02-11 변경비교 화면이 쓴다)

```
{"base": {"snap_seq": int|None(현재), "snap_at", "snap_by", "trigger", "bl_no", "label"},
 "compare": {같은 모양},
 "summary": {"added": n, "deleted": n, "changed": n,
             "project_plan_to_delta": int|None(PROJECT 행 계획완료 기준 − 비교, 일),
             "ship": [{"unit_seq", "task_key", "base_plan_to", "compare_plan_to", "delta_days"}]   # 계획완료가 바뀐 호기 출하 마일스톤만
 },
 "rows": [{"change_cd", "change"(추가됨·삭제됨·변경됨), "task_key", "disp_id", "wbs_no", "task_name"(위치가 바뀌면 끝에 `(위치 이동)`),
           "changed_fields": ["task_name", "plan_from", …],   # 노랗게 칠할 칸
           "base": {비교 칸들 + disp_id·wbs_no} | None, "compare": {…} | None}]}
```

- 비교 칸(7.14절): `task_name`, `task_type_cd`, `plan_days`, `plan_from`, `plan_to`, `act_from`, `act_to`, `done_rate`, `assignee_text`, `pred_keys`(선행 키·관계·지연 JSON을
  키 순서로 맞춘 글), 그리고 상위 작업(`parent_key`)이 바뀌면 `parent_key`와 이름 뒤 `(위치 이동)`. ID·작업순서만 다른 것은 변경이 아니다.
- 기준일(`base`)에만 있으면 `추가됨`, 비교일(`compare`)에만 있으면 `삭제됨`. 줄 순서는 기준일의 `disp_id` 순, 삭제된 줄은 끝에 모은다.
- 02-11 화면은 `바뀐 행만`(기본 켬)이므로 위 `rows`가 곧 그 목록이다. 달라진 칸이 없는 행은 `rows`에 넣지 않는다.

### `compare_baselines` 출력 (02-10 계획비교 화면이 쓴다)

```
{"base": {"label": "현재"|bl_no…}, "compare": {"bl_no", "bl_name", "saved_at"},
 "rows": [{"task_key", "disp_id", "wbs_no", "task_name", "task_type_cd", "plan_days", "plan_from", "plan_to",   # 기준(지금 계획) 쪽
           "bl_from", "bl_to", "bl_days",                                # 기준선 쪽(기준선에 없던 작업이면 None)
           "start_dev", "finish_dev"(일, 늦으면 +, 기준선에 없으면 None),
           "done_rate", "act_from", "act_to", "is_leaf", "in_baseline"(bool), "removed"(bool, 기준선에만 있던 줄. 끝에 모은다)}]}
```
"""

from __future__ import annotations

import json
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Invalid, NotFound

from ..sy.models import SyDept, SyUser
from .common import cd, label_of, load_deps, load_tasks, name_of, project_of, stage_names, title_of, user_name_map
from .models import WbBaseline, WbBaselineTask, WbDep, WbSnapshot, WbSnapshotTask, WbTask, WbTaskAssign

COMPARE_FIELDS = ["task_name", "task_type_cd", "plan_days", "plan_from", "plan_to", "act_from", "act_to", "done_rate", "assignee_text",
                  "pred_keys"]
KEPT = COMPARE_FIELDS + ["parent_key", "disp_id", "wbs_no"]


def _assignee_texts(s: Session, task_seqs: list[int]) -> dict[int, str]:
    """`부서 이름` 꼴 글, 여럿이면 쉼표(대표가 먼저)."""
    out: dict[int, str] = {}
    if not task_seqs:
        return out
    rows = s.execute(select(WbTaskAssign, SyUser.user_name, SyDept.dept_name).join(SyUser, SyUser.user_seq == WbTaskAssign.user_seq)
                     .outerjoin(SyDept, SyDept.dept_seq == SyUser.dept_seq).where(WbTaskAssign.task_seq.in_(task_seqs))).all()
    by: dict[int, list] = defaultdict(list)
    for a, uname, dname in rows:
        by[a.task_seq].append((not a.is_main, a.user_seq, f"{dname} {uname}".strip() if dname else uname))
    for k, v in by.items():
        out[k] = ", ".join(x[2] for x in sorted(v))[:300]
    return out


def _pred_info(tasks: list[WbTask], deps: list[WbDep], by_seq: dict[int, WbTask]) -> tuple[dict[int, str], dict[int, str]]:
    """(`pred_text`: 그때 ID 기준 글, `pred_keys`: 키 순서로 맞춘 JSON)."""
    texts: dict[int, list] = defaultdict(list)
    keys: dict[int, list] = defaultdict(list)
    for d in deps:
        p = by_seq.get(d.pred_task_seq)
        if p is None:
            continue
        lag = d.lag_days or 0
        texts[d.succ_task_seq].append((p.disp_id or 0, f"{p.disp_id}{'+' if lag > 0 else ''}{lag if lag else ''}"))
        keys[d.succ_task_seq].append({"key": p.task_key, "type": "FS", "lag": lag})
    return ({k: ", ".join(t for _, t in sorted(v))[:200] for k, v in texts.items()},
            {k: json.dumps(sorted(v, key=lambda x: (x["key"], x["lag"])), ensure_ascii=False) for k, v in keys.items()})


def live_rows(s: Session, pjt_seq: int) -> list[dict]:
    """지금 WBS를 스냅샷 행과 같은 모양으로(PROJECT 행 포함)."""
    tasks = load_tasks(s, pjt_seq)
    by_seq = {t.task_seq: t for t in tasks}
    deps = load_deps(s, pjt_seq)
    pred_text, pred_keys = _pred_info(tasks, deps, by_seq)
    assignees = _assignee_texts(s, [t.task_seq for t in tasks])
    stages = stage_names(s)
    rows = []
    for t in tasks:
        rows.append({"task_key": t.task_key, "parent_key": by_seq[t.parent_seq].task_key if t.parent_seq in by_seq else None,
                     "disp_id": t.disp_id, "wbs_no": t.wbs_no, "task_name": title_of(t, stages), "task_type_cd": t.task_type_cd,
                     "task_flag_cd": t.task_flag_cd, "unit_seq": t.unit_seq, "plan_days": t.plan_days, "plan_from": t.plan_from,
                     "plan_to": t.plan_to, "act_from": t.act_from, "act_to": t.act_to, "done_rate": t.done_rate,
                     "assignee_text": assignees.get(t.task_seq), "pred_text": pred_text.get(t.task_seq), "pred_keys": pred_keys.get(t.task_seq)})
    rows.sort(key=lambda r: (r["disp_id"] or 0))
    return rows


def _snap_rows(s: Session, snap_seq: int) -> list[dict]:
    rows = s.scalars(select(WbSnapshotTask).where(WbSnapshotTask.snap_seq == snap_seq).order_by(WbSnapshotTask.disp_id))
    return [{"task_key": r.task_key, "parent_key": r.parent_key, "disp_id": r.disp_id, "wbs_no": r.wbs_no, "task_name": r.task_name,
             "task_type_cd": r.task_type_cd, "task_flag_cd": r.task_flag_cd, "unit_seq": r.unit_seq, "plan_days": r.plan_days,
             "plan_from": r.plan_from, "plan_to": r.plan_to, "act_from": r.act_from, "act_to": r.act_to, "done_rate": r.done_rate,
             "assignee_text": r.assignee_text, "pred_text": r.pred_text, "pred_keys": r.pred_keys} for r in rows]


def _same(a, b) -> bool:
    if isinstance(a, Decimal) or isinstance(b, Decimal):
        return (a is None) == (b is None) and (a is None or Decimal(a) == Decimal(b))
    return (a or None) == (b or None)


def diff_rows(base: list[dict], cmp: list[dict]) -> list[dict]:
    """두 시점의 행을 `task_key`로 맞춰 추가·삭제·변경 목록을 만든다(7.14절). 반환 줄: `{change, task_key, changed_fields, base, compare}`."""
    b = {r["task_key"]: r for r in base}
    c = {r["task_key"]: r for r in cmp}
    out: list[dict] = []
    for r in sorted(base, key=lambda r: (r["disp_id"] or 0)):
        k = r["task_key"]
        if k not in c:
            out.append({"change": "추가됨", "task_key": k, "changed_fields": [], "base": r, "compare": None})
            continue
        o = c[k]
        fields = [f for f in COMPARE_FIELDS if not _same(r.get(f), o.get(f))]
        if not _same(r.get("parent_key"), o.get("parent_key")):
            fields.append("parent_key")
        if fields:
            out.append({"change": "변경됨", "task_key": k, "changed_fields": fields, "base": r, "compare": o})
    for r in sorted(cmp, key=lambda r: (r["disp_id"] or 0)):
        if r["task_key"] not in b:
            out.append({"change": "삭제됨", "task_key": r["task_key"], "changed_fields": [], "base": None, "compare": r})
    return out


def make_snapshot(s: Session, *, pjt_seq: int, trigger: str, user_seq: int, bl_seq: int | None = None) -> int:
    prev = s.scalars(select(WbSnapshot).where(WbSnapshot.pjt_seq == pjt_seq).order_by(WbSnapshot.snap_seq.desc())).first()
    rows = live_rows(s, pjt_seq)
    snap = WbSnapshot(pjt_seq=pjt_seq, snap_at=clock.now(), snap_by=user_seq, trigger_cd=cd(s, "2009", trigger), bl_seq=bl_seq,
                      task_count=len(rows))
    s.add(snap)
    s.flush()
    for r in rows:
        s.add(WbSnapshotTask(snap_seq=snap.snap_seq, task_key=r["task_key"], parent_key=r["parent_key"], disp_id=r["disp_id"],
                             wbs_no=r["wbs_no"], task_name=r["task_name"], task_type_cd=r["task_type_cd"], task_flag_cd=r["task_flag_cd"],
                             unit_seq=r["unit_seq"], plan_days=r["plan_days"], plan_from=r["plan_from"], plan_to=r["plan_to"],
                             act_from=r["act_from"], act_to=r["act_to"], done_rate=r["done_rate"], assignee_text=r["assignee_text"],
                             pred_text=r["pred_text"], pred_keys=r["pred_keys"]))
    if prev is not None:
        d = diff_rows(rows, _snap_rows(s, prev.snap_seq))
        snap.added_count = sum(1 for x in d if x["change"] == "추가됨")
        snap.deleted_count = sum(1 for x in d if x["change"] == "삭제됨")
        snap.changed_count = sum(1 for x in d if x["change"] == "변경됨")
    s.flush()
    return snap.snap_seq


def _snap_label(s: Session, snap: WbSnapshot, names: dict[int, str], bl_no: str | None) -> str:
    trig = name_of(s, snap.trigger_cd) or ""
    if bl_no:
        trig = f"{trig}({bl_no})"
    return f"{snap.snap_at:%Y-%m-%d %H:%M} · {trig} · {names.get(snap.snap_by, '')}"


def list_snapshots(s: Session, *, pjt_seq: int) -> list[dict]:
    """출력(최신이 먼저): `snap_seq`, `snap_at`, `snap_by`, `snap_by_name`, `trigger_cd`, `trigger`, `bl_seq`, `bl_no`, `task_count`,
    `added_count`, `deleted_count`, `changed_count`, `label`(`2027-01-14 17:40 · 변경계획 저장(BL01) · 김도윤`)."""
    snaps = list(s.scalars(select(WbSnapshot).where(WbSnapshot.pjt_seq == pjt_seq).order_by(WbSnapshot.snap_seq.desc())))
    names = user_name_map(s, [x.snap_by for x in snaps])
    bls = {b.bl_seq: b.bl_no for b in s.scalars(select(WbBaseline).where(WbBaseline.pjt_seq == pjt_seq))}
    return [{"snap_seq": x.snap_seq, "snap_at": x.snap_at, "snap_by": x.snap_by, "snap_by_name": names.get(x.snap_by),
             "trigger_cd": x.trigger_cd, "trigger": name_of(s, x.trigger_cd), "bl_seq": x.bl_seq, "bl_no": bls.get(x.bl_seq),
             "task_count": x.task_count, "added_count": x.added_count, "deleted_count": x.deleted_count,
             "changed_count": x.changed_count, "label": _snap_label(s, x, names, bls.get(x.bl_seq))} for x in snaps]


def _side(s: Session, pjt_seq: int, snap_seq: int | None) -> tuple[dict, list[dict]]:
    if snap_seq is None:
        return {"snap_seq": None, "snap_at": clock.now(), "snap_by": None, "trigger": "현재", "bl_no": None, "label": "현재"}, live_rows(s, pjt_seq)
    snap = s.get(WbSnapshot, snap_seq)
    if snap is None or snap.pjt_seq != pjt_seq:
        raise NotFound("스냅샷을 찾을 수 없습니다.")
    bl_no = s.scalar(select(WbBaseline.bl_no).where(WbBaseline.bl_seq == snap.bl_seq)) if snap.bl_seq else None
    names = user_name_map(s, [snap.snap_by])
    return ({"snap_seq": snap.snap_seq, "snap_at": snap.snap_at, "snap_by": snap.snap_by, "trigger": name_of(s, snap.trigger_cd), "bl_no": bl_no,
             "label": _snap_label(s, snap, names, bl_no)}, _snap_rows(s, snap_seq))


def compare_snapshots(s: Session, *, pjt_seq: int, base_snap_seq: int | None, compare_snap_seq: int | None) -> dict:
    project_of(s, pjt_seq)
    base_head, base = _side(s, pjt_seq, base_snap_seq)
    cmp_head, cmp = _side(s, pjt_seq, compare_snap_seq)
    stage_ship = {t.task_key for t in load_tasks(s, pjt_seq) if t.is_milestone and t.unit_seq is not None and t.proc_cd == cd(s, "2006", "출하")}
    d = diff_rows(base, cmp)
    base_by = {r["task_key"]: r for r in base}
    cmp_by = {r["task_key"]: r for r in cmp}
    moved = {x["task_key"] for x in d if "parent_key" in x["changed_fields"]}
    rows = []
    for x in d:
        name = (x["base"] or x["compare"])["task_name"]
        rows.append({"change_cd": cd(s, "2012", x["change"]), "change": x["change"], "task_key": x["task_key"],
                     "disp_id": (x["base"] or x["compare"])["disp_id"], "wbs_no": (x["base"] or x["compare"])["wbs_no"],
                     "task_name": f"{name or ''} (위치 이동)".strip() if x["task_key"] in moved else name,
                     "changed_fields": x["changed_fields"], "base": x["base"], "compare": x["compare"]})
    root_b = next((r for r in base if r["disp_id"] == 1), None)
    root_c = next((r for r in cmp if r["disp_id"] == 1), None)
    delta = ((root_b["plan_to"] - root_c["plan_to"]).days if root_b and root_c and root_b["plan_to"] and root_c["plan_to"] else None)
    ship = []
    for k in sorted(stage_ship, key=lambda k: (base_by.get(k) or cmp_by.get(k) or {}).get("unit_seq") or 0):
        if k in base_by and k in cmp_by and base_by[k]["plan_to"] and cmp_by[k]["plan_to"] and base_by[k]["plan_to"] != cmp_by[k]["plan_to"]:
            ship.append({"unit_seq": base_by[k]["unit_seq"], "task_key": k, "base_plan_to": base_by[k]["plan_to"],
                         "compare_plan_to": cmp_by[k]["plan_to"], "delta_days": (base_by[k]["plan_to"] - cmp_by[k]["plan_to"]).days})
    return {"base": base_head, "compare": cmp_head,
            "summary": {"added": sum(1 for r in rows if r["change"] == "추가됨"), "deleted": sum(1 for r in rows if r["change"] == "삭제됨"),
                        "changed": sum(1 for r in rows if r["change"] == "변경됨"), "project_plan_to_delta": delta, "ship": ship},
            "rows": rows}


def _baseline_side(s: Session, pjt_seq: int, which: str) -> tuple[dict, list[dict]]:
    if which == "현재":
        rows = [{"task_key": r["task_key"], "disp_id": r["disp_id"], "wbs_no": r["wbs_no"], "task_name": r["task_name"],
                 "task_type_cd": r["task_type_cd"], "plan_from": r["plan_from"], "plan_to": r["plan_to"], "plan_days": r["plan_days"],
                 "done_rate": r["done_rate"], "act_from": r["act_from"], "act_to": r["act_to"]} for r in live_rows(s, pjt_seq)]
        leaf = {t.task_key: bool(t.is_leaf) for t in load_tasks(s, pjt_seq)}
        for r in rows:
            r["is_leaf"] = leaf.get(r["task_key"], True)
        return {"label": "현재"}, rows
    from .services import get_baseline

    bl = get_baseline(s, pjt_seq=pjt_seq, which=which)
    if bl["head"] is None:
        raise NotFound("기준선을 찾을 수 없습니다.")
    return ({"label": bl["head"]["bl_no"], "bl_no": bl["head"]["bl_no"], "bl_name": bl["head"]["bl_name"], "saved_at": bl["head"]["saved_at"]},
            [{"task_key": t["task_key"], "disp_id": t["disp_id"], "wbs_no": t["wbs_no"], "task_name": t["task_name"],
              "task_type_cd": t["task_type_cd"], "plan_from": t["plan_from"], "plan_to": t["plan_to"], "plan_days": t["plan_days"],
              "done_rate": None, "act_from": None, "act_to": None, "is_leaf": t["is_leaf"]} for t in bl["tasks"]])


def compare_baselines(s: Session, *, pjt_seq: int, base: str = "현재", compare: str = "초기") -> dict:
    project_of(s, pjt_seq)
    if base == compare:
        raise Invalid("같은 시점끼리는 비교할 수 없습니다.")
    bhead, brows = _baseline_side(s, pjt_seq, base)
    chead, crows = _baseline_side(s, pjt_seq, compare)
    cby = {r["task_key"]: r for r in crows}
    seen = set()
    rows = []
    for r in brows:
        o = cby.get(r["task_key"])
        seen.add(r["task_key"])
        rows.append({"task_key": r["task_key"], "disp_id": r["disp_id"], "wbs_no": r["wbs_no"], "task_name": r["task_name"],
                     "task_type_cd": r["task_type_cd"], "plan_days": r["plan_days"], "plan_from": r["plan_from"], "plan_to": r["plan_to"],
                     "bl_from": o["plan_from"] if o else None, "bl_to": o["plan_to"] if o else None, "bl_days": o["plan_days"] if o else None,
                     "start_dev": (r["plan_from"] - o["plan_from"]).days if o and o["plan_from"] and r["plan_from"] else None,
                     "finish_dev": (r["plan_to"] - o["plan_to"]).days if o and o["plan_to"] and r["plan_to"] else None,
                     "done_rate": float(r["done_rate"]) if r["done_rate"] is not None else None, "act_from": r["act_from"], "act_to": r["act_to"],
                     "is_leaf": r["is_leaf"], "in_baseline": o is not None, "removed": False})
    for r in sorted(crows, key=lambda r: r["disp_id"] or 0):
        if r["task_key"] not in seen:
            rows.append({"task_key": r["task_key"], "disp_id": r["disp_id"], "wbs_no": r["wbs_no"], "task_name": r["task_name"],
                         "task_type_cd": r["task_type_cd"], "plan_days": None, "plan_from": None, "plan_to": None, "bl_from": r["plan_from"],
                         "bl_to": r["plan_to"], "bl_days": r["plan_days"], "start_dev": None, "finish_dev": None, "done_rate": None,
                         "act_from": None, "act_to": None, "is_leaf": r["is_leaf"], "in_baseline": True, "removed": True})
    return {"base": bhead, "compare": chead, "rows": rows}
