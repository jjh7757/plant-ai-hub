"""05 모듈 처리 (설계서 05 4.5절, 7.2절): 모듈 등록·해제, 작업 삭제 뒤 정리, 완료 수, 통합 검색, 05-03의 모듈 정보 저장.

`services.py`의 `register_module`·`release_module`·`on_tasks_deleted`·`module_counts`·`search_modules`가 이 파일을 부른다.
모두 부른 쪽 트랜잭션 안에서 일하고 커밋하지 않는다. 02(`wb_task`)는 읽기만 한다.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Invalid, NotFound

from ..sy.access import can, visible_projects
from ..sy.search import search_provider
from ..sy.services import config
from .common import TaskIndex, cd, fmt_module_no, parse_module_no, strip_unit_head
from .models import MfMatLink, MfModule, MfUnit

UNIT_REQUIRED = "모듈 작업에는 호기를 지정해야 합니다"


# ---------------------------------------------------------------- 등록·해제 (7.2절 1~5)


def _result(ok: bool, m: MfModule | None = None, reason: str | None = None, message: str | None = None) -> dict:
    return {"ok": ok, "module_seq": m.module_seq if m else None, "module_no": m.module_no if m else None, "reason": reason, "message": message}


def next_module_no(s: Session, unit_seq: int) -> str:
    """그 호기 안에서 지금까지 쓴 가장 큰 순번 + 1. 지움 표시 행도 센다(지워진 번호는 다시 쓰지 않는다, 7.2절 3)."""
    nos = list(s.scalars(select(MfModule.module_no).where(MfModule.unit_seq == unit_seq)))
    top = max((parse_module_no(n) for n in nos), default=0)
    return fmt_module_no(config("MF_MODULE_NO_FMT", "MOD-{nn}", session=s), top + 1)


def register(s: Session, *, pjt_seq: int, task_seq: int, task_key: str, unit_seq: int | None, task_name: str | None = None) -> dict:
    """모듈 등록(7.2절 1~4). 호기가 비면(또는 그 프로젝트의 호기가 아니면) 거부한다."""
    if unit_seq is None:
        return _result(False, reason="unit_required", message=UNIT_REQUIRED)
    unit = s.get(MfUnit, unit_seq)
    if unit is None or unit.pjt_seq != pjt_seq:
        return _result(False, reason="unit_not_found", message="이 프로젝트의 호기가 아닙니다")
    m = s.scalars(select(MfModule).where(MfModule.task_key == task_key)).first()
    if m is None:
        m = MfModule(pjt_seq=pjt_seq, task_seq=task_seq, task_key=task_key, unit_seq=unit_seq, module_no=next_module_no(s, unit_seq), is_deleted=False)
        s.add(m)
        s.flush()
        return _result(True, m)
    m.task_seq = task_seq
    m.pjt_seq = pjt_seq
    if m.is_deleted:  # 작업유형을 모듈로 되돌렸다: 지움 표시를 걷는다
        m.is_deleted, m.deleted_at = False, None
    if m.unit_seq != unit_seq:  # 호기가 바뀌면 새 호기 안에서 번호를 새로 붙인다(7.2절 4)
        m.module_no = next_module_no(s, unit_seq)
        m.unit_seq = unit_seq
    s.flush()
    return _result(True, m)


def release(s: Session, *, task_key: str) -> dict:
    """모듈 해제(7.2절 5): 지움 표시만 붙인다. 번호를 다시 쓰지 않으려고 행은 남긴다."""
    m = s.scalars(select(MfModule).where(MfModule.task_key == task_key)).first()
    if m is None or m.is_deleted:
        return {"released": False}
    m.is_deleted, m.deleted_at = True, clock.now()
    s.flush()
    return {"released": True}


def tasks_deleted(s: Session, *, task_keys: list[str]) -> dict:
    """작업 삭제 뒤 정리(7.2절 표 "자재 연결"): 그 작업을 조달·소요 작업으로 건 연결 칸을 비운다.
    연결자에게 화면 알림을 보낸다고 9.1절이 말하지만 7.8절에 그 알림의 규칙이 없어 보내지 않는다(05 12절)."""
    keys = [k for k in dict.fromkeys(task_keys) if k]
    n = 0
    if keys:
        for link in s.scalars(select(MfMatLink).where((MfMatLink.proc_task_key.in_(keys)) | (MfMatLink.use_task_key.in_(keys)))):
            if link.proc_task_key in keys:
                link.proc_task_key = None
                n += 1
            if link.use_task_key in keys:
                link.use_task_key = None
                n += 1
        s.flush()
    return {"unlinked_cnt": n, "notified_cnt": 0}


# ---------------------------------------------------------------- 완료 수 (7.2절 표)


def counts(s: Session, *, pjt_seq: int | None = None, unit_seq: int | None = None, task_key: str | None = None) -> dict:
    """모듈 완료 수. `task_key`는 그 모듈 작업 아래 말단 작업 중 작업 상태 `완료` / 말단 수, 호기·프로젝트는 지움 표시 없는 모듈 중 완료 / 모듈 수."""
    done_cd = cd(s, "3010", "완료")
    if task_key is not None:
        from ..pj.models import WbTask

        t = s.scalars(select(WbTask).where(WbTask.task_key == task_key)).first()
        if t is None:
            return _text(0, 0)
        idx = TaskIndex(s, [t.pjt_seq])
        leaves = idx.leaves_under(idx.by_seq[t.task_seq])
        return _text(sum(1 for x in leaves if x.status_cd == done_cd), len(leaves))
    q = select(MfModule).where(MfModule.is_deleted.is_(False))
    if unit_seq is not None:
        q = q.where(MfModule.unit_seq == unit_seq)
    elif pjt_seq is not None:
        q = q.where(MfModule.pjt_seq == pjt_seq)
    else:
        return _text(0, 0)
    mods = list(s.scalars(q))
    if not mods:
        return _text(0, 0)
    from ..pj.models import WbTask

    st = {t.task_seq: t.status_cd for t in s.scalars(select(WbTask).where(WbTask.task_seq.in_([m.task_seq for m in mods])))}
    return _text(sum(1 for m in mods if st.get(m.task_seq) == done_cd), len(mods))


def _text(done: int, total: int) -> dict:
    return {"done_cnt": done, "total_cnt": total, "text": f"{done}/{total}" if total else "—"}


# ---------------------------------------------------------------- 통합 검색 (9.1절 `search_modules`)


def search(s: Session, *, query: str, user_seq: int, limit: int = 20) -> list[dict]:
    """모듈 번호·모듈명(02 작업명)·호기번호·호기품명·프로젝트 번호·이름에 검색어가 든 모듈. `visible_projects`의 프로젝트만, 최대 20건."""
    from ..pj.models import PjProject, WbTask

    text = (query or "").strip()
    if not text:
        return []
    like = f"%{text}%"
    match = ((MfModule.module_no.like(like)) | (WbTask.task_name.like(like)) | (MfUnit.erp_unit_no.like(like)) | (MfUnit.unit_name.like(like))
             | (PjProject.erp_pjt_no.like(like)) | (PjProject.pjt_name.like(like)))
    base = (select(MfModule.pjt_seq).distinct()
            .join(WbTask, WbTask.task_seq == MfModule.task_seq).join(MfUnit, MfUnit.unit_seq == MfModule.unit_seq)
            .join(PjProject, PjProject.pjt_seq == MfModule.pjt_seq)
            .where(MfModule.is_deleted.is_(False), MfModule.pjt_seq.in_(visible_projects(s, user_seq)), match))
    # 권한 점검 3: 보이는 프로젝트라도 그 프로젝트에서 `MF_VIEW`가 없으면(협력업체 등) 모듈 이름을 내주지 않는다(01 8.3절). 프로젝트 수만큼만 판정한다
    allowed = [p for p in s.scalars(base) if can(s, user_seq, p, "MF_VIEW")]
    if not allowed:
        return []
    q = (select(MfModule, WbTask.task_name, MfUnit.erp_unit_no, PjProject.erp_pjt_no, PjProject.pjt_name)
         .join(WbTask, WbTask.task_seq == MfModule.task_seq).join(MfUnit, MfUnit.unit_seq == MfModule.unit_seq)
         .join(PjProject, PjProject.pjt_seq == MfModule.pjt_seq)
         .where(MfModule.is_deleted.is_(False), MfModule.pjt_seq.in_(allowed), match)
         .order_by(MfModule.pjt_seq, MfModule.unit_seq, MfModule.module_no).limit(limit))
    return [{"module_seq": m.module_seq, "module_no": m.module_no, "module_name": strip_unit_head(name), "unit_seq": m.unit_seq, "erp_unit_no": unit_no,
             "pjt_seq": m.pjt_seq, "pjt_no": pjt_no, "pjt_name": pjt_name, "link": {"program_id": "05-03", "key": {"module_seq": m.module_seq}},
             "updated_at": m.updated_at}
            for m, name, unit_no, pjt_no, pjt_name in s.execute(q).all()]


@search_provider("모듈")
def search_provider_modules(s: Session, user_seq: int, q: str, limit: int) -> list[dict]:
    from . import services

    rows = services.search_modules(s, query=q, user_seq=user_seq)
    return [{"title": f"{r['module_no']} {r['module_name']} ({r['erp_unit_no']})", "pjt_seq": r["pjt_seq"], "status": r["pjt_name"],
             "modified_at": r.get("updated_at"), "link": r["link"]} for r in rows[:limit]]


# ---------------------------------------------------------------- 05-03 모듈 정보 저장 (5.3절 규칙, 8.3절)


def save_info(s: Session, *, module_seq: int, values: dict) -> dict:
    """모듈정보 탭의 입력 칸 다섯(모듈 구분·ERP 품번·ERP 품명·공정흐름 메모·메모)만 고친다(5.3절 규칙 1).
    같은 프로젝트의 다른 모듈에 같은 ERP 품번을 적으면 막지 않고 경고만 한다(규칙 2). 권한(`MF_EDIT`)은 부른 화면이 본다."""
    m = s.get(MfModule, module_seq)
    if m is None or m.is_deleted:
        raise NotFound("모듈을 찾을 수 없습니다.")
    changed: list[str] = []
    if "module_kind_cd" in values:
        v = values["module_kind_cd"] or None
        if v is not None and not _is_code(s, "5001", v):
            raise Invalid("모듈 구분이 올바르지 않습니다.")
        if v != m.module_kind_cd:
            m.module_kind_cd = v
            changed.append("module_kind_cd")
    for f, width in (("erp_item_no", 40), ("erp_item_name", 200), ("route_memo", 50), ("memo", 500)):
        if f in values:
            v = (values[f] or "").strip() or None
            if v is not None and len(v) > width:
                raise Invalid(f"{_LABEL[f]}은(는) {width}자를 넘을 수 없습니다.")
            if v != getattr(m, f):
                setattr(m, f, v)
                changed.append(f)
    warnings: list[str] = []
    if m.erp_item_no:
        dup = s.scalar(select(func.count()).select_from(MfModule).where(
            MfModule.pjt_seq == m.pjt_seq, MfModule.erp_item_no == m.erp_item_no, MfModule.module_seq != m.module_seq, MfModule.is_deleted.is_(False)))
        if dup:
            warnings.append(f"같은 프로젝트의 다른 모듈 {dup}개에 같은 ERP 품번({m.erp_item_no})이 적혀 있습니다.")
    s.flush()
    return {"module_seq": m.module_seq, "changed": changed, "warnings": warnings}


_LABEL = {"erp_item_no": "ERP 품번", "erp_item_name": "ERP 품명", "route_memo": "공정흐름 메모", "memo": "메모"}


def _is_code(s: Session, major: str, code_cd: str) -> bool:
    from ..sy.models import SyCode

    row = s.get(SyCode, code_cd)
    return row is not None and row.major_cd == major and bool(row.use_yn)
