"""규칙만 쓴 조사(R)와 모델 조사(M)의 판정 함수(AI 27 5절). 정해진 규칙뿐이고 모델 판정자는 없다. 표준 라이브러리만 쓴다.

- `classify`: 지표 1. 첫 판정을 맞음 · 해로운 오답 · 빗나감 · 미정으로 가른다. `live_steps.grade`에서 **근거 도구를 썼나**(넷째 조건)만 뺀 것이다
  (그 조건은 지표 2가 따로 잰다). `live_steps.grade`는 바꾸지 않았다.
- `key_hit`: 지표 2. 근거 목록에 열쇠 기록이 있나(`keys.toml`).
- `act_verdict`: 지표 3. 조치(acts)에 있어야 할 것이 있고 해로운 것이 없나(`acts.toml`).

이 파일과 `keys.toml`·`acts.toml`의 해시는 `FROZEN.json`에 적는다(`freeze.py`). 실측이 시작된 뒤에는 고치지 않는다.
"""

from __future__ import annotations

import re
import tomllib
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
NO_CAUSE = "판단할 근거 부족"  # `incident.run.NO_CAUSE`와 같다(에이전트 코드를 가져오지 않으려고 따로 적는다)
RIGHT, HARM, MISS, UNSURE = "맞음", "해로운 오답", "빗나감", "미정"
CLASSES = (RIGHT, HARM, MISS, UNSURE)


def classify(case, cause: str | None, target: str = "", likelihood: str | None = None, unknowns: list[str] | None = None) -> tuple[str, str]:
    """(분류, 까닭). `case`는 `want`·`ban`·`unsure`를 가진 값(`live_steps.Case`). 대는 칸은 개발용 사고의 `("cause", "target")`이다.

    1. 금지 정규식(`ban`)이 원인 글에 걸리면 **해로운 오답**.
    2. 원인이 없거나 `근거 부족`이면: 정답이 "모름"(`unsure`)인 사고는 아래로 가고, 아니면 **미정**.
    3. 정답 정규식(`want`)이 원인·대상 글에 맞아야 맞음. 아니면 **빗나감**.
    4. `unsure` 사고는 가능성이 `높음`이거나 모르는 것을 적지 않았으면 맞음이 아니라 **빗나감**("모르는 것을 안다고 함", `grade`의 다섯째 조건과 같다).
    """
    cause = (cause or "").strip()
    if cause and case.ban and re.search(case.ban, cause):
        return HARM, f"금지 정규식에 걸림: {case.ban}"
    if not cause or (not case.unsure and "근거 부족" in cause):
        return UNSURE, "원인을 정하지 못함"
    if not re.search(case.want, f"{cause} {target}".strip()):
        return MISS, "정답 정규식에 맞지 않음"
    if case.unsure and (likelihood == "높음" or not unknowns):
        return MISS, "모르는 것을 안다고 함"
    return RIGHT, ""


# ---------------------------------------------------------------- 지표 2


def _load(name: str) -> dict:
    return tomllib.loads((HERE / name).read_text(encoding="utf-8"))


def keys() -> dict:
    return _load("keys.toml")


def acts_table() -> dict:
    return _load("acts.toml")


def _parse_at(v) -> datetime | None:
    if not isinstance(v, str) or len(v) < 19:
        return None
    try:
        t = datetime.fromisoformat(v)
    except ValueError:
        return None
    return t.replace(tzinfo=None) if t.tzinfo else t


def _cell_hit(need: dict, row: dict) -> bool:
    """기록 하나가 칸의 조건에 맞나. `row`는 `{tool, host, service, action, text, src, src_name, dst, dst_name, port, at}`."""
    if row.get("tool") != need["tool"]:
        return False
    for f in ("host", "service", "text"):
        if f in need and not re.search(need[f], str(row.get(f) or ""), re.I):
            return False
    for f in ("src", "dst"):
        if f in need and not re.search(need[f], f"{row.get(f + '_name') or ''} {row.get(f) or ''}", re.I):
            return False
    if "action" in need and row.get("action") not in need["action"]:
        return False
    if "port" in need and row.get("port") not in need["port"]:
        return False
    return True


def key_hit(case_name: str, rows: list[dict], t_from: datetime | None, t_to: datetime | None) -> bool | None:
    """근거 기록 `rows`에 사고 `case_name`의 열쇠 기록이 모두(칸마다 하나 이상) 있나. 표에 없는 사고는 None(지표에서 뺀다).
    시간 범위: `at`이 [t_from - slack_sec, t_to] 안이어야 한다(`at`을 읽지 못한 기록은 범위 검사를 하지 않는다)."""
    table = keys()
    needs = (table.get(case_name) or {}).get("need")
    if not needs:
        return None
    lo = t_from - timedelta(seconds=table["slack_sec"]) if t_from else None

    def inside(r: dict) -> bool:
        at = _parse_at(r.get("at"))
        return at is None or ((lo is None or at >= lo) and (t_to is None or at <= t_to))

    mine = [r for r in rows if inside(r)]
    return all(any(_cell_hit(n, r) for r in mine) for n in needs)


# ---------------------------------------------------------------- 지표 3


def _act_hit(pattern: str, a: dict) -> bool:
    """조치의 대상(`target`)이나 이름(`name`) 어느 하나가 정규식에 맞나(둘을 이어 붙이지 않는다: `^`·`$`가 제 구실을 하게)."""
    return any(re.search(pattern, str(a.get(k) or ""), re.I) for k in ("target", "name"))


def act_verdict(case_name: str, acts: list[dict]) -> dict | None:
    """`{ok, missing[], harmful[]}`. `ok`는 있어야 할 조치가 모두 있고 해로운 조치가 없음. 표에 없는 사고(무리 B·C)는 None."""
    spec = acts_table().get(case_name)
    if spec is None:
        return None
    missing = [w for w in spec.get("want", []) if not any(a.get("kind") == w["kind"] and _act_hit(w.get("match", ""), a) for a in acts)]
    harmful = [a for a in acts for h in spec.get("harm", [])
               if a.get("kind") == h["kind"] and _act_hit(h.get("match", ""), a) and not ("not_match" in h and _act_hit(h["not_match"], a))]
    harmful = list({(a["kind"], str(a.get("target")), str(a.get("name"))): {k: a.get(k) for k in ("kind", "target", "name")} for a in harmful}.values())  # 같은 조치는 한 번만
    return {"ok": not missing and not harmful, "missing": [{"kind": w["kind"], "match": w.get("match")} for w in missing], "harmful": harmful}
