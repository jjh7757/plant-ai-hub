"""에이전트 등록·설치·자격 증명·토큰·위임·대화 (AI 01 3절).

상태: `등록` → (설치·동의) `설치` → (`정지` ↔ `설치`) → `폐기`. 매니페스트의 버전이나 요청 도구가 바뀌면 `등록`으로 돌아가
다시 동의해야 한다(3.2절).

| 자격 | 정한 것 |
|---|---|
| 에이전트 비밀 | 처음 설치할 때 한 번만 보여 준다. 허브는 대조 해시(Argon2id)와, 서명 키 HMAC-SHA256("HUB-AGENT-SIGN-v1", 비밀)을 `HUB_ENC_KEY`로 암호화한 값만 둔다. 재발급하면 옛 비밀과 그 비밀로 받은 토큰은 바로 무효 |
| 접근 토큰 | 256비트 무작위, 15분. SHA-256만 저장하고 허용 도구가 토큰에 묶인다. 설치가 바뀌면 옛 토큰은 무효 |
| 위임 토큰 | 대화 한 턴마다 허브가 발급. 사번·대화·에이전트·10분. 에이전트는 `X-Hub-Delegation`으로 돌려준다 |

허브 → 에이전트 호출(`/run`·`/turn`·`/event`)에는 연동 계약 6절과 같은 꼴의 서명을 단다(`X-Hub-Agent`, `X-Hub-Request-Id`,
`X-Hub-Timestamp`, `X-Hub-Signature`; 서명 문자열은 공용 `signing.string_to_sign`과 같다).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import AppError, Conflict, Forbidden, Invalid, NotFound, Unauthenticated
from plant_common.integration.signing import signature, split_url
from plant_common.security import Cipher, hash_password, sha256_hex, verify_password
from plant_common.system import cfg

from ..sy.models import SyUser
from ..sy.services import GROUPS, ST_ACTIVE, status_name, user_groups
from .models import AgAgent, AgConversation, AgDelegation, AgInstall, AgToken, AgTurn

ST_REGISTERED, ST_INSTALLED, ST_SUSPENDED, ST_RETIRED = "등록", "설치", "정지", "폐기"
MODE_SCHEDULE, MODE_CHAT, MODE_ALERT = "일정", "대화", "경보"  # 경보: 허브가 연 조사 건에서만 돈다(AI 02 9절)
PURPOSES = ("briefing.compose", "helpdesk.reply", "incident.compose")
TOKEN_MINUTES = 15
DELEGATION_MINUTES = 10
SIGN_LABEL = b"HUB-AGENT-SIGN-v1"
H_AGENT, H_REQUEST_ID, H_TIMESTAMP, H_SIGNATURE = "X-Hub-Agent", "X-Hub-Request-Id", "X-Hub-Timestamp", "X-Hub-Signature"
AGENT_CD_RE = re.compile(r"^[a-z0-9_]{2,40}$")
VERSION_RE = re.compile(r"^[0-9A-Za-z.\-+]{1,20}$")

_DUMMY: list[str] = []


class ServiceUnavailable(AppError):
    status = 503
    code = "unavailable"


def _dummy() -> str:
    if not _DUMMY:
        _DUMMY.append(hash_password("dummy-agent-secret-for-timing"))
    return _DUMMY[0]


def st(name: str, s: Session | None = None) -> str:
    return code("1030", name, session=s)


def mode(name: str, s: Session | None = None) -> str:
    return code("1031", name, session=s)


def split_list(raw: str | None) -> list[str]:
    return [x.strip() for x in (raw or "").split(",") if x.strip()]


def derive_agent_sign_key(secret: str) -> bytes:
    return hmac.new(SIGN_LABEL, secret.encode("utf-8"), hashlib.sha256).digest()


def cipher() -> Cipher:
    return Cipher(cfg().enc_key)


# ---------------------------------------------------------------- 등록 (3.1절)


def validate_manifest(m: Any) -> dict:
    from ..tl.registry import TOOLS

    if not isinstance(m, dict):
        raise Invalid("매니페스트는 JSON 객체여야 합니다.")
    errs = []
    cd = str(m.get("agent_cd") or "")
    if not AGENT_CD_RE.match(cd):
        errs.append("agent_cd는 영소문자·숫자·_ 2~40자입니다.")
    if not str(m.get("name") or "").strip():
        errs.append("name이 없습니다.")
    if not VERSION_RE.match(str(m.get("version") or "")):
        errs.append("version이 없거나 형식이 맞지 않습니다.")
    tools = m.get("tools") or []
    if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
        errs.append("tools는 도구 코드 목록입니다.")
        tools = []
    bad = [t for t in tools if t not in TOOLS]
    if bad:
        errs.append(f"허브에 없는 도구: {', '.join(bad)} (4.1절 목록 안에서만 고를 수 있습니다)")
    run_mode = m.get("run_mode")
    if run_mode not in (MODE_SCHEDULE, MODE_CHAT, MODE_ALERT):
        errs.append("run_mode는 일정, 대화, 경보 중 하나입니다.")
    purpose = m.get("purpose")
    if purpose is not None and purpose not in PURPOSES:
        errs.append(f"purpose는 {', '.join(PURPOSES)} 중 하나입니다.")
    audience = m.get("audience") or []
    if not isinstance(audience, list) or not audience or any(a not in GROUPS for a in audience):
        errs.append(f"audience는 그룹({', '.join(GROUPS)}) 목록입니다.")
    url = m.get("call_url")
    if url is not None and not str(url).lower().startswith(("http://", "https://")):
        errs.append("call_url은 http:// 또는 https://로 시작해야 합니다.")
    if errs:
        raise Invalid(errs[0], problems=errs)
    return {"agent_cd": cd, "name": str(m["name"]).strip()[:100], "description": (m.get("description") or None),
            "version": str(m["version"]), "maker": m.get("maker"), "call_url": url, "tools": list(dict.fromkeys(tools)),
            "purpose": purpose, "run_mode": run_mode, "schedule": m.get("schedule"), "audience": list(dict.fromkeys(audience))}


def register(s: Session, manifest: Any, *, by_user: int | None) -> tuple[AgAgent, bool]:
    """등록하거나 매니페스트를 바꾼다. (에이전트, 다시 동의가 필요해졌는지)."""
    m = validate_manifest(manifest)
    a = s.scalars(select(AgAgent).where(AgAgent.agent_cd == m["agent_cd"])).first()
    reconsent = False
    if a is None:
        a = AgAgent(agent_cd=m["agent_cd"], status=st(ST_REGISTERED, s), registered_by=by_user, registered_at=clock.now())
        s.add(a)
    else:
        if code_name(a.status) == ST_RETIRED:
            raise Conflict("폐기된 에이전트는 다시 등록할 수 없습니다. 다른 agent_cd를 쓰십시오.")
        changed = a.version != m["version"] or set(split_list(a.requested_tools)) != set(m["tools"])
        if changed and code_name(a.status) in (ST_INSTALLED, ST_SUSPENDED):
            a.status = st(ST_REGISTERED, s)
            _end_install(s, a)
            revoke_tokens(s, a.agent_seq)
            reconsent = True
    a.agent_name = m["name"]
    a.description = (m["description"] or None) and str(m["description"])[:500]
    a.version = m["version"]
    a.maker = (m["maker"] or None) and str(m["maker"])[:100]
    a.call_url = m["call_url"]
    a.manifest = json.dumps(manifest, ensure_ascii=False)
    a.requested_tools = ",".join(m["tools"])
    a.purpose = m["purpose"]
    a.run_mode = mode(m["run_mode"], s)
    a.schedule = (m["schedule"] or None) and str(m["schedule"])[:50]
    a.audience = ",".join(m["audience"])
    s.flush()
    return a, reconsent


def get_agent(s: Session, agent_cd: str) -> AgAgent:
    a = s.scalars(select(AgAgent).where(AgAgent.agent_cd == agent_cd)).first()
    if a is None:
        raise NotFound(f"에이전트 '{agent_cd}'이(가) 없습니다.")
    return a


def current_install(s: Session, agent_seq: int) -> AgInstall | None:
    return s.scalars(select(AgInstall).where(AgInstall.agent_seq == agent_seq, AgInstall.current_yn == True)  # noqa: E712
                     .order_by(AgInstall.install_seq.desc())).first()


def _end_install(s: Session, a: AgAgent) -> None:
    for i in s.scalars(select(AgInstall).where(AgInstall.agent_seq == a.agent_seq, AgInstall.current_yn == True)):  # noqa: E712
        i.current_yn = False
        i.ended_at = clock.now()


# ---------------------------------------------------------------- 설치·정지·폐기 (3.2절)


def issue_secret(s: Session, a: AgAgent) -> str:
    """새 비밀을 만든다. 원문을 돌려준다(한 번만 보여 준다). 옛 비밀로 받은 토큰은 바로 무효."""
    raw = secrets.token_urlsafe(32)
    a.secret_hash = hash_password(raw)
    a.sign_key_enc = cipher().encrypt(derive_agent_sign_key(raw))
    a.secret_issued_at = clock.now()
    revoke_tokens(s, a.agent_seq)
    s.flush()
    return raw


def install(s: Session, a: AgAgent, *, granted: list[str], audience: list[str], by_user: int | None) -> tuple[AgInstall, str | None]:
    """도구를 하나씩 확인해 허용한다(요청 도구의 부분집합). 사용 대상은 줄일 수만 있다. 처음이면 비밀을 발급해 돌려준다."""
    status = code_name(a.status)
    if status == ST_RETIRED:
        raise Conflict("폐기된 에이전트는 설치할 수 없습니다.")
    if status == ST_SUSPENDED:
        raise Conflict("정지된 에이전트입니다. 정지를 풀거나(설치 유지) 매니페스트를 다시 올리십시오.")
    requested = split_list(a.requested_tools)
    if not isinstance(granted, list) or not all(isinstance(t, str) for t in granted):
        raise Invalid("허용 도구는 도구 코드 목록입니다.")
    extra = [t for t in granted if t not in requested]
    if extra:
        raise Invalid(f"요청하지 않은 도구는 허용할 수 없습니다: {', '.join(extra)}")
    wanted = split_list(a.audience)
    if not isinstance(audience, list) or not audience or any(x not in wanted for x in audience):
        raise Invalid(f"사용 대상은 매니페스트의 대상({', '.join(wanted)}) 안에서 줄일 수만 있습니다.")
    _end_install(s, a)
    revoke_tokens(s, a.agent_seq)
    inst = AgInstall(agent_seq=a.agent_seq, version=a.version, granted_tools=",".join(dict.fromkeys(granted)),
                     audience=",".join(dict.fromkeys(audience)), installed_by=by_user, installed_at=clock.now(),
                     current_yn=True)
    s.add(inst)
    a.status = st(ST_INSTALLED, s)
    raw = issue_secret(s, a) if not a.secret_hash else None
    s.flush()
    return inst, raw


def suspend(s: Session, a: AgAgent) -> None:
    if code_name(a.status) != ST_INSTALLED:
        raise Conflict("설치된 에이전트만 정지할 수 있습니다.")
    a.status = st(ST_SUSPENDED, s)


def resume(s: Session, a: AgAgent) -> None:
    if code_name(a.status) != ST_SUSPENDED:
        raise Conflict("정지된 에이전트만 다시 쓸 수 있습니다.")
    if current_install(s, a.agent_seq) is None:
        raise Conflict("설치 기록이 없습니다. 다시 설치하십시오.")
    a.status = st(ST_INSTALLED, s)


def retire(s: Session, a: AgAgent) -> None:
    if code_name(a.status) == ST_RETIRED:
        raise Conflict("이미 폐기된 에이전트입니다.")
    a.status = st(ST_RETIRED, s)
    _end_install(s, a)
    revoke_tokens(s, a.agent_seq)
    for conv in s.scalars(select(AgConversation).where(AgConversation.agent_seq == a.agent_seq,
                                                       AgConversation.ended_at.is_(None))):
        _end_conversation(s, conv, "폐기")
    a.secret_hash = None
    a.sign_key_enc = None


def revoke_tokens(s: Session, agent_seq: int) -> None:
    s.execute(update(AgToken).where(AgToken.agent_seq == agent_seq, AgToken.revoked_at.is_(None))
              .values(revoked_at=clock.now()))


# ---------------------------------------------------------------- 접근 토큰 (3.3절)


@dataclass
class AgentAuth:
    agent_seq: int
    agent_cd: str
    run_mode: str  # 이름(일정·대화·경보)
    purpose: str | None
    granted: list[str]
    install_seq: int


class TokenRefused(Exception):
    def __init__(self, err: AppError, agent_cd: str | None, reason: str):
        super().__init__(reason)
        self.err, self.agent_cd, self.reason = err, agent_cd, reason


GENERIC_TOKEN_FAIL = "에이전트 인증에 실패했습니다."


def issue_token(s: Session, agent_cd: str, secret: str) -> tuple[str, AgToken, AgAgent]:
    """비밀을 대조해 15분 토큰을 준다. 비밀이 맞기 전의 실패는 모두 같은 401이다(에이전트가 있는지 알리지 않는다)."""
    a = s.scalars(select(AgAgent).where(AgAgent.agent_cd == agent_cd)).first() if agent_cd else None
    if a is None or not a.secret_hash:
        verify_password(_dummy(), secret)
        raise TokenRefused(Unauthenticated(GENERIC_TOKEN_FAIL, code="unauthenticated"), agent_cd or None,
                           "없는 에이전트이거나 비밀이 없습니다.")
    if not verify_password(a.secret_hash, secret):
        raise TokenRefused(Unauthenticated(GENERIC_TOKEN_FAIL, code="unauthenticated"), a.agent_cd, "비밀이 맞지 않습니다.")
    status = code_name(a.status)
    if status == ST_SUSPENDED:
        raise TokenRefused(Forbidden("정지된 에이전트입니다.", code="agent_suspended"), a.agent_cd, "정지")
    inst = current_install(s, a.agent_seq)
    if status != ST_INSTALLED or inst is None:
        raise TokenRefused(Forbidden("설치(동의)되지 않은 에이전트입니다.", code="agent_not_installed"), a.agent_cd, status or "")
    raw = secrets.token_urlsafe(32)  # 256비트
    now = clock.now()
    tok = AgToken(token_hash=sha256_hex(raw), agent_seq=a.agent_seq, install_seq=inst.install_seq,
                  granted_tools=inst.granted_tools, issued_at=now, expires_at=now + timedelta(minutes=TOKEN_MINUTES))
    s.add(tok)
    s.flush()
    return raw, tok, a


def authenticate(s: Session, raw: str | None) -> AgentAuth:
    """`Authorization: Bearer` 토큰 → 에이전트. 정지면 403 `agent_suspended`, 그 밖의 실패는 401."""
    if not raw:
        raise Unauthenticated("접근 토큰이 필요합니다.", code="unauthenticated")
    tok = s.get(AgToken, sha256_hex(raw))
    now = clock.now()
    if tok is None or tok.revoked_at is not None or now > tok.expires_at:
        raise Unauthenticated("접근 토큰이 없거나 만료되었습니다.", code="token_invalid")
    a = s.get(AgAgent, tok.agent_seq)
    status = code_name(a.status) if a else None
    if status == ST_SUSPENDED:
        raise Forbidden("정지된 에이전트입니다.", code="agent_suspended")
    inst = current_install(s, tok.agent_seq) if a else None
    if status != ST_INSTALLED or inst is None or inst.install_seq != tok.install_seq:
        raise Unauthenticated("접근 토큰이 없거나 만료되었습니다.", code="token_invalid")
    return AgentAuth(agent_seq=a.agent_seq, agent_cd=a.agent_cd, run_mode=code_name(a.run_mode) or "",
                     purpose=a.purpose, granted=split_list(tok.granted_tools), install_seq=inst.install_seq)


# ---------------------------------------------------------------- 위임 토큰과 대화


@dataclass
class Delegation:
    conversation_seq: int
    emp_no: str
    user_seq: int


def issue_delegation(s: Session, conv: AgConversation, turn_seq: int | None) -> str:
    raw = secrets.token_urlsafe(32)
    now = clock.now()
    s.add(AgDelegation(deleg_hash=sha256_hex(raw), agent_seq=conv.agent_seq, conversation_seq=conv.conversation_seq,
                       turn_seq=turn_seq, emp_no=conv.emp_no, user_seq=conv.user_seq, issued_at=now,
                       expires_at=now + timedelta(minutes=DELEGATION_MINUTES)))
    s.flush()
    return raw


def resolve_delegation(s: Session, raw: str, auth: AgentAuth) -> Delegation:
    """위임 토큰은 그 에이전트·그 대화에서만 받는다. 대상 사번은 이 토큰이 정한다(에이전트가 넣은 값은 쓰지 않는다)."""
    d = s.get(AgDelegation, sha256_hex(raw)) if raw else None
    now = clock.now()
    if d is None or d.revoked_at is not None or now > d.expires_at or d.agent_seq != auth.agent_seq:
        raise Unauthenticated("위임 토큰이 없거나 만료되었습니다.", code="delegation_invalid")
    conv = s.get(AgConversation, d.conversation_seq)
    u = s.get(SyUser, d.user_seq)
    if conv is None or conv.ended_at is not None or conv.agent_seq != auth.agent_seq or u is None \
            or status_name(u) != ST_ACTIVE:
        raise Unauthenticated("위임 토큰이 없거나 만료되었습니다.", code="delegation_invalid")
    return Delegation(conversation_seq=conv.conversation_seq, emp_no=d.emp_no, user_seq=d.user_seq)


def can_use(s: Session, a: AgAgent, user_seq: int) -> bool:
    """직원이 이 대화 에이전트를 쓸 수 있나: 설치됐고, 지금 설치의 사용 대상 그룹에 들어 있다."""
    if code_name(a.status) != ST_INSTALLED or code_name(a.run_mode) != MODE_CHAT:
        return False
    inst = current_install(s, a.agent_seq)
    if inst is None:
        return False
    return bool(set(split_list(inst.audience)) & set(user_groups(s, user_seq)))


def open_conversation(s: Session, a: AgAgent, u: SyUser) -> AgConversation:
    if not u.emp_no:
        raise Forbidden("사원 계정만 대화할 수 있습니다.", code="agent_not_available")
    if not can_use(s, a, u.user_seq):
        raise Forbidden("이 에이전트를 쓸 수 없습니다(설치되지 않았거나 사용 대상이 아닙니다).", code="agent_not_available")
    conv = AgConversation(agent_seq=a.agent_seq, user_seq=u.user_seq, emp_no=u.emp_no, started_at=clock.now())
    s.add(conv)
    s.flush()
    return conv


def _end_conversation(s: Session, conv: AgConversation, kind: str) -> None:
    conv.ended_at, conv.end_kind = clock.now(), kind
    s.execute(update(AgDelegation).where(AgDelegation.conversation_seq == conv.conversation_seq,
                                         AgDelegation.revoked_at.is_(None)).values(revoked_at=clock.now()))


def end_user_conversations(s: Session, user_seq: int, *, kind: str = "중지") -> int:
    n = 0
    for conv in s.scalars(select(AgConversation).where(AgConversation.user_seq == user_seq,
                                                       AgConversation.ended_at.is_(None))):
        _end_conversation(s, conv, kind)
        n += 1
    s.execute(update(AgDelegation).where(AgDelegation.user_seq == user_seq, AgDelegation.revoked_at.is_(None))
              .values(revoked_at=clock.now()))
    return n


# 직원이 대화에 쓴 비밀번호·인증번호 꼴(02 5.3절): 저장 전에 가린다
_SECRET_PATTERNS = [
    re.compile(r"((?:비번|비밀번호|패스워드|암호|password|passwd|pw)\s*(?:은|는|이|가|:|=|is)?\s*)(\S+)", re.I),
    re.compile(r"((?:인증번호|인증 번호|otp|코드)\s*(?:은|는|이|가|:|=|is)?\s*)(\d{4,8})", re.I),
]


def mask_secrets(text: str) -> tuple[str, bool]:
    out, hit = text, False
    for p in _SECRET_PATTERNS:
        out, n = p.subn(lambda m: m.group(1) + "[가림]", out)
        hit = hit or n > 0
    return out, hit


def add_turn(s: Session, conv: AgConversation, speaker: str, text: str, *, template_id: str | None = None,
             proposal: dict | None = None) -> tuple[AgTurn, bool]:
    masked = False
    if speaker == "직원":
        text, masked = mask_secrets(text)
    t = AgTurn(conversation_seq=conv.conversation_seq, speaker=speaker,
               text_enc=cipher().encrypt(text.encode("utf-8")).decode("ascii"), masked=masked,
               template_id=template_id, proposal=json.dumps(proposal, ensure_ascii=False) if proposal else None,
               created_at=clock.now())
    s.add(t)
    s.flush()
    return t, masked


def turn_text(t: AgTurn) -> str:
    return cipher().decrypt(t.text_enc.encode("ascii")).decode("utf-8") if t.text_enc else ""


# ---------------------------------------------------------------- 허브 → 에이전트 호출 (3.3절)

_transport: httpx.BaseTransport | None = None


def set_agent_transport(t: httpx.BaseTransport | None) -> None:
    """시험용: 에이전트 쪽을 가짜 응답으로 바꾼다."""
    global _transport
    _transport = t


def agent_sign_key(a: AgAgent) -> bytes:
    if not a.sign_key_enc:
        raise Conflict("에이전트 비밀이 발급되지 않았습니다.")
    return cipher().decrypt(a.sign_key_enc)


def sign_for_agent(a: AgAgent, method: str, url: str, body: bytes) -> dict[str, str]:
    ts = str(clock.epoch_seconds())
    rid = str(uuid.uuid4())
    path, query = split_url(url)
    return {H_AGENT: a.agent_cd, H_REQUEST_ID: rid, H_TIMESTAMP: ts,
            H_SIGNATURE: signature(agent_sign_key(a), ts, rid, method, path, query, body)}


def deliver(a: AgAgent, path: str, payload: dict, *, timeout: float = 10.0) -> int | None:
    """에이전트의 `{주소}{path}`로 서명해 보낸다. HTTP 상태(연결 실패면 None). 에이전트는 먼저 200을 답하고 처리한다."""
    if not a.call_url:
        return None
    url = a.call_url.rstrip("/") + path
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = sign_for_agent(a, "POST", url, body)
    headers["Content-Type"] = "application/json; charset=utf-8"
    try:
        with httpx.Client(transport=_transport, timeout=timeout) as c:
            return c.post(url, content=body, headers=headers).status_code
    except (httpx.TimeoutException, httpx.TransportError):
        return None
