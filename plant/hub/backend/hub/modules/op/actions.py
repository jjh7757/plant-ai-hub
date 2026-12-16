"""조사 화면에서 바로 하는 조치(AI 02 9.8절): 주소 차단, 서버 분리, 원격 접속 계정 잠금과 그 해제, 서비스 다시 시작, 설정 되돌리기,
DB 로그 백업과 보관 기간이 지난 파일 정리(AI 11 5절).

| 단계 | 누가 | 무엇 |
|---|---|---|
| 요청 | 허브 서버(IT-OPS가 누름) | 그 조사의 할 일에 붙은 대상인지 확인하고 `op_action`을 `대기`로 남긴다. 감사 `조치요청` |
| 실행 | 승인 실행기(`hub executor`) | 조건부 UPDATE로 집어 조치 서버(`plant/ops/responder`)를 IF-AI-32로 **한 번** 부른다. 감사 `조치실행`·`조치실패` |
| 확인 | 조치 서버 | 장비에서 다시 읽어 바뀐 것을 확인한 뒤에만 성공으로 답한다 |

- 모델과 에이전트는 이 길을 쓰지 못한다. 에이전트 토큰으로 부를 수 있는 주소가 없고, 대상은 저장된 기록에서만 나온다(`todo.py`의 `acts`).
- 허브 서버는 조치 계정(`hubx-to-ops`)의 서명 키를 풀 수 없다. 지금 상태만 읽는다(IF-AI-31, `hub-to-ops`).
- 로그인 때의 2단계 인증 말고 인증번호를 또 묻지 않는다. 침해를 막는 일은 늦을수록 손해가 크고, 차단·분리·잠금은 되돌릴 수 있으며, 차단과 분리는
  길어도 하루 뒤 방화벽이 스스로 푼다. 직원 계정을 바꾸는 승인 건(01 5절)의 두 사람 규칙과 인증번호는 그대로다.
- 설정 되돌리기(`설정복구`, 대상 서비스 이름)는 조치 서버가 정해 둔 정상본으로 설정 파일을 바꾸고 다시 시작한 뒤 답하는지 본다. 바꿀 내용은 허브가 보내지 않는다.
- 로그 백업(`로그백업`, 대상 DB 이름)과 파일 정리(`파일정리`, 대상 폴더 이름)는 `적용`만 있다. `해제`는 허브가 거절하고 `minutes`는 없다.
  파일 정리는 되돌릴 수 없다. 조치 서버는 성공 응답에 한 문장 `message`를 줄 수 있고(300자 이내) 허브는 `exec_message`에 그대로 남긴다.
- 요청한 지 5분이 지난 건은 실행하지 않는다. 실행기가 멈췄다 살아났을 때 잊은 조치가 뒤늦게 듣지 않게 한다.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, Invalid

from ..au import services as au
from ..sy.models import SyEmp
from ..tl import peers
from .models import OpAction, OpInvestigation

READ_ACCOUNT, EXEC_ACCOUNT = "hub-to-ops", "hubx-to-ops"
IF_STATE, IF_ACT = "IF-AI-31", "IF-AI-32"
STATE_PATH, ACT_PATH = "/if/v1/ops/state", "/if/v1/ops/act"
BLOCK, ISOLATE, LOCK, RESTART = "주소차단", "서버분리", "계정잠금", "서비스재시작"
REVERT, LOGBACKUP, CLEAN = "설정복구", "로그백업", "파일정리"
ONCE = (LOCK, RESTART, REVERT, LOGBACKUP, CLEAN)  # 시간이 없는 조치. 계정 잠금만 해제가 있다
NO_UNDO = (RESTART, REVERT, LOGBACKUP, CLEAN)  # 되돌리기 요청을 받지 않는다
DO, UNDO = "적용", "해제"
WAIT, RUNNING, DONE, FAILED = "대기", "실행중", "성공", "실패"
MINUTES = (60, 480, 1440)
STALE = timedelta(minutes=5)


def device(s: Session) -> dict:
    """조치 서버가 장비에서 지금 읽은 상태. 닿지 않으면 `connected`가 거짓이고 화면은 조치 단추를 막는다."""
    out: dict[str, Any] = {"connected": False, "label": "", "can": [], "active": [], "sessions": [], "services": [], "configs": [], "db_logs": [], "folders": [],
                           "errors": []}  # configs·db_logs·folders는 예전 조치 서버가 주지 않아도 빈 목록이다(AI 11 5절)
    try:
        r = peers.call(s, READ_ACCOUNT, IF_STATE, "GET", STATE_PATH, if_key="state")
    except peers.PeerUnavailable:
        return {**out, "errors": ["조치 서버가 연결되어 있지 않습니다."]}
    if not r.ok or not isinstance(r.body, dict):
        return {**out, "errors": ["조치 서버가 답하지 않습니다."]}
    return {**out, "connected": True, **{k: r.body[k] for k in out if k != "connected" and isinstance(r.body.get(k), type(out[k]))}}


def log_of(s: Session, inv_seq: int) -> list[dict]:
    rows = s.execute(select(OpAction, SyEmp.emp_name).outerjoin(SyEmp, SyEmp.emp_no == OpAction.requested_by)
                     .where(OpAction.inv_seq == inv_seq).order_by(OpAction.action_seq.desc()).limit(100))
    return [action_json(a, name) for a, name in rows]


def done_elsewhere(s: Session, inv_seq: int) -> list[dict]:
    """다른 조사에서 하루 안에 성공한, 해제가 없는 조치(대상마다 마지막 것). 이미 정상이라 누를 것이 없을 때 누가 언제 했는지 적는 데 쓴다."""
    rows = s.execute(select(OpAction, SyEmp.emp_name).outerjoin(SyEmp, SyEmp.emp_no == OpAction.requested_by)
                     .where(OpAction.inv_seq != inv_seq, OpAction.kind.in_(NO_UNDO), OpAction.state == DONE,
                            OpAction.done_at > clock.now() - timedelta(days=1)).order_by(OpAction.action_seq.desc()).limit(100))
    found: dict[tuple, dict] = {}
    for a, name in rows:
        found.setdefault((a.kind, a.target), {**action_json(a, name), "inv_seq": a.inv_seq})
    return list(found.values())


def action_json(a: OpAction, name: str | None = None) -> dict:
    iso = lambda v: v.isoformat(timespec="seconds") if v else None  # noqa: E731
    return {"action_seq": a.action_seq, "kind": a.kind, "op": a.op, "target": a.target, "minutes": a.minutes, "state": a.state,
            "by": name or a.requested_by, "requested_at": iso(a.requested_at), "done_at": iso(a.done_at), "message": a.exec_message}


def request(s: Session, v: OpInvestigation, acts: list[dict], body: dict, *, by: str) -> OpAction:
    """조치를 `대기`로 남긴다. `acts`는 이 조사의 할 일에 붙은 조치다. 그 밖의 대상은 받지 않는다."""
    kind, op, target, minutes = body.get("kind"), body.get("op"), body.get("target"), body.get("minutes")
    if op not in (DO, UNDO):
        raise Invalid("op는 적용·해제 중 하나입니다.")
    if not any(a["kind"] == kind and a["target"] == target for a in acts):
        raise Invalid("이 조사에 나온 조치 대상이 아닙니다.")
    if kind in NO_UNDO and op == UNDO:
        raise Invalid("이 조치는 되돌리기를 받지 않습니다." if kind != RESTART else "다시 시작은 되돌릴 수 없습니다.")
    if op == UNDO or kind in ONCE:
        minutes = None
    elif isinstance(minutes, bool) or minutes not in MINUTES:
        raise Invalid(f"minutes는 {'·'.join(map(str, MINUTES))} 중 하나입니다.")
    now = clock.now()
    if s.scalars(select(OpAction).where(OpAction.kind == kind, OpAction.target == target, OpAction.state.in_((WAIT, RUNNING)),
                                        OpAction.requested_at > now - STALE)).first():
        raise Conflict("같은 대상의 조치가 이미 진행 중입니다.")
    a = OpAction(inv_seq=v.inv_seq, kind=kind, op=op, target=target, minutes=minutes, state=WAIT, requested_by=by, requested_at=now)
    s.add(a)
    s.flush()
    au.record("조치요청", actor_kind=au.PERSON, actor_id=by, agent_cd=v.agent_cd, target=f"action:{a.action_seq}", result="성공",
              detail={"investigation": v.inv_seq, "kind": kind, "op": op, "target": target, "minutes": minutes}, session=s)
    return a


# ---------------------------------------------------------------- 승인 실행기가 부른다(ap/executor.py)


def claim(s: Session) -> int | None:
    """`대기` 건 하나를 `실행중`으로 집는다. 오래된 건은 실행하지 않고 실패로 닫는다."""
    now = clock.now()
    for seq, at in s.execute(select(OpAction.action_seq, OpAction.requested_at).where(OpAction.state == WAIT).order_by(OpAction.action_seq).limit(5)).all():
        old = now - at > STALE
        new = {"state": FAILED, "done_at": now, "exec_code": "expired", "exec_message": "요청한 지 5분이 지나 실행하지 않았습니다."} if old \
            else {"state": RUNNING, "started_at": now}
        res = s.execute(update(OpAction).where(OpAction.action_seq == seq, OpAction.state == WAIT).values(**new))
        if not old and (res.rowcount or 0) == 1:
            return seq
    return None


def payload_of(a: OpAction) -> dict:
    return {"action_no": a.action_seq, "kind": a.kind, "op": a.op, "target": a.target, "minutes": a.minutes, "requested_by": a.requested_by}


def finish(s: Session, a: OpAction, ok: bool, code: str, message: str, http: int | None) -> str:
    state = DONE if ok else FAILED
    s.execute(update(OpAction).where(OpAction.action_seq == a.action_seq, OpAction.state == RUNNING)
              .values(state=state, done_at=clock.now(), exec_code=code[:40], exec_message=message[:300] or None))
    au.record("조치실행" if ok else "조치실패", actor_kind=au.HUB, actor_id="hub executor", on_behalf=a.requested_by, target=f"action:{a.action_seq}",
              args=payload_of(a), result="성공" if ok else code[:30],
              detail={"if_no": IF_ACT, "account_id": EXEC_ACCOUNT, "http_status": http, "code": code}, session=s)
    return state
