"""경보 조사 건(AI 02 9절): 열기·부르기·닫기, 조사 기록 받기, 메일, 사람의 판정.

- 조사할 경보는 **허브가 고른다**: 심각도 상(그리고 미리 조치해야 뜻이 있는 `중` 둘: DB 로그 사용률 `sql:*:logused`, 디스크 `disk:*`, AI 11 4절), 견본 아님,
  받은 지 여섯 시간 안, 아직 조사하지 않은 것. 같은 때 온 것은 한 건으로 묶는다. 즉시 알림 메일의 기준(심각도 상)은 그대로다.
- 조사 에이전트(실행 방식 `경보`)는 **열린 조사 건의 `run_id`로만** 도구와 모델을 쓴다(`require_open`). 30분이 지나거나 결과를 올리면 닫힌다.
- 한 시간에 `OP_INVESTIGATE_PER_HOUR`(6)건까지(예약 작업이 연 조사 건만 센다. 조사 체험은 빼며 그 요금은 하루 모델 한도가 막는다). 넘으면 기다렸다가 다음 한 건에 모은다(경보를 쏟아 모델 비용을 쓰게 하는 것을 막는다).
- 에이전트를 부르지 못하면 1분마다 세 번까지. 끝내 결과가 없으면 `실패`로 닫고 작업 실패로 남긴다(다음 아침 점검에 나온다).
- 조사 건은 **커밋한 뒤** 에이전트를 부른다. 에이전트는 200을 답하자마자 그 `run_id`로 도구를 부르기 때문이다.
- 조사 기록의 글은 허브가 정리한다(링크·주소·태그를 지운다). 경보에는 바깥에서 온 글이 있을 수 있고, 긴급 메일을 흉내 낸 피싱과 구분하기 위해서다.
"""

from __future__ import annotations

import json
import secrets
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, func, not_, or_, select
from sqlalchemy.orm import Session

from plant_common import clock, mail
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound
from plant_common.settings import env_int

from ..ag import services as ag
from ..ag.models import AgAgent
from ..au import services as au
from ..bf.services import SEND_FAIL, SEND_LOG, SEND_NONE, SEND_OK, SEND_PARTIAL, recipients, render_text, reveal_sections
from ..lg.sanitize import clean_output, fit
from ..sy.models import SyNotice
from ..sy.services import IT_OPS
from .models import OpAlert, OpDrill, OpInvestigation, OpInvestigationAlert

WAIT, RUNNING, DONE, FAILED = "대기", "조사중", "완료", "실패"
LIKELIHOODS = ("높음", "있음", "낮음")
VERDICTS = ("맞음", "다름", "모름")
WITHIN = timedelta(hours=6)
OPEN_FOR = timedelta(minutes=30)
SETTLE = timedelta(seconds=20)  # 수집기가 한 주기의 경보를 이어 보내는 동안 기다린다
SETTLE_MAX = timedelta(seconds=90)
MAX_TRIES = 3
NO_ALERT_FOR = timedelta(minutes=5)  # 경보를 기다리는 조사 건(조사 체험)을 이만큼 지나면 닫는다. 기다리던 허브가 다시 시작한 때다
PER_HOUR = 6
MAX_ALERTS = 50
MAX_SECTIONS, MAX_LINES, MAX_LINE = 12, 200, 600
# 심각도 `중`이어도 조사하는 경보(AI 11 4절): 출처 사건 ID는 `점검ID|단계|시각`이다. LIKE의 `%`만 쓰고(`_`·`[`는 쓰지 않는다) 단계 `중`까지 적어 복구(`정보`)는 잡지 않는다
EARLY_MID_IDS = ("sql:%:logused|중|%", "disk:%|중|%")
HUB_WATCH = "hub:"  # 허브 감시(`op/watch.py`)가 만든 경보의 점검 ID 앞부분. 규칙과 사람으로 충분한 칸이라 조사하지 않는다


def scope_of(v: OpInvestigation) -> str:
    return f"run:{v.agent_cd}:{v.run_id}"


# ---------------------------------------------------------------- 열기·부르기·닫기


def find_agent(s: Session) -> AgAgent | None:
    return s.scalars(select(AgAgent).where(AgAgent.status == ag.st(ag.ST_INSTALLED, s), AgAgent.run_mode == ag.mode(ag.MODE_ALERT, s))
                     .order_by(AgAgent.agent_seq).limit(1)).first()


def _pending(s: Session, now, hold: set[int] = frozenset()) -> list[OpAlert]:
    return list(s.scalars(
        select(OpAlert).outerjoin(OpInvestigationAlert, OpInvestigationAlert.alert_seq == OpAlert.alert_seq)
        .where(or_(OpAlert.severity == code("1040", "상", session=s),
                   and_(OpAlert.severity == code("1040", "중", session=s), or_(*(OpAlert.source_event_id.like(p) for p in EARLY_MID_IDS)))),
               OpAlert.sample.is_(False), OpAlert.received_at >= now - WITHIN, OpInvestigationAlert.alert_seq.is_(None), OpAlert.alert_seq.not_in(hold),
               not_(OpAlert.source_event_id.like(f"{HUB_WATCH}%")))  # AI 22: 허브 감시 경보는 조사 건을 열지 않는다
        .order_by(OpAlert.received_at, OpAlert.alert_seq).limit(MAX_ALERTS)))


def fail(s: Session, v: OpInvestigation, why: str, now) -> None:
    v.status, v.done_at = FAILED, now
    au.record("조사기록", actor_kind=au.HUB, actor_id="OP.ALERT.INVESTIGATE", agent_cd=v.agent_cd, target=f"investigation:{v.inv_seq}",
              result=FAILED, detail={"run_id": v.run_id, "reason": why}, session=s)


def open_and_call(database) -> dict:
    """한 번 돈다. {opened, called, failed, waiting, agent}"""
    out: dict[str, Any] = {"opened": 0, "called": 0, "failed": 0, "waiting": 0, "agent": None}
    with database.session() as s:
        now = clock.now()
        for v in s.scalars(select(OpInvestigation).where(OpInvestigation.status.in_((WAIT, RUNNING)), OpInvestigation.expires_at < now)):
            fail(s, v, "30분 안에 결과를 받지 못했습니다.", now)
            out["failed"] += 1
        has_alert = select(OpInvestigationAlert.inv_seq).where(OpInvestigationAlert.inv_seq == OpInvestigation.inv_seq).exists()
        for v in s.scalars(select(OpInvestigation).where(OpInvestigation.status == WAIT, ~has_alert, OpInvestigation.opened_at < now - NO_ALERT_FOR)):
            fail(s, v, "기다리던 경보가 오지 않았습니다.", now)
            out["failed"] += 1
        a = find_agent(s)
        if a is None:
            return out
        out["agent"] = a.agent_cd
        from . import drill  # 늦게 불러온다(drill이 이 모듈을 쓴다)

        alerts = _pending(s, now, drill.adopt(s, now))  # 조사 체험이 기다리는 경보는 이번에 따로 조사하지 않는다
        settling = bool(alerts) and now - alerts[-1].received_at < SETTLE and now - alerts[0].received_at < SETTLE_MAX
        # 한도는 예약 작업이 연 조사 건만 센다. 방문자가 연 조사 체험은 뺀다(체험이 많다고 실제 경보의 조사가 밀리면 안 된다. 체험의 요금은 하루 모델 한도가 따로 막는다)
        opened = s.scalar(select(func.count()).select_from(OpInvestigation).where(OpInvestigation.opened_at > now - timedelta(hours=1),
                                                                              OpInvestigation.inv_seq.not_in(select(OpDrill.inv_seq)))) or 0
        if alerts and (settling or opened >= max(1, env_int("OP_INVESTIGATE_PER_HOUR", PER_HOUR, session=s))):
            out["waiting"] = len(alerts)
        elif alerts:
            v = OpInvestigation(run_id=f"a{now:%Y%m%d-%H%M%S}-{secrets.token_hex(4)}", agent_cd=a.agent_cd, status=WAIT, tries=0,
                                opened_at=now, expires_at=now + OPEN_FOR, model_used=False)
            s.add(v)
            s.flush()
            s.add_all(OpInvestigationAlert(alert_seq=x.alert_seq, inv_seq=v.inv_seq) for x in alerts)
            au.record("조사시작", actor_kind=au.HUB, actor_id="OP.ALERT.INVESTIGATE", agent_cd=a.agent_cd, target=f"investigation:{v.inv_seq}",
                      detail={"run_id": v.run_id, "alerts": [x.alert_seq for x in alerts]}, session=s)
            out["opened"] = 1
        waiting = [v.inv_seq for v in s.scalars(select(OpInvestigation).where(OpInvestigation.status == WAIT, OpInvestigation.agent_cd == a.agent_cd, has_alert)
                                                .order_by(OpInvestigation.inv_seq))]
    for seq in waiting:  # 여기부터는 조사 건이 저장된 뒤다
        _call(database, seq, out)
    return out


def call_one(database, inv_seq: int) -> None:
    """방금 연 조사 건 하나를 바로 부른다(조사 체험)."""
    _call(database, inv_seq, {"called": 0, "failed": 0})


def _call(database, inv_seq: int, out: dict) -> None:
    with database.session() as s:
        v = s.get(OpInvestigation, inv_seq)
        a = ag.get_agent(s, v.agent_cd)
        rows = list(s.scalars(select(OpAlert).join(OpInvestigationAlert, OpInvestigationAlert.alert_seq == OpAlert.alert_seq)
                              .where(OpInvestigationAlert.inv_seq == inv_seq).order_by(OpAlert.alert_seq)))
        first = min((x.occurred_at or x.received_at) for x in rows)
        # 에이전트가 빨리 끝내면 우리가 상태를 쓰기 전에 결과가 온다. 먼저 조사중으로 바꾼다
        v.status = RUNNING
        payload = {"run_id": v.run_id, "alert_seqs": [x.alert_seq for x in rows], "first_at": first.isoformat(),
                   "requested_at": clock.now().isoformat(), "expires_at": v.expires_at.isoformat()}
    status = ag.deliver(a, "/run", payload)
    if status == 200:
        out["called"] += 1
        return
    with database.session() as s:
        v = s.get(OpInvestigation, inv_seq)
        if v.status != RUNNING:  # 응답은 못 받았지만 결과는 왔다
            return
        v.tries += 1
        v.status = WAIT
        if v.tries >= MAX_TRIES:
            fail(s, v, "에이전트에 연결하지 못함" if status is None else f"에이전트 응답 HTTP {status}", clock.now())
            out["failed"] += 1


# ---------------------------------------------------------------- 에이전트가 쓰는 쪽


def require_open(s: Session, agent_cd: str, run_id: str) -> OpInvestigation:
    """그 에이전트의 열린 조사 건인가. 아니면 403 `run_not_open`(왜 닫혔는지는 알리지 않는다)."""
    v = s.scalars(select(OpInvestigation).where(OpInvestigation.run_id == run_id, OpInvestigation.agent_cd == agent_cd)).first() if run_id else None
    if v is None or v.status not in (WAIT, RUNNING) or v.expires_at < clock.now():
        raise Forbidden("허브가 연 조사 건에서만 쓸 수 있습니다(없거나 이미 닫혔습니다).", code="run_not_open")
    return v


def _clean(v: Any, limit: int = MAX_LINE, hosts: frozenset[str] = frozenset(), files: frozenset[str] = frozenset()) -> str:
    return clean_output("" if v is None else str(v), limit, hosts, files)[0]


def clean_sections(raw: Any, hosts: frozenset[str] = frozenset(), files: frozenset[str] = frozenset()) -> list[dict]:
    """에이전트가 올린 구역을 정해진 모양으로만 받고 글을 정리한다. 모르는 칸은 버린다."""
    if not isinstance(raw, list) or not raw or len(raw) > MAX_SECTIONS or not all(isinstance(x, dict) for x in raw):
        raise Invalid(f"sections는 1~{MAX_SECTIONS}개 목록입니다.")
    out = []
    for x in raw:
        lines, table = x.get("lines") or [], x.get("table")
        if not isinstance(lines, list) or len(lines) > MAX_LINES:
            raise Invalid(f"lines는 {MAX_LINES}줄 이내 목록입니다.")
        sec: dict[str, Any] = {"title": _clean(x.get("title"), 200, hosts, files), "lines": [_clean(ln, hosts=hosts, files=files) for ln in lines]}
        if table is not None:
            cols, rows = (table.get("columns"), table.get("rows")) if isinstance(table, dict) else (None, None)
            if not isinstance(cols, list) or not isinstance(rows, list) or len(rows) > MAX_LINES or not all(isinstance(r, list) for r in rows):
                raise Invalid("table은 {columns[], rows[][]}입니다.")
            sec["table"] = {"columns": [_clean(c, 50) for c in cols[:12]], "rows": [[_clean(c, 300, hosts, files) for c in r[:12]] for r in rows]}
        if x.get("model") is True:
            sec["model"] = True
        out.append(sec)
    return out


def submit(s: Session, auth: ag.AgentAuth, body: dict) -> int:
    """조사 기록을 받아 조사 건을 닫는다. 받은 조사 건의 번호."""
    from ..lg.investigate import known_files, known_hosts, program_files
    from ..tl.models import TlItem
    from .programs import stored_check

    v = require_open(s, auth.agent_cd, str(body.get("run_id") or ""))
    pc, _ = stored_check(s, scope_of(v))  # 허브가 저장한 결론의 [프로그램 대조] 이름도 조사에서 본 이름이다(모델에게 보인 것과 같은 값)
    hosts = known_hosts(s, scope_of(v))
    files = known_files(s, scope_of(v)) | program_files([n for h in (pc or {}).get("hosts") or [] for n in h.get("outside") or []])
    sections = clean_sections(body.get("sections"), hosts, files)
    from ..kb import invest as kbinvest

    sections = kbinvest.enforce_section(s, scope_of(v), sections)  # AI 16 4.5절: "참고한 자료" 구역은 허브가 저장한 결론으로 다시 쓴다(에이전트가 올린 글은 버린다)
    from . import hypotheses as hypo

    sections = hypo.enforce_section(s, scope_of(v), sections)  # AI 19 6절: "가설과 확인" 구역도 허브가 저장한 결론으로 다시 쓴다(칸이 없으면 지금과 같다)
    from . import relations as rel

    sections = rel.enforce_section(s, scope_of(v), sections)  # AI 20 6절: "앞 경보와의 관계" 구역도 허브가 저장한 결론으로 다시 쓴다(칸이 없으면 지금과 같다)
    causes = body.get("causes") or []
    if (not isinstance(causes, list) or len(causes) > 10
            or not all(isinstance(c, dict) and c.get("likelihood") in LIKELIHOODS and str(c.get("name") or "").strip() for c in causes)):
        raise Invalid(f"causes는 [{{name, likelihood}}] 10개 이내이고 likelihood는 {'·'.join(LIKELIHOODS)} 중 하나입니다.")
    causes = [{"name": fit(_clean(c["name"], hosts=hosts, files=files), 100), "likelihood": c["likelihood"]} for c in causes]
    refs = body.get("refs") or []
    if not isinstance(refs, list) or len(refs) > 200 or not all(isinstance(x, str) for x in refs):
        raise Invalid("refs는 참조 ID 200개 이내 목록입니다.")
    if refs:
        found = set(s.scalars(select(TlItem.ref).where(TlItem.ref.in_(refs), TlItem.scope == scope_of(v), TlItem.route != "제외")))
        if missing := [x for x in refs if x not in found]:
            raise Invalid(f"이 조사의 자료 보관함에 없는 참조 ID: {', '.join(missing[:5])}")
    note = body.get("model_note")
    # AI 17 5절: 에이전트를 믿지 않는다. 승인된 작업이라는 주장이 허브의 목록으로 확인되지 않으면 그 원인의 가능성을 낮음으로 막는다
    from . import programs
    from .works import enforce

    enforce(s, v, scope_of(v), causes, sections)
    # AI 18 4절: 허브가 저장한 결론에서 구성에 없는 프로그램 때문에 낮춘 원인은, 에이전트가 무엇을 올렸든(program_check 칸을 빼거나 바꿔도) 낮음으로 막는다
    programs.enforce(s, v, scope_of(v), causes, sections)
    v.title, v.body = sections[0]["title"][:300], json.dumps(sections, ensure_ascii=False)
    v.causes, v.top_cause = json.dumps(causes, ensure_ascii=False), causes[0]["name"] if causes else None
    v.refs = json.dumps(refs)
    v.model_note = _clean(note, 500) if isinstance(note, str) and note else None
    v.model_used = v.model_note is not None
    v.status, v.done_at = DONE, clock.now()
    s.flush()
    return v.inv_seq


def deliver(database, inv_seq: int) -> dict:
    """저장한 조사 기록을 되돌려 IT-OPS에게 메일·화면 알림으로 보낸다. 메일이 실패해도 기록은 남는다."""
    from ..kb import invest as kbinvest
    from . import programs
    from .works import view as work_view

    with database.session() as s:
        v = s.get(OpInvestigation, inv_seq)
        shown, n = reveal_sections(s, scope_of(v), json.loads(v.body))
        title = str(shown[0]["title"])
        causes = json.loads(v.causes or "[]")
        work = work_view(s, v, scope_of(v), causes=causes)  # 허브의 값으로 만든 확인·경고(AI 17 5절). 에이전트가 올린 글이 아니다
        prog = programs.view(s, v, scope_of(v))  # 허브가 저장한 프로그램 대조(AI 18 4절)
        kbv = kbinvest.stored_view(s, scope_of(v))  # 허브가 저장한 참고한 글(AI 16 4.5절)
        body = (f"[허브 확인] {work['message']}\n\n" if work else "") + programs.mail_block(prog) + render_text(shown) + (
            "\n근거 자료와 판정 입력은 허브의 '경보 조사'(H15) 화면에 있습니다. 허브 주소는 즐겨찾기로 여십시오(이 메일에는 링크를 넣지 않습니다).\n")
        to, agent_cd, run_id = recipients(s), v.agent_cd, v.run_id
        s.add(SyNotice(to_group_cd=IT_OPS, kind="경보조사", title=f"조사 기록: {title}"[:200], agent_cd=agent_cd,
                       body=json.dumps({"inv_seq": inv_seq}), created_at=clock.now()))
    smtp = isinstance(mail.mailer(), mail.SmtpMailer)
    sent, errors = 0, []
    for emp_no, addr in to:
        try:
            mail.send(addr, f"[AI 허브 경보 조사] {title}"[:200], body)
            sent += 1
        except Exception as e:  # noqa: BLE001  한 사람의 실패가 나머지를 막지 않는다
            errors.append(f"{emp_no}: {type(e).__name__}"[:80])
    result = SEND_NONE if not to else SEND_FAIL if not sent else SEND_PARTIAL if errors else SEND_OK if smtp else SEND_LOG
    with database.session() as s:
        v = s.get(OpInvestigation, inv_seq)
        v.recipients, v.send_result = json.dumps([e for e, _ in to], ensure_ascii=False), result
        top, used = v.top_cause, bool(v.model_used)
    au.record("조사기록", actor_kind=au.AGENT, actor_id=agent_cd, agent_cd=agent_cd, target=f"investigation:{inv_seq}", result=DONE,
              detail={"run_id": run_id, "top_cause": top, "model_used": used, "send_result": result, "recipients": [e for e, _ in to],
                      "revealed_tokens": n, "errors": errors[:5],
                      **({"work_claim": {"state": work["state"], "works": [w["work_no"] for w in work["works"]],
                                         "causes": sum(1 for c in causes if isinstance(c, dict) and c.get("work_claim"))}} if work else {}),
                      **({"program_check": {**programs.audit(prog), "causes": sum(1 for c in causes if isinstance(c, dict) and c.get("program_check"))}}
                         if prog else {}),
                      **({"kb": {"references": len(kbv["references"]), "release": (kbv["kb_release"] or {}).get("hash"), "ids_removed": kbv["kb_ids_removed"]}}
                         if kbv else {})})
    return {"send_result": result, "recipients": len(to), "sent": sent}


# ---------------------------------------------------------------- 사람의 판정


def judge(s: Session, inv_seq: int, verdict: Any, note: Any, *, by: str) -> OpInvestigation:
    v = s.get(OpInvestigation, inv_seq)
    if v is None:
        raise NotFound("조사 기록이 없습니다.")
    if v.status != DONE:
        raise Conflict("조사가 끝난 건만 판정할 수 있습니다.")
    if verdict not in VERDICTS:
        raise Invalid(f"verdict는 {'·'.join(VERDICTS)} 중 하나입니다.")
    if note is not None and (not isinstance(note, str) or len(note) > 500):
        raise Invalid("note는 500자 이내 글입니다.")
    v.verdict, v.verdict_note, v.verdict_by, v.verdict_at = verdict, (note or "").strip() or None, by, clock.now()
    return v


def alerts_of(s: Session, inv_seq: int) -> list[OpAlert]:
    return list(s.scalars(select(OpAlert).join(OpInvestigationAlert, OpInvestigationAlert.alert_seq == OpAlert.alert_seq)
                          .where(OpInvestigationAlert.inv_seq == inv_seq).order_by(OpAlert.occurred_at, OpAlert.alert_seq)))


def verdict_counts(s: Session) -> list[dict]:
    """가장 가능성 높다고 한 원인마다 사람의 판정 수. 가명 토큰은 조사마다 다른 사람이라 되돌린 글로 묶는다."""
    out: dict[str, dict] = {}
    for v in s.scalars(select(OpInvestigation).where(OpInvestigation.status == DONE).order_by(OpInvestigation.inv_seq)):
        cause = reveal_sections(s, scope_of(v), v.top_cause)[0] or "(원인 미상)"
        row = out.setdefault(cause, {"cause": cause, "total": 0, **{k: 0 for k in VERDICTS}})
        row["total"] += 1
        if v.verdict in VERDICTS:
            row[v.verdict] += 1
    return sorted(out.values(), key=lambda r: -r["total"])

