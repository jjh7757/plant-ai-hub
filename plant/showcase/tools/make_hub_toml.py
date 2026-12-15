"""시연 서버용 허브 설정(`hub.showcase.toml`)을 저장소의 `hub.toml`에서 만든다. 이미지 빌드 때 한 번 돈다(표준 라이브러리만).

바꾸는 것은 시연 절차 스크립트(`plant/tools/live_ai_demo.py`의 `write_day_envs`)와 같다.
- `[lg.local] enabled = true`, `provider = "openai_compat"`, `base_url = "http://127.0.0.1:8600/v1"`(파드 안 루프백), `model_cd`
- `timeout_sec`: CPU 추론(t3.xlarge)은 GPU 시연 PC보다 느려서 120초 → 600초(허브가 받는 최댓값)
- `[lg.routing] "helpdesk.reply" = "local"`(02 7.1절: 시연은 헬프데스크도 사내 모델), `"incident.compose" = "local"`(경보 조사 요약도 사내 모델)
- `[lg.investigate] enabled = false`는 바꾸지 않고 확인만 한다(이 서버는 인터넷으로 나가지 않아 외부 모델을 부르지 않는다. 켜져 있으면 빌드 중단)
저장소 `hub.toml`의 모양이 바뀌어 위 줄을 찾지 못하면 빌드를 멈춘다(조용히 다른 설정으로 뜨지 않게).

    python make_hub_toml.py <hub.toml> <출력 파일> [--model-cd kanana-2-3b-instruct-q8]
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path


def build(text: str, model_cd: str, timeout_sec: int) -> str:
    head, sep, tail = text.partition("\n[lg.local]\n")
    if not sep:
        raise SystemExit("hub.toml에 [lg.local]이 없습니다.")
    sect, sep2, rest = tail.partition("\n[lg.routing]")
    if not sep2:
        raise SystemExit("hub.toml에 [lg.routing]이 없습니다.")
    for key, value in (("enabled", "true"), ("provider", '"openai_compat"'), ("base_url", '"http://127.0.0.1:8600/v1"'),
                       ("model_cd", f'"{model_cd}"'), ("timeout_sec", str(timeout_sec))):
        sect, n = re.subn(rf"(?m)^{key}\s*=.*$", f"{key} = {value}", sect)
        if n != 1:
            raise SystemExit(f"hub.toml [lg.local]에 {key} 줄이 하나가 아닙니다({n}개).")
    out = head + "\n[lg.local]\n" + sect + "\n[lg.routing]" + rest
    if not re.search(r'(?m)^"?briefing\.compose"?\s*=\s*"auto"', out):
        raise SystemExit('hub.toml [lg.routing]에 briefing.compose = "auto"가 없습니다.')
    out, n = re.subn(r'(?m)^"helpdesk\.reply"\s*=\s*"\w+"', '"helpdesk.reply" = "local"', out)
    if n != 1:
        raise SystemExit("hub.toml [lg.routing]에 helpdesk.reply 줄이 없습니다.")
    out, n = re.subn(r'(?m)^"incident\.compose"\s*=\s*"\w+"', '"incident.compose" = "local"', out)
    if n != 1:
        raise SystemExit("hub.toml [lg.routing]에 incident.compose 줄이 없습니다.")
    if not re.search(r'(?m)^full_text_purposes\s*=\s*\[[^\]]*"incident\.compose"', out):
        raise SystemExit("hub.toml [lg.local] full_text_purposes에 incident.compose가 없습니다(사내 모델에 본문을 못 보냅니다).")
    inv = re.search(r"(?ms)^\[lg\.investigate\]\s*$(.*?)(?=^\[|\Z)", out)
    if not inv or not re.search(r"(?m)^enabled\s*=\s*false\s*$", inv.group(1)):
        raise SystemExit("hub.toml [lg.investigate]는 enabled = false여야 합니다(시연 서버는 외부 모델을 부르지 않는다).")
    return "# 시연 서버(plant/showcase)용. 이미지 빌드 때 plant/showcase/tools/make_hub_toml.py가 저장소 hub.toml에서 만든다.\n" + out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--model-cd", default="kanana-2-3b-instruct-q8")
    ap.add_argument("--timeout-sec", type=int, default=600)
    a = ap.parse_args()
    text = build(Path(a.src).read_text(encoding="utf-8"), a.model_cd, a.timeout_sec)
    Path(a.out).write_text(text, encoding="utf-8")
    print(f"{a.out}: [lg.local] 켬, helpdesk.reply·incident.compose = local, [lg.investigate] 끔, timeout_sec = {a.timeout_sec}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
