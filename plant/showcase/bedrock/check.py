"""허브 컨테이너 안에서 Bedrock 길을 확인한다(server/llm.sh가 부른다). 허브와 같은 가상 환경·설정·환경 변수를 쓴다.

    python check.py route   중계를 거쳐 Bedrock 주소까지 TLS가 되는지, 임시 자격 증명을 읽을 수 있는지(모델을 부르지 않는다)
    python check.py call    허브 설정의 모델에 아주 짧은 질문 하나(요금이 조금 난다)
자격 증명의 값은 출력하지 않는다.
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

HOST = "bedrock-runtime.ap-northeast-2.amazonaws.com"


def route() -> int:
    try:
        urllib.request.urlopen(f"https://{HOST}/", timeout=15)
    except urllib.error.HTTPError as e:
        print(f"  [통과] Bedrock 주소까지 TLS 연결(응답 {e.code})")  # 서명 없는 요청이라 4xx가 정상이다
    except OSError as e:
        print(f"  [실패] Bedrock 주소에 닿지 않습니다: {e}", file=sys.stderr)
        return 1
    try:
        creds = boto3.session.Session().get_credentials()
        ok = creds is not None and bool(creds.get_frozen_credentials().token)
    except BotoCoreError as e:
        print(f"  [실패] 임시 자격 증명: {type(e).__name__}", file=sys.stderr)
        return 1
    print(f"  [{'통과' if ok else '실패'}] 임시 자격 증명 읽기")
    return 0 if ok else 1


def call() -> int:
    with open(os.environ["HUB_TOML"], "rb") as f:
        model_id = tomllib.load(f)["lg"]["investigate"]["model_id"]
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


if __name__ == "__main__":
    raise SystemExit({"route": route, "call": call}[sys.argv[1]]())
