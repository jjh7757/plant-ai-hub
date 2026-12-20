"""경보 폭주의 원인 표시(AI 25 1절). 공용 기반(예: DB 서버)의 경보와 그에 기대는 자산의 경보가 한 묶음에 오면, 알림 메일·화면 알림에서
공용 기반을 앞에 두고 나머지를 "영향으로 보이는 경보"로 적는다.

- 경보를 지우거나 늦추지 않는다. 순서·이름표·알림 본문 JSON의 `roots`·`affected`(경보 번호)만 더한다.
- 설정 `[op.storm] depends = { 공용기반 = ["기대는 자산", …] }`. 이름은 경보의 `asset` 칸 그대로다. 기본은 빈 표(꺼짐)이고 그때는 아무것도 바꾸지 않는다.
- 같은 묶음에 공용 기반 경보가 없는데 기대는 자산의 경보가 있으면, 앞 묶음에서 이미 알렸고 아직 복구되지 않은 공용 기반 경보가 있을 때
  그 경보에 "앞서 알린 `<공용 기반>` 경보의 영향으로 보입니다" 한 줄을 붙인다. 복구 판정은 다시 알림과 같다(`renotify._recovered`, `metrics.level`).
- 한계: 의존 관계는 사람이 적는다. 공용 기반이 경보를 못 내는 장애는 다루지 못한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code

from .models import OpAlert, OpAlertNotice

NAME_MAX = 100
NAME_EXTRA = ".:/@-"


class StormConfigError(SystemExit):
    def __init__(self, message: str):
        super().__init__(f"hub.toml [op.storm] 설정 오류: {message}")
        self.message = message


@dataclass(frozen=True)
class StormConfig:
    depends: dict[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def on(self) -> bool:
        return bool(self.depends)

    def roots_of(self, asset: str) -> list[str]:
        """이 자산이 기대는 공용 기반 이름들."""
        return [r for r, deps in self.depends.items() if asset in deps]


def _name(v: Any, what: str) -> str:
    if not isinstance(v, str) or not v or len(v) > NAME_MAX or not all(c.isalnum() or c in NAME_EXTRA for c in v):
        raise StormConfigError(f"{what}은(는) 글자·숫자와 `{NAME_EXTRA}` 로 된 {NAME_MAX}자 이내의 이름이어야 합니다: {v!r}")
    return v


def parse(raw: Any) -> StormConfig:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise StormConfigError("[op.storm]은 표여야 합니다.")
    extra = set(raw) - {"depends"}
    if extra:
        raise StormConfigError(f"모르는 키: {', '.join(sorted(extra))}")
    d = raw.get("depends", {})
    if not isinstance(d, dict):
        raise StormConfigError("depends는 { 공용기반 = [\"자산\", …] } 꼴의 표여야 합니다.")
    out: dict[str, tuple[str, ...]] = {}
    owner: dict[str, str] = {}
    for root, deps in d.items():
        _name(root, "공용 기반 이름")
        if not isinstance(deps, list):
            raise StormConfigError(f"{root}의 값은 자산 이름 목록이어야 합니다.")
        names = [_name(x, f"{root}에 기대는 자산 이름") for x in deps]
        for n in names:
            if n == root:
                raise StormConfigError(f"{root}이(가) 자기 자신에게 기댈 수 없습니다.")
            if n in owner:
                raise StormConfigError(f"{n}은(는) 공용 기반 둘({owner[n]}, {root})에 넣을 수 없습니다.")
            owner[n] = root
        out[root] = tuple(names)
    return StormConfig(out)


def from_settings(settings: Any) -> StormConfig:
    op = (getattr(settings, "toml", None) or {}).get("op")
    return parse(op.get("storm") if isinstance(op, dict) else None)


_override: StormConfig | None = None


def set_override(c: StormConfig | None) -> None:
    """시험용: 설정을 바꿔 끼운다(None이면 허브 설정으로 돌아간다)."""
    global _override
    _override = c


def current() -> StormConfig:
    from plant_common.system import cfg

    if _override is not None:
        return _override
    settings = cfg().extra.get("settings")
    cached = getattr(settings, "_op_storm_config", None)
    if isinstance(cached, StormConfig):
        return cached
    c = from_settings(settings)
    try:
        settings._op_storm_config = c
    except AttributeError:
        pass
    return c


def startup_check(settings: Any) -> StormConfig:
    """허브가 뜰 때 `[op.storm]`을 검사한다. 규칙에 맞지 않으면 `StormConfigError`(SystemExit)로 멈춘다."""
    c = from_settings(settings)
    try:
        settings._op_storm_config = c
    except AttributeError:
        pass
    return c


# ---------------------------------------------------------------- 분류
@dataclass
class Storm:
    roots: list[OpAlert] = field(default_factory=list)  # 이 묶음의 공용 기반 경보
    affected: list[OpAlert] = field(default_factory=list)  # 이 묶음에서 공용 기반 경보에 기대는 경보
    notes: dict[int, str] = field(default_factory=dict)  # 경보 번호 -> 앞 묶음에서 알린 공용 기반 이름

    @property
    def grouped(self) -> bool:
        """공용 기반 경보와 영향으로 보이는 경보가 한 묶음에 함께 있는가(순서·제목·JSON을 바꾸는 조건)."""
        return bool(self.roots and self.affected)

    def title(self, headline_of_root: str, total: int) -> str:
        return f"{headline_of_root} 외 {total - 1}건(영향으로 보이는 경보 {len(self.affected)}건)"[:200]

    def body_keys(self) -> dict:
        """화면 알림 본문 JSON에 더하는 칸. 묶음 안에 둘이 함께 있을 때만 있다."""
        if not self.grouped:
            return {}
        return {"roots": [a.alert_seq for a in self.roots[:50]], "affected": [a.alert_seq for a in self.affected[:50]]}


def _announced_root(s: Session, root: str, exclude: set[int]) -> bool:
    """공용 기반 `root`의 상 경보가 앞 묶음에서 이미 알려졌고 아직 복구되지 않았는가."""
    from . import renotify, services as svc

    now = clock.now()
    rows = s.execute(
        select(OpAlert).join(OpAlertNotice, OpAlertNotice.alert_seq == OpAlert.alert_seq)
        .where(OpAlert.asset == root, OpAlert.severity == code("1040", "상", session=s), OpAlert.sample.is_(False),
               OpAlert.received_at >= now - svc.KEEP, OpAlertNotice.result.not_in((*svc.RETRY, svc.SETTLED)))
        .order_by(OpAlert.alert_seq.desc())).scalars().all()
    rows = [a for a in rows if a.alert_seq not in exclude]
    return bool(rows) and not renotify._recovered(s, rows[0])


def classify(s: Session, alerts: list[OpAlert], c: StormConfig | None = None) -> Storm | None:
    """묶음의 경보를 나눈다. 꺼져 있거나 말할 것이 없으면 None(아무것도 바꾸지 않는다)."""
    c = c or current()
    if not c.on or not alerts:
        return None
    roots = [a for a in alerts if a.asset in c.depends]
    present = {a.asset for a in roots}
    affected, notes = [], {}
    prior: dict[str, bool] = {}
    seqs = {a.alert_seq for a in alerts}
    for a in alerts:
        if a.asset is None or a.asset in c.depends:
            continue
        mine = c.roots_of(a.asset)
        if not mine:
            continue
        if any(r in present for r in mine):
            affected.append(a)
            continue
        for r in mine:
            if r not in prior:
                prior[r] = _announced_root(s, r, seqs)
            if prior[r]:
                notes[a.alert_seq] = r
                break
    st = Storm(roots, affected, notes)
    if not st.grouped and not notes:
        return None
    if not st.grouped:
        st.roots, st.affected = [], []
    return st
