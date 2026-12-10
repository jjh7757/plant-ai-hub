"""관리 화면 01-07~01-14(사용자·권한·정책·코드·채번·환경설정)가 함께 쓰는 처리 (MES 01 5.7~5.14절).

`sy/services.py`·`sy/login.py`는 고치지 않고, 이 묶음에만 필요한 처리를 여기 둔다. 커밋하지 않는다(화면 API가 한다).

- 권한: `require_sysadmin`(8.6절 권한을 주는 화면은 `SYSADMIN`만), `ensure_sysadmin_remains`(5.8절 마지막 사람).
- 계정: `issue_temp_password`(임시 비밀번호), `deliver_temp_password`(새 계정 `SY-ACCOUNT-NEW`, 초기화 `SY-PW-RESET` 메일).
- 알림: `notify_auth_admin`(`SY-AUTH-ADMIN`). 알림이 실패하거나 받을 사람이 없으면 보내지 않고 거짓을 돌려준다(저장은 그대로).
- 환경설정: 값의 형식 검사 `normalize_env_value`, 비밀 값 암호화·저장 `set_env_secret`·`env_secret`, 선택지 등록 `register_env_choices`.
- 코드: 새 대분류 번호 검사, 다른 표가 쓰는 소분류 찾기.
- 채번: 구성정의 검사와 견본번호.
"""

from __future__ import annotations

import logging
import re
import secrets
import smtplib
import string
from decimal import Decimal, InvalidOperation
from email.message import EmailMessage
from typing import Any

from sqlalchemy import CHAR, func, select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.audit import log_change
from plant_common.codes import code_name, codes_of
from plant_common.errors import Conflict, Forbidden, Invalid
from plant_common.screen import ScreenContext
from plant_common.security import Cipher
from plant_common.system import cfg
from plant_common.web import Principal

from ...db import Base
from ..md.models import MdPlant, MdWorker
from .login import set_password
from .models import SyEnv, SyExtKeyRule, SyExtKeySeq, SyUser, SyUserGroup, SyUserGroupMember
from .services import (
    GROUP_AUDIT, GROUP_SYSADMIN, _render, effective_groups, group_members, is_super, login_policy,
)

log = logging.getLogger("mes.sy.admin")

SPECIALS = "!@#$%^&*()-_=+"


# ================================================================ 권한 (8.6절, 5.8절)


def require_sysadmin(ctx: ScreenContext, what: str = "사용자·권한을 바꾸는 화면") -> None:
    """8.6절: 권한을 주는 화면(01-07~01-10)은 `SYSADMIN`만 연다. 화면 권한 seed가 막아 두지만 서버가 한 번 더 거절한다
    (예외 권한을 잘못 줘도 `SYSADMIN`이 아니면 열리지 않는다). 설치 관리자(`mesadmin`)는 통과한다."""
    user = ctx.user
    if is_super(user):
        return
    if any(g.group_cd == GROUP_SYSADMIN for g in effective_groups(user.emp_seq, session=ctx.session)):
        return
    raise Forbidden(f"{what}은(는) 시스템관리자(SYSADMIN)만 쓸 수 있습니다.")


def group_by_cd(s: Session, group_cd: str) -> SyUserGroup | None:
    return s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == group_cd)).first()


def is_notify_group(g: SyUserGroup) -> bool:
    """구성원·권한 변경이 `SY-AUTH-ADMIN`을 일으키는 시스템 그룹(`SYSADMIN`, `AUDIT`)."""
    return g.group_cd in (GROUP_SYSADMIN, GROUP_AUDIT)


def ensure_sysadmin_remains(s: Session, worker_seq: int, ctx_user: Principal | None = None) -> None:
    """5.8절: 자기 자신을 `SYSADMIN`에서 뺄 수 없고, `SYSADMIN`의 마지막 사람을 뺄 수 없다."""
    g = group_by_cd(s, GROUP_SYSADMIN)
    if g is None or s.get(SyUserGroupMember, (g.group_seq, worker_seq)) is None:
        return
    if ctx_user is not None and ctx_user.emp_seq == worker_seq:
        raise Conflict("자기 자신을 시스템관리자(SYSADMIN) 그룹에서 뺄 수 없습니다.")
    n = s.scalar(select(func.count()).select_from(SyUserGroupMember).where(SyUserGroupMember.group_seq == g.group_seq))
    if int(n or 0) <= 1:
        raise Conflict("시스템관리자(SYSADMIN) 그룹의 마지막 구성원은 뺄 수 없습니다.")


# ================================================================ 알림 (7.12절)


def nt_put_fn():
    """알림 엔진의 `nt_put`(지연 import). 테스트는 이 함수를 바꿔 끼워 알림 실패를 흉내 낸다."""
    from ..nt.services import nt_put

    return nt_put


def _safe_put(s: Session, rule_cd: str, recipients: list, params: dict, dedup_key: str) -> bool:
    """알림을 넣는다. 실패해도 예외를 올리지 않고(저장은 그대로) 거짓을 돌려준다. 세이브포인트로 감싸 업무 변경을 지킨다."""
    try:
        fn = nt_put_fn()
        with s.begin_nested():
            fn(rule_cd, recipients, {}, params, dedup_key)
    except Exception as e:  # noqa: BLE001 - 알림 실패가 업무 저장을 막지 않는다(5.7·5.8·5.10절)
        log.warning("알림 %s을(를) 보내지 못했습니다: %s", rule_cd, e)
        return False
    return True


def notify_auth_admin(s: Session, params: dict, dedup_key: str) -> bool:
    """`SY-AUTH-ADMIN`: `SYSADMIN`·`AUDIT` 구성원과 통제기술 상한의 변경을 보안감사(`AUDIT`) 그룹에 알린다(5.8·5.10·8.6절).
    알림이 실패하거나 받을 사람이 없으면 False. 호출한 화면은 이 결과와 상관없이 변경 기록(권한 변경 기록)을 남긴다."""
    recipients = [("U", u) for u in group_members(GROUP_AUDIT, session=s)]
    if not recipients:
        return False
    return _safe_put(s, "SY-AUTH-ADMIN", recipients, params, dedup_key)


# ================================================================ 계정 (5.7절)


def _random_password(length: int) -> str:
    pools = [string.ascii_lowercase, string.ascii_uppercase, string.digits, SPECIALS]
    chars = [secrets.choice(p) for p in pools]
    allc = "".join(pools)
    chars += [secrets.choice(allc) for _ in range(length - len(chars))]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def issue_temp_password(s: Session, u: SyUser) -> str:
    """정책을 만족하는 임시 비밀번호를 만들어 `set_password(temp=True)`로 건다. 평문을 돌려준다(원문은 저장·기록하지 않는다).
    `set_password`가 계정 변경 기록 `비밀번호변경`(유형만, 비밀번호 없이)을 남긴다."""
    p = login_policy(s)
    length = min(max(int(p.pw_min_len or 9) + 3, 12), 40)
    for _ in range(30):
        raw = _random_password(length)
        if not set_password(s, u, raw, temp=True):
            return raw
    raise Conflict("임시 비밀번호를 만들지 못했습니다. 비밀번호 정책(01-11)을 확인하십시오.")


def deliver_temp_password(s: Session, u: SyUser, raw: str, email: str | None, rule_cd: str = "SY-ACCOUNT-NEW") -> bool:
    """이메일이 있으면 `rule_cd` 메일로 보낸다. 새 계정은 `SY-ACCOUNT-NEW`(5.7절), 로그인정보 초기화는 `SY-PW-RESET`(7.12절).
    이메일이 없거나 알림이 실패하면 False(그때는 화면이 한 번 보여 주는 임시 비밀번호를 쓴다)."""
    if not email:
        return False
    return _safe_put(s, rule_cd, [("U", u.user_seq)], {"user_id": u.user_id, "temp_password": raw},
                     f"{rule_cd}:{u.user_seq}:{clock.now().isoformat()}")


def is_retired(w: MdWorker | None) -> bool:
    return w is not None and code_name(w.work_status) == "퇴직"


def default_user_status(w: MdWorker) -> str:
    """4.5절: 생성 → 영구사용(외부직원·기간제는 기간사용)."""
    if code_name(w.emp_kind) == "외부사원" or code_name(w.employ_type) == "기간제":
        return "기간사용"
    return "영구사용"


def user_names(s: Session, seqs: set[int | None]) -> dict[int, str]:
    """`user_seq` → 표시 이름(작업자 성명, 없으면 사용자ID). `최종작업자` 칸용."""
    ids = {x for x in seqs if x is not None}
    if not ids:
        return {}
    q = (select(SyUser.user_seq, SyUser.user_id, MdWorker.worker_name)
         .join(MdWorker, MdWorker.worker_seq == SyUser.worker_seq, isouter=True).where(SyUser.user_seq.in_(ids)))
    return {seq: (nm or uid) for seq, uid, nm in s.execute(q)}


def worker_label(w: MdWorker | None) -> str:
    return f"{w.worker_name}({w.emp_no})" if w else "(없음)"


# ================================================================ 환경설정 (5.14절)

# 코드가 읽는 키의 값 범위(5.11절 머리 [POP]과 5.14절이 같은 값을 다룬다). 설계서가 범위를 적지 않아 구현이 정했다(12절)
ENV_RANGES: dict[str, tuple[int, int]] = {"pop.pin_len": (4, 10), "pop.idle_logout_min": (1, 120)}
ENV_CHOICES: dict[str, tuple[str, ...]] = {"if.body_log_mode": ("요약", "전체")}
SECRET_MASK = "●●●●●●●●"
SECRET_PREFIX = "enc:"
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def register_env_choices(env_key: str, choices) -> None:
    """text 환경설정 항목의 선택지를 등록한다(선택 칸으로 그려지고, 저장 때 선택지 밖의 값을 거절한다).
    02~06이 자기 항목에 쓴다. 같은 키를 다시 등록하면 뒤의 값으로 바뀐다."""
    if isinstance(choices, str) or not choices:
        raise ValueError("선택지는 비어 있지 않은 목록이어야 합니다.")
    ENV_CHOICES[env_key] = tuple(str(c) for c in choices)


def env_cell(s: Session, e: SyEnv) -> tuple[str, list[dict] | None]:
    """환경설정값 칸의 입력 종류와 선택지(화면 정의 규격 2.6절 `type_from`·`options_from`)."""
    t = e.value_type
    if t == "check":
        return "check", None
    if t == "code":
        cur = (e.env_value or "").strip()
        if len(cur) == 7 and cur.isdigit():
            return "select", [{"value": c["code"], "label": c["name"]} for c in codes_of(cur[:4], session=s, only_used=True)]
        return "text", None
    if t == "text" and e.env_key in ENV_CHOICES:
        return "select", [{"value": c, "label": c} for c in ENV_CHOICES[e.env_key]]
    return "text", None  # number·time·secret·text: 값의 검사는 저장 때 normalize_env_value가 한다


def normalize_env_value(e: SyEnv, raw: Any) -> str:
    """환경설정 값을 그 항목의 형식(`value_type`)에 맞춰 저장 문자열로 바꾼다. 어긋나면 ValueError(한국어 문장).
    `secret`은 여기서 다루지 않는다(`set_env_secret`)."""
    t = e.value_type
    s = "" if raw is None else str(raw).strip()
    if t == "check":
        low = s.lower()
        if raw is True or low in ("1", "true", "y", "yes"):
            return "1"
        if raw is False or low in ("0", "false", "n", "no", ""):
            return "0"
        raise ValueError("체크 항목은 선택·해제로 넣습니다.")
    if t == "number":
        if not s:
            raise ValueError("값을 넣으십시오.")
        try:
            d = Decimal(s.replace(",", ""))
        except InvalidOperation:
            raise ValueError("숫자를 넣으십시오.") from None
        if not d.is_finite() or d < 0:
            raise ValueError("0 이상의 숫자를 넣으십시오.")
        out = str(int(d)) if d == d.to_integral_value() else format(d.normalize(), "f")
        rng = ENV_RANGES.get(e.env_key)
        if rng and (d != d.to_integral_value() or not rng[0] <= d <= rng[1]):
            raise ValueError(f"{rng[0]}~{rng[1]}의 정수를 넣으십시오.")
        return out
    if t == "code":
        if len(s) != 7 or not s.isdigit() or code_name(s) is None:
            raise ValueError("없는 코드값입니다.")
        cur = (e.env_value or "").strip()
        if len(cur) == 7 and cur.isdigit() and not s.startswith(cur[:4]):
            raise ValueError(f"이 항목은 대분류 {cur[:4]}의 코드만 넣을 수 있습니다.")
        return s
    if t == "time":
        if not _TIME.match(s):
            raise ValueError("시각은 HH:MM 형식입니다.")
        return s
    if t == "secret":
        raise ValueError("비밀 값은 새로 넣을 때만 바꿉니다.")
    if len(s) > 500:
        raise ValueError("500자까지 넣을 수 있습니다.")
    choices = ENV_CHOICES.get(e.env_key)
    if choices and s not in choices:
        raise ValueError("선택지는 " + " / ".join(choices) + "입니다.")
    return s


def _cipher() -> Cipher:
    key = cfg().enc_key
    if not key:
        raise Conflict("암호화 키가 설정되어 있지 않아 비밀 값을 저장할 수 없습니다(MES_ENC_KEY).")
    return Cipher(key)


def encrypt_secret(raw: str) -> str:
    return SECRET_PREFIX + _cipher().encrypt(raw.encode("utf-8")).decode("ascii")


def decrypt_secret(stored: str | None) -> str | None:
    """저장된 비밀 값을 푼다(SMTP 비밀번호를 읽는 쪽이 쓴다). 비었으면 None."""
    if not stored:
        return None
    if not stored.startswith(SECRET_PREFIX):
        return stored
    return _cipher().decrypt(stored[len(SECRET_PREFIX):].encode("ascii")).decode("utf-8")


def env_secret(key: str, *, session: Session | None = None) -> str | None:
    """비밀 환경설정(`value_type = secret`)의 원문. 02~06·알림 엔진이 쓴다. 조회 화면·기록에는 내보내지 않는다."""
    from plant_common.settings import env_value

    return decrypt_secret(env_value(key, None, session=session))


def secret_is_set(e: SyEnv) -> bool:
    return bool((e.env_value or "").strip())


def set_env_secret(s: Session, e: SyEnv, raw: str) -> None:
    """비밀 값을 암호화해 저장한다. 공용 변경 이력 장치는 칸 값을 그대로 남기므로, ORM 변경이 아니라 UPDATE 문으로 바꿔
    그 장치가 보지 못하게 하고 데이터 변경 기록에는 "변경됨"만 직접 남긴다(5.14절, 7.15절)."""
    ctx = ctxmod.current()
    s.flush()
    s.execute(update(SyEnv).where(SyEnv.env_seq == e.env_seq)
              .values(env_value=encrypt_secret(raw), updated_at=clock.now(), updated_by=ctx.user_seq)
              .execution_options(synchronize_session=False))
    s.expire(e, ["env_value", "updated_at", "updated_by"])
    log_change("sy_env", e.env_seq, "수정", {"env_value": ["(비밀)", "(변경됨)"]}, session=s)


def send_smtp_test(s: Session, to: str) -> str:
    """[SMTP 시험]: 저장된 SMTP 설정으로 `to`에게 시험 메일을 보낸다(5.14절). 설정이 모자라면 Invalid, 보내지 못하면 Conflict.
    `nt.smtp_host`는 `서버` 또는 `서버:포트`다. 비밀번호는 응답·오류 문구에 싣지 않는다."""
    from plant_common.settings import env_value

    host = (env_value("nt.smtp_host", "", session=s) or "").strip()
    sender = (env_value("nt.mail_from", "", session=s) or "").strip()
    user = (env_value("nt.smtp_user", "", session=s) or "").strip()
    password = env_secret("nt.smtp_password", session=s)
    if not host or not sender:
        raise Invalid("SMTP 서버(nt.smtp_host)와 보내는 주소(nt.mail_from)를 먼저 저장하십시오.")
    name, _, port = host.partition(":")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, to, "[MES] SMTP 시험 메일"
    msg.set_content("환경설정(01-14)의 [SMTP 시험]으로 보낸 메일입니다. 이 메일이 보이면 설정이 맞습니다.")
    try:
        with smtplib.SMTP(name, int(port) if port else 25, timeout=10) as smtp:
            if user:
                smtp.login(user, password or "")
            smtp.send_message(msg)
    except (OSError, smtplib.SMTPException, ValueError) as ex:
        raise Conflict(f"시험 메일을 보내지 못했습니다: {type(ex).__name__}") from None
    return f"{to}로 시험 메일을 보냈습니다."


# ================================================================ 코드 (5.12절, 3.1절)

# MES 대분류 번호: 첫 자리 = 문서 번호(1~6), 둘째 자리 = 5, 끝 두 자리 = 순번(01~99)
_MES_MAJOR = re.compile(r"^[1-6]5(0[1-9]|[1-9]\d)$")
OWNER_DOCS = [("01", "01 기본관리"), ("02", "02 작업지시"), ("03", "03 POP실적과자재"), ("04", "04 용접관리"),
              ("05", "05 검사와부적합"), ("06", "06 추적과데이터북")]


def check_new_major_cd(cd: str | None, owner_doc: str | None) -> str | None:
    """새 MES 대분류 번호의 오류 문구(없으면 None). 3.1절: 첫 자리 = 담당 문서, 둘째 자리 5."""
    if not cd or not _MES_MAJOR.match(cd):
        return "MES 대분류코드는 문서 번호(1~6) + 5 + 두 자리 순번(01~99)입니다. 예: 1501, 3512"
    if owner_doc != f"0{cd[0]}":
        return f"대분류코드 {cd}의 첫 자리 {cd[0]}에 맞는 담당 문서는 0{cd[0]}입니다."
    return None


def minor_in_use(s: Session, code_cd: str) -> str | None:
    """코드값(`char(7)`) 칸 가운데 이 소분류를 쓰는 테이블 이름. 코드 표 자신은 뺀다(5.12절: 쓰는 소분류는 지우지 않고 끈다).
    코드값을 담는 환경설정(`value_type = code`)도 센다."""
    for t in Base.metadata.sorted_tables:
        if t.name in ("sy_code", "sy_code_major"):
            continue
        for c in t.columns:
            if isinstance(c.type, CHAR) and c.type.length == 7:
                if s.scalar(select(func.count()).select_from(t).where(c == code_cd)):
                    return t.name
    if s.scalar(select(func.count()).select_from(SyEnv).where(SyEnv.value_type == "code", SyEnv.env_value == code_cd)):
        return "sy_env"
    return None


# ================================================================ 채번 (5.13절, 7.7절)

_TOKEN = re.compile(r"\((A|B|C|P)\)")
_LITERAL_OK = re.compile(r"^[A-Za-z0-9\-_]*$")
DATE_KINDS = ["YYYYMMDD", "YYMMDD", "YYYY", "없음"]
_DATE_LEN = {"YYYYMMDD": 8, "YYMMDD": 6, "YYYY": 4, "없음": 0}


def rule_problems(pattern: str, date_kind: str, serial_len: int, unit_c: str | None, *, had_parent: bool) -> list[tuple[str, str]]:
    """구성정의 검사(5.13절, 7.7절). (칸, 오류 문구) 목록. 저장 때 (B)가 한 번 이하인지, (P)를 쓰는 규칙에서 (P)가 지워지지 않았는지 본다."""
    out: list[tuple[str, str]] = []
    pattern = pattern or ""
    tokens = _TOKEN.findall(pattern)
    leftovers = _TOKEN.sub("", pattern)
    if "(" in leftovers or ")" in leftovers:
        out.append(("pattern", "구성정의의 자리표시는 (A)·(B)·(C)·(P)뿐입니다."))
    elif not _LITERAL_OK.match(leftovers):
        out.append(("pattern", "구성정의의 고정 문자는 영문·숫자·-·_만 쓸 수 있습니다."))
    if len(pattern) > 50:
        out.append(("pattern", "구성정의는 50자까지입니다."))
    if tokens.count("B") > 1:
        out.append(("pattern", "일련번호 (B)는 한 번만 쓸 수 있습니다."))
    for t in "ACP":
        if tokens.count(t) > 1:
            out.append(("pattern", f"({t})는 한 번만 쓸 수 있습니다."))
    if had_parent and "P" not in tokens:
        out.append(("pattern", "이 규칙은 부모 번호 (P)를 쓰므로 구성정의에서 (P)를 지울 수 없습니다."))
    if not had_parent and "P" in tokens:
        out.append(("pattern", "이 규칙은 부모 번호 (P)를 받는 규칙이 아닙니다. (P)를 더할 수 없습니다."))
    if date_kind not in DATE_KINDS:
        out.append(("date_kind", "(A)년월일구분은 YYYYMMDD·YYMMDD·YYYY·없음 중 하나입니다."))
    elif ("A" in tokens) != (date_kind != "없음"):
        out.append(("date_kind", "구성정의에 (A)가 있으면 년월일구분을 고르고, (A)가 없으면 '없음'이어야 합니다."))
    if serial_len is None or not 0 <= int(serial_len) <= 9:
        out.append(("serial_len", "일련번호 자릿수는 0~9입니다(0은 (B) 없음)."))
    elif ("B" in tokens) != (int(serial_len) >= 1):
        out.append(("serial_len", "구성정의에 (B)가 있으면 자릿수는 1 이상, (B)가 없으면 0이어야 합니다."))
    if ("C" in tokens) != bool(unit_c):
        out.append(("unit_c", "구성정의에 (C)가 있으면 (C)단위를 '공장'으로 두고, (C)가 없으면 비웁니다."))
    elif unit_c and unit_c != "공장":
        out.append(("unit_c", "(C)단위는 '공장'만 쓸 수 있습니다."))
    # 줄기가 sy_ext_key_seq.stem(60자)에 들어가야 번호를 낼 수 있다. 가장 긴 경우로 어림한다
    worst = _TOKEN.sub(lambda m: {"A": "x" * _DATE_LEN.get(date_kind, 8), "B": "", "C": "x" * 5, "P": "x" * 40}[m.group(1)],
                       pattern)
    if len(worst) > 60:
        out.append(("pattern", "구성정의가 길어 채번 줄기가 60자를 넘을 수 있습니다."))
    return out


def max_issued_serial(s: Session, rule_seq: int) -> int:
    return int(s.scalar(select(func.max(SyExtKeySeq.last_serial)).where(SyExtKeySeq.rule_seq == rule_seq)) or 0)


def has_issued(s: Session, rule_seq: int) -> bool:
    return s.scalar(select(func.count()).select_from(SyExtKeySeq).where(SyExtKeySeq.rule_seq == rule_seq)) > 0


def infer_parent(pattern: str, sample: str | None) -> str:
    """저장된 견본번호에서 (P) 부분(견본 부모값)을 되찾는다. 못 찾으면 `SAMPLE`."""
    if not sample or "(P)" not in (pattern or ""):
        return "SAMPLE"
    rx = ""
    for part in re.split(r"(\([ABCP]\))", pattern):
        if part == "(A)":
            rx += r"\d+"
        elif part == "(B)":
            rx += r"\d+"
        elif part == "(C)":
            rx += r"[A-Za-z0-9]+"
        elif part == "(P)":
            rx += r"(?P<p>[A-Za-z0-9\-]+?)"
        else:
            rx += re.escape(part)
    m = re.match(f"^{rx}$", sample)
    return m.group("p") if m and m.group("p") else "SAMPLE"


def rule_sample(s: Session, rule: SyExtKeyRule, *, parent_hint: str | None = None) -> str:
    """견본번호(5.13절): 오늘 날짜, 견본 부모값, 일련번호 1, 첫 공장의 약호로 만든다. 만들 수 없으면 저장된 견본을 그대로."""
    parent = parent_hint or infer_parent(rule.pattern, rule.sample)
    plant = s.scalars(select(MdPlant).where(MdPlant.use_yn == True).order_by(MdPlant.plant_seq)).first()  # noqa: E712
    try:
        _stem, _unit, filled = _render(rule, clock.today(), parent, plant.plant_seq if plant else None, s)
    except Invalid:
        return rule.sample or ""
    length = int(rule.serial_len or 0)
    return filled.replace("\x00", "1".zfill(length) if length else "")
