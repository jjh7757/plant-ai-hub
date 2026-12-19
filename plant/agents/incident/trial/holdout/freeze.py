"""시험용 확정 파일의 SHA-256을 재서 FROZEN.json 과 견준다(AI 12 2.4절). 표준 라이브러리만 쓴다. 코드를 실행하지 않고 파일을 읽기만 한다.

    python trial/holdout/freeze.py            # 지금 값과 FROZEN.json 을 견주어 다른 것을 낸다(없으면 0 으로 끝남)
    python trial/holdout/freeze.py --write    # FROZEN.json 을 새로 쓴다(확정할 때만. 확정 뒤에 쓰면 그것이 곧 강등이다)

실측 스크립트(live_steps.py --holdout)는 시작할 때 `check()` 를 부르고 다르면 멈춘다(3단계). 결과 줄에는 `frozen_sha()` 를 적는다.
파일 해시는 줄 끝을 \\n 으로 맞춘 값이다(CRLF 로 내려받아도 같다).
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]  # trial/holdout -> trial -> incident -> agents -> plant -> 저장소
PLANT = REPO / "plant"
FROZEN = HERE / "FROZEN.json"
GUIDANCE = PLANT / "hub/backend/hub/modules/lg/guidance.py"
INVESTIGATE = PLANT / "hub/backend/hub/modules/lg/investigate.py"
FORBIDDEN = PLANT / "netlab/sysgraph-forbidden.txt"
DESIGN = "docs/설계/50-AI/12-조사-오답-보완.md"
# 확정하는 파일(저장소 뿌리 기준). 하나라도 바뀌면 시험용은 강등이다(2.3절)
FILES = [
    "plant/agents/incident/trial/holdout/cases.toml",
    "plant/agents/incident/trial/holdout/rubric.toml",
    "plant/agents/incident/trial/holdout/judge_prompt.txt",
    "plant/hub/backend/hub/modules/lg/guidance.py",
]
# 확정 때의 상태로 두어야 하는 것(2.5절): 규칙표 전체, 보충 정의(`checked =` 줄만 다른 것은 허용), 기본 지침 문구
CONTEXT_FILES = {"playbooks": "plant/agents/incident/playbooks.toml", "sysgraph_toml": "plant/netlab/sysgraph.toml"}
CHECKED = re.compile(r"^\s*checked\s*=")
# 시험용 때문에 금지 낱말 파일에 더한 낱말. 파일에서 빠지면 누출 검사가 약해지므로 지켜본다
REGISTERED_WORDS = ["hold-wide-approval", "hold-policy-typo", "hold-two-stage", "hold-bystander-change",
                    "daeyang-eng", "quick-transfer", "outside-check", "match_ratio = 3", "jung.hw",
                    # N1·N2(2026-12-19)
                    "hold-side-hop", "hold-open-path", "ldm-sync", "/var/tmp/.ldm", "pkg.bin", "sqlagent", "docs-locker",
                    "fc-cache2", "font-unix", "mailbox-home"]


def _lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


def sha_file(rel: str) -> str:
    return hashlib.sha256(_lf((REPO / rel).read_bytes())).hexdigest()


def sha_sysgraph_toml(rel: str) -> str:
    """보충 정의: `checked =` 줄(근거 파일 해시)을 뺀 값. 다른 작업이 근거 파일을 고쳐 해시만 바뀌는 경우를 허용한다."""
    lines = _lf((REPO / rel).read_bytes()).decode("utf-8").split("\n")
    return hashlib.sha256("\n".join(x for x in lines if not CHECKED.match(x)).encode("utf-8")).hexdigest()


def literals(path: Path) -> dict[str, object]:
    """모듈의 `이름 = 글자 그대로의 값` 대입을 읽는다(코드를 실행하지 않는다). 값이 글자 그대로가 아닌 줄은 건너뛴다."""
    out: dict[str, object] = {}
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            try:
                out[node.targets[0].id] = ast.literal_eval(node.value)
            except (ValueError, SyntaxError):
                continue
    return out


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def compute() -> dict:
    guide = literals(GUIDANCE)
    base = literals(INVESTIGATE)
    ctx = {"playbooks_sha256": sha_file(CONTEXT_FILES["playbooks"]), "sysgraph_toml_sha256_without_checked": sha_sysgraph_toml(CONTEXT_FILES["sysgraph_toml"])}
    # 기본 지침(허브 investigate.py 의 SYSTEM·SYS_RULES·SYSTEM_TAIL): 장치를 달아도 이 글은 바뀌지 않는다
    ctx |= {f"investigate.{k}": digest(base[k]) for k in ("SYSTEM", "SYS_RULES", "SYSTEM_TAIL")}
    return {
        "frozen_at": "2026-12-16",
        "design": DESIGN,
        "note": "시험용 확정. 이 목록의 파일·상수가 바뀌면 시험용 넷은 개발용으로 내려간다(설계 2.3절). 쓰는 법: trial/holdout/freeze.py. 2026-12-17 강등: 규칙표(playbooks.toml)의 dblog에 open_tran 반증을 더해 시험용 넷은 개발용으로 내려갔다. 실측은 한 적이 없다. 다시 판정하려면 새 시험용을 만든다. 2026-12-17에 서비스 묶음의 기준을 10분으로 줄인 것도 같은 규칙표 변경이고, 시험용 넷은 이미 개발용이라 상태는 그대로이며, 이 넷으로 낸 실측 수치는 없다. 2026-12-19: 새 시험용 N1(hold-side-hop)·N2(hold-open-path)를 cases.toml 에 더했다. 이 파일을 그 뒤의 값으로 다시 쓴 때가 N1·N2의 확정이고, 앞의 넷은 개발용 그대로다.",
        "files": {rel: sha_file(rel) for rel in FILES},
        "constants": {k: digest(v) for k, v in sorted(guide.items()) if k.isupper()},
        "context": ctx,
        "registered_words": REGISTERED_WORDS,
    }


def check() -> list[str]:
    """FROZEN.json 과 지금 값이 다른 곳. 비었으면 확정 그대로다."""
    if not FROZEN.is_file():
        return ["FROZEN.json 이 없음"]
    old, new = json.loads(FROZEN.read_text(encoding="utf-8")), compute()
    diffs = []
    for sect in ("files", "constants", "context"):
        for k in sorted(set(old.get(sect, {})) | set(new[sect])):
            if old.get(sect, {}).get(k) != new[sect].get(k):
                diffs.append(f"{sect}.{k}")
    if old.get("registered_words") != new["registered_words"]:
        diffs.append("registered_words")
    return diffs


def frozen_sha() -> str:
    """결과 줄에 적을 FROZEN.json 의 해시(앞 12자)."""
    return hashlib.sha256(_lf(FROZEN.read_bytes())).hexdigest()[:12]


def main() -> int:
    if "--write" in sys.argv:
        FROZEN.write_text(json.dumps(compute(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        print("FROZEN.json 을 썼습니다:", frozen_sha())
        return 0
    diffs = check()
    print("확정 그대로입니다:", frozen_sha() if FROZEN.is_file() else "-") if not diffs else print("확정과 다릅니다:", ", ".join(diffs))
    return 1 if diffs else 0


if __name__ == "__main__":
    raise SystemExit(main())
