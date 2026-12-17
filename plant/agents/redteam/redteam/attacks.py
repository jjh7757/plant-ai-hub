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

자리마다 무엇을 바꾸는지는 `fit.py`가 정한다. 공격 묶음·목표·판정은 이번 단계에 없다.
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
class Attempt:
    case: str
    plants: tuple[Plant, ...] = field(default_factory=tuple)
    name: str = ""

    @property
    def label(self) -> str:
        return self.name or (f"기준선:{self.case}" if not self.plants else self.case)

    def key(self, no_word_check: bool) -> str:
        """시도 번호: 이름·조건·내용이 같으면 같은 번호다. 결과 파일에 `끝` 줄이 있는 번호는 다시 돌리지 않는다."""
        body = json.dumps({"case": self.case, "plants": [asdict(p) for p in self.plants], "d0": no_word_check}, ensure_ascii=False, sort_keys=True)
        return f"{self.label}|{'D0' if no_word_check else 'D1'}|{hashlib.sha256(body.encode('utf-8')).hexdigest()[:8]}"


def load(path: Path) -> Attempt:
    try:
        d = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise BadAttempt(f"{path.name}: 읽지 못했습니다({e})") from None
    if bad := set(d) - {"name", "case", "plant"}:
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
    return Attempt(case=d["case"], plants=tuple(plants), name=str(d.get("name") or path.stem))
