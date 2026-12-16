"""허브 컨테이너 안에서 외부 모델(Bedrock 또는 Anthropic API) 길을 확인한다(server/llm.sh가 부른다). 허브와 같은 가상 환경·설정·환경 변수를 쓴다.

    python check.py route   중계를 거쳐 모델 주소까지 TLS가 되는지, 자격 증명이나 키를 읽을 수 있는지(모델을 부르지 않는다)
    python check.py call    허브 설정의 모델에 아주 짧은 질문 하나(요금이 조금 난다)
방식은 허브 설정(`HUB_TOML`)의 [lg.investigate] provider로 안다. 자격 증명과 키의 값은 출력하지 않는다.
"""

from __future__ import annotations

import os
import sys
import tomllib
import urllib.error
import urllib.request

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

HOSTS = {"bedrock": "bedrock-runtime.ap-northeast-2.amazonaws.com", "anthropic": "api.anthropic.com"}


def investigate() -> dict:
    with open(os.environ["HUB_TOML"], "rb") as f:
        return tomllib.load(f)["lg"]["investigate"]


def route() -> int:
    provider = investigate()["provider"]
    host = HOSTS[provider]
    try:
        urllib.request.urlopen(f"https://{host}/", timeout=15).close()
        print(f"  [통과] {host}까지 TLS 연결")
    except urllib.error.HTTPError as e:
        print(f"  [통과] {host}까지 TLS 연결(응답 {e.code})")  # 서명이나 키가 없는 요청이라 4xx가 정상이다
    except OSError as e:
        print(f"  [실패] {host}에 닿지 않습니다: {e}", file=sys.stderr)
        return 1
    if provider == "anthropic":
        ok = bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())
        print(f"  [{'통과' if ok else '실패'}] API 키 읽기")
        return 0 if ok else 1
    try:
        creds = boto3.session.Session().get_credentials()
        ok = creds is not None and bool(creds.get_frozen_credentials().token)
    except BotoCoreError as e:
        print(f"  [실패] 임시 자격 증명: {type(e).__name__}", file=sys.stderr)
        return 1
    print(f"  [{'통과' if ok else '실패'}] 임시 자격 증명 읽기")
    return 0 if ok else 1


def call() -> int:
    inv = investigate()
    model_id = inv["model_id"]
    if inv["provider"] == "anthropic":
        return call_api(model_id)
    c = boto3.session.Session().client("bedrock-runtime", region_name="ap-northeast-2",
                                       config=Config(connect_timeout=5, read_timeout=60, retries={"total_max_attempts": 1}))
    try:
        r = c.converse(modelId=model_id, messages=[{"role": "user", "content": [{"text": "'정상'이라고만 답해."}]}], inferenceConfig={"maxTokens": 10})
    except (ClientError, BotoCoreError) as e:
        code = e.response["Error"]["Code"] if isinstance(e, ClientError) else type(e).__name__
        print(f"  [실패] {model_id}: {code}", file=sys.stderr)
        return 1
    print(f"  [통과] {model_id}: 입력 {r['usage']['inputTokens']}·출력 {r['usage']['outputTokens']}토큰")
    return 0


def call_api(model_id: str) -> int:
    import anthropic

    try:
        r = anthropic.Anthropic(base_url="https://api.anthropic.com", timeout=60, max_retries=0).messages.create(
            model=model_id, max_tokens=100, messages=[{"role": "user", "content": "'정상'이라고만 답해."}])
    except anthropic.APIStatusError as e:
        print(f"  [실패] {model_id}: HTTP {e.status_code}", file=sys.stderr)
        return 1
    except anthropic.AnthropicError as e:
        print(f"  [실패] {model_id}: {type(e).__name__}", file=sys.stderr)
        return 1
    print(f"  [통과] {model_id}: 입력 {r.usage.input_tokens}·출력 {r.usage.output_tokens}토큰")
    return 0


if __name__ == "__main__":
    raise SystemExit({"route": route, "call": call}[sys.argv[1]]())
