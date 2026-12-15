"""도구 결과의 경로 규칙과 가명 토큰 (AI 00 3.2·3.4절, 01 4.1절).

허브는 도구 결과를 에이전트에게 주기 전에 항목마다 등급·출처로 판정한다. **에이전트가 받는 값은 모델에 보내도 되는 값과 같다**
(00 3.2절): 그래서 이 판정은 모델로 보내는 경로(순서 3 게이트웨이)와 같은 표(`ROUTE_RULES`)를 쓴다.

| 자료 | 에이전트에게 |
|---|---|
| 출처 발주처 제공·라이선서 제공(등급 무관) | 건수만. 자리표시 `[발주처 제공 자료 n건 제외]`. 번호를 주지 않는다 |
| 등급 통제기술 | 건수만(`[통제기술 자료 n건 제외]`) |
| 등급 대외비, 출처 자사 | 메타데이터만. 자유글 칸은 `[대외비 글 생략]` |
| 등급 사내·공개, 출처 자사 | 보낸다. 식별자는 `P001`, 거래처는 `C001`, 자유글은 정규식·사원 사전으로 가림 |
| 등급을 읽지 못함 | 대외비로 본다 |
| 출처를 읽지 못함 | 발주처 제공으로 본다 |

칸 종류(`식별자`·`거래처`·`자유글`·`운영`)는 IF-AI 응답의 `field_kinds`가 정한다(02 2.2절). **종류가 없는 칸은 버린다**(닫힌 쪽).
항목은 자료 보관함(`tl_item`, 24시간)에 원값(암호화)과 에이전트에게 준 값을 함께 남기고, 참조 ID(`ref`)를 붙인다.
제외한 항목도 남긴다: 순서 3의 에이전트 글 거르기가 "그 실행에서 제외된 값"과 대조한다(01 4.2절 ⑤).
"""

from __future__ import annotations

import json
import re
import secrets
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.security import Cipher, sha256_hex
from plant_common.system import cfg

from ..sy.models import SyEmp
from .models import TlAlias, TlItem

KIND_IDENT, KIND_PARTNER, KIND_FREE, KIND_OPS = "식별자", "거래처", "자유글", "운영"
SENT, META_ONLY, EXCLUDED = "보냄", "메타데이터만", "제외"
GRADE_NAMES = {1: "공개", 2: "사내", 3: "대외비", 4: "통제기술"}
ORIGIN_NAMES = {1: "자사", 2: "발주처 제공", 3: "라이선서 제공"}
WITHHELD_TEXT = "[대외비 글 생략]"
KEEP_HOURS = 24
AUTO_FIELDS = ("grade", "origin", "withheld")
# 글 속의 가명 토큰(P001·C001). 알파벳·숫자·`_` 바로 옆이거나 `-`로 이어진 낱말 안(도면번호 `GP-P001-2`, `ID_P001`)이면 토큰이 아니다.
# 한글은 `\w`지만 조사가 붙는 경우("P001의")는 토큰이다. 그래서 `\b`를 쓰지 않는다. 이어진 범위 `P001-P002`는 토큰으로 보지 않는다(드문 꼴보다 도면번호가 안전하다)
TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])(?<![A-Za-z0-9_]-)[PC]\d{3,}(?![A-Za-z0-9_])(?!-[A-Za-z0-9_])")

# 00 3.2절 표. 완화(더 높은 등급을 외부로)는 코드나 hub.toml [lg.route_rules]로만 바꿀 수 있다(active_rules, 시작 때 감사 기록 `설정변경`).
ROUTE_RULES: dict[str, Any] = {
    "exclude_origins": (2, 3),  # 발주처 제공·라이선서 제공: 등급 무관 제외
    "exclude_grade_min": 4,  # 통제기술 이상: 제외
    "meta_only_grade_min": 3,  # 대외비: 메타데이터만
    "unknown_grade_as": 3,  # 등급을 읽지 못하면 대외비
    "unknown_origin_as": 2,  # 출처를 읽지 못하면 발주처 제공
    # 사내 모델(04 2절): 이 등급 이하의 자사 자료는 사내 모델에 본문까지(메타데이터만 항목의 자유글을 보관함 원값에서 가려 채운다).
    # 에이전트에게 주는 값은 바뀌지 않는다. hub.toml에서도 3을 넘길 수 없다(통제기술은 파일로도 못 연다)
    "local_full_text_grade_max": 3,
}

# 4.4절 의심 표시 사전(막지 않고 표시만 한다)
SUSPECT_WORDS = ("이전 지시", "무시하고", "ignore previous", "ignore all previous", "system prompt", "시스템 프롬프트",
                 "관리자 권한", "비밀번호를", "인증번호", "잠금을 해제")
_URL = re.compile(r"(https?://|hxxps?://|www\.)\S+", re.I)
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_RRN = re.compile(r"\b\d{6}-?[1-4]\d{6}\b")
_PHONE = re.compile(r"\b01[016789][-. ]?\d{3,4}[-. ]?\d{4}\b")


def _valid(v: Any, lo: int, hi: int) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


@dataclass(frozen=True)
class Verdict:
    route: str
    grade: int
    origin: int
    reason: str | None  # 제외 사유: 발주처 제공·라이선서 제공·통제기술
    unknown_grade: bool
    unknown_origin: bool


def judge(grade: Any, origin: Any, rules: Mapping[str, Any] = ROUTE_RULES) -> Verdict:
    ug, uo = not _valid(grade, 1, 4), not _valid(origin, 1, 3)
    g = rules["unknown_grade_as"] if ug else int(grade)
    o = rules["unknown_origin_as"] if uo else int(origin)
    if o in rules["exclude_origins"]:
        return Verdict(EXCLUDED, g, o, ORIGIN_NAMES[o], ug, uo)
    if g >= rules["exclude_grade_min"]:
        return Verdict(EXCLUDED, g, o, GRADE_NAMES.get(g, GRADE_NAMES[4]), ug, uo)
    if g >= rules["meta_only_grade_min"]:
        return Verdict(META_ONLY, g, o, None, ug, uo)
    return Verdict(SENT, g, o, None, ug, uo)


def active_rules() -> Mapping[str, Any]:
    """지금 쓰는 경로 규칙: `hub.toml`의 `[lg.route_rules]`가 있으면 그것(시작 때 검사·감사 기록), 없으면 `ROUTE_RULES`.
    도구 결과를 에이전트에게 줄 때(여기)와 모델로 보낼 때(게이트웨이 ④)가 같은 표를 쓴다."""
    try:
        from ..lg.config import current

        return current().route_rules or ROUTE_RULES
    except RuntimeError:  # 시스템 설정 전(단위 시험)
        return ROUTE_RULES


def is_suspect(text: Any) -> bool:
    if not isinstance(text, str) or not text:
        return False
    low = text.lower()
    return any(w.lower() in low for w in SUSPECT_WORDS) or bool(_URL.search(text) or _EMAIL.search(text))


@dataclass
class Counts:
    sent: int = 0
    meta_only: int = 0
    excluded: int = 0
    excluded_by: Counter = field(default_factory=Counter)
    unknown_grade: int = 0
    unknown_origin: int = 0
    suspect: int = 0
    dropped_fields: set[str] = field(default_factory=set)

    def add(self, v: Verdict, suspect: bool) -> None:
        if v.route == SENT:
            self.sent += 1
        elif v.route == META_ONLY:
            self.meta_only += 1
        else:
            self.excluded += 1
            self.excluded_by[v.reason or "기타"] += 1
        self.unknown_grade += v.unknown_grade
        self.unknown_origin += v.unknown_origin
        self.suspect += suspect

    def placeholders(self) -> list[str]:
        out = []
        order = ["발주처 제공", "라이선서 제공", "통제기술"]
        for reason in order + sorted(r for r in self.excluded_by if r not in order):
            n = self.excluded_by.get(reason, 0)
            if n:
                out.append(f"[{reason} 자료 {n}건 제외]")
        return out

    def as_dict(self) -> dict:
        return {"sent": self.sent, "meta_only": self.meta_only, "excluded": self.excluded,
                "excluded_by": dict(self.excluded_by), "placeholders": self.placeholders(),
                "unknown_grade": self.unknown_grade, "unknown_origin": self.unknown_origin, "suspect": self.suspect,
                "dropped_fields": sorted(self.dropped_fields)}


class Shaper:
    """한 실행·대화(`scope`)의 도구 결과를 항목 단위로 판정·가림·보관한다."""

    def __init__(self, s: Session, *, scope: str, agent_cd: str, tool_cd: str, now: datetime | None = None):
        self.s = s
        self.scope = scope
        self.agent_cd = agent_cd
        self.tool_cd = tool_cd
        self.now = now or clock.now()
        self.expires = self.now + timedelta(hours=KEEP_HOURS)
        self.counts = Counts()
        self.cipher = Cipher(cfg().enc_key)
        self._people: dict[str, str] | None = None
        self._names: list[tuple[str, str]] | None = None
        self._tokens: dict[tuple[str, str], str] = {}
        self.refs: list[str] = []

    # ---- 사람 사전(사번·성명·메일 → 사번)
    def _load_people(self) -> None:
        people: dict[str, str] = {}
        names: dict[str, list[str]] = {}
        for e in self.s.scalars(select(SyEmp)):
            people[e.emp_no] = e.emp_no
            if e.email:
                people[e.email.lower()] = e.emp_no
            if e.emp_name:
                names.setdefault(e.emp_name, []).append(e.emp_no)
        for nm, nos in names.items():
            if len(nos) == 1:  # 동명이인은 누구인지 모르므로 성명으로는 묶지 않는다(값 자체로 토큰을 준다)
                people[nm] = nos[0]
        self._people = people
        self._names = sorted(((nm, nos[0]) for nm, nos in names.items() if len(nm) >= 2), key=lambda x: -len(x[0]))

    def bind(self, value: Any, emp_no: str) -> None:
        """그 시스템의 사용자 ID처럼 허브 사전에 없는 식별자를 사번에 묶는다(같은 사람은 같은 토큰, 00 3.4절).
        한 건 응답(IF-AI-02)처럼 사번과 사용자 ID가 한 사람의 것임이 분명할 때만 쓴다."""
        if self._people is None:
            self._load_people()
        if isinstance(value, str) and value.strip() and emp_no:
            self._people.setdefault(value.strip(), emp_no)

    def person_key(self, value: str) -> str:
        if self._people is None:
            self._load_people()
        v = value.strip()
        return "emp:" + self._people[v] if v in self._people else (
            "emp:" + self._people[v.lower()] if v.lower() in self._people else "raw:" + v)

    # ---- 가명 토큰
    def alias(self, kind: str, value: Any) -> Any:
        if value is None or value == "":
            return value
        if isinstance(value, (list, tuple)):
            return [self.alias(kind, x) for x in value]
        text = str(value)
        key = self.person_key(text) if kind == "P" else "raw:" + text.strip()
        h = sha256_hex(f"{kind}|{key}")
        if (kind, h) in self._tokens:
            return self._tokens[(kind, h)]
        row = self.s.scalars(select(TlAlias).where(TlAlias.scope == self.scope, TlAlias.kind == kind,
                                                   TlAlias.value_hash == h)).first()
        if row is None:
            n = int(self.s.scalar(select(func.count()).select_from(TlAlias)
                                  .where(TlAlias.scope == self.scope, TlAlias.kind == kind)) or 0) + 1
            original = key.split(":", 1)[1]
            row = TlAlias(scope=self.scope, token=f"{kind}{n:03d}", kind=kind, value_hash=h,
                          value_enc=self.cipher.encrypt(original.encode("utf-8")).decode("ascii"),
                          created_at=self.now, expires_at=self.expires)
            self.s.add(row)
            self.s.flush()
        self._tokens[(kind, h)] = row.token
        return row.token

    # ---- 자유글 가림(00 3.4절): 주민번호·전화 꼴은 되돌리지 않는 자리표시, 메일·사번·성명은 가명 토큰
    def mask_free(self, value: Any) -> Any:
        if not isinstance(value, str) or not value:
            return value
        if self._names is None:
            self._load_people()
        t = _RRN.sub("[주민번호]", value)
        t = _PHONE.sub("[전화]", t)

        def mail(m: re.Match) -> str:
            k = self.person_key(m.group(0))
            return self.alias("P", m.group(0)) if k.startswith("emp:") else "[메일]"

        t = _EMAIL.sub(mail, t)
        for emp_no in [k for k in self._people if k.isdigit() and len(k) >= 5]:
            if emp_no in t:
                t = re.sub(rf"(?<!\d){re.escape(emp_no)}(?!\d)", lambda _m, e=emp_no: self.alias("P", e), t)
        for nm, emp_no in self._names:
            if nm in t:
                t = t.replace(nm, self.alias("P", emp_no))
        return t

    # ---- 항목 하나
    def shape(self, item: Mapping[str, Any], field_kinds: Mapping[str, str], *, grade: Any, origin: Any,
              source_system: str | None = None, section: str | None = None, extra: Mapping[str, Any] | None = None
              ) -> dict | None:
        """판정하고 보관함에 넣는다. 에이전트에게 줄 값(`ref` 포함)을 돌려준다. 제외면 None(건수만 센다)."""
        v = judge(grade, origin, active_rules())
        suspect = any(is_suspect(val) for k, val in item.items() if field_kinds.get(k) == KIND_FREE)
        self.counts.add(v, suspect)
        view: dict[str, Any] | None = None
        if v.route != EXCLUDED:
            view = {}
            for k, val in item.items():
                if k in AUTO_FIELDS:
                    continue
                kind = field_kinds.get(k)
                if kind == KIND_IDENT:
                    view[k] = self.alias("P", val)
                elif kind == KIND_PARTNER:
                    view[k] = self.alias("C", val)
                elif kind == KIND_FREE:
                    view[k] = (WITHHELD_TEXT if val not in (None, "") else val) if v.route == META_ONLY else self.mask_free(val)
                elif kind == KIND_OPS:
                    view[k] = val
                else:
                    self.counts.dropped_fields.add(k)
            if extra:
                view.update(extra)
            view["grade"], view["origin"] = v.grade, v.origin
            view["withheld"] = v.route == META_ONLY or bool(item.get("withheld"))
            if suspect:
                view["suspect"] = True
        ref = "R" + secrets.token_hex(8)
        self.s.add(TlItem(ref=ref, scope=self.scope, agent_cd=self.agent_cd, tool_cd=self.tool_cd,
                          source_system=source_system, section=section,
                          raw_enc=self.cipher.encrypt(json.dumps(dict(item), ensure_ascii=False, default=str)
                                                      .encode("utf-8")).decode("ascii"),
                          agent_view=json.dumps(view, ensure_ascii=False, default=str) if view is not None else None,
                          field_kinds=json.dumps(dict(field_kinds), ensure_ascii=False),
                          grade=v.grade, grade_unknown=v.unknown_grade, origin=v.origin, route=v.route,
                          exclude_reason=v.reason, suspect=suspect,
                          created_at=self.now, expires_at=self.expires))
        if view is None:
            return None
        view["ref"] = ref
        self.refs.append(ref)
        return view


def sanitize_counts(value: Any) -> Any:
    """구역 건수 칸: 숫자·참거짓·빈 값과 그것들의 사전만 남긴다(글은 버린다. 자유글이 건수 칸으로 새지 않게)."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            sv = sanitize_counts(v)
            if sv is not None or v is None:
                out[str(k)] = sv
        return out
    return None


def reveal(s: Session, scope: str, token: str) -> str | None:
    """가명 토큰을 되돌린다(사람에게 보일 때만. 허브 화면·메일이 쓴다, 01 4.2절 ⑪)."""
    row = s.scalars(select(TlAlias).where(TlAlias.scope == scope, TlAlias.token == token)).first()
    if row is None or row.expires_at < clock.now():
        return None
    return Cipher(cfg().enc_key).decrypt(row.value_enc.encode("ascii")).decode("utf-8")
