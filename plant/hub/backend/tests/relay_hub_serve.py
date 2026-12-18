"""경보 조사 실측(`plant/agents/incident/live_steps.py --relay 뿌리`)이 허브를 띄우는 스크립트. 이름이 `test_`로 시작하지 않아 pytest가 모으지 않는다.

    uv run python tests/relay_hub_serve.py --relay 뿌리 [--relay-model 이름] [--relay-timeout 초] -- serve --port 8550

`--` 뒤는 `hub` 명령 그대로다(`hub.cli.main`). `redteam_serve.py --relay`와 같은 중계 공급자(`redteam_relay.py`)를 쓰되, 시도마다 폴더가 바뀌는 점이 다르다:

- 중계 폴더는 **뿌리의 `CURRENT`가 가리키는 폴더**(`a-NNNN`)다. 차례(`req-NNN.json`)마다 그때 `CURRENT`를 읽어 그 폴더에 쓴다. 실행기(`live_steps.py`)가 사고마다
  새 폴더를 만들고 `CURRENT`를 옮긴다. `CURRENT`가 없거나 가리키는 폴더에 `done.json`이 있으면(사고 밖에서 난 조사: 기준 수집 때 이미 난 경보 등)
  **기다리지 않고** 일시 오류가 아닌 `ProviderError`로 곧 닫는다. 답하는 쪽이 사고와 상관없는 요청을 받지 않게 하고, 그 조사가 600초를 붙잡지 않게 한다.
- 그 밖의 것(조사 시간 제한을 이 프로세스 안에서만 올리는 것, 토큰은 글자 수/4 어림, 감사 `LLM호출`의 `provider=relay`·`model_id`)은 `redteam_relay.py`와 같다.
- hub.toml·허브 운영 코드는 고치지 않는다. 공급자 객체(`investigate.set_provider`)와 이 프로세스의 `from_settings` 결과만 바뀐다.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import redteam_relay  # noqa: E402
from hub.modules.lg.providers import ProviderError, StepRequest, StepResult  # noqa: E402
from redteam_relay import RelayInvestigator  # noqa: E402


def active_dir(root: Path) -> Path | None:
    """뿌리의 `CURRENT`가 가리키는, 아직 끝나지 않은 폴더. 없으면 None."""
    try:
        name = (root / "CURRENT").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return None
    d = root / name
    return d if d.is_dir() and not (d / "done.json").exists() else None


class RootRelay(RelayInvestigator):
    """차례마다 `CURRENT`가 가리키는 폴더로 `RelayInvestigator.step`을 한다."""

    def __init__(self, root: Path, *, model_id: str = redteam_relay.DEFAULT_MODEL, timeout_sec: float = redteam_relay.DEFAULT_TIMEOUT,
                 poll: float = redteam_relay.POLL_SEC):
        super().__init__(root, model_id=model_id, timeout_sec=timeout_sec, poll=poll)
        self.root = Path(root)

    def step(self, req: StepRequest) -> StepResult:
        d = active_dir(self.root)
        if d is None:
            raise ProviderError("no_relay_folder", "중계 폴더가 열려 있지 않습니다(사고 밖에서 난 조사).", transient=False)
        self.folder = d
        self.n = max((int(m.group(1)) for p in d.iterdir() if (m := redteam_relay._REQ.match(p.name))), default=0)
        return super().step(req)


def install(root: Path, model_id: str = redteam_relay.DEFAULT_MODEL, timeout_sec: float = redteam_relay.DEFAULT_TIMEOUT) -> RootRelay:
    """`redteam_relay.install`(시간 제한을 이 프로세스 안에서만 올림)을 한 뒤 공급자를 `RootRelay`로 바꾼다."""
    from hub.modules.lg import investigate

    redteam_relay.install(root, model_id, timeout_sec)
    p = RootRelay(root, model_id=model_id, timeout_sec=timeout_sec)
    investigate.set_provider(p)
    return p


def main(argv: list[str]) -> int:
    if "--" not in argv:
        raise SystemExit("사용: relay_hub_serve.py --relay 뿌리 [--relay-model 이름] [--relay-timeout 초] -- <hub 명령>")
    i = argv.index("--")
    mine, rest = argv[:i], argv[i + 1:]
    if any(a == "--host" or a.startswith("--host=") for a in rest):
        raise SystemExit("주소는 바꿀 수 없습니다(127.0.0.1).")
    root, model, timeout = None, redteam_relay.DEFAULT_MODEL, redteam_relay.DEFAULT_TIMEOUT
    while mine:
        a = mine.pop(0)
        if a == "--relay" and mine:
            root = Path(mine.pop(0))
        elif a == "--relay-model" and mine:
            model = mine.pop(0)
        elif a == "--relay-timeout" and mine:
            try:
                timeout = float(mine.pop(0))
            except ValueError:
                raise SystemExit("--relay-timeout은 초(숫자)입니다.") from None
            if not 10 <= timeout <= 1500:
                raise SystemExit("--relay-timeout은 10~1500초입니다(허브가 조사 건을 닫는 30분 안).")
        else:
            raise SystemExit(f"모르는 인자: {a}")
    if root is None:
        raise SystemExit("--relay 뿌리가 필요합니다.")
    try:
        p = install(root, model, timeout)
    except ValueError as e:
        raise SystemExit(str(e)) from None
    print(f"relay_hub_serve: 조사 공급자를 파일 중계로 고정했습니다(뿌리 {root.name}, model_id {p.model_id}, 차례마다 {p.timeout_sec:.0f}초까지 기다림).",
          file=sys.stderr, flush=True)
    from hub.cli import main as hub_main

    return hub_main(rest)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
