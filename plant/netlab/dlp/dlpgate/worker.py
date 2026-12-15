"""메일 한 통을 검사하는 별도 프로세스. 사용: python -m dlpgate.worker <설정 폴더> <메일 파일>
표준 출력에 Findings JSON 한 줄. 열기가 오래 걸리거나 메모리를 많이 써도 milter 본체는 영향이 없다(부모가 시간·메모리 상한을 걸고 죽인다)."""

from __future__ import annotations

import sys
from pathlib import Path

from .config import load_policy, load_registry
from .scan import scan_message


def main(argv: list[str]) -> int:
    conf, path = Path(argv[1]), Path(argv[2])
    policy = load_policy(conf / "policy.toml")
    registry = load_registry(conf / "registry.toml")
    findings = scan_message(path.read_bytes(), policy, registry)
    sys.stdout.write(findings.to_json() + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
