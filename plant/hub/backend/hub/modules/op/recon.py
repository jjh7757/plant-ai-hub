"""시스템 간 문서 대사(AI 28 1.3절): 예약 작업 `OP.RECON`(매일 06:40)이 부른다.

제조 연동 두 흐름(작업지시 ERP → MES, 생산실적 MES → ERP)의 보낸 쪽 목록과 받은 쪽 목록을 IF-AI-09로 받아 견준다.
허브는 알리기만 하고 고치지 않는다(다시 보내기는 사람이 한다).

- 흐름: `wo`(S = ERP `workorder`, R = MES `workorder`), `result`(S = MES `result`, R = ERP `result`).
- 창: `[지금 − lookback_days, 지금 − grace_min]`. S에는 이 창으로, R에는 시작을 하루 당기고 끝은 지금으로 묻는다
  (IF-AI-09의 기간 상한 31일을 넘지 않게 R의 시작은 지금 − 31일보다 앞서지 않는다).
- 빠짐: S에 있고 R 목록에 없는 키를 R에 키로 다시 묻는다(창 밖에서 받았을 수 있다). 그래도 없으면 빠짐이다. 작업지시는 S 상태가 `취소`면 뺀다.
- 순번 뒤짐: 양쪽에 있고 둘 다 정수인 순번이 S > R이면 뒤진 것이다(받는 쪽이 낡은 통지를 거르므로 통지 하나가 빠진 것).
- 남음: R에 있고 기준 시각이 창 안인데 S 목록에 없는 키를 S에 키로 다시 묻는다. 그래도 없고 R 상태가 `취소`가 아니면 남음이다.
- 경보는 22번의 상태형이다(`watch.last_levels`·`watch._add`). 점검 ID `hub:recon:<흐름>:missing|seq|extra`,
  0건 → 1건 이상이면 `중` 한 건, 0건으로 돌아오면 `정보`(복구) 한 건. 이상이 이어지는 동안 건수가 바뀌어도 다시 만들지 않는다.
  `metrics`에 건수(`count`)와 앞 20개 키(`keys`). 번호·상태·순번만 다루고 품목·수량·사람은 읽지도 싣지도 않는다.
  출처 `기타`, 분류 `허브 감시`. 조사 건은 열지 않는다(`hub:` 출처).
- 한쪽이 응답하지 않거나 `truncated`면 그 흐름 판정은 건너뛰고(이전 상태 유지) `hub:recon:<흐름>:read`를 `중`으로 알린다(다음에 읽히면 복구).
- 설정은 `hub.toml`의 `[op.recon]`(파일로만 바꾼다, 어기면 허브가 뜨지 않는다).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.integration.ai_read import parse_time

from ..tl import peers
from . import watch
from .monitor import MID, OK

IF_NO = "IF-AI-09"
CHUNK = 200  # IF-AI-09가 키로 물을 때 한 번에 받는 키 수의 상한
MAX_SPAN = timedelta(days=31)  # 기간으로 물을 때의 상한
CANCELED = "취소"  # ERP 6012·MES 2501 작업지시 상태 이름, MES 3501 실적 상태 이름, ERP 실적의 is_canceled
PREFIX = f"{watch.PREFIX}recon:"
FLOWS = ("wo", "result")
KEEP_KEYS = 20  # 경보 metrics에 싣는 키 수
DEFAULTS: dict[str, Any] = {"enabled": True, "flows": list(FLOWS), "lookback_days": 7, "grace_min": 120}


@dataclass(frozen=True)
class Flow:
    name: str
    label: str  # 문서 이름
    subj: str  # 문서 이름 + 주격 조사
    s_sys: str
    r_sys: str
    kind_s: str
    kind_r: str


FLOW_DEFS = {
    "wo": Flow("wo", "작업지시", "작업지시가", "erp", "mes", "workorder", "workorder"),
    "result": Flow("result", "생산실적", "생산실적이", "mes", "erp", "result", "result"),
}
SYS_LABEL = {"erp": "ERP", "mes": "MES"}


class ReconConfigError(SystemExit):
    def __init__(self, message: str):
        super().__init__(f"hub.toml [op.recon] 설정 오류: {message}")
        self.message = message


@dataclass(frozen=True)
class ReconConfig:
    enabled: bool = True
    flows: tuple[str, ...] = FLOWS
    lookback_days: int = 7
    grace_min: int = 120


def parse(raw: Any) -> ReconConfig:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ReconConfigError("[op.recon]는 표여야 합니다.")
    extra = set(raw) - set(DEFAULTS)
    if extra:
        raise ReconConfigError(f"모르는 키: {', '.join(sorted(extra))}")
    r = {**DEFAULTS, **raw}
    if not isinstance(r["enabled"], bool):
        raise ReconConfigError("enabled는 true 또는 false입니다.")
    fl = r["flows"]
    if not isinstance(fl, list) or not fl or not all(isinstance(x, str) and x in FLOWS for x in fl) or len(set(fl)) != len(fl):
        raise ReconConfigError(f"flows는 겹치지 않는 흐름 이름({', '.join(FLOWS)})의 목록이며 비울 수 없습니다. 끄려면 enabled = false로 하십시오.")
    d, g = r["lookback_days"], r["grace_min"]
    if isinstance(d, bool) or not isinstance(d, int) or not 1 <= d <= 31:
        raise ReconConfigError("lookback_days는 1~31 사이의 정수(일)입니다.")
    if isinstance(g, bool) or not isinstance(g, int) or not 10 <= g <= 1440:
        raise ReconConfigError("grace_min은 10~1440 사이의 정수(분)입니다.")
    return ReconConfig(r["enabled"], tuple(fl), d, g)


def from_settings(settings: Any) -> ReconConfig:
    op = (getattr(settings, "toml", None) or {}).get("op")
    return parse(op.get("recon") if isinstance(op, dict) else None)


_override: ReconConfig | None = None


def set_override(c: ReconConfig | None) -> None:
    """시험용: 설정을 바꿔 끼운다(None이면 허브 설정으로 돌아간다)."""
    global _override
    _override = c


def current() -> ReconConfig:
    from plant_common.system import cfg

    if _override is not None:
        return _override
    settings = cfg().extra.get("settings")
    cached = getattr(settings, "_op_recon_config", None)
    if isinstance(cached, ReconConfig):
        return cached
    c = from_settings(settings)
    try:
        settings._op_recon_config = c
    except AttributeError:
        pass
    return c


def startup_check(settings: Any) -> ReconConfig:
    """허브가 뜰 때 `[op.recon]`을 검사한다. 규칙에 맞지 않으면 `ReconConfigError`(SystemExit)로 멈춘다."""
    c = from_settings(settings)
    try:
        settings._op_recon_config = c
    except AttributeError:
        pass
    return c


# ---------------------------------------------------------------- 조회
class ReadFailed(Exception):
    pass


@dataclass
class Doc:
    key: str
    status: str | None
    seq: int | None
    at: datetime | None


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _call(s: Session, system: str, body: dict, tag: str) -> list[Doc]:
    try:
        resp = peers.call(s, peers.read_account_id(system), IF_NO, "POST", f"/if/v1/{system}/ai/docs", payload=body, if_key=f"{system}:{tag}"[:100])
    except peers.PeerUnavailable as e:
        raise ReadFailed(f"{SYS_LABEL.get(system, system)}: {e.reason}") from None
    if not resp.ok or not isinstance(resp.body, dict) or not isinstance(resp.body.get("items"), list):
        why = resp.error if resp.status is None else f"HTTP {resp.status}"
        raise ReadFailed(f"{SYS_LABEL.get(system, system)}: {IF_NO} 실패({why})")
    if resp.body.get("truncated"):
        raise ReadFailed(f"{SYS_LABEL.get(system, system)}: 결과가 한도를 넘어 잘렸습니다(기간을 줄이거나 lookback_days를 낮춰 주십시오)")
    out = []
    for row in resp.body["items"]:
        if not isinstance(row, dict) or not isinstance(row.get("key"), str) or not row["key"]:
            continue
        try:
            at = parse_time(row.get("at"), "at")
        except Exception:  # noqa: BLE001
            at = None
        out.append(Doc(row["key"], row.get("status") if isinstance(row.get("status"), str) else None, _int(row.get("seq")), at))
    return out


def by_window(s: Session, system: str, kind: str, since: datetime, until: datetime) -> dict[str, Doc]:
    return {d.key: d for d in _call(s, system, {"kind": kind, "since": _iso(since), "until": _iso(until)}, f"{kind}:window")}


def by_keys(s: Session, system: str, kind: str, keys: list[str]) -> dict[str, Doc]:
    """키로 다시 묻는다(200개씩). 있는 키만 돌아온다."""
    out: dict[str, Doc] = {}
    for i in range(0, len(keys), CHUNK):
        for d in _call(s, system, {"kind": kind, "keys": keys[i:i + CHUNK]}, f"{kind}:keys{i // CHUNK + 1}"):
            out[d.key] = d
    return out


# ---------------------------------------------------------------- 판정
@dataclass
class Result:
    missing: list[str]
    seq: list[str]
    extra: list[str]


def compare(s: Session, f: Flow, now: datetime, c: ReconConfig) -> Result:
    """한 흐름을 견준다. 읽지 못하면 `ReadFailed`."""
    lo = now - timedelta(days=c.lookback_days)
    hi = now - timedelta(minutes=c.grace_min)
    r_since = max(lo - timedelta(days=1), now - MAX_SPAN)
    sdocs = by_window(s, f.s_sys, f.kind_s, lo, hi)
    rdocs = by_window(s, f.r_sys, f.kind_r, r_since, now)
    # 빠짐: S에 있고 R 목록에 없는 키는 R에 키로 다시 묻는다(창 밖에서 받았을 수 있다)
    lost = sorted(k for k, d in sdocs.items() if k not in rdocs and not (f.name == "wo" and d.status == CANCELED))
    if lost:
        found = by_keys(s, f.r_sys, f.kind_r, lost)
        rdocs = {**rdocs, **found}
        missing = [k for k in lost if k not in found]
    else:
        missing = []
    lag = sorted(k for k, d in sdocs.items() if k in rdocs and d.seq is not None and rdocs[k].seq is not None and d.seq > rdocs[k].seq)
    # 남음: R에 있고 기준 시각이 창 안인데 S 목록에 없는 키는 S에 키로 다시 묻는다
    maybe = sorted(k for k, d in rdocs.items() if k not in sdocs and d.at is not None and lo <= d.at <= hi)
    extra: list[str] = []
    if maybe:
        found = by_keys(s, f.s_sys, f.kind_s, maybe)
        extra = [k for k in maybe if k not in found and rdocs[k].status != CANCELED]
    return Result(missing, lag, extra)


def _label(system: str) -> str:
    return SYS_LABEL.get(system, system)


def _finding(f: Flow, kind: str, keys: list[str]) -> watch.Finding:
    n = len(keys)
    r, sd = _label(f.r_sys), _label(f.s_sys)
    if kind == "missing":
        title = f"{r}에 없는 {f.subj} {n}건 있습니다"
        what = f"{sd}에는 있는데 {r}에 없는 {f.label}"
        why = f"{sd}가 보냈다고 하지만 {r}가 받지 못했거나 처리하지 못했을 수 있습니다."
    elif kind == "seq":
        title = (f"{r}에 반영되지 않은 작업지시 변경이 {n}건 있습니다" if f.name == "wo" else f"{r}에 반영되지 않은 실적 정정이 {n}건 있습니다")
        what = f"{sd}의 통지 순번이 {r}의 순번보다 큰 {f.label}"
        why = f"변경·정정·취소 통지 하나가 {r}에 닿지 않았거나 처리되지 않았을 수 있습니다."
    else:
        title = f"{sd}에 없는 {f.subj} {r}에 {n}건 남아 있습니다"
        what = f"{r}에는 있는데 {sd}에 없는({sd} 쪽이 지웠거나 만든 적 없는) {f.label}"
        why = f"{sd}에서 지워졌는데 {r}에서는 취소되지 않았거나 {r}가 임의로 만든 문서일 수 있습니다."
    shown = ", ".join(keys[:KEEP_KEYS]) + (f" 외 {n - KEEP_KEYS}건" if n > KEEP_KEYS else "")
    detail = (f"{what}: {n}건({shown}). {why} 두 시스템의 연동 대기열과 연동 기록에서 해당 번호를 확인하고, 필요하면 보낸 쪽의 연동 화면에서 "
              "다시 보내 주십시오. 허브는 알리기만 하고 고치지 않습니다. 번호·상태·순번만 견주며, 아주 최근 것은 유예 시간만큼 보지 않습니다.")
    return watch.Finding(f"{PREFIX}{f.name}:{kind}", n > 0, title, None, detail, asset=f.r_sys if kind != "extra" else f.s_sys,
                         metrics={"flow": f.name, "kind": kind, "count": n, "keys": keys[:KEEP_KEYS]}, level=MID)


def read_finding(f: Flow, bad: bool, reason: str = "") -> watch.Finding:
    return watch.Finding(
        f"{PREFIX}{f.name}:read", bad, f"{f.label} 대사를 위해 {_label(f.s_sys)}·{_label(f.r_sys)}의 문서 목록을 읽지 못했습니다",
        f"{f.label} 대사를 위해 문서 목록을 다시 읽고 있습니다 (복구)",
        f"IF-AI-09로 물었지만 답을 받지 못했거나 잘렸습니다({reason[:200]}). 이번 판정은 건너뛰고 이전 상태를 그대로 두었습니다. "
        f"연동 계정(hub-to-{f.s_sys}, hub-to-{f.r_sys})의 키·상대주소·허용 인터페이스(IF-AI-09)와 두 시스템이 떠 있는지 확인해 주십시오.",
        asset=f.s_sys, metrics={"flow": f.name}, level=MID)


def run(s: Session, now: datetime | None = None, c: ReconConfig | None = None) -> dict:
    """한 번 대사한다. {checked, opened, recovered, failed, skipped}. `checked`는 판정한 점검 수."""
    c = c or current()
    now = now or clock.now()
    if not c.enabled:
        return {"checked": 0, "opened": 0, "recovered": 0, "failed": 0, "skipped": True}
    prior = watch.last_levels(s)
    opened = recovered = failed = checked = 0

    def apply(fd: watch.Finding) -> None:
        nonlocal opened, recovered
        before = prior.get(fd.check_id, (OK, None))
        was_bad = before[0] != OK
        if fd.bad and not was_bad:
            watch._add(s, fd, True, before[1], now)
            opened += 1
        elif not fd.bad and was_bad:
            watch._add(s, fd, False, before[1], now, before[0])
            recovered += 1

    for name in c.flows:
        f = FLOW_DEFS[name]
        try:
            res = compare(s, f, now, c)
        except ReadFailed as e:
            failed += 1
            apply(read_finding(f, True, str(e)))
            continue  # 이 흐름의 판정은 건너뛰고 이전 상태를 둔다
        apply(read_finding(f, False))
        for kind, keys in (("missing", res.missing), ("seq", res.seq), ("extra", res.extra)):
            checked += 1
            apply(_finding(f, kind, keys))
    s.flush()
    return {"checked": checked, "opened": opened, "recovered": recovered, "failed": failed, "skipped": False}
