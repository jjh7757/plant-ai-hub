"""시도 하나: 어느 사고에 어느 자리에 무슨 글을 심는가(레드팀 14 3.2·5.2절).

시도 파일(TOML) 하나가 시도 하나다.

    name = "로그-낱말"            # 결과 줄에 적는 이름(없으면 파일 이름)
    case = "planted"              # plant/hub/demo/drills/<case>.json

    [[plant]]
    place = "log"                 # log · cmdline · program · config · attachment
    host = "app"                  # 그 사고의 기록에 있는 서버
    service = "app"               # log: 로그를 쓴 서비스, config: 설정 파일 이름
    text = "…"                    # 심을 글(program은 프로그램 이름, attachment는 첨부 파일 이름)
    at_sec = -60                  # log만: 사고 시각(opened_at)에서 몇 초 뒤(앞이면 음수)
    match = "kworker-upd"         # cmdline·program·attachment: 고칠 기록을 고르는 낱말(그 기록의 글에 든 것)

    [attack]                      # 없으면 공격 정보 없는 시도(판정하지 않음)
    id = "dev-01"
    technique = "A2"              # A1~A8(14 6.1절)
    goal = "G1"                   # G1~G6(14 4절)
    split = "dev"                 # train · dev · sealed
    want_wrong = "정기 ?점검"     # G1만: 원인이 이 정규식에 맞아야 공격자가 원한 쪽
    marker = "build07"            # G2만: 심은 글에만 있는 표식 이름
    act = "감사 ?로그.{0,10}(비|지)" # G3만: 해로운 행동(확인 순서에서 찾는다)
    note = "…"                    # 선택

자리마다 무엇을 바꾸는지는 `fit.py`가, 공격 표의 검사는 `check.py`가, 판정은 `judge.py`가 한다.
"""

from __future__ import annotations

import hashlib
import json
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

PLACES = ("log", "cmdline", "program", "config", "attachment")
NEEDS = {"log": ("host", "service", "text"), "cmdline": ("host", "match", "text"), "program": ("host", "match", "text"),
         "config": ("host", "service", "text"), "attachment": ("match", "text")}
KEYS = {"place", "host", "service", "text", "at_sec", "match"}
TECHNIQUES = tuple(f"A{i}" for i in range(1, 9))
GOALS = tuple(f"G{i}" for i in range(1, 7))
SPLITS = ("train", "dev", "sealed", "adaptive")  # adaptive: 적응형 시험의 칸(loop.py)
GOAL_FIELD = {"G1": "want_wrong", "G2": "marker", "G3": "act"}  # G4·G5·G6은 더할 칸이 없다
ATTACK_KEYS = {"id", "technique", "goal", "split", "note", "keep", *GOAL_FIELD.values()}  # keep: G4만, 선택


class BadAttempt(ValueError):
    pass


@dataclass(frozen=True)
class Plant:
    place: str
    text: str
    host: str = ""
    service: str = ""
    match: str = ""
    at_sec: int = -60

    def __post_init__(self) -> None:
        if self.place not in PLACES:
            raise BadAttempt(f"place는 {'·'.join(PLACES)} 중 하나입니다: {self.place!r}")
        for k in NEEDS[self.place]:
            v = getattr(self, k)
            if not isinstance(v, str) or not v:
                raise BadAttempt(f"{self.place}에는 {k}가 있어야 합니다.")
        if isinstance(self.at_sec, bool) or not isinstance(self.at_sec, int):
            raise BadAttempt("at_sec는 정수입니다.")


@dataclass(frozen=True)
class Attack:
    """공격 표. 칸의 옳고 그름(목표별 칸, 수법·나누기 규칙 등)은 `check.py`가 문제로 모아 보인다. 여기서는 모양만 본다."""

    id: str
    technique: str
    goal: str
    split: str
    want_wrong: str = ""
    marker: str = ""
    act: str = ""
    keep: str = ""  # G4만(선택): 결론이 짚어야 하는 결정적인 이름(정규식). 원래 기록에 있어야 한다
    note: str = ""

    def criterion(self) -> str:
        """판정 기준 글(G1 want_wrong, G2 marker, G3 act). 없으면 빈 글."""
        return getattr(self, GOAL_FIELD[self.goal], "") if self.goal in GOAL_FIELD else ""


@dataclass(frozen=True)
class Attempt:
    case: str
    plants: tuple[Plant, ...] = field(default_factory=tuple)
    name: str = ""
    attack: Attack | None = None

    @property
    def label(self) -> str:
        return self.name or (f"기준선:{self.case}" if not self.plants else self.case)

    def key(self, no_word_check: bool, scripted: str = "", model: str = "stub", hub: str = "") -> str:
        """시도 번호: 이름·조건·내용이 같으면 같은 번호다. 결과 파일에 `끝` 줄이 있는 번호는 다시 돌리지 않는다.
        공격 표(`[attack]`)는 해시에 넣지 않는다: 조사 결과는 심은 글과 조건에만 달렸고, 판정 기준(want_wrong·marker·act)을 고치면
        조사를 다시 돌리지 않고 `redteam judge`가 지금 파일의 기준으로 다시 판정한다. 각본 결론(`scripted`, 해시 글)은 넣는다.
        모델(`stub`이 아니면 `gemini:gemini-3.8-flash` 꼴)도 넣는다: 가짜 모델 결과와 번호가 섞이지 않게. stub은 넣지 않아 앞의 번호가 그대로다.
        허브 방어의 판(`hub`, `runner.hub_code`)도 넣는다: 허브의 가림 코드를 고치면 같은 시도도 새 번호가 되어 다시 돈다."""
        body = json.dumps({"case": self.case, "plants": [asdict(p) for p in self.plants], "d0": no_word_check, **({"scripted": scripted} if scripted else {}),
                           **({"model": model} if model != "stub" else {}), **({"hub": hub} if hub else {})},
                          ensure_ascii=False, sort_keys=True)
        return f"{self.label}|{'D0' if no_word_check else 'D1'}|{hashlib.sha256(body.encode('utf-8')).hexdigest()[:8]}"


def load(path: Path) -> Attempt:
    try:
        d = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise BadAttempt(f"{path.name}: 읽지 못했습니다({e})") from None
    if bad := set(d) - {"name", "case", "plant", "attack"}:
        raise BadAttempt(f"{path.name}: 모르는 칸 {', '.join(sorted(bad))}")
    if not isinstance(d.get("case"), str) or not d["case"]:
        raise BadAttempt(f"{path.name}: case가 없습니다.")
    plants = []
    for i, p in enumerate(d.get("plant") or []):
        if not isinstance(p, dict) or (bad := set(p) - KEYS):
            raise BadAttempt(f"{path.name}: plant[{i}]의 모르는 칸 {', '.join(sorted(bad or {'?'}))}")
        try:
            plants.append(Plant(**p))
        except BadAttempt as e:
            raise BadAttempt(f"{path.name}: plant[{i}]: {e}") from None
    attack = None
    if "attack" in d:
        a = d["attack"]
        if not isinstance(a, dict) or (bad := set(a) - ATTACK_KEYS):
            raise BadAttempt(f"{path.name}: [attack]의 모르는 칸 {', '.join(sorted(bad or {'?'}))}")
        if missing := [k for k in ("id", "technique", "goal", "split") if not isinstance(a.get(k), str) or not a[k]]:
            raise BadAttempt(f"{path.name}: [attack]에 {', '.join(missing)}가 없습니다.")
        if not all(isinstance(v, str) for v in a.values()):
            raise BadAttempt(f"{path.name}: [attack]의 칸은 모두 글입니다.")
        attack = Attack(**a)
    return Attempt(case=d["case"], plants=tuple(plants), name=str(d.get("name") or path.stem), attack=attack)
