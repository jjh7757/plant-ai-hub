"""시연 서버용 허브 설정(`hub.showcase.toml`)을 저장소의 `hub.toml`에서 만든다. 이미지 빌드 때 한 번 돈다(표준 라이브러리만).

바꾸는 것은 시연 절차 스크립트(`plant/tools/live_ai_demo.py`의 `write_day_envs`)와 같다.
- `[lg.local] enabled = true`, `provider = "openai_compat"`, `base_url = "http://127.0.0.1:8600/v1"`(파드 안 루프백), `model_cd`
- `timeout_sec`: CPU 추론(t3.xlarge)은 GPU 시연 PC보다 느려서 120초 → 600초(허브가 받는 최댓값)
- `[lg.routing] "helpdesk.reply" = "local"`(02 7.1절: 시연은 헬프데스크도 사내 모델), `"incident.compose" = "local"`(경보 조사 요약도 사내 모델)
- `[lg.investigate] enabled = false`는 바꾸지 않고 확인만 한다(이 서버는 인터넷으로 나가지 않아 외부 모델을 부르지 않는다. 켜져 있으면 빌드 중단)
저장소 `hub.toml`의 모양이 바뀌어 위 줄을 찾지 못하면 빌드를 멈춘다(조용히 다른 설정으로 뜨지 않게).

    python make_hub_toml.py <hub.toml> <출력 파일> [--model-cd kanana-2-3b-instruct-q8] [--bedrock-out <파일>]

`--bedrock-out`은 위 설정에서 **단계별 조사(`[lg.investigate]`)만** Bedrock으로 켠 둘째 파일을 만든다. 서버는 기본으로 첫 파일을 쓰고,
`server/llm.sh bedrock`으로 켰을 때만 둘째 파일로 허브를 띄운다. `--api-out`은 같은 방법으로 Anthropic API(Claude Opus 5.5)를 쓰는
파일을 만든다(`server/llm.sh api`). 헬프데스크·아침 점검·조사 요약은 둘째 파일에서도 사내 모델이다.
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


BEDROCK_MODEL = "global.anthropic.claude-opus-4-6-v1"  # 이 계정에서 부를 수 있는 모델(허브 README "시연 전용: 글로벌 추론 프로필"). 꾸민 자료만 보낸다


API_MODEL, API_EFFORT = "claude-opus-5-5", "medium"  # 2026-12-16 실측과 같은 조건(plant/agents/incident/README.md 실측 4)


def build_bedrock(out: str, model_id: str = BEDROCK_MODEL) -> str:
    """단계별 조사만 Bedrock으로 켠 설정."""
    return _investigate(out, (("enabled", "true"), ("provider", '"bedrock"'), ("model_id", f'"{model_id}"'), ("demo_data_only", "true")))


def build_api(out: str, model_id: str = API_MODEL) -> str:
    """단계별 조사만 Anthropic API로 켠 설정. 키는 여기 넣지 않는다(허브의 환경 변수 ANTHROPIC_API_KEY)."""
    return _investigate(out, (("enabled", "true"), ("provider", '"anthropic"'), ("model_id", f'"{model_id}"'), ("demo_data_only", "true"),
                              ("thinking", f'"{API_EFFORT}"')))


def _investigate(out: str, values: tuple[tuple[str, str], ...]) -> str:
    """`build`가 만든 설정에서 [lg.investigate]의 값만 바꾼다. 다른 표는 한 글자도 바꾸지 않는다."""
    m = re.search(r"(?ms)^\[lg\.investigate\]\s*$(.*?)(?=^\[|\Z)", out)
    if not m:
        raise SystemExit("[lg.investigate]가 없습니다.")
    sect = m.group(1)
    for key, value in values:
        sect, n = re.subn(rf"(?m)^{key}\s*=.*$", f"{key} = {value}", sect)
        if n != 1:
            raise SystemExit(f"hub.toml [lg.investigate]에 {key} 줄이 하나가 아닙니다({n}개).")
    return out[: m.start(1)] + sect + out[m.end(1):]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--model-cd", default="kanana-2-3b-instruct-q8")
    ap.add_argument("--timeout-sec", type=int, default=600)
    ap.add_argument("--bedrock-out")
    ap.add_argument("--api-out")
    a = ap.parse_args()
    text = build(Path(a.src).read_text(encoding="utf-8"), a.model_cd, a.timeout_sec)
    Path(a.out).write_text(text, encoding="utf-8")
    if a.bedrock_out:
        Path(a.bedrock_out).write_text(build_bedrock(text), encoding="utf-8")
        print(f"{a.bedrock_out}: 위와 같고 [lg.investigate]만 bedrock({BEDROCK_MODEL})", file=sys.stderr)
    if a.api_out:
        Path(a.api_out).write_text(build_api(text), encoding="utf-8")
        print(f"{a.api_out}: 위와 같고 [lg.investigate]만 anthropic({API_MODEL}, {API_EFFORT})", file=sys.stderr)
    print(f"{a.out}: [lg.local] 켬, helpdesk.reply·incident.compose = local, [lg.investigate] 끔, timeout_sec = {a.timeout_sec}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
