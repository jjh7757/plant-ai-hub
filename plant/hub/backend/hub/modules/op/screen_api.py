"""화면용 API: 운영 자료(H09), 모니터링(H14), 경보 조사(H15). IT-OPS(그리고 관리자 `hubadmin`)만.

| 주소 | 하는 일 |
|---|---|
| `GET /api/v1/op/backup-runs?days=7&kind=&target=` | 백업·복구 시험 결과(IF-AI-21, 최근 300), 대상별 마지막 전체 백업, 마지막 복구 시험 |
| `GET /api/v1/op/alerts?days=7&min_severity=하` | 운영 경보·점검(IF-AI-22, 최근 300). 견본 표시와 주입 의심 표시를 함께 준다 |
| `GET /api/v1/op/monitor?hours=24&auto=1` | 상태판·진행 중인 이상·최근 변화·시간대별 상태와 그래프(`monitor.py`). `auto=1`은 화면의 자동 갱신(세션을 늘리지 않는다) |
| `GET /api/v1/op/investigations` · `/{seq}` | 경보 조사 기록(최근 100)과 원인별 사람의 판정 수, 상세와 근거, 단계별 조사의 차례(`turns`, AI 06 4절)와 그때 본 기록(`turn_items`). 옮겨 실은 기록(AI 02 9.7절)은 목록 줄에 `archive: true`, 상세에 `archive: {source, note, case, captured_at, loaded_at}`(아니면 `null`)가 붙고 화면 자료는 보관한 것을 그대로 준다 |
| 상세의 `work_claim` · `program_check` | 허브가 저장한 결론의 값으로 만든 확인·경고(에이전트가 올린 글이 아니다). `work_claim`은 승인된 작업(AI 17), `program_check`는 프로그램 대조(AI 18): `{hosts[{host, state, outside[], count}], lowered, lines[], message}`. 해당이 없거나 옮겨 실은 기록이면 `null` |
| 상세의 `references` · `kb_release` · `kb_ids_removed` | 지식 검색(AI 16)에서 모델이 참고한 글. 허브가 저장한 결론의 값이다(`id`·`title`·`source`·`version`·`url`·`release`는 허브가 카드에서 붙인 값, `why`는 모델의 말). 참고한 글이 없으면 `[]`·`null`·`0` |
| `POST /api/v1/op/investigations/{seq}/verdict` | `{verdict: 맞음·다름·모름, note?}`. 원인이 맞았는지 사람이 남긴다(감사 `조사판정`) |
| `GET /api/v1/op/drills` · `POST` `{case}` | 조사 체험(AI 02 9.9절, `drill.py`). 꺼진 서버는 `{on: false}`. 시작하면 `{inv_seq}`를 바로 주고 조사는 뒤에서 이어진다. 진행 중 409 `drill_running`, 횟수를 다 쓰면 409 `drill_limit` |
| `GET /api/v1/op/investigations/{seq}/actions` | 할 일의 조치(AI 02 9.8절): 장비의 지금 상태(`device`, IF-AI-31)와 이 조사에서 한 조치(`log`). `auto=1`은 화면의 자동 갱신 |
| `GET /api/v1/op/works` · `POST` `{kind, title, starts_at, ends_at, hosts[]}` | 승인된 작업(AI 17) 목록과 등록. 등록·승인·취소는 사번 있는 IT-OPS만(관리자 계정은 안 된다). 승인 시각은 허브가 찍는다 |
| `POST /api/v1/op/works/{work_seq}/approve` · `/cancel` | 승인(등록한 사람은 403 `self_approval`), 취소(지우지 않는다). 감사 `작업등록`·`작업승인`·`작업취소` |
| `POST /api/v1/op/investigations/{seq}/actions` | `{kind: 주소차단·서버분리·계정잠금·서비스재시작, op: 적용·해제, target, minutes?}`. `todo`의 `acts`에 있는 대상만 받아 실행기에 넘긴다(감사 `조치요청`). 결과는 `GET /api/v1/op/actions/{action_seq}`로 본다 |

경보의 `title`·`detail`은 밖에서 온 자유글이다. 화면은 글로만 그리고(HTML로 해석하지 않는다), 의심 표시(01 4.4절 사전)를 붙인다.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta

from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy import or_, select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.web import Principal, SessionAuth

from ..au import services as au
from ..bf.screen_api import evidence_rows
from ..bf.services import reveal_sections
from ..kb import invest as kbinvest
from ..lg.investigate import turns_view
from ..sy.deps import groups_of, require_groups
from ..sy.login import undo_access
from ..sy.services import IT_OPS
from . import investigate as inv
from . import actions, drill, path, programs, todo, works
from . import hypotheses as hypo
from . import relations as rel
from .archive import archive_info, archive_of, archive_view
from .models import OpAction, OpAlert, OpBackupRun, OpInvestigation
from .monitor import RANGES, monitor_data

SEVERITIES = ("상", "중", "하", "정보")


def _iso(v) -> str | None:
    return v.isoformat(timespec="seconds") if v else None


def _json(raw: str | None):
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def run_json(r: OpBackupRun) -> dict:
    from ..tl.tools import backup_row

    return {**backup_row(r), "run_seq": r.run_seq, "manifest_hash": r.manifest_hash, "received_at": _iso(r.received_at),
            "started_at": _iso(r.started_at), "ended_at": _iso(r.ended_at)}


def alert_json(a: OpAlert) -> dict:
    from ..tl.route import is_suspect

    return {"alert_seq": a.alert_seq, "source": code_name(a.source), "source_event_id": a.source_event_id,
            "severity": code_name(a.severity), "category": a.category, "title": a.title, "detail": a.detail,
            "asset": a.asset, "user": a.user_ref, "occurred_at": _iso(a.occurred_at), "metrics": _json(a.metrics),
            "grade": a.grade, "sample": bool(a.sample), "received_at": _iso(a.received_at),
            "suspect": is_suspect(a.title) or is_suspect(a.detail)}


CAUSE_LINE = re.compile(r"(.+) \(가능성 [^()]+\)", re.S)


def cause_text(sections: list | None) -> str | None:
    """조사 기록 본문에 있는 모델 결론의 전체 글(상세 화면의 첫 줄과 같은 글). 모델이 결론을 내지 않았으면 None.
    목록의 `top_cause`는 원인별 집계의 열쇠이고 100자 칸이라 긴 원인이 잘린다."""
    for sec in sections or []:
        if sec.get("title") == "[모델 의견] 원인" and (m := CAUSE_LINE.fullmatch((sec.get("lines") or [""])[0])):
            return m[1]
    return None


def inv_json(s, v: OpInvestigation, archived: bool = False) -> dict:
    """`archived`면 옮겨 실은 기록이다: 가명 토큰 표가 없으므로 제목을 그대로 쓴다(이미 풀린 글)."""
    causes = _json(v.causes) or []
    title, top, causes = (v.title, v.top_cause, causes) if archived else reveal_sections(s, inv.scope_of(v), [v.title, v.top_cause, causes])[0]
    return {"inv_seq": v.inv_seq, "run_id": v.run_id, "agent_cd": v.agent_cd, "status": v.status, "title": title, "top_cause": top,
            "causes": causes, "opened_at": _iso(v.opened_at), "done_at": _iso(v.done_at), "model_used": bool(v.model_used),
            "send_result": v.send_result, "verdict": v.verdict, "verdict_note": v.verdict_note, "verdict_by": v.verdict_by,
            "verdict_at": _iso(v.verdict_at)}


def investigation_view(s, v: OpInvestigation) -> dict:
    """상세 화면 자료. 할 일(`todo`)과 구성 그림(`path`)은 저장하지 않고 여기서 만든다."""
    a = archive_of(s, v.inv_seq)
    if a is not None:  # 옮겨 실은 기록: 보관한 화면 자료를 그대로 돌려준다
        out = {**inv_json(s, v, archived=True), **archive_view(a), "archive": archive_info(a)}
    else:
        scope, sections, turns = inv.scope_of(v), _json(v.body) or [], turns_view(s, inv.scope_of(v))
        seen = list(dict.fromkeys(ref for t in turns for c in t["calls"] for ref in c["refs"]))
        out = {**inv_json(s, v), "sections": sections, "shown": reveal_sections(s, scope, sections)[0], "model_note": v.model_note,
               "recipients": _json(v.recipients) or [], "alerts": [alert_json(x) for x in inv.alerts_of(s, v.inv_seq)],
               "evidence": evidence_rows(s, _json(v.refs) or [], scope),
               "turns": reveal_sections(s, scope, turns)[0], "turn_items": evidence_rows(s, seen, scope), "archive": None,
               "work_claim": works.view(s, v, scope, causes=_json(v.causes) or []),
               "program_check": programs.view(s, v, scope),  # AI 18: 허브가 저장한 결론의 값
               **kbinvest.screen_fields(s, scope),  # AI 16: 참고한 자료(허브가 저장한 결론의 값)
               **reveal_sections(s, scope, hypo.screen_fields(s, scope))[0],  # AI 19: 가설과 확인(허브가 저장한 결론의 값, 가명 토큰은 되돌린다)
               **reveal_sections(s, scope, rel.screen_fields(s, scope))[0]}  # AI 20: 앞 경보와의 관계(같은 방식)
    out.setdefault("work_claim", None)  # 옮겨 실은 기록은 이 허브의 작업 목록과 맞추지 않는다
    out.setdefault("references", [])  # 옮겨 실은 기록은 지식 검색을 쓰지 않았다
    out.setdefault("kb_release", None)
    out.setdefault("kb_ids_removed", 0)
    out.setdefault("program_check", None)  # 옮겨 실은 기록은 이 허브의 구성과 견주지 않는다
    out.setdefault("hypotheses", [])  # 옮겨 실은 기록은 가설 확인을 쓰지 않았다
    out.setdefault("checklist", [])
    out.setdefault("check_gaps", 0)
    out.setdefault("rejected_unchecked", [])
    out.setdefault("relations", [])  # 옮겨 실은 기록은 앞 경보와의 관계를 쓰지 않았다
    out.setdefault("link_paths", [])
    out.setdefault("link_gaps", 0)
    out["drill"] = drill.info(s, v.inv_seq)
    items = out["evidence"] + out["turn_items"]
    return {**out, "todo": todo.build(out["shown"], out["alerts"], items), "path": path.build(out["alerts"], items)}


def _days(days: int) -> int:
    if not 1 <= days <= 90:
        raise Invalid("days는 1~90입니다.")
    return days


def build_op_screen_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(tags=["op-screen"])
    itops = require_groups(sa, IT_OPS)

    @r.get("/api/v1/op/backup-runs", summary="백업·복구 시험 결과 (H09)")
    def backup_runs(days: int = Query(default=7), kind: str | None = Query(default=None),
                    target: str | None = Query(default=None), p: Principal = Depends(itops)):
        since = clock.now() - timedelta(days=_days(days))
        with database.session() as s:
            q = (select(OpBackupRun).where(or_(OpBackupRun.ended_at >= since, OpBackupRun.received_at >= since))
                 .order_by(OpBackupRun.received_at.desc(), OpBackupRun.run_seq.desc()).limit(300))
            if kind:
                try:
                    q = q.where(OpBackupRun.kind == code("1042", kind, session=s))
                except LookupError:
                    raise Invalid("모르는 백업 종류입니다.") from None
            if target:
                q = q.where(OpBackupRun.target == target)
            runs = [run_json(x) for x in s.scalars(q)]
            restore = code("1042", "복구시험", session=s)
            last_rt = s.scalars(select(OpBackupRun).where(OpBackupRun.kind == restore)
                                .order_by(OpBackupRun.ended_at.desc(), OpBackupRun.run_seq.desc()).limit(1)).first()
            last_full: dict[str, dict] = {}
            try:
                full = code("1042", "전체", session=s)
            except LookupError:
                full = None
            if full is not None:
                for x in s.scalars(select(OpBackupRun).where(OpBackupRun.kind == full)
                                   .order_by(OpBackupRun.ended_at.desc(), OpBackupRun.run_seq.desc()).limit(200)):
                    last_full.setdefault(x.target, run_json(x))
            return {"since": _iso(since), "runs": runs, "last_restore_test": run_json(last_rt) if last_rt else None,
                    "last_full": last_full}

    @r.get("/api/v1/op/alerts", summary="운영 경보·점검 (H09)")
    def alerts(days: int = Query(default=7), min_severity: str = Query(default="정보"), p: Principal = Depends(itops)):
        if min_severity not in SEVERITIES:
            raise Invalid(f"min_severity는 {'·'.join(SEVERITIES)} 중 하나입니다.")
        since = clock.now() - timedelta(days=_days(days))
        with database.session() as s:
            wanted = {code("1040", n, session=s) for n in SEVERITIES[: SEVERITIES.index(min_severity) + 1]}
            rows = [alert_json(a) for a in s.scalars(
                select(OpAlert).where(OpAlert.severity.in_(wanted), or_(OpAlert.occurred_at >= since,
                                                                        OpAlert.received_at >= since))
                .order_by(OpAlert.occurred_at.desc(), OpAlert.alert_seq.desc()).limit(300))]
            counts = {sev: sum(1 for a in rows if a["severity"] == sev) for sev in SEVERITIES}
            return {"since": _iso(since), "alerts": rows, "counts": counts}

    @r.get("/api/v1/op/monitor", summary="모니터링 (H14)")
    def monitor(hours: int = Query(default=24), auto: bool = Query(default=False), p: Principal = Depends(itops)):
        if hours not in RANGES:
            raise Invalid(f"hours는 {'·'.join(map(str, RANGES))} 중 하나입니다.")
        with database.session() as s:
            if auto:
                undo_access(s, p)
            return monitor_data(s, hours)

    @r.get("/api/v1/op/investigations", summary="경보 조사 기록 목록 (H15)")
    def investigations(p: Principal = Depends(itops)):
        with database.session() as s:
            rows, drills = [], drill.seqs(s)
            for v in s.scalars(select(OpInvestigation).order_by(OpInvestigation.inv_seq.desc()).limit(100)):
                a = archive_of(s, v.inv_seq)
                view = archive_view(a) if a else None
                n = len(view["alerts"]) if view else len(inv.alerts_of(s, v.inv_seq))
                row = inv_json(s, v, archived=a is not None)
                full = cause_text(view.get("shown") or view.get("sections")) if view else reveal_sections(s, inv.scope_of(v), cause_text(_json(v.body)))[0]
                rows.append({**row, "cause_text": full or row["top_cause"], "alerts": n, "archive": a is not None, "drill": v.inv_seq in drills})
            return {"investigations": rows, "verdicts": inv.verdict_counts(s)}

    @r.get("/api/v1/op/drills", summary="조사 체험 목록과 남은 횟수 (H15)")
    def drills(p: Principal = Depends(itops)):
        with database.session() as s:
            return drill.board(s)

    @r.post("/api/v1/op/drills", summary="조사 체험 시작하기 (H15)")
    def start_drill(body: dict = Body(...), p: Principal = Depends(itops)):
        return {"inv_seq": drill.start(database, body.get("case"), by=p.user_id)}

    @r.get("/api/v1/op/investigations/{inv_seq}", summary="경보 조사 기록 상세 (H15)")
    def investigation(inv_seq: int, p: Principal = Depends(itops)):
        with database.session() as s:
            v = s.get(OpInvestigation, inv_seq)
            if v is None:
                raise NotFound("조사 기록이 없습니다.")
            return investigation_view(s, v)

    @r.get("/api/v1/op/investigations/{inv_seq}/actions", summary="조치할 장비의 지금 상태와 한 조치 (H15)")
    def action_board(inv_seq: int, auto: bool = Query(default=False), p: Principal = Depends(itops)):
        with database.session() as s:
            if auto:
                undo_access(s, p)
            if s.get(OpInvestigation, inv_seq) is None:
                raise NotFound("조사 기록이 없습니다.")
            return {"device": actions.device(s), "log": actions.log_of(s, inv_seq), "elsewhere": actions.done_elsewhere(s, inv_seq)}

    @r.post("/api/v1/op/investigations/{inv_seq}/actions", summary="조치 실행하기 (H15)")
    def act(inv_seq: int, body: dict = Body(...), p: Principal = Depends(itops)):
        with database.session() as s:
            v = s.get(OpInvestigation, inv_seq)
            if v is None:
                raise NotFound("조사 기록이 없습니다.")
            acts = [a for x in investigation_view(s, v)["todo"] for a in x["acts"]]
            return actions.action_json(actions.request(s, v, acts, body, by=p.user_id))

    @r.get("/api/v1/op/actions/{action_seq}", summary="조치 하나의 결과 (H15)")
    def action(action_seq: int, p: Principal = Depends(itops)):
        with database.session() as s:
            a = s.get(OpAction, action_seq)
            if a is None:
                raise NotFound("조치가 없습니다.")
            return actions.action_json(a)

    def worker(p: Principal = Depends(itops)) -> Principal:
        """승인된 작업을 쓰는 사람: 사번이 있는 IT-OPS 담당자(관리자 계정은 담당자 한 사람으로 셀 수 없다)."""
        if p.is_admin or not p.emp_no or IT_OPS not in groups_of(p):
            raise Forbidden("사번이 있는 IT 운영 담당자만 승인된 작업을 등록·승인·취소할 수 있습니다.", code="not_worker")
        return p

    @r.get("/api/v1/op/works", summary="승인된 작업 목록")
    def work_list(p: Principal = Depends(itops)):
        with database.session() as s:
            return {"works": works.list_works(s, me=p.user_id), "can_edit": bool(p.emp_no) and not p.is_admin and IT_OPS in groups_of(p),
                    "kinds": list(works.KINDS), "max_days": works.MAX_DAYS, "max_hosts": works.MAX_HOSTS}

    @r.post("/api/v1/op/works", summary="승인된 작업 등록하기")
    def work_register(body: dict = Body(...), p: Principal = Depends(worker)):
        with database.session() as s:
            w = works.register(s, body, by=p.user_id)
            return works.work_json(w, me=p.user_id, who=works.names(s, {p.user_id}))

    @r.post("/api/v1/op/works/{work_seq}/approve", summary="승인된 작업 승인하기")
    def work_approve(work_seq: int, p: Principal = Depends(worker)):
        with database.session() as s:
            w = works.approve(s, work_seq, by=p.user_id)
            return works.work_json(w, me=p.user_id, who=works.names(s, {w.registered_by, p.user_id}))

    @r.post("/api/v1/op/works/{work_seq}/cancel", summary="승인된 작업 취소하기")
    def work_cancel(work_seq: int, p: Principal = Depends(worker)):
        with database.session() as s:
            w = works.cancel(s, work_seq, by=p.user_id)
            return works.work_json(w, me=p.user_id, who=works.names(s, {x for x in (w.registered_by, w.approved_by, p.user_id) if x}))

    @r.post("/api/v1/op/investigations/{inv_seq}/verdict", summary="원인이 맞았는지 남기기 (H15)")
    def verdict(inv_seq: int, body: dict = Body(...), p: Principal = Depends(itops)):
        with database.session() as s:
            v = inv.judge(s, inv_seq, body.get("verdict"), body.get("note"), by=p.user_id)
            au.record("조사판정", actor_kind=au.PERSON, actor_id=p.user_id, agent_cd=v.agent_cd, target=f"investigation:{inv_seq}", result=v.verdict,
                      detail={"top_cause": v.top_cause}, session=s)
            return inv_json(s, v, archived=archive_of(s, inv_seq) is not None)

    return r
