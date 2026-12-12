#!/bin/sh
# 사내 추론 서버 시작(AI 04 5.2·5.3절).
# 1) 모델 파일의 sha256을 MODEL_SHA256과 대조한다. 다르면 띄우지 않는다(바꿔 끼운 모델로는 시작하지 않음).
# 2) API 키는 환경 변수 LLM_API_KEY로 받아 tmpfs(/run/llm)의 파일로 옮기고 환경에서 지운다. 명령 인자에 키를 쓰지 않는다(--api-key-file).
# 3) 보안 옵션은 시연 PC의 .claude/launch.json `local-llm`과 같다: 루프백만 묶음, 웹 화면·슬롯 끔, 오프라인, 병렬 1, 생각 기능 끔.
#    파드(같은 네트워크 이름공간) 밖에서는 닿지 않는다. 컨텍스트는 메모리(16GB 서버)에 맞춰 LLM_CTX(기본 8192)로 줄였다.
set -eu

MODEL="${MODEL_PATH:?MODEL_PATH가 없습니다}"
: "${MODEL_SHA256:?MODEL_SHA256이 없습니다}"
: "${LLM_API_KEY:?LLM_API_KEY가 없습니다}"

if [ ! -f "$MODEL" ]; then
  echo "모델 파일이 없습니다: $MODEL" >&2
  exit 1
fi
echo "모델 sha256 대조 중: $MODEL"
ACTUAL="$(sha256sum "$MODEL" | cut -d' ' -f1)"
if [ "$ACTUAL" != "$MODEL_SHA256" ]; then
  echo "모델 sha256이 다릅니다(기대 ${MODEL_SHA256}, 실제 ${ACTUAL}). 띄우지 않습니다." >&2
  exit 1
fi
echo "모델 sha256 일치"

umask 077
KEY_FILE=/run/llm/api-key
printf '%s' "$LLM_API_KEY" > "$KEY_FILE"
unset LLM_API_KEY

exec /opt/llama/llama-server \
  -m "$MODEL" \
  --alias "${MODEL_ALIAS:-kanana-2-3b-instruct-q8}" \
  --host 127.0.0.1 \
  --port 8600 \
  --api-key-file "$KEY_FILE" \
  --no-webui \
  --no-slots \
  --offline \
  -c "${LLM_CTX:-8192}" \
  -np 1 \
  -t "${LLM_THREADS:-4}" \
  --chat-template-kwargs '{"thinking_mode":"no_think"}'
