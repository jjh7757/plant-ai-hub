"""인증키 관리 (그룹웨어 01 7.14절, 5.19절, 연동 계약 6절 "인증"·"인증키 저장").

공용 `plant_common.integration.accounts`는 방향 구분 없이 `key_enc` 하나만 쓰고 키 상태·키 이력·재확인을 모른다.
그룹웨어는 받음 계정의 서명 키를 `sig_key_enc`에, 보냄 계정의 서명 키를 `key_enc`에 두므로(6.9절) 여기서 따로 만든다.

- 키 원문은 어디에도 저장하지 않는다. 저장하는 것은 SHA-256(`key_hash`), 끝 4자리(`key_hint`), 암호화한 서명 키다.
  서명 키 = HMAC-SHA256("IF-SIGN-v1", 인증키)(`signing.derive_sign_key`). 암호화 키는 DB 밖(`GW_ENC_KEY`)이다.
- 발급·재발급·입력·폐기는 `IF.KEY.MANAGE`(화면이 검사)와 조작 직전 2단계 인증 재확인(`reconfirm_*`)을 거친다.
  모든 조작은 키 이력(`if_key_history`)과 계정 변경 기록(`sy_account_change_log`)에 남고 `SY-AUTH-ADMIN` 알림 자리로 간다.
- 처리는 커밋하지 않는다(세션 규약). 부른 쪽의 트랜잭션에서 `flush`만 한다.
"""

from __future__ import annotations

import secrets
from datetime import date, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from plant_common import clock, mail
from plant_common import context as ctxmod
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound
from plant_common.integration.signing import derive_sign_key, key_hash, key_hint
from plant_common.security import Cipher, hash_mfa_code
from plant_common.system import cfg
from plant_common.web import Principal

from ..nt.mailing import SECRET_MASKS, send_secret_mail
from ..og.models import OgEmp
from ..sy.models import SyMfaChallenge, SyUser
from ..sy.services import account_log, env, env_int, login_policy, system_user
from .models import IfAccount, IfKeyHistory
from .notify import _notify

MAX_OVERLAP_MIN = 60  # 7.14절 재발급: 겹침 시간 0~60분
DEFAULT_OVERLAP_MIN = 10
MIN_INPUT_KEY_LEN = 16
LIVE = ("유효", "겹침")  # 키를 쓸 수 있는 상태


# ================================================================ 암호화·서명 키


def _cipher() -> Cipher:
    k = cfg().enc_key
    if not k:
        raise RuntimeError("연동 서명 키를 암호화할 키(GW_ENC_KEY)가 없습니다.")
    return Cipher(k)


def new_auth_key() -> str:
    """32바이트 난수의 16진수 64자(5.19절 키 보이기 창)."""
    return secrets.token_hex(32)


def is_receiving(a: IfAccount) -> bool:
    return a.direction == code("1515", "받음")


def sign_keys_for_verify(a: IfAccount, *, now=None) -> list[bytes]:
    """받음 계정의 서명 검증용 서명 키: 지금 키, 겹침 시간 안이면 옛 키도(7.14절 재발급)."""
    t = now or clock.now()
    keys: list[bytes] = []
    if a.sig_key_enc:
        keys.append(_cipher().decrypt(a.sig_key_enc))
    if a.prev_sig_key_enc and a.prev_valid_until and t <= a.prev_valid_until:
        keys.append(_cipher().decrypt(a.prev_sig_key_enc))
    return keys


def sign_key_for_send(a: IfAccount) -> bytes:
    """보냄 계정의 서명용 서명 키(`key_enc`)."""
    if not a.key_enc:
        raise RuntimeError("보냄 계정에 인증키가 없습니다.")
    return _cipher().decrypt(a.key_enc)


def unusable_reason(a: IfAccount | None, today: date | None = None) -> str | None:
    """계정을 지금 쓸 수 없는 이유(없으면 None). 사용 안 함·유효기간 밖·키 상태가 없음/폐기/만료이거나 키가 없음."""
    if a is None:
        return "연동 계정이 없습니다."
    t = today or clock.today()
    if not a.use_yn:
        return "사용하지 않는 연동 계정입니다."
    if (a.valid_from and t < a.valid_from) or (a.valid_to and t > a.valid_to):
        return "연동 계정의 유효기간이 아닙니다."
    if a.key_status not in LIVE:
        return f"연동 계정의 인증키가 쓸 수 없는 상태입니다({a.key_status})."
    if not (a.sig_key_enc if is_receiving(a) else a.key_enc):
        return "연동 계정에 인증키가 없습니다."
    return None


# ================================================================ 조작


def _need_reason(reason: str | None) -> str:
    r = (reason or "").strip()
    if not r:
        raise Invalid("사유를 입력하십시오.")
    return r[:200]


def _record(s: Session, a: IfAccount, op: str, hint: str, *, by_user: int | None, reason: str,
            overlap_min: int | None = None, work_kind: str = "수정") -> None:
    """키 이력 + 계정 변경 기록 + 보안감사 알림 자리(7.14절 "조작 통제")."""
    ctx = ctxmod.current()
    s.add(IfKeyHistory(acct_seq=a.acct_seq, op_kind=code("1530", op), key_hint=hint, op_at=clock.now(), op_by=by_user,
                       client_ip=(ctx.client_ip or "")[:45], reason=reason, overlap_min=overlap_min))
    detail = {"work": f"연동키{op}", "account_id": a.account_id, "key_hint": hint, "reason": reason}
    if overlap_min is not None:
        detail["overlap_min"] = overlap_min
    account_log(s, work_kind, a.acct_seq, detail, target_kind="연동계정", actor_user_seq=by_user)
    s.flush()
    _notify("SY-AUTH-ADMIN", op=f"연동키{op}", account_id=a.account_id, key_hint=hint, by_user=by_user, reason=reason)


def _renew_valid_to(a: IfAccount, s: Session) -> None:
    """발급·입력 때 유효종료일이 이미 지났거나 키가 없던 계정은 발급일 + `if.key_valid_days`로 맞춘다(7.14절 "유효기간")."""
    today = clock.today()
    target = today + timedelta(days=env_int("if.key_valid_days", 365, session=s))
    if a.valid_from is None or a.valid_from > today:
        a.valid_from = today
    if a.valid_to is None or a.valid_to < today:
        a.valid_to = target
    elif a.key_status in ("없음", "폐기", "만료"):
        a.valid_to = max(a.valid_to, target)


def _overlap_max(s: Session) -> int:
    return max(0, min(MAX_OVERLAP_MIN, env_int("if.key_overlap_max_min", MAX_OVERLAP_MIN, session=s)))


def issue_key(s: Session, a: IfAccount, *, by_user: int | None, reason: str) -> str:
    """받음 계정의 첫 인증키 발급. 키 원문을 돌려준다(화면이 한 번만 보여 준다)."""
    if not is_receiving(a):
        raise Conflict("인증키발급은 받음 계정만 합니다. 보냄 계정은 상대가 발급한 키를 [인증키입력]으로 넣으십시오.")
    if a.key_status in LIVE:
        raise Conflict("이미 인증키가 있습니다. 새 키로 바꾸려면 [재발급]을 쓰십시오.")
    reason = _need_reason(reason)
    raw = new_auth_key()
    _renew_valid_to(a, s)
    _store(a, raw, by_user, receiving=True)
    a.prev_key_hash = a.prev_sig_key_enc = a.prev_valid_until = None
    a.key_status = "유효"
    s.flush()
    _record(s, a, "발급", a.key_hint, by_user=by_user, reason=reason)
    return raw


def reissue_key(s: Session, a: IfAccount, *, by_user: int | None, reason: str, overlap_min: int | None = None) -> str:
    """받음 계정의 재발급: 새 키를 만들고 옛 키를 겹침 시간(0~60분, 기본 10분) 동안 함께 받는다. 0이면 옛 키를 바로 버린다."""
    if not is_receiving(a):
        raise Conflict("재발급은 받음 계정만 합니다.")
    if a.key_status not in LIVE:
        raise Conflict("쓸 수 있는 인증키가 없습니다. [인증키발급]을 쓰십시오.")
    reason = _need_reason(reason)
    ov = DEFAULT_OVERLAP_MIN if overlap_min is None else int(overlap_min)
    top = _overlap_max(s)
    if not 0 <= ov <= top:
        raise Invalid(f"겹침 시간은 0~{top}분입니다.")
    raw = new_auth_key()
    if ov > 0:
        a.prev_key_hash, a.prev_sig_key_enc = a.key_hash, a.sig_key_enc
        a.prev_valid_until = clock.now() + timedelta(minutes=ov)
        a.key_status = "겹침"
    else:
        a.prev_key_hash = a.prev_sig_key_enc = a.prev_valid_until = None
        a.key_status = "유효"
    _store(a, raw, by_user, receiving=True)
    s.flush()
    _record(s, a, "재발급", a.key_hint, by_user=by_user, reason=reason, overlap_min=ov)
    return raw


def input_key(s: Session, a: IfAccount, raw: str, *, by_user: int | None, reason: str) -> bool:
    """보냄 계정: 상대(ERP)가 발급한 키를 넣는다. 이미 넣은 키와 같으면 False(바꾸지 않음)."""
    if is_receiving(a):
        raise Conflict("인증키입력은 보냄 계정만 합니다. 받음 계정은 [인증키발급]으로 키를 만드십시오.")
    raw = (raw or "").strip()
    if len(raw) < MIN_INPUT_KEY_LEN:
        raise Invalid(f"인증키가 너무 짧습니다({MIN_INPUT_KEY_LEN}자 이상).")
    reason = _need_reason(reason)
    if a.key_status in LIVE and a.key_hash == key_hash(raw):
        return False
    _renew_valid_to(a, s)
    _store(a, raw, by_user, receiving=False)
    a.key_status = "유효"
    s.flush()
    _record(s, a, "입력", a.key_hint, by_user=by_user, reason=reason)
    return True


def _clear_secrets(a: IfAccount) -> None:
    a.key_hash = a.sig_key_enc = a.key_enc = a.key_hint = None
    a.prev_key_hash = a.prev_sig_key_enc = a.prev_valid_until = None


def revoke_key(s: Session, a: IfAccount, *, by_user: int | None, reason: str) -> None:
    """바로 무효. 받는 호출은 401, 보내는 건은 `실패`로 멈춘다(7.14절 "폐기")."""
    if a.key_status not in LIVE:
        raise Conflict("폐기할 인증키가 없습니다.")
    reason = _need_reason(reason)
    hint = a.key_hint or "----"
    _clear_secrets(a)
    a.key_status = "폐기"
    s.flush()
    _record(s, a, "폐기", hint, by_user=by_user, reason=reason, work_kind="수정")


def expire_key(s: Session, a: IfAccount) -> None:
    """유효종료일이 지난 키를 `만료`로(폐기와 같다). `IF.KEY.CHECK`가 부른다. 이력의 한 사람은 SYSTEM 계정."""
    hint = a.key_hint or "----"
    _clear_secrets(a)
    a.key_status = "만료"
    s.flush()
    _record(s, a, "만료", hint, by_user=system_user("SYSTEM", session=s), reason="유효종료일이 지났습니다.")


def _store(a: IfAccount, raw: str, by_user: int | None, *, receiving: bool) -> None:
    enc = _cipher().encrypt(derive_sign_key(raw))
    a.key_hash = key_hash(raw)
    a.key_hint = key_hint(raw)
    if receiving:
        a.sig_key_enc = enc  # 받음: 검증용
        a.key_enc = None
    else:
        a.key_enc = enc  # 보냄: 서명용
        a.sig_key_enc = None
    a.issued_by = by_user
    a.issued_at = clock.now()


# ================================================================ 점검 (IF.KEY.CHECK, 7.14절)


def check_keys(s: Session) -> dict:
    """겹침이 끝난 옛 키 지우기, 유효종료일이 지난 키 만료, 만료 예고 대상. 건수를 돌려준다."""
    today, now = clock.today(), clock.now()
    warn_days = env_int("if.key_expire_warn_days", 30, session=s)
    out = {"overlap_cleared": 0, "expired": 0, "warned": 0}
    for a in s.scalars(select(IfAccount).where(IfAccount.key_status.in_(LIVE)).order_by(IfAccount.acct_seq)):
        if a.prev_sig_key_enc is not None and a.prev_valid_until is not None and now > a.prev_valid_until:
            a.prev_key_hash = a.prev_sig_key_enc = a.prev_valid_until = None
            if a.key_status == "겹침":
                a.key_status = "유효"
            out["overlap_cleared"] += 1
        if a.valid_to is not None and a.valid_to < today:
            expire_key(s, a)
            out["expired"] += 1
        elif a.valid_to is not None and a.valid_to <= today + timedelta(days=warn_days):
            _notify("IF-KEY-EXPIRE", account_id=a.account_id, valid_to=a.valid_to, days_left=(a.valid_to - today).days)
            out["warned"] += 1
    s.flush()
    return out


# ================================================================ 조작 직전 2단계 인증 재확인 (7.14절)
# `sy_mfa_challenge.purpose` = `재확인`. 로그인 모듈(`sy/login.py`)에 이 흐름이 없어 이 모듈 안에서 만든다.
# 인증번호는 로그인 때와 같은 정책(자리수·유효 시간·틀린 횟수)을 따르고 같은 방식(메일, 해시)으로 보낸다.


def reconfirm_send(s: Session, user: Principal) -> str:
    """재확인 인증번호를 메일로 보낸다. 받은 사람(마스킹한 주소)을 돌려준다. 메일 주소가 없는 계정은 409."""
    u = s.get(SyUser, user.user_seq)
    e = s.get(OgEmp, u.emp_seq) if u is not None and u.emp_seq else None
    to = e.email if e is not None else None
    if not to:
        raise Conflict("인증번호를 받을 메일 주소가 없는 계정입니다. 메일 주소가 있는 시스템관리자 계정으로 하십시오.")
    p = login_policy(s)
    n, minutes = int(p.mfa_code_len or 6), int(p.mfa_code_valid_min or 5)
    method = (p.mfa_methods or "").split(",")[0].strip() or code("1505", "E-mail")
    now = clock.now()
    # 앞에 보낸 재확인 번호는 못 쓰게 한다
    s.execute(update(SyMfaChallenge).where(SyMfaChallenge.user_seq == user.user_seq, SyMfaChallenge.purpose == "재확인",
                                           SyMfaChallenge.used_at.is_(None)).values(used_at=now))
    ch = SyMfaChallenge(user_seq=user.user_seq, purpose="재확인", method=method, code_hash="-",
                        sent_to=mail.mask_email(to) or "", expires_at=now + timedelta(minutes=minutes), try_count=0)
    s.add(ch)
    s.flush()
    digits = f"{secrets.randbelow(10 ** n):0{n}d}"
    ch.code_hash = hash_mfa_code(cfg().secret_key, ch.challenge_seq, digits)
    company = env("sy.company_name", "그룹웨어", session=s)
    send_secret_mail("SY-MFA-CODE", user.user_seq, to, f"[{company}] 인증키 조작 재확인 인증번호",
                     f"인증번호: {digits}\n{minutes}분 안에 입력하십시오.", secrets={digits: SECRET_MASKS["code"]}, session=s)
    return ch.sent_to


def reconfirm_verify(s: Session, user: Principal, digits: str | None) -> None:
    """받은 재확인 인증번호가 맞는지 본다. 맞으면 그 번호를 쓴 것으로 하고, 아니면 403.
    틀린 횟수는 요청이 롤백돼도 남아야 해서 별도 트랜잭션에서 올린다."""
    digits = (digits or "").strip()
    ch = s.scalars(select(SyMfaChallenge).where(SyMfaChallenge.user_seq == user.user_seq,
                                                SyMfaChallenge.purpose == "재확인", SyMfaChallenge.used_at.is_(None))
                   .order_by(SyMfaChallenge.challenge_seq.desc())).first()
    if ch is None:
        raise Forbidden("2단계 인증번호를 먼저 받으십시오.", code="reconfirm_required")
    now = clock.now()
    limit = int(login_policy(s).mfa_fail_limit or 5)
    if now > ch.expires_at or ch.try_count >= limit:
        raise Forbidden("인증번호가 만료되었습니다. 다시 받으십시오.", code="reconfirm_required")
    if ch.code_hash != hash_mfa_code(cfg().secret_key, ch.challenge_seq, digits):
        seq = ch.challenge_seq
        with cfg().database.session() as s2:
            c2 = s2.get(SyMfaChallenge, seq)
            c2.try_count += 1
            if c2.try_count >= limit:
                c2.used_at = now  # 그 번호는 무효
        raise Forbidden("인증번호가 맞지 않습니다.", code="reconfirm_failed")
    ch.used_at = now
    s.flush()


def get_account(s: Session, acct_seq: int | None) -> IfAccount:
    a = s.get(IfAccount, int(acct_seq or 0))
    if a is None:
        raise NotFound("이미 지워진 계정입니다. 다시 조회하십시오.")
    return a
