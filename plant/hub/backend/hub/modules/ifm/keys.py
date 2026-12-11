"""연동 인증키 설치(`hub ifkey issue|input`)와 실행 계정 키 분리 (AI 01 5.3절, 02 1절).

공용 `integration/accounts.py`의 `cipher()`는 시스템당 암호화 키 하나(`HUB_ENC_KEY`)라서, 실행 계정(`hubx-to-*`, `key_wrap = 실행`)의
키 저장과 꺼내기는 여기서 따로 한다. 실행 키를 묶는 `HUB_EXEC_ENC_KEY`는 승인 실행기 프로세스와 이 설치 명령만 받는다.
허브 서버는 이 키를 갖지 않으므로, 도구 경로·게이트웨이 코드에 결함이 있어도 실행 계정 키를 풀 수 없다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Conflict, Invalid
from plant_common.integration import accounts
from plant_common.integration.signing import derive_sign_key, key_hash, key_hint
from plant_common.security import Cipher

from .models import IfAccount

WRAP_EXEC = "실행"


def find(s: Session, account_id: str) -> IfAccount:
    a = s.scalars(select(IfAccount).where(IfAccount.account_id == account_id)).first()
    if a is None:
        raise LookupError(f"연동 계정 '{account_id}'이(가) 없습니다.")
    return a


def check_url(base_url: str | None) -> str | None:
    if base_url is None:
        return None
    url = base_url.strip()
    if not url.lower().startswith(("http://", "https://")):
        raise Invalid("상대주소는 http:// 또는 https://로 시작해야 합니다.")
    return url


def ifkey_issue(s: Session, account_id: str) -> tuple[str, str]:
    """받음 계정의 인증키를 발급한다(있으면 겹침 0으로 재발급). (키 원문, 안내 문장)."""
    a = find(s, account_id)
    if code_name(a.direction) != "받음":
        raise Conflict(f"'{account_id}'은(는) 받음 계정이 아닙니다. 보냄 계정은 `ifkey input`을 쓰십시오.")
    reissue = bool(a.key_enc)
    raw = accounts.issue_key(a, overlap_min=0, by_user=None)
    s.flush()
    return raw, f"{a.account_id}: 인증키를 {'재발급' if reissue else '발급'}했습니다(끝 4자리 {a.key_hint})."


def store_exec_key(a: IfAccount, raw: str, exec_key: str) -> None:
    if not raw or len(raw) < 16:
        raise Invalid("인증키가 너무 짧습니다.")
    a.key_hash = key_hash(raw)
    a.key_enc = Cipher(exec_key).encrypt(derive_sign_key(raw))
    a.key_hint = key_hint(raw)
    a.issued_by = None
    a.issued_at = clock.now()


def exec_sign_key(a: IfAccount, exec_key: str) -> bytes:
    """실행 계정의 서명 키를 푼다. 승인 실행기(순서 5)만 부른다."""
    if a.key_wrap != WRAP_EXEC or not a.key_enc:
        raise Conflict("실행 계정이 아니거나 키가 없습니다.")
    return Cipher(exec_key).decrypt(a.key_enc)


def ifkey_input(s: Session, account_id: str, raw: str, base_url: str | None = None, *,
                exec_key: str | None = None) -> str:
    """보냄 계정에 상대가 발급한 키를 넣는다. 실행 계정이면 `exec_key`(HUB_EXEC_ENC_KEY)로 묶는다."""
    a = find(s, account_id)
    if code_name(a.direction) != "보냄":
        raise Conflict(f"'{account_id}'은(는) 보냄 계정이 아닙니다. 받음 계정은 `ifkey issue`를 쓰십시오.")
    url = check_url(base_url)
    changed = not (a.key_hash and a.key_hash == key_hash(raw))
    if changed:
        if a.key_wrap == WRAP_EXEC:
            if not exec_key:
                raise Conflict("실행 계정의 키는 HUB_EXEC_ENC_KEY로만 묶습니다. 환경 변수를 넣고 다시 하십시오.")
            store_exec_key(a, raw, exec_key)
        else:
            accounts.input_key(a, raw, by_user=None)
    url_changed = url is not None and url != a.base_url
    if url_changed:
        a.base_url = url
    s.flush()
    out = f"{a.account_id}: " + (f"인증키를 넣었습니다(끝 4자리 {a.key_hint}, 묶음 {a.key_wrap})." if changed
                                 else "이미 넣은 키와 같습니다. 바꾸지 않았습니다.")
    return out + (f" 상대주소를 {a.base_url}(으)로 바꿨습니다." if url_changed else "")
