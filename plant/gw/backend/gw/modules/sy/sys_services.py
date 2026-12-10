"""`설정 > 시스템` 화면(01-13 코드관리, 01-14 업무별외부키생성정의등록, 01-15 환경설정, 01-16 바로가기관리, 01-23 예약작업등록)의 규칙.

화면 파일(`screens/p01_13_*.py` …)은 얇게 두고 값 검사·사용 여부 판정은 여기에 둔다. 모두 커밋하지 않는다(요청 하나 = 트랜잭션 하나).
설계서가 비워 둔 세부(환경설정 값의 범위, 대분류 번호의 끝 두 자리 …)는 해당 함수의 주석과 `01-기본관리.md` 12절에 적었다.
"""

from __future__ import annotations

import re
from datetime import time
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

from sqlalchemy import CHAR, func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name
from plant_common.numbering import DATE_FORMATS

from ...db import Base
from ..nt.models import NtRule
from .models import SyCode, SyCodeMajor, SyEnv, SyExtKeyRule, SyExtKeySeq, SyLoginPolicy
from .services import code_list

# ================================================================ 01-13 코드관리 (5.13절, 3.1절, 7.9절)

DOC_DIGIT = {"01": "1", "02": "2", "03": "3", "04": "4"}  # 담당 문서 → 대분류 첫 자리(3.1절)
ATTR_TYPES = {"check": "체크", "text": "글", "number": "숫자", "code": "코드"}
ATTR_COUNT = 5


def major_no_errors(major_cd: str | None, owner_doc: str | None) -> list[tuple[str, str]]:
    """그룹웨어 대분류 번호 규칙(3.1절): 첫 자리 = 담당 문서, 둘째 자리 `5`, 끝 두 자리 = 순번. `[(칸, 문구)]`.
    끝 두 자리는 `01`~`99`로 정했다(3.1절의 `1501`~`1599`)."""
    out: list[tuple[str, str]] = []
    if not (major_cd and re.fullmatch(r"\d{4}", major_cd)):
        out.append(("major_cd", "대분류코드는 숫자 4자리입니다."))
    if owner_doc not in DOC_DIGIT:
        out.append(("owner_doc", "담당 문서는 01~04 중에서 고르십시오."))
    if out:
        return out
    digit = DOC_DIGIT[owner_doc]  # type: ignore[index]
    if major_cd[0] != digit:  # type: ignore[index]
        out.append(("major_cd", f"담당 문서 {owner_doc}의 대분류는 {digit}로 시작합니다(첫 자리 = 담당 문서 번호, 3.1절)."))
    if major_cd[1] != "5":  # type: ignore[index]
        out.append(("major_cd", "그룹웨어 대분류의 둘째 자리는 5입니다(3.1절). ERP 코드와 번호가 겹치지 않게 하려는 규칙입니다."))
    if major_cd[2:] == "00":  # type: ignore[index]
        out.append(("major_cd", "끝 두 자리 순번은 01~99입니다."))
    return out


def _code_columns(exclude: tuple[str, ...] = ("sy_code", "sy_code_major")):
    """코드값(char(7)) 칸을 가진 모든 테이블의 (테이블, 칸). 코드 표 자신은 뺀다."""
    for t in Base.metadata.sorted_tables:
        if t.name in exclude:
            continue
        for c in t.columns:
            if isinstance(c.type, CHAR) and c.type.length == 7:
                yield t, c


def minor_in_use(s: Session, code_cd: str) -> str | None:
    """이 소분류를 쓰는 곳의 이름(없으면 None). 코드값 칸 전부와, 코드값을 글로 품은 세 곳(환경설정 값, 알림 규칙의 수신 역할,
    로그인 정책의 허용 수단)을 본다(5.13절 "다른 표가 쓰는 소분류는 지우지 않는다")."""
    for t, c in _code_columns():
        if s.scalar(select(func.count()).select_from(t).where(c == code_cd)):
            return t.name
    if s.scalar(select(func.count()).select_from(SyEnv).where(SyEnv.value_type == "code", SyEnv.env_value == code_cd)):
        return "sy_env"
    if s.scalar(select(func.count()).select_from(NtRule).where(NtRule.allowed_roles.contains(code_cd))):
        return "nt_rule"
    if s.scalar(select(func.count()).select_from(SyLoginPolicy).where(SyLoginPolicy.mfa_methods.contains(code_cd))):
        return "sy_login_policy"
    return None


def major_in_use(s: Session, major_cd: str) -> str | None:
    """대분류를 지울 수 없게 하는 사용처: 소분류 하나라도 쓰이거나, 다른 대분류의 추가 열이 이 대분류를 참조한다."""
    for cd in s.scalars(select(SyCode.code_cd).where(SyCode.major_cd == major_cd)):
        used = minor_in_use(s, cd)
        if used:
            return f"{used}({code_name(cd, session=s) or cd})"
    for m in s.scalars(select(SyCodeMajor).where(SyCodeMajor.major_cd != major_cd)):
        for i in range(1, ATTR_COUNT + 1):
            if getattr(m, f"attr{i}_type") == "code" and getattr(m, f"attr{i}_ref") == major_cd:
                return f"대분류 {m.major_cd}의 추가 열 {i}"
    return None


def erp_minor_used(s: Session) -> set[str]:
    """ERP 코드 소분류 가운데 사원 행이 쓰는 것(7.9절: 쓰는 사원이 없는 ERP 소분류는 `사용 안 함`으로 보인다)."""
    from ..og.models import OgEmp

    used: set[str] = set()
    for t, c in _code_columns(exclude=("sy_code", "sy_code_major")):
        if t.name == OgEmp.__tablename__:
            used.update(v for v in s.scalars(select(c).where(c.is_not(None)).distinct()) if v)
    return used


def attr_value(typ: str | None, value) -> str | None:
    """추가 열 값 → 저장 글(`attrN`). `check`는 `1`/`0`."""
    if value in (None, ""):
        return None
    if typ == "check":
        return "1" if value is True or str(value).lower() in ("1", "true", "y") else "0"
    return str(value)


def attr_value_error(typ: str | None, ref: str | None, value, s: Session) -> str | None:
    """추가 열 값의 형식 검사. 맞으면 None."""
    if value in (None, ""):
        return None
    if typ == "check":
        return None if (value is True or value is False or str(value).lower() in ("1", "0", "true", "false", "y", "n")) else "체크 값이 아닙니다."
    if typ == "number":
        try:
            Decimal(str(value).replace(",", ""))
        except InvalidOperation:
            return "숫자를 넣으십시오."
        return None
    if typ == "code":
        v = str(value)
        if not (len(v) == 7 and v.isdigit() and v.startswith(ref or "") and s.get(SyCode, v) is not None):
            return f"대분류 {ref}의 코드값이 아닙니다."
        return None
    return "100자까지 넣을 수 있습니다." if len(str(value)) > 100 else None


# ================================================================ 01-14 업무별외부키생성정의등록 (5.14절, 7.10절)

DATE_KIND_NAMES = list(DATE_FORMATS)  # YYYYMMDD · YYMMDD · YYYYMM · YYMM · YYYY · YY · 없음
SAMPLE_PARENT = "PPR"  # 견본 번호에 넣는 (P) 부모 번호(03 7.13절의 `PPR-2026-0031`)
_PATTERN_TOKEN = re.compile(r"\(([A-Z])\)")
_PATTERN_FIXED = re.compile(r"^[A-Za-z0-9\-_]*$")


def _fill_pattern(pattern: str, date_kind: str, parent: str, serial: str) -> str:
    """구성정의의 (A)(P)(B)를 채운다. 기준일은 오늘."""
    fmt = DATE_FORMATS.get(date_kind) or ""

    def repl(m: re.Match) -> str:
        t = m.group(1)
        if t == "A":
            return clock.today().strftime(fmt) if fmt else ""
        if t == "P":
            return parent
        if t == "B":
            return serial
        return m.group(0)

    return _PATTERN_TOKEN.sub(repl, pattern)


def preview_no(s: Session, rule: SyExtKeyRule, *, pattern: str | None = None, date_kind: str | None = None,
               serial_len: int | None = None) -> str:
    """미리보기: 오늘 날짜와 견본 부모 번호(`PPR`)로 **다음에 나갈** 번호를 만든다. 번호를 소비하지 않는다(7.10절 계산과 같다).
    `pattern`·`date_kind`·`serial_len`을 주면 저장 전의 값으로 만든다."""
    pat = pattern if pattern is not None else rule.pattern
    dk = date_kind if date_kind is not None else rule.date_kind
    ln = int(serial_len if serial_len is not None else (rule.serial_len or 0))
    stem = _fill_pattern(pat, dk, SAMPLE_PARENT, "")
    if "(B)" not in pat or ln <= 0:
        return stem
    last = s.scalar(select(SyExtKeySeq.last_serial).where(SyExtKeySeq.rule_seq == rule.rule_seq, SyExtKeySeq.stem == stem)) or 0
    return _fill_pattern(pat, dk, SAMPLE_PARENT, str(int(last) + 1).zfill(ln))


def rule_changes(s: Session, rule: SyExtKeyRule, pattern: str, date_kind: str, serial_len, auto_yn: bool
                 ) -> tuple[list[tuple[str, str]], list[str]]:
    """구성정의 검사(5.14절 규칙). `(오류 [(칸, 문구)], 경고 [문구])`. `rule`은 아직 바꾸지 않은 DB 값이다."""
    errs: list[tuple[str, str]] = []
    warns: list[str] = []
    pattern = (pattern or "").strip()
    if not pattern:
        return [("pattern", "구성정의는 필수입니다.")], warns
    if len(pattern) > 50:
        errs.append(("pattern", "구성정의는 50자까지입니다."))
    if date_kind not in DATE_FORMATS:
        errs.append(("date_kind", "(A)년월일구분은 " + "·".join(DATE_KIND_NAMES) + " 중에서 고르십시오."))
    tokens = _PATTERN_TOKEN.findall(pattern)
    bad = sorted({t for t in tokens if t not in ("A", "B", "P")})
    if bad:
        errs.append(("pattern", "그룹웨어는 (A) 날짜, (B) 일련번호, (P) 부모 번호만 씁니다. 사업단위별 번호 (C)~(E)는 없습니다(3.3절)."))
    if tokens.count("B") > 1:
        errs.append(("pattern", "일련번호 (B)는 한 번만 넣을 수 있습니다."))
    if tokens.count("A") > 1 or tokens.count("P") > 1:
        errs.append(("pattern", "(A)와 (P)는 한 번만 넣을 수 있습니다."))
    if not _PATTERN_FIXED.match(_PATTERN_TOKEN.sub("", pattern)):
        errs.append(("pattern", "고정 문자는 영문·숫자·-·_만 쓸 수 있습니다."))
    if "A" in tokens and date_kind == "없음":
        errs.append(("date_kind", "구성정의에 (A)가 있으면 년월일구분을 정하십시오."))
    uses_parent = bool(rule.parent_desc)
    if uses_parent and "P" not in tokens:
        errs.append(("pattern", f"이 규칙은 부르는 쪽이 부모 번호({rule.parent_desc})를 넘기므로 (P)를 지울 수 없습니다."))
    if not uses_parent and "P" in tokens:
        errs.append(("pattern", "(P)는 부모 번호를 넘기는 문서의 규칙만 쓸 수 있습니다."))
    try:
        ln = int(serial_len)
    except (TypeError, ValueError):
        ln = -1
    if "B" in tokens and not 1 <= ln <= 9:
        errs.append(("serial_len", "일련번호 자릿수는 1~9입니다."))
    if errs:
        return errs, warns
    # 만들어질 번호의 가장 긴 길이(부모 번호 10자)가 담는 곳에 들어가야 한다
    worst = _fill_pattern(pattern, date_kind, "P" * 10, "9" * (ln if "B" in tokens else 0))
    if rule.max_len and len(worst) > int(rule.max_len):
        errs.append(("pattern", f"만들어지는 번호가 최대 {len(worst)}자라 {rule.max_len}자를 넘습니다"
                                + ("(ERP `appr_doc_no`는 varchar(30))." if rule.rule_cd == "AP_DOC_NO" else ".")))
    if len(worst) > 50:
        errs.append(("pattern", "만들어지는 번호가 50자를 넘을 수 있습니다."))
    stems_same = pattern == rule.pattern and date_kind == rule.date_kind
    issued = s.scalar(select(func.max(SyExtKeySeq.last_serial)).where(SyExtKeySeq.rule_seq == rule.rule_seq))
    if stems_same and issued and "B" in tokens and len(str(issued)) > ln:
        errs.append(("serial_len", f"이미 {issued}번까지 나갔습니다. 자릿수를 {len(str(issued))}자리보다 줄일 수 없습니다."))
    has_issued = s.scalar(select(func.count()).select_from(SyExtKeySeq).where(SyExtKeySeq.rule_seq == rule.rule_seq)) > 0
    if has_issued and not errs:
        if not stems_same or (("B" in tokens) and ln != int(rule.serial_len or 0)):
            warns.append(f"'{rule.rule_name}'은(는) 이미 번호를 냈습니다. 바꾼 구성정의는 다음 번호부터 적용됩니다.")
    if rule.auto_yn and not auto_yn:
        warns.append(f"'{rule.rule_name}'의 자동생성을 껐습니다. 부르는 문서가 번호를 직접 넘겨야 합니다.")
    return errs, warns


# ================================================================ 01-15 환경설정 (5.15절, 3.4절)

ENV_NODES = ["운영공통", "계정", "조직도", "대시보드", "첨부", "알림", "연동", "양식·결재선", "결재문서", "ERP 연동"]  # 5.15절 왼쪽 트리 순서
SECRET_MASK = "********"
DEFAULT_RANGE = (0, 100000)
# 숫자 항목의 허용 범위(설계서가 비운 세부 — 지난 값을 크게 벗어나 서비스가 멎는 값만 막는다). 02~04의 키는 기본 범위를 쓴다.
ENV_RANGES: dict[str, tuple[int, int]] = {
    "sy.doc_retain_years": (1, 50), "acct.setup_link_valid_min": (5, 1440), "acct.setup_link_daily_limit": (1, 20),
    "og.missing_hours": (1, 720), "og.page_size": (10, 500), "db.widget_rows": (1, 20), "db.count_refresh_sec": (10, 3600),
    "att.retain_years": (1, 50), "att.max_file_mb": (1, 1024), "nt.remind_biz_days": (1, 30), "nt.remind_interval_biz_days": (1, 30),
    "nt.remind_max": (0, 10), "nt.prereq_wait_min": (0, 600), "nt.inbox_hide_read_days": (1, 3650), "if.retry_max": (0, 20),
    "if.retry_first_min": (1, 60), "if.sig_skew_sec": (30, 3600), "if.http_timeout_sec": (1, 300), "if.hold_aged_hours": (1, 720),
    "if.key_valid_days": (1, 3650), "if.key_expire_warn_days": (1, 365), "if.key_overlap_max_min": (0, 1440),
}
ENV_CHOICES: dict[str, list[str]] = {"if.body_log_mode": ["요약", "전체"]}  # 글 항목 가운데 고르는 칸
REQUIRED_TEXT = {"sy.company_name", "sy.base_url", "acct.login_next_prefixes", "og.root_name", "att.allowed_ext", "if.body_log_mode"}
BLOCKED_EXT = {"exe", "bat", "cmd", "com", "msi", "sh", "js", "jar", "vbs", "ps1", "scr", "dll", "zip", "7z", "rar", "tar", "gz", "tgz"}
_URL = re.compile(r"^https?://[^\s/@]+(/\S*)?$")
_EMAIL = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_HOST = re.compile(r"^[A-Za-z0-9.\-]+$")
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def register_env_choices(env_key: str, choices: list[str]) -> None:
    """글 항목의 선택지를 등록한다(다른 문서가 자기 키에 쓴다). 같은 값으로 다시 불러도 된다."""
    ENV_CHOICES[env_key] = list(choices)


def env_cell(s: Session, e: SyEnv) -> tuple[str, list[dict] | None]:
    """값 칸의 입력 종류와 선택지(규격 2.6절 `type_from`·`options_from`): 체크 `check`, 숫자 `int`, 코드·선택 글 `select`, 나머지 `text`.
    비밀 값도 `text`다(값은 가려서 보인다)."""
    t = e.value_type
    if t == "check":
        return "check", None
    if t == "number":
        return "int", None
    if t == "code":
        cur = (e.env_value or "").strip()
        if len(cur) == 7 and cur.isdigit():
            return "select", [{"value": c["code"], "label": c["name"]} for c in code_list(cur[:4], session=s)]
        return "text", None
    if t == "text" and e.env_key in ENV_CHOICES:
        return "select", [{"value": c, "label": c} for c in ENV_CHOICES[e.env_key]]
    return "text", None


def env_display(e: SyEnv) -> str | None:
    """화면에 보이는 값. 비밀 값은 값이 있으면 가림 글자, 없으면 빈 칸이다(암호문도 내보내지 않는다)."""
    if e.value_type == "secret":
        return SECRET_MASK if e.env_value else ""
    return e.env_value


def normalize_env(e: SyEnv, raw, *, session: Session) -> str:
    """화면 값 → 저장 글. 맞지 않으면 `ValueError`(한국어 문장). 비밀 값은 부른 쪽이 가림 글자를 걸러낸 뒤 이 함수에 준다."""
    t = e.value_type
    if t == "check":
        if isinstance(raw, bool):
            return "1" if raw else "0"
        low = ("" if raw is None else str(raw)).strip().lower()
        if low in ("1", "true", "y", "yes"):
            return "1"
        if low in ("0", "false", "n", "no", ""):
            return "0"
        raise ValueError("체크 항목은 선택·해제로 넣습니다.")
    if t == "secret":
        v = "" if raw is None else str(raw)
        if len(v) > 200:
            raise ValueError("비밀 값은 200자까지 넣을 수 있습니다.")
        return v
    s = "" if raw is None else str(raw).strip()
    if t == "number":
        if not s:
            raise ValueError("값을 넣으십시오.")
        try:
            d = Decimal(s.replace(",", ""))
        except InvalidOperation:
            raise ValueError("숫자를 넣으십시오.") from None
        if not d.is_finite() or d != d.to_integral_value():
            raise ValueError("정수를 넣으십시오.")
        n = int(d)
        lo, hi = ENV_RANGES.get(e.env_key, DEFAULT_RANGE)
        if not lo <= n <= hi:
            raise ValueError(f"{lo}~{hi} 사이의 값을 넣으십시오.")
        return str(n)
    if t == "code":
        if len(s) != 7 or not s.isdigit() or code_name(s, session=session) is None:
            raise ValueError("없는 코드값입니다.")
        cur = (e.env_value or "").strip()
        if len(cur) == 7 and cur.isdigit() and not s.startswith(cur[:4]):
            raise ValueError(f"이 항목은 대분류 {cur[:4]}의 코드만 넣을 수 있습니다.")
        return s
    if t == "time":
        if not _HHMM.match(s):
            raise ValueError("시각은 HH:MM 형식입니다.")
        return s
    # text
    if len(s) > 500:
        raise ValueError("500자까지 넣을 수 있습니다.")
    if not s and e.env_key in REQUIRED_TEXT:
        raise ValueError("값을 넣으십시오.")
    if s and e.env_key in ENV_CHOICES and s not in ENV_CHOICES[e.env_key]:
        raise ValueError("선택지는 " + " / ".join(ENV_CHOICES[e.env_key]) + "입니다.")
    if s and e.env_key in ("sy.base_url", "if.erp_base_url") and not _URL.match(s):
        raise ValueError("http:// 또는 https://로 시작하는 주소를 넣으십시오.")
    if s and e.env_key == "nt.mail_from" and not _EMAIL.match(s):
        raise ValueError("이메일 주소 형식이 아닙니다.")
    if s and e.env_key == "nt.smtp_host" and not _HOST.match(s):
        raise ValueError("서버 이름은 영문·숫자·.·-만 쓸 수 있습니다.")
    if e.env_key == "acct.login_next_prefixes":
        for p in (x.strip() for x in s.split(",") if x.strip()):
            if not p.startswith("/") or p.startswith("//") or "\\" in p or "#" in p or "://" in p or re.search(r"\s", p):
                raise ValueError(f"경로 머리 '{p}'는 /로 시작하는 사이트 안의 경로여야 합니다.")
    if e.env_key == "att.allowed_ext":
        exts = list(dict.fromkeys(x.strip().lower().lstrip(".") for x in s.split(",") if x.strip()))
        for x in exts:
            if not re.fullmatch(r"[a-z0-9]{1,10}", x):
                raise ValueError(f"확장자 '{x}'가 올바르지 않습니다.")
            if x in BLOCKED_EXT:
                raise ValueError(f"실행 파일·압축 파일은 받지 않습니다('{x}').")
        if not exts:
            raise ValueError("값을 넣으십시오.")
        return ",".join(exts)
    return s


# ================================================================ 01-16 바로가기관리 (5.16절, 3.6절)


def shortcut_url_error(url: str | None) -> str | None:
    """주소는 `https://`로 시작해야 한다(5.16절). 사용자 정보(`user@`)·공백·제어 문자가 든 주소는 피싱 통로라 거절한다. 맞으면 None."""
    u = (url or "").strip()
    if not u:
        return "주소는 필수입니다."
    if len(u) > 300:
        return "주소는 300자까지입니다."
    if not u.lower().startswith("https://"):
        return "주소는 https://로 시작해야 합니다."
    if re.search(r"[\s\x00-\x1f\x7f\\]", u):
        return "주소에 공백·제어 문자·역슬래시를 넣을 수 없습니다."
    p = urlparse(u)
    if not p.hostname or p.username is not None or p.password is not None:
        return "올바른 주소가 아닙니다(사용자 정보 `이름@`는 넣을 수 없습니다)."
    return None


# ================================================================ 01-23 예약작업등록 (5.23절, 4.7절, 7.15절)

SCHEDULED = ("매일", "매주", "매월", "간격")  # 이 화면에서 고를 수 있는 예약유형(즉시·수신은 예약이 아니다)
NO_DISABLE = {"SY.LOG.PURGE"}  # 사용을 끌 수 없다(보관 기간이 지난 개인 정보가 남지 않게, 5.23절)


def parse_hhmm(v) -> time | None:
    """`HH:MM`(또는 `HH:MM:SS`, `time`) → `time`. 빈 값은 None. 틀리면 ValueError."""
    if v in (None, ""):
        return None
    if isinstance(v, time):
        return v.replace(second=0, microsecond=0)
    m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)(?::[0-5]\d)?", str(v).strip())
    if not m:
        raise ValueError("시각은 HH:MM 형식으로 넣으십시오.")
    return time(int(m.group(1)), int(m.group(2)))


def hhmm(t: time | None) -> str | None:
    return t.strftime("%H:%M") if t else None

