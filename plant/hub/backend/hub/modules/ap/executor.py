"""승인 실행기 `uv run hub executor` (AI 01 5.3절). 허브 서버와 다른 프로세스이고 받는 포트가 없다.

| 항목 | 정한 것 |
|---|---|
| 키 | 실행 계정(`hubx-to-{sys}`)의 서명 키는 `HUB_EXEC_ENC_KEY`로 묶여 있다. 이 키는 이 프로세스만 받는다(`serve`·`worker`는 지우고 시작) |
| 계정 고르기 | 계정 ID로 지정한다(`hubx-to-pms`). SQL Server에서는 실행 계정 행만 보이는 보기 `v_exec_account`로 읽는다 |
| 동작 | 2초마다 `승인` 건을 하나씩 조건부 UPDATE로 `실행중`으로 바꿔 집고(중복 실행 방지), IF-AI-11 또는 12를 **한 번** 부른다 |
| 본문 | `{approval_no, approver_emp_no, requester_emp_no, reason}` |
| 결과 | `실행됨` 또는 `실행실패`(시스템 응답 코드·메시지). 실패해도 다시 부르지 않는다. 감사 사건 `실행`·`실행실패` |
| 조치 | 조사 화면의 차단·분리·계정 잠금(`op_action`, 02 9.8절)도 같은 길로 조치 서버에 한 번 보낸다(`hubx-to-ops`, IF-AI-32) |
| DB 권한 | `ap_request`·`op_action`의 상태·실행 칸 갱신, `au_event` 추가, `if_log` 추가(보낸 기록), 실행 계정 보기 읽기, 코드 읽기만 |

결과 알림(요청자 화면 알림·메일·대화의 허브 턴·에이전트 `/event`)은 실행기가 하지 않는다. 그 표에 쓸 권한과 에이전트 서명 키
(`HUB_ENC_KEY`)가 필요하기 때문이다. 허브 작업자의 `AP.NOTIFY`(1분 간격)가 끝난 건을 읽어 알린다.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name
from plant_common.integration import accounts
from plant_common.integration.client import IfClient, IfResponse
from plant_common.integration.iflog import result_value, write_if_log_later
from plant_common.security import Cipher
from plant_common.system import cfg

from ..au import services as au
from ..ifm.keys import WRAP_EXEC
from ..op import actions
from ..op.models import OpAction
from . import services as ap
from .models import ApRequest

log = logging.getLogger("hub.executor")

EXEC_PREFIX = "hubx-to-"
INTERVAL_SEC = 2
TIMEOUT_SEC = 15.0
ACTION_TIMEOUT_SEC = 60.0  # 서비스를 다시 시작하고 응답할 때까지 조치 서버가 기다린다
ACTION_TIMEOUT_BY_KIND = {actions.LOGBACKUP: 150.0}  # 로그 백업은 오래 걸릴 수 있다(백업 명령 120초 + 다시 읽기, AI 11 5절)


@dataclass
class ExecAccount:
    account_id: str
    peer_system: str
    base_url: str | None
    allowed_if: str | None
    key_enc: bytes | None
    use_yn: bool
    valid_from: date | None
    valid_to: date | None

    def usable(self) -> str | None:
        """쓸 수 없으면 사유."""
        t = clock.today()
        if not self.use_yn:
            return "사용하지 않는 계정입니다."
        if (self.valid_from and t < self.valid_from) or (self.valid_to and t > self.valid_to):
            return "유효기간 밖의 계정입니다."
        if not self.key_enc:
            return "인증키가 없습니다(hub ifkey input으로 넣으십시오)."
        if not self.base_url:
            return "상대주소가 없습니다."
        return None


def load_exec_account(s: Session, account_id: str) -> ExecAccount | None:
    """실행 계정 행. SQL Server의 `hub_exec`는 `if_account`를 못 읽고 보기 `v_exec_account`만 읽는다(같은 칸)."""
    if not account_id.startswith(EXEC_PREFIX):
        raise PermissionError("승인 실행기는 실행 계정(hubx-to-*)만 씁니다.")
    src = "v_exec_account" if s.get_bind().dialect.name == "mssql" else "if_account"
    row = s.execute(text(f"SELECT account_id, peer_system, base_url, allowed_if, key_enc, use_yn, valid_from, valid_to "
                         f"FROM {src} WHERE account_id = :a AND key_wrap = :w"), {"a": account_id, "w": WRAP_EXEC}).first()
    if row is None:
        return None
    vf, vt = row.valid_from, row.valid_to
    return ExecAccount(account_id=row.account_id, peer_system=row.peer_system, base_url=row.base_url,
                       allowed_if=row.allowed_if, key_enc=row.key_enc, use_yn=bool(row.use_yn),
                       valid_from=date.fromisoformat(vf) if isinstance(vf, str) else vf,
                       valid_to=date.fromisoformat(vt) if isinstance(vt, str) else vt)


def claim_next(s: Session) -> int | None:
    """`승인` 건 하나를 `실행중`으로 집는다(조건부 UPDATE: 둘이 돌아도 한 건은 한 번만). 집은 건의 번호, 없으면 None."""
    approved, running = ap.st(ap.ST_APPROVED, s), ap.st(ap.ST_RUNNING, s)
    for seq in s.scalars(select(ApRequest.ap_seq).where(ApRequest.state == approved).order_by(ApRequest.ap_seq).limit(5)):
        res = s.execute(update(ApRequest).where(ApRequest.ap_seq == seq, ApRequest.state == approved)
                        .values(state=running, exec_started_at=clock.now()))
        if (res.rowcount or 0) == 1:
            return seq
    return None


def _fail_detail(resp: IfResponse) -> tuple[str, str]:
    if resp.status is None:
        return "connection_error", (resp.error or "연결 실패")[:300]
    body = resp.body if isinstance(resp.body, dict) else {}
    return str(body.get("code") or f"http_{resp.status}")[:40], str(body.get("message") or resp.text[:300])[:300]


def _call_once(s: Session, account_id: str, if_no: str, if_key: str, path: str, payload: dict, exec_key: str,
               timeout: float = TIMEOUT_SEC) -> tuple[IfResponse | None, str, str]:
    """실행 계정으로 서명해 한 번 부르고 보낸 기록을 남긴다. (응답, 코드, 메시지). 계정을 쓸 수 없으면 부르지 않고 응답이 None."""
    base = dict(direction=accounts.direction_code("보냄"), if_no=if_no, if_key=if_key, account_id=account_id, started_at=clock.now_ms())
    a = load_exec_account(s, account_id)
    reason = "실행 계정이 없습니다." if a is None else a.usable()
    if reason is None and if_no not in {x.strip() for x in (a.allowed_if or "").split(",")}:
        reason = f"이 계정에는 {if_no}가 허용되어 있지 않습니다."
    key = None
    if reason is None:
        try:
            key = Cipher(exec_key).decrypt(a.key_enc)
        except ValueError:
            reason = "실행 계정 키를 풀 수 없습니다(HUB_EXEC_ENC_KEY를 확인하십시오)."
    if reason is not None:
        write_if_log_later(s, **base, peer_system=a.peer_system if a else None, agent_result=result_value("실패"),
                           agent_detail=reason, body=None)
        return None, "account_unusable", reason
    resp = IfClient(base_url=a.base_url, account_id=account_id, sign_key=key, timeout=timeout).request("POST", path, payload=payload)
    code, message = ("ok", "") if resp.ok else _fail_detail(resp)
    write_if_log_later(s, **base, peer_system=a.peer_system, request_id=resp.request_id, http_status=resp.status,
                       agent_result=result_value("성공" if resp.ok else "실패"),
                       agent_detail=None if resp.ok else f"{code} {message}".strip(), body=None)
    return resp, code, message


def execute_action(s: Session, action_seq: int, exec_key: str) -> str:
    """집은 조치를 한 번 실행하고 결과를 쓴다(02 9.8절)."""
    a = s.get(OpAction, action_seq)
    resp, code, message = _call_once(s, actions.EXEC_ACCOUNT, actions.IF_ACT, f"action:{action_seq}", actions.ACT_PATH, actions.payload_of(a), exec_key,
                                     timeout=ACTION_TIMEOUT_BY_KIND.get(a.kind, ACTION_TIMEOUT_SEC))
    if resp is not None and resp.ok and isinstance(resp.body, dict) and isinstance(resp.body.get("message"), str):
        message = resp.body["message"]  # 성공해도 조치 서버가 한 문장을 줄 수 있다(AI 11 5절). 화면이 그대로 보인다
    if code == "connection_error":  # 보냈는지 모른다: 막혔다고도 안 막혔다고도 적지 않는다
        message = "조치 서버의 답을 받지 못했습니다. 장비의 지금 상태를 확인하십시오."
    return actions.finish(s, a, bool(resp and resp.ok), code, message, resp.status if resp else None)


def execute_one(s: Session, ap_seq: int, exec_key: str) -> str:
    """집은 건을 한 번 실행하고 결과를 쓴다(같은 트랜잭션에 감사 사건). 결과 상태 이름."""
    r = s.get(ApRequest, ap_seq)
    kind = code_name(r.kind) or ""
    if_no, leaf = ap.KIND_IF[kind]
    account_id = EXEC_PREFIX + r.system
    path = f"/if/v1/{r.system}/ai/accounts/{r.target_emp_no}/{leaf}"
    payload = {"approval_no": r.approval_no, "approver_emp_no": r.approver_emp_no, "requester_emp_no": r.requester_emp_no,
               "reason": f"AI 허브 헬프데스크 {ap.KIND_LABEL[kind]} 요청(대화 {r.conversation_seq}, 승인 {r.approval_no})"}
    resp, code, message = _call_once(s, account_id, if_no, r.approval_no, path, payload, exec_key)
    http = resp.status if resp else None
    ok = resp is not None and resp.ok
    result: dict = {"code": code}
    if ok and isinstance(resp.body, dict):
        # 비밀번호·링크는 응답에 없다(02 2.4절). 받은 칸 중 정해진 것만 둔다
        result.update({k: resp.body.get(k) for k in ("result", "status_before", "status_after", "method", "mailed_to")
                       if k in resp.body})
    elif not ok:
        result["message"] = message
    state = ap.ST_DONE if ok else ap.ST_FAILED
    s.execute(update(ApRequest).where(ApRequest.ap_seq == ap_seq, ApRequest.state == ap.st(ap.ST_RUNNING, s))
              .values(state=ap.st(state, s), exec_at=clock.now(), exec_http_status=http, exec_code=code[:40],
                      exec_result=json.dumps(result, ensure_ascii=False, default=str)))
    au.record("실행" if ok else "실행실패", actor_kind=au.HUB, actor_id="hub executor", on_behalf=r.target_emp_no,
              agent_cd=r.agent_cd, target=r.approval_no, args=payload, result="성공" if ok else code[:30],
              detail={"if_no": if_no, "account_id": account_id, "system": r.system, "http_status": http, "code": code,
                      "approver_emp_no": r.approver_emp_no, "status_after": result.get("status_after"),
                      "method": result.get("method")}, session=s)
    return state


def run_once(exec_key: str, *, limit: int = 20) -> list[tuple[str, str]]:
    """기다리는 조치와 `승인` 건을 하나씩 집어 실행한다. (번호, 결과) 목록. 건마다 따로 커밋한다."""
    db = cfg().database
    done: list[tuple[str, str]] = []
    for _ in range(limit):  # 조치가 먼저다
        with db.session() as s:
            seq = actions.claim(s)
        if seq is None:
            break
        with db.session() as s:
            try:
                state = execute_action(s, seq, exec_key)
            except Exception:  # noqa: BLE001  실행중으로 남는다(사람이 장비를 본다)
                log.exception("조치 %s 실행 중 오류", seq)
                state = "오류"
        done.append((f"action:{seq}", state))
    for _ in range(limit):
        with db.session() as s:
            seq = claim_next(s)
        if seq is None:
            break
        with db.session() as s:
            no = s.get(ApRequest, seq).approval_no
            try:
                state = execute_one(s, seq, exec_key)
            except Exception:  # noqa: BLE001  한 건의 오류가 실행기를 멈추지 않는다. 그 건은 실행중으로 남는다(사람이 본다)
                log.exception("승인 %s 실행 중 오류", no)
                state = "오류"
        done.append((no, state))
    return done


def serve_forever(exec_key: str, interval: int = INTERVAL_SEC, once: bool = False) -> int:
    log.info("승인 실행기를 시작합니다(%s초 간격).", interval)
    while True:
        try:
            for no, state in run_once(exec_key):
                log.info("승인 %s: %s", no, state)
        except Exception:  # noqa: BLE001
            log.exception("승인 실행기 오류")
        if once:
            return 0
        time.sleep(interval)
