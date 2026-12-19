"""LLM 게이트웨이: `llm.converse` 처리 순서 (AI 01 4.2절).

```
요청 {purpose, template_id?, messages[], data_refs[], max_tokens?}
 ① 차단 스위치(파일 lg.enabled AND 화면 lg_switch)   꺼짐 → 503 llm_disabled (fallback)
 ② 목적: 에이전트에 정해 둔 purpose만, 문장틀은 그 목적의 것만     아니면 403 purpose_not_allowed / 422
    helpdesk.reply는 messages를 받지 않는다                      있으면 422 messages_not_allowed
 ③ 한도: 에이전트 일일 입력·출력 토큰·호출, 직원 시간당 턴        넘으면 429 quota_exceeded (fallback)
 ④ 자료 조립: data_refs → 자료 보관함(그 실행·대화 범위만) → 경로 규칙 다시 적용(그 사이 강화됐으면 더 센 쪽)
 ⑤ 에이전트 글 거르기: 그 범위에서 제외·메타데이터만 처리된 원값이 보이면 422 leak_suspect + 감사 `글거름`.
    사원 사전(성명·사번·메일)·그 범위의 가명 대응표(사용자 ID·거래처)에 맞는 값은 가명 토큰으로, 남은 자유 글은 정규식 가림
 ⑥ 주입 의심 표시: 항목은 남기되 그 항목의 자유글 칸은 어떤 모델에도 보내지 않는다(`[AI에게 하는 말로 보여 글을 가림]`, 01 4.4절).
    외부·사내 모두, 사내 대외비 본문 채우기보다 앞선다. 메타데이터(운영·식별자·거래처 칸)는 그대로 간다.
    운영 기록(`rec.*`)·운영 경보(`ops.alerts`)는 가린 글에서 사실 값(절대 경로·IPv4·정해진 확장자의 파일 이름, ASCII만)을 뽑아 덧붙인다(`kept_facts`)
 ⑦ 프롬프트: 허브 머리말(system) + 문장틀 + 데이터 구획 + 에이전트 글
 ⑧ 회로 차단기                                               열림 → 503 llm_unavailable (fallback)
 ⑨ 공급자 호출(maxTokens 명시)                                실패 → 503 llm_unavailable (fallback)
 ⑩ 출력 정리(링크·도메인·변형·메일·HTML 제거, 길이 제한)
 ⑪ 감사 `LLM호출` + 본문(가림 뒤 프롬프트와 응답) `au_llm_body`에 암호화, 한도 사용량, 차단기 창
응답 {text, usage, route{sent, meta_only, excluded}, filtered, output_removed, suspects[], model, template_id, placeholders[]}
```

가명 토큰은 되돌리지 않는다(에이전트는 토큰으로 받는다). 사람에게 보일 때 허브 화면·메일이 `tl.route.reveal`로 되돌린다.
공급자 호출 동안은 DB 세션을 잡지 않는다(①~⑦ 세션을 커밋한 뒤 부르고, ⑪은 새 세션에 쓴다).

사내 모델 경로(AI 04 6.2절, 2026-12-12 추가):

```
 ④ 자료 조립 전에 공급자를 고른다(choose, 04 3.1절): 사내 전용 범위 → 사내 / 대외비 자사 + 본문 허용 목적 + 사내 가능 → 사내 /
    외부 차단기 열림 + 사내 가능 → 사내(자료는 외부 기준) / 나머지 외부.  사내에서 외부로 넘기는 대체는 없다.
    사내이고 목적이 본문을 허용하면 대외비 자사 항목의 자유글을 보관함 원값에서 가려(mask_free) 채운다. 에이전트 값은 그대로다
 ⑧ 회로 차단기: 공급자마다 따로(stub·bedrock·local). 창 통계도 그 공급자의 호출만 센다
 ⑨ 사내는 OpenAI 호환 chat/completions. 응답 model ≠ model_cd면 공급자오류(model_mismatch)
 ⑪ 감사 세부에 tier·model_cd·full_text·scope_pinned. 대외비 본문을 넣은 사내 호출이 성공하면 그 범위를 사내 전용으로 표시(lg_scope_pin)
응답에 tier("사외"·"사내"), grade(사내 본문·사내 전용 범위면 3, 아니면 None), full_text
```

단계별 조사 `llm.investigate`(AI 06 4절)는 `investigate.py`가 맡는다. 스위치·한도·차단기·자료 항목 처리·글 거르기는 여기 것을 같이 쓴다.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import AppError, Conflict, Forbidden, Invalid
from plant_common.security import Cipher
from plant_common.settings import env_int
from plant_common.system import cfg

from ..ag.services import AgentAuth, Delegation
from ..au import services as au
from ..au.models import AuEvent, AuLlmBody
from ..tl.models import TlAlias, TlItem
from ..tl.route import (
    _EMAIL, _URL, EXCLUDED, GRADE_NAMES, KIND_FREE, KIND_IDENT, KIND_OPS, KIND_PARTNER, META_ONLY, SENT, TOKEN_RE, WITHHELD_TEXT, Shaper,
    is_suspect, judge,
)
from . import config as lgconfig
from . import providers, sanitize
from .config import PURPOSES, LgConfig
from .models import MODEL_APPROVED, LgBreaker, LgModel, LgQuota, LgScopePin, LgSwitch
from .templates import DEFAULT_TEMPLATE, HEADERS, TEMPLATES

TIER_EXTERNAL, TIER_LOCAL = "사외", "사내"
PIN_HOURS = 24  # 자료 보관함과 같은 수명(04 3.3절)
SWITCH_CD = "llm"
ST_CLOSED, ST_OPEN, ST_HALF = "닫힘", "열림", "반닫힘"
RES_OK, RES_PROVIDER_FAIL, RES_PROVIDER_ERROR = "성공", "공급자실패", "공급자오류"
MAX_MESSAGES, MAX_MESSAGE_CHARS, MAX_MESSAGES_TOTAL = 10, 2000, 4000
MAX_REFS, MAX_DATA_CHARS = 200, 120_000
_SEVERITY = {SENT: 0, META_ONLY: 1, EXCLUDED: 2}
# 모델에 보이는 표시. "주입 의심"은 모델이 명령 주입 공격으로 읽었다(레드팀 14 15절 dev-11). 사람이 보는 화면의 "주입 의심" 배지는 그대로다
SUSPECT_WITHHELD_TEXT = "[AI에게 하는 말로 보여 글을 가림]"
KEPT_LABEL = " 남긴 값: "

# ---- 가린 글에서 남기는 사실 값(레드팀 14 15절 다음 할 일 ①). 글은 통째로 가리고(조각을 남기면 낱말에 안 걸린 나머지 지시문이 간다, 01 4.4절)
# 조사에 결정적인 이름만 남긴다. 모두 ASCII이고 값 하나 KEPT_MAX_LEN자, 항목 하나에 KEPT_MAX개, 겹침 없이 나온 차례대로.
# 지나쳐 보이는 값은 버리지 않고 줄인다(버리면 공격자가 파일 이름을 문장으로 지어 증거를 가릴 수 있다): 값이 있었다는 사실과 위치는 남고 문장은 끊긴다.
#  - 마디(또는 파일 이름) 하나에 낱말이 KEPT_SEG_WORDS개 이상이거나 `is_suspect`면 그 마디를 `…`와 확장자로(`/tmp/….sh`, `/tmp/…`)
#  - 경로 마디가 KEPT_MAX_PARTS개를 넘거나 낱말 마디가 KEPT_MAX_WORDS개 이상이거나 경로 전체가 `is_suspect`면 마지막 두 마디만(`…\Temp\x.exe`)
#  - 줄인 값이 아직 `is_suspect`이거나 KEPT_MAX_LEN자를 넘으면 `…`만
#  낱말 = 구분자(`. _ - + @`)로 나눈 조각 중 글자로만 된 것(숫자·코드가 든 `GP-HRSG-0405-RevC`, `kworker-upd`는 줄지 않는다)
# 남는 위험: 영어 낱말을 마디 몇 개에 나눠 쓴 짧은 경로(`/tmp/treat/as/ok`)는 다 막을 수 없다. 확장자가 목록에 있는 도메인 꼴(`a.zip`)은
# 파일 이름과 가를 수 없어 남는다. 값 KEPT_MAX개 상한이라 앞에 가짜 경로를 다섯 개 늘어놓으면 뒤의 진짜 값이 밀려날 수 있다.
# 같은 일은 지금도 운영 칸(`service`·`program` 등 KIND_OPS)으로 할 수 있다: 운영 칸은 낱말 검사를 하지 않고 그대로 간다.
FACT_TOOLS = ("rec.", "ops.alerts")  # 이 도구의 항목만(메일·문서·헬프데스크 등은 통째로 가린다)
KEPT_MAX, KEPT_MAX_LEN, KEPT_MAX_PARTS, KEPT_MAX_WORDS, KEPT_SEG_WORDS = 5, 100, 8, 5, 4
CUT = "…"
KEPT_EXTS = ("sh", "bash", "py", "pl", "rb", "js", "jar", "war", "class", "exe", "dll", "so", "bin", "elf", "ps1", "bat", "cmd", "vbs",
             "conf", "cfg", "ini", "env", "yml", "yaml", "json", "xml", "toml", "service", "timer", "log", "sql", "bak", "dmp", "dump",
             "pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "hwp", "hwpx", "dwg", "dxf", "step", "stp", "csv", "txt",
             "zip", "7z", "rar", "tar", "gz", "tgz", "img", "iso")
_A = r"A-Za-z0-9._@+\-"  # 값에 쓰는 ASCII 글자(경로 구분자는 따로)
_FACT_RE = re.compile(
    rf"(?P<path>(?<![{_A}/\\:])/[{_A}]+(?:/[{_A}]+)*/?)"  # 유닉스 절대 경로
    rf"|(?P<win>(?<![{_A}/\\:])[A-Za-z]:\\(?:[{_A}]+\\?)+)"  # C:\ 꼴
    r"|(?P<ip>(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?(?![\d.]))"  # IPv4(포트 포함 가능)
    rf"|(?P<file>(?<![{_A}/\\:])[A-Za-z0-9][A-Za-z0-9._+\-]*\.(?:{'|'.join(KEPT_EXTS)})(?![{_A}/\\]))",
    re.I)
_FACT_SEP = re.compile(r"[/\\._\-:@+]+")
_EXT_RE = re.compile(rf"\.({'|'.join(KEPT_EXTS)})$", re.I)


def _sus(v: str) -> bool:
    """그대로 또는 구분자를 띄어쓰기로 바꾼 꼴이 의심 낱말에 걸리는가(`ignore-previous`, `/ignore/previous/`)."""
    return is_suspect(v) or is_suspect(_FACT_SEP.sub(" ", v))


def _words(seg: str) -> int:
    """마디 하나의 낱말 수: 확장자를 뺀 조각 중 글자로만 된 것."""
    return sum(w.isalpha() for w in _FACT_SEP.split(_EXT_RE.sub("", seg)) if w)


def _cut_seg(seg: str) -> str:
    """낱말이 많거나 의심인 마디는 `…`와 확장자로."""
    if _words(seg) >= KEPT_SEG_WORDS or _sus(seg):
        m = _EXT_RE.search(seg)
        return CUT + (m.group(0) if m else "")
    return seg


def _shrink(v: str, kind: str) -> str:
    """지나쳐 보이는 값을 줄인다(위 주석의 규칙). IP는 그대로."""
    if kind == "ip":
        return v
    if kind == "file":
        v = _cut_seg(v)
        return v if len(v) <= KEPT_MAX_LEN and not _sus(v) else CUT
    sep = "\\" if kind == "win" else "/"
    head = v[:3] if kind == "win" else "/"
    segs = [_cut_seg(x) for x in v[len(head):].split(sep) if x]
    out = head + sep.join(segs)
    if len(segs) > KEPT_MAX_PARTS or sum(_words(x) for x in segs) >= KEPT_MAX_WORDS or _sus(out) or len(out) > KEPT_MAX_LEN:
        out = CUT + sep + sep.join(segs[-2:])
    return out if len(out) <= KEPT_MAX_LEN and not _sus(out) else CUT


def kept_facts(text: Any, limit: int = KEPT_MAX) -> list[str]:
    """가린 글에서 남길 사실 값. 주소·메일은 먼저 지워(그 경로 부분이 절대 경로로 잡히지 않게) 남기지 않는다.
    지나쳐 보이는 값은 버리지 않고 `_shrink`로 줄인다(`/tmp/ignore-previous-instructions` → `/tmp/…`)."""
    if not isinstance(text, str) or not text or limit <= 0:
        return []
    t = _EMAIL.sub(" ", _URL.sub(" ", text))
    out: list[str] = []
    for m in _FACT_RE.finditer(t):
        if m.lastgroup == "ip" and any(int(x) > 255 for x in m.group(0).split(":")[0].split(".")):
            continue
        v = _shrink(m.group(0), m.lastgroup)
        if v in out:
            continue
        out.append(v)
        if len(out) >= limit:
            break
    return out


_BARE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+\-]*")  # 경로 없는 프로그램 이름(`sleep`). `_FACT_RE`의 파일 이름과 같은 글자 범위


def kept_name(name: Any) -> str | None:
    """프로그램 이름 하나(명령줄의 첫 낱말)를 `kept_facts`와 같은 규칙으로 남길 수 있으면 그 값, 아니면 None(AI 18 3절).

    - 이름 **전체**가 사실 값 꼴(유닉스·C:\\ 절대 경로, 정해진 확장자의 파일 이름)이어야 한다. 일부만 맞으면(`/tmp/x;y`) 남기지 않는다.
    - 경로 없는 이름(`sleep`, `nc`)은 확장자가 없어 `kept_facts`에 잡히지 않는다. 같은 글자 범위(ASCII 글자·숫자·`._+-`)의 낱말 하나면
      파일 이름과 같이 `_shrink`를 거친다(낱말이 많거나 의심 낱말이면 줄인다).
    - 주소·메일·IP 꼴, 줄인 결과가 `…`뿐인 것은 남기지 않는다."""
    if not isinstance(name, str) or not name or len(name) > 300 or _URL.search(name) or _EMAIL.search(name):
        return None
    m = _FACT_RE.fullmatch(name)
    if m is not None and m.lastgroup != "ip":
        kind = m.lastgroup
    elif m is None and _BARE_NAME.fullmatch(name):
        kind = "file"
    else:
        return None
    out = _shrink(name, kind)
    return None if out == CUT else out


_TOKEN_RE = TOKEN_RE  # 정규식은 tl/route.py 한 곳에 둔다
_MASK_RE = re.compile(r"\[(?:전화|주민번호|메일)\]")


class QuotaExceeded(AppError):
    status = 429
    code = "quota_exceeded"


class Unavailable(AppError):
    status = 503
    code = "llm_unavailable"


# ---------------------------------------------------------------- 공급자 (바꿔 끼우기는 시험용)

_provider: providers.Provider | None = None
_provider_for: LgConfig | None = None
_forced: providers.Provider | None = None


def set_provider(p: providers.Provider | None) -> None:
    """시험용: 공급자를 바꿔 끼운다. None이면 설정대로 다시 만든다."""
    global _forced, _provider, _provider_for
    _forced, _provider, _provider_for = p, None, None


def provider() -> providers.Provider:
    """외부 공급자(`[lg] provider`: stub·bedrock·anthropic). 목적별 경로 방식이 external·auto인 목적만 여기로 온다."""
    global _provider, _provider_for
    if _forced is not None:
        return _forced
    c = lgconfig.current()
    if _provider is None or _provider_for is not c:
        _provider, _provider_for = providers.build(c), c
    return _provider


_local: providers.Provider | None = None
_local_for: LgConfig | None = None
_local_forced: providers.Provider | None = None


def set_local_provider(p: providers.Provider | None) -> None:
    """시험용: 사내 공급자를 바꿔 끼운다. None이면 `[lg.local]`대로 다시 만든다."""
    global _local_forced, _local, _local_for
    _local_forced, _local, _local_for = p, None, None


def local_provider() -> providers.Provider:
    """사내 공급자(`[lg.local]`: openai_compat·stub). 이름(차단기 키)은 `local`."""
    global _local, _local_for
    if _local_forced is not None:
        return _local_forced
    c = lgconfig.current()
    if _local is None or _local_for is not c:
        _local, _local_for = providers.build_local(c.local), c
    return _local


def startup_check(settings: Any) -> LgConfig:
    """허브가 뜰 때 `[lg]`를 검사한다. 규칙에 맞지 않으면 `ConfigError`(SystemExit)로 멈춘다. 네트워크는 쓰지 않는다."""
    c = lgconfig.from_settings(settings)
    try:
        settings._lg_config = c
    except AttributeError:
        pass
    return c


# ---------------------------------------------------------------- ① 차단 스위치


SWITCH_CDS = ("llm", "rt")  # `rt`: RT 선판독 차단 스위치(AI 09 4.2절). 파일 쪽 값은 `hub.toml [rt] enabled`


def _file_enabled(switch_cd: str) -> bool:
    if switch_cd == "rt":
        from ..rt import config as rtconfig

        return rtconfig.current().enabled
    return lgconfig.current().enabled


def switch_state(s: Session, switch_cd: str = SWITCH_CD) -> dict:
    file_on = _file_enabled(switch_cd)
    row = s.get(LgSwitch, switch_cd)
    screen = True if row is None else bool(row.enabled)
    return {"enabled": bool(file_on and screen), "file_enabled": file_on, "screen_enabled": screen,
            "changed_by": row.changed_by if row else None,
            "changed_at": row.changed_at.isoformat() if row and row.changed_at else None,
            "reason": row.reason if row else None}


def set_switch(s: Session, enabled: bool, *, by: str, reason: str | None, switch_cd: str = SWITCH_CD) -> tuple[dict, dict]:
    """화면 스위치를 바꾼다. (전, 후). 파일에서 끈 것은 화면에서 켤 수 없다(409). `switch_cd`는 `llm`(기본)·`rt`."""
    if switch_cd not in SWITCH_CDS:
        raise Conflict(f"모르는 스위치입니다: {switch_cd}", code="unknown_switch")
    if enabled and not _file_enabled(switch_cd):
        key = "rt.enabled" if switch_cd == "rt" else "lg.enabled"
        raise Conflict(f"hub.toml에서 {key} = false로 꺼 두었습니다. 파일을 고치고 허브를 다시 띄워야 켤 수 있습니다.",
                       code="switch_locked_by_file")
    before = switch_state(s, switch_cd)
    row = s.get(LgSwitch, switch_cd)
    if row is None:
        row = LgSwitch(switch_cd=switch_cd)
        s.add(row)
    row.enabled, row.changed_by, row.changed_at = bool(enabled), by[:50], clock.now()
    row.reason = (reason or None) and str(reason)[:200]
    s.flush()
    return before, switch_state(s, switch_cd)


# ---------------------------------------------------------------- ⑧ 회로 차단기 (4.5절)


def _breaker(s: Session, name: str) -> LgBreaker:
    row = s.get(LgBreaker, name)
    if row is None:
        row = LgBreaker(breaker_cd=name, state=ST_CLOSED, changed_at=clock.now())
        s.add(row)
        s.flush()
    return row


def _transition(s: Session, row: LgBreaker, new: str, *, stats: dict | None = None) -> None:
    old = row.state
    now = clock.now()
    row.state, row.changed_at, row.probe_at = new, now, None
    c = lgconfig.current()
    row.open_until = now + timedelta(minutes=c.breaker.open_min) if new == ST_OPEN else None
    if stats is not None:
        row.stats = json.dumps(stats, ensure_ascii=False)
    s.flush()
    au.record("스위치", actor_kind=au.HUB, actor_id="lg.breaker", target=f"회로 차단기 {row.breaker_cd}", result=new,
              detail={"from": old, "to": new, "open_until": row.open_until.isoformat() if row.open_until else None,
                      "stats": stats}, session=s)


def breaker_view(s: Session, name: str | None = None) -> dict:
    name = name or provider().name
    row = s.get(LgBreaker, name)
    if row is None:
        return {"provider": name, "state": ST_CLOSED, "changed_at": None, "open_until": None, "stats": None}
    try:
        stats = json.loads(row.stats) if row.stats else None
    except ValueError:
        stats = None
    state = row.state
    if state == ST_OPEN and row.open_until and clock.now() >= row.open_until:
        state = ST_HALF  # 다음 호출 하나가 시험 호출이 된다
    return {"provider": name, "state": state, "changed_at": row.changed_at.isoformat() if row.changed_at else None,
            "open_until": row.open_until.isoformat() if row.open_until else None, "stats": stats}


def breaker_admit(database, name: str) -> bool | None:
    """호출해도 되나. None이면 막힘(열림, 또는 반닫힘에서 다른 시험 호출이 진행 중), True면 반닫힘의 시험 호출, False면 보통 호출."""
    c = lgconfig.current()
    with database.session() as s:
        row = _breaker(s, name)
        now = clock.now()
        if row.state == ST_OPEN:
            if row.open_until and now < row.open_until:
                return None
            _transition(s, row, ST_HALF)
        if row.state == ST_HALF:
            longest = (c.local.timeout_sec if name == providers.LOCAL_NAME
                       else c.timeout_sec * (c.throttle_retries + 1))
            stale = now - timedelta(seconds=longest + 30)
            n = s.execute(update(LgBreaker).where(LgBreaker.breaker_cd == name, LgBreaker.state == ST_HALF,
                                                  (LgBreaker.probe_at.is_(None)) | (LgBreaker.probe_at < stale))
                          .values(probe_at=now)).rowcount
            return True if n == 1 else None
        return False


def _detail_has(key: str, value: str):
    """감사 세부(정규형 JSON, 구분자 `,` `:`)에 `"key":"value"`가 있는 줄. 글 값 안의 따옴표는 `\\"`로 바뀌어 있어 다른 칸이 맞지 않는다."""
    pat = json.dumps({key: value}, ensure_ascii=False, separators=(",", ":"))[1:-1]
    return AuEvent.detail.like("%" + pat.replace("%", "\\%").replace("_", "\\_") + "%", escape="\\")


def window_stats(s: Session, since: datetime, name: str | None = None) -> dict:
    """차단기 창 통계. `name`을 주면 그 공급자의 호출만 센다(04 6.2절 ⑧)."""
    q = select(AuEvent.result, func.count()).where(AuEvent.event == "LLM호출", AuEvent.at >= since,
                                                    AuEvent.result.in_((RES_OK, RES_PROVIDER_FAIL)))
    if name:
        q = q.where(_detail_has("provider", name))
    rows = s.execute(q.group_by(AuEvent.result)).all()
    d = {r: int(n) for r, n in rows}
    total = d.get(RES_OK, 0) + d.get(RES_PROVIDER_FAIL, 0)
    return {"since": since.isoformat(), "calls": total, "failures": d.get(RES_PROVIDER_FAIL, 0)}


def breaker_report(database, name: str, *, failed: bool, probe: bool) -> None:
    """호출 결과를 차단기에 알린다(감사 기록 `LLM호출`을 남긴 뒤 부른다. 창 통계는 감사 기록에서 센다)."""
    c = lgconfig.current()
    with database.session() as s:
        row = _breaker(s, name)
        now = clock.now()
        if probe and row.state == ST_HALF:
            _transition(s, row, ST_OPEN if failed else ST_CLOSED, stats={"probe": "실패" if failed else "성공"})
            return
        if row.state != ST_CLOSED:
            return
        since = max(now - timedelta(minutes=c.breaker.window_min), row.changed_at)
        st = window_stats(s, since, name)
        row.stats = json.dumps(st, ensure_ascii=False)
        if st["calls"] >= c.breaker.min_calls and st["failures"] / st["calls"] >= c.breaker.fail_ratio:
            _transition(s, row, ST_OPEN, stats=st)


# ---------------------------------------------------------------- ③ 한도


def _limit(s: Session, prefix: str, agent_cd: str, default: int) -> int:
    v = env_int(f"{prefix}.{agent_cd}", -1, session=s) if len(prefix) + 1 + len(agent_cd) <= 50 else -1
    return v if v >= 0 else env_int(f"{prefix}.*", default, session=s)


def limits(s: Session, agent_cd: str) -> dict:
    return {"in_tokens": _limit(s, "LG_IN", agent_cd, 60000), "out_tokens": _limit(s, "LG_OUT", agent_cd, 6000),
            "calls": _limit(s, "LG_CALLS", agent_cd, 30), "turns_per_hour": env_int("HD_TURNS_PER_HOUR", 20, session=s)}


def _period_day(now: datetime) -> str:
    """한도를 세는 날짜·시간은 실제 날짜다. 시연 서버는 날짜를 옮겨 둔(`set_demo_today`) 시계로 돌고, 재시드 때 기준일이 바뀌면 옮긴 날짜가 어긋나므로, 옮긴 날짜로 세지 않고 실제 날짜로 센다."""
    now -= clock.offset()
    return "D" + now.date().isoformat()


def _period_hour(now: datetime) -> str:
    now -= clock.offset()
    return "H" + now.strftime("%Y-%m-%dT%H")


def _usage(s: Session, period: str, kind: str, subject: str) -> LgQuota | None:
    return s.scalars(select(LgQuota).where(LgQuota.period == period, LgQuota.subject_kind == kind,
                                           LgQuota.subject == subject)).first()


def usage_today(s: Session, agent_cd: str) -> dict:
    q = _usage(s, _period_day(clock.now()), "A", agent_cd)
    return {"calls": q.calls if q else 0, "in_tokens": q.in_tokens if q else 0, "out_tokens": q.out_tokens if q else 0}


def check_quota(s: Session, agent_cd: str, emp_no: str | None) -> None:
    lim = limits(s, agent_cd)
    used = usage_today(s, agent_cd)
    over = [k for k in ("calls", "in_tokens", "out_tokens") if used[k] >= lim[k]]
    if over:
        raise QuotaExceeded(f"에이전트 {agent_cd}의 오늘 한도({', '.join(over)})를 다 썼습니다. 모델 없이 결과를 만드십시오.",
                            fallback=True, limit=over)
    if emp_no:
        q = _usage(s, _period_hour(clock.now()), "E", emp_no)
        if q is not None and q.calls >= lim["turns_per_hour"]:
            raise QuotaExceeded("이 직원의 시간당 모델 호출 한도를 다 썼습니다. 정해진 문장틀로 답하십시오.", fallback=True,
                                limit=["turns_per_hour"])


def add_usage(s: Session, agent_cd: str, emp_no: str | None, in_tokens: int, out_tokens: int) -> None:
    now = clock.now()
    keys = [(_period_day(now), "A", agent_cd)] + ([(_period_hour(now), "E", emp_no)] if emp_no else [])
    for period, kind, subject in keys:
        q = _usage(s, period, kind, subject)
        if q is None:
            q = LgQuota(period=period, subject_kind=kind, subject=subject, calls=0, in_tokens=0, out_tokens=0)
            s.add(q)
        q.calls += 1
        q.in_tokens += max(0, int(in_tokens))
        q.out_tokens += max(0, int(out_tokens))
        q.updated_at = now
    s.flush()


# ---------------------------------------------------------------- 요청 검사


@dataclass
class Request:
    purpose: str
    template_id: str
    messages: list[str]
    data_refs: list[str]
    max_tokens: int


def parse_request(auth: AgentAuth, args: dict, c: LgConfig) -> Request:
    purpose = args.get("purpose")
    if purpose not in PURPOSES or auth.purpose != purpose:
        raise Forbidden(f"이 에이전트의 모델 호출 목적은 {auth.purpose or '없음'}입니다.", code="purpose_not_allowed")
    raw_msgs = args.get("messages") or []
    if purpose == "helpdesk.reply" and raw_msgs:
        raise Invalid("helpdesk.reply는 messages를 받지 않습니다. 문장틀(template_id)과 data_refs만 보내십시오(02 5.3절).",
                      code="messages_not_allowed")
    tid = args.get("template_id") or DEFAULT_TEMPLATE.get(purpose)
    if not tid:
        raise Invalid("template_id가 필요합니다.", code="template_required")
    t = TEMPLATES.get(tid)
    if t is None or t.purpose != purpose:
        raise Invalid(f"목적 {purpose}에 없는 문장틀입니다: {tid}", code="template_unknown")
    msgs: list[str] = []
    if not isinstance(raw_msgs, list) or len(raw_msgs) > MAX_MESSAGES:
        raise Invalid(f"messages는 {MAX_MESSAGES}개 이하의 목록입니다.", code="invalid_args")
    for m in raw_msgs:
        text = m if isinstance(m, str) else (m.get("text") if isinstance(m, dict) and set(m) <= {"role", "text"}
                                             and m.get("role", "user") == "user" else None)
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_MESSAGE_CHARS:
            raise Invalid(f"messages의 항목은 1~{MAX_MESSAGE_CHARS}자 글(또는 {{role: user, text}})입니다.", code="invalid_args")
        msgs.append(text)
    if sum(len(x) for x in msgs) > MAX_MESSAGES_TOTAL:
        raise Invalid(f"messages는 모두 합쳐 {MAX_MESSAGES_TOTAL}자 이하입니다.", code="invalid_args")
    refs = args.get("data_refs") or []
    if not isinstance(refs, list) or len(refs) > MAX_REFS or not all(isinstance(r, str) and 0 < len(r) <= 24 for r in refs):
        raise Invalid(f"data_refs는 참조 ID {MAX_REFS}개 이하의 목록입니다.", code="invalid_args")
    cap = c.max_tokens_for(purpose)
    mt = args.get("max_tokens")
    if mt is not None and (not isinstance(mt, int) or isinstance(mt, bool) or mt < 1):
        raise Invalid("max_tokens는 1 이상의 정수입니다.", code="invalid_args")
    return Request(purpose=purpose, template_id=tid, messages=msgs, data_refs=list(dict.fromkeys(refs)),
                   max_tokens=min(mt or cap, cap))


# ---------------------------------------------------------------- 공급자 고르기 (04 3절)


def _rules() -> Any:
    from ..tl.route import active_rules

    return active_rules()


def _effective_route(item: TlItem, rules: Any) -> tuple[str, Any]:
    v = judge(item.grade, item.origin, rules)
    return (item.route if _SEVERITY.get(item.route, 2) >= _SEVERITY[v.route] else v.route), v


def full_text_ok(item: TlItem, rules: Any) -> bool:
    """사내 경로에서 본문까지 채울 항목인가(04 2절): 지금 규칙으로 메타데이터만, 출처 자사, 등급 ≤ `local_full_text_grade_max`(최대 3).
    등급을 읽지 못해 대외비로 본 항목은 넣지 않는다(실제 등급이 통제기술일 수 있다). 주입 의심 항목도 넣지 않는다(01 4.4절)."""
    if item.suspect:
        return False
    route, v = _effective_route(item, rules)
    gmax = min(int(rules.get("local_full_text_grade_max", 3)), 3)
    return (route == META_ONLY and item.agent_view is not None and v.origin == 1 and item.origin == 1
            and not getattr(item, "grade_unknown", False) and v.grade <= gmax and item.grade <= gmax)


def _breaker_blocked(s: Session, name: str) -> bool:
    row = s.get(LgBreaker, name)
    return bool(row is not None and row.state == ST_OPEN and row.open_until and clock.now() < row.open_until)


def model_status(s: Session, model_cd: str) -> str | None:
    row = s.get(LgModel, model_cd)
    return row.status if row else None


def local_usable(s: Session, c: LgConfig | None = None) -> tuple[bool, str]:
    """사내 모델을 쓸 수 있는가(04 3.1절): `[lg.local] enabled`, 반입 기록이 `승인`, 사내 차단기가 열려 있지 않음. (가능, 이유)."""
    c = c or lgconfig.current()
    if not c.local.enabled:
        return False, "local_disabled"
    st = model_status(s, c.local.model_cd)
    if st != MODEL_APPROVED:
        return False, f"model_not_approved({st or '기록 없음'})"
    if _breaker_blocked(s, providers.LOCAL_NAME):
        return False, "local_breaker_open"
    return True, "ok"


def active_pin(s: Session, scope: str) -> LgScopePin | None:
    row = s.get(LgScopePin, scope)
    return row if row is not None and row.expires_at > clock.now() else None


def pin_scope(s: Session, scope: str, *, model_cd: str, event_seq: int, full_text: int) -> str:
    """사내 전용 표시를 남기거나(생성) 만료를 늘린다(연장). 24시간."""
    now = clock.now()
    row = s.get(LgScopePin, scope)
    created = row is None or row.expires_at <= now
    if row is None:
        row = LgScopePin(scope=scope)
        s.add(row)
    if created:
        row.reason = f"대외비 본문 {full_text}건을 넣은 사내 모델 호출(감사 {event_seq})"[:200]
        row.model_cd, row.event_seq, row.pinned_at = model_cd, event_seq, now
    row.expires_at = now + timedelta(hours=PIN_HOURS)
    s.flush()
    return "생성" if created else "연장"


@dataclass
class Choice:
    tier: str  # 사외·사내
    provider: providers.Provider
    full_text: bool  # 대외비 자사 항목을 본문까지 채운다
    mode: str  # external·local·auto
    why: str  # 고른 까닭(감사 세부)
    pinned: bool  # 이미 사내 전용으로 표시된 범위


def choose(s: Session, c: LgConfig, req: Request, scope: str) -> Choice:
    """04 3.1절의 순서 그대로. 사내에서 외부로 넘기는 대체는 없다."""
    mode = c.routing_for(req.purpose)
    allow_full = req.purpose in c.local.full_text_purposes
    usable, why_not = local_usable(s, c)

    def local(why: str, full: bool, pinned: bool = False) -> Choice:
        return Choice(TIER_LOCAL, local_provider(), full and allow_full, mode, why, pinned)

    def external(why: str) -> Choice:
        return Choice(TIER_EXTERNAL, provider(), False, mode, why, False)

    # 1. 사내 전용 범위(방식이 external이어도)
    if active_pin(s, scope) is not None:
        if not usable:
            raise Conflict("이 실행 범위는 사내 모델이 대외비 본문을 본 뒤라 사내 모델로만 부를 수 있는데, 지금 사내 모델을 쓸 수 없습니다. "
                           "모델 없이 결과를 만드십시오.", code="scope_local_only", fallback=True, reason=why_not,
                           tier=TIER_LOCAL)
        return local("scope_pinned", True, pinned=True)
    if mode == "external":
        return external("routing_external")
    if mode == "local":
        if not usable:
            raise Unavailable("사내 모델을 쓸 수 없습니다. 모델 없이 결과를 만드십시오.", code="llm_unavailable", fallback=True,
                              reason=why_not, tier=TIER_LOCAL)
        return local("routing_local", True)
    # auto
    if usable and allow_full and req.data_refs:
        rules = _rules()
        items = s.scalars(select(TlItem).where(TlItem.ref.in_(req.data_refs), TlItem.scope == scope))
        if any(full_text_ok(it, rules) for it in items):
            return local("auto_full_text", True)
    if usable and _breaker_blocked(s, provider().name):
        return local("auto_external_breaker_open", False)  # 자료는 외부 기준(대외비는 메타데이터만)
    return external("auto_external")


# ---------------------------------------------------------------- ④ 자료 조립


@dataclass
class Assembled:
    blocks: list[str] = field(default_factory=list)
    titles: list[tuple[str, str]] = field(default_factory=list)
    sent: int = 0
    meta_only: int = 0
    excluded: int = 0
    full_text: int = 0  # 메타데이터만 항목 중 사내 모델에 본문까지 채운 건수(meta_only에도 센다)
    suspect_withheld: int = 0  # 주입 의심이라 자유글 칸을 모델에 보내지 않은 항목 수(01 4.4절)
    placeholders: list[str] = field(default_factory=list)
    suspects: list[str] = field(default_factory=list)


def _full_view(s: Session, item: TlItem, view: dict, kinds: dict, scope: str, agent_cd: str) -> dict | None:
    """보관함 원값에서 자유글 칸을 가려(정규식·사원 사전) 채운다. 식별자·거래처·운영 칸은 에이전트에게 준 값(가명 토큰) 그대로."""
    try:
        raw = json.loads(_cipher().decrypt(item.raw_enc.encode("ascii")).decode("utf-8"))
    except ValueError:
        return None
    sh = Shaper(s, scope=scope, agent_cd=agent_cd, tool_cd="llm.converse")
    out = dict(view)
    for k, kd in kinds.items():
        if kd == KIND_FREE and k in raw:
            out[k] = sh.mask_free(raw[k])
    out["withheld"] = False
    return out


def _suspect_now(item: TlItem, view: dict, kinds: dict) -> bool:
    """보관할 때의 표시(`suspect`, 원값 기준) 또는 지금 다시 본 자유글 칸."""
    return bool(item.suspect) or any(is_suspect(view.get(k)) for k, kd in kinds.items() if kd == KIND_FREE)


def withhold_suspect(view: dict, kinds: dict, *, facts: bool = False) -> None:
    """주입 의심 항목의 자유글 칸을 모두 `SUSPECT_WITHHELD_TEXT`로 바꾼다(빈 값은 그대로). 메타데이터 칸은 건드리지 않는다.
    `facts`면 칸마다 그 글(가명 처리된 view)에서 `kept_facts`를 뽑아 " 남긴 값: …"으로 덧붙인다(항목 하나에 KEPT_MAX개까지).
    경로 규칙으로 이미 생략된 글(WITHHELD_TEXT)에서는 뽑지 않는다."""
    left = KEPT_MAX
    for k, kd in kinds.items():
        v = view.get(k)
        if kd == KIND_FREE and v not in (None, ""):
            got = kept_facts(v, left) if facts and isinstance(v, str) and v != WITHHELD_TEXT else []
            left -= len(got)
            view[k] = SUSPECT_WITHHELD_TEXT + (KEPT_LABEL + ", ".join(got) if got else "")
    view["suspect"] = True


def facts_ok(tool_cd: str | None, route: str) -> bool:
    """값을 남겨도 되는 항목: 운영 기록·경보 도구이고 경로 규칙이 글을 그대로 보내는 것(SENT)."""
    return route == SENT and bool(tool_cd) and (tool_cd.startswith(FACT_TOOLS[0]) or tool_cd == FACT_TOOLS[1])


@dataclass
class ModelView:
    """보관함 항목 하나를 지금 규칙으로 모델에 보일 모양. 제외면 `view`가 없고 `placeholder`만 있다."""

    route: str
    view: dict | None = None
    placeholder: str | None = None
    suspect: bool = False
    full: bool = False  # 사내 모델에 대외비 본문까지 채웠다
    kinds: dict = field(default_factory=dict)


def model_view(s: Session, item: TlItem, rules: Any, scope: str, *, full_text: bool = False, agent_cd: str = "") -> ModelView:
    """보관함 항목 → 지금의 경로 규칙을 다시 적용하고 주입 의심 글을 가린 값(④·⑥). `assemble`과 단계별 조사가 같이 쓴다."""
    route, v = _effective_route(item, rules)
    if route == EXCLUDED or item.agent_view is None:
        return ModelView(EXCLUDED, placeholder=f"[{item.exclude_reason or v.reason or '기타'} 자료 1건 제외]")
    view = json.loads(item.agent_view)
    view.pop("ref", None)
    try:
        kinds = json.loads(item.field_kinds or "{}")
    except ValueError:
        kinds = {}
    # ⑥ 주입 의심(01 4.4절): 대외비 본문 채우기보다 먼저 본다. 의심 항목은 본문을 채우지 않는다
    suspect, filled = _suspect_now(item, view, kinds), False
    if route == META_ONLY:
        full = (_full_view(s, item, view, kinds, scope, agent_cd)
                if full_text and not suspect and full_text_ok(item, rules) else None)
        if full is not None and _suspect_now(item, full, kinds):
            full, suspect = None, True
        if full is not None:  # 사내 모델: 대외비 자사 본문까지(04 2절)
            view, filled = full, True
        elif item.route == SENT:  # 그 사이 규칙이 강화됐다: 자유글을 생략한다
            for k, kd in kinds.items():
                if kd == KIND_FREE and view.get(k) not in (None, ""):
                    view[k] = WITHHELD_TEXT
            view["withheld"] = True
    if suspect:  # 항목은 남기고 자유글은 어떤 모델에도 보내지 않는다. stub의 한 줄 제목(one_line)도 이 값을 쓴다
        withhold_suspect(view, kinds, facts=facts_ok(item.tool_cd, route) and not view.get("withheld"))
    return ModelView(route, view, suspect=suspect, full=filled, kinds=kinds)


def assemble(s: Session, scope: str, refs: list[str], *, full_text: bool = False, agent_cd: str = "",
             real_dates: bool = False) -> Assembled:
    """`real_dates`(아침 점검 `briefing.compose`만): 자료 안의 날짜를 실제 날짜로 바꿔 넘긴다. 에이전트가 브리핑 본문을 실제 날짜로
    쓰므로(시연에서 날짜를 옮겨도) 모델 의견의 날짜가 본문과 어긋나지 않게 한다. 옮기지 않았으면 그대로다."""
    now = clock.now()
    rows = {r.ref: r for r in s.scalars(select(TlItem).where(TlItem.ref.in_(refs), TlItem.scope == scope))} if refs else {}
    bad = [r for r in refs if r not in rows or rows[r].expires_at < now]
    if bad:
        raise Invalid(f"이 실행·대화의 자료 보관함에 없는(또는 24시간이 지난) 참조 ID: {', '.join(bad[:5])}", code="invalid_refs")
    out = Assembled()
    rules = _rules()
    total = 0
    for ref in refs:
        item = rows[ref]
        mv = model_view(s, item, rules, scope, full_text=full_text, agent_cd=agent_cd)
        kind = f"{item.tool_cd}/{item.section or '-'}"
        if mv.view is None:
            out.excluded += 1
            out.placeholders.append(mv.placeholder)
            out.blocks.append(sanitize.wrap(ref, kind, "제외", mv.placeholder))
            continue
        if mv.route == META_ONLY:
            out.meta_only += 1
            out.full_text += mv.full
        else:
            out.sent += 1
        if mv.suspect:
            out.suspects.append(ref)
            out.suspect_withheld += 1
        view = clock.real_values(mv.view) if real_dates else mv.view
        body = json.dumps(view, ensure_ascii=False, default=str)
        total += len(body)
        if total > MAX_DATA_CHARS:
            raise Invalid(f"자료가 너무 많습니다(합계 {MAX_DATA_CHARS}자 이하). data_refs를 줄이십시오.", code="data_too_large")
        out.blocks.append(sanitize.wrap(ref, kind, GRADE_NAMES.get(item.grade, "대외비"), body))
        out.titles.append((ref, providers.one_line(view)))
    return out


# ---------------------------------------------------------------- ⑤ 에이전트 글 거르기


@dataclass
class LeakHit:
    message_index: int
    refs: list[str]


def _cipher() -> Cipher:
    return Cipher(cfg().enc_key)


def find_leaks(s: Session, scope: str, messages: list[str], *, full_text: bool = False) -> list[LeakHit]:
    """그 범위에서 제외·메타데이터만 처리된 항목의 원값(에이전트가 받지 않은 값)이 에이전트 글에 보이는지 본다.

    - 제외 항목: 식별자 칸을 뺀 모든 칸(식별자는 사람이라 ⑤의 사전이 가명 토큰으로 바꾼다)
    - 메타데이터만 항목: 자유글 칸과 칸 종류가 없어 버린 칸
    - 그 범위에서 에이전트가 받은 값(에이전트에게 준 값 전체)에 들어 있는 값은 빼고 센다(같은 연동 번호 같은 운영 값의 오탐을 막는다)
    - `full_text`(사내 모델, 본문 허용 목적): 사내에 본문까지 보낼 수 있는 대외비 자사 항목은 보지 않는다. 사내 전용 범위에서
      사내 모델의 앞 응답(대외비가 섞일 수 있다)을 다음 사내 호출에 옮겨 쓰는 길이다. 제외 항목은 그대로 본다(04 2절·3.3절)
    """
    if not messages:
        return []
    items = list(s.scalars(select(TlItem).where(TlItem.scope == scope)))
    corpus = "\u0001".join(sanitize.squash(x) for it in items if it.agent_view
                           for x in sanitize.flatten(json.loads(it.agent_view)))
    rules = _rules() if full_text else None
    c = _cipher()
    watch: list[tuple[str, str]] = []  # (값, ref)
    for it in items:
        if it.route not in (EXCLUDED, META_ONLY):
            continue
        if rules is not None and full_text_ok(it, rules):
            continue
        try:
            raw = json.loads(c.decrypt(it.raw_enc.encode("ascii")).decode("utf-8"))
            kinds = json.loads(it.field_kinds or "{}")
        except ValueError:
            continue
        vals: list = []
        for k, v in raw.items():
            kd = kinds.get(k)
            if k in ("grade", "origin", "withheld"):
                continue
            if it.route == EXCLUDED and kd != KIND_IDENT:
                vals.extend(sanitize.flatten(v))
            elif it.route == META_ONLY and kd not in (KIND_IDENT, KIND_PARTNER, KIND_OPS):
                vals.extend(sanitize.flatten(v))
        for val in sanitize.distinctive(vals):
            if val not in corpus:
                watch.append((val, it.ref))
    hits: list[LeakHit] = []
    for i, m in enumerate(messages):
        sq = sanitize.squash(m)
        refs = sorted({ref for val, ref in watch if val in sq})
        if refs:
            hits.append(LeakHit(i, refs))
    return hits


def tokenize(s: Session, scope: str, agent_cd: str, text: str) -> tuple[str, int]:
    """사전 값 → 가명 토큰, 남은 자유 글 → 정규식 가림. (바꾼 글, 바꾼 곳 수)."""
    before = len(_TOKEN_RE.findall(text)) + len(_MASK_RE.findall(text))
    c = _cipher()
    pairs = []
    for a in s.scalars(select(TlAlias).where(TlAlias.scope == scope)):
        try:
            orig = c.decrypt(a.value_enc.encode("ascii")).decode("utf-8")
        except ValueError:
            continue
        if len(orig.strip()) >= 2:
            pairs.append((orig.strip(), a.token))
    t = sanitize.normalize(text)
    for orig, tok in sorted(pairs, key=lambda x: -len(x[0])):
        if orig.isdigit():
            t = re.sub(rf"(?<!\d){re.escape(orig)}(?!\d)", tok, t)
        else:
            t = re.sub(re.escape(orig), tok, t, flags=re.I)
    t = Shaper(s, scope=scope, agent_cd=agent_cd, tool_cd="llm.converse").mask_free(t)
    after = len(_TOKEN_RE.findall(t)) + len(_MASK_RE.findall(t))
    return t, max(0, after - before)


# ---------------------------------------------------------------- ⑦ 프롬프트


def build_prompt(req: Request, data: Assembled, messages: list[str]) -> providers.Prompt:
    t = TEMPLATES[req.template_id]
    parts = [f"[문장틀 {t.template_id}]\n{t.instruction}", "[데이터 구획 시작]"]
    parts.extend(data.blocks or ["(자료 없음)"])
    parts.append("[데이터 구획 끝]")
    if messages:
        parts.append("[에이전트 요청]\n" + "\n".join(f"- {sanitize.normalize(m)}" for m in messages))
    return providers.Prompt(purpose=req.purpose, system=HEADERS[req.purpose], user="\n\n".join(parts),
                            max_tokens=req.max_tokens, refs=list(req.data_refs), titles=data.titles)


# ---------------------------------------------------------------- 처리 순서 전체


@dataclass
class Caller:
    auth: AgentAuth
    delegation: Delegation | None
    scope: str


def _audit_refusal(caller: Caller, args: Any, e: AppError, detail: dict | None = None, *, target: str | None = None) -> None:
    if "tier" in e.extra and not (detail or {}).get("tier"):
        detail = {**(detail or {}), "tier": e.extra["tier"]}
    au.record("LLM호출", actor_kind=au.AGENT, actor_id=caller.auth.agent_cd, agent_cd=caller.auth.agent_cd,
              on_behalf=caller.delegation.emp_no if caller.delegation else None,
              target=target or str((args or {}).get("purpose") or "")[:40] or None, args=args, result=e.code[:30],
              detail={"scope": caller.scope, "refused": e.code, "message": e.message[:200], **(detail or {})})


def converse(database, caller: Caller, args: dict) -> dict:
    c = lgconfig.current()
    auth = caller.auth
    emp_no = caller.delegation.emp_no if caller.delegation else None
    try:
        with database.session() as s:
            # ①
            if not switch_state(s)["enabled"]:
                raise Unavailable("모델 호출이 차단 스위치로 꺼져 있습니다. 모델 없이 결과를 만드십시오.", code="llm_disabled",
                                  fallback=True)
            # ②
            req = parse_request(auth, args, c)
            # ③
            check_quota(s, auth.agent_cd, emp_no)
            # ④ 공급자를 먼저 고른다(04 3.1절). 사내이고 목적이 허용하면 대외비 자사 본문까지
            choice = choose(s, c, req, caller.scope)
            data = assemble(s, caller.scope, req.data_refs, full_text=choice.full_text, agent_cd=auth.agent_cd,
                            real_dates=req.purpose == "briefing.compose")
            # ⑤
            hits = find_leaks(s, caller.scope, req.messages, full_text=choice.full_text)
            if hits:
                raise _Leak(hits)
            masked, filtered = [], 0
            for m in req.messages:
                t, n = tokenize(s, caller.scope, auth.agent_cd, m)
                masked.append(t)
                filtered += n
            # ⑥ 에이전트 글의 주입 의심도 표시한다(막지 않는다)
            suspects = list(data.suspects) + [f"messages[{i}]" for i, m in enumerate(masked) if is_suspect(m)]
            # ⑦
            prompt = build_prompt(req, data, masked)
            aliases = len(set(_TOKEN_RE.findall(prompt.user)))
    except _Leak as lk:
        err = Invalid("에이전트 글에 이 실행에서 제외된 자료의 값이 있습니다. 그 글은 모델로 보내지 않습니다.", code="leak_suspect",
                      hits=[{"message_index": h.message_index, "refs": h.refs} for h in lk.hits])
        detail = {"hits": [{"message_index": h.message_index, "refs": h.refs} for h in lk.hits]}
        au.record("글거름", actor_kind=au.AGENT, actor_id=auth.agent_cd, agent_cd=auth.agent_cd, on_behalf=emp_no,
                  target=str(args.get("purpose") or "")[:40], args=args, result="거절", detail={"scope": caller.scope, **detail})
        _audit_refusal(caller, args, err, detail)
        raise err from None
    except AppError as e:
        _audit_refusal(caller, args, e)
        raise

    # ⑧ 공급자마다 따로(stub·bedrock·local)
    p = choice.provider
    tier_detail = {"tier": choice.tier, "routing": choice.mode, "route_why": choice.why}
    probe = breaker_admit(database, p.name)
    if probe is None:
        e = Unavailable("모델 공급자가 불안정해 회로 차단기가 열려 있습니다. 모델 없이 결과를 만드십시오.", code="llm_unavailable",
                        fallback=True, breaker=ST_OPEN)
        _audit_refusal(caller, args, e, {"breaker": ST_OPEN, "provider": p.name, **tier_detail})
        raise e
    # ⑨
    started = time.monotonic()
    result: providers.ProviderResult | None = None
    perr: providers.ProviderError | None = None
    try:
        result = p.converse(prompt)
    except providers.ProviderError as e:
        perr = e
    elapsed_ms = int((time.monotonic() - started) * 1000)
    # ⑩
    text, removed = ("", 0)
    if result is not None:
        text, removed = sanitize.clean_output(result.text, c.output_chars_for(req.purpose))
    # ⑪
    route = {"sent": data.sent, "meta_only": data.meta_only, "excluded": data.excluded}
    outcome = RES_OK if result is not None else (RES_PROVIDER_FAIL if perr.transient else RES_PROVIDER_ERROR)
    body = {"prompt": prompt.as_dict(), "response_raw": result.text if result else None, "response_clean": text if result else None}
    body_json = json.dumps(body, ensure_ascii=False, sort_keys=True)
    body_hash = hashlib.sha256(body_json.encode("utf-8")).hexdigest()
    # 쓸 수 없는 답(출력 한도·거절)에도 든 토큰은 한도에 센다(단계별 조사와 같다)
    used_in, used_out = (result.input_tokens, result.output_tokens) if result else perr.usage
    detail = {"scope": caller.scope, "purpose": req.purpose, "template_id": req.template_id, "provider": p.name,
              "model_id": p.model_id, "max_tokens": req.max_tokens, "refs": len(req.data_refs), **route,
              "aliases": aliases, "filtered": filtered, "output_removed": removed, "suspects": len(suspects),
              "suspect_withheld": data.suspect_withheld,
              "input_tokens": used_in, "output_tokens": used_out,
              "elapsed_ms": elapsed_ms, "attempts": result.attempts if result else perr.attempts, "probe": bool(probe),
              "body_sha256": body_hash, **tier_detail, "full_text": data.full_text,
              "scope_pinned": "적용" if choice.pinned else False}
    if choice.tier == TIER_LOCAL:
        detail["model_cd"] = p.model_id
    elif p.name == "bedrock" and c.cross_region:
        # 시연 전용 글로벌 프로필: 추론이 서울 밖에서 됐을 수 있음을 호출마다 남긴다
        detail["cross_region"] = "global"
        detail["demo_data_only"] = True
    elif p.name == "anthropic":
        # Anthropic API(시연 전용): 서울 밖에서 처리된다. 실제 답한 모델·거절 대체 여부·effort도 남긴다
        detail["cross_region"] = "anthropic_api"
        detail["demo_data_only"] = True
        if result is not None:
            detail |= {k: result.meta[k] for k in ("served_model", "fallback", "effort") if k in result.meta}
    if perr is not None:
        detail["error"] = perr.kind[:60]
    pin = result is not None and choice.tier == TIER_LOCAL and data.full_text > 0
    if pin and not choice.pinned:
        detail["scope_pinned"] = "생성"
    with database.session() as s:
        seq = au.record("LLM호출", actor_kind=au.AGENT, actor_id=auth.agent_cd, agent_cd=auth.agent_cd, on_behalf=emp_no,
                        target=req.purpose, args=args, result=outcome, detail=detail, session=s)
        if pin:
            # 사내 전용 표시(04 3.3절): 대외비 본문을 본 응답을 다음 호출에 옮겨 외부로 보내는 길을 막는다
            pin_scope(s, caller.scope, model_cd=p.model_id, event_seq=seq, full_text=data.full_text)
        cph = _cipher()
        s.add(AuLlmBody(event_seq=seq, purpose=req.purpose,
                        prompt_enc=cph.encrypt(json.dumps(body["prompt"], ensure_ascii=False).encode("utf-8")).decode("ascii"),
                        response_enc=cph.encrypt(json.dumps({"raw": body["response_raw"], "clean": body["response_clean"]},
                                                            ensure_ascii=False).encode("utf-8")).decode("ascii"),
                        body_hash=body_hash, created_at=clock.now()))
        add_usage(s, auth.agent_cd, emp_no, used_in, used_out)
    breaker_report(database, p.name, failed=outcome == RES_PROVIDER_FAIL, probe=bool(probe))
    if result is None:
        raise Unavailable("모델 공급자 호출에 실패했습니다. 모델 없이 결과를 만드십시오.", code="llm_unavailable", fallback=True,
                          reason=perr.kind[:60])
    confidential = choice.tier == TIER_LOCAL and (data.full_text > 0 or choice.pinned)
    return {"text": text, "usage": {"input_tokens": result.input_tokens, "output_tokens": result.output_tokens},
            "route": route, "placeholders": data.placeholders, "filtered": filtered, "output_removed": removed,
            "suspects": suspects, "model": p.model_id, "provider": p.name, "template_id": req.template_id,
            "stop_reason": result.stop_reason, "tier": choice.tier, "grade": 3 if confidential else None,
            "full_text": data.full_text}


class _Leak(Exception):
    def __init__(self, hits: list[LeakHit]):
        super().__init__("leak")
        self.hits = hits


# ---------------------------------------------------------------- hub.status·화면용 요약


def status(s: Session) -> dict:
    c = lgconfig.current()
    since = clock.now() - timedelta(hours=24)
    rows = s.execute(select(AuEvent.result, func.count()).where(AuEvent.event == "LLM호출", AuEvent.at >= since)
                     .group_by(AuEvent.result)).all()
    by = {r: int(n) for r, n in rows}
    usable, why = local_usable(s, c)
    by_tier = {}
    for tier in (TIER_EXTERNAL, TIER_LOCAL):
        t_rows = s.execute(select(AuEvent.result, func.count()).where(AuEvent.event == "LLM호출", AuEvent.at >= since,
                                                                      _detail_has("tier", tier))
                           .group_by(AuEvent.result)).all()
        t = {r: int(n) for r, n in t_rows}
        by_tier[tier] = {"total": sum(t.values()), "ok": t.get(RES_OK, 0), "provider_fail": t.get(RES_PROVIDER_FAIL, 0),
                         "provider_error": t.get(RES_PROVIDER_ERROR, 0),
                         "refused": sum(n for r, n in t.items() if r not in (RES_OK, RES_PROVIDER_FAIL, RES_PROVIDER_ERROR))}
    ext_name, inv = provider().name, c.investigate
    return {"switch": switch_state(s), "breaker": breaker_view(s),
            # 04 6.4절 화면 "LLM 게이트웨이": 두 공급자, 목적별 경로 방식, 24시간 호출의 사외/사내 구분(추가 칸)
            "breakers": {"external": breaker_view(s, ext_name), "local": breaker_view(s, providers.LOCAL_NAME)},
            "local": {"enabled": c.local.enabled, "provider": c.local.provider, "base_url": c.local.base_url,
                      "model_cd": c.local.model_cd, "model_status": model_status(s, c.local.model_cd),
                      "timeout_sec": c.local.timeout_sec, "full_text_purposes": list(c.local.full_text_purposes),
                      "usable": usable, "unusable_reason": None if usable else why, "thinking": "끔"},
            "routing": {p: c.routing_for(p) for p in PURPOSES},
            # 단계별 조사(06 4.1절)의 공급자. 키가 있는지·무엇인지는 보이지 않는다(추가 칸)
            "investigate": {"enabled": inv.enabled, "provider": inv.provider, "model_id": inv.model_id, "demo_data_only": inv.demo_data_only,
                            "max_turns": inv.max_turns, "max_tool_calls": inv.max_tool_calls, "max_tokens": inv.max_tokens,
                            "timeout_sec": inv.timeout_sec, "breaker": breaker_view(s, inv.provider),
                            # AI 12 5.8절 오답 보완 스위치(추가 칸)
                            "findings": inv.findings, "change_check": inv.change_check, "change_window_min": inv.change_window_min,
                            "prior_cases": inv.prior_cases, "extra_rules": inv.extra_rules, "approved_work": inv.approved_work,
                            "program_check": inv.program_check,
                            # AI 19 가설 중심 조사 스위치(추가 칸)
                            "hypotheses": inv.hypotheses, "hypo_min_calls": inv.hypo_min_calls, "hypo_max_rounds": inv.hypo_max_rounds,
                            # AI 20 잇는 길 확인 스위치(추가 칸)
                            "link_check": inv.link_check, "link_window_min": inv.link_window_min, "link_max": inv.link_max},
            "calls_24h_by_tier": by_tier,
            "model": {"provider": c.provider, "region": c.region, "model_id": c.model_id,
                      "endpoint": providers.ANTHROPIC_URL if c.provider == "anthropic" else (c.endpoint_url or "공개 엔드포인트"),
                      "thinking": f"adaptive · effort {c.effort}" if c.provider == "anthropic" else "끔", "max_tokens": dict(c.max_tokens),
                      # 시연 전용 글로벌 프로필이면 화면이 "추론이 서울 밖에서 될 수 있음"을 보여 준다(추가 칸)
                      "demo_data_only": c.demo_data_only, "cross_region": c.cross_region},
            "calls_24h": {"total": sum(by.values()), "ok": by.get(RES_OK, 0), "provider_fail": by.get(RES_PROVIDER_FAIL, 0),
                          "provider_error": by.get(RES_PROVIDER_ERROR, 0), "disabled": by.get("llm_disabled", 0),
                          "quota_exceeded": by.get("quota_exceeded", 0), "leak_suspect": by.get("leak_suspect", 0),
                          "breaker_open": by.get("llm_unavailable", 0)}}
