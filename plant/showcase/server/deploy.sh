#!/usr/bin/env bash
# 배포(서버, root). plant-showcase deploy가 이미지를 받고 구성 파일을 꺼낸 뒤 부른다.
#   deploy.sh <앱 이미지> <추론 서버 이미지>
# 1. 모델(GGUF)을 비공개 S3 버킷에서 받아 sha256을 대조한다(이미 있고 맞으면 건너뜀). 다르면 쓰지 않고 멈춘다.
# 2. 비밀값을 처음이면 만든다(init_secrets.py, root만 읽는 파일). 값은 출력하지 않는다.
# 3. runtime.env(이미지·경로, 비밀 아님)를 쓰고 docker compose up -d.
# 4. 처음 배포(시드한 적 없음)면 reseed.sh로 이어서 시드한다.
set -euo pipefail

APP_IMAGE=${1:?앱 이미지}
LLAMA_IMAGE=${2:?추론 서버 이미지}
BASE=/opt/plant-showcase
# shellcheck disable=SC1091
. "$BASE/showcase.conf"
APPDIR="$BASE/app/showcase"
SECRETS="$BASE/secrets"
MODELS="$BASE/models"
SRC="$BASE/model-src/kanana-2-3b-instruct"
umask 022

echo "== 모델 파일: s3://$MODEL_BUCKET/$MODEL_KEY → $MODELS/$MODEL_FILE (sha256 대조)"
mkdir -p "$MODELS" "$SRC"
chown 10500:10500 "$SRC"
have=""
[ -f "$MODELS/$MODEL_FILE" ] && have=$(sha256sum "$MODELS/$MODEL_FILE" | cut -d' ' -f1)
if [ "$have" != "$MODEL_SHA256" ]; then
  tmp="$MODELS/.$MODEL_FILE.part"
  aws s3 cp --only-show-errors "s3://$MODEL_BUCKET/$MODEL_KEY" "$tmp"
  got=$(sha256sum "$tmp" | cut -d' ' -f1)
  if [ "$got" != "$MODEL_SHA256" ]; then
    rm -f "$tmp"
    echo "모델 sha256이 기대값과 다릅니다(받은 것 $got). 쓰지 않습니다." >&2
    exit 1
  fi
  mv "$tmp" "$MODELS/$MODEL_FILE"
fi
chmod 0644 "$MODELS/$MODEL_FILE"
echo "  일치 $MODEL_SHA256"

echo "== 비밀값(처음이면 만든다)"
python3 "$APPDIR/server/init_secrets.py" "$SECRETS"

cat > "$BASE/runtime.env" <<EOF
# deploy.sh가 쓴다(비밀 아님)
COMPOSE_PROJECT_NAME=plant-showcase
APP_IMAGE=$APP_IMAGE
LLAMA_IMAGE=$LLAMA_IMAGE
MODEL_DIR=$MODELS
MODEL_FILE=$MODEL_FILE
MODEL_SHA256=$MODEL_SHA256
MODEL_SRC_DIR=$SRC
MODEL_SRC_DIRNAME=kanana-2-3b-instruct
SECRETS_DIR=$SECRETS
SHOWCASE_DOMAIN=$SHOWCASE_DOMAIN
SHOWCASE_SCHEME=https
SHOWCASE_DEMO_PASSWORD='$SHOWCASE_DEMO_PASSWORD'
LLAMA_CPUS=${LLAMA_CPUS:-3}
LLM_THREADS=${LLM_THREADS:-3}
EOF
chmod 0644 "$BASE/runtime.env"

cd "$APPDIR"
C=(docker compose --env-file "$BASE/runtime.env" --env-file "$SECRETS/showcase.env")
echo "== docker compose up -d"
"${C[@]}" up -d --remove-orphans --wait --wait-timeout 600 mssql mailpit llama caddy
if [ ! -f "$BASE/.seeded" ]; then
  echo "== 처음 배포: 시드"
  exec bash "$APPDIR/server/reseed.sh"
fi
"${C[@]}" up -d --remove-orphans
bash "$APPDIR/server/health.sh"
docker image prune -f --filter "until=168h" >/dev/null || true
echo "배포 끝: $APP_IMAGE"
