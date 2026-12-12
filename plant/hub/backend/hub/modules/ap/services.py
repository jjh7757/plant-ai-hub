"""승인 게이트 (AI 01 5절). 허브 서버(`serve`·`worker`) 쪽 처리다. 실행은 여기 없다: 승인 실행기(`executor.py`)가 한다.

| 단계 | 누가 | 허브가 하는 것 |
|---|---|---|
| 제안 | 에이전트 | reply의 `proposal {kind, system[, emp_no]}`를 검사해 턴에 붙인다(`normalize_proposal`). 대상이 대화 상대가 아니면 422 |
| 요청 | 직원 본인 | 확인 버튼 → 메일 인증번호(`start_request`) → 맞으면 ERP 재직·그 시스템 계정 상태를 다시 보고 승인 건을 만든다(`confirm_request`) |
| 승인 | IT-OPS(요청자와 다른 사람) | 버튼마다 2단계 인증(`start_approval`) → 승인 직전 상태 재조회 → `승인`(`approve`). 이미 풀렸으면 `취소`(이미 해결) |
| 반려·취소·만료 | IT-OPS / 요청자 / `AP.EXPIRE` | 상태 전이와 감사 사건 |
| 결과 알림 | `AP.NOTIFY` | 요청자 화면 알림·메일, 대화의 허브 턴, 에이전트 `/event`(`approval.resolved`) |

에이전트의 글("네")로는 요청이 성립하지 않는다. 요청을 만드는 길은 직원 세션 + 직원 메일 인증번호뿐이다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock, mail
from plant_common.codes import code, code_name
from plant_common.errors import AppError, Conflict, Forbidden, Invalid, NotFound, Unauthenticated
from plant_common.numbering import next_no
from plant_common.security import hash_mfa_code, new_mfa_code, same, sha256_hex
from plant_common.settings import env_int

from ...system import SYSTEM_PEER, SYSTEMS
from ..au import services as au
from ..sy.models import SyEmp, SyMfaChallenge, SyNotice, SyUser
from ..sy.services import IT_OPS, ST_ACTIVE, mfa_valid_min, status_name, user_email
from ..tl import peers
from .models import ApRequest

KIND_UNLOCK, KIND_RESET = "계정잠금해제", "비밀번호재설정"
KINDS = (KIND_UNLOCK, KIND_RESET)
KIND_ALIASES = {"unlock": KIND_UNLOCK, "password_reset": KIND_RESET, KIND_UNLOCK: KIND_UNLOCK, KIND_RESET: KIND_RESET}
# 조치 종류 → (인터페이스, 경로 끝)
KIND_IF = {KIND_UNLOCK: ("IF-AI-11", "unlock"), KIND_RESET: ("IF-AI-12", "password-reset")}
KIND_LABEL = {KIND_UNLOCK: "잠금 해제", KIND_RESET: "비밀번호 재설정"}

ST_REQUESTED, ST_APPROVED, ST_RUNNING, ST_DONE, ST_FAILED = "요청됨", "승인", "실행중", "실행됨", "실행실패"
ST_REJECTED, ST_EXPIRED, ST_CANCELED = "반려", "만료", "취소"
OPEN_STATES = (ST_REQUESTED, ST_APPROVED, ST_RUNNING)
FINAL_STATES = (ST_DONE, ST_FAILED, ST_REJECTED, ST_EXPIRED, ST_CANCELED)

PURPOSE_REQUEST, PURPOSE_APPROVE = "계정조치", "승인"
MFA_MAX_TRY = 5
MFA_RESEND_SECONDS = 60
# 근거로 남기는 IF-AI-02 칸(운영 칸만. 사용자 ID·사번·그룹 이름은 두지 않는다)
EVIDENCE_FIELDS = ("exists", "status", "status_raw", "locked_at", "fail_count", "pw_expires_at", "external", "employment")


class ServiceUnavailable(AppError):
    status = 503
    code = "unavailable"


def st(name: str, s: Session | None = None) -> str:
    return code("1050", name, session=s)


def kind_cd(name: str, s: Session | None = None) -> str:
    return code("1051", name, session=s)


def label(system: str) -> str:
    return SYSTEM_PEER.get(system, system.upper())


def button_label(kind: str, system: str) -> str:
    return f"{label(system)} {KIND_LABEL[kind]} 요청"


# ---------------------------------------------------------------- 제안 검사 (에이전트 reply, 3.4절)


def _alias_is_person(s: Session, conversation_seq: int, token: str, emp_no: str) -> bool:
    """에이전트는 사번 대신 가명 토큰(P001)을 받는다. 그 대화의 대응표에서 그 토큰이 대화 상대 본인인지 본다."""
    from ..tl.models import TlAlias

    row = s.scalars(select(TlAlias).where(TlAlias.scope == f"conv:{conversation_seq}", TlAlias.kind == "P",
                                          TlAlias.token == token)).first()
    return bool(row and row.expires_at > clock.now() and row.value_hash == sha256_hex(f"P|emp:{emp_no}"))


def normalize_proposal(s: Session, proposal: Any, *, conversation_seq: int, emp_no: str) -> dict:
    """reply의 `proposal`을 검사해 `{kind, system}`으로 돌려준다.

    - `kind`: `계정잠금해제`·`비밀번호재설정`(또는 `unlock`·`password_reset`)만. `system`: erp·pms·mes·gw만. 다른 칸은 받지 않는다.
    - 대상(`emp_no` 또는 `target`)은 넣지 않아도 된다(허브가 대화 상대 사번으로 채운다). 넣었으면 대화 상대 본인(사번이나
      그 대화의 가명 토큰)이어야 한다. 아니면 422 `proposal_target_mismatch`."""
    allowed = {"kind", "system", "emp_no", "target"}
    if (not isinstance(proposal, dict) or set(proposal) - allowed or proposal.get("kind") not in KIND_ALIASES
            or proposal.get("system") not in SYSTEMS):
        raise Invalid(f"proposal은 {{kind: {'·'.join(KINDS)}(unlock·password_reset), system: {'·'.join(SYSTEMS)}}}입니다.",
                      code="invalid_proposal")
    targets = [proposal[k] for k in ("emp_no", "target") if proposal.get(k) not in (None, "")]
    for t in targets:
        if not isinstance(t, str) or not (t == emp_no or _alias_is_person(s, conversation_seq, t, emp_no)):
            raise Invalid("계정 조치는 대화 상대 본인의 계정만 제안할 수 있습니다.", code="proposal_target_mismatch")
    return {"kind": KIND_ALIASES[proposal["kind"]], "system": proposal["system"]}


# ---------------------------------------------------------------- 메일 인증번호 (계정조치·승인)


def _send_code(s: Session, u: SyUser, *, purpose: str, ref_key: str, secret: str, subject: str, lead: str) -> SyMfaChallenge:
    """그 건(`ref_key`)에 묶인 인증번호를 메일로 보낸다. 쓰지 않은 번호를 보낸 지 60초 안이면 그것을 다시 쓴다."""
    now = clock.now()
    prev = s.scalars(select(SyMfaChallenge).where(SyMfaChallenge.user_seq == u.user_seq, SyMfaChallenge.purpose == purpose,
                                                  SyMfaChallenge.ref_key == ref_key)
                     .order_by(SyMfaChallenge.challenge_seq.desc())).first()
    if (prev is not None and prev.used_at is None and prev.created_at is not None and now <= prev.expires_at
            and prev.try_count < MFA_MAX_TRY and now < prev.created_at + timedelta(seconds=MFA_RESEND_SECONDS)):
        return prev
    to = user_email(s, u)
    if not to:
        raise Conflict("등록된 메일이 없어 인증번호를 보낼 수 없습니다.", code="no_email")
    valid = mfa_valid_min(s)
    ch = SyMfaChallenge(user_seq=u.user_seq, purpose=purpose, ref_key=ref_key, code_hash="-",
                        expires_at=now + timedelta(minutes=valid), try_count=0, created_at=now)
    s.add(ch)
    s.flush()
    digits = new_mfa_code()
    ch.code_hash = hash_mfa_code(secret, ch.challenge_seq, digits)
    ch.sent_to = mail.mask_email(to)
    # 인증번호를 첫 줄에 둔다(본문의 승인 번호 숫자와 헷갈리지 않게)
    mail.send(to, subject, f"인증번호: {digits}\n{lead}\n{valid}분 안에 입력하십시오. 요청하지 않았다면 IT 운영 담당에게 알리십시오.")
    return ch


def _check_code(s: Session, user_seq: int, *, purpose: str, ref_key: str, digits: str, secret: str) -> SyMfaChallenge:
    """그 건의 마지막 인증번호와 맞춘다. 맞으면 쓴 것으로 표시한다(한 번만). 틀리면 401(5회면 그 번호는 끝)."""
    ch = s.scalars(select(SyMfaChallenge).where(SyMfaChallenge.user_seq == user_seq, SyMfaChallenge.purpose == purpose,
                                                SyMfaChallenge.ref_key == ref_key)
                   .order_by(SyMfaChallenge.challenge_seq.desc())).first()
    now = clock.now()
    if ch is None or ch.used_at is not None or now > ch.expires_at or ch.try_count >= MFA_MAX_TRY:
        raise Unauthenticated("인증번호가 없거나 만료되었습니다. 다시 받으십시오.", code="mfa_expired")
    if not digits or not same(ch.code_hash, hash_mfa_code(secret, ch.challenge_seq, str(digits).strip())):
        ch.try_count += 1
        raise Unauthenticated("인증번호가 맞지 않습니다." if ch.try_count < MFA_MAX_TRY
                              else "인증번호를 5회 틀렸습니다. 다시 받으십시오.", code="mfa_invalid")
    ch.used_at = now
    return ch


# 다른 모듈의 재인증(사내 모델 반입 승인·중지, lg/screen_api.py)이 같은 메일 인증번호를 쓴다
send_code, check_code = _send_code, _check_code


# ---------------------------------------------------------------- 상태 재조회 (IF-AI-02, 읽기 계정)


@dataclass
class AccountCheck:
    system: str
    data: dict

    @property
    def status(self) -> str | None:
        return self.data.get("status")

    def evidence(self) -> dict:
        out = {k: self.data.get(k) for k in EVIDENCE_FIELDS if k in self.data}
        out["system"] = self.system
        out["checked_at"] = clock.now().isoformat(timespec="seconds")
        return out


def check_account(s: Session, system: str, emp_no: str) -> AccountCheck:
    """그 시스템의 계정 상태를 `hub-to-{sys}`로 다시 본다. 대상·요청자 사번은 같은 값(본인)이다. 못 보면 503."""
    try:
        resp = peers.call(s, peers.read_account_id(system), "IF-AI-02", "GET", f"/if/v1/{system}/ai/accounts/{emp_no}",
                          params={"req_emp_no": emp_no}, if_key=f"{emp_no}:{emp_no}")
    except peers.PeerUnavailable as e:
        raise ServiceUnavailable(f"{label(system)} 계정 상태를 확인할 수 없습니다({e.reason}).", code="system_unavailable",
                                 system=system) from None
    if not resp.ok or not isinstance(resp.body, dict):
        body = resp.body if isinstance(resp.body, dict) else {}
        raise ServiceUnavailable(f"{label(system)} 계정 상태를 확인할 수 없습니다(HTTP {resp.status} {body.get('code') or ''}).",
                                 code="system_unavailable", system=system)
    if resp.body.get("emp_no") not in (None, emp_no):
        raise ServiceUnavailable("계정 상태 응답의 대상이 다릅니다.", code="system_unavailable", system=system)
    return AccountCheck(system, resp.body)


def check_employment(s: Session, emp_no: str, erp: AccountCheck | None = None) -> tuple[str | None, AccountCheck]:
    """ERP 재직 여부(01 5.2절): 동기화본(`sy_emp`)이 재직이 아니면 바로 거절하고, ERP IF-AI-02의 `employment`를 다시 본다
    (동기화 사이 최대 24시간의 퇴사자). 재직이 아니면 403 `not_employed`, ERP를 못 보면 503(닫힌 쪽)."""
    emp = s.get(SyEmp, emp_no)
    if emp is None or code_name(emp.work_status) != "재직":
        raise Forbidden("재직 중인 사원만 계정 조치를 요청할 수 있습니다.", code="not_employed")
    erp = erp or check_account(s, "erp", emp_no)
    employment = erp.data.get("employment")
    if employment != "재직":
        raise Forbidden("ERP 재직 확인이 되지 않아 요청할 수 없습니다.", code="not_employed", employment=employment)
    return employment, erp


def actionable(kind: str, status: str | None) -> tuple[bool, str]:
    """그 상태에서 조치할 수 있나. (가능, 거절 코드). IF-AI-11은 잠김만, IF-AI-12는 사용·잠김만(02 2.4절)."""
    if kind == KIND_UNLOCK:
        return status == "잠김", "not_locked"
    return status in ("사용", "잠김"), "not_allowed"


# ---------------------------------------------------------------- 요청 (직원 본인, 5.2절 1~3)


@dataclass
class ProposalRef:
    turn_seq: int
    conversation_seq: int
    agent_cd: str
    kind: str
    system: str
    note: str | None
    template_id: str | None


def find_open(s: Session, emp_no: str, system: str, kind: str) -> ApRequest | None:
    return s.scalars(select(ApRequest).where(ApRequest.target_emp_no == emp_no, ApRequest.system == system,
                                             ApRequest.kind == kind_cd(kind, s),
                                             ApRequest.state.in_([st(x, s) for x in OPEN_STATES]))
                     .order_by(ApRequest.ap_seq.desc())).first()


def proposal_of_turn(s: Session, turn_seq: int, user_seq: int) -> ProposalRef:
    """직원 본인 대화의 에이전트 턴에 달린 제안. 대화가 끝났거나 에이전트를 쓸 수 없으면 거절(닫힌 쪽)."""
    from ..ag import services as ag
    from ..ag.models import AgAgent, AgConversation, AgTurn

    t = s.get(AgTurn, turn_seq)
    conv = s.get(AgConversation, t.conversation_seq) if t else None
    if t is None or conv is None or conv.user_seq != user_seq or t.speaker != "에이전트" or not t.proposal:
        raise NotFound("제안이 없습니다.")
    if conv.ended_at is not None:
        raise Forbidden("끝난 대화입니다.", code="conversation_closed")
    a = s.get(AgAgent, conv.agent_seq)
    if a is None or not ag.can_use(s, a, user_seq):
        raise Forbidden("이 에이전트를 쓸 수 없습니다.", code="agent_not_available")
    p = json.loads(t.proposal)
    note = ag.turn_text(t)
    return ProposalRef(turn_seq=t.turn_seq, conversation_seq=conv.conversation_seq, agent_cd=a.agent_cd, kind=p["kind"],
                       system=p["system"], note=note[:300] if note else None, template_id=t.template_id)


def start_request(s: Session, u: SyUser, turn_seq: int, *, secret: str) -> dict:
    """확인 버튼: 같은 대상·종류의 열린 건이 있으면 그것을 알려 주고(5.2절 3), 없으면 메일 인증번호를 보낸다."""
    if not u.emp_no or status_name(u) != ST_ACTIVE:
        raise Forbidden("사원 계정만 요청할 수 있습니다.")
    p = proposal_of_turn(s, turn_seq, u.user_seq)
    existing = find_open(s, u.emp_no, p.system, p.kind)
    if existing is not None:
        return {"existing": True, "approval_no": existing.approval_no, "state": code_name(existing.state)}
    ch = _send_code(s, u, purpose=PURPOSE_REQUEST, ref_key=f"turn:{turn_seq}", secret=secret,
                    subject="[AI 허브] 계정 조치 요청 인증번호",
                    lead=f"{button_label(p.kind, p.system)}을(를) 확인하려면 아래 인증번호를 넣으십시오.")
    return {"existing": False, "sent_to": ch.sent_to, "expires_at": ch.expires_at.isoformat(timespec="seconds")}


def verify_request_code(s: Session, u: SyUser, turn_seq: int, digits: str, *, secret: str) -> None:
    proposal_of_turn(s, turn_seq, u.user_seq)
    _check_code(s, u.user_seq, purpose=PURPOSE_REQUEST, ref_key=f"turn:{turn_seq}", digits=digits, secret=secret)


def create_request(s: Session, u: SyUser, turn_seq: int, *, mfa_at) -> tuple[ApRequest, bool]:
    """인증번호가 맞은 뒤: ERP 재직과 그 시스템 계정 상태를 다시 보고 승인 건을 만든다. (건, 새로 만들었는지).
    재직이 아니면 403, 이미 조치할 상태가 아니면 409(`not_locked`·`not_allowed`), 시스템을 못 보면 503."""
    p = proposal_of_turn(s, turn_seq, u.user_seq)
    existing = find_open(s, u.emp_no, p.system, p.kind)
    if existing is not None:
        return existing, False
    erp = check_account(s, "erp", u.emp_no)
    employment, erp = check_employment(s, u.emp_no, erp)
    acct = erp if p.system == "erp" else check_account(s, p.system, u.emp_no)
    ok, refuse = actionable(p.kind, acct.status)
    if not acct.data.get("exists") or not ok:
        msg = (f"{label(p.system)} 계정이 이미 잠겨 있지 않습니다(지금 {acct.status})." if refuse == "not_locked"
               else f"{label(p.system)} 계정은 지금 상태({acct.status})에서 {KIND_LABEL[p.kind]}할 수 없습니다.")
        raise Conflict(msg, code=refuse if acct.data.get("exists") else "not_allowed", status_now=acct.status)
    now = clock.now()
    no = next_no("AP_NO", clock.today(), session=s)
    r = ApRequest(approval_no=no, kind=kind_cd(p.kind, s), system=p.system, target_emp_no=u.emp_no,
                  requester_user_seq=u.user_seq, requester_emp_no=u.emp_no, conversation_seq=p.conversation_seq,
                  turn_seq=p.turn_seq, agent_cd=p.agent_cd, mfa_confirmed_at=mfa_at,
                  evidence=json.dumps(acct.evidence(), ensure_ascii=False, default=str), employment=employment,
                  agent_note=p.note, agent_template=p.template_id, state=st(ST_REQUESTED, s), requested_at=now,
                  expires_at=now + timedelta(minutes=env_int("AP_EXPIRE_MIN", 120, session=s)))
    s.add(r)
    s.flush()
    s.add(SyNotice(to_group_cd=IT_OPS, kind="승인대기", title=f"승인 대기 {no}: {button_label(p.kind, p.system)}",
                   body=json.dumps({"approval_no": no, "kind": p.kind, "system": p.system}, ensure_ascii=False),
                   conversation_seq=p.conversation_seq, agent_cd=p.agent_cd, from_emp_no=u.emp_no, created_at=now))
    _hub_turn(s, r, f"요청 {no}({button_label(p.kind, p.system)})을 만들었습니다. IT 운영 담당의 승인을 기다립니다.")
    return r, True


def _hub_turn(s: Session, r: ApRequest, text: str) -> None:
    from ..ag import services as ag
    from ..ag.models import AgConversation

    conv = s.get(AgConversation, r.conversation_seq)
    if conv is not None:
        ag.add_turn(s, conv, "허브", text)


# ---------------------------------------------------------------- 승인·반려·취소 (5.2절 4~6)


def get_request(s: Session, approval_no: str) -> ApRequest:
    r = s.scalars(select(ApRequest).where(ApRequest.approval_no == approval_no)).first()
    if r is None:
        raise NotFound("승인 건이 없습니다.")
    return r


def state_of(r: ApRequest) -> str:
    return code_name(r.state) or ""


def kind_of(r: ApRequest) -> str:
    return code_name(r.kind) or ""


def _expire_if_due(s: Session, r: ApRequest) -> bool:
    if state_of(r) == ST_REQUESTED and clock.now() >= r.expires_at:
        r.state = st(ST_EXPIRED, s)
        r.decided_at = clock.now()
        return True
    return False


def _approver_ok(r: ApRequest, approver: SyUser) -> None:
    if not approver.emp_no:
        raise Forbidden("사번이 있는 IT-OPS 사용자만 승인할 수 있습니다.", code="approver_not_allowed")
    if approver.user_seq == r.requester_user_seq or approver.emp_no == r.target_emp_no:
        raise Forbidden("요청자 본인은 승인·반려할 수 없습니다.", code="self_approval")


def _pending(s: Session, r: ApRequest) -> None:
    if _expire_if_due(s, r):
        raise Conflict("승인 대기 시간이 지나 만료되었습니다.", code="expired", expired=True)
    if state_of(r) != ST_REQUESTED:
        raise Conflict(f"이미 처리된 건입니다({state_of(r)}).", code="not_pending", state=state_of(r))


def start_approval(s: Session, r: ApRequest, approver: SyUser, *, secret: str) -> dict:
    """승인 버튼마다 2단계 인증을 다시 한다(5.2절 5). 이 건에 묶인 인증번호를 승인자 메일로 보낸다."""
    _approver_ok(r, approver)
    _pending(s, r)
    ch = _send_code(s, approver, purpose=PURPOSE_APPROVE, ref_key=f"ap:{r.approval_no}", secret=secret,
                    subject=f"[AI 허브] 승인 {r.approval_no} 인증번호",
                    lead=f"승인 {r.approval_no}({button_label(kind_of(r), r.system)})을 승인하려면 아래 인증번호를 넣으십시오.")
    return {"sent_to": ch.sent_to, "expires_at": ch.expires_at.isoformat(timespec="seconds")}


def verify_approval_code(s: Session, r: ApRequest, approver: SyUser, digits: str, *, secret: str):
    _approver_ok(r, approver)
    _pending(s, r)
    return _check_code(s, approver.user_seq, purpose=PURPOSE_APPROVE, ref_key=f"ap:{r.approval_no}", digits=digits,
                       secret=secret).used_at


def approve(s: Session, r: ApRequest, approver: SyUser, *, mfa_at, note: str | None) -> str:
    """인증번호가 맞은 뒤: 승인 직전에 대상 계정 상태를 다시 본다(5.2절 6). 조치할 상태면 `승인`, 이미 풀렸으면 `취소`(이미 해결).
    돌려주는 값은 새 상태 이름. 실행은 승인 실행기가 한다(서버는 실행 계정을 쓰지 못한다)."""
    _approver_ok(r, approver)
    _pending(s, r)
    acct = check_account(s, r.system, r.target_emp_no)
    r.approve_check = json.dumps(acct.evidence(), ensure_ascii=False, default=str)
    r.approver_user_seq, r.approver_emp_no, r.approver_mfa_at = approver.user_seq, approver.emp_no, mfa_at
    r.decided_at = clock.now()
    r.decision_note = (note or None) and note[:300]
    ok, _ = actionable(kind_of(r), acct.status)
    if not acct.data.get("exists") or not ok:
        r.state = st(ST_CANCELED, s)
        r.cancel_reason = "이미 해결" if kind_of(r) == KIND_UNLOCK and acct.status == "사용" else f"상태 변경({acct.status})"
        return ST_CANCELED
    r.state = st(ST_APPROVED, s)
    return ST_APPROVED


def reject(s: Session, r: ApRequest, approver: SyUser, note: str | None) -> None:
    _approver_ok(r, approver)
    _pending(s, r)
    r.state = st(ST_REJECTED, s)
    r.approver_user_seq, r.approver_emp_no = approver.user_seq, approver.emp_no
    r.decided_at = clock.now()
    r.decision_note = (note or None) and note[:300]


def cancel(s: Session, r: ApRequest, u: SyUser) -> None:
    if r.requester_user_seq != u.user_seq:
        raise NotFound("승인 건이 없습니다.")
    _pending(s, r)
    r.state = st(ST_CANCELED, s)
    r.cancel_reason = "요청자 취소"
    r.decided_at = clock.now()


# ---------------------------------------------------------------- 보기


def _json(v: str | None) -> Any:
    try:
        return json.loads(v) if v else None
    except ValueError:
        return None


def iso(v) -> str | None:
    return v.isoformat(timespec="seconds") if v else None


def request_json(s: Session, r: ApRequest, *, full: bool = False) -> dict:
    out = {"approval_no": r.approval_no, "kind": kind_of(r), "system": r.system, "system_label": label(r.system),
           "state": state_of(r), "requested_at": iso(r.requested_at), "expires_at": iso(r.expires_at),
           "decided_at": iso(r.decided_at), "cancel_reason": r.cancel_reason, "exec_at": iso(r.exec_at),
           "exec_code": r.exec_code, "conversation_id": r.conversation_seq}
    if full:
        req = s.get(SyEmp, r.requester_emp_no)
        out.update({
            "target_emp_no": r.target_emp_no, "requester_emp_no": r.requester_emp_no,
            "requester_name": req.emp_name if req else None, "requester_dept": req.dept_name if req else None,
            "agent_cd": r.agent_cd, "mfa_confirmed_at": iso(r.mfa_confirmed_at),
            "evidence": _json(r.evidence), "employment": r.employment,
            # 에이전트 의견은 근거와 따로 보인다(참고용, 5.2절 5)
            "agent_note": {"text": r.agent_note, "template_id": r.agent_template},
            "approver_emp_no": r.approver_emp_no, "approver_mfa_at": iso(r.approver_mfa_at),
            "decision_note": r.decision_note, "approve_check": _json(r.approve_check),
            "exec_started_at": iso(r.exec_started_at), "exec_http_status": r.exec_http_status,
            "exec_result": _json(r.exec_result), "notified_at": iso(r.notified_at)})
    return out


# ---------------------------------------------------------------- 만료·다시 알림 (AP.EXPIRE)


def expire_and_remind(s: Session) -> tuple[list[str], list[str]]:
    """2시간 지난 대기를 만료시키고(사건 `만료`), 30분 지난 대기를 IT-OPS에게 한 번 다시 알린다. (만료 번호, 다시 알린 번호)."""
    now = clock.now()
    expired, reminded = [], []
    remind = timedelta(minutes=env_int("AP_REMIND_MIN", 30, session=s))
    for r in s.scalars(select(ApRequest).where(ApRequest.state == st(ST_REQUESTED, s)).order_by(ApRequest.ap_seq)):
        if _expire_if_due(s, r):
            expired.append(r.approval_no)
            au.record("만료", actor_kind=au.HUB, actor_id="AP.EXPIRE", on_behalf=r.target_emp_no, agent_cd=r.agent_cd,
                      target=r.approval_no, result="만료", detail={"kind": kind_of(r), "system": r.system,
                                                                   "requested_at": iso(r.requested_at)}, session=s)
        elif r.reminded_at is None and now >= r.requested_at + remind:
            r.reminded_at = now
            s.add(SyNotice(to_group_cd=IT_OPS, kind="승인대기", title=f"승인 대기 30분 넘음 {r.approval_no}: "
                                                                    f"{button_label(kind_of(r), r.system)}",
                           body=json.dumps({"approval_no": r.approval_no, "reminder": True}, ensure_ascii=False),
                           conversation_seq=r.conversation_seq, agent_cd=r.agent_cd, from_emp_no=r.requester_emp_no,
                           created_at=now))
            reminded.append(r.approval_no)
    return expired, reminded


# ---------------------------------------------------------------- 결과 알림 (AP.NOTIFY)


def result_text(r: ApRequest) -> str:
    state, kind, sysl, no = state_of(r), kind_of(r), label(r.system), r.approval_no
    res = _json(r.exec_result) or {}
    if state == ST_DONE and kind == KIND_UNLOCK:
        return f"{sysl} 계정 잠금이 풀렸습니다(승인 {no}). 다시 로그인해 보십시오."
    if state == ST_DONE:
        how = "설정 링크" if res.get("method") == "설정링크" else "임시 비밀번호"
        return f"{sysl} {how}를 등록된 메일({res.get('mailed_to') or '본인 메일'})로 보냈습니다(승인 {no})."
    if state == ST_FAILED:
        return f"{sysl} {KIND_LABEL.get(kind, '계정 조치')}를 실행하지 못했습니다(승인 {no}). IT 운영 담당이 확인합니다."
    if state == ST_REJECTED:
        return f"요청 {no}이(가) 반려되었습니다." + (f" 의견: {r.decision_note}" if r.decision_note else "")
    if state == ST_EXPIRED:
        return f"요청 {no}이(가) 승인 대기 시간(2시간)을 넘어 만료되었습니다. 필요하면 다시 요청하십시오."
    return f"요청 {no}이(가) 취소되었습니다({r.cancel_reason or '취소'})."


def notify_pending(s: Session) -> int:
    """끝난 건의 결과를 세 곳으로 알린다(01 5.3절): 요청자 화면 알림(`sy_notice`)·메일, 그리고 에이전트 `/event`.
    대화에도 허브 턴으로 남긴다. 실행 실패는 IT-OPS에게도 알린다. 알림은 한 번(`notified_at`)."""
    from ..ag import services as ag
    from ..ag.models import AgAgent

    done = [st(x, s) for x in FINAL_STATES]
    n = 0
    events: list[tuple[str, dict]] = []
    for r in list(s.scalars(select(ApRequest).where(ApRequest.state.in_(done), ApRequest.notified_at.is_(None))
                            .order_by(ApRequest.ap_seq).limit(50))):
        now = clock.now()
        text = result_text(r)
        state = state_of(r)
        s.add(SyNotice(to_user_seq=r.requester_user_seq, kind="승인결과", title=f"{r.approval_no} {state}",
                       body=json.dumps({"approval_no": r.approval_no, "state": state, "text": text}, ensure_ascii=False),
                       conversation_seq=r.conversation_seq, agent_cd=r.agent_cd, created_at=now))
        if state == ST_FAILED:
            s.add(SyNotice(to_group_cd=IT_OPS, kind="실행실패", title=f"실행 실패 {r.approval_no}: {r.exec_code or ''}",
                           body=json.dumps({"approval_no": r.approval_no, "exec_code": r.exec_code}, ensure_ascii=False),
                           conversation_seq=r.conversation_seq, agent_cd=r.agent_cd, created_at=now))
        u = s.get(SyUser, r.requester_user_seq)
        to = user_email(s, u) if u else None
        if to:
            mail.send(to, f"[AI 허브] 요청 {r.approval_no} {state}", text)
        _hub_turn(s, r, text)
        r.notified_at = now
        s.flush()
        # confirmation.resolved에 해당하는 통지. 사번·메일 주소는 싣지 않는다(에이전트는 사번을 받지 않는다)
        events.append((r.agent_cd, {"event": "approval.resolved", "conversation_id": r.conversation_seq,
                                    "approval_no": r.approval_no, "kind": kind_of(r), "system": r.system, "state": state,
                                    "result_code": r.exec_code}))
        n += 1
    if events:
        s.commit()  # 알림 표시를 먼저 남긴 뒤 보낸다(보내는 동안 쓰기 잠금을 쥐지 않는다. 전달 실패는 다시 보내지 않는다)
    for agent_cd, payload in events:
        a = s.scalars(select(AgAgent).where(AgAgent.agent_cd == agent_cd)).first()
        if a is not None and a.call_url and a.sign_key_enc:
            ag.deliver(a, "/event", payload)
    return n


def open_count(s: Session) -> int:
    return int(s.scalar(select(func.count()).select_from(ApRequest).where(ApRequest.state == st(ST_REQUESTED, s))) or 0)


def button_for(s: Session, turn_seq: int, proposal_json: str | None, emp_no: str) -> dict | None:
    """대화 화면의 확인 버튼(허브가 그린다). 그 제안으로 만든 건이나 같은 대상·종류의 열린 건이 있으면 함께 싣는다."""
    if not proposal_json:
        return None
    try:
        p = json.loads(proposal_json)
        kind, system = p["kind"], p["system"]
    except (ValueError, KeyError, TypeError):
        return None
    r = s.scalars(select(ApRequest).where(ApRequest.turn_seq == turn_seq).order_by(ApRequest.ap_seq.desc())).first()
    if r is None:
        r = find_open(s, emp_no, system, kind)
    return {"label": button_label(kind, system), "kind": kind, "system": system, "turn_id": turn_seq,
            "request": None if r is None else {"approval_no": r.approval_no, "state": state_of(r)}}
