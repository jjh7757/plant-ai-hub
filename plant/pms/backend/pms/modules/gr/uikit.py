"""04 이슈·리스크 화면(04-07~04-11)이 같이 쓰는 목록·상세 자료 만들기. 화면 파일은 `screens/`에 있다.

- 목록 조건은 모두 한 줄 조건으로 건다: 프로젝트는 `visible_projects`(01 7.2절), 나머지는 조회조건.
- 열 이름은 설계서 5.6·5.9절 글자 그대로, 칸 이름은 6절의 컬럼 이름이다. 보기 좋게 만든 칸(`severity`·`task_label` 등)은 따로 둔다.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.screen import F

from ...lookups import fill_help
from ..pj.models import PjProject, WbTask
from ..sy.access import visible_projects
from . import comment as comment_mod
from . import qutil as q
from .issue import delays_for_display
from .models import IsHist, IsIssue, RkRisk, RkRiskHist

HIST_LABEL = {
    "CREATE": "등록", "UPDATE": "수정", "START": "조치 시작", "DONE": "조치완료", "CLOSE": "종료", "AUTO_CLOSE": "자동 종료", "REOPEN": "재조치 요청",
    "CANCEL": "취소", "HOLD": "홀드", "RELEASE": "홀드 해제", "BLOCKER_ON": "GR 블로커 지정", "BLOCKER_OFF": "GR 블로커 해제", "ASSIGN": "조치자 변경",
    "DELAY_UPD": "지연일수 갱신", "SRC_UPDATE": "원천 문서 수정", "SRC_CLEAR": "원천 해소", "SRC_REOPEN": "원천 다시 열기",
}
RISK_HIST_LABEL = {
    "CREATE": "등록", "REASSESS": "재평가", "TO_ISSUE": "이슈 전환", "RESOLVE": "해결", "AUTO_RESOLVE": "자동 해결", "BACK_TO_MANAGE": "관리로 복귀",
    "REOPEN": "다시 열기",
}
LEVEL_NAME = {3: "상", 2: "중", 1: "하"}


def csv_list(v: Any) -> list[str]:
    return [x.strip() for x in str(v).split(",") if x.strip()] if v else []


# ---------------------------------------------------------------- 이슈 목록


def issue_columns(show_project: bool) -> list:
    """5.6절 표 열. 04-08은 프로젝트 열을 뺀다(5.7절)."""
    cols = [F("issue_seq", "이슈", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True)]
    if show_project:
        cols.append(F("pjt_name", "프로젝트 명", readonly=True, width=160))
    cols += [
        F("task_label", "작업", readonly=True, width=200),
        F("module_name", "모듈", readonly=True, width=90),
        F("issue_label", "ID", readonly=True, width=60),
        F("title", "제목", readonly=True, width=300),
        F("is_gr_blocker", "GR 블로커", "check", readonly=True, width=70),
        F("severity", "심각도", readonly=True, width=60),
        F("severity_cd", "심각도 코드", "code", major="4013", hidden=True),
        F("raised_by_name", "제기자", readonly=True, width=80),
        F("raised_on", "제기일자", "date", readonly=True, width=90),
        F("status_cd", "상태", "code", major="4011", readonly=True, width=70),
        F("action_user_name", "조치자", readonly=True, width=80),
        F("want_date", "조치희망일", "date", readonly=True, width=90),
        F("overdue", "기한 지남", "check", hidden=True),
        F("action_done_on", "조치완료일", "date", readonly=True, width=90),
        F("delay_days", "지연일수", "int", readonly=True, width=70),
        F("comment_cnt", "댓글", "int", readonly=True, width=50),
    ]
    return cols


def _where(s: Session, user_seq: int, cond: dict) -> list:
    """상태를 뺀 조회조건 → 조건 목록(배지 건수도 이것으로 센다)."""
    w: list = [IsIssue.pjt_seq.in_(visible_projects(s, user_seq))]
    if cond.get("pjt_seq"):
        w.append(IsIssue.pjt_seq == int(cond["pjt_seq"]))
    if cond.get("type_cd"):
        w.append(IsIssue.type_cd == cond["type_cd"])
    if cond.get("severity_cd"):
        w.append(IsIssue.severity_cd == cond["severity_cd"])
    if cond.get("raised_from"):
        w.append(IsIssue.raised_on >= cond["raised_from"])
    if cond.get("raised_to"):
        w.append(IsIssue.raised_on <= cond["raised_to"])
    if cond.get("action_user_seq"):
        w.append(IsIssue.action_user_seq == int(cond["action_user_seq"]))
    if cond.get("mine_action"):
        w.append(IsIssue.action_user_seq == user_seq)
    if cond.get("mine_raised"):
        w.append(IsIssue.raised_by == user_seq)
    if cond.get("gr_blocker_only"):
        w.append(IsIssue.is_gr_blocker == True)  # noqa: E712
    if cond.get("system_only"):
        w.append(IsIssue.raised_by.in_(q.system_ids(s) or {-1}))
    if cond.get("unit_seq"):
        w.append(IsIssue.unit_seq == int(cond["unit_seq"]))
    if cond.get("stage_seq"):
        w.append(IsIssue.task_seq.in_(select(WbTask.task_seq).where(WbTask.stage_seq == int(cond["stage_seq"]))))
    if cond.get("module_seq"):
        tasks = _module_subtree(s, int(cond["module_seq"]))
        w.append(IsIssue.task_seq.in_(tasks or {-1}))
    return w


def _module_subtree(s: Session, module_seq: int) -> set[int]:
    """05 모듈 행의 작업과 그 아래 모든 작업의 `task_seq`(읽기)."""
    try:
        from ..mf.models import MfModule

        top = s.scalar(select(MfModule.task_seq).where(MfModule.module_seq == module_seq))
    except Exception:
        return set()
    if top is None:
        return set()
    out, frontier = {top}, {top}
    while frontier:
        kids = set(s.scalars(select(WbTask.task_seq).where(WbTask.parent_seq.in_(frontier))))
        frontier = kids - out
        out |= kids
    return out


def default_open_cds(s: Session) -> list[str]:
    """기본 선택: 오픈·진행·홀드·완료(조치완료) = 미결(5.6절). 5.6절의 `전체`는 이 네 가지의 합이다."""
    return [code("4011", n, session=s) for n in q.ISSUE_OPEN_NAMES]


def _module_names(s: Session, tasks: dict[int, WbTask]) -> dict[int, str]:
    """작업 → 소속 모듈 이름(모듈 행의 작업명). 모듈 아래 작업만. 05 표가 없으면 비어 있다."""
    if not tasks:
        return {}
    try:
        from ..mf.models import MfModule

        mods = {m.task_seq: m.module_no for m in s.scalars(select(MfModule).where(MfModule.pjt_seq.in_({t.pjt_seq for t in tasks.values()}),
                                                                                MfModule.is_deleted == False))}  # noqa: E712
    except Exception:
        return {}
    out: dict[int, str] = {}
    for seq, t in tasks.items():
        cur, hops = t, 0
        while cur is not None and hops < 8:
            if cur.task_seq in mods:
                out[seq] = f"{cur.task_name or ''}".strip() or mods[cur.task_seq]
                break
            cur = s.get(WbTask, cur.parent_seq) if cur.parent_seq is not None else None
            hops += 1
    return out


def issue_list(s: Session, user_seq: int, cond: dict, *, show_project: bool = True) -> tuple[list[dict], dict[str, int]]:
    """04-07·04-08의 표 행과 건수 배지. 상태 조건을 비우면 미결(오픈·진행·조치완료·홀드). 최대 5000건."""
    w = _where(s, user_seq, cond)
    wanted = csv_list(cond.get("status_cd")) or default_open_cds(s)
    issues = list(s.scalars(select(IsIssue).where(*w, IsIssue.status_cd.in_(wanted)).order_by(IsIssue.raised_on.desc(), IsIssue.issue_seq.desc()).limit(5000)))
    counts = {r[0]: r[1] for r in s.execute(select(IsIssue.status_cd, func.count()).where(*w).group_by(IsIssue.status_cd)).all()}
    by_name = {n: counts.get(code("4011", n, session=s), 0) for n in ("오픈", "진행", "홀드", "조치완료", "취소", "종료")}
    badges = {"open": by_name["오픈"], "doing": by_name["진행"], "hold": by_name["홀드"], "done": by_name["조치완료"],
              "all": by_name["오픈"] + by_name["진행"] + by_name["홀드"] + by_name["조치완료"], "cancel": by_name["취소"], "closed": by_name["종료"]}
    return build_issue_rows(s, issues, show_project=show_project), badges


def build_issue_rows(s: Session, issues: list[IsIssue], *, show_project: bool = True) -> list[dict]:
    today = clock.today()
    tasks = {t.task_seq: t for t in s.scalars(select(WbTask).where(WbTask.task_seq.in_({i.task_seq for i in issues if i.task_seq})))} if issues else {}
    projects = {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_({i.pjt_seq for i in issues})))} if issues else {}
    mods = _module_names(s, tasks)
    delays = delays_for_display(s, issues, today)
    ccount = comment_mod.counts(s, "ISSUE", [i.issue_seq for i in issues])
    open_cds = {code("4011", n, session=s) for n in ("오픈", "진행", "홀드", "조치완료")}
    out = []
    for i in issues:
        out.append({
            "issue_seq": i.issue_seq, "pjt_seq": i.pjt_seq, "pjt_name": projects[i.pjt_seq].pjt_name if i.pjt_seq in projects else None,
            "task_label": q.task_label(tasks.get(i.task_seq)), "module_name": mods.get(i.task_seq),
            "issue_label": q.issue_label(i.issue_no), "title": f"[{code_name(i.type_cd, session=s)}] {i.title}",
            "is_gr_blocker": bool(i.is_gr_blocker), "severity": q.ext_of(s, i.severity_cd), "severity_cd": i.severity_cd,
            "raised_by_name": q.user_name(s, i.raised_by), "raised_on": i.raised_on, "status_cd": i.status_cd,
            "action_user_name": q.user_name(s, i.action_user_seq), "want_date": i.want_date,
            "overdue": bool(i.status_cd in open_cds and i.want_date is not None and today > i.want_date),
            "action_done_on": i.action_done_on, "delay_days": delays.get(i.issue_seq, 0), "comment_cnt": ccount.get(str(i.issue_seq), 0),
        })
    return out


# ---------------------------------------------------------------- 이슈 상세


def src_text(s: Session, i: IsIssue) -> tuple[str | None, dict | None]:
    """`원천` 칸의 글과 누르면 열릴 곳. NCR은 부적합번호(05-05), 리스크 전환은 R-ID(04-11)."""
    ext = q.ext_of(s, i.src_cd)
    if ext == "NCR":
        from .issue import _ncr_no

        return _ncr_no(s, i.pjt_seq, i.src_key) or i.src_key, {"program_id": "05-05", "key": {"ncr_seq": int(i.src_key)} if i.src_key and i.src_key.isdigit() else {}}
    if ext == "RISK":
        r = s.get(RkRisk, int(i.src_key)) if i.src_key and i.src_key.isdigit() else None
        return (q.risk_label(r.risk_no) if r else i.src_key), {"program_id": "04-11", "key": {"risk_seq": int(i.src_key)}} if r else None
    return code_name(i.src_cd, session=s), None


def issue_head(s: Session, i: IsIssue, user_seq: int, can_actions: list[str]) -> dict:
    """04-09 머리(5.8절 `이슈 등록 정보`·`이슈 처리 정보`)."""
    from .issue import delays_for_display as _d

    t = s.get(WbTask, i.task_seq) if i.task_seq else None
    mods = _module_names(s, {t.task_seq: t}) if t else {}
    gate = None
    if i.blocker_gate_seq:
        from .models import GrGate

        gate = s.get(GrGate, i.blocker_gate_seq)
    text, _ = src_text(s, i)
    ext = q.ext_of(s, i.src_cd)
    head = {
        "issue_seq": i.issue_seq, "issue_label": q.issue_label(i.issue_no), "pjt_seq": i.pjt_seq, "task_seq": i.task_seq, "task_label": q.task_label(t),
        "unit_seq": i.unit_seq, "module_name": mods.get(i.task_seq), "raised_by_name": q.user_name(s, i.raised_by), "raised_on": i.raised_on,
        "type_cd": i.type_cd, "severity_cd": i.severity_cd, "title": i.title, "content": i.content, "is_gr_blocker": bool(i.is_gr_blocker),
        "blocker_gate_seq": i.blocker_gate_seq, "blocker_gate_label": q.gate_label(gate) if gate is not None else None, "src_cd": i.src_cd,
        "src_text": text, "src_cleared": bool(ext in q.AUTO_SRC and not i.is_src_open and i.status_cd in
                                               {code("4011", "조치완료", session=s), code("4011", "홀드", session=s)}),
        "sec_grade": i.sec_grade, "data_origin": i.data_origin, "status_cd": i.status_cd, "status_text": f"현재 상태는 {code_name(i.status_cd, session=s)} 입니다.",
        "action_user_seq": i.action_user_seq, "want_date": i.want_date, "action_plan": i.action_plan, "action_done_on": i.action_done_on,
        "action_text": i.action_text, "closed_on": i.closed_on, "close_reason": i.close_reason, "delay_days": _d(s, [i]).get(i.issue_seq, 0),
        "can_actions": ",".join(can_actions), "updated_at": i.updated_at,
    }
    fill_help(s, [head], "pjt_seq", "pjt")
    fill_help(s, [head], "action_user_seq", "user")
    return head


def hist_rows(s: Session, issue_seq: int) -> list[dict]:
    rows = s.scalars(select(IsHist).where(IsHist.issue_seq == issue_seq).order_by(IsHist.hist_seq)).all()
    return [{"hist_seq": h.hist_seq, "acted_at": h.acted_at, "acted_by_name": q.user_name(s, h.acted_by), "action": HIST_LABEL.get(h.action, h.action),
             "from_status_cd": h.from_status_cd, "to_status_cd": h.to_status_cd, "note": h.note} for h in rows]


def comment_rows(s: Session, owner_kind: str, owner_key: str | int, user_seq: int) -> list[dict]:
    from .services import comment_list

    return [{"comment_seq": c["comment_seq"], "user_name": c["user_name"], "created_at": c["created_at"], "body": c["body"], "mine": c["user_seq"] == user_seq}
            for c in comment_list(s, owner_kind=owner_kind, owner_key=str(owner_key))]


def file_rows(s: Session, owner_kind: str, owner_key: str | int) -> list[dict]:
    from .services import file_list

    return [{"file_seq": f["file_seq"], "file_name": f["file_name"], "ver": f"v{f['ver_no']}", "uploaded_by_name": f["uploaded_by_name"],
             "uploaded_at": f["uploaded_at"], "uploaded_by": f["uploaded_by"]} for f in file_list(s, owner_kind=owner_kind, owner_key=str(owner_key))]


# ---------------------------------------------------------------- 리스크


def risk_columns() -> list:
    """5.9절 표 열."""
    return [
        F("risk_seq", "리스크 키", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True),
        F("risk_label", "ID", readonly=True, width=60), F("class_cd", "분류", "code", major="4021", readonly=True, width=70),
        F("title", "리스크", readonly=True, width=300), F("is_shared", "전사 공유", "check", readonly=True, width=60),
        F("stage_name", "식별 작업", readonly=True, width=120), F("prob_impact", "발생 · 영향", readonly=True, width=80),
        F("prob", "발생", "int", hidden=True), F("impact", "영향", "int", hidden=True), F("score", "위험도", "int", readonly=True, width=60),
        F("is_attention", "주의 필요", "check", hidden=True),
        F("response_cd", "대처", "code", major="4023", readonly=True, width=70), F("owner_name", "담당", readonly=True, width=80),
        F("due_date", "대응 기한", "date", readonly=True, width=90), F("overdue", "기한 지남", "check", hidden=True),
        F("status_cd", "상태", "code", major="4024", readonly=True, width=70),
        F("issue_seq", "연결 이슈", "int", hidden=True), F("issue_label", "이슈 보기", readonly=True, width=70),
    ]


def risk_rows(s: Session, risks: list[RkRisk]) -> list[dict]:
    """기본 정렬: 상태(관리 → 이슈 → 해결) → 위험도 큰 순 → 대응 기한(5.9절)."""
    from .risk import _attention

    order = {code("4024", n, session=s): k for k, n in enumerate(("관리", "이슈", "해결"))}
    risks = sorted(risks, key=lambda r: (order.get(r.status_cd, 9), -r.score, r.due_date or date.max, r.risk_no))
    tasks = {t.task_seq: t for t in s.scalars(select(WbTask).where(WbTask.task_seq.in_({r.task_seq for r in risks if r.task_seq})))} if risks else {}
    issues = {i.issue_seq: i for i in s.scalars(select(IsIssue).where(IsIssue.issue_seq.in_({r.issue_seq for r in risks if r.issue_seq})))} if risks else {}
    today = clock.today()
    manage = code("4024", "관리", session=s)
    out = []
    for r in risks:
        t = tasks.get(r.task_seq)
        stage_name = None
        if t is not None:
            sseq = q.stage_of(s, t)
            if sseq is not None:
                from ..pj.models import WbStage

                stage_name = s.scalar(select(WbStage.stage_name).where(WbStage.stage_seq == sseq))
        iss = issues.get(r.issue_seq)
        out.append({
            "risk_seq": r.risk_seq, "pjt_seq": r.pjt_seq, "risk_label": q.risk_label(r.risk_no), "class_cd": r.class_cd, "title": r.title,
            "is_shared": bool(r.is_shared), "stage_name": stage_name or (t.task_name if t else None),
            "prob_impact": f"{LEVEL_NAME[r.prob]} · {LEVEL_NAME[r.impact]}", "prob": r.prob, "impact": r.impact, "score": r.score,
            "is_attention": _attention(s, r), "response_cd": r.response_cd, "owner_name": q.user_name(s, r.owner_user_seq), "due_date": r.due_date,
            "overdue": bool(r.status_cd == manage and r.due_date is not None and today > r.due_date), "status_cd": r.status_cd,
            "issue_seq": r.issue_seq, "issue_label": q.issue_label(iss.issue_no) if iss else None})
    return out


def risk_hist_rows(s: Session, risk_seq: int) -> list[dict]:
    rows = s.scalars(select(RkRiskHist).where(RkRiskHist.risk_seq == risk_seq).order_by(RkRiskHist.hist_seq)).all()
    return [{"hist_seq": h.hist_seq, "acted_at": h.acted_at, "acted_by_name": q.user_name(s, h.acted_by), "action": RISK_HIST_LABEL.get(h.action, h.action),
             "prob": h.prob, "impact": h.impact, "score": h.score, "response_cd": h.response_cd, "status_cd": h.status_cd, "note": h.note} for h in rows]


def level_options() -> list[dict]:
    """발생가능성·영향정도 선택지(4022: 상 3, 중 2, 하 1)."""
    return [{"value": 3, "label": "상"}, {"value": 2, "label": "중"}, {"value": 1, "label": "하"}]


# ---------------------------------------------------------------- 새 문서의 기본값 (Jump `{init: …}`)


def project_head(s: Session, pjt_seq: int) -> dict:
    """프로젝트 안 화면(04-08·04-10)의 머리: 프로젝트 하나(코드도움 칸 `pjt_no`·`pjt_nm`)."""
    head = {"pjt_seq": pjt_seq}
    fill_help(s, [head], "pjt_seq", "pjt")
    return head


def new_issue_init(s: Session, user_seq: int, pjt_seq: int | None) -> dict:
    """04-09 새 이슈의 초기값(5.8절): 심각도 기본 M, 조치희망일 기본 등록일 + `is.want_days`, 제기자·제기일자는 지금 사람과 오늘.
    프로젝트는 프로젝트 안 화면에서 열었을 때만 채워진다(상단 빠른 실행으로 열면 비어 있다, 규칙 3)."""
    from datetime import timedelta

    from ..sy.services import config

    head: dict = {"pjt_seq": pjt_seq, "severity_cd": code("4013", "중요", session=s), "raised_by_name": q.user_name(s, user_seq), "raised_on": clock.today(),
                  "want_date": clock.today() + timedelta(days=int(config("is.want_days", 7, session=s))), "is_gr_blocker": False,
                  "status_text": "신규 이슈입니다."}
    if pjt_seq:
        fill_help(s, [head], "pjt_seq", "pjt")
    return {"head": head, "sheets": {}}
