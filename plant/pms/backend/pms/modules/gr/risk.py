"""04 리스크 처리 (설계서 04 4.4절 상태, 7.6절 위험도와 매트릭스, 5.10절 04-11의 버튼, 7.12절 RK-01).

상태: 관리 → 이슈(이슈 전환) → 해결. 전환된 이슈가 종료되면 `해결`, 취소되면 `관리`로 돌아간다(`on_issue_closed`, 이슈 쪽 상태 변경이 같은 트랜잭션에서 부른다).
모두 부른 쪽 트랜잭션 안에서 일하고 커밋하지 않는다. 집계(`risk_summary`)는 `services.py`에 있다.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from ..pj.models import PjTeam, WbTask
from ..sy.models import SyCode
from ..sy.services import config, dept_of, nt_put
from . import qutil as q
from .models import IsIssue, RkRisk, RkRiskHist

LEVELS = {"상": 3, "중": 2, "하": 1}
FIELD_LABEL = {
    "class_cd": "분류", "title": "리스크", "content": "리스크 내용", "trigger_text": "발생 조건", "task_seq": "식별 작업", "unit_seq": "호기",
    "prob": "발생가능성", "impact": "영향정도", "response_cd": "대처", "response_plan": "대응 계획", "owner_user_seq": "담당", "due_date": "대응 기한",
    "is_shared": "전사 공유",
}
ASSESS_FIELDS = ("prob", "impact", "response_cd")  # 바뀌면 재평가 이력(`REASSESS`)을 남긴다(4.4절)
SAVE_FIELDS = ("class_cd", "title", "content", "trigger_text", "task_seq", "unit_seq", "prob", "impact", "response_cd", "response_plan",
               "owner_user_seq", "due_date", "is_shared")


def score_of(prob: int, impact: int) -> int:
    """위험도 = 발생 × 영향 = 1, 2, 3, 4, 6, 9 (7.6절)."""
    return prob * impact


def grade_of(score: int) -> str:
    """매트릭스 칸 색 단계(5.9절): 1~2 낮음(옅음), 3~4 중간, 6~9 높음(진함)."""
    return "낮음" if score <= 2 else "중간" if score <= 4 else "높음"


def level_of(s: Session, v: Any) -> int:
    """발생·영향 단계 → 1~3. 숫자, 4022 코드값, 이름(`상`·`중`·`하`) 어느 것이든 받는다."""
    if isinstance(v, int) and not isinstance(v, bool) and v in (1, 2, 3):
        return v
    text = str(v).strip() if v is not None else ""
    if text.isdigit() and len(text) == 1 and int(text) in (1, 2, 3):
        return int(text)
    if text in LEVELS:
        return LEVELS[text]
    if len(text) == 7 and text.isdigit():
        n = s.scalar(select(SyCode.num_val).where(SyCode.code_cd == text, SyCode.major_cd == "4022"))
        if n:
            return int(n)
    raise Invalid("발생가능성·영향정도는 상·중·하(3·2·1) 중에서 고르십시오.")


def _attention(s: Session, r: RkRisk) -> bool:
    """주의 필요: 상태 `관리`이고 위험도가 설정 `rk.attention_score` 이상(7.6절)."""
    return r.status_cd == code("4024", "관리", session=s) and r.score >= config("rk.attention_score", 6, session=s)


def _hist(s: Session, r: RkRisk, action: str, note: str | None = None, by: int | None = None) -> RkRiskHist:
    h = RkRiskHist(risk_seq=r.risk_seq, action=action, prob=r.prob, impact=r.impact, score=r.score, response_cd=r.response_cd,
                   status_cd=r.status_cd, note=(note or None) and note[:1000], acted_by=by, acted_at=clock.now())
    s.add(h)
    s.flush()
    return h


def _notify_attention(s: Session, r: RkRisk, hist: RkRiskHist) -> None:
    """RK-01: 주의 필요가 되는 순간 PM에게(7.12절). 중복 키 = `risk_seq`·재평가 이력 번호."""
    p = q.project(s, r.pjt_seq)
    if not p.pm_user_seq:
        return
    nt_put("RK-01", [p.pm_user_seq], {"pjt_seq": r.pjt_seq, "ref_table": "rk_risk", "ref_seq": r.risk_seq},
           {**q.pjt_params(p), "risk_label": q.risk_label(r.risk_no), "title": r.title, "score": r.score, "risk_seq": r.risk_seq},
           f"{r.risk_seq}:{hist.hist_seq}", session=s)


def _load(s: Session, risk_seq: int) -> RkRisk:
    r = s.get(RkRisk, risk_seq)
    if r is None:
        raise NotFound("리스크를 찾을 수 없습니다.")
    return r


def _perm(s: Session, r: RkRisk, user_seq: int) -> dict:
    roles = q.roles_of(s, user_seq, r.pjt_seq)
    return {"pm": "PM" in roles, "pmo": "PMO" in roles, "owner": r.owner_user_seq == user_seq, "raiser": r.created_by == user_seq}


def can_actions(s: Session, r: RkRisk, user_seq: int) -> list[str]:
    """5.10절 버튼: [저장]·[이슈 전환](관리, PM·담당)·[해결](관리, PM·담당)·[다시 열기](해결, PM)·[삭제](관리이고 전환 이력 없음, 식별자·PM)."""
    pm = _perm(s, r, user_seq)
    st = code_name(r.status_cd, session=s)
    out = []
    if pm["pm"] or pm["owner"] or pm["raiser"]:
        out.append("save")
    if st == "관리" and (pm["pm"] or pm["owner"]):
        out += ["to_issue", "resolve"]
    if st == "해결" and pm["pm"]:
        out.append("reopen")
    if st == "관리" and (pm["raiser"] or pm["pm"]) and not _converted_before(s, r):
        out.append("delete")
    return out


def _converted_before(s: Session, r: RkRisk) -> bool:
    return s.scalars(select(RkRiskHist.hist_seq).where(RkRiskHist.risk_seq == r.risk_seq, RkRiskHist.action == "TO_ISSUE")).first() is not None


def _check_values(s: Session, pjt_seq: int, v: dict) -> None:
    if v.get("owner_user_seq") is not None:
        member = s.scalars(select(PjTeam.team_seq).where(PjTeam.pjt_seq == pjt_seq, PjTeam.user_seq == v["owner_user_seq"],
                                                         PjTeam.is_active == True)).first()  # noqa: E712
        if member is None:
            raise Invalid("담당은 프로젝트 팀원이어야 합니다.")
    if v.get("task_seq") is not None:
        t = s.get(WbTask, v["task_seq"])
        if t is None or t.pjt_seq != pjt_seq:
            raise Invalid("식별 작업이 이 프로젝트의 작업이 아닙니다.")


def create(s: Session, *, user_seq: int, pjt_seq: int, values: dict) -> dict:
    """[리스크 등록](5.10절). 필수: 분류·리스크(제목)·발생가능성·영향정도·대처·담당·대응 기한. 전사 공유는 PM·PMO만 켠다.
    위험도는 저장 때 계산하고, 주의 필요(위험도 ≥ `rk.attention_score`)로 등록되면 PM에게 RK-01. 출력 `{risk_seq, risk_no}`."""
    q.project(s, pjt_seq)  # 없는 프로젝트면 404
    roles = q.roles_of(s, user_seq, pjt_seq)
    for f, label in (("class_cd", "분류"), ("title", "리스크"), ("response_cd", "대처"), ("owner_user_seq", "담당"), ("due_date", "대응 기한"),
                     ("prob", "발생가능성"), ("impact", "영향정도")):
        if values.get(f) in (None, ""):
            raise Invalid(f"{label}은(는) 필수 항목입니다.")
    if values.get("is_shared") and not ({"PM", "PMO"} & roles):
        raise Forbidden("전사 공유는 PM·PMO만 켤 수 있습니다.")
    _check_values(s, pjt_seq, values)
    prob, impact = level_of(s, values["prob"]), level_of(s, values["impact"])
    risk_no = (s.scalar(select(func.max(RkRisk.risk_no)).where(RkRisk.pjt_seq == pjt_seq)) or 0) + 1
    task = s.get(WbTask, values["task_seq"]) if values.get("task_seq") is not None else None
    r = RkRisk(
        pjt_seq=pjt_seq, risk_no=risk_no, class_cd=q.cd(s, "4021", values["class_cd"]), title=values["title"].strip()[:200],
        content=values.get("content"), trigger_text=(values.get("trigger_text") or None), task_seq=task.task_seq if task else None,
        unit_seq=task.unit_seq if task is not None and task.unit_seq is not None else values.get("unit_seq"), prob=prob, impact=impact,
        score=score_of(prob, impact), response_cd=q.cd(s, "4023", values["response_cd"]), response_plan=values.get("response_plan"),
        owner_user_seq=values["owner_user_seq"], due_date=values["due_date"], act_dept_seq=dept_of(user_seq, clock.today(), session=s),
        is_shared=bool(values.get("is_shared")), status_cd=code("4024", "관리", session=s), identified_on=clock.today(), created_by=user_seq)
    s.add(r)
    s.flush()
    h = _hist(s, r, "CREATE", by=user_seq)
    if _attention(s, r):
        _notify_attention(s, r, h)
    return {"risk_seq": r.risk_seq, "risk_no": r.risk_no}


def _norm(v: Any) -> Any:
    return None if v is None or (isinstance(v, str) and v.strip() == "") else (v.strip() if isinstance(v, str) else v)


def edit(s: Session, *, risk_seq: int, user_seq: int, values: dict) -> dict:
    """[저장](5.10절). 식별자·PM·담당이 고친다. 발생가능성·영향정도·대처는 `관리`일 때만, PM·담당만 바꾼다(재평가, 4.4절·8.3절). 바뀌면 재평가
    이력 한 줄(`REASSESS`), 주의 필요가 새로 되면 PM에게 RK-01. 전사 공유는 PM·PMO만. 출력 `{risk_seq, changed}`."""
    r = _load(s, risk_seq)
    pm = _perm(s, r, user_seq)
    if not (pm["pm"] or pm["owner"] or pm["raiser"]):
        raise Forbidden("이 리스크를 고칠 권한이 없습니다.")
    manage = code("4024", "관리", session=s)
    was_attention = _attention(s, r)
    new: dict[str, Any] = {}
    for f in SAVE_FIELDS:
        if f not in values:
            continue
        v = values[f]
        if f in ("prob", "impact"):
            v = level_of(s, v) if _norm(v) is not None else None
        elif f == "class_cd":
            v = q.cd(s, "4021", v)
        elif f == "response_cd":
            v = q.cd(s, "4023", v)
        elif f == "is_shared":
            v = bool(v)
        else:
            v = _norm(v)
        cur = getattr(r, f)
        if f == "is_shared":
            cur = bool(cur)
        if v != cur:
            new[f] = v
    for f in new:
        if f in ("class_cd", "title", "prob", "impact", "due_date", "owner_user_seq", "response_cd") and new[f] is None:
            raise Invalid(f"{FIELD_LABEL[f]}은(는) 필수 항목입니다.")
    if any(f in new for f in ASSESS_FIELDS):
        if r.status_cd != manage:
            raise Conflict("발생가능성·영향정도·대처는 '관리' 상태의 리스크만 고칠 수 있습니다.")
        if not (pm["pm"] or pm["owner"]):
            raise Forbidden("재평가는 PM과 리스크 담당만 할 수 있습니다.")
    if "is_shared" in new and not (pm["pm"] or pm["pmo"]):
        raise Forbidden("전사 공유는 PM·PMO만 켤 수 있습니다.")
    _check_values(s, r.pjt_seq, new)
    for f, v in new.items():
        setattr(r, f, v)
    if "task_seq" in new:
        t = s.get(WbTask, r.task_seq) if r.task_seq is not None else None
        if t is not None and t.unit_seq is not None:
            r.unit_seq = t.unit_seq
    r.score = score_of(r.prob, r.impact)
    s.flush()
    if any(f in new for f in ASSESS_FIELDS):
        h = _hist(s, r, "REASSESS", note=", ".join(FIELD_LABEL[f] for f in ASSESS_FIELDS if f in new), by=user_seq)
        if _attention(s, r) and not was_attention:
            _notify_attention(s, r, h)
    return {"risk_seq": r.risk_seq, "changed": list(new)}


def to_issue(s: Session, *, risk_seq: int, user_seq: int, values: dict) -> dict:
    """[이슈 전환](5.10절): 관리인 리스크를 PM·담당이 이슈로 넘긴다. 이슈 생성 처리를 원천 `리스크 전환`(키 = risk_seq)으로 부르고 리스크는 `이슈`가 된다.
    `values`: `type_cd`★, `severity_cd`★, `title`★, `content`, `action_user_seq`★, `want_date`★. 출력 `{risk_seq, issue_seq, issue_no}`."""
    from . import issue

    r = _load(s, risk_seq)
    pm = _perm(s, r, user_seq)
    if r.status_cd != code("4024", "관리", session=s):
        raise Conflict("'관리' 상태의 리스크만 이슈로 전환할 수 있습니다.")
    if not (pm["pm"] or pm["owner"]):
        raise Forbidden("이슈 전환은 PM과 리스크 담당만 할 수 있습니다.")
    for f, label in (("type_cd", "이슈 구분"), ("severity_cd", "심각도"), ("title", "제목"), ("action_user_seq", "조치자"), ("want_date", "조치희망일")):
        if values.get(f) in (None, ""):
            raise Invalid(f"{label}은(는) 필수 항목입니다.")
    res = issue.create(s, pjt_seq=r.pjt_seq, title=values["title"], type_cd=values["type_cd"], severity_cd=values["severity_cd"],
                       content=values.get("content"), task_seq=r.task_seq, unit_seq=r.unit_seq, raised_by=user_seq,
                       action_user_seq=values["action_user_seq"], want_date=values["want_date"], src_cd="RISK", src_key=str(r.risk_seq))
    r.status_cd = code("4024", "이슈", session=s)
    r.issue_seq = res["issue_seq"]
    s.flush()
    _hist(s, r, "TO_ISSUE", note=f"이슈 {q.issue_label(res['issue_no'])}", by=user_seq)
    return {"risk_seq": r.risk_seq, **res}


def resolve(s: Session, *, risk_seq: int, user_seq: int, resolve_text: str) -> dict:
    """[해결](5.10절): 관리인 리스크를 PM·담당이 해결 내용과 함께 닫는다."""
    r = _load(s, risk_seq)
    pm = _perm(s, r, user_seq)
    if r.status_cd != code("4024", "관리", session=s):
        raise Conflict("'관리' 상태의 리스크만 해결할 수 있습니다.")
    if not (pm["pm"] or pm["owner"]):
        raise Forbidden("해결은 PM과 리스크 담당만 할 수 있습니다.")
    if not (resolve_text or "").strip():
        raise Invalid("해결 내용을 넣으십시오.")
    r.status_cd, r.resolved_on, r.resolve_text = code("4024", "해결", session=s), clock.today(), resolve_text.strip()[:2000]
    s.flush()
    _hist(s, r, "RESOLVE", note=r.resolve_text, by=user_seq)
    return {"risk_seq": r.risk_seq}


def reopen(s: Session, *, risk_seq: int, user_seq: int) -> dict:
    """[다시 열기](5.10절·4.4절): 해결된 리스크를 PM이 `관리`로 되돌린다."""
    r = _load(s, risk_seq)
    if r.status_cd != code("4024", "해결", session=s):
        raise Conflict("'해결' 상태의 리스크만 다시 열 수 있습니다.")
    if not _perm(s, r, user_seq)["pm"]:
        raise Forbidden("다시 열기는 PM만 할 수 있습니다.")
    r.status_cd, r.resolved_on, r.resolve_text = code("4024", "관리", session=s), None, None
    s.flush()
    _hist(s, r, "REOPEN", by=user_seq)
    return {"risk_seq": r.risk_seq}


def remove(s: Session, *, risk_seq: int, user_seq: int) -> None:
    """[삭제](5.10절): 관리이고 이슈 전환 이력이 없을 때 식별자·PM."""
    r = _load(s, risk_seq)
    pm = _perm(s, r, user_seq)
    if r.status_cd != code("4024", "관리", session=s) or _converted_before(s, r):
        raise Conflict("이슈로 전환한 적이 있거나 '관리'가 아닌 리스크는 삭제할 수 없습니다.")
    if not (pm["pm"] or pm["raiser"]):
        raise Forbidden("삭제는 식별자와 PM만 할 수 있습니다.")
    for h in s.scalars(select(RkRiskHist).where(RkRiskHist.risk_seq == r.risk_seq)):
        s.delete(h)
    s.flush()
    s.delete(r)
    s.flush()


def on_issue_closed(s: Session, issue: IsIssue, *, cancelled: bool, by: int | None = None) -> None:
    """전환된 이슈가 종료되면 리스크를 `해결`로(해결일 = 이슈 종료일, 해결 내용 = 이슈 조치내용), 취소되면 `관리`로(7.6절).
    이슈 쪽 상태 변경이 같은 트랜잭션에서 부른다. 리스크가 `이슈` 상태로 이 이슈를 가리킬 때만 바꾼다."""
    r = s.scalars(select(RkRisk).where(RkRisk.issue_seq == issue.issue_seq)).first()
    if r is None or r.status_cd != code("4024", "이슈", session=s):
        return
    if cancelled:
        r.status_cd = code("4024", "관리", session=s)
        s.flush()
        _hist(s, r, "BACK_TO_MANAGE", note=f"이슈 {q.issue_label(issue.issue_no)} 취소", by=by)
    else:
        r.status_cd = code("4024", "해결", session=s)
        r.resolved_on = issue.closed_on or clock.today()
        r.resolve_text = ((issue.action_text or issue.close_reason or f"이슈 {q.issue_label(issue.issue_no)} 종료") or "")[:2000]
        s.flush()
        _hist(s, r, "AUTO_RESOLVE", note=f"이슈 {q.issue_label(issue.issue_no)} 종료", by=by)


def matrix_rows(s: Session, cells: list[dict]) -> list[dict]:
    """`risk_summary`의 매트릭스 9칸에 등급(칸 색 단계)을 붙인다: `[{prob, impact, count, grade, score}]`."""
    return [{**c, "score": score_of(c["prob"], c["impact"]), "grade": grade_of(score_of(c["prob"], c["impact"]))} for c in cells]


def overdue_targets(s: Session, base: date) -> list[RkRisk]:
    """대응 기한이 지난 `관리` 리스크(RK-02 대상, 7.6절)."""
    return list(s.scalars(select(RkRisk).where(RkRisk.status_cd == code("4024", "관리", session=s), RkRisk.due_date.is_not(None),
                                               RkRisk.due_date < base, RkRisk.owner_user_seq.is_not(None)).order_by(RkRisk.risk_seq)))
