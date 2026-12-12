"""SCP 로컬 검사(자격 증명 불필요): JSON 문법, 크기(5,120자), Effect·Action·Condition 요약표.

사용:  python check_scp_local.py [SCP 폴더]
AWS 쪽 문법 검사는 validate_policies.ps1(자격 증명 필요)이 한다.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

SCP_LIMIT = 5120
EXPECTED = {
    "region-seoul-only",
    "bedrock-no-inference-profile",
    "bedrock-zero-retention",
    "bedrock-no-invocation-logging",
    "bedrock-no-api-key",
    "protect-logs",
}


def as_list(v):
    return v if isinstance(v, list) else [v]


def main() -> int:
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "scp"
    files = sorted(folder.glob("*.json"))
    bad = 0
    found = {f.stem for f in files}
    if found != EXPECTED:
        print(f"[실패] 정책 파일 목록이 설계와 다르다. 없음={EXPECTED - found} 더 있음={found - EXPECTED}")
        bad += 1
    for f in files:
        raw = f.read_text(encoding="utf-8")
        try:
            doc = json.loads(raw)
        except json.JSONDecodeError as e:
            print(f"[실패] {f.name}: JSON 문법 오류 {e}")
            bad += 1
            continue
        compact = json.dumps(doc, separators=(",", ":"), ensure_ascii=False)
        size_ok = len(raw) <= SCP_LIMIT and len(compact) <= SCP_LIMIT
        print(f"\n## {f.name}  원문 {len(raw)}자 / 공백 제거 {len(compact)}자 (한도 {SCP_LIMIT}) -> {'통과' if size_ok else '초과'}")
        if not size_ok:
            bad += 1
        if doc.get("Version") != "2012-10-17":
            print("[실패] Version 이 2012-10-17 이 아니다")
            bad += 1
        for s in as_list(doc["Statement"]):
            if s.get("Effect") != "Deny":
                print(f"[주의] {s.get('Sid')}: Effect 가 Deny 가 아니다")
            kind = "NotAction" if "NotAction" in s else "Action"
            acts = as_list(s[kind])
            cond = json.dumps(s.get("Condition", {}), ensure_ascii=False)
            res = as_list(s.get("Resource", []))
            print(f"- {s['Sid']}: {s['Effect']} {kind}={len(acts)}개 {acts if len(acts) <= 6 else acts[:4] + ['...']}")
            print(f"    Resource={res}  Condition={cond}")
    print("\n결과:", "모두 통과" if bad == 0 else f"{bad}건 문제")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
