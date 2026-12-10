"""04 산출물 화면(04-13~04-18)이 같이 쓰는 목록·상세 자료 만들기. 화면 파일은 `screens/`, 업무 처리는 `deliv.py`다.

- 목록 조건은 한 줄 조건으로 건다: 프로젝트는 `visible_projects`(01 7.2절, 8.2절), 나머지는 조회조건. 필수산출물 Y/N·STAGE는 작업을 거쳐 파이썬에서 거른다.
- 열 이름은 설계서 5.12절 글자 그대로, 칸 이름은 6.5절의 컬럼 이름이다. 보기 좋게 만든 칸(`task_label`·`eval_text` 등)은 따로 둔다.
- 자물쇠(`locked`): 파일을 열 수 없는 행. 01 `can(…, DV_OPEN)`이 거짓이거나, 통제기술인데 열람 지정자·등록자·PM이 아니거나, 협력업체가 남의 작업 산출물을 본다(8.2절).
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.codes import code, code_name
from plant_common.screen import F, Option

from ...lookups import fill_help
from ..pj.models import PjProject, WbStage, WbTask
from ..sy.access import visible_projects
from ..sy.models import SyUser
from . import deliv
from . import qutil as q
from .deliv import Viewer, compute_required
from .models import DvDoc, DvDownloadLog, DvFile, DvFileVer, DvKind

YN = [Option(value="Y", label="Y"), Option(value="N", label="N")]
MAX_ROWS = 5000


# ---------------------------------------------------------------- 목록 열·조건


def list_columns(show_project: bool) -> list:
    """5.12절 표 열(선택 칸은 화면 틀이 둔다). 04-14는 프로젝트 열이 없다(5.13절)."""
    cols = [F("doc_seq", "산출물", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True), F("task_seq", "작업 키", "int", hidden=True),
            F("kind_seq", "산출물 종류 키", "int", hidden=True), F("eval_cd", "평가 코드", "code", major="4031", hidden=True), F("locked", "잠김", "check", hidden=True)]
    if show_project:
        cols.append(F("pjt_name", "프로젝트 명", readonly=True, width=160))
    cols += [
        F("task_label", "작업", readonly=True, width=200), F("required_yn", "필수산출물", readonly=True, width=70),
        F("kind_name", "산출물 종류", readonly=True, width=120), F("title", "제목", readonly=True, width=260), F("file_cnt", "파일 수", "int", readonly=True, width=60),
        F("latest_ver", "최신 버전", readonly=True, width=70), F("eval_text", "평가", readonly=True, width=70),
        F("sec_grade", "등급", "code", major="1008", readonly=True, width=70), F("created_by_name", "등록자", readonly=True, width=80),
        F("created_at", "생성일", "datetime", readonly=True, width=140), F("modified_at", "수정일", "datetime", readonly=True, width=140),
    ]
    return cols


def list_conditions() -> list:
    """5.12절 조회조건(프로젝트는 화면이 앞에 붙인다): STAGE, 산출물 종류, 필수산출물(Y/N), 등록자, 등록일 기간, 등급, 평가."""
    return [
        F("stage_seq", "STAGE", "help", help="dv_stage"), F("kind_seq", "산출물 종류", "help", help="dv_kind"),
        F("required_yn", "필수산출물", "select", options=YN), F("reg_user_seq", "등록자", "help", help="user"),
        F("created_from", "등록일", "date"), F("created_to", "등록일", "date"),
        F("sec_grade", "등급", "code", major="1008"), F("eval_cd", "평가", "code", major="4031"),
    ]


def _stage_by_task(s: Session, pjt_seqs: set[int]) -> dict[int, int | None]:
    """작업 → 속한 STAGE(`wb_task.stage_seq`가 비면 부모를 따라 올라간다)."""
    rows = s.execute(select(WbTask.task_seq, WbTask.parent_seq, WbTask.stage_seq).where(WbTask.pjt_seq.in_(pjt_seqs or {-1}))).all()
    by = {r[0]: (r[1], r[2]) for r in rows}
    out: dict[int, int | None] = {}
    for seq in by:
        cur, hops, found = seq, 0, None
        while cur is not None and hops < 12:
            parent, st = by.get(cur, (None, None))
            if st is not None:
                found = st
                break
            cur, hops = parent, hops + 1
        out[seq] = found
    return out


def descendants(s: Session, pjt_seq: int, task_seq: int) -> set[int]:
    kids: dict[int | None, list[int]] = defaultdict(list)
    for seq, parent in s.execute(select(WbTask.task_seq, WbTask.parent_seq).where(WbTask.pjt_seq == pjt_seq)).all():
        kids[parent].append(seq)
    out, frontier = {task_seq}, [task_seq]
    while frontier:
        nxt = [k for f in frontier for k in kids.get(f, []) if k not in out]
        out.update(nxt)
        frontier = nxt
    return out


def list_docs(s: Session, user_seq: int, cond: dict, *, task_seq: int | None = None) -> list[DvDoc]:
    """볼 수 있는 프로젝트의 지우지 않은 산출물 글. `task_seq`가 있으면 그 작업과 하위 작업의 글만(프로젝트 행이면 프로젝트 공통 글도). 최대 5000건."""
    w = [DvDoc.is_deleted == False, DvDoc.pjt_seq.in_(visible_projects(s, user_seq))]  # noqa: E712
    if cond.get("pjt_seq"):
        w.append(DvDoc.pjt_seq == int(cond["pjt_seq"]))
    if cond.get("kind_seq"):
        w.append(DvDoc.kind_seq == int(cond["kind_seq"]))
    if cond.get("reg_user_seq"):
        w.append(DvDoc.created_by == int(cond["reg_user_seq"]))
    if cond.get("sec_grade"):
        w.append(DvDoc.sec_grade == cond["sec_grade"])
    if cond.get("eval_cd"):
        w.append(DvDoc.eval_cd == cond["eval_cd"])
    if cond.get("created_from"):
        w.append(func.date(DvDoc.created_at) >= str(cond["created_from"]))
    if cond.get("created_to"):
        w.append(func.date(DvDoc.created_at) <= str(cond["created_to"]))
    docs = list(s.scalars(select(DvDoc).where(*w).order_by(DvDoc.pjt_seq, DvDoc.doc_seq.desc()).limit(MAX_ROWS)))
    if task_seq is not None and docs:
        t = s.get(WbTask, task_seq)
        if t is not None:
            keep = descendants(s, t.pjt_seq, task_seq)
            docs = [d for d in docs if d.pjt_seq == t.pjt_seq and (d.task_seq in keep or (t.parent_seq is None and d.task_seq is None))]
    if cond.get("stage_seq") and docs:
        stages = _stage_by_task(s, {d.pjt_seq for d in docs})
        want = int(cond["stage_seq"])
        docs = [d for d in docs if d.task_seq is not None and stages.get(d.task_seq) == want]
    if cond.get("required_yn") in ("Y", "N") and docs:
        tasks = {t.task_seq: t for t in s.scalars(select(WbTask).where(WbTask.task_seq.in_({d.task_seq for d in docs if d.task_seq} or {-1})))}
        flag = cond["required_yn"] == "Y"
        docs = [d for d in docs if compute_required(s, tasks.get(d.task_seq), d.kind_seq) == flag]
    return docs


def build_rows(s: Session, viewer: Viewer, docs: list[DvDoc], *, show_project: bool = True) -> list[dict]:
    if not docs:
        return []
    tasks = {t.task_seq: t for t in s.scalars(select(WbTask).where(WbTask.task_seq.in_({d.task_seq for d in docs if d.task_seq} or {-1})))}
    projects = {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_({d.pjt_seq for d in docs})))}
    kinds = {k.kind_seq: k for k in s.scalars(select(DvKind))}
    users = {u.user_seq: u.user_name for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_({d.created_by for d in docs if d.created_by} or {-1})))}
    owner = code("4032", deliv.OWNER_DOC, session=s)
    top = {r[0]: r[1] for r in s.execute(select(DvFile.owner_key, func.max(DvFile.cur_ver_no)).where(
        DvFile.owner_kind_cd == owner, DvFile.owner_key.in_([str(d.doc_seq) for d in docs]), DvFile.is_deleted == False).group_by(DvFile.owner_key)).all()}  # noqa: E712
    out = []
    for d in docs:
        t = tasks.get(d.task_seq)
        k = kinds.get(d.kind_seq)
        ver = top.get(str(d.doc_seq))
        if not d.file_cnt:
            ev = "파일없음"
        elif d.eval_cd is None:
            ev = "—"
        else:
            ev = code_name(d.eval_cd, session=s)
        stamps = [x for x in (d.last_ver_at, d.updated_at, d.created_at) if x is not None]
        out.append({
            "doc_seq": d.doc_seq, "pjt_seq": d.pjt_seq, "pjt_name": projects[d.pjt_seq].pjt_name if d.pjt_seq in projects else None, "task_seq": d.task_seq,
            "task_label": q.task_label(t) if t is not None else "(프로젝트 공통)", "required_yn": "Y" if compute_required(s, t, d.kind_seq) else "N",
            "kind_seq": d.kind_seq, "kind_name": k.kind_name if k else None, "title": d.title, "file_cnt": d.file_cnt, "latest_ver": f"v{ver}" if ver else None,
            "eval_cd": d.eval_cd, "eval_text": ev, "sec_grade": d.sec_grade, "created_by_name": users.get(d.created_by),
            "created_at": d.created_at, "modified_at": max(stamps) if stamps else None, "locked": viewer.locked(d),
        })
    return out


def badge_counts(s: Session, viewer: Viewer, cond: dict) -> dict[str, int]:
    """건수 배지: `required`(필수산출물 Y 글), `eval_wait`(평가 대기 = `미평가`인 글). 다른 조건은 모두 같이 건다(두 배지가 덮는 조건은 뺀다)."""
    base = {k: v for k, v in cond.items() if k not in ("required_yn", "eval_cd")}
    docs = list_docs(s, viewer.user_seq, base)
    tasks = {t.task_seq: t for t in s.scalars(select(WbTask).where(WbTask.task_seq.in_({d.task_seq for d in docs if d.task_seq} or {-1})))}
    wait = code("4031", deliv.EVAL_WAIT, session=s)
    return {"required": sum(1 for d in docs if compute_required(s, tasks.get(d.task_seq), d.kind_seq)),
            "eval_wait": sum(1 for d in docs if d.eval_cd == wait and d.file_cnt > 0)}


# ---------------------------------------------------------------- 04-14 WBS 트리와 요약


def tree_rows(s: Session, pjt_seq: int) -> list[dict]:
    """왼쪽 WBS 트리(STAGE > 모듈 > 작업). 위에서 아래로 깊이 우선 순서, 이름은 깊이만큼 들여쓴다."""
    tasks = list(s.scalars(select(WbTask).where(WbTask.pjt_seq == pjt_seq)))
    stages = {w.stage_seq: w.stage_name for w in s.scalars(select(WbStage))}
    kids: dict[int | None, list[WbTask]] = defaultdict(list)
    for t in tasks:
        kids[t.parent_seq].append(t)
    for v in kids.values():
        v.sort(key=lambda t: (t.sort_no, t.task_seq))
    out: list[dict] = []

    def walk(t: WbTask, level: int, seen: set[int]) -> None:
        if t.task_seq in seen:
            return
        seen.add(t.task_seq)
        name = t.task_name or stages.get(t.stage_seq) or "(이름 없음)"
        out.append({"task_seq": t.task_seq, "level": level, "wbs_no": t.wbs_no, "task_name": "  " * level + name})
        for c in kids.get(t.task_seq, []):
            walk(c, level + 1, seen)

    seen: set[int] = set()
    for r in kids.get(None, []):
        walk(r, 0, seen)
    return out


def summary(s: Session, pjt_seq: int) -> dict:
    """04-14 위 요약(5.13절): `필수 산출물 n건 중 등록 m건`(필수 대상 작업 기준), `평가 대기 k건`."""
    flags = deliv.required_flags(s)
    ids = list(s.scalars(select(WbTask.task_seq).where(WbTask.pjt_seq == pjt_seq, WbTask.task_flag_cd.in_(flags))))
    chk = deliv.required_check(s, task_seqs=ids)
    n, m = len(chk), sum(1 for v in chk.values() if v["registered"])
    wait = code("4031", deliv.EVAL_WAIT, session=s)
    k = s.scalar(select(func.count()).select_from(DvDoc).where(DvDoc.pjt_seq == pjt_seq, DvDoc.is_deleted == False,  # noqa: E712
                                                              DvDoc.eval_cd == wait, DvDoc.file_cnt > 0)) or 0
    return {"required_total": n, "required_done": m, "eval_wait": k, "text": f"필수 산출물 {n}건 중 등록 {m}건 · 평가 대기 {k}건"}


# ---------------------------------------------------------------- 04-15 상세


def new_init(s: Session, user_seq: int, pjt_seq: int | None, task_seq: int | None = None) -> dict:
    """새 산출물의 초기값(5.14절): 작업이 있으면 그 작업의 지정 산출물 종류가 종류 기본이고, 등급은 프로젝트와 종류 기본 중 높은 쪽, 출처는 종류 기본(없으면 자사)."""
    head: dict = {"pjt_seq": pjt_seq, "task_seq": task_seq, "required_text": "N", "created_by_name": q.user_name(s, user_seq), "created_at": None}
    if pjt_seq is not None:
        p = s.get(PjProject, pjt_seq)
        t = s.get(WbTask, task_seq) if task_seq else None
        kind = s.get(DvKind, t.deliv_kind_seq) if t is not None and t.deliv_kind_seq else None
        head["kind_seq"] = kind.kind_seq if kind else None
        if p is not None:
            head["sec_grade"] = deliv.grade_floor(s, p, kind)
            head["data_origin"] = kind.def_data_origin if kind else code("1009", "자사", session=s)
        head["required_text"] = "Y" if compute_required(s, t, kind.kind_seq if kind else None) else "N"
    rows = [head]
    for field, kind_ in (("pjt_seq", "pjt"), ("task_seq", "dv_task"), ("kind_seq", "dv_kind")):
        fill_help(s, rows, field, kind_)
    return {"head": head, "sheets": {}}


def file_rows(s: Session, viewer: Viewer, doc: DvDoc) -> list[dict]:
    from .services import file_list

    t = s.get(WbTask, doc.task_seq) if doc.task_seq else None
    frozen = deliv.actual_approved(t) or deliv._gate_locked(s, doc)
    out = []
    for f in file_list(s, owner_kind=deliv.OWNER_DOC, owner_key=doc.doc_seq):
        first = deliv.uploader_of(s, s.get(DvFile, f["file_seq"]))
        out.append({"file_seq": f["file_seq"], "file_name": f["file_name"], "ver": f"v{f['ver_no']}", "ver_no": f["ver_no"], "uploaded_by_name": f["uploaded_by_name"],
                    "uploaded_at": f["uploaded_at"], "size_bytes": f["size_bytes"], "uploaded_by": f["uploaded_by"],
                    "can_remove": bool(not frozen and (first == viewer.user_seq or viewer.is_owner(doc)))})
    return out


def log_rows(s: Session, doc: DvDoc) -> list[dict]:
    """내려받기 기록(PM·시스템 관리자만 본다): 일시, 사람, 파일, 버전, 사유, 접속 주소."""
    rows = s.execute(
        select(DvDownloadLog, DvFile.file_name, DvFileVer.ver_no, SyUser.user_name)
        .join(DvFileVer, DvFileVer.file_ver_seq == DvDownloadLog.file_ver_seq).join(DvFile, DvFile.file_seq == DvFileVer.file_seq)
        .outerjoin(SyUser, SyUser.user_seq == DvDownloadLog.user_seq)
        .where(DvFile.owner_kind_cd == code("4032", deliv.OWNER_DOC, session=s), DvFile.owner_key == str(doc.doc_seq))
        .order_by(DvDownloadLog.log_seq.desc())).all()
    via = {"SINGLE": "개별", "BULK": "일괄", "PREVIEW": "열람"}
    return [{"log_seq": lg.log_seq, "down_at": lg.down_at, "user_name": un, "file_name": fn, "ver": f"v{vn}", "via": via.get(lg.via, lg.via), "reason": lg.reason,
             "client_ip": lg.client_ip} for lg, fn, vn, un in rows]


def doc_head(s: Session, viewer: Viewer, d: DvDoc) -> dict:
    """04-15 머리. 통제기술인데 권한이 없거나 열 수 없는 글(자물쇠: 협력업체의 남의 작업 글, `DV_OPEN`이 없는 사람)이면 내용을 비우고(제목만 본다, 8.2절)
    파일·댓글은 시트에서 비운다(권한 점검 4)."""
    p = q.project(s, d.pjt_seq)
    t = s.get(WbTask, d.task_seq) if d.task_seq else None
    kind = s.get(DvKind, d.kind_seq)
    blocked = viewer.locked(d)
    task_frozen = deliv.actual_approved(t)
    can_row = deliv.can_upload(s, viewer.user_seq, d.pjt_seq, d.task_seq)
    owner = viewer.is_owner(d)
    head = {
        "doc_seq": d.doc_seq, "pjt_seq": d.pjt_seq, "task_seq": d.task_seq, "kind_seq": d.kind_seq, "required_text": "Y" if compute_required(s, t, d.kind_seq) else "N",
        "title": d.title, "content": None if blocked else d.content, "sec_grade": d.sec_grade, "data_origin": d.data_origin,
        "created_by_name": q.user_name(s, d.created_by), "created_at": d.created_at,
        "eval_cd": d.eval_cd, "eval_opinion": None if blocked else d.eval_opinion, "eval_by_name": q.user_name(s, d.eval_by) if d.eval_by else None, "eval_at": d.eval_at,
        "need_eval": bool(kind.need_eval) if kind else False,
        "show_acl": bool(grade_is_controlled(s, d) and owner), "can_edit": bool(owner and can_row), "can_upload": bool(can_row and not blocked and deliv.gate_report_uploader_ok(s, viewer.user_seq, d)),
        "can_download": viewer.can_download(d), "can_view_only": bool(viewer.partner_only(d.pjt_seq) and not viewer.locked(d) and not viewer.can_download(d)),
        "can_evaluate": bool(kind and kind.need_eval and deliv.can_evaluate(s, viewer.user_seq, d)),
        "can_delete": bool(owner and can_row and not task_frozen and not deliv._gate_locked(s, d)),
        "can_log": bool(viewer.is_pm(d.pjt_seq) or viewer.sysadmin), "locked": viewer.locked(d), "blocked": blocked, "updated_at": d.updated_at,
    }
    rows = [head]
    for field, kind_ in (("pjt_seq", "pjt"), ("task_seq", "dv_task"), ("kind_seq", "dv_kind")):
        fill_help(s, rows, field, kind_)
    head["task_label"] = q.task_label(t) if t is not None else None
    _ = p
    return head


def grade_is_controlled(s: Session, d: DvDoc) -> bool:
    from ..sy.services import grade_level

    return grade_level(d.sec_grade, session=s) >= 4


def comment_rows(s: Session, doc: DvDoc, user_seq: int) -> list[dict]:
    from .uikit import comment_rows as rows

    return rows(s, "DVDOC", doc.doc_seq, user_seq)


def version_rows(s: Session, f: DvFile) -> list[dict]:
    """04-16 버전 목록(새 것부터). 파일명은 현재 파일의 이름이다(`dv_file_ver`에는 이름 칸이 없다)."""
    rows = s.execute(select(DvFileVer, SyUser.user_name).outerjoin(SyUser, SyUser.user_seq == DvFileVer.uploaded_by)
                     .where(DvFileVer.file_seq == f.file_seq).order_by(DvFileVer.ver_no.desc())).all()
    return [{"file_ver_seq": v.file_ver_seq, "ver_no": v.ver_no, "ver": f"v{v.ver_no}", "file_name": f.file_name, "size_bytes": v.size_bytes,
             "uploaded_by_name": un, "uploaded_at": v.uploaded_at, "ver_memo": v.ver_memo, "is_current": v.ver_no == f.cur_ver_no,
             "restored_from_ver": v.restored_from_ver} for v, un in rows]


