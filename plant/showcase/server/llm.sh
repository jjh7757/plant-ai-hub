#!/usr/bin/env bash
# 경보 조사 모델 바꾸기(서버, root). 기본은 사내 모델(local)이고, 원할 때만 외부 모델(api·bedrock)로 켰다가 되돌린다. README "외부 모델 켜고 끄기".
#
#   llm.sh status    지금 방식, 중계·자격 증명 상태
#   llm.sh bedrock   단계별 조사만 Bedrock으로(중계와 임시 자격 증명을 준비하고 허브를 다시 띄운다). 준비가 안 되면 사내 모델로 되돌린다
#   llm.sh api       단계별 조사만 Anthropic API(Claude Opus 5.5)로. 키는 Parameter Store의 SecureString에서 읽는다
#   llm.sh local     사내 모델만(중계를 내리고 자격 증명과 키를 지운다)
#   llm.sh check     켠 모델에 아주 짧은 질문 하나(요금이 조금 난다)
#   llm.sh refresh   임시 자격 증명 새로 받기(systemd 타이머가 15분마다)
#   llm.sh write-env runtime.env에 지금 방식 적기(deploy.sh가 부른다)
#
# bedrock·api는 아침 점검 의견(briefing.compose)도 같은 외부 모델로 쓴다(예약 작업이 하루 한 번, 한도 LG_*.ops_morning).
# 헬프데스크·조사 요약은 어느 쪽이든 사내 모델이다(방문자가 부르는 것 중 외부 모델로 가는 것은 조사 체험뿐이다).
set -euo pipefail
BASE=${SHOWCASE_BASE:-/opt/plant-showcase}
APPDIR=${SHOWCASE_APPDIR:-$BASE/app/showcase}
RUNTIME=${SHOWCASE_RUNTIME_ENV:-$BASE/runtime.env}
SECRETS_ENV=${SHOWCASE_SECRETS_ENV:-$BASE/secrets/showcase.env}
MODE_FILE="$BASE/llm-mode"
CREDS="$BASE/bedrock-creds"
ROLE=plant-showcase-bedrock
UNIT=plant-showcase-bedrock-creds
HUBS=(hub hub-worker hub-executor)
REGION=ap-northeast-2
KEY_PARAM=/plant-showcase/anthropic-api-key  # 사람이 넣는다(README). 값은 화면·기록·명령 인자에 내지 않는다

mode() { local m; m=$(cat "$MODE_FILE" 2>/dev/null || true); case "$m" in bedrock|api) echo "$m" ;; *) echo local ;; esac; }
# shellcheck disable=SC1091
. "$APPDIR/server/dayenv.sh"  # 허브를 다시 띄울 때 시연 날짜가 기본값으로 돌아가지 않게 day.env도 넘긴다
dc() { (cd "$APPDIR" && set_compose "$RUNTIME" "$SECRETS_ENV" && "${C[@]}" "$@"); }

write_env() {  # 방식에 따라 달라지는 줄만 바꿔 쓴다(나머지는 deploy.sh가 쓴 그대로)
  local tmp; tmp=$(mktemp "$RUNTIME.XXXX")
  grep -vE '^(HUB_TOML_NAME|HUB_HTTPS_PROXY|LLM_PROXY_HOST|BEDROCK_CRED_DIR)=' "$RUNTIME" > "$tmp" || true
  echo "BEDROCK_CRED_DIR=$CREDS" >> "$tmp"
  case "$(mode)" in
    bedrock) printf '%s\n' "HUB_TOML_NAME=hub.bedrock.toml" "HUB_HTTPS_PROXY=http://bedrock-proxy:3128" >> "$tmp" ;;
    api) printf '%s\n' "HUB_TOML_NAME=hub.api.toml" "HUB_HTTPS_PROXY=http://bedrock-proxy:3128" "LLM_PROXY_HOST=api.anthropic.com" >> "$tmp" ;;
  esac
  chmod 0644 "$tmp"; mv "$tmp" "$RUNTIME"
  bash "$APPDIR/server/profiles.sh" "$RUNTIME"  # 중계(bedrock)는 HUB_HTTPS_PROXY 로, 장비(gear)는 GEAR_ON 으로 한 곳에서 다시 계산한다
  install -d -m 0500 -o 10500 -g 10500 "$CREDS"  # 앱 계정(10500)만 읽는다
}

refresh() {  # 값은 화면·기록에 내지 않는다
  local acct tmp
  install -d -m 0500 -o 10500 -g 10500 "$CREDS"
  acct=$(aws sts get-caller-identity --query Account --output text)
  tmp=$(mktemp "$CREDS/.creds.XXXX")
  if ! aws sts assume-role --region "$REGION" --role-arn "arn:aws:iam::$acct:role/$ROLE" --role-session-name showcase-hub --duration-seconds 3600 \
        --query Credentials --output json | python3 -c 'import json,sys; print(json.dumps({"Version": 1, **json.load(sys.stdin)}))' 2>/dev/null > "$tmp"; then
    rm -f "$tmp"
    echo "역할 $ROLE 의 자격 증명을 받지 못했습니다(경계 정책 갱신과 up을 먼저 하십시오, README)." >&2
    return 1
  fi
  chown 10500:10500 "$tmp"; chmod 0400 "$tmp"; mv -f "$tmp" "$CREDS/creds.json"
}

key_off() {  # 비밀값 파일(root만 읽음)에서 API 키 줄만 뺀다
  local tmp
  grep -q '^HUB_ANTHROPIC_API_KEY=' "$SECRETS_ENV" || return 0
  tmp=$(mktemp "$SECRETS_ENV.XXXX") && chmod 0600 "$tmp" && { grep -v '^HUB_ANTHROPIC_API_KEY=' "$SECRETS_ENV" > "$tmp" || true; } && mv -f "$tmp" "$SECRETS_ENV"
}

key_on() {
  local key
  key=$(aws ssm get-parameter --region "$REGION" --name "$KEY_PARAM" --with-decryption --query Parameter.Value --output text 2>/dev/null | tr -d '\r\n') || key=""
  if ! [[ "$key" =~ ^sk-ant-[A-Za-z0-9_-]{20,}$ ]]; then
    echo "Parameter Store의 $KEY_PARAM 에서 쓸 수 있는 API 키를 읽지 못했습니다(README \"외부 모델 켜고 끄기\")." >&2
    return 1
  fi
  key_off && printf 'HUB_ANTHROPIC_API_KEY=%s\n' "$key" >> "$SECRETS_ENV"
}

creds_off() { timer_off; rm -f "$CREDS"/creds.json "$CREDS"/.creds.*; }

timer_on() {
  cat > "/etc/systemd/system/$UNIT.service" <<UNITFILE
[Unit]
Description=plant showcase: Bedrock temporary credentials for the hub
After=network-online.target
Wants=network-online.target
[Service]
Type=oneshot
ExecStart=/bin/bash $APPDIR/server/llm.sh refresh
Environment=PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin
UNITFILE
  cat > "/etc/systemd/system/$UNIT.timer" <<UNITFILE
[Unit]
Description=plant showcase: refresh Bedrock credentials every 15 minutes
[Timer]
OnBootSec=20s
OnUnitActiveSec=15min
[Install]
WantedBy=timers.target
UNITFILE
  systemctl daemon-reload
  systemctl enable "$UNIT.timer" >/dev/null 2>&1
  systemctl restart "$UNIT.timer"
  systemctl start "$UNIT.service"
}

timer_off() {
  systemctl disable --now "$UNIT.timer" >/dev/null 2>&1 || true
  rm -f "/etc/systemd/system/$UNIT.timer" "/etc/systemd/system/$UNIT.service"
  systemctl daemon-reload
}

hub_ok() {
  for _ in $(seq 1 60); do
    dc exec -T caddy wget -q -O /dev/null http://pod:8500/api/v1/health 2>/dev/null && return 0
    sleep 2
  done
  echo "허브가 2분 안에 뜨지 않았습니다." >&2
  return 1
}

route_ok() {  # 허브 자리에서 중계를 거쳐 모델 주소까지 TLS가 되는지만 본다(모델을 부르지 않는다, 요금 없음)
  dc exec -T hub /app/plant/hub/backend/.venv/bin/python /app/plant/showcase/bedrock/check.py route
}

to_local() {
  echo local > "$MODE_FILE"
  key_off
  write_env
  dc up -d --no-deps "${HUBS[@]}"
  dc --profile bedrock rm -sf bedrock-proxy >/dev/null 2>&1 || true
  creds_off
  hub_ok
}

up_outside() {
  dc up -d --no-deps --wait --wait-timeout 60 bedrock-proxy && dc up -d --no-deps "${HUBS[@]}" && hub_ok && route_ok
}

to_api() { key_on && echo api > "$MODE_FILE" && write_env && up_outside && creds_off; }

to_bedrock() {  # 어느 단계든 실패하면 실패를 돌려준다(부르는 쪽이 되돌린다). `if`·`||` 안에서는 set -e가 듣지 않아 &&로 잇는다
  refresh && timer_on \
    && key_off && echo bedrock > "$MODE_FILE" && write_env && up_outside
}

case "${1:-status}" in
  bedrock)
    if to_bedrock; then
      echo "경보의 단계별 조사: Bedrock(호출마다 요금). 되돌리기: llm.sh local"
    else
      echo "Bedrock을 켜지 못해 사내 모델로 되돌립니다." >&2
      to_local
      exit 1
    fi ;;
  api)
    if to_api; then
      echo "경보의 단계별 조사: Anthropic API(호출마다 요금). 되돌리기: llm.sh local"
    else
      echo "API 방식을 켜지 못해 사내 모델로 되돌립니다." >&2
      to_local
      exit 1
    fi ;;
  local) to_local; echo "경보 조사: 사내 모델만(외부로 나가는 길 없음)" ;;
  check)
    [ "$(mode)" != local ] || { echo "지금은 사내 모델 방식입니다. 먼저 llm.sh api 또는 llm.sh bedrock" >&2; exit 1; }
    dc exec -T hub /app/plant/hub/backend/.venv/bin/python /app/plant/showcase/bedrock/check.py call ;;
  status)
    echo "방식: $(mode)"
    dc --profile bedrock ps --format 'table {{.Service}}\t{{.Status}}' hub bedrock-proxy
    if [ -f "$CREDS/creds.json" ]; then
      python3 -c 'import json,sys; print("임시 자격 증명 만료(UTC):", json.load(open(sys.argv[1]))["Expiration"])' "$CREDS/creds.json"
    else echo "Bedrock 임시 자격 증명: 없음"; fi
    if grep -q '^HUB_ANTHROPIC_API_KEY=' "$SECRETS_ENV" 2>/dev/null; then echo "API 키: 있음"; else echo "API 키: 없음"; fi ;;
  refresh) refresh ;;
  write-env) write_env ;;
  *) echo "사용: llm.sh status | api | bedrock | local | check" >&2; exit 2 ;;
esac
