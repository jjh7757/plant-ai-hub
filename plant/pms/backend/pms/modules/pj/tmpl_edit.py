"""표준 STAGE·WBS 템플릿 관리 처리 (PMS 02 5.5절 02-13·02-14·02-15, 6.3절, 3절 코드 2011). 화면 02-13~02-15가 부른다.

템플릿으로 WBS를 만드는 처리(`template.py`)는 이미 있고, 이 파일은 템플릿 **자체를 만들고 고치는** 처리다. 커밋하지 않는다(부른 쪽 트랜잭션).

| 처리 | 설명 |
|---|---|
| `used_stage_seqs(s)` | 프로젝트 작업(`wb_task`)이나 템플릿 작업에 한 번이라도 쓰인 표준 STAGE(02-13 규칙 2: 쓰인 STAGE는 지울 수 없고 `사용`만 끈다) |
| `list_templates(s, type_seq, status_cd, name)` | 02-14 표의 줄: 작업 수·호기 펼침 행 수·수정자·쓴 프로젝트 수 |
| `create_template(s, *, name, type_seq, description, user_seq)` | `신규`: 버전 1, 상태 `작성중`, 작업 없음 |
| `copy_template(s, *, tmpl_seq, user_seq, new_name=None)` | `복사`: `new_name`이 없으면 같은 이름의 새 버전(`prev_tmpl_seq` = 원본), 있으면 새 이름의 버전 1. 작업·선행관계를 복사한다. 상태 `작성중` |
| `new_version(s, *, tmpl_seq, user_seq)` | `사용` 템플릿을 고치려고 할 때(02-14 규칙 2): 같은 이름의 `작성중` 새 버전. 이미 있으면 그것을 돌려준다. `작성중`이면 자기 자신 |
| `check_template(s, tmpl_seq)` | 02-15 점검 1~7. `{"items": [{"code", "level"("막음"\\|"경고"), "message", "tt_seqs"}]}`. 저장 때는 모두 경고로 보이고 `사용`으로 바꿀 때 `막음`이 거절한다 |
| `set_status(s, *, tmpl_seq, to, user_seq)` | `사용`(점검 통과 필요. 같은 이름의 앞 `사용` 버전은 `사용중지`) / `사용중지` |
| `load_template(s, tmpl_seq)` | 02-15 자료: `(head, rows, deps)` — 행은 깊이 우선, `disp_id`는 1부터, 간트용 `gantt_from`·`gantt_to`(템플릿 시작일을 0일로 둔 날 수) |
| `save_template(s, *, tmpl_seq, head, rows, deps, user_seq)` | 02-15 저장. 편집한 표 전체와 선행관계 전체를 받는다(`edit.save_tasks`와 같은 방식: 없는 행은 삭제, `ref`는 새 행의 임시 이름) |

### 점검 (02-15)
1 `STAGE_RULE` STAGE 행은 PROJECT 바로 아래만·표준 STAGE를 가리킴·같은 STAGE 두 번 없음 / 2 `KEY_RULE` STAGE마다 마지막 말단 작업이 `Key`이고 Key는 STAGE마다 하나 /
3 `EXPAND_RULE` 호기 펼침은 모듈·TASK 행에만, 펼침 행의 하위에는 따로 켤 수 없고 STAGE·Key 행에는 켤 수 없다 / 4 `CYCLE` 순환·`DEP_LEAF` 말단이 아닌 선행(저장 자체를 막는다) /
5 `DELIV_UNSET` `주요` 작업의 지정 산출물 종류가 `미지정`(경고만) / 6 `SHIP_RULE` 공정 구분 `출하` 마일스톤은 호기 펼침 안에 있어야 하고 펼침 묶음 하나에 하나 / 7 `APPROVER_KEY` Key 행에 기본 승인자.
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Errors, Invalid, NotFound

from ..sy.models import SyUser
from ..sy.services import config
from .common import cd, name_of, to_cd
from .models import PjProject, PjType, WbStage, WbTask, WbTemplate, WbTemplateDep, WbTemplateTask
from .schedule import toposort

APPROVER_RULES = ("PM", "PL", "부서장")
TASK_FIELDS = ("task_name", "task_flag_cd", "proc_cd", "dept_seq", "plan_days", "offset_days", "is_milestone", "unit_expand_yn", "approver_rule",
               "guide_text", "deliv_kind_seq", "stage_seq")


# ---------------------------------------------------------------- 02-13 / 02-14 읽기


def used_stage_seqs(s: Session) -> set[int]:
    a = set(s.scalars(select(WbTask.stage_seq).where(WbTask.stage_seq.is_not(None)).distinct()))
    b = set(s.scalars(select(WbTemplateTask.stage_seq).where(WbTemplateTask.stage_seq.is_not(None)).distinct()))
    return a | b


def list_templates(s: Session, *, type_seq: int | None = None, status_cd: str | None = None, name: str | None = None) -> list[dict]:
    q = select(WbTemplate)
    if type_seq:
        q = q.where(WbTemplate.type_seq == type_seq)
    if status_cd:
        q = q.where(WbTemplate.status_cd == status_cd)
    if name:
        q = q.where(WbTemplate.tmpl_name.contains(name.strip()))
    tmpls = list(s.scalars(q.order_by(WbTemplate.tmpl_name, WbTemplate.ver)))
    types = {t.type_seq: t for t in s.scalars(select(PjType))}
    used = dict(s.execute(select(PjProject.tmpl_seq, func.count()).where(PjProject.tmpl_seq.is_not(None)).group_by(PjProject.tmpl_seq)).all())
    users = {u.user_seq: u.user_name for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_({t.updated_by or t.created_by for t in tmpls if (t.updated_by or t.created_by)} or {0})))}
    return [{"tmpl_seq": t.tmpl_seq, "tmpl_name": t.tmpl_name, "type_seq": t.type_seq, "type_nm": types[t.type_seq].type_name if t.type_seq in types else None,
             "ver": t.ver, "status_cd": t.status_cd, "task_count": t.task_count, "expand_count": t.expand_count,
             "updated_by_name": users.get(t.updated_by or t.created_by), "updated_at": t.updated_at or t.created_at, "project_cnt": used.get(t.tmpl_seq, 0),
             "description": t.description, "is_default": bool(types.get(t.type_seq) and types[t.type_seq].default_tmpl_seq == t.tmpl_seq)} for t in tmpls]


def _tmpl(s: Session, tmpl_seq: int) -> WbTemplate:
    t = s.get(WbTemplate, tmpl_seq)
    if t is None:
        raise NotFound("템플릿을 찾을 수 없습니다.")
    return t


def _stamp(t: WbTemplate, user_seq: int) -> None:
    t.updated_by, t.updated_at = user_seq, clock.now()


# ---------------------------------------------------------------- 신규·복사·새 버전


def create_template(s: Session, *, name: str, type_seq: int, description: str | None, user_seq: int) -> WbTemplate:
    name = (name or "").strip()
    errs = Errors()
    if not name:
        errs.add("params", None, "tmpl_name", "템플릿명은 필수입니다.")
    if s.get(PjType, type_seq) is None:
        errs.add("params", None, "type_seq", "프로젝트유형을 고르십시오.")
    errs.raise_if_any()
    if s.scalar(select(WbTemplate.tmpl_seq).where(WbTemplate.tmpl_name == name).limit(1)) is not None:
        raise Conflict("같은 이름의 템플릿이 이미 있습니다. 새 버전은 기존 템플릿을 열어 만드십시오.", code="template_name_dup")
    t = WbTemplate(tmpl_name=name, ver=1, type_seq=type_seq, status_cd=code("2011", "작성중", session=s), description=description or None,
                   task_count=0, expand_count=0, created_by=user_seq, created_at=clock.now())
    s.add(t)
    s.flush()
    return t


def copy_template(s: Session, *, tmpl_seq: int, user_seq: int, new_name: str | None = None) -> WbTemplate:
    src = _tmpl(s, tmpl_seq)
    if new_name:
        new_name = new_name.strip()
        if s.scalar(select(WbTemplate.tmpl_seq).where(WbTemplate.tmpl_name == new_name).limit(1)) is not None:
            raise Conflict("같은 이름의 템플릿이 이미 있습니다.", code="template_name_dup")
        name, ver, prev = new_name, 1, None
    else:
        name = src.tmpl_name
        ver = (s.scalar(select(func.max(WbTemplate.ver)).where(WbTemplate.tmpl_name == name)) or 0) + 1
        prev = src.tmpl_seq
    t = WbTemplate(tmpl_name=name, ver=ver, prev_tmpl_seq=prev, type_seq=src.type_seq, status_cd=code("2011", "작성중", session=s),
                   description=src.description, task_count=src.task_count, expand_count=src.expand_count, created_by=user_seq, created_at=clock.now())
    s.add(t)
    s.flush()
    rows = list(s.scalars(select(WbTemplateTask).where(WbTemplateTask.tmpl_seq == src.tmpl_seq).order_by(WbTemplateTask.tt_seq)))
    new_of: dict[int, WbTemplateTask] = {}
    for r in rows:
        n = WbTemplateTask(tmpl_seq=t.tmpl_seq, parent_tt_seq=None, sort_no=r.sort_no, task_name=r.task_name, task_type_cd=r.task_type_cd,
                           task_flag_cd=r.task_flag_cd, stage_seq=r.stage_seq, proc_cd=r.proc_cd, dept_seq=r.dept_seq, plan_days=r.plan_days,
                           offset_days=r.offset_days, is_milestone=r.is_milestone, unit_expand_yn=r.unit_expand_yn, approver_rule=r.approver_rule,
                           guide_text=r.guide_text, guide_file_seq=r.guide_file_seq, deliv_kind_seq=r.deliv_kind_seq, created_by=user_seq, created_at=clock.now())
        s.add(n)
        new_of[r.tt_seq] = n
    s.flush()
    for r in rows:
        if r.parent_tt_seq is not None:
            new_of[r.tt_seq].parent_tt_seq = new_of[r.parent_tt_seq].tt_seq
    for d in s.scalars(select(WbTemplateDep).where(WbTemplateDep.tmpl_seq == src.tmpl_seq)):
        s.add(WbTemplateDep(tmpl_seq=t.tmpl_seq, pred_tt_seq=new_of[d.pred_tt_seq].tt_seq, succ_tt_seq=new_of[d.succ_tt_seq].tt_seq,
                            dep_type_cd=d.dep_type_cd, lag_days=d.lag_days, created_by=user_seq, created_at=clock.now()))
    s.flush()
    return t


def new_version(s: Session, *, tmpl_seq: int, user_seq: int) -> tuple[WbTemplate, bool]:
    """`(템플릿, 새로 만들었는가)`."""
    src = _tmpl(s, tmpl_seq)
    draft = code("2011", "작성중", session=s)
    if src.status_cd == draft:
        return src, False
    open_ver = s.scalars(select(WbTemplate).where(WbTemplate.tmpl_name == src.tmpl_name, WbTemplate.status_cd == draft, WbTemplate.ver > src.ver)
                         .order_by(WbTemplate.ver)).first()
    if open_ver is not None:
        return open_ver, False
    return copy_template(s, tmpl_seq=tmpl_seq, user_seq=user_seq), True


# ---------------------------------------------------------------- 읽기와 점검


class _Tree:
    def __init__(self, s: Session, tmpl_seq: int):
        self.rows = list(s.scalars(select(WbTemplateTask).where(WbTemplateTask.tmpl_seq == tmpl_seq)))
        self.deps = list(s.scalars(select(WbTemplateDep).where(WbTemplateDep.tmpl_seq == tmpl_seq)))
        self.kids: dict[int | None, list[WbTemplateTask]] = defaultdict(list)
        for r in sorted(self.rows, key=lambda r: (r.sort_no or 0, r.tt_seq)):
            self.kids[r.parent_tt_seq].append(r)
        self.by = {r.tt_seq: r for r in self.rows}
        self.order: list[WbTemplateTask] = []
        self.depth: dict[int, int] = {}
        self.wbs: dict[int, str] = {}

        def walk(parent, depth, prefix):
            for i, r in enumerate(self.kids.get(parent, []), start=1):
                self.order.append(r)
                self.depth[r.tt_seq] = depth
                self.wbs[r.tt_seq] = f"{prefix}{i}"
                walk(r.tt_seq, depth + 1, f"{prefix}{i}.")

        walk(None, 1, "")
        self.disp = {r.tt_seq: i for i, r in enumerate(self.order, start=1)}

    def is_leaf(self, r) -> bool:
        return not self.kids.get(r.tt_seq)

    def ancestors(self, r):
        cur = self.by.get(r.parent_tt_seq)
        while cur is not None:
            yield cur
            cur = self.by.get(cur.parent_tt_seq)

    def expand_root(self, r) -> WbTemplateTask | None:
        """r이나 그 상위 중 호기 펼침을 켠 가장 위 행."""
        top = None
        for x in [r, *self.ancestors(r)]:
            if x.unit_expand_yn:
                top = x
        return top


def check_template(s: Session, tmpl_seq: int) -> dict:
    _tmpl(s, tmpl_seq)
    t = _Tree(s, tmpl_seq)
    stage_t, mod_t, task_t = cd(s, "2004", "STAGE"), cd(s, "2004", "모듈"), cd(s, "2004", "TASK")
    key_f, main_f = cd(s, "2005", "Key"), cd(s, "2005", "주요")
    ship = cd(s, "2006", "출하")
    stages = {x.stage_seq for x in s.scalars(select(WbStage))}
    items: list[dict] = []

    def add(code_: str, level: str, msg: str, rows: list[WbTemplateTask]):
        items.append({"code": code_, "level": level, "message": msg, "tt_seqs": [r.tt_seq for r in rows][:20]})

    seen: dict[int, WbTemplateTask] = {}
    for r in t.order:
        if r.task_type_cd == stage_t:
            if r.parent_tt_seq is not None:
                add("STAGE_RULE", "막음", f"ID {t.disp[r.tt_seq]}: STAGE 행은 PROJECT 바로 아래에만 둡니다.", [r])
            if r.stage_seq not in stages:
                add("STAGE_RULE", "막음", f"ID {t.disp[r.tt_seq]}: STAGE 행은 표준 STAGE를 가리켜야 합니다.", [r])
            elif r.stage_seq in seen:
                add("STAGE_RULE", "막음", f"ID {t.disp[r.tt_seq]}: 같은 STAGE가 두 번 나옵니다.", [r, seen[r.stage_seq]])
            seen[r.stage_seq] = r
    for st in (r for r in t.order if r.task_type_cd == stage_t):
        leaves = [x for x in t.order if x.task_type_cd == task_t and t.is_leaf(x) and any(a.tt_seq == st.tt_seq for a in t.ancestors(x))]
        keys = [x for x in leaves if x.task_flag_cd == key_f]
        if len(keys) != 1:
            add("KEY_RULE", "막음", f"ID {t.disp[st.tt_seq]} STAGE: Key 작업이 {len(keys)}개입니다(STAGE마다 하나).", [st])
        elif leaves and leaves[-1] is not keys[0]:
            add("KEY_RULE", "막음", f"ID {t.disp[st.tt_seq]} STAGE: 마지막 말단 작업이 Key가 아닙니다.", [st, keys[0]])
    for r in t.order:
        if not r.unit_expand_yn:
            continue
        if r.task_type_cd == stage_t or r.task_flag_cd == key_f:
            add("EXPAND_RULE", "막음", f"ID {t.disp[r.tt_seq]}: STAGE·Key 행에는 호기 펼침을 켤 수 없습니다.", [r])
        elif any(a.unit_expand_yn for a in t.ancestors(r)):
            add("EXPAND_RULE", "막음", f"ID {t.disp[r.tt_seq]}: 펼침 행의 하위는 따로 켤 수 없습니다.", [r])
    pred: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for d in t.deps:
        pred[d.succ_tt_seq].append((d.pred_tt_seq, d.lag_days or 0))
        for x in (t.by.get(d.pred_tt_seq), t.by.get(d.succ_tt_seq)):
            if x is None or not t.is_leaf(x) or x.task_type_cd != task_t:
                add("DEP_LEAF", "막음", "선행관계는 말단 작업끼리만 둡니다.", [x] if x else [])
    _, left = toposort(sorted(t.by), pred)
    if left:
        add("CYCLE", "막음", "선행관계가 순환합니다: ID " + ", ".join(str(t.disp[x]) for x in sorted(left, key=lambda z: t.disp[z])[:10]), [t.by[x] for x in left])
    unset = [r for r in t.order if r.task_flag_cd == main_f and t.is_leaf(r) and r.deliv_kind_seq is None]
    if unset:
        add("DELIV_UNSET", "경고", f"지정 산출물 종류가 `미지정`인 주요 작업이 {len(unset)}건 있습니다.", unset)
    groups: dict[int, list[WbTemplateTask]] = defaultdict(list)
    for r in t.order:
        if r.is_milestone and r.proc_cd == ship and t.is_leaf(r) and r.task_flag_cd != key_f:  # Key(게이트) 행은 호기 출하 마일스톤이 아니다
            top = t.expand_root(r)
            if top is None:
                add("SHIP_RULE", "막음", f"ID {t.disp[r.tt_seq]}: 출하 마일스톤은 호기 펼침 안에 있어야 합니다.", [r])
            else:
                groups[top.tt_seq].append(r)
    for g in groups.values():
        if len(g) > 1:
            add("SHIP_RULE", "막음", "펼침 묶음 하나에 출하 마일스톤은 하나만 둘 수 있습니다.", g)
    for r in t.order:
        if r.task_flag_cd == key_f and r.approver_rule:
            add("APPROVER_KEY", "막음", f"ID {t.disp[r.tt_seq]}: Key 행에는 기본 승인자를 넣지 않습니다(게이트 작업).", [r])
    return {"items": items}


def set_status(s: Session, *, tmpl_seq: int, to: str, user_seq: int) -> WbTemplate:
    t = _tmpl(s, tmpl_seq)
    now = t.status_cd
    used, draft, stop = code("2011", "사용", session=s), code("2011", "작성중", session=s), code("2011", "사용중지", session=s)
    if to == "사용":
        if now == used:
            raise Conflict("이미 사용 중인 템플릿입니다.")
        blocking = [i for i in check_template(s, tmpl_seq)["items"] if i["level"] == "막음"]
        if blocking:
            raise Conflict("점검에 걸려 `사용`으로 바꿀 수 없습니다: " + " / ".join(i["message"] for i in blocking[:3]), code="template_check_failed", items=blocking)
        for old in s.scalars(select(WbTemplate).where(WbTemplate.tmpl_name == t.tmpl_name, WbTemplate.status_cd == used, WbTemplate.tmpl_seq != tmpl_seq)):
            old.status_cd = stop
            _stamp(old, user_seq)
        t.status_cd = used
    elif to == "사용중지":
        if now != used:
            raise Conflict("`사용` 상태의 템플릿만 사용중지할 수 있습니다.")
        t.status_cd = stop
    else:
        raise Invalid("상태는 사용 또는 사용중지입니다.")
    _stamp(t, user_seq)
    s.flush()
    return t


def _gantt(t: _Tree) -> dict[int, tuple[int, int]]:
    """템플릿 시작일을 0일로 두고 말단의 시작·끝 날(끝 포함)을 센다. 선행이 있으면 FS + 지연, 없으면 시작 오프셋. 요약 행은 하위의 최소·최대."""
    leaves = [r for r in t.order if t.is_leaf(r)]
    pred: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for d in t.deps:
        pred[d.succ_tt_seq].append((d.pred_tt_seq, d.lag_days or 0))
    order, _left = toposort([r.tt_seq for r in leaves], pred, key=lambda n: t.disp.get(n, 0))
    span: dict[int, tuple[int, int]] = {}
    for n in order:
        r = t.by[n]
        days = 0 if r.is_milestone or r.plan_days == 0 else (r.plan_days or 1)
        start = (r.offset_days or 0) if not pred.get(n) else 0
        for p, lag in pred.get(n, []):
            if p in span:
                start = max(start, span[p][1] + 1 + lag)
        span[n] = (start, start if days == 0 else start + days - 1)
    for r in reversed(t.order):
        if not t.is_leaf(r):
            kids = [span[k.tt_seq] for k in t.kids[r.tt_seq] if k.tt_seq in span]
            if kids:
                span[r.tt_seq] = (min(a for a, _ in kids), max(b for _, b in kids))
    return span


def pred_text(t: _Tree, succ: int) -> str:
    parts = []
    for d in sorted((d for d in t.deps if d.succ_tt_seq == succ), key=lambda d: t.disp.get(d.pred_tt_seq, 0)):
        lag = d.lag_days or 0
        parts.append(f"{t.disp.get(d.pred_tt_seq)}{'+' if lag > 0 else ''}{lag if lag else ''}")
    return ", ".join(parts)


def load_template(s: Session, tmpl_seq: int) -> tuple[dict, list[dict], list[dict]]:
    tm = _tmpl(s, tmpl_seq)
    t = _Tree(s, tmpl_seq)
    span = _gantt(t)
    stage_name = {x.stage_seq: x.stage_name for x in s.scalars(select(WbStage))}
    try:
        from pms.modules.gr.models import DvKind

        kinds = {k.kind_seq: k.kind_name for k in s.scalars(select(DvKind))}
    except ImportError:
        kinds = {}
    stage_t = cd(s, "2004", "STAGE")
    rows = []
    for r in t.order:
        top = t.expand_root(r)
        rows.append({
            "tt_seq": r.tt_seq, "tmpl_seq": tmpl_seq, "parent_tt_seq": r.parent_tt_seq, "sort_no": r.sort_no, "depth": t.depth[r.tt_seq], "disp_id": t.disp[r.tt_seq],
            "wbs_no": t.wbs[r.tt_seq], "task_name": stage_name.get(r.stage_seq) if r.task_type_cd == stage_t else r.task_name,
            "task_type_cd": r.task_type_cd, "task_type": name_of(s, r.task_type_cd), "task_flag_cd": r.task_flag_cd, "task_flag": name_of(s, r.task_flag_cd),
            "stage_seq": r.stage_seq, "stage_name": stage_name.get(r.stage_seq), "proc_cd": r.proc_cd, "proc": name_of(s, r.proc_cd), "dept_seq": r.dept_seq,
            "plan_days": r.plan_days, "offset_days": r.offset_days, "is_milestone": bool(r.is_milestone), "unit_expand_yn": bool(r.unit_expand_yn),
            "expand_effective": top is not None, "approver_rule": r.approver_rule, "guide_text": r.guide_text, "guide_file_seq": r.guide_file_seq,
            "has_guide": bool(r.guide_text or r.guide_file_seq), "deliv_kind_seq": r.deliv_kind_seq, "deliv_kind_name": kinds.get(r.deliv_kind_seq),
            "is_leaf": t.is_leaf(r), "pred_text": pred_text(t, r.tt_seq), "gantt_from": span.get(r.tt_seq, (None, None))[0],
            "gantt_to": span.get(r.tt_seq, (None, None))[1]})
    deps = [{"pred": d.pred_tt_seq, "succ": d.succ_tt_seq, "dep_type": name_of(s, d.dep_type_cd) or "FS", "lag_days": d.lag_days or 0,
             "pred_disp_id": t.disp.get(d.pred_tt_seq), "succ_disp_id": t.disp.get(d.succ_tt_seq)} for d in t.deps]
    deps.sort(key=lambda d: (d["succ_disp_id"] or 0, d["pred_disp_id"] or 0))
    head = {"tmpl_seq": tm.tmpl_seq, "tmpl_name": tm.tmpl_name, "type_seq": tm.type_seq, "ver": tm.ver, "status_cd": tm.status_cd, "status": name_of(s, tm.status_cd),
            "description": tm.description, "task_count": tm.task_count, "expand_count": tm.expand_count, "prev_tmpl_seq": tm.prev_tmpl_seq}
    return head, rows, deps


# ---------------------------------------------------------------- 저장


def _int(v):
    return None if v is None or v == "" else int(v)


def save_template(s: Session, *, tmpl_seq: int, head: dict | None, rows: list[dict], deps: list[dict] | None, user_seq: int) -> dict:
    tm = _tmpl(s, tmpl_seq)
    if tm.status_cd != code("2011", "작성중", session=s):
        raise Conflict("`작성중`인 템플릿만 고칠 수 있습니다. [고치기]로 새 버전을 만드십시오.", code="template_locked")
    errs = Errors()
    head = head or {}
    if "tmpl_name" in head:
        nm = (head["tmpl_name"] or "").strip()
        if not nm:
            errs.add("head", None, "tmpl_name", "템플릿명은 필수입니다.")
        elif nm != tm.tmpl_name and s.scalar(select(WbTemplate.tmpl_seq).where(WbTemplate.tmpl_name == nm, WbTemplate.ver == tm.ver).limit(1)) is not None:
            errs.add("head", None, "tmpl_name", "같은 이름·버전의 템플릿이 있습니다.")
    if head.get("type_seq") and s.get(PjType, int(head["type_seq"])) is None:
        errs.add("head", None, "type_seq", "프로젝트유형을 고르십시오.")
    stage_t, mod_t, task_t = cd(s, "2004", "STAGE"), cd(s, "2004", "모듈"), cd(s, "2004", "TASK")
    stages = {x.stage_seq for x in s.scalars(select(WbStage))}
    max_depth = int(config("PJ_WBS_MAX_DEPTH", 6, session=s) or 6)
    existing = {r.tt_seq: r for r in s.scalars(select(WbTemplateTask).where(WbTemplateTask.tmpl_seq == tmpl_seq))}

    nodes: dict[str, dict] = {}
    order: list[str] = []
    for i, row in enumerate(rows):
        tt = _int(row.get("tt_seq"))
        if tt is not None and tt not in existing:
            errs.add("tasks", i, "tt_seq", "이 템플릿에 없는 행입니다.")
            continue
        nid = str(tt) if tt is not None else (row.get("ref") or f"new#{i}")
        if nid in nodes:
            errs.add("tasks", i, "tt_seq", "같은 행이 두 번 있습니다.")
            continue
        cur = existing.get(tt)
        v: dict = {"idx": i, "row": row, "cur": cur, "parent": None}
        pid = row.get("parent") if "parent" in row else (str(cur.parent_tt_seq) if cur is not None and cur.parent_tt_seq else None)
        v["parent"] = None if pid in (None, "") else str(pid)
        v["type"] = (to_cd(s, "2004", row.get("task_type") or row.get("task_type_cd")) if ("task_type" in row or "task_type_cd" in row)
                     else (cur.task_type_cd if cur else task_t))
        for k in TASK_FIELDS:
            val = row.get(k, getattr(cur, k) if cur is not None else None) if k in row else (getattr(cur, k) if cur is not None else None)
            if k == "task_flag_cd" and ("task_flag" in row):
                val = to_cd(s, "2005", row.get("task_flag"))
            if k == "proc_cd" and ("proc" in row):
                val = to_cd(s, "2006", row.get("proc"))
            if k in ("dept_seq", "plan_days", "offset_days", "deliv_kind_seq", "stage_seq"):
                val = _int(val)
            elif k in ("is_milestone", "unit_expand_yn"):
                val = bool(val)
            elif k in ("task_name", "approver_rule", "guide_text"):
                val = (val or "").strip() or None if isinstance(val, str) or val is None else val
            v[k] = val
        nodes[nid] = v
        order.append(nid)
    errs.raise_if_any()
    for nid, v in nodes.items():
        if v["parent"] is not None and v["parent"] not in nodes:
            errs.add("tasks", v["idx"], "parent", "상위 행이 목록에 없습니다.")
    errs.raise_if_any()
    kids: dict[str | None, list[str]] = defaultdict(list)
    for nid in order:
        kids[nodes[nid]["parent"]].append(nid)

    def depth(nid: str) -> int:
        d, seen = 1, {nid}
        while nodes[nid]["parent"]:
            nid = nodes[nid]["parent"]
            if nid in seen:
                return 999
            seen.add(nid)
            d += 1
        return d

    for nid in order:
        v = nodes[nid]
        dp = depth(nid)
        if dp == 999:
            errs.add("tasks", v["idx"], "parent", "상위 행이 순환합니다.")
            continue
        if dp > max_depth:
            errs.add("tasks", v["idx"], "parent", f"깊이는 {max_depth}단까지입니다.")
        ptype = nodes[v["parent"]]["type"] if v["parent"] else None
        if v["type"] not in (stage_t, mod_t, task_t):
            errs.add("tasks", v["idx"], "task_type", "작업유형은 STAGE·모듈·TASK 중 하나여야 합니다(PROJECT는 템플릿에 두지 않습니다).")
        elif v["type"] == stage_t and ptype is not None:
            errs.add("tasks", v["idx"], "parent", "STAGE는 PROJECT 바로 아래에만 둘 수 있습니다.")
        elif v["type"] == mod_t and ptype != stage_t:
            errs.add("tasks", v["idx"], "parent", "모듈은 STAGE 아래에만 둘 수 있습니다.")
        elif v["type"] == task_t and ptype not in (stage_t, mod_t, task_t):
            errs.add("tasks", v["idx"], "parent", "TASK는 STAGE·모듈·TASK 아래에 둡니다.")
        if v["type"] == stage_t:
            if v["stage_seq"] not in stages:
                errs.add("tasks", v["idx"], "stage_seq", "표준 STAGE를 골라야 합니다.")
        elif not v["task_name"]:
            errs.add("tasks", v["idx"], "task_name", "작업명은 필수입니다.")
        if v["approver_rule"] and v["approver_rule"] not in APPROVER_RULES:
            errs.add("tasks", v["idx"], "approver_rule", "기본 승인자는 PM·PL·부서장 중 하나입니다.")
        leaf = not kids.get(nid)
        if v["type"] != task_t or not leaf:
            v["plan_days"] = v["offset_days"] = None
            v["is_milestone"] = False
        else:
            if v["is_milestone"]:
                v["plan_days"] = 0
            if v["plan_days"] is not None and v["plan_days"] < 0:
                errs.add("tasks", v["idx"], "plan_days", "기간은 0 이상입니다(마일스톤은 0).")
            if v["offset_days"] is not None and v["offset_days"] < 0:
                errs.add("tasks", v["idx"], "offset_days", "시작 오프셋은 0 이상입니다.")
            if v["plan_days"] == 0:
                v["is_milestone"] = True
        if v["type"] == stage_t:
            v["task_name"] = v["task_name"] or None
    errs.raise_if_any()

    new_deps: list[tuple[str, str, int]] = []
    if deps is not None:
        seen_pairs: set = set()
        for i, d in enumerate(deps):
            a, b = d.get("pred") if d.get("pred") not in (None, "") else d.get("pred_key"), d.get("succ") if d.get("succ") not in (None, "") else d.get("succ_key")
            a, b = (None if a is None else str(a)), (None if b is None else str(b))
            if a not in nodes or b not in nodes:
                errs.add("deps", i, "pred", "선행·후속 작업이 행 목록에 없습니다.")
                continue
            if a == b:
                errs.add("deps", i, "succ", "자기 자신을 선행으로 둘 수 없습니다.")
                continue
            if (d.get("dep_type") or "FS") != "FS":
                errs.add("deps", i, "dep_type", "1차에는 FS만 쓸 수 있습니다.")
                continue
            for who, nid in (("선행", a), ("후속", b)):
                if kids.get(nid) or nodes[nid]["type"] != task_t:
                    errs.add("deps", i, "pred" if nid == a else "succ", f"{who} 작업은 말단 작업이어야 합니다.")
            if (a, b) in seen_pairs:
                errs.add("deps", i, "succ", "같은 선행관계가 두 번 있습니다.")
                continue
            seen_pairs.add((a, b))
            new_deps.append((a, b, _int(d.get("lag_days")) or 0))
        errs.raise_if_any()
        ids = {nid: i for i, nid in enumerate(order)}
        graph: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for a, b, lag in new_deps:
            graph[ids[b]].append((ids[a], lag))
        _, left = toposort(list(ids.values()), graph)
        if left:
            raise Invalid("선행관계가 순환합니다: ID " + ", ".join(str(x + 1) for x in sorted(left)[:10]), [], cycle_ids=[x + 1 for x in sorted(left)])

    # ---- 쓰기
    now = clock.now()
    if head.get("tmpl_name"):
        tm.tmpl_name = head["tmpl_name"].strip()
    if head.get("type_seq"):
        tm.type_seq = int(head["type_seq"])
    if "description" in head:
        tm.description = (head["description"] or None)
    kept = {int(nid) for nid in nodes if nid.isdigit() and int(nid) in existing}
    gone = [r for tt, r in existing.items() if tt not in kept]
    gone_ids = [r.tt_seq for r in gone]
    if gone_ids:
        if deps is None:  # 선행관계를 건드리지 않는 저장: 지운 행의 것만 지운다
            s.execute(delete(WbTemplateDep).where(WbTemplateDep.tmpl_seq == tmpl_seq,
                                                  (WbTemplateDep.pred_tt_seq.in_(gone_ids)) | (WbTemplateDep.succ_tt_seq.in_(gone_ids))))
        else:  # 아래에서 전체를 다시 넣는다
            s.execute(delete(WbTemplateDep).where(WbTemplateDep.tmpl_seq == tmpl_seq))
        for r in sorted(gone, key=lambda r: -r.tt_seq):
            r.parent_tt_seq = None
        s.flush()
        for r in gone:
            s.delete(r)
        s.flush()
    elif deps is not None:
        s.execute(delete(WbTemplateDep).where(WbTemplateDep.tmpl_seq == tmpl_seq))
    obj: dict[str, WbTemplateTask] = {}
    for nid in order:
        v = nodes[nid]
        r = v["cur"]
        if r is None:
            r = WbTemplateTask(tmpl_seq=tmpl_seq, sort_no=0, task_name="", task_type_cd=v["type"], created_by=user_seq, created_at=now)
            s.add(r)
        r.task_type_cd = v["type"]
        for k in TASK_FIELDS:
            setattr(r, k, v[k])
        if v["type"] == stage_t:
            r.task_name = ""
        r.task_name = r.task_name or ""
        r.updated_by, r.updated_at = user_seq, now
        obj[nid] = r
    s.flush()
    for nid in order:
        v = nodes[nid]
        obj[nid].parent_tt_seq = obj[v["parent"]].tt_seq if v["parent"] else None
        obj[nid].sort_no = kids[v["parent"]].index(nid) + 1
    s.flush()
    if deps is not None:
        fs = code("2007", "FS", session=s)
        for a, b, lag in new_deps:
            s.add(WbTemplateDep(tmpl_seq=tmpl_seq, pred_tt_seq=obj[a].tt_seq, succ_tt_seq=obj[b].tt_seq, dep_type_cd=fs, lag_days=lag, created_by=user_seq, created_at=now))
    elif gone_ids:
        pass
    s.flush()
    tr = _Tree(s, tmpl_seq)
    tm.task_count = len(tr.rows)
    tm.expand_count = sum(1 for r in tr.rows if tr.expand_root(r) is not None)
    _stamp(tm, user_seq)
    s.flush()
    return {"ok": True, "task_count": tm.task_count, "expand_count": tm.expand_count,
            "id_map": {nid: obj[nid].tt_seq for nid in order if not nid.isdigit() or int(nid) not in existing}, "items": check_template(s, tmpl_seq)["items"]}
