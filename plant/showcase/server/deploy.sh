#!/usr/bin/env bash
# 배포(서버, root). plant-showcase deploy가 이미지를 받고 구성 파일을 꺼낸 뒤 부른다.
#   deploy.sh <앱 이미지> <추론 서버 이미지>
# 1. 모델(GGUF)을 비공개 S3 버킷에서 받아 sha256을 대조한다(이미 있고 맞으면 건너뜀). 다르면 쓰지 않고 멈춘다.
# 2. 비밀값을 처음이면 만든다(init_secrets.py, root만 읽는 파일). 값은 출력하지 않는다.
# 3. runtime.env(이미지·경로, 비밀 아님)를 쓰고 docker compose up -d. 시연 날짜 기준일 파일(day.env)이 없으면 만든다.
#    조사 체험의 장비(gear/compose.yaml)는 host-guard를 깔고 걸린 것을 확인한 뒤에만 켠다(gear/guard-env.sh). 안 걸리면 장비 없이 뜬다.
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

# 업무 서버의 로그 볼륨(조사 체험 disklog). 크기가 정해진 실제 파일 시스템: 1GB 이미지 파일을 ext4로 만들어 루프로 붙인다(예약 블록 없음).
# 루트 디스크(60GB)는 채우지 않는다. 재부팅 뒤에도 붙도록 fstab에 적는다. 컨테이너는 이 폴더를 바인드로 쓴다(docker-compose.yml의 applog)
APPLOG_IMG="$BASE/applog.img"
APPLOG_DIR="$BASE/applog"
echo "== 로그 볼륨(1GB, $APPLOG_IMG → $APPLOG_DIR)"
mkdir -p "$APPLOG_DIR"
if [ ! -f "$APPLOG_IMG" ]; then
  fallocate -l 1G "$APPLOG_IMG"
  mkfs.ext4 -q -m 0 -L plant-applog "$APPLOG_IMG"
fi
# nofail이라 못 붙어도 부팅은 되지만, 그때 도커가 먼저 뜨면 컨테이너가 루트 디스크를 로그 볼륨으로 본다(lab.py는 크기가 2GB를 넘으면 쓰지 않는다).
# 그래서 도커보다 먼저 붙게 한다(x-systemd.before=는 systemd.mount의 fstab 옵션이다)
sed -i "\|^$APPLOG_IMG |d" /etc/fstab
echo "$APPLOG_IMG $APPLOG_DIR ext4 loop,nosuid,nodev,noexec,nofail,x-systemd.before=docker.service 0 0" >> /etc/fstab
systemctl daemon-reload 2>/dev/null || true
mountpoint -q "$APPLOG_DIR" || mount "$APPLOG_DIR"
chown 10500:10500 "$APPLOG_DIR" && chmod 0775 "$APPLOG_DIR"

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
APPLOG_FS=none
APPLOG_DEV=$APPLOG_DIR
APPLOG_OPT=bind
EOF
chmod 0644 "$BASE/runtime.env"
# 시연 날짜 기준일(day.env): 있으면 그대로 둔다(배포해도 날짜가 되돌아가지 않게). 없으면 마지막 시드 날(.seeded의 KST 날짜), 시드한 적이 없으면 오늘(KST).
# shellcheck disable=SC1091
. "$APPDIR/server/dayenv.sh"
if [ ! -f "$DAY_ENV" ]; then
  seeded_day=""
  if [ -f "$BASE/.seeded" ]; then seeded_day=$(TZ=Asia/Seoul date -d "$(cat "$BASE/.seeded")" +%F 2>/dev/null || true); fi
  write_day_env "$BASE/runtime.env" "${seeded_day:-$(kst_today)}"
  echo "== day.env 새로 씀: $(cat "$DAY_ENV" | tail -1)"
fi
echo "== 조사 체험의 장비: host-guard"
bash "$APPDIR/gear/guard-env.sh" "$BASE/runtime.env" --install
bash "$APPDIR/server/llm.sh" write-env  # 경보 조사 모델 방식(사내 모델·Bedrock)은 배포해도 그대로 둔다

cd "$APPDIR"
set_compose "$BASE/runtime.env" "$SECRETS/showcase.env"
echo "== 옛 실습망(장비 망과 대역이 겹친다. 없으면 건너뜀)"
bash "$APPDIR/gear/drop-old-lab.sh" plant-showcase
echo "== docker compose up -d"
# 옛 수집기를 먼저 멈춘다: mssql을 다시 만드는 동안의 DB 연결 실패가 경보로 올라 조사의 근거가 되지 않게(없으면 건너뜀, 마지막 up -d가 다시 띄운다)
"${C[@]}" stop collector || true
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
