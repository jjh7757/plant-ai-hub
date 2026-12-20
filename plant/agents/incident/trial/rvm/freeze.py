"""규칙 대 모델 견주기의 확정 파일(AI 27 7절)의 SHA-256을 재서 FROZEN.json 과 견준다. 표준 라이브러리만 쓴다. 코드를 실행하지 않고 파일을 읽기만 한다.

    python trial/rvm/freeze.py            # 지금 값과 FROZEN.json 을 견주어 다른 것을 낸다(같으면 0 으로 끝남)
    python trial/rvm/freeze.py --write    # FROZEN.json 을 새로 쓴다(확정할 때만. 모델의 결론을 하나라도 본 뒤에 쓰면 그것이 곧 확정이 아니다)

확정하는 것(7절 1~3): `keys.toml`(지표 2), `acts.toml`(지표 3), `score.py`(지표 1 분류와 지표 2·3 판정 함수).
`live_steps.py --shadow`는 시작할 때 `check()`를 부르고 다르면 멈춘다(`--stub`은 알리기만 한다). 결과 줄에는 `frozen_sha()`를 적는다.
파일 해시는 줄 끝을 \\n 으로 맞춘 값이다(CRLF 로 내려받아도 같다). 4번(반복 수·사고 목록·해석 기준)은 설계서와 `summary.py`에 있고 여기서 해시하지 않는다.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FROZEN = HERE / "FROZEN.json"
FILES = ["keys.toml", "acts.toml", "score.py"]
DESIGN = "docs/설계/50-AI/27-규칙만-대-모델-조사.md"


def _lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def compute() -> dict:
    return {"design": DESIGN, "note": "초안 해시(2026-12-20 구현 직후). 검토를 마치고 `--write`로 다시 쓴 때가 확정이다. 모델의 결론을 하나라도 본 뒤에는 이 세 파일을 고치지 않는다(설계 7절).",
            "files": {name: hashlib.sha256(_lf((HERE / name).read_bytes())).hexdigest() for name in FILES}}


def check() -> list[str]:
    """FROZEN.json 과 지금 값이 다른 곳. 비었으면 확정 그대로다."""
    if not FROZEN.is_file():
        return ["FROZEN.json 이 없음"]
    old, new = json.loads(FROZEN.read_text(encoding="utf-8")), compute()
    return [f"files.{k}" for k in sorted(set(old.get("files", {})) | set(new["files"])) if old.get("files", {}).get(k) != new["files"].get(k)]


def frozen_sha() -> str:
    """결과 줄에 적을 FROZEN.json 의 해시(앞 12자)."""
    return hashlib.sha256(_lf(FROZEN.read_bytes())).hexdigest()[:12]


def main() -> int:
    if "--write" in sys.argv:
        FROZEN.write_text(json.dumps(compute(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        print("FROZEN.json 을 썼습니다:", frozen_sha())
        return 0
    diffs = check()
    print("확정 그대로입니다:", frozen_sha()) if not diffs else print("확정과 다릅니다:", ", ".join(diffs))
    return 1 if diffs else 0


if __name__ == "__main__":
    raise SystemExit(main())
