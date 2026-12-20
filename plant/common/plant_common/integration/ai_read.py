"""AI 허브가 부르는 조회·계정 조치(IF-AI-01·02·03·11·12)의 응답을 네 시스템이 같은 모양으로 만드는 도우미.

설계: `docs/설계/50-AI/02-읽기경로와-에이전트.md` 2절, `00-개요.md` 3.2·3.4절, 연동 계약 4.4·6절.
수신 자체(서명 v2·허용 인터페이스·같은 요청 ID 409·기록)는 각 시스템의 수신 장식자가 한다. 이 모듈은 응답 본문만 만든다.

```python
@if_endpoint("IF-AI-01", "/erp/ai/ops-summary", method="GET")
def ops_summary(req):
    w = parse_window(req.query)                                    # since·until, 48시간 초과·역순은 422 기간초과
    q = Section(kinds(free=["last_error"], ops=["if_no", "state", "at"]))
    q.add({"if_no": "IF-MES-01", "state": "실패", "last_error": "...", "at": t}, grade=row.sec_grade, origin=None, at=t)
    return InboundResult(if_key=..., data=envelope("erp", w, {"if_queue": q, "access": Section.not_recorded()}))
```

시스템이 먼저 거는 규칙(허브 설정과 무관한 이중 방어, 02 2.2절):

1. 등급 4(통제기술) 항목은 목록에 넣지 않고 구역의 `grade4_*` 건수로만 센다. 자료 번호도 싣지 않는다.
2. 등급 3(대외비) 항목은 `자유글` 칸을 비우고(`None`) `withheld: true`를 단다.
3. 등급을 읽지 못하면 3(대외비)으로 둔다. 출처를 읽지 못하면 비워 둔다(`None`). 허브는 빈 출처를 발주처 제공으로 본다.
4. 비밀번호 해시·세션 토큰·인증번호·연동 키는 어느 칸에도 넣지 않는다. 이것은 부르는 쪽이 지킨다(칸을 정의하지 않으면
   `Section.add`가 거절하므로 칸 목록을 보면 무엇이 나가는지 알 수 있다).

등급은 수준 정수(1 공개, 2 사내, 3 대외비, 4 통제기술), 출처도 정수(1 자사, 2 발주처 제공, 3 라이선서 제공)로 받는다.
등급·출처를 코드로 저장하는 시스템(PMS·MES·그룹웨어)은 코드를 수준 정수로 바꿔 넘긴다.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from .. import clock
from ..errors import Invalid
from ..mail import mask_email

# ---------------------------------------------------------------- 상수

GRADE_PUBLIC, GRADE_INTERNAL, GRADE_SECRET, GRADE_CONTROLLED = 1, 2, 3, 4
ORIGIN_OWN, ORIGIN_CLIENT, ORIGIN_LICENSOR = 1, 2, 3

KIND_IDENT, KIND_PARTNER, KIND_FREE, KIND_OPS = "식별자", "거래처", "자유글", "운영"
FIELD_KINDS = (KIND_IDENT, KIND_PARTNER, KIND_FREE, KIND_OPS)

MAX_ITEMS = 50  # 구역 목록마다 최대 건수(최신순)
DEFAULT_WINDOW = timedelta(hours=24)
MAX_WINDOW = timedelta(hours=48)
PAGE_SIZE = 500  # IF-AI-03 한 쪽의 행 수

# 공용이 항목에 붙이는 칸(늘 `운영`)
AUTO_FIELDS = {"grade": KIND_OPS, "origin": KIND_OPS, "withheld": KIND_OPS}

# 계정 상태 공통 이름(02 2.4절)
STATUS_ACTIVE, STATUS_LOCKED, STATUS_STOPPED, STATUS_DORMANT, STATUS_NONE = "사용", "잠김", "중지", "휴면", "없음"
COMMON_STATUSES = (STATUS_ACTIVE, STATUS_LOCKED, STATUS_STOPPED, STATUS_DORMANT, STATUS_NONE)
# ERP(1001)·MES(1501)·그룹웨어의 로그인상태 이름 → 공통 이름
STATUS_MAP_DEFAULT: dict[str, str] = {"영구사용": "사용", "기간사용": "사용", "잠김": "잠김", "영구중지": "중지", "휴면": "휴면"}
# PMS(1006 계정상태)
STATUS_MAP_PMS: dict[str, str] = {"사용": "사용", "잠김": "잠김", "중지": "중지"}


# ---------------------------------------------------------------- 기간

@dataclass(frozen=True)
class Window:
    since: datetime
    until: datetime

    def as_dict(self) -> dict:
        return {"since": iso(self.since), "until": iso(self.until)}


def parse_time(text: str | None, name: str) -> datetime | None:
    """ISO 시각을 한국 표준시(시간대 없음, 초 단위)로 읽는다. 시간대가 붙어 있으면 한국 표준시로 바꾼다. 비었으면 `None`.
    읽지 못하면 422 `invalid`."""
    if text is None or str(text).strip() == "":
        return None
    raw = str(text).strip()
    try:
        t = datetime.fromisoformat(raw.replace("Z", "+00:00") if raw.endswith("Z") else raw)
    except ValueError:
        raise Invalid(f"{name}을(를) ISO 시각으로 읽지 못했습니다: {raw[:40]}") from None
    if t.tzinfo is not None:
        t = t.astimezone(clock.KST).replace(tzinfo=None)
    return t.replace(microsecond=0)


def parse_window(query: Mapping[str, Any], *, now: datetime | None = None,
                 default: timedelta = DEFAULT_WINDOW, limit: timedelta = MAX_WINDOW) -> Window:
    """IF-AI-01의 `since`·`until`. 기본 until = 지금(공용 `clock`), since = until − 24시간.
    둘 사이가 48시간을 넘거나 since가 until보다 늦으면 422 `기간초과`."""
    # 기본 until은 밀리초까지 둔다. 초로 자르면 같은 초에 쓰인 기록(`datetime2(3)`)이 빠진다.
    until = parse_time(query.get("until"), "until") or (now or clock.now_ms())
    since = parse_time(query.get("since"), "since") or (until - default)
    if since > until:
        raise Invalid("since가 until보다 늦습니다.", code="기간초과")
    if until - since > limit:
        raise Invalid(f"조회 기간은 {int(limit.total_seconds() // 3600)}시간을 넘을 수 없습니다.", code="기간초과")
    return Window(since, until)


def iso(v: Any) -> Any:
    """응답에 싣는 값: 시각은 초 단위 ISO, 날짜는 ISO 날짜. 그 밖은 그대로."""
    if isinstance(v, datetime):
        return v.replace(microsecond=0).isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return v


# ---------------------------------------------------------------- 칸 종류와 등급·출처

def kinds(*, ident: Iterable[str] = (), partner: Iterable[str] = (), free: Iterable[str] = (),
          ops: Iterable[str] = ()) -> dict[str, str]:
    """칸 이름 → 칸 종류. `kinds(ident=["user_id"], free=["message"], ops=["at"])`.
    같은 칸을 두 종류에 넣으면 오류(정의 실수)."""
    out: dict[str, str] = {}
    for kind, names in ((KIND_IDENT, ident), (KIND_PARTNER, partner), (KIND_FREE, free), (KIND_OPS, ops)):
        for n in names:
            if n in out:
                raise ValueError(f"칸 '{n}'의 종류가 둘입니다({out[n]}, {kind}).")
            out[n] = kind
    return out


def norm_grade(g: Any) -> int:
    """등급 수준 1~4. 읽지 못하면(없음·정수 아님·범위 밖) 3(대외비로 본다, 개요 3.2절)."""
    if isinstance(g, bool) or not isinstance(g, int) or not 1 <= g <= 4:
        return GRADE_SECRET
    return g


def norm_origin(o: Any) -> int | None:
    """출처 1~3. 읽지 못하면 `None`(비워 둔다. 허브가 발주처 제공으로 본다)."""
    if isinstance(o, bool) or not isinstance(o, int) or not 1 <= o <= 3:
        return None
    return o


def apply_grade_rules(item: Mapping[str, Any], fields: Mapping[str, str], *, grade: Any, origin: Any) -> dict | None:
    """항목 하나에 시스템 규칙을 건다. 통제기술이면 `None`(목록에 넣지 않는다), 대외비면 자유글을 비우고 `withheld`.
    정의하지 않은 칸이 있으면 `ValueError`(무엇이 나가는지 칸 목록으로 알 수 있게)."""
    unknown = [k for k in item if k not in fields and k not in AUTO_FIELDS]
    if unknown:
        raise ValueError(f"칸 종류를 정하지 않은 칸: {', '.join(unknown)}")
    g = norm_grade(grade)
    if g == GRADE_CONTROLLED:
        return None
    row = {k: iso(v) for k, v in item.items()}
    withheld = g == GRADE_SECRET
    if withheld:
        for k, kind in fields.items():
            if kind == KIND_FREE and k in row:
                row[k] = None
    row["grade"] = g
    row["origin"] = norm_origin(origin)
    row["withheld"] = withheld
    return row


# ---------------------------------------------------------------- 구역

class Section:
    """IF-AI-01의 구역 하나: 건수 칸들 + 목록(`items`, 필요하면 이름 붙인 목록을 더) + `truncated`.

    - `fields`: 이 구역 항목의 칸 이름 → 종류(`kinds(...)`). 모든 목록이 같은 칸 정의를 쓴다.
    - `grade4_keys`: 통제기술 항목을 셀 건수 칸 이름. 첫 번째가 `add`의 기본값이다. 처음부터 0으로 싣는다.
    - `lists`: 목록 이름. 기본 `("items",)`. 예 ERP 로그인 구역은 `("items", "fail_top", "locked")`.
    목록마다 최신순(`at` 내림차순)으로 최대 `limit`건. 어느 목록이든 넘치면 `truncated` 참.
    """

    def __init__(self, fields: Mapping[str, str], *, grade4_keys: Iterable[str] = ("grade4_count",),
                 lists: Iterable[str] = ("items",), limit: int = MAX_ITEMS):
        for k, v in fields.items():
            if v not in FIELD_KINDS:
                raise ValueError(f"칸 '{k}'의 종류 '{v}'를 모릅니다({', '.join(FIELD_KINDS)} 중 하나).")
        self.fields = dict(fields)
        self.limit = limit
        self.counts: dict[str, Any] = {}
        self.grade4_keys = tuple(grade4_keys)
        for k in self.grade4_keys:
            self.counts[k] = 0
        self.lists: dict[str, list[tuple[datetime | None, int, dict]]] = {n: [] for n in lists}
        self._serial = 0
        self.flags: dict[str, Any] = {}

    def count(self, name: str, n: int = 1) -> None:
        self.counts[name] = int(self.counts.get(name, 0)) + n

    def set(self, name: str, value: Any) -> None:
        """건수 칸이나 구역 표시(예 `mfa_supported`)를 정한다."""
        self.counts[name] = iso(value)

    def add(self, item: Mapping[str, Any], *, grade: Any, origin: Any, at: datetime | None = None,
            grade4_key: str | None = None, into: str = "items") -> bool:
        """항목을 더한다. 통제기술이면 목록에 넣지 않고 `grade4_key` 건수만 올리고 `False`.
        `grade`·`origin`은 꼭 넘긴다(모르면 `None`: 등급은 대외비, 출처는 빈 값이 된다)."""
        if into not in self.lists:
            raise ValueError(f"목록 '{into}'이(가) 이 구역에 없습니다.")
        row = apply_grade_rules(item, self.fields, grade=grade, origin=origin)
        if row is None:
            self.count(grade4_key or (self.grade4_keys[0] if self.grade4_keys else "grade4_count"))
            return False
        self._serial += 1
        self.lists[into].append((at, self._serial, row))
        return True

    def to_dict(self) -> dict:
        out: dict[str, Any] = dict(self.counts)
        truncated = False
        for name, rows in self.lists.items():
            # 최신순. 시각이 없는 항목은 뒤로, 같은 시각은 넣은 순서대로
            ordered = sorted(rows, key=lambda r: (r[0] is not None, r[0] or datetime.min, -r[1]), reverse=True)
            if len(ordered) > self.limit:
                truncated = True
            out[name] = [r[2] for r in ordered[: self.limit]]
        out["truncated"] = truncated
        return out

    @staticmethod
    def not_recorded(**extra: Any) -> dict:
        """이 시스템에 원천 기록이 없는 구역(예 ERP의 `access`·`mail`): 빈 목록과 `not_recorded: true`."""
        return {"not_recorded": True, **extra, "items": [], "truncated": False}


def _field_kinds_of(section: Section | Mapping) -> dict[str, str]:
    if isinstance(section, Section):
        return {**section.fields, **AUTO_FIELDS}
    return {}


def envelope(system: str, window: Window, sections: Mapping[str, Section | Mapping], *,
             as_of: datetime | None = None) -> dict:
    """IF-AI-01 응답 봉투 `{system, as_of, window, sections, field_kinds}`. `field_kinds`는 구역 → 칸 → 종류."""
    return {
        "system": system,
        "as_of": iso(as_of or clock.now()),
        "window": window.as_dict(),
        "sections": {n: (s.to_dict() if isinstance(s, Section) else dict(s)) for n, s in sections.items()},
        "field_kinds": {n: _field_kinds_of(s) for n, s in sections.items()},
    }


def record_response(system: str, data: Mapping[str, Any], fields: Mapping[str, str], *,
                    grade: int = GRADE_INTERNAL, origin: int | None = ORIGIN_OWN, as_of: datetime | None = None) -> dict:
    """한 건 응답(IF-AI-02 계정 상태): `{system, as_of, grade, origin, ...자료, field_kinds}`.
    등급이 통제기술이면 만들 수 없다(`ValueError`): 한 건 조회는 사내 자료만 다룬다."""
    row = apply_grade_rules(data, fields, grade=grade, origin=origin)
    if row is None:
        raise ValueError("통제기술 자료는 한 건 응답으로 낼 수 없습니다.")
    return {"system": system, "as_of": iso(as_of or clock.now()), **row,
            "field_kinds": {**dict(fields), **AUTO_FIELDS}}


def page_response(system: str, rows: Iterable[Mapping[str, Any]], fields: Mapping[str, str], *, page: int,
                  total: int, page_size: int = PAGE_SIZE, grade: int = GRADE_INTERNAL, origin: int | None = ORIGIN_OWN,
                  as_of: datetime | None = None, **extra: Any) -> dict:
    """쪽 응답(IF-AI-03 사원 목록): `{system, as_of, page, page_size, total, has_more, items[], field_kinds}`.
    행마다 등급·출처 규칙을 건다(통제기술 행은 빠지고 `grade4_count`로 센다)."""
    items, g4 = [], 0
    for r in rows:
        row = apply_grade_rules(r, fields, grade=grade, origin=origin)
        if row is None:
            g4 += 1
            continue
        items.append(row)
    return {"system": system, "as_of": iso(as_of or clock.now()), "page": page, "page_size": page_size, "total": total,
            "has_more": page * page_size < total, **extra, "grade4_count": g4, "items": items,
            "field_kinds": {**dict(fields), **AUTO_FIELDS}}


def parse_page(query: Mapping[str, Any]) -> int:
    """`page`(1부터). 없으면 1, 정수가 아니거나 1보다 작으면 422 `invalid`."""
    raw = query.get("page")
    if raw in (None, ""):
        return 1
    try:
        p = int(str(raw))
    except ValueError:
        raise Invalid("page는 1 이상의 정수입니다.") from None
    if p < 1:
        raise Invalid("page는 1 이상의 정수입니다.")
    return p


# ---------------------------------------------------------------- 계정 상태와 계정 조치

def common_status(raw: str | None, mapping: Mapping[str, str] = STATUS_MAP_DEFAULT) -> str:
    """시스템 원래 상태 이름 → 공통 이름(사용·잠김·중지·휴면·없음). 계정이 없으면(`None`) `없음`.
    모르는 이름은 `중지`(닫힌 쪽: 허브가 조치할 수 없는 상태로 본다)."""
    if raw is None:
        return STATUS_NONE
    return mapping.get(raw, STATUS_STOPPED)


def raw_statuses(common: str, mapping: Mapping[str, str] = STATUS_MAP_DEFAULT) -> list[str]:
    """공통 이름 → 시스템 원래 이름 목록(예 `사용` → [영구사용, 기간사용])."""
    return [k for k, v in mapping.items() if v == common]


def check_target(emp_no: str | None, other: str | None, what: str = "요청자") -> None:
    """경로의 대상 사번과 요청자 사번이 같아야 한다. 다르면 422 `대상불일치`(허브 실수 방지, 02 2.3·2.4절)."""
    if not emp_no or not other or str(emp_no) != str(other):
        raise Invalid(f"대상 사번({emp_no or '-'})과 {what} 사번({other or '-'})이 다릅니다.", code="대상불일치")


@dataclass(frozen=True)
class ActionRequest:
    """IF-AI-11·12 요청 본문(둘 같음)."""
    approval_no: str
    approver_emp_no: str
    requester_emp_no: str
    reason: str

    def actor(self, account_id: str) -> str:
        """행위자 글: `연동:hubx-to-erp(승인 AP-1)`."""
        return f"연동:{account_id}(승인 {self.approval_no})"

    def detail(self, account_id: str) -> dict:
        """행위자 칸이 없는 계정 변경 기록의 세부(`detail`)에 더할 것. 비밀번호·링크는 넣지 않는다."""
        return {"by": self.actor(account_id), "approval_no": self.approval_no,
                "approver_emp_no": self.approver_emp_no, "requester_emp_no": self.requester_emp_no,
                "reason": self.reason[:200]}


def parse_action(payload: Any, emp_no: str) -> ActionRequest:
    """본문을 읽고 대상(경로 `emp_no`) = 요청자를 확인한다. 칸이 빠지면 422 `invalid`, 다르면 422 `대상불일치`."""
    if not isinstance(payload, dict):
        raise Invalid("본문이 없습니다(approval_no, approver_emp_no, requester_emp_no, reason).")
    vals = {}
    for k in ("approval_no", "approver_emp_no", "requester_emp_no"):
        v = payload.get(k)
        if v in (None, "") or not isinstance(v, (str, int)):
            raise Invalid(f"{k}이(가) 없습니다.")
        vals[k] = str(v)
    reason = payload.get("reason")
    if reason is not None and not isinstance(reason, str):
        raise Invalid("reason은 글이어야 합니다.")
    check_target(emp_no, vals["requester_emp_no"])
    return ActionRequest(reason=reason or "", **vals)


# ---------------------------------------------------------------- IF-AI-04 퇴직자 계정 상태

RETIRED_MAX = 200  # IF-AI-04 한 번에 받는 사번 수의 상한


def parse_emp_nos(payload: Any) -> list[str]:
    """IF-AI-04 본문 `{"emp_nos": [...]}`을 읽는다. 1~200개의 글(또는 정수) 사번, 중복은 처음 것만 남긴다(요청 순서 유지).
    형식이 틀리거나 비었거나 200개를 넘으면(중복 제거 전 기준) 422 `invalid`."""
    if not isinstance(payload, dict) or not isinstance(payload.get("emp_nos"), list):
        raise Invalid('본문은 {"emp_nos": ["사번", ...]} 꼴이어야 합니다.')
    raw = payload["emp_nos"]
    if not raw:
        raise Invalid("emp_nos가 비어 있습니다.")
    if len(raw) > RETIRED_MAX:
        raise Invalid(f"emp_nos는 한 번에 {RETIRED_MAX}개까지입니다(받은 수 {len(raw)}).")
    out: list[str] = []
    for v in raw:
        if isinstance(v, bool) or not isinstance(v, (str, int)) or not str(v).strip() or len(str(v)) > 30:
            raise Invalid("emp_nos의 값은 비어 있지 않은 사번 글이어야 합니다.")
        s = str(v).strip()
        if s not in out:
            out.append(s)
    return out


def retired_item(emp_no: str, *, exists: bool, raw_status: str | None = None, last_login_at: Any = None,
                 mapping: Mapping[str, str] = STATUS_MAP_DEFAULT) -> dict:
    """IF-AI-04 응답 한 줄. 상태는 IF-AI-02와 같은 `common_status`로 만든다. 이름·부서·그룹·비밀번호 날짜는 싣지 않는다.
    계정이 없으면 `exists=false`, `status=None`."""
    if not exists:
        return {"emp_no": emp_no, "exists": False, "status": None, "last_login_at": None}
    return {"emp_no": emp_no, "exists": True, "status": common_status(raw_status, mapping),
            "last_login_at": iso(last_login_at)}


# ---------------------------------------------------------------- IF-AI-09 문서 목록(시스템 간 문서 대사)

DOCS_MAX_ITEMS = 2000  # 기간 조회가 한 번에 돌려주는 건수의 상한(넘으면 `truncated`)
DOCS_MAX_KEYS = 200  # 키 조회가 한 번에 받는 키 수의 상한
DOCS_MAX_WINDOW = timedelta(days=31)


@dataclass(frozen=True)
class DocQuery:
    """IF-AI-09 요청: 기간(`since`·`until`)이나 키(`keys`) 중 하나만 채워진다."""
    kind: str
    since: datetime | None
    until: datetime | None
    keys: list[str] | None


def parse_doc_query(payload: Any, kinds_allowed: Iterable[str]) -> DocQuery:
    """IF-AI-09 본문을 읽는다. `kind`는 그 시스템이 가진 값(`kinds_allowed`)이어야 하고, 기간(`since`·`until`)과 `keys`는
    정확히 하나만 와야 한다. 기간은 until > since이고 31일 이하, 키는 1~200개(중복은 처음 것만, 요청 순서). 어긋나면 422 `invalid`."""
    allowed = tuple(kinds_allowed)
    if not isinstance(payload, dict):
        raise Invalid('본문은 {"kind": ..., "since": ..., "until": ...} 또는 {"kind": ..., "keys": [...]} 꼴이어야 합니다.')
    kind = payload.get("kind")
    if kind not in allowed:
        raise Invalid(f"kind는 {', '.join(allowed)} 중 하나여야 합니다.")
    has_window = payload.get("since") is not None or payload.get("until") is not None
    has_keys = payload.get("keys") is not None
    if has_window == has_keys:
        raise Invalid("기간(since·until)과 keys 중 하나만 보내야 합니다.")
    if has_keys:
        raw = payload["keys"]
        if not isinstance(raw, list) or not raw:
            raise Invalid("keys는 비어 있지 않은 목록이어야 합니다.")
        if len(raw) > DOCS_MAX_KEYS:
            raise Invalid(f"keys는 한 번에 {DOCS_MAX_KEYS}개까지입니다(받은 수 {len(raw)}).")
        keys: list[str] = []
        for v in raw:
            if isinstance(v, bool) or not isinstance(v, (str, int)) or not str(v).strip() or len(str(v)) > 60:
                raise Invalid("keys의 값은 비어 있지 않은 문서 번호 글이어야 합니다.")
            k = str(v).strip()
            if k not in keys:
                keys.append(k)
        return DocQuery(kind, None, None, keys)
    since, until = parse_time(payload.get("since"), "since"), parse_time(payload.get("until"), "until")
    if since is None or until is None:
        raise Invalid("기간 조회는 since와 until을 모두 보내야 합니다.")
    if until <= since:
        raise Invalid("until은 since보다 늦어야 합니다.")
    if until - since > DOCS_MAX_WINDOW:
        raise Invalid(f"조회 기간은 {DOCS_MAX_WINDOW.days}일을 넘을 수 없습니다.")
    return DocQuery(kind, since, until, None)


def doc_response(rows: Iterable[tuple[str, str | None, int | None, datetime | None]], *, truncated: bool = False) -> dict:
    """IF-AI-09 응답 `{"items": [{key, status, seq, at}], "truncated": bool}`. 문서 번호·상태·순번·기준 시각만 싣는다(품목·수량·사람·금액은 없다)."""
    return {"items": [{"key": k, "status": st, "seq": None if q is None else int(q), "at": iso(at)} for k, st, q, at in rows],
            "truncated": bool(truncated)}


__all__ = [
    "DOCS_MAX_ITEMS", "DOCS_MAX_KEYS", "DOCS_MAX_WINDOW", "DocQuery", "parse_doc_query", "doc_response",
    "GRADE_PUBLIC", "GRADE_INTERNAL", "GRADE_SECRET", "GRADE_CONTROLLED", "ORIGIN_OWN", "ORIGIN_CLIENT", "ORIGIN_LICENSOR",
    "KIND_IDENT", "KIND_PARTNER", "KIND_FREE", "KIND_OPS", "FIELD_KINDS", "MAX_ITEMS", "PAGE_SIZE",
    "STATUS_ACTIVE", "STATUS_LOCKED", "STATUS_STOPPED", "STATUS_DORMANT", "STATUS_NONE", "COMMON_STATUSES",
    "STATUS_MAP_DEFAULT", "STATUS_MAP_PMS",
    "Window", "parse_time", "parse_window", "iso", "kinds", "norm_grade", "norm_origin", "apply_grade_rules",
    "Section", "envelope", "record_response", "page_response", "parse_page",
    "common_status", "raw_statuses", "check_target", "ActionRequest", "parse_action", "mask_email",
    "RETIRED_MAX","parse_emp_nos", "retired_item",
]
