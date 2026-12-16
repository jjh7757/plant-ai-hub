#!/usr/bin/env bash
# 배포(서버, root). plant-showcase deploy가 이미지를 받고 구성 파일을 꺼낸 뒤 부른다.
#   deploy.sh <앱 이미지> <추론 서버 이미지>
# 1. 모델(GGUF)을 비공개 S3 버킷에서 받아 sha256을 대조한다(이미 있고 맞으면 건너뜀). 다르면 쓰지 않고 멈춘다.
# 2. 비밀값을 처음이면 만든다(init_secrets.py, root만 읽는 파일). 값은 출력하지 않는다.
# 3. runtime.env(이미지·경로, 비밀 아님)를 쓰고 docker compose up -d.
# 4. 처음 배포(시드한 적 없음)면 reseed.sh로 이어서 시드한다.
set -euo pipefail
# 전체 출력은 서버 로그 파일에 남기고, 끝날 때 잡음(이미지 받기 진행) 줄을 뺀 끝부분만 내보낸다.
# SSM은 출력 앞쪽 24,000자만 돌려주므로, 그대로 두면 실패한 뒷부분이 잘린다(2026-12-12 첫 배포에서 겪음).
# 바깥 스크립트가 이미 기록 중이면(SHOWCASE_LOGGING) 같은 파일에 이어 쓴다.
LOGDIR=${SHOWCASE_LOG_DIR:-/var/log/plant-showcase}
if [ -z "${SHOWCASE_LOGGING:-}" ] && mkdir -p "$LOGDIR" 2>/dev/null && [ -w "$LOGDIR" ]; then
  export SHOWCASE_LOGGING=1
  LOG="$LOGDIR/$(basename "$0" .sh)-$(date +%Y%m%dT%H%M%S).log"
  exec 3>&1 >"$LOG" 2>&1
  trap 'rc=$?; { echo "----- 전체 기록: $LOG (잡음 줄을 뺀 끝 150줄) -----"; grep -vE "Pulling|Pull complete|Download|Extracting|Waiting|Verifying|Already exists|Digest:|Status: " "$LOG" | tail -n 150; echo "종료 코드 $rc"; } >&3; exit $rc' EXIT
fi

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
bash "$APPDIR/server/llm.sh" write-env  # 경보 조사 모델 방식(사내 모델·Bedrock)은 배포해도 그대로 둔다

cd "$APPDIR"
C=(docker compose --env-file "$BASE/runtime.env" --env-file "$SECRETS/showcase.env")
echo "== docker compose up -d"
"${C[@]}" up -d --remove-orphans --wait --wait-timeout 600 mssql mailpit llama caddy
# 운영 DB의 로그인·DB·마스터 키·백업 인증서(plant/db/init.sql, 다시 돌려도 안전). 앱의 depends_on으로도 돌지만,
# 첫 배포는 앱보다 시드를 먼저 하므로 여기서 직접 돌린다(2026-12-12 첫 배포에서 인증서가 없어 복구 시험 준비가 멈춤)
"${C[@]}" run --rm mssql-init
# 앱 폴더($BASE/app)는 배포마다 통째로 바뀐다. Caddy가 붙잡은 옛 폴더(안내 페이지·Caddyfile)를 놓도록 다시 만든다
# (2026-12-12 두 번째 배포에서 안내 페이지만 404였던 원인)
"${C[@]}" up -d --force-recreate --no-deps caddy
if [ ! -f "$BASE/.seeded" ]; then
  echo "== 처음 배포: 시드"
  bash "$APPDIR/server/reseed.sh"
  exit 0
fi
"${C[@]}" up -d --remove-orphans
bash "$APPDIR/server/health.sh"
echo "== 하루 모델 한도(재시드 없이 바뀐 값을 넣는다)"
"${C[@]}" --profile reseed run --rm --no-deps seeder quotas
docker image prune -f --filter "until=168h" >/dev/null || true
echo "배포 끝: $APP_IMAGE"
